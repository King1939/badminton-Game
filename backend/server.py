"""Zero-dependency HTTP server for the Badminton AI Replay & Match Platform.

Serves:
  - frontend/ static assets at /
  - contracts/ read-only static files at /contracts/
  - GET  /api/replays           List replays in replays/ with metadata
  - GET  /api/replays/{name}    Fetch a specific replay JSON
  - GET  /api/bots              List available .py bots in bots/
  - POST /api/run-match         Run a match from selected bot paths or uploaded source

Usage:
    python -m backend.server [--port 8000] [--host 127.0.0.1]
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import re
import sys
from typing import Any, List, Optional, Tuple
from urllib.parse import unquote, urlparse

from backend.engine import run_match
from backend.runner import save_replay_json
from backend.sandbox import (
    DEFAULT_BOT_TIMEOUT_SEC,
    load_bot_from_file,
    load_bot_from_source,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"
CONTRACTS_DIR = PROJECT_ROOT / "contracts"
BOTS_DIR = PROJECT_ROOT / "bots"
REPLAYS_DIR = PROJECT_ROOT / "replays"

SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")

mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("application/json", ".json")
mimetypes.add_type("text/css", ".css")


def _safe_resolve_child(base_dir: Path, rel_path: str) -> Optional[Path]:
    """Resolve rel_path strictly inside base_dir, rejecting path traversal."""
    clean = rel_path.lstrip("/\\")
    if not clean:
        return base_dir.resolve()
    try:
        base_resolved = base_dir.resolve()
        target = (base_resolved / clean).resolve()
        target.relative_to(base_resolved)
        return target
    except (ValueError, OSError):
        return None


def _slugify(name: str, fallback: str = "bot") -> str:
    stem = Path(name).stem if name else fallback
    cleaned = SAFE_NAME_RE.sub("_", stem).strip("._-")
    return cleaned[:40] or fallback


def list_bots_metadata(bots_dir: Path = BOTS_DIR) -> List[dict]:
    """List available bot .py files in bots/."""
    if not bots_dir.is_dir():
        return []
    items: List[dict] = []
    for p in sorted(bots_dir.glob("*.py")):
        if p.name.startswith("_"):
            continue
        rel = f"bots/{p.name}"
        items.append(
            {
                "filename": p.name,
                "name": p.stem,
                "path": rel,
                "size_bytes": p.stat().st_size,
            }
        )
    return items


def list_replays_metadata(replays_dir: Path = REPLAYS_DIR) -> List[dict]:
    """List replay JSON files in replays/ sorted newest first with summary meta."""
    if not replays_dir.is_dir():
        return []
    files = sorted(
        replays_dir.glob("*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    items: List[dict] = []
    for p in files:
        stat = p.stat()
        entry: dict = {
            "filename": p.name,
            "url": f"/api/replays/{p.name}",
            "size_bytes": stat.st_size,
            "mtime": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            meta = data.get("meta", {})
            entry.update(
                {
                    "match_id": meta.get("match_id", p.stem),
                    "created_at": meta.get("created_at"),
                    "best_of": meta.get("best_of"),
                    "seed": meta.get("seed"),
                    "players": meta.get("players", []),
                    "final_score": meta.get("final_score"),
                    "winner": meta.get("winner"),
                    "total_frames": meta.get("total_frames"),
                    "total_duration_sec": meta.get("total_duration_sec"),
                }
            )
        except Exception as exc:
            entry["error"] = str(exc)
        items.append(entry)
    return items


def _load_bot_spec(
    payload: dict,
    slot: str,
    bots_dir: Path = BOTS_DIR,
) -> Tuple[Any, str, str]:
    """Load one player's bot from either uploaded source or bots/ path."""
    code = payload.get(f"{slot}_code") or payload.get(f"{slot}_source")
    if isinstance(code, str) and code.strip():
        label = str(payload.get(f"{slot}_name") or payload.get(f"{slot}_filename") or f"{slot}_upload")
        bot, bot_cls = load_bot_from_source(code, label=_slugify(label, slot), display_name=Path(label).stem)
        return (bot, bot_cls, _slugify(label, slot))

    raw_path = payload.get(f"{slot}_path") or payload.get(slot)
    if isinstance(raw_path, dict):
        nested_code = raw_path.get("code") or raw_path.get("source")
        if isinstance(nested_code, str) and nested_code.strip():
            label = str(raw_path.get("name") or raw_path.get("filename") or f"{slot}_upload")
            bot, bot_cls = load_bot_from_source(
                nested_code, label=_slugify(label, slot), display_name=Path(label).stem
            )
            return (bot, bot_cls, _slugify(label, slot))
        raw_path = raw_path.get("path")

    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError(f"Missing bot specification for {slot} (provide {slot}_path or {slot}_code)")

    # Accept "bots/foo.py" or "foo.py"
    cleaned = raw_path.replace("\\", "/").lstrip("/")
    if cleaned.startswith("bots/"):
        cleaned = cleaned[len("bots/") :]
    target = _safe_resolve_child(bots_dir, cleaned)
    if target is None or not target.is_file() or target.suffix != ".py":
        raise FileNotFoundError(f"Bot file not found inside bots/: {raw_path}")

    bot, bot_cls = load_bot_from_file(target)
    return (bot, bot_cls, _slugify(target.name, slot))


class BadmintonHTTPHandler(SimpleHTTPRequestHandler):
    """HTTP handler serving static frontend/contracts and match REST API."""

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write(f"[server] {self.address_string()} - {format % args}\n")

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, status: int, data: Any) -> None:
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, file_path: Path, cache_control: str = "no-cache") -> None:
        if not file_path.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "File not found"})
            return
        mime, _ = mimetypes.guess_type(str(file_path))
        if mime is None:
            mime = "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript", "application/json"):
            content_type = f"{mime}; charset=utf-8"
        else:
            content_type = mime
        data = file_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache_control)
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        if path == "/api/bots":
            self._send_json(HTTPStatus.OK, {"bots": list_bots_metadata()})
            return

        if path == "/api/replays":
            self._send_json(HTTPStatus.OK, {"replays": list_replays_metadata()})
            return

        if path.startswith("/api/replays/"):
            name = path[len("/api/replays/") :]
            if not name or "/" in name or "\\" in name or not name.endswith(".json"):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid replay filename"})
                return
            target = _safe_resolve_child(REPLAYS_DIR, name)
            if target is None or not target.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Replay not found: {name}"})
                return
            self._send_file(target, cache_control="no-cache")
            return

        if path.startswith("/contracts/"):
            rel = path[len("/contracts/") :]
            target = _safe_resolve_child(CONTRACTS_DIR, rel)
            if target is None or not target.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Contract file not found"})
                return
            self._send_file(target, cache_control="no-cache")
            return

        # Serve frontend static assets at /
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        target = _safe_resolve_child(FRONTEND_DIR, rel)
        if target is not None and target.is_dir():
            target = target / "index.html"
        if target is None or not target.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Not found: {path}"})
            return
        self._send_file(target)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if path != "/api/run-match":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})
            return

        try:
            content_len = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
            return

        if content_len <= 0 or content_len > 2 * 1024 * 1024:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Request body size must be between 1B and 2MB"})
            return

        try:
            raw_body = self.rfile.read(content_len)
            payload = json.loads(raw_body.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("JSON body must be an object")
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON body: {exc}"})
            return

        try:
            bot0, bot0_cls, slug0 = _load_bot_spec(payload, "p0")
            bot1, bot1_cls, slug1 = _load_bot_spec(payload, "p1")
            seed = int(payload.get("seed", 42))
            best_of = int(payload.get("best_of", payload.get("bestOf", 1)))
            if best_of not in (1, 3):
                raise ValueError("best_of must be 1 or 3")
            strict_mode = bool(payload.get("strict_mode", payload.get("strict", False)))
            timeout_ms = float(payload.get("timeout_ms", DEFAULT_BOT_TIMEOUT_SEC * 1000.0))
        except FileNotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            return
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        try:
            replay, stats = run_match(
                bot0,
                bot1,
                bot0_class=bot0_cls,
                bot1_class=bot1_cls,
                seed=seed,
                best_of=best_of,
                strict_mode=strict_mode,
                timeout_sec=max(1.0, timeout_ms) / 1000.0,
                use_thread_timeout=True,
            )
            REPLAYS_DIR.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            filename = f"{stamp}_{slug0}_vs_{slug1}_s{seed}.json"
            out_path = REPLAYS_DIR / filename
            save_replay_json(replay, out_path)
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Simulation failed: {exc}"})
            return

        self._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "filename": filename,
                "url": f"/api/replays/{filename}",
                "meta": replay["meta"],
                "stats": {
                    "elapsed_wall_sec": round(stats.elapsed_wall_sec, 4),
                    "total_frames": stats.total_frames,
                    "total_duration_sec": stats.total_duration_sec,
                    "rallies": stats.rallies,
                    "avg_rally_shots": round(stats.avg_rally_shots, 2),
                    "winners": stats.winners,
                    "unforced_errors": stats.unforced_errors,
                    "mishits": stats.mishits,
                    "warnings": stats.warnings[:10],
                },
                "replay": replay,
            },
        )


def create_server(host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), BadmintonHTTPHandler)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Start the Badminton AI Replay HTTP server.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    args = parser.parse_args(argv)

    server = create_server(args.host, args.port)
    print(f"Badminton AI Replay Server listening on http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
