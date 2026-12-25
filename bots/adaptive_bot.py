"""AdaptiveBot：会预判落点、节省体力并在线学习对手球风的战术型选手。

核心特性：
1. **物理落点预判**：使用与引擎一致的空气阻力模型（g=9.81, k=0.21）做 RK4
   积分，实时推算羽球落点、过网高度、是否挂网与预计落地时间。
2. **出界不追、按需分配体力**：若预判来球将出界、挂网或落在无法回击的位置，
   原地 `stay()` 不追球，让对手失误并保留/恢复体力；在界内时根据“剩余距离 /
   可用时间”决定跑动速度，时间紧才冲刺，时间充裕时低速移动避免无谓消耗。
3. **结合对手位置与来球高度选球**：高点可杀可吊、对手退深则吊/劈吊前场、
   对手压网则推挑后场空当、网前低于网带时挑高球；击球点过滤避免在拍头
   够不到或过高的位置强行出手造成 mishit。
4. **在线学习对手球风并针对性调整**：
   - 从每一拍来球的出球状态与预测落点反推对手球种（杀/吊/抽/高远/挑/网前），
     统计对手的球种配比、击球站位、落点前后场/左右路偏好；
   - 形成对手画像（强攻型 / 网前型 / 拉吊型 / 全面型）后，实时调整：
     * 回位站位（按对手习惯落点横向预判、按前后场倾向与杀球倾向调整深浅）；
     * 发球长短配比（对网前型/前场施压型多压后场高远发球，对强攻型少给高球）；
     * 球种与落点选择（对强攻型少送中场高球、多用吊/网前调动并压低弧线；
       对网前型多用推挑/高远压后场，避免与其斗网前；对拉吊型加强高点突击；
       对深站位对手增加吊球比例）。
   - `profile_summary()` 可导出当前学到的对手画像与策略参数，便于调试分析。

所有坐标均为 SDK 归一化视角：己方 Z > 0 面向 -Z，对手 Z < 0；同一份代码可
作为双方镜像运行，引擎自动处理换边与视角归一化。
"""

from __future__ import annotations

from collections import deque
import math
from typing import Any, Deque, Dict, Iterable, Optional, Tuple

from backend.sdk import Action, BaseBot, Observation, ShotType, STATE_SWING

# ---------------------------------------------------------------------------
# 物理与场地常量（与 SPEC.md / backend.physics 保持一致，Bot 自包含实现）
# ---------------------------------------------------------------------------
_GRAVITY = 9.81
_DRAG_K = 0.21
_COURT_HALF_W = 2.59
_COURT_HALF_L = 6.70
_SHORT_SERVICE_Z = 1.98
_NET_CENTER_Y = 1.524
_NET_POST_Y = 1.550
_NET_HALF_W = 3.05
_REACH_RADIUS = 1.05
_REACH_Y_MIN = 0.20
_REACH_Y_MAX = 2.75

_PRED_DT = 1.0 / 60.0
_OUT_MARGIN = 0.05  # RK4 预测误差 < 1mm，留 5cm 安全边际判断是否出界

# 各球种落点噪声基准 sigma（用于按自身体力/移动速度动态留出安全边线距离）
_SHOT_SIGMA: Dict[ShotType, float] = {
    ShotType.CLEAR: 0.16,
    ShotType.DROP: 0.12,
    ShotType.SMASH: 0.22,
    ShotType.DRIVE: 0.18,
    ShotType.NET: 0.08,
    ShotType.LOB: 0.16,
}

_RALLY_TYPES = (
    ShotType.SMASH,
    ShotType.DROP,
    ShotType.DRIVE,
    ShotType.CLEAR,
    ShotType.LOB,
    ShotType.NET,
)


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def _net_height_at(x: float) -> Optional[float]:
    """网顶高度（抛物线）；超过网柱外侧返回 None（从网柱外侧飞过不算挂网）。"""
    if abs(x) > _NET_HALF_W:
        return None
    ratio = x / _NET_HALF_W
    return _NET_CENTER_Y + (_NET_POST_Y - _NET_CENTER_Y) * ratio * ratio


class _Prediction:
    """羽球轨迹预测结果（归一化坐标）。"""

    __slots__ = ("land_x", "land_z", "land_t", "peak_y", "crossed_net", "net_hit", "net_x", "net_y")

    def __init__(
        self,
        land_x: float,
        land_z: float,
        land_t: float,
        peak_y: float,
        crossed_net: bool,
        net_hit: bool,
        net_x: float,
        net_y: float,
    ) -> None:
        self.land_x = land_x
        self.land_z = land_z
        self.land_t = land_t
        self.peak_y = peak_y
        self.crossed_net = crossed_net
        self.net_hit = net_hit
        self.net_x = net_x
        self.net_y = net_y


def _shuttle_accel(vx: float, vy: float, vz: float) -> Tuple[float, float, float]:
    speed = math.sqrt(vx * vx + vy * vy + vz * vz)
    drag = _DRAG_K * speed
    return (-drag * vx, -_GRAVITY - drag * vy, -drag * vz)


def _rk4_step(
    x: float,
    y: float,
    z: float,
    vx: float,
    vy: float,
    vz: float,
    dt: float,
) -> Tuple[float, float, float, float, float, float]:
    ax, ay, az = _shuttle_accel(vx, vy, vz)

    vx2 = vx + 0.5 * dt * ax
    vy2 = vy + 0.5 * dt * ay
    vz2 = vz + 0.5 * dt * az
    ax2, ay2, az2 = _shuttle_accel(vx2, vy2, vz2)

    vx3 = vx + 0.5 * dt * ax2
    vy3 = vy + 0.5 * dt * ay2
    vz3 = vz + 0.5 * dt * az2
    ax3, ay3, az3 = _shuttle_accel(vx3, vy3, vz3)

    vx4 = vx + dt * ax3
    vy4 = vy + dt * ay3
    vz4 = vz + dt * az3
    ax4, ay4, az4 = _shuttle_accel(vx4, vy4, vz4)

    c = dt / 6.0
    return (
        x + c * (vx + 2.0 * vx2 + 2.0 * vx3 + vx4),
        y + c * (vy + 2.0 * vy2 + 2.0 * vy3 + vy4),
        z + c * (vz + 2.0 * vz2 + 2.0 * vz3 + vz4),
        vx + c * (ax + 2.0 * ax2 + 2.0 * ax3 + ax4),
        vy + c * (ay + 2.0 * ay2 + 2.0 * ay3 + ay4),
        vz + c * (az + 2.0 * az2 + 2.0 * az3 + az4),
    )


def _predict_shuttle(obs_shuttle: Any, dt: float = _PRED_DT, max_t: float = 6.0) -> _Prediction:
    """从当前观测状态前向积分，返回落点/过网/挂网/飞行时间预测。"""
    x = obs_shuttle.x
    y = max(0.0, obs_shuttle.y)
    z = obs_shuttle.z
    vx = obs_shuttle.vx
    vy = obs_shuttle.vy
    vz = obs_shuttle.vz

    t = 0.0
    peak_y = y
    px, py, pz = x, y, z
    crossed_net = False
    net_hit = False
    net_x = 0.0
    net_y = 0.0
    first_cross = True

    while t < max_t:
        nx, ny, nz, nvx, nvy, nvz = _rk4_step(x, y, z, vx, vy, vz, dt)

        # 过网检测（沿轨迹线段 Z=0 插值）
        if first_cross and ((z > 0.0 and nz <= 0.0) or (z < 0.0 and nz >= 0.0)):
            dz_seg = z - nz
            tau = _clamp(z / dz_seg, 0.0, 1.0) if abs(dz_seg) > 1e-12 else 0.0
            xc = x + tau * (nx - x)
            yc = y + tau * (ny - y)
            nh = _net_height_at(xc)
            crossed_net = True
            first_cross = False
            net_x = xc
            net_y = yc
            if nh is not None and yc < nh:
                return _Prediction(xc, 0.0, t + tau * dt, max(peak_y, yc), True, True, xc, max(0.0, yc))

        if ny > peak_y:
            peak_y = ny

        if ny <= 0.0:
            dy_seg = y - ny
            tau = _clamp(y / dy_seg, 0.0, 1.0) if y > 0.0 and dy_seg > 1e-12 else 0.0
            lx = x + tau * (nx - x)
            lz = z + tau * (nz - z)
            return _Prediction(lx, lz, t + tau * dt, peak_y, crossed_net, False, net_x, net_y)

        x, y, z, vx, vy, vz = nx, ny, nz, nvx, nvy, nvz
        t += dt

    return _Prediction(x, z, t, peak_y, crossed_net, net_hit, net_x, net_y)


def _is_landing_out(pred: _Prediction) -> bool:
    """来球是否将出界（按预测落点与边线/底线比较，含安全边际）。"""
    if pred.net_hit:
        return False
    if pred.land_z <= 0.0:
        return False
    return (
        abs(pred.land_x) > _COURT_HALF_W + _OUT_MARGIN
        or abs(pred.land_z) > _COURT_HALF_L + _OUT_MARGIN
    )


class AdaptiveBot(BaseBot):
    """预判落点 + 体力管理 + 在线学习对手球风的战术 Bot。"""

    name = "AdaptiveBot"

    # 预判安全边际（米）：落在边线/底线外侧超过该值才放弃追球
    OUT_MARGIN = _OUT_MARGIN
    # 均势/稳定回位时的中高后场球目标峰值（米）；极端被动/低点仍用默认高远或挑球。
    MID_APEX_M = 3.80
    MID_APEX_DEEP_M = 4.00
    # 均势过渡球触发周期（0 表示关闭该分支的过渡球）。
    HIGH_CLEAR_PERIOD = 8
    MID_CLEAR_PERIOD = 3

    def __init__(self) -> None:
        self._seed = 42
        self._serve_counter = 0
        self._attack_counter = 0
        self._reset_learning()

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def _reset_learning(self) -> None:
        # 对手球种统计
        self._shot_counts: Dict[ShotType, int] = {st: 0 for st in _RALLY_TYPES}
        self._n_observed = 0
        self._overhead_total = 0
        self._overhead_smash = 0
        # 对手落点统计（仅统计落在界内的回合来球）
        self._n_landings = 0
        self._landing_sum_x = 0.0
        self._landing_sum_z = 0.0
        self._front_cnt = 0
        self._mid_cnt = 0
        self._deep_cnt = 0
        self._left_cnt = 0
        self._right_cnt = 0
        self._recent_landings: Deque[Tuple[float, float]] = deque(maxlen=10)
        self._opp_out_or_net = 0
        # 对手击球站位统计
        self._n_opp_hits = 0
        self._opp_hit_z_sum = 0.0
        self._opp_hit_x_sum = 0.0
        # 对手发球统计
        self._opp_serve_short = 0
        self._opp_serve_long = 0

        # 回合内状态机
        self._flight = "none"  # "none" | "to_me" | "to_opp"
        self._incoming_count = 0
        self._we_served: Optional[bool] = None
        self._incoming_pred: Optional[_Prediction] = None
        self._out_flag = False
        # 诊断计数（便于分析/测试）
        self._out_ball_lets = 0
        self._net_error_lets = 0
        self._delayed_hits = 0

    def on_match_start(self, seed: int, best_of: int) -> None:
        self._seed = int(seed)
        self._serve_counter = 0
        self._attack_counter = 0
        self._reset_learning()

    def on_rally_start(self, obs: Observation) -> None:
        self._flight = "none"
        self._incoming_count = 0
        self._we_served = None
        self._incoming_pred = None
        self._out_flag = False

    # ------------------------------------------------------------------
    # 主循环
    # ------------------------------------------------------------------
    def act(self, obs: Observation) -> Action:
        if obs.phase == "SERVE":
            return self._act_serve(obs)
        if obs.phase != "RALLY":
            return Action.stay()
        return self._act_rally(obs)

    def _act_serve(self, obs: Observation) -> Action:
        if not obs.is_my_serve:
            self._we_served = False
            return Action.stay()

        self._we_served = True
        self._serve_counter += 1
        prof = self._profile()

        # 针对性发球：对手偏网前/前场施压时多压后场高远球；否则以贴线短球为主
        net_pressure = prof["net_pressure"]
        idx = self._serve_counter + self._seed
        if net_pressure >= 0.52:
            use_long = (idx % 3) != 0
        elif net_pressure >= 0.42:
            use_long = (idx % 4) == 0
        else:
            use_long = (idx % 6) == 0

        right = obs.service_court == "right"
        if use_long:
            # 后场高远发球：压向对手后场同侧角落，逼迫网前型对手后退
            tx = -1.85 if right else 1.85
            return Action.hit(ShotType.SERVE_LONG, tx, -6.05, face_angle=8.0)
        # 短发球：贴近前发球线与边线，略闭拍面压低过网弧线迫使对手挑球
        tx = -2.02 if right else 2.02
        return Action.hit(ShotType.SERVE_SHORT, tx, -2.40, face_angle=-6.0)

    def _act_rally(self, obs: Observation) -> Action:
        sh = obs.shuttle
        pred = _predict_shuttle(sh)

        # 1) 飞行状态跟踪与对手球风学习
        self._observe_flight(obs, pred)

        # 2) 可击球时：经过接触点过滤后出手
        if obs.can_hit:
            action = self._maybe_hit(obs, pred)
            if action is not None:
                self._flight = "to_opp"
                return action

        # 3) 判断来球是否会出界/挂网：是则原地不动，节省体力
        if self._is_incoming(sh):
            if pred.net_hit:
                if not self._out_flag:
                    self._net_error_lets += 1
                    self._out_flag = True
                return Action.stay()
            if _is_landing_out(pred):
                if not self._out_flag:
                    self._out_ball_lets += 1
                    self._out_flag = True
                return Action.stay()
            if pred.land_z <= 0.0 and not pred.crossed_net:
                # 不会过网（对手击球失误），不追
                return Action.stay()

            # 界内来球：移动到预测落点（靠近网前死区时贴近网前站位）
            tx = _clamp(pred.land_x, -2.62, 2.62)
            tz = _clamp(pred.land_z, 0.86, 6.82)
            budget = max(0.10, pred.land_t - 0.30)
            return self._move_toward(obs, tx, tz, budget)

        # 4) 球飞向对方半场：按对手画像回到有针对性的准备站位
        return self._recover(obs, pred)

    # ------------------------------------------------------------------
    # 接触点过滤：避免过远/过高/高速跑动中强行击球（mishit & 噪声放大）
    # ------------------------------------------------------------------
    def _maybe_hit(self, obs: Observation, pred: _Prediction) -> Optional[Action]:
        sh = obs.shuttle
        me = obs.me

        # 预判出界/挂网的球一律不接，让它落地得分
        if pred.net_hit or _is_landing_out(pred):
            return None

        hdist = math.hypot(sh.x - me.x, sh.z - me.z)
        y = sh.y
        speed = math.hypot(me.vx, me.vz)

        # 甜区附近：水平距离接近拍头甜点、击球高度处于舒适区间，且跑动速度已降下来
        settled = hdist <= 0.84 and 0.60 <= y <= 2.42
        if settled and (speed <= 3.8 or y <= 1.08 or hdist <= 0.78):
            return self._choose_shot(obs)

        # 球快落地或已到拍头边缘：宁可出手也不能目送
        if y < 0.60 and hdist <= 0.98:
            return self._choose_shot(obs)
        if y < 0.45:
            return self._choose_shot(obs)

        # 仍有机会调整站位/降低重心与速度：等待更好的接触点
        self._delayed_hits += 1
        return None

    # ------------------------------------------------------------------
    # 飞行状态跟踪 & 在线学习对手球风
    # ------------------------------------------------------------------
    def _is_incoming(self, sh: Any) -> bool:
        if self._flight == "to_me":
            return sh.vz > -0.30
        return sh.vz > 0.05

    def _observe_flight(self, obs: Observation, pred: _Prediction) -> None:
        sh = obs.shuttle
        if self._flight == "none":
            if sh.vz > 0.5 and sh.z < 2.5:
                self._flight = "to_me"
                self._record_incoming(obs, pred, is_serve=(self._we_served is False))
            elif sh.vz < -0.5:
                self._flight = "to_opp"
            return

        if self._flight == "to_opp":
            # 我方击球后，对手回球：来球速度翻转为朝向我方
            if sh.vz > 0.5 and sh.z < 2.5:
                self._flight = "to_me"
                self._record_incoming(obs, pred, is_serve=False)

    def _classify_incoming(self, sh: Any, pred: _Prediction) -> ShotType:
        """根据出球状态与轨迹特征反推对手球种。"""
        y0 = sh.y
        z0 = abs(sh.z)
        speed = math.sqrt(sh.vx * sh.vx + sh.vy * sh.vy + sh.vz * sh.vz)
        vy = sh.vy
        depth = abs(pred.land_z)
        peak = pred.peak_y
        t_land = pred.land_t

        # 高点下压/平抽式进攻（必须落在中后场，排除高点吊球/放网等前场软球）
        if y0 >= 1.75 and vy < 6.0 and speed >= 18.0 and depth >= 2.80 and not pred.net_hit:
            return ShotType.SMASH
        # 高弧线球：区分前场吊球 / 后场高远 / 挑球
        if peak > 3.2:
            if y0 < 1.22:
                return ShotType.LOB
            if y0 > 1.50:
                return ShotType.CLEAR
            return ShotType.LOB if z0 < 1.30 else ShotType.CLEAR
        # 落点在前场
        if depth <= 3.30:
            if y0 >= 1.15 and speed <= 8.5 and z0 <= 1.30:
                return ShotType.NET
            return ShotType.DROP
        # 低平快速：平抽
        if peak <= 2.60 and speed < 14.0:
            return ShotType.DROP
        if peak <= 3.00 and t_land <= 1.70:
            return ShotType.DRIVE
        return ShotType.LOB if y0 < 1.35 else ShotType.CLEAR

    def _record_incoming(self, obs: Observation, pred: _Prediction, is_serve: bool) -> None:
        sh = obs.shuttle
        self._incoming_count += 1
        self._incoming_pred = pred
        self._out_flag = False

        depth = abs(pred.land_z)
        if is_serve:
            if depth <= 3.40:
                self._opp_serve_short += 1
            else:
                self._opp_serve_long += 1
            return

        shot_type = self._classify_incoming(sh, pred)
        self._shot_counts[shot_type] += 1
        self._n_observed += 1

        if sh.y >= 1.75:
            self._overhead_total += 1
            if shot_type == ShotType.SMASH:
                self._overhead_smash += 1

        opp = obs.opponent
        self._n_opp_hits += 1
        self._opp_hit_z_sum += opp.z
        self._opp_hit_x_sum += opp.x

        if pred.net_hit or _is_landing_out(pred) or pred.land_z <= 0.0:
            self._opp_out_or_net += 1
            return

        lx, lz = pred.land_x, pred.land_z
        self._n_landings += 1
        self._landing_sum_x += lx
        self._landing_sum_z += lz
        self._recent_landings.append((lx, lz))
        if lz < 3.00:
            self._front_cnt += 1
        elif lz > 4.80:
            self._deep_cnt += 1
        else:
            self._mid_cnt += 1
        if lx < -0.70:
            self._left_cnt += 1
        elif lx > 0.70:
            self._right_cnt += 1

    # ------------------------------------------------------------------
    # 对手画像 & 针对性参数
    # ------------------------------------------------------------------
    def _rate(self, types: Iterable[ShotType], prior: float, strength: float = 3.0) -> float:
        count = sum(self._shot_counts[t] for t in types)
        return (count + prior * strength) / (self._n_observed + strength)

    def _profile(self) -> Dict[str, Any]:
        n = self._n_observed
        smash_rate = self._rate((ShotType.SMASH,), 0.18)
        drop_rate = self._rate((ShotType.DROP,), 0.18)
        drive_rate = self._rate((ShotType.DRIVE,), 0.12)
        clear_rate = self._rate((ShotType.CLEAR,), 0.15)
        lob_rate = self._rate((ShotType.LOB,), 0.20)
        net_rate_shot = self._rate((ShotType.NET,), 0.17)
        net_play = drop_rate + net_rate_shot
        lift_rate = clear_rate + lob_rate
        smash_tendency = (self._overhead_smash + 0.35 * 2.0) / (self._overhead_total + 2.0)

        nl = self._n_landings
        front_rate = (self._front_cnt + 0.30 * 3.0) / (nl + 3.0)
        deep_rate = (self._deep_cnt + 0.34 * 3.0) / (nl + 3.0)
        left_rate = (self._left_cnt + 0.25 * 3.0) / (nl + 3.0)
        right_rate = (self._right_cnt + 0.25 * 3.0) / (nl + 3.0)
        mean_x = self._landing_sum_x / nl if nl > 0 else 0.0
        mean_z = self._landing_sum_z / nl if nl > 0 else 4.2
        opp_hit_z = (self._opp_hit_z_sum + (-2.80) * 4.0) / (self._n_opp_hits + 4.0)
        opp_hit_x = (self._opp_hit_x_sum + 0.0 * 4.0) / (self._n_opp_hits + 4.0)

        # 前场施压指数：对手爱打前场球/网前球或站在网前时偏高
        net_pressure = _clamp(0.55 * front_rate + 0.45 * min(1.0, net_play + 0.15), 0.0, 1.0)

        # 回位站位：横向预判对手习惯落点，纵向按前后场倾向与对手攻击性调整
        ready_x = _clamp(mean_x * (nl / (nl + 6.0)) * 0.70, -1.0, 1.0)
        ready_z = _clamp(
            3.45 + 0.50 * deep_rate - 0.42 * front_rate + 0.28 * smash_tendency + 0.10 * (mean_z - 4.0),
            2.95,
            4.20,
        )

        if n < 4:
            style = "unknown"
        elif smash_tendency >= 0.55 or smash_rate >= 0.32:
            style = "smash_rusher"
        elif net_play >= 0.42:
            style = "net_specialist"
        elif lift_rate >= 0.55:
            style = "lifter"
        else:
            style = "all_court"

        return {
            "n": n,
            "smash_rate": smash_rate,
            "drop_rate": drop_rate,
            "drive_rate": drive_rate,
            "clear_rate": clear_rate,
            "lob_rate": lob_rate,
            "net_rate": net_rate_shot,
            "net_play": net_play,
            "lift_rate": lift_rate,
            "smash_tendency": smash_tendency,
            "front_rate": front_rate,
            "deep_rate": deep_rate,
            "left_rate": left_rate,
            "right_rate": right_rate,
            "mean_land_x": mean_x,
            "mean_land_z": mean_z,
            "opp_hit_z": opp_hit_z,
            "opp_hit_x": opp_hit_x,
            "net_pressure": net_pressure,
            "ready_x": ready_x,
            "ready_z": ready_z,
            "style": style,
        }

    def profile_summary(self) -> Dict[str, Any]:
        """导出当前学到的对手画像与策略参数（用于调试与分析）。"""
        prof = self._profile()
        prof.update(
            {
                "serves_short": self._opp_serve_short,
                "serves_long": self._opp_serve_long,
                "opp_out_or_net": self._opp_out_or_net,
                "out_ball_lets": self._out_ball_lets,
                "net_error_lets": self._net_error_lets,
                "delayed_hits": self._delayed_hits,
                "shot_counts": {st.value: self._shot_counts[st] for st in _RALLY_TYPES},
                "recent_landings": list(self._recent_landings),
            }
        )
        return prof

    # ------------------------------------------------------------------
    # 击球决策：结合来球高度、自身站位、对手位置与学习画像
    # ------------------------------------------------------------------
    def _open_side(self, opp: Any) -> int:
        """选择最刁钻的进攻侧：对手高速横移时打反跑，否则打其预测位置远角。"""
        if abs(opp.vx) >= 1.45:
            # 反跑球：击向对手刚刚离开的一侧，迫使其急停二次启动
            return -1 if opp.vx > 0.0 else 1
        projected = opp.x + opp.vx * 0.25
        if projected > 0.22:
            return -1
        if projected < -0.22:
            return 1
        return 1 if ((self._attack_counter + self._seed) & 1) == 0 else -1

    def _margin_for(
        self, shot_type: ShotType, obs: Observation, face_angle: float = 0.0
    ) -> Tuple[float, float]:
        """根据球种噪声、拍面角、自身体力与移动速度，计算安全边线余量与估计 sigma。"""
        sigma = _SHOT_SIGMA[shot_type]
        stamina_frac = _clamp(obs.me.stamina / 100.0, 0.0, 1.0)
        sigma *= 1.0 + 1.5 * (1.0 - stamina_frac) ** 2
        sigma *= 1.0 + 0.15 * math.hypot(obs.me.vx, obs.me.vz)
        sigma *= 1.0 + 0.30 * (abs(face_angle) / 45.0)
        margin = _clamp(2.0 * sigma + 0.20, 0.36, 1.05)
        return margin, sigma

    def _face_angle_for(
        self,
        shot_type: ShotType,
        obs: Observation,
        out_of_position: bool = False,
        opp_stunned: bool = False,
    ) -> float:
        """按球种、击球高度与攻防局势动态决策拍面角（正=开拍抬弧线，负=闭拍提速压弧线）。"""
        y = obs.shuttle.y
        me = obs.me
        opp = obs.opponent
        opp_front = opp.z > -2.95 or opp.vz > 1.0
        opp_deep = opp.z < -4.05

        if shot_type == ShotType.SMASH:
            if me.stamina < 28.0:
                return -6.0
            if y >= 2.15 or opp_stunned or opp_front:
                return -15.0
            return -10.0
        if shot_type == ShotType.DRIVE:
            if opp_front or opp_stunned:
                return -13.0
            return -7.0
        if shot_type == ShotType.DROP:
            if me.stamina < 25.0:
                return 3.0
            if opp_deep or opp_stunned:
                return -11.0
            return -5.0
        if shot_type == ShotType.NET:
            if y >= 1.50:
                return -6.0  # 网前高点轻扑压网
            return 10.0      # 网前低点开拍搓放，柔和过网
        if shot_type == ShotType.CLEAR:
            if out_of_position or me.stamina < 38.0:
                return 16.0  # 被动失位/低体：开拍高远争取回位与解硬直时间
            if opp_front:
                return -12.0 # 对手压网或前冲：闭拍平高球快压其头顶后场
            return 6.0
        if shot_type == ShotType.LOB:
            if out_of_position or y < 0.85:
                return 15.0  # 低点被动救球：开拍高挑到底线争取回位
            if opp.z > -2.80 and y >= 1.15:
                return -8.0  # 对手紧逼网前：快速平挑过顶
            return 8.0
        return 0.0

    def _target_deep(
        self, side: int, obs: Observation, shot_type: ShotType, face_angle: float = 0.0
    ) -> Tuple[float, float]:
        margin, _ = self._margin_for(shot_type, obs, face_angle)
        x = side * max(0.95, _COURT_HALF_W - max(0.38, margin))
        z = -max(4.70, _COURT_HALF_L - max(0.42, margin))
        return x, z

    def _target_fast_deep(
        self, side: int, obs: Observation, face_angle: float = -8.0
    ) -> Tuple[float, float]:
        margin, _ = self._margin_for(ShotType.DRIVE, obs, face_angle)
        x = side * max(0.95, _COURT_HALF_W - max(0.38, margin))
        deep_push = 5.65 if (obs.opponent.z > -3.00 or obs.opponent.vz > 0.9) else 5.30
        z = -max(4.45, min(deep_push, _COURT_HALF_L - max(0.48, margin + 0.08)))
        return x, z

    def _target_drop(
        self, side: int, obs: Observation, face_angle: float = -6.0
    ) -> Tuple[float, float]:
        margin, sigma = self._margin_for(ShotType.DROP, obs, face_angle)
        opp = obs.opponent
        # 对手退深或硬直时吊球更贴边线与前发球线，拉大对角跑动距离
        sharp_bonus = 0.16 if (opp.z < -4.00 or opp.recovery_left >= 0.16) else 0.0
        x = side * _clamp(_COURT_HALF_W - max(0.46, margin + 0.24 - sharp_bonus), 1.45, 2.12)
        z = -_clamp(1.70 + 0.55 * sigma - sharp_bonus * 0.6, 1.52, 2.20)
        return x, z

    def _target_net(
        self, side: int, obs: Observation, face_angle: float = 8.0
    ) -> Tuple[float, float]:
        _, sigma = self._margin_for(ShotType.NET, obs, face_angle)
        x = side * _clamp(1.80 - 0.55 * sigma, 1.10, 1.72)
        z = -_clamp(1.24 + 0.55 * sigma, 1.22, 1.44)
        return x, z

    def _target_smash(
        self, side: int, opp: Any, obs: Observation, face_angle: float = -10.0
    ) -> Tuple[float, float]:
        margin, _ = self._margin_for(ShotType.SMASH, obs, face_angle)
        x = side * max(0.95, _COURT_HALF_W - max(0.40, margin))
        if opp.z > -2.95 or opp.vz > 1.0:
            # 对手压在前场或正在前冲：杀向其后场深角空当
            z = -5.20
        elif opp.z < -4.15:
            # 对手退得很深：尖锐杀向中前场边线，缩短其反应时间
            z = -3.95
        else:
            z = -4.45
        return x, z

    def _hit(
        self,
        shot_type: ShotType,
        tx: float,
        tz: float,
        face_angle: float = 0.0,
        target_apex_m: Optional[float] = None,
    ) -> Action:
        tx = _clamp(tx, -(_COURT_HALF_W - 0.35), _COURT_HALF_W - 0.35)
        tz = _clamp(tz, -(_COURT_HALF_L - 0.35), -1.05)
        self._flight = "to_opp"
        if shot_type != ShotType.CLEAR:
            target_apex_m = None
        return Action.hit(shot_type, tx, tz, face_angle, target_apex_m=target_apex_m)

    def _choose_shot(self, obs: Observation) -> Action:
        sh = obs.shuttle
        me = obs.me
        opp = obs.opponent
        y = sh.y
        prof = self._profile()
        side = self._open_side(opp)
        self._attack_counter += 1

        smash_rate = prof["smash_rate"]
        net_play = prof["net_play"]
        smash_tendency = prof["smash_tendency"]
        lift_rate = prof["lift_rate"]

        power_hitter = smash_tendency >= 0.52 or smash_rate >= 0.32
        net_lover = net_play >= 0.40
        lifter = lift_rate >= 0.54 and not power_hitter
        opp_front = opp.z > -2.95 or opp.vz > 1.05
        opp_deep = opp.z < -4.10
        opp_stunned = opp.recovery_left >= 0.16
        dist_home = math.hypot(me.x - prof["ready_x"], me.z - prof["ready_z"])
        out_of_position = dist_home >= 2.35

        def fire(shot_type: ShotType, target_apex_m: Optional[float] = None) -> Action:
            fa = self._face_angle_for(shot_type, obs, out_of_position, opp_stunned)
            if shot_type == ShotType.SMASH:
                tx, tz = self._target_smash(side, opp, obs, fa)
            elif shot_type == ShotType.DROP:
                tx, tz = self._target_drop(side, obs, fa)
            elif shot_type == ShotType.NET:
                tx, tz = self._target_net(side, obs, fa)
            elif shot_type == ShotType.DRIVE:
                tx, tz = self._target_fast_deep(side, obs, fa)
            else:
                tx, tz = self._target_deep(side, obs, shot_type, fa)
            return self._hit(shot_type, tx, tz, fa, target_apex_m)

        # ---------------- 高点球：杀 / 吊 / 高远 ----------------
        if y >= 1.78:
            # 抓对手硬直窗口：对手处于挥拍/后摇硬直期难以折返，优先撕开前后/左右空当
            if opp_stunned:
                if opp.z < -3.65 and not net_lover:
                    return fire(ShotType.DROP)
                if opp.z > -3.10 and me.stamina >= 16.0:
                    return fire(ShotType.SMASH)

            if me.stamina < 15.0:
                # 体力偏低：避免高耗体与长硬直杀球
                if opp_deep and not net_lover:
                    return fire(ShotType.DROP)
                return fire(ShotType.CLEAR)

            # 自身失位远离中心且对手站位良好：用开拍高远争取回位时间，避免 0.50s 杀球硬直被反抓空当
            if out_of_position and not opp_front and not opp_stunned and me.stamina < 55.0:
                if me.stamina < 22.0 or dist_home > 3.20:
                    # 极端低体/远失位：保留默认极高防守高远。
                    return fire(ShotType.CLEAR)
                return fire(ShotType.CLEAR, self.MID_APEX_DEEP_M)

            if opp_front:
                # 对手压网或前冲：直接攻击其后场空当
                if me.stamina >= 18.0:
                    return fire(ShotType.SMASH)
                return fire(ShotType.CLEAR)

            if opp_deep and not net_lover:
                # 对手退深：周期性劈吊将其调动到网前对角，其余继续伺机下压
                period = 2 if (power_hitter or lifter) else 3
                if self._attack_counter % period == 0 or y < 1.98:
                    return fire(ShotType.DROP)
                return fire(ShotType.SMASH)

            if net_lover:
                # 对手偏爱网前/吊球：避免送网前，用杀/高远压后场
                if me.stamina >= 18.0:
                    return fire(ShotType.SMASH)
                return fire(ShotType.CLEAR)

            if power_hitter and not lifter and self._attack_counter % 3 == 1:
                # 对手是强攻型：插入刁钻吊球破坏其高点进攻节奏
                return fire(ShotType.DROP)

            if (
                self.HIGH_CLEAR_PERIOD > 0
                and not opp_front
                and not opp_deep
                and self._attack_counter % self.HIGH_CLEAR_PERIOD == 0
            ):
                # 均势高点过渡：中高后场球重置节奏，避免每拍都硬杀/重吊。
                return fire(ShotType.CLEAR, self.MID_APEX_M)

            if me.stamina >= 14.0:
                return fire(ShotType.SMASH)
            return fire(ShotType.DROP)

        # ---------------- 网前高点：放网 / 挑后场 ----------------
        if me.z <= 2.45 and y >= 1.15:
            if opp.z < -3.05 and not net_lover:
                return fire(ShotType.NET)
            # 对手压网或偏爱网前：挑高球压其后场，避开网前缠斗
            return fire(ShotType.LOB)

        # ---------------- 低点球：挑高 / 平抽 ----------------
        if y < 1.15:
            if me.z > 2.95 and y >= 0.45 and (opp.z < -3.45 or power_hitter):
                # 后场低点：对手退深或强攻型时用平抽快推其身后，避免送高点杀球
                return fire(ShotType.DRIVE)
            return fire(ShotType.LOB)

        # ---------------- 中低点（1.15 <= y < 1.78）：平抽 / 吊 / 高远 / 网前过渡 ----------------
        if opp_stunned:
            if opp.z < -3.65 and not net_lover:
                return fire(ShotType.DROP)
            if opp.z > -3.00 and me.z <= 5.20:
                return fire(ShotType.DRIVE)

        if opp_front:
            if me.z <= 5.20:
                return fire(ShotType.DRIVE)
            # 后场面对压网对手：中高弧线越过头顶压到底线，而非贴网平抽或极高挑球。
            apex = self.MID_APEX_DEEP_M if y < 1.35 else self.MID_APEX_M
            return fire(ShotType.CLEAR, apex)

        if opp_deep:
            if net_lover:
                # 网前型选手：不与其斗网前，改推压后场
                return fire(ShotType.DRIVE)
            return fire(ShotType.DROP)

        # 对手居中：按其球风选择节奏变化
        if net_lover:
            if y <= 1.55:
                return fire(ShotType.DRIVE)
            return fire(ShotType.CLEAR, self.MID_APEX_M)
        if power_hitter:
            if me.z <= 4.50 and self._attack_counter % 2 == 0:
                return fire(ShotType.DROP)
            return fire(ShotType.DRIVE)
        if y <= 1.55:
            return fire(ShotType.DRIVE)
        if self.MID_CLEAR_PERIOD > 0 and self._attack_counter % self.MID_CLEAR_PERIOD == 0:
            # 均势中低点：用中高后场球过渡，保持稳定回位。
            return fire(ShotType.CLEAR, self.MID_APEX_M)
        if self._attack_counter % 2 == 0:
            return fire(ShotType.DROP)
        return fire(ShotType.DRIVE)

    # ------------------------------------------------------------------
    # 跑动与体力管理
    # ------------------------------------------------------------------
    def _move_toward(self, obs: Observation, tx: float, tz: float, budget: float) -> Action:
        """在给定时间预算内移动到目标点：时间紧才全速冲刺，时间充裕时节省体力。"""
        me = obs.me
        dx = tx - me.x
        dz = tz - me.z
        dist = math.hypot(dx, dz)
        if dist < 0.05:
            return Action.stay()

        # 扣除自身剩余硬直期间的移速受限损失，得到真实可用全速时间
        effective_budget = budget - me.recovery_left * 0.78
        avail = max(0.06, effective_budget)
        req = max(0.0, dist - 0.20) / avail
        if req >= 4.6:
            return Action.move_to(tx, tz)
        cap = _clamp(req * 1.20 + 0.35, 1.25, 5.20)
        return self._move_capped(me, tx, tz, cap, dx, dz, dist)

    def _move_capped(
        self,
        me: Any,
        tx: float,
        tz: float,
        speed_cap: float,
        dx: float,
        dz: float,
        dist: float,
    ) -> Action:
        """利用引擎 0.28m 减速区实现期望速度上限：把移动目标设在身前一小步。

        当距离 > 0.28m 时引擎按完整 v_max 加速；把目标点放在身前
        `off = 0.28 * speed_cap / 5.6` 处，引擎的期望速度即为 speed_cap，
        从而避免不必要的高速冲刺掉体力（速度 <= 2.5m/s 时无冲刺耗体）。
        """
        off = min(0.275, max(0.01, 0.28 * speed_cap / 5.6))
        if dist <= off:
            return Action.move_to(tx, tz)
        inv = 1.0 / dist
        return Action.move_to(me.x + dx * inv * off, me.z + dz * inv * off)

    def _recover(self, obs: Observation, pred: _Prediction) -> Action:
        """球飞向对方半场时，回位到根据对手画像调整后的准备站位。"""
        # 在 SWING 瞬时落地/定格硬直期（限速 8%）先稳住重心并微回体力，进入 RECOVERY 后再平滑回位
        if obs.me.state == STATE_SWING:
            return Action.stay()
        prof = self._profile()
        rx = prof["ready_x"]
        rz = prof["ready_z"]
        sh = obs.shuttle
        if sh.vz < -0.05 and pred.land_t > 0.0:
            # 对手越早能击球，留给回位的时间越短
            budget = min(2.6, max(0.45, 0.55 * pred.land_t + 0.35))
        else:
            budget = 0.85
        return self._move_toward(obs, rx, rz, budget)
