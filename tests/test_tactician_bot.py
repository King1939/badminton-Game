"""TacticianBot regression tests."""

from backend.engine import run_match
from bots.adaptive_bot import AdaptiveBot
from bots.tactician_bot import TacticianBot


def test_tactician_beats_adaptive_with_fewer_unforced_errors() -> None:
    replay, stats = run_match(
        TacticianBot(),
        AdaptiveBot(),
        bot0_class="tests.TacticianBot",
        bot1_class="tests.AdaptiveBot",
        seed=103,
        best_of=1,
    )

    assert replay["meta"]["winner"] == 0
    assert replay["meta"]["final_score"]["points_per_game"] == [[21, 6]]
    assert stats.unforced_errors[0] < stats.unforced_errors[1]
