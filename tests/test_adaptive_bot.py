"""AdaptiveBot strategy tests.

Covers:
1. RK4 landing prediction, out-of-bounds and net-hit detection.
2. Incoming shot classification separates high-contact drop shots from smashes.
3. Shot selection adapts to opponent court position (front / deep / net).
4. Real match AdaptiveBot vs SampleBot: schema validity, no safety warnings,
   learned opponent profile, out-of-bounds/net balls left alone without stamina
   loss, and byte-level determinism for the same seed.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

from jsonschema import Draft202012Validator, FormatChecker

from backend.engine import run_match as engine_run
from backend.sandbox import load_bot_from_file
from backend.sdk import ActionType, ShotType
from bots.adaptive_bot import (
    AdaptiveBot,
    _Prediction,
    _is_landing_out,
    _predict_shuttle,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = REPO_ROOT / "contracts" / "replay.schema.json"


def _shuttle(x: float, y: float, z: float, vx: float = 0.0, vy: float = 0.0, vz: float = 0.0) -> Any:
    return SimpleNamespace(x=x, y=y, z=z, vx=vx, vy=vy, vz=vz)


def _fake_obs(opp_z: float, shuttle_y: float, me_z: float = 3.60) -> Any:
    """Minimal duck-typed Observation for _choose_shot unit tests."""
    return SimpleNamespace(
        shuttle=_shuttle(0.0, shuttle_y, 3.0, 0.0, 0.0, -2.0),
        me=SimpleNamespace(x=0.0, z=me_z, vx=0.0, vz=0.0, stamina=80.0, yaw=0.0, state=1, recovery_left=0.0),
        opponent=SimpleNamespace(x=0.0, z=opp_z, vx=0.0, vz=0.0, stamina=80.0, yaw=0.0, state=1, recovery_left=0.0),
    )


def test_predictor_detects_out_of_bounds_and_net_hit() -> None:
    # Straight drop from above an out-of-bounds x -> lands out.
    out_pred = _predict_shuttle(_shuttle(3.20, 0.50, 3.00))
    assert abs(out_pred.land_x - 3.20) < 1e-3
    assert abs(out_pred.land_z - 3.00) < 1e-3
    assert abs(out_pred.land_t - 0.319) < 0.01
    assert _is_landing_out(out_pred)

    # Straight drop inside the singles sideline -> in bounds.
    in_pred = _predict_shuttle(_shuttle(2.00, 0.50, 3.00))
    assert not _is_landing_out(in_pred)

    # Driven flat from the server's own side straight into the net tape -> net hit.
    net_pred = _predict_shuttle(_shuttle(0.0, 1.00, 2.00, 0.0, 0.0, -10.0))
    assert net_pred.net_hit and net_pred.crossed_net

    # High lifted ball crosses above the net and lands on the opponent's side -> not out.
    clear_pred = _predict_shuttle(_shuttle(0.0, 1.00, 5.00, 0.0, 10.0, -10.0))
    assert clear_pred.crossed_net and not clear_pred.net_hit
    assert clear_pred.land_z < 0.0 and not _is_landing_out(clear_pred)


def test_classifier_separates_high_drop_from_smash() -> None:
    classify = AdaptiveBot._classify_incoming

    # High-contact drop: fast-ish and descending, but lands in the front court.
    high_drop = _shuttle(0.0, 2.35, -5.30, 0.0, 0.8, 22.0)
    high_drop_pred = _Prediction(1.80, 2.10, 0.95, 2.40, True, False, 0.0, 0.0)
    assert classify(None, high_drop, high_drop_pred) == ShotType.DROP

    # Real smash: steep, fast and lands mid/deep.
    smash = _shuttle(0.0, 2.60, -4.50, 0.0, -6.0, 45.0)
    smash_pred = _Prediction(1.40, 4.60, 0.90, 2.60, True, False, 0.0, 0.0)
    assert classify(None, smash, smash_pred) == ShotType.SMASH

    # Net shot from the front court.
    net_shot = _shuttle(0.0, 1.40, -0.90, 0.0, 2.0, 5.0)
    net_pred = _Prediction(1.10, 1.30, 0.80, 1.60, True, False, 0.0, 0.0)
    assert classify(None, net_shot, net_pred) == ShotType.NET

    # Flat low drive.
    drive = _shuttle(0.0, 0.90, -4.00, 0.0, 6.0, 25.0)
    drive_pred = _Prediction(1.50, 4.80, 1.10, 1.80, True, False, 0.0, 0.0)
    assert classify(None, drive, drive_pred) == ShotType.DRIVE


def test_shot_selection_uses_opponent_position() -> None:
    # Opponent camped at the net -> attack the deep court with a smash.
    bot = AdaptiveBot()
    act = bot._choose_shot(_fake_obs(opp_z=-2.00, shuttle_y=2.20))
    assert act.kind == ActionType.HIT and act.shot_type == ShotType.SMASH
    assert act.target_z <= -4.0

    # Opponent retreated deep and the contact is lower -> drop into the front court.
    bot = AdaptiveBot()
    act = bot._choose_shot(_fake_obs(opp_z=-5.20, shuttle_y=1.90))
    assert act.kind == ActionType.HIT and act.shot_type == ShotType.DROP
    assert act.target_z > -3.0

    # Against a deep opponent at a higher contact, periodically drop instead of always smashing.
    bot = AdaptiveBot()
    bot._attack_counter = 2  # next shot is the 3rd in the cycle (period=3 for unknown style)
    act = bot._choose_shot(_fake_obs(opp_z=-5.20, shuttle_y=2.30))
    assert act.shot_type == ShotType.DROP
    bot = AdaptiveBot()
    bot._attack_counter = 1  # next shot is the 2nd -> still smash
    act = bot._choose_shot(_fake_obs(opp_z=-5.20, shuttle_y=2.30))
    assert act.shot_type == ShotType.SMASH

    # Own front court with opponent deep -> play a net shot.
    bot = AdaptiveBot()
    act = bot._choose_shot(_fake_obs(opp_z=-4.20, shuttle_y=1.40, me_z=1.80))
    assert act.kind == ActionType.HIT and act.shot_type == ShotType.NET
    assert -2.0 < act.target_z < 0.0


def test_bots_choose_mid_high_clear_in_neutral_and_lob_at_low_point() -> None:
    """均势/稳定回位选 3.5–4.2m 中高后场球；极端被动与低点保留高远/挑球。"""
    # AdaptiveBot：后场、对手压网、中等击球点 -> 中高 CLEAR。
    bot = AdaptiveBot()
    act = bot._choose_shot(_fake_obs(opp_z=-2.00, shuttle_y=1.65, me_z=5.50))
    assert act.kind == ActionType.HIT and act.shot_type == ShotType.CLEAR
    assert act.target_apex_m is not None and 3.5 <= act.target_apex_m <= 4.2
    assert act.target_z <= -4.0

    # AdaptiveBot：极端低点 -> LOB，且不附加目标峰值。
    bot = AdaptiveBot()
    act = bot._choose_shot(_fake_obs(opp_z=-2.00, shuttle_y=0.80, me_z=4.00))
    assert act.shot_type == ShotType.LOB
    assert act.target_apex_m is None

    from bots.sample_bot import SampleBot

    sample = SampleBot()
    # SampleBot：中场均势高点 -> 中高 CLEAR。
    act = sample._choose_shot(_fake_obs(opp_z=-3.60, shuttle_y=1.85, me_z=3.40))
    assert act.shot_type == ShotType.CLEAR
    assert act.target_apex_m is not None and 3.5 <= act.target_apex_m <= 4.2

    # SampleBot：失位被动 -> 默认极高防守 CLEAR（不设目标峰值）。
    act = sample._choose_shot(_fake_obs(opp_z=-3.60, shuttle_y=1.85, me_z=6.80))
    assert act.shot_type == ShotType.CLEAR
    assert act.target_apex_m is None

    # SampleBot：前场低点 -> LOB（原始 bot 不设目标峰值，战役层再转中高挑球）。
    act = sample._choose_shot(_fake_obs(opp_z=-3.60, shuttle_y=1.00, me_z=1.80))
    assert act.shot_type == ShotType.LOB
    assert act.target_apex_m is None


def _assert_valid_replay(data: Dict[str, Any], label: str) -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
    assert not errors, (
        f"{label} failed schema validation with {len(errors)} error(s):\n"
        + "\n".join(f"  - {list(e.path)}: {e.message}" for e in errors[:10])
    )
    assert data["meta"]["total_frames"] == len(data["frames"])
    assert data["events"][-1]["type"] == "match_end"


def _canonical_bytes_ignoring_ephemeral_meta(replay: Dict[str, Any]) -> bytes:
    normalized = copy.deepcopy(replay)
    normalized["meta"]["match_id"] = "FIXED_MATCH_ID"
    normalized["meta"]["created_at"] = "2026-01-01T00:00:00Z"
    return json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _run_adaptive_vs_sample(seed: int = 42) -> Any:
    bot0, cls0 = load_bot_from_file(REPO_ROOT / "bots" / "adaptive_bot.py")
    bot1, cls1 = load_bot_from_file(REPO_ROOT / "bots" / "sample_bot.py")
    replay, stats = engine_run(
        bot0, bot1, bot0_class=cls0, bot1_class=cls1, seed=seed, best_of=1
    )
    return replay, stats, bot0


def test_adaptive_vs_sample_match_learning_and_out_ball_letting() -> None:
    replay, stats, bot = _run_adaptive_vs_sample(seed=42)
    _assert_valid_replay(replay, "adaptive_vs_sample_s42")

    assert stats.warnings == [], f"Unexpected safety warnings: {stats.warnings}"
    assert replay["meta"]["winner"] == 0, "AdaptiveBot should beat SampleBot on seed 42"

    profile = bot.profile_summary()
    assert profile["style"] in ("smash_rusher", "net_specialist", "all_court"), (
        f"Unexpected learned style: {profile['style']}"
    )
    assert profile["n"] >= 30
    assert profile["smash_rate"] >= 0.18
    assert profile["out_ball_lets"] >= 5
    # The profile keeps updating during the match (SampleBot still commits
    # unforced errors under pressure).
    assert profile["opp_out_or_net"] >= 10

    # Whenever the opponent's last shot ends as "out" or "net" in P0's favour,
    # AdaptiveBot must stand still (only deceleration drift allowed) and must not burn stamina.
    layout: List[str] = replay["meta"]["frame_layout"]
    ix, iz, ist = layout.index("p0_x"), layout.index("p0_z"), layout.index("p0_stamina")
    frames = replay["frames"]
    events = replay["events"]
    checked = 0
    for idx, ev in enumerate(events):
        if ev["type"] != "point" or ev["scorer"] != 0 or ev["reason"] not in ("out", "net"):
            continue
        if ev["reason"] == "out":
            lp = ev.get("landing_pos")
            if lp is not None:
                # Skip borderline out balls within AdaptiveBot's own safety margin (OUT_MARGIN)
                if abs(lp[0]) <= 2.59 + bot.OUT_MARGIN and abs(lp[2]) <= 6.70 + bot.OUT_MARGIN:
                    continue
        prev_hits = [e for e in events[:idx] if e["type"] in ("hit", "serve")]
        if not prev_hits or prev_hits[-1]["player"] != 1:
            continue
        f0, f1 = prev_hits[-1]["frame"], ev["frame"]
        seg = frames[f0 : f1 + 1]
        if len(seg) < 2:
            continue
        move = (
            (seg[-1][ix] - seg[0][ix]) ** 2 + (seg[-1][iz] - seg[0][iz]) ** 2
        ) ** 0.5
        assert move <= 0.80, f"AdaptiveBot chased an out/net ball at frame {ev['frame']}: moved {move:.3f} m"
        assert seg[-1][ist] >= seg[0][ist] - 1e-6, (
            f"AdaptiveBot lost stamina while letting frame {ev['frame']} go: "
            f"{seg[0][ist]:.2f} -> {seg[-1][ist]:.2f}"
        )
        checked += 1
    assert checked >= 5, f"Expected several out/net balls let go, got {checked}"


def test_determinism_and_schema_adaptive_vs_sample_seed42() -> None:
    r1, _, _ = _run_adaptive_vs_sample(seed=42)
    r2, _, _ = _run_adaptive_vs_sample(seed=42)
    _assert_valid_replay(r1, "adaptive_vs_sample_s42_run1")
    _assert_valid_replay(r2, "adaptive_vs_sample_s42_run2")
    assert _canonical_bytes_ignoring_ephemeral_meta(r1) == _canonical_bytes_ignoring_ephemeral_meta(r2), (
        "Non-deterministic replay output detected for adaptive_bot vs sample_bot (seed 42)"
    )
