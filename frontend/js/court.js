import * as THREE from 'three';
import { ANIME_GYM_PALETTE, COURT, netTopY, TEAM_COLORS } from './constants.js';

/**
 * Deterministic PRNG so procedural wood/court/net textures stay identical across reloads.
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

function lerp(a, b, t) {
  return a + (b - a) * t;
}

/**
 * 1. Procedural Warm Honey Oak Gymnasium Floor (#D79E63 ~ #C28247)
 * Includes plank seams, subtle board-to-board color shift, wood grain fibers,
 * and a low-roughness map for soft anime gymnasium specular sheen.
 */
function createHoneyOakTextures() {
  const size = 1024;
  const rng = mulberry32(404);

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

  // Warm honey oak endpoints: #D79E63 (215, 158, 99) -> #C28247 (194, 130, 71)
  const cLight = [215, 158, 99];
  const cDark = [194, 130, 71];

  const plankRows = 18;
  const plankH = size / plankRows;

  for (let row = 0; row < plankRows; row++) {
    const y = row * plankH;
    const cols = 3 + (row % 2);
    const w = size / cols;
    const offset = ((row * 0.37) % 1) * w;

    for (let col = -1; col <= cols; col++) {
      const x = col * w + offset;
      const mix = rng();
      const warmJitter = (rng() - 0.5) * 10;
      const r = Math.round(lerp(cDark[0], cLight[0], mix) + warmJitter * 0.6);
      const g = Math.round(lerp(cDark[1], cLight[1], mix) + warmJitter * 0.45);
      const b = Math.round(lerp(cDark[2], cLight[2], mix) + warmJitter * 0.3);

      ctx.fillStyle = `rgb(${r},${g},${b})`;
      ctx.fillRect(x, y, w, plankH);

      // Low roughness (~0.26 - 0.42 -> 66 - 108) for soft gym varnish highlight
      const rv = Math.round(68 + rng() * 38);
      rCtx.fillStyle = `rgb(${rv},${rv},${rv})`;
      rCtx.fillRect(x, y, w, plankH);

      bCtx.fillStyle = 'rgb(142,142,142)';
      bCtx.fillRect(x, y, w, plankH);

      // Delicate anime-clean oak grain lines
      const fiberCount = 11;
      for (let f = 0; f < fiberCount; f++) {
        const gy = y + (f + 0.25 + rng() * 0.5) * (plankH / fiberCount);
        const alpha = 0.045 + rng() * 0.065;
        ctx.strokeStyle =
          rng() > 0.4
            ? `rgba(128, 76, 34, ${alpha})`
            : `rgba(245, 212, 168, ${alpha * 0.75})`;
        ctx.lineWidth = 0.7 + rng() * 1.1;
        ctx.beginPath();
        ctx.moveTo(x, gy);
        ctx.bezierCurveTo(
          x + w * 0.33, gy + (rng() - 0.5) * 3.2,
          x + w * 0.66, gy + (rng() - 0.5) * 3.2,
          x + w, gy + (rng() - 0.5) * 2.2
        );
        ctx.stroke();

        bCtx.strokeStyle = `rgba(105, 105, 105, ${alpha * 1.5})`;
        bCtx.lineWidth = 0.7;
        bCtx.beginPath();
        bCtx.moveTo(x, gy);
        bCtx.lineTo(x + w, gy);
        bCtx.stroke();
      }

      // Crisp warm-brown plank bevel seams
      ctx.strokeStyle = 'rgba(116, 68, 30, 0.38)';
      ctx.lineWidth = 1.4;
      ctx.strokeRect(x, y, w, plankH);

      bCtx.strokeStyle = 'rgb(52,52,52)';
      bCtx.lineWidth = 1.8;
      bCtx.strokeRect(x, y, w, plankH);

      // Slightly rougher inside seams
      rCtx.strokeStyle = 'rgb(185,185,185)';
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
    tex.repeat.set(7, 8);
    tex.anisotropy = 8;
  }

  return { map, bumpMap, roughnessMap };
}

/**
 * 2. Procedural Bright Japanese Tournament Green Court Mat (#2F8F76)
 */
function createCourtMatTextures() {
  const size = 1024;
  const rng = mulberry32(208);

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

  // Base #2F8F76 = rgb(47, 143, 118)
  ctx.fillStyle = ANIME_GYM_PALETTE.courtGreen;
  ctx.fillRect(0, 0, size, size);

  bCtx.fillStyle = '#808080';
  bCtx.fillRect(0, 0, size, size);

  rCtx.fillStyle = '#a8a8a8';
  rCtx.fillRect(0, 0, size, size);

  // Subtle longitudinal PVC roll bands (clean, bright, minimal contrast)
  const rolls = 4;
  for (let i = 0; i < rolls; i++) {
    const rx = (i / rolls) * size;
    const w = size / rolls;
    const delta = i % 2 === 0 ? 3 : -3;
    ctx.fillStyle = `rgb(${47 + delta}, ${143 + delta}, ${118 + delta})`;
    ctx.fillRect(rx, 0, w, size);

    ctx.strokeStyle = 'rgba(20, 82, 66, 0.18)';
    ctx.lineWidth = 1.8;
    ctx.beginPath();
    ctx.moveTo(rx, 0);
    ctx.lineTo(rx, size);
    ctx.stroke();
  }

  // Fine anti-slip matte micro-grain
  const imgC = ctx.getImageData(0, 0, size, size);
  const imgB = bCtx.getImageData(0, 0, size, size);
  const imgR = rCtx.getImageData(0, 0, size, size);
  const dC = imgC.data;
  const dB = imgB.data;
  const dR = imgR.data;

  for (let i = 0; i < dC.length; i += 4) {
    const n = (rng() - 0.5) * 10;
    dC[i] = Math.max(0, Math.min(255, dC[i] + n * 0.45));
    dC[i + 1] = Math.max(0, Math.min(255, dC[i + 1] + n * 0.65));
    dC[i + 2] = Math.max(0, Math.min(255, dC[i + 2] + n * 0.55));

    const bv = Math.max(0, Math.min(255, 128 + n * 1.8));
    dB[i] = dB[i + 1] = dB[i + 2] = bv;

    const rv = Math.max(0, Math.min(255, 168 + n * 1.4));
    dR[i] = dR[i + 1] = dR[i + 2] = rv;
  }

  ctx.putImageData(imgC, 0, 0);
  bCtx.putImageData(imgB, 0, 0);
  rCtx.putImageData(imgR, 0, 0);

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

/**
 * 3. Procedural Vertical Wooden Wainscoting Texture (Japanese school/club gym wall panels)
 */
function createWainscotingTexture() {
  const size = 512;
  const rng = mulberry32(512);
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');

  const slats = 16;
  const slatW = size / slats;

  for (let i = 0; i < slats; i++) {
    const x = i * slatW;
    const t = rng();
    const r = Math.round(lerp(205, 224, t));
    const g = Math.round(lerp(164, 185, t));
    const b = Math.round(lerp(118, 138, t));
    ctx.fillStyle = `rgb(${r},${g},${b})`;
    ctx.fillRect(x, 0, slatW, size);

    // Subtle vertical wood grain
    for (let gIdx = 0; gIdx < 5; gIdx++) {
      const gx = x + rng() * slatW;
      ctx.strokeStyle = `rgba(140, 96, 52, ${0.04 + rng() * 0.05})`;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(gx, 0);
      ctx.lineTo(gx + (rng() - 0.5) * 2, size);
      ctx.stroke();
    }

    // Slat groove shadow
    ctx.fillStyle = 'rgba(115, 76, 38, 0.28)';
    ctx.fillRect(x, 0, 1.5, size);
  }

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(8, 1);
  tex.anisotropy = 4;
  return tex;
}

/**
 * 4. Procedural Fine Woven Badminton Net Texture (crisp dark cord mesh + alpha)
 */
function createNetTexture() {
  const w = 1024;
  const h = 256;
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, w, h);

  // Subtle dark translucent backing to keep mesh legible against bright walls
  ctx.fillStyle = 'rgba(28, 40, 48, 0.08)';
  ctx.fillRect(0, 0, w, h);

  const cell = 14;
  ctx.strokeStyle = 'rgba(38, 52, 62, 0.78)';
  ctx.lineWidth = 1.65;

  for (let x = 0; x <= w; x += cell) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, h);
    ctx.stroke();
  }
  for (let y = 0; y <= h; y += cell) {
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(w, y);
    ctx.stroke();
  }

  // Subtle white woven highlight on cord intersections
  ctx.fillStyle = 'rgba(255, 255, 255, 0.24)';
  for (let x = 0; x <= w; x += cell) {
    for (let y = 0; y <= h; y += cell) {
      ctx.fillRect(x - 0.8, y - 0.8, 1.6, 1.6);
    }
  }

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.ClampToEdgeWrapping;
  tex.repeat.set(3.2, 1);
  tex.anisotropy = 8;
  return tex;
}

/**
 * 5. Procedural Soft Volumetric Light Shaft Texture (feathered warm-white beam)
 */
function createLightShaftTexture() {
  const w = 256;
  const h = 512;
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');

  // Vertical fade: brightest near window (top), softly dissipates toward floor (bottom)
  const vGrad = ctx.createLinearGradient(0, 0, 0, h);
  vGrad.addColorStop(0.0, 'rgba(255, 248, 232, 0.0)');
  vGrad.addColorStop(0.08, 'rgba(255, 248, 232, 0.65)');
  vGrad.addColorStop(0.35, 'rgba(255, 246, 224, 0.42)');
  vGrad.addColorStop(0.75, 'rgba(255, 244, 218, 0.14)');
  vGrad.addColorStop(1.0, 'rgba(255, 244, 218, 0.0)');

  ctx.fillStyle = vGrad;
  ctx.fillRect(0, 0, w, h);

  // Horizontal Gaussian-like soft mask so beam edges never look polygonal
  ctx.globalCompositeOperation = 'destination-in';
  const hGrad = ctx.createLinearGradient(0, 0, w, 0);
  hGrad.addColorStop(0.0, 'rgba(0,0,0,0.0)');
  hGrad.addColorStop(0.18, 'rgba(0,0,0,0.55)');
  hGrad.addColorStop(0.5, 'rgba(0,0,0,1.0)');
  hGrad.addColorStop(0.82, 'rgba(0,0,0,0.55)');
  hGrad.addColorStop(1.0, 'rgba(0,0,0,0.0)');
  ctx.fillStyle = hGrad;
  ctx.fillRect(0, 0, w, h);

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

/**
 * 6. Procedural Sunlit Window Sky Gradient Texture
 */
function createWindowSkyTexture() {
  const w = 256;
  const h = 256;
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');

  const grad = ctx.createLinearGradient(0, 0, 0, h);
  grad.addColorStop(0.0, '#CBE6FF');
  grad.addColorStop(0.45, '#EAF5FF');
  grad.addColorStop(0.82, '#FFF8E8');
  grad.addColorStop(1.0, '#FFF1D2');
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, w, h);

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

/**
 * Helper to create a razor-sharp white court line at y = 0.005 (prevents Z-fighting).
 */
function createLineMesh(x1, z1, x2, z2, material) {
  const dx = x2 - x1;
  const dz = z2 - z1;
  const len = Math.hypot(dx, dz);
  const geom = new THREE.PlaneGeometry(len, COURT.LINE_WIDTH);
  const mesh = new THREE.Mesh(geom, material);
  mesh.rotation.x = -Math.PI / 2;
  mesh.rotation.z = -Math.atan2(dz, dx);
  mesh.position.set((x1 + x2) / 2, 0.005, (z1 + z2) / 2);
  mesh.receiveShadow = true;
  return mesh;
}

/**
 * Builds the BWF parabolic net system with fine mesh texture, crisp white top tape, and posts.
 */
function createNetSystem() {
  const netGroup = new THREE.Group();
  netGroup.name = 'bwf_net_system';

  const halfW = COURT.DOUBLES_HALF_WIDTH; // 3.05m
  const netH = COURT.NET_HEIGHT;          // 0.76m
  const segsX = 48;
  const segsY = 10;

  // Parabolic mesh geometry following netTopY(x)
  const positions = [];
  const uvs = [];
  const indices = [];

  for (let iy = 0; iy <= segsY; iy++) {
    const v = iy / segsY;
    for (let ix = 0; ix <= segsX; ix++) {
      const u = ix / segsX;
      const x = -halfW + u * halfW * 2;
      const topY = netTopY(x);
      const botY = topY - netH;
      const y = botY + v * netH;
      positions.push(x, y, 0);
      uvs.push(u, v);
    }
  }

  for (let iy = 0; iy < segsY; iy++) {
    for (let ix = 0; ix < segsX; ix++) {
      const a = iy * (segsX + 1) + ix;
      const b = a + 1;
      const c = a + (segsX + 1);
      const d = c + 1;
      indices.push(a, b, d, a, d, c);
    }
  }

  const netGeom = new THREE.BufferGeometry();
  netGeom.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  netGeom.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2));
  netGeom.setIndex(indices);
  netGeom.computeVertexNormals();

  const netMat = new THREE.MeshStandardMaterial({
    map: createNetTexture(),
    transparent: true,
    opacity: 0.92,
    roughness: 0.8,
    metalness: 0.0,
    side: THREE.DoubleSide,
    depthWrite: false,
  });
  const netMesh = new THREE.Mesh(netGeom, netMat);
  netMesh.renderOrder = 2;
  netGroup.add(netMesh);

  const botCurvePts = [];
  for (let i = 0; i <= segsX; i++) {
    const x = -halfW + (i / segsX) * halfW * 2;
    const ty = netTopY(x);
    botCurvePts.push(new THREE.Vector3(x, ty - netH, 0));
  }

  const tapeMat = new THREE.MeshStandardMaterial({
    color: 0xffffff,
    roughness: 0.42,
    metalness: 0.02,
  });

  // Bottom hem cord
  const botCord = new THREE.Mesh(
    new THREE.TubeGeometry(new THREE.CatmullRomCurve3(botCurvePts), 32, 0.0055, 6, false),
    new THREE.MeshStandardMaterial({ color: 0xdbe3e8, roughness: 0.65 })
  );
  netGroup.add(botCord);

  // Clean Japanese gym net posts (matte slate-green steel with weighted base)
  const postMat = new THREE.MeshStandardMaterial({
    color: 0x344955,
    roughness: 0.42,
    metalness: 0.35,
  });
  const baseMat = new THREE.MeshStandardMaterial({
    color: 0x455a64,
    roughness: 0.55,
    metalness: 0.25,
  });
  const capMat = new THREE.MeshStandardMaterial({
    color: 0xf8fafc,
    roughness: 0.4,
  });

  for (const side of [-1, 1]) {
    const px = side * (halfW + 0.03);
    const post = new THREE.Mesh(
      new THREE.CylinderGeometry(0.022, 0.024, COURT.NET_POST_Y + 0.02, 14),
      postMat
    );
    post.position.set(px, (COURT.NET_POST_Y + 0.02) / 2, 0);
    post.castShadow = true;
    post.receiveShadow = true;
    netGroup.add(post);

    const cap = new THREE.Mesh(new THREE.CylinderGeometry(0.025, 0.025, 0.03, 14), capMat);
    cap.position.set(px, COURT.NET_POST_Y + 0.025, 0);
    netGroup.add(cap);

    const base = new THREE.Mesh(new THREE.BoxGeometry(0.18, 0.07, 0.26), baseMat);
    base.position.set(px + side * 0.06, 0.035, 0);
    base.castShadow = true;
    base.receiveShadow = true;
    netGroup.add(base);

    // Side vertical white net sleeves
    const sideTape = new THREE.Mesh(
      new THREE.BoxGeometry(0.014, netH, 0.012),
      tapeMat
    );
    sideTape.position.set(side * halfW, COURT.NET_POST_Y - netH / 2, 0);
    netGroup.add(sideTape);
  }

  return netGroup;
}

/**
 * Clean Japanese Gymnasium Wall Scoreboard (compatible with main.js scoreboard.update API)
 */
function createGymScoreboard() {
  const canvas = document.createElement('canvas');
  canvas.width = 1024;
  canvas.height = 384;
  const ctx = canvas.getContext('2d');
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 4;

  function update(p0Name, p1Name, score, games, server, speedKmh) {
    // Clean matte dark slate gym board (high contrast in bright room, never harsh neon)
    ctx.fillStyle = '#24303B';
    ctx.fillRect(0, 0, 1024, 384);

    // Warm cream inner frame line
    ctx.strokeStyle = 'rgba(245, 239, 230, 0.24)';
    ctx.lineWidth = 4;
    ctx.strokeRect(14, 14, 996, 356);

    // Header bar
    ctx.fillStyle = '#1C2630';
    ctx.fillRect(16, 16, 992, 68);
    ctx.fillStyle = '#E8DFD1';
    ctx.font = '700 26px "Inter", "Segoe UI", sans-serif';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillText('INTER-HIGH GYMNASIUM · COURT 01', 42, 50);

    ctx.fillStyle = '#F6C46D';
    ctx.font = '700 24px "JetBrains Mono", monospace';
    ctx.textAlign = 'right';
    ctx.fillText(`${Math.round(speedKmh || 0)} KM/H`, 982, 50);

    const drawRow = (idx, y, name, pts, gVal, isServer) => {
      const col = TEAM_COLORS[idx].hex;
      // Team color stripe
      ctx.fillStyle = col;
      ctx.fillRect(40, y - 34, 12, 68);

      // Name
      ctx.fillStyle = '#FBF9F5';
      ctx.font = '700 42px "Inter", "Segoe UI", "Microsoft YaHei", sans-serif';
      ctx.textAlign = 'left';
      ctx.fillText((name || `P${idx + 1}`).slice(0, 14), 72, y + 2);

      // Serve dot
      if (isServer) {
        ctx.fillStyle = '#F6C46D';
        ctx.beginPath();
        ctx.arc(648, y, 11, 0, Math.PI * 2);
        ctx.fill();
      }

      // Games box
      ctx.fillStyle = '#1B252E';
      ctx.fillRect(692, y - 38, 96, 76);
      ctx.fillStyle = '#D6DEE6';
      ctx.font = '800 48px "JetBrains Mono", monospace';
      ctx.textAlign = 'center';
      ctx.fillText(String(gVal ?? 0), 740, y + 4);

      // Points box
      ctx.fillStyle = col;
      ctx.fillRect(816, y - 42, 162, 84);
      ctx.fillStyle = '#FFFFFF';
      ctx.font = '900 58px "JetBrains Mono", monospace';
      ctx.fillText(String(pts ?? 0), 897, y + 4);
    };

    drawRow(0, 162, p0Name, score?.[0], games?.[0], server === 0);

    // Soft divider
    ctx.strokeStyle = 'rgba(245, 239, 230, 0.14)';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(40, 224);
    ctx.lineTo(984, 224);
    ctx.stroke();

    drawRow(1, 290, p1Name, score?.[1], games?.[1], server === 1);

    texture.needsUpdate = true;
  }

  update('Player 1', 'Player 2', [0, 0], [0, 0], 0, 0);
  return { texture, update };
}

/**
 * Builds the Japanese Anime Gymnasium architecture:
 * - Warm cream upper walls + wooden wainscoting lower walls
 * - High clerestory daylight windows on -X wall with 4 soft volumetric sunbeams
 * - Minimalist upper spectator balcony / tiered stands on +X and -Z ends
 * - Light steel ceiling trusses & clean gym scoreboard
 */
function createGymArchitecture() {
  const group = new THREE.Group();
  group.name = 'anime_gym_architecture';

  const halfX = 13.5;
  const halfZ = 14.8;
  const wallH = 10.2;
  const wainscotH = 2.85;

  const upperWallMat = new THREE.MeshStandardMaterial({
    color: ANIME_GYM_PALETTE.wallUpper,
    roughness: 0.88,
    metalness: 0.0,
  });

  const wainscotTex = createWainscotingTexture();
  const wainscotMat = new THREE.MeshStandardMaterial({
    map: wainscotTex,
    roughness: 0.62,
    metalness: 0.02,
  });

  const trimWoodMat = new THREE.MeshStandardMaterial({
    color: 0xc49562,
    roughness: 0.55,
    metalness: 0.02,
  });

  const columnMat = new THREE.MeshStandardMaterial({
    color: 0xe3dbd0,
    roughness: 0.72,
    metalness: 0.08,
  });

  const steelMat = new THREE.MeshStandardMaterial({
    color: 0xc8d0d8,
    roughness: 0.52,
    metalness: 0.28,
  });

  const windowFrameMat = new THREE.MeshStandardMaterial({
    color: 0x5c6670,
    roughness: 0.48,
    metalness: 0.32,
  });

  // --- Perimeter Walls (Upper plaster + Lower wood wainscoting + Baseboard + Cap rail) ---
  const addWall = (w, x, z, rotY) => {
    const wg = new THREE.Group();
    wg.position.set(x, 0, z);
    wg.rotation.y = rotY;

    // Lower wood wainscoting
    const lower = new THREE.Mesh(new THREE.PlaneGeometry(w, wainscotH), wainscotMat);
    lower.position.y = wainscotH / 2;
    lower.receiveShadow = true;
    wg.add(lower);

    // Upper cream wall
    const upperH = wallH - wainscotH;
    const upper = new THREE.Mesh(new THREE.PlaneGeometry(w, upperH), upperWallMat);
    upper.position.y = wainscotH + upperH / 2;
    upper.receiveShadow = true;
    wg.add(upper);

    // Horizontal wood cap rail between wainscoting and plaster
    const capRail = new THREE.Mesh(new THREE.BoxGeometry(w, 0.11, 0.09), trimWoodMat);
    capRail.position.set(0, wainscotH, 0.03);
    capRail.receiveShadow = true;
    wg.add(capRail);

    // Floor baseboard
    const baseBoard = new THREE.Mesh(new THREE.BoxGeometry(w, 0.14, 0.06), trimWoodMat);
    baseBoard.position.set(0, 0.07, 0.02);
    wg.add(baseBoard);

    group.add(wg);
  };

  addWall(halfX * 2, 0, -halfZ, 0);             // Far wall (-Z)
  addWall(halfX * 2, 0, halfZ, Math.PI);        // Near wall (+Z)
  addWall(halfZ * 2, -halfX, 0, Math.PI / 2);   // Window wall (-X)
  addWall(halfZ * 2, halfX, 0, -Math.PI / 2);   // Stand wall (+X)

  // Architectural wall pilasters along -X and +X
  const pillarZs = [-11.5, -5.75, 0, 5.75, 11.5];
  for (const side of [-1, 1]) {
    for (const pz of pillarZs) {
      const col = new THREE.Mesh(new THREE.BoxGeometry(0.42, wallH, 0.42), columnMat);
      col.position.set(side * (halfX - 0.18), wallH / 2, pz);
      col.receiveShadow = true;
      group.add(col);
    }
  }

  // --- High Clerestory Daylight Windows on -X Wall + Volumetric Sunbeams ---
  const skyTex = createWindowSkyTexture();
  const windowGlassMat = new THREE.MeshBasicMaterial({
    map: skyTex,
    color: 0xffffff,
  });

  const shaftTex = createLightShaftTexture();
  const lightShafts = [];
  const windowZs = [-8.6, -2.85, 2.85, 8.6];
  const winW = 4.65;
  const winH = 3.2;
  const winY = 6.35;

  for (let i = 0; i < windowZs.length; i++) {
    const wz = windowZs[i];
    const winGroup = new THREE.Group();
    winGroup.position.set(-halfX + 0.08, winY, wz);
    winGroup.rotation.y = Math.PI / 2;

    // Bright sunlit glass pane
    const pane = new THREE.Mesh(new THREE.PlaneGeometry(winW, winH), windowGlassMat);
    winGroup.add(pane);

    // Outer frame borders
    const ft = 0.11;
    const fd = 0.16;
    const topBar = new THREE.Mesh(new THREE.BoxGeometry(winW + ft * 2, ft, fd), windowFrameMat);
    topBar.position.set(0, winH / 2, 0.04);
    winGroup.add(topBar);

    const botSill = new THREE.Mesh(new THREE.BoxGeometry(winW + ft * 2, 0.16, 0.28), columnMat);
    botSill.position.set(0, -winH / 2 - 0.03, 0.08);
    winGroup.add(botSill);

    for (const sx of [-1, 1]) {
      const stile = new THREE.Mesh(new THREE.BoxGeometry(ft, winH, fd), windowFrameMat);
      stile.position.set(sx * (winW / 2 + ft / 2), 0, 0.04);
      winGroup.add(stile);
    }

    // Inner mullions (3x2 grid)
    for (const mx of [-winW / 6, winW / 6]) {
      const mullion = new THREE.Mesh(new THREE.BoxGeometry(0.055, winH, 0.09), windowFrameMat);
      mullion.position.set(mx, 0, 0.03);
      winGroup.add(mullion);
    }
    const transom = new THREE.Mesh(new THREE.BoxGeometry(winW, 0.06, 0.09), windowFrameMat);
    transom.position.set(0, 0.12, 0.03);
    winGroup.add(transom);

    group.add(winGroup);

    // Soft slanted volumetric sunbeam from each high window onto the court
    const beamLen = 14.8;
    const beamW = 3.85;
    const baseOpacity = 0.145;

    const beamMatA = new THREE.MeshBasicMaterial({
      map: shaftTex,
      color: 0xfff3d8,
      transparent: true,
      opacity: baseOpacity,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      side: THREE.DoubleSide,
    });
    const beamMatB = beamMatA.clone();
    beamMatB.opacity = baseOpacity * 0.72;

    const beamGroup = new THREE.Group();
    // Anchor at window center, slant downward toward +X (court) and slightly +Z
    beamGroup.position.set(-halfX + 0.35, winY - 0.15, wz);
    beamGroup.rotation.z = 0.88;  // Slants diagonally down-right across the court
    beamGroup.rotation.x = 0.10;

    const planeA = new THREE.Mesh(new THREE.PlaneGeometry(beamW, beamLen), beamMatA);
    planeA.position.y = -beamLen / 2;
    planeA.rotation.y = Math.PI / 2;
    planeA.renderOrder = 3;
    beamGroup.add(planeA);

    const planeB = new THREE.Mesh(new THREE.PlaneGeometry(beamW * 0.88, beamLen), beamMatB);
    planeB.position.y = -beamLen / 2;
    planeB.rotation.y = Math.PI / 2 + 0.38;
    planeB.renderOrder = 3;
    beamGroup.add(planeB);

    group.add(beamGroup);
    lightShafts.push({
      group: beamGroup,
      matA: beamMatA,
      matB: beamMatB,
      baseOpacity,
      baseZ: wz,
      phase: i * 1.45,
    });
  }

  // --- Minimalist Spectator Balcony / Tiered Stands on +X Side ---
  const balconyGroup = new THREE.Group();
  const concreteMat = new THREE.MeshStandardMaterial({
    color: 0xe6dfd4,
    roughness: 0.82,
    metalness: 0.02,
  });
  const benchWoodMat = new THREE.MeshStandardMaterial({
    color: 0xc9965d,
    roughness: 0.6,
  });
  const railMat = new THREE.MeshStandardMaterial({
    color: 0x9aa6b2,
    roughness: 0.42,
    metalness: 0.45,
  });

  // Second-floor gallery slab along +X wall
  const galleryDepth = 3.2;
  const galleryY = 3.65;
  const galleryLen = halfZ * 1.88;
  const gallerySlab = new THREE.Mesh(
    new THREE.BoxGeometry(galleryDepth, 0.28, galleryLen),
    concreteMat
  );
  gallerySlab.position.set(halfX - galleryDepth / 2, galleryY, 0);
  gallerySlab.receiveShadow = true;
  balconyGroup.add(gallerySlab);

  // 3 stepped minimalist spectator tiers on the balcony
  for (let tier = 0; tier < 3; tier++) {
    const stepH = 0.44;
    const stepD = 0.78;
    const stepX = halfX - galleryDepth + 0.85 + tier * stepD;
    const stepY = galleryY + 0.14 + (tier + 0.5) * stepH;

    const riser = new THREE.Mesh(
      new THREE.BoxGeometry(stepD, stepH, galleryLen - 0.6),
      concreteMat
    );
    riser.position.set(stepX, stepY, 0);
    balconyGroup.add(riser);

    // Wooden bench top on each tier
    const benchTop = new THREE.Mesh(
      new THREE.BoxGeometry(0.42, 0.06, galleryLen - 1.2),
      benchWoodMat
    );
    benchTop.position.set(stepX - 0.12, stepY + stepH / 2 + 0.03, 0);
    balconyGroup.add(benchTop);
  }

  // Clean horizontal metal safety railing along balcony front edge
  const railX = halfX - galleryDepth + 0.08;
  for (const ry of [galleryY + 0.52, galleryY + 0.96]) {
    const rail = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.045, galleryLen), railMat);
    rail.position.set(railX, ry, 0);
    balconyGroup.add(rail);
  }
  for (let rz = -galleryLen / 2 + 0.5; rz <= galleryLen / 2 - 0.4; rz += 2.2) {
    const post = new THREE.Mesh(new THREE.BoxGeometry(0.045, 0.92, 0.045), railMat);
    post.position.set(railX, galleryY + 0.54, rz);
    balconyGroup.add(post);
  }

  // Minimalist far-end (-Z) low spectator bleacher silhouette
  const farBleacherW = 14.0;
  for (let tier = 0; tier < 3; tier++) {
    const h = 0.36;
    const d = 0.62;
    const step = new THREE.Mesh(
      new THREE.BoxGeometry(farBleacherW, h, d),
      concreteMat
    );
    step.position.set(0, h / 2 + tier * h, -halfZ + 1.85 - tier * d);
    step.receiveShadow = true;
    balconyGroup.add(step);

    const plank = new THREE.Mesh(
      new THREE.BoxGeometry(farBleacherW - 0.4, 0.05, 0.36),
      benchWoodMat
    );
    plank.position.set(0, (tier + 1) * h + 0.025, -halfZ + 1.9 - tier * d);
    balconyGroup.add(plank);
  }

  group.add(balconyGroup);

  // --- Light Steel Ceiling Trusses & Bright Gym Ceiling ---
  const ceiling = new THREE.Mesh(
    new THREE.PlaneGeometry(halfX * 2 + 1, halfZ * 2 + 1),
    new THREE.MeshStandardMaterial({ color: 0xf4f0e8, roughness: 0.92 })
  );
  ceiling.rotation.x = Math.PI / 2;
  ceiling.position.y = wallH;
  group.add(ceiling);

  for (const tz of [-10.5, -5.25, 0, 5.25, 10.5]) {
    const lowerChord = new THREE.Mesh(new THREE.BoxGeometry(halfX * 2, 0.18, 0.16), steelMat);
    lowerChord.position.set(0, wallH - 0.95, tz);
    group.add(lowerChord);

    const upperChord = new THREE.Mesh(new THREE.BoxGeometry(halfX * 2, 0.16, 0.16), steelMat);
    upperChord.position.set(0, wallH - 0.2, tz);
    group.add(upperChord);
  }

  // --- Wall-Mounted Scoreboard on Far (-Z) Wall ---
  const scoreboard = createGymScoreboard();
  const boardFrame = new THREE.Mesh(
    new THREE.BoxGeometry(6.2, 2.38, 0.22),
    new THREE.MeshStandardMaterial({ color: 0x2c3844, roughness: 0.55, metalness: 0.2 })
  );
  boardFrame.position.set(0, 5.15, -halfZ + 0.16);
  group.add(boardFrame);

  const boardFace = new THREE.Mesh(
    new THREE.PlaneGeometry(5.96, 2.2),
    new THREE.MeshBasicMaterial({ map: scoreboard.texture })
  );
  boardFace.position.set(0, 5.15, -halfZ + 0.28);
  group.add(boardFace);

  // --- Minimalist Wooden Courtside Benches on -X side ---
  for (const bz of [-2.4, 2.4]) {
    const seat = new THREE.Mesh(new THREE.BoxGeometry(0.42, 0.06, 1.55), benchWoodMat);
    seat.position.set(-5.3, 0.42, bz);
    seat.castShadow = true;
    seat.receiveShadow = true;
    group.add(seat);

    for (const lz of [-0.58, 0.58]) {
      const leg = new THREE.Mesh(new THREE.BoxGeometry(0.36, 0.4, 0.06), windowFrameMat);
      leg.position.set(-5.3, 0.2, bz + lz);
      leg.castShadow = true;
      group.add(leg);
    }
  }

  return { group, scoreboard, lightShafts };
}

/**
 * Builds the Anime Gymnasium Lighting Rig:
 * - Warm golden DirectionalLight (#FFF0D4) slanting from the -X high windows with 2048x2048 PCFSoftShadowMap
 * - HemisphereLight (cool sky #D8ECFF + warm wood bounce #B88655) for anime "warm sunlit + cool crisp shadow" contrast
 * - Subtle cool fill directional light to keep back-lit forms clean and luminous
 */
function createGymLighting() {
  const lightGroup = new THREE.Group();
  lightGroup.name = 'anime_gym_lighting';

  // 1. Primary Warm Golden Sun DirectionalLight from -X window wall
  const sunLight = new THREE.DirectionalLight(ANIME_GYM_PALETTE.sunColor, 2.15);
  sunLight.position.set(-13.5, 13.8, 4.2);
  sunLight.target.position.set(0.6, 0, -0.4);
  sunLight.castShadow = true;

  sunLight.shadow.mapSize.set(2048, 2048);
  sunLight.shadow.camera.near = 2.0;
  sunLight.shadow.camera.far = 38.0;
  sunLight.shadow.camera.left = -11.5;
  sunLight.shadow.camera.right = 11.5;
  sunLight.shadow.camera.top = 11.5;
  sunLight.shadow.camera.bottom = -11.5;
  sunLight.shadow.bias = -0.00035;
  sunLight.shadow.normalBias = 0.025;
  sunLight.shadow.radius = 2.4;

  lightGroup.add(sunLight);
  lightGroup.add(sunLight.target);

  // 2. HemisphereLight: cool fresh sky blue + warm wood floor bounce
  const hemiLight = new THREE.HemisphereLight(
    ANIME_GYM_PALETTE.hemiSky,
    ANIME_GYM_PALETTE.hemiGround,
    1.12
  );
  hemiLight.position.set(0, 14, 0);
  lightGroup.add(hemiLight);

  // 3. Soft cool opposite fill (no shadows) to lift shadow planes with crisp anime clarity
  const coolFill = new THREE.DirectionalLight(0xdceeff, 0.42);
  coolFill.position.set(11.0, 8.5, -7.0);
  lightGroup.add(coolFill);

  return lightGroup;
}

/**
 * Builds the complete Japanese Anime Gymnasium arena, double-layer floor,
 * sharp white BWF lines, parabolic net, volumetric sunbeams, lighting, and scoreboard.
 */
export function buildArena(scene) {
  const arenaGroup = new THREE.Group();
  arenaGroup.name = 'anime_badminton_gym';

  // 1. Outer Honey Oak Wood Floor (#D79E63 ~ #C28247) with soft specular highlight
  const woodTex = createHoneyOakTextures();
  const woodFloor = new THREE.Mesh(
    new THREE.PlaneGeometry(28, 31),
    new THREE.MeshStandardMaterial({
      map: woodTex.map,
      bumpMap: woodTex.bumpMap,
      bumpScale: 0.005,
      roughnessMap: woodTex.roughnessMap,
      roughness: 0.36,
      metalness: 0.04,
    })
  );
  woodFloor.rotation.x = -Math.PI / 2;
  woodFloor.position.y = -0.003;
  woodFloor.receiveShadow = true;
  arenaGroup.add(woodFloor);

  // 2. Center Japanese Tournament Green Court Mat (#2F8F76)
  const matTex = createCourtMatTextures();
  const matWidth = (COURT.DOUBLES_HALF_WIDTH + 0.95) * 2;
  const matLength = (COURT.HALF_LENGTH + 1.55) * 2;
  const courtMat = new THREE.Mesh(
    new THREE.PlaneGeometry(matWidth, matLength),
    new THREE.MeshStandardMaterial({
      map: matTex.map,
      bumpMap: matTex.bumpMap,
      bumpScale: 0.003,
      roughnessMap: matTex.roughnessMap,
      roughness: 0.68,
      metalness: 0.01,
    })
  );
  courtMat.rotation.x = -Math.PI / 2;
  courtMat.position.y = 0.0;
  courtMat.receiveShadow = true;
  arenaGroup.add(courtMat);

  // Thin crisp mat border bevel
  const matTrim = new THREE.Mesh(
    new THREE.BoxGeometry(matWidth + 0.08, 0.006, matLength + 0.08),
    new THREE.MeshStandardMaterial({ color: 0x226b58, roughness: 0.78 })
  );
  matTrim.position.y = -0.0035;
  matTrim.receiveShadow = true;
  arenaGroup.add(matTrim);

  // 3. Razor-sharp pure white BWF standard singles/doubles lines at y = 0.005
  const lineMat = new THREE.MeshStandardMaterial({
    color: ANIME_GYM_PALETTE.lineWhite,
    roughness: 0.42,
    metalness: 0.0,
  });

  const wD = COURT.DOUBLES_HALF_WIDTH;     // 3.05
  const wS = COURT.SINGLES_HALF_WIDTH;     // 2.59
  const hL = COURT.HALF_LENGTH;            // 6.70
  const sS = COURT.SHORT_SERVICE_Z;        // 1.98
  const dL = COURT.DOUBLES_LONG_SERVICE_Z; // 5.94
  const hw = COURT.LINE_WIDTH / 2;

  const linesGroup = new THREE.Group();
  linesGroup.name = 'bwf_court_lines';

  // Baselines (Z = ±6.70)
  linesGroup.add(createLineMesh(-wD, -hL + hw, wD, -hL + hw, lineMat));
  linesGroup.add(createLineMesh(-wD, hL - hw, wD, hL - hw, lineMat));

  // Doubles sidelines (X = ±3.05)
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

  // Center service lines (X = 0)
  linesGroup.add(createLineMesh(0, sS, 0, hL, lineMat));
  linesGroup.add(createLineMesh(0, -hL, 0, -sS, lineMat));

  arenaGroup.add(linesGroup);

  // Subtle net ground shadow strip along Z = 0
  const netShadowLine = new THREE.Mesh(
    new THREE.PlaneGeometry(wD * 2 + 0.08, 0.055),
    new THREE.MeshBasicMaterial({
      color: 0x164a3d,
      transparent: true,
      opacity: 0.34,
      depthWrite: false,
    })
  );
  netShadowLine.rotation.x = -Math.PI / 2;
  netShadowLine.position.y = 0.003;
  arenaGroup.add(netShadowLine);

  // 4. Parabolic Net & Posts
  arenaGroup.add(createNetSystem());

  // 5. Anime Gymnasium Lighting Rig
  arenaGroup.add(createGymLighting());

  // 6. Gymnasium Walls, Wainscoting, High Windows, Volumetric Light Shafts, Balcony & Scoreboard
  const { group: archGroup, scoreboard, lightShafts } = createGymArchitecture();
  arenaGroup.add(archGroup);

  scene.add(arenaGroup);

  let animClock = 0;

  return {
    arenaGroup,
    scoreboard,
    // Kept as a clean no-op hook so main.js point events remain non-breaking without noisy particle effects
    showLandingRipple() {},
    updateEffects(dt) {
      animClock += dt;
      // Gentle breathing shimmer on the 4 slanted clerestory sunbeams
      for (const shaft of lightShafts) {
        const breath = Math.sin(animClock * 0.75 + shaft.phase);
        const sway = Math.sin(animClock * 0.42 + shaft.phase * 0.7);
        shaft.matA.opacity = shaft.baseOpacity * (0.88 + 0.16 * breath);
        shaft.matB.opacity = shaft.baseOpacity * 0.72 * (0.86 + 0.18 * -breath);
        shaft.group.position.z = shaft.baseZ + sway * 0.08;
      }
    },
  };
}
