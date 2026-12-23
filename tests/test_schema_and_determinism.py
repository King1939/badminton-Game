"""Replay schema validation and deterministic simulation tests.

Covers:
1. contracts/mock_replay.json strictly passes contracts/replay.schema.json.
2. Same seed run twice for sample_bot self-play produces byte-identical JSON
   (after normalizing ephemeral meta.match_id / meta.created_at if generated per run).
3. Same seed run twice for sample_bot self-play (another seed) produces byte-identical JSON.
4. Both real simulated match replays strictly pass contracts/replay.schema.json.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = REPO_ROOT / "contracts" / "replay.schema.json"
MOCK_REPLAY_PATH = REPO_ROOT / "contracts" / "mock_replay.json"


def _load_validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _assert_valid_replay(data: dict[str, Any], label: str) -> None:
    validator = _load_validator()
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
    assert not errors, (
        f"{label} failed schema validation with {len(errors)} error(s):\n"
        + "\n".join(f"  - {list(e.path)}: {e.message}" for e in errors[:10])
    )
    assert data["meta"]["total_frames"] == len(data["frames"]), (
        f"{label}: meta.total_frames={data['meta']['total_frames']} != len(frames)={len(data['frames'])}"
    )
    event_frames = [ev["frame"] for ev in data["events"]]
    assert event_frames == sorted(event_frames), f"{label}: events are not sorted by frame"
    assert data["events"], f"{label}: events list must not be empty"
    assert data["events"][-1]["type"] == "match_end", (
        f"{label}: last event must be match_end, got {data['events'][-1]['type']}"
    )


def _canonical_bytes_ignoring_ephemeral_meta(replay: dict[str, Any]) -> bytes:
    normalized = copy.deepcopy(replay)
    normalized["meta"]["match_id"] = "FIXED_MATCH_ID"
    normalized["meta"]["created_at"] = "2026-01-01T00:00:00Z"
    return json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _run_match(p0_rel: str, p1_rel: str, seed: int, best_of: int = 1) -> dict[str, Any]:
    from backend import runner

    p0 = str(REPO_ROOT / p0_rel)
    p1 = str(REPO_ROOT / p1_rel)
    if hasattr(runner, "run_match"):
        return runner.run_match(p0_path=p0, p1_path=p1, seed=seed, best_of=best_of)
    if hasattr(runner, "simulate_match"):
        return runner.simulate_match(p0_path=p0, p1_path=p1, seed=seed, best_of=best_of)
    raise AttributeError("Expected backend.runner to expose run_match or simulate_match")


def test_mock_replay_matches_schema() -> None:
    """contracts/mock_replay.json must strictly conform to contracts/replay.schema.json."""
    mock_data = json.loads(MOCK_REPLAY_PATH.read_text(encoding="utf-8"))
    _assert_valid_replay(mock_data, "contracts/mock_replay.json")


def test_determinism_and_schema_sample_self_play_seed42() -> None:
    """Same seed sample_bot self-play yields byte-identical JSON and valid schema."""
    r1 = _run_match("bots/sample_bot.py", "bots/sample_bot.py", seed=42, best_of=1)
    r2 = _run_match("bots/sample_bot.py", "bots/sample_bot.py", seed=42, best_of=1)

    _assert_valid_replay(r1, "sample_self_play_s42_run1")
    _assert_valid_replay(r2, "sample_self_play_s42_run2")
    assert _canonical_bytes_ignoring_ephemeral_meta(r1) == _canonical_bytes_ignoring_ephemeral_meta(
        r2
    ), "Non-deterministic replay output detected for sample_bot self-play (seed 42)"


def test_determinism_and_schema_sample_self_play_seed2026() -> None:
    """Same seed sample_bot self-play (seed 2026) yields byte-identical JSON and valid schema."""
    r1 = _run_match("bots/sample_bot.py", "bots/sample_bot.py", seed=2026, best_of=1)
    r2 = _run_match("bots/sample_bot.py", "bots/sample_bot.py", seed=2026, best_of=1)

    _assert_valid_replay(r1, "sample_self_play_s2026_run1")
    _assert_valid_replay(r2, "sample_self_play_s2026_run2")
    assert _canonical_bytes_ignoring_ephemeral_meta(r1) == _canonical_bytes_ignoring_ephemeral_meta(
        r2
    ), "Non-deterministic replay output detected for sample_bot self-play (seed 2026)"
