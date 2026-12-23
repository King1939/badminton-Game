"""CLI runner for headless 1v1 badminton AI matches.

Usage:
    python -m backend.runner --p0 bots/sample_bot.py --p1 bots/sample_bot.py --seed 42 --out replays/match_01.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Optional, Sequence

from backend.engine import MatchStats, run_match as _engine_run_match
from backend.sandbox import DEFAULT_BOT_TIMEOUT_SEC, load_bot_from_file


def run_match(
    p0_path: str | Path,
    p1_path: str | Path,
    *,
    seed: int = 42,
    best_of: int = 1,
    strict_mode: bool = False,
    timeout_sec: float = DEFAULT_BOT_TIMEOUT_SEC,
    use_thread_timeout: bool = True,
    match_id: Optional[str] = None,
    created_at: Optional[str] = None,
) -> dict:
    """Load two bot files and run a match, returning the schema-compliant replay dict."""
    bot0, bot0_cls = load_bot_from_file(p0_path)
    bot1, bot1_cls = load_bot_from_file(p1_path)
    replay, _ = _engine_run_match(
        bot0,
        bot1,
        bot0_class=bot0_cls,
        bot1_class=bot1_cls,
        seed=seed,
        best_of=best_of,
        strict_mode=strict_mode,
        timeout_sec=timeout_sec,
        use_thread_timeout=use_thread_timeout,
        match_id=match_id,
        created_at=created_at,
    )
    return replay


def save_replay_json(replay: dict, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(replay, ensure_ascii=False, separators=(",", ":"))
    out_path.write_text(text, encoding="utf-8")


def print_match_summary(replay: dict, stats: MatchStats, out_path: Path) -> None:
    meta = replay["meta"]
    p0 = meta["players"][0]
    p1 = meta["players"][1]
    fs = meta["final_score"]
    pts_str = ", ".join(f"{g[0]}-{g[1]}" for g in fs["points_per_game"])
    winner_name = meta["players"][meta["winner"]]["name"]

    print("=" * 64)
    print(f"Match Complete: {p0['name']} vs {p1['name']}")
    print(f"Winner        : P{meta['winner']} ({winner_name})")
    print(f"Games Score   : {fs['games'][0]} - {fs['games'][1]}  (Games: [{pts_str}])")
    print(f"Seed / Bo     : seed={meta['seed']}, best_of={meta['best_of']}")
    print(f"Total Frames  : {stats.total_frames} ({stats.total_duration_sec:.2f} s match time)")
    print(f"Wall Time     : {stats.elapsed_wall_sec:.3f} s")
    print(f"Rallies       : {stats.rallies} (lets={stats.lets}, avg shots/rally={stats.avg_rally_shots:.2f})")
    print(f"Winners       : P0={stats.winners[0]}, P1={stats.winners[1]}")
    print(f"Errors        : P0={stats.unforced_errors[0]}, P1={stats.unforced_errors[1]}")
    print(f"Mishits       : P0={stats.mishits[0]}, P1={stats.mishits[1]}")
    print(f"Saved Replay  : {out_path}")
    if stats.warnings:
        print(f"Warnings ({len(stats.warnings)}):")
        for w in stats.warnings[:5]:
            print(f"  - {w}")
    print("=" * 64)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run a deterministic 1v1 singles badminton AI match and emit replay JSON."
    )
    parser.add_argument("--p0", required=True, help="Path to Player 0 Python bot file")
    parser.add_argument("--p1", required=True, help="Path to Player 1 Python bot file")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed (default: 42)")
    parser.add_argument("--best-of", type=int, choices=[1, 3], default=1, help="Match format Bo1 or Bo3")
    parser.add_argument("--out", required=True, help="Output replay JSON file path")
    parser.add_argument(
        "--timeout-ms",
        type=float,
        default=DEFAULT_BOT_TIMEOUT_SEC * 1000.0,
        help="Per-frame bot decision timeout in ms (default: 20)",
    )
    parser.add_argument("--strict", action="store_true", help="Award fault on bot timeout/exception/illegal serve")
    parser.add_argument("--match-id", default=None, help="Optional fixed match_id for reproducible output")
    parser.add_argument("--created-at", default=None, help="Optional fixed ISO-8601 UTC timestamp")
    parser.add_argument(
        "--no-thread-timeout",
        action="store_true",
        help="Disable worker-thread timeout wrapper (still measures elapsed time)",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)

    bot0, bot0_cls = load_bot_from_file(args.p0)
    bot1, bot1_cls = load_bot_from_file(args.p1)

    replay, stats = _engine_run_match(
        bot0,
        bot1,
        bot0_class=bot0_cls,
        bot1_class=bot1_cls,
        seed=args.seed,
        best_of=args.best_of,
        strict_mode=args.strict,
        timeout_sec=max(1.0, args.timeout_ms) / 1000.0,
        use_thread_timeout=not args.no_thread_timeout,
        match_id=args.match_id,
        created_at=args.created_at,
    )

    out_path = Path(args.out)
    save_replay_json(replay, out_path)
    print_match_summary(replay, stats, out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
