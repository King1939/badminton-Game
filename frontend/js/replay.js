import { F } from './constants.js';

/** Shortest signed angle delta from a to b in (-PI, PI] */
export function angleDelta(a, b) {
  let d = b - a;
  while (d > Math.PI) d -= Math.PI * 2;
  while (d < -Math.PI) d += Math.PI * 2;
  return d;
}

export function lerpAngle(a, b, t) {
  return a + angleDelta(a, b) * t;
}

export function clamp(v, lo, hi) {
  return v < lo ? lo : v > hi ? hi : v;
}

/**
 * Validates and wraps a replay JSON matching contracts/replay.schema.json.
 */
export class ReplayData {
  constructor(raw, sourceLabel = 'replay.json') {
    this.validate(raw);
    this.raw = raw;
    this.sourceLabel = sourceLabel;
    this.meta = raw.meta;
    this.events = [...(raw.events || [])].sort((a, b) => a.frame - b.frame);
    this.frames = raw.frames;
    this.totalFrames = this.frames.length;
    this.fps = this.meta?.physics?.replay_fps || 60;
    this.duration =
      this.totalFrames > 1
        ? this.frames[this.totalFrames - 1][F.T]
        : this.meta?.total_duration_sec || 0;

    this.players = [
      this.meta.players?.[0] || { id: 0, name: 'Player 0', bot_class: 'Bot0', initial_side: 1 },
      this.meta.players?.[1] || { id: 1, name: 'Player 1', bot_class: 'Bot1', initial_side: -1 },
    ];

    this._buildIndices();
  }

  validate(raw) {
    if (!raw || typeof raw !== 'object') {
      throw new Error('无效的回放 JSON：根节点不是对象。');
    }
    if (!raw.meta || !Array.isArray(raw.frames) || raw.frames.length === 0) {
      throw new Error('无效的回放 JSON：缺少 meta 或 frames 数据。');
    }
    const sample = raw.frames[0];
    if (!Array.isArray(sample) || sample.length !== 19) {
      throw new Error(`回放帧格式错误：期望 19 元组数组，实际长度 ${sample?.length ?? 'unknown'}。`);
    }
  }

  _buildIndices() {
    this.eventsByFrame = new Map();
    this.pointEvents = [];
    this.hitEvents = [];
    this.serveEvents = [];
    this.sideSwitchEvents = [];
    this.gameEndEvents = [];
    this.matchEndEvent = null;

    // Precompute timeline state snapshots per event for O(log N) lookup
    this.scoreSnapshots = [];
    let currentScore = [0, 0];
    let currentGames = [0, 0];
    let currentGameIndex = 0;
    let currentServer = 0;
    let currentSides = [
      this.players[0].initial_side ?? 1,
      this.players[1].initial_side ?? -1,
    ];

    this.scoreSnapshots.push({
      frame: 0,
      score: [...currentScore],
      games: [...currentGames],
      gameIndex: currentGameIndex,
      server: currentServer,
      sides: [...currentSides],
    });

    for (const ev of this.events) {
      if (!this.eventsByFrame.has(ev.frame)) {
        this.eventsByFrame.set(ev.frame, []);
      }
      this.eventsByFrame.get(ev.frame).push(ev);

      if (ev.type === 'serve') {
        this.serveEvents.push(ev);
        currentServer = ev.player;
        this.scoreSnapshots.push({
          frame: ev.frame,
          score: [...currentScore],
          games: [...currentGames],
          gameIndex: currentGameIndex,
          server: currentServer,
          sides: [...currentSides],
        });
      } else if (ev.type === 'hit') {
        this.hitEvents.push(ev);
      } else if (ev.type === 'point') {
        this.pointEvents.push(ev);
        currentScore = [...ev.score];
        currentGameIndex = ev.game_index;
        currentServer = ev.scorer;
        this.scoreSnapshots.push({
          frame: ev.frame,
          score: [...currentScore],
          games: [...currentGames],
          gameIndex: currentGameIndex,
          server: currentServer,
          sides: [...currentSides],
        });
      } else if (ev.type === 'side_switch') {
        this.sideSwitchEvents.push(ev);
        currentSides = [...ev.player_sides];
        this.scoreSnapshots.push({
          frame: ev.frame,
          score: [...currentScore],
          games: [...currentGames],
          gameIndex: currentGameIndex,
          server: currentServer,
          sides: [...currentSides],
        });
      } else if (ev.type === 'game_end') {
        this.gameEndEvents.push(ev);
        currentGames = [...ev.games_score];
        currentScore = [...ev.score];
        this.scoreSnapshots.push({
          frame: ev.frame,
          score: [...currentScore],
          games: [...currentGames],
          gameIndex: ev.game_index,
          server: ev.game_winner,
          sides: [...currentSides],
        });
      } else if (ev.type === 'match_end') {
        this.matchEndEvent = ev;
        currentGames = [...ev.games_score];
        this.scoreSnapshots.push({
          frame: ev.frame,
          score: [...currentScore],
          games: [...currentGames],
          gameIndex: currentGameIndex,
          server: ev.winner,
          sides: [...currentSides],
        });
      }
    }

    // Track shot-events per player for animation selection
    this.playerShots = [[], []];
    this.hitByFrame = new Map();
    for (const ev of this.events) {
      if (ev.type === 'hit' || ev.type === 'serve') {
        this.playerShots[ev.player]?.push(ev);
      }
      if (ev.type === 'hit' && Array.isArray(ev.pos)) {
        this.hitByFrame.set(ev.frame, ev);
      }
    }

    // Compute peak speed per rally/overall
    this.peakSpeedMs = 0;
    for (const ev of this.events) {
      if ((ev.type === 'hit' || ev.type === 'serve') && ev.speed > this.peakSpeedMs) {
        this.peakSpeedMs = ev.speed;
      }
    }

    // Precompute player velocities from frame deltas for crisp gait animation
    this.playerVelocities = [
      new Float32Array(this.totalFrames * 2),
      new Float32Array(this.totalFrames * 2),
    ];
    for (let i = 0; i < this.totalFrames; i++) {
      const fCur = this.frames[i];
      const prevIdx = Math.max(0, i - 1);
      const nextIdx = Math.min(this.totalFrames - 1, i + 1);
      const fPrev = this.frames[prevIdx];
      const fNext = this.frames[nextIdx];
      const dt = Math.max(1e-4, fNext[F.T] - fPrev[F.T]);

      for (let p = 0; p < 2; p++) {
        const xIdx = p === 0 ? F.P0_X : F.P1_X;
        const zIdx = p === 0 ? F.P0_Z : F.P1_Z;
        let dx = fNext[xIdx] - fPrev[xIdx];
        let dz = fNext[zIdx] - fPrev[zIdx];
        // Ignore teleport resets between points
        if (Math.hypot(dx, dz) > 0.75 * (nextIdx - prevIdx)) {
          dx = 0;
          dz = 0;
        }
        // If cur frame itself jumped drastically from prev, zero out
        if (Math.hypot(fCur[xIdx] - fPrev[xIdx], fCur[zIdx] - fPrev[zIdx]) > 0.65) {
          dx = 0;
          dz = 0;
        }
        this.playerVelocities[p][i * 2] = dx / dt;
        this.playerVelocities[p][i * 2 + 1] = dz / dt;
      }
    }
  }

  /**
   * Returns an interpolated state object for fractional frame index `framePos`.
   */
  sampleFrame(framePos) {
    const clamped = clamp(framePos, 0, Math.max(0, this.totalFrames - 1));
    const i0 = Math.floor(clamped);
    const i1 = Math.min(this.totalFrames - 1, i0 + 1);
    const alpha = clamped - i0;

    const a = this.frames[i0];
    const b = this.frames[i1];

    // Detect sudden teleport reset (between points) to avoid interpolating through the net
    const sJump = Math.hypot(b[F.SX] - a[F.SX], b[F.SY] - a[F.SY], b[F.SZ] - a[F.SZ]);
    const p0Jump = Math.hypot(b[F.P0_X] - a[F.P0_X], b[F.P0_Z] - a[F.P0_Z]);
    const p1Jump = Math.hypot(b[F.P1_X] - a[F.P1_X], b[F.P1_Z] - a[F.P1_Z]);
    const isTeleport = sJump > 2.2 || p0Jump > 1.2 || p1Jump > 1.2;
    const t = isTeleport ? 0 : alpha;

    const lerped = (idx) => a[idx] + (b[idx] - a[idx]) * t;

    const p0vx = this.playerVelocities[0][i0 * 2] * (1 - t) + this.playerVelocities[0][i1 * 2] * t;
    const p0vz = this.playerVelocities[0][i0 * 2 + 1] * (1 - t) + this.playerVelocities[0][i1 * 2 + 1] * t;
    const p1vx = this.playerVelocities[1][i0 * 2] * (1 - t) + this.playerVelocities[1][i1 * 2] * t;
    const p1vz = this.playerVelocities[1][i0 * 2 + 1] * (1 - t) + this.playerVelocities[1][i1 * 2 + 1] * t;

    // Shuttle path: frames are 60 Hz snapshots, so a hit between frame i0 and
    // i0+1 would be cut off by straight interpolation. Route the segment
    // through the exact contact point (event.pos) at the contact instant so
    // the visual racket contact and the ball coincide.
    let sx = lerped(F.SX);
    let sy = lerped(F.SY);
    let sz = lerped(F.SZ);
    let svx = lerped(F.SVX);
    let svy = lerped(F.SVY);
    let svz = lerped(F.SVZ);
    const hitEv = !isTeleport ? this.hitByFrame.get(i0) : null;
    if (hitEv && hitEv.pos && alpha > 0) {
      const hp = hitEv.pos;
      const ax = a[F.SX], ay = a[F.SY], az = a[F.SZ];
      const bx = b[F.SX], by = b[F.SY], bz = b[F.SZ];
      const dA = Math.hypot(hp[0] - ax, hp[1] - ay, hp[2] - az);
      const dB = Math.hypot(bx - hp[0], by - hp[1], bz - hp[2]);
      let hitAlpha;
      if (hitEv.time > a[F.T] + 1e-5 && hitEv.time <= b[F.T] + 1e-5) {
        hitAlpha = (hitEv.time - a[F.T]) / Math.max(1e-9, b[F.T] - a[F.T]);
      } else {
        hitAlpha = dA + dB > 1e-6 ? dA / (dA + dB) : 0;
      }
      hitAlpha = clamp(hitAlpha, 0, 1);
      if (alpha <= hitAlpha && hitAlpha > 1e-6) {
        const u = alpha / hitAlpha;
        sx = ax + (hp[0] - ax) * u;
        sy = ay + (hp[1] - ay) * u;
        sz = az + (hp[2] - az) * u;
        svx = lerped(F.SVX);
        svy = lerped(F.SVY);
        svz = lerped(F.SVZ);
      } else {
        const u = hitAlpha < 1 - 1e-6 ? (alpha - hitAlpha) / (1 - hitAlpha) : 1;
        sx = hp[0] + (bx - hp[0]) * u;
        sy = hp[1] + (by - hp[1]) * u;
        sz = hp[2] + (bz - hp[2]) * u;
        const evv = Array.isArray(hitEv.vel) ? hitEv.vel : [b[F.SVX], b[F.SVY], b[F.SVZ]];
        svx = evv[0] + (b[F.SVX] - evv[0]) * u;
        svy = evv[1] + (b[F.SVY] - evv[1]) * u;
        svz = evv[2] + (b[F.SVZ] - evv[2]) * u;
      }
    }

    return {
      frameIndex: i0,
      framePos: clamped,
      t: lerped(F.T),
      isTeleport,
      shuttle: {
        x: sx,
        y: sy,
        z: sz,
        vx: svx,
        vy: svy,
        vz: svz,
        speed: Math.hypot(svx, svy, svz),
      },
      players: [
        {
          id: 0,
          x: lerped(F.P0_X),
          z: lerped(F.P0_Z),
          vx: p0vx,
          vz: p0vz,
          yaw: lerpAngle(a[F.P0_YAW], b[F.P0_YAW], t),
          stamina: lerped(F.P0_STAMINA),
          state: t < 0.5 ? a[F.P0_STATE] : b[F.P0_STATE],
          swing: lerped(F.P0_SWING),
        },
        {
          id: 1,
          x: lerped(F.P1_X),
          z: lerped(F.P1_Z),
          vx: p1vx,
          vz: p1vz,
          yaw: lerpAngle(a[F.P1_YAW], b[F.P1_YAW], t),
          stamina: lerped(F.P1_STAMINA),
          state: t < 0.5 ? a[F.P1_STATE] : b[F.P1_STATE],
          swing: lerped(F.P1_SWING),
        },
      ],
    };
  }

  /** Score / games / server snapshot at integer frame */
  getScoreStateAt(frameIdx) {
    let best = this.scoreSnapshots[0];
    for (let i = 1; i < this.scoreSnapshots.length; i++) {
      if (this.scoreSnapshots[i].frame <= frameIdx) {
        best = this.scoreSnapshots[i];
      } else {
        break;
      }
    }
    return best;
  }

  /** Most recent serve/hit event overall at or before frameIdx */
  getLastShotAt(frameIdx) {
    let best = null;
    for (let i = this.events.length - 1; i >= 0; i--) {
      const ev = this.events[i];
      if (ev.frame <= frameIdx && (ev.type === 'hit' || ev.type === 'serve')) {
        best = ev;
        break;
      }
    }
    return best;
  }

  /** Most recent shot for a specific player within the active swing window */
  getPlayerActiveShot(playerId, frameIdx) {
    const list = this.playerShots[playerId];
    let best = null;
    for (let i = list.length - 1; i >= 0; i--) {
      if (list[i].frame <= frameIdx) {
        best = list[i];
        break;
      }
    }
    return best;
  }

  /** Next serve/hit event for a specific player strictly after frameIdx */
  getPlayerNextShot(playerId, frameIdx) {
    const list = this.playerShots[playerId];
    for (let i = 0; i < list.length; i++) {
      if (list[i].frame > frameIdx) return list[i];
    }
    return null;
  }

  /** Recent point event within `windowFrames` before or at `frameIdx` */
  getRecentPointEvent(frameIdx, windowFrames = 90) {
    for (let i = this.pointEvents.length - 1; i >= 0; i--) {
      const ev = this.pointEvents[i];
      if (ev.frame <= frameIdx && frameIdx - ev.frame <= windowFrames) {
        return ev;
      }
    }
    return null;
  }

  /** Recent status event (side_switch, game_end, match_end) */
  getActiveBannerEvent(frameIdx, windowFrames = 140) {
    let best = null;
    for (const ev of this.events) {
      if (ev.frame > frameIdx) break;
      if (
        (ev.type === 'match_end' || ev.type === 'game_end' || ev.type === 'side_switch') &&
        frameIdx - ev.frame <= windowFrames
      ) {
        best = ev;
      } else if (ev.type === 'point' && frameIdx - ev.frame <= 95) {
        best = ev;
      }
    }
    return best;
  }

  /** Most recent point/serve target position for landing ring preview */
  getActiveTargetAt(frameIdx) {
    for (let i = this.events.length - 1; i >= 0; i--) {
      const ev = this.events[i];
      if (ev.frame > frameIdx) continue;
      if (ev.type === 'point') {
        return null; // Ball landed
      }
      if (ev.type === 'hit' || ev.type === 'serve') {
        return ev.target ? { x: ev.target[0], z: ev.target[1], shotType: ev.shot_type, player: ev.player } : null;
      }
    }
    return null;
  }
}
