# 1v1 单打羽毛球 AI 代码对战平台 — 参赛指南与 Python SDK 规范

欢迎参加 1v1 单打羽毛球 AI 代码对战！本指南面向人类开发者与 AI 策略编写者，严格对齐 `SPEC.md` 中的物理、规则与接口定义。

---

## 1. 比赛规则速览（BWF 单打标准）

- **赛制**：21 分制每球得分；20 平后需领先 2 分获胜；29 平先到 30 分胜。默认一局定胜负（Bo1），也支持三局两胜（Bo3）。
- **单打有效场地**：
  - 宽：`X ∈ [-2.59, +2.59]`（总宽 `5.18 m`）
  - 长：`Z ∈ [-6.70, +6.70]`（总长 `13.40 m`，球网位于 `Z = 0`）
  - 压线算界内；球网中心高 `1.524 m`，网柱（`X = ±3.05`）高 `1.550 m`。
- **对角发球规则**（所有坐标均以你的归一化视角描述）：
  - **你的当前得分为偶数（0, 2, 4...）**：你在**己方右发球区**发球，球必须落入**对方右发球区** `X ∈ [-2.59, 0.0], Z ∈ [-6.70, -1.98]`。
  - **你的当前得分为奇数（1, 3, 5...）**：你在**己方左发球区**发球，球必须落入**对方左发球区** `X ∈ [0.0, +2.59], Z ∈ [-6.70, -1.98]`。
  - 发球时必须使用 `ShotType.SERVE_SHORT` 或 `ShotType.SERVE_LONG`，击球高度由引擎固定为 `1.10 m`。

---

## 2. 统一视角坐标系（Side-Agnostic）

你**无需关心**自己当前是在球场的哪一侧！引擎在每次调用 `act(obs)` 之前都会自动完成视角归一化：

```text
               对方底线 Z = -6.70
       ┌───────────────┬───────────────┐
       │  对方右发球区   │  对方左发球区   │   Z = -1.98 (对方前发球线)
       │ X∈[-2.59, 0]  │ X∈[0, +2.59]  │
       ├───────────────┴───────────────┤
       │          对方前场              │
═══════╪═══════════════╪═══════════════╪═══════  Z = 0.00 (球网，中心高 1.524m)
       │          己方前场              │
       ├───────────────┬───────────────┤
       │  己方左发球区   │  己方右发球区   │   Z = +1.98 (己方前发球线)
       │ X∈[-2.59, 0]  │ X∈[0, +2.59]  │
       └───────────────┴───────────────┘
               己方底线 Z = +6.70

  -X (己方左侧) ◄──────────────► +X (己方右侧)
  +Y 竖直向上（地面 Y = 0）
```

- **己方永远位于 `Z > 0` 半场**，面向 `-Z`。
- **对手永远位于 `Z < 0` 半场**，面向 `+Z`。
- **击球目标 `(target_x, target_z)` 永远瞄准对方半场**（`target_x ∈ [-2.59, +2.59]`，`target_z ∈ [-6.70, 0.0)`）。
- **站位与合法击球区**：球员中心离网至少 `0.75 m`（己方半场可移动范围 `Z ∈ [0.75, 7.60]`）；球网两侧各 `0.35 m` 为**网前禁击带**，球必须过网进入己方半场至少 `0.35 m`（`Z >= 0.35`）才可被击打。
- **反应窗口**：自上一次击球（含发球）起 `0.20 s` 内不可回击；引擎通过 `obs.can_hit` 自动反映该窗口。

---

## 3. Python SDK 接口规范

所有参赛 Bot 均放置在 `bots/` 目录下，继承自 `backend.sdk.BaseBot`（由后端引擎提供）：

### 3.1 核心枚举：`ShotType`

```python
from enum import Enum

class ShotType(str, Enum):
    CLEAR = "CLEAR"              # 高远球：高弧度压后场，耗时久，利于回位
    DROP = "DROP"                # 吊球：贴网下坠，调动对手上网
    SMASH = "SMASH"              # 杀球：高速下压（需击球点高于网顶+0.15m），耗体高、硬直长
    DRIVE = "DRIVE"              # 平抽球：平快过网，压迫对手反应时间
    NET = "NET"                  # 网前小球：近网轻放，消耗低、精度高
    LOB = "LOB"                  # 挑球：网前防守挑高至对方后场
    SERVE_SHORT = "SERVE_SHORT"  # 网前短发球（仅发球阶段合法）
    SERVE_LONG = "SERVE_LONG"    # 后场高远发球（仅发球阶段合法）
```

### 3.2 观测状态：`Observation`（60 Hz 传入，已归一化）

```python
@dataclass(frozen=True)
class PlayerObs:
    x: float              # 地面 X 坐标 (m)
    z: float              # 地面 Z 坐标 (m)
    vx: float             # X 方向瞬时速度 (m/s)
    vz: float             # Z 方向瞬时速度 (m/s)
    yaw: float            # 朝向角 (rad)
    stamina: float        # 当前体力 (0.0 ~ 100.0)
    state: int            # 0:IDLE, 1:MOVE, 2:SWING, 3:RECOVERY, 4:SERVE_READY
    recovery_left: float  # 剩余挥拍硬直时间 (s)，>0 时无法击球（与 0.20s 反应窗口独立）

@dataclass(frozen=True)
class ShuttleObs:
    x: float              # 羽球 X (m)
    y: float              # 羽球高度 Y (m)
    z: float              # 羽球 Z (m)
    vx: float             # 羽球速度 X (m/s)
    vy: float             # 羽球速度 Y (m/s)
    vz: float             # 羽球速度 Z (m/s)

@dataclass(frozen=True)
class Observation:
    time: float                  # 当前比赛时间 (s)
    dt: float                    # 决策步长 (1/60 s)
    phase: str                   # "SERVE" | "RALLY" | "POINT_OVER"
    is_my_serve: bool            # phase == "SERVE" 时，是否轮到己方发球
    service_court: str           # "right" | "left"（当前回合合法发球区）
    my_score: int                # 己方当前局得分
    opp_score: int               # 对手当前局得分
    my_games: int                # 己方已赢局数
    opp_games: int               # 对手已赢局数
    rally_shots: int             # 当前回合已击球拍数
    me: PlayerObs                # 己方状态（恒在 Z > 0）
    opponent: PlayerObs          # 对手状态（恒在 Z < 0）
    shuttle: ShuttleObs          # 羽球状态
    can_hit: bool                # 引擎预判：羽球在己方合法击球区（Z >= 0.35）且可达包络内、已过 0.20s 反应窗口、无硬直
```

### 3.3 动作指令：`Action`

每帧 `act(obs)` 必须返回一个 `Action` 实例：

```python
class Action:
    @classmethod
    def stay(cls) -> "Action":
        """原地制动并保持待机（低速时缓慢恢复体力）"""

    @classmethod
    def move_to(cls, target_x: float, target_z: float) -> "Action":
        """向归一化坐标系地面点 (target_x, target_z) 移动（受加速度、急停惯性与体力限制）"""

    @classmethod
    def hit(cls, shot_type: ShotType, target_x: float, target_z: float,
            face_angle: float = 0.0) -> "Action":
        """
        高层击球指令：以指定球种瞄准对方半场地面点 (target_x, target_z)。
        face_angle 为可选拍面俯仰角（单位：度，默认 0.0，范围 [-45, 45]；越界自动钳制，
        非有限值抛 ValueError）：
          0°  平拍（默认，与旧签名完全向后兼容）
          >0° 后仰/开放（拍面打开：弧线更高、过网余量更大、球更慢、飞行时间更长）
          <0° 前倾/封闭（拍面下压：弧线更低平、过网余量更小但保持安全下限、球更快）
        目标落点仍为 (target_x, target_z)，拍面角只改变弧线/过网余量/球速/飞行时间，
        并放大落点高斯噪声（±45° 时 σ ×1.30，±30° 约 ×1.17）。
        引擎自动使用 RK4 数值二分打靶求解精确 3D 初速，并按体力/甜蜜点偏离施加高斯落点噪声。
        注意：target_x 对应横向 X，target_z 对应纵向 Z（对方半场为负值），严禁与高度 Y 混淆。
        """
```

### 3.4 策略基类与生命周期：`BaseBot`

```python
class BaseBot:
    name: str = "UnnamedBot"

    def on_match_start(self, seed: int, best_of: int) -> None:
        """可选：比赛开始时回调一次，可用于初始化内部状态。"""

    def on_rally_start(self, obs: Observation) -> None:
        """可选：每回合发球前回调一次。"""

    def act(self, obs: Observation) -> Action:
        """
        必须实现：每 1/60 秒调用一次，返回当前帧动作。
        建议单次耗时 < 10 ms（硬超时阈值 50 ms）。
        """
        raise NotImplementedError
```

---

## 4. 关键物理与制胜机制提示

1. **真实空气阻力（$k = 0.21\text{ m}^{-1}$）**：
   羽毛球初速极快（杀球可达 `85 m/s`），但减速极剧烈，终端下落速度仅约 `6.83 m/s`。切勿用高中无阻力抛物线预测落点！建议在 Bot 内使用简易 RK4 向前推演落点来提前跑位。
2. **甜蜜点与精度控制**：
   - 水平可达半径 `1.05 m`，但**甜蜜点半径仅 `0.75 m`**；垂直可达 `[0.20, 2.75] m`，**甜蜜点高度为 `[0.85, 2.35] m`**。判定半径与球拍臂展一致，击球点必须在拍头可及范围内；回放前端会在命中帧将拍头对准实际击球点。
   - 在跑动中（自身速度大）或极限伸拍（偏离甜蜜点）强行击球，落点高斯噪声 $\sigma$ 会大幅放大，极易出界或触发 `is_mishit`。**先到位、稍制动再击球**，比贴线强行盲抽稳定得多。
3. **体力博弈**：
   - 体力低于 `50` 时最大移速开始线性下降（最低降至 `65%`）；全速冲刺（`5.6 m/s`）每秒消耗约 `17.3` 体力，而一次杀球消耗 `8.0` 体力。
   - 回合间隙固定恢复 `+22.0` 体力；回合中低速站位（`< 1.5 m/s`）每秒恢复 `+2.0`。通过拉吊结合（`CLEAR` + `DROP`）消耗对手体力，再抓高点 `SMASH` 终结回合是经典战术。
4. **挥拍硬直**：
   - 每次击球后有 `0.22s ~ 0.36s` 硬直（杀球最长 `0.36s`），期间移速受限至 `35%`。盲目在被动位置杀球容易被对手反抽空当。
5. **网前站位、禁击带与反应窗口**：
   - 球员中心离网至少 `0.75 m`（己方半场可移动 `Z ∈ [0.75, 7.60]`），不能贴网站立；合法击球点须位于己方半场且 `Z >= 0.35 m`，即球网两侧各 `0.35 m` 为**网前禁击带/死区**，球必须先过网并飞入己方半场至少 `0.35 m` 才可被击打，不能在 `Z ≈ 0` 或对方半场击球。`obs.can_hit` 已按此门控。
   - 自上一次击球（含发球）起 `0.20 s` 反应窗口内不可回击，体现视觉反应与举拍准备；该窗口与挥拍硬直独立生效。前场挥空判定不变（球在己方半场且处于 `1.0x ~ 1.5x` 可达半径内发出 `hit` 会进入 `0.18 s` 硬直），但反应窗口期内不触发空挥。
6. **球拍拍面角度 `face_angle`**：
   - 单位度，范围 `[-45, 45]`，默认 `0.0`（不传参即旧行为，完全向后兼容）；越界自动钳制，非有限值抛出 `ValueError`。正值后仰/开放（拍面打开）：弧线更高、过网余量更大、球速更慢、飞行时间更长；负值前倾/封闭（拍面下压）：弧线更低平、过网余量更小但保留安全下限、球速更快、飞行时间更短。**目标落点 `(target_x, target_z)` 不变**，变化的是弧线、过网余量、球速、飞行时间与噪声。
   - 过网余量型球种（`DROP`/`SMASH`/`DRIVE`/`NET`/`SERVE_SHORT`）：按 `norm = face_angle / 45` 调整目标过网余量——open 增加 `+0.42 × norm m`；closed 最多削减 `85%`，下限 `0.03 m`，随后仍按 RK4 扫描/细化求使实际过网余量贴近目标且落点达标的仰角与初速。
   - 固定仰角球种（`CLEAR`/`LOB`/`SERVE_LONG`）：在平拍基准仰角上叠加 `+10° × norm` 偏置，在落点误差 `≤ 0.15 m` 且过网余量不低于 `min(原最小余量, 0.50 m)` 的约束下取最大可行偏置（以 `0.1` 步长回退）；开角受有效最大初速限制会饱和（例如 `CLEAR` 通常最多抬高约 `+5°`）。
   - 噪声代价：落点高斯噪声 `σ` 额外乘 `1 + 0.30 × (|face_angle| / 45)^1.5`（`±45°` 时 ×1.30，`±30°` 约 ×1.17）；体力、甜蜜点与失误系数不变。
   - 因换边是绕 Y 轴旋转 180°，`face_angle` 符号在两侧半场不变，引擎自动透传。内置示例 `bots/sample_bot.py` 与 `bots/adaptive_bot.py` 均仅对 `SMASH` 使用 `-8°`，其余球种保持默认 `0°`；旧 Bot 不传该参数时按 `0°` 平拍求解，接口向后兼容。

---

## 5. 极简入门模板（示例）

仓库内置两位可直接运行的选手（同一份代码均可作为双方镜像自博弈）：
- `bots/sample_bot.py`（基础示例）：发短球 + 按来球高度与站位选择 `SMASH` / `CLEAR` / `DROP` / `LOB` / `NET` / `DRIVE`。
- `bots/adaptive_bot.py`（进阶战术示例）：用与引擎一致的 RK4 气动模型（`g=9.81, k=0.21`）实时预判来球落点、过网高度、挂网与落地时间；预判来球将出界或挂网时原地 `stay()` 不追球，让对手失误并保留/恢复体力；界内球按“剩余距离 / 可用时间”决定跑速，时间紧才冲刺、时间充裕时低速移动；结合对手站位（压网则打后场空当、退深则吊/劈吊前场、网前则挑高）与来球高度选择球种与落点；同时在线统计对手球种配比、高点杀球倾向、击球站位与落点前后/左右偏好，形成球风画像（`smash_rusher` 强攻型 / `net_specialist` 网前型 / `lifter` 拉吊型 / `all_court` 全面型）并据此动态调整回位站位、发球长短配比与回球策略，`profile_summary()` 可导出学到的画像与策略参数。

以下仅展示最小可运行结构（请勿直接当作高强度策略）：

```python
from backend.sdk import Action, BaseBot, Observation, ShotType

class StarterBot(BaseBot):
    name = "StarterBot"

    def act(self, obs: Observation) -> Action:
        # 1. 发球阶段
        if obs.phase == "SERVE":
            if obs.is_my_serve:
                tx = -1.20 if obs.service_court == "right" else 1.20
                return Action.hit(ShotType.SERVE_SHORT, tx, -2.50)
            return Action.stay()

        # 2. 回合阶段：可击球时打向对手反方向后场
        if obs.can_hit:
            target_x = 1.80 if obs.opponent.x < 0 else -1.80
            if obs.shuttle.y > 2.0 and obs.me.z < 4.5:
                # 可选 face_angle：-10° 微前倾，弧线更平、球速更快（目标落点不变，噪声略增）
                return Action.hit(ShotType.SMASH, target_x, -4.50, face_angle=-10.0)
            return Action.hit(ShotType.CLEAR, target_x, -5.80)

        # 3. 球向己方飞来时追踪球，否则回中心点待机
        if obs.shuttle.vz > 0:
            return Action.move_to(obs.shuttle.x, max(0.9, min(6.2, obs.shuttle.z)))
        return Action.move_to(0.0, 3.60)
```
