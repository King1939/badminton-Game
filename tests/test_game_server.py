from __future__ import annotations

import json
import threading
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from backend.server import create_server


def test_game_http_api_and_static_entry(tmp_path):
    server = create_server("127.0.0.1", 0, data_dir=tmp_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with urlopen(f"{base}/api/game/state") as response:
            initial = json.load(response)
        assert initial["exists"] is False
        assert len(initial["content"]["stages"]) == 20

        request = Request(
            f"{base}/api/game/command",
            data=json.dumps(
                {
                    "id": "http_start_01",
                    "type": "new_game",
                    "payload": {"seed": 73, "coach_name": "接口测试"},
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request) as response:
            created = json.load(response)
        assert created["exists"] is True
        assert created["state"]["coach_name"] == "接口测试"
        assert "training_previews" not in created

        with urlopen(f"{base}/") as response:
            page = response.read().decode("utf-8")
        assert "羽锋" in page and "/js/game.js" in page

        with urlopen(f"{base}/api/game/export") as response:
            saved = json.load(response)
        assert saved["version"] == 1

        try:
            urlopen(f"{base}/api/game/replays/not-a-replay")
        except HTTPError as exc:
            assert exc.code == 404
        else:
            raise AssertionError("invalid replay id must be rejected")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_replay_browser_lists_and_loads_existing_json(tmp_path):
    server = create_server("127.0.0.1", 0, data_dir=tmp_path)
    replay_id = "a" * 64
    payload = {
        "meta": {
            "match_id": "browser-test",
            "players": [{"id": 0, "name": "甲"}, {"id": 1, "name": "乙"}],
        },
        "frames": [[0.0] * 19],
        "events": [],
    }
    server.game_service.store.write_replay(replay_id, payload)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with urlopen(f"{base}/api/replays") as response:
            listing = json.load(response)
        expected_id = f"data-replays/{replay_id}.json"
        item = next(entry for entry in listing["replays"] if entry["id"] == expected_id)
        assert item["filename"] == f"{replay_id}.json"
        assert item["source_label"] == "对局录像"
        assert item["size"] > 0

        with urlopen(f"{base}/api/replays/{quote(expected_id, safe='')}") as response:
            loaded = json.load(response)
        assert loaded == payload

        try:
            urlopen(f"{base}/api/replays/data-replays/..%2F..%2Fdata%2Fsave.json")
        except HTTPError as exc:
            assert exc.code == 404
        else:
            raise AssertionError("replay path traversal must be rejected")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
