"""Versioned single-profile save and deterministic replay storage."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Any


_REPLAY_HEX_DIGITS = frozenset("0123456789abcdef")


def _valid_replay_id(replay_id: str) -> bool:
    return (
        isinstance(replay_id, str)
        and len(replay_id) == 64
        and all(char in _REPLAY_HEX_DIGITS for char in replay_id)
    )


class SaveStore:
    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.save_path = self.data_dir / "save.json"
        self.replay_dir = self.data_dir / "replays"

    def load(self) -> dict[str, Any] | None:
        if not self.save_path.is_file():
            return None
        try:
            value = json.loads(self.save_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"save file cannot be read: {exc}") from exc
        if not isinstance(value, dict):
            raise ValueError("save file root must be an object")
        return value

    def save(self, state: dict[str, Any]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        encoded = (json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        fd, temp_name = tempfile.mkstemp(prefix=".save-", suffix=".tmp", dir=self.data_dir)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.save_path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    def write_replay(self, replay_id: str, replay: dict[str, Any]) -> None:
        self.replay_dir.mkdir(parents=True, exist_ok=True)
        target = self.replay_path(replay_id)
        encoded = json.dumps(replay, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
        if target.is_file() and target.read_bytes() == encoded:
            return
        fd, temp_name = tempfile.mkstemp(prefix=".replay-", suffix=".tmp", dir=self.replay_dir)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, target)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    def replay_path(self, replay_id: str) -> Path:
        if not _valid_replay_id(replay_id):
            raise FileNotFoundError("invalid replay id")
        return self.replay_dir / f"{replay_id}.json"

    def replay_files(self) -> list[Path]:
        if not self.replay_dir.is_dir():
            return []
        return sorted(
            path
            for path in self.replay_dir.iterdir()
            if path.is_file() and path.suffix == ".json" and _valid_replay_id(path.stem)
        )

    def prune_replays(self, keep_ids: set[str]) -> dict[str, int]:
        """Delete stored replays that are no longer referenced by the current save."""
        removed = 0
        freed_bytes = 0
        for path in self.replay_files():
            if path.stem in keep_ids:
                continue
            try:
                size = path.stat().st_size
                path.unlink()
            except OSError:
                continue
            removed += 1
            freed_bytes += size
        return {"removed": removed, "freed_bytes": freed_bytes}

    def clear_replays(self) -> dict[str, int]:
        return self.prune_replays(set())
