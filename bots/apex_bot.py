"""ApexBot：最上位速胜型职业选手（全轨迹早点拦截 + 解析空气动力制胜球搜索）。

核心设计理念（完全遵守 SDK 规范，不读取对手内部状态，单帧耗时 < 0.3ms，远低于 20ms 预算）：
1. **全轨迹早点拦截（Early Trajectory Interception）**：
   - 沿 RK4 3D 轨迹前向扫描所有可达的甜区击球点，按击球高度、站位稳定度与提前抢点
     收益综合评分，主动迎球抢占高点与网前高点，把对手的回位时间压缩到极限。
2. **解析空气动力制胜球搜索（Analytical Drag-Physics Winner Search）**：
   - 在 `can_hit` 帧构造覆盖全场的战术候选球（高点陡角重杀、零蓄力闭拍爆抽、贴网锐角
     扑球、前场急坠劈吊、平高/防守高远）；
   - 利用精确指数阻力坐标 u(d) = (exp(k*d) - 1) / k 闭式求解每拍真实飞行时间、所需初速
     与过网净空，结合引擎同款 `compute_noise_sigma` 动态收紧安全边线余量（几乎零失误）；
   - 直接计算对手「可达半径 vs 落点距离」的制胜余量（Kill Margin），优先选择一拍钉死
     或两拍大对角调动绝杀的线路。
3. **动态随球压迫回位（Shot-Aware Recovery）**：
   - 放网/劈吊/短发后前压中前场（z ≈ 2.45）准备网前直接扑杀；
   - 重杀/快抽后稳守中前场（z ≈ 2.85）截杀挡网与连续平抽；
   - 仅在被动高远/挑球后回撤中后场（z ≈ 3.40），兼顾体力节省与持续压制。
4. **精准发球与接发抢攻**：
   - 交替使用贴线闭拍短发球（迫使对手起球）与低平偷后场高发球，配合接发早点抢抽/扑网
     实现 2~5 拍速胜。
"""

from __future__ import annotations

import math
from typing import Any, List, Optional, Tuple

from backend.physics import (
    COURT_HALF_LENGTH,
    COURT_SINGLES_HALF_WIDTH,
    DRAG_K,
    DT,
    FACE_ANGLE_MAX_DEG,
    FACE_CLOSED_CLEARANCE_RATE,
    FACE_CLEARANCE_FLOOR_M,
    FACE_OPEN_CLEARANCE_GAIN_M,
    GRAVITY,
    HIT_ZONE_MIN_Z,
    PLAYER_MIN_Z,
    REACH_HORIZ_RADIUS,
    REACH_SWEET_RADIUS,
    SHOT_SPECS,
    SMASH_FULL_POWER_Y,
    SMASH_LOW_HEIGHT_SPEED_FLOOR,
    SMASH_MIN_NET_MARGIN,
    SMASH_WINDUP_TIME,
    V_MOVE_BASE,
    compute_hit_deviations,
    compute_noise_sigma,
    effective_shot_vmax,
    net_height_at,
    rk4_step_3d,
)
from backend.sdk import Action, BaseBot, Observation, ShotType, STATE_SWING


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


class _TrajectoryPoint:
    __slots__ = ("t", "x", "y", "z", "vx", "vy", "vz")

    def __init__(
        self,
        t: float,
        x: float,
        y: float,
        z: float,
        vx: float,
        vy: float,
        vz: float,
    ) -> None:
        self.t = t
        self.x = x
        self.y = y
        self.z = z
        self.vx = vx
        self.vy = vy
        self.vz = vz


class _FlightPred:
    __slots__ = ("land_x", "land_z", "land_t", "net_hit", "crossed_net", "points")

    def __init__(
        self,
        land_x: float,
        land_z: float,
        land_t: float,
        net_hit: bool,
        crossed_net: bool,
        points: List[_TrajectoryPoint],
    ) -> None:
        self.land_x = land_x
        self.land_z = land_z
        self.land_t = land_t
        self.net_hit = net_hit
        self.crossed_net = crossed_net
        self.points = points


def _predict_trajectory(sh: Any, max_time: float = 2.8) -> _FlightPred:
    """Fast RK4 forward trajectory integration (step = 1/40s, < 0.08ms/call)."""
    x, y, z = sh.x, sh.y, sh.z
    vx, vy, vz = sh.vx, sh.vy, sh.vz
    step = 1.0 / 40.0
    t = 0.0
    crossed_net = z > 0.0
    net_hit = False
    points: List[_TrajectoryPoint] = []

    if z >= HIT_ZONE_MIN_Z and 0.20 <= y <= 2.75:
        points.append(_TrajectoryPoint(0.0, x, y, z, vx, vy, vz))

    steps = int(max_time / step)
    for _ in range(steps):
        nx, ny, nz, nvx, nvy, nvz = rk4_step_3d(x, y, z, vx, vy, vz, step)
        nt = t + step

        if z <= 0.0 < nz or nz <= 0.0 < z:
            denom = nz - z
            tau = (0.0 - z) / denom if abs(denom) > 1e-9 else 0.0
            xc = x + (nx - x) * tau
            yc = y + (ny - y) * tau
            if yc < net_height_at(_clamp(xc, -3.05, 3.05)):
                net_hit = True
                return _FlightPred(xc, 0.0, t + tau * step, True, False, points)
            crossed_net = True

        if ny <= 0.0:
            denom = y - ny
            tau = y / denom if denom > 1e-9 else 1.0
            lx = x + (nx - x) * tau
            lz = z + (nz - z) * tau
            lt = t + tau * step
            return _FlightPred(lx, lz, lt, net_hit, crossed_net, points)

        x, y, z, vx, vy, vz, t = nx, ny, nz, nvx, nvy, nvz, nt
        if z >= HIT_ZONE_MIN_Z and 0.22 <= y <= 2.68:
            points.append(_TrajectoryPoint(t, x, y, z, vx, vy, vz))

    return _FlightPred(x, z, t, net_hit, crossed_net, points)


def _is_out_of_bounds(pred: _FlightPred, margin: float = 0.07) -> bool:
    """True when the shuttle will clearly land out of singles bounds on our side."""
    if pred.net_hit or not pred.crossed_net:
        return False
    return (
        abs(pred.land_x) > COURT_SINGLES_HALF_WIDTH + margin
        or pred.land_z > COURT_HALF_LENGTH + margin
        or pred.land_z < 0.05
    )


def _target_net_clearance(shot_type: ShotType, face_angle: float) -> float:
    base = SHOT_SPECS[shot_type].min_net_clearance
    norm = _clamp(face_angle / FACE_ANGLE_MAX_DEG, -1.0, 1.0)
    if norm >= 0.0:
        return base + FACE_OPEN_CLEARANCE_GAIN_M * norm
    return max(FACE_CLEARANCE_FLOOR_M, base * (1.0 - FACE_CLOSED_CLEARANCE_RATE * (-norm)))


def _estimate_shot_kinematics(
    x0: float,
    y0: float,
    z0: float,
    tx: float,
    tz: float,
    shot_type: ShotType,
    face_angle: float,
    stamina: float,
    player_speed: float,
    is_mishit: bool,
    target_apex_m: Optional[float] = None,
) -> Optional[Tuple[float, float, float]]:
    """Closed-form aerodynamic drag estimate returning (flight_time, launch_speed, net_clearance).

    Uses exact exponential drag distance u(d) = (exp(k*d) - 1) / k (< 2 microseconds/call).
    Returns None if the shot cannot physically clear the net or reach target within v_max.
    """
    dx = tx - x0
    dz = tz - z0
    dist = math.hypot(dx, dz)
    if dist < 0.5 or z0 <= 0.0 or tz >= 0.0:
        return None

    frac = z0 / (z0 - tz)
    d_net = dist * frac
    x_net = x0 + dx * frac
    y_net = net_height_at(_clamp(x_net, -3.05, 3.05))

    spec = SHOT_SPECS[shot_type]
    v_max = effective_shot_vmax(shot_type, stamina, is_mishit)
    if shot_type == ShotType.SMASH:
        smash_min_y = y_net + SMASH_MIN_NET_MARGIN
        if y0 <= smash_min_y:
            return None
        h_frac = _clamp((y0 - smash_min_y) / max(0.15, SMASH_FULL_POWER_Y - smash_min_y), 0.0, 1.0)
        h_scale = SMASH_LOW_HEIGHT_SPEED_FLOOR + (1.0 - SMASH_LOW_HEIGHT_SPEED_FLOOR) * h_frac
        m_scale = _clamp(1.0 - 0.05 * (player_speed - 2.5), 0.85, 1.0) if player_speed > 2.5 else 1.0
        v_max *= h_scale * m_scale

    u_total = (math.exp(DRAG_K * dist) - 1.0) / DRAG_K
    u_net = (math.exp(DRAG_K * d_net) - 1.0) / DRAG_K
    r = _clamp(u_net / max(u_total, 1e-6), 0.05, 0.95)

    if spec.mode == "fixed":
        # High-arc CLEAR / LOB: flight time dominated by vertical apex
        apex = target_apex_m if target_apex_m is not None else (5.8 if shot_type == ShotType.LOB else 5.2)
        t_up = math.sqrt(2.0 * max(0.2, apex - y0) / (GRAVITY * 1.12))
        t_dn = math.sqrt(2.0 * max(0.5, apex) / (GRAVITY * 0.82))
        t_flight = t_up + t_dn
        v_est = min(v_max, u_total / max(0.4, t_flight * 0.65))
        return (t_flight, v_est, max(0.8, apex - y_net))

    # Clearance-mode shots (SMASH, DRIVE, DROP, NET)
    dy_clear = _target_net_clearance(shot_type, face_angle)
    y_c = y_net + dy_clear

    # Straight-line height at the net in drag-distance coordinates
    y_line = y0 * (1.0 - r)
    arc_needed = y_c - y_line

    if arc_needed <= 0.02:
        # Downward line-of-sight shot (high SMASH / steep DRIVE / NET kill): flies near v_max
        slope = (y_c - y0) / max(d_net, 0.3)
        cos_th = 1.0 / math.sqrt(1.0 + slope * slope)
        vh0 = v_max * cos_th * 0.94
        t_flight = u_total / max(vh0, 1.0)
        # Ensure gravity drop over t_flight still lands near target
        return (t_flight, min(v_max, vh0 / max(cos_th, 0.5)), dy_clear)

    # Needs upward arc to clear net at y_c and land at dist
    # Effective gravity is slightly damped by vertical air drag (~0.88 * g)
    g_eff = GRAVITY * 0.88
    t_flight = math.sqrt(2.0 * arc_needed / (g_eff * r * (1.0 - r)))
    vh0 = u_total / max(t_flight, 0.08)
    vy0 = (0.5 * g_eff * t_flight * t_flight - y0) / max(t_flight, 0.08)
    v_req = math.hypot(vh0, vy0)

    if v_req > v_max * 1.04:
        return None
    return (t_flight, v_req, dy_clear)


class ApexBot(BaseBot):
    """最上位速胜型选手：全轨迹抢点拦截 + 解析空气动力制胜球搜索 + 随球压迫回位。"""

    name = "ApexBot"

    def __init__(self) -> None:
        self._seed: int = 0
        self._serve_counter: int = 0
        self._shot_counter: int = 0
        self._smash_lock_until: float = -1.0
        self._last_my_shot: Optional[ShotType] = None
        self._last_my_target: Tuple[float, float] = (0.0, -4.5)
        self._flight: str = "none"

    def on_match_start(self, seed: int, best_of: int) -> None:
        self._seed = seed
        self._serve_counter = 0
        self._shot_counter = 0

    def on_rally_start(self, obs: Observation) -> None:
        self._smash_lock_until = -1.0
        self._last_my_shot = None
        self._last_my_target = (0.0, -4.5)
        self._flight = "none"

    # ------------------------------------------------------------------
    # 主决策入口
    # ------------------------------------------------------------------
    def act(self, obs: Observation) -> Action:
        if obs.phase == "SERVE":
            return self._act_serve(obs)
        if obs.phase != "RALLY":
            return Action.stay()
        return self._act_rally(obs)

    # ------------------------------------------------------------------
    # 发球：贴线低平短发球为主，穿插偷袭底线高发球
    # ------------------------------------------------------------------
    def _act_serve(self, obs: Observation) -> Action:
        if not obs.is_my_serve:
            return Action.stay()
        self._serve_counter += 1
        right = obs.service_court == "right"
        idx = self._serve_counter + self._seed

        # 每 4 球穿插一次偷袭后场边线发球，打乱对手前压接发节奏
        if idx % 4 == 0:
            tx = -2.18 if right else 2.18
            self._last_my_shot = ShotType.SERVE_LONG
            self._last_my_target = (tx, -6.15)
            return Action.hit(ShotType.SERVE_LONG, tx, -6.15, face_angle=-10.0)

        # 主力短发球：交替发向对角外角与中路 T 点，压低过网高度逼对手起球
        if idx % 2 == 0:
            tx = -2.14 if right else 2.14
            tz = -2.18
        else:
            tx = -0.32 if right else 0.32
            tz = -2.16
        self._last_my_shot = ShotType.SERVE_SHORT
        self._last_my_target = (tx, tz)
        return Action.hit(ShotType.SERVE_SHORT, tx, tz, face_angle=-16.0)

    # ------------------------------------------------------------------
    # 回合主循环
    # ------------------------------------------------------------------
    def _act_rally(self, obs: Observation) -> Action:
        sh = obs.shuttle

        # 重杀蓄力期间锁住重心，防止跑动拖断 0.10s 蓄力
        if obs.time < self._smash_lock_until:
            return Action.stay()

        # 更新飞行方向状态
        if sh.vz > 0.35:
            self._flight = "to_me"
        elif sh.vz < -0.35:
            self._flight = "to_opp"

        pred = _predict_trajectory(sh)
        incoming = (self._flight == "to_me" and sh.vz > -0.25) or sh.vz > 0.08

        # 1) 出界 / 挂网球绝不追击，直接得分并回体
        if incoming and (pred.net_hit or _is_out_of_bounds(pred)):
            return Action.stay()

        # 2) 可击球时：判断当前是否为最佳出手时机，若是则执行制胜球搜索
        if obs.can_hit and incoming:
            if self._should_strike_now(obs, pred):
                return self._select_best_shot(obs)

        # 3) 来球在界内：全轨迹早点拦截移动
        if incoming:
            if pred.land_z <= 0.0 and not pred.crossed_net:
                return Action.stay()
            target = self._pick_intercept_point(obs, pred)
            if target is not None:
                tx, tz, t_arr = target
                return self._move_toward(obs, tx, tz, max(0.06, t_arr - 0.14))
            tx = _clamp(pred.land_x, -2.65, 2.65)
            tz = _clamp(pred.land_z, PLAYER_MIN_Z + 0.08, 6.85)
            return self._move_toward(obs, tx, tz, max(0.08, pred.land_t - 0.22))

        # 4) 球飞向对手：根据刚才的出球类型动态随球回位
        return self._recover(obs, pred)

    # ------------------------------------------------------------------
    # 早点拦截选点：在所有可达的甜区轨迹点中挑选最具攻击性的点
    # ------------------------------------------------------------------
    def _pick_intercept_point(
        self, obs: Observation, pred: _FlightPred
    ) -> Optional[Tuple[float, float, float]]:
        me = obs.me
        best_score = -1e9
        best_pt: Optional[Tuple[float, float, float]] = None

        for pt in pred.points:
            if pt.t < 0.02:
                continue
            if not (PLAYER_MIN_Z <= pt.z <= 6.72 and abs(pt.x) <= 2.65):
                continue

            stand_z = _clamp(pt.z + 0.10, PLAYER_MIN_Z + 0.05, 6.75)
            stand_x = _clamp(pt.x, -2.62, 2.62)
            dist = math.hypot(stand_x - me.x, stand_z - me.z)

            avail_t = max(0.0, pt.t - me.recovery_left * 0.78 - 0.08)
            max_reach = 0.52 + avail_t * (V_MOVE_BASE * 0.90)
            if dist > max_reach:
                continue

            if 2.05 <= pt.y <= 2.48:
                h_score = 3.2
            elif 1.65 <= pt.y < 2.05:
                h_score = 2.6
            elif 1.15 <= pt.y < 1.65:
                h_score = 1.9
            elif 0.85 <= pt.y < 1.15:
                h_score = 1.1
            else:
                h_score = 0.2

            if pt.z <= 2.35 and pt.y >= 1.50:
                h_score += 2.2

            early_bonus = -pt.t * 2.1
            move_penalty = -dist * 0.18
            low_penalty = -1.5 if pt.y < 0.75 else 0.0

            score = h_score + early_bonus + move_penalty + low_penalty
            if score > best_score:
                best_score = score
                best_pt = (stand_x, stand_z, pt.t)

        return best_pt

    # ------------------------------------------------------------------
    # 出手时机判断
    # ------------------------------------------------------------------
    def _should_strike_now(self, obs: Observation, pred: _FlightPred) -> bool:
        sh = obs.shuttle
        me = obs.me
        hdist = math.hypot(sh.x - me.x, sh.z - me.z)
        speed = math.hypot(me.vx, me.vz)
        y = sh.y

        if y < 0.68 or pred.land_t < 0.16:
            return True
        if hdist > 0.90 and sh.vz > 0.0 and sh.z > me.z + 0.35:
            return True
        if sh.z <= 2.40 and y >= 1.52 and hdist <= 0.85:
            return True
        if 1.95 <= y <= 2.52 and hdist <= 0.78 and speed <= 3.1:
            return True
        if 1.10 <= y < 1.95 and hdist <= 0.76 and speed <= 3.2:
            return True
        if 0.68 <= y < 1.10 and hdist <= 0.82 and speed <= 3.6:
            return True

        if len(pred.points) >= 2:
            nxt = pred.points[1]
            next_dist = math.hypot(nxt.x - me.x, nxt.z - me.z)
            if next_dist > hdist + 0.05 and hdist <= 0.92:
                return True

        return False

    # ------------------------------------------------------------------
    # 物理精确制胜球搜索
    # ------------------------------------------------------------------
    def _can_full_windup_smash(self, obs: Observation) -> bool:
        """检查 0.10s 蓄力后羽球是否仍在甜区上方，避免引擎降级为 mishit。"""
        sh = obs.shuttle
        me = obs.me
        if me.stamina < 24.0:
            return False
        x, y, z, vx, vy, vz = sh.x, sh.y, sh.z, sh.vx, sh.vy, sh.vz
        # 4 个 1/40s 步长 = 0.10s 蓄力时间
        step = SMASH_WINDUP_TIME / 4.0
        for _ in range(4):
            x, y, z, vx, vy, vz = rk4_step_3d(x, y, z, vx, vy, vz, step)
        if z < HIT_ZONE_MIN_Z:
            return False
        if y < net_height_at(_clamp(x, -3.05, 3.05)) + SMASH_MIN_NET_MARGIN + 0.12:
            return False
        if math.hypot(x - me.x, z - me.z) > REACH_HORIZ_RADIUS - 0.14:
            return False
        return True

    def _select_best_shot(self, obs: Observation) -> Action:
        sh = obs.shuttle
        me = obs.me
        opp = obs.opponent
        self._shot_counter += 1

        reach_dist = math.hypot(sh.x - me.x, sh.z - me.z)
        player_speed = math.hypot(me.vx, me.vz)
        delta_reach, delta_height, is_mishit = compute_hit_deviations(
            reach_dist, sh.y, me.stamina
        )

        candidates = self._generate_candidates(obs, delta_reach)

        best_score = -1e9
        best_action: Optional[Action] = None
        best_choice: Tuple[ShotType, float, float] = (ShotType.DRIVE, 0.0, -5.0)

        opp_s_frac = _clamp(opp.stamina / 100.0, 0.0, 1.0)
        opp_v_eff = V_MOVE_BASE * (0.65 + 0.35 * opp_s_frac)

        for shot_type, tx, tz, fa, apex in candidates:
            sigma = compute_noise_sigma(
                shot_type,
                me.stamina,
                delta_reach,
                delta_height,
                player_speed,
                is_mishit,
                face_angle=fa,
            )
            # 2.35 * sigma 对应 ~99% 界内率，几乎杜绝非受迫性出界
            safe_margin_x = max(0.20, 2.35 * sigma)
            safe_margin_z = max(0.22, 2.35 * sigma)
            clamped_tx = _clamp(
                tx,
                -(COURT_SINGLES_HALF_WIDTH - safe_margin_x),
                COURT_SINGLES_HALF_WIDTH - safe_margin_x,
            )
            clamped_tz = _clamp(
                tz,
                -(COURT_HALF_LENGTH - safe_margin_z),
                -(1.04 + min(0.32, 0.9 * sigma)),
            )

            kin = _estimate_shot_kinematics(
                sh.x,
                sh.y,
                sh.z,
                clamped_tx,
                clamped_tz,
                shot_type,
                fa,
                me.stamina,
                player_speed,
                is_mishit,
                target_apex_m=apex,
            )
            if kin is None:
                continue

            t_flight, est_speed, net_clear = kin
            min_safe_clear = 0.04 + 0.14 * sigma
            if net_clear < min_safe_clear:
                continue

            total_opp_time = t_flight + (SMASH_WINDUP_TIME if shot_type == ShotType.SMASH else 0.0)
            opp_eff_move_t = max(0.0, total_opp_time - opp.recovery_left * 0.78 - 0.10)

            inertia_t = min(0.12, total_opp_time)
            opp_pred_x = _clamp(opp.x + opp.vx * inertia_t * 0.55, -2.7, 2.7)
            opp_pred_z = _clamp(opp.z + opp.vz * inertia_t * 0.55, -6.7, -0.75)

            dist_opp = math.hypot(clamped_tx - opp_pred_x, clamped_tz - opp_pred_z)
            opp_max_reach = REACH_HORIZ_RADIUS + opp_v_eff * opp_eff_move_t
            opp_sweet_reach = REACH_SWEET_RADIUS + opp_v_eff * max(0.0, opp_eff_move_t - 0.12)

            kill_margin = dist_opp - opp_max_reach
            pressure_margin = dist_opp - opp_sweet_reach

            score = 0.0
            if kill_margin > 0.0:
                score += 120.0 + kill_margin * 45.0 - total_opp_time * 18.0
            else:
                score += pressure_margin * 16.0 + dist_opp * 4.5 - total_opp_time * 12.0

            if shot_type in (ShotType.DRIVE, ShotType.SMASH):
                score += min(18.0, est_speed * 0.28)
            elif shot_type == ShotType.NET and sh.z <= 2.45:
                score += 14.0
            elif shot_type == ShotType.DROP and opp.z < -3.45:
                score += 11.0

            if shot_type in (ShotType.CLEAR, ShotType.LOB):
                if me.stamina < 24.0 or reach_dist > 0.88 or sh.y < 0.72:
                    score += 6.0
                else:
                    score -= 22.0

            if shot_type == ShotType.SMASH and me.stamina < 42.0:
                score -= (42.0 - me.stamina) * 0.45

            score -= sigma * 18.0

            if (self._shot_counter % 2 == 0) == (clamped_tx > 0.0):
                score += 0.35

            if score > best_score:
                best_score = score
                best_choice = (shot_type, clamped_tx, clamped_tz)
                best_action = Action.hit(
                    shot_type,
                    clamped_tx,
                    clamped_tz,
                    face_angle=fa,
                    target_apex_m=apex if shot_type in (ShotType.CLEAR, ShotType.LOB) else None,
                )

        if best_action is None:
            open_side = 1.0 if opp.x < 0.0 else -1.0
            if sh.y < 0.95:
                best_action = Action.hit(ShotType.LOB, open_side * 1.95, -5.85, face_angle=8.0)
                best_choice = (ShotType.LOB, open_side * 1.95, -5.85)
            else:
                best_action = Action.hit(
                    ShotType.CLEAR, open_side * 1.95, -5.85, face_angle=0.0, target_apex_m=4.2
                )
                best_choice = (ShotType.CLEAR, open_side * 1.95, -5.85)

        if best_choice[0] == ShotType.SMASH:
            self._smash_lock_until = obs.time + SMASH_WINDUP_TIME + 0.04

        self._last_my_shot = best_choice[0]
        self._last_my_target = (best_choice[1], best_choice[2])
        self._flight = "to_opp"
        return best_action

    def _generate_candidates(
        self, obs: Observation, delta_reach: float
    ) -> List[Tuple[ShotType, float, float, float, Optional[float]]]:
        """构造覆盖全场的战术候选集合（约 12~16 个，总耗时 < 0.05ms）。"""
        sh = obs.shuttle
        opp = obs.opponent
        y = sh.y
        z = sh.z
        cands: List[Tuple[ShotType, float, float, float, Optional[float]]] = []

        open_s = 1.0 if opp.x <= 0.0 else -1.0
        other_s = -open_s

        # 1) 零蓄力平抽/平压爆抽（核心快球武器：70 m/s，无蓄力，回位快）
        if y >= 1.15:
            fa_drive = -28.0 if y >= 1.75 else -18.0
            cands.append((ShotType.DRIVE, open_s * 2.38, -6.15, fa_drive, None))
            cands.append((ShotType.DRIVE, other_s * 2.32, -6.05, fa_drive, None))
            cands.append((ShotType.DRIVE, open_s * 2.38, -4.65, -32.0 if y >= 1.70 else -22.0, None))
            if y >= 1.65:
                cands.append((ShotType.DRIVE, open_s * 2.34, -3.55, -34.0, None))

        # 2) 满蓄力陡角重杀（仅在物理验证可完成完整蓄力时加入，杜绝 mishit 降级）
        if y >= 2.08 and self._can_full_windup_smash(obs):
            cands.append((ShotType.SMASH, open_s * 2.36, -4.25, -28.0, None))
            cands.append((ShotType.SMASH, open_s * 2.36, -5.35, -22.0, None))
            cands.append((ShotType.SMASH, other_s * 2.28, -4.40, -26.0, None))

        # 3) 网前扑杀与贴网放网（sigma=0.08 极高命中率）
        if z <= 3.10:
            fa_net = -22.0 if y >= 1.65 else (-8.0 if y >= 1.30 else 6.0)
            cands.append((ShotType.NET, open_s * 2.24, -1.32, fa_net, None))
            cands.append((ShotType.NET, other_s * 2.18, -1.35, fa_net, None))
            if y >= 1.55 and z <= 2.35:
                cands.append((ShotType.NET, open_s * 2.26, -1.16, -28.0, None))

        # 4) 闭拍急坠劈吊（专克退守后场的对手，0.32s 最快回位）
        if y >= 1.20:
            fa_drop = -26.0 if y >= 1.80 else -14.0
            cands.append((ShotType.DROP, open_s * 2.32, -1.58, fa_drop, None))
            cands.append((ShotType.DROP, other_s * 2.24, -1.65, fa_drop, None))

        # 5) 平高球 / 救球挑后场
        if y < 1.25 or delta_reach > 0.55 or opp.z > -2.35:
            cands.append((ShotType.LOB, open_s * 2.22, -6.10, -8.0 if y >= 1.0 else 10.0, None))
            cands.append((ShotType.CLEAR, open_s * 2.22, -6.10, 0.0, 3.85))
            cands.append((ShotType.CLEAR, other_s * 2.15, -6.05, 0.0, 4.10))

        return cands

    # ------------------------------------------------------------------
    # 跑动与随球压迫回位
    # ------------------------------------------------------------------
    def _move_toward(self, obs: Observation, tx: float, tz: float, budget: float) -> Action:
        me = obs.me
        dx = tx - me.x
        dz = tz - me.z
        dist = math.hypot(dx, dz)
        if dist < 0.045:
            return Action.stay()

        effective_budget = budget - me.recovery_left * 0.78
        avail = max(0.06, effective_budget)
        req = max(0.0, dist - 0.16) / avail
        if req >= 4.5:
            return Action.move_to(tx, tz)
        cap = _clamp(req * 1.18 + 0.35, 1.35, 5.40)
        off = min(0.275, max(0.01, 0.28 * cap / V_MOVE_BASE))
        if dist <= off:
            return Action.move_to(tx, tz)
        inv = 1.0 / dist
        return Action.move_to(me.x + dx * inv * off, me.z + dz * inv * off)

    def _recover(self, obs: Observation, pred: _FlightPred) -> Action:
        if obs.me.state == STATE_SWING:
            return Action.stay()

        last = self._last_my_shot
        lx, _ = self._last_my_target
        rx = _clamp(lx * 0.18, -0.45, 0.45)

        if last in (ShotType.NET, ShotType.DROP, ShotType.SERVE_SHORT):
            rz = 2.48
        elif last in (ShotType.SMASH, ShotType.DRIVE):
            rz = 2.88
        else:
            rz = 3.40

        budget = 0.72
        if obs.shuttle.vz < -0.05 and pred.land_t > 0.0:
            budget = _clamp(0.50 * pred.land_t + 0.25, 0.35, 1.8)
        return self._move_toward(obs, rx, rz, budget)
