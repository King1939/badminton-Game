import * as THREE from 'three';
import { COURT, netTopY, TEAM_COLORS } from './constants.js';

/**
 * Deterministic PRNG for procedural textures so arena looks consistent every load.
 */
function mulberry32(seed) {
  let a = seed >>> 0;
  return function () {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Generate wood plank color, bump, and roughness CanvasTextures */
function createWoodTextures() {
  const size = 1024;
  const rng = mulberry32(101);

  const colorCanvas = document.createElement('canvas');
  colorCanvas.width = size;
  colorCanvas.height = size;
  const ctx = colorCanvas.getContext('2d');

  const bumpCanvas = document.createElement('canvas');
  bumpCanvas.width = size;
  bumpCanvas.height = size;
  const bCtx = bumpCanvas.getContext('2d');

  const roughCanvas = document.createElement('canvas');
  roughCanvas.width = size;
  roughCanvas.height = size;
  const rCtx = roughCanvas.getContext('2d');

  const plankRows = 16;
  const plankH = size / plankRows;

  for (let row = 0; row < plankRows; row++) {
    const y = row * plankH;
    const cols = 3 + Math.floor(rng() * 2);
    const offset = rng() * (size / cols);
    for (let col = -1; col <= cols; col++) {
      const w = size / cols;
      const x = col * w + offset;
      const shade = 0.88 + rng() * 0.24;
      const r = Math.round(145 * shade);
      const g = Math.round(104 * shade);
      const b = Math.round(68 * shade);
      ctx.fillStyle = `rgb(${r},${g},${b})`;
      ctx.fillRect(x, y, w, plankH);

      const rv = Math.round(115 + rng() * 38);
      rCtx.fillStyle = `rgb(${rv},${rv},${rv})`;
      rCtx.fillRect(x, y, w, plankH);

      bCtx.fillStyle = `rgb(140,140,140)`;
      bCtx.fillRect(x, y, w, plankH);

      // Subtle wood grain fibers
      for (let gIdx = 0; gIdx < 16; gIdx++) {
        const gy = y + rng() * plankH;
        const alpha = 0.04 + rng() * 0.08;
        ctx.strokeStyle = rng() > 0.45 ? `rgba(75,46,24,${alpha})` : `rgba(215,172,126,${alpha * 0.7})`;
        ctx.lineWidth = 0.8 + rng() * 1.4;
        ctx.beginPath();
        ctx.moveTo(x, gy);
        ctx.bezierCurveTo(
          x + w * 0.33, gy + (rng() - 0.5) * 4,
          x + w * 0.66, gy + (rng() - 0.5) * 4,
          x + w, gy + (rng() - 0.5) * 3
        );
        ctx.stroke();

        bCtx.strokeStyle = `rgba(95,95,95,${alpha * 1.6})`;
        bCtx.lineWidth = 0.7;
        bCtx.beginPath();
        bCtx.moveTo(x, gy);
        bCtx.lineTo(x + w, gy);
        bCtx.stroke();
      }

      // Plank seams
      ctx.strokeStyle = 'rgba(48, 30, 16, 0.48)';
      ctx.lineWidth = 1.6;
      ctx.strokeRect(x, y, w, plankH);

      bCtx.strokeStyle = 'rgb(40,40,40)';
      bCtx.lineWidth = 2.0;
      bCtx.strokeRect(x, y, w, plankH);

      rCtx.strokeStyle = 'rgb(215,215,215)';
      rCtx.lineWidth = 1.6;
      rCtx.strokeRect(x, y, w, plankH);
    }
  }

  const map = new THREE.CanvasTexture(colorCanvas);
  const bumpMap = new THREE.CanvasTexture(bumpCanvas);
  const roughnessMap = new THREE.CanvasTexture(roughCanvas);
  map.colorSpace = THREE.SRGBColorSpace;

  for (const tex of [map, bumpMap, roughnessMap]) {
    tex.wrapS = THREE.RepeatWrapping;
    tex.wrapT = THREE.RepeatWrapping;
    tex.repeat.set(6, 7);
    tex.anisotropy = 8;
  }
  return { map, bumpMap, roughnessMap };
}

/** Generate BWF emerald PVC tournament court mat textures */
function createCourtMatTextures() {
  const size = 1024;
  const rng = mulberry32(202);

  const colorCanvas = document.createElement('canvas');
  colorCanvas.width = size;
  colorCanvas.height = size;
  const ctx = colorCanvas.getContext('2d');

  const bumpCanvas = document.createElement('canvas');
  bumpCanvas.width = size;
  bumpCanvas.height = size;
  const bCtx = bumpCanvas.getContext('2d');

  const roughCanvas = document.createElement('canvas');
  roughCanvas.width = size;
  roughCanvas.height = size;
  const rCtx = roughCanvas.getContext('2d');

  // Rich BWF tournament emerald base
  ctx.fillStyle = '#0d6e52';
  ctx.fillRect(0, 0, size, size);

  bCtx.fillStyle = '#808080';
  bCtx.fillRect(0, 0, size, size);

  rCtx.fillStyle = '#b4b4b4';
  rCtx.fillRect(0, 0, size, size);

  // Subtle longitudinal roll seams
  const rolls = 4;
  for (let i = 0; i < rolls; i++) {
    const rx = (i / rolls) * size;
    const w = size / rolls;
    const toneShift = (i % 2 === 0 ? 1 : -1) * 4;
    ctx.fillStyle = `rgb(${13 + toneShift}, ${110 + toneShift}, ${82 + toneShift})`;
    ctx.fillRect(rx, 0, w, size);

    ctx.strokeStyle = 'rgba(4, 38, 28, 0.25)';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(rx, 0);
    ctx.lineTo(rx, size);
    ctx.stroke();
  }

  // Micro-pebble grip texture
  const imgColor = ctx.getImageData(0, 0, size, size);
  const imgBump = bCtx.getImageData(0, 0, size, size);
  const imgRough = rCtx.getImageData(0, 0, size, size);
  const dC = imgColor.data;
  const dB = imgBump.data;
  const dR = imgRough.data;
  for (let i = 0; i < dC.length; i += 4) {
    const n = (rng() - 0.5) * 16;
    dC[i] = Math.max(0, Math.min(255, dC[i] + n * 0.4));
    dC[i + 1] = Math.max(0, Math.min(255, dC[i + 1] + n * 0.7));
    dC[i + 2] = Math.max(0, Math.min(255, dC[i + 2] + n * 0.55));
    const bv = Math.max(0, Math.min(255, 128 + n * 2.2));
    dB[i] = dB[i + 1] = dB[i + 2] = bv;
    const rv = Math.max(0, Math.min(255, 178 + n * 1.6));
    dR[i] = dR[i + 1] = dR[i + 2] = rv;
  }
  ctx.putImageData(imgColor, 0, 0);
  bCtx.putImageData(imgBump, 0, 0);
  rCtx.putImageData(imgRough, 0, 0);

  const map = new THREE.CanvasTexture(colorCanvas);
  const bumpMap = new THREE.CanvasTexture(bumpCanvas);
  const roughnessMap = new THREE.CanvasTexture(roughCanvas);
  map.colorSpace = THREE.SRGBColorSpace;

  for (const tex of [map, bumpMap, roughnessMap]) {
    tex.wrapS = THREE.RepeatWrapping;
    tex.wrapT = THREE.RepeatWrapping;
    tex.repeat.set(2, 3);
    tex.anisotropy = 8;
  }
  return { map, bumpMap, roughnessMap };
}

/** Generate crisp woven cord mesh texture for the badminton net */
function createNetTexture() {
  const w = 1024;
  const h = 256;
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, w, h);

  // Semi-transparent dark cord mesh grid
  ctx.strokeStyle = 'rgba(20, 24, 30, 0.86)';
  ctx.lineWidth = 2.6;
  const step = 12;
  for (let x = 0; x <= w; x += step) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, h);
    ctx.stroke();
  }
  for (let y = 0; y <= h; y += step) {
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(w, y);
    ctx.stroke();
  }

  // Slight bright highlights on horizontal warp strands
  ctx.strokeStyle = 'rgba(235, 242, 248, 0.24)';
  ctx.lineWidth = 1.0;
  for (let y = 0; y <= h; y += step) {
    ctx.beginPath();
    ctx.moveTo(0, y + 1.2);
    ctx.lineTo(w, y + 1.2);
    ctx.stroke();
  }

  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.ClampToEdgeWrapping;
  tex.anisotropy = 8;
  return tex;
}

/** Generate crisp perimeter A-board sponsor banner texture */
function createBannerTexture(label, accent = '#10b981', dark = '#0b1623') {
  const w = 1024;
  const h = 160;
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');

  const grad = ctx.createLinearGradient(0, 0, w, h);
  grad.addColorStop(0, dark);
  grad.addColorStop(0.5, '#112236');
  grad.addColorStop(1, dark);
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, w, h);

  // Diagonal sport stripes
  ctx.fillStyle = accent;
  ctx.globalAlpha = 0.85;
  ctx.fillRect(0, 0, w, 10);
  ctx.fillRect(0, h - 10, w, 10);
  ctx.beginPath();
  ctx.moveTo(0, 0);
  ctx.lineTo(130, 0);
  ctx.lineTo(75, h);
  ctx.lineTo(0, h);
  ctx.closePath();
  ctx.fill();
  ctx.globalAlpha = 1;

  ctx.fillStyle = '#f8fafc';
  ctx.font = '800 54px "Inter", "Segoe UI", sans-serif';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(label, w / 2 + 24, h / 2 + 2);

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  return tex;
}

/** Create dynamic arena LED scoreboard texture */
function createArenaScoreboard() {
  const canvas = document.createElement('canvas');
  canvas.width = 1024;
  canvas.height = 384;
  const ctx = canvas.getContext('2d');
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;

  const update = (p0Name, p1Name, score, games, server = 0, lastSpeedKmh = 0) => {
    ctx.fillStyle = '#070e18';
    ctx.fillRect(0, 0, canvas.width, canvas.height);

    // Subtle header band
    ctx.fillStyle = '#0d6e52';
    ctx.fillRect(0, 0, canvas.width, 66);
    ctx.fillStyle = '#f1f5f9';
    ctx.font = '700 28px "Inter", "Segoe UI", sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText('BWF SINGLES AI ARENA  ·  LIVE REPLAY', canvas.width / 2, 34);

    // Divider
    ctx.strokeStyle = 'rgba(148,163,184,0.28)';
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(40, 212);
    ctx.lineTo(984, 212);
    ctx.stroke();

    const drawRow = (y, name, pt, gm, colorHex, isServing) => {
      ctx.fillStyle = colorHex;
      ctx.fillRect(42, y - 34, 14, 68);

      ctx.fillStyle = '#f8fafc';
      ctx.font = '700 44px "Inter", "Segoe UI", sans-serif';
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillText(String(name || 'BOT').slice(0, 16), 80, y);

      if (isServing) {
        ctx.fillStyle = '#facc15';
        ctx.beginPath();
        ctx.arc(650, y, 12, 0, Math.PI * 2);
        ctx.fill();
      }

      // Games box
      ctx.fillStyle = '#1e293b';
      ctx.fillRect(695, y - 42, 100, 84);
      ctx.fillStyle = '#94a3b8';
      ctx.font = '700 48px "Inter", "Segoe UI", sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(String(gm), 745, y + 2);

      // Points box
      ctx.fillStyle = '#0f273c';
      ctx.fillRect(820, y - 48, 160, 96);
      ctx.fillStyle = '#38f2ad';
      ctx.font = '800 68px "Inter", "Segoe UI", sans-serif';
      ctx.fillText(String(pt), 900, y + 3);
    };

    drawRow(140, p0Name, score[0], games[0], TEAM_COLORS[0].hex, server === 0);
    drawRow(285, p1Name, score[1], games[1], TEAM_COLORS[1].hex, server === 1);

    if (lastSpeedKmh > 1) {
      ctx.fillStyle = '#38bdf8';
      ctx.font = '600 22px "Inter", "Segoe UI", sans-serif';
      ctx.textAlign = 'right';
      ctx.fillText(`${Math.round(lastSpeedKmh)} KM/H`, 984, 34);
    }

    tex.needsUpdate = true;
  };

  update('PLAYER 0', 'PLAYER 1', [0, 0], [0, 0], 0, 0);
  return { texture: tex, update };
}

/**
 * Adds a 0.04m wide flat white BWF line mesh on the court surface (slightly above mat to prevent z-fighting).
 */
function createLineMesh(x1, z1, x2, z2, mat, y = 0.004) {
  const dx = x2 - x1;
  const dz = z2 - z1;
  const len = Math.hypot(dx, dz);
  const w = COURT.LINE_WIDTH;
  const geom = new THREE.PlaneGeometry(len, w);
  const mesh = new THREE.Mesh(geom, mat);
  mesh.rotation.x = -Math.PI / 2;
  mesh.rotation.z = -Math.atan2(dz, dx);
  mesh.position.set((x1 + x2) / 2, y, (z1 + z2) / 2);
  mesh.receiveShadow = true;
  return mesh;
}

/** Build the complete 3D parabolic BWF badminton net + steel posts + weighted bases */
function createNetSystem() {
  const netGroup = new THREE.Group();
  netGroup.name = 'bwf_net_system';

  const halfW = COURT.DOUBLES_HALF_WIDTH;
  const segsX = 60;
  const segsY = 12;

  // 1. Parabolic net cord mesh (exact SPEC curve)
  const positions = [];
  const uvs = [];
  const indices = [];
  for (let ix = 0; ix <= segsX; ix++) {
    const u = ix / segsX;
    const x = -halfW + u * halfW * 2;
    const topY = netTopY(x);
    const botY = topY - COURT.NET_HEIGHT;
    for (let iy = 0; iy <= segsY; iy++) {
      const v = iy / segsY;
      const y = botY + v * (topY - botY);
      positions.push(x, y, 0);
      uvs.push(u * 3.0, v);
    }
  }
  for (let ix = 0; ix < segsX; ix++) {
    for (let iy = 0; iy < segsY; iy++) {
      const a = ix * (segsY + 1) + iy;
      const b = (ix + 1) * (segsY + 1) + iy;
      const c = (ix + 1) * (segsY + 1) + (iy + 1);
      const d = ix * (segsY + 1) + (iy + 1);
      indices.push(a, b, d, b, c, d);
    }
  }
  const netGeom = new THREE.BufferGeometry();
  netGeom.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  netGeom.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2));
  netGeom.setIndex(indices);
  netGeom.computeVertexNormals();

  const netTex = createNetTexture();
  const netMat = new THREE.MeshStandardMaterial({
    map: netTex,
    transparent: true,
    opacity: 0.92,
    alphaTest: 0.08,
    side: THREE.DoubleSide,
    roughness: 0.85,
    metalness: 0.05,
    depthWrite: false,
  });
  const netMesh = new THREE.Mesh(netGeom, netMat);
  netMesh.castShadow = true;
  netMesh.receiveShadow = true;
  netGroup.add(netMesh);

  // 2. White parabolic top tape (classic BWF canvas headband)
  const tapeMat = new THREE.MeshStandardMaterial({
    color: 0xf8fafc,
    roughness: 0.65,
    metalness: 0.02,
    side: THREE.DoubleSide,
  });
  const tapeH = 0.048;
  // Build clean front + back + top cap tape mesh following exact parabola
  const stripPositions = [];
  const stripIndices = [];
  for (let i = 0; i <= segsX; i++) {
    const x = -halfW + (i / segsX) * halfW * 2;
    const topY = netTopY(x);
    const bot = topY - tapeH;
    // 4 verts per slice: frontBot, frontTop, backTop, backBot
    stripPositions.push(x, bot, 0.008);
    stripPositions.push(x, topY + 0.003, 0.008);
    stripPositions.push(x, topY + 0.003, -0.008);
    stripPositions.push(x, bot, -0.008);
  }
  for (let i = 0; i < segsX; i++) {
    const o = i * 4;
    const n = (i + 1) * 4;
    // Front face
    stripIndices.push(o, n, n + 1, o, n + 1, o + 1);
    // Top face
    stripIndices.push(o + 1, n + 1, n + 2, o + 1, n + 2, o + 2);
    // Back face
    stripIndices.push(o + 2, n + 2, n + 3, o + 2, n + 3, o + 3);
  }
  const tapeGeom = new THREE.BufferGeometry();
  tapeGeom.setAttribute('position', new THREE.Float32BufferAttribute(stripPositions, 3));
  tapeGeom.setIndex(stripIndices);
  tapeGeom.computeVertexNormals();
  const topTape = new THREE.Mesh(tapeGeom, tapeMat);
  topTape.castShadow = true;
  netGroup.add(topTape);

  // Subtle bottom & side white trim cords
  const botPts = [];
  for (let i = 0; i <= 40; i++) {
    const x = -halfW + (i / 40) * halfW * 2;
    botPts.push(new THREE.Vector3(x, netTopY(x) - COURT.NET_HEIGHT, 0));
  }
  const botCord = new THREE.Mesh(
    new THREE.TubeGeometry(new THREE.CatmullRomCurve3(botPts), 40, 0.008, 6, false),
    tapeMat
  );
  netGroup.add(botCord);

  // Side vertical white tapes at doubles sidelines
  for (const s of [-1, 1]) {
    const x = s * (halfW - 0.02);
    const sideTape = new THREE.Mesh(
      new THREE.BoxGeometry(0.04, COURT.NET_HEIGHT, 0.014),
      tapeMat
    );
    sideTape.position.set(x, COURT.NET_POST_Y - COURT.NET_HEIGHT / 2, 0);
    netGroup.add(sideTape);
  }

  // 3. Brushed metallic net posts at X = ±3.05, Y = 0..1.55, Z = 0
  const postMat = new THREE.MeshStandardMaterial({
    color: 0xd1d5db,
    metalness: 0.85,
    roughness: 0.25,
  });
  const baseMat = new THREE.MeshStandardMaterial({
    color: 0x1e293b,
    metalness: 0.35,
    roughness: 0.65,
  });
  const capMat = new THREE.MeshStandardMaterial({
    color: 0x0f172a,
    roughness: 0.45,
  });

  for (const s of [-1, 1]) {
    const postX = s * COURT.DOUBLES_HALF_WIDTH;

    // Vertical shaft (exact height 1.55m)
    const shaft = new THREE.Mesh(
      new THREE.CylinderGeometry(0.024, 0.026, COURT.NET_POST_Y, 18),
      postMat
    );
    shaft.position.set(postX, COURT.NET_POST_Y / 2, 0);
    shaft.castShadow = true;
    shaft.receiveShadow = true;
    netGroup.add(shaft);

    // Top pulley cap
    const cap = new THREE.Mesh(new THREE.CylinderGeometry(0.032, 0.032, 0.03, 16), capMat);
    cap.position.set(postX, COURT.NET_POST_Y + 0.006, 0);
    netGroup.add(cap);

    // Tension collar ring at bottom of net
    const collar = new THREE.Mesh(new THREE.CylinderGeometry(0.033, 0.033, 0.04, 16), baseMat);
    collar.position.set(postX, COURT.NET_POST_Y - COURT.NET_HEIGHT, 0);
    netGroup.add(collar);

    // Heavy trapezoidal weighted base sitting neatly outside doubles line
    const base = new THREE.Mesh(new THREE.BoxGeometry(0.42, 0.08, 0.56), baseMat);
    base.position.set(postX + s * 0.18, 0.04, 0);
    base.castShadow = true;
    base.receiveShadow = true;
    netGroup.add(base);

    const ballast = new THREE.Mesh(new THREE.BoxGeometry(0.28, 0.12, 0.42), capMat);
    ballast.position.set(postX + s * 0.25, 0.14, 0);
    ballast.castShadow = true;
    netGroup.add(ballast);

    // Accent green safety plate
    const plate = new THREE.Mesh(
      new THREE.BoxGeometry(0.43, 0.015, 0.57),
      new THREE.MeshStandardMaterial({ color: 0x0d9488, roughness: 0.5 })
    );
    plate.position.set(postX + s * 0.18, 0.084, 0);
    netGroup.add(plate);
  }

  return netGroup;
}

/** Elevated umpire chair on +X side near net */
function createUmpireChair() {
  const g = new THREE.Group();
  const metalMat = new THREE.MeshStandardMaterial({ color: 0xcbd5e1, metalness: 0.78, roughness: 0.28 });
  const padMat = new THREE.MeshStandardMaterial({ color: 0x0f172a, roughness: 0.6 });
  const accentMat = new THREE.MeshStandardMaterial({ color: 0x0d9488, roughness: 0.5 });

  // 4 tapered legs
  const legPositions = [
    [-0.26, -0.26],
    [0.26, -0.26],
    [-0.26, 0.26],
    [0.26, 0.26],
  ];
  for (const [lx, lz] of legPositions) {
    const leg = new THREE.Mesh(new THREE.CylinderGeometry(0.022, 0.024, 1.55, 10), metalMat);
    leg.position.set(lx, 0.775, lz);
    leg.castShadow = true;
    g.add(leg);
  }

  // Horizontal footrest & step rungs
  for (const h of [0.35, 0.75, 1.15]) {
    const rung = new THREE.Mesh(new THREE.BoxGeometry(0.04, 0.03, 0.52), metalMat);
    rung.position.set(0.26, h, 0);
    g.add(rung);
    const bar = new THREE.Mesh(new THREE.BoxGeometry(0.52, 0.025, 0.025), metalMat);
    bar.position.set(0, h, 0.26);
    g.add(bar);
    const bar2 = bar.clone();
    bar2.position.z = -0.26;
    g.add(bar2);
  }

  // Seat platform
  const platform = new THREE.Mesh(new THREE.BoxGeometry(0.62, 0.06, 0.62), accentMat);
  platform.position.set(0, 1.56, 0);
  platform.castShadow = true;
  g.add(platform);

  // Cushioned chair
  const seat = new THREE.Mesh(new THREE.BoxGeometry(0.46, 0.08, 0.44), padMat);
  seat.position.set(0.04, 1.63, 0);
  seat.castShadow = true;
  g.add(seat);

  const backrest = new THREE.Mesh(new THREE.BoxGeometry(0.08, 0.44, 0.44), padMat);
  backrest.position.set(0.24, 1.88, 0);
  backrest.castShadow = true;
  g.add(backrest);

  // Side writing/tablet arm
  const desk = new THREE.Mesh(new THREE.BoxGeometry(0.32, 0.03, 0.26), metalMat);
  desk.position.set(-0.22, 1.84, 0.16);
  g.add(desk);

  g.position.set(4.18, 0, 0);
  return g;
}

/** Stadium lighting truss, floodlights & subtle volumetric cones */
function createArenaLighting(scene) {
  const lightGroup = new THREE.Group();

  // Base ambient + hemisphere for crisp readability on court shadow side
  const hemi = new THREE.HemisphereLight(0xdbeafe, 0x0b3b2c, 0.72);
  scene.add(hemi);

  const ambient = new THREE.AmbientLight(0xcbd5e1, 0.34);
  scene.add(ambient);

  // Primary overhead tournament key light with crisp PCFSoftShadowMap
  const keyLight = new THREE.DirectionalLight(0xfffbeb, 1.45);
  keyLight.position.set(5.5, 13.5, 6.2);
  keyLight.castShadow = true;
  keyLight.shadow.mapSize.set(2048, 2048);
  keyLight.shadow.camera.near = 2;
  keyLight.shadow.camera.far = 30;
  keyLight.shadow.camera.left = -9;
  keyLight.shadow.camera.right = 9;
  keyLight.shadow.camera.top = 10;
  keyLight.shadow.camera.bottom = -10;
  keyLight.shadow.bias = -0.0005;
  keyLight.shadow.normalBias = 0.02;
  scene.add(keyLight);

  // Cool rim fill light from opposite corner for athletic silhouette separation
  const rimLight = new THREE.DirectionalLight(0x93c5fd, 0.65);
  rimLight.position.set(-7.5, 9.0, -8.0);
  scene.add(rimLight);

  //Overhead court spotlight for rich sheen & floor falloff
  const courtSpot = new THREE.SpotLight(0xf8fafc, 160, 26, Math.PI * 0.44, 0.62, 1.35);
  courtSpot.position.set(0, 10.2, 0);
  courtSpot.target.position.set(0, 0, 0);
  scene.add(courtSpot);
  scene.add(courtSpot.target);

  // Physical overhead light rigs (left/right side catwalks per BWF anti-glare layout)
  const trussMat = new THREE.MeshStandardMaterial({ color: 0x1f2937, metalness: 0.75, roughness: 0.4 });
  const housingMat = new THREE.MeshStandardMaterial({ color: 0x0f172a, metalness: 0.6, roughness: 0.35 });
  const emitterMat = new THREE.MeshBasicMaterial({ color: 0xf8fafc });

  // Soft additive volumetric halo cone material
  const coneMat = new THREE.MeshBasicMaterial({
    color: 0xe0f2fe,
    transparent: true,
    opacity: 0.026,
    depthWrite: false,
    side: THREE.DoubleSide,
    blending: THREE.AdditiveBlending,
  });

  const rigY = 8.8;
  for (const s of [-1, 1]) {
    const rx = s * 5.2;
    const beam = new THREE.Mesh(new THREE.BoxGeometry(0.22, 0.28, 16.5), trussMat);
    beam.position.set(rx, rigY, 0);
    lightGroup.add(beam);

    // Cross rafters
    for (let z = -7.5; z <= 7.5; z += 3.0) {
      const fixture = new THREE.Mesh(new THREE.BoxGeometry(0.62, 0.14, 1.05), housingMat);
      fixture.position.set(rx, rigY - 0.16, z);
      fixture.rotation.z = s * 0.46;
      lightGroup.add(fixture);

      const panel = new THREE.Mesh(new THREE.PlaneGeometry(0.52, 0.92), emitterMat);
      panel.position.set(rx - s * 0.05, rigY - 0.23, z);
      panel.rotation.x = Math.PI / 2;
      panel.rotation.y = s * 0.46;
      lightGroup.add(panel);

      // Subtle light shaft cone aimed toward center court
      const cone = new THREE.Mesh(new THREE.ConeGeometry(2.6, 8.6, 16, 1, true), coneMat);
      cone.position.set(rx - s * 1.9, rigY - 4.2, z);
      cone.rotation.z = s * -0.44;
      lightGroup.add(cone);
    }
  }

  return lightGroup;
}

/** Build surrounding arena enclosure, spectator risers, perimeter A-boards & scoreboard */
function createArenaSurround() {
  const g = new THREE.Group();
  const arenaW = 28;
  const arenaL = 32;
  const wallH = 12;

  // Acoustic dark slate walls
  const wallMat = new THREE.MeshStandardMaterial({ color: 0x0b1220, roughness: 0.92, metalness: 0.05 });
  const backWall = new THREE.Mesh(new THREE.PlaneGeometry(arenaW, wallH), wallMat);
  backWall.position.set(0, wallH / 2, -arenaL / 2);
  g.add(backWall);

  const frontWall = backWall.clone();
  frontWall.position.z = arenaL / 2;
  frontWall.rotation.y = Math.PI;
  g.add(frontWall);

  const sideWallL = new THREE.Mesh(new THREE.PlaneGeometry(arenaL, wallH), wallMat);
  sideWallL.position.set(-arenaW / 2, wallH / 2, 0);
  sideWallL.rotation.y = Math.PI / 2;
  g.add(sideWallL);

  const sideWallR = sideWallL.clone();
  sideWallR.position.x = arenaW / 2;
  sideWallR.rotation.y = -Math.PI / 2;
  g.add(sideWallR);

  // Dark ceiling canopy
  const ceiling = new THREE.Mesh(
    new THREE.PlaneGeometry(arenaW, arenaL),
    new THREE.MeshStandardMaterial({ color: 0x060b14, roughness: 1 })
  );
  ceiling.rotation.x = Math.PI / 2;
  ceiling.position.y = 10.6;
  g.add(ceiling);

  // Spectator tiered seating bleachers along sides & ends
  const stepMat1 = new THREE.MeshStandardMaterial({ color: 0x111b2d, roughness: 0.88 });
  const stepMat2 = new THREE.MeshStandardMaterial({ color: 0x16243b, roughness: 0.88 });
  const crowdDots = [];
  const rng = mulberry32(404);

  for (let tier = 0; tier < 5; tier++) {
    const h = 0.72;
    const depth = 1.05;
    const y = h / 2 + tier * h;
    const distX = 7.9 + tier * depth;
    const mat = tier % 2 === 0 ? stepMat1 : stepMat2;

    for (const s of [-1, 1]) {
      const stand = new THREE.Mesh(new THREE.BoxGeometry(depth, h * (tier + 1), 22), mat);
      stand.position.set(s * distX, (h * (tier + 1)) / 2, 0);
      g.add(stand);

      // Subtle seated crowd silhouettes/lights
      for (let z = -9.5; z <= 9.5; z += 0.95) {
        if (rng() > 0.35) {
          crowdDots.push(s * (distX - 0.12), y + 0.56, z + (rng() - 0.5) * 0.25);
        }
      }
    }

    const distZ = 11.4 + tier * depth;
    for (const s of [-1, 1]) {
      const endStand = new THREE.Mesh(new THREE.BoxGeometry(15.6, h * (tier + 1), depth), mat);
      endStand.position.set(0, (h * (tier + 1)) / 2, s * distZ);
      g.add(endStand);
    }
  }

  // Stylized crowd head silhouettes for stadium scale
  const crowdGeom = new THREE.BufferGeometry();
  crowdGeom.setAttribute('position', new THREE.Float32BufferAttribute(crowdDots, 3));
  const crowdPoints = new THREE.Points(
    crowdGeom,
    new THREE.PointsMaterial({ color: 0x475569, size: 0.34, transparent: true, opacity: 0.65 })
  );
  g.add(crowdPoints);

  // Courtside A-board perimeter barriers
  const bannerFrontTex = createBannerTexture('BWF AI CHAMPIONSHIP  ·  SINGLES', '#10b981');
  const bannerSideTex = createBannerTexture('60HZ RK4 PHYSICS ENGINE  ·  3D REPLAY', '#0ea5e9');
  const bannerFrontMat = new THREE.MeshStandardMaterial({ map: bannerFrontTex, roughness: 0.5 });
  const bannerSideMat = new THREE.MeshStandardMaterial({ map: bannerSideTex, roughness: 0.5 });
  const backMat = new THREE.MeshStandardMaterial({ color: 0x0f172a, roughness: 0.8 });

  const addBarrier = (w, x, z, rotY, mat) => {
    const mesh = new THREE.Mesh(new THREE.BoxGeometry(w, 0.72, 0.14), [
      backMat, backMat, backMat, backMat, mat, backMat,
    ]);
    mesh.position.set(x, 0.36, z);
    mesh.rotation.y = rotY;
    mesh.castShadow = true;
    mesh.receiveShadow = true;
    g.add(mesh);
  };

  addBarrier(10.8, 0, -9.2, 0, bannerFrontMat);
  addBarrier(10.8, 0, 9.2, Math.PI, bannerFrontMat);
  addBarrier(16.6, -5.6, 0, Math.PI / 2, bannerSideMat);
  addBarrier(16.6, 5.6, 0, -Math.PI / 2, bannerSideMat);

  // Large far-end Arena LED Scoreboard
  const scoreboard = createArenaScoreboard();
  const boardFrame = new THREE.Mesh(
    new THREE.BoxGeometry(6.6, 2.55, 0.24),
    new THREE.MeshStandardMaterial({ color: 0x0a0f1a, metalness: 0.5, roughness: 0.4 })
  );
  boardFrame.position.set(0, 4.35, -10.8);
  g.add(boardFrame);

  const boardFace = new THREE.Mesh(
    new THREE.PlaneGeometry(6.3, 2.34),
    new THREE.MeshBasicMaterial({ map: scoreboard.texture })
  );
  boardFace.position.set(0, 4.35, -10.67);
  g.add(boardFace);

  // Support pillars for scoreboard
  const pillarMat = new THREE.MeshStandardMaterial({ color: 0x1e293b, metalness: 0.7, roughness: 0.4 });
  for (const s of [-1, 1]) {
    const p = new THREE.Mesh(new THREE.BoxGeometry(0.24, 3.2, 0.24), pillarMat);
    p.position.set(s * 2.4, 1.6, -10.8);
    g.add(p);
  }

  // Team courtside benches on -X side
  const benchMat = new THREE.MeshStandardMaterial({ color: 0x1e293b, roughness: 0.65 });
  for (const z of [-2.4, 2.4]) {
    const bench = new THREE.Mesh(new THREE.BoxGeometry(0.45, 0.42, 1.5), benchMat);
    bench.position.set(-4.65, 0.21, z);
    bench.castShadow = true;
    bench.receiveShadow = true;
    g.add(bench);
  }

  return { group: g, scoreboard };
}

/**
 * Builds the complete BWF badminton arena, court lines, net, lights, and props.
 */
export function buildArena(scene) {
  const arenaGroup = new THREE.Group();
  arenaGroup.name = 'badminton_arena';

  // 1. Procedural maple wood surround floor
  const woodTex = createWoodTextures();
  const woodFloor = new THREE.Mesh(
    new THREE.PlaneGeometry(26, 30),
    new THREE.MeshStandardMaterial({
      map: woodTex.map,
      bumpMap: woodTex.bumpMap,
      bumpScale: 0.008,
      roughnessMap: woodTex.roughnessMap,
      roughness: 0.68,
      metalness: 0.04,
    })
  );
  woodFloor.rotation.x = -Math.PI / 2;
  woodFloor.position.y = -0.004;
  woodFloor.receiveShadow = true;
  arenaGroup.add(woodFloor);

  // 2. Pro tournament emerald PVC court mat (margin around doubles lines)
  const matTex = createCourtMatTextures();
  const matWidth = (COURT.DOUBLES_HALF_WIDTH + 0.95) * 2;
  const matLength = (COURT.HALF_LENGTH + 1.55) * 2;
  const courtMat = new THREE.Mesh(
    new THREE.PlaneGeometry(matWidth, matLength),
    new THREE.MeshStandardMaterial({
      map: matTex.map,
      bumpMap: matTex.bumpMap,
      bumpScale: 0.004,
      roughnessMap: matTex.roughnessMap,
      roughness: 0.72,
      metalness: 0.02,
    })
  );
  courtMat.rotation.x = -Math.PI / 2;
  courtMat.position.y = 0.0;
  courtMat.receiveShadow = true;
  arenaGroup.add(courtMat);

  // Crisp subtle outer border around mat
  const matTrim = new THREE.Mesh(
    new THREE.BoxGeometry(matWidth + 0.06, 0.008, matLength + 0.06),
    new THREE.MeshStandardMaterial({ color: 0x064e3b, roughness: 0.85 })
  );
  matTrim.position.y = -0.0045;
  arenaGroup.add(matTrim);

  // 3. Exact BWF 0.04m wide white court lines (SPEC.md section 2.2)
  const lineMat = new THREE.MeshStandardMaterial({
    color: 0xf8fafc,
    roughness: 0.55,
    metalness: 0.0,
  });

  const wD = COURT.DOUBLES_HALF_WIDTH; // 3.05
  const wS = COURT.SINGLES_HALF_WIDTH; // 2.59
  const hL = COURT.HALF_LENGTH;        // 6.70
  const sS = COURT.SHORT_SERVICE_Z;    // 1.98
  const dL = COURT.DOUBLES_LONG_SERVICE_Z; // 5.94
  const hw = COURT.LINE_WIDTH / 2;

  const linesGroup = new THREE.Group();
  linesGroup.name = 'bwf_court_lines';

  // Lines are drawn so outer edges align with official BWF measurements (lines included in court)
  // Baselines (Z = ±6.70)
  linesGroup.add(createLineMesh(-wD, -hL + hw, wD, -hL + hw, lineMat));
  linesGroup.add(createLineMesh(-wD, hL - hw, wD, hL - hw, lineMat));

  // Doubles outer sidelines (X = ±3.05)
  linesGroup.add(createLineMesh(-wD + hw, -hL, -wD + hw, hL, lineMat));
  linesGroup.add(createLineMesh(wD - hw, -hL, wD - hw, hL, lineMat));

  // Singles sidelines (X = ±2.59)
  linesGroup.add(createLineMesh(-wS + hw, -hL, -wS + hw, hL, lineMat));
  linesGroup.add(createLineMesh(wS - hw, -hL, wS - hw, hL, lineMat));

  // Doubles long service lines (Z = ±5.94)
  linesGroup.add(createLineMesh(-wD, -dL + hw, wD, -dL + hw, lineMat));
  linesGroup.add(createLineMesh(-wD, dL - hw, wD, dL - hw, lineMat));

  // Short service lines (Z = ±1.98)
  linesGroup.add(createLineMesh(-wD, -sS - hw, wD, -sS - hw, lineMat));
  linesGroup.add(createLineMesh(-wD, sS + hw, wD, sS + hw, lineMat));

  // Center lines (X = 0, |Z| in [1.98, 6.70])
  linesGroup.add(createLineMesh(0, sS, 0, hL, lineMat));
  linesGroup.add(createLineMesh(0, -hL, 0, -sS, lineMat));

  arenaGroup.add(linesGroup);

  // Subtle net projection shadow line on the floor along Z = 0
  const netShadowLine = new THREE.Mesh(
    new THREE.PlaneGeometry(wD * 2 + 0.1, 0.06),
    new THREE.MeshBasicMaterial({ color: 0x052e23, transparent: true, opacity: 0.45 })
  );
  netShadowLine.rotation.x = -Math.PI / 2;
  netShadowLine.position.y = 0.002;
  arenaGroup.add(netShadowLine);

  // 4. Parabolic 3D Net + Posts
  arenaGroup.add(createNetSystem());

  // 5. Umpire chair
  arenaGroup.add(createUmpireChair());

  // 6. Lighting rig & shadows
  arenaGroup.add(createArenaLighting(scene));

  // 7. Arena walls, stands, banners & live scoreboard
  const { group: surroundGroup, scoreboard } = createArenaSurround();
  arenaGroup.add(surroundGroup);

  // 8. Landing point feedback ripple ring (for point events)
  const rippleGeom = new THREE.RingGeometry(0.14, 0.24, 32);
  const rippleMat = new THREE.MeshBasicMaterial({
    color: 0x10b981,
    transparent: true,
    opacity: 0,
    side: THREE.DoubleSide,
    depthWrite: false,
  });
  const landingRipple = new THREE.Mesh(rippleGeom, rippleMat);
  landingRipple.rotation.x = -Math.PI / 2;
  landingRipple.position.y = 0.012;
  arenaGroup.add(landingRipple);

  scene.add(arenaGroup);

  return {
    arenaGroup,
    scoreboard,
    landingRipple,
    showLandingRipple(x, z, isInBounds) {
      landingRipple.position.set(x, 0.012, z);
      landingRipple.material.color.setHex(isInBounds ? 0x34d399 : 0xf43f5e);
      landingRipple.userData.activeTime = 0;
      landingRipple.visible = true;
    },
    updateEffects(dt) {
      if (landingRipple.userData.activeTime !== undefined) {
        landingRipple.userData.activeTime += dt;
        const p = landingRipple.userData.activeTime / 0.85;
        if (p >= 1) {
          landingRipple.material.opacity = 0;
          landingRipple.userData.activeTime = undefined;
        } else {
          const s = 1 + p * 3.8;
          landingRipple.scale.set(s, s, 1);
          landingRipple.material.opacity = (1 - p) * 0.9;
        }
      }
    },
  };
}
