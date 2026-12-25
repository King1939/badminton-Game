import { ReplayData } from './replay.js';

/**
 * Read-only adapter layer sitting between the existing ReplayData / replay JSON
 * and the 3D presentation layer (scene, camera rig, players, shuttle).
 *
 * Design guarantees:
 * - Never mutates raw replay JSON or ReplayData internal structures.
 * - Preserves 100% compatibility with existing playback, seeking, and ReplayHUD.
 * - Exposes normalized, read-only per-frame snapshots and camera context hints.
 */
export class ReplayAdapter {
  /**
   * @param {ReplayData|object} source Existing ReplayData instance or raw replay JSON.
   * @param {string} [sourceLabel] Optional label when constructing from raw JSON.
   */
  constructor(source, sourceLabel = 'replay.json') {
    this._replay = source instanceof ReplayData ? source : new ReplayData(source, sourceLabel);

    const meta = this._replay.meta || {};
    this._metaView = Object.freeze({
      matchId: meta.match_id || 'match',
      bestOf: meta.best_of ?? 1,
      seed: meta.seed ?? 0,
      fps: this._replay.fps,
      duration: this._replay.duration,
      totalFrames: this._replay.totalFrames,
      peakSpeedMs: this._replay.peakSpeedMs || 0,
      sourceLabel: this._replay.sourceLabel,
      players: Object.freeze(
        this._replay.players.map((p, idx) =>
          Object.freeze({
            id: p.id ?? idx,
            name: p.name || `Player ${idx + 1}`,
            botClass: p.bot_class || '',
            initialSide: p.initial_side ?? (idx === 0 ? 1 : -1),
          })
        )
      ),
    });
  }

  /** Expose the underlying ReplayData for existing read-only consumers (e.g., ReplayHUD). */
  get rawReplay() {
    return this._replay;
  }

  get meta() {
    return this._metaView;
  }

  get fps() {
    return this._metaView.fps;
  }

  get totalFrames() {
    return this._metaView.totalFrames;
  }

  get duration() {
    return this._metaView.duration;
  }

  get players() {
    return this._metaView.players;
  }

  /**
   * Samples a normalized, read-only frame snapshot at fractional `framePos`.
   * Does not modify any state inside ReplayData.
   */
  sample(framePos) {
    const rawSample = this._replay.sampleFrame(framePos);
    const fIdx = rawSample.frameIndex;

    const eventsAtFrame = this._replay.eventsByFrame.get(fIdx) || EMPTY_EVENTS;
    const scoreSnap = this._replay.getScoreStateAt(fIdx);
    const activeTarget = this._replay.getActiveTargetAt(fIdx);
    const lastShot = this._replay.getLastShotAt(fIdx);
    const recentPoint = this._replay.getRecentPointEvent(fIdx, 75);

    const p0Raw = rawSample.players[0];
    const p1Raw = rawSample.players[1];

    const players = [
      {
        id: 0,
        x: p0Raw.x,
        z: p0Raw.z,
        vx: p0Raw.vx,
        vz: p0Raw.vz,
        speed: Math.hypot(p0Raw.vx, p0Raw.vz),
        yaw: p0Raw.yaw,
        stamina: p0Raw.stamina,
        state: p0Raw.state,
        swing: p0Raw.swing,
        activeShot: this._replay.getPlayerActiveShot(0, fIdx),
        nextShot: this._replay.getPlayerNextShot(0, fIdx),
      },
      {
        id: 1,
        x: p1Raw.x,
        z: p1Raw.z,
        vx: p1Raw.vx,
        vz: p1Raw.vz,
        speed: Math.hypot(p1Raw.vx, p1Raw.vz),
        yaw: p1Raw.yaw,
        stamina: p1Raw.stamina,
        state: p1Raw.state,
        swing: p1Raw.swing,
        activeShot: this._replay.getPlayerActiveShot(1, fIdx),
        nextShot: this._replay.getPlayerNextShot(1, fIdx),
      },
    ];

    const s = rawSample.shuttle;
    const shuttle = {
      x: s.x,
      y: s.y,
      z: s.z,
      vx: s.vx,
      vy: s.vy,
      vz: s.vz,
      speed: s.speed,
      isAirborne: s.y > 0.08 && s.speed > 0.6,
    };

    const rallyActive = shuttle.isAirborne && !recentPoint;
    const midX = (p0Raw.x + p1Raw.x) * 0.5;
    const midZ = (p0Raw.z + p1Raw.z) * 0.5;

    return {
      // Original rawSample kept for unmodified HUD.update(sample) compatibility
      rawSample,
      frameIndex: fIdx,
      framePos: rawSample.framePos,
      timeSec: rawSample.t,
      progress: this.totalFrames > 1 ? rawSample.framePos / (this.totalFrames - 1) : 0,
      isTeleport: rawSample.isTeleport,
      shuttle,
      players,
      activeTarget,
      lastShot,
      recentPoint,
      eventsAtFrame,
      score: {
        score: scoreSnap.score,
        games: scoreSnap.games,
        gameIndex: scoreSnap.gameIndex,
        server: scoreSnap.server,
        sides: scoreSnap.sides,
      },
      cameraContext: {
        rallyActive,
        midX,
        midZ,
        shuttleHeight: s.y,
        shuttleSpeed: s.speed,
        lastShotType: lastShot ? lastShot.shot_type : null,
        isSmashTempo: Boolean(lastShot && lastShot.shot_type === 'SMASH' && fIdx - lastShot.frame < 45),
      },
    };
  }
}

const EMPTY_EVENTS = Object.freeze([]);
