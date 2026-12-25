"""Headless deterministic 1v1 badminton simulation engine.

Runs physics at 120 Hz (RK4) and bot decisions / replay sampling at 60 Hz,
producing replay JSON objects strictly compliant with contracts/replay.schema.json.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
import random
import time
from typing import Dict, List, Optional, Tuple
import uuid

from backend.physics import (
    check_ground_hit,
    check_net_crossing,
    clamp,
    clip_segment_to_hit_zone,
    DECISION_DT,
    DT,
    HIT_ZONE_MIN_Z,
    is_shuttle_in_reach,
    MAX_RALLY_SHOTS,
    physics_meta_dict,
    PlayerState,
    REACH_HORIZ_RADIUS,
    REACTION_TIME,
    REACH_Y_MAX,
    REACH_Y_MIN,
    rk4_step_3d,
    SERVE_HEIGHT_Y,
    ShuttleState,
    SMASH_WINDUP_TIME,
    solve_shot_velocity,
    STAMINA_MAX,
    STAMINA_RALLY_RECOVERY,
    STEPS_PER_FRAME,
    swept_segment_cylinder_intersect,
    update_player_physics,
    V_MOVE_BASE,
    WHIFF_RECOVERY_TIME,
    effective_move_speed,
)
from backend.rules import (
    is_legal_serve_landing,
    is_singles_in_bounds,
    MatchRules,
)
from backend.sandbox import (
    BotRunner,
    build_observation,
    DEFAULT_BOT_TIMEOUT_SEC,
    denormalize_action,
    denormalize_target,
)
from backend.sdk import (
    Action,
    ActionType,
    BaseBot,
    ShotType,
    STATE_SERVE_READY,
)

FRAME_LAYOUT: List[str] = [
    "t",
    "sx",
    "sy",
    "sz",
    "svx",
    "svy",
    "svz",
    "p0_x",
    "p0_z",
    "p0_yaw",
    "p0_stamina",
    "p0_state",
    "p0_swing",
    "p1_x",
    "p1_z",
    "p1_yaw",
    "p1_stamina",
    "p1_state",
    "p1_swing",
]

SERVE_READY_FRAMES: int = 6
POINT_PAUSE_FRAMES: int = 6
SERVE_SHOT_TYPES = (ShotType.SERVE_SHORT, ShotType.SERVE_LONG)


@dataclass
class MatchStats:
    """Post-match summary metrics for CLI and API reporting."""

    elapsed_wall_sec: float = 0.0
    total_frames: int = 0
    total_duration_sec: float = 0.0
    rallies: int = 0
    lets: int = 0
    total_shots: int = 0
    avg_rally_shots: float = 0.0
    winners: List[int] = field(default_factory=lambda: [0, 0])
    unforced_errors: List[int] = field(default_factory=lambda: [0, 0])
    mishits: List[int] = field(default_factory=lambda: [0, 0])
    warnings: List[str] = field(default_factory=list)


def _round4(v: float) -> float:
    r = round(v, 4)
    return 0.0 if r == 0.0 else r


def _make_frame(
    t: float,
    shuttle: ShuttleState,
    p0: PlayerState,
    p1: PlayerState,
) -> List[float | int]:
    return [
        _round4(max(0.0, t)),
        _round4(shuttle.x),
        _round4(max(0.0, shuttle.y)),
        _round4(shuttle.z),
        _round4(shuttle.vx),
        _round4(shuttle.vy),
        _round4(shuttle.vz),
        _round4(p0.x),
        _round4(p0.z),
        _round4(clamp(p0.yaw, -3.1415, 3.1415)),
        _round4(clamp(p0.stamina, 0.0, 100.0)),
        int(clamp(p0.state, 0, 4)),
        _round4(clamp(p0.swing_progress, 0.0, 1.0)),
        _round4(p1.x),
        _round4(p1.z),
        _round4(clamp(p1.yaw, -3.1415, 3.1415)),
        _round4(clamp(p1.stamina, 0.0, 100.0)),
        int(clamp(p1.state, 0, 4)),
        _round4(clamp(p1.swing_progress, 0.0, 1.0)),
    ]


def _desired_velocity_from_action(
    player: PlayerState,
    action: Action,
) -> Tuple[float, float]:
    """Convert a world-space Action into desired (vx, vz) for player dynamics."""
    if action.kind != ActionType.MOVE_TO:
        return (0.0, 0.0)
    dx = action.target_x - player.x
    dz = action.target_z - player.z
    dist = math.hypot(dx, dz)
    if dist < 0.02:
        return (0.0, 0.0)
    v_max = effective_move_speed(player.stamina)
    # Slow gently within stopping distance to reduce overshoot jitter
    slow_dist = 0.28
    speed = v_max if dist >= slow_dist else v_max * (dist / slow_dist)
    return (dx / dist * speed, dz / dist * speed)


class MatchEngine:
    """Orchestrates a complete deterministic 1v1 singles match."""

    def __init__(
        self,
        bot0: BaseBot,
        bot1: BaseBot,
        *,
        bot0_class: str = "bot0.Strategy",
        bot1_class: str = "bot1.Strategy",
        seed: int = 42,
        best_of: int = 1,
        strict_mode: bool = False,
        timeout_sec: float = DEFAULT_BOT_TIMEOUT_SEC,
        use_thread_timeout: bool = True,
        match_id: Optional[str] = None,
        created_at: Optional[str] = None,
        max_total_frames: int = 60 * 60 * 15,  # safety cap: 15 minutes
    ) -> None:
        self.seed = int(seed)
        self.rng = random.Random(self.seed)
        self.rules = MatchRules(best_of=best_of)
        self.strict_mode = bool(strict_mode)
        self.match_id = match_id or f"match-{self.seed}-{uuid.uuid4().hex[:8]}"
        self.created_at = created_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.max_total_frames = max_total_frames

        self.runners: List[BotRunner] = [
            BotRunner(bot0, bot0_class, 0, timeout_sec=timeout_sec, use_thread_timeout=use_thread_timeout),
            BotRunner(bot1, bot1_class, 1, timeout_sec=timeout_sec, use_thread_timeout=use_thread_timeout),
        ]

        self.players: List[PlayerState] = [
            PlayerState(player_id=0, x=0.85, z=2.35, yaw=math.pi),
            PlayerState(player_id=1, x=-1.15, z=-3.60, yaw=0.0),
        ]
        self.shuttle = ShuttleState()
        self.frames: List[List[float | int]] = []
        self.events: List[dict] = []
        self.stats = MatchStats()

        self.sim_time: float = 0.0
        self.frame_idx: int = -1

    def _record_frame(self) -> int:
        self.frames.append(_make_frame(self.sim_time, self.shuttle, self.players[0], self.players[1]))
        self.frame_idx = len(self.frames) - 1
        return self.frame_idx

    def _build_obs(
        self,
        player_id: int,
        phase: str,
        rally_shots: int,
        last_hitter: Optional[int],
        last_hit_time: Optional[float] = None,
    ) -> object:
        side = self.rules.player_sides[player_id]
        opp_id = 1 - player_id
        me = self.players[player_id]
        opp = self.players[opp_id]

        if phase == "SERVE":
            can_hit = (player_id == self.rules.server)
        elif phase == "RALLY":
            on_my_side = (self.shuttle.z * side) >= HIT_ZONE_MIN_Z
            reaction_ready = (
                last_hit_time is None
                or (self.sim_time - last_hit_time) >= REACTION_TIME - 1e-9
            )
            can_hit = (
                on_my_side
                and (last_hitter != player_id)
                and reaction_ready
                and (me.recovery_left <= 0.0)
                and (me.windup_left <= 0.0)
                and is_shuttle_in_reach(me, self.shuttle.pos(), 1.0)
            )
        else:
            can_hit = False

        return build_observation(
            time_sec=self.sim_time,
            phase=phase,
            is_my_serve=(phase == "SERVE" and player_id == self.rules.server),
            service_court=self.rules.current_service_court,
            my_score=self.rules.scores[player_id],
            opp_score=self.rules.scores[opp_id],
            my_games=self.rules.games[player_id],
            opp_games=self.rules.games[opp_id],
            rally_shots=rally_shots,
            me=me,
            opponent=opp,
            shuttle=self.shuttle,
            side=side,
            can_hit=can_hit,
            dt=DECISION_DT,
        )

    def _reset_positions_for_serve(self, is_new_game: bool) -> None:
        server = self.rules.server
        receiver = 1 - server
        server_side = self.rules.player_sides[server]
        receiver_side = self.rules.player_sides[receiver]
        srv_xz, rcv_xz = self.rules.current_serve_positions()

        if is_new_game:
            self.players[0].stamina = STAMINA_MAX
            self.players[1].stamina = STAMINA_MAX
        else:
            self.players[0].stamina = min(STAMINA_MAX, self.players[0].stamina + STAMINA_RALLY_RECOVERY)
            self.players[1].stamina = min(STAMINA_MAX, self.players[1].stamina + STAMINA_RALLY_RECOVERY)

        self.players[server].reset_for_serve(srv_xz[0], srv_xz[1], server_side)
        self.players[receiver].reset_for_serve(rcv_xz[0], rcv_xz[1], receiver_side)

        self.shuttle.x = srv_xz[0]
        self.shuttle.y = SERVE_HEIGHT_Y
        self.shuttle.z = srv_xz[1]
        self.shuttle.vx = 0.0
        self.shuttle.vy = 0.0
        self.shuttle.vz = 0.0

    def _award_point(
        self,
        scorer: int,
        reason: str,
        rally_shots: int,
        landing_pos: Optional[Tuple[float, float, float]],
        is_winner: bool = False,
    ) -> bool:
        new_events, new_game = self.rules.award_point(
            scorer=scorer,
            reason=reason,
            rally_shots=rally_shots,
            landing_pos=landing_pos,
            frame=max(0, self.frame_idx),
            time_sec=self.sim_time,
        )
        self.events.extend(new_events)
        self.stats.rallies += 1
        self.stats.total_shots += rally_shots
        if is_winner:
            self.stats.winners[scorer] += 1
        else:
            self.stats.unforced_errors[1 - scorer] += 1
        return new_game

    def _safe_default_serve_target(self, server_side: int, service_court: str) -> Tuple[float, float]:
        # Normalized: right -> [-2.59, 0.0], left -> [0.0, 2.59]; Z in [-6.70, -1.98]
        nx = -1.20 if service_court == "right" else 1.20
        nz = -2.60
        return denormalize_target(nx, nz, server_side)

    def _execute_serve(self) -> Tuple[bool, int, bool]:
        """Run serve ready pause and execute serve shot.

        Returns (point_ended_on_fault, rally_shots, new_game_started).
        """
        server = self.rules.server
        server_side = self.rules.player_sides[server]
        service_court = self.rules.current_service_court

        for pid in (0, 1):
            obs = self._build_obs(pid, "SERVE", 0, None)
            self.runners[pid].on_rally_start(obs)

        for _ in range(SERVE_READY_FRAMES):
            self._record_frame()
            self.sim_time += DECISION_DT
            if len(self.frames) >= self.max_total_frames:
                return (True, 1, False)

        # Record the exact serve frame before launch
        serve_frame = self._record_frame()
        srv_obs = self._build_obs(server, "SERVE", 0, None)
        rcv_obs = self._build_obs(1 - server, "SERVE", 0, None)
        self.runners[1 - server].act(rcv_obs)  # allow receiver to observe serve frame

        raw_action, failed, err_reason = self.runners[server].act(srv_obs)
        if failed and self.strict_mode:
            self.stats.warnings.append(f"Serve fault (strict) P{server}: {err_reason}")
            new_game = self._award_point(1 - server, "fault", 1, self.shuttle.pos(), is_winner=False)
            return (True, 1, new_game)

        shot_type = ShotType.SERVE_SHORT
        face_angle = 0.0
        target_apex_m: Optional[float] = None
        world_tx, world_tz = self._safe_default_serve_target(server_side, service_court)

        if not failed and raw_action.kind == ActionType.HIT and raw_action.shot_type in SERVE_SHOT_TYPES:
            world_action = denormalize_action(raw_action, server_side)
            shot_type = world_action.shot_type  # type: ignore[assignment]
            world_tx = world_action.target_x
            world_tz = world_action.target_z
            face_angle = world_action.face_angle
            target_apex_m = world_action.target_apex_m
        elif not failed and self.strict_mode:
            new_game = self._award_point(1 - server, "fault", 1, self.shuttle.pos(), is_winner=False)
            return (True, 1, new_game)

        srv_player = self.players[server]
        sol = solve_shot_velocity(
            start_pos=(srv_player.x, SERVE_HEIGHT_Y, srv_player.z),
            target_x=world_tx,
            target_z=world_tz,
            shot_type=shot_type,
            stamina=srv_player.stamina,
            reach_dist=0.0,
            player_speed=0.0,
            rng=self.rng,
            noise_enabled=True,
            face_angle=face_angle,
            target_apex_m=target_apex_m,
        )

        srv_player.stamina = max(0.0, srv_player.stamina - sol.stamina_cost)
        srv_player.trigger_swing(sol.recovery_time)
        if sol.is_mishit:
            self.stats.mishits[server] += 1

        self.shuttle.x = srv_player.x
        self.shuttle.y = SERVE_HEIGHT_Y
        self.shuttle.z = srv_player.z
        self.shuttle.vx = sol.vx
        self.shuttle.vy = sol.vy
        self.shuttle.vz = sol.vz

        self.events.append(
            {
                "frame": int(serve_frame),
                "time": _round4(self.sim_time),
                "type": "serve",
                "player": int(server),
                "shot_type": sol.shot_type.value,
                "service_court": service_court,
                "pos": [_round4(self.shuttle.x), _round4(self.shuttle.y), _round4(self.shuttle.z)],
                "vel": [_round4(sol.vx), _round4(sol.vy), _round4(sol.vz)],
                "speed": _round4(max(1e-4, sol.speed)),
                "target": [_round4(sol.target_x), _round4(sol.target_z)],
                "is_mishit": bool(sol.is_mishit),
                "stamina_after": _round4(clamp(srv_player.stamina, 0.0, 100.0)),
                "face_angle": _round4(sol.face_angle),
            }
        )

        return (False, 1, False)

    def _run_rally_loop(self) -> Tuple[bool, bool]:
        """Advance rally physics until dead ball or let.

        Returns (is_let, new_game_started).
        """
        last_hitter = self.rules.server
        last_hit_time = self.sim_time
        server = self.rules.server
        server_side = self.rules.player_sides[server]
        service_court = self.rules.current_service_court
        is_serve_flight = True
        shuttle_crossed_net = False
        rally_shots = 1

        # Advance 1 decision frame immediately after serve event so frame+1 shows flight
        actions: List[Action] = [Action.stay(), Action.stay()]
        hit_consumed: List[bool] = [False, False]
        pending_windup: Optional[Dict[str, object]] = None

        while len(self.frames) < self.max_total_frames:
            # 120 Hz physics substeps (2 per 60 Hz frame)
            for sub in range(STEPS_PER_FRAME):
                p0_pos = self.shuttle.pos()
                nx, ny, nz, nvx, nvy, nvz = rk4_step_3d(
                    self.shuttle.x,
                    self.shuttle.y,
                    self.shuttle.z,
                    self.shuttle.vx,
                    self.shuttle.vy,
                    self.shuttle.vz,
                    DT,
                )
                p1_pos = (nx, ny, nz)

                # Continuous swept-segment hit check for defender
                defender = 1 - last_hitter
                def_player = self.players[defender]
                def_side = self.rules.player_sides[defender]
                def_action = actions[defender]

                def _find_hit_in_zone() -> Optional[Tuple[float, Tuple[float, float, float]]]:
                    clipped = clip_segment_to_hit_zone(p0_pos, p1_pos, def_side)
                    if clipped is None:
                        return None
                    t_enter, t_exit, seg_p0, seg_p1 = clipped
                    sub_hit = swept_segment_cylinder_intersect(
                        seg_p0,
                        seg_p1,
                        def_player.x,
                        def_player.z,
                        REACH_HORIZ_RADIUS,
                        REACH_Y_MIN,
                        REACH_Y_MAX,
                    )
                    if sub_hit is None:
                        return None
                    tau_sub, hpos = sub_hit
                    return (t_enter + tau_sub * (t_exit - t_enter), hpos)

                hit_occurred = False
                exec_action: Optional[Action] = None
                exec_tau = 0.0
                exec_pos: Optional[Tuple[float, float, float]] = None
                exec_windup_ratio = 1.0

                if pending_windup is not None and pending_windup["player"] == defender:
                    elapsed_w = float(pending_windup["elapsed"]) + DT
                    duration_w = float(pending_windup["duration"])
                    pending_windup["elapsed"] = elapsed_w
                    hit_info = _find_hit_in_zone()
                    if hit_info is not None:
                        pending_windup["last_pos"] = hit_info[1]
                        pending_windup["last_tau"] = hit_info[0]
                        if elapsed_w >= duration_w - 1e-9:
                            exec_action = pending_windup["action"]  # type: ignore[assignment]
                            exec_tau, exec_pos = hit_info
                            exec_windup_ratio = 1.0
                            pending_windup = None
                    else:
                        # Shuttle is leaving reach before windup finishes: strike rushed
                        # from the last in-reach position with partial windup ratio.
                        exec_action = pending_windup["action"]  # type: ignore[assignment]
                        exec_pos = pending_windup["last_pos"]  # type: ignore[assignment]
                        exec_tau = 0.0
                        exec_windup_ratio = clamp(
                            max(0.0, elapsed_w - DT) / max(duration_w, 1e-6),
                            0.0,
                            1.0,
                        )
                        pending_windup = None
                elif (
                    not hit_consumed[defender]
                    and def_action.kind == ActionType.HIT
                    and def_action.shot_type is not None
                    and def_player.recovery_left <= 0.0
                    and (self.sim_time - last_hit_time) >= REACTION_TIME - 1e-9
                ):
                    hit_info = _find_hit_in_zone()
                    if hit_info is not None:
                        if def_action.shot_type == ShotType.SMASH and SMASH_WINDUP_TIME > 0.0:
                            pending_windup = {
                                "player": defender,
                                "action": def_action,
                                "elapsed": 0.0,
                                "duration": SMASH_WINDUP_TIME,
                                "last_pos": hit_info[1],
                                "last_tau": hit_info[0],
                            }
                            def_player.start_windup(SMASH_WINDUP_TIME)
                            hit_consumed[defender] = True
                        else:
                            exec_action = def_action
                            exec_tau, exec_pos = hit_info
                            exec_windup_ratio = 1.0

                if exec_action is not None and exec_pos is not None:
                    tau_hit = exec_tau
                    hit_pos = exec_pos
                    hit_occurred = True
                    hit_consumed[defender] = True
                    reach_dist = math.hypot(hit_pos[0] - def_player.x, hit_pos[2] - def_player.z)
                    player_speed = math.hypot(def_player.vx, def_player.vz)
                    req_shot = exec_action.shot_type
                    assert req_shot is not None
                    if req_shot in SERVE_SHOT_TYPES:
                        req_shot = ShotType.DRIVE

                    sol = solve_shot_velocity(
                        start_pos=hit_pos,
                        target_x=exec_action.target_x,
                        target_z=exec_action.target_z,
                        shot_type=req_shot,
                        stamina=def_player.stamina,
                        reach_dist=reach_dist,
                        player_speed=player_speed,
                        rng=self.rng,
                        noise_enabled=True,
                        face_angle=exec_action.face_angle,
                        target_apex_m=exec_action.target_apex_m,
                        windup_ratio=exec_windup_ratio,
                    )

                    def_player.stamina = max(0.0, def_player.stamina - sol.stamina_cost)
                    def_player.trigger_swing(sol.recovery_time)
                    if sol.is_mishit:
                        self.stats.mishits[defender] += 1

                    self.shuttle.x, self.shuttle.y, self.shuttle.z = hit_pos
                    self.shuttle.vx, self.shuttle.vy, self.shuttle.vz = sol.vx, sol.vy, sol.vz

                    self.events.append(
                        {
                            "frame": int(max(0, self.frame_idx)),
                            "time": _round4(self.sim_time + tau_hit * DT),
                            "type": "hit",
                            "player": int(defender),
                            "shot_type": sol.shot_type.value,
                            "pos": [_round4(hit_pos[0]), _round4(hit_pos[1]), _round4(hit_pos[2])],
                            "vel": [_round4(sol.vx), _round4(sol.vy), _round4(sol.vz)],
                            "speed": _round4(max(1e-4, sol.speed)),
                            "target": [_round4(sol.target_x), _round4(sol.target_z)],
                            "is_mishit": bool(sol.is_mishit),
                            "stamina_after": _round4(clamp(def_player.stamina, 0.0, 100.0)),
                            "face_angle": _round4(sol.face_angle),
                        }
                    )

                    last_hitter = defender
                    last_hit_time = self.sim_time + tau_hit * DT
                    is_serve_flight = False
                    shuttle_crossed_net = False
                    rally_shots += 1

                    # Rally shot cap safeguard (SPEC.md §5.5)
                    if rally_shots > MAX_RALLY_SHOTS:
                        self.stats.lets += 1
                        return (True, False)

                    # Advance remaining fraction of substep
                    rem_dt = (1.0 - tau_hit) * DT
                    if rem_dt > 1e-6:
                        r0 = self.shuttle.pos()
                        rx, ry, rz, rvx, rvy, rvz = rk4_step_3d(
                            self.shuttle.x,
                            self.shuttle.y,
                            self.shuttle.z,
                            self.shuttle.vx,
                            self.shuttle.vy,
                            self.shuttle.vz,
                            rem_dt,
                        )
                        r1 = (rx, ry, rz)
                        cr, _, xc, yc, hn = check_net_crossing(r0, r1)
                        if hn:
                            self.shuttle.x, self.shuttle.y, self.shuttle.z = xc, max(0.0, yc), 0.0
                            self.shuttle.vx = self.shuttle.vy = self.shuttle.vz = 0.0
                            new_game = self._award_point(
                                1 - last_hitter,
                                "net",
                                rally_shots,
                                (xc, max(0.0, yc), 0.0),
                                is_winner=False,
                            )
                            return (False, new_game)
                        if cr:
                            shuttle_crossed_net = True
                        self.shuttle.x, self.shuttle.y, self.shuttle.z = rx, ry, rz
                        self.shuttle.vx, self.shuttle.vy, self.shuttle.vz = rvx, rvy, rvz

                # If no hit happened, check net crossing and ground impact along p0 -> p1
                if not hit_occurred:
                    # Whiff check on second substep if defender swung near shuttle
                    if (
                        sub == STEPS_PER_FRAME - 1
                        and pending_windup is None
                        and not hit_consumed[defender]
                        and def_action.kind == ActionType.HIT
                        and def_player.recovery_left <= 0.0
                        and (self.sim_time - last_hit_time) >= REACTION_TIME - 1e-9
                        and (p1_pos[2] * def_side) >= 0.0
                        and is_shuttle_in_reach(def_player, p1_pos, 1.5)
                    ):
                        def_player.trigger_swing(WHIFF_RECOVERY_TIME)
                        hit_consumed[defender] = True

                    crossed, tau_net, x_net, y_net, hit_net = check_net_crossing(p0_pos, p1_pos)
                    hit_gnd, tau_gnd, land_pos = check_ground_hit(p0_pos, p1_pos)

                    if hit_net and (not hit_gnd or tau_net <= tau_gnd):
                        self.shuttle.x, self.shuttle.y, self.shuttle.z = x_net, max(0.0, y_net), 0.0
                        self.shuttle.vx = self.shuttle.vy = self.shuttle.vz = 0.0
                        new_game = self._award_point(
                            1 - last_hitter,
                            "net",
                            rally_shots,
                            (x_net, max(0.0, y_net), 0.0),
                            is_winner=False,
                        )
                        return (False, new_game)

                    if crossed:
                        shuttle_crossed_net = True

                    if hit_gnd:
                        lx, _, lz = land_pos
                        self.shuttle.x, self.shuttle.y, self.shuttle.z = lx, 0.0, lz
                        self.shuttle.vx = self.shuttle.vy = self.shuttle.vz = 0.0
                        if not shuttle_crossed_net:
                            new_game = self._award_point(
                                1 - last_hitter, "net", rally_shots, land_pos, is_winner=False
                            )
                        elif is_serve_flight:
                            if is_legal_serve_landing(lx, lz, server_side, service_court):
                                # Clean ace on serve
                                new_game = self._award_point(
                                    server, "in_bounds", rally_shots, land_pos, is_winner=True
                                )
                            else:
                                new_game = self._award_point(
                                    1 - server, "fault", rally_shots, land_pos, is_winner=False
                                )
                        else:
                            if is_singles_in_bounds(lx, lz):
                                new_game = self._award_point(
                                    last_hitter, "in_bounds", rally_shots, land_pos, is_winner=True
                                )
                            else:
                                new_game = self._award_point(
                                    1 - last_hitter, "out", rally_shots, land_pos, is_winner=False
                                )
                        return (False, new_game)

                    self.shuttle.x, self.shuttle.y, self.shuttle.z = nx, ny, nz
                    self.shuttle.vx, self.shuttle.vy, self.shuttle.vz = nvx, nvy, nvz

                # Update both players' physics
                for pid in (0, 1):
                    side = self.rules.player_sides[pid]
                    dvx, dvz = _desired_velocity_from_action(self.players[pid], actions[pid])
                    update_player_physics(
                        self.players[pid],
                        side,
                        dvx,
                        dvz,
                        self.shuttle.pos(),
                        DT,
                    )

                self.sim_time += DT

            # 60 Hz frame snapshot and next bot decision
            self._record_frame()
            hit_consumed = [False, False]
            for pid in (0, 1):
                obs = self._build_obs(pid, "RALLY", rally_shots, last_hitter, last_hit_time=last_hit_time)
                raw_action, failed, err_reason = self.runners[pid].act(obs)
                if failed and self.strict_mode:
                    self.stats.warnings.append(f"Rally fault (strict) P{pid}: {err_reason}")
                    new_game = self._award_point(
                        1 - pid, "fault", rally_shots, self.shuttle.pos(), is_winner=False
                    )
                    return (False, new_game)
                side = self.rules.player_sides[pid]
                actions[pid] = denormalize_action(raw_action, side)

        # Safety cap hit: finalize score and emit compliant game_end / match_end events
        if not self.rules.match_over:
            lead = (
                0
                if (self.rules.games[0], self.rules.scores[0]) >= (self.rules.games[1], self.rules.scores[1])
                else 1
            )
            self.rules.games[lead] += 1
            cur_score = [int(self.rules.scores[0]), int(self.rules.scores[1])]
            self.rules.points_per_game.append(cur_score)
            self.rules.match_over = True
            self.rules.winner = lead
            end_frame = max(0, self.frame_idx)
            end_time = _round4(self.sim_time)
            games_score = [int(self.rules.games[0]), int(self.rules.games[1])]
            self.events.append(
                {
                    "frame": end_frame,
                    "time": end_time,
                    "type": "game_end",
                    "game_index": int(self.rules.game_index),
                    "game_winner": int(lead),
                    "score": cur_score,
                    "games_score": games_score,
                }
            )
            self.events.append(
                {
                    "frame": end_frame,
                    "time": end_time,
                    "type": "match_end",
                    "winner": int(lead),
                    "games_score": games_score,
                }
            )
            self.stats.warnings.append(f"Safety frame cap reached ({self.max_total_frames}); awarded to P{lead}")
        return (False, False)

    def _emit_point_pause(self) -> None:
        for _ in range(POINT_PAUSE_FRAMES):
            self._record_frame()
            self.sim_time += DECISION_DT
            if len(self.frames) >= self.max_total_frames:
                break

    def run(self) -> Tuple[dict, MatchStats]:
        """Run the full match and return (replay_dict, stats)."""
        t0 = time.perf_counter()
        try:
            for runner in self.runners:
                runner.on_match_start(self.seed, self.rules.best_of)

            is_new_game = True
            while not self.rules.match_over and len(self.frames) < self.max_total_frames:
                self._reset_positions_for_serve(is_new_game=is_new_game)
                is_new_game = False

                faulted, _, new_game_started = self._execute_serve()
                if faulted:
                    is_new_game = new_game_started
                    if not self.rules.match_over:
                        self._emit_point_pause()
                    continue

                is_let, new_game_started = self._run_rally_loop()
                if is_let:
                    # Replay point without awarding score
                    self._emit_point_pause()
                    continue

                is_new_game = new_game_started
                if not self.rules.match_over:
                    self._emit_point_pause()
                else:
                    # Append final resting frame so all events satisfy frame < total_frames
                    self._record_frame()
        finally:
            for runner in self.runners:
                runner.close()

        # Ensure events are sorted strictly by ascending frame
        self.events.sort(key=lambda e: e["frame"])

        elapsed = time.perf_counter() - t0
        total_frames = len(self.frames)
        total_duration = _round4(self.frames[-1][0]) if self.frames else 0.0

        self.stats.elapsed_wall_sec = elapsed
        self.stats.total_frames = total_frames
        self.stats.total_duration_sec = total_duration
        self.stats.avg_rally_shots = (
            self.stats.total_shots / self.stats.rallies if self.stats.rallies > 0 else 0.0
        )
        for runner in self.runners:
            self.stats.warnings.extend(runner.warnings)

        # Ensure winner is always set (even if frame cap hit)
        winner = self.rules.winner if self.rules.winner is not None else 0

        replay: dict = {
            "schema_version": "1.0.0",
            "meta": {
                "match_id": self.match_id,
                "created_at": self.created_at,
                "best_of": self.rules.best_of,
                "seed": self.seed,
                "physics": physics_meta_dict(),
                "players": [
                    {
                        "id": 0,
                        "name": self.runners[0].name,
                        "bot_class": self.runners[0].bot_class,
                        "initial_side": 1,
                    },
                    {
                        "id": 1,
                        "name": self.runners[1].name,
                        "bot_class": self.runners[1].bot_class,
                        "initial_side": -1,
                    },
                ],
                "frame_layout": list(FRAME_LAYOUT),
                "final_score": self.rules.final_score_dict(),
                "total_duration_sec": total_duration,
                "total_frames": total_frames,
                "winner": int(winner),
            },
            "events": self.events,
            "frames": self.frames,
        }
        return (replay, self.stats)


def run_match(
    bot0: BaseBot,
    bot1: BaseBot,
    *,
    bot0_class: str = "bot0.Strategy",
    bot1_class: str = "bot1.Strategy",
    seed: int = 42,
    best_of: int = 1,
    strict_mode: bool = False,
    timeout_sec: float = DEFAULT_BOT_TIMEOUT_SEC,
    use_thread_timeout: bool = True,
    match_id: Optional[str] = None,
    created_at: Optional[str] = None,
) -> Tuple[dict, MatchStats]:
    """Convenience wrapper to simulate a match and return (replay_dict, stats)."""
    engine = MatchEngine(
        bot0,
        bot1,
        bot0_class=bot0_class,
        bot1_class=bot1_class,
        seed=seed,
        best_of=best_of,
        strict_mode=strict_mode,
        timeout_sec=timeout_sec,
        use_thread_timeout=use_thread_timeout,
        match_id=match_id,
        created_at=created_at,
    )
    return engine.run()
