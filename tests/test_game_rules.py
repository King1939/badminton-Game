from __future__ import annotations

from copy import deepcopy
import json

import pytest

from backend.game import rules
from backend.game.rules import GameError
from backend.game.service import GameService


@pytest.fixture(scope="module")
def content():
    return rules.load_content()


class FakeBattle:
    def __init__(self, won=True, games=2):
        self.won = won
        self.games = games
        self.calls = []

    def simulate(self, stage, player_team, opponents, study, battle_token):
        self.calls.append(study)
        game_count = self.games if not self.won else 2
        games = []
        for index in range(game_count):
            games.append(
                {
                    "game": index + 1,
                    "player_id": player_team[index]["id"],
                    "opponent_id": opponents[index]["id"],
                    "player_name": player_team[index]["name"],
                    "opponent_name": opponents[index]["name"],
                    "player_tactic": player_team[index]["tactic"],
                    "opponent_tactic": opponents[index]["tactic"],
                    "player_won": self.won or index == 0,
                    "score": [21, 18] if self.won or index == 0 else [17, 21],
                    "replay_id": f"{index + 1:064x}",
                }
            )
        return {
            "battle_id": battle_token,
            "won": self.won,
            "team_score": [2, 0] if self.won else [1, 2],
            "games": games,
            "replay_ids": [game["replay_id"] for game in games],
        }


def service_with_fake(tmp_path, won=True):
    service = GameService(tmp_path)
    fake = FakeBattle(won=won)
    service.battle = fake
    return service, fake


def start(service):
    return service.execute(
        {"id": "start_game_01", "type": "new_game", "payload": {"seed": 42, "coach_name": "测试教练"}}
    )


def test_content_and_new_game_are_valid(content):
    state = rules.new_game(content, 42)
    assert len(state["roster"]) == 3
    assert len(state["lineup"]) == 3
    assert [candidate["id"] for candidate in state["scouts"]] == [
        "candidate_4",
        "candidate_5",
        "candidate_6",
    ]
    assert all(len(athlete["attributes"]) == 6 for athlete in state["roster"])
    assert len(content["stages"]) == 20
    assert content["stages"][0]["id"] == "c1_01"
    assert content["stages"][-1]["chapter"] == 4
    assert rules.validate_content(content) is None


def test_world_final_opponents_have_endgame_attributes(content):
    final_stage = content["stages"][-1]
    opponents = rules.opponent_team(content, final_stage)
    assert all(opponent["level"] == 30 for opponent in opponents)
    assert min(
        value
        for opponent in opponents
        for value in opponent["attributes"].values()
    ) >= 70


def test_recruitment_and_refresh_obey_resource_and_roster_limits(tmp_path):
    service, _ = service_with_fake(tmp_path)
    started = start(service)["state"]
    before_funds = started["resources"]["funds"]
    candidate = started["scouts"][0]
    command = {
        "id": "recruit_slot_01",
        "type": "recruit",
        "payload": {"slot": 0},
    }
    response = service.execute(command)
    assert len(response["state"]["roster"]) == 4
    assert response["state"]["resources"]["funds"] == before_funds - candidate["recruit_cost"]
    assert response["state"]["resources"]["tickets"] == started["resources"]["tickets"] - 1
    assert response["state"]["scouts"][0]["id"] != candidate["id"]


def test_roster_cap_requires_explicit_drop(content):
    state = rules.new_game(content, 7)
    original = state["roster"][0]
    while len(state["roster"]) < content["economy"]["roster_cap"]:
        index = len(state["roster"])
        state["roster"].append({**original, "id": f"extra_{index}", "name": f"队员{index}"})
    with pytest.raises(GameError, match="队伍已满"):
        rules.recruit(state, content, 0)
    result = rules.recruit(state, content, 0, drop_id="extra_8")
    assert result["athlete_id"] not in {athlete["id"] for athlete in [original]}
    assert "extra_8" not in {athlete["id"] for athlete in state["roster"]}


def test_training_spends_points_without_funds(content):
    state = rules.new_game(content, 3)
    athlete = state["roster"][0]
    athlete["attribute_points"] = 2
    attribute = next(iter(athlete["attributes"]))
    before_value = athlete["attributes"][attribute]
    state["resources"]["funds"] = 0
    result = rules.allocate_attribute(state, content, athlete["id"], attribute)
    assert athlete["attributes"][attribute] == before_value + 1
    assert athlete["attribute_points"] == 1
    assert state["resources"]["funds"] == 0
    assert result == {"athlete_id": athlete["id"], "attribute": attribute, "value": before_value + 1}
    with pytest.raises(GameError):
        rules.allocate_attribute(state, content, athlete["id"], "unknown")


def test_stage_rewards_are_transactional_and_idempotent(tmp_path):
    service, fake = service_with_fake(tmp_path)
    started = start(service)["state"]
    play = {"id": "play_stage_01", "type": "play_stage", "payload": {"stage_id": "c1_01"}}
    first = service.execute(play)
    after_first = deepcopy(first["state"])
    assert first["result"]["first_clear"] is True
    assert "c1_01" in after_first["cleared"]
    assert after_first["resources"]["funds"] == started["resources"]["funds"] + 120
    assert after_first["resources"]["tickets"] == started["resources"]["tickets"] + 1
    assert len(fake.calls) == 1

    duplicate = service.execute(play)
    assert duplicate["duplicate"] is True
    assert duplicate["state"]["resources"] == after_first["resources"]
    assert duplicate["state"]["cleared"] == after_first["cleared"]
    assert len(fake.calls) == 1

    reloaded = GameService(tmp_path)
    assert reloaded.get_view()["state"]["resources"] == after_first["resources"]


def test_friendly_match_uses_selected_tactics_without_rewards_or_progress(tmp_path):
    service, fake = service_with_fake(tmp_path)
    started = start(service)["state"]
    athlete, opponent = started["roster"][0], started["roster"][1]
    response = service.execute(
        {
            "id": "play_friendly_01",
            "type": "play_friendly",
            "payload": {
                "athlete_id": athlete["id"],
                "opponent_id": opponent["id"],
                "athlete_tactic": "attack",
                "opponent_tactic": "counter",
            },
        }
    )
    result = response["result"]
    assert result["won"] is True
    assert result["athlete_id"] == athlete["id"]
    assert result["opponent_id"] == opponent["id"]
    assert result["battle"]["games"][0]["player_tactic"] == "attack"
    assert result["battle"]["games"][0]["opponent_tactic"] == "counter"
    assert response["state"]["resources"] == started["resources"]
    assert response["state"]["cleared"] == started["cleared"]
    assert response["state"]["roster"] == started["roster"]
    assert response["state"]["history"][0]["kind"] == "friendly"
    assert len(fake.calls) == 1

    with pytest.raises(GameError, match="不同"):
        service.execute(
            {
                "id": "play_friendly_02",
                "type": "play_friendly",
                "payload": {"athlete_id": athlete["id"], "opponent_id": athlete["id"]},
            }
        )


def test_learning_failure_persists_research_then_clears_on_win(tmp_path):
    service, fake = service_with_fake(tmp_path, won=False)
    start(service)
    first = service.execute(
        {"id": "learn_loss_01", "type": "play_stage", "payload": {"stage_id": "c1_01"}}
    )
    assert first["result"]["won"] is False
    assert first["result"]["study"] == 2
    assert first["state"]["study"]["c1_01"] == 2
    second = service.execute(
        {"id": "learn_loss_02", "type": "play_stage", "payload": {"stage_id": "c1_01"}}
    )
    assert second["state"]["study"]["c1_01"] == 2
    assert fake.calls == [0, 2]

    service.battle = FakeBattle(won=True)
    won = service.execute(
        {"id": "learn_win_01", "type": "play_stage", "payload": {"stage_id": "c1_01"}}
    )
    assert "c1_01" not in won["state"]["study"]


def test_import_round_trip_and_invalid_save(tmp_path):
    service, _ = service_with_fake(tmp_path)
    start(service)
    exported = json.loads(service.export_save())
    service.execute({"id": "import_save_01", "type": "import_save", "payload": {"save": exported}})
    assert service.get_view()["state"]["roster"] == exported["roster"]
    invalid = dict(exported)
    invalid["resources"] = {"funds": -1, "tickets": 0}
    with pytest.raises(GameError, match="资源"):
        service.execute({"id": "import_bad_01", "type": "import_save", "payload": {"save": invalid}})


def test_lineup_rejects_duplicates_and_unknown_tactics(tmp_path):
    service, _ = service_with_fake(tmp_path)
    state = start(service)["state"]
    athlete_id = state["roster"][0]["id"]
    with pytest.raises(GameError, match="不能占两个"):
        service.execute(
            {
                "id": "lineup_bad_01",
                "type": "set_lineup",
                "payload": {
                    "lineup": [
                        {"athlete_id": athlete_id, "tactic": "attack"},
                        {"athlete_id": athlete_id, "tactic": "control"},
                        {"athlete_id": state["roster"][2]["id"], "tactic": "counter"},
                    ]
                },
            }
        )


def test_legendary_candidates_use_cross_sport_legend_names(content):
    legend_pool = set(content["legend_names"])
    ordinary_pool = set(content["names"])
    assert len(legend_pool) >= 50
    assert legend_pool.isdisjoint(ordinary_pool)
    for name in ("贝利", "乔丹", "博尔特", "菲尔普斯", "林丹"):
        assert name in legend_pool

    legends = []
    for serial in range(1, 1200):
        candidate = rules.make_candidate(content, 20261223, serial, 3)
        if candidate["quality"] == "legend":
            assert candidate["name"] in legend_pool
            legends.append(candidate["name"])
        else:
            assert candidate["name"] in ordinary_pool
    assert len(legends) >= 10
    assert len(set(legends)) >= 5


def test_recruiting_legendary_candidate_keeps_legendary_name(content):
    state = rules.new_game(content, 7)
    state["cleared"] = [stage["id"] for stage in content["stages"]]
    serial = next(
        s
        for s in range(1, 4000)
        if rules.make_candidate(content, state["seed"], s, 3)["quality"] == "legend"
    )
    candidate = rules._spawn_candidate(state, content, serial)
    assert candidate["quality"] == "legend"
    assert candidate["name"] in set(content["legend_names"])
    state["scouts"][0] = candidate
    state["resources"] = {"funds": 2000, "tickets": 3}

    result = rules.recruit(state, content, 0)
    athlete = rules.get_athlete(state, result["athlete_id"])
    assert athlete["quality"] == "legend"
    assert athlete["name"] == candidate["name"]
    assert athlete["name"] in set(content["legend_names"])


def test_generated_candidates_get_behavior_affix_without_budget_deduction(content):
    attr_keys = set(content["_attributes"])
    templates = {item["key"]: item for item in content["affixes"]}
    seen_keys: set[str] = set()
    seen_qualities: set[str] = set()
    for serial in range(1, 260):
        for chapter in (1, 2, 3, 4):
            candidate = rules.make_candidate(content, 20261223, serial, chapter)
            affix = candidate["affix"]
            assert set(affix) == {"key", "name", "category", "description"}
            assert affix["category"] == "behavior"
            assert affix["key"] not in attr_keys
            assert affix["name"] == templates[affix["key"]]["name"]
            assert affix["description"] == templates[affix["key"]]["description"]
            budget = content["_quality_map"][candidate["quality"]]["budget"]
            assert sum(candidate["attributes"].values()) == budget
            assert all(0 <= value <= 100 for value in candidate["attributes"].values())
            seen_keys.add(affix["key"])
            seen_qualities.add(candidate["quality"])
    assert seen_keys == set(templates)
    assert seen_qualities == set(content["_quality_map"])


def test_starters_scouts_and_recruits_each_keep_their_affix(content):
    state = rules.new_game(content, 42)
    fine_budget = content["_quality_map"]["fine"]["budget"]
    for athlete in state["roster"]:
        assert athlete["affix"]["category"] == "behavior"
        assert sum(athlete["attributes"].values()) == fine_budget
    for item in state["lineup"]:
        assert item["serve_plan"] == "auto" and item["receive_plan"] == "auto"
    for candidate in state["scouts"]:
        budget = content["_quality_map"][candidate["quality"]]["budget"]
        assert candidate["affix"]["category"] == "behavior"
        assert sum(candidate["attributes"].values()) == budget

    state["resources"] = {"funds": 2000, "tickets": 3}
    candidate = state["scouts"][0]
    result = rules.recruit(state, content, 0)
    recruited = rules.get_athlete(state, result["athlete_id"])
    assert recruited["affix"] == candidate["affix"]
    assert sum(recruited["attributes"].values()) == content["_quality_map"][recruited["quality"]]["budget"]
    assert all("affix" in scout for scout in state["scouts"])


def test_legacy_saves_without_affix_still_load_and_bad_affix_is_rejected(content):
    state = rules.new_game(content, 42)
    for athlete in state["roster"]:
        athlete.pop("affix", None)
    for candidate in state["scouts"]:
        candidate.pop("affix", None)
    restored = rules.validate_save(content, state)
    assert all("affix" not in athlete for athlete in restored["roster"])
    assert all("repeat_clears" in restored for _ in [0])

    bad = json.loads(json.dumps(state))
    bad["roster"][0]["affix"] = {
        "key": "power",
        "attribute": "unknown",
        "name": "测试",
        "value": 3,
        "description": "测试",
    }
    with pytest.raises(GameError, match="词条"):
        rules.validate_save(content, bad)


def test_legacy_numeric_affix_and_bot_binding_preserved_and_lineup_plans_validated(content):
    state = rules.new_game(content, 42)
    athlete = state["roster"][0]
    athlete["bot"] = "apex"
    athlete["affix"] = {
        "key": "power",
        "attribute": "power",
        "name": "天生神力",
        "value": 4,
        "description": "力量 +4。",
    }
    original_attrs = dict(athlete["attributes"])
    legacy_lineup = [{"athlete_id": item["athlete_id"], "tactic": item["tactic"]} for item in state["lineup"]]
    state["lineup"] = legacy_lineup
    restored = rules.validate_save(content, state)
    saved_athlete = rules.get_athlete(restored, athlete["id"])
    assert saved_athlete["attributes"] == original_attrs
    assert saved_athlete["bot"] == "apex"
    assert saved_athlete["affix"]["value"] == 4
    assert all(item["serve_plan"] == "auto" and item["receive_plan"] == "auto" for item in restored["lineup"])

    bad_serve = json.loads(json.dumps(restored))
    bad_serve["lineup"][0]["serve_plan"] = "illegal"
    with pytest.raises(GameError):
        rules.validate_save(content, bad_serve)
    bad_recv = json.loads(json.dumps(restored))
    bad_recv["lineup"][0]["receive_plan"] = "illegal"
    with pytest.raises(GameError):
        rules.validate_save(content, bad_recv)
