from __future__ import annotations

from copy import deepcopy
import hashlib
import itertools
import json
from pathlib import Path
import threading
import time

import pytest

from backend.game import rules
from backend.game.analytics import build_diagnoses, compute_match_analytics
from backend.game.rules import GameError
from backend.game.service import GameService


STAGE_ID = "c1_01"
EXPECTED_ANALYTICS_KEYS = {
    "winners", "ue_out", "ue_net", "ue_total", "serve_faults",
    "smash_count", "smash_max_kmh", "mishit_count", "total_shots",
    "mishit_rate", "avg_rally_shots", "long_total", "long_win_rate",
    "short_win_rate", "buckets", "max_streak", "crunch_wins",
    "min_stamina", "low_stamina_ue", "ue_net_times", "first_ue_t",
    "first_fatigue_t", "max_opp_streak_start_t",
}
UNSETTLED_FIELDS = (
    "resources", "roster", "cleared", "study", "attempts",
    "history", "repeat_clears",
)


class RubberFake:
    """Deterministic stand-in for BattleAdapter.simulate_rubber with real analytics."""

    def __init__(self, wins: list[bool] | None = None) -> None:
        self.wins = list(wins) if wins is not None else [True, True, True]
        self.calls: list[dict] = []
        self.fail_on_call: dict[int, Exception] = {}

    def simulate_rubber(self, stage, game_index, player, opponent, study, scenario_seed):
        call_no = len(self.calls) + 1
        self.calls.append(
            {
                "stage_id": stage["id"],
                "game_index": game_index,
                "player": deepcopy(player),
                "opponent": deepcopy(opponent),
                "study": study,
                "seed": scenario_seed,
            }
        )
        if call_no in self.fail_on_call:
            raise self.fail_on_call[call_no]

        player_won = self.wins[game_index] if game_index < len(self.wins) else True
        score = [21, 15] if player_won else [15, 21]
        replay = _synthetic_replay(game_index, player, opponent, player_won)
        analytics = compute_match_analytics(replay)
        game = {
            "game": game_index + 1,
            "player_id": player["id"],
            "opponent_id": opponent["id"],
            "player_name": player["name"],
            "opponent_name": opponent["name"],
            "player_tactic": player.get("tactic", "control"),
            "opponent_tactic": opponent.get("tactic", "control"),
            "serve_plan": player.get("serve_plan", "auto"),
            "receive_plan": player.get("receive_plan", "auto"),
            "instruction": player.get("instruction", "balanced"),
            "player_won": player_won,
            "score": score,
            "replay_id": hashlib.sha256(f"fake-replay-{call_no}-{scenario_seed}".encode()).hexdigest(),
            "seed": scenario_seed,
            "analytics": analytics,
            "diagnoses": build_diagnoses(
                str(player["name"]),
                str(opponent["name"]),
                score,
                player.get("tactic", "control"),
                analytics,
                player_won,
            ),
        }
        return {"game": game, "replay": replay}


def _synthetic_replay(game_index, player, opponent, player_won) -> dict:
    """Small replay dict (meta/events/frames) that yields non-trivial analytics."""
    fps = 60
    layout = ["t", "p0_stamina", "p1_stamina"]
    frames = []
    events = [
        {"type": "serve", "frame": 0, "player": 0},
        {"type": "hit", "frame": 30, "player": 1, "shot_type": "CLEAR"},
        {"type": "hit", "frame": 60, "player": 0, "shot_type": "SMASH", "speed": 80},
        {"type": "point", "frame": 90, "scorer": 0 if player_won else 1,
         "reason": "in_bounds", "score": [1, 0], "time": 1.5},
        {"type": "serve", "frame": 120, "player": 0},
        {"type": "hit", "frame": 150, "player": 0, "is_mishit": True},
        {"type": "point", "frame": 180, "scorer": 1, "reason": "out",
         "score": [1, 1], "time": 3.0},
    ]
    for i in range(200):
        t = round(i / fps, 4)
        s0 = 100 - i * 0.35
        s1 = 100 - i * 0.1
        frames.append([t, s0, s1])
    return {
        "schema_version": 1,
        "match_id": f"synthetic-{game_index}-{player['id']}",
        "meta": {
            "physics": {"replay_fps": fps},
            "frame_layout": layout,
            "players": [
                {"id": player["id"], "name": player["name"]},
                {"id": opponent["id"], "name": opponent["name"]},
            ],
            "winner": 0 if player_won else 1,
            "final_score": {"points_per_game": [[21, 15]]},
        },
        "events": events,
        "frames": frames,
    }


@pytest.fixture
def service_env(tmp_path):
    service = GameService(tmp_path / "data")
    fake = RubberFake()
    service.battle = fake
    ids = itertools.count(1)

    def next_id(prefix="req"):
        return f"{prefix}_{next(ids):06d}"

    def run(cmd_type, payload, req_id=None):
        return service.execute(
            {"id": req_id or next_id(), "type": cmd_type, "payload": payload}
        )

    started = run("new_game", {"seed": 42, "coach_name": "会话测试教练"})
    return service, fake, run, next_id, started["state"]


def _start_match(run, next_id, state, stage_id=STAGE_ID):
    return run(
        "start_stage_match",
        {"stage_id": stage_id, "lineup": deepcopy(state["lineup"])},
        req_id=next_id("start"),
    )


def _advance(run, next_id, session_id, adjustments=None):
    return run(
        "advance_stage_match",
        {"session_id": session_id, "adjustments": adjustments or {}},
        req_id=next_id("adv"),
    )


def _assert_unsettled(before, after):
    for key in UNSETTLED_FIELDS:
        assert after[key] == before[key], f"{key} changed unexpectedly"


def test_start_only_completes_g1_without_settlement(service_env):
    service, fake, run, next_id, initial = service_env
    view = _start_match(run, next_id, initial)

    assert view["state"] is not None
    active = view["active_match"]
    assert active is not None
    assert view["state"]["active_match"] == active
    assert active["session_id"]
    assert active["stage_id"] == STAGE_ID
    assert len(active["completed_games"]) == 1
    assert active["completed_games"][0]["game"] == 1
    assert active["next_game_index"] == 1
    assert active["status"] == "awaiting_coach"
    assert active["wins"] == [1, 0]

    _assert_unsettled(initial, view["state"])
    fetched = service.get_view()
    assert fetched["active_match"] == active
    assert fetched["state"]["active_match"] == active
    _assert_unsettled(initial, fetched["state"])
    assert len(fake.calls) == 1
    assert fake.calls[0]["game_index"] == 0

    # G1 replay is stored for the session but not referenced by history yet.
    g1_replay_id = active["completed_games"][0]["replay_id"]
    assert service.replay_path(g1_replay_id).is_file()


def test_advance_applies_g2_adjustments_and_rejects_modifying_g1(service_env):
    service, fake, run, next_id, initial = service_env
    fake.wins = [True, False, True]  # keep the tie alive after G2 so G3 is pending
    tactics = sorted(service.content["_tactics"])
    new_tactic = next(t for t in tactics if t != initial["lineup"][1]["tactic"])
    start_view = _start_match(run, next_id, initial)
    sid = start_view["active_match"]["session_id"]
    g1_snapshot = deepcopy(start_view["active_match"]["completed_games"][0])

    patch = {
        "tactic": new_tactic,
        "serve_plan": "long",
        "receive_plan": "net",
        "instruction": "front_control",
    }
    view = _advance(run, next_id, sid, {"1": patch})

    assert len(fake.calls) == 2
    # G1 was not re-run; G2 received the patched player parameters.
    assert fake.calls[0]["game_index"] == 0
    g2_call = fake.calls[1]
    assert g2_call["game_index"] == 1
    assert g2_call["player"]["id"] == initial["lineup"][1]["athlete_id"]
    for key, value in patch.items():
        assert g2_call["player"][key] == value

    active = view["active_match"]
    assert active["status"] == "awaiting_coach"
    assert len(active["completed_games"]) == 2
    assert active["completed_games"][0] == g1_snapshot
    _assert_unsettled(initial, view["state"])

    # Index "0" targets already-completed G1 and must be rejected.
    with pytest.raises(GameError) as exc_info:
        _advance(run, next_id, sid, {"0": {"tactic": tactics[0]}})
    assert exc_info.value.code == "invalid_adjustment"
    assert len(fake.calls) == 2
    assert service.get_view()["active_match"]["completed_games"] == active["completed_games"]


@pytest.mark.parametrize(
    "wins,expected_score",
    [
        ([True, True], [2, 0]),
        ([False, True, True], [2, 1]),
    ],
)
def test_settlement_happens_once_and_is_idempotent(
    tmp_path, monkeypatch, wins, expected_score
):
    apply_calls = []
    original_apply = rules.apply_battle_result

    def counting_apply(state, content, stage, outcome):
        apply_calls.append(outcome)
        return original_apply(state, content, stage, outcome)

    monkeypatch.setattr(rules, "apply_battle_result", counting_apply)

    service = GameService(tmp_path / "data")
    fake = RubberFake(wins=wins)
    service.battle = fake
    ids = itertools.count(1)

    def run(cmd_type, payload, req_id=None):
        rid = req_id or f"req_{next(ids):06d}"
        return service.execute({"id": rid, "type": cmd_type, "payload": payload})

    initial = run("new_game", {"seed": 42})["state"]
    start_resp = run(
        "start_stage_match",
        {"stage_id": STAGE_ID, "lineup": deepcopy(initial["lineup"])},
    )
    sid = start_resp["active_match"]["session_id"]
    expected_games = 2 if expected_score == [2, 0] else 3
    stage = service.content["_stages"][STAGE_ID]

    last_cmd = None
    last_view = start_resp
    for game_index in range(1, expected_games):
        last_cmd = {
            "id": f"adv_{game_index:05d}",
            "type": "advance_stage_match",
            "payload": {"session_id": sid, "adjustments": {}},
        }
        last_view = service.execute(last_cmd)

    assert len(fake.calls) == expected_games
    assert len(apply_calls) == 1
    assert last_view["active_match"] is None
    settled_result = last_view["result"]
    assert settled_result["status"] == "settled"
    assert settled_result["team_score"] == expected_score

    state_after = last_view["state"]
    stage_first = stage["first_reward"]
    assert state_after["resources"]["funds"] == initial["resources"]["funds"] + stage_first["funds"]
    assert state_after["resources"]["tickets"] == initial["resources"]["tickets"] + stage_first.get("tickets", 0)
    assert STAGE_ID in state_after["cleared"]
    assert state_after["attempts"][STAGE_ID] == 1
    assert len(state_after["history"]) == 1
    entry = state_after["history"][0]
    assert entry["team_score"] == expected_score
    assert len(entry["games"]) == expected_games
    for game in entry["games"]:
        assert isinstance(game.get("analytics"), dict) and len(game["analytics"]) == 23
        assert isinstance(game.get("diagnoses"), list) and 1 <= len(game["diagnoses"]) <= 3
    assert service.get_view()["active_match"] is None

    # 1) Exact same request id replays cached response: no re-simulation, no extra reward.
    dup = service.execute(last_cmd)
    assert dup["duplicate"] is True
    assert dup["result"] == settled_result
    assert len(fake.calls) == expected_games
    assert len(apply_calls) == 1
    _assert_unsettled(state_after, dup["state"])
    # roster XP/levels also unchanged after settlement duplicates
    assert dup["state"]["roster"] == state_after["roster"]

    # 2) Brand-new request id advancing an already-settled session_id:
    #    service returns its cached result; save/progress must NOT be rewarded again.
    repeat = run("advance_stage_match", {"session_id": sid, "adjustments": {}})
    assert len(fake.calls) == expected_games
    assert len(apply_calls) == 1
    _assert_unsettled(state_after, repeat["state"])
    assert repeat["state"]["roster"] == state_after["roster"]
    assert repeat["state"]["history"][0]["games"] == entry["games"]
    assert service.get_view()["active_match"] is None


def test_cancel_cleans_replays_and_allows_restart(service_env):
    service, fake, run, next_id, initial = service_env
    started = _start_match(run, next_id, initial)
    sid = started["active_match"]["session_id"]
    replay_ids = [g["replay_id"] for g in started["active_match"]["completed_games"]]
    assert len(service.store.replay_files()) == len(replay_ids)

    cancelled = run("cancel_stage_match", {"session_id": sid})
    assert cancelled["active_match"] is None
    assert cancelled["state"]["active_match"] is None
    assert cancelled["result"]["cancelled"] is True
    _assert_unsettled(initial, cancelled["state"])
    assert service.store.replay_files() == []
    assert len(service.store.replay_files()) == 0

    restarted = _start_match(run, next_id, initial)
    assert restarted["active_match"] is not None
    assert restarted["active_match"]["status"] == "awaiting_coach"
    assert len(restarted["active_match"]["completed_games"]) == 1
    assert len(fake.calls) == 2


def test_g2_simulation_exception_rolls_back_and_allows_retry(service_env):
    service, fake, run, next_id, initial = service_env
    started = _start_match(run, next_id, initial)
    sid = started["active_match"]["session_id"]
    g1_completed = deepcopy(started["active_match"]["completed_games"])

    # Force a real save file flush from progress state, then snapshot exact bytes.
    service.store.save(service.state)
    save_path = service.store.save_path
    disk_before = save_path.read_bytes()
    state_before = deepcopy(service.state)

    fake.fail_on_call[2] = RuntimeError("synthetic physics crash")
    with pytest.raises(GameError) as exc_info:
        _advance(run, next_id, sid, {"1": {"instruction": "deep_stamina"}})
    assert exc_info.value.code == "simulation_failed"

    assert save_path.read_bytes() == disk_before
    _assert_unsettled(state_before, service.state)
    active = service.get_view()["active_match"]
    assert active is not None
    assert active["session_id"] == sid
    assert active["status"] == "awaiting_coach"
    assert active["completed_games"] == g1_completed
    assert active["wins"] == [1, 0]

    # Retry succeeds with a fresh request id and settles exactly once.
    retried = _advance(run, next_id, sid)
    assert retried["result"]["status"] == "settled"
    assert retried["result"]["team_score"] == [2, 0]
    assert retried["active_match"] is None
    assert retried["state"]["attempts"][STAGE_ID] == 1
    assert len(retried["state"]["history"]) == 1
    # 1 failed G2 attempt + 1 retried G2 attempt + 1 initial G1 = 3 fake calls.
    assert len(fake.calls) == 3


def test_lock_released_during_simulation_and_running_commands_rejected(service_env):
    service, fake, run, next_id, initial = service_env
    entered = threading.Event()
    release = threading.Event()

    original_sim = fake.simulate_rubber

    def slow_sim(stage, game_index, player, opponent, study, scenario_seed):
        entered.set()
        if not release.wait(timeout=5.0):
            raise RuntimeError("timed out waiting for test release")
        return original_sim(stage, game_index, player, opponent, study, scenario_seed)

    service.battle = type("SlowBattle", (), {"simulate_rubber": staticmethod(slow_sim)})()
    payload = {"stage_id": STAGE_ID, "lineup": deepcopy(initial["lineup"])}
    outcome = {}

    def worker():
        try:
            outcome["view"] = run("start_stage_match", payload, req_id=next_id("bgstart"))
        except Exception as exc:  # pragma: no cover - asserted below
            outcome["error"] = exc

    thread = threading.Thread(target=worker)
    thread.start()
    try:
        assert entered.wait(timeout=2.0)
        t0 = time.monotonic()
        mid_view = service.get_view()
        elapsed = time.monotonic() - t0
        assert elapsed < 0.5, f"get_view blocked for {elapsed:.3f}s during simulation"
        assert mid_view["active_match"]["status"] == "running"
        assert mid_view["active_match"]["completed_games"] == []
        _assert_unsettled(initial, mid_view["state"])

        with pytest.raises(GameError) as start_err:
            run("start_stage_match", payload)
        assert start_err.value.code == "match_in_progress"

        with pytest.raises(GameError) as adv_err:
            run("advance_stage_match", {"session_id": mid_view["active_match"]["session_id"]})
        assert adv_err.value.code == "match_in_progress"
    finally:
        release.set()
        thread.join(timeout=5.0)

    assert not thread.is_alive()
    assert "error" not in outcome
    assert outcome["view"]["active_match"]["status"] == "awaiting_coach"
    _assert_unsettled(initial, outcome["view"]["state"])


def test_cancel_during_simulation_discards_uncommitted_result(service_env):
    service, fake, run, next_id, initial = service_env
    entered = threading.Event()
    release = threading.Event()

    original_sim = fake.simulate_rubber

    def slow_sim(stage, game_index, player, opponent, study, scenario_seed):
        entered.set()
        if not release.wait(timeout=5.0):
            raise RuntimeError("timed out waiting for test release")
        return original_sim(stage, game_index, player, opponent, study, scenario_seed)

    service.battle = type("SlowBattle", (), {"simulate_rubber": staticmethod(slow_sim)})()
    payload = {"stage_id": STAGE_ID, "lineup": deepcopy(initial["lineup"])}
    outcome = {}

    def worker():
        try:
            outcome["view"] = run("start_stage_match", payload)
        except Exception as exc:
            outcome["error"] = exc

    thread = threading.Thread(target=worker)
    thread.start()
    try:
        assert entered.wait(timeout=2.0)
        mid = service.get_view()
        sid = mid["active_match"]["session_id"]
        # cancel_stage_match is handled before the running-status guard.
        cancelled = run("cancel_stage_match", {"session_id": sid})
        assert cancelled["active_match"] is None
    finally:
        release.set()
        thread.join(timeout=5.0)

    assert not thread.is_alive()
    assert isinstance(outcome.get("error"), GameError)
    assert outcome["error"].code == "match_cancelled"
    final_view = service.get_view()
    assert final_view["active_match"] is None
    _assert_unsettled(initial, final_view["state"])
    assert service.store.replay_files() == []


def test_clear_replays_removes_files_but_preserves_analytics_and_diagnoses(
    tmp_path, service_env
):
    service, fake, run, next_id, initial = service_env
    started = _start_match(run, next_id, initial)
    sid = started["active_match"]["session_id"]
    settled = _advance(run, next_id, sid)
    assert settled["result"]["status"] == "settled"

    history_before = deepcopy(settled["state"]["history"])
    assert len(service.store.replay_files()) == 2
    analytics_before = [
        (deepcopy(g["analytics"]), deepcopy(g["diagnoses"]))
        for g in history_before[0]["games"]
    ]

    cleared = run("clear_replays", {})
    assert cleared["state"]["history"][0]["replay_ids"] == []
    for idx, game in enumerate(cleared["state"]["history"][0]["games"]):
        assert game["replay_id"] == ""
        assert (game["analytics"], game["diagnoses"]) == analytics_before[idx]
    assert service.store.replay_files() == []

    # Persisted save keeps diagnostics after a fresh load.
    reloaded = GameService(tmp_path / "data")
    assert reloaded.get_view()["state"] is not None
    for idx, game in enumerate(reloaded.get_view()["state"]["history"][0]["games"]):
        assert game["replay_id"] == ""
        assert (game["analytics"], game["diagnoses"]) == analytics_before[idx]


def test_compute_match_analytics_on_mock_and_synthetic_replays():
    repo_root = Path(__file__).resolve().parents[1]
    mock_path = repo_root / "contracts" / "mock_replay.json"
    payloads = []
    if mock_path.is_file():
        payloads.append(json.loads(mock_path.read_text(encoding="utf-8")))

    player = {"id": "p1", "name": "甲"}
    opponent = {"id": "p2", "name": "乙"}
    payloads.append(_synthetic_replay(0, player, opponent, True))

    for replay in payloads:
        analytics = compute_match_analytics(replay)
        assert set(analytics.keys()) == EXPECTED_ANALYTICS_KEYS
        json.dumps(analytics)  # must be JSON serializable
        assert isinstance(analytics["buckets"]["short"], list) and len(analytics["buckets"]["short"]) == 3
        diagnoses = build_diagnoses("甲", "乙", [21, 15], "control", analytics, True)
        assert 1 <= len(diagnoses) <= 3
        assert all(isinstance(d.get("text"), str) and d["text"] for d in diagnoses)
