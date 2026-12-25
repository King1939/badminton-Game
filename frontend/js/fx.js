import * as THREE from 'three';

function clamp(v, lo, hi) {
  return v < lo ? lo : v > hi ? hi : v;
}

/**
 * Manga-Style Hit FX & Dynamic Speed-Colored Ribbon Trail System.
 *
 * Strictly replay-safe & scrub-safe:
 * - Calling reset() immediately clears trail history, shockwaves, speed lines,
 *   sparks, and landing ripples so timeline seeking never leaves stretched or stuck FX.
 * - Uses pre-allocated geometry/object pools to avoid runtime GC hitches.
 */
export class MangaFXSystem {
  constructor(scene) {
    this.scene = scene;
    this.root = new THREE.Group();
    this.root.name = 'manga_fx_system';
    this.scene.add(this.root);

    this._initRibbonTrail();
    this._initShockwaves();
    this._initSpeedLines();
    this._initSparks();
    this._initLandingRipples();

    // Reusable scratch vectors & colors
    this._vSeg = new THREE.Vector3();
    this._vCam = new THREE.Vector3();
    this._vRight = new THREE.Vector3();
    this._vDir = new THREE.Vector3();
    this._vUp = new THREE.Vector3(0, 1, 0);
    this._vNormal = new THREE.Vector3(0, 0, 1);
    this._qTmp = new THREE.Quaternion();

    // Speed-tier manga palette:
    // Clear/Net (#E0F2FE) -> Fast Drive (#FBBF24) -> Fiery Smash (#FF4D2E)
    this._cLow = new THREE.Color(0xe0f2fe);
    this._cMid = new THREE.Color(0xfbbf24);
    this._cHigh = new THREE.Color(0xff4d2e);
    this._cTmp = new THREE.Color();
  }

  // =========================================================================
  // 1. DYNAMIC SPEED-COLORED RIBBON TRAIL (Custom Alpha Shader for Bright Gym)
  // =========================================================================
  _initRibbonTrail() {
    this.MAX_TRAIL = 42;
    this._trailHistory = [];

    const vertCount = this.MAX_TRAIL * 2;
    this._trailPos = new Float32Array(vertCount * 3);
    this._trailCol = new Float32Array(vertCount * 3);
    this._trailAlpha = new Float32Array(vertCount);

    const indices = [];
    for (let i = 0; i < this.MAX_TRAIL - 1; i++) {
      const a = i * 2;
      const b = i * 2 + 1;
      const c = (i + 1) * 2;
      const d = (i + 1) * 2 + 1;
      indices.push(a, c, b, b, c, d);
    }

    this._trailGeom = new THREE.BufferGeometry();
    this._trailGeom.setAttribute('position', new THREE.BufferAttribute(this._trailPos, 3));
    this._trailGeom.setAttribute('aColor', new THREE.BufferAttribute(this._trailCol, 3));
    this._trailGeom.setAttribute('aAlpha', new THREE.BufferAttribute(this._trailAlpha, 1));
    this._trailGeom.setIndex(indices);
    this._trailGeom.setDrawRange(0, 0);

    // Custom unlit shader with per-vertex alpha so colors stay crisp & vivid
    // against both the bright cream walls (#F5EFE6) and green court (#2F8F76).
    const trailMat = new THREE.ShaderMaterial({
      uniforms: {},
      vertexShader: `
        attribute vec3 aColor;
        attribute float aAlpha;
        varying vec3 vColor;
        varying float vAlpha;
        void main() {
          vColor = aColor;
          vAlpha = aAlpha;
          gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
        }
      `,
      fragmentShader: `
        varying vec3 vColor;
        varying float vAlpha;
        void main() {
          if (vAlpha <= 0.004) discard;
          gl_FragColor = vec4(vColor, vAlpha);
        }
      `,
      transparent: true,
      depthWrite: false,
      side: THREE.DoubleSide,
    });

    this._trailMesh = new THREE.Mesh(this._trailGeom, trailMat);
    this._trailMesh.frustumCulled = false;
    this._trailMesh.renderOrder = 4;
    this.root.add(this._trailMesh);
  }

  // =========================================================================
  // 2. SHOCKWAVE RINGS (Single clean ring on normal hit; double ring on smash)
  // =========================================================================
  _initShockwaves() {
    this._rings = [];
    const ringGeom = new THREE.RingGeometry(0.76, 1.0, 32);
    for (let i = 0; i < 10; i++) {
      const mat = new THREE.MeshBasicMaterial({
        color: 0xffffff,
        transparent: true,
        opacity: 0,
        side: THREE.DoubleSide,
        depthWrite: false,
      });
      const mesh = new THREE.Mesh(ringGeom, mat);
      mesh.visible = false;
      mesh.renderOrder = 5;
      this.root.add(mesh);
      this._rings.push({
        mesh,
        active: false,
        age: 0,
        duration: 0.22,
        startScale: 0.08,
        endScale: 0.62,
        maxOpacity: 0.85,
      });
    }
  }

  _spawnRing({ pos, dir, color, startScale, endScale, duration, maxOpacity }) {
    const slot = this._rings.find((r) => !r.active) || this._rings[0];
    slot.active = true;
    slot.age = 0;
    slot.duration = duration;
    slot.startScale = startScale;
    slot.endScale = endScale;
    slot.maxOpacity = maxOpacity;

    slot.mesh.visible = true;
    slot.mesh.position.set(pos[0], pos[1], pos[2]);
    slot.mesh.material.color.setHex(color);
    slot.mesh.material.opacity = maxOpacity;
    slot.mesh.scale.setScalar(startScale);

    // Orient ring plane perpendicular to outgoing shuttle velocity
    this._vDir.set(dir[0] || 0, dir[1] || 0, dir[2] || 1);
    if (this._vDir.lengthSq() < 1e-5) this._vDir.set(0, 0, 1);
    this._vDir.normalize();
    slot.mesh.quaternion.setFromUnitVectors(this._vNormal, this._vDir);
  }

  // =========================================================================
  // 3. MANGA RADIAL SPEED LINES (5-8 crisp burst streaks at contact)
  // =========================================================================
  _initSpeedLines() {
    this._speedLines = [];
    // Tapered manga needle diamond
    const shape = new THREE.Shape();
    shape.moveTo(0, 0.5);
    shape.lineTo(0.06, 0.0);
    shape.lineTo(0, -0.5);
    shape.lineTo(-0.06, 0.0);
    shape.closePath();
    const geom = new THREE.ShapeGeometry(shape);

    for (let i = 0; i < 24; i++) {
      const mat = new THREE.MeshBasicMaterial({
        color: 0xfff8e7,
        transparent: true,
        opacity: 0,
        side: THREE.DoubleSide,
        depthWrite: false,
      });
      const mesh = new THREE.Mesh(geom, mat);
      mesh.visible = false;
      mesh.renderOrder = 5;
      this.root.add(mesh);
      this._speedLines.push({
        mesh,
        active: false,
        age: 0,
        duration: 0.16,
        origin: new THREE.Vector3(),
        dir: new THREE.Vector3(),
        speed: 3.0,
        baseLen: 0.28,
        baseWidth: 0.22,
        maxOpacity: 0.9,
      });
    }
  }

  _spawnSpeedLines({ pos, vel, count, color, isSmash }) {
    // Build orthonormal basis around shot direction so lines fan out in the impact plane
    this._vDir.set(vel[0] || 0, vel[1] || 0, vel[2] || 1);
    if (this._vDir.lengthSq() < 1e-5) this._vDir.set(0, 0, 1);
    this._vDir.normalize();

    const ref = Math.abs(this._vDir.y) > 0.9 ? new THREE.Vector3(1, 0, 0) : this._vUp;
    const tangentA = new THREE.Vector3().crossVectors(this._vDir, ref).normalize();
    const tangentB = new THREE.Vector3().crossVectors(this._vDir, tangentA).normalize();

    for (let i = 0; i < count; i++) {
      const slot = this._speedLines.find((s) => !s.active);
      if (!slot) break;

      const angle = (i / count) * Math.PI * 2 + (Math.random() - 0.5) * 0.35;
      const radialDir = new THREE.Vector3()
        .addScaledVector(tangentA, Math.cos(angle))
        .addScaledVector(tangentB, Math.sin(angle))
        .addScaledVector(this._vDir, (Math.random() - 0.35) * 0.32)
        .normalize();

      slot.active = true;
      slot.age = 0;
      slot.duration = isSmash ? 0.19 + Math.random() * 0.05 : 0.14 + Math.random() * 0.04;
      slot.origin.set(pos[0], pos[1], pos[2]);
      slot.dir.copy(radialDir);
      slot.speed = isSmash ? 3.8 + Math.random() * 1.8 : 2.2 + Math.random() * 1.0;
      slot.baseLen = isSmash ? 0.38 + Math.random() * 0.18 : 0.22 + Math.random() * 0.10;
      slot.baseWidth = isSmash ? 0.36 : 0.24;
      slot.maxOpacity = isSmash ? 0.95 : 0.82;

      slot.mesh.visible = true;
      slot.mesh.material.color.setHex(color);
      slot.mesh.material.opacity = slot.maxOpacity;
      slot.mesh.position.copy(slot.origin).addScaledVector(radialDir, 0.10);
      slot.mesh.quaternion.setFromUnitVectors(this._vUp, radialDir);
      slot.mesh.scale.set(slot.baseWidth, slot.baseLen, 1);
    }
  }

  // =========================================================================
  // 4. SMASH GEOMETRIC SPARK SHARDS (Crisp Anime Orange-Gold Sparks)
  // =========================================================================
  _initSparks() {
    this._sparks = [];
    const sparkGeom = new THREE.OctahedronGeometry(0.036, 0);
    sparkGeom.scale(0.55, 2.2, 0.55);

    for (let i = 0; i < 28; i++) {
      const mat = new THREE.MeshBasicMaterial({
        color: 0xff8a2b,
        transparent: true,
        opacity: 0,
        depthWrite: false,
      });
      const mesh = new THREE.Mesh(sparkGeom, mat);
      mesh.visible = false;
      mesh.renderOrder = 5;
      this.root.add(mesh);
      this._sparks.push({
        mesh,
        active: false,
        age: 0,
        duration: 0.28,
        vel: new THREE.Vector3(),
      });
    }
  }

  _spawnSparks(pos, vel, count = 12) {
    const palette = [0xff4d2e, 0xff8a2b, 0xfbbf24, 0xfff3c4];
    this._vDir.set(vel[0] || 0, vel[1] || 0, vel[2] || 1);
    if (this._vDir.lengthSq() > 1e-5) this._vDir.normalize();

    for (let i = 0; i < count; i++) {
      const slot = this._sparks.find((s) => !s.active);
      if (!slot) break;

      slot.active = true;
      slot.age = 0;
      slot.duration = 0.22 + Math.random() * 0.14;

      // Burst outward with slight forward bias along smash direction
      const theta = Math.random() * Math.PI * 2;
      const phi = (Math.random() - 0.35) * Math.PI * 0.85;
      const spd = 3.2 + Math.random() * 4.2;
      slot.vel.set(
        Math.cos(theta) * Math.cos(phi) * spd + this._vDir.x * 2.2,
        Math.sin(phi) * spd + this._vDir.y * 1.4 + 0.6,
        Math.sin(theta) * Math.cos(phi) * spd + this._vDir.z * 2.2
      );

      slot.mesh.visible = true;
      slot.mesh.position.set(pos[0], pos[1], pos[2]);
      slot.mesh.material.color.setHex(palette[i % palette.length]);
      slot.mesh.material.opacity = 0.95;
      slot.mesh.scale.setScalar(0.85 + Math.random() * 0.55);
    }
  }

  // =========================================================================
  // 5. LANDING RIPPLES (In-bounds emerald/gold vs Out-of-bounds crimson pulse)
  // =========================================================================
  _initLandingRipples() {
    this._ripples = [];
    const ringGeom = new THREE.RingGeometry(0.82, 1.0, 36);
    const dotGeom = new THREE.CircleGeometry(0.11, 20);

    for (let i = 0; i < 4; i++) {
      const group = new THREE.Group();
      group.visible = false;

      const outerMat = new THREE.MeshBasicMaterial({
        color: 0x34d399,
        transparent: true,
        opacity: 0,
        side: THREE.DoubleSide,
        depthWrite: false,
      });
      const outer = new THREE.Mesh(ringGeom, outerMat);
      outer.rotation.x = -Math.PI / 2;
      outer.renderOrder = 3;
      group.add(outer);

      const innerMat = new THREE.MeshBasicMaterial({
        color: 0xfbbf24,
        transparent: true,
        opacity: 0,
        side: THREE.DoubleSide,
        depthWrite: false,
      });
      const inner = new THREE.Mesh(ringGeom, innerMat);
      inner.rotation.x = -Math.PI / 2;
      inner.renderOrder = 3;
      group.add(inner);

      const dotMat = new THREE.MeshBasicMaterial({
        color: 0xffffff,
        transparent: true,
        opacity: 0,
        depthWrite: false,
      });
      const dot = new THREE.Mesh(dotGeom, dotMat);
      dot.rotation.x = -Math.PI / 2;
      dot.renderOrder = 3;
      group.add(dot);

      this.root.add(group);
      this._ripples.push({
        group,
        outer,
        inner,
        dot,
        active: false,
        isInBounds: true,
        age: 0,
        duration: 1.15,
      });
    }
  }

  // =========================================================================
  // PUBLIC TRIGGERS
  // =========================================================================

  /**
   * Triggers manga hit impact FX at the shuttle-racket contact point.
   * @returns {{ isSmash: boolean }}
   */
  triggerHit({ pos, vel, speed, shotType }) {
    if (!pos) return { isSmash: false };
    const isSmash = shotType === 'SMASH' || speed >= 26;

    if (isSmash) {
      // Double shockwave: crisp white-gold inner + fiery orange-red outer
      this._spawnRing({
        pos,
        dir: vel || [0, 0, 1],
        color: 0xfff6d6,
        startScale: 0.08,
        endScale: 0.72,
        duration: 0.20,
        maxOpacity: 0.94,
      });
      this._spawnRing({
        pos,
        dir: vel || [0, 0, 1],
        color: 0xff4d2e,
        startScale: 0.14,
        endScale: 1.08,
        duration: 0.28,
        maxOpacity: 0.85,
      });
      this._spawnSpeedLines({
        pos,
        vel: vel || [0, 0, 1],
        count: 8,
        color: 0xfbbf24,
        isSmash: true,
      });
      this._spawnSparks(pos, vel || [0, 0, 1], 12);
    } else {
      // Clean single white/pale-gold shockwave + 6 crisp manga speed lines
      this._spawnRing({
        pos,
        dir: vel || [0, 0, 1],
        color: 0xfffaf0,
        startScale: 0.06,
        endScale: 0.46,
        duration: 0.18,
        maxOpacity: 0.78,
      });
      this._spawnSpeedLines({
        pos,
        vel: vel || [0, 0, 1],
        count: 6,
        color: 0xffffff,
        isSmash: false,
      });
    }

    return { isSmash };
  }

  /**
   * Triggers a court landing ripple ring at (x, z).
   * In-bounds: crisp emerald/gold double ring; Out/Fault: pulsing alert red ring.
   */
  triggerLanding(x, z, isInBounds) {
    const slot = this._ripples.find((r) => !r.active) || this._ripples[0];
    slot.active = true;
    slot.isInBounds = Boolean(isInBounds);
    slot.age = 0;
    slot.duration = 1.15;

    slot.group.visible = true;
    slot.group.position.set(x, 0.009, z);

    if (isInBounds) {
      slot.outer.material.color.setHex(0x2dd4bf);
      slot.inner.material.color.setHex(0xfbbf24);
      slot.dot.material.color.setHex(0xfef9c3);
    } else {
      slot.outer.material.color.setHex(0xef4444);
      slot.inner.material.color.setHex(0xfca5a5);
      slot.dot.material.color.setHex(0xef4444);
    }
  }

  /**
   * Scrub-safe full reset: immediately clears trail and all active transient FX.
   */
  reset() {
    this._trailHistory.length = 0;
    this._trailGeom.setDrawRange(0, 0);

    for (const r of this._rings) {
      r.active = false;
      r.mesh.visible = false;
    }
    for (const l of this._speedLines) {
      l.active = false;
      l.mesh.visible = false;
    }
    for (const s of this._sparks) {
      s.active = false;
      s.mesh.visible = false;
    }
    for (const rp of this._ripples) {
      rp.active = false;
      rp.group.visible = false;
    }
  }

  clearTrail() {
    this._trailHistory.length = 0;
    this._trailGeom.setDrawRange(0, 0);
  }

  // =========================================================================
  // PER-FRAME UPDATE
  // =========================================================================
  update({ shuttle, camera, dt, isTeleport, isPlaying }) {
    const safeDt = Math.min(0.05, Math.max(0, dt || 0));

    // 1. Update Ribbon Trail
    if (isTeleport) {
      this.clearTrail();
    }

    if (shuttle) {
      const speed = shuttle.speed;
      if (isPlaying && speed > 1.2 && shuttle.y > 0.05) {
        const last = this._trailHistory[this._trailHistory.length - 1];
        if (
          !last ||
          Math.hypot(shuttle.x - last.x, shuttle.y - last.y, shuttle.z - last.z) > 0.05
        ) {
          this._trailHistory.push({
            x: shuttle.x,
            y: shuttle.y,
            z: shuttle.z,
            speed,
          });
          if (this._trailHistory.length > this.MAX_TRAIL) {
            this._trailHistory.shift();
          }
        }
      } else if (isPlaying && this._trailHistory.length > 0 && safeDt > 0) {
        // Gently retract tail when shuttle lands / stops
        this._trailHistory.shift();
      }
    }

    this._rebuildRibbonGeometry(camera);

    // 2. Update Shockwave Rings
    for (const r of this._rings) {
      if (!r.active) continue;
      r.age += safeDt;
      const p = r.age / r.duration;
      if (p >= 1) {
        r.active = false;
        r.mesh.visible = false;
      } else {
        const ease = 1 - Math.pow(1 - p, 3);
        r.mesh.scale.setScalar(r.startScale + (r.endScale - r.startScale) * ease);
        r.mesh.material.opacity = r.maxOpacity * Math.pow(1 - p, 1.6);
      }
    }

    // 3. Update Manga Radial Speed Lines
    for (const l of this._speedLines) {
      if (!l.active) continue;
      l.age += safeDt;
      const p = l.age / l.duration;
      if (p >= 1) {
        l.active = false;
        l.mesh.visible = false;
      } else {
        const ease = 1 - Math.pow(1 - p, 2.2);
        const dist = 0.08 + ease * l.speed * l.duration;
        l.mesh.position.copy(l.origin).addScaledVector(l.dir, dist);
        const lenScale = l.baseLen * (1 - p * 0.55);
        const widScale = l.baseWidth * (1 - p * 0.7);
        l.mesh.scale.set(widScale, lenScale, 1);
        l.mesh.material.opacity = l.maxOpacity * (1 - p);
      }
    }

    // 4. Update Geometric Spark Shards
    for (const s of this._sparks) {
      if (!s.active) continue;
      s.age += safeDt;
      const p = s.age / s.duration;
      if (p >= 1) {
        s.active = false;
        s.mesh.visible = false;
      } else {
        // Fast drag + light gravity for crisp manga spark arc
        const drag = Math.exp(-safeDt * 6.5);
        s.vel.multiplyScalar(drag);
        s.vel.y -= 7.5 * safeDt;
        s.mesh.position.addScaledVector(s.vel, safeDt);
        if (s.vel.lengthSq() > 1e-4) {
          this._vDir.copy(s.vel).normalize();
          s.mesh.quaternion.setFromUnitVectors(this._vUp, this._vDir);
        }
        s.mesh.material.opacity = 0.95 * (1 - p * p);
        s.mesh.scale.setScalar((1 - p * 0.65) * 1.0);
      }
    }

    // 5. Update Court Landing Ripples (fast expansion + brief linger)
    for (const rp of this._ripples) {
      if (!rp.active) continue;
      rp.age += safeDt;
      const p = rp.age / rp.duration;
      if (p >= 1) {
        rp.active = false;
        rp.group.visible = false;
      } else {
        const expandP = clamp(p / 0.55, 0, 1);
        const ease = 1 - Math.pow(1 - expandP, 3);
        const fade = p < 0.65 ? 1.0 : 1.0 - (p - 0.65) / 0.35;

        const outerR = 0.14 + ease * 0.68;
        const innerR = 0.10 + ease * 0.42;
        rp.outer.scale.setScalar(outerR);
        rp.inner.scale.setScalar(innerR);

        if (rp.isInBounds) {
          rp.outer.material.opacity = 0.85 * fade * (1 - expandP * 0.35);
          rp.inner.material.opacity = 0.78 * fade;
          rp.dot.material.opacity = 0.88 * fade;
        } else {
          const pulse = 0.65 + 0.35 * Math.sin(rp.age * 24);
          rp.outer.material.opacity = 0.92 * fade * pulse;
          rp.inner.material.opacity = 0.82 * fade;
          rp.dot.material.opacity = 0.92 * fade * pulse;
        }
      }
    }
  }

  _rebuildRibbonGeometry(camera) {
    const n = this._trailHistory.length;
    if (n < 2 || !camera) {
      this._trailGeom.setDrawRange(0, 0);
      return;
    }

    for (let i = 0; i < n; i++) {
      const pt = this._trailHistory[i];
      const prev = this._trailHistory[Math.max(0, i - 1)];
      const next = this._trailHistory[Math.min(n - 1, i + 1)];

      this._vSeg.set(next.x - prev.x, next.y - prev.y, next.z - prev.z);
      if (this._vSeg.lengthSq() < 1e-6) this._vSeg.set(0, 1, 0);
      this._vSeg.normalize();

      this._vCam
        .set(camera.position.x - pt.x, camera.position.y - pt.y, camera.position.z - pt.z)
        .normalize();

      this._vRight.crossVectors(this._vSeg, this._vCam);
      if (this._vRight.lengthSq() < 1e-5) this._vRight.set(1, 0, 0);
      this._vRight.normalize();

      // 0 = tail, 1 = shuttle head
      const life = i / (n - 1);
      const speedFactor = clamp(pt.speed / 18, 0.75, 1.55);
      const halfW = (0.006 + Math.pow(life, 1.25) * 0.056) * speedFactor;

      const base = i * 6;
      this._trailPos[base] = pt.x - this._vRight.x * halfW;
      this._trailPos[base + 1] = pt.y - this._vRight.y * halfW;
      this._trailPos[base + 2] = pt.z - this._vRight.z * halfW;

      this._trailPos[base + 3] = pt.x + this._vRight.x * halfW;
      this._trailPos[base + 4] = pt.y + this._vRight.y * halfW;
      this._trailPos[base + 5] = pt.z + this._vRight.z * halfW;

      // Speed-tiered color interpolation:
      // <= 14 m/s: #E0F2FE | 14..24 m/s: -> #FBBF24 | >= 24 m/s: -> #FF4D2E
      if (pt.speed >= 24) {
        const t = clamp((pt.speed - 24) / 10, 0, 1);
        this._cTmp.copy(this._cMid).lerp(this._cHigh, t);
      } else if (pt.speed >= 14) {
        const t = clamp((pt.speed - 14) / 10, 0, 1);
        this._cTmp.copy(this._cLow).lerp(this._cMid, t);
      } else {
        this._cTmp.copy(this._cLow);
      }

      this._trailCol[base] = this._cTmp.r;
      this._trailCol[base + 1] = this._cTmp.g;
      this._trailCol[base + 2] = this._cTmp.b;
      this._trailCol[base + 3] = this._cTmp.r;
      this._trailCol[base + 4] = this._cTmp.g;
      this._trailCol[base + 5] = this._cTmp.b;

      const alpha = Math.pow(life, 1.65) * (pt.speed >= 24 ? 0.84 : 0.68);
      this._trailAlpha[i * 2] = alpha;
      this._trailAlpha[i * 2 + 1] = alpha;
    }

    this._trailGeom.getAttribute('position').needsUpdate = true;
    this._trailGeom.getAttribute('aColor').needsUpdate = true;
    this._trailGeom.getAttribute('aAlpha').needsUpdate = true;
    this._trailGeom.setDrawRange(0, (n - 1) * 6);
  }
}
