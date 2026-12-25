"""TacticianBot：主动抢高点击败预判型选手。

它保留 AdaptiveBot 的落点预测、出界判断、体力管理和针对性选球，但做两处
关键改进：

1. 不在底线等球落地，而是主动移动到高点击球点，尽量在 1.7m 以上出拍。
2. 高点球优先杀对方空当，中高点用平抽和劈吊打断拉锯；只在自己低体力
   或极端失位时退回高远球。

因此它靠持续下压和提早出拍压缩对手反应时间，而不是修改或读取对手状态。
"""

from __future__ import annotations

import math

from backend.physics import rk4_step_3d
from backend.sdk import Action, ActionType, Observation, ShotType
from bots.adaptive_bot import AdaptiveBot, _clamp, _is_landing_out


class TacticianBot(AdaptiveBot):
    """抢高点连续下压、主动缩短回合的进攻型选手。"""

    name = "TacticianBot"

    ATTACK_OUTSET_M = 0.24
    INTERCEPT_LOW_M = 1.72
    INTERCEPT_HIGH_M = 2.50
    ATTACK_MIN_STAMINA = 17.0

    def __init__(self) -> None:
        super().__init__()
        self._smash_lock_until = -1.0

    def on_rally_start(self, obs: Observation) -> None:
        super().on_rally_start(obs)
        self._smash_lock_until = -1.0

    def _act_rally(self, obs: Observation) -> Action:
        # 重杀有 0.10s 蓄力；这期间站住拍面，不能继续跑去落点把蓄力拖断。
        if obs.time < self._smash_lock_until:
            return Action.stay()

        action = super()._act_rally(obs)
        if action.kind != ActionType.MOVE_TO or not self._is_incoming(obs.shuttle):
            return action

        target = self._intercept_point(obs)
        if target is None:
            return action
        tx, tz, t_arrive = target
        return self._move_toward(obs, tx, tz, max(0.08, t_arrive - 0.30))

    def _intercept_point(self, obs: Observation) -> tuple[float, float, float] | None:
        """找当前来球轨迹上最早可达的高点击球点，赶在球下落前到位。"""
        sh = obs.shuttle
        me = obs.me
        state = (sh.x, sh.y, sh.z, sh.vx, sh.vy, sh.vz)
        step = 1.0 / 120.0
        for index in range(1, 210):
            state = rk4_step_3d(*state, step)
            x, y, z, _, vy, _ = state
            t_arrive = index * step
            if not (self.INTERCEPT_LOW_M <= y <= self.INTERCEPT_HIGH_M and vy < 0.0):
                continue
            if not (0.92 <= z <= 6.65 and abs(x) <= 2.56):
                continue
            travel = math.hypot(x - me.x, z - me.z)
            reach = 0.38 + max(0.0, t_arrive - me.recovery_left - 0.32) * 5.0
            if travel <= reach:
                return x, z, t_arrive
        return None

    def _maybe_hit(self, obs: Observation, pred: object) -> Action | None:
        shuttle = obs.shuttle
        player = obs.me

        # 预判会出界或挂网的球仍然不追，保留 AdaptiveBot 的节体优势。
        if pred.net_hit or _is_landing_out(pred):
            return None

        distance = math.hypot(shuttle.x - player.x, shuttle.z - player.z)
        speed = math.hypot(player.vx, player.vz)

        # 高点击球优先：只要进入可攻击窗口就立刻下压，不再等球落到腰高。
        if 2.08 <= shuttle.y <= 2.52 and distance <= 0.82 and speed <= 2.4:
            return self._choose_shot(obs)

        # 常规击球窗口保留，作为抢高点失败后的保险。
        if (
            0.85 <= shuttle.y <= 2.35
            and distance <= 0.72
            and speed <= 2.40
        ):
            return self._choose_shot(obs)

        # 球即将落地时不再等待甜区，先保证把球救回去。
        if shuttle.y < 0.72 and distance <= 0.90:
            return self._choose_shot(obs)
        if shuttle.y < 0.54:
            return self._choose_shot(obs)

        self._delayed_hits += 1
        return None

    def _attack_action(
        self,
        shot_type: ShotType,
        side: float,
        obs: Observation,
        face_angle: float,
    ) -> Action:
        if shot_type == ShotType.SMASH:
            tx, tz = self._target_smash(side, obs.opponent, obs, face_angle)
        elif shot_type == ShotType.DROP:
            tx, tz = self._target_drop(side, obs, face_angle)
        elif shot_type == ShotType.NET:
            tx, tz = self._target_net(side, obs, face_angle)
        else:
            tx, tz = self._target_fast_deep(side, obs, face_angle)
        return self._hit(shot_type, tx, tz, face_angle)

    def _choose_shot(self, obs: Observation) -> Action:
        sh = obs.shuttle
        me = obs.me
        opp = obs.opponent
        y = sh.y
        side = self._open_side(opp)
        dist_home = math.hypot(me.x - self._profile()["ready_x"], me.z - self._profile()["ready_z"])

        # 低体力或跑动距离过大时才接受 AdaptiveBot 的防守选择。
        emergency = (
            me.stamina < self.ATTACK_MIN_STAMINA
            or dist_home >= 2.35
        )
        if emergency:
            action = super()._choose_shot(obs)
        elif y >= 1.60 and me.z <= 2.45:
            # 网前高点直接扑向空当，不再把进攻机会挑回给对手。
            face = -12.0 if y >= 1.80 else -4.0
            action = self._attack_action(ShotType.NET, side, obs, face)
        elif y >= 2.10:
            # 杀球需 0.10s 蓄力，会在接触时下降约 0.2m；必须留足过网余量。
            if opp.z < -4.05 and self._attack_counter % 3 == 0:
                action = self._attack_action(ShotType.DROP, side, obs, -11.0)
            else:
                face = -24.0 if y >= 2.25 else -18.0
                action = self._attack_action(ShotType.SMASH, side, obs, face)
        else:
            action = super()._choose_shot(obs)
            # 中高点不再用慢速高远过渡，改为更快的平抽推进。
            if action.shot_type == ShotType.CLEAR and y >= 1.55:
                action = self._attack_action(ShotType.DRIVE, side, obs, -18.0)
            # 只在站稳、对手退深时穿插放网，逼出下一拍高点杀球。
            elif (
                action.shot_type == ShotType.DRIVE
                and y >= 0.82
                and me.z <= 3.25
                and opp.z < -3.20
                and self._attack_counter % 3 == 0
            ):
                action = self._attack_action(ShotType.NET, side, obs, 8.0)

        # 低于物理杀球门槛的 SMASH 会被引擎强制降级并算失误，改为平抽。
        if action.shot_type == ShotType.SMASH and y < 2.08:
            action = self._attack_action(ShotType.DRIVE, side, obs, -18.0)

        side = 1.0 if action.target_x >= 0.0 else -1.0

        # 把主动球压向边线，迫使对手横向移动；上限仍留出出界余量。
        target_x = side * min(2.35, abs(action.target_x) + self.ATTACK_OUTSET_M)
        if action.shot_type in (ShotType.DROP, ShotType.NET):
            target_z = action.target_z + 0.12
        else:
            target_z = max(-6.25, action.target_z - 0.18)
        if action.shot_type == ShotType.SMASH:
            self._smash_lock_until = obs.time + 0.15

        return Action.hit(
            action.shot_type,
            target_x,
            target_z,
            face_angle=action.face_angle,
            target_apex_m=action.target_apex_m,
        )
