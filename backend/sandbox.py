"""Bot dynamic loader, timeout/exception sandbox, and perspective transformer.

Implements SPEC.md Section 3 (Side-Agnostic API) using pure Python stdlib.
Works reliably on Windows, Linux, and macOS without relying on SIGALRM.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
from pathlib import Path
import queue
import sys
import threading
import time
import types
from typing import Any, List, Optional, Tuple

from backend.physics import (
    DECISION_DT,
    PlayerState,
    ShuttleState,
    wrap_angle_pi,
)
from backend.sdk import (
    Action,
    ActionType,
    BaseBot,
    Observation,
    PlayerObs,
    ShotType,
    ShuttleObs,
)

DEFAULT_BOT_TIMEOUT_SEC: float = 0.020  # 20 ms default per-frame budget


def normalize_player_obs(player: PlayerState, side: int) -> PlayerObs:
    """Transform a player's world state into normalized frame (side in {+1, -1})."""
    yaw_norm = player.yaw if side > 0 else wrap_angle_pi(player.yaw + 3.141592653589793)
    return PlayerObs(
        x=side * player.x,
        z=side * player.z,
        vx=side * player.vx,
        vz=side * player.vz,
        yaw=yaw_norm,
        stamina=player.stamina,
        state=player.state,
        recovery_left=player.recovery_left,
    )


def normalize_shuttle_obs(shuttle: ShuttleState, side: int) -> ShuttleObs:
    """Transform shuttle world state into normalized frame (side in {+1, -1})."""
    return ShuttleObs(
        x=side * shuttle.x,
        y=shuttle.y,
        z=side * shuttle.z,
        vx=side * shuttle.vx,
        vy=shuttle.vy,
        vz=side * shuttle.vz,
    )


def build_observation(
    *,
    time_sec: float,
    phase: str,
    is_my_serve: bool,
    service_court: str,
    my_score: int,
    opp_score: int,
    my_games: int,
    opp_games: int,
    rally_shots: int,
    me: PlayerState,
    opponent: PlayerState,
    shuttle: ShuttleState,
    side: int,
    can_hit: bool,
    dt: float = DECISION_DT,
) -> Observation:
    """Construct a side-agnostic Observation for one player."""
    return Observation(
        time=time_sec,
        dt=dt,
        phase=phase,
        is_my_serve=is_my_serve,
        service_court=service_court,
        my_score=my_score,
        opp_score=opp_score,
        my_games=my_games,
        opp_games=opp_games,
        rally_shots=rally_shots,
        me=normalize_player_obs(me, side),
        opponent=normalize_player_obs(opponent, side),
        shuttle=normalize_shuttle_obs(shuttle, side),
        can_hit=can_hit,
    )


def denormalize_target(target_x: float, target_z: float, side: int) -> Tuple[float, float]:
    """Transform normalized (x', z') back to world (x, z) (involution since s^2=1)."""
    return (side * target_x, side * target_z)


def denormalize_action(action: Action, side: int) -> Action:
    """Return a copy of Action whose (target_x, target_z) is in world coordinates."""
    if action.kind == ActionType.STAY:
        return action
    wx, wz = denormalize_target(action.target_x, action.target_z, side)
    if action.kind == ActionType.MOVE_TO:
        return Action.move_to(wx, wz)
    if action.kind == ActionType.HIT and action.shot_type is not None:
        # face_angle and target_apex_m are player-local trajectory parameters,
        # invariant under the 180-deg yaw mirror.
        return Action.hit(
            action.shot_type,
            wx,
            wz,
            action.face_angle,
            target_apex_m=action.target_apex_m,
        )
    return Action.stay()


def _select_bot_class(module: types.ModuleType) -> type:
    """Pick the bot class to instantiate from a loaded strategy module."""
    # Prefer explicit Strategy class if defined in this module
    strat = getattr(module, "Strategy", None)
    if inspect.isclass(strat) and strat is not BaseBot:
        if strat.__module__ == module.__name__ or (
            hasattr(strat, "act") or hasattr(strat, "decide")
        ):
            return strat

    # Otherwise look for concrete BaseBot subclasses defined in this module
    local_subclasses: List[type] = []
    any_subclasses: List[type] = []
    for _, obj in inspect.getmembers(module, inspect.isclass):
        if obj is BaseBot:
            continue
        try:
            is_sub = issubclass(obj, BaseBot)
        except TypeError:
            is_sub = False
        if is_sub and not inspect.isabstract(obj):
            if obj.__module__ == module.__name__:
                local_subclasses.append(obj)
            else:
                any_subclasses.append(obj)

    if local_subclasses:
        return local_subclasses[0]
    if any_subclasses:
        return any_subclasses[0]

    raise ValueError(
        f"Module '{module.__name__}' does not define a Strategy or BaseBot subclass."
    )


def _instantiate_bot(cls: type, display_name: Optional[str] = None) -> BaseBot:
    bot = cls()
    if display_name and getattr(bot, "name", "UnnamedBot") == "UnnamedBot":
        bot.name = display_name
    return bot


def load_bot_from_file(path: str | Path, display_name: Optional[str] = None) -> Tuple[BaseBot, str]:
    """Dynamically load a bot class from a Python file path.

    Returns (bot_instance, bot_class_qualname).
    """
    bot_path = Path(path).resolve()
    if not bot_path.is_file():
        raise FileNotFoundError(f"Bot file not found: {bot_path}")

    # Create deterministic unique module name based on path hash
    digest = hashlib.sha1(str(bot_path).encode("utf-8")).hexdigest()[:10]
    mod_name = f"badminton_bot_{bot_path.stem}_{digest}"

    spec = importlib.util.spec_from_file_location(mod_name, str(bot_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not create module spec for: {bot_path}")

    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(mod_name, None)
        raise

    cls = _select_bot_class(module)
    bot = _instantiate_bot(cls, display_name=display_name or bot_path.stem)
    bot_class_label = f"{bot_path.stem}.{cls.__name__}"
    return (bot, bot_class_label)


def load_bot_from_source(
    source_code: str,
    label: str = "uploaded_bot",
    display_name: Optional[str] = None,
) -> Tuple[BaseBot, str]:
    """Dynamically load a bot class from raw Python source code.

    Returns (bot_instance, bot_class_qualname).
    """
    safe_stem = "".join(c if (c.isalnum() or c == "_") else "_" for c in label).strip("_") or "bot"
    digest = hashlib.sha1(source_code.encode("utf-8")).hexdigest()[:10]
    mod_name = f"badminton_upload_{safe_stem}_{digest}"

    module = types.ModuleType(mod_name)
    module.__file__ = f"<upload:{label}>"
    sys.modules[mod_name] = module
    try:
        code_obj = compile(source_code, module.__file__, "exec")
        exec(code_obj, module.__dict__)
    except Exception:
        sys.modules.pop(mod_name, None)
        raise

    cls = _select_bot_class(module)
    bot = _instantiate_bot(cls, display_name=display_name or label)
    bot_class_label = f"upload.{safe_stem}.{cls.__name__}"
    return (bot, bot_class_label)


def _safe_fallback_action(obs: Observation) -> Action:
    """Return a safe non-crashing fallback action."""
    if obs.phase == "SERVE" and obs.is_my_serve:
        tx = -1.20 if obs.service_court == "right" else 1.20
        return Action.hit(ShotType.SERVE_SHORT, tx, -2.60)
    return Action.stay()


def _coerce_action(raw: Any) -> Action:
    """Validate and coerce bot output into an Action."""
    if isinstance(raw, Action):
        return raw
    raise TypeError(f"Expected Action instance, got {type(raw).__name__}")


def _invoke_bot_act(bot: BaseBot, obs: Observation) -> Action:
    """Call bot.act(obs) (with fallback to decide(obs) if overridden)."""
    if hasattr(bot, "act"):
        return _coerce_action(bot.act(obs))
    if hasattr(bot, "decide"):
        return _coerce_action(bot.decide(obs))
    raise AttributeError(f"Bot {type(bot).__name__} implements neither act() nor decide()")


class BotRunner:
    """Wraps a Bot instance with per-frame timeout and exception isolation."""

    def __init__(
        self,
        bot: BaseBot,
        bot_class: str,
        player_id: int,
        timeout_sec: float = DEFAULT_BOT_TIMEOUT_SEC,
        use_thread_timeout: bool = True,
        max_stalled_workers: int = 3,
    ) -> None:
        self.bot = bot
        self.bot_class = bot_class
        self.player_id = player_id
        self.name = str(getattr(bot, "name", "") or bot_class)
        self.timeout_sec = max(0.001, float(timeout_sec))
        self.use_thread_timeout = use_thread_timeout
        self.max_stalled_workers = max_stalled_workers

        self.warnings: List[str] = []
        self.timeout_count: int = 0
        self.error_count: int = 0
        self.stalled_workers: int = 0

        self._req_q: Optional[queue.SimpleQueue] = None
        self._res_q: Optional[queue.SimpleQueue] = None
        self._worker: Optional[threading.Thread] = None

    def _ensure_worker(self) -> Tuple[queue.SimpleQueue, queue.SimpleQueue]:
        if self._req_q is not None and self._res_q is not None and self._worker is not None and self._worker.is_alive():
            return (self._req_q, self._res_q)

        req_q: queue.SimpleQueue = queue.SimpleQueue()
        res_q: queue.SimpleQueue = queue.SimpleQueue()

        def _loop() -> None:
            while True:
                item = req_q.get()
                if item is None:
                    break
                seq_id, kind, args = item
                try:
                    if kind == "act":
                        out = _invoke_bot_act(self.bot, args[0])
                    elif kind == "match_start":
                        fn = getattr(self.bot, "on_match_start", None)
                        out = fn(*args) if callable(fn) else None
                    elif kind == "rally_start":
                        fn = getattr(self.bot, "on_rally_start", None)
                        out = fn(*args) if callable(fn) else None
                    else:
                        out = None
                    res_q.put((seq_id, True, out))
                except Exception as exc:
                    res_q.put((seq_id, False, exc))

        worker = threading.Thread(
            target=_loop,
            name=f"bot-p{self.player_id}-{self.name}",
            daemon=True,
        )
        worker.start()
        self._req_q = req_q
        self._res_q = res_q
        self._worker = worker
        return (req_q, res_q)

    def _retire_worker(self) -> None:
        self._req_q = None
        self._res_q = None
        self._worker = None

    def close(self) -> None:
        if self._req_q is not None:
            try:
                self._req_q.put(None)
            except Exception:
                pass
        self._retire_worker()

    def _record_warning(self, msg: str) -> None:
        if len(self.warnings) < 50:
            self.warnings.append(msg)

    def _run_hook(self, kind: str, args: tuple, timeout_sec: float) -> None:
        if not self.use_thread_timeout:
            try:
                fn = getattr(self.bot, "on_match_start" if kind == "match_start" else "on_rally_start", None)
                if callable(fn):
                    fn(*args)
            except Exception as exc:
                self.error_count += 1
                self._record_warning(f"P{self.player_id} {kind} error: {exc!r}")
            return

        if self.stalled_workers >= self.max_stalled_workers:
            return

        req_q, res_q = self._ensure_worker()
        seq_id = time.perf_counter_ns()
        req_q.put((seq_id, kind, args))
        try:
            got_seq, ok, payload = res_q.get(timeout=timeout_sec)
            if got_seq != seq_id:
                return
            if not ok:
                self.error_count += 1
                self._record_warning(f"P{self.player_id} {kind} error: {payload!r}")
        except queue.Empty:
            self.timeout_count += 1
            self.stalled_workers += 1
            self._record_warning(f"P{self.player_id} {kind} timed out (>{timeout_sec*1000:.1f}ms)")
            self._retire_worker()

    def on_match_start(self, seed: int, best_of: int) -> None:
        self._run_hook("match_start", (seed, best_of), max(self.timeout_sec, 0.200))

    def on_rally_start(self, obs: Observation) -> None:
        self._run_hook("rally_start", (obs,), max(self.timeout_sec, 0.050))

    def act(self, obs: Observation) -> Tuple[Action, bool, Optional[str]]:
        """Invoke bot.act(obs) safely.

        Returns (action, failed_or_timed_out, error_reason).
        """
        if not self.use_thread_timeout:
            t0 = time.perf_counter()
            try:
                action = _invoke_bot_act(self.bot, obs)
            except Exception as exc:
                self.error_count += 1
                reason = f"exception: {exc!r}"
                self._record_warning(f"P{self.player_id} t={obs.time:.3f}s {reason}")
                return (_safe_fallback_action(obs), True, reason)
            elapsed = time.perf_counter() - t0
            if elapsed > self.timeout_sec:
                self.timeout_count += 1
                reason = f"timeout: {elapsed*1000:.2f}ms > {self.timeout_sec*1000:.1f}ms"
                self._record_warning(f"P{self.player_id} t={obs.time:.3f}s {reason}")
                return (_safe_fallback_action(obs), True, reason)
            return (action, False, None)

        if self.stalled_workers >= self.max_stalled_workers:
            self.timeout_count += 1
            return (_safe_fallback_action(obs), True, "worker_stalled")

        req_q, res_q = self._ensure_worker()
        seq_id = time.perf_counter_ns()
        req_q.put((seq_id, "act", (obs,)))
        try:
            got_seq, ok, payload = res_q.get(timeout=self.timeout_sec)
        except queue.Empty:
            self.timeout_count += 1
            self.stalled_workers += 1
            reason = f"timeout: >{self.timeout_sec*1000:.1f}ms"
            self._record_warning(f"P{self.player_id} t={obs.time:.3f}s {reason}")
            self._retire_worker()
            return (_safe_fallback_action(obs), True, reason)

        if got_seq != seq_id:
            self.timeout_count += 1
            return (_safe_fallback_action(obs), True, "stale_response")

        if not ok:
            self.error_count += 1
            reason = f"exception: {payload!r}"
            self._record_warning(f"P{self.player_id} t={obs.time:.3f}s {reason}")
            return (_safe_fallback_action(obs), True, reason)

        return (payload, False, None)
