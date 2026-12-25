"""Python SDK for 1v1 Singles Badminton AI bots.

All coordinates passed to and returned from bots follow the normalized
side-agnostic Three.js right-handed Y-up coordinate system (meters):
  - Own half: Z > 0, facing -Z, right is +X, left is -X
  - Opponent half: Z < 0, facing +Z
  - Vertical axis: +Y up, ground at Y = 0
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
from typing import Optional

# Player state integer codes matching replay.schema.json
STATE_IDLE = 0
STATE_MOVE = 1
STATE_SWING = 2
STATE_RECOVERY = 3
STATE_SERVE_READY = 4

# Racket face tilt (degrees) in the normalized player frame:
#   0 = square face, + = open/lofted face (higher arc, slower),
#   - = closed/descending face (flatter, faster).
# Side normalization is a 180-degree yaw, so the sign is side-invariant.
FACE_ANGLE_MIN_DEG: float = -45.0
FACE_ANGLE_MAX_DEG: float = 45.0


class ShotType(str, Enum):
    """Supported badminton shot types."""

    CLEAR = "CLEAR"
    DROP = "DROP"
    SMASH = "SMASH"
    DRIVE = "DRIVE"
    NET = "NET"
    LOB = "LOB"
    SERVE_SHORT = "SERVE_SHORT"
    SERVE_LONG = "SERVE_LONG"


class ActionType(str, Enum):
    """High-level bot action kinds."""

    STAY = "STAY"
    MOVE_TO = "MOVE_TO"
    HIT = "HIT"


@dataclass(frozen=True)
class PlayerObs:
    """Observed state of a single player (normalized coordinates)."""

    x: float
    z: float
    vx: float
    vz: float
    yaw: float
    stamina: float
    state: int
    recovery_left: float


@dataclass(frozen=True)
class ShuttleObs:
    """Observed state of the shuttlecock (normalized coordinates)."""

    x: float
    y: float
    z: float
    vx: float
    vy: float
    vz: float


@dataclass(frozen=True)
class Observation:
    """Per-frame (60 Hz) side-agnostic observation delivered to bots."""

    time: float
    dt: float
    phase: str  # "SERVE" | "RALLY" | "POINT_OVER"
    is_my_serve: bool
    service_court: str  # "right" | "left"
    my_score: int
    opp_score: int
    my_games: int
    opp_games: int
    rally_shots: int
    me: PlayerObs
    opponent: PlayerObs
    shuttle: ShuttleObs
    can_hit: bool


@dataclass(frozen=True)
class Action:
    """High-level action command returned by a bot on each 60 Hz frame."""

    kind: ActionType
    target_x: float = 0.0
    target_z: float = 0.0
    shot_type: Optional[ShotType] = None
    face_angle: float = 0.0
    target_apex_m: Optional[float] = None

    def __post_init__(self) -> None:
        fa = float(self.face_angle)
        if not math.isfinite(fa):
            raise ValueError(f"face_angle must be finite, got {self.face_angle}")
        clamped = min(FACE_ANGLE_MAX_DEG, max(FACE_ANGLE_MIN_DEG, fa))
        object.__setattr__(self, "face_angle", clamped)
        if self.target_apex_m is not None:
            apex = float(self.target_apex_m)
            if not math.isfinite(apex) or apex <= 0.0:
                raise ValueError(
                    f"target_apex_m must be a finite positive height, got {self.target_apex_m}"
                )
            object.__setattr__(self, "target_apex_m", apex)

    @classmethod
    def stay(cls) -> "Action":
        """Brake to a stop and hold position (slow stamina regen when slow)."""
        return cls(kind=ActionType.STAY)

    @classmethod
    def move_to(cls, target_x: float, target_z: float) -> "Action":
        """Move toward normalized ground point (target_x, target_z)."""
        tx = float(target_x)
        tz = float(target_z)
        if not (math.isfinite(tx) and math.isfinite(tz)):
            raise ValueError(f"move_to target must be finite, got ({target_x}, {target_z})")
        return cls(kind=ActionType.MOVE_TO, target_x=tx, target_z=tz)

    @classmethod
    def hit(
        cls,
        shot_type: ShotType | str,
        target_x: float,
        target_z: float,
        face_angle: float = 0.0,
        target_apex_m: Optional[float] = None,
    ) -> "Action":
        """Hit the shuttlecock with shot_type aiming at (target_x, target_z).

        target_x is lateral (X), target_z is longitudinal (Z, negative for opponent half).
        face_angle is the racket face loft in degrees, clamped to [-45, 45]:
          0  = square face (neutral, default legacy behavior)
          >0 = open/lofted face (higher arc & net clearance, slower arrival)
          <0 = closed/descending face (flatter & faster arrival, tighter net margin)
        target_apex_m optionally requests a specific trajectory apex height (meters,
        measured from the ground). None keeps the legacy fixed-angle behavior.
        """
        st = shot_type if isinstance(shot_type, ShotType) else ShotType(str(shot_type))
        tx = float(target_x)
        tz = float(target_z)
        if not (math.isfinite(tx) and math.isfinite(tz)):
            raise ValueError(f"hit target must be finite, got ({target_x}, {target_z})")
        fa = float(face_angle)
        if not math.isfinite(fa):
            raise ValueError(f"face_angle must be finite, got {face_angle}")
        fa = min(FACE_ANGLE_MAX_DEG, max(FACE_ANGLE_MIN_DEG, fa))
        apex_val: Optional[float] = None
        if target_apex_m is not None:
            apex_val = float(target_apex_m)
            if not math.isfinite(apex_val) or apex_val <= 0.0:
                raise ValueError(
                    f"target_apex_m must be a finite positive height, got {target_apex_m}"
                )
        return cls(
            kind=ActionType.HIT,
            target_x=tx,
            target_z=tz,
            shot_type=st,
            face_angle=fa,
            target_apex_m=apex_val,
        )


class BaseBot:
    """Base class for all badminton AI bots.

    Subclasses should implement `act(self, obs: Observation) -> Action`.
    `decide(obs)` is supported as a compatibility alias for `act(obs)`.
    """

    name: str = "UnnamedBot"

    def on_match_start(self, seed: int, best_of: int) -> None:
        """Optional lifecycle hook called once before the match starts."""

    def on_rally_start(self, obs: Observation) -> None:
        """Optional lifecycle hook called once before each rally serve."""

    def act(self, obs: Observation) -> Action:
        """Compute one action per 1/60 s frame. Should finish within 10 ms."""
        # If subclass overrode decide() instead of act(), dispatch to decide()
        if type(self).decide is not BaseBot.decide:
            return self.decide(obs)
        raise NotImplementedError("Bot must implement act(obs) or decide(obs).")

    def decide(self, obs: Observation) -> Action:
        """Compatibility alias forwarding to `act(obs)`."""
        return self.act(obs)


# Export Strategy alias per engine contract
Strategy = BaseBot
