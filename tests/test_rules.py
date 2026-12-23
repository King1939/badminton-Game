"""BWF singles scoring, service court, and boundary rule tests (SPEC.md section 6).

Covers:
1. Standard 21-point win condition.
2. Deuce (20-all) requires a 2-point lead.
3. Cap at 30 points (29-29 -> 30-29 wins immediately).
4. Bo1 and Bo3 match progression (including side switches on game interval & deciding 11).
5. Even/odd service court selection and diagonal target box legality.
6. Line-is-in rule (|X|=2.59 or |Z|=6.70) and out-of-bounds calls.
7. Short serve fault (|Z| < 1.98).
"""

from __future__ import annotations

import pytest

from backend import rules


def _award(st: rules.MatchRules, scorer: int, reason: str = "in_bounds", frame: int = 0) -> list[dict]:
    events, _new_game = st.award_point(
        scorer=scorer,
        reason=reason,
        rally_shots=1,
        landing_pos=(0.0, 0.0, -3.0),
        frame=frame,
        time_sec=frame / 60.0,
    )
    return events


def test_standard_21_point_game_win() -> None:
    """First to 21 with >= 2 point lead wins the game (21-19)."""
    st = rules.MatchRules(best_of=1)
    for _ in range(20):
        _award(st, 0)
    for _ in range(19):
        _award(st, 1)
    assert not st.match_over
    _award(st, 0)
    assert st.match_over
    assert st.winner == 0
    assert st.games == [1, 0]
    assert st.points_per_game == [[21, 19]]


def test_deuce_requires_two_point_lead() -> None:
    """At 20-20, winning a single point (21-20) does not win; 23-21 does."""
    st = rules.MatchRules(best_of=1)
    for _ in range(20):
        _award(st, 0)
        _award(st, 1)
    assert not st.match_over

    _award(st, 0)  # 21-20
    assert not st.match_over

    _award(st, 1)  # 21-21
    assert not st.match_over

    _award(st, 0)  # 22-21
    assert not st.match_over

    _award(st, 0)  # 23-21
    assert st.match_over
    assert st.winner == 0
    assert st.points_per_game == [[23, 21]]


def test_29_all_cap_at_30() -> None:
    """At 29-29, the player scoring the 30th point wins immediately."""
    st = rules.MatchRules(best_of=1)
    for _ in range(29):
        _award(st, 0)
        _award(st, 1)
    assert not st.match_over

    _award(st, 1)  # 29-30
    assert st.match_over
    assert st.winner == 1
    assert st.points_per_game == [[29, 30]]


def test_best_of_1_and_best_of_3_flow_with_side_switches() -> None:
    """Bo1 ends after 1 game; Bo3 switches sides between games and at deciding 11."""
    bo1 = rules.MatchRules(best_of=1)
    for _ in range(21):
        _award(bo1, 0)
    assert bo1.match_over
    assert bo1.games == [1, 0]

    bo3 = rules.MatchRules(best_of=3)
    all_events: list[dict] = []
    # Game 0: Player 0 wins 21-0
    for i in range(21):
        all_events.extend(_award(bo3, 0, frame=i))
    assert not bo3.match_over
    assert bo3.games == [1, 0]
    assert bo3.player_sides == [-1, 1]

    # Game 1: Player 1 wins 21-0
    for i in range(21):
        all_events.extend(_award(bo3, 1, frame=100 + i))
    assert not bo3.match_over
    assert bo3.games == [1, 1]
    assert bo3.player_sides == [1, -1]

    # Game 2 (deciding): Player 1 wins 21-10 -> mid-game switch at 11
    for i in range(10):
        all_events.extend(_award(bo3, 0, frame=200 + i))
    for i in range(21):
        all_events.extend(_award(bo3, 1, frame=250 + i))
    assert bo3.match_over
    assert bo3.winner == 1
    assert bo3.games == [1, 2]
    assert bo3.player_sides == [-1, 1]

    switch_reasons = [e["reason"] for e in all_events if e["type"] == "side_switch"]
    assert switch_reasons == ["game_interval", "game_interval", "deciding_game_mid"]


def test_service_court_even_odd_switching() -> None:
    """Even server score => 'right'; odd server score => 'left'."""
    st = rules.MatchRules(best_of=1)
    # Initially 0-0, Player 0 serves from right
    assert st.current_service_court == "right"

    # Player 0 scores -> 1-0, odd -> left
    _award(st, 0)
    assert st.current_service_court == "left"

    # Player 0 scores -> 2-0, even -> right
    _award(st, 0)
    assert st.current_service_court == "right"

    # Player 1 scores -> 2-1, Player 1 serves with score 1 (odd) -> left
    _award(st, 1)
    assert st.server == 1
    assert st.current_service_court == "left"

    # Player 1 scores -> 2-2, Player 1 serves with score 2 (even) -> right
    _award(st, 1)
    assert st.current_service_court == "right"


@pytest.mark.parametrize(
    ("x", "z", "expected"),
    [
        (0.0, 0.0, True),
        (2.59, 6.70, True),      # exact corner line is IN
        (-2.59, -6.70, True),    # exact opposite corner line is IN
        (2.59, -3.20, True),     # exact sideline is IN
        (-1.10, 6.70, True),     # exact baseline is IN
        (2.5901, 0.0, False),    # outside sideline
        (-2.60, 2.0, False),     # outside sideline
        (0.0, 6.7001, False),    # outside baseline
        (0.0, -6.71, False),     # outside baseline
    ],
)
def test_singles_boundary_and_line_is_in(x: float, z: float, expected: bool) -> None:
    """Lines (|X|=2.59, |Z|=6.70) must count as in-bounds."""
    assert rules.is_singles_in_bounds(x, z) is expected


@pytest.mark.parametrize(
    ("tx", "tz", "court", "expected"),
    [
        # Server on side=+1 aims into Z in [-6.70, -1.98]
        # Right court (even score): X in [-2.59, 0.0]
        (-1.10, -2.50, "right", True),
        (-2.59, -6.70, "right", True),   # diagonal corner line is IN
        (0.0, -1.98, "right", True),     # front-center line is IN
        (0.50, -2.50, "right", False),   # wrong half-court (left instead of right)
        (-1.10, -1.97, "right", False),  # short of front service line (|Z| < 1.98)
        (-1.10, -1.50, "right", False),  # clearly short serve fault
        (-2.65, -3.00, "right", False),  # out wide
        (-1.10, -6.75, "right", False),  # out long
        # Left court (odd score): X in [0.0, +2.59]
        (1.10, -2.50, "left", True),
        (2.59, -6.70, "left", True),     # line is IN
        (0.0, -1.98, "left", True),      # line is IN
        (-0.50, -2.50, "left", False),   # wrong half-court
        (1.10, -1.90, "left", False),    # short serve fault
    ],
)
def test_diagonal_serve_box_and_short_serve_fault(
    tx: float,
    tz: float,
    court: str,
    expected: bool,
) -> None:
    """Validate diagonal service boxes, line-is-in, and short serve fault (|Z|<1.98)."""
    assert rules.is_legal_serve_landing(tx, tz, server_side=1, service_court=court) is expected
