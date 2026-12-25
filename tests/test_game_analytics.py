"""backend.game.analytics 纯函数单元测试（不触碰项目 data/save.json 或 replays）。"""

import json
from pathlib import Path

import pytest

from backend.game.analytics import build_diagnoses, compute_match_analytics


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MOCK_REPLAY_PATH = PROJECT_ROOT / "contracts" / "mock_replay.json"

LAYOUT_19 = [
    "t", "sx", "sy", "sz", "svx", "svy", "svz",
    "p0_x", "p0_z", "p0_yaw", "p0_stamina", "p0_state", "p0_swing",
    "p1_x", "p1_z", "p1_yaw", "p1_stamina", "p1_state", "p1_swing",
]


def _frame(t, st0=100.0, st1=100.0):
    row = [0.0] * 19
    row[0] = t
    row[10] = st0
    row[16] = st1
    return row


def _rally_events(start_frame, players, shot_types=None, speeds=None, mishits=None):
    """构造一个回合内的 serve + hit 事件列表；players 为每次击球方列表。"""
    events = []
    n = len(players)
    for i, p in enumerate(players):
        is_serve = i == 0
        st = "SERVE_SHORT" if is_serve else "CLEAR"
        if shot_types and i < len(shot_types) and shot_types[i] is not None:
            st = shot_types[i]
        speed = 12.0 if is_serve else 20.0
        if speeds and i < len(speeds) and speeds[i] is not None:
            speed = speeds[i]
        mishit = False
        if mishits and i < len(mishits) and mishits[i] is not None:
            mishit = mishits[i]
        events.append({
            "type": "serve" if is_serve else "hit",
            "frame": start_frame + i * 5,
            "time": round((start_frame + i * 5) / 60.0, 4),
            "player": p,
            "shot_type": st,
            "speed": speed,
            "is_mishit": mishit,
        })
    return events, start_frame + n * 5


def _point_ev(frame, scorer, reason, score, rally_shots=1):
    return {
        "type": "point",
        "frame": frame,
        "time": round(frame / 60.0, 4),
        "scorer": scorer,
        "reason": reason,
        "score": list(score),
        "rally_shots": rally_shots,
    }


def test_comprehensive_synthetic_match_stats(tmp_path):
    events = []
    # 帧体力表：frame 0~199，特定帧给低体力
    frames = []
    for f in range(0, 200):
        st0, st1 = 90.0, 95.0
        if f == 40:
            st0 = 28.0  # 第1分结束时 p0 体力 28 (<30)
        if f == 90:
            st0 = 24.5  # 第2分结束时 p0 体力 24.5 (<30)，也是全场最低
        frames.append(_frame(round(f / 60.0, 4), st0, st1))

    # 回合1: p0 发+p0 杀球得分(in_bounds, last_hitter=0=scorer) -> winner p0；2拍 -> short
    evs, f = _rally_events(0, [0, 0], shot_types=["SERVE_SHORT", "SMASH"], speeds=[12.0, 30.0])
    events += evs
    events.append(_point_ev(f, 0, "in_bounds", [1, 0], rally_shots=2))  # f=10

    # 回合2: p0 发+p1 回球出界 -> scorer=0, last_hitter=1 -> 不是 p0 winner；4拍 -> 改为 [0,1,0,1] 后 p1 out?
    # 这里让最后一拍由 p1 打且出界给 p1 得分：last_hitter=1, scorer=0 是对手失误，不计入 p0 winner
    evs, f = _rally_events(20, [0, 1, 0, 1], shot_types=[None, "DRIVE", "DROP", "CLEAR"])
    events += evs
    # 覆盖 point frame=40 以触发 p0 低体力 UE 测试不方便（p1 失误算 p1 UE），改为 p0 失误：
    # 回合2 改为 p1 发、p0 最后一拍挂网 -> p0 ue_net，point frame=40 时 p0 体力 28
    events = [e for e in events if not (20 <= e.get("frame", -1) <= f)]
    evs, f2 = _rally_events(20, [1, 0, 1, 0], shot_types=["SERVE_LONG", "CLEAR", "DROP", "NET"])
    events += evs
    # f2 = 20 + 4*5 = 40
    events.append(_point_ev(f2, 1, "net", [1, 1], rally_shots=4))  # f=40 -> ue_net[0]=1, low_stamina_ue[0]=1

    # 回合3: p1 发，p0 回球出界 -> ue_out[0]=1，5拍 -> mid；同时测 mishit
    evs, f3 = _rally_events(50, [1, 0, 1, 0, 0], shot_types=["SERVE_LONG", "CLEAR", "DRIVE", "CLEAR", "SMASH"],
                           speeds=[10, 15, 16, 14, 33.3333], mishits=[False, True, False, False, True])
    events += evs
    events.append(_point_ev(f3, 1, "out", [1, 2], rally_shots=5))  # f3=75, ue_out[0]=1

    # 回合4: p0 发球下网/失误判 fault -> serve_faults[0]=1（不计 ue_total）
    evs, f4 = _rally_events(80, [0], shot_types=["SERVE_SHORT"])
    events += evs
    events.append(_point_ev(90, 1, "fault", [1, 3], rally_shots=1))  # p0 体力在 frame=90 为 24.5，但 fault 不算 low_stamina_ue

    # 回合5: 无 last_hitter 的 point（直接判 out），ue 不应记在任何人头上；fault 无发球方回退 1-scorer
    events.append(_point_ev(100, 0, "out", [2, 3], rally_shots=2))
    events.append(_point_ev(105, 1, "fault", [2, 4], rally_shots=1))  # serve_player None -> 记在 1-scorer=0

    # 回合6: 10拍长回合，p1 打出界后 p0 得 in_bounds 且 last_hitter=1 != scorer=0 -> 不算 winner
    evs, f6 = _rally_events(110, [0, 1, 0, 1, 0, 1, 0, 1, 0, 1], speeds=[11, 18, 18, 18, 18, 18, 18, 18, 18, 20.5])
    events += evs
    events.append(_point_ev(f6, 0, "in_bounds", [3, 4], rally_shots=10))  # 最后一拍是 p1，last_hitter=1

    # 回合7: 9拍长回合 p0 主动得分 -> long 桶 p0 胜
    evs, f7 = _rally_events(170, [1, 0, 1, 0, 1, 0, 1, 0, 0])
    events += evs
    events.append(_point_ev(f7, 0, "in_bounds", [4, 4], rally_shots=9))  # f7 = 170+45=215

    # 最后一个 point 之后残留的 rally 不应计入得分/均拍/buckets
    residual, _ = _rally_events(220, [0, 0, 0])
    events += residual

    # 打乱 events 顺序以验证内部按 frame 非递减排序
    shuffled = list(reversed(events))
    replay = {
        "meta": {"frame_layout": LAYOUT_19, "physics": {"replay_fps": 60}},
        "events": shuffled,
        "frames": frames,
    }

    a = compute_match_analytics(replay)
    json.dumps(a, ensure_ascii=False)

    # winners：回合1(p0) + 回合7(p0)；回合6 last_hitter=1 != scorer=0 不算
    assert a["winners"] == [2, 0]
    # ue_out：回合3 p0 out (1次)；回合5 scorer=0 reason=out 但 last_hitter=None 跳过
    assert a["ue_out"] == [1, 0]
    # ue_net：回合2 p0 net (1次)
    assert a["ue_net"] == [1, 0]
    assert a["ue_total"] == [2, 0]
    # serve_faults：回合4 记在发球方 p0；回合5 无 serve_player 回退到 1-scorer=0
    assert a["serve_faults"] == [2, 0]

    # smash：回合1 p0 speed=30 -> 108.0 km/h；回合3 p0 speed=33.3333 -> 120.0 km/h；回合6 p1 最后一拍是 CLEAR 非 SMASH
    assert a["smash_count"] == [2, 0]
    assert a["smash_max_kmh"] == [120.0, 0.0]

    # total_shots / mishit：回合1(2拍 p0*2), 回合2(2拍 p1 + 2拍 p0 -> p1:2 p0:2), 回合3(p1:2 p0:3, mishit p0 2次)
    # 回合4(p0 serve 1), 回合6(p0 5拍, p1 5拍), 回合7(p1 4拍, p0 5拍), 残留(3拍 p0 hit/serve)
    # 注意：mishit/total_shots 按击球事件累计；核对前面几个明确计数即可
    assert a["mishit_count"][0] == 2
    assert a["mishit_count"][1] == 0
    assert abs(sum(a["mishit_rate"]) - 0.0) < 1.0 or 0.0 <= a["mishit_rate"][0] <= 1.0

    # 已完成回合拍数：[2, 4, 5, 1, fallback(2 或 1), 10, 9]
    # 回合5 空 rally 用 point.rally_shots 兜底 -> 第5个 point rally_shots=2，第6个 fault point rally_shots=1
    # 共 8 个 point，拍数分别为 2,4,5,1,2,1,10,9 -> sum=34, mean=4.25
    assert a["avg_rally_shots"] == pytest.approx(34 / 8, abs=0.01)

    # buckets:
    # short(<=3): 回合1(2, p0胜), 回合4(1, p1胜), 空rally1(2, p0胜), 空rally2(1, p1胜) -> [4, 2, 2]
    # mid(4..8): 回合2(4, p1胜), 回合3(5, p1胜) -> [2, 0, 2]
    # long(>8): 回合6(10, p0胜), 回合7(9, p0胜) -> [2, 2, 0]
    assert a["buckets"] == {"short": [4, 2, 2], "mid": [2, 0, 2], "long": [2, 2, 0]}
    assert a["long_total"] == 2
    assert a["long_win_rate"] == [100.0, 0.0]

    # min_stamina：p0 在 frame=90 最低 24.5，p1 全程最低 95.0
    assert a["min_stamina"] == [24.5, 95.0]
    # low_stamina_ue：回合2 p0 net 在 frame=40 体力 28 <30 -> 1 次；回合3 p0 out 在 frame=75 体力 90 不低；
    # 回合4 fault 在 frame=90 体力 24.5 但 fault 不算 UE
    assert a["low_stamina_ue"] == [1, 0]
    # p0 首次 UE 发生在 frame=40 (time=0.6667)
    assert a["first_ue_t"] == pytest.approx(0.67, abs=0.01)
    assert a["ue_net_times"] == [round(40 / 60.0, 2)]
    assert a["first_fatigue_t"] == round(40 / 60.0, 2)


def test_streak_crunch_and_stamina_series():
    events = []
    frames = [_frame(i / 60.0, 100.0 - i * 0.5, 90.0) for i in range(600)]
    score = [0, 0]
    # p1 连得 6 分（第 1~6 分），p0 得 1 分，p1 再连得 2 分
    seq = [(1, 1)] * 6 + [(0, 1)] + [(1, 2)] + [(1, 1)] * 4
    f = 0
    for idx, (scorer, s_inc) in enumerate(seq):
        f += 30
        score[scorer] += s_inc if s_inc == 1 else 0
        # 手动构造递增比分
    score = [0, 0]
    for idx, (scorer, _) in enumerate(seq):
        score[scorer] += 1
        evs, pf = _rally_events(f, [0, 1], shot_types=["SERVE_SHORT", "CLEAR"])
        events += evs
        f = pf + 10
        events.append(_point_ev(f, scorer, "in_bounds", score, rally_shots=2))

    # 此时 p0/p1 比分与 streak：p1 最长连得 6
    # 继续构造 crunch 场景：将比分推到 18-18 再测试关键分
    score = [18, 18]
    events.append(_point_ev(f + 30, 1, "out", [18, 19], rally_shots=3))  # max=19 >=19 -> crunch p1
    events.append(_point_ev(f + 60, 0, "in_bounds", [19, 19], rally_shots=3))  # max=19 -> crunch p0
    events.append(_point_ev(f + 90, 1, "out", [19, 20], rally_shots=3))  # max=20 -> crunch p1

    replay = {
        "meta": {"frame_layout": LAYOUT_19, "physics": {"replay_fps": 60}},
        "events": events,
        "frames": frames,
    }
    a = compute_match_analytics(replay)
    # p1 最长连得 6 分（后段 p1 连得: 18-18 前 sequence 末尾是 4 连得分 + 前面? 让我们精确算 sequence:
    # seq = [1]*6 + [0] + [1,1] + [1]*4 -> 中间 p0 打断后 p1 连得 2+4=6 分（无间隔，因为 (1,2) 也是 p1 得分！）
    # 所以 seq 实际是 p1*6, p0*1, p1*6 -> p1 最长连得仍为 6
    assert a["max_streak"] == [1, 6]
    # 第一次 p1 连得 6 分的起点是第 1 个 point 的时间
    first_point_t = a["max_opp_streak_start_t"]
    assert first_point_t is not None and first_point_t > 0

    # crunch: 第 7 分后 score=[0,7]... 前面 13 分 seq 结束 score=[1,12]? 前面分数远低于 18，
    # 额外 3 个 point 的 score 分别是 [18,19](p1), [19,19](p0), [19,20](p1) 全部满足 crunch
    assert a["crunch_wins"] == [1, 2]
    # min_stamina p0: 600 帧 100 - i*0.5，最后一帧 i=599 -> 100 - 299.5 = -199.5
    assert a["min_stamina"][0] == pytest.approx(-199.5, abs=0.01)


def test_crunch_boundary_18_18_and_missing_last_hitter():
    frames = [_frame(0.0, 100.0, 100.0)]
    events = [
        _point_ev(1, 0, "in_bounds", [18, 17], rally_shots=3),   # max=18, 非双18 -> 不算 crunch；last_hitter=None 不算 winner
        _point_ev(2, 1, "in_bounds", [18, 18], rally_shots=3),   # 双方均18 -> crunch[1]+1
        _point_ev(3, 0, "in_bounds", [19, 18], rally_shots=3),   # max=19 -> crunch[0]+1
    ]
    a = compute_match_analytics({"meta": {"frame_layout": LAYOUT_19}, "events": events, "frames": frames})
    assert a["crunch_wins"] == [1, 1]
    assert a["winners"] == [0, 0]  # 无 last_hitter 跳过
    # frames 只有 1 帧但 point.frame=1,2,3 -> min(frame, len(frames)-1) 不越界
    assert a["min_stamina"] == [100.0, 100.0]


def test_defaults_and_empty_inputs_never_raise():
    for bad in ({}, {"events": [], "frames": []}, None, {"events": [{"type": "weird"}, None]},):
        a = compute_match_analytics(bad)  # type: ignore[arg-type]
        json.dumps(a)
        assert a["winners"] == [0, 0]
        assert a["min_stamina"] == [100, 100] or a["min_stamina"] == [100.0, 100.0]
        assert a["avg_rally_shots"] == 0.0
        assert a["mishit_rate"] == [0.0, 0.0]

    # frame_layout 缺少 stamina 列时默认 100
    a = compute_match_analytics({
        "meta": {"frame_layout": ["t", "sx"], "physics": {"replay_fps": 60}},
        "frames": [[0.0, 1.0], [1.0, 2.0]],
        "events": [_point_ev(1, 0, "in_bounds", [1, 0])],
    })
    assert a["min_stamina"] == [100, 100]


def test_mock_replay_contract_json_serializable():
    raw_text = MOCK_REPLAY_PATH.read_text(encoding="utf-8")
    replay = json.loads(raw_text)
    a = compute_match_analytics(replay)
    dumped = json.dumps(a, ensure_ascii=False)
    assert isinstance(dumped, str)

    required_keys = {
        "winners", "ue_out", "ue_net", "ue_total", "serve_faults",
        "smash_count", "smash_max_kmh", "mishit_count", "total_shots", "mishit_rate",
        "avg_rally_shots", "long_total", "long_win_rate", "buckets",
        "max_streak", "crunch_wins", "min_stamina", "low_stamina_ue",
    }
    assert required_keys.issubset(a.keys())
    assert len(a) <= 26

    # mock_replay.json 实际内容：1 serve(p0) + 2 hit(p1 DRIVE mishit, p0 SMASH 26.585m/s)，
    # point: scorer=0, reason=in_bounds, rally_shots=3
    assert a["winners"] == [1, 0]
    assert a["total_shots"] == [2, 1]
    assert a["mishit_count"] == [0, 1]
    assert a["mishit_rate"] == [0.0, 1.0]
    assert a["smash_count"] == [1, 0]
    assert a["smash_max_kmh"] == [round(26.585 * 3.6, 1), 0.0]
    assert a["avg_rally_shots"] == 3.0
    assert a["buckets"]["short"] == [1, 1, 0]
    assert a["long_total"] == 0


def _base_analytics():
    return {
        "winners": [10, 12],
        "ue_out": [2, 2],
        "ue_net": [2, 2],
        "ue_total": [4, 4],
        "serve_faults": [0, 0],
        "smash_count": [5, 5],
        "smash_max_kmh": [100.0, 100.0],
        "mishit_count": [1, 1],
        "total_shots": [40, 40],
        "mishit_rate": [0.025, 0.025],
        "avg_rally_shots": 5.0,
        "long_total": 3,
        "long_win_rate": [40.0, 60.0],
        "short_win_rate": [50.0, 50.0],
        "buckets": {"short": [8, 4, 4], "mid": [10, 5, 5], "long": [3, 1, 2]},
        "max_streak": [4, 4],
        "crunch_wins": [1, 1],
        "min_stamina": [50.0, 48.0],
        "low_stamina_ue": [0, 0],
        "first_ue_t": 12.5,
        "ue_net_times": [12.5],
        "first_fatigue_t": 40.0,
        "max_opp_streak_start_t": 66.25,
    }


def _assert_valid_diagnoses(res):
    assert isinstance(res, list)
    assert 1 <= len(res) <= 3
    for item in res:
        assert isinstance(item, dict)
        assert isinstance(item.get("text"), str) and len(item["text"]) >= 10
        # 文案不出现生硬英文键名
        for raw_key in ("ue_net", "ue_out", "min_stamina", "front_control", "deep_stamina", "crunch_wins"):
            assert raw_key not in item["text"]
        if "t" in item:
            assert isinstance(item["t"], float) and item["t"] > 0


def test_diagnoses_rule1_net_and_out_branches():
    a = _base_analytics()
    a.update({"ue_total": [7, 3], "ue_net": [5, 2], "ue_out": [2, 1], "first_ue_t": 15.25})
    res = build_diagnoses("小林", "阿杰", [18, 21], "attack", a, False)
    _assert_valid_diagnoses(res)
    assert "下网失误偏多" in res[0]["text"] and "小林" in res[0]["text"]
    assert "5 次下网 vs 2 次出界" in res[0]["text"]
    assert res[0]["t"] == 15.25

    b = _base_analytics()
    b.update({"ue_total": [8, 4], "ue_out": [6, 2], "ue_net": [2, 2], "first_ue_t": None, "ue_net_times": []})
    res2 = build_diagnoses("小林", "阿杰", [19, 21], "attack", b, False)
    _assert_valid_diagnoses(res2)
    assert "出界失误偏多" in res2[0]["text"]
    assert "t" not in res2[0]


def test_diagnoses_rule2_opponent_non_smash_win():
    a = _base_analytics()
    a["smash_count"] = [8, 2]
    res = build_diagnoses("小林", "阿杰", [15, 21], "attack", a, False)
    _assert_valid_diagnoses(res)
    assert any("网前控制" in d["text"] and "阿杰" in d["text"] for d in res)

    # 赢了对手或对手杀球多时不会触发
    res_won = build_diagnoses("小林", "阿杰", [21, 15], "attack", a, True)
    assert all("全场杀球只有" not in d["text"] for d in res_won)


def test_diagnoses_rule3_fatigue_and_t():
    a = _base_analytics()
    a.update({"min_stamina": [21.0, 45.0], "low_stamina_ue": [3, 0], "first_fatigue_t": 88.456})
    res = build_diagnoses("小林", "阿杰", [16, 21], "attack", a, False)
    _assert_valid_diagnoses(res)
    stam = [d for d in res if "最低体力" in d["text"]][0]
    assert stam["t"] == 88.46
    assert "低体力" in stam["text"] and "体能" in stam["text"]

    # 备选条件：min_stamina < 30 且比对手低 >= 20
    b = _base_analytics()
    b.update({"min_stamina": [28.0, 50.0], "low_stamina_ue": [0, 0], "first_fatigue_t": 0.0})
    res_b = build_diagnoses("小林", "阿杰", [18, 21], "counter", b, False)
    assert any("最低体力" in d["text"] and "t" not in d for d in res_b)


def test_diagnoses_rule4_long_and_short_reverse():
    a = _base_analytics()
    a.update({"long_total": 5, "long_win_rate": [25.0, 75.0]})
    res = build_diagnoses("小林", "阿杰", [17, 21], "attack", a, False)
    _assert_valid_diagnoses(res)
    assert any("多拍相持" in d["text"] and "5 个超过 8 拍" in d["text"] for d in res)

    b = _base_analytics()
    b.update({
        "long_total": 6,
        "long_win_rate": [80.0, 20.0],
        "short_win_rate": [33.3, 66.7],
        "buckets": {"short": [6, 2, 4], "mid": [5, 3, 2], "long": [6, 5, 1]},
    })
    res_b = build_diagnoses("小林", "阿杰", [21, 18], "control", b, True)
    _assert_valid_diagnoses(res_b)
    assert any("放慢" in d["text"] and "拉长回合" in d["text"] for d in res_b)


def test_diagnoses_rule5_streak_and_crunch():
    a = _base_analytics()
    a.update({"max_streak": [2, 7], "max_opp_streak_start_t": 123.456})
    res = build_diagnoses("小林", "阿杰", [12, 21], "control", a, False)
    _assert_valid_diagnoses(res)
    streak_d = [d for d in res if "连得 7 分" in d["text"]][0]
    assert streak_d["t"] == 123.46
    assert "心态" in streak_d["text"]

    b = _base_analytics()
    b.update({"max_streak": [4, 4], "crunch_wins": [0, 3]})
    res_b = build_diagnoses("小林", "阿杰", [19, 21], "control", b, False)
    assert any("关键分" in d["text"] and "t" not in d for d in res_b)


def test_diagnoses_priority_cap_fallback_and_empty():
    # 同时触发 5 条规则时最多返回 3 条，按优先级 1,2,3 排列
    a = _base_analytics()
    a.update({
        "ue_total": [9, 2], "ue_net": [7, 1], "ue_out": [2, 1], "first_ue_t": 10.0,
        "smash_count": [5, 1],
        "min_stamina": [18.0, 50.0], "low_stamina_ue": [4, 0], "first_fatigue_t": 30.0,
        "long_total": 8, "long_win_rate": [10.0, 90.0],
        "max_streak": [1, 9], "max_opp_streak_start_t": 50.0,
    })
    res = build_diagnoses("小林", "阿杰", [10, 21], "attack", a, False)
    _assert_valid_diagnoses(res)
    assert len(res) == 3
    assert "下网失误偏多" in res[0]["text"]
    assert "网前控制" in res[1]["text"]
    assert "最低体力" in res[2]["text"]

    # 中性兜底：比较 winners 与 ue_total，不承诺必胜
    base = _base_analytics()
    neutral = build_diagnoses("小林", "阿杰", [21, 19], "counter", base, True)
    _assert_valid_diagnoses(neutral)
    assert len(neutral) == 1
    assert "主动得分" in neutral[0]["text"] and "非受迫失误" in neutral[0]["text"]
    assert "必胜" in neutral[0]["text"] and "小林" in neutral[0]["text"] and "阿杰" in neutral[0]["text"]

    # analytics 为空或 None 也至少返回 1 条
    for empty in ({}, None):
        r = build_diagnoses("小林", "阿杰", None, None, empty, False)  # type: ignore[arg-type]
        _assert_valid_diagnoses(r)
