"""Physics engine verification tests aligned with SPEC.md section 4 & 5.

Covers:
1. 120 Hz RK4 aerodynamic terminal velocity convergence (~6.835 m/s, err < 0.05).
2. RK4 shooting solver accuracy (< 0.15 m) & net clearance across all 8 ShotTypes
   at full stamina, zero noise, sweet-spot conditions.
3. Continuous swept-segment detection against high-speed smash (85 m/s) to prevent tunneling.
4. Parabolic net height profile and net collision / clearance detection.
"""

from __future__ import annotations

import math

import pytest

from backend import physics
from backend.sdk import ShotType

GRAVITY = 9.81
DRAG_K = 0.21
DT = 1.0 / 120.0
THEORETICAL_V_TERM = math.sqrt(GRAVITY / DRAG_K)  # ~6.8348 m/s


def _expected_net_y(x: float) -> float:
    return 1.524 + 0.026 * (x / 3.05) ** 2


def _rk4_step_shuttle(
    pos: tuple[float, float, float],
    vel: tuple[float, float, float],
    dt: float = DT,
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    nx, ny, nz, nvx, nvy, nvz = physics.rk4_step_3d(
        pos[0], pos[1], pos[2], vel[0], vel[1], vel[2], dt
    )
    return (nx, ny, nz), (nvx, nvy, nvz)


def _solve_shot(
    shot_type: ShotType,
    pos0: tuple[float, float, float],
    target_x: float,
    target_z: float,
) -> tuple[float, float, float]:
    """Invoke backend RK4 shooting solver with full stamina, sweet spot & zero noise."""
    sol = physics.solve_shot_velocity(
        start_pos=pos0,
        target_x=target_x,
        target_z=target_z,
        shot_type=shot_type,
        stamina=100.0,
        reach_dist=0.0,
        player_speed=0.0,
        rng=None,
        noise_enabled=False,
    )
    return (sol.vx, sol.vy, sol.vz)


def _check_net_cross(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
) -> tuple[bool, bool, float]:
    """Return (crossed_z0, hit_net, y_at_net)."""
    crossed, _tau, _xc, yc, hit_net = physics.check_net_crossing(p0, p1)
    return crossed, hit_net, yc


def _swept_cylinder_hit(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    px: float,
    pz: float,
    radius: float = 1.35,
    y_min: float = 0.20,
    y_max: float = 2.75,
) -> tuple[bool, float, tuple[float, float, float] | None]:
    """Invoke backend continuous swept-segment vs player cylinder detector."""
    res = physics.swept_segment_cylinder_intersect(
        p0, p1, cx=px, cz=pz, radius=radius, y_min=y_min, y_max=y_max
    )
    if res is None:
        return False, -1.0, None
    tau, hit_pos = res
    return True, tau, hit_pos


def _simulate_to_landing(
    pos0: tuple[float, float, float],
    vel0: tuple[float, float, float],
    max_steps: int = 1200,
) -> tuple[tuple[float, float, float], bool, float | None, float | None]:
    """Simulate shuttle forward at 120 Hz RK4 until landing (y <= 0).

    Returns (landing_pos, hit_net, net_cross_y, net_x).
    """
    pos, vel = pos0, vel0
    hit_net = False
    net_cross_y = None
    net_x = None

    for _ in range(max_steps):
        nxt_pos, nxt_vel = _rk4_step_shuttle(pos, vel, DT)
        if (pos[2] > 0.0 >= nxt_pos[2]) or (pos[2] < 0.0 <= nxt_pos[2]):
            t = pos[2] / (pos[2] - nxt_pos[2])
            nx = pos[0] + t * (nxt_pos[0] - pos[0])
            ny = pos[1] + t * (nxt_pos[1] - pos[1])
            net_x = nx
            net_cross_y = ny
            if ny < _expected_net_y(nx):
                hit_net = True
        if nxt_pos[1] <= 0.0:
            frac = pos[1] / (pos[1] - nxt_pos[1]) if pos[1] > nxt_pos[1] else 0.0
            lx = pos[0] + frac * (nxt_pos[0] - pos[0])
            lz = pos[2] + frac * (nxt_pos[2] - pos[2])
            return (lx, 0.0, lz), hit_net, net_cross_y, net_x
        pos, vel = nxt_pos, nxt_vel
    return pos, hit_net, net_cross_y, net_x


def test_rk4_terminal_velocity_convergence() -> None:
    """120 Hz RK4 free-fall must converge to sqrt(g/k) ~= 6.835 m/s (< 0.05 error)."""
    pos = (0.0, 200.0, 0.0)
    vel = (0.0, 0.0, 0.0)
    for _ in range(120 * 5):  # 5 seconds of fall
        pos, vel = _rk4_step_shuttle(pos, vel, DT)

    speed_y = abs(vel[1])
    assert abs(speed_y - THEORETICAL_V_TERM) < 0.05, (
        f"Expected terminal speed ~{THEORETICAL_V_TERM:.4f} m/s, got {speed_y:.4f} m/s"
    )
    assert abs(vel[0]) < 1e-6 and abs(vel[2]) < 1e-6


@pytest.mark.parametrize(
    ("shot_type", "origin", "target_x", "target_z"),
    [
        (ShotType.CLEAR, (0.5, 2.0, 5.2), -1.8, -5.8),
        (ShotType.DROP, (0.4, 2.1, 4.5), -1.6, -1.8),
        (ShotType.SMASH, (0.2, 2.4, 2.8), -1.5, -4.2),
        (ShotType.DRIVE, (-0.5, 1.8, 3.2), 1.6, -4.5),
        (ShotType.NET, (0.6, 1.1, 1.1), -1.2, -1.1),
        (ShotType.LOB, (-0.7, 0.9, 1.4), 1.7, -5.6),
        (ShotType.SERVE_SHORT, (0.85, 1.1, 2.35), -1.1, -2.55),
        (ShotType.SERVE_LONG, (0.85, 1.1, 2.35), -1.4, -5.8),
    ],
)
def test_shooting_solver_all_8_shot_types(
    shot_type: ShotType,
    origin: tuple[float, float, float],
    target_x: float,
    target_z: float,
) -> None:
    """Full stamina, zero noise, sweet-spot landing error < 0.15 m and clears net."""
    vel0 = _solve_shot(shot_type, origin, target_x, target_z)
    landing, hit_net, net_cross_y, net_x = _simulate_to_landing(origin, vel0)

    assert net_cross_y is not None and net_x is not None, f"{shot_type} never crossed net"
    assert not hit_net, (
        f"{shot_type} clipped net: y={net_cross_y:.3f} < y_net({_expected_net_y(net_x):.3f})"
    )
    err = math.hypot(landing[0] - target_x, landing[2] - target_z)
    assert err < 0.15, (
        f"{shot_type} landing error {err:.4f} m exceeds 0.15 m "
        f"(target=({target_x}, {target_z}), landed=({landing[0]:.3f}, {landing[2]:.3f}))"
    )


def test_high_speed_smash_swept_segment_no_tunneling() -> None:
    """85 m/s smash passing through player cylinder within 1/120 s step must hit."""
    # At 85 m/s, 1/120s displacement is ~0.708 m along Z.
    # Place a player at (0.0, 4.0) with R=1.35 m and also test a thin chord near edge.
    p0 = (0.0, 1.65, 3.60)
    p1 = (0.0, 1.55, 3.60 + 85.0 * DT)
    hit, tau, hit_pos = _swept_cylinder_hit(p0, p1, px=0.0, pz=4.0, radius=1.35)
    assert hit, "Expected swept segment to detect hit on centered player"
    assert 0.0 <= tau <= 1.0
    if hit_pos is not None:
        assert math.hypot(hit_pos[0] - 0.0, hit_pos[2] - 4.0) <= 1.35 + 1e-6

    # Grazing chord that starts outside and exits outside within ONE step
    px, pz = 0.0, 4.0
    x_chord = 1.33  # chord half-length = sqrt(1.35^2 - 1.33^2) ~= 0.2315 m < 0.354 m
    gp0 = (x_chord, 1.5, pz - 0.35)
    gp1 = (x_chord, 1.5, pz + 0.35)
    ghit, gtau, _ = _swept_cylinder_hit(gp0, gp1, px=px, pz=pz, radius=1.35)
    assert ghit, "High-speed grazing chord tunneled through player cylinder"
    assert 0.0 < gtau < 1.0

    # Clearly missing segment outside radius must not hit
    mp0 = (2.5, 1.5, 3.5)
    mp1 = (2.5, 1.5, 4.2)
    mhit, _, _ = _swept_cylinder_hit(mp0, mp1, px=0.0, pz=4.0, radius=1.35)
    assert not mhit


def test_parabolic_net_collision() -> None:
    """Verify parabolic net profile y_net(x) and collision vs clearance judgement."""
    net_fn = physics.net_height_at
    assert math.isclose(net_fn(0.0), 1.524, abs_tol=1e-4)
    assert math.isclose(net_fn(3.05), 1.550, abs_tol=1e-4)
    assert math.isclose(net_fn(-3.05), 1.550, abs_tol=1e-4)
    mid_y = net_fn(1.525)
    assert 1.524 < mid_y < 1.550

    # Crossing below center net height (1.50 < 1.524) => hit net
    crossed, hit_net, y_cross = _check_net_cross((0.0, 1.50, 0.2), (0.0, 1.50, -0.2))
    assert crossed and hit_net
    assert math.isclose(y_cross, 1.50, abs_tol=1e-4)

    # Crossing above center net height (1.535 > 1.524) => clears center net
    crossed2, hit_net2, _ = _check_net_cross((0.0, 1.535, 0.2), (0.0, 1.535, -0.2))
    assert crossed2 and not hit_net2

    # Same height 1.535 near net post (|x|=2.8, y_net~=1.546) => clips net!
    crossed3, hit_net3, _ = _check_net_cross((2.8, 1.535, 0.2), (2.8, 1.535, -0.2))
    assert crossed3 and hit_net3


def _simulate_with_apex(
    pos0: tuple[float, float, float],
    vel0: tuple[float, float, float],
    max_steps: int = 1200,
) -> tuple[tuple[float, float], float]:
    """Simulate 3D flight and return ((landing_x, landing_z), peak_height)."""
    pos, vel = pos0, vel0
    peak = pos0[1]
    for _ in range(max_steps):
        nxt_pos, nxt_vel = _rk4_step_shuttle(pos, vel, DT)
        if nxt_pos[1] > peak:
            peak = nxt_pos[1]
        if nxt_pos[1] <= 0.0:
            frac = pos[1] / (pos[1] - nxt_pos[1]) if pos[1] > nxt_pos[1] else 0.0
            lx = pos[0] + frac * (nxt_pos[0] - pos[0])
            lz = pos[2] + frac * (nxt_pos[2] - pos[2])
            return (lx, lz), peak
        pos, vel = nxt_pos, nxt_vel
    return (pos[0], pos[2]), peak


def test_simulate_landing_dist_reports_peak_height() -> None:
    """2D 飞行仿真同时返回落点、过网高度和实际最高点。"""
    d_land, y_cross, peak_y = physics.simulate_landing_dist(
        2.0, 20.0, math.radians(30.0), d_net=4.0
    )
    assert d_land > 4.0
    assert y_cross is not None and y_cross > 1.524
    assert peak_y >= y_cross and peak_y > 2.0


@pytest.mark.parametrize("target_apex", [3.5, 3.8, 4.2])
def test_clear_target_apex_hits_requested_peak_and_lands_on_target(target_apex: float) -> None:
    """CLEAR + target_apex_m：实际峰值接近目标、落点在容差内且安全过网。"""
    origin = (0.5, 2.0, 5.2)
    target_x, target_z = -1.8, -5.8
    sol = physics.solve_shot_velocity(
        start_pos=origin,
        target_x=target_x,
        target_z=target_z,
        shot_type=ShotType.CLEAR,
        stamina=100.0,
        rng=None,
        noise_enabled=False,
        target_apex_m=target_apex,
    )
    assert sol.target_apex_m == pytest.approx(target_apex)
    assert sol.apex_y == pytest.approx(target_apex, abs=0.12)

    landing, peak = _simulate_with_apex(origin, (sol.vx, sol.vy, sol.vz))
    assert peak == pytest.approx(target_apex, abs=0.12)
    assert math.hypot(landing[0] - target_x, landing[1] - target_z) < 0.15

    _, hit_net, net_y, net_x = _simulate_to_landing(origin, (sol.vx, sol.vy, sol.vz))
    assert not hit_net and net_y is not None and net_x is not None
    assert net_y > _expected_net_y(net_x) + 0.4


def test_clear_target_apex_is_between_drive_and_default_clear() -> None:
    """3.8m 中高球明显低于默认 CLEAR、高于平抽 DRIVE。"""
    origin = (0.5, 2.0, 5.2)
    target_x, target_z = -1.8, -5.8
    mid = physics.solve_shot_velocity(
        origin, target_x, target_z, ShotType.CLEAR, 100.0, rng=None, noise_enabled=False,
        target_apex_m=3.8,
    )
    default = physics.solve_shot_velocity(
        origin, target_x, target_z, ShotType.CLEAR, 100.0, rng=None, noise_enabled=False,
    )
    drive = physics.solve_shot_velocity(
        origin, target_x, target_z, ShotType.DRIVE, 100.0, rng=None, noise_enabled=False,
    )
    mid_peak = _simulate_with_apex(origin, (mid.vx, mid.vy, mid.vz))[1]
    default_peak = _simulate_with_apex(origin, (default.vx, default.vy, default.vz))[1]
    drive_peak = _simulate_with_apex(origin, (drive.vx, drive.vy, drive.vz))[1]

    assert default.angle_deg == pytest.approx(45.0)
    assert mid.angle_deg < default.angle_deg
    assert default_peak - mid_peak > 1.5
    assert mid_peak - drive_peak > 1.0


def test_clear_without_target_apex_keeps_legacy_behavior() -> None:
    """未传 target_apex_m（或显式 None）时默认 CLEAR 求解结果逐位不变。"""
    origin = (0.5, 2.0, 5.2)
    base = physics.solve_shot_velocity(
        origin, -1.8, -5.8, ShotType.CLEAR, 100.0, rng=None, noise_enabled=False,
    )
    explicit_none = physics.solve_shot_velocity(
        origin, -1.8, -5.8, ShotType.CLEAR, 100.0, rng=None, noise_enabled=False,
        target_apex_m=None,
    )
    assert base.target_apex_m is None
    assert base.angle_deg == pytest.approx(45.0)
    assert base.apex_y is not None and base.apex_y > 5.0
    assert explicit_none.vx == base.vx
    assert explicit_none.vy == base.vy
    assert explicit_none.vz == base.vz
    assert explicit_none.apex_y == base.apex_y


def test_target_apex_is_ignored_for_clearance_mode_shots() -> None:
    """目标峰值仅作用于固定仰角球种；DRIVE 等 clearance 球种不受影响。"""
    origin = (0.5, 2.0, 5.2)
    plain = physics.solve_shot_velocity(
        origin, -1.8, -5.8, ShotType.DRIVE, 100.0, rng=None, noise_enabled=False,
    )
    with_apex = physics.solve_shot_velocity(
        origin, -1.8, -5.8, ShotType.DRIVE, 100.0, rng=None, noise_enabled=False,
        target_apex_m=3.8,
    )
    assert with_apex.target_apex_m is None
    assert (with_apex.vx, with_apex.vy, with_apex.vz) == (plain.vx, plain.vy, plain.vz)


def test_solve_shot_velocity_rejects_invalid_target_apex() -> None:
    origin = (0.5, 2.0, 5.2)
    for bad in (math.nan, math.inf, -math.inf, 0.0, -1.0):
        with pytest.raises(ValueError):
            physics.solve_shot_velocity(
                origin, -1.8, -5.8, ShotType.CLEAR, 100.0, rng=None, noise_enabled=False,
                target_apex_m=bad,
            )
