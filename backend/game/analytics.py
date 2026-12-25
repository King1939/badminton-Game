"""纯回放复盘统计与诊断文案模块。

本模块只读取回放字典（meta / events / frames），不依赖 GameService、battle 或持久化层，
也不写任何文件，可安全在赛后结算或离线分析中调用。

约定与单位说明：
- 选手索引：player（己方）固定对应 0，opponent（对手）固定对应 1；与 point 事件中的
  scorer（0/1）及 meta.players 的 id 一致，不受场地左右 side 交换影响。
- mishit_rate：0~1 的比例值（mishit_count / total_shots），保留 3 位小数，无击球时为 0.0。
- long_win_rate / short_win_rate：0~100 的百分比数值，保留 1 位小数，无对应回合时为 0.0。
- buckets：{"short": [回合数, 0号胜场数, 1号胜场数], "mid": [...], "long": [...]}，
  桶划分按每回合拍数（含发球）：short <= 3 拍，mid 4~8 拍，long > 8 拍。
- t 时间字段（如 first_ue_t、first_fatigue_t、max_opp_streak_start_t）：单位秒，保留 2 位小数，
  无可靠时间时为 None；build_diagnoses 只在时间有效且 > 0 时输出诊断的 t 字段。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _as_index(value: Any) -> Optional[int]:
    """仅接受 0 或 1（拒绝 bool 与其他值）。"""
    if not isinstance(value, bool) and isinstance(value, int) and value in (0, 1):
        return value
    return None


def _num(value: Any, default: float = 0.0) -> float:
    return float(value) if _is_num(value) else default


def _pair(analytics: Dict[str, Any], key: str, default: Tuple[float, float] = (0, 0)) -> Tuple[float, float]:
    val = analytics.get(key)
    if isinstance(val, (list, tuple)) and len(val) >= 2:
        return _num(val[0], default[0]), _num(val[1], default[1])
    return default


def _valid_t(value: Any) -> Optional[float]:
    if _is_num(value) and value > 0:
        return round(float(value), 2)
    return None


def compute_match_analytics(replay: dict) -> dict:
    """从一场回放中计算精简、JSON 可序列化的复盘统计（23 个顶层键）。"""
    if not isinstance(replay, dict):
        replay = {}
    meta = replay.get("meta") if isinstance(replay.get("meta"), dict) else {}
    physics = meta.get("physics") if isinstance(meta.get("physics"), dict) else {}
    replay_fps = _num(physics.get("replay_fps"), 60.0)
    if replay_fps <= 0:
        replay_fps = 60.0

    layout = meta.get("frame_layout") if isinstance(meta.get("frame_layout"), list) else []
    frames = replay.get("frames") if isinstance(replay.get("frames"), list) else []
    raw_events = replay.get("events") if isinstance(replay.get("events"), list) else []

    # 按 frame 非递减稳定排序（同帧保持原始事件顺序）
    indexed_events = []
    for order, ev in enumerate(raw_events):
        if isinstance(ev, dict):
            fr = _num(ev.get("frame"), 0.0)
            indexed_events.append((fr, order, ev))
    indexed_events.sort(key=lambda item: (item[0], item[1]))

    def frame_time(row_idx: int, row: Any) -> float:
        if "t" in layout:
            t_idx = layout.index("t")
            if isinstance(row, (list, tuple)) and len(row) > t_idx and _is_num(row[t_idx]):
                return float(row[t_idx])
        return row_idx / replay_fps

    stamina_cols = []
    for col in ("p0_stamina", "p1_stamina"):
        stamina_cols.append(layout.index(col) if col in layout else None)

    def stamina_at(player_idx: int, frame_num: float) -> Optional[float]:
        col = stamina_cols[player_idx]
        if col is None or not frames:
            return None
        idx = int(min(max(int(frame_num), 0), len(frames) - 1))
        row = frames[idx]
        if isinstance(row, (list, tuple)) and len(row) > col and _is_num(row[col]):
            return float(row[col])
        return None

    min_stamina: List[float] = []
    for p in (0, 1):
        col = stamina_cols[p]
        vals = []
        if col is not None:
            for row in frames:
                if isinstance(row, (list, tuple)) and len(row) > col and _is_num(row[col]):
                    vals.append(float(row[col]))
        min_stamina.append(round(min(vals), 2) if vals else 100)

    first_fatigue_t: Optional[float] = None
    if stamina_cols[0] is not None and frames:
        col = stamina_cols[0]
        for i, row in enumerate(frames):
            if isinstance(row, (list, tuple)) and len(row) > col and _is_num(row[col]) and row[col] < 30:
                first_fatigue_t = round(frame_time(i, row), 2)
                break

    winners = [0, 0]
    ue_out = [0, 0]
    ue_net = [0, 0]
    serve_faults = [0, 0]
    smash_count = [0, 0]
    smash_max_kmh = [0.0, 0.0]
    mishit_count = [0, 0]
    total_shots = [0, 0]
    max_streak = [0, 0]
    crunch_wins = [0, 0]
    low_stamina_ue = [0, 0]
    buckets = {"short": [0, 0, 0], "mid": [0, 0, 0], "long": [0, 0, 0]}

    ue_net_times: List[float] = []
    first_ue_t: Optional[float] = None
    max_opp_streak_start_t: Optional[float] = None

    rally_events: List[dict] = []
    last_hitter: Optional[int] = None
    serve_player: Optional[int] = None

    rally_shot_counts: List[int] = []
    cur_streak_player: Optional[int] = None
    cur_streak_len = 0
    cur_opp_streak_start: Optional[float] = None

    for fr, _, ev in indexed_events:
        etype = ev.get("type")

        if etype in ("serve", "hit"):
            rally_events.append(ev)
            p = _as_index(ev.get("player"))
            if p is not None:
                last_hitter = p
                if etype == "serve" and serve_player is None:
                    serve_player = p
                total_shots[p] += 1
                if ev.get("is_mishit"):
                    mishit_count[p] += 1
                if ev.get("shot_type") == "SMASH":
                    smash_count[p] += 1
                    speed = _num(ev.get("speed"), -1.0)
                    if speed >= 0:
                        smash_max_kmh[p] = max(smash_max_kmh[p], speed * 3.6)
            continue

        if etype != "point":
            continue

        # ---- 结算一个已完成回合 ----
        shots = len(rally_events) if rally_events else max(0, int(_num(ev.get("rally_shots"), 0)))
        rally_shot_counts.append(shots)

        scorer = _as_index(ev.get("scorer"))
        reason = ev.get("reason")
        ev_t = _num(ev.get("time"), fr / replay_fps)

        if scorer is not None:
            bucket_name = "short" if shots <= 3 else ("mid" if shots <= 8 else "long")
            b = buckets[bucket_name]
            b[0] += 1
            b[1 + scorer] += 1

            if reason == "in_bounds" and last_hitter is not None and last_hitter == scorer:
                winners[scorer] += 1

            fault_player: Optional[int] = None
            if reason == "out" and last_hitter is not None and scorer != last_hitter:
                ue_out[last_hitter] += 1
                fault_player = last_hitter
            elif reason == "net" and last_hitter is not None and scorer != last_hitter:
                ue_net[last_hitter] += 1
                fault_player = last_hitter
                if len(ue_net_times) < 5:
                    ue_net_times.append(round(ev_t, 2))

            if fault_player is not None:
                if fault_player == 0 and first_ue_t is None:
                    first_ue_t = round(ev_t, 2)
                stam = stamina_at(fault_player, fr)
                if stam is not None and stam < 30:
                    low_stamina_ue[fault_player] += 1

            if reason == "fault":
                f_target = serve_player if serve_player in (0, 1) else 1 - scorer
                serve_faults[f_target] += 1

            # 连得分统计
            if scorer == cur_streak_player:
                cur_streak_len += 1
            else:
                cur_streak_player = scorer
                cur_streak_len = 1
                if scorer == 1:
                    cur_opp_streak_start = ev_t
            if cur_streak_len > max_streak[scorer]:
                max_streak[scorer] = cur_streak_len
                if scorer == 1:
                    start_t = cur_opp_streak_start if cur_opp_streak_start is not None else ev_t
                    max_opp_streak_start_t = round(start_t, 2)

            # 关键分：该 point 结束后 max(score)>=19 或双方均 >=18
            sc = ev.get("score")
            if isinstance(sc, (list, tuple)) and len(sc) >= 2 and _is_num(sc[0]) and _is_num(sc[1]):
                s0, s1 = float(sc[0]), float(sc[1])
                if max(s0, s1) >= 19 or (s0 >= 18 and s1 >= 18):
                    crunch_wins[scorer] += 1

        # 回合结束清空状态（最后一个 point 之后未结算的残留 rally 不计入）
        rally_events = []
        last_hitter = None
        serve_player = None

    ue_total = [ue_out[0] + ue_net[0], ue_out[1] + ue_net[1]]
    mishit_rate = [
        round(mishit_count[0] / total_shots[0], 3) if total_shots[0] else 0.0,
        round(mishit_count[1] / total_shots[1], 3) if total_shots[1] else 0.0,
    ]
    avg_rally_shots = (
        round(sum(rally_shot_counts) / len(rally_shot_counts), 2) if rally_shot_counts else 0.0
    )
    long_total = buckets["long"][0]
    long_win_rate = [
        round(buckets["long"][1] / long_total * 100, 1) if long_total else 0.0,
        round(buckets["long"][2] / long_total * 100, 1) if long_total else 0.0,
    ]
    short_total = buckets["short"][0]
    short_win_rate = [
        round(buckets["short"][1] / short_total * 100, 1) if short_total else 0.0,
        round(buckets["short"][2] / short_total * 100, 1) if short_total else 0.0,
    ]

    return {
        "winners": winners,
        "ue_out": ue_out,
        "ue_net": ue_net,
        "ue_total": ue_total,
        "serve_faults": serve_faults,
        "smash_count": smash_count,
        "smash_max_kmh": [round(v, 1) for v in smash_max_kmh],
        "mishit_count": mishit_count,
        "total_shots": total_shots,
        "mishit_rate": mishit_rate,
        "avg_rally_shots": avg_rally_shots,
        "long_total": long_total,
        "long_win_rate": long_win_rate,
        "short_win_rate": short_win_rate,
        "buckets": buckets,
        "max_streak": max_streak,
        "crunch_wins": crunch_wins,
        "min_stamina": min_stamina,
        "low_stamina_ue": low_stamina_ue,
        "ue_net_times": ue_net_times,
        "first_ue_t": first_ue_t,
        "first_fatigue_t": first_fatigue_t,
        "max_opp_streak_start_t": max_opp_streak_start_t,
    }


def _with_t(item: Dict[str, Any], t: Any) -> Dict[str, Any]:
    vt = _valid_t(t)
    if vt is not None:
        item["t"] = vt
    return item


def build_diagnoses(
    player_name: str,
    opponent_name: str,
    score: Any,
    player_tactic: Any,
    analytics: dict,
    player_won: bool,
) -> List[Dict[str, Any]]:
    """生成 1~3 条面向己方选手（索引 0）的中文复盘诊断，对手为索引 1。

    每条返回 {"text": str}，若对应时间点可靠且 > 0 则附带 {"t": float 秒数}。
    不承诺“按此调整必胜”。
    """
    p_name = str(player_name) if player_name else "己方选手"
    o_name = str(opponent_name) if opponent_name else "对手"

    if not isinstance(analytics, dict) or not analytics:
        return [{
            "text": f"{p_name} 本场缺少完整的逐拍复盘数据，建议先结合比分与比赛录像观察主动得分和非受迫失误的分布，再决定下一场的战术调整方向。"
        }]

    winners0, winners1 = _pair(analytics, "winners")
    ue_out0, _ = _pair(analytics, "ue_out")
    ue_net0, _ = _pair(analytics, "ue_net")
    ue_total0, ue_total1 = _pair(analytics, "ue_total")
    smash0, smash1 = _pair(analytics, "smash_count")
    min_st0, min_st1 = _pair(analytics, "min_stamina", (100.0, 100.0))
    low_ue0, _ = _pair(analytics, "low_stamina_ue")
    long_win_rate0, _ = _pair(analytics, "long_win_rate")
    short_win_rate0, _ = _pair(analytics, "short_win_rate")
    max_streak0, max_streak1 = _pair(analytics, "max_streak")
    crunch0, crunch1 = _pair(analytics, "crunch_wins")
    long_total = int(_num(analytics.get("long_total"), 0))

    buckets = analytics.get("buckets") if isinstance(analytics.get("buckets"), dict) else {}
    short_b = buckets.get("short")
    if isinstance(short_b, (list, tuple)) and len(short_b) >= 3:
        short_games, short_w0, short_w1 = _num(short_b[0]), _num(short_b[1]), _num(short_b[2])
    else:
        short_games, short_w0, short_w1 = 0.0, 0.0, 0.0

    results: List[Dict[str, Any]] = []

    # 1) 己方非受迫失误明显多于对手
    if ue_total0 >= 5 and (ue_total0 - ue_total1) >= 2:
        ue_t = analytics.get("first_ue_t")
        if _valid_t(ue_t) is None:
            net_times = analytics.get("ue_net_times")
            if isinstance(net_times, list) and net_times:
                ue_t = net_times[0]
        if ue_net0 >= 2 * ue_out0 and ue_net0 >= 4:
            text = (
                f"{p_name} 本场非受迫失误 {int(ue_total0)} 次（对手 {int(ue_total1)} 次），"
                f"主要问题不是杀球不够重，而是下网失误偏多（{int(ue_net0)} 次下网 vs {int(ue_out0)} 次出界）。"
                f"下一场建议改稳一挡的战术（控场调动或防守反击），或加强技术、心态属性培养，先把回球过网质量稳住。"
            )
        else:
            text = (
                f"{p_name} 本场非受迫失误 {int(ue_total0)} 次，明显多于对手的 {int(ue_total1)} 次，"
                f"其中出界 {int(ue_out0)} 次、下网 {int(ue_net0)} 次，出界失误偏多。"
                f"建议收敛强攻力度和贴边线路，多打对方场区内的安全落点，先把回合续住再找机会下分。"
            )
        results.append(_with_t({"text": text}, ue_t))

    # 2) 输给不依赖杀球的对手
    if not player_won and smash1 <= 3:
        text = (
            f"{opponent_name} 全场杀球只有 {int(smash1)} 次，却拿下了比赛，说明对手主要靠平抽、吊球与网前控制拿分。"
            f"{p_name} 下一场可以尝试控场调动战术，或在指令上多用网前控制与落点变化，避免一味重杀落入对手节奏。"
        )
        results.append({"text": text})

    # 3) 体能低谷与低体力失误
    if (min_st0 < 25 and low_ue0 >= 2) or (min_st0 < 30 and (min_st1 - min_st0) >= 20):
        text = (
            f"{p_name} 本场最低体力降到 {min_st0:.1f}，明显低于对手的 {min_st1:.1f}，"
            f"且出现了 {int(low_ue0)} 次低体力（低于30）状态下的非受迫失误，体能低谷影响了后段发挥。"
            f"建议平时加强体能属性培养，比赛中合理分配体力，体力吃紧时多用防守反击战术与挑后场过渡指令，减少连续强攻。"
        )
        results.append(_with_t({"text": text}, analytics.get("first_fatigue_t")))

    # 4) 回合长度收益不匹配
    if long_total >= 4 and long_win_rate0 <= 30.0:
        text = (
            f"本场出现了 {long_total} 个超过 8 拍的多拍回合，但 {p_name} 的长回合胜率只有 {long_win_rate0:.1f}%，多拍相持明显吃亏。"
            f"建议用防守重置（挑后场高远球、打深落点）化解对手连续压制，或加强控制落点尽快把回合打简化。"
        )
        results.append({"text": text})
    elif long_win_rate0 >= 60.0 and short_games >= 4 and short_win_rate0 < 50.0:
        text = (
            f"{p_name} 在长回合中胜率达到 {long_win_rate0:.1f}%，但在 3 拍以内的短回合仅拿到 {int(short_w0)} 分、丢掉 {int(short_w1)} 分，短回合丢分偏多。"
            f"建议适当放慢开场抢攻节奏，用更稳的发接发和过渡球拉长回合，把比赛带入自己擅长的多拍相持。"
        )
        results.append({"text": text})

    # 5) 对手连得分潮或关键分全丢（心态与节奏中断点）
    opp_streak_big = max_streak1 >= 6
    crunch_lost = crunch1 >= 3 and crunch0 == 0
    if opp_streak_big or crunch_lost:
        parts = []
        if opp_streak_big:
            parts.append(f"{opponent_name} 曾一度连得 {int(max_streak1)} 分")
        if crunch_lost:
            parts.append(f"在 19 分后或双方 18 平以上的关键分中，对手拿下 {int(crunch1)} 分而{p_name}一分未得")
        detail = "；同时".join(parts) if len(parts) == 2 else parts[0]
        text = (
            f"{detail}，暴露出{p_name}在比分受压时心态波动与节奏中断点的问题。"
            f"建议当对手连得 2~3 分时主动放慢发球准备、用高弧度过渡球打断对手进攻势头，关键分优先保证回球稳定过网、落点打中路。"
        )
        results.append(_with_t(
            {"text": text},
            analytics.get("max_opp_streak_start_t") if opp_streak_big else None,
        ))

    # 兜底中性总结（规则均未触发时保证至少 1 条）
    if not results:
        tactic_names = {"attack": "进攻压制", "control": "控场调动", "counter": "防守反击"}
        tactic_cn = tactic_names.get(player_tactic, "")
        score_txt = ""
        if isinstance(score, (list, tuple)) and len(score) >= 2 and _is_num(score[0]) and _is_num(score[1]):
            score_txt = f"，比分 {int(score[0])}:{int(score[1])}"

        ue_diff = abs(ue_total0 - ue_total1)
        win_diff = abs(winners0 - winners1)
        if ue_diff >= win_diff and (ue_total0 != ue_total1 or winners0 == winners1):
            reason_txt = (
                "双方分差更多体现在非受迫失误控制上："
                f"{p_name} 失误 {int(ue_total0)} 次、对手失误 {int(ue_total1)} 次，"
                "减少无谓失误往往比盲目追求主动得分更划算"
            )
        else:
            reason_txt = (
                "双方分差更多体现在主动得分能力上："
                f"{p_name} 主动得分 {int(winners0)} 分、对手主动得分 {int(winners1)} 分，"
                f"非受迫失误则为 {int(ue_total0)} 对 {int(ue_total1)} 次"
            )

        tactic_txt = f"当前采用的{tactic_cn}战术可以结合上述数据微调，" if tactic_cn else ""
        text = (
            f"全场总结{score_txt}：{p_name} 主动得分 {int(winners0)} 分、非受迫失误 {int(ue_total0)} 次，"
            f"{opponent_name} 主动得分 {int(winners1)} 分、非受迫失误 {int(ue_total1)} 次。"
            f"{reason_txt}。{tactic_txt}以上仅为数据复盘参考，不代表按此调整必胜。"
        )
        results.append({"text": text})

    return results[:3]
