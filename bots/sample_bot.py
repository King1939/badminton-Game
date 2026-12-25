"""示例选手：一个结构清晰、可直接运行的基础策略。

说明：
- 所有坐标均为 SDK 归一化视角：己方在 Z > 0，面向 -Z；对手在 Z < 0。
- 发球阶段按 `service_court` 选择对角发球区，使用 `SERVE_SHORT`。
- 回合中：先判断是否可击球，可击球时按来球高度与站位选择球种与落点；
  不可击球时向来球方向移动，否则回中心位置等待。
- 同一份代码可同时作为双方选手运行，引擎自动处理视角与换边归一化。
"""

from __future__ import annotations

from backend.sdk import Action, BaseBot, Observation, ShotType, STATE_SWING


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


class SampleBot(BaseBot):
    """基础示例 Bot：发短球 + 按高度/站位选择杀、高远、挑、抽、吊。"""

    name = "SampleBot"

    # 归一化视角下的中心回位点（己方半场）
    CENTER_X = 0.0
    CENTER_Z = 3.40
    # 均势/稳定回位时的中高后场球目标峰值（米）；极端被动仍用默认高远球。
    MID_APEX_M = 3.80

    def act(self, obs: Observation) -> Action:
        if obs.phase == "SERVE":
            return self._act_serve(obs)
        if obs.phase != "RALLY":
            return Action.stay()
        if obs.can_hit:
            return self._choose_shot(obs)
        return self._move_to_shuttle(obs)

    def _act_serve(self, obs: Observation) -> Action:
        if not obs.is_my_serve:
            return Action.stay()
        # 右发球区对应对方右区 X < 0，左发球区对应对方左区 X > 0，略压拍面贴网过线
        target_x = -1.35 if obs.service_court == "right" else 1.35
        target_z = -2.45  # 贴近前发球线（-1.98）压迫接发球
        return Action.hit(ShotType.SERVE_SHORT, target_x, target_z, face_angle=-5.0)

    def _choose_shot(self, obs: Observation) -> Action:
        shuttle = obs.shuttle
        me = obs.me
        opp = obs.opponent

        # 刁钻选边：优先抓对手横向冲刺惯性打“反跑”，否则打向其预测站位的远角空当
        if abs(opp.vx) >= 1.50:
            side = -1.0 if opp.vx > 0.0 else 1.0
        else:
            proj_x = opp.x + opp.vx * 0.24
            side = -1.0 if proj_x > 0.15 else 1.0

        opp_stunned = opp.recovery_left >= 0.16
        opp_rushing_net = opp.vz > 1.0
        dist_center = ((me.x - self.CENTER_X) ** 2 + (me.z - self.CENTER_Z) ** 2) ** 0.5
        # 对手失位或硬直时将落点推向更刁钻的边线大角度
        sharp_x = side * (2.05 if (opp_stunned or abs(opp.x) > 0.65) else 1.88)

        # 高点：重杀进攻；仅在极偏边角且低体时规避 0.50s 杀球硬直，改用高远争取回位时间
        if shuttle.y >= 2.00:
            if dist_center > 2.65 and me.stamina < 25.0 and not opp_stunned:
                return Action.hit(ShotType.CLEAR, sharp_x, -6.05, face_angle=14.0)
            smash_z = -5.15 if (opp.z > -2.90 or opp_rushing_net) else -4.25 if opp.z < -4.40 else -4.55
            smash_face = -14.0 if (shuttle.y >= 2.18 or opp_stunned) else -9.0
            return Action.hit(ShotType.SMASH, sharp_x, smash_z, face_angle=smash_face)

        # 中低点抓对手硬直空当：对手处于挥拍/后摇硬直期难以折返，优先打反方向刁钻前后空当
        if opp_stunned:
            if opp.z < -3.60 and shuttle.y >= 1.35:
                return Action.hit(ShotType.DROP, side * 1.95, -1.55, face_angle=-10.0)
            if opp.z > -2.80:
                return Action.hit(
                    ShotType.CLEAR,
                    sharp_x,
                    -6.10,
                    target_apex_m=self.MID_APEX_M,
                )

        # 对手退得很深：压拍劈吊其前场对角空当
        if opp.z < -4.20:
            drop_face = -9.0 if me.stamina >= 35.0 else -3.0
            return Action.hit(ShotType.DROP, side * 1.85, -1.60, face_angle=drop_face)

        # 对手压到网前或正在前冲：平高球压过头顶打底线反角
        if opp.z > -2.50 or opp_rushing_net:
            return Action.hit(
                ShotType.CLEAR,
                sharp_x,
                -6.10,
                target_apex_m=self.MID_APEX_M,
            )

        # 中场相持：按来球高度与自身站位选择过渡球及对应拍面
        if shuttle.y >= 1.75:
            if dist_center > 2.30 or me.stamina < 35.0:
                # 失位或低体力：开拍极高防守高远，争取回位时间。
                return Action.hit(ShotType.CLEAR, sharp_x, -6.00, face_angle=14.0)
            return Action.hit(
                ShotType.CLEAR,
                sharp_x,
                -6.00,
                target_apex_m=self.MID_APEX_M,
            )
        if me.z <= 2.40 and shuttle.y >= 1.20:
            net_face = -5.0 if shuttle.y >= 1.50 else 9.0
            return Action.hit(ShotType.NET, side * 1.55, -1.25, face_angle=net_face)
        if me.z <= 2.80:
            lob_face = -6.0 if opp.z > -2.90 else 12.0
            return Action.hit(ShotType.LOB, sharp_x, -5.95, face_angle=lob_face)
        if shuttle.y < 1.35:
            return Action.hit(ShotType.DRIVE, sharp_x, -5.10, face_angle=-10.0)
        return Action.hit(ShotType.DROP, side * 1.75, -1.68, face_angle=-6.0)

    def _move_to_shuttle(self, obs: Observation) -> Action:
        shuttle = obs.shuttle
        me = obs.me

        # 来球朝己方半场飞行（或已进入己方半场）：提前向来球方向移动
        if shuttle.vz > 0.20 or (shuttle.z > 0.50 and shuttle.vz > -0.50):
            # 考虑自身剩余硬直，预判更远的提前量以便解硬直后直奔落点
            lead = 0.20 + min(0.18, me.recovery_left * 0.5) if shuttle.vz > 0.20 else 0.0
            target_x = _clamp(shuttle.x + shuttle.vx * lead, -2.45, 2.45)
            target_z = _clamp(shuttle.z + shuttle.vz * lead, 0.90, 6.30)
            return Action.move_to(target_x, target_z)

        # 球飞向对方半场：在 SWING 瞬间定格硬直期先稳住重心不乱耗体，进入 RECOVERY 后再回中心
        if me.state == STATE_SWING:
            return Action.stay()
        return Action.move_to(self.CENTER_X, self.CENTER_Z)
