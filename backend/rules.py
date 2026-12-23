"""BWF 21-point singles match state machine and fault/bounds referee.

Strictly implements SPEC.md Section 6.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from backend.physics import (
    COURT_HALF_LENGTH,
    COURT_SINGLES_HALF_WIDTH,
    SHORT_SERVICE_LINE_Z,
)

# Epsilon tolerance so exact boundary lines are judged IN ("压线界内").
LINE_EPS: float = 1e-6


def is_singles_in_bounds(x: float, z: float, eps: float = LINE_EPS) -> bool:
    """True if ground point (x, z) is inside or on the BWF singles lines."""
    return (
        abs(x) <= COURT_SINGLES_HALF_WIDTH + eps
        and abs(z) <= COURT_HALF_LENGTH + eps
    )


def get_service_court(score: int) -> str:
    """Even score -> 'right', odd score -> 'left' (SPEC.md §6.2)."""
    return "right" if (score % 2 == 0) else "left"


def get_serve_positions(server_side: int, service_court: str) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    """Return world (server_xz, receiver_xz) for the active serve court (SPEC.md §6.2)."""
    if service_court == "right":
        snx, snz = 0.85, 2.35
        rnx, rnz = -1.15, -3.60
    else:
        snx, snz = -0.85, 2.35
        rnx, rnz = 1.15, -3.60
    return (
        (server_side * snx, server_side * snz),
        (server_side * rnx, server_side * rnz),
    )


def is_legal_serve_landing(
    x: float,
    z: float,
    server_side: int,
    service_court: str,
    eps: float = LINE_EPS,
) -> bool:
    """Check if serve landing (world x, z) is in the legal diagonal service box."""
    # Convert to server's normalized frame (server at Z > 0, target box at Z < 0)
    nx = server_side * x
    nz = server_side * z

    if nz > -SHORT_SERVICE_LINE_Z + eps or nz < -COURT_HALF_LENGTH - eps:
        return False

    if service_court == "right":
        # Opponent right service court in normalized frame: X in [-2.59, 0.0]
        return (-COURT_SINGLES_HALF_WIDTH - eps) <= nx <= (0.0 + eps)
    # Opponent left service court in normalized frame: X in [0.0, +2.59]
    return (0.0 - eps) <= nx <= (COURT_SINGLES_HALF_WIDTH + eps)


def is_game_won(s0: int, s1: int) -> Optional[int]:
    """Return winning player id (0 or 1) if game is complete, else None.

    BWF rules: first to 21 leading by 2; capped at 30 on 29-all.
    """
    if (s0 >= 21 and s0 - s1 >= 2) or s0 >= 30:
        return 0
    if (s1 >= 21 and s1 - s0 >= 2) or s1 >= 30:
        return 1
    return None


@dataclass
class MatchRules:
    """Stateful BWF singles referee managing games, points, serves, and side switches."""

    best_of: int = 1
    player_sides: List[int] = field(default_factory=lambda: [1, -1])
    games: List[int] = field(default_factory=lambda: [0, 0])
    scores: List[int] = field(default_factory=lambda: [0, 0])
    points_per_game: List[List[int]] = field(default_factory=list)
    game_index: int = 0
    server: int = 0
    deciding_mid_switched: bool = False
    match_over: bool = False
    winner: Optional[int] = None

    def __post_init__(self) -> None:
        if self.best_of not in (1, 3):
            raise ValueError(f"best_of must be 1 or 3, got {self.best_of}")

    @property
    def games_to_win(self) -> int:
        return (self.best_of // 2) + 1

    @property
    def current_service_court(self) -> str:
        return get_service_court(self.scores[self.server])

    def current_serve_positions(self) -> Tuple[Tuple[float, float], Tuple[float, float]]:
        server_side = self.player_sides[self.server]
        return get_serve_positions(server_side, self.current_service_court)

    def switch_sides(self) -> List[int]:
        self.player_sides = [-self.player_sides[0], -self.player_sides[1]]
        return list(self.player_sides)

    def award_point(
        self,
        scorer: int,
        reason: str,
        rally_shots: int,
        landing_pos: Optional[Tuple[float, float, float]],
        frame: int,
        time_sec: float,
    ) -> Tuple[List[dict], bool]:
        """Award a point and emit compliant replay events.

        Returns (events, new_game_started).
        """
        if self.match_over:
            return ([], False)

        events: List[dict] = []
        self.scores[scorer] += 1
        self.server = scorer

        lp: Optional[List[float]] = None
        if landing_pos is not None:
            lp = [round(landing_pos[0], 4), round(max(0.0, landing_pos[1]), 4), round(landing_pos[2], 4)]

        events.append(
            {
                "frame": int(frame),
                "time": round(time_sec, 4),
                "type": "point",
                "scorer": int(scorer),
                "reason": reason,
                "score": [int(self.scores[0]), int(self.scores[1])],
                "game_index": int(self.game_index),
                "rally_shots": int(max(1, rally_shots)),
                "landing_pos": lp,
            }
        )

        # Deciding game (game 3, index 2) mid-game side switch at 11 points
        if (
            self.best_of == 3
            and self.game_index == 2
            and not self.deciding_mid_switched
            and max(self.scores[0], self.scores[1]) == 11
        ):
            self.deciding_mid_switched = True
            new_sides = self.switch_sides()
            events.append(
                {
                    "frame": int(frame),
                    "time": round(time_sec, 4),
                    "type": "side_switch",
                    "player_sides": new_sides,
                    "reason": "deciding_game_mid",
                }
            )

        game_winner = is_game_won(self.scores[0], self.scores[1])
        new_game_started = False
        if game_winner is not None:
            self.games[game_winner] += 1
            final_game_score = [int(self.scores[0]), int(self.scores[1])]
            self.points_per_game.append(final_game_score)
            events.append(
                {
                    "frame": int(frame),
                    "time": round(time_sec, 4),
                    "type": "game_end",
                    "game_index": int(self.game_index),
                    "game_winner": int(game_winner),
                    "score": final_game_score,
                    "games_score": [int(self.games[0]), int(self.games[1])],
                }
            )

            if self.games[game_winner] >= self.games_to_win:
                self.match_over = True
                self.winner = game_winner
                events.append(
                    {
                        "frame": int(frame),
                        "time": round(time_sec, 4),
                        "type": "match_end",
                        "winner": int(game_winner),
                        "games_score": [int(self.games[0]), int(self.games[1])],
                    }
                )
            else:
                # Start next game after game interval side switch
                self.game_index += 1
                self.scores = [0, 0]
                self.server = game_winner
                new_sides = self.switch_sides()
                events.append(
                    {
                        "frame": int(frame),
                        "time": round(time_sec, 4),
                        "type": "side_switch",
                        "player_sides": new_sides,
                        "reason": "game_interval",
                    }
                )
                new_game_started = True

        return (events, new_game_started)

    def final_score_dict(self) -> dict:
        return {
            "games": [int(self.games[0]), int(self.games[1])],
            "points_per_game": [list(g) for g in self.points_per_game],
        }
