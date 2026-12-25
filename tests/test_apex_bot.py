"""ApexBot regression tests: fast win over AdaptiveBot and decisive win over TacticianBot."""

from backend.engine import run_match
from bots.adaptive_bot import AdaptiveBot
from bots.apex_bot import ApexBot
from bots.tactician_bot import TacticianBot


def test_apex_fast_wins_against_adaptive() -> None:
    replay, stats = run_match(
        ApexBot(),
        AdaptiveBot(),
        bot0_class="bots.ApexBot",
        bot1_class="bots.AdaptiveBot",
        seed=103,
        best_of=1,
    )

    assert replay["meta"]["winner"] == 0
    p0_pts, p1_pts = replay["meta"]["final_score"]["points_per_game"][0]
    assert p0_pts == 21 and p1_pts <= 5
    # Significantly shorter rallies than TacticianBot (~13.4 shots/rally)
    assert stats.avg_rally_shots <= 7.5
    assert stats.mishits[0] <= 2
    assert not stats.warnings


def test_apex_beats_tactician_both_sides() -> None:
    replay_p0, stats_p0 = run_match(
        ApexBot(),
        TacticianBot(),
        bot0_class="bots.ApexBot",
        bot1_class="bots.TacticianBot",
        seed=103,
        best_of=1,
    )
    assert replay_p0["meta"]["winner"] == 0
    assert stats_p0.avg_rally_shots <= 7.5
    assert not stats_p0.warnings

    replay_p1, stats_p1 = run_match(
        TacticianBot(),
        ApexBot(),
        bot0_class="bots.TacticianBot",
        bot1_class="bots.ApexBot",
        seed=42,
        best_of=1,
    )
    assert replay_p1["meta"]["winner"] == 1
    assert stats_p1.avg_rally_shots <= 7.5
    assert not stats_p1.warnings
