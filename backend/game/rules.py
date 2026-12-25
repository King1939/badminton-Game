"""Pure game rules. This module performs no file or network I/O."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import random
from typing import Any, Iterable


SAVE_VERSION = 1
BATTLE_ENGINE_VERSION = "coach-v3"
SERVE_PLANS = frozenset({"auto", "short", "long", "body"})
RECEIVE_PLANS = frozenset({"auto", "net", "push", "attack"})
INSTRUCTIONS = frozenset({"balanced", "wide_move", "front_control", "deep_stamina"})


def scenario_seed(save_seed: int, stage_id: str, game_index: int, repeat_seq: int = 0) -> int:
    """Deterministic 1A scene seed independent of roster stats, tactics and study."""

    payload = {
        "engine": BATTLE_ENGINE_VERSION,
        "save_seed": int(save_seed),
        "stage_id": str(stage_id),
        "game_index": int(game_index),
        "repeat_seq": int(repeat_seq),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return int(hashlib.sha256(raw).hexdigest()[:8], 16)


class GameError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def load_content(path: str | Path | None = None) -> dict[str, Any]:
    content_path = Path(path) if path else Path(__file__).with_name("content.json")
    content = json.loads(content_path.read_text(encoding="utf-8"))
    validate_content(content)
    content["_types"] = {item["key"]: item for item in content["types"]}
    content["_qualities"] = [item.copy() for item in content["qualities"]]
    content["_quality_map"] = {item["key"]: item for item in content["qualities"]}
    content["_tactics"] = {item["key"]: item for item in content["tactics"]}
    content["_attributes"] = {item["key"]: item for item in content["attributes"]}
    content["_stages"] = {item["id"]: item for item in content["stages"]}
    content["_behavior_affixes"] = {
        item["key"]: item for item in content.get("affixes", []) if item.get("category") == "behavior"
    }
    content["_stage_modifiers"] = dict(content.get("stage_modifiers") or {})
    equip = content.get("equipment") or {}
    content["_rackets"] = {item["key"]: item for item in equip.get("rackets", [])}
    content["_tensions"] = {item["key"]: item for item in equip.get("tensions", [])}
    content["_milestones"] = {item["id"]: item for item in content.get("chapter_milestones", [])}
    content["_achievements"] = {item["id"]: item for item in content.get("achievements", [])}
    content["_cups"] = {item["id"]: item for item in content.get("cups", [])}
    content["_cup_buffs"] = {item["key"]: item for item in content.get("cup_buffs", [])}
    content["_endless_themes"] = {item["key"]: item for item in content.get("endless_themes", [])}
    return content


def validate_content(content: dict[str, Any]) -> None:
    required = ("attributes", "types", "qualities", "tactics", "traits", "archetypes", "stages", "economy")
    missing = [key for key in required if key not in content]
    if missing:
        raise ValueError(f"content is missing sections: {', '.join(missing)}")
    attr_keys = [item["key"] for item in content["attributes"]]
    if len(attr_keys) != len(set(attr_keys)) or len(attr_keys) != 6:
        raise ValueError("content must define six unique attributes")
    for section in ("types", "qualities", "tactics"):
        keys = [item["key"] for item in content[section]]
        if not keys or len(keys) != len(set(keys)):
            raise ValueError(f"content section {section} has duplicate or empty keys")
    tactic_keys = {item["key"] for item in content["tactics"]}
    type_keys = {item["key"] for item in content["types"]}
    for item in content["types"]:
        if item["tactic"] not in tactic_keys:
            raise ValueError(f"type {item['key']} references an unknown tactic")
    for key, archetype in content["archetypes"].items():
        if archetype["type"] not in type_keys or archetype["tactic"] not in tactic_keys:
            raise ValueError(f"archetype {key} has an unknown type or tactic")
        if set(archetype["attributes"]) != set(attr_keys):
            raise ValueError(f"archetype {key} must define every attribute")
    legend_names = content.get("legend_names")
    if (
        not isinstance(legend_names, list)
        or not legend_names
        or any(not isinstance(name, str) or not name.strip() for name in legend_names)
        or len(legend_names) != len(set(legend_names))
    ):
        raise ValueError("content must define a non-empty list of unique legend_names")
    if set(legend_names) & set(content.get("names", [])):
        raise ValueError("legend_names must not overlap the ordinary names pool")
    affixes = content.get("affixes")
    if not isinstance(affixes, list) or not affixes:
        raise ValueError("content must define a non-empty affixes list")
    affix_keys: set[str] = set()
    for item in affixes:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str) or not item["key"]:
            raise ValueError("each affix must define a non-empty key")
        if item["key"] in affix_keys:
            raise ValueError(f"duplicate affix key {item['key']}")
        affix_keys.add(item["key"])
        is_behavior = item.get("category") == "behavior"
        if is_behavior and item["key"] in attr_keys:
            raise ValueError(f"behavior affix {item['key']} must not reuse an attribute key")
        if not is_behavior and item.get("attribute") not in attr_keys:
            raise ValueError(f"affix {item['key']} references an unknown attribute")
        if not isinstance(item.get("name"), str) or not item["name"].strip():
            raise ValueError(f"affix {item['key']} must define a name")
        if not isinstance(item.get("description"), str) or not item["description"].strip():
            raise ValueError(f"affix {item['key']} must define a non-empty description")
        if not is_behavior and "{value}" not in item["description"]:
            raise ValueError(f"affix {item['key']} description must contain {{value}}")
    affix_values = content.get("affix_values")
    quality_keys = {item["key"] for item in content["qualities"]}
    if not isinstance(affix_values, dict) or set(affix_values) != quality_keys:
        raise ValueError("affix_values must define a range for every quality")
    for quality_key, bounds in affix_values.items():
        if (
            not isinstance(bounds, list)
            or len(bounds) != 2
            or any(not isinstance(value, int) or isinstance(value, bool) for value in bounds)
            or not 1 <= bounds[0] <= bounds[1] <= 8
        ):
            raise ValueError(f"affix_values for {quality_key} must be [min, max] within 1..8")
    stage_ids: set[str] = set()
    for stage in content["stages"]:
        if stage["id"] in stage_ids:
            raise ValueError(f"duplicate stage id {stage['id']}")
        stage_ids.add(stage["id"])
        if len(stage["opponents"]) != 3:
            raise ValueError(f"stage {stage['id']} must have exactly three opponents")
        for opponent in stage["opponents"]:
            if opponent["archetype"] not in content["archetypes"]:
                raise ValueError(f"stage {stage['id']} references unknown archetype")
            if opponent.get("tactic", archetype_tactic(content, opponent["archetype"])) not in tactic_keys:
                raise ValueError(f"stage {stage['id']} has an unknown tactic")


def archetype_tactic(content: dict[str, Any], archetype: str) -> str:
    return content["archetypes"][archetype]["tactic"]


def _rng(seed: Any) -> random.Random:
    return random.Random(str(seed))


def _quality_weights(chapter: int) -> list[int]:
    if chapter <= 0:
        return [45, 35, 18, 2, 0]
    if chapter == 1:
        return [42, 36, 17, 5, 0]
    if chapter == 2:
        return [28, 35, 24, 11, 2]
    return [18, 30, 29, 18, 5]


def _pick_quality(content: dict[str, Any], rng: random.Random, chapter: int) -> str:
    qualities = content["qualities"]
    return rng.choices(qualities, weights=_quality_weights(chapter), k=1)[0]["key"]


_TYPE_WEIGHTS = {
    "attack": {"power": 1.72, "speed": 1.05, "stamina": 0.90, "technique": 0.92, "anticipation": 0.82, "composure": 0.88},
    "steady": {"power": 0.78, "speed": 0.92, "stamina": 1.16, "technique": 1.06, "anticipation": 1.10, "composure": 1.26},
    "learning": {"power": 0.84, "speed": 0.94, "stamina": 0.90, "technique": 1.18, "anticipation": 1.34, "composure": 1.02},
    "agile": {"power": 0.82, "speed": 1.66, "stamina": 1.12, "technique": 1.18, "anticipation": 1.00, "composure": 0.86},
}


def roll_attributes(content: dict[str, Any], type_key: str, budget: int, rng: random.Random) -> dict[str, int]:
    weights: dict[str, float] = {}
    for attr in content["attributes"]:
        key = attr["key"]
        weights[key] = _TYPE_WEIGHTS[type_key][key] * rng.uniform(0.82, 1.18)
    total_weight = sum(weights.values())
    raw = {key: budget * value / total_weight for key, value in weights.items()}
    result = {key: max(12, min(88, int(value))) for key, value in raw.items()}
    remainder = budget - sum(result.values())
    order = sorted(raw, key=lambda key: raw[key] - int(raw[key]), reverse=True)
    cursor = 0
    while remainder != 0:
        key = order[cursor % len(order)]
        direction = 1 if remainder > 0 else -1
        if 12 <= result[key] + direction <= 92:
            result[key] += direction
            remainder -= direction
        cursor += 1
    return result


def _pick_trait(content: dict[str, Any], type_key: str, rng: random.Random) -> dict[str, str]:
    eligible = [item for item in content["traits"] if type_key in item["types"]]
    chosen = rng.choice(eligible)
    return {"key": chosen["key"], "name": chosen["name"], "description": chosen["description"]}


def _roll_affix(content: dict[str, Any], quality_key: str, rng: random.Random) -> dict[str, Any]:
    """Draw a behavior affix; stats are rolled at full quality budget without deduction."""
    behavior_pool = [item for item in content["affixes"] if item.get("category") == "behavior"]
    template = rng.choice(behavior_pool or content["affixes"])
    return {
        "key": template["key"],
        "name": template["name"],
        "category": "behavior",
        "description": template["description"],
    }


def _default_lineup_entry(content: dict[str, Any], athlete: dict[str, Any]) -> dict[str, Any]:
    return {
        "athlete_id": athlete["id"],
        "tactic": content["_types"][athlete["type"]]["tactic"],
        "serve_plan": "auto",
        "receive_plan": "auto",
        "instruction": "balanced",
    }


def _validated_lineup(
    state: dict[str, Any], content: dict[str, Any], lineup: Any
) -> list[dict[str, Any]]:
    if not isinstance(lineup, list) or len(lineup) != 3:
        raise GameError("invalid_lineup", "每场比赛必须安排三名选手。")
    seen: set[str] = set()
    clean: list[dict[str, Any]] = []
    for item in lineup:
        if not isinstance(item, dict):
            raise GameError("invalid_lineup", "阵容格式不正确。")
        athlete_id = item.get("athlete_id")
        tactic = item.get("tactic")
        serve_plan = item.get("serve_plan", "auto")
        receive_plan = item.get("receive_plan", "auto")
        instruction = item.get("instruction", "balanced")
        if not isinstance(athlete_id, str) or athlete_id in seen:
            raise GameError("duplicate_athlete", "同一名选手不能占两个出场位置。")
        get_athlete(state, athlete_id)
        if tactic not in content["_tactics"]:
            raise GameError("invalid_tactic", "请选择有效的战术。")
        if serve_plan not in SERVE_PLANS:
            raise GameError("invalid_serve_plan", "请选择有效的发球策略。")
        if receive_plan not in RECEIVE_PLANS:
            raise GameError("invalid_receive_plan", "请选择有效的接发策略。")
        if instruction not in INSTRUCTIONS:
            raise GameError("invalid_instruction", "请选择有效的临场指令。")
        seen.add(athlete_id)
        clean.append(
            {
                "athlete_id": athlete_id,
                "tactic": tactic,
                "serve_plan": serve_plan,
                "receive_plan": receive_plan,
                "instruction": instruction,
            }
        )
    return clean


def make_candidate(content: dict[str, Any], seed: int, serial: int, chapter: int) -> dict[str, Any]:
    rng = _rng(f"{seed}:candidate:{serial}")
    quality_key = _pick_quality(content, rng, chapter)
    quality = content["_quality_map"][quality_key]
    type_key = rng.choice(content["types"])["key"]
    affix = _roll_affix(content, quality_key, rng)
    attributes = roll_attributes(content, type_key, int(quality["budget"]), rng)
    trait = _pick_trait(content, type_key, rng)
    names = content["legend_names"] if quality_key == "legend" else content["names"]
    return {
        "id": f"candidate_{serial}",
        "serial": serial,
        "name": names[(serial + rng.randrange(len(names))) % len(names)],
        "type": type_key,
        "quality": quality_key,
        "attributes": attributes,
        "affix": affix,
        "trait": trait,
        "recruit_cost": quality["recruit_cost"],
    }


def _default_career() -> dict[str, Any]:
    return {
        "matches": 0,
        "wins": 0,
        "points_for": 0,
        "points_against": 0,
        "max_smash_kmh": 0.0,
        "best_streak": 0,
        "crunch_wins": 0,
    }


def _default_club_stats() -> dict[str, Any]:
    return {
        "sweeps": 0,
        "max_smash_kmh": 0.0,
        "best_streak": 0,
        "low_ue_wins": 0,
        "tactic_wins": {"attack": 0, "control": 0, "counter": 0},
        "cup_titles": 0,
        "cups_won_ids": [],
        "endless_best_floor": 0,
        "no_legend_c4_05": 0,
    }


def _starter(content: dict[str, Any], seed: int, index: int, type_key: str, name: str) -> dict[str, Any]:
    serial = index + 1
    rng = _rng(f"{seed}:starter:{serial}")
    quality = content["_quality_map"]["fine"]
    affix = _roll_affix(content, "fine", rng)
    attributes = roll_attributes(content, type_key, int(quality["budget"]), rng)
    return {
        "id": f"athlete_{serial}",
        "serial": serial,
        "name": name,
        "type": type_key,
        "quality": "fine",
        "level": 1,
        "xp": 0,
        "attribute_points": 0,
        "attributes": attributes,
        "base_attributes": dict(attributes),
        "affix": affix,
        "trait": _pick_trait(content, type_key, rng),
        "equipment": {"racket": None, "tension": "medium"},
        "career": _default_career(),
    }


def new_game(content: dict[str, Any], seed: int) -> dict[str, Any]:
    economy = content["economy"]
    roster = [
        _starter(content, seed, 0, "attack", "林岚"),
        _starter(content, seed, 1, "steady", "顾川"),
        _starter(content, seed, 2, "learning", "苏禾"),
    ]
    lineup = [_default_lineup_entry(content, athlete) for athlete in roster]
    scouts = [make_candidate(content, seed, serial, 1) for serial in (4, 5, 6)]
    return {
        "version": SAVE_VERSION,
        "seed": int(seed),
        "coach_name": "新晋教练",
        "resources": {
            "funds": economy["starting_funds"],
            "tickets": economy["starting_tickets"],
        },
        "roster": roster,
        "lineup": lineup,
        "scouts": scouts,
        "next_serial": 7,
        "free_scout_refresh": 0,
        "cleared": [],
        "stage_stars": {},
        "claimed_milestones": [],
        "inventory": {"rackets": {}},
        "achievements_claimed": [],
        "club_stats": _default_club_stats(),
        "active_cup": None,
        "cup_counter": 0,
        "endless_floor": 1,
        "daily_cleared": [],
        "study": {},
        "repeat_clears": {},
        "attempts": {},
        "battle_counter": 0,
        "history": [],
        "request_log": [],
    }


def xp_needed(content: dict[str, Any], level: int) -> int:
    return 30 + (level - 1) * 16


def level_cap(content: dict[str, Any], athlete: dict[str, Any]) -> int:
    return content["_quality_map"][athlete["quality"]]["level_cap"]


def gain_xp(content: dict[str, Any], athlete: dict[str, Any], amount: int) -> dict[str, Any]:
    before_level = athlete["level"]
    before_points = athlete["attribute_points"]
    athlete["xp"] += max(0, int(amount))
    cap = level_cap(content, athlete)
    while athlete["level"] < cap and athlete["xp"] >= xp_needed(content, athlete["level"]):
        athlete["xp"] -= xp_needed(content, athlete["level"])
        athlete["level"] += 1
        athlete["attribute_points"] += content["economy"]["points_per_level"]
    if athlete["level"] >= cap:
        athlete["xp"] = min(athlete["xp"], xp_needed(content, cap))
    return {
        "athlete_id": athlete["id"],
        "levels": athlete["level"] - before_level,
        "points": athlete["attribute_points"] - before_points,
    }


def get_athlete(state: dict[str, Any], athlete_id: str) -> dict[str, Any]:
    for athlete in state["roster"]:
        if athlete["id"] == athlete_id:
            return athlete
    raise GameError("athlete_not_found", "找不到这名选手。", 404)


def current_chapter(state: dict[str, Any], content: dict[str, Any]) -> int:
    cleared = set(state["cleared"])
    for stage in content["stages"]:
        if stage["id"] not in cleared:
            return int(stage["chapter"])
    return max(int(stage["chapter"]) for stage in content["stages"])


def _spawn_candidate(state: dict[str, Any], content: dict[str, Any], serial: int) -> dict[str, Any]:
    chapter = current_chapter(state, content)
    return make_candidate(content, state["seed"], serial, chapter)


def refresh_scouts(state: dict[str, Any], content: dict[str, Any]) -> dict[str, Any]:
    used_free = state["free_scout_refresh"] > 0
    if used_free:
        state["free_scout_refresh"] -= 1
    else:
        cost = content["economy"]["refresh_cost"]
        if state["resources"]["funds"] < cost:
            raise GameError("insufficient_funds", f"经费不足，刷新球探需要 {cost} 经费。", 409)
        state["resources"]["funds"] -= cost
    scouts = []
    for _ in range(content["economy"]["scout_slots"]):
        serial = state["next_serial"]
        state["next_serial"] += 1
        scouts.append(_spawn_candidate(state, content, serial))
    state["scouts"] = scouts
    return {"used_free_refresh": used_free}


def recruit(state: dict[str, Any], content: dict[str, Any], slot: int, drop_id: str | None = None) -> dict[str, Any]:
    if not isinstance(slot, int) or not 0 <= slot < len(state["scouts"]):
        raise GameError("invalid_slot", "请选择有效的球探候选人。")
    candidate = state["scouts"][slot]
    economy = content["economy"]
    cost = int(candidate["recruit_cost"])
    if state["resources"]["tickets"] < 1:
        raise GameError("insufficient_tickets", "球探券不足，可以先参加训练关获取。", 409)
    if state["resources"]["funds"] < cost:
        raise GameError("insufficient_funds", f"招募需要 {cost} 经费。", 409)
    if len(state["roster"]) >= economy["roster_cap"]:
        if not drop_id:
            raise GameError("roster_full", "队伍已满，请先指定要移出的选手。", 409)
        get_athlete(state, drop_id)
        state["roster"] = [item for item in state["roster"] if item["id"] != drop_id]
        state["lineup"] = [item for item in state["lineup"] if item["athlete_id"] != drop_id]
    state["resources"]["tickets"] -= 1
    state["resources"]["funds"] -= cost
    athlete = {
        "id": f"athlete_{candidate['serial']}",
        "serial": candidate["serial"],
        "name": candidate["name"],
        "type": candidate["type"],
        "quality": candidate["quality"],
        "level": 1,
        "xp": 0,
        "attribute_points": 0,
        "attributes": dict(candidate["attributes"]),
        "base_attributes": dict(candidate["attributes"]),
        "trait": dict(candidate["trait"]),
        "equipment": {"racket": None, "tension": "medium"},
        "career": _default_career(),
    }
    if isinstance(candidate.get("affix"), dict):
        athlete["affix"] = dict(candidate["affix"])
    state["roster"].append(athlete)
    if len(state["lineup"]) < 3:
        used = {item["athlete_id"] for item in state["lineup"]}
        for member in state["roster"]:
            if len(state["lineup"]) >= 3:
                break
            if member["id"] not in used:
                state["lineup"].append(_default_lineup_entry(content, member))
                used.add(member["id"])
    serial = state["next_serial"]
    state["next_serial"] += 1
    state["scouts"][slot] = _spawn_candidate(state, content, serial)
    return {"athlete_id": athlete["id"], "cost": cost}


def allocate_attribute(
    state: dict[str, Any], content: dict[str, Any], athlete_id: str, attribute: str
) -> dict[str, Any]:
    athlete = get_athlete(state, athlete_id)
    if attribute not in content["_attributes"]:
        raise GameError("invalid_attribute", "没有这项属性。")
    if athlete["attribute_points"] <= 0:
        raise GameError("no_attribute_points", "没有可分配的属性点，先通过比赛提升等级。", 409)
    current = athlete["attributes"][attribute]
    if current >= 100:
        raise GameError("attribute_cap", "这项属性已经达到上限。", 409)
    athlete["attribute_points"] -= 1
    athlete["attributes"][attribute] += 1
    return {"athlete_id": athlete_id, "attribute": attribute, "value": current + 1}


def set_lineup(state: dict[str, Any], content: dict[str, Any], lineup: Any) -> None:
    state["lineup"] = _validated_lineup(state, content, lineup)


def stage_locked(state: dict[str, Any], content: dict[str, Any], stage_id: str) -> bool:
    stages = content["stages"]
    index = next((i for i, stage in enumerate(stages) if stage["id"] == stage_id), None)
    if index is None:
        raise GameError("stage_not_found", "找不到这个关卡。", 404)
    return index > 0 and stages[index - 1]["id"] not in state["cleared"]


def opponent_team(content: dict[str, Any], stage: dict[str, Any]) -> list[dict[str, Any]]:
    result = []
    stage_index = content["stages"].index(stage)
    stage_scale = 0.66 + stage_index * 0.017
    behavior_map = content.get("_behavior_affixes", {})
    for index, entry in enumerate(stage["opponents"]):
        archetype = content["archetypes"][entry["archetype"]]
        growth = max(0, int(entry["level"]) - 1) * 1.65
        attrs = {
            key: min(96, int(round((value + growth) * stage_scale)))
            for key, value in archetype["attributes"].items()
        }
        rng = _rng(f"opponent:{stage['id']}:{index}")
        type_key = archetype["type"]
        opp: dict[str, Any] = {
            "id": f"opponent_{index}",
            "name": entry["name"],
            "type": type_key,
            "quality": "fine",
            "level": int(entry["level"]),
            "attributes": attrs,
            "trait": _pick_trait(content, type_key, rng),
            "tactic": entry.get("tactic", archetype["tactic"]),
        }
        affix_key = entry.get("affix")
        if isinstance(affix_key, str) and affix_key in behavior_map:
            tpl = behavior_map[affix_key]
            opp["affix"] = {
                "key": tpl["key"],
                "name": tpl["name"],
                "category": "behavior",
                "description": tpl["description"],
            }
        if entry.get("instruction") in INSTRUCTIONS:
            opp["instruction"] = str(entry["instruction"])
        result.append(opp)
    return result


def _pair0(analytics: dict[str, Any], key: str, default: float = 0.0) -> float:
    val = analytics.get(key)
    if isinstance(val, (list, tuple)) and val:
        try:
            return float(val[0])
        except (TypeError, ValueError):
            return default
    return default


def evaluate_stage_stars(
    stage: dict[str, Any],
    lineup: list[dict[str, Any]],
    state: dict[str, Any],
    outcome: dict[str, Any],
) -> list[str]:
    """Evaluate which stage challenge star IDs were satisfied in this battle."""
    if not outcome.get("won"):
        return []
    challenges = stage.get("challenges") or []
    games = [g for g in (outcome.get("games") or []) if isinstance(g, dict)]
    team_score = outcome.get("team_score") or [0, 0]
    earned: list[str] = []
    for ch in challenges:
        cid = str(ch.get("id", ""))
        ctype = str(ch.get("type", ""))
        val = ch.get("value")
        ok = False
        if ctype == "win":
            ok = True
        elif ctype == "sweep":
            ok = len(team_score) >= 2 and int(team_score[0]) == 2 and int(team_score[1]) == 0
        elif ctype == "no_legend":
            ok = all(
                get_athlete(state, item["athlete_id"]).get("quality") != "legend"
                for item in lineup
            )
        elif ctype == "manual_plan":
            ok = all(
                item.get("serve_plan", "auto") != "auto" and item.get("receive_plan", "auto") != "auto"
                for item in lineup
            )
        elif ctype == "max_avg_ue":
            if games:
                total_ue = sum(
                    _pair0(g.get("analytics") or {}, "ue_out") + _pair0(g.get("analytics") or {}, "ue_net")
                    for g in games
                )
                ok = (total_ue / len(games)) <= float(val or 0)
        elif ctype == "min_stamina":
            if games:
                mins = [_pair0(g.get("analytics") or {}, "min_stamina", 100.0) for g in games]
                ok = min(mins) >= float(val or 0)
        elif ctype == "min_smash_kmh":
            ok = any(
                _pair0(g.get("analytics") or {}, "smash_max_kmh", 0.0) >= float(val or 0)
                for g in games
            )
        elif ctype == "min_streak":
            ok = any(
                _pair0(g.get("analytics") or {}, "max_streak", 0.0) >= float(val or 0)
                for g in games
            )
        elif ctype == "min_long_rally_wr":
            for g in games:
                an = g.get("analytics") or {}
                lr_wr = an.get("long_rally_win_rate")
                buckets = an.get("rally_buckets") or {}
                if int(buckets.get("long", 0) or 0) > 0 and lr_wr is not None and float(lr_wr) >= float(val or 0):
                    ok = True
                    break
        elif ctype == "crunch_win":
            for g in games:
                score = g.get("score") or [0, 0]
                if g.get("player_won") and len(score) >= 2 and max(int(score[0]), int(score[1])) >= 18 and min(int(score[0]), int(score[1])) >= 18:
                    ok = True
                    break
                an = g.get("analytics") or {}
                if g.get("player_won") and _pair0(an, "crunch_wins", 0.0) >= 1.0:
                    ok = True
                    break
        if ok and cid:
            earned.append(cid)
    return earned


def record_match_stats(
    state: dict[str, Any],
    games: list[dict[str, Any]],
    *,
    won: bool,
    team_score: list[int],
    stage_id: str | None = None,
    lineup: list[dict[str, Any]] | None = None,
) -> None:
    """Update athlete career totals and club aggregate records after a formal match."""
    stats = state.setdefault("club_stats", _default_club_stats())
    tactic_wins = stats.setdefault("tactic_wins", {"attack": 0, "control": 0, "counter": 0})
    if won and len(team_score) >= 2 and int(team_score[0]) == 2 and int(team_score[1]) == 0:
        stats["sweeps"] = int(stats.get("sweeps", 0)) + 1
    if won and stage_id == "c4_05" and lineup:
        if all(get_athlete(state, item["athlete_id"]).get("quality") != "legend" for item in lineup):
            stats["no_legend_c4_05"] = int(stats.get("no_legend_c4_05", 0)) + 1

    roster_map = {a["id"]: a for a in state.get("roster", [])}
    for game in games:
        if not isinstance(game, dict):
            continue
        an = game.get("analytics") if isinstance(game.get("analytics"), dict) else {}
        p_won = bool(game.get("player_won"))
        score = game.get("score") if isinstance(game.get("score"), list) and len(game.get("score")) >= 2 else [0, 0]
        smash_kmh = _pair0(an, "smash_max_kmh", 0.0)
        streak = int(_pair0(an, "max_streak", 0.0))
        ue_total = _pair0(an, "ue_out", 0.0) + _pair0(an, "ue_net", 0.0)
        crunch_pts = _pair0(an, "crunch_wins", 0.0)

        if smash_kmh > float(stats.get("max_smash_kmh", 0.0)):
            stats["max_smash_kmh"] = round(smash_kmh, 1)
        if streak > int(stats.get("best_streak", 0)):
            stats["best_streak"] = streak
        if p_won:
            if ue_total <= 4.0 and an:
                stats["low_ue_wins"] = int(stats.get("low_ue_wins", 0)) + 1
            tactic = str(game.get("player_tactic") or "")
            if tactic in tactic_wins:
                tactic_wins[tactic] = int(tactic_wins.get(tactic, 0)) + 1

        pid = game.get("player_id")
        athlete = roster_map.get(pid) if isinstance(pid, str) else None
        if athlete is not None:
            career = athlete.setdefault("career", _default_career())
            career["matches"] = int(career.get("matches", 0)) + 1
            if p_won:
                career["wins"] = int(career.get("wins", 0)) + 1
            career["points_for"] = int(career.get("points_for", 0)) + int(score[0])
            career["points_against"] = int(career.get("points_against", 0)) + int(score[1])
            if smash_kmh > float(career.get("max_smash_kmh", 0.0)):
                career["max_smash_kmh"] = round(smash_kmh, 1)
            if streak > int(career.get("best_streak", 0)):
                career["best_streak"] = streak
            if p_won and (crunch_pts >= 1.0 or (int(score[0]) >= 18 and int(score[1]) >= 18)):
                career["crunch_wins"] = int(career.get("crunch_wins", 0)) + 1


def apply_battle_result(
    state: dict[str, Any], content: dict[str, Any], stage: dict[str, Any], outcome: dict[str, Any]
) -> dict[str, Any]:
    won = bool(outcome["won"])
    was_cleared = stage["id"] in state["cleared"]
    first_clear = won and not was_cleared
    resources = state["resources"]
    if first_clear:
        reward = stage["first_reward"]
        xp = int(stage["xp"])
        state["cleared"].append(stage["id"])
        state["free_scout_refresh"] += 1
    elif won:
        reward = stage["repeat_reward"]
        xp = int(reward.get("xp", stage["xp"] // 2))
    else:
        reward = {
            "funds": max(8, int(stage["repeat_reward"]["funds"]) // 2),
            "tickets": 0,
        }
        xp = max(8, int(stage["xp"]) // 2)
    funds = int(reward.get("funds", 0))
    tickets = int(reward.get("tickets", 0))
    resources["funds"] += funds
    resources["tickets"] += tickets

    participant_ids = [item["athlete_id"] for item in state["lineup"]]
    growth = []
    for athlete_id in participant_ids:
        athlete = get_athlete(state, athlete_id)
        growth.append({**gain_xp(content, athlete, xp), "xp": xp})

    has_learner = any(get_athlete(state, athlete_id)["type"] == "learning" for athlete_id in participant_ids)
    old_study = int(state["study"].get(stage["id"], 0))
    new_study = 0 if won else min(2, old_study + len(outcome["games"])) if has_learner else old_study
    if won:
        state["study"].pop(stage["id"], None)
    elif has_learner:
        state["study"][stage["id"]] = new_study

    if won and was_cleared:
        repeat_clears = state.setdefault("repeat_clears", {})
        repeat_clears[stage["id"]] = int(repeat_clears.get(stage["id"], 0)) + 1
    state["attempts"][stage["id"]] = int(state["attempts"].get(stage["id"], 0)) + 1

    # Stage star challenges (cumulative, claimable via chapter milestones)
    stars_map = state.setdefault("stage_stars", {})
    prev_stars = list(stars_map.get(stage["id"], []))
    earned_now = evaluate_stage_stars(stage, state["lineup"], state, outcome)
    new_stars = [s for s in earned_now if s not in prev_stars]
    if new_stars:
        stars_map[stage["id"]] = prev_stars + new_stars

    # Career & club statistics
    record_match_stats(
        state,
        outcome.get("games", []),
        won=won,
        team_score=list(outcome.get("team_score", [0, 0])),
        stage_id=stage["id"],
        lineup=state["lineup"],
    )

    entry = {
        "id": outcome["battle_id"],
        "stage_id": stage["id"],
        "won": won,
        "team_score": list(outcome.get("team_score", [0, 0])),
        "lineup": deepcopy(state["lineup"]),
        "games": outcome["games"],
        "replay_ids": outcome["replay_ids"],
        "counter": state["battle_counter"],
    }
    state["battle_counter"] += 1
    state["history"].insert(0, entry)
    state["history"] = state["history"][:20]
    return {
        "won": won,
        "first_clear": first_clear,
        "rewards": {"funds": funds, "tickets": tickets, "xp": xp},
        "growth": growth,
        "study": new_study,
        "earned_stars": earned_now,
        "new_stars": new_stars,
    }


def record_friendly_match(
    state: dict[str, Any],
    outcome: dict[str, Any],
    athlete_id: str,
    opponent_id: str,
) -> dict[str, Any]:
    entry = {
        "id": outcome["battle_id"],
        "kind": "friendly",
        "stage_id": None,
        "athlete_id": athlete_id,
        "opponent_id": opponent_id,
        "won": outcome["won"],
        "team_score": list(outcome.get("team_score", [0, 0])),
        "games": outcome["games"],
        "replay_ids": outcome["replay_ids"],
        "counter": state["battle_counter"],
    }
    state["battle_counter"] += 1
    state["history"].insert(0, entry)
    state["history"] = state["history"][:20]
    return {
        "won": outcome["won"],
        "athlete_id": athlete_id,
        "opponent_id": opponent_id,
        "battle": outcome,
    }


# ======================================================================
# Phase 1 & Phase 2 Pure Rules: Milestones, Equipment, Training Camp, Achievements
# ======================================================================


def chapter_star_counts(state: dict[str, Any], content: dict[str, Any]) -> dict[int, int]:
    stars_map = state.get("stage_stars") or {}
    counts: dict[int, int] = {}
    for stage in content["stages"]:
        ch = int(stage["chapter"])
        counts[ch] = counts.get(ch, 0) + len(stars_map.get(stage["id"], []))
    return counts


def grant_racket(state: dict[str, Any], content: dict[str, Any], racket_key: str) -> bool:
    racket = content["_rackets"].get(racket_key)
    if not racket:
        return False
    inv = state.setdefault("inventory", {"rackets": {}})
    rackets = inv.setdefault("rackets", {})
    owned = int(rackets.get(racket_key, 0))
    if racket.get("unique") and owned >= 1:
        return False
    rackets[racket_key] = owned + 1
    return True


def claim_chapter_milestone(
    state: dict[str, Any], content: dict[str, Any], milestone_id: str
) -> dict[str, Any]:
    milestone = content["_milestones"].get(milestone_id)
    if milestone is None:
        raise GameError("milestone_not_found", "找不到这个章节星级奖励。", 404)
    claimed = state.setdefault("claimed_milestones", [])
    if milestone_id in claimed:
        raise GameError("milestone_claimed", "该章节星级奖励已经领取过了。", 409)
    ch = int(milestone["chapter"])
    have_stars = chapter_star_counts(state, content).get(ch, 0)
    need_stars = int(milestone["stars"])
    if have_stars < need_stars:
        raise GameError("insufficient_stars", f"第 {ch} 章星数不足（当前 {have_stars}/{need_stars}）。", 409)
    rewards = milestone.get("rewards") or {}
    funds = int(rewards.get("funds", 0))
    tickets = int(rewards.get("tickets", 0))
    free_refresh = int(rewards.get("free_refresh", 0))
    state["resources"]["funds"] += funds
    state["resources"]["tickets"] += tickets
    state["free_scout_refresh"] = int(state.get("free_scout_refresh", 0)) + free_refresh
    racket_key = rewards.get("racket")
    granted_racket = None
    if isinstance(racket_key, str) and racket_key:
        if grant_racket(state, content, racket_key):
            granted_racket = racket_key
        else:
            # Already owns unique racket: convert to bonus funds
            state["resources"]["funds"] += 200
            funds += 200
    claimed.append(milestone_id)
    return {
        "milestone_id": milestone_id,
        "rewards": {
            "funds": funds,
            "tickets": tickets,
            "free_refresh": free_refresh,
            "racket": granted_racket,
        },
    }


def _equipped_racket_count(state: dict[str, Any], racket_key: str, *, exclude_id: str | None = None) -> int:
    count = 0
    for athlete in state.get("roster", []):
        if exclude_id and athlete.get("id") == exclude_id:
            continue
        eq = athlete.get("equipment")
        if isinstance(eq, dict) and eq.get("racket") == racket_key:
            count += 1
    return count


def buy_equipment(state: dict[str, Any], content: dict[str, Any], racket_key: str) -> dict[str, Any]:
    racket = content["_rackets"].get(racket_key)
    if racket is None:
        raise GameError("racket_not_found", "找不到这把球拍。", 404)
    unlock_ch = int(racket.get("unlock_chapter", 1))
    cur_ch = current_chapter(state, content)
    if cur_ch < unlock_ch:
        raise GameError("racket_locked", f"需推进至第 {unlock_ch} 章才能解锁购买该球拍。", 409)
    inv = state.setdefault("inventory", {"rackets": {}})
    rackets = inv.setdefault("rackets", {})
    owned = int(rackets.get(racket_key, 0))
    if racket.get("unique") and owned >= 1:
        raise GameError("racket_unique_owned", "这把限定球拍全队仅限持有 1 把，你已经拥有了。", 409)
    cost = int(racket.get("cost", 0))
    if state["resources"]["funds"] < cost:
        raise GameError("insufficient_funds", f"经费不足，购买 {racket['name']} 需要 {cost} 经费。", 409)
    state["resources"]["funds"] -= cost
    rackets[racket_key] = owned + 1
    return {"racket": racket_key, "owned": rackets[racket_key], "cost": cost}


def equip_athlete(
    state: dict[str, Any],
    content: dict[str, Any],
    athlete_id: str,
    racket_key: str | None = None,
    tension: str | None = None,
) -> dict[str, Any]:
    athlete = get_athlete(state, athlete_id)
    eq = athlete.setdefault("equipment", {"racket": None, "tension": "medium"})
    if racket_key is not None:
        clean_racket = str(racket_key).strip() or None
        if clean_racket is not None:
            if clean_racket not in content["_rackets"]:
                raise GameError("racket_not_found", "找不到这把球拍。", 404)
            owned = int((state.get("inventory") or {}).get("rackets", {}).get(clean_racket, 0))
            in_use = _equipped_racket_count(state, clean_racket, exclude_id=athlete_id)
            if in_use >= owned:
                raise GameError("racket_unavailable", "该球拍暂无空闲库存，请先购买或从其他选手处卸下。", 409)
        eq["racket"] = clean_racket
    if tension is not None:
        t_key = str(tension).strip()
        if t_key not in content["_tensions"]:
            raise GameError("invalid_tension", "请选择有效的穿线磅数。")
        eq["tension"] = t_key
    return {"athlete_id": athlete_id, "equipment": dict(eq)}


def _derive_base_attributes(content: dict[str, Any], athlete: dict[str, Any]) -> dict[str, int]:
    base = athlete.get("base_attributes")
    if isinstance(base, dict) and set(base) == set(content["_attributes"]):
        return {k: int(v) for k, v in base.items()}
    # Legacy athlete fallback: conserve sum(attributes) + attribute_points exactly.
    attrs = {k: int(v) for k, v in athlete["attributes"].items()}
    earned_total = max(0, (int(athlete.get("level", 1)) - 1) * int(content["economy"]["points_per_level"]))
    spent = max(0, earned_total - int(athlete.get("attribute_points", 0)))
    if spent == 0:
        return attrs
    derived = dict(attrs)
    remaining = spent
    # Proportionally peel back highest attributes down to floor 12 to preserve conservation.
    while remaining > 0:
        cand = max(derived, key=lambda k: derived[k])
        if derived[cand] <= 12:
            break
        derived[cand] -= 1
        remaining -= 1
    return derived


def respec_athlete(state: dict[str, Any], content: dict[str, Any], athlete_id: str) -> dict[str, Any]:
    athlete = get_athlete(state, athlete_id)
    base = _derive_base_attributes(content, athlete)
    attrs = athlete["attributes"]
    refund = sum(max(0, int(attrs[k]) - int(base[k])) for k in attrs)
    if refund <= 0:
        raise GameError("nothing_to_respec", "该选手尚未分配可重塑的自由属性点。", 409)
    cost = int((content.get("training_costs") or {}).get("respec_funds", 80))
    if state["resources"]["funds"] < cost:
        raise GameError("insufficient_funds", f"经费不足，属性重塑需要 {cost} 经费。", 409)
    state["resources"]["funds"] -= cost
    athlete["base_attributes"] = dict(base)
    for k in attrs:
        delta = max(0, int(attrs[k]) - int(base[k]))
        attrs[k] = int(attrs[k]) - delta
    athlete["attribute_points"] = int(athlete["attribute_points"]) + refund
    return {
        "athlete_id": athlete_id,
        "refunded_points": refund,
        "cost": cost,
        "attribute_points": athlete["attribute_points"],
    }


def _make_behavior_affix(content: dict[str, Any], affix_key: str) -> dict[str, Any]:
    tpl = content["_behavior_affixes"].get(affix_key)
    if tpl is None:
        raise GameError("invalid_affix", "请选择有效的行为词条。")
    return {
        "key": tpl["key"],
        "name": tpl["name"],
        "category": "behavior",
        "description": tpl["description"],
    }


def retrain_affix(
    state: dict[str, Any],
    content: dict[str, Any],
    athlete_id: str,
    affix_key: str,
    slot: str = "primary",
) -> dict[str, Any]:
    athlete = get_athlete(state, athlete_id)
    if slot not in ("primary", "secondary"):
        raise GameError("invalid_slot", "请选择主词条或副词条槽位。")
    if slot == "secondary" and not isinstance(athlete.get("secondary_affix"), dict):
        raise GameError("secondary_locked", "该选手尚未解锁第二行为词条槽。", 409)
    new_affix = _make_behavior_affix(content, affix_key)
    cur_primary = (athlete.get("affix") or {}).get("key") if isinstance(athlete.get("affix"), dict) else None
    cur_secondary = (
        (athlete.get("secondary_affix") or {}).get("key")
        if isinstance(athlete.get("secondary_affix"), dict)
        else None
    )
    if slot == "primary" and affix_key == cur_primary:
        raise GameError("same_affix", "该选手已经装备了这个行为词条。", 409)
    if slot == "secondary" and affix_key == cur_secondary:
        raise GameError("same_affix", "该选手副词条槽已经装备了这个行为词条。", 409)
    if (slot == "primary" and affix_key == cur_secondary) or (slot == "secondary" and affix_key == cur_primary):
        raise GameError("duplicate_affix", "主词条与副词条不能重复。", 409)
    cost = int((content.get("training_costs") or {}).get("retrain_affix_funds", 120))
    if state["resources"]["funds"] < cost:
        raise GameError("insufficient_funds", f"经费不足，词条研习需要 {cost} 经费。", 409)
    state["resources"]["funds"] -= cost
    if slot == "primary":
        athlete["affix"] = new_affix
    else:
        athlete["secondary_affix"] = new_affix
    return {"athlete_id": athlete_id, "slot": slot, "affix": new_affix, "cost": cost}


def unlock_secondary_affix(
    state: dict[str, Any], content: dict[str, Any], athlete_id: str, affix_key: str
) -> dict[str, Any]:
    athlete = get_athlete(state, athlete_id)
    if isinstance(athlete.get("secondary_affix"), dict):
        raise GameError("secondary_already_unlocked", "该选手已经解锁了第二行为词条槽。", 409)
    costs = content.get("training_costs") or {}
    min_lv = int(costs.get("secondary_affix_min_level", 8))
    min_wins = int(costs.get("secondary_affix_min_wins", 3))
    career_wins = int((athlete.get("career") or {}).get("wins", 0))
    if int(athlete.get("level", 1)) < min_lv or career_wins < min_wins:
        raise GameError(
            "unlock_condition_not_met",
            f"需要选手达到 Lv.{min_lv} 且正式赛胜场 ≥ {min_wins}（当前 Lv.{athlete.get('level', 1)}，{career_wins} 胜）。",
            409,
        )
    new_affix = _make_behavior_affix(content, affix_key)
    cur_primary = (athlete.get("affix") or {}).get("key") if isinstance(athlete.get("affix"), dict) else None
    if affix_key == cur_primary:
        raise GameError("duplicate_affix", "第二词条不能与主行为词条重复。", 409)
    cost = int(costs.get("secondary_affix_funds", 280))
    if state["resources"]["funds"] < cost:
        raise GameError("insufficient_funds", f"经费不足，解锁第二行为词条槽需要 {cost} 经费。", 409)
    state["resources"]["funds"] -= cost
    athlete["secondary_affix"] = new_affix
    return {"athlete_id": athlete_id, "secondary_affix": new_affix, "cost": cost}


def camp_train_athlete(state: dict[str, Any], content: dict[str, Any], athlete_id: str) -> dict[str, Any]:
    athlete = get_athlete(state, athlete_id)
    cap = level_cap(content, athlete)
    if int(athlete.get("level", 1)) >= cap:
        raise GameError("level_cap_reached", f"该选手已达到当前品质等级上限 Lv.{cap}。", 409)
    costs = content.get("training_costs") or {}
    cost = int(costs.get("camp_xp_funds", 90))
    xp_gain = int(costs.get("camp_xp_amount", 60))
    if state["resources"]["funds"] < cost:
        raise GameError("insufficient_funds", f"经费不足，封闭集训需要 {cost} 经费。", 409)
    state["resources"]["funds"] -= cost
    growth = gain_xp(content, athlete, xp_gain)
    return {**growth, "xp": xp_gain, "cost": cost}


def _achievement_metric_value(state: dict[str, Any], metric: str) -> float:
    stats = state.get("club_stats") or {}
    if metric == "cleared_count":
        return float(len(state.get("cleared") or []))
    if metric == "sweeps":
        return float(stats.get("sweeps", 0))
    if metric == "total_stars":
        return float(sum(len(v) for v in (state.get("stage_stars") or {}).values()))
    if metric == "roster_count":
        return float(len(state.get("roster") or []))
    if metric == "rackets_owned":
        rackets = (state.get("inventory") or {}).get("rackets") or {}
        return float(sum(int(v) for v in rackets.values()))
    if metric == "dual_affix_count":
        return float(sum(1 for a in (state.get("roster") or []) if isinstance(a.get("secondary_affix"), dict)))
    if metric == "max_smash_kmh":
        return float(stats.get("max_smash_kmh", 0.0))
    if metric == "low_ue_wins":
        return float(stats.get("low_ue_wins", 0))
    if metric == "best_streak":
        return float(stats.get("best_streak", 0))
    if metric == "tactics_min_wins":
        tw = stats.get("tactic_wins") or {}
        return float(min(int(tw.get("attack", 0)), int(tw.get("control", 0)), int(tw.get("counter", 0))))
    if metric == "cup_titles":
        return float(stats.get("cup_titles", 0))
    if metric == "endless_best_floor":
        return float(stats.get("endless_best_floor", 0))
    if metric == "no_legend_c4_05":
        return float(stats.get("no_legend_c4_05", 0))
    return 0.0


def achievement_progress(state: dict[str, Any], content: dict[str, Any]) -> list[dict[str, Any]]:
    claimed = set(state.get("achievements_claimed") or [])
    items: list[dict[str, Any]] = []
    for ach in content.get("achievements", []):
        cur = _achievement_metric_value(state, str(ach.get("metric", "")))
        target = float(ach.get("target", 1))
        items.append(
            {
                "id": ach["id"],
                "title": ach["title"],
                "description": ach["description"],
                "current": round(cur, 1) if isinstance(cur, float) and cur % 1 else int(cur),
                "target": int(target) if target % 1 == 0 else target,
                "unlocked": cur >= target,
                "claimed": ach["id"] in claimed,
                "rewards": dict(ach.get("rewards") or {}),
            }
        )
    return items


def claim_achievement(state: dict[str, Any], content: dict[str, Any], achievement_id: str) -> dict[str, Any]:
    ach = content["_achievements"].get(achievement_id)
    if ach is None:
        raise GameError("achievement_not_found", "找不到这项俱乐部荣誉。", 404)
    claimed = state.setdefault("achievements_claimed", [])
    if achievement_id in claimed:
        raise GameError("achievement_claimed", "这项荣誉奖励已经领取过了。", 409)
    cur = _achievement_metric_value(state, str(ach.get("metric", "")))
    if cur < float(ach.get("target", 1)):
        raise GameError("achievement_locked", "尚未达成这项俱乐部荣誉条件。", 409)
    rewards = ach.get("rewards") or {}
    funds = int(rewards.get("funds", 0))
    tickets = int(rewards.get("tickets", 0))
    state["resources"]["funds"] += funds
    state["resources"]["tickets"] += tickets
    claimed.append(achievement_id)
    return {"achievement_id": achievement_id, "rewards": {"funds": funds, "tickets": tickets}}


def export_save_content(state: dict[str, Any]) -> bytes:
    payload = (json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return payload


def _validate_affix(content: dict[str, Any], affix: Any) -> dict[str, Any]:
    if not isinstance(affix, dict):
        raise GameError("invalid_save", "存档中的选手词条数据无效。", 409)
    if (
        not isinstance(affix.get("name"), str)
        or not affix["name"].strip()
        or not isinstance(affix.get("description"), str)
    ):
        raise GameError("invalid_save", "存档中的选手词条说明无效。", 409)
    if affix.get("category") == "behavior":
        if not isinstance(affix.get("key"), str) or not affix["key"] or affix["key"] in content["_attributes"]:
            raise GameError("invalid_save", "存档中的行为词条键无效。", 409)
        return {
            "key": affix["key"],
            "name": affix["name"],
            "category": "behavior",
            "description": affix["description"],
        }
    if affix.get("attribute") not in content["_attributes"]:
        raise GameError("invalid_save", "存档中的选手词条属性无效。", 409)
    value = affix.get("value")
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 10:
        raise GameError("invalid_save", "存档中的选手词条数值无效。", 409)
    return affix


def validate_save(content: dict[str, Any], value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise GameError("invalid_save", "导入文件不是有效的游戏存档。")
    required = {
        "version", "seed", "coach_name", "resources", "roster", "lineup", "scouts",
        "next_serial", "free_scout_refresh", "cleared", "study", "attempts",
        "battle_counter", "history", "request_log",
    }
    missing = sorted(required - set(value))
    if missing:
        raise GameError("invalid_save", f"存档缺少字段：{', '.join(missing)}", 409)
    if value["version"] != SAVE_VERSION:
        raise GameError("unsupported_save_version", "这个存档版本暂不受支持。", 409)
    state = deepcopy(value)
    resources = state["resources"]
    if not isinstance(resources, dict) or any(
        not isinstance(resources.get(key), int) or resources.get(key, -1) < 0
        for key in ("funds", "tickets")
    ):
        raise GameError("invalid_save", "存档中的资源数据无效。", 409)
    if not isinstance(state["roster"], list) or not state["roster"]:
        raise GameError("invalid_save", "存档中没有有效选手。", 409)
    if len(state["roster"]) > content["economy"]["roster_cap"]:
        raise GameError("invalid_save", "存档阵容超过人数上限。", 409)
    ids = set()
    for athlete in state["roster"]:
        if not isinstance(athlete, dict) or not isinstance(athlete.get("id"), str):
            raise GameError("invalid_save", "存档中的选手数据无效。", 409)
        if athlete["id"] in ids:
            raise GameError("invalid_save", "存档中存在重复选手。", 409)
        ids.add(athlete["id"])
        if athlete.get("type") not in content["_types"] or athlete.get("quality") not in content["_quality_map"]:
            raise GameError("invalid_save", "存档中的选手类型或品质无效。", 409)
        attrs = athlete.get("attributes")
        if not isinstance(attrs, dict) or set(attrs) != set(content["_attributes"]):
            raise GameError("invalid_save", "存档中的属性数据无效。", 409)
        if any(not isinstance(v, int) or not 0 <= v <= 100 for v in attrs.values()):
            raise GameError("invalid_save", "存档中的属性值越界。", 409)
        if athlete.get("affix") is not None:
            athlete["affix"] = _validate_affix(content, athlete["affix"])
        if athlete.get("secondary_affix") is not None:
            athlete["secondary_affix"] = _validate_affix(content, athlete["secondary_affix"])
        if athlete.get("equipment") is not None:
            eq = athlete["equipment"]
            if not isinstance(eq, dict):
                raise GameError("invalid_save", "存档中的选手装备数据无效。", 409)
            r_key = eq.get("racket")
            if r_key is not None and r_key != "" and r_key not in content["_rackets"]:
                raise GameError("invalid_save", "存档中包含未知球拍。", 409)
            t_key = eq.get("tension", "medium")
            if t_key not in content["_tensions"]:
                raise GameError("invalid_save", "存档中包含未知穿线磅数。", 409)
    stage_ids = set(content["_stages"])
    if any(stage_id not in stage_ids for stage_id in state["cleared"]):
        raise GameError("invalid_save", "存档包含未知关卡。", 409)
    if any(not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 2 for v in state["study"].values()):
        raise GameError("invalid_save", "存档中的研究数据无效（上限 2 层）。", 409)
    repeat_clears = state.setdefault("repeat_clears", {})
    if (
        not isinstance(repeat_clears, dict)
        or any(key not in stage_ids for key in repeat_clears)
        or any(not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in repeat_clears.values())
    ):
        raise GameError("invalid_save", "存档中的重复通关计数无效。", 409)
    # Backward-compatible optional containers
    stage_stars = state.setdefault("stage_stars", {})
    if not isinstance(stage_stars, dict) or any(k not in stage_ids or not isinstance(v, list) for k, v in stage_stars.items()):
        raise GameError("invalid_save", "存档中的星级挑战数据无效。", 409)
    if not isinstance(state.setdefault("claimed_milestones", []), list):
        raise GameError("invalid_save", "存档中的章节里程碑数据无效。", 409)
    inv = state.setdefault("inventory", {"rackets": {}})
    if not isinstance(inv, dict) or not isinstance(inv.setdefault("rackets", {}), dict):
        raise GameError("invalid_save", "存档中的装备仓库数据无效。", 409)
    if not isinstance(state.setdefault("achievements_claimed", []), list):
        raise GameError("invalid_save", "存档中的荣誉成就数据无效。", 409)
    if not isinstance(state.setdefault("club_stats", _default_club_stats()), dict):
        raise GameError("invalid_save", "存档中的俱乐部统计数据无效。", 409)
    state.setdefault("active_cup", None)
    state.setdefault("cup_counter", 0)
    state.setdefault("endless_floor", 1)
    if not isinstance(state.setdefault("daily_cleared", []), list):
        raise GameError("invalid_save", "存档中的每日挑战记录无效。", 409)
    try:
        state["lineup"] = _validated_lineup(state, content, state["lineup"])
    except GameError as exc:
        raise GameError("invalid_save", f"存档出场阵容无效：{exc.message}", 409) from exc
    return state
