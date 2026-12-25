"""Comprehensive tests for Phase 1-3 gameplay expansion:
- Phase 1: Stage stars, chapter milestones, coach bench substitution, stage modifiers (Bo3 / early_crunch)
- Phase 2: Equipment workshop & trade-offs, training camp (respec/affix/dual-affix/camp XP), career & achievements, legacy save compatibility
- Phase 3: Grand Prix Cup (roster rotation & Roguelite buffs), Endless Tour, Daily Puzzle, Tactical Lab A/B comparison
"""

from __future__ import annotations

from copy import deepcopy
import itertools
import json

import pytest

from backend.game import cup, rules
from backend.game.battle import AthleteCapability, BattleAdapter, make_athlete_bot
from backend.game.rules import GameError
from backend.game.service import GameService
from backend.sdk import Observation, PlayerObs, ShuttleObs


def _synthetic_analytics(*, ue=3, smash_kmh=240.0, streak=5, min_stam=45.0, long_wr=0.65, crunch=1):
    return {
        "winners": [10, 6],
        "ue_out": [ue // 2, 5],
        "ue_net": [ue - ue // 2, 4],
        "serve_faults": [0, 1],
        "smash_count": [6, 3],
        "smash_max_kmh": [smash_kmh, 210.0],
        "mishit_count": [1, 2],
        "total_shots": [90, 88],
        "avg_rally_shots": 6.2,
        "rally_buckets": {"short": 8, "mid": 12, "long": 4},
        "long_rally_win_rate": long_wr,
        "max_streak": [streak, 2],
        "crunch_wins": [crunch, 0],
        "min_stamina": [min_stam, 30.0],
        "first_fatigue_t": None,
        "low_stamina_errors": [0, 2],
        "shot_mix": [{}, {}],
        "rally_count": 24,
        "duration_s": 120.0,
        "score": [21, 16],
        "winner": 0,
        "total_points": 37,
        "avg_hit_speed_kmh": [140.0, 130.0],
    }


class StubBattle:
    """Deterministic stub battle adapter supporting simulate_rubber & simulate."""

    def __init__(self, wins=None, analytics=None):
        self.wins = list(wins) if wins is not None else [True, True, True]
        self.analytics = analytics or _synthetic_analytics()
        self.calls: list[dict] = []

    def simulate_rubber(self, stage, game_index, player, opponent, study, scenario_seed):
        idx = len(self.calls)
        won = self.wins[min(game_index, len(self.wins) - 1)]
        self.calls.append(
            {
                "stage_id": stage["id"],
                "modifier": stage.get("modifier", ""),
                "game_index": game_index,
                "player": deepcopy(player),
                "opponent": deepcopy(opponent),
                "study": study,
                "seed": scenario_seed,
            }
        )
        score = [21, 18] if won else [18, 21]
        rid = f"{idx + 1:064x}"
        game = {
            "game": game_index + 1,
            "player_id": player["id"],
            "opponent_id": opponent["id"],
            "player_name": player["name"],
            "opponent_name": opponent["name"],
            "player_tactic": player.get("tactic", "control"),
            "opponent_tactic": opponent.get("tactic", "control"),
            "serve_plan": player.get("serve_plan", "auto"),
            "receive_plan": player.get("receive_plan", "auto"),
            "instruction": player.get("instruction", "balanced"),
            "player_won": won,
            "score": score,
            "replay_id": rid,
            "seed": scenario_seed,
            "analytics": deepcopy(self.analytics),
            "diagnoses": [{"code": "ok", "severity": "info", "title": "发挥稳定", "detail": "继续保持。"}],
        }
        if stage.get("modifier") == "decider_bo3" and game_index == 2:
            game["best_of"] = 3
            game["game_sets"] = [2, 1] if won else [1, 2]
            game["set_scores"] = [[21, 18], [17, 21], score]
        return {"game": game, "replay": {"schema_version": 1, "meta": {"winner": 0 if won else 1}, "events": [], "frames": []}}

    def simulate(self, stage, player_team, opponents, study, battle_token):
        games = []
        rids = []
        wins = [0, 0]
        for gi in range(3):
            one = self.simulate_rubber(stage, gi, player_team[gi], opponents[gi], study, 100 + gi)
            g = one["game"]
            games.append(g)
            rids.append(g["replay_id"])
            wins[0 if g["player_won"] else 1] += 1
            if wins[0] == 2 or wins[1] == 2:
                break
        return {
            "battle_id": battle_token,
            "won": wins[0] > wins[1],
            "team_score": wins,
            "games": games,
            "replay_ids": rids,
        }


def _env(tmp_path, wins=None, analytics=None):
    service = GameService(tmp_path / "data")
    fake = StubBattle(wins=wins, analytics=analytics)
    service.battle = fake
    ids = itertools.count(1)

    def run(cmd_type, payload=None):
        return service.execute({"id": f"req_{next(ids):06d}", "type": cmd_type, "payload": payload or {}})

    initial = run("new_game", {"seed": 2026})["state"]
    return service, fake, run, initial


def _make_obs(my_score=15, opp_score=15, shuttle_y=2.1, shuttle_z=2.0):
    return Observation(
        time=1.0,
        dt=1 / 60,
        phase="RALLY",
        is_my_serve=False,
        service_court="right",
        my_score=my_score,
        opp_score=opp_score,
        my_games=0,
        opp_games=0,
        rally_shots=3,
        me=PlayerObs(0.0, 2.2, 0.0, 0.0, 3.14, 80.0, 0, 0.0),
        opponent=PlayerObs(0.2, -3.5, 0.0, 0.0, 0.0, 80.0, 0, 0.0),
        shuttle=ShuttleObs(0.0, shuttle_y, shuttle_z, 0.0, -1.0, 4.0),
        can_hit=True,
    )


# ----------------------------------------------------------------------
# Phase 1 Tests: Stars, Milestones, Bench Substitution, Stage Modifiers
# ----------------------------------------------------------------------


def test_phase1_stage_stars_and_chapter_milestones(tmp_path):
    service, fake, run, initial = _env(tmp_path, wins=[True, True])
    # Clear c1_01 and c1_02 with 2:0 sweep and good analytics -> 3 stars each = 6 stars in Chapter 1
    r1 = run("play_stage", {"stage_id": "c1_01"})
    assert len(r1["result"]["earned_stars"]) == 3
    assert set(r1["state"]["stage_stars"]["c1_01"]) == {"win", "sweep", "streak"}

    r2 = run("play_stage", {"stage_id": "c1_02"})
    assert len(r2["state"]["stage_stars"]["c1_02"]) == 3
    assert r2["chapter_stars"][1] == 6

    # Claim ch1_s6 milestone -> grants +120 funds, +1 ticket
    before_funds = r2["state"]["resources"]["funds"]
    before_tickets = r2["state"]["resources"]["tickets"]
    claimed = run("claim_chapter_milestone", {"milestone_id": "ch1_s6"})
    assert claimed["state"]["resources"]["funds"] == before_funds + 120
    assert claimed["state"]["resources"]["tickets"] == before_tickets + 1
    assert "ch1_s6" in claimed["state"]["claimed_milestones"]

    # Double-claim must fail
    with pytest.raises(GameError) as exc:
        run("claim_chapter_milestone", {"milestone_id": "ch1_s6"})
    assert exc.value.code == "milestone_claimed"

    # Unmet ch1_s10 must fail
    with pytest.raises(GameError) as exc2:
        run("claim_chapter_milestone", {"milestone_id": "ch1_s10"})
    assert exc2.value.code == "insufficient_stars"


def test_phase1_coach_bench_live_substitution(tmp_path):
    service, fake, run, initial = _env(tmp_path, wins=[True, False, True])
    # Recruit a 4th athlete to serve as bench substitute
    rec = run("recruit", {"slot": 0})
    sub_id = rec["result"]["athlete_id"]
    lineup = deepcopy(rec["state"]["lineup"])

    start = run("start_stage_match", {"stage_id": "c1_01", "lineup": lineup})
    sid = start["active_match"]["session_id"]
    g1_player_id = lineup[0]["athlete_id"]

    # Substitute bench athlete into G2
    adv = run("advance_stage_match", {"session_id": sid, "adjustments": {"1": {"athlete_id": sub_id, "tactic": "attack"}}})
    assert fake.calls[1]["player"]["id"] == sub_id
    assert fake.calls[1]["player"]["tactic"] == "attack"
    assert adv["active_match"]["lineup"][1]["athlete_id"] == sub_id

    # Attempting to duplicate already-locked G1 athlete into G3 must fail
    with pytest.raises(GameError):
        run("advance_stage_match", {"session_id": sid, "adjustments": {"2": {"athlete_id": g1_player_id}}})


def test_phase1_modifiers_early_crunch_and_decider_bo3(tmp_path):
    content = rules.load_content()
    athlete = rules.new_game(content, 11)["roster"][0]
    athlete["trait"] = {"key": "clutch", "name": "关键先生", "description": ""}

    cap_normal = AthleteCapability(athlete, "control", crunch_threshold=18)
    cap_early = AthleteCapability(athlete, "control", crunch_threshold=14)
    obs15 = _make_obs(my_score=15, opp_score=15)
    assert cap_normal._effective_composure(obs15) == athlete["attributes"]["composure"]
    assert cap_early._effective_composure(obs15) == athlete["attributes"]["composure"] + 14.0

    # Real engine Bo3 smoke check on decider_bo3 G3
    adapter = BattleAdapter(None)
    stage_c1_05 = content["_stages"]["c1_05"]
    assert stage_c1_05["modifier"] == "decider_bo3"
    opp = rules.opponent_team(content, stage_c1_05)[2]
    res = adapter.simulate_rubber(stage_c1_05, 2, athlete, opp, 0, 999)
    assert res["game"]["best_of"] == 3
    assert len(res["game"]["set_scores"]) in (2, 3)
    assert sum(res["game"]["game_sets"]) == len(res["game"]["set_scores"])


# ----------------------------------------------------------------------
# Phase 2 Tests: Equipment, Training Camp, Career, Achievements & Legacy Save
# ----------------------------------------------------------------------


def test_phase2_equipment_purchase_equip_and_controller_effect(tmp_path):
    service, fake, run, initial = _env(tmp_path)
    a0, a1 = initial["roster"][0]["id"], initial["roster"][1]["id"]

    # Buy blade_power (220 funds)
    bought = run("buy_equipment", {"racket": "blade_power"})
    assert bought["state"]["inventory"]["rackets"]["blade_power"] == 1
    assert bought["state"]["resources"]["funds"] == initial["resources"]["funds"] - 220

    # Equip on a0 + high tension
    eq = run("equip_athlete", {"athlete_id": a0, "racket": "blade_power", "tension": "high"})
    assert eq["result"]["equipment"] == {"racket": "blade_power", "tension": "high"}

    # Equipping same single copy on a1 must fail until unequipped or another copy bought
    with pytest.raises(GameError) as exc:
        run("equip_athlete", {"athlete_id": a1, "racket": "blade_power"})
    assert exc.value.code == "racket_unavailable"

    # Unequip from a0, then equip on a1 succeeds
    run("equip_athlete", {"athlete_id": a0, "racket": ""})
    eq1 = run("equip_athlete", {"athlete_id": a1, "racket": "blade_power"})
    assert eq1["result"]["equipment"]["racket"] == "blade_power"

    # Observable controller difference when racket changes
    ath_base = deepcopy(service.state["roster"][0])
    ath_base["equipment"] = {"racket": None, "tension": "medium"}
    ath_pwr = deepcopy(ath_base)
    ath_pwr["equipment"] = {"racket": "blade_power", "tension": "high"}
    obs = _make_obs(shuttle_y=2.15, shuttle_z=2.0)
    w_base = AthleteCapability(ath_base, "attack")._apply_weight_modifiers(
        AthleteCapability(ath_base, "attack")._base_weights(obs), obs
    )
    w_pwr = AthleteCapability(ath_pwr, "attack")._apply_weight_modifiers(
        AthleteCapability(ath_pwr, "attack")._base_weights(obs), obs
    )
    assert w_pwr != w_base


def test_phase2_training_camp_respec_affix_and_dual_affix(tmp_path):
    service, fake, run, initial = _env(tmp_path)
    service.state["resources"]["funds"] = 2000
    a0 = service.state["roster"][0]
    aid = a0["id"]
    before_sum = sum(a0["attributes"].values())

    # Camp XP training levels up athlete
    camp = run("camp_train_athlete", {"athlete_id": aid})
    assert camp["result"]["xp"] == 60
    assert camp["result"]["levels"] >= 1
    pts = service.state["roster"][0]["attribute_points"]
    assert pts >= 4

    # Allocate 2 points then respec -> strict conservation
    run("allocate_attribute", {"athlete_id": aid, "attribute": "power"})
    run("allocate_attribute", {"athlete_id": aid, "attribute": "speed"})
    respec = run("respec_athlete", {"athlete_id": aid})
    assert respec["result"]["refunded_points"] == 2
    assert sum(service.state["roster"][0]["attributes"].values()) == before_sum
    assert service.state["roster"][0]["attribute_points"] == pts

    # Retrain primary affix
    cur_key = service.state["roster"][0]["affix"]["key"]
    new_key = "deep_press" if cur_key != "deep_press" else "wide_move"
    rt = run("retrain_affix", {"athlete_id": aid, "affix_key": new_key, "slot": "primary"})
    assert rt["result"]["affix"]["key"] == new_key

    # Unlock secondary affix requires Lv>=8 and wins>=3
    with pytest.raises(GameError) as exc:
        run("unlock_secondary_affix", {"athlete_id": aid, "affix_key": "net_hunter"})
    assert exc.value.code == "unlock_condition_not_met"

    service.state["roster"][0]["level"] = 8
    service.state["roster"][0]["career"]["wins"] = 3
    sec_key = "net_hunter" if new_key != "net_hunter" else "serve_variation"
    un = run("unlock_secondary_affix", {"athlete_id": aid, "affix_key": sec_key})
    assert un["result"]["secondary_affix"]["key"] == sec_key
    cap = AthleteCapability(service.state["roster"][0], "attack")
    assert cap._has_affix(new_key) and cap._has_affix(sec_key)


def test_phase2_career_achievements_and_legacy_save_compat(tmp_path):
    service, fake, run, initial = _env(tmp_path, wins=[True, True])
    r1 = run("play_stage", {"stage_id": "c1_01"})
    # Career recorded for playing athletes
    a0 = r1["state"]["roster"][0]
    assert a0["career"]["matches"] == 1
    assert a0["career"]["wins"] == 1

    # Achievements unlocked (first win, first sweep, smash_230, low_ue, streak_5)
    achs = {a["id"]: a for a in r1["achievements"]}
    assert achs["ach_first_win"]["unlocked"] is True
    assert achs["ach_first_sweep"]["unlocked"] is True
    before_funds = r1["state"]["resources"]["funds"]
    cl = run("claim_achievement", {"achievement_id": "ach_first_win"})
    assert cl["state"]["resources"]["funds"] == before_funds + 80

    # Legacy save without any Phase 1-3 fields loads cleanly
    exported = json.loads(service.export_save())
    for new_key in (
        "stage_stars", "claimed_milestones", "inventory", "achievements_claimed",
        "club_stats", "active_cup", "cup_counter", "endless_floor", "daily_cleared",
    ):
        exported.pop(new_key, None)
    for ath in exported["roster"]:
        for k in ("base_attributes", "equipment", "career", "secondary_affix"):
            ath.pop(k, None)
    imp = run("import_save", {"save": exported})
    assert imp["result"]["imported"] is True
    assert imp["state"]["stage_stars"] == {}


# ----------------------------------------------------------------------
# Phase 3 Tests: Grand Prix Cup, Endless Tour, Daily Puzzle, Tactical Lab
# ----------------------------------------------------------------------


def test_phase3_grand_prix_cup_rotation_buffs_and_championship(tmp_path):
    service, fake, run, initial = _env(tmp_path, wins=[True, True])
    # Unlock cup_c1 and ensure 6 athletes in roster
    service.state["cleared"].append("c1_05")
    service.state["resources"]["funds"] = 5000
    service.state["resources"]["tickets"] = 10
    for _ in range(3):
        run("recruit", {"slot": 0})
    assert len(service.state["roster"]) == 6

    started = run("start_cup", {"cup_id": "cup_c1"})
    assert started["state"]["active_cup"]["round_index"] == 0

    roster_ids = [a["id"] for a in service.state["roster"]]
    team_a = [{"athlete_id": aid, "tactic": "attack", "serve_plan": "short", "receive_plan": "net", "instruction": "balanced"} for aid in roster_ids[:3]]
    team_b = [{"athlete_id": aid, "tactic": "control", "serve_plan": "long", "receive_plan": "push", "instruction": "balanced"} for aid in roster_ids[3:6]]

    # Round 0 (QF): play with team_a via coach bench
    s0 = run("start_cup_round", {"lineup": team_a})
    sid0 = s0["active_match"]["session_id"]
    fin0 = run("advance_stage_match", {"session_id": sid0, "adjustments": {}})
    assert fin0["result"]["cup_finished"] is False
    assert fin0["state"]["active_cup"]["status"] == "awaiting_buff"
    assert set(fin0["state"]["active_cup"]["rested_ids"]) == set(roster_ids[:3])

    # Pick a buff (non-physio if available so rotation check can be verified!)
    offered = fin0["state"]["active_cup"]["offered_buffs"]
    pick = next((b for b in offered if b != "physio_reset"), offered[0])
    run("pick_cup_buff", {"buff_key": pick})

    if pick != "physio_reset":
        # Trying to field team_a again in Round 1 must be rejected by rotation rule
        with pytest.raises(GameError) as exc:
            run("start_cup_round", {"lineup": team_a})
        assert exc.value.code == "athlete_rested"

    # Round 1 (SF) with rotated team_b
    s1 = run("start_cup_round", {"lineup": team_b})
    fin1 = run("advance_stage_match", {"session_id": s1["active_match"]["session_id"], "adjustments": {}})
    assert fin1["result"]["cup_finished"] is False
    pick2 = fin1["state"]["active_cup"]["offered_buffs"][0]
    run("pick_cup_buff", {"buff_key": pick2})

    # Round 2 (Final) with rested-cleared team_a
    s2 = run("start_cup_round", {"lineup": team_a})
    fin2 = run("advance_stage_match", {"session_id": s2["active_match"]["session_id"], "adjustments": {}})
    assert fin2["result"]["cup_finished"] is True
    assert fin2["result"]["tier"] == "champion"
    assert fin2["state"]["active_cup"] is None
    assert fin2["state"]["club_stats"]["cup_titles"] == 1


def test_phase3_endless_daily_and_tactical_lab(tmp_path):
    service, fake, run, initial = _env(tmp_path, wins=[True, True])
    lineup = deepcopy(initial["lineup"])

    # Endless locked before c4_05
    with pytest.raises(GameError) as exc:
        run("start_endless_match", {"lineup": lineup})
    assert exc.value.code == "endless_locked"

    service.state["cleared"].append("c4_05")
    es = run("start_endless_match", {"lineup": lineup})
    ef = run("advance_stage_match", {"session_id": es["active_match"]["session_id"], "adjustments": {}})
    assert ef["result"]["won"] is True
    assert ef["result"]["floor"] == 1
    assert ef["state"]["endless_floor"] == 2
    assert ef["state"]["club_stats"]["endless_best_floor"] == 1

    # Daily challenge with manual_plan enforcement
    daily_spec = cup.build_daily_challenge(service.state, service.content, "2026-12-25")
    valid_lineup = deepcopy(lineup)
    for item in valid_lineup:
        item["tactic"] = "control"
        item["serve_plan"] = "short"
        item["receive_plan"] = "net"
    ds = run("start_daily_match", {"lineup": valid_lineup, "seed_key": "2026-12-25"})
    df = run("advance_stage_match", {"session_id": ds["active_match"]["session_id"], "adjustments": {}})
    assert df["result"]["first_clear"] is True
    assert "2026-12-25" in df["state"]["daily_cleared"]

    # Tactical Lab A/B comparison: zero impact on resources/history/cleared
    service.state["cleared"].append("c1_01")
    before_resources = deepcopy(service.state["resources"])
    before_history = len(service.state["history"])
    lab = run(
        "compare_tactics",
        {
            "athlete_id": initial["roster"][0]["id"],
            "opponent_kind": "stage",
            "stage_id": "c1_01",
            "opponent_index": 0,
            "seed": 777,
            "plan_a": {"tactic": "attack", "serve_plan": "short", "receive_plan": "attack", "instruction": "balanced"},
            "plan_b": {"tactic": "control", "serve_plan": "long", "receive_plan": "push", "instruction": "wide_move"},
        },
    )
    assert lab["result"]["seed"] == 777
    assert lab["result"]["plan_a"]["player_tactic"] == "attack"
    assert lab["result"]["plan_b"]["player_tactic"] == "control"
    assert lab["state"]["resources"] == before_resources
    assert len(lab["state"]["history"]) == before_history
