"""Application service: validated commands, interactive sessions and atomic commits."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import threading
import time
from typing import Any

from backend.game import cup, rules
from backend.game.battle import BattleAdapter
from backend.game.rules import GameError
from backend.game.store import SaveStore


REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
SESSION_COMMANDS = frozenset(
    {
        "start_stage_match",
        "start_cup_round",
        "start_endless_match",
        "start_daily_match",
        "advance_stage_match",
        "cancel_stage_match",
    }
)


def _digest(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _referenced_replay_ids(state: dict[str, Any] | None) -> set[str]:
    if not isinstance(state, dict):
        return set()
    keep: set[str] = set()
    for entry in state.get("history", []):
        if not isinstance(entry, dict):
            continue
        replay_ids = entry.get("replay_ids", [])
        if isinstance(replay_ids, list):
            keep.update(replay_id for replay_id in replay_ids if isinstance(replay_id, str))
        games = entry.get("games", [])
        if isinstance(games, list):
            for game in games:
                if isinstance(game, dict) and isinstance(game.get("replay_id"), str):
                    keep.add(game["replay_id"])
    return keep


class GameService:
    def __init__(self, data_dir: str | Path, content_path: str | Path | None = None) -> None:
        self.content = rules.load_content(content_path)
        self.store = SaveStore(data_dir)
        self.battle = BattleAdapter(self.store)
        self._lock = threading.RLock()
        self._active_match: dict[str, Any] | None = None
        self._settled_results: dict[str, dict[str, Any]] = {}
        self._lab_replay_ids: set[str] = set()
        self.state: dict[str, Any] | None = None
        self.load_error: str | None = None
        try:
            saved = self.store.load()
            if saved is not None:
                self.state = rules.validate_save(self.content, saved)
                self.store.prune_replays(_referenced_replay_ids(self.state))
        except (ValueError, GameError) as exc:
            self.load_error = str(getattr(exc, "message", exc))

    def _public_content(self) -> dict[str, Any]:
        return {key: value for key, value in self.content.items() if not key.startswith("_")}

    def _public_match_summary(self, session: dict[str, Any] | None = None) -> dict[str, Any] | None:
        session = session if session is not None else self._active_match
        if not session:
            return None
        wins = list(session["wins"])
        summary: dict[str, Any] = {
            "session_id": session["session_id"],
            "mode": session.get("mode", "stage"),
            "stage_id": session["stage_id"],
            "title": session.get("title") or session["stage_id"],
            "modifier": session.get("modifier") or "",
            "completed_games": deepcopy(session["completed_games"]),
            "team_wins": wins,
            "wins": wins,
            "next_game_index": session["next_game_index"],
            "status": session["status"],
            "lineup": deepcopy(session["lineup"]),
            "repeat_seq": session["repeat_seq"],
        }
        if isinstance(session.get("opponents"), list):
            summary["opponents"] = deepcopy(session["opponents"])
        if session.get("cup_buffs"):
            summary["cup_buffs"] = list(session["cup_buffs"])
        if session.get("rested_ids"):
            summary["rested_ids"] = list(session["rested_ids"])
        if session.get("constraint"):
            summary["constraint"] = dict(session["constraint"])
        return summary

    def _view(self, *, result: dict[str, Any] | None = None, duplicate: bool = False) -> dict[str, Any]:
        public_state = None
        summary = self._public_match_summary()
        achievements: list[dict[str, Any]] = []
        chapter_stars: dict[int, int] = {}
        endless_preview = None
        daily_challenge = None
        if self.state is not None:
            public_state = {
                key: deepcopy(self.state[key])
                for key in (
                    "version", "coach_name", "resources", "roster", "lineup", "scouts",
                    "free_scout_refresh", "cleared", "study", "attempts", "history", "repeat_clears",
                    "stage_stars", "claimed_milestones", "inventory", "achievements_claimed",
                    "club_stats", "active_cup", "cup_counter", "endless_floor", "daily_cleared",
                )
                if key in self.state
            }
            public_state["active_match"] = summary
            achievements = rules.achievement_progress(self.state, self.content)
            chapter_stars = rules.chapter_star_counts(self.state, self.content)
            endless_preview = cup.build_endless_floor(self.state, self.content)
            daily_challenge = cup.build_daily_challenge(self.state, self.content)
        return {
            "exists": self.state is not None,
            "error": self.load_error,
            "state": public_state,
            "active_match": summary,
            "content": self._public_content(),
            "stage_previews": {
                stage["id"]: rules.opponent_team(self.content, stage)
                for stage in self.content["stages"]
            },
            "stage_repeat_seq": (
                {
                    stage["id"]: int(self.state.get("repeat_clears", {}).get(stage["id"], 0))
                    for stage in self.content["stages"]
                }
                if self.state is not None
                else {}
            ),
            "chapter_stars": chapter_stars,
            "achievements": achievements,
            "endless_preview": endless_preview,
            "daily_challenge": daily_challenge,
            "result": result,
            "duplicate": duplicate,
        }

    def get_view(self) -> dict[str, Any]:
        with self._lock:
            return self._view()

    def export_save(self) -> bytes:
        with self._lock:
            if self.state is None:
                raise GameError("no_save", "还没有可以导出的存档。", 404)
            return rules.export_save_content(self.state)

    def replay_path(self, replay_id: str) -> Path:
        try:
            return self.store.replay_path(replay_id)
        except FileNotFoundError as exc:
            raise GameError("replay_not_found", "找不到这场比赛的录像。", 404) from exc

    def _duplicate_locked(self, request_id: str, digest: str) -> dict[str, Any] | None:
        if self.state is not None:
            for old in self.state["request_log"]:
                if old.get("id") == request_id:
                    if old.get("digest") != digest:
                        raise GameError("request_conflict", "该请求标识已用于另一条命令。", 409)
                    return self._view(result=old.get("result"), duplicate=True)
        return None

    @staticmethod
    def _append_request_log(state: dict[str, Any], request_id: str, digest: str, result: dict[str, Any]) -> None:
        log = state["request_log"]
        log.append({"id": request_id, "digest": digest, "result": result})
        if len(log) > 250:
            del log[:-250]

    def _session_keep_ids(self) -> set[str]:
        keep = _referenced_replay_ids(self.state) | set(self._lab_replay_ids)
        if self._active_match is not None:
            keep.update(self._active_match.get("replay_ids", []))
        return keep

    def execute(self, command: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(command, dict):
            raise GameError("invalid_command", "请求必须是 JSON 对象。")
        request_id = command.get("id")
        command_type = command.get("type")
        payload = command.get("payload", {})
        if not isinstance(request_id, str) or not REQUEST_ID_RE.fullmatch(request_id):
            raise GameError("invalid_request_id", "请求标识格式无效。")
        if not isinstance(command_type, str) or not isinstance(payload, dict):
            raise GameError("invalid_command", "命令类型和内容格式无效。")
        digest = _digest({"type": command_type, "payload": payload})

        if command_type in SESSION_COMMANDS:
            return self._execute_session_command(command_type, request_id, digest, payload)

        if command_type == "compare_tactics":
            return self._execute_compare_tactics(request_id, digest, payload)

        with self._lock:
            duplicate = self._duplicate_locked(request_id, digest)
            if duplicate is not None:
                return duplicate
            working = deepcopy(self.state)
            result: dict[str, Any] | None = None
            if command_type == "new_game":
                self._active_match = None
                self._lab_replay_ids.clear()
                name = str(payload.get("coach_name", "新晋教练")).strip()[:16] or "新晋教练"
                seed = payload.get("seed")
                if seed is None:
                    seed = time.time_ns() & 0xFFFFFFFF
                if not isinstance(seed, int):
                    raise GameError("invalid_seed", "开局种子必须是整数。")
                working = rules.new_game(self.content, seed)
                working["coach_name"] = name
                result = {"created": True}
            elif command_type == "import_save":
                self._active_match = None
                self._lab_replay_ids.clear()
                working = rules.validate_save(self.content, payload.get("save"))
                result = {"imported": True}
            elif command_type == "clear_replays":
                self._active_match = None
                self._lab_replay_ids.clear()
                cleared = self.store.clear_replays()
                if working is not None:
                    for entry in working.get("history", []):
                        if not isinstance(entry, dict):
                            continue
                        entry["replay_ids"] = []
                        for game in entry.get("games", []):
                            if isinstance(game, dict) and "replay_id" in game:
                                game["replay_id"] = ""
                result = cleared
            else:
                if working is None:
                    message = self.load_error or "还没有存档，请先开始游戏。"
                    raise GameError("save_unavailable", message, 409)
                if command_type == "refresh_scouts":
                    result = rules.refresh_scouts(working, self.content)
                elif command_type == "recruit":
                    result = rules.recruit(
                        working,
                        self.content,
                        payload.get("slot"),
                        payload.get("drop_id"),
                    )
                elif command_type == "allocate_attribute":
                    result = rules.allocate_attribute(
                        working,
                        self.content,
                        str(payload.get("athlete_id", "")),
                        str(payload.get("attribute", "")),
                    )
                elif command_type == "set_lineup":
                    rules.set_lineup(working, self.content, payload.get("lineup"))
                    result = {"saved": True}
                elif command_type == "play_stage":
                    if "lineup" in payload:
                        rules.set_lineup(working, self.content, payload.get("lineup"))
                    result = self._play_stage(working, str(payload.get("stage_id", "")))
                elif command_type == "play_friendly":
                    result = self._play_friendly(
                        working,
                        str(payload.get("athlete_id", "")),
                        str(payload.get("opponent_id", "")),
                        payload.get("athlete_tactic"),
                        payload.get("opponent_tactic"),
                    )
                elif command_type == "claim_chapter_milestone":
                    result = rules.claim_chapter_milestone(
                        working, self.content, str(payload.get("milestone_id", ""))
                    )
                elif command_type == "buy_equipment":
                    result = rules.buy_equipment(
                        working, self.content, str(payload.get("racket", ""))
                    )
                elif command_type == "equip_athlete":
                    result = rules.equip_athlete(
                        working,
                        self.content,
                        str(payload.get("athlete_id", "")),
                        racket_key=payload.get("racket") if "racket" in payload else None,
                        tension=payload.get("tension") if "tension" in payload else None,
                    )
                elif command_type == "respec_athlete":
                    result = rules.respec_athlete(
                        working, self.content, str(payload.get("athlete_id", ""))
                    )
                elif command_type == "retrain_affix":
                    result = rules.retrain_affix(
                        working,
                        self.content,
                        str(payload.get("athlete_id", "")),
                        str(payload.get("affix_key", "")),
                        slot=str(payload.get("slot", "primary")),
                    )
                elif command_type == "unlock_secondary_affix":
                    result = rules.unlock_secondary_affix(
                        working,
                        self.content,
                        str(payload.get("athlete_id", "")),
                        str(payload.get("affix_key", "")),
                    )
                elif command_type == "camp_train_athlete":
                    result = rules.camp_train_athlete(
                        working, self.content, str(payload.get("athlete_id", ""))
                    )
                elif command_type == "claim_achievement":
                    result = rules.claim_achievement(
                        working, self.content, str(payload.get("achievement_id", ""))
                    )
                elif command_type == "start_cup":
                    result = {"active_cup": cup.start_cup(working, self.content, str(payload.get("cup_id", "")))}
                elif command_type == "pick_cup_buff":
                    result = cup.pick_cup_buff(working, self.content, str(payload.get("buff_key", "")))
                elif command_type == "abandon_cup":
                    if self._active_match is not None and self._active_match.get("mode") == "cup":
                        self._active_match = None
                    result = cup.abandon_cup(working, self.content)
                else:
                    raise GameError("unknown_command", f"未知命令：{command_type}")

            if working is not None:
                self._append_request_log(working, request_id, digest, result)
                self.store.save(working)
            self.state = working
            if working is not None:
                if command_type in {"new_game", "import_save", "play_stage", "play_friendly", "clear_replays", "abandon_cup"}:
                    self.store.prune_replays(_referenced_replay_ids(working) | self._session_keep_ids())
                self.load_error = None
            return self._view(result=result)

    # ------------------------------------------------------------------
    # One-shot stage / friendly simulation (kept backwards compatible)
    # ------------------------------------------------------------------
    def _build_player_team(self, state: dict[str, Any], lineup: list[dict[str, Any]]) -> list[dict[str, Any]]:
        team = []
        for entry in lineup:
            athlete = deepcopy(rules.get_athlete(state, entry["athlete_id"]))
            athlete["tactic"] = entry["tactic"]
            athlete["serve_plan"] = entry.get("serve_plan", "auto")
            athlete["receive_plan"] = entry.get("receive_plan", "auto")
            athlete["instruction"] = entry.get("instruction", "balanced")
            team.append(athlete)
        return team

    @staticmethod
    def _repeat_seq_for(state: dict[str, Any], stage_id: str) -> int:
        if stage_id in state["cleared"]:
            return int(state.get("repeat_clears", {}).get(stage_id, 0))
        return 0

    def _play_stage(self, state: dict[str, Any], stage_id: str) -> dict[str, Any]:
        stage = self.content["_stages"].get(stage_id)
        if stage is None:
            raise GameError("stage_not_found", "找不到这个关卡。", 404)
        if rules.stage_locked(state, self.content, stage_id):
            raise GameError("stage_locked", "请先通过上一关。", 409)
        if len(state["lineup"]) != 3:
            raise GameError("invalid_lineup", "请先安排三名上场选手。", 409)
        player_team = self._build_player_team(state, state["lineup"])
        opponents = rules.opponent_team(self.content, stage)
        study = int(state["study"].get(stage_id, 0))
        battle_counter = int(state["battle_counter"]) + 1
        stage_ctx = {
            **stage,
            "_save_seed": int(state["seed"]),
            "_repeat_seq": self._repeat_seq_for(state, stage_id),
        }
        try:
            outcome = self.battle.simulate(
                stage_ctx,
                player_team,
                opponents,
                study,
                f"battle_{battle_counter:04d}",
            )
        except GameError:
            raise
        except Exception as exc:
            raise GameError("simulation_failed", f"比赛模拟失败，存档没有发生变化：{exc}", 500) from exc
        applied = rules.apply_battle_result(state, self.content, stage, outcome)
        return {
            **applied,
            "battle": outcome,
            "stage_id": stage_id,
            "games": outcome.get("games", []),
            "team_score": outcome.get("team_score", [0, 0]),
        }

    def _play_friendly(
        self,
        state: dict[str, Any],
        athlete_id: str,
        opponent_id: str,
        athlete_tactic: Any,
        opponent_tactic: Any,
    ) -> dict[str, Any]:
        if athlete_id == opponent_id:
            raise GameError("invalid_friendly", "请选择两名不同的选手进行队内对抗。", 409)
        athlete = deepcopy(rules.get_athlete(state, athlete_id))
        opponent = deepcopy(rules.get_athlete(state, opponent_id))
        for item, requested_tactic in (
            (athlete, athlete_tactic),
            (opponent, opponent_tactic),
        ):
            if requested_tactic is None:
                tactic = self.content["_types"][item["type"]]["tactic"]
            elif isinstance(requested_tactic, str) and requested_tactic in self.content["_tactics"]:
                tactic = requested_tactic
            else:
                raise GameError("invalid_tactic", "请选择有效的比赛战术。")
            item["tactic"] = tactic

        battle_counter = int(state["battle_counter"]) + 1
        token = f"friendly_{battle_counter:04d}"
        stage = {"id": token, "_save_seed": int(state["seed"]), "_repeat_seq": battle_counter}
        try:
            outcome = self.battle.simulate(
                stage,
                [athlete, athlete, athlete],
                [opponent, opponent, opponent],
                0,
                token,
            )
        except GameError:
            raise
        except Exception as exc:
            raise GameError("simulation_failed", f"比赛模拟失败，存档没有发生变化：{exc}", 500) from exc
        return rules.record_friendly_match(state, outcome, athlete_id, opponent_id)

    # ------------------------------------------------------------------
    # Interactive coach-session commands (single in-memory active session)
    # ------------------------------------------------------------------
    def _fingerprint(self, state: dict[str, Any], lineup: list[dict[str, Any]], stage_id: str) -> str:
        snap = []
        for entry in lineup:
            a = rules.get_athlete(state, entry["athlete_id"])
            snap.append({"id": a["id"], "level": a.get("level"), "type": a.get("type"), "attributes": a["attributes"]})
        return _digest({"athletes": snap, "study": int(state["study"].get(stage_id, 0))})

    def _validated_instruction(self, value: Any) -> str:
        inst = "balanced" if value is None else value
        if inst not in rules.INSTRUCTIONS:
            raise GameError("invalid_instruction", "请选择有效的临场指令。")
        return str(inst)

    def _apply_session_adjustments(
        self, session: dict[str, Any], adjustments: Any
    ) -> list[dict[str, Any]]:
        if adjustments is None:
            adjustments = {}
        if not isinstance(adjustments, dict):
            raise GameError("invalid_adjustment", "场间调整必须是对象。")
        completed_count = len(session["completed_games"])
        lineup = deepcopy(session["lineup"])
        for raw_key, patch in adjustments.items():
            try:
                index = int(str(raw_key))
            except (TypeError, ValueError) as exc:
                raise GameError("invalid_adjustment", "调整场次索引无效。") from exc
            if str(index) != str(raw_key) or index < 0 or index > 2:
                raise GameError("invalid_adjustment", "调整场次索引无效。")
            if index < completed_count or index < int(session["next_game_index"]):
                raise GameError("invalid_adjustment", "已完成的场次不能修改或重打。", 409)
            if not isinstance(patch, dict):
                raise GameError("invalid_adjustment", "单场调整内容必须是对象。")
            allowed = {"athlete_id", "tactic", "serve_plan", "receive_plan", "instruction"}
            unknown = set(patch) - allowed
            if unknown:
                raise GameError("invalid_adjustment", f"不支持的调整字段：{', '.join(sorted(unknown))}")
            item = lineup[index]
            for field in ("athlete_id", "tactic", "serve_plan", "receive_plan", "instruction"):
                if field in patch:
                    item[field] = patch[field]
        # Validate full 3-person lineup (distinct, valid enums) without mutating real save.
        validated = rules._validated_lineup({"roster": self.state["roster"]}, self.content, lineup)  # type: ignore[arg-type]
        if session.get("mode") == "cup":
            rested = set(session.get("rested_ids") or [])
            violating = [
                rules.get_athlete(self.state, item["athlete_id"])["name"]  # type: ignore[arg-type]
                for item in validated
                if item["athlete_id"] in rested
            ]
            if violating:
                raise GameError(
                    "athlete_rested",
                    f"轮换规则：{'、'.join(violating)} 上轮已出战正在休整，本轮不可替补上场。",
                    409,
                )
        elif session.get("mode") == "daily" and isinstance(session.get("daily_spec"), dict):
            cup.validate_daily_lineup(self.state, self.content, session["daily_spec"], validated)  # type: ignore[arg-type]
        result = []
        for i, entry in enumerate(validated):
            entry["instruction"] = self._validated_instruction(lineup[i].get("instruction"))
            result.append(entry)
        return result

    def _rollback_session(self, session_ref: dict[str, Any], token: int, snapshot: dict[str, Any]) -> None:
        with self._lock:
            if self._active_match is session_ref and session_ref.get("run_token") == token:
                session_ref["lineup"] = deepcopy(snapshot["lineup"])
                session_ref["status"] = "awaiting_coach"
            self.store.prune_replays(self._session_keep_ids())

    def _simulate_one_session_game(
        self,
        *,
        stage: dict[str, Any],
        lineup_after: list[dict[str, Any]],
        snapshot: dict[str, Any],
        session_ref: dict[str, Any],
        token: int,
        request_id: str,
        digest: str,
        save_working_on_progress: bool,
    ) -> dict[str, Any]:
        game_index = int(session_ref["next_game_index"])
        entry = lineup_after[game_index]
        player = deepcopy(rules.get_athlete(self.state, entry["athlete_id"]))
        player["tactic"] = entry["tactic"]
        player["serve_plan"] = entry.get("serve_plan", "auto")
        player["receive_plan"] = entry.get("receive_plan", "auto")
        player["instruction"] = entry.get("instruction", "balanced")
        if session_ref.get("cup_buffs"):
            player["cup_buffs"] = list(session_ref["cup_buffs"])
        mode = session_ref.get("mode", "stage")
        if isinstance(session_ref.get("opponents"), list) and len(session_ref["opponents"]) == 3:
            opponent = deepcopy(session_ref["opponents"][game_index])
        else:
            opponent = deepcopy(rules.opponent_team(self.content, stage)[game_index])
        study = int(session_ref["study"])
        seed = rules.scenario_seed(int(self.state["seed"]), stage["id"], game_index, int(session_ref["repeat_seq"]))
        session_id = session_ref["session_id"]

        # Lock is released here: run pure simulation (and atomic replay write) outside self._lock.
        try:
            raw = self.battle.simulate_rubber(stage, game_index, player, opponent, study, seed)
        except GameError:
            self._rollback_session(session_ref, token, snapshot)
            raise
        except Exception as exc:
            self._rollback_session(session_ref, token, snapshot)
            raise GameError("simulation_failed", f"比赛模拟失败，未结算奖励，可重试或放弃：{exc}", 500) from exc

        try:
            if isinstance(raw, dict) and isinstance(raw.get("game"), dict):
                game = deepcopy(raw["game"])
                replay = raw.get("replay")
            elif isinstance(raw, dict) and ("player_won" in raw or "score" in raw):
                game = deepcopy(raw)
                replay = None
            else:
                raise ValueError("simulate_rubber returned an invalid game payload")
            game["game"] = game_index + 1
            if not game.get("replay_id"):
                game["replay_id"] = _digest({"session": session_id, "game": game_index})
            if isinstance(replay, dict):
                self.store.write_replay(game["replay_id"], replay)
        except Exception as exc:
            self._rollback_session(session_ref, token, snapshot)
            raise GameError("simulation_failed", f"回放数据写入失败，未结算奖励：{exc}", 500) from exc

        with self._lock:
            if (
                self._active_match is not session_ref
                or session_ref.get("run_token") != token
                or session_ref.get("status") != "running"
            ):
                # Session was cancelled or replaced during simulation: discard result, never settle.
                self.store.prune_replays(self._session_keep_ids())
                raise GameError("match_cancelled", "比赛会话已被取消或替换，未发放奖励。", 409)

            session_ref["completed_games"].append(game)
            player_won = bool(game.get("player_won", False))
            session_ref["wins"][0 if player_won else 1] += 1
            if game["replay_id"] not in session_ref["replay_ids"]:
                session_ref["replay_ids"].append(game["replay_id"])
            session_ref["next_game_index"] = len(session_ref["completed_games"])
            session_ref["status"] = "awaiting_coach"
            session_ref["lineup"] = deepcopy(lineup_after)
            wins = list(session_ref["wins"])
            finished = wins[0] >= 2 or wins[1] >= 2 or len(session_ref["completed_games"]) >= 3

            working = deepcopy(self.state)
            assert working is not None
            if mode == "stage":
                rules.set_lineup(working, self.content, lineup_after)

            if finished:
                outcome = {
                    "battle_id": f"battle_{int(working['battle_counter']) + 1:04d}",
                    "won": wins[0] > wins[1],
                    "team_score": wins,
                    "games": session_ref["completed_games"],
                    "replay_ids": list(session_ref["replay_ids"]),
                }
                if mode == "cup":
                    applied = cup.apply_cup_round_result(working, self.content, lineup_after, outcome)
                elif mode == "endless":
                    applied = cup.apply_endless_result(
                        working, self.content, session_ref["endless_spec"], lineup_after, outcome
                    )
                elif mode == "daily":
                    applied = cup.apply_daily_result(
                        working, self.content, session_ref["daily_spec"], lineup_after, outcome
                    )
                else:
                    applied = rules.apply_battle_result(working, self.content, stage, outcome)
                result: dict[str, Any] = {
                    **applied,
                    "mode": mode,
                    "battle": outcome,
                    "stage_id": stage["id"],
                    "title": session_ref.get("title") or stage.get("title") or stage["id"],
                    "games": outcome["games"],
                    "team_score": wins,
                    "session_id": session_id,
                    "status": "settled",
                }
                self._append_request_log(working, request_id, digest, result)
                self.store.save(working)
                self.state = working
                self._active_match = None
                self._settled_results[session_id] = result
                while len(self._settled_results) > 8:
                    oldest = next(iter(self._settled_results))
                    del self._settled_results[oldest]
                self.store.prune_replays(_referenced_replay_ids(self.state) | set(self._lab_replay_ids))
                self.load_error = None
                return self._view(result=result)

            summary = self._public_match_summary(session_ref)
            assert summary is not None
            result = deepcopy(summary)
            self._append_request_log(working, request_id, digest, result)
            self.store.save(working)
            self.state = working
            self.load_error = None
            return self._view(result=result)

    def _execute_session_command(
        self, command_type: str, request_id: str, digest: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        with self._lock:
            duplicate = self._duplicate_locked(request_id, digest)
            if duplicate is not None:
                return duplicate

            if command_type == "cancel_stage_match":
                session = self._active_match
                requested_sid = payload.get("session_id")
                if session is not None and requested_sid and requested_sid != session["session_id"]:
                    raise GameError("session_mismatch", "指定的比赛会话不是当前进行中的会话。", 409)
                sid = requested_sid or (session["session_id"] if session else None)
                self._active_match = None
                self.store.prune_replays(_referenced_replay_ids(self.state) | set(self._lab_replay_ids))
                if self.state is not None:
                    working = deepcopy(self.state)
                    result = {"cancelled": True, "session_id": sid}
                    self._append_request_log(working, request_id, digest, result)
                    self.store.save(working)
                    self.state = working
                return self._view(result={"cancelled": True, "session_id": sid})

            if self.state is None:
                raise GameError("save_unavailable", self.load_error or "还没有存档，请先开始游戏。", 409)
            if self._active_match is not None and self._active_match.get("status") == "running":
                raise GameError("match_in_progress", "比赛正在模拟中，请稍候。", 409)

            if command_type in ("start_stage_match", "start_cup_round", "start_endless_match", "start_daily_match"):
                if self._active_match is not None and self._active_match.get("status") in ("awaiting_coach", "running"):
                    raise GameError("match_in_progress", "已有一场比赛正在进行，请先完成或放弃。", 409)
                raw_lineup = payload.get("lineup", self.state["lineup"])
                if not isinstance(raw_lineup, list) or len(raw_lineup) != 3:
                    raise GameError("invalid_lineup", "每场比赛必须安排三名选手。")

                extra_session: dict[str, Any] = {}
                if command_type == "start_stage_match":
                    mode = "stage"
                    stage_id = str(payload.get("stage_id", ""))
                    stage = self.content["_stages"].get(stage_id)
                    if stage is None:
                        raise GameError("stage_not_found", "找不到这个关卡。", 404)
                    if rules.stage_locked(self.state, self.content, stage_id):
                        raise GameError("stage_locked", "请先通过上一关。", 409)
                    validated = rules._validated_lineup(self.state, self.content, raw_lineup)
                    opponents = rules.opponent_team(self.content, stage)
                    repeat_seq = self._repeat_seq_for(self.state, stage_id)
                    study = int(self.state["study"].get(stage_id, 0))
                    title = str(stage.get("title", stage_id))
                    modifier = str(stage.get("modifier") or "")
                elif command_type == "start_cup_round":
                    mode = "cup"
                    validated = cup.validate_cup_lineup(self.state, self.content, raw_lineup)
                    active_cup = self.state["active_cup"]
                    stage, opponents = cup.cup_round_stage_spec(active_cup)
                    stage_id = stage["id"]
                    repeat_seq = int(active_cup["run_index"])
                    study = 0
                    title = stage["title"]
                    modifier = str(stage.get("modifier") or "")
                    extra_session["cup_buffs"] = list(active_cup.get("buffs") or [])
                    extra_session["rested_ids"] = list(active_cup.get("rested_ids") or [])
                elif command_type == "start_endless_match":
                    mode = "endless"
                    if "c4_05" not in self.state.get("cleared", []):
                        raise GameError("endless_locked", "通关最终首领关「世界之巅（c4_05）」后解锁无尽名人堂。", 409)
                    validated = rules._validated_lineup(self.state, self.content, raw_lineup)
                    floor_spec = cup.build_endless_floor(self.state, self.content)
                    stage = {
                        "id": floor_spec["id"],
                        "title": floor_spec["title"],
                        "modifier": floor_spec.get("modifier") or "",
                    }
                    stage_id = stage["id"]
                    opponents = deepcopy(floor_spec["opponents"])
                    repeat_seq = int(self.state["battle_counter"])
                    study = 0
                    title = floor_spec["title"]
                    modifier = str(stage.get("modifier") or "")
                    extra_session["endless_spec"] = floor_spec
                else:  # start_daily_match
                    mode = "daily"
                    seed_key = payload.get("seed_key")
                    daily_spec = cup.build_daily_challenge(
                        self.state, self.content, str(seed_key) if seed_key else None
                    )
                    validated = cup.validate_daily_lineup(self.state, self.content, daily_spec, raw_lineup)
                    stage = {
                        "id": daily_spec["id"],
                        "title": daily_spec["title"],
                        "modifier": daily_spec.get("modifier") or "",
                    }
                    stage_id = stage["id"]
                    opponents = deepcopy(daily_spec["opponents"])
                    repeat_seq = 0
                    study = 0
                    title = daily_spec["title"]
                    modifier = str(stage.get("modifier") or "")
                    extra_session["daily_spec"] = daily_spec
                    extra_session["constraint"] = dict(daily_spec["constraint"])

                session_lineup = []
                for i, item in enumerate(validated):
                    inst = self._validated_instruction(
                        raw_lineup[i].get("instruction") if isinstance(raw_lineup[i], dict) else None
                    )
                    session_lineup.append({**item, "instruction": inst})
                session_id = _digest(
                    {
                        "seed": self.state["seed"],
                        "mode": mode,
                        "stage": stage_id,
                        "counter": self.state["battle_counter"],
                        "attempts": self.state["attempts"].get(stage_id, 0),
                        "session": "coach-v3",
                    }
                )[:32]
                session_ref = {
                    "session_id": session_id,
                    "mode": mode,
                    "stage_id": stage_id,
                    "stage_spec": deepcopy(stage),
                    "title": title,
                    "modifier": modifier,
                    "opponents": opponents,
                    "base_athlete_ids": [item["athlete_id"] for item in validated],
                    "base_state_fingerprint": self._fingerprint(self.state, validated, stage_id),
                    "lineup": session_lineup,
                    "completed_games": [],
                    "wins": [0, 0],
                    "next_game_index": 0,
                    "repeat_seq": repeat_seq,
                    "study": study,
                    "status": "running",
                    "replay_ids": [],
                    "run_token": 1,
                    **extra_session,
                }
                self._active_match = session_ref
                snapshot = {"lineup": deepcopy(session_lineup), "next_game_index": 0}
                lineup_after = deepcopy(session_lineup)

            else:  # advance_stage_match
                sid = str(payload.get("session_id", ""))
                session_ref = self._active_match
                if session_ref is None:
                    cached = self._settled_results.get(sid)
                    if cached is not None:
                        working = deepcopy(self.state)
                        self._append_request_log(working, request_id, digest, cached)
                        self.store.save(working)
                        self.state = working
                        return self._view(result=cached)
                    raise GameError("match_not_found", "比赛会话不存在或已经结束。", 404)
                if session_ref["session_id"] != sid:
                    raise GameError("session_mismatch", "比赛会话标识不匹配。", 409)
                if session_ref.get("status") != "awaiting_coach":
                    raise GameError("match_state", "当前会话状态不能继续下一场。", 409)
                expected_fp = self._fingerprint(
                    self.state,
                    [{"athlete_id": aid} for aid in session_ref["base_athlete_ids"]],
                    session_ref["stage_id"],
                )
                if expected_fp != session_ref["base_state_fingerprint"]:
                    raise GameError("match_state_changed", "出场选手属性或研究已变化，请放弃本场后重新开赛。", 409)
                snapshot = {"lineup": deepcopy(session_ref["lineup"]), "next_game_index": session_ref["next_game_index"]}
                lineup_after = self._apply_session_adjustments(session_ref, payload.get("adjustments"))
                session_ref["lineup"] = deepcopy(lineup_after)
                session_ref["status"] = "running"
                session_ref["run_token"] = int(session_ref.get("run_token", 0)) + 1
                stage = session_ref.get("stage_spec") or self.content["_stages"][session_ref["stage_id"]]

        # Outside self._lock: simulate one ~2s singles rubber, then commit atomically under lock.
        return self._simulate_one_session_game(
            stage=stage,
            lineup_after=lineup_after,
            snapshot=snapshot,
            session_ref=session_ref,
            token=session_ref["run_token"],
            request_id=request_id,
            digest=digest,
            save_working_on_progress=True,
        )

    # ------------------------------------------------------------------
    # Tactical Lab: A/B deterministic comparison (no progression impact)
    # ------------------------------------------------------------------
    def _build_lab_player(self, base: dict[str, Any], plan: Any) -> dict[str, Any]:
        if not isinstance(plan, dict):
            raise GameError("invalid_lab_plan", "对照方案必须是对象。")
        tactic = str(plan.get("tactic") or self.content["_types"][base["type"]]["tactic"])
        if tactic not in self.content["_tactics"]:
            raise GameError("invalid_tactic", "请选择有效的比赛战术。")
        sp = str(plan.get("serve_plan") or "auto")
        if sp not in rules.SERVE_PLANS:
            raise GameError("invalid_serve_plan", "请选择有效的发球策略。")
        rp = str(plan.get("receive_plan") or "auto")
        if rp not in rules.RECEIVE_PLANS:
            raise GameError("invalid_receive_plan", "请选择有效的接发策略。")
        inst = self._validated_instruction(plan.get("instruction"))
        p = deepcopy(base)
        p["tactic"] = tactic
        p["serve_plan"] = sp
        p["receive_plan"] = rp
        p["instruction"] = inst
        if "racket" in plan or "tension" in plan:
            eq = dict(p.get("equipment") or {"racket": None, "tension": "medium"})
            if "racket" in plan:
                rk = str(plan.get("racket") or "").strip() or None
                if rk is not None and rk not in self.content["_rackets"]:
                    raise GameError("racket_not_found", "对照方案包含未知球拍。")
                eq["racket"] = rk
            if "tension" in plan:
                tk = str(plan.get("tension") or "medium")
                if tk not in self.content["_tensions"]:
                    raise GameError("invalid_tension", "对照方案包含未知磅数。")
                eq["tension"] = tk
            p["equipment"] = eq
        return p

    def _execute_compare_tactics(
        self, request_id: str, digest: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        with self._lock:
            duplicate = self._duplicate_locked(request_id, digest)
            if duplicate is not None:
                return duplicate
            if self.state is None:
                raise GameError("save_unavailable", self.load_error or "还没有存档，请先开始游戏。", 409)
            athlete_id = str(payload.get("athlete_id", ""))
            base_player = deepcopy(rules.get_athlete(self.state, athlete_id))
            opp_kind = str(payload.get("opponent_kind", "roster"))
            if opp_kind == "stage":
                stage_id = str(payload.get("stage_id", ""))
                stage_obj = self.content["_stages"].get(stage_id)
                if stage_obj is None:
                    raise GameError("stage_not_found", "找不到该陪练关卡。", 404)
                if stage_id not in self.state.get("cleared", []):
                    raise GameError("stage_not_cleared", "仅已通关关卡的对手可作为首领陪练靶子。", 409)
                opp_idx = int(payload.get("opponent_index", 0))
                opps = rules.opponent_team(self.content, stage_obj)
                if not 0 <= opp_idx < len(opps):
                    raise GameError("invalid_opponent", "陪练对手序号无效。")
                opponent = deepcopy(opps[opp_idx])
                opp_label = f"{stage_obj['title']} · {opponent['name']}"
            else:
                opp_id = str(payload.get("opponent_id", ""))
                if opp_id == athlete_id:
                    raise GameError("invalid_friendly", "请选择两名不同的选手进行战术对照。", 409)
                opponent = deepcopy(rules.get_athlete(self.state, opp_id))
                opp_tactic = payload.get("opponent_tactic")
                if opp_tactic is not None:
                    if str(opp_tactic) not in self.content["_tactics"]:
                        raise GameError("invalid_tactic", "对手战术无效。")
                    opponent["tactic"] = str(opp_tactic)
                else:
                    opponent["tactic"] = self.content["_types"][opponent["type"]]["tactic"]
                opp_label = opponent["name"]

            player_a = self._build_lab_player(base_player, payload.get("plan_a"))
            player_b = self._build_lab_player(base_player, payload.get("plan_b"))
            seed_val = payload.get("seed")
            if seed_val is None or str(seed_val).strip() == "":
                eff_seed = rules.scenario_seed(int(self.state["seed"]), "lab_compare", 0, int(self.state["battle_counter"]))
            else:
                try:
                    eff_seed = int(seed_val) & 0xFFFFFFFF
                except (TypeError, ValueError) as exc:
                    raise GameError("invalid_seed", "实验种子必须是整数。") from exc

        lab_stage = {"id": f"lab_{eff_seed}"}
        try:
            res_a = self.battle.simulate_rubber(lab_stage, 0, player_a, opponent, 0, eff_seed)
            res_b = self.battle.simulate_rubber(lab_stage, 0, player_b, opponent, 0, eff_seed)
        except Exception as exc:
            raise GameError("simulation_failed", f"战术对照模拟失败：{exc}", 500) from exc

        game_a, replay_a = res_a["game"], res_a.get("replay")
        game_b, replay_b = res_b["game"], res_b.get("replay")
        if isinstance(replay_a, dict):
            self.store.write_replay(game_a["replay_id"], replay_a)
        if isinstance(replay_b, dict):
            self.store.write_replay(game_b["replay_id"], replay_b)

        with self._lock:
            self._lab_replay_ids.clear()
            for g in (game_a, game_b):
                if isinstance(g.get("replay_id"), str) and g["replay_id"]:
                    self._lab_replay_ids.add(g["replay_id"])
            result = {
                "seed": eff_seed,
                "athlete_id": athlete_id,
                "opponent_label": opp_label,
                "plan_a": game_a,
                "plan_b": game_b,
            }
            if self.state is not None:
                working = deepcopy(self.state)
                self._append_request_log(working, request_id, digest, result)
                self.store.save(working)
                self.state = working
                self.store.prune_replays(self._session_keep_ids())
            return self._view(result=result)
