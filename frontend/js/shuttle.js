import * as THREE from 'three';

/**
 * Generates a crisp translucent string-bed texture for the racket head.
 */
function createStringBedTexture() {
  const size = 256;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, size, size);

  ctx.strokeStyle = 'rgba(255, 255, 255, 0.85)';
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

/**
 * Generates a soft radial-gradient ground projection shadow dot texture for the shuttle.
 * Gives spectators an immediate, intuitive read of shuttle height & court coordinates.
 */
function createSoftShadowDotTexture() {
  const size = 128;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  const cx = size / 2;
  const cy = size / 2;

  const grad = ctx.createRadialGradient(cx, cy, 4, cx, cy, cx);
  grad.addColorStop(0.0, 'rgba(12, 34, 28, 0.88)');
  grad.addColorStop(0.38, 'rgba(14, 38, 32, 0.56)');
  grad.addColorStop(0.72, 'rgba(14, 38, 32, 0.18)');
  grad.addColorStop(1.0, 'rgba(14, 38, 32, 0.0)');

  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, size, size);

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

let sharedStringTex = null;

/**
 * Creates a clean stylized badminton racket mounted along +Y (handle at origin, length ~0.675m).
 */
export function createRacket(accentColor = 0xe8533f) {
  const racket = new THREE.Group();
  racket.name = 'stylized_racket';

  const frameMat = new THREE.MeshStandardMaterial({
    color: 0x26313d,
    metalness: 0.35,
    roughness: 0.38,
  });
  const accentMat = new THREE.MeshStandardMaterial({
    color: accentColor,
    metalness: 0.18,
    roughness: 0.42,
  });
  const gripMat = new THREE.MeshStandardMaterial({
    color: 0xf6f4ef,
    roughness: 0.85,
    metalness: 0.0,
  });

  // 1. White overgrip handle
  const handle = new THREE.Mesh(
    new THREE.CylinderGeometry(0.0155, 0.0165, 0.185, 10),
    gripMat
  );
  handle.position.y = 0.092;
  handle.scale.set(1.0, 1.0, 1.15);
  handle.castShadow = true;
  racket.add(handle);

  const topBand = new THREE.Mesh(
    new THREE.CylinderGeometry(0.0168, 0.0168, 0.018, 10),
    accentMat
  );
  topBand.position.y = 0.182;
  racket.add(topBand);

  const buttCap = new THREE.Mesh(
    new THREE.CylinderGeometry(0.018, 0.02, 0.015, 10),
    frameMat
  );
  buttCap.position.y = 0.0;
  racket.add(buttCap);

  // 2. Cone cap & slim shaft
  const cone = new THREE.Mesh(
    new THREE.CylinderGeometry(0.006, 0.016, 0.044, 10),
    accentMat
  );
  cone.position.y = 0.212;
  racket.add(cone);

  const shaft = new THREE.Mesh(
    new THREE.CylinderGeometry(0.004, 0.0048, 0.215, 8),
    frameMat
  );
  shaft.position.y = 0.34;
  shaft.castShadow = true;
  racket.add(shaft);

  const tJoint = new THREE.Mesh(new THREE.BoxGeometry(0.022, 0.019, 0.011), frameMat);
  tJoint.position.y = 0.452;
  racket.add(tJoint);

  // 3. Isometric-oval head frame
  const headY = 0.57;
  const rx = 0.102;
  const ry = 0.122;

  const ellipsePts = [];
  const segs = 32;
  for (let i = 0; i <= segs; i++) {
    const a = (i / segs) * Math.PI * 2;
    const topFlatten = Math.sin(a) > 0 ? 0.94 : 1.0;
    const x = Math.cos(a) * rx * (1 + 0.05 * Math.pow(Math.max(0, Math.sin(a)), 2));
    const y = headY + Math.sin(a) * ry * topFlatten;
    ellipsePts.push(new THREE.Vector3(x, y, 0));
  }
  const frameCurve = new THREE.CatmullRomCurve3(ellipsePts, true);
  const frameMesh = new THREE.Mesh(
    new THREE.TubeGeometry(frameCurve, 36, 0.0072, 8, true),
    frameMat
  );
  frameMesh.castShadow = true;
  racket.add(frameMesh);

  // Team-colored side accent arcs
  for (const s of [-1, 1]) {
    const arcPts = [];
    for (let i = 0; i <= 8; i++) {
      const a = (s > 0 ? -0.45 : Math.PI - 0.45) + (i / 8) * 0.9;
      arcPts.push(new THREE.Vector3(Math.cos(a) * rx, headY + Math.sin(a) * ry, 0));
    }
    const arc = new THREE.Mesh(
      new THREE.TubeGeometry(new THREE.CatmullRomCurve3(arcPts), 10, 0.0076, 6, false),
      accentMat
    );
    racket.add(arc);
  }

  // 4. Translucent string bed
  if (!sharedStringTex) sharedStringTex = createStringBedTexture();
  const stringGeom = new THREE.CircleGeometry(1, 24);
  stringGeom.scale(rx - 0.004, ry - 0.005, 1);
  const stringMat = new THREE.MeshBasicMaterial({
    map: sharedStringTex,
    transparent: true,
    opacity: 0.68,
    side: THREE.DoubleSide,
    depthWrite: false,
  });
  const stringBed = new THREE.Mesh(stringGeom, stringMat);
  stringBed.position.y = headY;
  racket.add(stringBed);

  return racket;
}

/**
 * Clean Japanese-anime stylized shuttlecock + ground height projection shadow dot.
 * Local orientation: cork nose points toward +Y, feather skirt flares toward -Y.
 */
export function createShuttleSystem(scene) {
  const group = new THREE.Group();
  group.name = 'shuttlecock';

  // Slightly scaled (~1.72x) for unmistakable legibility across full court views
  const model = new THREE.Group();
  model.scale.setScalar(1.72);

  // 1. Rounded cork base (+Y nose)
  const corkPts = [
    new THREE.Vector2(0.0, 0.022),
    new THREE.Vector2(0.0085, 0.020),
    new THREE.Vector2(0.0135, 0.014),
    new THREE.Vector2(0.0148, 0.005),
    new THREE.Vector2(0.014, -0.005),
    new THREE.Vector2(0.012, -0.010),
    new THREE.Vector2(0.0, -0.010),
  ];
  const corkMat = new THREE.MeshStandardMaterial({
    color: 0xfff3d1,
    emissive: 0xff6b35,
    emissiveIntensity: 0.0,
    roughness: 0.52,
    metalness: 0.02,
  });
  const cork = new THREE.Mesh(
    new THREE.LatheGeometry(corkPts, 18),
    corkMat
  );
  cork.castShadow = true;
  model.add(cork);

  // Classic vermilion trim band around cork collar
  const collar = new THREE.Mesh(
    new THREE.CylinderGeometry(0.0142, 0.0145, 0.0046, 18),
    new THREE.MeshStandardMaterial({ color: 0xe8533f, roughness: 0.45 })
  );
  collar.position.y = -0.006;
  model.add(collar);

  // 2. Crisp white goose-feather skirt (16 overlapping feathers)
  const featherCount = 16;
  const featherMat = new THREE.MeshStandardMaterial({
    color: 0xffffff,
    emissive: 0xfffaf2,
    emissiveIntensity: 0.14,
    roughness: 0.48,
    side: THREE.DoubleSide,
  });

  const fShape = new THREE.Shape();
  fShape.moveTo(0, 0);
  fShape.quadraticCurveTo(0.0082, -0.028, 0.0112, -0.056);
  fShape.quadraticCurveTo(0.0, -0.062, -0.0072, -0.054);
  fShape.quadraticCurveTo(-0.004, -0.025, 0, 0);
  const featherGeom = new THREE.ShapeGeometry(fShape, 5);

  for (let i = 0; i < featherCount; i++) {
    const angle = (i / featherCount) * Math.PI * 2;
    const pivot = new THREE.Group();
    pivot.rotation.y = angle;

    const vaneHolder = new THREE.Group();
    vaneHolder.position.set(0.012, -0.008, 0);
    vaneHolder.rotation.z = 0.36;
    vaneHolder.rotation.y = 0.24;

    const vane = new THREE.Mesh(featherGeom, featherMat);
    vane.castShadow = true;
    vaneHolder.add(vane);

    pivot.add(vaneHolder);
    model.add(pivot);
  }

  // Subtle tie rings
  const tieMat = new THREE.MeshStandardMaterial({ color: 0xe6e2d8, roughness: 0.6 });
  const ring1 = new THREE.Mesh(new THREE.TorusGeometry(0.0165, 0.0009, 6, 20), tieMat);
  ring1.rotation.x = Math.PI / 2;
  ring1.position.y = -0.02;
  model.add(ring1);

  const ring2 = new THREE.Mesh(new THREE.TorusGeometry(0.022, 0.0009, 6, 20), tieMat);
  ring2.rotation.x = Math.PI / 2;
  ring2.position.y = -0.036;
  model.add(ring2);

  group.add(model);
  scene.add(group);

  // 3. Brief smash highlight flash shell around shuttlecock (manga impact glint)
  const flashMat = new THREE.MeshBasicMaterial({
    color: 0xfff0c2,
    transparent: true,
    opacity: 0,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
  });
  const flashShell = new THREE.Mesh(new THREE.SphereGeometry(0.052, 12, 10), flashMat);
  flashShell.position.y = -0.012;
  flashShell.visible = false;
  model.add(flashShell);

  // 4. Soft Ground Projection Shadow Dot directly beneath shuttle (for spatial height reading)
  const shadowDotTex = createSoftShadowDotTexture();
  const shadowBlob = new THREE.Mesh(
    new THREE.PlaneGeometry(0.46, 0.46),
    new THREE.MeshBasicMaterial({
      map: shadowDotTex,
      transparent: true,
      opacity: 0.62,
      depthWrite: false,
    })
  );
  shadowBlob.rotation.x = -Math.PI / 2;
  shadowBlob.position.y = 0.006;
  shadowBlob.renderOrder = 1;
  scene.add(shadowBlob);

  // Reusable temporaries
  const upVec = new THREE.Vector3(0, 1, 0);
  const velVec = new THREE.Vector3();
  const quat = new THREE.Quaternion();
  let spinAngle = 0;
  let flashTimer = 0;
  let flashDuration = 0.12;

  return {
    group,
    shadowBlob,
    clearTrail() {
      // Trail is now managed by MangaFXSystem; clear flash state too
      flashTimer = 0;
      flashShell.visible = false;
      flashMat.opacity = 0;
      featherMat.emissive.setHex(0xfffaf2);
      featherMat.emissiveIntensity = 0.14;
      corkMat.emissiveIntensity = 0.0;
    },
    triggerFlash(durationSec = 0.12) {
      flashDuration = durationSec;
      flashTimer = durationSec;
      flashShell.visible = true;
    },
    update({ shuttle, dt }) {
      const sy = Math.max(0.025, shuttle.y);
      group.position.set(shuttle.x, sy, shuttle.z);

      velVec.set(shuttle.vx, shuttle.vy, shuttle.vz);
      const speed = velVec.length();

      if (speed > 0.35) {
        velVec.normalize();
        quat.setFromUnitVectors(upVec, velVec);
        group.quaternion.copy(quat);
        spinAngle += dt * Math.min(26, speed * 1.35);
        model.rotation.y = spinAngle;
      } else if (shuttle.y < 0.08) {
        group.rotation.set(Math.PI * 0.42, 0.4, 0.2);
      } else {
        group.rotation.set(0.32, 0, 0);
      }

      // Ground projection dot: crisp & tight near court, softly expands & lightens when high
      shadowBlob.position.set(shuttle.x, 0.006, shuttle.z);
      const hNorm = Math.min(1, Math.max(0, shuttle.y / 6.2));
      const scale = 0.52 + hNorm * 1.15;
      shadowBlob.scale.set(scale, scale, 1);
      shadowBlob.material.opacity = Math.max(0.18, 0.72 * (1 - hNorm * 0.65));

      // Smash impact highlight flash decay
      if (flashTimer > 0) {
        flashTimer = Math.max(0, flashTimer - Math.max(0, dt || 0));
        const p = flashTimer / Math.max(0.001, flashDuration);
        flashShell.visible = p > 0.01;
        flashShell.scale.setScalar(0.9 + (1 - p) * 0.85);
        flashMat.opacity = p * 0.85;
        featherMat.emissive.setHex(0xffb347);
        featherMat.emissiveIntensity = 0.14 + p * 1.1;
        corkMat.emissiveIntensity = p * 0.9;
      } else if (flashShell.visible) {
        flashShell.visible = false;
        featherMat.emissive.setHex(0xfffaf2);
        featherMat.emissiveIntensity = 0.14;
        corkMat.emissiveIntensity = 0.0;
      }
    },
  };
}
