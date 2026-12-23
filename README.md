# 1v1 单打羽毛球 AI 代码对战平台

基于 **「Python 离线高速气动模拟 + Three.js Web 3D 离线回放」** 的 1v1 BWF 单打羽毛球 AI 代码对战平台。纯 Python 3.10+ 标准库驱动（零第三方依赖），前端零构建开箱即用。

核心物理机制：120Hz RK4 气动积分与数值二分打靶求解、连续线段扫掠防穿模、网前禁击带（`|Z| < 0.35 m` 不可击球）与 `0.20 s` 反应窗口、与球拍臂展一致的 `1.05 m` 击球判定半径、命中帧拍头触点对齐，以及可选球拍拍面俯仰角 `face_angle`（`-45° ~ +45°`，开/闭拍面改变弧线、过网余量、球速与飞行时间并放大落点噪声，目标落点保持不变）。

---

## 快速开始（一键启动）

### 1. 启动 Web 3D 回放与在线对战服务

```bash
python -m backend.server --port 8000
```

浏览器打开 **http://127.0.0.1:8000**：
- 自动加载 `replays/` 中最新的实战回放（若目录为空则自动回退加载 `contracts/mock_replay.json`）。
- 支持播放/暂停、0.25x~4x 倍速、事件节点时间轴拖动、4 机位切换（后场转播 / 侧边战术 / 羽球追踪 / 自由视角）。
- 点击右上角 **「对局 / 回放」** 侧边栏，可选择内置 Bot（`bots/sample_bot.py` 基础示例、`bots/adaptive_bot.py` 落点预判与球风学习型）或直接上传两份自定义 `.py` 策略文件，立即运行 21 分制比赛并在 3D 场馆中播放。

### 2. 命令行运行离线对战（CLI）

```bash
python -m backend.runner \
  --p0 bots/sample_bot.py \
  --p1 bots/sample_bot.py \
  --seed 42 \
  --best-of 1 \
  --out replays/match_01.json
```

也可将 `--p0` / `--p1` 换成 `bots/adaptive_bot.py` 体验落点预判、出界不追与在线学习对手球风的战术型选手。单场完整 21 分制比赛计算耗时约 **2 ~ 5 秒**（`AdaptiveBot` 自博弈约 10 ~ 15 秒），生成回放文件约 **1.5 ~ 2.5 MB**。

### 3. 运行自动化测试套件

```bash
python -m pytest tests/ -v
```

全量 72 项测试，包含 `tests/test_net_physics_and_face_angle.py`（覆盖网前禁击带裁剪、真实对局物理不变量、反应窗口、拍面角度物理/噪声/镜像不变性以及 SDK/Schema/引擎透传）与 `tests/test_adaptive_bot.py`（覆盖落点/出界/挂网预测、来球球种识别、按对手站位选球、真实对局确定性与出界不追验证）。

---

## 自定义 Bot 参赛步骤

详细物理常数、球场坐标与 SDK 接口定义请查阅 [PLAYER_GUIDE.md](PLAYER_GUIDE.md) 与 [SPEC.md](SPEC.md)。

1. 在 `bots/` 目录下新建你的策略文件（例如 `bots/my_bot.py`）。
2. 继承 `backend.sdk.BaseBot`，定义 `class Strategy(BaseBot):` 并实现 `act(self, obs: Observation) -> Action`：
   - 引擎自动完成**视角归一化（Side-Agnostic）**：你的视角中己方永远在 `Z > 0`（面向 `-Z`、右侧为 `+X`），对手永远在 `Z < 0`。
   - 高层击球指令 `Action.hit(ShotType.XXX, target_x, target_z, face_angle=0.0)` 由引擎内置的 120Hz RK4 数值二分打靶求解器反解 3D 初速；可选 `face_angle`（`-45° ~ +45°`）控制拍面开合，不传时行为与旧版一致。合法击球点须在己方半场且 `|Z| >= 0.35 m`（网前禁击带），相邻击球间隔至少 `0.20 s`（反应窗口），`obs.can_hit` 已综合门控。
   - 单帧决策限时 `20 ms`，超时或异常由沙箱自动熔断降级，不会导致引擎崩溃。
3. 使用 CLI 或网页端上传你的 `.py` 文件与 `bots/sample_bot.py` 对战评测。

---

## 项目目录结构

```text
badminton Game/
├── SPEC.md                     # 单一事实来源：坐标系、BWF 规则、RK4 物理与契约规范
├── PLAYER_GUIDE.md             # 参赛者指南与 Python SDK 编码规范
├── README.md                   # 项目总览与快速启动说明
├── contracts/
│   ├── replay.schema.json      # 离线回放 JSON Schema (Draft 2020-12)
│   └── mock_replay.json        # 180 帧标准气动多拍回放示例数据
├── backend/
│   ├── sdk.py                  # Bot SDK (BaseBot / Strategy / Observation / Action / ShotType)
│   ├── physics.py              # 120Hz RK4 气动积分、连续扫掠+网前禁击带裁剪、拍面角度打靶求解器
│   ├── rules.py                # BWF 21 分单打状态机（20 平追分、29 平 30 分封顶、对角发球）
│   ├── sandbox.py              # 动态策略加载、20ms 超时熔断、异常隔离与视角归一化
│   ├── engine.py               # 离线比赛主循环与 60Hz 紧凑帧录制
│   ├── runner.py               # CLI 对战入口与赛后统计报表
│   └── server.py               # 纯标准库 HTTP 服务（静态托管 + /api/replays + /api/run-match）
├── frontend/
│   ├── index.html              # 零构建 Three.js ES Modules 入口
│   ├── css/style.css           # 赛事转播风格 HUD 与交互样式
│   └── js/                     # 球场/羽球/多关节球员/回放插值/HUD/主控模块
├── bots/
│   ├── sample_bot.py           # 内置示例 Bot（发短球 + 按来球高度/站位选择球种与落点）
│   └── adaptive_bot.py         # 落点预判 + 出界不追省体力 + 在线学习对手球风的战术 Bot
├── tests/
│   ├── test_physics.py         # RK4 终端速度、8 球种打靶误差、防穿模与抛物线球网测试
│   ├── test_rules.py           # 21 分赛制、追分封顶、对角发球区与压线判罚测试
│   ├── test_schema_and_determinism.py  # Schema 校验与同 seed 字节级确定性测试
│   ├── test_net_physics_and_face_angle.py  # 网前禁击带、0.20s 反应窗口与拍面角度物理/SDK/Schema 透传测试
│   └── test_adaptive_bot.py    # AdaptiveBot 落点预测、球种识别、站位选球、学习与出界不追测试
└── replays/                    # 离线模拟生成的回放 JSON 文件目录
```
