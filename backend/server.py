"""Zero-dependency HTTP server for the badminton coach game."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from backend.game.rules import GameError
from backend.game.service import GameService


PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
PROJECT_REPLAY_DIR = PROJECT_ROOT / "replays"
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")


def _safe_child(base: Path, relative: str) -> Path | None:
    try:
        root = base.resolve()
        target = (root / relative.lstrip("/\\")).resolve()
        target.relative_to(root)
        return target
    except (ValueError, OSError):
        return None


class CoachGameHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def __init__(self, address: tuple[str, int], service: GameService) -> None:
        super().__init__(address, CoachGameHandler)
        self.game_service = service


class CoachGameHandler(SimpleHTTPRequestHandler):
    server: CoachGameHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        if args and "/api/" in str(args[0]):
            super().log_message(format, *args)

    def _json(self, status: int, value: dict[str, Any]) -> None:
        body = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, target: Path, *, download_name: str | None = None) -> None:
        if not target.is_file():
            self._json(HTTPStatus.NOT_FOUND, {"error": {"code": "not_found", "message": "文件不存在。"}})
            return
        body = target.read_bytes()
        mime, _ = mimetypes.guess_type(str(target))
        mime = mime or "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript", "application/json"):
            mime += "; charset=utf-8"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        if download_name:
            safe = download_name.replace('"', "")
            self.send_header("Content-Disposition", f'attachment; filename="{safe}"')
        self.end_headers()
        self.wfile.write(body)

    def _game_replay_labels(self) -> dict[str, str]:
        labels: dict[str, str] = {}
        state = self.server.game_service.state
        if not isinstance(state, dict):
            return labels
        for entry in state.get("history", []):
            if not isinstance(entry, dict):
                continue
            for game in entry.get("games", []):
                if not isinstance(game, dict):
                    continue
                replay_id = game.get("replay_id")
                if not isinstance(replay_id, str) or not replay_id:
                    continue
                player = game.get("player_name")
                opponent = game.get("opponent_name")
                score = game.get("score")
                parts = [f"{player} vs {opponent}"] if player and opponent else []
                if isinstance(score, list) and len(score) == 2:
                    parts.append(f"{score[0]}:{score[1]}")
                if parts:
                    labels[replay_id] = " · ".join(parts)
        return labels

    @staticmethod
    def _replay_entry(
        target: Path,
        replay_id: str,
        *,
        source: str,
        source_label: str,
        name: str | None = None,
    ) -> dict[str, Any] | None:
        try:
            stat = target.stat()
        except OSError:
            return None
        return {
            "id": replay_id,
            "filename": target.name,
            "name": name or target.stem,
            "source": source,
            "source_label": source_label,
            "size": stat.st_size,
            "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z"),
            "_mtime": stat.st_mtime,
        }

    def _list_replays(self) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        if PROJECT_REPLAY_DIR.is_dir():
            for target in PROJECT_REPLAY_DIR.glob("*.json"):
                if not target.is_file():
                    continue
                entry = self._replay_entry(
                    target,
                    f"replays/{target.name}",
                    source="replays",
                    source_label="本地文件",
                )
                if entry:
                    entries.append(entry)

        game_labels = self._game_replay_labels()
        for target in self.server.game_service.store.replay_files():
            entry = self._replay_entry(
                target,
                f"data-replays/{target.name}",
                source="data-replays",
                source_label="对局录像",
                name=game_labels.get(target.stem),
            )
            if entry:
                entries.append(entry)

        entries.sort(key=lambda item: (item["_mtime"], item["filename"]), reverse=True)
        for item in entries:
            item.pop("_mtime", None)
        return entries

    def _resolve_replay(self, replay_id: str) -> Path | None:
        source, separator, filename = replay_id.partition("/")
        if not separator or not filename or "/" in filename or "\\" in filename:
            return None
        if source == "replays":
            root = PROJECT_REPLAY_DIR
        elif source == "data-replays":
            root = self.server.game_service.store.replay_dir
        else:
            return None
        target = _safe_child(root, filename)
        if target is None or target.suffix.lower() != ".json" or not target.is_file():
            return None
        return target

    def do_GET(self) -> None:  # noqa: N802
        path = unquote(urlparse(self.path).path)
        service = self.server.game_service
        if path == "/api/replays":
            self._json(HTTPStatus.OK, {"replays": self._list_replays()})
            return
        if path.startswith("/api/replays/"):
            target = self._resolve_replay(path[len("/api/replays/"):])
            if target is None:
                self._json(
                    HTTPStatus.NOT_FOUND,
                    {"error": {"code": "replay_not_found", "message": "找不到这场回放。"}},
                )
                return
            self._file(target)
            return
        if path == "/api/game/state":
            self._json(HTTPStatus.OK, service.get_view())
            return
        if path == "/api/game/export":
            try:
                body = service.export_save()
            except GameError as exc:
                self._error(exc)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Disposition", 'attachment; filename="badminton-coach-save.json"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if path.startswith("/api/game/replays/"):
            replay_id = path[len("/api/game/replays/"):]
            try:
                target = service.replay_path(replay_id)
            except GameError as exc:
                self._error(exc)
                return
            self._file(target)
            return
        relative = "index.html" if path in ("", "/") else path.lstrip("/")
        target = _safe_child(FRONTEND_DIR, relative)
        if target is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": {"code": "not_found", "message": "页面不存在。"}})
            return
        if target.is_dir():
            target = target / "index.html"
        self._file(target)

    def do_POST(self) -> None:  # noqa: N802
        if urlparse(self.path).path != "/api/game/command":
            self._json(HTTPStatus.NOT_FOUND, {"error": {"code": "not_found", "message": "接口不存在。"}})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not 0 < length <= 5 * 1024 * 1024:
            self._json(HTTPStatus.BAD_REQUEST, {"error": {"code": "invalid_body", "message": "请求内容过大或为空。"}})
            return
        try:
            value = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._json(HTTPStatus.BAD_REQUEST, {"error": {"code": "invalid_json", "message": "请求不是有效的 JSON。"}})
            return
        try:
            response = self.server.game_service.execute(value)
        except GameError as exc:
            self._error(exc)
            return
        except Exception:
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": {"code": "internal_error", "message": "服务器处理失败。"}})
            return
        self._json(HTTPStatus.OK, response)

    def _error(self, exc: GameError) -> None:
        self._json(exc.status, {"error": {"code": exc.code, "message": exc.message}})


def create_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    *,
    data_dir: str | Path = DEFAULT_DATA_DIR,
    service: GameService | None = None,
) -> CoachGameHTTPServer:
    return CoachGameHTTPServer((host, port), service or GameService(data_dir))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动羽毛球教练养成游戏")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    args = parser.parse_args(argv)
    server = create_server(args.host, args.port, data_dir=args.data_dir)
    print(f"羽毛球教练养成游戏已启动：http://{args.host}:{server.server_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭服务器……")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
