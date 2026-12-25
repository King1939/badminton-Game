from __future__ import annotations

import pytest

from backend.game.service import GameService
from backend.game.store import SaveStore


def replay_id(number: int) -> str:
    return f"{number:064x}"


class FakeBattle:
    def simulate(self, stage, player_team, opponents, study, battle_token):
        games = []
        for index in range(2):
            games.append(
                {
                    "game": index + 1,
                    "player_id": player_team[index]["id"],
                    "opponent_id": opponents[index]["id"],
                    "player_name": player_team[index]["name"],
                    "opponent_name": opponents[index]["name"],
                    "player_tactic": player_team[index]["tactic"],
                    "opponent_tactic": opponents[index]["tactic"],
                    "player_won": True,
                    "score": [21, 18],
                    "replay_id": replay_id(11 + index),
                }
            )
        return {
            "battle_id": battle_token,
            "won": True,
            "team_score": [2, 0],
            "games": games,
            "replay_ids": [game["replay_id"] for game in games],
        }


def test_save_store_prunes_only_owned_replay_files(tmp_path):
    store = SaveStore(tmp_path)
    for number in (1, 2, 3):
        store.write_replay(replay_id(number), {"number": number})
    note = store.replay_dir / "notes.txt"
    note.write_text("用户文件", encoding="utf-8")

    removed = store.prune_replays({replay_id(1), replay_id(2)})

    assert removed["removed"] == 1
    assert removed["freed_bytes"] > 0
    assert store.replay_path(replay_id(1)).is_file()
    assert store.replay_path(replay_id(2)).is_file()
    assert not store.replay_path(replay_id(3)).exists()
    assert note.read_text(encoding="utf-8") == "用户文件"

    cleared = store.clear_replays()
    assert cleared["removed"] == 2
    assert store.replay_files() == []
    assert note.is_file()
    with pytest.raises(FileNotFoundError):
        store.replay_path("not-a-replay")


def test_service_auto_prunes_orphans_and_clear_command_removes_all(tmp_path):
    service = GameService(tmp_path)
    service.battle = FakeBattle()
    service.execute(
        {"id": "start_game_01", "type": "new_game", "payload": {"seed": 42, "coach_name": "清理测试"}}
    )
    for number in (11, 12, 20):
        service.store.write_replay(replay_id(number), {"number": number})

    played = service.execute(
        {"id": "play_stage_01", "type": "play_stage", "payload": {"stage_id": "c1_01"}}
    )

    assert [item["replay_id"] for item in played["state"]["history"][0]["games"]] == [
        replay_id(11),
        replay_id(12),
    ]
    assert service.store.replay_path(replay_id(11)).is_file()
    assert service.store.replay_path(replay_id(12)).is_file()
    assert not service.store.replay_path(replay_id(20)).exists()

    service.store.write_replay(replay_id(30), {"number": 30})
    reloaded = GameService(tmp_path)
    assert not reloaded.store.replay_path(replay_id(30)).exists()
    assert reloaded.store.replay_path(replay_id(11)).is_file()

    cleared = reloaded.execute({"id": "clear_replays_01", "type": "clear_replays", "payload": {}})

    assert cleared["result"]["removed"] == 2
    assert reloaded.store.replay_files() == []
    assert reloaded.state["history"][0]["replay_ids"] == []
    assert all(game["replay_id"] == "" for game in reloaded.state["history"][0]["games"])
    assert reloaded.state["resources"]["funds"] > 0


def test_clear_replays_command_works_without_save(tmp_path):
    store = SaveStore(tmp_path)
    store.write_replay(replay_id(1), {"number": 1})
    service = GameService(tmp_path)

    result = service.execute({"id": "clear_replays_00", "type": "clear_replays", "payload": {}})

    assert result["exists"] is False
    assert result["result"]["removed"] == 1
    assert store.replay_files() == []
