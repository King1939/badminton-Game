/**
 * Zero-dependency Web Audio API Physical-Modal Sound Engine for Badminton Replay.
 *
 * Acoustic design (no cartoon pitch-sweeps or 8-bit waves):
 * - Layer 1: Cork-on-string transient snap (high-passed broadband crack + subtle soft-clip on smash).
 * - Layer 2: Taut stringbed membrane modal resonators (3-4 inharmonic high-Q bandpass modes
 *   excited by a shaped impulse + micro-damped fundamental body).
 * - Layer 3: Low-mid acoustic air-slap (230-290 Hz) on high-power shots (SMASH / CLEAR / DRIVE).
 * - Layer 4: String-slice friction / feather air-whoosh tailored per shot type (DROP/NET vs SMASH).
 * - Mishit override: Hollow graphite-frame "clack/tonk" modal resonators.
 * - Spatialization & Indoor Gymnasium Reverb: Stereo pan from court X, depth wet/dry from court Z,
 *   and a procedurally generated wooden-hall stereo Impulse Response (ConvolverNode).
 *
 * Replay-safety features:
 * - Lazy AudioContext unlock on first user interaction (pointerdown / keydown).
 * - Global mute toggle with click-free gain ramping & dynamics compressor protection.
 * - Per-channel minimum-interval throttling so 2x/4x playback never buzzes or clips.
 * - Never fires during timeline scrubbing (caller gates by live playback state).
 */

function clamp(v, lo, hi) {
  return v < lo ? lo : v > hi ? hi : v;
}

const SHOT_PROFILES = {
  SMASH: {
    baseFreq: 590,
    modeRatios: [1.0, 1.62, 2.54, 4.35],
    modeQs: [9, 11, 13, 8],
    modeWeights: [1.0, 0.72, 0.48, 0.28],
    bodyDecay: 0.036,
    bodyWeight: 0.34,
    snapFreq: 3500,
    snapQ: 1.15,
    snapDecay: 0.011,
    snapGain: 1.05,
    hiCrackFreq: 6100,
    hiCrackGain: 0.55,
    airPopFreq: 265,
    airPopGain: 0.52,
    brushFreq: 2050,
    brushQ: 0.9,
    brushDecay: 0.044,
    brushGain: 0.22,
    reverbSend: 0.44,
    drive: 1.0,
    gain: 0.92,
  },
  DRIVE: {
    baseFreq: 630,
    modeRatios: [1.0, 1.58, 2.48, 4.1],
    modeQs: [10, 12, 14, 9],
    modeWeights: [0.95, 0.76, 0.45, 0.22],
    bodyDecay: 0.026,
    bodyWeight: 0.26,
    snapFreq: 3750,
    snapQ: 1.35,
    snapDecay: 0.009,
    snapGain: 0.85,
    hiCrackFreq: 5800,
    hiCrackGain: 0.30,
    airPopFreq: 290,
    airPopGain: 0.30,
    brushFreq: 2400,
    brushQ: 1.1,
    brushDecay: 0.028,
    brushGain: 0.14,
    reverbSend: 0.30,
    drive: 0.45,
    gain: 0.74,
  },
  CLEAR: {
    baseFreq: 550,
    modeRatios: [1.0, 1.60, 2.44, 3.95],
    modeQs: [9, 11, 13, 9],
    modeWeights: [1.0, 0.68, 0.42, 0.20],
    bodyDecay: 0.038,
    bodyWeight: 0.32,
    snapFreq: 3150,
    snapQ: 1.3,
    snapDecay: 0.012,
    snapGain: 0.78,
    hiCrackFreq: 5200,
    hiCrackGain: 0.20,
    airPopFreq: 245,
    airPopGain: 0.34,
    brushFreq: 2100,
    brushQ: 1.0,
    brushDecay: 0.036,
    brushGain: 0.16,
    reverbSend: 0.35,
    drive: 0.25,
    gain: 0.76,
  },
  LOB: {
    baseFreq: 580,
    modeRatios: [1.0, 1.61, 2.50, 4.05],
    modeQs: [10, 12, 14, 10],
    modeWeights: [0.92, 0.66, 0.40, 0.18],
    bodyDecay: 0.032,
    bodyWeight: 0.25,
    snapFreq: 3350,
    snapQ: 1.4,
    snapDecay: 0.011,
    snapGain: 0.68,
    hiCrackFreq: 5400,
    hiCrackGain: 0.14,
    airPopFreq: 265,
    airPopGain: 0.20,
    brushFreq: 2600,
    brushQ: 1.2,
    brushDecay: 0.030,
    brushGain: 0.14,
    reverbSend: 0.29,
    drive: 0.0,
    gain: 0.66,
  },
  SERVE_LONG: {
    baseFreq: 565,
    modeRatios: [1.0, 1.59, 2.46, 3.9],
    modeQs: [10, 12, 13, 9],
    modeWeights: [0.95, 0.65, 0.38, 0.16],
    bodyDecay: 0.034,
    bodyWeight: 0.26,
    snapFreq: 3200,
    snapQ: 1.4,
    snapDecay: 0.011,
    snapGain: 0.66,
    hiCrackFreq: 5000,
    hiCrackGain: 0.12,
    airPopFreq: 255,
    airPopGain: 0.22,
    brushFreq: 2350,
    brushQ: 1.1,
    brushDecay: 0.030,
    brushGain: 0.12,
    reverbSend: 0.28,
    drive: 0.0,
    gain: 0.64,
  },
  DROP: {
    baseFreq: 530,
    modeRatios: [1.0, 1.56, 2.42],
    modeQs: [9, 11, 12],
    modeWeights: [0.88, 0.62, 0.36],
    bodyDecay: 0.026,
    bodyWeight: 0.24,
    snapFreq: 3750,
    snapQ: 1.4,
    snapDecay: 0.014,
    snapGain: 0.72,
    hiCrackFreq: 5600,
    hiCrackGain: 0.14,
    airPopFreq: 250,
    airPopGain: 0.10,
    brushFreq: 4600,
    brushQ: 1.35,
    brushDecay: 0.028,
    brushGain: 0.34,
    reverbSend: 0.24,
    drive: 0.0,
    gain: 0.68,
  },
  NET: {
    baseFreq: 660,
    modeRatios: [1.0, 1.64, 2.58],
    modeQs: [10, 12, 13],
    modeWeights: [0.85, 0.62, 0.36],
    bodyDecay: 0.024,
    bodyWeight: 0.22,
    snapFreq: 4050,
    snapQ: 1.5,
    snapDecay: 0.013,
    snapGain: 0.68,
    hiCrackFreq: 5900,
    hiCrackGain: 0.12,
    airPopFreq: 280,
    airPopGain: 0.05,
    brushFreq: 5000,
    brushQ: 1.45,
    brushDecay: 0.022,
    brushGain: 0.28,
    reverbSend: 0.20,
    drive: 0.0,
    gain: 0.62,
  },
  SERVE_SHORT: {
    baseFreq: 640,
    modeRatios: [1.0, 1.62, 2.52],
    modeQs: [10, 12, 13],
    modeWeights: [0.88, 0.64, 0.36],
    bodyDecay: 0.024,
    bodyWeight: 0.24,
    snapFreq: 3850,
    snapQ: 1.5,
    snapDecay: 0.013,
    snapGain: 0.70,
    hiCrackFreq: 5600,
    hiCrackGain: 0.12,
    airPopFreq: 270,
    airPopGain: 0.08,
    brushFreq: 4300,
    brushQ: 1.4,
    brushDecay: 0.020,
    brushGain: 0.22,
    reverbSend: 0.21,
    drive: 0.0,
    gain: 0.64,
  },
};

export class SoundEngine {
  constructor() {
    this._ctx = null;
    this._masterGain = null;
    this._compressor = null;
    this._dryBus = null;
    this._wetSend = null;
    this._reverb = null;
    this._reverbReturn = null;
    this._noiseBuffer = null;
    this._clickBuffer = null;
    this._softClipCurve = null;
    this._muted = false;

    this._lastHitTimeMs = 0;
    this._lastPointTimeMs = 0;
    this._hitMinIntervalMs = 28;
    this._pointMinIntervalMs = 140;

    this._bindAutoUnlock();
  }

  _bindAutoUnlock() {
    if (typeof window === 'undefined') return;
    const events = ['pointerdown', 'keydown', 'click', 'touchstart'];
    const detach = () => {
      for (const ev of events) {
        window.removeEventListener(ev, unlock, true);
      }
    };
    const unlock = () => {
      this.unlock();
      if (this._ctx && this._ctx.state === 'running') {
        detach();
      }
    };
    this._detachAutoUnlock = detach;
    for (const ev of events) {
      window.addEventListener(ev, unlock, true);
    }
  }

  unlock() {
    if (typeof window === 'undefined') return;
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;

    if (!this._ctx) {
      this._ctx = new AudioCtx();
      this._ctx.onstatechange = () => {
        if (this._ctx && this._ctx.state === 'running' && this._detachAutoUnlock) {
          this._detachAutoUnlock();
        }
      };

      this._compressor = this._ctx.createDynamicsCompressor();
      this._compressor.threshold.value = -12;
      this._compressor.knee.value = 14;
      this._compressor.ratio.value = 4.5;
      this._compressor.attack.value = 0.002;
      this._compressor.release.value = 0.10;

      this._masterGain = this._ctx.createGain();
      this._masterGain.gain.value = this._muted ? 0 : 0.84;

      this._dryBus = this._ctx.createGain();
      this._dryBus.gain.value = 1.0;

      this._wetSend = this._ctx.createGain();
      this._wetSend.gain.value = 1.0;

      this._reverb = this._ctx.createConvolver();
      this._reverb.buffer = this._createGymReverbIR(this._ctx);

      this._reverbReturn = this._ctx.createGain();
      this._reverbReturn.gain.value = 0.42;

      this._dryBus.connect(this._compressor);
      this._wetSend.connect(this._reverb);
      this._reverb.connect(this._reverbReturn);
      this._reverbReturn.connect(this._compressor);

      this._compressor.connect(this._masterGain);
      this._masterGain.connect(this._ctx.destination);

      this._noiseBuffer = this._createNoiseBuffer(this._ctx, 0.45);
      this._clickBuffer = this._createCorkImpulseBuffer(this._ctx, 0.012);
      this._softClipCurve = this._createSoftClipCurve(2.6);
    }

    if (this._ctx.state === 'suspended') {
      this._ctx.resume().then(() => {
        if (this._ctx && this._ctx.state === 'running' && this._detachAutoUnlock) {
          this._detachAutoUnlock();
        }
      }).catch(() => {});
    } else if (this._ctx.state === 'running' && this._detachAutoUnlock) {
      this._detachAutoUnlock();
    }
  }

  _createNoiseBuffer(ctx, durationSec) {
    const len = Math.max(1, Math.floor(ctx.sampleRate * durationSec));
    const buf = ctx.createBuffer(1, len, ctx.sampleRate);
    const data = buf.getChannelData(0);
    for (let i = 0; i < len; i++) {
      data[i] = Math.random() * 2 - 1;
    }
    return buf;
  }

  /**
   * Short shaped cork-contact impulse (fast 0.4ms rise, rapid decay with micro-texture)
   * used to cleanly excite the stringbed modal bandpass resonators.
   */
  _createCorkImpulseBuffer(ctx, durationSec) {
    const sr = ctx.sampleRate;
    const len = Math.max(1, Math.floor(sr * durationSec));
    const buf = ctx.createBuffer(1, len, sr);
    const data = buf.getChannelData(0);
    const attackSamples = Math.max(1, Math.floor(sr * 0.0004));
    for (let i = 0; i < len; i++) {
      const t = i / sr;
      const env = i < attackSamples
        ? i / attackSamples
        : Math.exp(-t / 0.0024);
      const pulse = Math.sin(t * Math.PI * 1150) * 0.45 + (Math.random() * 2 - 1) * 0.55;
      data[i] = pulse * env;
    }
    return buf;
  }

  /**
   * Procedurally synthesized stereo Impulse Response of an indoor wooden-floor
   * badminton gymnasium: distinct floor/wall/ceiling early reflections (10-58 ms)
   * plus a warm, high-frequency-damped diffuse tail (~0.58 s).
   */
  _createGymReverbIR(ctx) {
    const sr = ctx.sampleRate;
    const duration = 0.58;
    const len = Math.floor(sr * duration);
    const buf = ctx.createBuffer(2, len, sr);

    // Early reflection taps [delaySec, gain, stereoOffsetSec]
    const earlyTaps = [
      [0.011, 0.42, 0.0014],
      [0.019, -0.34, -0.0021],
      [0.028, 0.28, 0.0028],
      [0.039, -0.22, -0.0032],
      [0.051, 0.16, 0.0024],
      [0.064, -0.11, -0.0019],
    ];

    for (let ch = 0; ch < 2; ch++) {
      const out = buf.getChannelData(ch);
      const sign = ch === 0 ? -1 : 1;

      // 1. Early reflections (short 3-sample softened spikes)
      for (const [delay, amp, offset] of earlyTaps) {
        const idx = Math.floor((delay + sign * offset) * sr);
        if (idx >= 1 && idx < len - 2) {
          out[idx - 1] += amp * 0.25;
          out[idx] += amp;
          out[idx + 1] += amp * 0.35;
        }
      }

      // 2. Diffuse gymnasium tail with time-varying lowpass damping
      let lp = 0;
      const tailStart = Math.floor(0.024 * sr);
      for (let i = tailStart; i < len; i++) {
        const t = (i - tailStart) / sr;
        const fadeIn = Math.min(1, t / 0.025);
        const decay = Math.exp(-t * 6.8) * fadeIn;
        // High frequencies absorb faster in a wooden gym hall
        const alpha = clamp(0.42 * Math.exp(-t * 3.2) + 0.08, 0.08, 0.45);
        const white = Math.random() * 2 - 1;
        lp += alpha * (white - lp);
        out[i] += lp * decay * 0.26;
      }

      // 3. RMS normalize so loudness stays consistent across sample rates
      let sumSq = 0;
      for (let i = 0; i < len; i++) sumSq += out[i] * out[i];
      const rms = Math.sqrt(sumSq / len) || 1;
      const targetRms = 0.085;
      const scale = targetRms / rms;
      for (let i = 0; i < len; i++) out[i] *= scale;
    }

    return buf;
  }

  _createSoftClipCurve(amount = 2.6) {
    const n = 256;
    const curve = new Float32Array(n);
    const norm = Math.tanh(amount);
    for (let i = 0; i < n; i++) {
      const x = (i * 2) / (n - 1) - 1;
      curve[i] = Math.tanh(x * amount) / norm;
    }
    return curve;
  }

  isMuted() {
    return this._muted;
  }

  setMuted(muted) {
    this._muted = Boolean(muted);
    if (this._ctx && this._masterGain) {
      const now = this._ctx.currentTime;
      this._masterGain.gain.cancelScheduledValues(now);
      this._masterGain.gain.setTargetAtTime(this._muted ? 0 : 0.84, now, 0.015);
    }
  }

  toggleMute() {
    const wasBlocked = !this._muted && (!this._ctx || this._ctx.state !== 'running');
    this.unlock();
    if (wasBlocked) {
      this.setMuted(false);
      return this._muted;
    }
    this.setMuted(!this._muted);
    return this._muted;
  }

  _canPlay() {
    if (this._muted) return false;
    if (!this._ctx) {
      this.unlock();
    }
    if (!this._ctx) return false;
    if (this._ctx.state === 'suspended') {
      this._ctx.resume().catch(() => {});
      return false;
    }
    return this._ctx.state === 'running';
  }

  /**
   * Plays a realistic indoor-gymnasium badminton hit sound tailored to shot type,
   * shuttle speed, mishit (frame clack), and optional 3D court position [x, y, z].
   */
  playHit({ speed = 16, shotType = 'CLEAR', isMishit = false, pos = null } = {}) {
    if (!this._canPlay()) return;

    const nowMs = performance.now();
    if (nowMs - this._lastHitTimeMs < this._hitMinIntervalMs) return;
    this._lastHitTimeMs = nowMs;

    const resolvedType =
      shotType === 'SMASH' || (!SHOT_PROFILES[shotType] && speed >= 26)
        ? 'SMASH'
        : SHOT_PROFILES[shotType]
          ? shotType
          : 'CLEAR';

    if (isMishit) {
      this._synthFrameMishit(speed, pos);
    } else {
      this._synthSweetSpotHit(resolvedType, speed, pos);
    }
  }

  /**
   * Routes a hit's output bus through optional stereo panner + depth-aware gym reverb.
   */
  _routeSpatial(hitOut, baseReverbSend, pos) {
    const ctx = this._ctx;

    // Court X: -3.05..+3.05 -> subtle stereo pan; Court Z: +6.7 (near) .. -6.7 (far)
    let pan = 0;
    let distFactor = 0.5; // 0 = near court, 1 = far court
    if (Array.isArray(pos) && pos.length >= 3) {
      pan = clamp((pos[0] || 0) / 4.4, -0.52, 0.52);
      distFactor = clamp((6.7 - (pos[2] || 0)) / 13.4, 0, 1);
    }

    const dryLevel = 1.0 - distFactor * 0.16;
    const wetLevel = clamp(baseReverbSend * (0.85 + distFactor * 0.45), 0.10, 0.65);

    const dryGain = ctx.createGain();
    dryGain.gain.value = dryLevel;

    const wetGain = ctx.createGain();
    wetGain.gain.value = wetLevel;

    if (typeof ctx.createStereoPanner === 'function' && Math.abs(pan) > 0.01) {
      const panner = ctx.createStereoPanner();
      panner.pan.value = pan;
      hitOut.connect(panner);
      panner.connect(dryGain);
      panner.connect(wetGain);
    } else {
      hitOut.connect(dryGain);
      hitOut.connect(wetGain);
    }

    dryGain.connect(this._dryBus);
    wetGain.connect(this._wetSend);
  }

  _synthSweetSpotHit(shotType, speed, pos) {
    const ctx = this._ctx;
    // 10ms lookahead guarantees the audio thread never misses ultra-short attack transients
    const t0 = ctx.currentTime + 0.010;
    const p = SHOT_PROFILES[shotType] || SHOT_PROFILES.CLEAR;

    const speedNorm = clamp(speed / 30, 0.25, 1.28);
    const velScale = 0.72 + speedNorm * 0.38;
    const jitter = 0.965 + Math.random() * 0.07; // +/- 3.5% natural micro-variation
    const noiseOffset = Math.random() * 0.22;

    const hitOut = ctx.createGain();
    hitOut.gain.value = p.gain * velScale;
    this._routeSpatial(hitOut, p.reverbSend, pos);

    // Optional gentle soft-clip saturation stage for explosive SMASH / hard DRIVE crack
    let crackDest = hitOut;
    if (p.drive > 0.1 && speedNorm >= 0.72) {
      const shaper = ctx.createWaveShaper();
      shaper.curve = this._softClipCurve;
      shaper.oversample = '2x';
      const driveIn = ctx.createGain();
      driveIn.gain.value = 1.0 + p.drive * 0.55;
      const driveOut = ctx.createGain();
      driveOut.gain.value = 1.0 / (1.0 + p.drive * 0.32);
      driveIn.connect(shaper);
      shaper.connect(driveOut);
      driveOut.connect(hitOut);
      crackDest = driveIn;
    }

    // -------------------------------------------------------------------------
    // LAYER 1: Cork-on-string transient snap (ultra-fast broadband crack)
    // -------------------------------------------------------------------------
    const snapSrc = ctx.createBufferSource();
    snapSrc.buffer = this._noiseBuffer;

    const snapHp = ctx.createBiquadFilter();
    snapHp.type = 'highpass';
    snapHp.frequency.value = 1350;

    const snapBp = ctx.createBiquadFilter();
    snapBp.type = 'bandpass';
    snapBp.frequency.setValueAtTime(p.snapFreq * jitter, t0);
    snapBp.Q.value = p.snapQ;

    const snapGain = ctx.createGain();
    snapGain.gain.setValueAtTime(0.0005, t0);
    snapGain.gain.linearRampToValueAtTime(p.snapGain * velScale, t0 + 0.0006);
    snapGain.gain.exponentialRampToValueAtTime(0.0005, t0 + p.snapDecay);

    snapSrc.connect(snapHp);
    snapHp.connect(snapBp);
    snapBp.connect(snapGain);
    snapGain.connect(crackDest);
    snapSrc.start(t0, noiseOffset, p.snapDecay + 0.015);

    // Extra upper-presence whip crack on SMASH / DRIVE / CLEAR
    if (p.hiCrackGain > 0.05) {
      const hiSrc = ctx.createBufferSource();
      hiSrc.buffer = this._noiseBuffer;

      const hiBp = ctx.createBiquadFilter();
      hiBp.type = 'bandpass';
      hiBp.frequency.setValueAtTime(p.hiCrackFreq * (0.95 + Math.random() * 0.1), t0);
      hiBp.Q.value = 1.4;

      const hiGain = ctx.createGain();
      hiGain.gain.setValueAtTime(0.0005, t0);
      hiGain.gain.linearRampToValueAtTime(p.hiCrackGain * velScale, t0 + 0.0005);
      hiGain.gain.exponentialRampToValueAtTime(0.0005, t0 + 0.0085);

      hiSrc.connect(hiBp);
      hiBp.connect(hiGain);
      hiGain.connect(crackDest);
      hiSrc.start(t0, (noiseOffset + 0.09) % 0.25, 0.02);
    }

    // -------------------------------------------------------------------------
    // LAYER 2: Taut stringbed membrane modal resonators ("POCK / POP")
    // Excited by the shaped cork impulse buffer through parallel high-Q modes.
    // -------------------------------------------------------------------------
    const exciter = ctx.createBufferSource();
    exciter.buffer = this._clickBuffer;
    exciter.playbackRate.value = 0.94 + Math.random() * 0.12;

    const exciterGain = ctx.createGain();
    exciterGain.gain.value = 1.25 * velScale;
    exciter.connect(exciterGain);

    for (let i = 0; i < p.modeRatios.length; i++) {
      const modeFreq = p.baseFreq * p.modeRatios[i] * jitter;
      const modeQ = p.modeQs[i];
      const bp = ctx.createBiquadFilter();
      bp.type = 'bandpass';
      bp.frequency.setValueAtTime(modeFreq, t0);
      bp.Q.value = modeQ;

      // Compensate narrow-band attenuation with sqrt(Q)
      const mGain = ctx.createGain();
      mGain.gain.value = p.modeWeights[i] * Math.sqrt(modeQ) * 0.24;

      exciterGain.connect(bp);
      bp.connect(mGain);
      mGain.connect(crackDest);
    }
    exciter.start(t0);

    // Subtle, tightly damped fundamental stringbed membrane body (tiny ~4% tension drop)
    const bodyOsc = ctx.createOscillator();
    bodyOsc.type = 'sine';
    const bodyStart = p.baseFreq * jitter;
    bodyOsc.frequency.setValueAtTime(bodyStart, t0);
    bodyOsc.frequency.exponentialRampToValueAtTime(bodyStart * 0.955, t0 + p.bodyDecay);

    const bodyGain = ctx.createGain();
    bodyGain.gain.setValueAtTime(0.0005, t0);
    bodyGain.gain.linearRampToValueAtTime(p.bodyWeight * velScale, t0 + 0.0012);
    bodyGain.gain.exponentialRampToValueAtTime(0.0005, t0 + p.bodyDecay);

    bodyOsc.connect(bodyGain);
    bodyGain.connect(hitOut);
    bodyOsc.start(t0);
    bodyOsc.stop(t0 + p.bodyDecay + 0.01);

    // -------------------------------------------------------------------------
    // LAYER 3: Low-mid acoustic air-slap (SMASH / CLEAR / DRIVE punch)
    // -------------------------------------------------------------------------
    if (p.airPopGain > 0.03) {
      const airSrc = ctx.createBufferSource();
      airSrc.buffer = this._noiseBuffer;

      const airBp = ctx.createBiquadFilter();
      airBp.type = 'bandpass';
      airBp.frequency.setValueAtTime(p.airPopFreq * jitter, t0);
      airBp.Q.value = 1.9;

      const airGain = ctx.createGain();
      airGain.gain.setValueAtTime(0.0005, t0);
      airGain.gain.linearRampToValueAtTime(p.airPopGain * 1.35 * velScale, t0 + 0.0018);
      airGain.gain.exponentialRampToValueAtTime(0.0005, t0 + 0.028);

      airSrc.connect(airBp);
      airBp.connect(airGain);
      airGain.connect(hitOut);
      airSrc.start(t0, (noiseOffset + 0.15) % 0.25, 0.04);

      // Tiny damped chest-air thump (NOT an EDM sub-bass drop)
      const thump = ctx.createOscillator();
      thump.type = 'sine';
      thump.frequency.setValueAtTime(p.airPopFreq * 1.05 * jitter, t0);
      thump.frequency.exponentialRampToValueAtTime(p.airPopFreq * 0.86, t0 + 0.024);

      const tGain = ctx.createGain();
      tGain.gain.setValueAtTime(0.0005, t0);
      tGain.gain.linearRampToValueAtTime(p.airPopGain * 0.42 * velScale, t0 + 0.0015);
      tGain.gain.exponentialRampToValueAtTime(0.0005, t0 + 0.026);

      thump.connect(tGain);
      tGain.connect(hitOut);
      thump.start(t0);
      thump.stop(t0 + 0.032);
    }

    // -------------------------------------------------------------------------
    // LAYER 4: String-slice friction (DROP/NET) or rapid air-whip (SMASH/CLEAR)
    // -------------------------------------------------------------------------
    if (p.brushGain > 0.02) {
      const brushSrc = ctx.createBufferSource();
      brushSrc.buffer = this._noiseBuffer;

      const brushBp = ctx.createBiquadFilter();
      brushBp.type = 'bandpass';
      brushBp.frequency.setValueAtTime(p.brushFreq * jitter, t0);
      brushBp.Q.value = p.brushQ;

      const brushGain = ctx.createGain();
      brushGain.gain.setValueAtTime(0.0005, t0);
      brushGain.gain.linearRampToValueAtTime(p.brushGain * velScale, t0 + 0.003);
      brushGain.gain.exponentialRampToValueAtTime(0.0005, t0 + p.brushDecay);

      brushSrc.connect(brushBp);
      brushBp.connect(brushGain);
      brushGain.connect(hitOut);
      brushSrc.start(t0, (noiseOffset + 0.04) % 0.25, p.brushDecay + 0.015);
    }
  }

  /**
   * Realistic mishit / graphite-frame impact: hollow woody "CLACK / TONK"
   * with inharmonic frame modes and muted stringbed resonance.
   */
  _synthFrameMishit(speed, pos) {
    const ctx = this._ctx;
    const t0 = ctx.currentTime + 0.010;
    const velScale = clamp(0.62 + (speed / 28) * 0.38, 0.62, 1.0);
    const jitter = 0.94 + Math.random() * 0.12;
    const noiseOffset = Math.random() * 0.22;

    const hitOut = ctx.createGain();
    hitOut.gain.value = 0.78 * velScale;
    this._routeSpatial(hitOut, 0.24, pos);

    // 1. Hard dry cork-on-graphite clack
    const clackSrc = ctx.createBufferSource();
    clackSrc.buffer = this._noiseBuffer;

    const clackBp = ctx.createBiquadFilter();
    clackBp.type = 'bandpass';
    clackBp.frequency.setValueAtTime(2450 * jitter, t0);
    clackBp.Q.value = 2.2;

    const clackGain = ctx.createGain();
    clackGain.gain.setValueAtTime(0.0005, t0);
    clackGain.gain.linearRampToValueAtTime(0.95, t0 + 0.0008);
    clackGain.gain.exponentialRampToValueAtTime(0.0005, t0 + 0.015);

    clackSrc.connect(clackBp);
    clackBp.connect(clackGain);
    clackGain.connect(hitOut);
    clackSrc.start(t0, noiseOffset, 0.02);

    // 2. Hollow carbon-graphite frame modal resonators (inharmonic woody clack)
    const exciter = ctx.createBufferSource();
    exciter.buffer = this._clickBuffer;
    exciter.playbackRate.value = 1.05 * jitter;

    const frameModes = [
      { freq: 810, q: 14, weight: 0.9 },
      { freq: 1920, q: 16, weight: 0.72 },
      { freq: 3480, q: 12, weight: 0.42 },
    ];
    for (const m of frameModes) {
      const bp = ctx.createBiquadFilter();
      bp.type = 'bandpass';
      bp.frequency.setValueAtTime(m.freq * jitter, t0);
      bp.Q.value = m.q;

      const g = ctx.createGain();
      g.gain.value = m.weight * Math.sqrt(m.q) * 0.22;

      exciter.connect(bp);
      bp.connect(g);
      g.connect(hitOut);
    }
    exciter.start(t0);
  }

  /**
   * Plays a clean Japanese gymnasium chime for point / game-point / match-point events.
   */
  playPoint({ isInBounds = true, isBigPoint = false } = {}) {
    if (!this._canPlay()) return;

    const nowMs = performance.now();
    if (nowMs - this._lastPointTimeMs < this._pointMinIntervalMs) return;
    this._lastPointTimeMs = nowMs;

    const ctx = this._ctx;
    const t0 = ctx.currentTime;

    // Normal in-bounds point: bright two-note gym bell (E5 -> A5)
    // Out/Fault point: softer neutral two-note (D5 -> G4)
    // Game point / Match point / Game end: uplifting 4-note stadium chime (C5 -> E5 -> G5 -> C6)
    const notes = isBigPoint
      ? [523.25, 659.25, 783.99, 1046.5]
      : isInBounds
        ? [659.25, 880.0]
        : [587.33, 440.0];

    const stepSec = isBigPoint ? 0.075 : 0.085;
    const noteDur = isBigPoint ? 0.34 : 0.24;

    notes.forEach((freq, idx) => {
      const start = t0 + idx * stepSec;
      const osc = ctx.createOscillator();
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(freq, start);

      const overtone = ctx.createOscillator();
      overtone.type = 'sine';
      overtone.frequency.setValueAtTime(freq * 2, start);

      const gain = ctx.createGain();
      const peak = isBigPoint ? 0.22 : 0.16;
      gain.gain.setValueAtTime(0.0008, start);
      gain.gain.exponentialRampToValueAtTime(peak, start + 0.012);
      gain.gain.exponentialRampToValueAtTime(0.0008, start + noteDur);

      const ovGain = ctx.createGain();
      ovGain.gain.value = 0.28;

      osc.connect(gain);
      overtone.connect(ovGain);
      ovGain.connect(gain);
      gain.connect(this._dryBus);

      osc.start(start);
      overtone.start(start);
      osc.stop(start + noteDur + 0.02);
      overtone.stop(start + noteDur + 0.02);
    });
  }
}
