# 1v1 单打羽毛球 AI 代码对战平台 — 工程规格说明书 (SPEC.md)

> **文档地位**：本项目**单一事实来源（Single Source of Truth）**。所有后端物理引擎、规则裁判、Python SDK、Bot 策略、前端 Three.js 3D 回放器与自动化测试必须严格遵守本规格说明书。任何字段、坐标轴、单位或公式的变更必须先修订本文档与 `contracts/replay.schema.json`。

---

## 1. 系统架构与核心约束

本平台采用 **「Python 离线高速模拟 + JSON 离线回放契约 + Three.js Web 3D 离线回放」** 架构：

1. **后端模拟引擎（`backend/`）**：纯 Python 确定性离线仿真，以 `120 Hz`（`dt = 1/120 s`）RK4 数值积分推进物理，以 `60 Hz` 调用双方 AI Bot 决策并采样写入回放文件（`replays/*.json`）。
2. **契约层（`contracts/`）**：以 `contracts/replay.schema.json` 为前后端唯一通信协议，禁止前后端耦合或私自定义未声明字段。
3. **前端回放器（`frontend/`）**：基于 Three.js 读取回放 JSON，按统一右手坐标系 1:1 渲染标准 BWF 球场、羽球轨迹、球员动画、比分面板与事件轴。
4. **策略层（`bots/`）**：参赛者继承统一 Python SDK 基类实现 `act(obs)`，引擎自动完成视角归一化与动作反变换，支持同一份 Bot 代码镜像自博弈。

---

## 2. 全栈统一坐标系与 BWF 单打球场几何

### 2.1 右手坐标系锁定（严禁前后端换轴）

全栈（物理引擎、Bot SDK、回放 JSON、Three.js 渲染）统一采用 **Three.js 右手坐标系**，单位恒为 **米（m）**，时间单位为 **秒（s）**，角度单位为 **弧度（rad）**：

- **X 轴（球场宽度）**：横向，右方向为 `+X`，左方向为 `-X`（以 Player 0 视角为参考）。
- **Y 轴（竖直高度）**：竖直向上为 `+Y`，地面为 `Y = 0.0`。
- **Z 轴（球场长度）**：纵向，球网平面位于 `Z = 0.0`。

> **严禁换轴铁律**：任何模块不得将 `Z` 映射为高度，也不得将 `Y` 映射为球场纵向坐标。

### 2.2 BWF 标准球场尺寸与场线坐标

所有场线宽度为 BWF 标准 `0.04 m`（40 mm），尺寸测量包含边线外沿（**压线判界内**）。

| 几何要素 | 精确坐标范围（单位：m） | 说明 |
|---|---|---|
| 球场总长（底线到低线） | `Z ∈ [-6.70, +6.70]` | 总长 `13.40 m`，对称分布于 `Z = 0` 两侧 |
| **单打有效界线（核心判罚）** | `X ∈ [-2.59, +2.59]`, `Z ∈ [-6.70, +6.70]` | 有效宽 `5.18 m`，有效长 `13.40 m` |
| 双打外边线（视觉渲染） | `X ∈ [-3.05, +3.05]`, `Z ∈ [-6.70, +6.70]` | 总宽 `6.10 m`，用于真实感渲染 |
| 前发球线 | `Z = +1.98` 与 `Z = -1.98` | 跨双打外边线 `X ∈ [-3.05, +3.05]` |
| 单打后发球线 | `Z = +6.70` 与 `Z = -6.70` | 与底线重合 |
| 双打后发球线（视觉渲染） | `Z = +5.94` 与 `Z = -5.94` | 仅用于视觉渲染，不参与单打发球判罚 |
| 中线（发球区分割线） | `X = 0.0`，`Z ∈ [1.98, 6.70]` 与 `Z ∈ [-6.70, -1.98]` | 将双方发球区分为左、右两个发球区 |
| 球网位置 | `Z = 0.0`，`X ∈ [-3.05, +3.05]` | 网柱位于 `(±3.05, 0, 0)` |
| 球网高度曲线 | $y_{\text{net}}(x) = 1.524 + 0.026 \cdot \left(\frac{x}{3.05}\right)^2$ | 中心 `Y = 1.524 m`，网柱处 `Y = 1.550 m`，网顶呈抛物线自然下垂；网身高度 `0.76 m`（下沿 `y_net(x) - 0.76`） |

### 2.3 双方站位与朝向定义

- **初始站位**：
  - **Player 0** 位于 `Z > 0` 半场（`side = +1`），面向 `-Z`（`yaw = π`）；其右侧为 `+X`，左侧为 `-X`。
  - **Player 1** 位于 `Z < 0` 半场（`side = -1`），面向 `+Z`（`yaw = 0`）；其右侧为 `-X`，左侧为 `+X`。
- **朝向角 `yaw` 约定**：采用 Three.js 标准 `rotation.y`，模型默认朝向 `+Z`，即朝向单位向量为 $(\sin(\text{yaw}), 0, \cos(\text{yaw}))$，计算公式为 `yaw = atan2(dir_x, dir_z)`。
- **换边支持**：Bo3 局间换边或决胜局 11 分换边时，双方 `side ∈ {+1, -1}` 互换，并在 `events` 中记录 `side_switch` 事件。
- **拍面角 `face_angle` 的镜像不变性**：`face_angle` 为绕球员横轴的拍面俯仰角（单位：度），定义在归一化球员视角中；换边等价于绕 Y 轴旋转 180°，俯仰角符号不变，`denormalize_action` 直接透传该值（见 §3.2、§4.3）。

---

## 3. 视角归一化规则（Side-Agnostic API）

为确保同一份 Bot 策略代码可在任意半场运行并支持镜像自博弈，引擎在调用任意球员的 `act(obs)` 前**必须**执行视角归一化，收到动作后再反变换回世界坐标系。

### 3.1 归一化坐标系定义

无论球员当前处于 `side = +1` 还是 `side = -1`，传给其 `act(obs)` 的 `Observation` 永远满足：
- **己方在 `Z > 0` 半场**，面向 `-Z`，己方右侧为 `+X`，己方左侧为 `-X`。
- **对手在 `Z < 0` 半场**，面向 `+Z`。
- **合法击球目标区域**恒位于对方半场 `Z ∈ [-6.70, 0)`。

### 3.2 坐标正逆变换公式（绕 Y 轴旋转 180°）

设球员当前所在半场符号为 $s \in \{+1, -1\}$：

- **世界坐标 → 归一化坐标**（构造 `Observation` 时）：
  $$(x', y', z') = (s \cdot x,\ y,\ s \cdot z)$$
  $$(v'_x, v'_y, v'_z) = (s \cdot v_x,\ v_y,\ s \cdot v_z)$$
  $$\text{yaw}' = \begin{cases} \text{yaw}, & s = +1 \\ \text{wrap}_{(-\pi, \pi]}(\text{yaw} + \pi), & s = -1 \end{cases}$$

- **归一化坐标 → 世界坐标**（解析 `Action` 时）：
  由于 $s^2 = 1$，反变换与正变换完全相同：
  $$(x, z) = (s \cdot x',\ s \cdot z')$$
  `face_angle` 为绕球员横轴的拍面俯仰角，绕 Y 轴旋转 180° 时符号不变，反变换原样透传：$\text{face\_angle} = \text{face\_angle}'$。

---

## 4. 拟真气动物理引擎规范

### 4.1 时间步长与数值积分

- **物理步长**：`dt = 1 / 120` 秒（`120 Hz`）。
- **积分方法**：经典四阶龙格-库塔法（RK4）。
- **决策与回放采样频率**：`60 Hz`（每 2 个物理步长调用 1 次 Bot `act(obs)`，并记录 1 帧到 `frames`）。

### 4.2 羽毛球气动微分方程

羽毛球在空中仅受重力与二次方空气阻力作用，加速度方程为：

$$\vec{a}(\vec{v}) = (0,\ -g,\ 0) - k \|\vec{v}\| \vec{v}$$

- 重力加速度：$g = 9.81\text{ m/s}^2$
- 空气阻力系数：$k = 0.21\text{ m}^{-1}$
- 理论终端速度：$v_t = \sqrt{g / k} = \sqrt{9.81 / 0.21} \approx 6.8348\text{ m/s}$
- 物理状态向量为 $(\vec{p}, \vec{v}) \in \mathbb{R}^6$，每步执行标准 RK4：
  - $k_1 = f(\vec{p}, \vec{v})$
  - $k_2 = f(\vec{p} + \frac{dt}{2}k_{1,p},\ \vec{v} + \frac{dt}{2}k_{1,v})$
  - $k_3 = f(\vec{p} + \frac{dt}{2}k_{2,p},\ \vec{v} + \frac{dt}{2}k_{2,v})$
  - $k_4 = f(\vec{p} + dt \cdot k_{3,p},\ \vec{v} + dt \cdot k_{3,v})$
  - 推进：$(\vec{p}_{n+1}, \vec{v}_{n+1}) = (\vec{p}_n, \vec{v}_n) + \frac{dt}{6}(k_1 + 2k_2 + 2k_3 + k_4)$

### 4.3 高层击球指令与数值二分打靶求解器（RK4 Shooting Solver）

> **强制约束**：高层击球指令 **严禁使用简化无阻力抛物线解析公式**。必须使用与主引擎完全一致的 `dt = 1/120` RK4 积分器进行数值二分打靶求解。

1. **标准指令签名**：`Action.hit(shot_type, target_x, target_z, face_angle=0.0)`
   - 为贯彻全栈统一右手坐标系（Y 竖直向上、Z 沿球场长度），目标地面落点坐标锁定为 `(target_x, target_z)`（位于 `Y = 0` 平面，归一化视角下目标半场为 `target_z < 0`），严禁将 `Y` 混用作球场纵向坐标。
   - `face_angle`（可选，默认 `0.0`，完全向后兼容旧签名）：球拍拍面俯仰角（loft），单位**度**，范围 `[-45, 45]`，越界自动钳制；非有限值（`NaN`/`±inf`）抛出 `ValueError`。语义（归一化球员视角）：`0°` 平拍（默认，旧行为）；`>0°` 后仰/open（拍面打开：弧线更高、过网余量更大、球速更慢、飞行时间更长）；`<0°` 前倾/closed（拍面下压：弧线更低平、过网余量更小但保留安全下限、球速更快、飞行时间更短）。目标落点 `(target_x, target_z)` 仍为准星，不因拍面角改变瞄准点；变化的是弧线、过网余量、初速/飞行时间与落点噪声（§5.4）。`ShotSolution.face_angle` 记录生效角度。
   - 拍面角为绕球员横轴的俯仰，换边绕 Y 轴旋转 180° 时符号不变（§2.3、§3.2）。
2. **竖直平面降维**：
   设击球点 $\vec{p}_0 = (x_0, y_0, z_0)$，加噪后的实际目标落点 $\vec{p}_t = (x_t, 0, z_t)$。由于阻力与 $\vec{v}$ 共线且重力仅沿 Y 轴，轨线严格位于该竖直平面内。令水平位移 $\Delta x = x_t - x_0, \Delta z = z_t - z_0$，水平总距 $D = \sqrt{\Delta x^2 + \Delta z^2}$，水平单位向量 $\hat{u} = (\Delta x / D, 0, \Delta z / D)$，过网水平距离 $D_{\text{net}} = D \cdot \frac{|z_0|}{|z_0 - z_t|}$，过网处 X 坐标 $x_{\text{net}} = x_0 + \Delta x \cdot \frac{|z_0|}{|z_0 - z_t|}$，过网基准高度 $y_{\text{net}} = y_{\text{net}}(x_{\text{net}})$。
3. **求解流程**：
   - 在给定出射仰角 $\theta$ 下，通过 2D RK4 模拟函数 `simulate_landing_dist(y0, v0, theta)` 推进至 $y \le 0$（最后一步线性插值求精确落距 $d_{\text{land}}$ 与过网高度 $y_{\text{cross}}$）。
   - 对初速标量 $v_0 \in [v_{\min}, v_{\max}^{\text{eff}}]$ 执行二分搜索（最多 24 次迭代，收敛容差 $|d_{\text{land}} - D| < 0.01\text{ m}$）。
   - **按球种确定仰角 $\theta$**：
     - **固定仰角球种**（`CLEAR`、`LOB`、`SERVE_LONG`）：优先使用预设仰角 $\theta_{\text{default}}$ 二分求 $v_0$；若过网高度低于最小余量，逐步抬升 $\theta$（步进 `2°` 至上限）重新求解。非零拍面角在此基础上叠加仰角偏置（见第 5 条）。
     - **贴网/过网余量球种**（`DROP`、`SMASH`、`DRIVE`、`NET`、`SERVE_SHORT`）：外层对仰角 $\theta \in [\theta_{\min}, \theta_{\max}]$ 二分或扫描（最多 12 步），寻找使过网高度最接近 $y_{\text{net}} + \Delta y_{\text{net}}^{\text{eff}}$ 且落点满足 $D$ 的最小可行仰角与对应初速 $v_0$（平拍时 $\Delta y_{\text{net}}^{\text{eff}} = \Delta y_{\text{net}}$，拍面角映射见第 5 条）。
   - **物理极值截断**：若所需 $v_0$ 超过该球种经体力/非甜蜜点折扣后的有效最大初速 $v_{\max}^{\text{eff}}$，则直接取 $v_0 = v_{\max}^{\text{eff}}$ 发射（球自然变短或下网，体现体能压制）。
4. **合成 3D 初速向量**：
   $$\vec{v}_0 = v_0 \cos\theta \cdot \hat{u} + (0,\ v_0 \sin\theta,\ 0)$$
5. **拍面角映射（`face_angle`）**：令 $\text{norm} = \text{face\_angle} / 45 \in [-1, 1]$，过网基准高度 $y_{\text{net}} = y_{\text{net}}(x_{\text{net}})$；体力/甜蜜点/失误折扣与 $v_{\max}^{\text{eff}}$ 规则保持不变。
   - **过网余量型球种**（`DROP`、`SMASH`、`DRIVE`、`NET`、`SERVE_SHORT`）：目标过网余量随拍面角变化：
     $$\Delta y_{\text{net}}^{\text{eff}} = \begin{cases} \Delta y_{\text{net}} + 0.42 \cdot \text{norm}, & \text{norm} \ge 0 \\ \max\left(0.03,\ \Delta y_{\text{net}} \cdot (1 - 0.85 \cdot (-\text{norm}))\right), & \text{norm} < 0 \end{cases} \quad (\text{m})$$
     再按原仰角扫描 + 细化流程求使实际过网余量贴近 $y_{\text{net}} + \Delta y_{\text{net}}^{\text{eff}}$ 且落点达标的仰角与初速（拍面非零时加密扫描/细化步数）。因此 closed 仰角更低、初速更高、过网余量更低但不触网；open 反之。
   - **固定仰角球种**（`CLEAR`、`LOB`、`SERVE_LONG`）：在平拍基准仰角 $\theta_{\text{base}}$（按原规则抬升后的角度）上叠加偏置 $\Delta\theta = 10^\circ \cdot \text{norm}$，并在可行范围内取最大可行偏置：候选角 $\theta = \text{clamp}(\theta_{\text{base}} + \Delta\theta \cdot k/10,\ \theta_{\min},\ 82^\circ)$，按 $k = 10, 9, \dots, 1$ 以 `0.1` 缩放步长回退，要求落点误差 $\le 0.15\text{ m}$ 且过网余量 $\ge \min(\Delta y_{\text{net}}^{\text{原}},\ 0.50\text{ m})$；若均不可行则回退平拍基准仰角。开角受有效最大初速 $v_{\max}^{\text{eff}}$ 限制会饱和（例如 `CLEAR` 通常最多抬高约 $+5^\circ$），闭角受安全过网下限约束。
   - 默认 `face_angle = 0°` 时 $\Delta y_{\text{net}}^{\text{eff}} = \Delta y_{\text{net}}$、$\Delta\theta = 0$，求解结果与原算法完全一致。

### 4.4 球种参数表（`ShotType`）

| `shot_type` | 中文名 | 求解模式 | 默认仰角 / 过网余量 $\Delta y_{\text{net}}$ | 基础最大初速 $v_{\max}$ (m/s) | 击球耗体 | 后摇硬直 (s) | 基础精度 $\sigma_{\text{base}}$ (m) |
|---|---|---|---|---|---|---|---|
| `CLEAR` | 高远球 | 固定仰角 | $\theta = 45^\circ$（过网 $\ge 1.80\text{ m}$） | `65.0` | `5.0` | `0.40` | `0.16` |
| `DROP` | 吊球 | 过网余量 | $\Delta y_{\text{net}} = 0.20\text{ m}$ | `45.0` | `3.0` | `0.32` | `0.12` |
| `SMASH` | 杀球 | 过网余量 | $\Delta y_{\text{net}} = 0.12\text{ m}$（需 $y_0 > y_{\text{net}} + 0.15$） | `85.0` | `8.0` | `0.50` | `0.22` |
| `DRIVE` | 平抽球 | 过网余量 | $\Delta y_{\text{net}} = 0.18\text{ m}$ | `70.0` | `4.0` | `0.38` | `0.18` |
| `NET` | 网前小球 | 过网余量 | $\Delta y_{\text{net}} = 0.10\text{ m}$ | `30.0` | `2.0` | `0.34` | `0.08` |
| `LOB` | 挑球 | 固定仰角 | $\theta = 55^\circ$（过网 $\ge 2.00\text{ m}$） | `62.0` | `4.5` | `0.40` | `0.16` |
| `SERVE_SHORT` | 短发球 | 过网余量 | $\Delta y_{\text{net}} = 0.12\text{ m}$（仅发球可用） | `35.0` | `1.0` | `0.26` | `0.08` |
| `SERVE_LONG` | 高远发球 | 固定仰角 | $\theta = 52^\circ$（仅发球可用） | `60.0` | `2.5` | `0.32` | `0.16` |

> **杀球高度约束**：若在 $y_0 \le y_{\text{net}}(x_{\text{net}}) + 0.15\text{ m}$ 时强行调用 `SMASH`，引擎自动降级为 `DRIVE` 过网求解，并标记 `is_mishit = true`。

> **拍面角适用方式**：`face_angle`（`[-45°, 45°]`，默认 `0°`）按 §4.3 第 5 条映射：过网余量型球种（`DROP`、`SMASH`、`DRIVE`、`NET`、`SERVE_SHORT`）调节目标过网余量（open 增大、closed 削减但保留安全下限）；固定仰角球种（`CLEAR`、`LOB`、`SERVE_LONG`）在平拍基准仰角上叠加 `+10° × norm` 偏置并在可行范围内饱和（如 `CLEAR` 开角通常最多抬高约 `+5°`）。两类模式均保持目标落点不变，仅改变弧线、过网余量、初速/飞行时间与噪声放大系数（§5.4）。

---

## 5. 防无限回合机制与球员动力学

为杜绝“完美移速 + 零失误”导致的无限多拍，引擎强制执行以下生理与物理限制：

### 5.1 移动动力学与场界限制

- **基础最大移速**：$v_{\text{move,base}} = 5.6\text{ m/s}$
- **启动加速度**：$a_{\text{accel}} = 18.0\text{ m/s}^2$
- **急停/反向制动加速度（惯性）**：$a_{\text{brake}} = 22.0\text{ m/s}^2$
  - 当期望速度 $\vec{v}_{\text{des}}$ 与当前速度 $\vec{v}$ 夹角 $> 90^\circ$ 或减速时使用 $a_{\text{brake}}$；加速时使用 $a_{\text{accel}}$。
- **球员可移动区域**：
  - $X \in [-3.60, +3.60]\text{ m}$（允许适度跑出双打边线救球）
  - 己方半场 $s \cdot Z \in [0.75, 7.60]\text{ m}$（球员中心最小离网距离 $0.75\text{ m}$，避免贴网站立并与击球圆柱大面积重叠；禁止触网或穿网）

### 5.2 体力系统（Stamina `0.0 ~ 100.0`）

- **初始与恢复**：
  - 每局开始双方体力重置为 `100.0`。
  - 每回合死球后、下一分开始前，双方恢复 `+22.0`（上限 `100.0`）。
  - 回合中低速移动（$\|\vec{v}\| < 1.5\text{ m/s}$）时缓慢恢复 `+2.0 / s`。
- **消耗公式**：
  - 冲刺消耗（$\|\vec{v}\| > 2.5\text{ m/s}$）：$\dot{c}_{\text{sprint}} = 1.8 \cdot (\|\vec{v}\| - 2.5)^2\text{ / s}$
  - 急停变向附加消耗（制动且 $\|\vec{v}\| > 2.0\text{ m/s}$）：$\dot{c}_{\text{brake}} = 3.0\text{ / s}$
  - 单次击球消耗：见 4.4 节球种参数表。
- **低体力惩罚**（令 $s_{\text{stam}} = \text{stamina} / 100 \in [0, 1]$）：
  - **有效最大移速**：
    $$v_{\text{move,eff}} = v_{\text{move,base}} \cdot \begin{cases} 1.0, & s_{\text{stam}} \ge 0.5 \\ 0.65 + 0.70 \cdot s_{\text{stam}}, & s_{\text{stam}} < 0.5 \end{cases}$$
  - **有效最大击球初速**：
    $$v_{\text{shot,eff}} = v_{\text{shot,max}} \cdot \left(0.75 + 0.25 \sqrt{s_{\text{stam}}}\right)$$

### 5.3 击球可达包络与连续扫掠防穿模

- **水平可达半径**：$R_{\text{horiz}} = 1.05\text{ m}$（甜蜜点核心半径 $R_{\text{sweet}} = 0.75\text{ m}$）。该半径与球拍臂展（肩到拍头约 `1.05 m`）一致，避免此前 `1.35 m` 判定造成“球离球拍尚远却被隔空击出”。
- **垂直可达范围**：$Y \in [0.20, 2.75]\text{ m}$（甜蜜点高度区间 $[0.85, 2.35]\text{ m}$）。
- **合法击球区（网前禁击带/死区）**：合法击球点必须位于击球方半场且 $s \cdot z \ge 0.35\text{ m}$（`HIT_ZONE_MIN_Z = 0.35`）。即球网两侧各 `0.35 m` 为网前禁击带，球必须先合法过网并飞入己方半场至少 `0.35 m` 才可被击打；不允许在 $z \approx 0$ 钳位击球或在对方半场击球。`obs.can_hit` 与连续扫掠击球判定均按此门控。
- **连续线段扫掠检测（Continuous Swept-Segment Detection）**：
  在每个物理步 $[t, t + dt]$，先调用 `clip_segment_to_hit_zone(p0, p1, side)` 将羽球位移线段 $\overline{\vec{P}(t)\vec{P}(t + dt)}$ 裁剪到合法击球区 $s \cdot z \ge 0.35\text{ m}$，返回 `(t_enter, t_exit, seg_p0, seg_p1)`（线段未进入合法区则返回 `None`，直接跳过求交）；再对裁剪后的子线段 `seg_p0 → seg_p1` 与球员竖直圆柱体（中心 $(p_x, p_z)$，半径 $R_{\text{horiz}}$，高度 $[0.20, 2.75]$）调用 `swept_segment_cylinder_intersect` 解析求交，取首次进入包络的参数 $\tau_{\text{sub}} \in [0, 1]$，并还原到原步内参数 $\tau = t_{\text{enter}} + \tau_{\text{sub}} \cdot (t_{\text{exit}} - t_{\text{enter}})$ 作为精确击球点 $\vec{P}_{\text{hit}} = \vec{P}(t) + \tau(\vec{P}(t+dt) - \vec{P}(t))$，彻底消除高速杀球穿模与网前/过网非法击球。同一球员仍受挥拍硬直（§5.5）与每帧一次击球消耗限制。

### 5.4 落点确定性高斯噪声与非甜蜜点失误

每次击球的目标落点 `(target_x, target_z)` 施加 2D 独立高斯噪声 $\epsilon_x, \epsilon_z \sim \mathcal{N}(0, \sigma^2)$。随机数由比赛全局 `seed` 驱动的 Python 标准库 `random.Random(seed)` 生成（使用 `rng.gauss(0.0, sigma)`），确保跨平台 100% 可复现。

$$\sigma = \sigma_{\text{base}}(\text{shot\_type}) \cdot \left(1 + 1.5 (1 - s_{\text{stam}})^2\right) \cdot \left(1 + 1.8 \delta_{\text{reach}} + 0.6 \delta_{\text{height}} + 0.15 \|\vec{v}_{\text{self}}\|\right) \cdot \left(1 + 0.30 \left(\frac{|\text{face\_angle}|}{45}\right)^{1.5}\right)$$

其中：
- 拍面因子：$\left(1 + 0.30 \cdot (|\text{face\_angle}| / 45)^{1.5}\right)$，`0°` 时 `× 1.0`（旧行为不变），`±30°` 约 `× 1.17`，`±45°` 时 `× 1.30`；体力、甜蜜点偏离与 `is_mishit` 系数保持不变。
- 水平偏离度 $\delta_{\text{reach}} = \text{clamp}\left(\frac{d_{\text{horiz}} - R_{\text{sweet}}}{R_{\text{horiz}} - R_{\text{sweet}}},\ 0,\ 1\right)$
- 高度偏离度 $\delta_{\text{height}} = \begin{cases} 0, & y_0 \in [0.85, 2.35] \\ \text{clamp}\left(\frac{0.85 - y_0}{0.85 - 0.20}, 0, 1\right), & y_0 < 0.85 \\ \text{clamp}\left(\frac{y_0 - 2.35}{2.75 - 2.35}, 0, 1\right), & y_0 > 2.35 \end{cases}$
- **非甜蜜点判定（`is_mishit`）**：当 $\delta_{\text{reach}} > 0.65$ 或 $\delta_{\text{height}} > 0.65$ 或 $s_{\text{stam}} < 0.20$ 时，判定为非甜蜜点失误（`is_mishit = true`），额外叠加噪声系数 `× 1.3` 并将有效最大初速再打 `0.9` 折。

### 5.5 挥拍硬直与动作状态机

球员动作状态枚举（同步写入回放帧整数编码）：
- `0 = IDLE`：静止待机，可移动、可击球。
- `1 = MOVE`：移动中，可随时击球。
- `2 = SWING`：击球瞬时及挥拍动作前半段（持续 `0.14 s`，`swing_progress` 从 `0.0 → 0.5`），最大移速压制为 $0.08 \cdot v_{\text{move,eff}}$（落地/蹬跨定格硬直）。
- `3 = RECOVERY`：后摇硬直（持续 `recovery_time - 0.14 s`，`swing_progress` 从 `0.5 → 1.0`），最大移速随恢复进度由 $0.08 \to 0.24 \cdot v_{\text{move,eff}}$ 平滑释放。
- `4 = SERVE_READY`：发球/接发球静止准备状态。

**硬直规则**：
- 处于 `IDLE`/`MOVE` 且球位于合法击球区（己方半场且 $s \cdot z \ge 0.35\text{ m}$，见 §5.3）并处于可达包络内、且已脱离反应窗口（§5.6）时，发出 `hit` 指令立即结算击球并进入 `SWING → RECOVERY`（总时长为表 4.4 中的后摇硬直时间）。
- 在 `SWING` 与 `RECOVERY` 期间，**禁止再次击球**，且移动受两段式硬直锁速约束。
- 若球不在可达包络内但处于己方半场（$s \cdot z \ge 0$）且位于 `1.0x ~ 1.5x` 可达半径内发出 `hit`，触发空挥硬直 `0.28 s`（状态进入 `SWING/RECOVERY`）；超出 `1.5x` 半径则忽略该击球指令。反应窗口期内不触发空挥（§5.6）。
- **触点帧与动画对齐**：`hit` 事件的 `time` 记录精确接触时刻 `sim_time + τ·DT`（`frame` 仍为 60 Hz 决策帧）。回放前端在该帧直接显示接触姿态（`p = 0.5`）并用 IK 将拍头对准事件 `pos`，后续 `SWING/RECOVERY` 帧把后端 `swing_progress` 映射为随挥进度 `0.5 + 0.5·swing_progress`；羽球在 `frame → frame+1` 之间按 `pos` 折线插值，消除“球已飞出、球拍仍在引拍”的视觉错位。帧数组 19 元组布局与后端物理状态机不变。
- **回合拍数兜底**：单回合超过 `200` 拍时强制判重发（不计分），防止极端死循环。

### 5.6 反应窗口（`REACTION_TIME = 0.24 s`）

- 自上一次击球（含发球）起 `0.24 s` 内，任何球员均不可回击，体现人类视觉反应与举拍准备时间。
- 该窗口同时门控 `obs.can_hit` 与连续扫掠击球判定；挥拍硬直（§5.5）与每帧一次击球消耗限制仍独立生效。
- 反应窗口期内不触发空挥判定（上述前场 `1.0x ~ 1.5x` 挥空硬直规则不变，仅受此窗口门控）。
- 该限制消除修复前存在的 `0.017 s` 级网前互打：修复后相邻击球间隔不低于 `0.20 s`（`hit` 事件的 `time` 记录精确接触时刻 `sim_time + τ·DT`，回归测试按 `REACTION_TIME - 5e-4` 舍入容差断言所有相邻 `serve/hit` 间隔）；网前专项哨兵进一步拒绝任何间隔 `< 0.10 s` 的击球，允许间隔贴近 `0.20 s` 的合法快节奏网前对拉（见 `tests/test_net_physics_and_face_angle.py`）。

---

## 6. BWF 标准单打赛制与判罚规则

### 6.1 计分与赛制

- **21 分制每球得分（Rally Point System）**。
- **单局胜负**：
  - 先到 21 分且领先至少 2 分者赢下该局。
  - 20 平后，需连续领先 2 分获胜。
  - 29 平后，先得第 30 分者直接获胜。
- **局数配置**：支持 `best_of ∈ {1, 3}`（Bo1 / Bo3，**默认 `best_of = 1`** 便于快速模拟与回放）。
- **换边规则**：Bo3 时每局结束交换半场；决胜局（第 3 局）任一方率先达到 11 分时交换半场，并在 `events` 中发出 `side_switch` 事件。

### 6.2 发球区与对角发球规则

每回合由上一分得分方发球（首局 0-0 由 Player 0 发球，Bo3 后续局由上一局胜方发球）。发球前引擎自动复位双方至合法站位（归一化视角下）：
- 发球方当前局得分为 **偶数（0, 2, 4, ...）**：
  - 发球方站于**己方右发球区**：`(+0.85, 0, +2.35)`
  - 接发球方站于**对方右发球区**（对角）：`(-1.15, 0, -3.60)`
  - **合法发球落点区**（对方右发球区）：`X ∈ [-2.59, 0.0]` 且 `Z ∈ [-6.70, -1.98]`（压线算界内）。
- 发球方当前局得分为 **奇数（1, 3, 5, ...）**：
  - 发球方站于**己方左发球区**：`(-0.85, 0, +2.35)`
  - 接发球方站于**对方左发球区**（对角）：`(+1.15, 0, -3.60)`
  - **合法发球落点区**（对方左发球区）：`X ∈ [0.0, +2.59]` 且 `Z ∈ [-6.70, -1.98]`（压线算界内）。
- 发球击球高度固定为 `Y = 1.10 m`（满足 BWF 1.15 m 发球高度限制）。发球方须使用 `SERVE_SHORT` 或 `SERVE_LONG`（若返回其他球种或超时，自动回退为安全 `SERVE_SHORT` 或在 `strict_mode` 下判违例）。

### 6.3 死球与违例判罚（`reason` 枚举）

| `reason` | 触发条件 | 得分方 |
|---|---|---|
| `in_bounds` | 羽球合法过网后，首次触地（$Y \le 0$）落于对方单打有效界内（发球回合需在对应对角发球区内） | 最后击球方 |
| `out` | 羽球过网后首次触地落于单打有效界外（$|X| > 2.59$ 或 $|Z| > 6.70$） | 最后击球方的对手 |
| `net` | 羽球穿过 `Z = 0` 平面时 $Y < y_{\text{net}}(X)$（撞网），或未过网即落回己方半场 | 最后击球方的对手 |
| `fault` | 发球落点未进入合法对角发球区（短于 `|Z| < 1.98` 或偏入错误半区）；过网击球（球尚在对方半场即击打）；同一方连击；`strict_mode` 下 Bot 异常/超时 | 违例方的对手 |
| `double_bounce` | 羽球在地面弹跳（物理引擎首次触地即结算，此枚举保留用于扩展及特殊违例记录） | 落点半场球员的对手 |

---

## 7. 离线回放数据契约（`contracts/replay.schema.json`）

回放文件为标准 UTF-8 JSON，顶层结构包含 4 个固定键：`schema_version`、`meta`、`events`、`frames`。

### 7.1 紧凑帧数组定义（`frames[i]`，固定 19 元组）

每帧固定为 19 个数值组成的数组（60 Hz 采样，世界坐标系，建议保留 3~4 位小数以控制体积；拍面角 `face_angle` 仅记录在 `serve`/`hit` 事件中，不进入帧数组，19 元组布局保持不变）：

| 索引 | 字段名 | 类型 | 单位 / 范围 | 说明 |
|---|---|---|---|---|
| `0` | `t` | number | 秒 (`>= 0`) | 相对比赛开始时间戳 |
| `1` | `sx` | number | m | 羽球世界 X 坐标 |
| `2` | `sy` | number | m | 羽球世界 Y 高度 |
| `3` | `sz` | number | m | 羽球世界 Z 坐标 |
| `4` | `svx` | number | m/s | 羽球速度 X 分量（兼作 3D 朝向） |
| `5` | `svy` | number | m/s | 羽球速度 Y 分量 |
| `6` | `svz` | number | m/s | 羽球速度 Z 分量 |
| `7` | `p0_x` | number | m | Player 0 世界 X 坐标 |
| `8` | `p0_z` | number | m | Player 0 世界 Z 坐标 |
| `9` | `p0_yaw` | number | rad (`[-π, π]`) | Player 0 朝向角（`atan2(dx, dz)`） |
| `10` | `p0_stamina` | number | `0..100` | Player 0 当前体力 |
| `11` | `p0_state` | int | `0..4` | Player 0 状态（`0:IDLE, 1:MOVE, 2:SWING, 3:RECOVERY, 4:SERVE_READY`） |
| `12` | `p0_swing` | number | `0.0..1.0` | Player 0 挥拍进度（非挥拍为 `0`） |
| `13` | `p1_x` | number | m | Player 1 世界 X 坐标 |
| `14` | `p1_z` | number | m | Player 1 世界 Z 坐标 |
| `15` | `p1_yaw` | number | rad (`[-π, π]`) | Player 1 朝向角 |
| `16` | `p1_stamina` | number | `0..100` | Player 1 当前体力 |
| `17` | `p1_state` | int | `0..4` | Player 1 状态 |
| `18` | `p1_swing` | number | `0.0..1.0` | Player 1 挥拍进度 |

### 7.2 事件列表定义（`events`）

所有离散关键事件按 `frame` 升序记录，完整 JSON Schema 定义见 `contracts/replay.schema.json`，涵盖 6 类事件：
- `serve`：发球瞬时事件（含 `player`, `shot_type`, `pos`, `vel`, `speed`, `target`, `is_mishit`, `stamina_after`, `service_court`，以及可选 `face_angle`）
- `hit`：回合击球事件（含 `player`, `shot_type`, `pos`, `vel`, `speed`, `target`, `is_mishit`, `stamina_after`，以及可选 `face_angle`）
- `point`：得分/死球事件（含 `scorer`, `reason`, `score`, `game_index`, `rally_shots`, `landing_pos`）
- `side_switch`：换边事件（含 `player_sides`, `reason`）
- `game_end`：单局结束事件（含 `game_index`, `game_winner`, `score`, `games_score`）
- `match_end`：全场比赛结束事件（含 `winner`, `games_score`）

> `face_angle`（可选，number，范围 `[-45, 45]`）：由引擎按 `_round4` 写入 `serve`/`hit` 事件，`0` = 平拍、正 = 后仰/open、负 = 前倾/closed。Schema 中不是 `required` 字段，旧回放（如 `contracts/mock_replay.json`）缺失该字段时按 `0°` 处理，保持前后端兼容。

---

## 8. 仓库目录规划

```text
badminton Game/
├── SPEC.md                     # 本文件：单一事实来源工程规格说明书
├── PLAYER_GUIDE.md             # 面向人类与 AI 参赛者的规则与 Python SDK 指南
├── contracts/
│   ├── replay.schema.json      # 离线回放文件严格 JSON Schema
│   └── mock_replay.json        # 约 180 帧（3 秒）标准多拍回放假数据
├── backend/                    # Python 物理引擎、裁判、打靶求解器与 SDK
├── frontend/                   # Three.js Web 3D 离线回放器
├── bots/                       # 内置示例 AI（sample_bot.py、adaptive_bot.py）与参赛者策略脚本
├── tests/                      # 物理精度、规则边界与 Schema 校验测试
└── replays/                    # 离线模拟生成的回放 JSON 输出目录
```
