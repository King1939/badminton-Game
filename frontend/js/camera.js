import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

function clamp(v, lo, hi) {
  return v < lo ? lo : v > hi ? hi : v;
}

/**
 * Cinema-grade Anime Gymnasium Camera Rig.
 * Supports four seamless modes:
 * - 'broadcast': Elevated rear-court anime/TV broadcast framing with gentle tracking & subtle FOV breath
 * - 'side': Cross-court tactical profile facing the -X clerestory windows & volumetric sunbeams
 * - 'follow': Smooth dynamic chase framing clamped safely inside the gymnasium walls
 * - 'free': Damped OrbitControls with interior boundary protection
 */
export class ArenaCameraRig {
  constructor(domElement, aspect = 16 / 9) {
    this.camera = new THREE.PerspectiveCamera(44, aspect, 0.12, 95);
    this.camera.position.set(0, 5.55, 11.75);

    this.controls = new OrbitControls(this.camera, domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.075;
    this.controls.maxPolarAngle = Math.PI * 0.485;
    this.controls.minPolarAngle = 0.14;
    this.controls.minDistance = 2.6;
    this.controls.maxDistance = 19.5;
    this.controls.target.set(0, 0.95, -0.65);
    this.controls.enabled = false;

    this.mode = 'broadcast';
    this._basePos = new THREE.Vector3(0, 5.55, 11.75);
    this._targetPos = new THREE.Vector3(0, 5.55, 11.75);
    this._targetLook = new THREE.Vector3(0, 0.95, -0.65);
    this._curLook = new THREE.Vector3(0, 0.95, -0.65);
    this._targetFov = 44;
    this._idleTime = 0;

    // Non-destructive camera shake state (cleared instantly on scrub/seek)
    this._shakeTime = 0;
    this._shakeDuration = 0.15;
    this._shakeIntensity = 0;
    this._shakePhase = 0;
    this._shakeOffset = new THREE.Vector3();

    this.camera.lookAt(this._curLook);
  }

  triggerShake(intensity = 0.095, durationSec = 0.15) {
    if (this.mode === 'free') return;
    this._shakeIntensity = Math.max(this._shakeIntensity, intensity);
    this._shakeDuration = durationSec;
    this._shakeTime = durationSec;
    this._shakePhase = Math.random() * Math.PI * 2;
  }

  clearShake() {
    this._shakeTime = 0;
    this._shakeIntensity = 0;
    this._shakeOffset.set(0, 0, 0);
    if (this.mode !== 'free') {
      this.camera.position.copy(this._basePos);
      this.camera.lookAt(this._curLook);
    }
  }

  setAspect(aspect) {
    this.camera.aspect = aspect;
    this.camera.updateProjectionMatrix();
  }

  setMode(mode) {
    this.mode = mode;
    this.clearShake();
    this.controls.enabled = mode === 'free';
    if (mode === 'free') {
      this.controls.target.copy(this._curLook);
      this.controls.update();
    } else {
      this._basePos.copy(this.camera.position);
    }
  }

  /**
   * Updates camera transform smoothly from read-only ReplayAdapter snapshot.
   * @param {number} dt Frame delta seconds
   * @param {object|null} frameSnapshot Snapshot from ReplayAdapter.sample()
   */
  update(dt, frameSnapshot) {
    const safeDt = Math.min(0.05, Math.max(0, dt || 0));
    this._idleTime += safeDt;

    if (this.mode === 'free') {
      this.controls.update();
      // Keep free camera comfortably inside the gymnasium interior
      this.camera.position.x = clamp(this.camera.position.x, -12.2, 12.2);
      this.camera.position.y = clamp(this.camera.position.y, 0.45, 9.2);
      this.camera.position.z = clamp(this.camera.position.z, -13.2, 13.2);
      this._curLook.copy(this.controls.target);
      return;
    }

    const shuttle = frameSnapshot ? frameSnapshot.shuttle : null;
    const ctx = frameSnapshot ? frameSnapshot.cameraContext : null;

    const sx = shuttle ? shuttle.x : Math.sin(this._idleTime * 0.35) * 1.2;
    const sy = shuttle ? shuttle.y : 1.5;
    const sz = shuttle ? shuttle.z : 0;
    const midX = ctx ? ctx.midX : 0;

    if (this.mode === 'showcase') {
      // Gentle cinematic showcase orbit for Landing Portal / Config overlay:
      // keeps the sunlit gymnasium & active court framed slightly right-of-center
      // so left-aligned editorial typography stays clean and unobstructed.
      const orbitAngle = this._idleTime * 0.14;
      const radius = 11.4;
      this._targetPos.set(
        Math.sin(orbitAngle) * radius * 0.68 + 2.4,
        4.65 + Math.sin(orbitAngle * 0.7) * 0.55,
        Math.cos(orbitAngle) * radius * 0.88 + 2.2
      );
      this._targetLook.set(-1.35, 1.35, -0.4);
      this._targetFov = 43.0;
    } else if (this.mode === 'broadcast') {
      // Classic anime-sports elevated rear-court composition:
      // frames court mat, both players, -X sunlit windows & beams, and +X balcony
      const heightLift = Math.min(0.55, Math.max(0, (sy - 2.2) * 0.14));
      this._targetPos.set(
        clamp(sx * 0.24 + midX * 0.14, -2.4, 2.4),
        5.55 + heightLift,
        11.75
      );
      this._targetLook.set(
        clamp(sx * 0.22, -1.6, 1.6),
        0.92 + Math.min(0.75, sy * 0.13),
        clamp(sz * 0.14 - 0.65, -2.2, 1.0)
      );
      this._targetFov = ctx && ctx.isSmashTempo ? 42.5 : sy > 4.2 ? 45.5 : 44.0;
    } else if (this.mode === 'side') {
      // Side tactical profile from +X facing the -X high clerestory windows & sunbeams
      this._targetPos.set(
        10.55,
        3.85 + Math.min(0.55, sy * 0.09),
        clamp(sz * 0.18, -2.6, 2.6)
      );
      this._targetLook.set(
        -0.35,
        1.32 + Math.min(0.65, sy * 0.14),
        clamp(sz * 0.20, -2.4, 2.4)
      );
      this._targetFov = 45.0;
    } else if (this.mode === 'follow') {
      // Dynamic chase camera with interior wall clamping and stable horizon
      const sideOffset = sx >= 0 ? -3.2 : 3.2;
      this._targetPos.set(
        clamp(sx * 0.58 + sideOffset, -10.8, 10.8),
        clamp(sy * 0.45 + 2.35, 2.0, 7.6),
        clamp(sz + 5.65, 3.8, 11.8)
      );
      this._targetLook.set(
        clamp(sx * 0.82, -3.8, 3.8),
        clamp(sy * 0.68, 0.72, 4.2),
        clamp(sz * 0.82, -6.5, 6.5)
      );
      this._targetFov = 47.0;
    }

    const posRate = 1 - Math.exp(-safeDt * (this.mode === 'showcase' ? 1.8 : this.mode === 'follow' ? 4.6 : 4.0));
    const lookRate = 1 - Math.exp(-safeDt * (this.mode === 'showcase' ? 2.0 : this.mode === 'follow' ? 5.6 : 4.8));
    const fovRate = 1 - Math.exp(-safeDt * 3.2);

    this._basePos.lerp(this._targetPos, posRate);
    this._curLook.lerp(this._targetLook, lookRate);

    // Apply brief, rapidly decaying smash camera shake without polluting _basePos
    if (this._shakeTime > 0) {
      this._shakeTime = Math.max(0, this._shakeTime - safeDt);
      const decay = Math.pow(this._shakeTime / Math.max(0.001, this._shakeDuration), 1.8);
      const amp = this._shakeIntensity * decay;
      const t = this._idleTime * 58 + this._shakePhase;
      this._shakeOffset.set(
        Math.sin(t) * amp,
        Math.cos(t * 1.37) * amp * 0.85,
        Math.sin(t * 0.83) * amp * 0.4
      );
      this.camera.position.copy(this._basePos).add(this._shakeOffset);
      this.camera.lookAt(
        this._curLook.x + this._shakeOffset.x * 0.35,
        this._curLook.y + this._shakeOffset.y * 0.35,
        this._curLook.z
      );
    } else {
      this._shakeOffset.set(0, 0, 0);
      this.camera.position.copy(this._basePos);
      this.camera.lookAt(this._curLook);
    }

    if (Math.abs(this.camera.fov - this._targetFov) > 0.02) {
      this.camera.fov += (this._targetFov - this.camera.fov) * fovRate;
      this.camera.updateProjectionMatrix();
    }
  }
}
