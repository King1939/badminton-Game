from __future__ import annotations

import inspect
import json
import math
import random
from collections import Counter
from statistics import mean, pstdev

import pytest

from backend.engine import run_match
from backend.game import battle
from backend.game.rules import scenario_seed
from backend.physics import (
    NET_CENTER_Y,
    SERVE_HEIGHT_Y,
    check_net_crossing,
    rk4_step_3d,
    solve_shot_velocity,
)
from backend.rules import get_serve_positions, is_legal_serve_landing
from backend.sandbox import denormalize_action
from backend.sdk import ActionType, Observation, PlayerObs, ShotType, ShuttleObs
from bots.adaptive_bot import AdaptiveBot
from bots.apex_bot import ApexBot
from bots.tactician_bot import TacticianBot


BASE_ATTRIBUTES = {
    "power": 60,
    "speed": 55,
    "stamina": 55,
    "technique": 62,
    "anticipation": 50,
    "composure": 58,
}


def make_athlete(
    quality: str = "fine",
    type_key: str = "steady",
    trait: str = "",
    *,
    affix: dict | None = None,
    bot_key: str | None = None,
    **overrides: float,
) -> dict:
    attrs = dict(BASE_ATTRIBUTES)
    for key, value in overrides.items():
        assert key in attrs, f"unknown attribute {key}"
        attrs[key] = value
    athlete: dict = {
        "id": f"athlete_{quality}_{type_key}",
        "name": "测试选手",
        "quality": quality,
        "type": type_key,
        "attributes": attrs,
        "trait": {"key": trait, "name": trait or "无", "description": "测试"},
    }
    # 招募的普通选手不带 bot 字段；仅 legacy 测试显式传入。
    if bot_key is not None:
        athlete["bot"] = bot_key
    if affix is not None:
        athlete["affix"] = affix
    return athlete


def make_obs(
    *,
    shuttle=(0.2, 2.25, 2.8),
    shuttle_velocity=(0.0, -0.8, 1.5),
    me=(0.0, 3.2),
    me_v=(0.0, 0.0),
    opp=(0.0, -3.6),
    stamina=80.0,
    my_score=0,
    opp_score=0,
    can_hit=True,
    rally_shots=2,
    phase="RALLY",
    is_my_serve=False,
    service_court="right",
) -> Observation:
    return Observation(
        time=2.0,
        dt=1.0 / 60.0,
        phase=phase,
        is_my_serve=is_my_serve,
        service_court=service_court,
        my_score=my_score,
        opp_score=opp_score,
        my_games=0,
        opp_games=0,
        rally_shots=rally_shots,
        me=PlayerObs(
            x=me[0], z=me[1], vx=me_v[0], vz=me_v[1], yaw=math.pi, stamina=stamina, state=1, recovery_left=0.0
        ),
        opponent=PlayerObs(
            x=opp[0], z=opp[1], vx=0.0, vz=0.0, yaw=0.0, stamina=80.0, state=1, recovery_left=0.0
        ),
        shuttle=ShuttleObs(
            x=shuttle[0],
            y=shuttle[1],
            z=shuttle[2],
            vx=shuttle_velocity[0],
            vy=shuttle_velocity[1],
            vz=shuttle_velocity[2],
        ),
        can_hit=can_hit,
    )


def spread_seeds(count: int = 40) -> list[int]:
    return [((i * 2654435761 + 0x9E3779B9) & 0xFFFFFFFF) for i in range(1, count + 1)]


def choose_sequence(athlete_dict: dict, tactic: str, obs: Observation, count: int = 40) -> list:
    out = []
    for seed in spread_seeds(count):
        bot = battle.make_athlete_bot(athlete_dict, tactic)
        bot.on_match_start(seed, 1)
        out.append(bot._choose_shot(obs))
    return out


def shot_counter(athlete_dict: dict, tactic: str, obs: Observation, count: int = 40) -> Counter:
    return Counter(action.shot_type for action in choose_sequence(athlete_dict, tactic, obs, count))


# ---------------------------------------------------------------------------
# 控制器选型与学习型研究层数
# ---------------------------------------------------------------------------


def test_legend_and_ordinary_controller_classes():
    legend_bot = battle.make_athlete_bot(make_athlete("legend"), "control", study=2)
    ordinary = make_athlete("fine")
    assert "bot" not in ordinary  # 招募普通选手无 bot 字段
    normal_bot = battle.make_athlete_bot(ordinary, "control", study=2)

    assert isinstance(legend_bot, battle.AdaptiveAthleteBot)
    assert isinstance(legend_bot, battle.AthleteBot)
    assert not isinstance(legend_bot, AdaptiveBot)
    assert type(normal_bot) is battle.AthleteBot
    assert not isinstance(normal_bot, battle.AdaptiveAthleteBot)

    assert legend_bot.profile_learning_rate == pytest.approx(2.0)
    assert normal_bot.profile_learning_rate == pytest.approx(1.0)
    assert legend_bot.profile_window == 12
    assert normal_bot.profile_window == 24
    assert legend_bot.profile_adapt_weight > normal_bot.profile_adapt_weight


def test_explicit_legacy_bot_binding_still_honored():
    apex_bot = battle.make_athlete_bot(make_athlete("fine", bot_key="apex"), "attack")
    tact_bot = battle.make_athlete_bot(make_athlete("fine", bot_key="tactician"), "control")
    assert isinstance(apex_bot, ApexBot) and not isinstance(apex_bot, battle.AthleteBot)
    assert isinstance(tact_bot, TacticianBot) and not isinstance(tact_bot, battle.AthleteBot)


@pytest.mark.parametrize("type_key", ["attack", "steady", "agile"])
def test_study_is_zero_for_non_learning_types(type_key):
    bot = battle.make_athlete_bot(make_athlete(type_key=type_key), "control", study=2)
    assert bot.study == 0
    assert bot.effective_study == 0
    assert bot.study_effect == 0.0
    plain_antic = bot.attrs["anticipation"]
    assert bot.effective_anticipation == plain_antic


def test_learning_study_cap_passive_bonus_and_scholar_multiplier():
    l0 = battle.make_athlete_bot(make_athlete(type_key="learning"), "control", study=0)
    l2 = battle.make_athlete_bot(make_athlete(type_key="learning"), "control", study=2)
    l5 = battle.make_athlete_bot(make_athlete(type_key="learning"), "control", study=5)
    non_learning = battle.make_athlete_bot(make_athlete(type_key="steady"), "control", study=0)

    assert l0.study == 0 and l0.effective_study == 0
    assert l2.study == 2 and l2.effective_study == 2
    assert l5.study == 2 and l5.effective_study == 2
    # study=0 的学习型也有非零被动 reading 加成
    assert l0.effective_anticipation > non_learning.effective_anticipation

    scholar = battle.make_athlete_bot(
        make_athlete(type_key="learning", trait="scholar"), "control", study=2
    )
    scholar_zero = battle.make_athlete_bot(
        make_athlete(type_key="learning", trait="scholar"), "control", study=0
    )
    assert scholar.study == 2 and scholar.effective_study == 2
    assert scholar.study_multiplier == pytest.approx(1.28)
    assert scholar.study_effect == pytest.approx(2 * 1.28)
    assert scholar_zero.study_effect == 0.0
    # study 层数绝不超过 2，即使 scholar 叠加倍率
    scholar_high = battle.make_athlete_bot(
        make_athlete(type_key="learning", trait="scholar"), "control", study=9
    )
    assert scholar_high.study == 2 and scholar_high.effective_study == 2


def test_tactic_center_z_ranges():
    attack = battle.make_athlete_bot(make_athlete(), "attack")
    control = battle.make_athlete_bot(make_athlete(), "control")
    counter = battle.make_athlete_bot(make_athlete(), "counter")
    assert 3.15 <= attack.CENTER_Z <= 3.30
    assert 3.40 <= control.CENTER_Z <= 3.50
    assert 3.85 <= counter.CENTER_Z <= 4.10
    assert counter.CENTER_Z > attack.CENTER_Z + 0.5


# ---------------------------------------------------------------------------
# 甜区击球时机门控与 act
# ---------------------------------------------------------------------------


def test_should_swing_now_sweet_zone_and_can_hit_gate():
    bot = battle.make_athlete_bot(make_athlete(), "control")
    bot.on_match_start(7, 1)
    sweet = make_obs(shuttle=(0.2, 1.8, 3.0), shuttle_velocity=(0.0, -0.5, 1.0), me=(0.0, 3.2))
    assert bot.should_swing_now(sweet) is True

    bot._swing_wait_frames = 0
    not_hittable = make_obs(shuttle=(0.2, 1.8, 3.0), me=(0.0, 3.2), can_hit=False)
    assert bot.should_swing_now(not_hittable) is False

    act_obs = make_obs(shuttle=(0.2, 1.8, 3.0), shuttle_velocity=(0.0, -0.5, 0.8), me=(0.0, 3.2))
    assert bot.should_swing_now(act_obs) is True
    action = bot.act(act_obs)
    assert action.kind == ActionType.HIT
    assert action.shot_type is not None


def test_should_swing_now_waits_one_or_two_frames_for_better_contact():
    # 高于甜区但正在快速下落，1~2 帧后进入甜区
    high_falling = make_obs(
        shuttle=(0.2, 2.55, 3.0), shuttle_velocity=(0.0, -10.0, 1.0), me=(0.0, 3.2)
    )
    bot = battle.make_athlete_bot(make_athlete(), "control")
    bot.on_match_start(7, 1)
    bot._swing_wait_frames = 0
    assert bot.should_swing_now(high_falling) is False
    assert bot._swing_wait_frames == 0  # 仅查询不应自行累加

    # 水平距离边缘 d≈0.85 且正在靠近球员
    far_close = make_obs(
        shuttle=(0.85, 1.6, 3.2), shuttle_velocity=(-8.0, 0.0, 0.5), me=(0.0, 3.2)
    )
    bot2 = battle.make_athlete_bot(make_athlete(), "control")
    bot2.on_match_start(7, 1)
    bot2._swing_wait_frames = 0
    assert bot2.should_swing_now(far_close) is False


def test_should_swing_now_emergency_when_leaving_reach_or_near_floor():
    bot = battle.make_athlete_bot(make_athlete(), "control")
    bot.on_match_start(7, 1)
    # 下一帧 y < 0.42，即使不在甜区也必须出手
    dropping = make_obs(shuttle=(0.2, 0.45, 3.0), shuttle_velocity=(0.0, -5.0, 0.8), me=(0.0, 3.2))
    pts = bot._short_points(dropping, frames=1)
    assert pts[1][2] < 0.42
    assert bot.should_swing_now(dropping) is True

    # 下一帧水平距离 > 1.03（即将飞出可达包络）
    escaping = make_obs(shuttle=(0.95, 1.6, 3.2), shuttle_velocity=(8.0, 0.0, 0.5), me=(0.0, 3.2))
    pts2 = bot._short_points(escaping, frames=1)
    assert pts2[1][4] > 1.03
    assert bot.should_swing_now(escaping) is True


# ---------------------------------------------------------------------------
# 战术球种分布与属性影响
# ---------------------------------------------------------------------------


def test_high_sweet_spot_tactic_distributions():
    obs = make_obs(shuttle=(0.2, 2.25, 2.8), shuttle_velocity=(0.0, -0.8, 1.5), me=(0.0, 3.2))
    counts = {t: shot_counter(make_athlete(), t, obs, count=40) for t in ("attack", "control", "counter")}

    assert counts["attack"][ShotType.SMASH] > counts["control"][ShotType.SMASH] + 10
    assert counts["attack"][ShotType.SMASH] > counts["counter"][ShotType.SMASH] + 10
    assert counts["attack"][ShotType.SMASH] >= 20

    # control 在高点以 CLEAR/DROP 控制为主，且非杀球出球不带 apex（CLEAR 允许带 apex）
    c_clear_drop = counts["control"][ShotType.CLEAR] + counts["control"][ShotType.DROP]
    assert c_clear_drop >= counts["control"][ShotType.SMASH] * 2

    all_actions = [
        a
        for t in ("attack", "control", "counter")
        for a in choose_sequence(make_athlete(), t, obs, 20)
    ]
    for a in all_actions:
        assert a.kind == ActionType.HIT
        assert a.shot_type is not None
        assert isinstance(a.face_angle, (int, float))
        assert isinstance(a.target_x, float) and isinstance(a.target_z, float)
        if a.shot_type not in (ShotType.CLEAR, ShotType.LOB):
            assert a.target_apex_m is None
    assert any(a.target_apex_m is not None for a in all_actions if a.shot_type in (ShotType.CLEAR, ShotType.LOB))


def test_control_reacts_to_opponent_depth_at_mid_height():
    deep_opp = make_obs(
        shuttle=(0.3, 1.3, 2.6), shuttle_velocity=(0.0, -1.2, 1.5), me=(0.3, 3.0), opp=(0.0, -4.5)
    )
    front_opp = make_obs(
        shuttle=(0.3, 1.3, 2.6), shuttle_velocity=(0.0, -1.2, 1.5), me=(0.3, 3.0), opp=(0.0, -1.8)
    )
    c_deep = shot_counter(make_athlete(), "control", deep_opp, count=40)
    c_front = shot_counter(make_athlete(), "control", front_opp, count=40)

    deep_drop_net = c_deep[ShotType.DROP] + c_deep[ShotType.NET]
    front_drop_net = c_front[ShotType.DROP] + c_front[ShotType.NET]
    assert deep_drop_net > front_drop_net + 5
    assert c_front[ShotType.CLEAR] > c_deep[ShotType.CLEAR]


def test_counter_low_passive_shots_are_safe_and_center_deepest():
    obs = make_obs(
        shuttle=(0.5, 0.8, 3.0), shuttle_velocity=(0.0, -1.5, 1.0), me=(0.0, 3.4), stamina=25.0
    )
    counts = shot_counter(make_athlete(), "counter", obs, count=40)
    safe = counts[ShotType.CLEAR] + counts[ShotType.DRIVE] + counts[ShotType.LOB]
    assert safe >= 34
    assert counts[ShotType.SMASH] <= 1

    cz = {t: battle.make_athlete_bot(make_athlete(), t).CENTER_Z for t in ("attack", "control", "counter")}
    assert cz["counter"] > cz["control"] > cz["attack"]


def test_power_changes_face_angle_and_depth_for_smash_and_drive():
    obs = make_obs(shuttle=(0.2, 2.1, 2.8), shuttle_velocity=(0.0, -0.8, 1.5), me=(0.0, 3.2))
    pairs = []
    for seed in spread_seeds(40):
        low_bot = battle.make_athlete_bot(make_athlete(power=35), "attack")
        high_bot = battle.make_athlete_bot(make_athlete(power=95), "attack")
        low_bot.on_match_start(seed, 1)
        high_bot.on_match_start(seed, 1)
        lo = low_bot._choose_shot(obs)
        hi = high_bot._choose_shot(obs)
        if lo.shot_type == hi.shot_type and lo.shot_type in (ShotType.SMASH, ShotType.DRIVE):
            pairs.append((lo, hi))
    assert len(pairs) >= 10
    assert mean(hi.face_angle for _, hi in pairs) < mean(lo.face_angle for lo, _ in pairs)
    assert mean(hi.target_z for _, hi in pairs) < mean(lo.target_z for lo, _ in pairs)


def test_technique_and_composure_and_stamina_attribute_effects():
    # 技术在甜区非杀球上拓宽可控落点宽度
    sweet_obs = make_obs(shuttle=(0.2, 1.7, 3.0), shuttle_velocity=(0.0, -0.6, 1.0), me=(0.0, 3.2))
    widths = {}
    for tech in (25, 85):
        seq = choose_sequence(make_athlete(technique=tech), "control", sweet_obs, count=60)
        widths[tech] = mean(abs(a.target_x) for a in seq if a.shot_type != ShotType.SMASH)
    assert widths[85] > widths[25] + 0.05

    # 心态在连续丢分受压时降低横向落点波动
    def pressured_spread(comp: int) -> float:
        xs = []
        pressured = make_obs(my_score=0, opp_score=3)
        for seed in spread_seeds(40):
            bot = battle.make_athlete_bot(make_athlete(composure=comp), "control")
            bot.on_match_start(seed, 1)
            for conceded in (1, 2, 3):
                bot._observe_score(make_obs(my_score=0, opp_score=conceded))
            xs.append(bot._choose_shot(pressured).target_x)
        return pstdev(xs)

    assert pressured_spread(90) < pressured_spread(25) * 0.5

    # 体能属性减缓低体力疲劳
    low_stam = battle.make_athlete_bot(make_athlete(stamina=25), "control")
    high_stam = battle.make_athlete_bot(make_athlete(stamina=95), "control")
    assert high_stam._fatigue(15.0) < low_stam._fatigue(15.0)


# ---------------------------------------------------------------------------
# 接发策略只在 _awaiting_receive 生效
# ---------------------------------------------------------------------------


def test_receive_plan_only_applies_while_awaiting_receive():
    mid = make_obs(shuttle=(0.3, 1.35, 2.5), shuttle_velocity=(0.0, -1.0, 1.2), me=(0.3, 2.9))

    def counts_for(plan: str, awaiting: bool, obs: Observation) -> Counter:
        c = Counter()
        for seed in spread_seeds(40):
            bot = battle.make_athlete_bot(make_athlete(), "control", receive_plan=plan)
            bot.on_match_start(seed, 1)
            bot._awaiting_receive = awaiting
            c[bot._choose_shot(obs).shot_type] += 1
        return c

    auto = counts_for("auto", True, mid)
    net = counts_for("net", True, mid)
    push = counts_for("push", True, mid)
    assert net[ShotType.NET] + net[ShotType.DROP] > auto[ShotType.NET] + auto[ShotType.DROP] + 10
    assert push[ShotType.CLEAR] + push[ShotType.DRIVE] > push[ShotType.NET] + push[ShotType.DROP] + 20
    assert push[ShotType.CLEAR] + push[ShotType.DRIVE] > auto[ShotType.CLEAR] + auto[ShotType.DRIVE]

    # 低点 attack 接发不强杀，主要退化为平抽 DRIVE
    low = make_obs(shuttle=(0.3, 1.1, 2.5), shuttle_velocity=(0.0, -1.0, 1.2), me=(0.3, 2.9))
    atk_low = counts_for("attack", True, low)
    assert atk_low[ShotType.SMASH] <= 1
    assert atk_low[ShotType.DRIVE] >= 25

    # 非接发状态下 net 与 auto 序列完全一致
    seq_net = []
    seq_auto = []
    for seed in spread_seeds(40):
        for plan, sink in (("net", seq_net), ("auto", seq_auto)):
            bot = battle.make_athlete_bot(make_athlete(), "control", receive_plan=plan)
            bot.on_match_start(seed, 1)
            bot._awaiting_receive = False
            sink.append(bot._choose_shot(mid))
    assert seq_net == seq_auto


# ---------------------------------------------------------------------------
# 发球方案与落点合法性
# ---------------------------------------------------------------------------


def _serve_obs(service_court: str) -> Observation:
    return make_obs(
        phase="SERVE",
        is_my_serve=True,
        service_court=service_court,
        shuttle=(0.0, SERVE_HEIGHT_Y, 2.35),
        shuttle_velocity=(0.0, 0.0, 0.0),
        can_hit=True,
    )


def _simulate_serve_landing(action, service_court: str, rng_seed: int):
    server_side = 1
    (sx, sz), _ = get_serve_positions(server_side, service_court)
    wa = denormalize_action(action, server_side)
    sol = solve_shot_velocity(
        start_pos=(sx, SERVE_HEIGHT_Y, sz),
        target_x=wa.target_x,
        target_z=wa.target_z,
        shot_type=wa.shot_type,
        stamina=100.0,
        reach_dist=0.0,
        player_speed=0.0,
        rng=random.Random(rng_seed),
        noise_enabled=True,
        face_angle=wa.face_angle,
        target_apex_m=wa.target_apex_m,
    )
    x, y, z = sx, SERVE_HEIGHT_Y, sz
    vx, vy, vz = sol.vx, sol.vy, sol.vz
    dt = 1.0 / 240.0
    for _ in range(2400):
        nx, ny, nz, nvx, nvy, nvz = rk4_step_3d(x, y, z, vx, vy, vz, dt)
        crossed, _tau, _xn, yn, hit_net = check_net_crossing((x, y, z), (nx, ny, nz))
        if hit_net or (crossed and yn < NET_CENTER_Y):
            return (0.0, 0.0), False  # 下网即发球失误
        if ny <= 0.0:
            frac = y / max(1e-9, y - ny)
            lx = x + (nx - x) * frac
            lz = z + (nz - z) * frac
            legal = is_legal_serve_landing(lx, lz, server_side, service_court)
            return (lx, lz), legal
        x, y, z, vx, vy, vz = nx, ny, nz, nvx, nvy, nvz
    return (x, z), False


def test_serve_plan_action_shapes():
    sig = inspect.signature(is_legal_serve_landing)
    assert list(sig.parameters)[:4] == ["x", "z", "server_side", "service_court"]

    for court in ("right", "left"):
        obs = _serve_obs(court)
        short = battle.make_athlete_bot(make_athlete(), "control", serve_plan="short")._act_serve(obs)
        long_a = battle.make_athlete_bot(make_athlete(), "control", serve_plan="long")._act_serve(obs)
        body = battle.make_athlete_bot(make_athlete(), "control", serve_plan="body")._act_serve(obs)

        for act in (short, long_a, body):
            assert act.kind == ActionType.HIT
            assert act.shot_type in (ShotType.SERVE_SHORT, ShotType.SERVE_LONG)
        assert long_a.shot_type == ShotType.SERVE_LONG
        assert short.shot_type == ShotType.SERVE_SHORT and body.shot_type == ShotType.SERVE_SHORT
        assert 0.6 <= abs(body.target_x) <= 0.95
        assert abs(body.target_x) < abs(short.target_x)


def test_serve_landing_legal_rate_over_50_random_seeds():
    params = list(inspect.signature(is_legal_serve_landing).parameters)
    assert params[:2] == ["x", "z"]
    for plan in ("auto", "short", "long", "body"):
        for court in ("right", "left"):
            legal_count = 0
            for s in range(50):
                # auto 也固定起始种子，单球内部随机性由 solve_shot_velocity 的 rng 提供
                bot = battle.make_athlete_bot(make_athlete(), "control", serve_plan=plan)
                bot.on_match_start(2026, 1)
                action = bot._act_serve(_serve_obs(court))
                _, ok = _simulate_serve_landing(action, court, rng_seed=s)
                legal_count += int(ok)
            assert legal_count / 50.0 >= 0.98, f"{plan}/{court} legal={legal_count}/50"


def test_run_match_smoke_serve_fault_ratio_low():
    b0 = battle.make_athlete_bot(make_athlete(), "control", serve_plan="auto")
    b1 = battle.make_athlete_bot(make_athlete("fine", "attack"), "counter", serve_plan="auto")
    replay, _stats = run_match(
        b0,
        b1,
        bot0_class="coach.athlete",
        bot1_class="coach.opponent",
        seed=12345,
        best_of=1,
        strict_mode=False,
        timeout_sec=1.0,
        use_thread_timeout=False,
        match_id="pytest_battle_smoke",
        created_at="2026-01-01T00:00:00Z",
    )
    points = [e for e in replay["events"] if e.get("type") == "point"]
    serves = [e for e in replay["events"] if e.get("type") == "serve"]
    faults = [e for e in points if e.get("reason") == "fault"]
    assert len(points) >= 21
    assert len(serves) >= 10
    # 允许极少量意外挂网/出界，但整体发球 fault 率必须很低
    assert len(faults) / max(1, len(serves)) < 0.10


# ---------------------------------------------------------------------------
# 行为词条与旧数值词条、特长条件触发、教练指令
# ---------------------------------------------------------------------------


def _behavior_affix(key: str) -> dict:
    return {"key": key, "category": "behavior", "name": key, "description": "测试行为词条"}


def test_behavior_affixes_have_observable_effects():
    # net_hunter：前场可控球更偏 NET/DROP
    net_obs = make_obs(shuttle=(0.2, 1.5, 1.5), shuttle_velocity=(0.0, -0.5, 1.0), me=(0.2, 2.0))
    base_net = shot_counter(make_athlete(), "control", net_obs, count=40)
    hunter_net = shot_counter(
        make_athlete(affix=_behavior_affix("net_hunter")), "control", net_obs, count=40
    )
    base_front = base_net[ShotType.NET] + base_net[ShotType.DROP]
    hunter_front = hunter_net[ShotType.NET] + hunter_net[ShotType.DROP]
    assert hunter_front > base_front

    # wide_move：对手居中偏左时，非杀球横向落点更偏向远离对手的右侧
    wide_obs = make_obs(shuttle=(0.2, 1.6, 2.8), shuttle_velocity=(0.0, -0.8, 1.5), me=(0.0, 3.2), opp=(-0.25, -3.6))
    base_seq = [a for a in choose_sequence(make_athlete(), "control", wide_obs, 40) if a.shot_type != ShotType.SMASH]
    wide_seq = [
        a
        for a in choose_sequence(make_athlete(affix=_behavior_affix("wide_move")), "control", wide_obs, 40)
        if a.shot_type != ShotType.SMASH
    ]
    assert mean(a.target_x for a in wide_seq) > mean(a.target_x for a in base_seq) + 0.1
    assert mean(abs(a.target_x) for a in wide_seq) > mean(abs(a.target_x) for a in base_seq)

    # serve_variation：short 发球连续两次交替内外角
    sv_bot = battle.make_athlete_bot(
        make_athlete(affix=_behavior_affix("serve_variation")), "control", serve_plan="short"
    )
    plain_short = battle.make_athlete_bot(make_athlete(), "control", serve_plan="short")
    sv_bot.on_match_start(7, 1)
    plain_short.on_match_start(7, 1)
    sv_abs = [abs(sv_bot._act_serve(_serve_obs("right")).target_x) for _ in range(4)]
    plain_abs = [abs(plain_short._act_serve(_serve_obs("right")).target_x) for _ in range(4)]
    assert len(set(plain_abs)) == 1
    assert sv_abs[0] != sv_abs[1]
    assert sv_abs[0] == sv_abs[2] and sv_abs[1] == sv_abs[3]
    assert max(sv_abs) - min(sv_abs) > 0.5


def test_legacy_numeric_affix_is_pure_label():
    legacy_affix = {
        "key": "power",
        "attribute": "power",
        "value": 5,
        "name": "力量+5",
        "description": "旧数值词条",
    }
    obs = make_obs(shuttle=(0.2, 2.25, 2.8), shuttle_velocity=(0.0, -0.8, 1.5), me=(0.0, 3.2))
    base = make_athlete()
    tagged = make_athlete(affix=legacy_affix)
    # 属性本身已在构造时一致，词条不应二次加属性也不触发行为
    assert tagged["attributes"] == base["attributes"]
    bot = battle.make_athlete_bot(tagged, "control")
    assert bot.behavior_affix == ""
    assert choose_sequence(tagged, "control", obs, 40) == choose_sequence(base, "control", obs, 40)


def test_trait_clutch_triggers_only_on_key_points():
    bot = battle.make_athlete_bot(make_athlete(trait="clutch"), "control")
    base = battle.make_athlete_bot(make_athlete(trait=""), "control")
    early = make_obs(my_score=10, opp_score=10)
    late = make_obs(my_score=19, opp_score=18)

    assert bot._effective_composure(early) == base._effective_composure(early)
    assert choose_sequence(make_athlete(trait="clutch"), "control", early, 40) == choose_sequence(
        make_athlete(trait=""), "control", early, 40
    )
    assert bot._effective_composure(late) > base._effective_composure(late)


def test_trait_cannon_only_boosts_high_balanced_smash():
    high_bal = make_obs(shuttle=(0.2, 2.2, 2.9), shuttle_velocity=(0.0, -0.5, 1.0), me=(0.0, 3.2))
    low_ball = make_obs(shuttle=(0.2, 1.6, 2.9), shuttle_velocity=(0.0, -0.5, 1.0), me=(0.0, 3.2))
    unbalanced = make_obs(
        shuttle=(0.2, 2.2, 2.9), shuttle_velocity=(0.0, -0.5, 1.0), me=(0.0, 3.2), me_v=(4.0, 0.0)
    )
    plain = make_athlete(trait="")
    cannon = make_athlete(trait="cannon")

    def smash_weight(ath: dict, obs: Observation) -> float:
        b = battle.make_athlete_bot(ath, "attack")
        b.on_match_start(7, 1)
        return b._apply_weight_modifiers(b._base_weights(obs), obs)[ShotType.SMASH]

    assert smash_weight(cannon, high_bal) > smash_weight(plain, high_bal) * 1.15
    assert smash_weight(cannon, low_ball) == pytest.approx(smash_weight(plain, low_ball))
    assert smash_weight(cannon, unbalanced) == pytest.approx(smash_weight(plain, unbalanced))


def test_coach_instructions_shift_positioning_and_shot_weights():
    obs = make_obs(shuttle=(0.2, 2.25, 2.8), shuttle_velocity=(0.0, -0.8, 1.5), me=(0.0, 3.2))

    bal_bot = battle.make_athlete_bot(make_athlete(), "control", instruction="balanced")
    front_bot = battle.make_athlete_bot(make_athlete(), "control", instruction="front_control")
    assert front_bot._home_target(obs)[1] < bal_bot._home_target(obs)[1] - 0.1

    # deep_stamina 在拉吊型相持高点提升 CLEAR、压低 SMASH
    deep_c = shot_counter(make_athlete(), "control", obs, count=80)
    for_ins = {}
    for ins in ("balanced", "deep_stamina"):
        c = Counter()
        for seed in spread_seeds(80):
            b = battle.make_athlete_bot(make_athlete(), "control", instruction=ins)
            b.on_match_start(seed, 1)
            c[b._choose_shot(obs).shot_type] += 1
        for_ins[ins] = c
    assert deep_c is not None
    assert for_ins["deep_stamina"][ShotType.CLEAR] > for_ins["balanced"][ShotType.CLEAR]
    assert for_ins["deep_stamina"][ShotType.SMASH] < for_ins["balanced"][ShotType.SMASH]

    # wide_move 指令使非杀球横向落点更靠外
    non_smash_abs = {}
    for ins in ("balanced", "wide_move"):
        vals = []
        for seed in spread_seeds(60):
            b = battle.make_athlete_bot(make_athlete(), "attack", instruction=ins)
            b.on_match_start(seed, 1)
            a = b._choose_shot(obs)
            if a.shot_type != ShotType.SMASH:
                vals.append(abs(a.target_x))
        non_smash_abs[ins] = mean(vals)
    assert non_smash_abs["wide_move"] > non_smash_abs["balanced"]


# ---------------------------------------------------------------------------
# 种子 1A 与 BattleAdapter
# ---------------------------------------------------------------------------


def test_scenario_seed_depends_only_on_four_inputs():
    s0 = scenario_seed(1001, "stage_1", 0, repeat_seq=0)
    assert s0 == scenario_seed(1001, "stage_1", 0, repeat_seq=0)
    assert s0 == scenario_seed(1001, "stage_1", 0)  # 默认 repeat_seq=0
    assert isinstance(s0, int)
    assert scenario_seed(1001, "stage_1", 1, repeat_seq=0) != s0  # game_index 改变
    assert scenario_seed(1001, "stage_1", 0, repeat_seq=1) != s0  # repeat_seq 改变
    assert scenario_seed(1002, "stage_1", 0, repeat_seq=0) != s0
    assert scenario_seed(1001, "stage_2", 0, repeat_seq=0) != s0


def _minimal_replay(kwargs: dict) -> dict:
    return {
        "meta": {
            "match_id": kwargs.get("match_id", ""),
            "seed": kwargs.get("seed", 0),
            "winner": 0,
            "final_score": {"games": [1, 0], "points_per_game": [[21, 15]]},
            "frame_layout": ["t", "sx", "sy", "sz"],
            "physics": {"replay_fps": 60.0},
        },
        "events": [
            {"type": "serve", "player": 0, "frame": 0, "shot_type": "SERVE_SHORT", "is_mishit": False},
            {"type": "point", "scorer": 0, "reason": "in_bounds", "score": [21, 15], "frame": 10, "rally_shots": 1},
        ],
        "frames": [[0.0, 0.0, 1.0, 2.0]],
    }


class _MemoryStore:
    def __init__(self) -> None:
        self.writes: list[tuple[str, dict]] = []

    def write_replay(self, replay_id: str, replay: dict) -> None:
        self.writes.append((replay_id, replay))


def test_battle_adapter_seed_and_replay_determinism(monkeypatch, tmp_path):
    captured: list[tuple] = []

    def fake_run_match(bot0, bot1, **kwargs):
        captured.append((bot0, bot1, kwargs))
        return _minimal_replay(kwargs), None

    monkeypatch.setattr(battle, "run_match", fake_run_match)
    store = _MemoryStore()
    adapter = battle.BattleAdapter(store)
    stage = {"id": "stage_test"}
    p_normal = {**make_athlete("fine", "steady"), "tactic": "control"}
    p_legend = {**make_athlete("legend", "steady"), "tactic": "attack"}
    opponent = {**make_athlete("fine", "attack"), "id": "opp_1", "tactic": "counter"}

    seed_a = scenario_seed(777, stage["id"], 0)
    seed_b = scenario_seed(777, stage["id"], 1)

    # 1) 相同 scenario_seed 不同战术/属性/study -> run_match seed 相等、replay_id 不同
    p_variant = {**make_athlete("fine", "steady", power=90), "tactic": "attack"}
    r1 = adapter.simulate_rubber(stage, 0, p_normal, opponent, study=2, scenario_seed=seed_a)
    r2 = adapter.simulate_rubber(stage, 0, p_variant, opponent, study=0, scenario_seed=seed_a)
    assert captured[-2][2]["seed"] == captured[-1][2]["seed"] == seed_a
    assert r1["game"]["seed"] == seed_a
    assert r1["game"]["replay_id"] != r2["game"]["replay_id"]
    assert store.writes == []  # simulate_rubber 不写盘

    # 2) 相同参数两次 -> seed、replay_id、序列化 replay 字节完全一致
    r1_again = adapter.simulate_rubber(stage, 0, p_normal, opponent, study=2, scenario_seed=seed_a)
    assert r1["game"]["seed"] == r1_again["game"]["seed"]
    assert r1["game"]["replay_id"] == r1_again["game"]["replay_id"]
    b1_bytes = json.dumps(r1["replay"], sort_keys=True, ensure_ascii=False).encode("utf-8")
    b2_bytes = json.dumps(r1_again["replay"], sort_keys=True, ensure_ascii=False).encode("utf-8")
    assert b1_bytes == b2_bytes

    # 3) 不同 scenario_seed -> replay_id 不同
    r_seed_b = adapter.simulate_rubber(stage, 0, p_normal, opponent, study=2, scenario_seed=seed_b)
    assert r_seed_b["game"]["replay_id"] != r1["game"]["replay_id"]

    # 4) 普通 vs 传奇 bot0_class 与实例
    adapter.simulate_rubber(stage, 0, p_normal, opponent, study=2, scenario_seed=seed_a)
    ordinary_call = captured[-1]
    assert ordinary_call[2]["bot0_class"] == "coach.athlete"
    assert type(ordinary_call[0]) is battle.AthleteBot

    adapter.simulate_rubber(stage, 0, p_legend, opponent, study=2, scenario_seed=seed_a)
    legend_call = captured[-1]
    assert legend_call[2]["bot0_class"] == "coach.legend.adaptive"
    assert isinstance(legend_call[0], battle.AdaptiveAthleteBot)

    # 5) 非 learning 选手即使传入 study=2，bot0.study == 0
    assert p_normal["type"] == "steady"
    assert ordinary_call[0].study == 0 and ordinary_call[0].effective_study == 0

    # 真实 replay 中 analytics 已由 simulate_rubber 实际计算跑通
    assert isinstance(r1["game"]["analytics"], dict) and r1["game"]["analytics"]
    assert isinstance(r1["game"]["diagnoses"], list) and r1["game"]["diagnoses"]


def test_tmp_path_fixture_isolated(tmp_path):
    # 仅用于确认测试环境临时目录可用；不访问真实 data/save.json 或 replays。
    assert tmp_path.exists()
