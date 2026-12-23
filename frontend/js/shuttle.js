import * as THREE from 'three';

/**
 * Generates a translucent string-bed texture for the racket head.
 */
function createStringBedTexture() {
  const size = 256;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, size, size);

  ctx.strokeStyle = 'rgba(241, 245, 249, 0.82)';
  ctx.lineWidth = 2.0;
  const step = 16;
  for (let i = step; i < size; i += step) {
    ctx.beginPath();
    ctx.moveTo(i, 0);
    ctx.lineTo(i, size);
    ctx.stroke();

    ctx.beginPath();
    ctx.moveTo(0, i);
    ctx.lineTo(size, i);
    ctx.stroke();
  }

  const tex = new THREE.CanvasTexture(canvas);
  tex.anisotropy = 4;
  return tex;
}

let sharedStringTex = null;

/**
 * Creates a detailed dual-tone carbon-fiber badminton racket mounted along +Y (handle at origin).
 * Real proportions: total length ~0.675m.
 */
export function createRacket(accentColor = 0x38bdf8) {
  const racket = new THREE.Group();
  racket.name = 'carbon_racket';

  const carbonMat = new THREE.MeshStandardMaterial({
    color: 0x181f2a,
    metalness: 0.72,
    roughness: 0.28,
  });
  const accentMat = new THREE.MeshStandardMaterial({
    color: accentColor,
    metalness: 0.45,
    roughness: 0.32,
  });
  const gripMat = new THREE.MeshStandardMaterial({
    color: 0x0f172a,
    roughness: 0.92,
    metalness: 0.0,
  });

  // 1. Handle with PU overgrip (0.0 -> 0.19m)
  const handle = new THREE.Mesh(
    new THREE.CylinderGeometry(0.0155, 0.0165, 0.185, 10),
    gripMat
  );
  handle.position.y = 0.092;
  handle.scale.set(1.0, 1.0, 1.18);
  handle.castShadow = true;
  racket.add(handle);

  // Subtle ribbed overgrip wrap rings
  const gripRingMat = new THREE.MeshStandardMaterial({ color: accentColor, roughness: 0.75 });
  const topBand = new THREE.Mesh(new THREE.CylinderGeometry(0.017, 0.017, 0.018, 12), gripRingMat);
  topBand.position.y = 0.182;
  racket.add(topBand);

  // Butt cap
  const buttCap = new THREE.Mesh(new THREE.CylinderGeometry(0.0185, 0.021, 0.016, 12), carbonMat);
  buttCap.position.y = 0.0;
  racket.add(buttCap);

  // 2. Tapered cone cap (0.19 -> 0.24m)
  const cone = new THREE.Mesh(new THREE.CylinderGeometry(0.006, 0.0165, 0.045, 12), accentMat);
  cone.position.y = 0.212;
  racket.add(cone);

  // 3. Slim high-modulus carbon shaft (0.23 -> 0.44m)
  const shaft = new THREE.Mesh(new THREE.CylinderGeometry(0.0038, 0.0046, 0.215, 10), carbonMat);
  shaft.position.y = 0.34;
  shaft.castShadow = true;
  racket.add(shaft);

  // Dual-tone shaft accent sleeve
  const shaftAccent = new THREE.Mesh(new THREE.CylinderGeometry(0.0047, 0.0047, 0.055, 10), accentMat);
  shaftAccent.position.y = 0.365;
  racket.add(shaftAccent);

  // 4. T-Joint throat
  const tJoint = new THREE.Mesh(new THREE.BoxGeometry(0.022, 0.02, 0.011), carbonMat);
  tJoint.position.y = 0.452;
  racket.add(tJoint);

  // 5. Isometric-oval carbon frame (center at y = 0.57m, halfW = 0.102m, halfH = 0.122m)
  const headY = 0.57;
  const rx = 0.102;
  const ry = 0.122;

  const ellipsePts = [];
  const segs = 36;
  for (let i = 0; i <= segs; i++) {
    const a = (i / segs) * Math.PI * 2;
    // Slight isometric flattening at top
    const topFlatten = Math.sin(a) > 0 ? 0.94 : 1.0;
    const x = Math.cos(a) * rx * (1 + 0.05 * Math.pow(Math.max(0, Math.sin(a)), 2));
    const y = headY + Math.sin(a) * ry * topFlatten;
    ellipsePts.push(new THREE.Vector3(x, y, 0));
  }
  const frameCurve = new THREE.CatmullRomCurve3(ellipsePts, true);
  const frameMesh = new THREE.Mesh(
    new THREE.TubeGeometry(frameCurve, 44, 0.0068, 8, true),
    carbonMat
  );
  frameMesh.castShadow = true;
  racket.add(frameMesh);

  // Dual-tone side accent arcs on racket frame
  for (const s of [-1, 1]) {
    const arcPts = [];
    for (let i = 0; i <= 10; i++) {
      const a = (s > 0 ? -0.45 : Math.PI - 0.45) + (i / 10) * 0.9;
      arcPts.push(new THREE.Vector3(Math.cos(a) * rx, headY + Math.sin(a) * ry, 0));
    }
    const arc = new THREE.Mesh(
      new THREE.TubeGeometry(new THREE.CatmullRomCurve3(arcPts), 10, 0.0073, 6, false),
      accentMat
    );
    racket.add(arc);
  }

  // 6. Translucent crossed string bed
  if (!sharedStringTex) sharedStringTex = createStringBedTexture();
  const stringGeom = new THREE.CircleGeometry(1, 28);
  stringGeom.scale(rx - 0.004, ry - 0.005, 1);
  const stringMat = new THREE.MeshBasicMaterial({
    map: sharedStringTex,
    transparent: true,
    opacity: 0.72,
    side: THREE.DoubleSide,
    depthWrite: false,
  });
  const stringBed = new THREE.Mesh(stringGeom, stringMat);
  stringBed.position.y = headY;
  racket.add(stringBed);

  return racket;
}

/**
 * Procedural high-detail BWF shuttlecock + ribbon trail + dynamic ground shadow & target ring.
 * Local orientation: cork nose points toward +Y, feather skirt flares toward -Y.
 */
export function createShuttleSystem(scene) {
  const group = new THREE.Group();
  group.name = 'shuttlecock';

  // Slightly scaled up (~1.65x) for unmistakable broadcast legibility at 3D arena distance
  const visualScale = 1.68;
  const model = new THREE.Group();
  model.scale.setScalar(visualScale);

  // 1. LatheGeometry cork base (rounded nose pointing +Y)
  const corkPts = [
    new THREE.Vector2(0.0, 0.022),
    new THREE.Vector2(0.008, 0.020),
    new THREE.Vector2(0.013, 0.014),
    new THREE.Vector2(0.0145, 0.005),
    new THREE.Vector2(0.0138, -0.005),
    new THREE.Vector2(0.012, -0.010),
    new THREE.Vector2(0.0, -0.010),
  ];
  const corkGeom = new THREE.LatheGeometry(corkPts, 20);
  const corkMat = new THREE.MeshStandardMaterial({
    color: 0xfef3c7,
    roughness: 0.55,
    metalness: 0.05,
    emissive: 0x3b2f10,
    emissiveIntensity: 0.18,
  });
  const cork = new THREE.Mesh(corkGeom, corkMat);
  cork.castShadow = true;
  model.add(cork);

  // Red/gold trim collar band around cork skirt
  const band = new THREE.Mesh(
    new THREE.CylinderGeometry(0.014, 0.0143, 0.0045, 20),
    new THREE.MeshStandardMaterial({ color: 0xe11d48, roughness: 0.4 })
  );
  band.position.y = -0.006;
  model.add(band);

  // 2. 16 individual overlapping angled goose feathers forming classic conical skirt
  const featherCount = 16;
  const featherMat = new THREE.MeshStandardMaterial({
    color: 0xffffff,
    emissive: 0xe0f2fe,
    emissiveIntensity: 0.25,
    roughness: 0.5,
    side: THREE.DoubleSide,
  });
  const stemMat = new THREE.MeshBasicMaterial({ color: 0xf8fafc });

  // Slightly tapered curved feather vane shape
  const fShape = new THREE.Shape();
  fShape.moveTo(0, 0);
  fShape.quadraticCurveTo(0.008, -0.028, 0.011, -0.056);
  fShape.quadraticCurveTo(0.0, -0.062, -0.007, -0.054);
  fShape.quadraticCurveTo(-0.004, -0.025, 0, 0);
  const featherGeom = new THREE.ShapeGeometry(fShape, 6);

  for (let i = 0; i < featherCount; i++) {
    const angle = (i / featherCount) * Math.PI * 2;
    const pivot = new THREE.Group();
    pivot.rotation.y = angle;

    const vaneHolder = new THREE.Group();
    vaneHolder.position.set(0.012, -0.008, 0);
    // Flare outward ~21 deg and tilt slightly to create real overlapping turbine spin angle
    vaneHolder.rotation.z = 0.36;
    vaneHolder.rotation.y = 0.24;

    const vane = new THREE.Mesh(featherGeom, featherMat);
    vaneHolder.add(vane);

    const stem = new THREE.Mesh(
      new THREE.CylinderGeometry(0.0007, 0.0011, 0.056, 4),
      stemMat
    );
    stem.position.set(0.001, -0.027, 0.0005);
    vaneHolder.add(stem);

    pivot.add(vaneHolder);
    model.add(pivot);
  }

  // Tie rings around feather stems for realism
  const tieMat = new THREE.MeshBasicMaterial({ color: 0xe2e8f0 });
  const ring1 = new THREE.Mesh(new THREE.TorusGeometry(0.0165, 0.0009, 6, 24), tieMat);
  ring1.rotation.x = Math.PI / 2;
  ring1.position.y = -0.02;
  model.add(ring1);

  const ring2 = new THREE.Mesh(new THREE.TorusGeometry(0.022, 0.0009, 6, 24), tieMat);
  ring2.rotation.x = Math.PI / 2;
  ring2.position.y = -0.036;
  model.add(ring2);

  // Soft outer visibility halo so shuttle reads clearly against arena dark walls & white lines
  const glowSprite = new THREE.Mesh(
    new THREE.SphereGeometry(0.042, 12, 10),
    new THREE.MeshBasicMaterial({
      color: 0xe0f2fe,
      transparent: true,
      opacity: 0.22,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    })
  );
  glowSprite.position.y = -0.01;
  model.add(glowSprite);

  group.add(model);
  scene.add(group);

  // 3. Dynamic glowing Ribbon Trail (triangle strip)
  const MAX_TRAIL = 52;
  const trailPositions = new Float32Array(MAX_TRAIL * 2 * 3);
  const trailColors = new Float32Array(MAX_TRAIL * 2 * 3);
  const trailIndices = [];
  for (let i = 0; i < MAX_TRAIL - 1; i++) {
    const a = i * 2;
    const b = i * 2 + 1;
    const c = (i + 1) * 2;
    const d = (i + 1) * 2 + 1;
    trailIndices.push(a, c, b, b, c, d);
  }
  const trailGeom = new THREE.BufferGeometry();
  trailGeom.setAttribute('position', new THREE.BufferAttribute(trailPositions, 3));
  trailGeom.setAttribute('color', new THREE.BufferAttribute(trailColors, 3));
  trailGeom.setIndex(trailIndices);
  trailGeom.setDrawRange(0, 0);

  const trailMat = new THREE.MeshBasicMaterial({
    vertexColors: true,
    transparent: true,
    opacity: 0.72,
    side: THREE.DoubleSide,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
  });
  const trailMesh = new THREE.Mesh(trailGeom, trailMat);
  trailMesh.frustumCulled = false;
  scene.add(trailMesh);

  // 4. Real-time ground shadow blob directly beneath shuttle
  const shadowBlob = new THREE.Mesh(
    new THREE.CircleGeometry(0.22, 24),
    new THREE.MeshBasicMaterial({
      color: 0x022c22,
      transparent: true,
      opacity: 0.42,
      depthWrite: false,
    })
  );
  shadowBlob.rotation.x = -Math.PI / 2;
  shadowBlob.position.y = 0.008;
  scene.add(shadowBlob);

  // 5. Dynamic predicted landing / target ring
  const targetGroup = new THREE.Group();
  const outerRing = new THREE.Mesh(
    new THREE.RingGeometry(0.18, 0.23, 32),
    new THREE.MeshBasicMaterial({
      color: 0x38bdf8,
      transparent: true,
      opacity: 0.72,
      side: THREE.DoubleSide,
      depthWrite: false,
    })
  );
  outerRing.rotation.x = -Math.PI / 2;
  targetGroup.add(outerRing);

  const innerDot = new THREE.Mesh(
    new THREE.CircleGeometry(0.055, 16),
    new THREE.MeshBasicMaterial({
      color: 0xf8fafc,
      transparent: true,
      opacity: 0.75,
      depthWrite: false,
    })
  );
  innerDot.rotation.x = -Math.PI / 2;
  targetGroup.add(innerDot);
  targetGroup.position.y = 0.01;
  targetGroup.visible = false;
  scene.add(targetGroup);

  // Reusable math temporaries
  const upVec = new THREE.Vector3(0, 1, 0);
  const velVec = new THREE.Vector3();
  const quat = new THREE.Quaternion();
  const rightVec = new THREE.Vector3();
  const camDir = new THREE.Vector3();
  const segDir = new THREE.Vector3();
  const cLow = new THREE.Color(0x38bdf8);   // Normal clear/drop cyan
  const cMid = new THREE.Color(0xfbbf24);   // Fast drive amber
  const cHigh = new THREE.Color(0xfb7185);  // Smash crimson/rose
  const tmpColor = new THREE.Color();

  let trailHistory = [];
  let spinAngle = 0;

  return {
    group,
    trailMesh,
    shadowBlob,
    targetGroup,
    clearTrail() {
      trailHistory = [];
      trailGeom.setDrawRange(0, 0);
    },
    update({ shuttle, target, camera, dt, isTeleport, timeSec }) {
      group.position.set(shuttle.x, Math.max(0.025, shuttle.y), shuttle.z);

      velVec.set(shuttle.vx, shuttle.vy, shuttle.vz);
      const speed = velVec.length();

      // Orient cork (+Y local) strictly along flight velocity vector
      if (speed > 0.35) {
        velVec.normalize();
        quat.setFromUnitVectors(upVec, velVec);
        group.quaternion.copy(quat);
        // Subtle axial feather spin proportional to speed
        spinAngle += dt * Math.min(28, speed * 1.4);
        model.rotation.y = spinAngle;
      } else {
        // Nearly stationary (serve ready / landed on court)
        if (shuttle.y < 0.08) {
          group.rotation.set(Math.PI * 0.42, 0.4, 0.2);
        } else {
          // Point gently downward/forward while waiting to serve
          group.rotation.set(0.35, 0, 0);
        }
      }

      // Ground contact shadow fades & expands with height
      shadowBlob.position.set(shuttle.x, 0.008, shuttle.z);
      const hFactor = Math.min(1, shuttle.y / 6.0);
      const sScale = 0.65 + hFactor * 1.45;
      shadowBlob.scale.set(sScale, sScale, 1);
      shadowBlob.material.opacity = Math.max(0.08, 0.46 * (1 - hFactor * 0.78));

      // Glow tint reflects speed
      const glowColor = speed > 22 ? 0xfb7185 : speed > 13 ? 0xfde68a : 0xe0f2fe;
      glowSprite.material.color.setHex(glowColor);
      glowSprite.material.opacity = speed > 18 ? 0.38 : 0.20;

      // Update dynamic target reticle
      if (target && shuttle.y > 0.05) {
        targetGroup.visible = true;
        targetGroup.position.set(target.x, 0.011, target.z);
        const pulse = 1 + Math.sin(timeSec * 8) * 0.14;
        outerRing.scale.set(pulse, pulse, 1);
        outerRing.material.color.setHex(target.player === 0 ? 0x38bdf8 : 0xfb7185);
      } else {
        targetGroup.visible = false;
      }

      // Update ribbon trail
      if (isTeleport) {
        trailHistory = [];
      }
      if (speed > 1.2 && shuttle.y > 0.04) {
        const last = trailHistory[trailHistory.length - 1];
        if (
          !last ||
          Math.hypot(shuttle.x - last.x, shuttle.y - last.y, shuttle.z - last.z) > 0.045
        ) {
          trailHistory.push({ x: shuttle.x, y: shuttle.y, z: shuttle.z, speed });
          if (trailHistory.length > MAX_TRAIL) trailHistory.shift();
        }
      } else if (trailHistory.length > 0 && dt > 0) {
        // Gently drain tail when ball stops
        trailHistory.shift();
      }

      if (trailHistory.length >= 2) {
        const posAttr = trailGeom.getAttribute('position');
        const colAttr = trailGeom.getAttribute('color');
        const n = trailHistory.length;

        for (let i = 0; i < n; i++) {
          const p = trailHistory[i];
          const prev = trailHistory[Math.max(0, i - 1)];
          const next = trailHistory[Math.min(n - 1, i + 1)];
          segDir.set(next.x - prev.x, next.y - prev.y, next.z - prev.z);
          if (segDir.lengthSq() < 1e-6) segDir.set(0, 1, 0);
          segDir.normalize();

          camDir.set(
            camera.position.x - p.x,
            camera.position.y - p.y,
            camera.position.z - p.z
          ).normalize();
          rightVec.crossVectors(segDir, camDir);
          if (rightVec.lengthSq() < 1e-5) rightVec.set(1, 0, 0);
          rightVec.normalize();

          const life = i / (n - 1); // 0 tail -> 1 head
          const speedBoost = Math.min(1.6, Math.max(0.7, p.speed / 16));
          const halfWidth = (0.012 + life * 0.055) * speedBoost;

          const baseIdx = i * 6;
          trailPositions[baseIdx] = p.x - rightVec.x * halfWidth;
          trailPositions[baseIdx + 1] = p.y - rightVec.y * halfWidth;
          trailPositions[baseIdx + 2] = p.z - rightVec.z * halfWidth;

          trailPositions[baseIdx + 3] = p.x + rightVec.x * halfWidth;
          trailPositions[baseIdx + 4] = p.y + rightVec.y * halfWidth;
          trailPositions[baseIdx + 5] = p.z + rightVec.z * halfWidth;

          // Color gradient by speed + fade along life
          if (p.speed > 20) {
            tmpColor.copy(cMid).lerp(cHigh, Math.min(1, (p.speed - 20) / 14));
          } else {
            tmpColor.copy(cLow).lerp(cMid, Math.min(1, Math.max(0, (p.speed - 10) / 10)));
          }
          const intensity = Math.pow(life, 1.5);
          tmpColor.multiplyScalar(intensity);

          trailColors[baseIdx] = tmpColor.r;
          trailColors[baseIdx + 1] = tmpColor.g;
          trailColors[baseIdx + 2] = tmpColor.b;
          trailColors[baseIdx + 3] = tmpColor.r;
          trailColors[baseIdx + 4] = tmpColor.g;
          trailColors[baseIdx + 5] = tmpColor.b;
        }

        posAttr.needsUpdate = true;
        colAttr.needsUpdate = true;
        trailGeom.setDrawRange(0, (n - 1) * 6);
      } else {
        trailGeom.setDrawRange(0, 0);
      }
    },
  };
}
