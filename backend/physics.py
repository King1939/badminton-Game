"""120 Hz RK4 aerodynamic physics engine, shooting solver, and player dynamics.

Strictly implements SPEC.md Sections 2, 4, and 5 using pure Python stdlib.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import random
from typing import Optional, Tuple

from backend.sdk import (
    FACE_ANGLE_MAX_DEG,
    FACE_ANGLE_MIN_DEG,
    ShotType,
    STATE_IDLE,
    STATE_MOVE,
    STATE_RECOVERY,
    STATE_SERVE_READY,
    STATE_SWING,
)

# ---------------------------------------------------------------------------
# Physical & BWF court constants (SPEC.md §2, §4, §5)
# ---------------------------------------------------------------------------
DT: float = 1.0 / 120.0
REPLAY_FPS: int = 60
STEPS_PER_FRAME: int = 2
DECISION_DT: float = 1.0 / REPLAY_FPS

GRAVITY: float = 9.81
DRAG_K: float = 0.21
TERMINAL_VELOCITY: float = math.sqrt(GRAVITY / DRAG_K)

COURT_HALF_LENGTH: float = 6.70
COURT_SINGLES_HALF_WIDTH: float = 2.59
COURT_DOUBLES_HALF_WIDTH: float = 3.05
SHORT_SERVICE_LINE_Z: float = 1.98
DOUBLES_LONG_SERVICE_LINE_Z: float = 5.94
NET_CENTER_Y: float = 1.524
NET_POST_Y: float = 1.550
NET_HEIGHT_DROP: float = 0.76
SERVE_HEIGHT_Y: float = 1.10

# Player dynamics constants (SPEC.md §5)
V_MOVE_BASE: float = 5.6
A_ACCEL: float = 18.0
A_BRAKE: float = 22.0
PLAYER_MAX_X: float = 3.60
# Players may not stand directly under the net: keeps bodies and reach envelopes
# physically separated from the net plane so both sides cannot volley on top of it.
PLAYER_MIN_Z: float = 0.75
PLAYER_MAX_Z: float = 7.60
# Net-front no-hit dead zone: the shuttle must travel at least this far past the
# net plane (into the hitter's own half) before it may be returned. This prevents
# unphysical 1-frame exchanges on the net tape while still allowing tight net play.
HIT_ZONE_MIN_Z: float = 0.35

STAMINA_MAX: float = 100.0
STAMINA_RALLY_RECOVERY: float = 22.0
STAMINA_IDLE_REGEN: float = 2.0
STAMINA_SPRINT_THRESHOLD: float = 2.5
STAMINA_SPRINT_COEFF: float = 1.8
STAMINA_BRAKE_THRESHOLD: float = 2.0
STAMINA_BRAKE_RATE: float = 3.0

REACH_HORIZ_RADIUS: float = 1.05
REACH_SWEET_RADIUS: float = 0.75
REACH_Y_MIN: float = 0.20
REACH_Y_MAX: float = 2.75
REACH_SWEET_Y_MIN: float = 0.85
REACH_SWEET_Y_MAX: float = 2.35

# Minimum visual-reaction / racket-readiness delay after the last contact before
# the next return may be played (elite simple visual reaction is about 0.20 s).
# Prevents superhuman point-blank counter-hits a few milliseconds after a shot.
REACTION_TIME: float = 0.24

WHIFF_RECOVERY_TIME: float = 0.28
SWING_PHASE_DURATION: float = 0.14
SWING_SPEED_FACTOR: float = 0.08
RECOVERY_SPEED_FACTOR: float = 0.24
MAX_RALLY_SHOTS: int = 200

# Smash windup & contact-height power curve:
# Smashes require an explicit preparation/windup window before contact and
# lose power when struck rushed or from lower/mid-height contact points.
SMASH_WINDUP_TIME: float = 0.10
SMASH_WINDUP_MIN_RATIO: float = 0.45
SMASH_WINDUP_SPEED_FLOOR: float = 0.72
SMASH_WINDUP_NOISE_COEFF: float = 0.25
SMASH_MIN_NET_MARGIN: float = 0.25
SMASH_FULL_POWER_Y: float = 2.50
SMASH_LOW_HEIGHT_SPEED_FLOOR: float = 0.68

# Racket face-angle physics (face_angle in degrees, + = open/lofted, - = closed/flat).
# Clearance-mode shots steer their net crossing margin toward the target clearance.
FACE_OPEN_CLEARANCE_GAIN_M: float = 0.42  # extra net clearance at +45 deg
FACE_CLOSED_CLEARANCE_RATE: float = 0.85  # fraction of margin removed at -45 deg
FACE_CLEARANCE_FLOOR_M: float = 0.03  # closed face stays just above the net tape
# Fixed-angle shots (CLEAR/LOB/SERVE_LONG) tilt their launch elevation directly.
FACE_FIXED_ANGLE_GAIN_DEG: float = 10.0  # elevation bias at +/-45 deg
FACE_FIXED_CLEARANCE_FLOOR_M: float = 0.50  # closed fixed shots still stay safely over the net
# Off-square contact is less forgiving: landing sigma grows with |face_angle|.
FACE_NOISE_COEFF: float = 0.30  # extra sigma at |face_angle| = 45 deg

# Target-apex CLEAR solving: when a bot requests a specific apex height, search
# the launch elevation that peaks near it while keeping a safe margin over the net.
APEX_MIN_NET_CLEARANCE_M: float = 0.50
APEX_LANDING_TOL_M: float = 0.15
APEX_ANGLE_SCAN_STEPS: int = 6
APEX_ANGLE_REFINE_STEPS: int = 10
APEX_ANGLE_MIN_FLOOR_DEG: float = 5.0


@dataclass(frozen=True)
class ShotSpec:
    """Aerodynamic and gameplay parameters for a shot type (SPEC.md §4.4)."""

    mode: str  # "fixed" | "clearance"
    default_angle_deg: float  # used for fixed mode
    min_net_clearance: float  # target dy_net (clearance) or min height above net (fixed)
    v_max: float
    stamina_cost: float
    recovery_time: float
    sigma_base: float
    angle_min_deg: float
    angle_max_deg: float
    serve_only: bool = False


SHOT_SPECS: dict[ShotType, ShotSpec] = {
    ShotType.CLEAR: ShotSpec(
        mode="fixed",
        default_angle_deg=45.0,
        min_net_clearance=1.80,
        v_max=65.0,
        stamina_cost=5.0,
        recovery_time=0.40,
        sigma_base=0.16,
        angle_min_deg=35.0,
        angle_max_deg=78.0,
    ),
    ShotType.DROP: ShotSpec(
        mode="clearance",
        default_angle_deg=12.0,
        min_net_clearance=0.20,
        v_max=45.0,
        stamina_cost=3.0,
        recovery_time=0.32,
        sigma_base=0.12,
        angle_min_deg=-15.0,
        angle_max_deg=55.0,
    ),
    ShotType.SMASH: ShotSpec(
        mode="clearance",
        default_angle_deg=-8.0,
        min_net_clearance=0.15,
        v_max=72.0,
        stamina_cost=8.0,
        recovery_time=0.50,
        sigma_base=0.22,
        angle_min_deg=-40.0,
        angle_max_deg=25.0,
    ),
    ShotType.DRIVE: ShotSpec(
        mode="clearance",
        default_angle_deg=4.0,
        min_net_clearance=0.18,
        v_max=70.0,
        stamina_cost=4.0,
        recovery_time=0.38,
        sigma_base=0.18,
        angle_min_deg=-25.0,
        angle_max_deg=40.0,
    ),
    ShotType.NET: ShotSpec(
        mode="clearance",
        default_angle_deg=30.0,
        min_net_clearance=0.10,
        v_max=30.0,
        stamina_cost=2.0,
        recovery_time=0.34,
        sigma_base=0.08,
        angle_min_deg=-10.0,
        angle_max_deg=75.0,
    ),
    ShotType.LOB: ShotSpec(
        mode="fixed",
        default_angle_deg=55.0,
        min_net_clearance=2.00,
        v_max=62.0,
        stamina_cost=4.5,
        recovery_time=0.40,
        sigma_base=0.16,
        angle_min_deg=45.0,
        angle_max_deg=80.0,
    ),
    ShotType.SERVE_SHORT: ShotSpec(
        mode="clearance",
        default_angle_deg=25.0,
        min_net_clearance=0.12,
        v_max=35.0,
        stamina_cost=1.0,
        recovery_time=0.26,
        sigma_base=0.08,
        angle_min_deg=5.0,
        angle_max_deg=65.0,
        serve_only=True,
    ),
    ShotType.SERVE_LONG: ShotSpec(
        mode="fixed",
        default_angle_deg=52.0,
        min_net_clearance=1.80,
        v_max=60.0,
        stamina_cost=2.5,
        recovery_time=0.32,
        sigma_base=0.16,
        angle_min_deg=45.0,
        angle_max_deg=80.0,
        serve_only=True,
    ),
}


@dataclass
class ShotSolution:
    """Output of the RK4 numerical shooting solver."""

    shot_type: ShotType  # effective shot type (may downgrade SMASH -> DRIVE)
    vx: float
    vy: float
    vz: float
    speed: float
    target_x: float  # actual noisy target X
    target_z: float  # actual noisy target Z
    intended_x: float
    intended_z: float
    is_mishit: bool
    stamina_cost: float
    recovery_time: float
    angle_deg: float
    landing_dist: float
    net_cross_y: Optional[float]
    face_angle: float = 0.0
    apex_y: Optional[float] = None
    target_apex_m: Optional[float] = None


@dataclass
class PlayerState:
    """Mutable world-space physical state of a player."""

    player_id: int
    x: float
    z: float
    vx: float = 0.0
    vz: float = 0.0
    yaw: float = 0.0
    stamina: float = STAMINA_MAX
    state: int = STATE_SERVE_READY
    recovery_left: float = 0.0
    recovery_total: float = 0.0
    windup_left: float = 0.0
    windup_total: float = 0.0
    swing_progress: float = 0.0

    def start_windup(self, windup_time: float) -> None:
        self.windup_total = max(windup_time, DT)
        self.windup_left = self.windup_total
        self.state = STATE_SWING
        self.swing_progress = 0.0

    def trigger_swing(self, recovery_time: float) -> None:
        self.windup_left = 0.0
        self.windup_total = 0.0
        self.recovery_total = max(recovery_time, 0.05)
        self.recovery_left = self.recovery_total
        self.state = STATE_SWING
        self.swing_progress = 0.0

    def reset_for_serve(self, x: float, z: float, side: int) -> None:
        self.x = x
        self.z = z
        self.vx = 0.0
        self.vz = 0.0
        # Side +1 faces -Z (yaw=pi), Side -1 faces +Z (yaw=0)
        self.yaw = math.pi if side > 0 else 0.0
        self.state = STATE_SERVE_READY
        self.recovery_left = 0.0
        self.recovery_total = 0.0
        self.windup_left = 0.0
        self.windup_total = 0.0
        self.swing_progress = 0.0


@dataclass
class ShuttleState:
    """Mutable world-space physical state of the shuttlecock."""

    x: float = 0.0
    y: float = SERVE_HEIGHT_Y
    z: float = 0.0
    vx: float = 0.0
    vy: float = 0.0
    vz: float = 0.0

    def pos(self) -> Tuple[float, float, float]:
        return (self.x, self.y, self.z)

    def vel(self) -> Tuple[float, float, float]:
        return (self.vx, self.vy, self.vz)


def physics_meta_dict() -> dict:
    """Return meta.physics object conforming strictly to replay.schema.json."""
    return {
        "dt": round(DT, 10),
        "replay_fps": REPLAY_FPS,
        "gravity": GRAVITY,
        "drag_k": DRAG_K,
        "net_center_y": NET_CENTER_Y,
        "net_post_y": NET_POST_Y,
        "court_half_length": COURT_HALF_LENGTH,
        "court_singles_half_width": COURT_SINGLES_HALF_WIDTH,
        "court_doubles_half_width": COURT_DOUBLES_HALF_WIDTH,
        "short_service_line_z": SHORT_SERVICE_LINE_Z,
        "doubles_long_service_line_z": DOUBLES_LONG_SERVICE_LINE_Z,
    }


def net_height_at(x: float) -> float:
    """Parabolic BWF net top height at lateral coordinate x (SPEC.md §2.2)."""
    ratio = x / COURT_DOUBLES_HALF_WIDTH
    return NET_CENTER_Y + (NET_POST_Y - NET_CENTER_Y) * (ratio * ratio)


def clamp(value: float, lo: float, hi: float) -> float:
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


def wrap_angle_pi(angle: float) -> float:
    """Wrap angle in radians to (-pi, pi]."""
    a = (angle + math.pi) % (2.0 * math.pi) - math.pi
    if a <= -math.pi:
        a += 2.0 * math.pi
    return a


def effective_move_speed(stamina: float) -> float:
    """Effective max move speed with low-stamina penalty (SPEC.md §5.2)."""
    s = clamp(stamina / STAMINA_MAX, 0.0, 1.0)
    if s >= 0.5:
        return V_MOVE_BASE
    return V_MOVE_BASE * (0.65 + 0.70 * s)


def effective_shot_vmax(shot_type: ShotType, stamina: float, is_mishit: bool = False) -> float:
    """Effective max launch speed with stamina and mishit penalties (SPEC.md §5.2, §5.4)."""
    spec = SHOT_SPECS[shot_type]
    s = clamp(stamina / STAMINA_MAX, 0.0, 1.0)
    vmax = spec.v_max * (0.75 + 0.25 * math.sqrt(s))
    if is_mishit:
        vmax *= 0.90
    return vmax


def shuttle_accel(vx: float, vy: float, vz: float) -> Tuple[float, float, float]:
    """Aerodynamic acceleration a(v) = (0, -g, 0) - k * |v| * v."""
    speed = math.sqrt(vx * vx + vy * vy + vz * vz)
    drag = DRAG_K * speed
    return (-drag * vx, -GRAVITY - drag * vy, -drag * vz)


def rk4_step_3d(
    x: float,
    y: float,
    z: float,
    vx: float,
    vy: float,
    vz: float,
    dt: float = DT,
) -> Tuple[float, float, float, float, float, float]:
    """Advance 3D shuttlecock state by one RK4 step."""
    half = 0.5 * dt

    k1_ax, k1_ay, k1_az = shuttle_accel(vx, vy, vz)
    k1_px, k1_py, k1_pz = vx, vy, vz

    v2x = vx + half * k1_ax
    v2y = vy + half * k1_ay
    v2z = vz + half * k1_az
    k2_ax, k2_ay, k2_az = shuttle_accel(v2x, v2y, v2z)
    k2_px, k2_py, k2_pz = v2x, v2y, v2z

    v3x = vx + half * k2_ax
    v3y = vy + half * k2_ay
    v3z = vz + half * k2_az
    k3_ax, k3_ay, k3_az = shuttle_accel(v3x, v3y, v3z)
    k3_px, k3_py, k3_pz = v3x, v3y, v3z

    v4x = vx + dt * k3_ax
    v4y = vy + dt * k3_ay
    v4z = vz + dt * k3_az
    k4_ax, k4_ay, k4_az = shuttle_accel(v4x, v4y, v4z)
    k4_px, k4_py, k4_pz = v4x, v4y, v4z

    sixth = dt / 6.0
    nx = x + sixth * (k1_px + 2.0 * k2_px + 2.0 * k3_px + k4_px)
    ny = y + sixth * (k1_py + 2.0 * k2_py + 2.0 * k3_py + k4_py)
    nz = z + sixth * (k1_pz + 2.0 * k2_pz + 2.0 * k3_pz + k4_pz)

    nvx = vx + sixth * (k1_ax + 2.0 * k2_ax + 2.0 * k3_ax + k4_ax)
    nvy = vy + sixth * (k1_ay + 2.0 * k2_ay + 2.0 * k3_ay + k4_ay)
    nvz = vz + sixth * (k1_az + 2.0 * k2_az + 2.0 * k3_az + k4_az)
    return (nx, ny, nz, nvx, nvy, nvz)


def simulate_landing_dist(
    y0: float,
    v0: float,
    theta_rad: float,
    d_net: Optional[float] = None,
    dt: float = DT,
    max_steps: int = 1200,
) -> Tuple[float, Optional[float], float]:
    """2D vertical-plane RK4 simulation matching the 3D integrator exactly.

    Returns (landing_horizontal_dist, height_at_d_net_or_None, peak_height).
    """
    d = 0.0
    y = y0
    peak_y = y0
    vd = v0 * math.cos(theta_rad)
    vy = v0 * math.sin(theta_rad)
    half = 0.5 * dt
    sixth = dt / 6.0
    drag_k = DRAG_K
    grav = GRAVITY
    sqrt = math.sqrt
    y_cross: Optional[float] = None

    if d_net is not None and d_net <= 0.0:
        y_cross = y0

    for _ in range(max_steps):
        prev_d = d
        prev_y = y

        s1 = sqrt(vd * vd + vy * vy)
        k1_ad = -drag_k * s1 * vd
        k1_ay = -grav - drag_k * s1 * vy

        v2d = vd + half * k1_ad
        v2y = vy + half * k1_ay
        s2 = sqrt(v2d * v2d + v2y * v2y)
        k2_ad = -drag_k * s2 * v2d
        k2_ay = -grav - drag_k * s2 * v2y

        v3d = vd + half * k2_ad
        v3y = vy + half * k2_ay
        s3 = sqrt(v3d * v3d + v3y * v3y)
        k3_ad = -drag_k * s3 * v3d
        k3_ay = -grav - drag_k * s3 * v3y

        v4d = vd + dt * k3_ad
        v4y = vy + dt * k3_ay
        s4 = sqrt(v4d * v4d + v4y * v4y)
        k4_ad = -drag_k * s4 * v4d
        k4_ay = -grav - drag_k * s4 * v4y

        d += sixth * (vd + 2.0 * (v2d + v3d) + v4d)
        y += sixth * (vy + 2.0 * (v2y + v3y) + v4y)
        vd += sixth * (k1_ad + 2.0 * (k2_ad + k3_ad) + k4_ad)
        vy += sixth * (k1_ay + 2.0 * (k2_ay + k3_ay) + k4_ay)
        if y > peak_y:
            peak_y = y

        if y_cross is None and d_net is not None and prev_d <= d_net <= d:
            span = d - prev_d
            tau = (d_net - prev_d) / span if span > 1e-12 else 0.0
            y_cross = prev_y + tau * (y - prev_y)

        if y <= 0.0:
            dy = prev_y - y
            tau = prev_y / dy if dy > 1e-12 else 0.0
            d_land = prev_d + tau * (d - prev_d)
            if y_cross is None and d_net is not None and prev_d <= d_net <= d_land:
                span = d - prev_d
                t_net = (d_net - prev_d) / span if span > 1e-12 else 0.0
                y_cross = prev_y + t_net * (y - prev_y)
            return (d_land, y_cross, peak_y)

    return (d, y_cross, peak_y)


def _bisect_speed_for_angle(
    y0: float,
    target_dist: float,
    theta_rad: float,
    v_max: float,
    d_net: Optional[float],
    v_min: float = 0.5,
    max_iter: int = 24,
    tol: float = 0.01,
) -> Tuple[float, float, Optional[float], float, bool]:
    """Bisect launch speed v0 in [v_min, v_max] to land at target_dist.

    Returns (v0, landing_dist, y_cross, peak_y, reached_target).
    """
    d_low, y_low, peak_low = simulate_landing_dist(y0, v_min, theta_rad, d_net)
    if d_low >= target_dist:
        return (v_min, d_low, y_low, peak_low, abs(d_low - target_dist) <= 0.15)

    d_high, y_high, peak_high = simulate_landing_dist(y0, v_max, theta_rad, d_net)
    if d_high < target_dist:
        return (v_max, d_high, y_high, peak_high, False)

    lo = v_min
    hi = v_max
    best_v = v_max
    best_d = d_high
    best_y = y_high
    best_peak = peak_high
    best_err = abs(d_high - target_dist)

    for _ in range(max_iter):
        mid = 0.5 * (lo + hi)
        d_mid, y_mid, peak_mid = simulate_landing_dist(y0, mid, theta_rad, d_net)
        err = abs(d_mid - target_dist)
        if err < best_err:
            best_v = mid
            best_d = d_mid
            best_y = y_mid
            best_peak = peak_mid
            best_err = err
        if err < tol:
            return (mid, d_mid, y_mid, peak_mid, True)
        if d_mid < target_dist:
            lo = mid
        else:
            hi = mid

    return (best_v, best_d, best_y, best_peak, best_err <= 0.15)


def _solve_fixed_target_apex(
    y0: float,
    target_dist: float,
    target_apex: float,
    spec: ShotSpec,
    v_max: float,
    d_net: Optional[float],
    y_net_ref: float,
    crosses_net: bool,
) -> Tuple[float, float, float, Optional[float], float]:
    """Search launch elevation so the trajectory peaks near target_apex.

    For a fixed landing distance the apex grows monotonically with launch angle,
    so a coarse angle scan brackets the target and bisection refines it. Every
    candidate must land within APEX_LANDING_TOL_M and clear the net safely.

    Returns (angle_deg, v0, landing_dist, y_cross, peak_y).
    """
    # Mid-high clears need much flatter launch angles than the legacy fixed-angle
    # CLEAR baseline, so the apex search may go below spec.angle_min_deg.
    a_min = min(spec.angle_min_deg, APEX_ANGLE_MIN_FLOOR_DEG)
    a_max = spec.angle_max_deg
    net_floor = y_net_ref + min(spec.min_net_clearance, APEX_MIN_NET_CLEARANCE_M)

    def score(
        d_land: float,
        y_cross: Optional[float],
        peak: float,
        reached: bool,
    ) -> float:
        land_err = abs(d_land - target_dist)
        total = abs(peak - target_apex) + land_err * 2.0
        if not reached or land_err > APEX_LANDING_TOL_M:
            total += 50.0 + land_err * 10.0
        if crosses_net and (y_cross is None or y_cross < net_floor):
            short = net_floor - (y_cross if y_cross is not None else -10.0)
            total += 100.0 + short * 10.0
        return total

    def is_feasible(d_land: float, y_cross: Optional[float], reached: bool) -> bool:
        if not reached or abs(d_land - target_dist) > APEX_LANDING_TOL_M:
            return False
        if crosses_net and (y_cross is None or y_cross < net_floor):
            return False
        return True

    best: Optional[Tuple[float, float, float, float, Optional[float], float]] = None
    samples: list[Tuple[float, float, float, Optional[float], float, bool]] = []
    bracket: Optional[Tuple[float, float]] = None
    prev_feasible: Optional[Tuple[float, float]] = None

    for i in range(APEX_ANGLE_SCAN_STEPS + 1):
        deg = a_min + (a_max - a_min) * (i / APEX_ANGLE_SCAN_STEPS)
        v0, d_land, y_cross, peak, reached = _bisect_speed_for_angle(
            y0, target_dist, math.radians(deg), v_max, d_net, max_iter=14, tol=0.02
        )
        samples.append((deg, v0, d_land, y_cross, peak, reached))
        if is_feasible(d_land, y_cross, reached):
            s = score(d_land, y_cross, peak, reached)
            if best is None or s < best[0]:
                best = (s, deg, v0, d_land, y_cross, peak)
            if (
                prev_feasible is not None
                and (prev_feasible[1] - target_apex) * (peak - target_apex) <= 0.0
            ):
                bracket = (prev_feasible[0], deg)
                break
            prev_feasible = (deg, peak)
        else:
            prev_feasible = None

    if bracket is not None:
        lo_deg, hi_deg = bracket
        for _ in range(APEX_ANGLE_REFINE_STEPS):
            mid_deg = 0.5 * (lo_deg + hi_deg)
            v0, d_land, y_cross, peak, reached = _bisect_speed_for_angle(
                y0, target_dist, math.radians(mid_deg), v_max, d_net, max_iter=18, tol=0.01
            )
            if is_feasible(d_land, y_cross, reached):
                s = score(d_land, y_cross, peak, reached)
                if best is None or s < best[0]:
                    best = (s, mid_deg, v0, d_land, y_cross, peak)
                if abs(peak - target_apex) <= 0.015:
                    break
                if peak < target_apex:
                    lo_deg = mid_deg
                else:
                    hi_deg = mid_deg
            else:
                if peak < target_apex:
                    lo_deg = mid_deg
                else:
                    hi_deg = mid_deg

    if best is None:
        fallback = min(
            samples,
            key=lambda item: score(item[2], item[3], item[4], item[5]),
        )
        deg, v0, d_land, y_cross, peak, _reached = fallback
        return (deg, v0, d_land, y_cross, peak)

    _, deg, v0, d_land, y_cross, peak = best
    return (deg, v0, d_land, y_cross, peak)


def compute_hit_deviations(
    reach_dist: float,
    hit_y: float,
    stamina: float,
) -> Tuple[float, float, bool]:
    """Compute (delta_reach, delta_height, is_mishit) per SPEC.md §5.4."""
    delta_reach = clamp(
        (reach_dist - REACH_SWEET_RADIUS) / (REACH_HORIZ_RADIUS - REACH_SWEET_RADIUS),
        0.0,
        1.0,
    )
    if REACH_SWEET_Y_MIN <= hit_y <= REACH_SWEET_Y_MAX:
        delta_height = 0.0
    elif hit_y < REACH_SWEET_Y_MIN:
        delta_height = clamp(
            (REACH_SWEET_Y_MIN - hit_y) / (REACH_SWEET_Y_MIN - REACH_Y_MIN),
            0.0,
            1.0,
        )
    else:
        delta_height = clamp(
            (hit_y - REACH_SWEET_Y_MAX) / (REACH_Y_MAX - REACH_SWEET_Y_MAX),
            0.0,
            1.0,
        )
    s_stam = clamp(stamina / STAMINA_MAX, 0.0, 1.0)
    is_mishit = (delta_reach > 0.65) or (delta_height > 0.65) or (s_stam < 0.20)
    return (delta_reach, delta_height, is_mishit)


def compute_noise_sigma(
    shot_type: ShotType,
    stamina: float,
    delta_reach: float,
    delta_height: float,
    player_speed: float,
    is_mishit: bool,
    face_angle: float = 0.0,
) -> float:
    """Compute Gaussian landing noise sigma (SPEC.md §5.4).

    Off-square racket faces widen the error cone: sigma is multiplied by
    1 + FACE_NOISE_COEFF * (|face_angle| / 45)^1.5.
    """
    spec = SHOT_SPECS[shot_type]
    s_stam = clamp(stamina / STAMINA_MAX, 0.0, 1.0)
    stam_factor = 1.0 + 1.5 * ((1.0 - s_stam) ** 2)
    tech_factor = 1.0 + 1.8 * delta_reach + 0.6 * delta_height + 0.15 * player_speed
    face_frac = abs(clamp(face_angle, FACE_ANGLE_MIN_DEG, FACE_ANGLE_MAX_DEG)) / FACE_ANGLE_MAX_DEG
    face_factor = 1.0 + FACE_NOISE_COEFF * (face_frac ** 1.5)
    sigma = spec.sigma_base * stam_factor * tech_factor * face_factor
    if is_mishit:
        sigma *= 1.3
    return sigma


def _target_net_clearance(shot_type: ShotType, face_angle: float) -> float:
    """Net-crossing clearance target for a clearance-mode shot given face tilt."""
    base = SHOT_SPECS[shot_type].min_net_clearance
    norm = clamp(face_angle / FACE_ANGLE_MAX_DEG, -1.0, 1.0)
    if norm >= 0.0:
        return base + FACE_OPEN_CLEARANCE_GAIN_M * norm
    closed = min(1.0, -norm)
    return max(FACE_CLEARANCE_FLOOR_M, base * (1.0 - FACE_CLOSED_CLEARANCE_RATE * closed))


def solve_shot_velocity(
    start_pos: Tuple[float, float, float],
    target_x: float,
    target_z: float,
    shot_type: ShotType,
    stamina: float = STAMINA_MAX,
    reach_dist: float = 0.0,
    player_speed: float = 0.0,
    rng: Optional[random.Random] = None,
    noise_enabled: bool = True,
    face_angle: float = 0.0,
    target_apex_m: Optional[float] = None,
    windup_ratio: float = 1.0,
) -> ShotSolution:
    """Solve 3D initial velocity via 2D RK4 numerical bisection shooting.

    Strictly forbids vacuum parabola approximations.

    face_angle is the racket face loft in degrees:
      0 = square face, + = open/lofted (higher arc/clearance, slower),
      - = closed/flat (lower arc/clearance, faster). Clamped to [-45, 45].

    target_apex_m optionally requests a trajectory apex height (meters above
    ground) for fixed-angle shots such as CLEAR. The solver searches the launch
    elevation that peaks near this height while still landing on target and
    clearing the net. None preserves the legacy fixed-angle behavior.

    windup_ratio in [0, 1] reflects how much of SMASH_WINDUP_TIME was completed
    before contact; rushed smashes below SMASH_WINDUP_MIN_RATIO downgrade to
    DRIVE and partial windups reduce smash speed and accuracy.
    """
    x0, y0, z0 = start_pos
    y0 = max(y0, 0.05)
    requested_face = float(face_angle)
    if not math.isfinite(requested_face):
        raise ValueError(f"face_angle must be finite, got {face_angle}")
    fa = clamp(requested_face, FACE_ANGLE_MIN_DEG, FACE_ANGLE_MAX_DEG)
    face_norm = fa / FACE_ANGLE_MAX_DEG
    w_ratio = clamp(float(windup_ratio), 0.0, 1.0)
    requested_apex: Optional[float] = None
    if target_apex_m is not None:
        requested_apex = float(target_apex_m)
        if not math.isfinite(requested_apex) or requested_apex <= 0.0:
            raise ValueError(
                f"target_apex_m must be a finite positive height, got {target_apex_m}"
            )

    # Check net crossing height and windup readiness for SMASH downgrade rule
    effective_type = shot_type
    delta_reach, delta_height, is_mishit = compute_hit_deviations(reach_dist, y0, stamina)

    # Estimate net crossing X on intended target first for SMASH check
    intended_x = float(target_x)
    intended_z = float(target_z)
    if (z0 > 0.0 and intended_z < 0.0) or (z0 < 0.0 and intended_z > 0.0):
        frac_intended = abs(z0) / abs(z0 - intended_z)
        x_net_intended = x0 + (intended_x - x0) * frac_intended
    else:
        x_net_intended = x0
    y_net_intended = net_height_at(clamp(x_net_intended, -COURT_DOUBLES_HALF_WIDTH, COURT_DOUBLES_HALF_WIDTH))
    smash_min_y = y_net_intended + SMASH_MIN_NET_MARGIN

    if effective_type == ShotType.SMASH and (
        y0 <= smash_min_y or w_ratio < SMASH_WINDUP_MIN_RATIO
    ):
        effective_type = ShotType.DRIVE
        is_mishit = True

    spec = SHOT_SPECS[effective_type]

    # Deterministic Gaussian landing noise (SPEC.md §5.4)
    if noise_enabled and rng is not None:
        sigma = compute_noise_sigma(
            effective_type,
            stamina,
            delta_reach,
            delta_height,
            player_speed,
            is_mishit,
            face_angle=fa,
        )
        if effective_type == ShotType.SMASH and w_ratio < 1.0:
            sigma *= 1.0 + SMASH_WINDUP_NOISE_COEFF * (1.0 - w_ratio)
        noisy_tx = intended_x + rng.gauss(0.0, sigma)
        noisy_tz = intended_z + rng.gauss(0.0, sigma)
    else:
        noisy_tx = intended_x
        noisy_tz = intended_z

    dx = noisy_tx - x0
    dz = noisy_tz - z0
    total_dist = math.hypot(dx, dz)
    if total_dist < 1e-4:
        # Degenerate zero-distance target: aim slightly toward opponent side
        sign_to_opp = -1.0 if z0 >= 0.0 else 1.0
        dx = 0.0
        dz = sign_to_opp * 0.5
        total_dist = 0.5

    ux = dx / total_dist
    uz = dz / total_dist

    # Net crossing geometry in vertical plane
    crosses_net = (z0 > 0.0 and noisy_tz < 0.0) or (z0 < 0.0 and noisy_tz > 0.0)
    if crosses_net:
        frac = abs(z0) / abs(z0 - noisy_tz)
        d_net: Optional[float] = total_dist * frac
        x_net = x0 + dx * frac
        y_net_ref = net_height_at(clamp(x_net, -COURT_DOUBLES_HALF_WIDTH, COURT_DOUBLES_HALF_WIDTH))
    else:
        d_net = None
        y_net_ref = net_height_at(clamp(x0, -COURT_DOUBLES_HALF_WIDTH, COURT_DOUBLES_HALF_WIDTH))

    v_max_eff = effective_shot_vmax(effective_type, stamina, is_mishit)
    if effective_type == ShotType.SMASH:
        h_span = max(0.15, SMASH_FULL_POWER_Y - smash_min_y)
        h_frac = clamp((y0 - smash_min_y) / h_span, 0.0, 1.0)
        height_scale = SMASH_LOW_HEIGHT_SPEED_FLOOR + (
            1.0 - SMASH_LOW_HEIGHT_SPEED_FLOOR
        ) * h_frac
        windup_scale = SMASH_WINDUP_SPEED_FLOOR + (
            1.0 - SMASH_WINDUP_SPEED_FLOOR
        ) * w_ratio
        move_scale = (
            clamp(1.0 - 0.05 * (player_speed - 2.5), 0.85, 1.0)
            if player_speed > 2.5
            else 1.0
        )
        v_max_eff *= height_scale * windup_scale * move_scale

    best_peak: Optional[float] = None
    applied_apex: Optional[float] = None
    if spec.mode == "fixed":
        if requested_apex is not None:
            # Target-apex mode: search elevation so the apex matches the request
            # while landing on target and clearing the net.
            (
                best_angle,
                best_v,
                best_d,
                best_y,
                best_peak,
            ) = _solve_fixed_target_apex(
                y0,
                total_dist,
                requested_apex,
                spec,
                v_max_eff,
                d_net,
                y_net_ref,
                crosses_net,
            )
            applied_apex = requested_apex
        else:
            # Fixed elevation angle; lift by 2 deg if net clearance insufficient (SPEC.md §4.3)
            theta_deg = spec.default_angle_deg
            min_y = y_net_ref + spec.min_net_clearance
            best_v = v_max_eff
            best_d = 0.0
            best_y: Optional[float] = None
            best_angle = theta_deg

            while theta_deg <= spec.angle_max_deg + 1e-6:
                theta_rad = math.radians(theta_deg)
                v0, d_land, y_cross, peak_y, reached = _bisect_speed_for_angle(
                    y0, total_dist, theta_rad, v_max_eff, d_net
                )
                best_v, best_d, best_y, best_peak, best_angle = (
                    v0,
                    d_land,
                    y_cross,
                    peak_y,
                    theta_deg,
                )
                if not crosses_net or (y_cross is not None and y_cross >= min_y):
                    break
                theta_deg += 2.0

            # Racket face tilt rotates the launch elevation around the square-face
            # baseline. Keep the face-changed shot feasible (lands on target, stays
            # safely over the net); if not, scale the tilt back toward square.
            if abs(face_norm) > 1e-9:
                base_angle = best_angle
                delta_deg = FACE_FIXED_ANGLE_GAIN_DEG * face_norm
                fixed_clear_floor = y_net_ref + min(
                    spec.min_net_clearance, FACE_FIXED_CLEARANCE_FLOOR_M
                )
                chosen: Optional[
                    Tuple[float, float, float, Optional[float], float]
                ] = None
                # Descending scales pick the strongest feasible tilt (monotone in |tilt|).
                for k in range(10, 0, -1):
                    scale = k / 10.0
                    cand_deg = clamp(base_angle + delta_deg * scale, spec.angle_min_deg, 82.0)
                    v0, d_land, y_cross, peak_y, reached = _bisect_speed_for_angle(
                        y0,
                        total_dist,
                        math.radians(cand_deg),
                        v_max_eff,
                        d_net,
                        max_iter=16,
                        tol=0.02,
                    )
                    clear_enough = (not crosses_net) or (
                        y_cross is not None and y_cross >= fixed_clear_floor
                    )
                    if reached and abs(d_land - total_dist) <= 0.15 and clear_enough:
                        chosen = (cand_deg, v0, d_land, y_cross, peak_y)
                        break
                if chosen is not None:
                    best_angle, best_v, best_d, best_y, best_peak = chosen
    else:
        # Clearance mode: find angle giving net clearance closest to target dy_net.
        # The racket face shifts the target net clearance: open face lofts the
        # shuttle over a higher net margin, closed face flattens it toward the tape.
        target_y_cross = y_net_ref + _target_net_clearance(effective_type, fa)
        if not crosses_net or d_net is None:
            theta_rad = math.radians(spec.default_angle_deg)
            best_v, best_d, best_y, best_peak, _ = _bisect_speed_for_angle(
                y0, total_dist, theta_rad, v_max_eff, None
            )
            best_angle = spec.default_angle_deg
        else:
            # First scan coarse bracket of 8 steps (12 when face-tilted) to safely
            # handle steep/negative angles.
            a_min = spec.angle_min_deg
            a_max = spec.angle_max_deg
            scan_steps = 12 if abs(face_norm) > 1e-9 else 8
            refine_steps = 12 if abs(face_norm) > 1e-9 else 9
            prev_valid: Optional[Tuple[float, float, float, float]] = None  # (deg, v, d, y_cross)
            best_candidate: Optional[
                Tuple[float, float, float, float, float, float]
            ] = None  # (score, deg, v, d, y_cross, peak)
            bracket: Optional[Tuple[float, float]] = None

            for i in range(scan_steps + 1):
                deg = a_min + (a_max - a_min) * (i / scan_steps)
                v0, d_land, y_cross, peak_y, reached = _bisect_speed_for_angle(
                    y0, total_dist, math.radians(deg), v_max_eff, d_net, max_iter=16, tol=0.04
                )
                yc = y_cross if y_cross is not None else -10.0
                # Prefer candidates that both reach target distance and clear the net near target_y_cross
                dist_penalty = abs(d_land - total_dist) * 2.5
                if yc < y_net_ref + 0.02:
                    score = 100.0 + (y_net_ref - yc) * 10.0 + dist_penalty
                else:
                    score = abs(yc - target_y_cross) + dist_penalty

                if best_candidate is None or score < best_candidate[0]:
                    best_candidate = (score, deg, v0, d_land, yc, peak_y)

                if reached and yc >= target_y_cross and prev_valid is not None:
                    bracket = (prev_valid[0], deg)
                    break
                prev_valid = (deg, v0, d_land, yc)

            # Refine inside bracket with bisection
            if bracket is not None:
                lo_deg, hi_deg = bracket
                for _ in range(refine_steps):
                    mid_deg = 0.5 * (lo_deg + hi_deg)
                    v0, d_land, y_cross, peak_y, reached = _bisect_speed_for_angle(
                        y0, total_dist, math.radians(mid_deg), v_max_eff, d_net, max_iter=20, tol=0.01
                    )
                    yc = y_cross if y_cross is not None else -10.0
                    dist_penalty = abs(d_land - total_dist) * 2.5
                    if yc < y_net_ref + 0.02:
                        score = 100.0 + (y_net_ref - yc) * 10.0 + dist_penalty
                    else:
                        score = abs(yc - target_y_cross) + dist_penalty
                    if best_candidate is None or score < best_candidate[0]:
                        best_candidate = (score, mid_deg, v0, d_land, yc, peak_y)
                    if reached and yc >= target_y_cross:
                        hi_deg = mid_deg
                    else:
                        lo_deg = mid_deg
                    if abs(yc - target_y_cross) < 0.008 and reached:
                        break

            assert best_candidate is not None
            _, best_angle, best_v, best_d, best_yc, best_peak = best_candidate
            best_y = best_yc if best_yc > -9.0 else None

    theta_final = math.radians(best_angle)
    vh = best_v * math.cos(theta_final)
    vx = vh * ux
    vz = vh * uz
    vy = best_v * math.sin(theta_final)
    speed = math.sqrt(vx * vx + vy * vy + vz * vz)

    return ShotSolution(
        shot_type=effective_type,
        vx=vx,
        vy=vy,
        vz=vz,
        speed=speed,
        target_x=noisy_tx,
        target_z=noisy_tz,
        intended_x=intended_x,
        intended_z=intended_z,
        is_mishit=is_mishit,
        stamina_cost=spec.stamina_cost,
        recovery_time=spec.recovery_time,
        angle_deg=best_angle,
        landing_dist=best_d,
        net_cross_y=best_y,
        face_angle=fa,
        apex_y=best_peak,
        target_apex_m=applied_apex,
    )


def is_in_hit_zone(side: int, pos: Tuple[float, float, float]) -> bool:
    """True if pos lies in the hitter's legal contact zone (own half, past dead zone)."""
    return side * pos[2] >= HIT_ZONE_MIN_Z - 1e-9


def clip_segment_to_hit_zone(
    p0: Tuple[float, float, float],
    p1: Tuple[float, float, float],
    side: int,
) -> Optional[Tuple[float, float, Tuple[float, float, float], Tuple[float, float, float]]]:
    """Clip segment p0 -> p1 to the legal contact zone side * z >= HIT_ZONE_MIN_Z.

    Returns (t_enter, t_exit, clipped_p0, clipped_p1) with parameters measured on
    the original segment, or None if the segment never enters the zone.
    """
    z0 = side * p0[2] - HIT_ZONE_MIN_Z
    z1 = side * p1[2] - HIT_ZONE_MIN_Z
    if z0 >= 0.0 and z1 >= 0.0:
        return (0.0, 1.0, p0, p1)
    if z0 < 0.0 and z1 < 0.0:
        return None
    denom = z1 - z0
    if abs(denom) < 1e-12:
        return None
    tau = clamp(-z0 / denom, 0.0, 1.0)
    cross = (
        p0[0] + tau * (p1[0] - p0[0]),
        p0[1] + tau * (p1[1] - p0[1]),
        p0[2] + tau * (p1[2] - p0[2]),
    )
    if z0 >= 0.0:
        return (0.0, tau, p0, cross)
    return (tau, 1.0, cross, p1)


def check_net_crossing(
    p0: Tuple[float, float, float],
    p1: Tuple[float, float, float],
) -> Tuple[bool, float, float, float, bool]:
    """Check if segment p0 -> p1 crosses the net plane Z = 0.

    Returns (crossed, tau, x_cross, y_cross, hit_net).
    """
    z0 = p0[2]
    z1 = p1[2]
    if (z0 > 0.0 and z1 > 0.0) or (z0 < 0.0 and z1 < 0.0):
        return (False, 0.0, 0.0, 0.0, False)
    dz = z1 - z0
    if abs(dz) < 1e-12:
        # Lying on z=0 plane
        if abs(z0) < 1e-9:
            xc, yc = p0[0], p0[1]
            hit = abs(xc) <= COURT_DOUBLES_HALF_WIDTH and yc < net_height_at(xc)
            return (True, 0.0, xc, yc, hit)
        return (False, 0.0, 0.0, 0.0, False)

    tau = clamp(-z0 / dz, 0.0, 1.0)
    xc = p0[0] + tau * (p1[0] - p0[0])
    yc = p0[1] + tau * (p1[1] - p0[1])
    hit_net = abs(xc) <= COURT_DOUBLES_HALF_WIDTH and yc < net_height_at(xc)
    return (True, tau, xc, yc, hit_net)


def check_ground_hit(
    p0: Tuple[float, float, float],
    p1: Tuple[float, float, float],
) -> Tuple[bool, float, Tuple[float, float, float]]:
    """Check if segment p0 -> p1 reaches ground Y <= 0.

    Returns (hit_ground, tau, (land_x, 0.0, land_z)).
    """
    y0 = p0[1]
    y1 = p1[1]
    if y1 > 0.0:
        return (False, 1.0, p1)
    if y0 <= 0.0:
        return (True, 0.0, (p0[0], 0.0, p0[2]))
    dy = y0 - y1
    tau = clamp(y0 / dy if dy > 1e-12 else 0.0, 0.0, 1.0)
    lx = p0[0] + tau * (p1[0] - p0[0])
    lz = p0[2] + tau * (p1[2] - p0[2])
    return (True, tau, (lx, 0.0, lz))


def swept_segment_cylinder_intersect(
    p0: Tuple[float, float, float],
    p1: Tuple[float, float, float],
    cx: float,
    cz: float,
    radius: float = REACH_HORIZ_RADIUS,
    y_min: float = REACH_Y_MIN,
    y_max: float = REACH_Y_MAX,
) -> Optional[Tuple[float, Tuple[float, float, float]]]:
    """Analytical continuous swept-segment vs vertical capped cylinder test.

    Prevents high-speed smash tunneling. Returns earliest (tau, hit_pos) for
    tau in [0, 1], or None if no intersection occurs.
    """
    x0, y0, z0 = p0
    x1, y1, z1 = p1
    dx = x1 - x0
    dy = y1 - y0
    dz = z1 - z0

    # 1. Vertical Y slab intersection: y_min <= y0 + t * dy <= y_max
    if abs(dy) < 1e-12:
        if y0 < y_min or y0 > y_max:
            return None
        tv0, tv1 = 0.0, 1.0
    else:
        ta = (y_min - y0) / dy
        tb = (y_max - y0) / dy
        tv0, tv1 = (ta, tb) if ta <= tb else (tb, ta)
        if tv1 < 0.0 or tv0 > 1.0:
            return None
        tv0 = max(tv0, 0.0)
        tv1 = min(tv1, 1.0)

    # 2. Horizontal XZ disk intersection: (ox + t*dx)^2 + (oz + t*dz)^2 <= r^2
    ox = x0 - cx
    oz = z0 - cz
    r2 = radius * radius
    a = dx * dx + dz * dz

    if a < 1e-12:
        if ox * ox + oz * oz > r2:
            return None
        th0, th1 = 0.0, 1.0
    else:
        b = 2.0 * (ox * dx + oz * dz)
        c = ox * ox + oz * oz - r2
        disc = b * b - 4.0 * a * c
        if disc < 0.0:
            return None
        sqrt_disc = math.sqrt(disc)
        inv_2a = 0.5 / a
        th0 = (-b - sqrt_disc) * inv_2a
        th1 = (-b + sqrt_disc) * inv_2a
        if th1 < 0.0 or th0 > 1.0:
            return None
        th0 = max(th0, 0.0)
        th1 = min(th1, 1.0)

    t_enter = max(th0, tv0)
    t_exit = min(th1, tv1)
    if t_enter > t_exit:
        return None

    hx = x0 + t_enter * dx
    hy = y0 + t_enter * dy
    hz = z0 + t_enter * dz
    return (t_enter, (hx, hy, hz))


def is_shuttle_in_reach(
    player: PlayerState,
    shuttle_pos: Tuple[float, float, float],
    radius_scale: float = 1.0,
) -> bool:
    """Instantaneous check if shuttle point is inside player's cylinder envelope."""
    sx, sy, sz = shuttle_pos
    if sy < REACH_Y_MIN or sy > REACH_Y_MAX:
        return False
    r = REACH_HORIZ_RADIUS * radius_scale
    dx = sx - player.x
    dz = sz - player.z
    return (dx * dx + dz * dz) <= r * r


def update_player_physics(
    player: PlayerState,
    side: int,
    desired_vx: float,
    desired_vz: float,
    shuttle_pos: Tuple[float, float, float],
    dt: float = DT,
) -> None:
    """Advance player position, velocity, stamina, yaw, and swing recovery."""
    # Update windup or recovery & swing progress timer
    if player.windup_left > 0.0:
        player.windup_left = max(0.0, player.windup_left - dt)
        elapsed_w = player.windup_total - player.windup_left
        player.state = STATE_SWING
        player.swing_progress = clamp(
            0.25 * (elapsed_w / max(player.windup_total, 1e-6)), 0.0, 0.25
        )
    elif player.recovery_left > 0.0:
        player.recovery_left = max(0.0, player.recovery_left - dt)
        elapsed = player.recovery_total - player.recovery_left
        swing_end = min(SWING_PHASE_DURATION, player.recovery_total * 0.5)
        if player.recovery_left <= 0.0:
            player.swing_progress = 0.0
            player.recovery_total = 0.0
            player.state = STATE_MOVE if math.hypot(player.vx, player.vz) > 0.1 else STATE_IDLE
        elif elapsed < swing_end:
            player.state = STATE_SWING
            player.swing_progress = 0.5 * (elapsed / max(swing_end, 1e-6))
        else:
            player.state = STATE_RECOVERY
            rem_total = max(player.recovery_total - swing_end, 1e-6)
            player.swing_progress = 0.5 + 0.5 * ((elapsed - swing_end) / rem_total)
        player.swing_progress = clamp(player.swing_progress, 0.0, 1.0)

    # Effective max speed (stamina + windup/swing/recovery lock penalty)
    v_max = effective_move_speed(player.stamina)
    if player.windup_left > 0.0:
        # Foot-plant / preparation lock during smash windup
        v_max *= SWING_SPEED_FACTOR
    elif player.recovery_left > 0.0:
        if player.state == STATE_SWING:
            # Foot-plant / impact freeze during active swing & landing
            v_max *= SWING_SPEED_FACTOR
        else:
            # Gradual recovery out of post-hit stun lock
            rec_prog = clamp((player.swing_progress - 0.5) * 2.0, 0.0, 1.0)
            v_max *= SWING_SPEED_FACTOR + (RECOVERY_SPEED_FACTOR - SWING_SPEED_FACTOR) * (rec_prog ** 1.5)

    des_speed = math.hypot(desired_vx, desired_vz)
    if des_speed > v_max and des_speed > 1e-9:
        scale = v_max / des_speed
        desired_vx *= scale
        desired_vz *= scale

    cur_speed = math.hypot(player.vx, player.vz)
    dvx = desired_vx - player.vx
    dvz = desired_vz - player.vz
    dv = math.hypot(dvx, dvz)

    # Determine accel vs brake (SPEC.md §5.1)
    dot = player.vx * desired_vx + player.vz * desired_vz
    is_braking = (des_speed < cur_speed - 1e-4) or (cur_speed > 0.1 and dot < 0.0)
    max_accel = A_BRAKE if is_braking else A_ACCEL

    max_delta_v = max_accel * dt
    if dv > max_delta_v and dv > 1e-9:
        step = max_delta_v / dv
        player.vx += dvx * step
        player.vz += dvz * step
    else:
        player.vx = desired_vx
        player.vz = desired_vz

    # Integrate position and clamp to court movement bounds
    player.x = clamp(player.x + player.vx * dt, -PLAYER_MAX_X, PLAYER_MAX_X)
    raw_z = player.z + player.vz * dt
    norm_z = clamp(side * raw_z, PLAYER_MIN_Z, PLAYER_MAX_Z)
    player.z = side * norm_z

    # Zero velocity component if clamped on boundary
    if abs(player.x) >= PLAYER_MAX_X - 1e-9 and (player.x * player.vx > 0):
        player.vx = 0.0
    if (norm_z <= PLAYER_MIN_Z + 1e-9 and side * player.vz < 0) or (
        norm_z >= PLAYER_MAX_Z - 1e-9 and side * player.vz > 0
    ):
        player.vz = 0.0

    # Stamina update (SPEC.md §5.2)
    new_speed = math.hypot(player.vx, player.vz)
    if new_speed < 1.5:
        player.stamina = min(STAMINA_MAX, player.stamina + STAMINA_IDLE_REGEN * dt)
    if new_speed > STAMINA_SPRINT_THRESHOLD:
        drain = STAMINA_SPRINT_COEFF * ((new_speed - STAMINA_SPRINT_THRESHOLD) ** 2) * dt
        player.stamina = max(0.0, player.stamina - drain)
    if is_braking and cur_speed > STAMINA_BRAKE_THRESHOLD:
        player.stamina = max(0.0, player.stamina - STAMINA_BRAKE_RATE * dt)

    # Update state when not winding up or swinging/recovering
    if player.windup_left <= 0.0 and player.recovery_left <= 0.0:
        player.state = STATE_MOVE if new_speed > 0.1 else STATE_IDLE

    # Smooth yaw facing the shuttle (clamped forward-ish toward opponent half)
    sx, _, sz = shuttle_pos
    look_x = sx - player.x
    look_z = sz - player.z
    # Keep player generally oriented toward opponent side when shuttle is behind/close
    if side * look_z > -0.2:
        look_z = -side * 2.5
    target_yaw = math.atan2(look_x, look_z)
    diff = wrap_angle_pi(target_yaw - player.yaw)
    max_turn = 10.0 * dt
    player.yaw = wrap_angle_pi(player.yaw + clamp(diff, -max_turn, max_turn))
