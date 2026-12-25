"""Tests for net-front dead zone, reaction-gate invariants, and racket face angle physics.

Covers:
1. Hit-zone clipping (HIT_ZONE_MIN_Z) and swept-cylinder intersection after clipping.
2. Real bot-match invariants: hit |z| >= 0.35, player |z| >= 0.75, reaction gap
   (REACTION_TIME = 0.20s), no rapid 3-shot net-front exchange, and schema compliance.
3. Racket face angle effects for clearance-mode and fixed-angle shot types.
4. Face-angle noise scaling and seeded noisy target behavior.
5. Side-mirror invariance of solved velocities.
6. SDK / sandbox / schema face_angle behavior.
"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import random
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from backend import engine, physics, runner, sandbox
from backend.sdk import (
    Action,
    ActionType,
    BaseBot,
    FACE_ANGLE_MAX_DEG,
    FACE_ANGLE_MIN_DEG,
    ShotType,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = REPO_ROOT / "contracts" / "replay.schema.json"
MOCK_REPLAY_PATH = REPO_ROOT / "contracts" / "mock_replay.json"

DT = physics.DT


def _load_validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _schema_errors(data: dict[str, Any]) -> list[Any]:
    validator = _load_validator()
    return sorted(validator.iter_errors(data), key=lambda e: list(e.path))


def _assert_valid_replay(data: dict[str, Any], label: str) -> None:
    errors = _schema_errors(data)
    assert not errors, (
        f"{label} failed schema validation with {len(errors)} error(s):\n"
        + "\n".join(f"  - {list(e.path)}: {e.message}" for e in errors[:10])
    )
    assert data["meta"]["total_frames"] == len(data["frames"]), (
        f"{label}: meta.total_frames != len(frames)"
    )


def _simulate_flight(
    pos0: tuple[float, float, float],
    sol: physics.ShotSolution,
    max_steps: int = 1200,
) -> tuple[tuple[float, float, float] | None, bool, bool, float | None]:
    """Run 120 Hz RK4 flight until landing.

    Returns (landing_pos, crossed_net, hit_net, y_at_net).
    """
    pos = pos0
    vel = (sol.vx, sol.vy, sol.vz)
    crossed_net = False
    hit_net = False
    y_at_net: float | None = None

    for _ in range(max_steps):
        nx, ny, nz, nvx, nvy, nvz = physics.rk4_step_3d(
            pos[0], pos[1], pos[2], vel[0], vel[1], vel[2], DT
        )
        nxt = (nx, ny, nz)
        crossed, _tau, _xc, yc, clipped_net = physics.check_net_crossing(pos, nxt)
        if crossed:
            crossed_net = True
            hit_net = hit_net or clipped_net
            if y_at_net is None:
                y_at_net = yc
        if ny <= 0.0:
            if pos[1] > ny:
                frac = pos[1] / (pos[1] - ny)
            else:
                frac = 0.0
            lx = pos[0] + frac * (nx - pos[0])
            lz = pos[2] + frac * (nz - pos[2])
            return ((lx, 0.0, lz), crossed_net, hit_net, y_at_net)
        pos = nxt
        vel = (nvx, nvy, nvz)

    return (None, crossed_net, hit_net, y_at_net)


# ---------------------------------------------------------------------------
# 1. 网前禁击带单元测试
# ---------------------------------------------------------------------------


def test_is_in_hit_zone_side_symmetry() -> None:
    """合法击球区要求球位于击球方半场且 side*z >= 0.35。"""
    assert physics.HIT_ZONE_MIN_Z == pytest.approx(0.35)
    assert physics.PLAYER_MIN_Z == pytest.approx(0.75)

    assert physics.is_in_hit_zone(1, (0.0, 1.5, 0.35))
    assert physics.is_in_hit_zone(1, (0.0, 1.5, 0.35 + 1e-6))
    assert not physics.is_in_hit_zone(1, (0.0, 1.5, 0.35 - 1e-6))
    assert not physics.is_in_hit_zone(1, (0.0, 1.5, -0.8))
    assert not physics.is_in_hit_zone(1, (0.0, 1.5, 0.0))

    assert physics.is_in_hit_zone(-1, (0.0, 1.5, -0.35))
    assert not physics.is_in_hit_zone(-1, (0.0, 1.5, -0.349))
    assert not physics.is_in_hit_zone(-1, (0.0, 1.5, 0.8))


def test_clip_segment_to_hit_zone_parameters_and_endpoints() -> None:
    """裁剪参数 t_enter/t_exit 与裁剪端点应精确落在 z 边界上。"""
    # 完全在合法区内：原样返回
    p0 = (0.2, 1.5, 1.0)
    p1 = (1.0, 1.2, 2.0)
    res = physics.clip_segment_to_hit_zone(p0, p1, side=1)
    assert res is not None
    t_in, t_out, c0, c1 = res
    assert t_in == pytest.approx(0.0)
    assert t_out == pytest.approx(1.0)
    assert c0 == p0 and c1 == p1

    # 完全在禁击带内 -> None
    assert physics.clip_segment_to_hit_zone((0.0, 1.5, 0.05), (0.5, 1.4, 0.30), side=1) is None
    # 完全在对方半场 -> None
    assert physics.clip_segment_to_hit_zone((0.0, 1.5, -1.0), (0.5, 1.4, -2.0), side=1) is None
    # 对 side=-1，正半场是对方半场 -> None
    assert physics.clip_segment_to_hit_zone((0.0, 1.5, 1.0), (0.5, 1.4, 2.0), side=-1) is None
    assert physics.clip_segment_to_hit_zone((0.0, 1.5, -0.05), (0.5, 1.4, -0.30), side=-1) is None

    # 从禁击带跨入合法区：只保留 z >= 0.35 的部分
    a0 = (0.0, 1.5, 0.05)
    a1 = (1.0, 1.1, 0.75)
    expected_tau = (0.35 - 0.05) / (0.75 - 0.05)  # 3/7
    res = physics.clip_segment_to_hit_zone(a0, a1, side=1)
    assert res is not None
    t_in, t_out, c0, c1 = res
    assert t_in == pytest.approx(expected_tau, abs=1e-9)
    assert t_out == pytest.approx(1.0, abs=1e-9)
    assert c0[2] == pytest.approx(0.35, abs=1e-9)
    assert c0[1] == pytest.approx(1.5 + expected_tau * (1.1 - 1.5), abs=1e-9)
    assert c1 == a1

    # 从合法区跨入禁击带：保留 z >= 0.35 的前段
    b0 = (0.0, 1.5, 0.75)
    b1 = (1.0, 1.1, 0.05)
    expected_tau_rev = (0.75 - 0.35) / (0.75 - 0.05)  # 4/7
    res = physics.clip_segment_to_hit_zone(b0, b1, side=1)
    assert res is not None
    t_in, t_out, c0, c1 = res
    assert t_in == pytest.approx(0.0, abs=1e-9)
    assert t_out == pytest.approx(expected_tau_rev, abs=1e-9)
    assert c0 == b0
    assert c1[2] == pytest.approx(0.35, abs=1e-9)
    assert c1[1] == pytest.approx(
        1.5 + expected_tau_rev * (1.1 - 1.5), abs=1e-9
    )

    # side=-1 镜像
    mres = physics.clip_segment_to_hit_zone(
        (0.0, 1.5, -0.05), (1.0, 1.1, -0.75), side=-1
    )
    assert mres is not None
    mt_in, mt_out, mc0, mc1 = mres
    assert mt_in == pytest.approx(expected_tau, abs=1e-9)
    assert mt_out == pytest.approx(1.0, abs=1e-9)
    assert mc0[2] == pytest.approx(-0.35, abs=1e-9)
    assert mc1 == (1.0, 1.1, -0.75)


def test_swept_cylinder_after_clip_rejects_net_tape_hits() -> None:
    """裁剪后再做扫掠圆柱检测，不得在 |z| < 0.35 的禁击带命中球拍。"""
    # 前置条件：未裁剪时，贴网段确实穿过球员圆柱（半径 1.05，球员 z=0.75）
    p0 = (0.0, 1.5, 0.02)
    p1 = (0.0, 1.5, 0.10)
    raw_hit = physics.swept_segment_cylinder_intersect(p0, p1, 0.0, 0.75)
    assert raw_hit is not None, "未裁剪的贴网段应位于圆柱内，作为测试前置条件"

    # 裁剪后整段位于禁击带 -> None，因此无合法命中
    clipped = physics.clip_segment_to_hit_zone(p0, p1, side=1)
    assert clipped is None

    # 跨入合法区（0.05 -> 1.40）时：未裁剪的首次交点在禁击带内，
    # 裁剪后的交点必须位于 z >= 0.35。
    q0 = (0.0, 1.5, 0.05)
    q1 = (0.0, 1.5, 1.40)
    raw = physics.swept_segment_cylinder_intersect(q0, q1, 0.0, 0.75)
    assert raw is not None and raw[1][2] < 0.35

    clipped = physics.clip_segment_to_hit_zone(q0, q1, side=1)
    assert clipped is not None
    t_enter, t_exit, seg_p0, seg_p1 = clipped
    assert seg_p0[2] == pytest.approx(0.35, abs=1e-9)
    sub = physics.swept_segment_cylinder_intersect(seg_p0, seg_p1, 0.0, 0.75)
    assert sub is not None
    sub_tau, hit_pos = sub
    # 合法命中的全局参数与 z 坐标
    global_tau = t_enter + sub_tau * (t_exit - t_enter)
    assert global_tau >= t_enter - 1e-9
    assert hit_pos[2] >= 0.35 - 1e-9
    assert hit_pos[2] == pytest.approx(0.35, abs=1e-6)

    # side=-1 镜像同样不命中贴网禁击带
    r0 = (0.0, 1.5, -0.02)
    r1 = (0.0, 1.5, -0.10)
    assert physics.clip_segment_to_hit_zone(r0, r1, side=-1) is None
    sr0 = (0.0, 1.5, -0.05)
    sr1 = (0.0, 1.5, -1.40)
    mclipped = physics.clip_segment_to_hit_zone(sr0, sr1, side=-1)
    assert mclipped is not None
    _, _, mseg_p0, mseg_p1 = mclipped
    assert mseg_p0[2] == pytest.approx(-0.35, abs=1e-9)
    msub = physics.swept_segment_cylinder_intersect(mseg_p0, mseg_p1, 0.0, -0.75)
    assert msub is not None
    assert msub[1][2] <= -0.35 + 1e-9


def test_reach_envelope_radius_tightened_to_racket_span() -> None:
    """击球判定半径应与球拍可及范围一致，拒绝 1.05m 以外的隔空命中。"""
    assert physics.REACH_HORIZ_RADIUS == pytest.approx(1.05)
    assert physics.REACH_SWEET_RADIUS < physics.REACH_HORIZ_RADIUS

    # 距离球员中心 1.0m 的横穿线段可以命中
    near = physics.swept_segment_cylinder_intersect(
        (1.0, 1.5, 2.5), (1.0, 1.5, 5.5), 0.0, 4.0
    )
    assert near is not None

    # 距离 1.15m 的横穿线段超出 1.05m 半径，不得命中
    far = physics.swept_segment_cylinder_intersect(
        (1.15, 1.5, 2.5), (1.15, 1.5, 5.5), 0.0, 4.0
    )
    assert far is None

    # 垂直范围外同样不得命中
    low = physics.swept_segment_cylinder_intersect(
        (0.0, 0.10, 2.5), (0.0, 0.10, 5.5), 0.0, 4.0
    )
    high = physics.swept_segment_cylinder_intersect(
        (0.0, 2.90, 2.5), (0.0, 2.90, 5.5), 0.0, 4.0
    )
    assert low is None and high is None


# ---------------------------------------------------------------------------
# 2. 真实对局不变量
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def match_replays() -> dict[str, dict[str, Any]]:
    """Run built-in sample bot self-play matches once per module. 固定种子保证可复现。"""
    sample_bot = str(REPO_ROOT / "bots" / "sample_bot.py")
    return {
        "sample_self_play_s42": runner.run_match(
            sample_bot,
            sample_bot,
            seed=42,
            best_of=1,
        ),
        "sample_self_play_s2026": runner.run_match(
            sample_bot,
            sample_bot,
            seed=2026,
            best_of=1,
        ),
    }


def test_match_replays_pass_schema(match_replays: dict[str, dict[str, Any]]) -> None:
    """两组真实对局回放均应通过 replay schema 校验。"""
    for label, replay in match_replays.items():
        _assert_valid_replay(replay, label)


def test_match_physics_invariants(match_replays: dict[str, dict[str, Any]]) -> None:
    """真实对局物理不变量：禁击带、球员离网距离、反应时间与网前连击。"""
    for label, replay in match_replays.items():
        hit_events = [
            ev for ev in replay["events"] if ev["type"] in ("serve", "hit")
        ]
        assert hit_events, f"{label}: no serve/hit events found"

        # 两次击球间隔（按时间排序的所有 serve+hit 事件）须满足反应窗口。
        # hit 事件 time 记录精确接触时刻 sim_time + tau*DT，仅扣除 4 位小数舍入误差。
        min_gap = physics.REACTION_TIME - 5e-4
        ordered = sorted(hit_events, key=lambda e: (e["time"], e["frame"]))
        for prev, cur in zip(ordered, ordered[1:]):
            gap = cur["time"] - prev["time"]
            assert gap >= min_gap - 1e-9, (
                f"{label}: consecutive contacts only {gap:.4f}s apart "
                f"(prev={prev['type']}@{prev['time']} pos={prev['pos']}, "
                f"cur={cur['type']}@{cur['time']} pos={cur['pos']})"
            )

        # 所有击球点必须 |z| >= 0.35（禁击带外）
        for ev in hit_events:
            assert abs(ev["pos"][2]) >= physics.HIT_ZONE_MIN_Z - 5e-4, (
                f"{label}: {ev['type']} at t={ev['time']} pos_z={ev['pos'][2]} "
                f"inside net-front dead zone"
            )

        # 回合击球点必须位于击球方 1.05m 水平/垂直可达包络内，且事件时间落在
        # 事件帧与下一帧之间（真实接触时刻，而非滞后一帧的挥拍进度）。
        for ev in hit_events:
            if ev["type"] != "hit":
                continue
            k = ev["frame"]
            fr = replay["frames"][k]
            px, pz = (fr[7], fr[8]) if ev["player"] == 0 else (fr[13], fr[14])
            horiz = math.hypot(ev["pos"][0] - px, ev["pos"][2] - pz)
            # 帧位置为帧初采样，子步内球员最多移动约 2*v_max*DT ≈ 0.1m
            assert horiz <= physics.REACH_HORIZ_RADIUS + 0.12, (
                f"{label}: hit at t={ev['time']} is {horiz:.3f}m from player centre "
                f"(> {physics.REACH_HORIZ_RADIUS}m + frame tolerance)"
            )
            assert physics.REACH_Y_MIN - 1e-6 <= ev["pos"][1] <= physics.REACH_Y_MAX + 1e-6
            t0 = fr[0]
            t1 = (
                replay["frames"][k + 1][0]
                if k + 1 < len(replay["frames"])
                else t0 + 2.0 * DT + 1e-6
            )
            assert t0 - 1e-4 <= ev["time"] <= t1 + 1e-4, (
                f"{label}: hit time {ev['time']} outside frame [{t0}, {t1}]"
            )

        # 所有帧中双方球员 |z| >= 0.75
        for frame in replay["frames"]:
            p0_z = abs(frame[8])
            p1_z = abs(frame[14])
            assert p0_z >= physics.PLAYER_MIN_Z - 1e-3, (
                f"{label}: p0 |z|={p0_z} < PLAYER_MIN_Z at t={frame[0]}"
            )
            assert p1_z >= physics.PLAYER_MIN_Z - 1e-3, (
                f"{label}: p1 |z|={p1_z} < PLAYER_MIN_Z at t={frame[0]}"
            )

        # 不存在连续 3 拍及以上、相邻间隔 < 0.10s 且击球点均 |z| < 1.0 的网前极速连击。
        # 反应窗口（>= 0.20s）本身已排除同帧/相邻子步互打；此处再保留网前专项哨兵，
        # 允许合法的高水平网前快节奏对拉（间隔贴近 0.20s），但拒绝亚 0.10s 连击。
        rally_log: list[dict[str, Any]] = []
        rapid_run: list[dict[str, Any]] = []
        for ev in replay["events"]:
            if ev["type"] in ("point", "game_end", "match_end", "side_switch"):
                rally_log.clear()
                rapid_run.clear()
                continue
            if ev["type"] not in ("serve", "hit"):
                continue
            rally_log.append(ev)
            near_net = abs(ev["pos"][2]) < 1.0
            if not near_net:
                rapid_run.clear()
                continue
            if rapid_run and (ev["time"] - rapid_run[-1]["time"]) < 0.10:
                rapid_run.append(ev)
            else:
                rapid_run = [ev]
            assert len(rapid_run) <= 1, (
                f"{label}: sub-0.10s net-front burst at "
                + ", ".join(
                    f"{e['type']}#{e['player']}@t={e['time']},z={e['pos'][2]}"
                    for e in rapid_run
                )
            )
            assert len(rally_log) >= len(rapid_run)


# ---------------------------------------------------------------------------
# 3. 拍面角度物理
# ---------------------------------------------------------------------------

CLEARANCE_CASES = [
    (ShotType.SMASH, (0.2, 2.4, 2.8), -1.5, -4.2),
    (ShotType.DROP, (0.4, 2.1, 4.5), -1.6, -1.8),
    (ShotType.DRIVE, (-0.5, 1.8, 3.2), 1.6, -4.5),
    (ShotType.NET, (0.4, 1.9, 1.2), -1.2, -1.2),
]

FIXED_CASES = [
    (ShotType.CLEAR, (0.5, 2.0, 5.2), -1.8, -5.8),
    (ShotType.LOB, (-0.7, 0.9, 1.4), 1.7, -5.6),
]


def _solve_noiseless(
    shot_type: ShotType,
    pos: tuple[float, float, float],
    target_x: float,
    target_z: float,
    face_angle: float,
) -> physics.ShotSolution:
    return physics.solve_shot_velocity(
        start_pos=pos,
        target_x=target_x,
        target_z=target_z,
        shot_type=shot_type,
        stamina=100.0,
        reach_dist=0.0,
        player_speed=0.0,
        rng=None,
        noise_enabled=False,
        face_angle=face_angle,
    )


@pytest.mark.parametrize(("shot_type", "pos", "target_x", "target_z"), CLEARANCE_CASES)
def test_face_angle_clearance_mode_physics(
    shot_type: ShotType,
    pos: tuple[float, float, float],
    target_x: float,
    target_z: float,
) -> None:
    """clearance 球种：open 仰角/过网高度更高且更慢；closed 更低且更快。"""
    closed = _solve_noiseless(shot_type, pos, target_x, target_z, -30.0)
    neutral = _solve_noiseless(shot_type, pos, target_x, target_z, 0.0)
    opened = _solve_noiseless(shot_type, pos, target_x, target_z, 30.0)

    assert closed.face_angle == pytest.approx(-30.0)
    assert neutral.face_angle == pytest.approx(0.0)
    assert opened.face_angle == pytest.approx(30.0)
    assert neutral.shot_type == shot_type

    # 角度与过网高度单调递增
    assert closed.angle_deg < neutral.angle_deg < opened.angle_deg, (
        f"{shot_type}: angles closed/neutral/open = "
        f"{closed.angle_deg:.3f}/{neutral.angle_deg:.3f}/{opened.angle_deg:.3f}"
    )
    assert closed.net_cross_y is not None
    assert neutral.net_cross_y is not None
    assert opened.net_cross_y is not None
    assert closed.net_cross_y < neutral.net_cross_y < opened.net_cross_y, (
        f"{shot_type}: net_cross_y closed/neutral/open = "
        f"{closed.net_cross_y:.3f}/{neutral.net_cross_y:.3f}/{opened.net_cross_y:.3f}"
    )

    # 球速：closed 更快，open 更慢
    assert closed.speed > neutral.speed > opened.speed, (
        f"{shot_type}: speeds closed/neutral/open = "
        f"{closed.speed:.3f}/{neutral.speed:.3f}/{opened.speed:.3f}"
    )

    # 实际 RK4 飞行：三者均不触网且无噪声落点误差 < 0.15m
    for label, sol in (("closed", closed), ("neutral", neutral), ("open", opened)):
        landing, crossed_net, hit_net, y_at_net = _simulate_flight(pos, sol)
        assert landing is not None, f"{shot_type} {label} never landed"
        assert crossed_net, f"{shot_type} {label} never crossed net"
        assert not hit_net, (
            f"{shot_type} {label} clipped net: y_at_net={y_at_net}, "
            f"need >= net height"
        )
        err = math.hypot(landing[0] - target_x, landing[2] - target_z)
        assert err < 0.15, (
            f"{shot_type} {label} landing error {err:.4f} m exceeds 0.15 m"
        )


@pytest.mark.parametrize(("shot_type", "pos", "target_x", "target_z"), FIXED_CASES)
def test_face_angle_fixed_angle_shots(
    shot_type: ShotType,
    pos: tuple[float, float, float],
    target_x: float,
    target_z: float,
) -> None:
    """固定仰角球种 CLEAR/LOB：closed 仰角更低，open 仰角与过网高度更高。"""
    closed = _solve_noiseless(shot_type, pos, target_x, target_z, -22.5)
    neutral = _solve_noiseless(shot_type, pos, target_x, target_z, 0.0)
    opened = _solve_noiseless(shot_type, pos, target_x, target_z, 22.5)

    assert closed.face_angle == pytest.approx(-22.5)
    assert neutral.face_angle == pytest.approx(0.0)
    assert opened.face_angle == pytest.approx(22.5)

    assert closed.angle_deg < neutral.angle_deg <= opened.angle_deg, (
        f"{shot_type}: angle_deg closed/neutral/open = "
        f"{closed.angle_deg:.3f}/{neutral.angle_deg:.3f}/{opened.angle_deg:.3f}"
    )
    assert closed.net_cross_y is not None
    assert neutral.net_cross_y is not None
    assert opened.net_cross_y is not None
    assert closed.net_cross_y < neutral.net_cross_y <= opened.net_cross_y, (
        f"{shot_type}: net_cross_y closed/neutral/open = "
        f"{closed.net_cross_y:.3f}/{neutral.net_cross_y:.3f}/{opened.net_cross_y:.3f}"
    )

    for label, sol in (("closed", closed), ("neutral", neutral), ("open", opened)):
        landing, crossed_net, hit_net, y_at_net = _simulate_flight(pos, sol)
        assert landing is not None, f"{shot_type} {label} never landed"
        assert crossed_net, f"{shot_type} {label} never crossed net"
        assert not hit_net, (
            f"{shot_type} {label} clipped net: y_at_net={y_at_net}"
        )
        err = math.hypot(landing[0] - target_x, landing[2] - target_z)
        assert err < 0.15, (
            f"{shot_type} {label} landing error {err:.4f} m exceeds 0.15 m"
        )


def test_face_angle_default_zero_matches_legacy_behavior() -> None:
    """不传 face_angle 与显式 face_angle=0 的解完全一致（向后兼容）。"""
    pos = (0.4, 2.1, 4.5)
    default_sol = physics.solve_shot_velocity(
        pos, -1.6, -1.8, ShotType.DROP,
        stamina=100.0, rng=None, noise_enabled=False,
    )
    zero_sol = physics.solve_shot_velocity(
        pos, -1.6, -1.8, ShotType.DROP,
        stamina=100.0, rng=None, noise_enabled=False, face_angle=0.0,
    )
    assert default_sol.face_angle == 0.0
    assert default_sol.vx == pytest.approx(zero_sol.vx, abs=1e-12)
    assert default_sol.vy == pytest.approx(zero_sol.vy, abs=1e-12)
    assert default_sol.vz == pytest.approx(zero_sol.vz, abs=1e-12)
    assert default_sol.angle_deg == pytest.approx(zero_sol.angle_deg, abs=1e-12)
    assert default_sol.speed == pytest.approx(zero_sol.speed, abs=1e-12)


# ---------------------------------------------------------------------------
# 4. 拍面噪声
# ---------------------------------------------------------------------------


def test_compute_noise_sigma_face_angle_scaling() -> None:
    """|face|=45 时噪声 sigma 为 0 时的 1.30 倍，且正负对称。"""
    base_args = (ShotType.SMASH, 80.0, 0.3, 0.2, 2.0, False)
    s0 = physics.compute_noise_sigma(*base_args, face_angle=0.0)
    s_pos45 = physics.compute_noise_sigma(*base_args, face_angle=45.0)
    s_neg45 = physics.compute_noise_sigma(*base_args, face_angle=-45.0)
    assert s_pos45 == pytest.approx(s0 * 1.30, rel=1e-12)
    assert s_neg45 == pytest.approx(s_pos45, rel=1e-12)

    # ±30 与公式 1 + 0.30 * (|fa|/45)^1.5 一致且对称
    s_pos30 = physics.compute_noise_sigma(*base_args, face_angle=30.0)
    s_neg30 = physics.compute_noise_sigma(*base_args, face_angle=-30.0)
    expected = s0 * (1.0 + 0.30 * (30.0 / 45.0) ** 1.5)
    assert s_pos30 == pytest.approx(expected, rel=1e-12)
    assert s_neg30 == pytest.approx(s_pos30, rel=1e-12)

    # 越界角度按 ±45 钳制
    assert physics.compute_noise_sigma(*base_args, face_angle=90.0) == pytest.approx(
        s_pos45, rel=1e-12
    )
    assert physics.compute_noise_sigma(*base_args, face_angle=-90.0) == pytest.approx(
        s_neg45, rel=1e-12
    )


def test_face_angle_changes_noisy_target_with_same_seed() -> None:
    """同一 seed + noise_enabled=True 下，face=0 与 face=30 的落点噪声结果不同。"""
    pos = (0.4, 2.1, 4.5)

    def solve(face: float) -> physics.ShotSolution:
        return physics.solve_shot_velocity(
            pos, -1.6, -1.8, ShotType.DROP,
            stamina=100.0, rng=random.Random(12345), noise_enabled=True,
            face_angle=face,
        )

    sol0 = solve(0.0)
    sol0_repeat = solve(0.0)
    sol30 = solve(30.0)

    # 同 face 同 seed 应确定性复现
    assert sol0.target_x == pytest.approx(sol0_repeat.target_x, abs=1e-12)
    assert sol0.target_z == pytest.approx(sol0_repeat.target_z, abs=1e-12)
    # 不同 face 的落点噪声不同（sigma 更大，采到不同偏移）
    assert sol0.target_x != pytest.approx(sol30.target_x, abs=1e-9)
    assert sol0.target_z != pytest.approx(sol30.target_z, abs=1e-9)
    # 意图落点保持一致
    assert sol0.intended_x == pytest.approx(sol30.intended_x)
    assert sol0.intended_z == pytest.approx(sol30.intended_z)


# ---------------------------------------------------------------------------
# 5. 镜像不变性
# ---------------------------------------------------------------------------

MIRROR_CASES = CLEARANCE_CASES + FIXED_CASES


@pytest.mark.parametrize(("shot_type", "pos", "target_x", "target_z"), MIRROR_CASES)
def test_face_angle_mirror_invariance(
    shot_type: ShotType,
    pos: tuple[float, float, float],
    target_x: float,
    target_z: float,
) -> None:
    """side=+1 几何与其 Z 轴镜像（z->-z）的 side=-1 几何解互为镜像。"""
    for face in (-30.0, 0.0, 30.0):
        sol_pos = _solve_noiseless(shot_type, pos, target_x, target_z, face)
        mirrored_pos = (pos[0], pos[1], -pos[2])
        sol_neg = _solve_noiseless(shot_type, mirrored_pos, target_x, -target_z, face)

        # vx 不变、vz 反号、vy 不变
        assert sol_pos.vx == pytest.approx(sol_neg.vx, abs=1e-6)
        assert sol_pos.vy == pytest.approx(sol_neg.vy, abs=1e-6)
        assert sol_pos.vz == pytest.approx(-sol_neg.vz, abs=1e-6)
        # 仰角、速度、生效拍面角一致
        assert sol_pos.angle_deg == pytest.approx(sol_neg.angle_deg, abs=1e-6)
        assert sol_pos.speed == pytest.approx(sol_neg.speed, abs=1e-6)
        assert sol_pos.face_angle == pytest.approx(sol_neg.face_angle, abs=1e-9)


# ---------------------------------------------------------------------------
# 6. SDK / sandbox / schema
# ---------------------------------------------------------------------------


def test_action_hit_face_angle_default_and_clamping() -> None:
    """Action.hit 默认 face_angle=0，越界值钳制到 [-45, 45]。"""
    assert FACE_ANGLE_MIN_DEG == -45.0
    assert FACE_ANGLE_MAX_DEG == 45.0

    a_default = Action.hit(ShotType.CLEAR, 1.0, -5.0)
    assert a_default.kind == ActionType.HIT
    assert a_default.face_angle == 0.0

    a_str = Action.hit("DROP", 1.0, -3.0)
    assert a_str.face_angle == 0.0

    a_stay = Action.stay()
    assert a_stay.face_angle == 0.0

    # 直接构造 Action 默认值也为 0.0，并应用同样的钳制
    assert Action(kind=ActionType.HIT, shot_type=ShotType.CLEAR).face_angle == 0.0
    assert Action(
        kind=ActionType.HIT, shot_type=ShotType.CLEAR, face_angle=60.0
    ).face_angle == 45.0

    assert Action.hit(ShotType.DROP, 0.0, -3.0, face_angle=90).face_angle == 45.0
    assert Action.hit(ShotType.DROP, 0.0, -3.0, face_angle=46).face_angle == 45.0
    assert Action.hit(ShotType.DROP, 0.0, -3.0, face_angle=-90).face_angle == -45.0
    assert Action.hit(ShotType.DROP, 0.0, -3.0, face_angle=-46).face_angle == -45.0
    assert Action.hit(ShotType.DROP, 0.0, -3.0, face_angle=17.5).face_angle == pytest.approx(
        17.5
    )


def test_action_hit_face_angle_rejects_non_finite() -> None:
    """NaN / inf 拍面角必须抛出 ValueError。"""
    for bad in (math.nan, math.inf, -math.inf):
        with pytest.raises(ValueError):
            Action.hit(ShotType.CLEAR, 0.0, -5.0, face_angle=bad)
        with pytest.raises(ValueError):
            Action(kind=ActionType.HIT, shot_type=ShotType.CLEAR, face_angle=bad)

    # 非有限目标点同样拒绝
    with pytest.raises(ValueError):
        Action.hit(ShotType.CLEAR, math.nan, -5.0, face_angle=0.0)


def test_denormalize_action_preserves_face_angle_on_both_sides() -> None:
    """镜像半场时 face_angle 符号不变（垂直拍面俯仰，不随 180° yaw 翻转）。"""
    for face in (-45.0, -18.5, 0.0, 22.5, 45.0):
        action = Action.hit(ShotType.DRIVE, 1.25, -3.5, face_angle=face)
        for side in (1, -1):
            world_action = sandbox.denormalize_action(action, side)
            assert world_action.kind == ActionType.HIT
            assert world_action.shot_type == ShotType.DRIVE
            assert world_action.face_angle == pytest.approx(face)
            assert world_action.target_x == pytest.approx(side * 1.25)
            assert world_action.target_z == pytest.approx(side * -3.5)

    # STAY / MOVE_TO 不受影响，且 MOVE_TO 仍正常镜像
    assert sandbox.denormalize_action(Action.stay(), -1).kind == ActionType.STAY
    moved = sandbox.denormalize_action(Action.move_to(1.0, 2.0), -1)
    assert moved.kind == ActionType.MOVE_TO
    assert moved.target_x == pytest.approx(-1.0)
    assert moved.target_z == pytest.approx(-2.0)


def test_mock_replay_face_angle_schema_optional_and_bounded() -> None:
    """mock_replay 深拷贝后 serve/hit 加合法 face_angle 仍通过，越界值 46 不通过。"""
    mock = json.loads(MOCK_REPLAY_PATH.read_text(encoding="utf-8"))
    _assert_valid_replay(mock, "mock_replay_original")

    # 原 mock 未包含 face_angle 也必须合法（旧回放兼容）
    serve_ev = next(ev for ev in mock["events"] if ev["type"] == "serve")
    hit_ev = next(ev for ev in mock["events"] if ev["type"] == "hit")
    assert "face_angle" not in serve_ev and "face_angle" not in hit_ev

    with_face = copy.deepcopy(mock)
    w_serve = next(ev for ev in with_face["events"] if ev["type"] == "serve")
    w_hit = next(ev for ev in with_face["events"] if ev["type"] == "hit")
    w_serve["face_angle"] = -18.5
    w_hit["face_angle"] = 18.5
    errors = _schema_errors(with_face)
    assert not errors, (
        "mock replay with face_angle should remain schema-valid: "
        + "; ".join(f"{list(e.path)}: {e.message}" for e in errors[:5])
    )

    # 越界值 46 不通过
    for bad_value in (46, -46, "open"):
        bad = copy.deepcopy(mock)
        b_hit = next(ev for ev in bad["events"] if ev["type"] == "hit")
        b_hit["face_angle"] = bad_value
        assert _schema_errors(bad), (
            f"mock replay with invalid face_angle={bad_value!r} should fail schema"
        )


class _FixedFaceAngleBot(BaseBot):
    """Minimal bot used to check engine echo of face_angle in serve/hit events."""

    name = "FixedFaceAngleBot"
    serve_face_angle = -20.0
    hit_face_angle = 16.5

    def act(self, obs: Any) -> Action:
        if obs.phase == "SERVE" and obs.is_my_serve:
            tx = -1.2 if obs.service_court == "right" else 1.2
            return Action.hit(
                ShotType.SERVE_SHORT, tx, -2.6, face_angle=self.serve_face_angle
            )
        if obs.phase == "RALLY" and obs.can_hit:
            return Action.hit(
                ShotType.DRIVE, 0.0, -4.0, face_angle=self.hit_face_angle
            )
        return Action.stay()


def test_engine_echoes_face_angle_in_events() -> None:
    """最小自定义 bot 通过 MatchEngine 验证 serve/hit 事件回传 face_angle。"""
    replay, stats = engine.run_match(
        _FixedFaceAngleBot(),
        _FixedFaceAngleBot(),
        bot0_class="tests.FixedFaceAngleBot",
        bot1_class="tests.FixedFaceAngleBot",
        seed=7,
        best_of=1,
        use_thread_timeout=False,
    )
    _assert_valid_replay(replay, "engine_fixed_face_angle")

    serve_events = [ev for ev in replay["events"] if ev["type"] == "serve"]
    hit_events = [ev for ev in replay["events"] if ev["type"] == "hit"]
    assert serve_events, "expected at least one serve event"
    assert hit_events, "expected at least one rally hit event"

    for ev in serve_events:
        assert ev.get("face_angle") == pytest.approx(-20.0)
    for ev in hit_events:
        assert ev.get("face_angle") == pytest.approx(16.5)
    assert not stats.warnings or all("error" not in w.lower() for w in stats.warnings)


# ---------------------------------------------------------------------------
# 7. target_apex_m SDK validation / sandbox passthrough / engine wiring
# ---------------------------------------------------------------------------


def test_action_hit_target_apex_default_and_validation() -> None:
    """Action.hit 的 target_apex_m 默认 None，合法正值保留，非有限或非正值抛错。"""
    a_default = Action.hit(ShotType.CLEAR, 1.0, -5.0)
    assert a_default.target_apex_m is None
    assert Action.stay().target_apex_m is None

    a_apex = Action.hit(ShotType.CLEAR, 1.0, -5.0, face_angle=6.0, target_apex_m=3.8)
    assert a_apex.target_apex_m == pytest.approx(3.8)
    assert a_apex.face_angle == pytest.approx(6.0)
    assert Action(kind=ActionType.HIT, shot_type=ShotType.CLEAR, target_apex_m=4.1).target_apex_m == pytest.approx(4.1)

    for bad in (math.nan, math.inf, -math.inf, 0.0, -0.5):
        with pytest.raises(ValueError):
            Action.hit(ShotType.CLEAR, 0.0, -5.0, target_apex_m=bad)
        with pytest.raises(ValueError):
            Action(kind=ActionType.HIT, shot_type=ShotType.CLEAR, target_apex_m=bad)


def test_denormalize_action_preserves_target_apex_on_both_sides() -> None:
    """world 坐标转换后 target_apex_m 不丢失且不随半场镜像翻转。"""
    for side in (1, -1):
        action = Action.hit(ShotType.CLEAR, 1.25, -5.6, face_angle=8.0, target_apex_m=3.8)
        world_action = sandbox.denormalize_action(action, side)
        assert world_action.kind == ActionType.HIT
        assert world_action.shot_type == ShotType.CLEAR
        assert world_action.target_x == pytest.approx(side * 1.25)
        assert world_action.target_z == pytest.approx(side * -5.6)
        assert world_action.face_angle == pytest.approx(8.0)
        assert world_action.target_apex_m == pytest.approx(3.8)

    # 未设置该字段时仍为 None
    plain = sandbox.denormalize_action(Action.hit(ShotType.CLEAR, 1.0, -5.0), -1)
    assert plain.target_apex_m is None


class _ApexClearBot(BaseBot):
    """Custom bot that always plays CLEAR with a 3.8 m target apex in rallies."""

    name = "ApexClearBot"
    target_apex_m = 3.8

    def act(self, obs: Any) -> Action:
        if obs.phase == "SERVE" and obs.is_my_serve:
            tx = -1.2 if obs.service_court == "right" else 1.2
            return Action.hit(ShotType.SERVE_SHORT, tx, -2.6)
        if obs.phase != "RALLY":
            return Action.stay()
        if obs.can_hit:
            return Action.hit(
                ShotType.CLEAR, 0.0, -5.5, target_apex_m=self.target_apex_m
            )
        sh = obs.shuttle
        if sh.vz > 0.20 or (sh.z > 0.50 and sh.vz > -0.50):
            return Action.move_to(
                max(-2.3, min(2.3, sh.x + sh.vx * 0.15)),
                max(0.90, min(6.2, sh.z + sh.vz * 0.15)),
            )
        return Action.move_to(0.0, 3.4)


def _flight_peak(pos: list[float], vel: list[float]) -> float:
    x, y, z = pos
    vx, vy, vz = vel
    peak = y
    for _ in range(1500):
        nx, ny, nz, nvx, nvy, nvz = physics.rk4_step_3d(x, y, z, vx, vy, vz, physics.DT)
        if ny > peak:
            peak = ny
        if ny <= 0.0:
            break
        x, y, z, vx, vy, vz = nx, ny, nz, nvx, nvy, nvz
    return peak


def test_engine_passes_target_apex_through_to_clear_flights() -> None:
    """最小自定义 bot 通过 MatchEngine 验证 target_apex_m 透传到 CLEAR 轨迹。"""
    replay, stats = engine.run_match(
        _ApexClearBot(),
        _ApexClearBot(),
        bot0_class="tests.ApexClearBot",
        bot1_class="tests.ApexClearBot",
        seed=7,
        best_of=1,
        use_thread_timeout=False,
    )
    _assert_valid_replay(replay, "engine_target_apex")

    clear_hits = [
        ev for ev in replay["events"] if ev["type"] == "hit" and ev["shot_type"] == "CLEAR"
    ]
    assert clear_hits, "expected at least one CLEAR rally hit"

    peaks = [_flight_peak(ev["pos"], ev["vel"]) for ev in clear_hits]
    near_target = [p for p in peaks if abs(p - 3.8) <= 0.15]
    # The requested 3.8 m apex reaches the flight for the vast majority of hits;
    # only extreme noisy/mishit targets or very low near-net contacts are
    # physically bounded to a different minimum apex.
    assert len(near_target) >= 0.8 * len(peaks)
    assert abs(peaks[len(peaks) // 2] - 3.8) <= 0.15
    # Always well below the legacy ~8 m default CLEAR apex.
    assert max(peaks) < 6.5, f"CLEAR apex {max(peaks):.2f} m not mid-high"
    assert min(peaks) > 3.0
    assert not stats.warnings or all("error" not in w.lower() for w in stats.warnings)


def test_smash_height_power_and_windup_scaling() -> None:
    """中等高度或仓促起手的扣杀威力应低于高点满蓄力扣杀，过低或起手不足时降级为平抽。"""
    y_net = physics.net_height_at(0.0)
    # 低于最低有效扣杀高度 -> 降级为 DRIVE
    too_low = physics.solve_shot_velocity(
        start_pos=(0.0, y_net + physics.SMASH_MIN_NET_MARGIN - 0.02, 2.5),
        target_x=1.2,
        target_z=-4.5,
        shot_type=ShotType.SMASH,
        noise_enabled=False,
    )
    assert too_low.shot_type == ShotType.DRIVE
    assert too_low.is_mishit

    # 起手蓄力不足阈值 -> 降级为 DRIVE
    rushed_fail = physics.solve_shot_velocity(
        start_pos=(0.0, 2.45, 2.5),
        target_x=1.2,
        target_z=-4.5,
        shot_type=ShotType.SMASH,
        noise_enabled=False,
        windup_ratio=physics.SMASH_WINDUP_MIN_RATIO - 0.10,
    )
    assert rushed_fail.shot_type == ShotType.DRIVE
    assert rushed_fail.is_mishit

    # 中等高度扣杀慢于高点满蓄力扣杀；部分起手慢于满起手
    mid_smash = physics.solve_shot_velocity(
        start_pos=(0.0, 2.00, 2.5),
        target_x=1.2,
        target_z=-4.5,
        shot_type=ShotType.SMASH,
        noise_enabled=False,
        face_angle=-10.0,
        windup_ratio=1.0,
    )
    high_smash = physics.solve_shot_velocity(
        start_pos=(0.0, 2.55, 2.5),
        target_x=1.2,
        target_z=-4.5,
        shot_type=ShotType.SMASH,
        noise_enabled=False,
        face_angle=-10.0,
        windup_ratio=1.0,
    )
    partial_smash = physics.solve_shot_velocity(
        start_pos=(0.0, 2.55, 2.5),
        target_x=1.2,
        target_z=-4.5,
        shot_type=ShotType.SMASH,
        noise_enabled=False,
        face_angle=-10.0,
        windup_ratio=0.60,
    )
    assert mid_smash.shot_type == ShotType.SMASH
    assert high_smash.shot_type == ShotType.SMASH
    assert partial_smash.shot_type == ShotType.SMASH
    assert mid_smash.speed < high_smash.speed
    assert partial_smash.speed < high_smash.speed


def test_engine_smash_has_visible_windup_before_contact() -> None:
    """真实对局中 SMASH 击球前应先进入 STATE_SWING 起手蓄力，而非 0 帧瞬发。"""
    from bots.sample_bot import SampleBot

    replay, _ = engine.run_match(
        SampleBot(),
        SampleBot(),
        bot0_class="bots.SampleBot",
        bot1_class="bots.SampleBot",
        seed=42,
        best_of=1,
        use_thread_timeout=False,
    )
    _assert_valid_replay(replay, "smash_windup_verify")
    frames = replay["frames"]
    smashes = [
        ev for ev in replay["events"] if ev["type"] == "hit" and ev["shot_type"] == "SMASH"
    ]
    assert smashes, "expected at least one SMASH in SampleBot vs SampleBot"

    windup_observed = 0
    for ev in smashes:
        k = ev["frame"]
        state_idx = 11 if ev["player"] == 0 else 17
        # 击球前 1-3 帧应已处于 STATE_SWING (2) 起手阶段
        pre_states = [frames[j][state_idx] for j in range(max(0, k - 3), k)]
        if 2 in pre_states:
            windup_observed += 1
    assert windup_observed >= 0.8 * len(smashes), (
        f"only {windup_observed}/{len(smashes)} smashes showed pre-contact windup"
    )
