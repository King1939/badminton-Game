"""Stat-driven badminton controllers with shared prediction/sweet-spot base and battle adapter."""

from __future__ import annotations

from collections import deque
import hashlib
import json
import math
from typing import Any

from bots.apex_bot import ApexBot, _predict_trajectory, _is_out_of_bounds
from bots.tactician_bot import TacticianBot
from backend.engine import run_match
from backend.game.analytics import build_diagnoses, compute_match_analytics
from backend.physics import (
    COURT_HALF_LENGTH,
    COURT_SINGLES_HALF_WIDTH,
    HIT_ZONE_MIN_Z,
    REACH_HORIZ_RADIUS,
    REACH_SWEET_RADIUS,
    REACH_SWEET_Y_MAX,
    REACH_SWEET_Y_MIN,
    REACH_Y_MAX,
    REACH_Y_MIN,
    SMASH_MIN_NET_MARGIN,
    compute_hit_deviations,
    compute_noise_sigma,
    net_height_at,
    rk4_step_3d,
)
from backend.sdk import Action, BaseBot, Observation, ShotType, STATE_SWING


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


INSTRUCTION_KEYS = frozenset({"balanced", "wide_move", "front_control", "deep_stamina"})
SERVE_PLAN_KEYS = frozenset({"auto", "short", "long", "body"})
RECEIVE_PLAN_KEYS = frozenset({"auto", "net", "push", "attack"})
BEHAVIOR_AFFIX_KEYS = frozenset(
    {"net_hunter", "slow_starter", "deficit_focus", "deep_press", "wide_move", "serve_variation"}
)

TACTIC_CENTER_Z = {"attack": 3.22, "control": 3.45, "counter": 3.95}


def _predict_shuttle(shuttle: Any, horizon: float) -> tuple[float, float]:
    """Predict future XZ using RK4 with drag (shared helper; horizon in seconds)."""
    x, y, z = shuttle.x, shuttle.y, shuttle.z
    vx, vy, vz = shuttle.vx, shuttle.vy, shuttle.vz
    remaining = max(0.0, horizon)
    step = 1.0 / 60.0
    while remaining > 0.0 and y > REACH_Y_MIN:
        dt = min(step, remaining)
        nx, ny, nz, nvx, nvy, nvz = rk4_step_3d(x, y, z, vx, vy, vz, dt)
        x, y, z, vx, vy, vz = nx, ny, nz, nvx, nvy, nvz
        remaining -= dt
    return x, z


class AthleteCapability:
    """Stat, type, trait, behavior-affix, tactic and coach-instruction weight layer."""

    def __init__(
        self,
        athlete: dict[str, Any],
        tactic: str,
        study: int = 0,
        *,
        instruction: str = "balanced",
        serve_plan: str | None = None,
        receive_plan: str | None = None,
        adaptive: bool = False,
        crunch_threshold: int = 18,
        cup_buffs: tuple[str, ...] | list[str] | frozenset[str] = (),
    ) -> None:
        self.athlete = athlete
        self.tactic = tactic if tactic in TACTIC_CENTER_Z else "control"
        self.type = athlete.get("type", "steady")
        self.attrs = {key: float(value) for key, value in athlete.get("attributes", {}).items()}
        trait_info = athlete.get("trait") or {}
        self.trait = trait_info.get("key", "") if isinstance(trait_info, dict) else ""
        affix = athlete.get("affix")
        # Legacy numeric affixes only modify the already-recorded attributes; never re-apply.
        self.behavior_affix = (
            str(affix.get("key"))
            if isinstance(affix, dict)
            and affix.get("category") == "behavior"
            and affix.get("key") in BEHAVIOR_AFFIX_KEYS
            else ""
        )
        sec_affix = athlete.get("secondary_affix")
        self.secondary_affix = (
            str(sec_affix.get("key"))
            if isinstance(sec_affix, dict)
            and sec_affix.get("category") == "behavior"
            and sec_affix.get("key") in BEHAVIOR_AFFIX_KEYS
            else ""
        )
        self.behavior_affixes = frozenset(k for k in (self.behavior_affix, self.secondary_affix) if k)

        equip = athlete.get("equipment") if isinstance(athlete.get("equipment"), dict) else {}
        self.racket = str(equip.get("racket") or "")
        tension = str(equip.get("tension") or "medium")
        self.tension = tension if tension in ("low", "medium", "high") else "medium"

        self.crunch_threshold = max(10, min(20, int(crunch_threshold)))
        self.cup_buffs = frozenset(str(b) for b in (cup_buffs or ()) if b)

        raw_study = max(0, min(2, int(study or 0)))
        if "scout_dossier" in self.cup_buffs and self.type == "learning":
            raw_study = min(2, raw_study + 1)
        # Research bonus belongs exclusively to learning-type athletes.
        self.study = raw_study if self.type == "learning" else 0
        self.effective_study = self.study
        self.study_multiplier = 1.28 if self.trait == "scholar" else 1.0
        self.study_effect = self.study * self.study_multiplier

        self.adaptive = bool(adaptive)
        self.profile_learning_rate = 2.0 if self.adaptive else 1.0
        self.profile_window = 12 if self.adaptive else 24
        self.profile_adapt_weight = 1.6 if self.adaptive else 0.65
        if self.racket == "apex_sovereign":
            self.profile_adapt_weight *= 1.12
        self._profile_opp_x: deque[float] = deque(maxlen=self.profile_window)
        self._profile_land_x: deque[float] = deque(maxlen=self.profile_window)

        self.instruction = instruction if instruction in INSTRUCTION_KEYS else "balanced"
        sp = serve_plan if serve_plan is not None else athlete.get("serve_plan", "auto")
        rp = receive_plan if receive_plan is not None else athlete.get("receive_plan", "auto")
        self.serve_plan = sp if sp in SERVE_PLAN_KEYS else "auto"
        self.receive_plan = rp if rp in RECEIVE_PLAN_KEYS else "auto"

        anticipation_bonus = self.study_effect * 5.0 + (4.0 if self.type == "learning" else 0.0)
        self.effective_anticipation = self.attrs.get("anticipation", 50.0) + anticipation_bonus
        center = TACTIC_CENTER_Z.get(self.tactic, 3.45)
        self.CENTER_Z = _clamp(center + (self.attrs.get("anticipation", 50.0) - 50.0) * 0.0008, 3.10, 4.10)
        # Counter's rally-recovery anchor on court (its nominal ready stance CENTER_Z stays deep).
        self._counter_home_z = 3.04
        self.clear_apex_sweet = 2.95
        self.smash_z_limit = 3.45 if self.tactic == "attack" else (3.40 if self.tactic == "counter" else 3.25)
        self.CENTER_X = 0.0
        self.name = str(athlete.get("name", "选手"))

        self._seed = 1
        self._decision_counter = 0
        self._last_my_score = 0
        self._last_opp_score = 0
        self._consecutive_losses = 0
        self._serve_counter = 0
        self._awaiting_receive = False
        self._rally_hit_count = 0
        self._incoming_seq = 0
        self._intercept_cache: dict[str, Any] | None = None
        self._prev_shuttle_vz: float | None = None
        self._move_goal: tuple[float, float] | None = None
        self._swing_wait_frames = 0
        self._smash_lock_until = -1.0
        self._last_own_shot: ShotType | None = None
        self._last_own_hit_time = -99.0
        self._side_flip = 1

    def set_instruction(self, instruction: str) -> None:
        self.instruction = instruction if instruction in INSTRUCTION_KEYS else "balanced"

    def on_match_start(self, seed: int, best_of: int) -> None:
        self._seed = int(seed) & 0xFFFFFFFF
        self._decision_counter = 0
        self._last_my_score = 0
        self._last_opp_score = 0
        self._consecutive_losses = 0
        self._serve_counter = 0
        self._awaiting_receive = False
        self._rally_hit_count = 0
        self._incoming_seq = 0
        self._intercept_cache = None
        self._prev_shuttle_vz = None
        self._move_goal = None
        self._swing_wait_frames = 0
        self._smash_lock_until = -1.0
        self._last_own_shot = None
        self._last_own_hit_time = -99.0
        self._profile_opp_x.clear()
        self._profile_land_x.clear()

    def on_rally_start(self, obs: Observation) -> None:
        self._awaiting_receive = obs.phase == "SERVE" and not obs.is_my_serve
        self._rally_hit_count = 0
        self._intercept_cache = None
        self._prev_shuttle_vz = None
        self._move_goal = None
        self._swing_wait_frames = 0
        self._smash_lock_until = -1.0
        self._last_own_shot = None

    def _roll(self) -> float:
        self._decision_counter += 1
        value = (self._seed * 1664525 + self._decision_counter * 1013904223 + 0x9E3779B9) & 0xFFFFFFFF
        return value / 4294967296.0

    def _has_affix(self, key: str) -> bool:
        return key in self.behavior_affixes

    def _effective_composure(self, obs: Observation | None = None) -> float:
        comp = self.attrs.get("composure", 50.0)
        if (
            obs is not None
            and self.trait == "clutch"
            and max(int(obs.my_score), int(obs.opp_score)) >= self.crunch_threshold
        ):
            comp += 14.0
        if obs is not None and "clutch_nerves" in self.cup_buffs:
            comp += 6.0
        return comp

    def _poise(self, obs: Observation | None = None) -> float:
        return _clamp(self._effective_composure(obs) / 100.0, 0.0, 1.3)

    def _power(self) -> float:
        return _clamp(self.attrs.get("power", 50.0) / 100.0, 0.0, 1.0)

    def _fatigue(self, physical_stamina: float) -> float:
        """0 = fresh, 1 = exhausted. Higher stamina attribute fades later."""
        stamina_attr = self.attrs.get("stamina", 50.0)
        threshold = max(14.0, 58.0 - stamina_attr * 0.33)
        fatigue = _clamp(1.0 - physical_stamina / threshold, 0.0, 1.0)
        if stamina_attr > 35.0:
            # Attribute growth above the fine baseline deepens the reserve,
            # while baseline behaviour stays byte-for-byte unchanged.
            fatigue *= max(0.55, 1.0 - 0.008 * (stamina_attr - 35.0))
        if self.trait == "wall":
            fatigue *= 0.62
        if self.tactic == "counter":
            fatigue *= 0.88
        if self.racket == "fortress_arc":
            fatigue *= 0.92
        elif self.racket in ("blade_power", "apex_sovereign"):
            fatigue *= 1.04
        if "stamina_gel" in self.cup_buffs:
            fatigue *= 0.90
        return _clamp(fatigue, 0.0, 1.0)

    def _pace_factor(self, physical_stamina: float) -> float:
        # Quantized so desired speed stays constant for long stretches; a
        # continuously changing pace would trigger engine braking drain.
        fatigue = self._fatigue(physical_stamina)
        if fatigue < 0.08:
            return 1.0
        if fatigue < 0.20:
            return 0.96
        if fatigue < 0.35:
            return 0.90
        return 0.82

    def _observe_score(self, obs: Observation) -> None:
        my_score, opp_score = int(obs.my_score), int(obs.opp_score)
        if my_score == self._last_my_score and opp_score == self._last_opp_score:
            return
        if opp_score > self._last_opp_score and my_score == self._last_my_score:
            self._consecutive_losses += 1
        elif my_score > self._last_my_score and opp_score == self._last_opp_score:
            self._consecutive_losses = 0
        self._last_my_score, self._last_opp_score = my_score, opp_score

    def _pressure(self, obs: Observation) -> float:
        pressure = 0.0
        if self._consecutive_losses >= 2:
            pressure += 0.20 + 0.08 * min(2, self._consecutive_losses - 2)
        deficit = int(obs.opp_score) - int(obs.my_score)
        if deficit >= 3:
            pressure += min(0.26, 0.04 * deficit)
        if int(obs.my_score) >= self.crunch_threshold or int(obs.opp_score) >= self.crunch_threshold:
            pressure += 0.24 * (1.25 - min(1.0, self._poise(obs)))
        if self._has_affix("deficit_focus") and deficit >= 4:
            pressure *= 0.5
        if "clutch_nerves" in self.cup_buffs:
            pressure *= 0.82
        return _clamp(pressure, 0.0, 1.0)

    # ------------------------------------------------------------------
    # Geometry and sweet-spot helpers (all coordinates normalized: own Z > 0)
    # ------------------------------------------------------------------
    @staticmethod
    def _dist_to_point(obs: Observation, x: float, z: float) -> float:
        return math.hypot(x - obs.me.x, z - obs.me.z)

    def _contact_metrics(self, obs: Observation) -> tuple[float, float]:
        return self._dist_to_point(obs, obs.shuttle.x, obs.shuttle.z), float(obs.shuttle.y)

    def _in_sweet_zone(self, obs: Observation) -> bool:
        d, y = self._contact_metrics(obs)
        return d <= 0.74 and (REACH_SWEET_Y_MIN + 0.01) <= y <= (REACH_SWEET_Y_MAX - 0.02)

    def _balanced_stance(self, obs: Observation) -> bool:
        d, y = self._contact_metrics(obs)
        speed = math.hypot(obs.me.vx, obs.me.vz)
        return d <= 0.76 and 0.88 <= y <= 2.34 and obs.me.recovery_left <= 0.01 and speed < 2.6

    def _short_points(self, obs: Observation, frames: int = 8) -> list[tuple[float, float, float, float, float]]:
        """Short RK4 prediction [(t, x, y, z, horiz_dist_to_player)] for 0..frames decision frames."""
        out: list[tuple[float, float, float, float, float]] = []
        x, y, z = obs.shuttle.x, obs.shuttle.y, obs.shuttle.z
        vx, vy, vz = obs.shuttle.vx, obs.shuttle.vy, obs.shuttle.vz
        dt = 1.0 / 60.0
        for k in range(frames + 1):
            if k > 0:
                x, y, z, vx, vy, vz = rk4_step_3d(x, y, z, vx, vy, vz, dt)
            out.append((k * dt, x, y, z, math.hypot(x - obs.me.x, z - obs.me.z)))
        return out

    def _can_full_windup_smash(self, obs: Observation) -> bool:
        """True when a 0.10s smash windup can finish above net margin and inside reach."""
        me, sh = obs.me, obs.shuttle
        if me.stamina < 20.0 or me.recovery_left > 0.01:
            return False
        x, y, z, vx, vy, vz = sh.x, sh.y, sh.z, sh.vx, sh.vy, sh.vz
        for _ in range(4):
            x, y, z, vx, vy, vz = rk4_step_3d(x, y, z, vx, vy, vz, 0.025)
        if z < 0.35 or y < net_height_at(_clamp(x, -3.05, 3.05)) + SMASH_MIN_NET_MARGIN + 0.10:
            return False
        if math.hypot(x - me.x, z - me.z) > 0.90:
            return False
        return True

    def should_swing_now(self, obs: Observation) -> bool:
        """Sweet-spot timing gate: wait briefly for a clearly better contact, never stall.

        Shared by ordinary and legendary controllers. Decided solely from geometry,
        1-3 frame RK4 lookahead and a small wait counter (no random rolls).
        """
        if obs.phase != "RALLY" or not obs.can_hit:
            return False
        sh, me = obs.shuttle, obs.me
        d = math.hypot(sh.x - me.x, sh.z - me.z)
        y = sh.y
        speed = math.hypot(me.vx, me.vz)
        if y < 0.60:
            return True
        # Emergency: next decision frame would leave reach cylinder or drop near floor.
        pts = self._short_points(obs, frames=3)
        next_d = pts[1][4]
        next_y = pts[1][2]
        if next_d > 1.00 or next_y < 0.44:
            return True
        if y > 2.50:
            # Above sweet band: wait 1-4 frames for the ball to descend into it if safe.
            if self._swing_wait_frames >= 4 and 0.84 <= pts[1][4] <= 0.95:
                return True
            return self._swing_wait_frames >= 8 and d <= 0.96
        if sh.z <= 2.35 and y >= 1.45 and d <= 0.80 and speed <= 3.2:
            return True
        if 0.86 <= y <= 2.42 and d <= 0.78 and speed <= 3.2:
            return True
        if d <= 0.84 and 0.65 <= y <= 2.48 and self._swing_wait_frames >= 3:
            return True
        # Shuttle is passing beyond us: last clean chance inside the envelope.
        if next_d > d + 0.03 and d <= 0.88 and 0.58 <= y <= 2.50:
            return True
        return self._swing_wait_frames >= 10 and d <= 0.92 and 0.48 <= y <= 2.55

    # ------------------------------------------------------------------
    # Stamina-budget movement with hysteresis and stand-still recovery
    # ------------------------------------------------------------------
    def _speed_budget_factor(self) -> tuple[float, float]:
        """Return (cruise_factor, approach_factor) shaped by the speed attribute.

        Higher speed reaches the chosen intercept point sooner (larger approach speed
        and wider lookahead reach) without sprinting at 5.6 m/s during cruising.
        """
        spd = _clamp(self.attrs.get("speed", 50.0) / 100.0, 0.0, 1.3)
        stam = _clamp(self.attrs.get("stamina", 50.0) / 100.0, 0.0, 1.2)
        ant = _clamp(self.attrs.get("anticipation", 50.0) / 100.0, 0.0, 1.2)
        # Stamina above the fine baseline buys no raw speed, only a wider
        # walking-recovery window in _recover (keeps baseline pacing neutral).
        endurance = 1.0
        readiness = _clamp(1.0 + 0.20 * max(0.0, ant - 0.33), 0.90, 1.15)
        cruise = (0.92 + 0.16 * spd) * endurance * readiness
        approach = (0.78 + 0.44 * spd) * endurance * readiness
        return cruise, approach

    def _budget_move(
        self,
        obs: Observation,
        target_x: float,
        target_z: float,
        dist_goal: float = 0.12,
        *,
        apply_hysteresis: bool = True,
        urgent: bool = False,
        time_left: float | None = None,
        walk: bool = False,
    ) -> Action:
        tx = _clamp(target_x, -2.52, 2.52)
        tz = _clamp(target_z, 0.55, 6.40)
        if apply_hysteresis:
            hyst = _clamp(0.18 - self.attrs.get("speed", 50.0) * 0.0007, 0.12, 0.18)
            if self.trait == "fox":
                hyst *= 0.65
            if self.type == "agile":
                hyst *= 0.82
            if self._move_goal is not None:
                gx, gz = self._move_goal
                if math.hypot(tx - gx, tz - gz) < hyst:
                    tx, tz = gx, gz
                else:
                    self._move_goal = (tx, tz)
            else:
                self._move_goal = (tx, tz)

        me = obs.me
        dx, dz = tx - me.x, tz - me.z
        dist = math.hypot(dx, dz)
        if dist <= dist_goal:
            return Action.stay()
        if urgent or (time_left is not None and time_left < 0.13 and dist > 1.5):
            return Action.move_to(tx, tz)

        # Discrete constant-velocity pace bands prevent per-frame des_speed oscillation
        # (which otherwise triggers engine braking drain every frame).
        # Band 1.4 m/s sits below the 1.5 m/s regen threshold (+2/s stamina while walking);
        # band ~3.05 m/s keeps quadratic sprint drain tiny (~0.5/s).
        c_fac, m_fac = self._speed_budget_factor()
        pace = self._pace_factor(me.stamina)
        need = 0.0
        if time_left is not None and time_left > 0.03:
            need = max(0.0, dist - 0.32) / max(0.05, time_left - 0.01)
        bands = (1.4, round(2.3 * m_fac * pace, 2), round(3.05 * m_fac * pace, 2))
        if walk and need <= 1.7:
            target_band = bands[0]
        else:
            target_band = bands[2]
            for b in bands:
                if need <= b * 1.02:
                    target_band = b
                    break
            if need <= bands[0] * 1.25 and dist < 0.85:
                target_band = bands[0]
        cur_band = getattr(self, "_pace_band", None)
        if cur_band is not None and target_band != cur_band:
            # Hysteresis on band switches to avoid alternating between adjacent bands.
            if cur_band in bands and bands.index(target_band) < bands.index(cur_band) and need > cur_band * 0.90:
                target_band = cur_band
        self._pace_band = target_band
        des = target_band
        off = _clamp(0.28 * des / 5.6, 0.045, 0.27)
        if dist <= off:
            return Action.move_to(tx, tz)
        return Action.move_to(me.x + dx / dist * off, me.z + dz / dist * off)

    def _move_paced(self, obs: Observation, target_x: float, target_z: float, *, tight: bool = False) -> Action:
        """Compatibility wrapper around budget movement (no 5.45 cap, no 0.23m steps)."""
        return self._budget_move(obs, target_x, target_z, 0.06 if tight else 0.14)

    def _note_incoming_profile(self, obs: Observation, land_x: float, land_z: float) -> None:
        self._profile_opp_x.append(obs.opponent.x)
        self._profile_land_x.append(land_x)

    def _ensure_intercept(self, obs: Observation) -> dict[str, Any]:
        """Compute once per incoming shot and cache intercept point, landing and let-go flag.

        Anticipation controls the forward trajectory horizon and cached position error.
        """
        sh = obs.shuttle
        is_new = (
            self._intercept_cache is None
            or int(obs.rally_shots) != int(self._intercept_cache.get("rally_shots", -999))
            or (self._prev_shuttle_vz is not None and self._prev_shuttle_vz < -0.4 and sh.vz > 0.4)
        )
        self._prev_shuttle_vz = sh.vz
        if not is_new:
            assert self._intercept_cache is not None
            return self._intercept_cache

        self._incoming_seq += 1
        self._swing_wait_frames = 0
        self._move_goal = None
        ant_norm = _clamp(self.effective_anticipation / 100.0, 0.0, 1.4)
        horizon = 1.15 + 0.011 * self.effective_anticipation
        if self.effective_anticipation > 33.0:
            horizon += 0.020 * (self.effective_anticipation - 33.0)
        horizon = _clamp(horizon, 1.35, 2.90)
        pred = _predict_trajectory(sh, max_time=horizon)
        _, m_fac = self._speed_budget_factor()
        brisk_speed = 3.05 * m_fac * self._pace_factor(obs.me.stamina)

        best_score = -1e9
        best_pt: tuple[float, float, float] | None = None
        # Non-mishit contact envelope extends down to y~0.43 (mishit below 0.43);
        # restricting to y>=0.95 discarded reachable deep drives and forced floor fallback.
        for pt in pred.points:
            if pt.t < 0.02 or not (0.45 <= pt.z <= 6.30 and abs(pt.x) <= 2.58):
                continue
            if not (0.50 <= pt.y <= 2.55):
                continue
            stand_x, stand_z = pt.x, pt.z + 0.04
            dist = math.hypot(stand_x - obs.me.x, stand_z - obs.me.z)
            travel_window = max(0.04, pt.t - 0.05)  # leave margin for frame latency
            req_v = max(0.0, dist - 0.42) / travel_window
            if req_v > brisk_speed * 1.18:
                continue  # genuinely unreachable before ball passes here
            # Among on-time points prefer comfortable contact height and earliest safe meeting.
            comfort = abs(pt.y - 1.65) + (0.0 if pt.y >= 0.95 else (0.95 - pt.y) * 1.6)
            req_pen = max(0.0, req_v - brisk_speed * 0.72) * 1.8
            score = -(comfort * 1.1 + req_pen + pt.t * 0.35 + dist * 0.12)
            if score > best_score:
                best_score = score
                best_pt = (stand_x, stand_z, pt.t)

        if best_pt is None:
            # Last-resort reachable trajectory point above floor (never raw floor landing).
            cand = [p for p in pred.points if 0.45 <= p.z <= 6.30 and 0.45 <= p.y <= 2.58]
            if cand:
                p = min(cand, key=lambda q: math.hypot(q.x - obs.me.x, q.z - obs.me.z) + q.t * 0.8)
                ix, iz, best_t = p.x, p.z + 0.04, p.t
            else:
                ix = _clamp(pred.land_x, -2.5, 2.5)
                iz = _clamp(pred.land_z, 0.60, 6.3)
                best_t = max(0.1, pred.land_t)
        else:
            ix, iz, best_t = best_pt

        # Anticipation-dependent cached error (fixed for this incoming shot, never per-frame).
        err_amp = max(0.008, 0.095 - 0.068 * ant_norm)
        if ant_norm > 0.33:
            err_amp = max(0.004, err_amp - 0.15 * (ant_norm - 0.33))
        if self.type == "learning":
            err_amp *= 0.90
        mix = ((self._seed ^ (self._incoming_seq * 2654435761)) & 0xFFFFFFFF) / 4294967296.0
        mix2 = ((self._seed * 2246822519 ^ (self._incoming_seq * 3266489917)) & 0xFFFFFFFF) / 4294967296.0
        ix = _clamp(ix + (mix * 2.0 - 1.0) * err_amp, -2.45, 2.45)
        iz = _clamp(iz + (mix2 * 2.0 - 1.0) * err_amp * 0.7, 0.85, 6.30)

        let_go = bool(pred.net_hit or (sh.vz > -0.2 and _is_out_of_bounds(pred, margin=0.12)))
        self._note_incoming_profile(obs, pred.land_x, pred.land_z)
        self._intercept_cache = {
            "rally_shots": int(obs.rally_shots),
            "x": ix,
            "z": iz,
            "land_x": pred.land_x,
            "land_z": pred.land_z,
            "land_t": pred.land_t,
            "arrive_time": obs.time + best_t,
            "let_go": let_go,
        }
        return self._intercept_cache

    def _home_target(self, obs: Observation) -> tuple[float, float]:
        home_z = self.CENTER_Z
        if self._last_own_shot is not None and obs.time - self._last_own_hit_time < 2.8:
            if self._last_own_shot in (ShotType.SMASH, ShotType.DRIVE) and self.tactic == "attack":
                home_z = 2.80
            elif self._last_own_shot in (ShotType.DROP, ShotType.NET) and self.tactic == "control":
                home_z = 3.00
        if self.instruction == "front_control":
            home_z -= 0.22
        if self.type == "agile" and home_z > 2.4:
            home_z -= 0.05
        if self.tactic == "counter":
            # Keep instruction/type offsets relative to counter's recovery anchor.
            home_z = self._counter_home_z + (home_z - self.CENTER_Z)
        mean_land_x = (
            sum(self._profile_land_x) / len(self._profile_land_x) if self._profile_land_x else 0.0
        )
        home_x = _clamp(mean_land_x * 0.16 * self.profile_adapt_weight, -0.45, 0.45)
        return home_x, _clamp(home_z, 2.50, 4.15)

    def _move_to_shuttle(self, obs: Observation) -> Action:
        cache = self._ensure_intercept(obs)
        if cache["let_go"]:
            return Action.stay()
        ta = max(0.0, float(cache["arrive_time"]) - obs.time)
        d = math.hypot(cache["x"] - obs.me.x, cache["z"] - obs.me.z)
        return self._budget_move(obs, cache["x"], cache["z"], 0.10, urgent=(ta < 0.32 and d > 1.4))

    def _recover(self, obs: Observation) -> Action:
        if obs.me.state == STATE_SWING and obs.me.recovery_left > 0.10:
            return Action.stay()
        hx, hz = self._home_target(obs)
        dist_home = math.hypot(hx - obs.me.x, hz - obs.me.z)
        # Return briskly from deep/wide displacements, walk (regen) once nearly home.
        # Counter values energy conservation most (wider walk-regen band, gentler return).
        is_counter = self.tactic == "counter"
        stamina_edge = max(0.0, self.attrs.get("stamina", 50.0) / 100.0 - 0.35)
        walk_band = (1.10 if is_counter else 0.95) + 1.0 * stamina_edge
        rec_time = 0.62 if is_counter else 0.55
        return self._budget_move(
            obs,
            hx,
            hz,
            0.25,
            walk=(dist_home <= walk_band),
            time_left=None if dist_home <= walk_band else rec_time,
        )

    # ------------------------------------------------------------------
    # Serve and receive plans
    # ------------------------------------------------------------------
    def _act_serve(self, obs: Observation) -> Action:
        if not obs.is_my_serve:
            self._awaiting_receive = True
            return Action.stay()
        plan = self.serve_plan
        if plan == "auto":
            if self.tactic == "attack":
                plan = "long" if ((self._seed + self._serve_counter) % 5 == 0) else "short"
            elif self.tactic == "counter":
                plan = "body" if (self._serve_counter % 2 == 1) else "short"
            else:
                plan = "short"
        self._serve_counter += 1
        self._move_goal = None
        right = obs.service_court == "right"
        sign_x = -1.0 if right else 1.0
        if plan == "long":
            tz_long = -5.58 if "serve_mastery" in self.cup_buffs else -5.45
            return Action.hit(ShotType.SERVE_LONG, sign_x * 1.85, tz_long, face_angle=6.0)
        if plan == "body":
            return Action.hit(ShotType.SERVE_SHORT, sign_x * 0.78, -2.50, face_angle=-2.0)
        # short: tight to the front service line, deterministic inner/outer variation when requested.
        if (
            self._has_affix("serve_variation")
            or self.racket == "gilded_crest"
            or "serve_mastery" in self.cup_buffs
        ):
            abs_x = 0.55 if (self._serve_counter % 2 == 0) else 1.72
        else:
            abs_x = 1.40
        tz_short = -2.28 if "serve_mastery" in self.cup_buffs else -2.35
        return Action.hit(ShotType.SERVE_SHORT, sign_x * abs_x, tz_short, face_angle=-2.0)

    def _receive_override(self, weights: dict[ShotType, float], obs: Observation) -> None:
        if not self._awaiting_receive or self.receive_plan == "auto":
            return
        y = obs.shuttle.y
        boost = 1.15 if "receive_sharp" in self.cup_buffs else 1.0
        if self.receive_plan == "net":
            weights[ShotType.NET] = weights.get(ShotType.NET, 1.0) + 55.0 * boost
            weights[ShotType.DROP] = weights.get(ShotType.DROP, 1.0) + 40.0 * boost
            weights[ShotType.SMASH] = weights.get(ShotType.SMASH, 1.0) * 0.2
        elif self.receive_plan == "push":
            weights[ShotType.CLEAR] = weights.get(ShotType.CLEAR, 1.0) + 50.0 * boost
            weights[ShotType.DRIVE] = weights.get(ShotType.DRIVE, 1.0) + 38.0 * boost
            weights[ShotType.NET] = weights.get(ShotType.NET, 1.0) * 0.15
            weights[ShotType.DROP] = weights.get(ShotType.DROP, 1.0) * 0.25
        elif self.receive_plan == "attack":
            if y >= 1.85 and self._dist_to_point(obs, obs.shuttle.x, obs.shuttle.z) <= 0.85:
                weights[ShotType.SMASH] = weights.get(ShotType.SMASH, 1.0) + 55.0 * boost
                weights[ShotType.DRIVE] = weights.get(ShotType.DRIVE, 1.0) + 25.0 * boost
            else:
                # Low/off-balance return of serve: push flat/deep instead of forcing a smash.
                weights[ShotType.DRIVE] = weights.get(ShotType.DRIVE, 1.0) + 50.0 * boost
                weights[ShotType.SMASH] = 0.5

    # ------------------------------------------------------------------
    # Tactic-first candidate weights + clean modifier pipeline
    # ------------------------------------------------------------------
    def _base_weights(self, obs: Observation) -> dict[ShotType, float]:
        y = obs.shuttle.y
        d, _ = self._contact_metrics(obs)
        opp = obs.opponent
        opp_deep = opp.z < -3.75
        opp_front = opp.z > -2.6
        opp_stunned = opp.recovery_left >= 0.14
        sweet = self._in_sweet_zone(obs)
        passive = (not sweet and y < 1.6) or d > 0.78 or obs.me.stamina < 32.0
        low_y = y < 1.05

        w: dict[ShotType, float] = {
            ShotType.SMASH: 4.0,
            ShotType.DRIVE: 18.0,
            ShotType.CLEAR: 20.0,
            ShotType.DROP: 14.0,
            ShotType.NET: 4.0,
            ShotType.LOB: 2.0,
        }

        if y >= 2.0 and d <= 0.90:
            if self.tactic == "attack":
                w.update(SMASH=66.0, DRIVE=22.0, CLEAR=7.0, DROP=7.0, NET=1.0, LOB=0.5)
            elif self.tactic == "control":
                w.update(SMASH=11.0, DRIVE=16.0, CLEAR=38.0, DROP=26.0, NET=3.0, LOB=1.0)
                if opp_stunned or abs(opp.x) > 1.1:
                    w[ShotType.SMASH] += 20.0
            else:
                # Counter-punch high balls with flat drives, fewer smashes than attack.
                w.update(SMASH=28.0, DRIVE=46.0, CLEAR=7.0, DROP=7.0, NET=1.0, LOB=0.5)
                if opp_stunned or opp_front:
                    w[ShotType.SMASH] += 6.0
        elif self.tactic == "control":
            if opp_deep:
                w.update(SMASH=2.0, DRIVE=16.0, CLEAR=24.0, DROP=42.0, NET=12.0, LOB=2.0)
            elif opp_front:
                w.update(SMASH=2.0, DRIVE=15.0, CLEAR=54.0, DROP=8.0, NET=2.0, LOB=4.0)
            else:
                # Even mid-rally lateral/depth variation.
                w.update(SMASH=4.0, DRIVE=20.0, CLEAR=27.0, DROP=25.0, NET=8.0, LOB=3.0)
        elif self.tactic == "attack":
            if low_y:
                w.update(SMASH=0.5, DRIVE=30.0, CLEAR=14.0, DROP=24.0, NET=5.0, LOB=10.0)
            else:
                w.update(SMASH=18.0 if y >= 1.80 else 2.0, DRIVE=38.0, CLEAR=13.0, DROP=18.0, NET=6.0, LOB=3.0)
        else:  # counter: absorb passive/low balls with flat drives, counter-punch like attack
            if passive or low_y:
                w.update(SMASH=0.5, DRIVE=58.0, CLEAR=20.0, DROP=4.0, NET=0.5, LOB=8.0)
            else:
                w.update(SMASH=18.0 if y >= 1.80 else 2.0, DRIVE=38.0, CLEAR=13.0, DROP=18.0, NET=6.0, LOB=3.0)

        # Physical feasibility gates on candidate types before modifiers.
        # Smashes from deep back-court (z > 3.4) are weak and leave 0.5s recovery open.
        smash_z_limit = self.smash_z_limit
        if y < 1.95 or d > 0.88 or obs.shuttle.z > smash_z_limit or obs.me.recovery_left > 0.01 or not self._can_full_windup_smash(obs):
            w[ShotType.SMASH] = 0.0
        if y < 1.10 or obs.shuttle.z > 2.6:
            w[ShotType.NET] *= 0.15
        # Never gift soft short drops from deep back-court: prefer deep clear/drive reset.
        if obs.shuttle.z > 3.35 and self.tactic != "control" or obs.shuttle.z > 3.85:
            w[ShotType.DROP] *= 0.18
            w[ShotType.NET] *= 0.15
        if passive:
            w[ShotType.SMASH] *= 0.45 if self.tactic != "attack" else 0.65
        return w

    def _apply_weight_modifiers(self, w: dict[ShotType, float], obs: Observation) -> dict[ShotType, float]:
        sweet = self._in_sweet_zone(obs)
        d, y = self._contact_metrics(obs)
        fatigue = self._fatigue(obs.me.stamina)
        pressure = self._pressure(obs)
        poise = self._poise(obs)

        # Attribute modifiers.
        w[ShotType.SMASH] *= 0.72 + 0.56 * (self.attrs.get("power", 50.0) / 100.0)
        w[ShotType.DRIVE] *= 0.85 + 0.30 * (self.attrs.get("power", 50.0) / 100.0)
        tech = _clamp(self.attrs.get("technique", 50.0) / 100.0, 0.0, 1.0)
        tech_edge = max(0.0, tech - 0.34)
        if tech_edge > 0.0 and not sweet and (y < 1.55 or d > 0.78):
            # Better technique avoids forcing low-percentage flat drives from
            # awkward contacts; it transitions through clear/drop instead.
            w[ShotType.DRIVE] *= 1.0 - 1.50 * tech_edge
            w[ShotType.CLEAR] *= 1.0 + 2.00 * tech_edge
            w[ShotType.DROP] *= 1.0 + 1.20 * tech_edge
        if fatigue > 0.2:
            w[ShotType.SMASH] *= max(0.30, 1.0 - fatigue * (0.55 if self.tactic != "attack" else 0.36))
            w[ShotType.CLEAR] *= 1.0 + 0.25 * fatigue
            w[ShotType.LOB] *= 1.0 + 0.20 * fatigue
        if pressure > 0.05:
            # Low composure under pressure: either over-cautious or impulsive.
            volatility = max(0.0, 0.85 - poise) * pressure
            r = self._roll()
            if r < volatility * 0.5:
                w[ShotType.SMASH] *= 1.35
                w[ShotType.DRIVE] *= 1.15
            elif r < volatility:
                w[ShotType.CLEAR] *= 1.30
                w[ShotType.LOB] *= 1.25

        # Type non-zero passives.
        if self.type == "attack":
            if y >= 2.0 and d <= 0.9:
                w[ShotType.SMASH] *= 1.22
                w[ShotType.DRIVE] *= 1.10
        elif self.type == "steady":
            if not sweet or y < 1.15:
                w[ShotType.CLEAR] *= 1.24
                w[ShotType.DRIVE] *= 1.16
                w[ShotType.SMASH] *= 0.72
        elif self.type == "learning":
            # Base reading bonus exists even at study == 0; research layers scale on top.
            w[ShotType.CLEAR] *= 1.04 + 0.035 * self.study_effect
            w[ShotType.DROP] *= 1.04 + 0.035 * self.study_effect
        elif self.type == "agile":
            if obs.shuttle.z < 2.6 and y >= 1.05:
                w[ShotType.NET] *= 1.25
                w[ShotType.DRIVE] *= 1.08

        # Trait modifiers (conditional, matching descriptions).
        if self.trait == "cannon" and y >= 2.0 and self._balanced_stance(obs):
            w[ShotType.SMASH] *= 1.22
            w[ShotType.DRIVE] *= 1.15
        if self.trait == "wall" and (fatigue > 0.25 or not sweet):
            w[ShotType.CLEAR] *= 1.14
            w[ShotType.DRIVE] *= 1.08

        # Behavior affix weights (~2-4% style nudge plus focused candidate bump).
        if self._has_affix("net_hunter") and obs.shuttle.z < 1.85 and 0.95 <= y <= 2.15 and d <= 0.75:
            w[ShotType.NET] *= 1.45
            w[ShotType.DROP] *= 1.28
            w[ShotType.SMASH] *= 0.80
        if self._has_affix("slow_starter"):
            total_score = int(obs.my_score) + int(obs.opp_score)
            if total_score >= 12 and y >= 2.0 and d <= 0.85:
                w[ShotType.SMASH] *= 1.16
        if self._has_affix("wide_move") and abs(obs.opponent.x) < 0.6 and d <= 0.85 and y >= 1.05:
            w[ShotType.DRIVE] *= 1.10
            w[ShotType.DROP] *= 1.10
            w[ShotType.CLEAR] *= 1.08

        # Equipment trade-off modifiers (only applied when racket/tension is non-default).
        if self.racket == "blade_power":
            if y >= 2.0 and sweet:
                w[ShotType.SMASH] *= 1.10
            elif not sweet:
                w[ShotType.CLEAR] *= 0.95
        elif self.racket == "silk_control":
            w[ShotType.SMASH] *= 0.92
            if not sweet:
                w[ShotType.DRIVE] *= 0.90
                w[ShotType.CLEAR] *= 1.08
            else:
                w[ShotType.DROP] *= 1.08
                w[ShotType.NET] *= 1.08
        elif self.racket == "wing_speed":
            if obs.shuttle.z < 3.4:
                w[ShotType.DRIVE] *= 1.10
                w[ShotType.NET] *= 1.06
        elif self.racket == "fortress_arc":
            w[ShotType.SMASH] *= 0.94
            if not sweet or fatigue > 0.2:
                w[ShotType.CLEAR] *= 1.08
                w[ShotType.LOB] *= 1.06
        elif self.racket == "gilded_crest":
            if pressure <= 0.05:
                w[ShotType.CLEAR] *= 1.03
                w[ShotType.DROP] *= 1.03

        if self.tension == "low":
            if not sweet:
                w[ShotType.CLEAR] *= 1.10
                w[ShotType.LOB] *= 1.08
                w[ShotType.DRIVE] *= 0.92
        elif self.tension == "high":
            if sweet and self._balanced_stance(obs):
                w[ShotType.DRIVE] *= 1.05

        # Cup temporary tactical buff weights.
        if "net_pressure" in self.cup_buffs and obs.shuttle.z < 2.6 and y >= 1.0:
            w[ShotType.NET] *= 1.12
            w[ShotType.DROP] *= 1.10

        # Opponent profile adaptation (legend learns faster and adapts stronger).
        if len(self._profile_opp_x) >= 3:
            mean_opp_x = sum(self._profile_opp_x) / len(self._profile_opp_x)
            w[ShotType.DRIVE] *= 1.0 + 0.04 * self.profile_adapt_weight
            if abs(mean_opp_x) > 0.6:
                w[ShotType.CLEAR] *= 1.0 + 0.05 * self.profile_adapt_weight

        # Coach instruction weights (moderate ~8-12% shifts).
        if self.instruction == "wide_move":
            w[ShotType.DRIVE] *= 1.08
            w[ShotType.DROP] *= 1.10
            w[ShotType.CLEAR] *= 1.06
        elif self.instruction == "front_control":
            w[ShotType.DROP] *= 1.16
            w[ShotType.NET] *= 1.16
        elif self.instruction == "deep_stamina":
            w[ShotType.CLEAR] *= 1.14
            w[ShotType.LOB] *= 1.10
            w[ShotType.SMASH] *= 0.86

        self._receive_override(w, obs)
        return {k: max(0.0, float(v)) for k, v in w.items()}

    def _choose_from_weights(self, weights: dict[ShotType, float]) -> ShotType:
        order = (ShotType.SMASH, ShotType.DRIVE, ShotType.CLEAR, ShotType.DROP, ShotType.NET, ShotType.LOB)
        total = sum(weights.get(st, 0.0) for st in order)
        if total <= 1e-9:
            return ShotType.DRIVE
        pick = self._roll() * total
        acc = 0.0
        for st in order:
            acc += weights.get(st, 0.0)
            if pick <= acc:
                return st
        return order[-1]

    def _choose_shot(self, obs: Observation) -> Action:
        weights = self._apply_weight_modifiers(self._base_weights(obs), obs)
        shot = self._choose_from_weights(weights)

        y = obs.shuttle.y
        d, _ = self._contact_metrics(obs)
        sweet = self._in_sweet_zone(obs)
        balanced = self._balanced_stance(obs)
        tech = self.attrs.get("technique", 50.0) / 100.0
        power = self._power()
        poise = self._poise(obs)
        pressure = self._pressure(obs)
        fatigue = self._fatigue(obs.me.stamina)

        opp = obs.opponent
        proj_opp_x = _clamp(opp.x + 0.22 * opp.vx, -2.3, 2.3)
        if proj_opp_x > 0.18:
            side = -1.0
        elif proj_opp_x < -0.18:
            side = 1.0
        else:
            self._side_flip *= -1
            side = float(self._side_flip)

        # Safety width: technique & composure expand controlled width in sweet/balanced spots only.
        width_factor = 0.80 + 0.20 * tech + 0.06 * poise
        if not sweet:
            width_factor = min(width_factor, 0.88)
        if pressure > 0.0:
            p_penalty = 0.07 + 0.05 * poise
            if self.racket == "gilded_crest":
                p_penalty *= 0.80
            width_factor -= pressure * p_penalty
            vol = max(0.0, 0.8 - poise) * pressure
            jitter = (self._roll() - 0.5) * 1.6 * vol
        else:
            jitter = (self._roll() - 0.5) * 0.10 * (1.0 - min(1.0, poise))
        if self._has_affix("slow_starter") and (obs.my_score + obs.opp_score) < 12:
            width_factor = min(width_factor, 0.84)
        if self.type == "steady" and not sweet:
            width_factor = min(width_factor, 0.86)
        if self.trait == "craft" and sweet and balanced:
            width_factor += 0.07
        if self.racket == "silk_control" and sweet and balanced:
            width_factor += 0.04
        elif self.racket == "apex_sovereign" and sweet:
            width_factor += 0.025
        if self.tension == "low" and sweet:
            width_factor -= 0.02
        elif self.tension == "high":
            if sweet and balanced:
                width_factor += 0.03
            elif not sweet:
                width_factor -= 0.02

        abs_tx = 1.85 * width_factor + jitter
        tx = side * abs_tx
        face = 0.0
        apex: float | None = None
        tz = -5.5

        smash_z_limit = self.smash_z_limit
        if shot == ShotType.SMASH and (y < 1.95 or obs.shuttle.z > smash_z_limit or not self._can_full_windup_smash(obs)):
            # Never force a smash on a low/passive/deep ball (receive attack falls back to flat drive).
            shot = ShotType.DRIVE if (y >= 1.05 and self._awaiting_receive) else ShotType.CLEAR
            if self._awaiting_receive and self.receive_plan == "attack":
                shot = ShotType.DRIVE

        if shot == ShotType.SMASH:
            # Power controls face closure and depth monotonically; technique offsets part of the risk.
            face = -10.0 - (power - 0.5) * 12.0 + (tech - 0.5) * 3.0
            tz = -4.95 - (power - 0.5) * 0.75
            if y < 2.05:
                face += 2.5
            if self.trait == "cannon" and y >= 2.0 and balanced:
                face -= 1.8
                tz -= 0.18
            if self.racket == "blade_power" and y >= 2.0 and sweet:
                face -= 1.2
                tz -= 0.14
            elif self.racket == "wing_speed":
                face += 1.2
            if self._has_affix("net_hunter") and obs.shuttle.z < 1.85:
                tz -= 0.25
        elif shot == ShotType.DRIVE:
            face = -6.0 - (power - 0.5) * 10.0 + (tech - 0.5) * 2.0
            tz = -5.25 - (power - 0.5) * 0.75
            if self.instruction == "wide_move":
                abs_tx = min(2.20, abs(tx) + 0.14)
                tx = side * abs_tx
        elif shot == ShotType.CLEAR:
            face = 12.0 + (1.0 - power) * 3.0
            tz = -5.85 - (power - 0.5) * 0.40
            # Fast flat attacking clear on normal contacts; higher arc when passive/fatigued.
            apex = self.clear_apex_sweet if (sweet and fatigue <= 0.4) else 3.45
            if fatigue > 0.55 and obs.me.stamina < 18.0:
                apex = 3.8
                face = 13.0
        elif shot == ShotType.DROP:
            face = -4.0 - (power - 0.5) * 4.0 + (tech - 0.5) * 2.0
            tz = -1.62 if opp.z < -3.8 else -1.85
            if self.instruction == "front_control":
                tz = max(tz, -1.48)
        elif shot == ShotType.NET:
            face = 2.0 if y < 1.35 else -1.0
            tz = -1.26
            abs_tx = min(abs_tx, 1.55)
            tx = side * abs_tx
        else:  # LOB
            face = 14.0
            tz = -5.85
            apex = 4.25

        if self._awaiting_receive:
            if self.receive_plan == "net":
                if shot in (ShotType.NET, ShotType.DROP):
                    tz = -1.30 if shot == ShotType.NET else -1.42
                    tx = _clamp(tx, -1.65, 1.65)
                    face = max(face, -2.0)
            elif self.receive_plan == "push" and shot in (ShotType.CLEAR, ShotType.DRIVE):
                tz = -5.65 if shot == ShotType.DRIVE else -5.85
                if shot == ShotType.CLEAR:
                    apex = 3.15
            elif self.receive_plan == "attack":
                if shot in (ShotType.SMASH, ShotType.DRIVE):
                    tz = min(tz, -5.35)
                elif shot == ShotType.CLEAR:
                    # Low/off-balance fallback for attack receive: flat push, not loopy weak clear.
                    shot = ShotType.DRIVE
                    tz, face, apex = -5.65, -7.0, None

        # deep_press, baseline_wall buff, and wide_move behavior affixes.
        if (self._has_affix("deep_press") or "baseline_wall" in self.cup_buffs) and balanced and shot in (ShotType.CLEAR, ShotType.DRIVE):
            depth_mul = 1.04 if self._has_affix("deep_press") else 1.025
            tz = max(-6.15, tz * depth_mul)
            if shot == ShotType.CLEAR:
                face = max(face, 11.0)
        if (
            self._has_affix("wide_move")
            and abs(opp.x) < 0.6
            and d <= 0.85
            and y >= 1.05
            and shot != ShotType.SMASH
        ):
            far_side = -1.0 if opp.x >= 0.0 else 1.0
            tx = far_side * min(2.20, abs(tx) + 0.22)

        # Never place targets on illegal side or on top of net/sideline.
        if shot in (ShotType.DROP, ShotType.NET):
            tz = _clamp(tz, -2.20 if shot == ShotType.DROP else -1.60, -1.15)
            tx = _clamp(tx, -2.10, 2.10)
        else:
            tz = _clamp(tz, -6.15, -2.05)
            tx = _clamp(tx, -2.32, 2.32)
        if shot not in (ShotType.CLEAR, ShotType.LOB):
            apex = None

        # Contact-noise-aware safety margin: under bad reach/stamina contact sigma grows,
        # so pull lateral/depth targets inward to avoid avoidable out-of-bounds errors.
        dr, dh, is_mish = compute_hit_deviations(d, y, obs.me.stamina)
        ps = math.hypot(obs.me.vx, obs.me.vz)
        sigma = compute_noise_sigma(shot, obs.me.stamina, dr, dh, ps, is_mish, face_angle=face)
        max_tx = max(0.55, 2.59 - max(0.20, 2.2 * sigma))
        max_depth = max(3.0, 6.70 - max(0.22, 2.2 * sigma))
        tx = _clamp(tx, -max_tx, max_tx)
        if shot not in (ShotType.DROP, ShotType.NET):
            tz = max(-max_depth, tz)
        return Action.hit(shot, tx, tz, face, target_apex_m=apex)


class AthleteBot(AthleteCapability, BaseBot):
    """Unified prediction + sweet-spot controller used by all non-legacy athletes."""

    name = "CoachAthleteBot"

    def __init__(
        self,
        athlete: dict[str, Any],
        tactic: str,
        study: int = 0,
        *,
        instruction: str = "balanced",
        serve_plan: str | None = None,
        receive_plan: str | None = None,
        crunch_threshold: int = 18,
        cup_buffs: tuple[str, ...] | list[str] | frozenset[str] = (),
    ) -> None:
        AthleteCapability.__init__(
            self,
            athlete,
            tactic,
            study=study,
            instruction=instruction,
            serve_plan=serve_plan,
            receive_plan=receive_plan,
            adaptive=False,
            crunch_threshold=crunch_threshold,
            cup_buffs=cup_buffs,
        )

    def act(self, obs: Observation) -> Action:
        self._observe_score(obs)
        if obs.phase == "SERVE":
            return self._act_serve(obs)
        if obs.phase != "RALLY":
            return Action.stay()
        if obs.time < self._smash_lock_until:
            # Hold balance through the 0.10s smash windup so speed cap doesn't miss the shuttle.
            return Action.stay()

        sh = obs.shuttle
        cache = self._ensure_intercept(obs)
        incoming = (sh.vz > 0.30) or (sh.z > 0.3 and sh.vz > -0.3)
        # Never chase clear out-of-bounds shuttles or shots dying into the net.
        if incoming and cache["let_go"]:
            return Action.stay()

        if obs.can_hit and incoming:
            if self.should_swing_now(obs):
                action = self._choose_shot(obs)
                if action.shot_type == ShotType.SMASH:
                    self._smash_lock_until = obs.time + 0.15
                self._last_own_shot = action.shot_type
                self._last_own_hit_time = obs.time
                self._rally_hit_count += 1
                self._awaiting_receive = False
                self._swing_wait_frames = 0
                self._move_goal = None
                return action
            self._swing_wait_frames += 1
            # Move to the near-term sweet contact spot (not the shuttle's current spot).
            pts = self._short_points(obs, frames=3)
            best = min(pts[1:], key=lambda p: abs(p[2] - 1.65) + p[4] * 0.5)
            return self._budget_move(obs, best[1], best[3], 0.40, apply_hysteresis=False, time_left=0.14)

        if incoming:
            tx, tz = float(cache["x"]), float(cache["z"])
            ta = max(0.0, float(cache["arrive_time"]) - obs.time)
            return self._budget_move(obs, tx, tz, 0.10, time_left=ta)
        return self._recover(obs)


class AdaptiveAthleteBot(AthleteBot):
    """Legendary controller: same shared prediction/sweet-spot base, faster habit adaptation."""

    def __init__(
        self,
        athlete: dict[str, Any],
        tactic: str,
        study: int = 0,
        *,
        instruction: str = "balanced",
        serve_plan: str | None = None,
        receive_plan: str | None = None,
        crunch_threshold: int = 18,
        cup_buffs: tuple[str, ...] | list[str] | frozenset[str] = (),
    ) -> None:
        super().__init__(
            athlete,
            tactic,
            study=study,
            instruction=instruction,
            serve_plan=serve_plan,
            receive_plan=receive_plan,
            crunch_threshold=crunch_threshold,
            cup_buffs=cup_buffs,
        )
        self.adaptive = True
        self.profile_learning_rate = 2.0
        self.profile_window = 12
        self.profile_adapt_weight = 1.6 * (1.12 if self.racket == "apex_sovereign" else 1.0)
        self._profile_opp_x = deque(maxlen=self.profile_window)
        self._profile_land_x = deque(maxlen=self.profile_window)


class TacticianAthleteBot(TacticianBot):
    """Legacy explicit bot='tactician' binding kept for old saves (attributes applied natively)."""

    def __init__(self, athlete: dict[str, Any], tactic: str, study: int = 0, **_: Any) -> None:
        TacticianBot.__init__(self)
        self.athlete = athlete
        self.tactic = tactic


class ApexAthleteBot(ApexBot):
    """Legacy explicit bot='apex' binding kept for old saves."""

    def __init__(self, athlete: dict[str, Any], tactic: str, study: int = 0, **_: Any) -> None:
        ApexBot.__init__(self)
        self.athlete = athlete
        self.tactic = tactic


def _controller_key(athlete: dict[str, Any]) -> str:
    explicit = athlete.get("bot")
    if explicit in ("apex", "tactician", "adaptive", "sample"):
        return str(explicit)
    return "adaptive" if athlete.get("quality") == "legend" else "athlete"


def _controller_label(athlete: dict[str, Any]) -> str:
    key = _controller_key(athlete)
    if key == "athlete":
        return "coach.athlete"
    if key == "adaptive" or athlete.get("quality") == "legend" and key in ("apex", "adaptive"):
        return "coach.legend.adaptive"
    return f"coach.legacy.{key}"


def make_athlete_bot(
    athlete: dict[str, Any],
    tactic: str,
    study: int = 0,
    *,
    instruction: str | None = None,
    serve_plan: str | None = None,
    receive_plan: str | None = None,
    crunch_threshold: int = 18,
    cup_buffs: tuple[str, ...] | list[str] | frozenset[str] = (),
) -> BaseBot:
    """Choose the controller from explicit legacy bot binding or shared base + legend adaptation."""

    key = _controller_key(athlete)
    inst = instruction if instruction is not None else str(athlete.get("instruction", "balanced"))
    sp = serve_plan if serve_plan is not None else athlete.get("serve_plan")
    rp = receive_plan if receive_plan is not None else athlete.get("receive_plan")
    if key == "apex":
        return ApexAthleteBot(athlete, tactic, study=study)
    if key == "tactician":
        return TacticianAthleteBot(athlete, tactic, study=study)
    cls = AdaptiveAthleteBot if key == "adaptive" else AthleteBot
    return cls(
        athlete,
        tactic,
        study=study,
        instruction=inst,
        serve_plan=sp,
        receive_plan=rp,
        crunch_threshold=crunch_threshold,
        cup_buffs=cup_buffs,
    )


class BattleAdapter:
    def __init__(self, store: Any) -> None:
        self.store = store

    @staticmethod
    def _digest(value: Any) -> str:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    @staticmethod
    def _equipment_plan(athlete: dict[str, Any]) -> dict[str, str] | None:
        equip = athlete.get("equipment")
        if not isinstance(equip, dict):
            return None
        racket = str(equip.get("racket") or "")
        tension = str(equip.get("tension") or "medium")
        if not racket and tension == "medium":
            return None
        return {"racket": racket, "tension": tension}

    @staticmethod
    def _secondary_affix_key(athlete: dict[str, Any]) -> str | None:
        sec = athlete.get("secondary_affix")
        if isinstance(sec, dict) and sec.get("category") == "behavior" and sec.get("key") in BEHAVIOR_AFFIX_KEYS:
            return str(sec["key"])
        return None

    def simulate_rubber(
        self,
        stage: dict[str, Any],
        game_index: int,
        player: dict[str, Any],
        opponent: dict[str, Any],
        study: int,
        scenario_seed: int,
    ) -> dict[str, Any]:
        """Simulate a single singles rubber (21-point Bo1, or Bo3 on decider_bo3 G3)."""
        from backend.game.rules import BATTLE_ENGINE_VERSION, scenario_seed as make_seed

        game_index = int(game_index)
        eff_seed = int(scenario_seed) if scenario_seed is not None else make_seed(0, stage["id"], game_index)
        p_study = max(0, min(2, int(study or 0))) if player.get("type") == "learning" else 0
        modifier = str(stage.get("modifier") or "")
        best_of = 3 if (modifier == "decider_bo3" and game_index == 2) or stage.get("_force_bo3") else 1
        crunch_threshold = 14 if modifier == "early_crunch" else 18
        p_cup_buffs = sorted({str(b) for b in (player.get("cup_buffs") or ()) if b})

        p_plan: dict[str, Any] = {
            "name": player["name"],
            "quality": player["quality"],
            "bot": _controller_key(player),
            "type": player["type"],
            "tactic": player.get("tactic", "control"),
            "serve_plan": player.get("serve_plan", "auto"),
            "receive_plan": player.get("receive_plan", "auto"),
            "instruction": player.get("instruction", "balanced"),
            "attributes": player["attributes"],
            "trait": player.get("trait", {}),
            "affix_key": (player.get("affix") or {}).get("key")
            if isinstance(player.get("affix"), dict) and player.get("affix", {}).get("category") == "behavior"
            else None,
        }
        p_sec = self._secondary_affix_key(player)
        if p_sec:
            p_plan["secondary_affix_key"] = p_sec
        p_eq = self._equipment_plan(player)
        if p_eq:
            p_plan["equipment"] = p_eq
        if p_cup_buffs:
            p_plan["cup_buffs"] = p_cup_buffs

        o_plan: dict[str, Any] = {
            "name": opponent["name"],
            "quality": opponent["quality"],
            "bot": _controller_key(opponent),
            "type": opponent["type"],
            "tactic": opponent.get("tactic", "control"),
            "serve_plan": opponent.get("serve_plan", "auto"),
            "receive_plan": opponent.get("receive_plan", "auto"),
            "instruction": opponent.get("instruction", "balanced"),
            "attributes": opponent["attributes"],
            "trait": opponent.get("trait", {}),
            "affix_key": (opponent.get("affix") or {}).get("key")
            if isinstance(opponent.get("affix"), dict) and opponent.get("affix", {}).get("category") == "behavior"
            else None,
        }
        o_sec = self._secondary_affix_key(opponent)
        if o_sec:
            o_plan["secondary_affix_key"] = o_sec

        plan: dict[str, Any] = {
            "stage": stage["id"],
            "game": game_index,
            "player": p_plan,
            "opponent": o_plan,
            "study": p_study,
        }
        if best_of != 1:
            plan["best_of"] = best_of
        if crunch_threshold != 18:
            plan["crunch_threshold"] = crunch_threshold

        replay_id = self._digest({"engine": BATTLE_ENGINE_VERSION, "seed": eff_seed, "plan": plan})
        p_cfg, o_cfg = plan["player"], plan["opponent"]
        bot0 = make_athlete_bot(
            player,
            p_cfg["tactic"],
            study=p_study,
            instruction=p_cfg["instruction"],
            serve_plan=p_cfg["serve_plan"],
            receive_plan=p_cfg["receive_plan"],
            crunch_threshold=crunch_threshold,
            cup_buffs=p_cup_buffs,
        )
        bot1 = make_athlete_bot(
            opponent,
            o_cfg["tactic"],
            study=0,
            instruction=o_cfg["instruction"],
            serve_plan=o_cfg["serve_plan"],
            receive_plan=o_cfg["receive_plan"],
            crunch_threshold=crunch_threshold,
        )
        replay, stats = run_match(
            bot0,
            bot1,
            bot0_class=_controller_label(player),
            bot1_class=_controller_label(opponent),
            seed=eff_seed,
            best_of=best_of,
            strict_mode=False,
            timeout_sec=1.0,
            use_thread_timeout=False,
            match_id=replay_id,
            created_at="2026-01-01T00:00:00Z",
        )
        meta = replay["meta"]
        player_won = int(meta["winner"]) == 0
        points_per_game = meta["final_score"]["points_per_game"]
        score = points_per_game[-1]
        game: dict[str, Any] = {
            "game": game_index + 1,
            "player_id": player["id"],
            "opponent_id": opponent["id"],
            "player_name": player["name"],
            "opponent_name": opponent["name"],
            "player_tactic": plan["player"]["tactic"],
            "opponent_tactic": plan["opponent"]["tactic"],
            "serve_plan": plan["player"]["serve_plan"],
            "receive_plan": plan["player"]["receive_plan"],
            "instruction": plan["player"]["instruction"],
            "player_won": player_won,
            "score": [int(score[0]), int(score[1])],
            "replay_id": replay_id,
            "seed": eff_seed,
        }
        if best_of > 1:
            game["best_of"] = best_of
            game["game_sets"] = [int(meta["final_score"]["games"][0]), int(meta["final_score"]["games"][1])]
            game["set_scores"] = [[int(s[0]), int(s[1])] for s in points_per_game]
        analytics = compute_match_analytics(replay)
        game["analytics"] = analytics
        game["diagnoses"] = build_diagnoses(
            str(player["name"]),
            str(opponent["name"]),
            game["score"],
            game["player_tactic"],
            analytics,
            player_won,
        )
        return {"game": game, "replay": replay}

    def simulate(
        self,
        stage: dict[str, Any],
        player_team: list[dict[str, Any]],
        opponents: list[dict[str, Any]],
        study: int,
        battle_token: str,
    ) -> dict[str, Any]:
        """One-shot best-of-three team tie (also used by legacy callers and scripts)."""
        from backend.game.rules import scenario_seed

        save_seed = int(stage.get("_save_seed", stage.get("save_seed", 2026)))
        repeat_seq = int(stage.get("_repeat_seq", 0))
        games: list[dict[str, Any]] = []
        replay_ids: list[str] = []
        wins = [0, 0]
        for game_index in range(3):
            seed = scenario_seed(save_seed, stage["id"], game_index, repeat_seq)
            one = self.simulate_rubber(
                stage,
                game_index,
                player_team[game_index],
                opponents[game_index],
                study,
                seed,
            )
            game = one["game"]
            self.store.write_replay(game["replay_id"], one["replay"])
            games.append(game)
            replay_ids.append(game["replay_id"])
            wins[0 if game["player_won"] else 1] += 1
            if wins[0] == 2 or wins[1] == 2:
                break
        return {
            "battle_id": battle_token,
            "won": wins[0] > wins[1],
            "team_score": wins,
            "games": games,
            "replay_ids": replay_ids,
        }
