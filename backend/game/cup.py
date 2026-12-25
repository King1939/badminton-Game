"""Pure rules for Grand Prix Cup (roster rotation), Endless Hall of Fame, and Daily Challenges."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone, timedelta
import hashlib
import json
import random
from typing import Any

from backend.game import rules
from backend.game.rules import GameError


ROUND_NAMES = ("八强赛", "半决赛", "决赛")
DAILY_CONSTRAINTS = (
    {"key": "manual_plan", "label": "全队手选发接发策略（不得使用 auto）"},
    {"key": "no_legend", "label": "不使用传奇品质选手"},
    {"key": "no_attack", "label": "全队禁用进攻压制战术（仅用控场/防反）"},
    {"key": "open", "label": "自由排阵 · 纯策略对决"},
)


def _rng(tag: Any) -> random.Random:
    return random.Random(str(tag))


def _make_generated_opponents(
    content: dict[str, Any],
    seed_tag: str,
    archetype_keys: list[str],
    level: int,
    stage_index_scale: int,
    *,
    affix_key: str | None = None,
    instruction: str = "balanced",
    use_legend_names: bool = False,
) -> list[dict[str, Any]]:
    rng = _rng(seed_tag)
    name_pool = list(content["legend_names"] if use_legend_names else content["names"])
    rng.shuffle(name_pool)
    stage_scale = 0.66 + min(22, max(0, stage_index_scale)) * 0.017
    behavior_map = content.get("_behavior_affixes", {})
    opponents: list[dict[str, Any]] = []
    for idx, arch_key in enumerate(archetype_keys[:3]):
        archetype = content["archetypes"][arch_key]
        growth = max(0, int(level) - 1) * 1.65
        attrs = {
            key: min(98, int(round((value + growth) * stage_scale)))
            for key, value in archetype["attributes"].items()
        }
        type_key = archetype["type"]
        opp: dict[str, Any] = {
            "id": f"gen_opp_{idx}",
            "name": name_pool[idx % len(name_pool)],
            "type": type_key,
            "quality": "legend" if use_legend_names else "fine",
            "level": int(level),
            "attributes": attrs,
            "trait": rules._pick_trait(content, type_key, _rng(f"{seed_tag}:trait:{idx}")),
            "tactic": archetype["tactic"],
            "instruction": instruction if instruction in rules.INSTRUCTIONS else "balanced",
        }
        if affix_key and affix_key in behavior_map:
            tpl = behavior_map[affix_key]
            opp["affix"] = {
                "key": tpl["key"],
                "name": tpl["name"],
                "category": "behavior",
                "description": tpl["description"],
            }
        opponents.append(opp)
    return opponents


# ======================================================================
# Grand Prix Cup (3-round knockout with roster rotation & Roguelite buffs)
# ======================================================================


def start_cup(state: dict[str, Any], content: dict[str, Any], cup_id: str) -> dict[str, Any]:
    cup_cfg = content["_cups"].get(cup_id)
    if cup_cfg is None:
        raise GameError("cup_not_found", "找不到这项巡回杯赛。", 404)
    if state.get("active_cup") is not None:
        raise GameError("cup_already_active", "当前已有一项进行中的杯赛，请先完成或放弃。", 409)
    unlock_stage = cup_cfg.get("unlock_stage")
    if unlock_stage and unlock_stage not in state.get("cleared", []):
        stage_title = content["_stages"].get(unlock_stage, {}).get("title", unlock_stage)
        raise GameError("cup_locked", f"需先通关「{stage_title}」才能参加该项杯赛。", 409)
    min_roster = int(cup_cfg.get("min_roster", 6))
    if len(state.get("roster", [])) < min_roster:
        raise GameError("insufficient_roster", f"巡回杯赛需要轮换出战，名册至少需要 {min_roster} 名选手。", 409)

    run_index = int(state.get("cup_counter", 0)) + 1
    state["cup_counter"] = run_index
    themes = list(content.get("endless_themes", []))
    rng = _rng(f"{state['seed']}:cup:{cup_id}:{run_index}")
    picked_themes = rng.sample(themes, k=min(3, len(themes))) if len(themes) >= 3 else (themes * 3)[:3]

    rounds: list[dict[str, Any]] = []
    for r_idx in range(3):
        theme = picked_themes[r_idx]
        r_level = int(cup_cfg["base_level"]) + r_idx
        modifier = "decider_bo3" if (r_idx == 2 and cup_cfg.get("final_bo3")) else theme.get("modifier")
        opponents = _make_generated_opponents(
            content,
            f"{state['seed']}:cup:{cup_id}:{run_index}:r{r_idx}",
            list(theme["archetypes"]),
            r_level,
            int(cup_cfg.get("stage_index_scale", 5)) + r_idx,
            affix_key=theme.get("affix") if r_idx >= 1 else None,
            use_legend_names=(cup_id == "cup_c4" and r_idx == 2),
        )
        rounds.append(
            {
                "round_index": r_idx,
                "name": ROUND_NAMES[r_idx],
                "theme_name": theme["name"],
                "modifier": modifier,
                "opponents": opponents,
                "completed": False,
                "won": None,
                "team_score": None,
            }
        )

    active = {
        "cup_id": cup_id,
        "name": cup_cfg["name"],
        "run_index": run_index,
        "round_index": 0,
        "status": "ready",  # "ready" | "awaiting_buff"
        "rested_ids": [],
        "buffs": [],
        "offered_buffs": [],
        "rounds": rounds,
    }
    state["active_cup"] = active
    return deepcopy(active)


def validate_cup_lineup(
    state: dict[str, Any], content: dict[str, Any], lineup: Any
) -> list[dict[str, Any]]:
    active = state.get("active_cup")
    if not isinstance(active, dict):
        raise GameError("no_active_cup", "当前没有进行中的巡回杯赛。", 409)
    if active.get("status") != "ready":
        raise GameError("cup_awaiting_buff", "请先选择本轮晋级后的临时战术卡。", 409)
    validated = rules._validated_lineup(state, content, lineup)
    rested = set(active.get("rested_ids") or [])
    violating = [
        rules.get_athlete(state, item["athlete_id"])["name"]
        for item in validated
        if item["athlete_id"] in rested
    ]
    if violating:
        raise GameError(
            "athlete_rested",
            f"轮换规则：{'、'.join(violating)} 上轮已出战正在休整，本轮请换其他队员上场。",
            409,
        )
    return validated


def cup_round_stage_spec(active_cup: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    r_idx = int(active_cup["round_index"])
    rnd = active_cup["rounds"][r_idx]
    stage_spec = {
        "id": f"cup:{active_cup['cup_id']}:{active_cup['run_index']}:r{r_idx}",
        "title": f"{active_cup['name']} · {rnd['name']}",
        "modifier": rnd.get("modifier") or "",
        "_force_bo3": rnd.get("modifier") == "decider_bo3" and False,
    }
    return stage_spec, deepcopy(rnd["opponents"])


def apply_cup_round_result(
    state: dict[str, Any],
    content: dict[str, Any],
    lineup: list[dict[str, Any]],
    outcome: dict[str, Any],
) -> dict[str, Any]:
    active = state.get("active_cup")
    if not isinstance(active, dict):
        raise GameError("no_active_cup", "当前没有进行中的巡回杯赛。", 409)
    cup_cfg = content["_cups"][active["cup_id"]]
    r_idx = int(active["round_index"])
    rnd = active["rounds"][r_idx]
    won = bool(outcome["won"])
    rnd["completed"] = True
    rnd["won"] = won
    rnd["team_score"] = list(outcome.get("team_score", [0, 0]))

    # Record history & career stats
    rules.record_match_stats(
        state,
        outcome.get("games", []),
        won=won,
        team_score=list(outcome.get("team_score", [0, 0])),
        stage_id=None,
        lineup=lineup,
    )
    entry = {
        "id": outcome["battle_id"],
        "kind": "cup",
        "cup_id": active["cup_id"],
        "cup_name": active["name"],
        "round_name": rnd["name"],
        "stage_id": None,
        "won": won,
        "team_score": list(outcome.get("team_score", [0, 0])),
        "lineup": deepcopy(lineup),
        "games": outcome["games"],
        "replay_ids": outcome["replay_ids"],
        "counter": state["battle_counter"],
    }
    state["battle_counter"] += 1
    state["history"].insert(0, entry)
    state["history"] = state["history"][:20]

    # Case 1: Won QF or SF -> advance to buff pick, lock played athletes for rotation
    if won and r_idx < 2:
        active["rested_ids"] = [item["athlete_id"] for item in lineup]
        active["status"] = "awaiting_buff"
        rng = _rng(f"{state['seed']}:cup_buff:{active['cup_id']}:{active['run_index']}:r{r_idx}")
        all_buffs = [b["key"] for b in content.get("cup_buffs", [])]
        existing = set(active.get("buffs") or [])
        # physio_reset is always eligible; avoid duplicating already active passive buffs
        pool = [k for k in all_buffs if k == "physio_reset" or k not in existing]
        if len(pool) < 3:
            pool = list(all_buffs)
        active["offered_buffs"] = rng.sample(pool, k=min(3, len(pool)))
        # Small round XP so athletes feel progress even mid-cup
        round_xp = max(14, int(cup_cfg["rewards"]["round1_exit"]["xp"]) // 2)
        growth = [
            {**rules.gain_xp(content, rules.get_athlete(state, item["athlete_id"]), round_xp), "xp": round_xp}
            for item in lineup
        ]
        return {
            "cup_finished": False,
            "won": True,
            "round_index": r_idx,
            "round_name": rnd["name"],
            "offered_buffs": list(active["offered_buffs"]),
            "growth": growth,
            "battle": outcome,
        }

    # Case 2: Cup ended (Champion or eliminated)
    if won and r_idx == 2:
        tier = "champion"
    elif r_idx == 2:
        tier = "runner_up"
    elif r_idx == 1:
        tier = "round2_exit"
    else:
        tier = "round1_exit"

    reward = cup_cfg["rewards"][tier]
    funds = int(reward.get("funds", 0))
    tickets = int(reward.get("tickets", 0))
    xp = int(reward.get("xp", 20))
    state["resources"]["funds"] += funds
    state["resources"]["tickets"] += tickets
    growth = [
        {**rules.gain_xp(content, rules.get_athlete(state, item["athlete_id"]), xp), "xp": xp}
        for item in lineup
    ]
    granted_racket = None
    if tier == "champion":
        stats = state.setdefault("club_stats", rules._default_club_stats())
        stats["cup_titles"] = int(stats.get("cup_titles", 0)) + 1
        won_ids = stats.setdefault("cups_won_ids", [])
        first_title_here = active["cup_id"] not in won_ids
        if first_title_here:
            won_ids.append(active["cup_id"])
            racket_key = cup_cfg.get("first_champion_racket")
            if isinstance(racket_key, str) and racket_key and rules.grant_racket(state, content, racket_key):
                granted_racket = racket_key

    finished_cup_id = active["cup_id"]
    state["active_cup"] = None
    return {
        "cup_finished": True,
        "cup_id": finished_cup_id,
        "tier": tier,
        "won": won,
        "round_index": r_idx,
        "round_name": rnd["name"],
        "rewards": {"funds": funds, "tickets": tickets, "xp": xp, "racket": granted_racket},
        "growth": growth,
        "battle": outcome,
    }


def pick_cup_buff(state: dict[str, Any], content: dict[str, Any], buff_key: str) -> dict[str, Any]:
    active = state.get("active_cup")
    if not isinstance(active, dict):
        raise GameError("no_active_cup", "当前没有进行中的巡回杯赛。", 409)
    if active.get("status") != "awaiting_buff":
        raise GameError("cup_not_awaiting_buff", "当前不在选择杯赛战术卡的阶段。", 409)
    offered = list(active.get("offered_buffs") or [])
    if buff_key not in offered or buff_key not in content["_cup_buffs"]:
        raise GameError("invalid_cup_buff", "请从本轮提供的三张战术卡中选择一张。")
    if buff_key == "physio_reset":
        active["rested_ids"] = []
    else:
        buffs = active.setdefault("buffs", [])
        if buff_key not in buffs:
            buffs.append(buff_key)
    active["offered_buffs"] = []
    active["round_index"] = int(active["round_index"]) + 1
    active["status"] = "ready"
    return {"picked": buff_key, "active_cup": deepcopy(active)}


def abandon_cup(state: dict[str, Any], content: dict[str, Any]) -> dict[str, Any]:
    active = state.get("active_cup")
    if not isinstance(active, dict):
        raise GameError("no_active_cup", "当前没有进行中的巡回杯赛。", 409)
    cup_cfg = content["_cups"].get(active["cup_id"])
    completed_wins = sum(1 for r in active.get("rounds", []) if r.get("completed") and r.get("won"))
    funds = 0
    if cup_cfg and completed_wins > 0:
        tier = "round2_exit" if completed_wins >= 2 else "round1_exit"
        funds = int(cup_cfg["rewards"][tier].get("funds", 0)) // 2
        state["resources"]["funds"] += funds
    cup_id = active["cup_id"]
    state["active_cup"] = None
    return {"abandoned": True, "cup_id": cup_id, "consolation_funds": funds}


# ======================================================================
# Endless Hall of Fame Tour (unlocked after c4_05)
# ======================================================================


def build_endless_floor(state: dict[str, Any], content: dict[str, Any], floor: int | None = None) -> dict[str, Any]:
    floor_no = max(1, int(floor if floor is not None else state.get("endless_floor", 1)))
    themes = list(content.get("endless_themes", []))
    is_boss_floor = (floor_no % 5 == 0)
    rng = _rng(f"{state['seed']}:endless:{floor_no}")
    if is_boss_floor and "hall_allstars" in content["_endless_themes"]:
        theme = content["_endless_themes"]["hall_allstars"]
    else:
        theme = rng.choice(themes)
    level = min(34, 21 + floor_no)
    scale_idx = min(22, 16 + floor_no // 2)
    opponents = _make_generated_opponents(
        content,
        f"{state['seed']}:endless:{floor_no}:team",
        list(theme["archetypes"]),
        level,
        scale_idx,
        affix_key=theme.get("affix"),
        use_legend_names=is_boss_floor,
    )
    modifier = "decider_bo3" if is_boss_floor else theme.get("modifier", "")
    return {
        "id": f"endless_f{floor_no}",
        "floor": floor_no,
        "title": f"名人堂无尽 · 第 {floor_no} 层",
        "theme_name": theme["name"],
        "is_boss": is_boss_floor,
        "modifier": modifier,
        "opponents": opponents,
        "reward": {
            "funds": 110 + floor_no * 22,
            "tickets": 1 if (floor_no % 2 == 0 or is_boss_floor) else 0,
            "xp": 65 + floor_no * 8,
        },
    }


def apply_endless_result(
    state: dict[str, Any],
    content: dict[str, Any],
    floor_spec: dict[str, Any],
    lineup: list[dict[str, Any]],
    outcome: dict[str, Any],
) -> dict[str, Any]:
    won = bool(outcome["won"])
    floor_no = int(floor_spec["floor"])
    base_reward = floor_spec["reward"]
    if won:
        funds = int(base_reward["funds"])
        tickets = int(base_reward["tickets"])
        xp = int(base_reward["xp"])
        stats = state.setdefault("club_stats", rules._default_club_stats())
        if floor_no > int(stats.get("endless_best_floor", 0)):
            stats["endless_best_floor"] = floor_no
        state["endless_floor"] = max(int(state.get("endless_floor", 1)), floor_no + 1)
    else:
        funds = max(25, int(base_reward["funds"]) // 3)
        tickets = 0
        xp = max(20, int(base_reward["xp"]) // 2)

    state["resources"]["funds"] += funds
    state["resources"]["tickets"] += tickets
    growth = [
        {**rules.gain_xp(content, rules.get_athlete(state, item["athlete_id"]), xp), "xp": xp}
        for item in lineup
    ]
    rules.record_match_stats(
        state,
        outcome.get("games", []),
        won=won,
        team_score=list(outcome.get("team_score", [0, 0])),
        stage_id=None,
        lineup=lineup,
    )
    entry = {
        "id": outcome["battle_id"],
        "kind": "endless",
        "floor": floor_no,
        "theme_name": floor_spec["theme_name"],
        "stage_id": None,
        "won": won,
        "team_score": list(outcome.get("team_score", [0, 0])),
        "lineup": deepcopy(lineup),
        "games": outcome["games"],
        "replay_ids": outcome["replay_ids"],
        "counter": state["battle_counter"],
    }
    state["battle_counter"] += 1
    state["history"].insert(0, entry)
    state["history"] = state["history"][:20]
    return {
        "won": won,
        "floor": floor_no,
        "next_floor": int(state.get("endless_floor", 1)),
        "rewards": {"funds": funds, "tickets": tickets, "xp": xp},
        "growth": growth,
        "battle": outcome,
    }


# ======================================================================
# Daily Seeded Tactical Puzzle
# ======================================================================


def today_key() -> str:
    tz_cn = timezone(timedelta(hours=8))
    return datetime.now(tz_cn).strftime("%Y-%m-%d")


def build_daily_challenge(
    state: dict[str, Any], content: dict[str, Any], seed_key: str | None = None
) -> dict[str, Any]:
    key = (seed_key or today_key()).strip()[:24] or today_key()
    chapter = rules.current_chapter(state, content)
    rng = _rng(f"daily:{key}:ch{chapter}")
    themes = list(content.get("endless_themes", []))
    theme = rng.choice(themes)
    constraint = rng.choice(DAILY_CONSTRAINTS)
    base_lv = {1: 3, 2: 7, 3: 11, 4: 20}.get(chapter, 8)
    scale_idx = {1: 3, 2: 8, 3: 13, 4: 17}.get(chapter, 8)
    opponents = _make_generated_opponents(
        content,
        f"daily:{key}:ch{chapter}:team",
        list(theme["archetypes"]),
        base_lv,
        scale_idx,
        affix_key=theme.get("affix"),
    )
    cleared_list = state.get("daily_cleared") or []
    return {
        "id": f"daily:{key}",
        "seed_key": key,
        "title": f"每日战术谜题 · {key}",
        "theme_name": theme["name"],
        "modifier": theme.get("modifier", ""),
        "constraint": dict(constraint),
        "opponents": opponents,
        "cleared": key in cleared_list,
        "reward": {"funds": 110 + chapter * 45, "tickets": 1, "xp": 36 + chapter * 14},
    }


def validate_daily_lineup(
    state: dict[str, Any], content: dict[str, Any], daily_spec: dict[str, Any], lineup: Any
) -> list[dict[str, Any]]:
    validated = rules._validated_lineup(state, content, lineup)
    ckey = str((daily_spec.get("constraint") or {}).get("key", "open"))
    if ckey == "manual_plan":
        if any(item.get("serve_plan", "auto") == "auto" or item.get("receive_plan", "auto") == "auto" for item in validated):
            raise GameError("daily_constraint", "今日谜题要求：全队发球与接发策略均不可选择 auto。", 409)
    elif ckey == "no_legend":
        if any(rules.get_athlete(state, item["athlete_id"]).get("quality") == "legend" for item in validated):
            raise GameError("daily_constraint", "今日谜题要求：禁止派出传奇品质选手。", 409)
    elif ckey == "no_attack":
        if any(item.get("tactic") == "attack" for item in validated):
            raise GameError("daily_constraint", "今日谜题要求：全队禁用进攻压制战术。", 409)
    return validated


def apply_daily_result(
    state: dict[str, Any],
    content: dict[str, Any],
    daily_spec: dict[str, Any],
    lineup: list[dict[str, Any]],
    outcome: dict[str, Any],
) -> dict[str, Any]:
    won = bool(outcome["won"])
    seed_key = str(daily_spec["seed_key"])
    cleared_list = state.setdefault("daily_cleared", [])
    first_today = won and seed_key not in cleared_list
    reward = daily_spec["reward"]
    if first_today:
        funds = int(reward["funds"])
        tickets = int(reward["tickets"])
        xp = int(reward["xp"])
        cleared_list.append(seed_key)
        if len(cleared_list) > 30:
            del cleared_list[:-30]
    elif won:
        funds = max(20, int(reward["funds"]) // 4)
        tickets = 0
        xp = max(12, int(reward["xp"]) // 2)
    else:
        funds = 15
        tickets = 0
        xp = 12

    state["resources"]["funds"] += funds
    state["resources"]["tickets"] += tickets
    growth = [
        {**rules.gain_xp(content, rules.get_athlete(state, item["athlete_id"]), xp), "xp": xp}
        for item in lineup
    ]
    rules.record_match_stats(
        state,
        outcome.get("games", []),
        won=won,
        team_score=list(outcome.get("team_score", [0, 0])),
        stage_id=None,
        lineup=lineup,
    )
    entry = {
        "id": outcome["battle_id"],
        "kind": "daily",
        "seed_key": seed_key,
        "theme_name": daily_spec["theme_name"],
        "stage_id": None,
        "won": won,
        "team_score": list(outcome.get("team_score", [0, 0])),
        "lineup": deepcopy(lineup),
        "games": outcome["games"],
        "replay_ids": outcome["replay_ids"],
        "counter": state["battle_counter"],
    }
    state["battle_counter"] += 1
    state["history"].insert(0, entry)
    state["history"] = state["history"][:20]
    return {
        "won": won,
        "first_clear": first_today,
        "seed_key": seed_key,
        "rewards": {"funds": funds, "tickets": tickets, "xp": xp},
        "growth": growth,
        "battle": outcome,
    }
