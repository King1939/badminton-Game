import * as THREE from 'three';
import { TEAM_COLORS } from './constants.js';
import { createRacket } from './shuttle.js';

/** Generate jersey back number texture */
function createJerseyNumberTexture(numberText, bgHex, accentHex) {
  const size = 256;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');

  ctx.fillStyle = bgHex;
  ctx.fillRect(0, 0, size, size);

  // Diagonal sport stripe
  ctx.fillStyle = accentHex;
  ctx.globalAlpha = 0.25;
  ctx.beginPath();
  ctx.moveTo(0, 0);
  ctx.lineTo(120, 0);
  ctx.lineTo(40, size);
  ctx.lineTo(0, size);
  ctx.closePath();
  ctx.fill();
  ctx.globalAlpha = 1;

  // Jersey number
  ctx.fillStyle = '#f8fafc';
  ctx.font = '900 132px "Inter", "Segoe UI", sans-serif';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(numberText, size / 2, size / 2 + 6);

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

/**
 * Generates a soft radial-gradient contact shadow disc for the player's feet.
 */
let sharedPlayerShadowTex = null;
function getPlayerShadowTexture() {
  if (sharedPlayerShadowTex) return sharedPlayerShadowTex;
  const size = 128;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  const cx = size / 2;
  const grad = ctx.createRadialGradient(cx, cx, 8, cx, cx, cx);
  grad.addColorStop(0.0, 'rgba(18, 42, 36, 0.58)');
  grad.addColorStop(0.55, 'rgba(18, 42, 36, 0.30)');
  grad.addColorStop(1.0, 'rgba(18, 42, 36, 0.0)');
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, size, size);
  sharedPlayerShadowTex = new THREE.CanvasTexture(canvas);
  sharedPlayerShadowTex.colorSpace = THREE.SRGBColorSpace;
  return sharedPlayerShadowTex;
}

/**
 * Helper to create a smooth stylized capsule limb aligned downward from origin (length along -Y).
 */
function createLimb(radiusTop, radiusBot, length, material) {
  const r = (radiusTop + radiusBot) * 0.5;
  const segLen = Math.max(0.02, length - r * 2);
  const geo = new THREE.CapsuleGeometry(r, segLen, 6, 12);
  const mesh = new THREE.Mesh(geo, material);
  mesh.position.y = -length / 2;
  mesh.castShadow = true;
  mesh.receiveShadow = true;
  return mesh;
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function lerp(a, b, t) {
  return a + (b - a) * t;
}

function easeOutCubic(t) {
  const x = clamp(t, 0, 1);
  return 1 - Math.pow(1 - x, 3);
}

function easeInOutQuad(t) {
  const x = clamp(t, 0, 1);
  return x < 0.5 ? 2 * x * x : 1 - Math.pow(-2 * x + 2, 2) / 2;
}

function easeInOutCubic(t) {
  const x = clamp(t, 0, 1);
  return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
}

function easeInCubic(t) {
  const x = clamp(t, 0, 1);
  return x * x * x;
}

function smoothstep(edge0, edge1, x) {
  const t = clamp((x - edge0) / (edge1 - edge0), 0, 1);
  return t * t * (3 - 2 * t);
}

// Racket face pitch presentation (degrees from replay event -> radians added to wrist)
const RACKET_FACE_MAX_DEG = 45;
const RACKET_FACE_VISUAL_GAIN = 0.65;
const RACKET_HEAD_LOCAL_Y = 0.57;

// Backend recovery durations per shot type (seconds), mirrored from backend physics specs.
// Used to time the continuous pre-swing -> contact -> follow-through -> recovery blend.
const SHOT_RECOVERY_SEC = {
  CLEAR: 0.40,
  DROP: 0.32,
  SMASH: 0.50,
  DRIVE: 0.38,
  NET: 0.34,
  LOB: 0.40,
  SERVE_SHORT: 0.26,
  SERVE_LONG: 0.32,
};
const DEFAULT_RECOVERY_SEC = 0.38;
const SWING_PRE_SEC = 0.24;
const WINDUP_BACK_DIST = 0.34;
const FOLLOW_THROUGH_DIST = 0.44;

function clampFaceAngleDeg(faceAngleDeg) {
  const raw = Number(faceAngleDeg);
  if (!Number.isFinite(raw)) return 0;
  return clamp(raw, -RACKET_FACE_MAX_DEG, RACKET_FACE_MAX_DEG);
}

/**
 * Builds an articulated multi-joint badminton player model with carbon racket & procedural animation.
 * Model faces local +Z so `root.rotation.y = yaw` strictly obeys SPEC.md:
 *   forward vector = (sin(yaw), 0, cos(yaw)).
 */
export function createPlayer(playerId, scene) {
  const colors = TEAM_COLORS[playerId];
  const root = new THREE.Group();
  root.name = `player_${playerId}`;

  // Materials
  const jerseyMat = new THREE.MeshStandardMaterial({
    color: colors.primary,
    roughness: 0.62,
    metalness: 0.08,
  });
  const shortsMat = new THREE.MeshStandardMaterial({
    color: colors.secondary,
    roughness: 0.72,
    metalness: 0.05,
  });
  const skinMat = new THREE.MeshStandardMaterial({
    color: colors.skin,
    roughness: 0.58,
    metalness: 0.0,
  });
  const hairMat = new THREE.MeshStandardMaterial({
    color: playerId === 0 ? 0x1e1b2e : 0x2b1e16,
    roughness: 0.85,
  });
  const shoeMat = new THREE.MeshStandardMaterial({
    color: colors.shoe,
    roughness: 0.52,
  });
  const accentMat = new THREE.MeshStandardMaterial({
    color: colors.trim || 0xffffff,
    roughness: 0.48,
  });
  const teamAccentMat = new THREE.MeshStandardMaterial({
    color: colors.primary,
    roughness: 0.52,
  });
  const sockMat = new THREE.MeshStandardMaterial({
    color: 0xf8fafc,
    roughness: 0.72,
  });

  // Back number panel texture
  const numTex = createJerseyNumberTexture(
    colors.number,
    colors.hex || `#${colors.primary.toString(16).padStart(6, '0')}`,
    '#ffffff'
  );
  const backPanelMat = new THREE.MeshStandardMaterial({
    map: numTex,
    roughness: 0.6,
  });

  // Soft radial-gradient contact shadow (stays on Y = 0.007 even during jump smash)
  const floorGroup = new THREE.Group();
  const shadowMesh = new THREE.Mesh(
    new THREE.PlaneGeometry(0.96, 0.96),
    new THREE.MeshBasicMaterial({
      map: getPlayerShadowTexture(),
      transparent: true,
      opacity: 0.72,
      depthWrite: false,
    })
  );
  shadowMesh.rotation.x = -Math.PI / 2;
  shadowMesh.position.y = 0.007;
  shadowMesh.renderOrder = 1;
  floorGroup.add(shadowMesh);
  scene.add(floorGroup);

  // Pelvis anchor (standing hip height ~0.90m)
  const pelvis = new THREE.Group();
  pelvis.position.set(0, 0.90, 0);
  root.add(pelvis);

  const hipsMesh = new THREE.Mesh(new THREE.CapsuleGeometry(0.145, 0.08, 6, 14), shortsMat);
  hipsMesh.scale.set(1.12, 0.82, 0.80);
  hipsMesh.castShadow = true;
  hipsMesh.receiveShadow = true;
  pelvis.add(hipsMesh);

  // Torso (pivots from top of pelvis)
  const torsoPivot = new THREE.Group();
  torsoPivot.position.set(0, 0.07, 0);
  pelvis.add(torsoPivot);

  const chestMesh = new THREE.Mesh(new THREE.CapsuleGeometry(0.165, 0.24, 8, 16), jerseyMat);
  chestMesh.scale.set(1.06, 1.0, 0.74);
  chestMesh.position.y = 0.23;
  chestMesh.castShadow = true;
  chestMesh.receiveShadow = true;
  torsoPivot.add(chestMesh);

  // Crisp white sport side stripes
  for (const s of [-1, 1]) {
    const stripe = new THREE.Mesh(new THREE.BoxGeometry(0.022, 0.30, 0.06), accentMat);
    stripe.position.set(s * 0.168, 0.23, 0);
    torsoPivot.add(stripe);
  }

  // Crisp white collar trim
  const collar = new THREE.Mesh(new THREE.TorusGeometry(0.088, 0.016, 8, 18), accentMat);
  collar.rotation.x = Math.PI / 2;
  collar.position.set(0, 0.455, 0.01);
  torsoPivot.add(collar);

  // Back jersey number plane (local -Z is the player's back)
  const backPlane = new THREE.Mesh(new THREE.PlaneGeometry(0.22, 0.22), backPanelMat);
  backPlane.position.set(0, 0.26, -0.124);
  backPlane.rotation.y = Math.PI;
  torsoPivot.add(backPlane);

  // Neck + Head
  const headPivot = new THREE.Group();
  headPivot.position.set(0, 0.47, 0);
  torsoPivot.add(headPivot);

  const neck = new THREE.Mesh(new THREE.CylinderGeometry(0.055, 0.062, 0.09, 10), skinMat);
  neck.position.y = 0.04;
  headPivot.add(neck);

  const headMesh = new THREE.Mesh(new THREE.SphereGeometry(0.115, 16, 14), skinMat);
  headMesh.position.y = 0.155;
  headMesh.scale.set(0.94, 1.05, 0.98);
  headMesh.castShadow = true;
  headPivot.add(headMesh);

  // Stylized athletic hair cap
  const hairMesh = new THREE.Mesh(
    new THREE.SphereGeometry(0.121, 14, 10, 0, Math.PI * 2, 0, Math.PI * 0.56),
    hairMat
  );
  hairMesh.position.set(0, 0.165, -0.015);
  hairMesh.rotation.x = -0.18;
  hairMesh.castShadow = true;
  headPivot.add(hairMesh);

  // Team headband
  const headband = new THREE.Mesh(new THREE.TorusGeometry(0.114, 0.014, 8, 20), teamAccentMat);
  headband.rotation.x = Math.PI / 2 - 0.1;
  headband.position.set(0, 0.20, 0.0);
  headPivot.add(headband);

  // Subtle visor/eyes orientation cue facing +Z
  const eyeMat = new THREE.MeshBasicMaterial({ color: 0x1e293b });
  for (const s of [-1, 1]) {
    const eye = new THREE.Mesh(new THREE.SphereGeometry(0.011, 6, 6), eyeMat);
    eye.position.set(s * 0.036, 0.162, 0.104);
    headPivot.add(eye);
  }

  // Right Arm (Racket arm — player's right is local -X when facing +Z in RH coords!)
  // Cross(up, forward) = Cross((0,1,0),(0,0,1)) = (+1,0,0) = player's LEFT.
  // So player's RIGHT hand is at local X = -0.225!
  const rightShoulder = new THREE.Group();
  rightShoulder.position.set(-0.225, 0.41, 0);
  torsoPivot.add(rightShoulder);

  const rSleeve = new THREE.Mesh(new THREE.SphereGeometry(0.068, 12, 10), jerseyMat);
  rightShoulder.add(rSleeve);
  rightShoulder.add(createLimb(0.052, 0.044, 0.29, skinMat));

  const rightElbow = new THREE.Group();
  rightElbow.position.set(0, -0.29, 0);
  rightShoulder.add(rightElbow);

  const rElbowJoint = new THREE.Mesh(new THREE.SphereGeometry(0.042, 10, 8), skinMat);
  rightElbow.add(rElbowJoint);
  rightElbow.add(createLimb(0.042, 0.032, 0.26, skinMat));

  // Wristband sits just above the wrist pivot
  const rWristBand = new THREE.Mesh(new THREE.CylinderGeometry(0.036, 0.036, 0.045, 10), accentMat);
  rWristBand.position.y = -0.225;
  rightElbow.add(rWristBand);

  // Dedicated 3-DOF Wrist pivot: palm, fingers, and racket rigidly follow wrist rotation
  const rightHand = new THREE.Group();
  rightHand.position.set(0, -0.26, 0);
  rightElbow.add(rightHand);

  const rWristJoint = new THREE.Mesh(new THREE.SphereGeometry(0.030, 10, 8), skinMat);
  rightHand.add(rWristJoint);

  // Sculpted palm/fist wrapping around the grip
  const rFist = new THREE.Mesh(new THREE.SphereGeometry(0.035, 10, 8), skinMat);
  rFist.position.set(0, -0.022, 0.012);
  rFist.scale.set(0.88, 1.08, 1.12);
  rFist.castShadow = true;
  rightHand.add(rFist);

  // Attach carbon-fiber racket cleanly centered inside the palm grip so wrist
  // flexion, pronation/supination, and radial/ulnar deviation drive the racket directly.
  const racketHolder = new THREE.Group();
  racketHolder.position.set(0, -0.022, 0.012);
  racketHolder.rotation.set(Math.PI * 0.42, 0, 0); // Natural forehand shake-hands grip angle
  const racket = createRacket(colors.primary);
  // Shift handle so palm grasps the middle of the PU overgrip (butt cap extends slightly below fist)
  racket.position.set(0, -0.058, 0);
  racketHolder.add(racket);

  // Anchor at the centre of the racket head (racket local +Y = 0.57 m) for contact alignment
  const racketHeadAnchor = new THREE.Object3D();
  racketHeadAnchor.position.set(0, RACKET_HEAD_LOCAL_Y, 0);
  racket.add(racketHeadAnchor);
  rightHand.add(racketHolder);

  // Left Arm (Non-racket balance arm at local X = +0.225)
  const leftShoulder = new THREE.Group();
  leftShoulder.position.set(0.225, 0.41, 0);
  torsoPivot.add(leftShoulder);

  const lSleeve = new THREE.Mesh(new THREE.SphereGeometry(0.068, 12, 10), jerseyMat);
  leftShoulder.add(lSleeve);
  leftShoulder.add(createLimb(0.052, 0.044, 0.29, skinMat));

  const leftElbow = new THREE.Group();
  leftElbow.position.set(0, -0.29, 0);
  leftShoulder.add(leftElbow);
  leftElbow.add(createLimb(0.042, 0.032, 0.26, skinMat));

  const leftHand = new THREE.Mesh(new THREE.SphereGeometry(0.034, 8, 8), skinMat);
  leftHand.position.y = -0.26;
  leftElbow.add(leftHand);

  // Legs (Right at local X = -0.10, Left at local X = +0.10) with hip, knee, and ankle joints
  function buildLeg(xOffset) {
    const hip = new THREE.Group();
    hip.position.set(xOffset, -0.04, 0);
    pelvis.add(hip);

    const shortsLeg = createLimb(0.082, 0.072, 0.24, shortsMat);
    hip.add(shortsLeg);

    const thighSkin = new THREE.Mesh(new THREE.CylinderGeometry(0.068, 0.054, 0.22, 10), skinMat);
    thighSkin.position.y = -0.32;
    thighSkin.castShadow = true;
    hip.add(thighSkin);

    const knee = new THREE.Group();
    knee.position.set(0, -0.42, 0);
    hip.add(knee);

    const kneeJoint = new THREE.Mesh(new THREE.SphereGeometry(0.052, 10, 8), skinMat);
    knee.add(kneeJoint);
    knee.add(createLimb(0.052, 0.040, 0.30, skinMat));

    // Athletic sock
    const sock = new THREE.Mesh(new THREE.CylinderGeometry(0.042, 0.036, 0.14, 10), sockMat);
    sock.position.y = -0.34;
    knee.add(sock);

    // Ankle + Badminton court shoe
    const ankle = new THREE.Group();
    ankle.position.set(0, -0.42, 0.04);
    const upper = new THREE.Mesh(new THREE.BoxGeometry(0.095, 0.065, 0.215), shoeMat);
    upper.castShadow = true;
    ankle.add(upper);

    const sole = new THREE.Mesh(
      new THREE.BoxGeometry(0.10, 0.022, 0.225),
      new THREE.MeshStandardMaterial({ color: colors.accent, roughness: 0.7 })
    );
    sole.position.y = -0.036;
    ankle.add(sole);

    knee.add(ankle);
    return { hip, knee, ankle };
  }

  const rightLeg = buildLeg(-0.10);
  const leftLeg = buildLeg(0.10);

  scene.add(root);

  // Animation & locomotion state trackers
  let stridePhase = playerId * 1.4;
  let lastX = 0;
  let lastZ = 0;
  let lastVx = 0;
  let lastVz = 0;
  let smoothFwd = 0;
  let smoothSide = 0;
  let smoothSpeed = 0;
  let smoothAccFwd = 0;
  let smoothAccSide = 0;
  let smoothHeadYaw = 0;
  let smoothHeadPitch = 0;
  let hasPrev = false;
  let ikLastT = null;
  let ikLastKey = null;

  /**
   * 4-stage biomechanical swing pose generator with full 3-DOF wrist + forearm pronation/supination
   * and forehand / backhand adaptation.
   *
   * Normalized `swingProg` (p in [0, 1]):
   *   [0.00, 0.24]: Windup / Backswing (torso coils, elbow leads, wrist cocks back)
   *   [0.24, 0.50]: Explosive Whip to Contact (hips/torso unwind, elbow extends, wrist snaps & pronates)
   *   p === 0.50 : Exact Contact Pose (racket head meets shuttle with face_angle applied)
   *   [0.50, 0.78]: Follow-through (deceleration sweep across body, landing/lunge absorption)
   *   [0.78, 1.00]: Recovery to ready guard
   */
  function applySwingPose(shotType, swingProg, faceAngleDeg = 0, isBackhand = false) {
    const p = clamp(swingProg, 0, 1);

    let jumpY = 0;
    let crouch = 0.06;
    let pelvisYaw = 0;
    let pelvisTilt = 0;
    let torsoPitch = 0.10;
    let torsoYaw = 0;
    let torsoRoll = 0;

    // Right arm (shoulder 3-DOF, elbow flexion + forearm pronation Y, wrist 3-DOF)
    let rsX = -0.58, rsY = 0, rsZ = 0.22;
    let reX = -0.82, reY = 0;
    let rwX = -0.08, rwY = 0, rwZ = 0;

    // Left balance arm
    let lsX = -0.45, lsY = 0, lsZ = -0.22;
    let leX = -0.68;

    // Legs (null means defer to base/generic swing legs)
    let legR = null;
    let legL = null;

    // Helper phase curves (with explicit post-hit stun / follow-through hold in [0.63, 0.84])
    const prep = easeInOutQuad(p / 0.24);                   // 0 -> 1 over [0.00, 0.24] windup
    const accel = easeInCubic((p - 0.24) / 0.26);           // 0 -> 1 over [0.24, 0.50] whip to contact
    const whip = easeInCubic((p - 0.34) / 0.16);            // late wrist/forearm snap [0.34, 0.50]
    const follow = easeOutCubic((p - 0.50) / 0.15);         // 0 -> 1 over [0.50, 0.65] follow-through sweep
    const holdPhase = clamp((p - 0.65) / 0.19, 0, 1);       // 0 -> 1 over [0.65, 0.84] hard-lock stun hold
    const rec = easeInOutQuad((p - 0.84) / 0.16);           // 0 -> 1 over [0.84, 1.00] push-off recovery
    // Subtle physical impact recoil & weight-settle tremor during the hard-lock stun hold
    const holdSettle = Math.sin(holdPhase * Math.PI);
    const impactRecoil = p >= 0.50 && p <= 0.60 ? Math.sin(((p - 0.50) / 0.10) * Math.PI) : 0;

    if (shotType === 'SMASH' && !isBackhand) {
      // Jump smash: coiled trophy pose -> explosive scissor-kick overhead whip -> contact high -> follow-through & cushioned landing
      if (p < 0.24) {
        jumpY = easeOutCubic(p / 0.24) * 0.26;
        crouch = (1 - prep) * 0.16;
        pelvisYaw = -0.35 * prep;
        torsoYaw = -0.58 * prep;       // right shoulder pulled back
        torsoPitch = -0.22 * prep;     // chest opens upward
        torsoRoll = 0.14 * prep;
        rsX = lerp(-0.58, -2.55, prep);
        rsY = lerp(0, -0.30, prep);
        rsZ = lerp(0.22, -0.42, prep);
        reX = lerp(-0.82, -1.75, prep); // deep back-scratch load
        reY = lerp(0, -0.55, prep);     // forearm supinated (edge-on)
        rwX = lerp(-0.08, -0.58, prep); // wrist cocked back
        rwY = lerp(0, -0.28, prep);
        rwZ = lerp(0, -0.22, prep);     // radial deviation
        lsX = lerp(-0.45, -1.75, prep); // non-racket arm aims up at shuttle
        lsZ = lerp(-0.22, 0.18, prep);
        leX = lerp(-0.68, -0.25, prep);
      } else if (p < 0.50) {
        jumpY = 0.26 + Math.sin(accel * Math.PI * 0.5) * 0.20;
        crouch = 0;
        pelvisYaw = lerp(-0.35, 0.20, accel);
        torsoYaw = lerp(-0.58, 0.18, accel);   // right shoulder drives forward
        torsoPitch = lerp(-0.22, 0.16, accel);
        torsoRoll = lerp(0.14, -0.14, accel);
        rsX = lerp(-2.55, -2.18, accel);       // high overhead contact!
        rsY = lerp(-0.30, 0.15, accel);
        rsZ = lerp(-0.42, -0.05, accel);
        reX = lerp(-1.75, -0.16, accel);       // arm extends high at impact
        reY = lerp(-0.55, 0.65, whip);         // explosive forearm pronation!
        rwX = lerp(-0.58, 0.42, whip);         // wrist snap downward through shuttle!
        rwY = lerp(-0.28, 0.35, whip);
        rwZ = lerp(-0.22, 0.18, whip);         // ulnar deviation whip
        lsX = lerp(-1.75, 0.15, accel);        // left arm pulls down to accelerate torso
        lsZ = lerp(0.18, -0.25, accel);
        leX = lerp(-0.25, -0.95, accel);
      } else if (p < 0.84) {
        // Follow-through sweep (0.50..0.65) -> Hard-lock landing absorption & stun hold (0.65..0.84)
        jumpY = Math.max(0, 0.46 * Math.cos(follow * Math.PI * 0.5));
        crouch = smoothstep(0.55, 1.0, follow) * 0.26 + holdSettle * 0.06; // deep landing knee absorption + weight settle
        pelvisYaw = lerp(0.20, 0.38, follow);
        torsoYaw = lerp(0.18, 0.54, follow) + holdSettle * 0.04;
        torsoPitch = lerp(0.16, 0.38, follow) + holdSettle * 0.06;
        torsoRoll = lerp(-0.14, -0.08, follow);
        rsX = lerp(-2.18, -0.48, follow) - impactRecoil * 0.08; // sweeps down across left hip & holds
        rsY = lerp(0.15, 0.25, follow);
        rsZ = lerp(-0.05, 0.54, follow);
        reX = lerp(-0.16, -0.70, follow);
        reY = lerp(0.65, 0.35, follow);
        rwX = lerp(0.42, 0.58, follow) - impactRecoil * 0.14;
        rwY = lerp(0.35, 0.15, follow);
        rwZ = lerp(0.18, 0.12, follow);
        lsX = lerp(0.15, 0.32, follow);
        lsZ = lerp(-0.25, -0.18, follow);
        leX = lerp(-0.95, -0.82, follow);
      } else {
        jumpY = 0;
        crouch = lerp(0.26, 0.06, rec);
        pelvisYaw = lerp(0.38, 0, rec);
        torsoYaw = lerp(0.54, 0, rec);
        torsoPitch = lerp(0.38, 0.12, rec);
        torsoRoll = lerp(-0.08, 0, rec);
        rsX = lerp(-0.48, -0.58, rec);
        rsY = lerp(0.25, 0, rec);
        rsZ = lerp(0.52, 0.22, rec);
        reX = lerp(-0.68, -0.82, rec);
        reY = lerp(0.35, 0, rec);
        rwX = lerp(0.58, -0.08, rec);
        rwY = lerp(0.15, 0, rec);
        rwZ = lerp(0.12, 0, rec);
        lsX = lerp(0.28, -0.45, rec);
        lsZ = lerp(-0.18, -0.22, rec);
        leX = lerp(-0.82, -0.68, rec);
      }
      // Mid-air scissor kick legs
      if (jumpY > 0.04) {
        const air = clamp(jumpY / 0.38, 0, 1);
        const scissor = p < 0.42 ? -1 : 1; // legs switch mid-air!
        legR = {
          hipX: (scissor < 0 ? 0.38 : -0.48) * air,
          hipY: 0,
          hipZ: -0.12 * air,
          kneeX: 0.78 * air,
          ankleX: 0.35 * air,
        };
        legL = {
          hipX: (scissor < 0 ? -0.42 : 0.44) * air,
          hipY: 0,
          hipZ: 0.12 * air,
          kneeX: 0.68 * air,
          ankleX: 0.30 * air,
        };
      }
    } else if ((shotType === 'CLEAR' || shotType === 'DROP' || shotType === 'SMASH') && !isBackhand) {
      // Forehand overhead CLEAR / DROP
      const isDrop = shotType === 'DROP';
      const peakJump = isDrop ? 0.07 : 0.16;
      if (p < 0.24) {
        jumpY = prep * peakJump * 0.65;
        crouch = (1 - prep) * 0.10;
        pelvisYaw = -0.28 * prep;
        torsoYaw = -0.50 * prep;
        torsoPitch = -0.15 * prep;
        torsoRoll = 0.10 * prep;
        rsX = lerp(-0.58, -2.42, prep);
        rsY = lerp(0, -0.24, prep);
        rsZ = lerp(0.22, -0.35, prep);
        reX = lerp(-0.82, -1.55, prep);
        reY = lerp(0, -0.48, prep);
        rwX = lerp(-0.08, -0.48, prep);
        rwY = lerp(0, -0.22, prep);
        rwZ = lerp(0, -0.18, prep);
        lsX = lerp(-0.45, -1.45, prep);
        lsZ = lerp(-0.22, 0.12, prep);
        leX = lerp(-0.68, -0.30, prep);
      } else if (p < 0.50) {
        jumpY = peakJump * (0.65 + 0.35 * Math.sin(accel * Math.PI * 0.5));
        pelvisYaw = lerp(-0.28, 0.16, accel);
        torsoYaw = lerp(-0.50, 0.14, accel);
        torsoPitch = lerp(-0.15, isDrop ? 0.14 : 0.08, accel);
        torsoRoll = lerp(0.10, -0.10, accel);
        rsX = lerp(-2.42, -2.22, accel);
        rsY = lerp(-0.24, 0.12, accel);
        rsZ = lerp(-0.35, -0.04, accel);
        reX = lerp(-1.55, -0.18, accel);
        reY = lerp(-0.48, isDrop ? 0.32 : 0.55, whip);
        rwX = lerp(-0.48, isDrop ? 0.16 : 0.32, whip);
        rwY = lerp(-0.22, isDrop ? 0.28 : 0.30, whip); // slice pronation on drop
        rwZ = lerp(-0.18, isDrop ? 0.20 : 0.14, whip);
        lsX = lerp(-1.45, 0.05, accel);
        lsZ = lerp(0.12, -0.24, accel);
        leX = lerp(-0.30, -0.82, accel);
      } else if (p < 0.84) {
        jumpY = Math.max(0, peakJump * Math.cos(follow * Math.PI * 0.5));
        crouch = smoothstep(0.45, 1.0, follow) * 0.16 + holdSettle * 0.04; // post-hit stun weight settle
        pelvisYaw = lerp(0.16, 0.30, follow);
        torsoYaw = lerp(0.14, 0.42, follow) + holdSettle * 0.03;
        torsoPitch = lerp(isDrop ? 0.14 : 0.08, 0.24, follow) + holdSettle * 0.04;
        torsoRoll = lerp(-0.10, -0.05, follow);
        rsX = lerp(-2.22, -0.66, follow) - impactRecoil * 0.06;
        rsY = lerp(0.12, 0.18, follow);
        rsZ = lerp(-0.04, 0.46, follow);
        reX = lerp(-0.18, -0.72, follow);
        reY = lerp(isDrop ? 0.32 : 0.55, 0.22, follow);
        rwX = lerp(isDrop ? 0.16 : 0.32, 0.32, follow) - impactRecoil * 0.10;
        rwY = lerp(0.28, 0.10, follow);
        rwZ = lerp(0.16, 0.08, follow);
        lsX = lerp(0.05, 0.14, follow);
        leX = lerp(-0.82, -0.75, follow);
      } else {
        jumpY = 0;
        crouch = lerp(0.16, 0.06, rec);
        pelvisYaw = lerp(0.30, 0, rec);
        torsoYaw = lerp(0.42, 0, rec);
        torsoPitch = lerp(0.24, 0.12, rec);
        torsoRoll = lerp(-0.05, 0, rec);
        rsX = lerp(-0.66, -0.58, rec);
        rsY = lerp(0.18, 0, rec);
        rsZ = lerp(0.46, 0.22, rec);
        reX = lerp(-0.72, -0.82, rec);
        reY = lerp(0.22, 0, rec);
        rwX = lerp(0.30, -0.08, rec);
        rwY = lerp(0.10, 0, rec);
        rwZ = lerp(0.08, 0, rec);
        lsX = lerp(0.12, -0.45, rec);
        leX = lerp(-0.75, -0.68, rec);
      }
    } else if ((shotType === 'SMASH' || shotType === 'CLEAR' || shotType === 'DROP') && isBackhand) {
      // Overhead / High Backhand (反手高远/反手吊/反手劈杀):
      // Torso turns right-shoulder forward, elbow leads high across chest, explosive forearm supination & wrist flick!
      if (p < 0.24) {
        crouch = 0.08 + prep * 0.06;
        pelvisYaw = 0.32 * prep;
        torsoYaw = 0.56 * prep;        // right shoulder turns toward left side
        torsoPitch = 0.14 * prep;
        torsoRoll = -0.10 * prep;
        rsX = lerp(-0.58, -1.65, prep);
        rsY = lerp(0, 0.32, prep);
        rsZ = lerp(0.22, 0.68, prep);  // arm tucked across chest
        reX = lerp(-0.82, -1.55, prep);
        reY = lerp(0, 0.72, prep);     // pronated windup ready to supinate
        rwX = lerp(-0.08, 0.42, prep); // wrist flexed inward
        rwY = lerp(0, 0.45, prep);
        rwZ = lerp(0, 0.24, prep);
        lsX = lerp(-0.45, 0.25, prep);
        lsZ = lerp(-0.22, -0.42, prep);
      } else if (p < 0.50) {
        crouch = lerp(0.14, 0.04, accel);
        pelvisYaw = lerp(0.32, 0.10, accel);
        torsoYaw = lerp(0.56, 0.12, accel);
        torsoPitch = lerp(0.14, 0.08, accel);
        torsoRoll = lerp(-0.10, 0.12, accel);
        rsX = lerp(-1.65, -2.10, accel);
        rsY = lerp(0.32, -0.18, accel);
        rsZ = lerp(0.68, 0.12, accel);
        reX = lerp(-1.55, -0.22, accel);
        reY = lerp(0.72, -0.78, whip); // explosive backhand supination!
        rwX = lerp(0.42, -0.32, whip); // backhand wrist snap outward!
        rwY = lerp(0.45, -0.42, whip);
        rwZ = lerp(0.24, -0.22, whip);
        lsX = lerp(0.25, 0.35, accel);
        lsZ = lerp(-0.42, -0.35, accel);
      } else if (p < 0.84) {
        crouch = lerp(0.04, 0.15, follow) + holdSettle * 0.04;
        pelvisYaw = lerp(0.10, -0.10, follow);
        torsoYaw = lerp(0.12, -0.18, follow);
        torsoPitch = lerp(0.08, 0.20, follow) + holdSettle * 0.04;
        torsoRoll = lerp(0.12, 0.06, follow);
        rsX = lerp(-2.10, -1.35, follow);
        rsY = lerp(-0.18, -0.22, follow);
        rsZ = lerp(0.12, -0.32, follow);
        reX = lerp(-0.22, -0.58, follow);
        reY = lerp(-0.78, -0.35, follow);
        rwX = lerp(-0.32, -0.18, follow) + impactRecoil * 0.10;
        rwY = lerp(-0.42, -0.15, follow);
        rwZ = lerp(-0.22, -0.08, follow);
        lsX = lerp(0.35, -0.15, follow);
      } else {
        crouch = lerp(0.15, 0.06, rec);
        pelvisYaw = lerp(-0.10, 0, rec);
        torsoYaw = lerp(-0.18, 0, rec);
        torsoPitch = lerp(0.16, 0.12, rec);
        torsoRoll = lerp(0.06, 0, rec);
        rsX = lerp(-1.35, -0.58, rec);
        rsY = lerp(-0.22, 0, rec);
        rsZ = lerp(-0.32, 0.22, rec);
        reX = lerp(-0.58, -0.82, rec);
        reY = lerp(-0.35, 0, rec);
        rwX = lerp(-0.18, -0.08, rec);
        rwY = lerp(-0.15, 0, rec);
        rwZ = lerp(-0.08, 0, rec);
        lsX = lerp(-0.15, -0.45, rec);
        lsZ = lerp(-0.35, -0.22, rec);
      }
    } else if (shotType === 'NET' || shotType === 'LOB') {
      // Forward deep lunge (正手/反手网前搓球与挑球):
      // Right leg lunges deep forward with heel plant, left leg trails behind, wrist executes delicate lift/flick.
      const isLob = shotType === 'LOB';
      const lungeEnv = p < 0.50
        ? easeOutCubic(p / 0.50)
        : p < 0.84
          ? 1.0 + holdSettle * 0.06 // hold deep lunge at bottom during post-hit stun before push-off
          : lerp(1.0, 0, rec);
      crouch = 0.06 + lungeEnv * 0.28;
      pelvisTilt = (isBackhand ? -0.06 : 0.06) * lungeEnv;
      pelvisYaw = (isBackhand ? 0.22 : -0.16) * lungeEnv;
      torsoPitch = 0.14 + lungeEnv * 0.28;
      torsoYaw = (isBackhand ? 0.34 : -0.22) * lungeEnv;
      torsoRoll = (isBackhand ? -0.10 : 0.10) * lungeEnv;

      if (p < 0.24) {
        rsX = lerp(-0.58, isBackhand ? -0.95 : -0.78, prep);
        rsZ = lerp(0.22, isBackhand ? 0.52 : -0.22, prep);
        reX = lerp(-0.82, isLob ? -0.92 : -0.65, prep);
        reY = lerp(0, isBackhand ? 0.65 : -0.45, prep);
        rwX = lerp(-0.08, isLob ? -0.52 : -0.24, prep); // wrist laid back under shuttle
        rwY = lerp(0, isBackhand ? 0.45 : -0.28, prep);
        rwZ = lerp(0, isBackhand ? 0.18 : -0.18, prep);
        lsX = lerp(-0.45, 0.48, prep);
        lsZ = lerp(-0.22, -0.28, prep);
        leX = lerp(-0.68, -0.35, prep);
      } else if (p < 0.50) {
        rsX = lerp(isBackhand ? -0.95 : -0.78, -1.35, accel);
        rsZ = lerp(isBackhand ? 0.52 : -0.22, isBackhand ? 0.18 : 0.06, accel);
        reX = lerp(isLob ? -0.92 : -0.65, -0.20, accel);
        reY = lerp(isBackhand ? 0.65 : -0.45, isBackhand ? -0.45 : 0.32, whip);
        rwX = lerp(isLob ? -0.52 : -0.24, isLob ? 0.30 : -0.06, whip); // crisp upward flick for LOB, soft cushion for NET
        rwY = lerp(isBackhand ? 0.45 : -0.28, isBackhand ? -0.35 : 0.22, whip);
        rwZ = lerp(isBackhand ? 0.18 : -0.18, isBackhand ? -0.12 : 0.14, whip);
        lsX = 0.48 + accel * 0.14;
        lsZ = -0.28;
        leX = -0.35;
      } else if (p < 0.84) {
        rsX = lerp(-1.35, isLob ? -1.68 : -1.25, follow);
        rsZ = lerp(isBackhand ? 0.18 : 0.06, isBackhand ? -0.10 : 0.25, follow);
        reX = lerp(-0.20, isLob ? -0.42 : -0.38, follow);
        reY = lerp(isBackhand ? -0.45 : 0.32, isBackhand ? -0.20 : 0.15, follow);
        rwX = lerp(isLob ? 0.30 : -0.06, isLob ? 0.42 : -0.02, follow) - impactRecoil * 0.08;
        rwY = lerp(isBackhand ? -0.35 : 0.22, 0, follow);
        rwZ = lerp(isBackhand ? -0.12 : 0.14, 0, follow);
        lsX = lerp(0.62, 0.32, follow);
        leX = lerp(-0.35, -0.55, follow);
      } else {
        rsX = lerp(isLob ? -1.68 : -1.25, -0.58, rec);
        rsZ = lerp(isBackhand ? -0.10 : 0.25, 0.22, rec);
        reX = lerp(-0.40, -0.82, rec);
        reY = lerp(isBackhand ? -0.20 : 0.15, 0, rec);
        rwX = lerp(isLob ? 0.42 : -0.02, -0.08, rec);
        lsX = lerp(0.32, -0.45, rec);
        lsZ = lerp(-0.28, -0.22, rec);
        leX = lerp(-0.55, -0.68, rec);
      }

      // Authentic right-leg badminton lunge with heel-plant & trailing back foot
      legR = {
        hipX: -0.88 * lungeEnv,
        hipY: -0.12 * lungeEnv,
        hipZ: -0.10 * lungeEnv,
        kneeX: 0.20 + 0.78 * lungeEnv,
        ankleX: -0.22 * lungeEnv, // heel-plant dorsiflexion
      };
      legL = {
        hipX: 0.56 * lungeEnv,
        hipY: 0.20 * lungeEnv,
        hipZ: 0.14 * lungeEnv,
        kneeX: 0.20 + 0.16 * lungeEnv,
        ankleX: 0.38 * lungeEnv,  // trailing toe drag
      };
    } else if (shotType === 'DRIVE') {
      // Compact explosive flat sidearm whip (正手/反手平抽)
      const dir = isBackhand ? -1 : 1; // +1 forehand (right->left), -1 backhand (left->right)
      crouch = 0.14;
      torsoPitch = 0.18;
      if (p < 0.24) {
        pelvisYaw = -0.22 * dir * prep;
        torsoYaw = -0.46 * dir * prep;
        torsoRoll = 0.12 * dir * prep;
        rsX = lerp(-0.58, -1.28, prep);
        rsY = lerp(0, -0.20 * dir, prep);
        rsZ = lerp(0.22, isBackhand ? 0.65 : -0.88, prep);
        reX = lerp(-0.82, -1.08, prep);
        reY = lerp(0, -0.58 * dir, prep);
        rwX = lerp(-0.08, -0.42 * dir, prep);
        rwY = lerp(0, -0.35 * dir, prep);
        rwZ = lerp(0, -0.25 * dir, prep);
        lsX = lerp(-0.45, -0.35, prep);
        lsZ = lerp(-0.22, -0.32, prep);
      } else if (p < 0.50) {
        pelvisYaw = lerp(-0.22 * dir, 0.18 * dir, accel);
        torsoYaw = lerp(-0.46 * dir, 0.24 * dir, accel);
        torsoRoll = lerp(0.12 * dir, -0.10 * dir, accel);
        rsX = -1.28;
        rsY = lerp(-0.20 * dir, 0.15 * dir, accel);
        rsZ = lerp(isBackhand ? 0.65 : -0.88, isBackhand ? 0.05 : 0.12, accel);
        reX = lerp(-1.08, -0.24, accel);
        reY = lerp(-0.58 * dir, 0.62 * dir, whip); // fast forearm twist!
        rwX = lerp(-0.42 * dir, 0.34 * dir, whip); // rapid wrist whip!
        rwY = lerp(-0.35 * dir, 0.38 * dir, whip);
        rwZ = lerp(-0.25 * dir, 0.22 * dir, whip);
        lsX = lerp(-0.35, 0.22, accel);
      } else if (p < 0.84) {
        crouch = 0.16 + holdSettle * 0.04;
        pelvisYaw = lerp(0.18 * dir, 0.28 * dir, follow);
        torsoYaw = lerp(0.24 * dir, 0.46 * dir, follow);
        torsoRoll = lerp(-0.10 * dir, -0.04 * dir, follow);
        rsX = lerp(-1.28, -0.95, follow);
        rsZ = lerp(isBackhand ? 0.05 : 0.12, isBackhand ? -0.42 : 0.58, follow);
        reX = lerp(-0.24, -0.72, follow);
        reY = lerp(0.62 * dir, 0.24 * dir, follow);
        rwX = lerp(0.34 * dir, 0.22 * dir, follow) - impactRecoil * 0.10 * dir;
        rwY = lerp(0.38 * dir, 0.10 * dir, follow);
        rwZ = lerp(0.22 * dir, 0.06 * dir, follow);
        lsX = lerp(0.22, -0.10, follow);
      } else {
        pelvisYaw = lerp(0.28 * dir, 0, rec);
        torsoYaw = lerp(0.46 * dir, 0, rec);
        torsoRoll = lerp(-0.04 * dir, 0, rec);
        rsX = lerp(-0.95, -0.58, rec);
        rsZ = lerp(isBackhand ? -0.42 : 0.58, 0.22, rec);
        reX = lerp(-0.72, -0.82, rec);
        reY = lerp(0.24 * dir, 0, rec);
        rwX = lerp(0.22 * dir, -0.08, rec);
        rwY = lerp(0.10 * dir, 0, rec);
        rwZ = lerp(0.06 * dir, 0, rec);
        lsX = lerp(-0.10, -0.45, rec);
        lsZ = lerp(-0.32, -0.22, rec);
      }
      // Low wide athletic base for flat drives
      legR = { hipX: -0.18, hipY: -0.10, hipZ: -0.18, kneeX: 0.44, ankleX: -0.06 };
      legL = { hipX: 0.16, hipY: 0.10, hipZ: 0.18, kneeX: 0.42, ankleX: 0.06 };
    } else if (shotType === 'SERVE_SHORT') {
      // Classic modern backhand thumb-up short serve: compact, controlled wrist push-flick
      crouch = 0.10;
      torsoPitch = 0.20;
      torsoYaw = 0.14;
      if (p < 0.24) {
        rsX = lerp(-0.58, -0.45, prep);
        rsZ = lerp(0.22, 0.46, prep);
        reX = lerp(-0.82, -1.18, prep);
        reY = lerp(0, 0.45, prep);       // thumb-up backhand serve grip
        rwX = lerp(-0.08, -0.28, prep);  // compact cock back
        rwY = lerp(0, 0.35, prep);
        lsX = -0.88;
        lsZ = -0.14;
        leX = -0.78;
      } else if (p < 0.50) {
        rsX = lerp(-0.45, -0.88, accel);
        rsZ = lerp(0.46, 0.24, accel);
        reX = lerp(-1.18, -0.62, accel);
        reY = lerp(0.45, 0.10, whip);
        rwX = lerp(-0.28, 0.24, whip);   // crisp short wrist push
        rwY = lerp(0.35, 0.08, whip);
        lsX = lerp(-0.88, -0.68, accel);
        leX = lerp(-0.78, -0.62, accel);
      } else if (p < 0.84) {
        rsX = lerp(-0.88, -0.75, follow);
        rsZ = lerp(0.24, 0.20, follow);
        reX = lerp(-0.62, -0.74, follow);
        reY = lerp(0.10, 0, follow);
        rwX = lerp(0.24, 0.08, follow);
        rwY = lerp(0.08, 0, follow);
        lsX = lerp(-0.68, -0.52, follow);
      } else {
        rsX = lerp(-0.75, -0.58, rec);
        rsZ = lerp(0.20, 0.22, rec);
        reX = lerp(-0.74, -0.82, rec);
        rwX = lerp(0.08, -0.08, rec);
        lsX = lerp(-0.52, -0.45, rec);
        lsZ = lerp(-0.14, -0.22, rec);
        leX = lerp(-0.62, -0.68, rec);
      }
      legR = { hipX: -0.22, hipY: -0.08, hipZ: -0.08, kneeX: 0.36, ankleX: -0.05 };
      legL = { hipX: 0.22, hipY: 0.12, hipZ: 0.10, kneeX: 0.32, ankleX: 0.08 };
    } else if (shotType === 'SERVE_LONG') {
      // Forehand sweeping high serve: sideways coil -> underarm whip -> high follow-through
      crouch = 0.08;
      if (p < 0.24) {
        pelvisYaw = -0.32 * prep;
        torsoYaw = -0.48 * prep;
        torsoPitch = 0.16;
        rsX = lerp(-0.58, 0.58, prep);   // arm drawn back behind hip
        rsZ = lerp(0.22, -0.18, prep);
        reX = lerp(-0.82, -0.32, prep);
        reY = lerp(0, -0.35, prep);
        rwX = lerp(-0.08, -0.52, prep);  // wrist cocked back
        lsX = -0.85;
        leX = -0.65;
      } else if (p < 0.50) {
        pelvisYaw = lerp(-0.32, 0.15, accel);
        torsoYaw = lerp(-0.48, 0.22, accel);
        torsoPitch = lerp(0.16, 0.10, accel);
        rsX = lerp(0.58, -1.10, accel);
        rsZ = lerp(-0.18, 0.18, accel);
        reX = lerp(-0.32, -0.22, accel);
        reY = lerp(-0.35, 0.45, whip);
        rwX = lerp(-0.52, 0.38, whip);   // upward underarm wrist whip!
        rwY = lerp(0, 0.28, whip);
        lsX = lerp(-0.85, -0.30, accel);
      } else if (p < 0.84) {
        pelvisYaw = lerp(0.15, 0.28, follow);
        torsoYaw = lerp(0.22, 0.42, follow);
        torsoPitch = lerp(0.10, 0.12, follow);
        rsX = lerp(-1.10, -1.78, follow);
        rsZ = lerp(0.18, 0.48, follow);
        reX = lerp(-0.22, -0.75, follow);
        reY = lerp(0.45, 0.20, follow);
        rwX = lerp(0.38, 0.25, follow);
        rwY = lerp(0.28, 0.08, follow);
        lsX = lerp(-0.30, -0.38, follow);
      } else {
        pelvisYaw = lerp(0.28, 0, rec);
        torsoYaw = lerp(0.42, 0, rec);
        rsX = lerp(-1.78, -0.58, rec);
        rsZ = lerp(0.48, 0.22, rec);
        reX = lerp(-0.75, -0.82, rec);
        reY = lerp(0.20, 0, rec);
        rwX = lerp(0.25, -0.08, rec);
        rwY = lerp(0.08, 0, rec);
        lsX = lerp(-0.38, -0.45, rec);
        leX = lerp(-0.65, -0.68, rec);
      }
      legR = { hipX: 0.24, hipY: -0.15, hipZ: -0.10, kneeX: 0.34, ankleX: 0.08 };
      legL = { hipX: -0.24, hipY: 0.08, hipZ: 0.10, kneeX: 0.36, ankleX: -0.06 };
    } else {
      // Generic crisp swing
      const s = Math.sin(p * Math.PI);
      rsX = -0.6 - s * 1.4;
      reX = -0.7 + s * 0.4;
      reY = s * 0.35;
      rwX = -0.2 + s * 0.45;
      torsoYaw = -0.35 + s * 0.70;
    }

    // Racket face pitch: +deg = open/laid back (higher arc), -deg = closed/forward press
    // Neutral 0 deg leaves rwX untouched so legacy replays match cleanly.
    const faceDeg = clampFaceAngleDeg(faceAngleDeg);
    if (faceDeg !== 0) {
      // Concentrate face_angle presentation smoothly around the contact window
      const faceEnv = 1 - smoothstep(0.55, 0.92, p);
      rwX += -THREE.MathUtils.degToRad(faceDeg) * RACKET_FACE_VISUAL_GAIN * faceEnv;
    }

    return {
      jumpY,
      crouch,
      pelvisYaw,
      pelvisTilt,
      torsoPitch,
      torsoYaw,
      torsoRoll,
      rsX,
      rsY,
      rsZ,
      reX,
      reY,
      rwX,
      rwY,
      rwZ,
      lsX,
      lsY,
      lsZ,
      leX,
      legR,
      legL,
    };
  }

  // Contact alignment IK: anatomically constrained CCD that positions shoulder & elbow first
  // and blends wrist gently within realistic human joint limits, then aligns the string bed
  // via wrist pronation/supination so the racket cleanly rotates with the wrist.
  const CCD_CONFIG = [
    { joint: rightShoulder, gain: 1.0, kind: 'shoulder' },
    { joint: rightElbow, gain: 0.80, kind: 'elbow' },
    { joint: rightHand, gain: 0.38, kind: 'wrist' },
  ];
  const _ccdTarget = new THREE.Vector3();
  const _ccdEffective = new THREE.Vector3();
  const _ccdHead = new THREE.Vector3();
  const _ccdPivot = new THREE.Vector3();
  const _ccdEnd = new THREE.Vector3();
  const _ccdV1 = new THREE.Vector3();
  const _ccdV2 = new THREE.Vector3();
  const _ccdQ = new THREE.Quaternion();
  const _ccdIdentityQ = new THREE.Quaternion();
  const _ccdParentQ = new THREE.Quaternion();
  const _ccdInvParentQ = new THREE.Quaternion();
  const _ccdLocalDelta = new THREE.Quaternion();
  const _ccdEuler = new THREE.Euler(0, 0, 0, 'XYZ');
  const _faceShotDir = new THREE.Vector3();
  const _faceNormalWorld = new THREE.Vector3();
  const _shaftAxisWorld = new THREE.Vector3();
  const _faceProjN = new THREE.Vector3();
  const _faceProjD = new THREE.Vector3();
  const _faceCross = new THREE.Vector3();
  const _racketWorldQ = new THREE.Quaternion();
  const _footPt = new THREE.Vector3();
  const FOOT_GROUND_CLEARANCE = 0.002;
  const LEG_SEG_LEN = 0.42;
  const SOLE_CORNERS = [
    new THREE.Vector3(-0.05, -0.047, -0.1125),
    new THREE.Vector3(0.05, -0.047, -0.1125),
    new THREE.Vector3(-0.05, -0.047, 0.1125),
    new THREE.Vector3(0.05, -0.047, 0.1125),
  ];

  // Warm-start buffer: CCD is solved on the previous frame's branch first so the
  // elbow/shoulder never flip between equivalent solutions mid-swing.
  const _ikWarmQuats = CCD_CONFIG.map(() => new THREE.Quaternion());
  let _ikWarmValid = false;

  function clampJointAnatomy(joint, kind) {
    _ccdEuler.setFromQuaternion(joint.quaternion, 'XYZ');
    if (kind === 'elbow') {
      // Human elbow only flexes forward (reX <= 0) and pronates/supinates along Y
      _ccdEuler.x = clamp(_ccdEuler.x, -2.40, -0.06);
      _ccdEuler.y = clamp(_ccdEuler.y, -1.45, 1.45);
      _ccdEuler.z = 0;
      joint.quaternion.setFromEuler(_ccdEuler);
    } else if (kind === 'wrist') {
      // Realistic human wrist flexion/extension, twist, and radial/ulnar deviation
      _ccdEuler.x = clamp(_ccdEuler.x, -1.25, 1.25);
      _ccdEuler.y = clamp(_ccdEuler.y, -1.15, 1.15);
      _ccdEuler.z = clamp(_ccdEuler.z, -0.82, 0.82);
      joint.quaternion.setFromEuler(_ccdEuler);
    }
  }

  function aimRacketAt(targetWorld, weight, warm, coldArm, shotDirWorld, faceAlignWeight, faceAngleDeg) {
    const w = clamp(weight, 0, 1);
    if (w <= 0.001) return;
    root.updateMatrixWorld(true);

    // Blend in position space: effective IK target slides smoothly from canned pose to swing target
    racketHeadAnchor.getWorldPosition(_ccdHead);
    _ccdEffective.copy(_ccdHead).lerp(targetWorld, w);
    if (w >= 0.999) _ccdEffective.copy(targetWorld);

    const useWarm = warm && _ikWarmValid;
    if (useWarm) {
      for (let j = 0; j < CCD_CONFIG.length; j++) {
        CCD_CONFIG[j].joint.quaternion.copy(_ikWarmQuats[j]);
      }
    } else if (coldArm && w >= 0.5) {
      rightShoulder.rotation.set(coldArm.rsX, coldArm.rsY, coldArm.rsZ);
      rightElbow.rotation.set(coldArm.reX, coldArm.reY, 0);
      rightHand.rotation.set(coldArm.rwX, coldArm.rwY, coldArm.rwZ);
    }
    root.updateMatrixWorld(true);

    // Solve anatomically-constrained damped CCD (wrist -> elbow -> shoulder order with shoulder/elbow priority)
    const order = [2, 1, 0];
    for (let iter = 0; iter < 12; iter++) {
      for (let k = 0; k < order.length; k++) {
        const cfg = CCD_CONFIG[order[k]];
        const joint = cfg.joint;
        joint.getWorldPosition(_ccdPivot);
        racketHeadAnchor.getWorldPosition(_ccdEnd);
        _ccdV1.subVectors(_ccdEnd, _ccdPivot);
        _ccdV2.subVectors(_ccdEffective, _ccdPivot);
        const l1 = _ccdV1.length();
        const l2 = _ccdV2.length();
        if (l1 < 1e-4 || l2 < 1e-4) continue;
        _ccdV1.multiplyScalar(1 / l1);
        _ccdV2.multiplyScalar(1 / l2);
        _ccdQ.setFromUnitVectors(_ccdV1, _ccdV2);
        if (cfg.gain < 0.999) {
          _ccdQ.slerp(_ccdIdentityQ, 1 - cfg.gain);
        }
        joint.parent.getWorldQuaternion(_ccdParentQ);
        _ccdInvParentQ.copy(_ccdParentQ).invert();
        _ccdLocalDelta.copy(_ccdInvParentQ).multiply(_ccdQ).multiply(_ccdParentQ);
        joint.quaternion.premultiply(_ccdLocalDelta);
        clampJointAnatomy(joint, cfg.kind);
        joint.updateWorldMatrix(false, true);
      }
    }

    // String-bed face alignment via wrist pronation/supination near contact:
    // Gently twist the wrist around the shaft axis so the string bed (not the frame edge)
    // meets the shuttle along the shot velocity direction.
    if (shotDirWorld && faceAlignWeight > 0.01) {
      racket.getWorldQuaternion(_racketWorldQ);
      _shaftAxisWorld.set(0, 1, 0).applyQuaternion(_racketWorldQ).normalize();
      _faceNormalWorld.set(0, 0, 1).applyQuaternion(_racketWorldQ).normalize();
      _faceShotDir.copy(shotDirWorld).normalize();

      // Project both the string-bed normal and desired shot direction onto the plane perpendicular to the shaft
      _faceProjN.copy(_faceNormalWorld).addScaledVector(_shaftAxisWorld, -_faceNormalWorld.dot(_shaftAxisWorld));
      _faceProjD.copy(_faceShotDir).addScaledVector(_shaftAxisWorld, -_faceShotDir.dot(_shaftAxisWorld));

      if (_faceProjN.lengthSq() > 1e-4 && _faceProjD.lengthSq() > 1e-4) {
        _faceProjN.normalize();
        _faceProjD.normalize();
        // Either +Z or -Z side of the double-sided string bed can strike cleanly (pick nearest side)
        if (_faceProjN.dot(_faceProjD) < 0) {
          _faceProjN.negate();
        }
        const dotVal = clamp(_faceProjN.dot(_faceProjD), -1, 1);
        _faceCross.crossVectors(_faceProjN, _faceProjD);
        let twistAngle = Math.acos(dotVal) * (_faceCross.dot(_shaftAxisWorld) >= 0 ? 1 : -1);
        // Apply slight face_angle pitch cue without fighting the string-bed plane
        const faceBias = clampFaceAngleDeg(faceAngleDeg) * 0.002;
        twistAngle = clamp(twistAngle * faceAlignWeight + faceBias, -0.75, 0.75);

        _ccdQ.setFromAxisAngle(_shaftAxisWorld, twistAngle);
        rightHand.parent.getWorldQuaternion(_ccdParentQ);
        _ccdInvParentQ.copy(_ccdParentQ).invert();
        _ccdLocalDelta.copy(_ccdInvParentQ).multiply(_ccdQ).multiply(_ccdParentQ);
        rightHand.quaternion.premultiply(_ccdLocalDelta);
        clampJointAnatomy(rightHand, 'wrist');
        rightHand.updateWorldMatrix(false, true);
      }
    }

    for (let j = 0; j < CCD_CONFIG.length; j++) {
      _ikWarmQuats[j].copy(CCD_CONFIG[j].joint.quaternion);
    }
    _ikWarmValid = true;
    root.updateMatrixWorld(true);
  }

  const _swingDir = new THREE.Vector3();

  function dirFromVelocity(vel) {
    if (Array.isArray(vel)) {
      _swingDir.set(vel[0], vel[1], vel[2]);
      if (_swingDir.lengthSq() > 1e-6) return _swingDir.normalize();
    }
    return _swingDir.set(0, 0.35, 1).normalize();
  }

  function adaptSwingPoseToHit(sp, hitY) {
    if (!Number.isFinite(hitY)) return;
    // Low contact near the feet: crouch deeper and lean forward so arm/racket reach cleanly down
    const low = clamp((1.15 - hitY) / 0.85, 0, 1);
    if (low > 0) {
      sp.crouch = Math.min(0.54, sp.crouch + low * 0.34);
      sp.torsoPitch += low * 0.14;
    }
  }

  return {
    root,
    floorGroup,
    update({ pState, activeShot, nextShot, shuttle, timeSec, sampleTime, dt, isTeleport, frameIdx }) {
      const safeDt = Math.max(1 / 120, Math.min(0.05, Number.isFinite(dt) && dt > 0 ? dt : 1 / 60));
      const speed = Math.hypot(pState.vx, pState.vz);
      const shotAge = activeShot && Number.isFinite(frameIdx) ? frameIdx - activeShot.frame : 999;
      const tNow = Number.isFinite(sampleTime)
        ? sampleTime
        : Number.isFinite(frameIdx)
          ? frameIdx / 60
          : timeSec;

      // Helper to determine if a shot contact point is on the player's backhand (local +X) side
      const sinY = Math.sin(pState.yaw);
      const cosY = Math.cos(pState.yaw);
      function isEventBackhand(ev) {
        if (!ev || !Array.isArray(ev.pos)) return false;
        const st = ev.shot_type || 'CLEAR';
        if (st === 'SERVE_SHORT') return true;
        if (st === 'SERVE_LONG') return false;
        const dx = ev.pos[0] - pState.x;
        const dz = ev.pos[2] - pState.z;
        const localHitX = dx * cosY - dz * sinY;
        return localHitX > 0.14;
      }

      // Continuous, contact-point-driven 4-stage swing directive:
      //   pre-swing (0.0 -> 0.50: windup & explosive whip) -> contact (0.50) -> follow-through & recovery (0.50 -> 1.0).
      let swing = null;
      if (nextShot && Array.isArray(nextShot.pos)) {
        const dtNext = nextShot.time - tNow;
        if (dtNext >= 0 && dtNext <= SWING_PRE_SEC) {
          const raw = clamp(1 - dtNext / SWING_PRE_SEC, 0, 1);
          const drive = easeInCubic(Math.max(0, (raw - 0.30) / 0.70));
          const dir = dirFromVelocity(nextShot.vel);
          const back = WINDUP_BACK_DIST * (1 - drive);
          const hitY = nextShot.pos[1];
          const lowK = clamp((1.15 - hitY) / 0.85, 0, 1);
          const windY = hitY - dir.y * back * (1 - 0.85 * lowK) + lowK * 0.30 * (1 - drive);
          swing = {
            event: nextShot,
            shotType: nextShot.shot_type || 'CLEAR',
            isBackhand: isEventBackhand(nextShot),
            phase: 'pre',
            poseProg: 0.50 * raw,
            bodyBlend: smoothstep(0.0, 0.42, raw),
            ikWeight: smoothstep(0.18, 0.96, raw),
            faceAlignWeight: smoothstep(0.55, 0.98, raw) * 0.85,
            tx: nextShot.pos[0] - dir.x * back,
            ty: Math.max(0.08, windY),
            tz: nextShot.pos[2] - dir.z * back,
            dirX: dir.x,
            dirY: dir.y,
            dirZ: dir.z,
          };
        }
      }
      if (!swing && activeShot && Array.isArray(activeShot.pos) && shotAge >= 0) {
        const shotType = activeShot.shot_type || 'CLEAR';
        const rec = SHOT_RECOVERY_SEC[shotType] ?? DEFAULT_RECOVERY_SEC;
        const tSince = Math.max(0, tNow - activeShot.time);
        if (tSince <= rec + 1e-6) {
          const u = clamp(tSince / rec, 0, 1);
          const dir = dirFromVelocity(activeShot.vel);
          const through = FOLLOW_THROUGH_DIST * easeOutCubic(Math.min(1, u / 0.48));
          swing = {
            event: activeShot,
            shotType,
            isBackhand: isEventBackhand(activeShot),
            phase: 'post',
            poseProg: 0.50 + 0.50 * u,
            bodyBlend: 1 - smoothstep(0.76, 1.0, u),
            ikWeight: 1 - smoothstep(0.15, 0.62, u),
            faceAlignWeight: (1 - smoothstep(0.0, 0.35, u)) * 0.85,
            tx: activeShot.pos[0] + dir.x * through,
            ty: Math.max(0.05, activeShot.pos[1] + dir.y * through),
            tz: activeShot.pos[2] + dir.z * through,
            dirX: dir.x,
            dirY: dir.y,
            dirZ: dir.z,
          };
        }
      }

      // Compute velocity & acceleration in player's local frame (+Z forward, +X left)
      const localFwd = pState.vx * sinY + pState.vz * cosY;
      const localSide = pState.vx * cosY - pState.vz * sinY;

      let rawAccFwd = 0;
      let rawAccSide = 0;
      if (hasPrev && !isTeleport) {
        const dist = Math.hypot(pState.x - lastX, pState.z - lastZ);
        // Faster cadence for quick badminton shuffle steps & sprints
        const sideRatio = speed > 0.2 ? Math.abs(localSide) / speed : 0;
        const strideScale = lerp(3.25, 4.15, sideRatio);
        stridePhase += dist * strideScale;

        const ax = (pState.vx - lastVx) / safeDt;
        const az = (pState.vz - lastVz) / safeDt;
        rawAccFwd = clamp(ax * sinY + az * cosY, -18, 18);
        rawAccSide = clamp(ax * cosY - az * sinY, -18, 18);
      } else if (isTeleport) {
        stridePhase = playerId * 1.4;
        smoothFwd = localFwd;
        smoothSide = localSide;
        smoothSpeed = speed;
        smoothAccFwd = 0;
        smoothAccSide = 0;
      }

      const velAlpha = 1 - Math.exp(-safeDt * 14);
      const accAlpha = 1 - Math.exp(-safeDt * 10);
      smoothFwd = lerp(smoothFwd, localFwd, velAlpha);
      smoothSide = lerp(smoothSide, localSide, velAlpha);
      smoothSpeed = lerp(smoothSpeed, speed, velAlpha);
      smoothAccFwd = lerp(smoothAccFwd, rawAccFwd, accAlpha);
      smoothAccSide = lerp(smoothAccSide, rawAccSide, accAlpha);

      lastX = pState.x;
      lastZ = pState.z;
      lastVx = pState.vx;
      lastVz = pState.vz;
      hasPrev = true;

      // Root world transform (exact SPEC alignment)
      root.position.x = pState.x;
      root.position.z = pState.z;
      root.rotation.y = pState.yaw;

      // Floor contact shadow tracks player ground projection
      floorGroup.position.set(pState.x, 0, pState.z);
      const isStaminaLow = pState.stamina < 30;
      const inRecoveryStun = pState.state === 3 || (swing && swing.phase === 'post' && swing.poseProg >= 0.63 && swing.poseProg <= 0.88);
      const backendSwing = pState.state === 2 || pState.state === 3;
      const isSwinging = Boolean(swing) || backendSwing;

      // =========================================================================
      // LOCOMOTION & ATHLETIC FOOTWORK (Split-Step / Forward / Side-Shuffle / Backpedal / Brake)
      // =========================================================================
      let jumpY = 0;
      let crouch = 0.06;
      let pelvisShiftX = 0;
      let pelvisShiftZ = 0;
      let pelvisYaw = 0;
      let pelvisTilt = 0;
      let torsoPitch = 0.14;
      let torsoRoll = 0;
      let torsoYaw = 0;

      // Ready guard arm defaults (racket held alert in front of chest)
      let rsX = -0.62, rsY = 0, rsZ = 0.24, reX = -0.92, reY = 0.08;
      let rwX = -0.10, rwY = 0.04, rwZ = 0;
      let lsX = -0.48, lsY = 0, lsZ = -0.24, leX = -0.74;

      // Leg defaults (athletic shoulder-width ready base)
      let hipXR = -0.06, hipYR = -0.08, hipZR = -0.10, kneeR = 0.28, ankleR = -0.04;
      let hipXL = 0.06, hipYL = 0.08, hipZL = 0.10, kneeL = 0.28, ankleL = 0.04;

      const breath = Math.sin(timeSec * 3.4 + playerId * 1.7) * 0.014;
      const readyBounce = Math.abs(Math.sin(timeSec * 5.2 + playerId)) * 0.018;

      if (pState.state === 4) {
        // SERVE_READY athletic stance
        crouch = 0.10 + breath * 0.4;
        torsoPitch = 0.22;
        torsoYaw = 0.10;
        rsX = -0.60;
        rsZ = 0.32;
        reX = -1.04;
        reY = 0.28;
        rwX = -0.18;
        rwY = 0.18;
        lsX = -0.86;
        lsZ = -0.16;
        leX = -0.82;
        hipXR = -0.22;
        hipYR = -0.08;
        hipZR = -0.08;
        kneeR = 0.36;
        ankleR = -0.06;
        hipXL = 0.22;
        hipYL = 0.12;
        hipZL = 0.10;
        kneeL = 0.32;
        ankleL = 0.08;
      } else {
        // Smooth continuous blend from idle split-step ready stance into directional footwork
        const moveBlend = smoothstep(0.12, 0.85, smoothSpeed);
        const moveFactor = clamp(smoothSpeed / 4.4, 0, 1);

        // Directional weights (forward sprint, backpedal retreat, lateral side-shuffle)
        const absFwd = Math.abs(smoothFwd);
        const absSide = Math.abs(smoothSide);
        const dirTotal = Math.max(0.001, absFwd + absSide);
        const sideW = (absSide / dirTotal) * moveBlend;
        const fwdW = (Math.max(0, smoothFwd) / dirTotal) * moveBlend;
        const backW = (Math.max(0, -smoothFwd) / dirTotal) * moveBlend;

        // Braking detection: dot(velocity, acceleration) < 0 means decelerating to plant
        const decelDot = smoothFwd * smoothAccFwd + smoothSide * smoothAccSide;
        const brakeW = clamp(-decelDot / 18, 0, 1) * moveBlend;

        const s = Math.sin(stridePhase);
        const c = Math.cos(stridePhase);
        const bounce = Math.abs(c);

        // 1. Base idle ready split-step bounce
        const idleCrouch = 0.075 + readyBounce + breath * 0.5;
        const idleHipZR = -0.11 - readyBounce * 0.35;
        const idleHipZL = 0.11 + readyBounce * 0.35;

        // 2. Forward / Backward stride component
        const strideAmp = (0.28 + moveFactor * 0.62) * (fwdW + backW * 0.78);
        const dirSign = fwdW >= backW ? 1 : -1;
        const fbHipXR = s * strideAmp * dirSign;
        const fbHipXL = -s * strideAmp * dirSign;
        const fbKneeR = 0.24 + Math.max(0, -s * dirSign) * 0.76 * moveFactor;
        const fbKneeL = 0.24 + Math.max(0, s * dirSign) * 0.76 * moveFactor;
        const fbAnkleR = s * 0.26 * moveFactor * dirSign;
        const fbAnkleL = -s * 0.26 * moveFactor * dirSign;

        // 3. Lateral side-shuffle / chasse component (legs open & close rhythmically along Z)
        const chasseOpen = (0.14 + Math.max(0, s) * 0.36 * moveFactor) * sideW;
        const chasseClose = (0.08 + Math.max(0, -s) * 0.22 * moveFactor) * sideW;
        const sideSign = smoothSide >= 0 ? 1 : -1; // +1 moving left, -1 moving right
        const latHipZR = -(sideSign < 0 ? chasseOpen : chasseClose);
        const latHipZL = sideSign > 0 ? chasseOpen : chasseClose;
        const latKneeR = 0.34 + (0.18 + 0.16 * bounce) * moveFactor;
        const latKneeL = 0.34 + (0.18 + 0.16 * bounce) * moveFactor;

        // Combine leg poses smoothly
        hipXR = lerp(-0.06, fbHipXR + (sideW * -0.08), moveBlend);
        hipXL = lerp(0.06, fbHipXL + (sideW * 0.08), moveBlend);
        hipYR = lerp(-0.08, -0.14 * sideW - 0.10 * backW, moveBlend);
        hipYL = lerp(0.08, 0.14 * sideW + 0.06 * backW, moveBlend);
        hipZR = lerp(idleHipZR, -0.08 * (fwdW + backW) + latHipZR - 0.06 * brakeW, moveBlend);
        hipZL = lerp(idleHipZL, 0.08 * (fwdW + backW) + latHipZL + 0.06 * brakeW, moveBlend);

        const runKneeR = (fbKneeR * (fwdW + backW) + latKneeR * sideW) / Math.max(0.001, fwdW + backW + sideW);
        const runKneeL = (fbKneeL * (fwdW + backW) + latKneeL * sideW) / Math.max(0.001, fwdW + backW + sideW);
        kneeR = lerp(0.28 + readyBounce * 1.4, runKneeR, moveBlend) + brakeW * 0.22;
        kneeL = lerp(0.28 + readyBounce * 1.4, runKneeL, moveBlend) + brakeW * 0.22;
        ankleR = lerp(-0.04, fbAnkleR * (fwdW + backW) - 0.06 * sideW, moveBlend);
        ankleL = lerp(0.04, fbAnkleL * (fwdW + backW) + 0.06 * sideW, moveBlend);

        // Pelvis & torso athletic lean, counter-rotation, and braking plant
        crouch = lerp(idleCrouch, 0.07 + bounce * 0.055 * moveFactor + sideW * 0.06, moveBlend) + brakeW * 0.10;
        pelvisShiftX = clamp(smoothSide * 0.015, -0.05, 0.05) + s * 0.02 * sideW;
        pelvisShiftZ = clamp(smoothFwd * 0.012, -0.04, 0.04);
        pelvisYaw = (s * 0.12 * (fwdW + backW) - backW * 0.22) * moveFactor;
        pelvisTilt = -s * 0.05 * (fwdW + backW) * moveFactor + clamp(-smoothSide * 0.022, -0.08, 0.08);

        torsoPitch =
          0.14 +
          breath +
          clamp((smoothFwd / 5.2) * 0.22, -0.14, 0.26) +
          clamp((smoothAccFwd / 16) * 0.10, -0.12, 0.12) +
          sideW * 0.06;
        torsoRoll =
          clamp(-(smoothSide / 5.2) * 0.20, -0.22, 0.22) +
          clamp(-(smoothAccSide / 18) * 0.08, -0.08, 0.08);
        // Backpedaling opens the racket shoulder slightly early; forward run counter-rotates with stride
        torsoYaw = (-s * 0.14 * fwdW - backW * 0.26) * moveFactor;

        // Racket arm stays controlled & poised during footwork; lifts slightly when retreating
        rsX = -0.62 + breath - s * 0.14 * fwdW * moveFactor - backW * 0.28 * moveFactor;
        rsZ = 0.24 - sideW * 0.08 * moveFactor - backW * 0.14 * moveFactor;
        reX = -0.92 + s * 0.08 * fwdW * moveFactor;
        reY = 0.08 - backW * 0.18 * moveFactor;
        rwX = -0.10 - backW * 0.12 * moveFactor;
        rwY = 0.04;
        rwZ = -clamp(smoothSide * 0.03, -0.12, 0.12);

        // Non-racket balance arm pumps dynamically during sprints and extends outward in side-shuffles
        lsX = -0.48 - breath + s * 0.36 * (fwdW + backW) * moveFactor;
        lsZ = -0.24 + sideW * 0.26 * moveFactor;
        leX = -0.74 + Math.max(0, s) * 0.18 * moveFactor;
      }

      // =========================================================================
      // LAYER 4-STAGE CONTACT-DRIVEN SWING ON TOP OF LOCOMOTION
      // =========================================================================
      if (swing) {
        const sp = applySwingPose(
          swing.shotType,
          swing.poseProg,
          swing.event.face_angle ?? 0,
          swing.isBackhand
        );
        adaptSwingPoseToHit(sp, swing.event.pos ? swing.event.pos[1] : NaN);
        const b = swing.bodyBlend;
        const inv = 1 - b;

        jumpY = jumpY * inv + sp.jumpY * b;
        crouch = crouch * inv + sp.crouch * b;
        pelvisShiftX *= inv;
        pelvisShiftZ *= inv;
        pelvisYaw = pelvisYaw * inv + sp.pelvisYaw * b;
        pelvisTilt = pelvisTilt * inv + sp.pelvisTilt * b;
        torsoPitch = torsoPitch * inv + sp.torsoPitch * b;
        torsoYaw = torsoYaw * inv + sp.torsoYaw * b;
        torsoRoll = torsoRoll * inv + sp.torsoRoll * b;

        rsX = rsX * inv + sp.rsX * b;
        rsY = rsY * inv + sp.rsY * b;
        rsZ = rsZ * inv + sp.rsZ * b;
        reX = reX * inv + sp.reX * b;
        reY = reY * inv + sp.reY * b;
        rwX = rwX * inv + sp.rwX * b;
        rwY = rwY * inv + sp.rwY * b;
        rwZ = rwZ * inv + sp.rwZ * b;

        lsX = lsX * inv + sp.lsX * b;
        lsY = lsY * inv + sp.lsY * b;
        lsZ = lsZ * inv + sp.lsZ * b;
        leX = leX * inv + sp.leX * b;

        if (sp.legR && sp.legL) {
          hipXR = hipXR * inv + sp.legR.hipX * b;
          hipYR = hipYR * inv + sp.legR.hipY * b;
          hipZR = hipZR * inv + sp.legR.hipZ * b;
          kneeR = kneeR * inv + sp.legR.kneeX * b;
          ankleR = ankleR * inv + sp.legR.ankleX * b;

          hipXL = hipXL * inv + sp.legL.hipX * b;
          hipYL = hipYL * inv + sp.legL.hipY * b;
          hipZL = hipZL * inv + sp.legL.hipZ * b;
          kneeL = kneeL * inv + sp.legL.kneeX * b;
          ankleL = ankleL * inv + sp.legL.ankleX * b;
        } else {
          // Grounded athletic stance during overhead clear/drop/generic swing
          const sKnee = 0.24 + sp.crouch * 0.95;
          hipXR = hipXR * inv + (-0.12) * b;
          hipXL = hipXL * inv + (0.12) * b;
          hipZR = hipZR * inv + (-0.12) * b;
          hipZL = hipZL * inv + (0.12) * b;
          kneeR = kneeR * inv + sKnee * b;
          kneeL = kneeL * inv + sKnee * b;
        }
      } else if (backendSwing) {
        // Whiff or legacy frame-driven swing without a matching shot event timing
        const shotType = activeShot?.shot_type || 'CLEAR';
        let poseProg = pState.swing;
        if (activeShot && shotAge >= 0 && shotAge <= 40) {
          poseProg = 0.50 + 0.50 * clamp(pState.swing, 0, 1);
        }
        const sp = applySwingPose(
          shotType,
          poseProg,
          activeShot?.face_angle ?? 0,
          isEventBackhand(activeShot)
        );
        jumpY = sp.jumpY;
        crouch = Math.max(crouch, sp.crouch);
        pelvisYaw = sp.pelvisYaw;
        pelvisTilt = sp.pelvisTilt;
        torsoPitch = sp.torsoPitch;
        torsoYaw = sp.torsoYaw;
        torsoRoll = sp.torsoRoll;
        rsX = sp.rsX;
        rsY = sp.rsY;
        rsZ = sp.rsZ;
        reX = sp.reX;
        reY = sp.reY;
        rwX = sp.rwX;
        rwY = sp.rwY;
        rwZ = sp.rwZ;
        lsX = sp.lsX;
        lsY = sp.lsY;
        lsZ = sp.lsZ;
        leX = sp.leX;
        if (sp.legR && sp.legL) {
          hipXR = sp.legR.hipX;
          hipYR = sp.legR.hipY;
          hipZR = sp.legR.hipZ;
          kneeR = sp.legR.kneeX;
          ankleR = sp.legR.ankleX;
          hipXL = sp.legL.hipX;
          hipYL = sp.legL.hipY;
          hipZL = sp.legL.hipZ;
          kneeL = sp.legL.kneeX;
          ankleL = sp.legL.ankleX;
        }
      }

      // =========================================================================
      // SHUTTLE GAZE TRACKING (Head looks naturally toward the shuttlecock)
      // =========================================================================
      let targetHeadYaw = -torsoYaw * 0.55 - pelvisYaw * 0.45;
      let targetHeadPitch = -torsoPitch * 0.45;
      if (shuttle && Number.isFinite(shuttle.x) && Number.isFinite(shuttle.y) && Number.isFinite(shuttle.z)) {
        const dx = shuttle.x - pState.x;
        const dy = shuttle.y - (1.58 + jumpY - crouch);
        const dz = shuttle.z - pState.z;
        const localSX = dx * cosY - dz * sinY;
        const localSZ = dx * sinY + dz * cosY;
        const horizDist = Math.hypot(localSX, localSZ);
        if (horizDist > 0.15) {
          const lookYaw = Math.atan2(localSX, Math.max(0.25, localSZ));
          const lookPitch = -Math.atan2(dy, Math.max(0.5, horizDist));
          targetHeadYaw = clamp(lookYaw - torsoYaw * 0.7 - pelvisYaw * 0.6, -0.78, 0.78);
          targetHeadPitch = clamp(lookPitch - torsoPitch * 0.65, -0.62, 0.42);
        }
      }
      if (isTeleport) {
        smoothHeadYaw = targetHeadYaw;
        smoothHeadPitch = targetHeadPitch;
      } else {
        const headAlpha = 1 - Math.exp(-safeDt * 12);
        smoothHeadYaw = lerp(smoothHeadYaw, targetHeadYaw, headAlpha);
        smoothHeadPitch = lerp(smoothHeadPitch, targetHeadPitch, headAlpha);
      }

      // =========================================================================
      // ANATOMICAL CROUCH FLEXION + EXACT SOLE-TO-FLOOR GROUNDING
      // =========================================================================
      // Convert requested `crouch` into genuine knee/hip/ankle squat flexion when
      // grounded so crouching lowers the hips by bending the knees instead of
      // pushing the feet through the court floor.
      if (jumpY < 0.04 && crouch > 0.01) {
        const dropR = LEG_SEG_LEN * (Math.cos(hipXR) + Math.cos(hipXR + kneeR)) * Math.cos(hipZR);
        const dropL = LEG_SEG_LEN * (Math.cos(hipXL) + Math.cos(hipXL + kneeL)) * Math.cos(hipZL);
        const maxLegDrop = Math.max(dropR, dropL);
        const straightLen = LEG_SEG_LEN * 2;
        const targetDrop = clamp(straightLen - crouch, 0.44, straightLen);
        if (maxLegDrop > targetDrop + 0.005) {
          const thetaTarget = Math.acos(clamp(targetDrop / straightLen, 0.45, 1));
          const thetaCurr = Math.acos(clamp(maxLegDrop / straightLen, 0.45, 1));
          const groundedW = 1 - clamp(jumpY / 0.04, 0, 1);
          const extraSquat = clamp((thetaTarget - thetaCurr) * groundedW, 0, 0.95);
          hipXR -= extraSquat;
          kneeR = clamp(kneeR + extraSquat * 2.0, 0, 2.25);
          ankleR -= extraSquat;
          hipXL -= extraSquat;
          kneeL = clamp(kneeL + extraSquat * 2.0, 0, 2.25);
          ankleL -= extraSquat;
        }
      }

      // =========================================================================
      // APPLY HIERARCHICAL TRANSFORMS
      // =========================================================================
      root.position.y = 0;
      pelvis.position.set(pelvisShiftX, 0.90 - crouch, pelvisShiftZ);
      pelvis.rotation.set(0, pelvisYaw, pelvisTilt);
      torsoPivot.rotation.set(torsoPitch, torsoYaw, torsoRoll);
      headPivot.rotation.set(smoothHeadPitch, smoothHeadYaw, 0);

      rightShoulder.rotation.set(rsX, rsY, rsZ);
      rightElbow.rotation.set(reX, reY, 0);
      rightHand.rotation.set(rwX, rwY, rwZ);

      leftShoulder.rotation.set(lsX, lsY, lsZ);
      leftElbow.rotation.set(leX, 0, 0);

      rightLeg.hip.rotation.set(hipXR, hipYR, hipZR);
      rightLeg.knee.rotation.set(kneeR, 0, 0);
      rightLeg.ankle.rotation.set(ankleR, 0, -hipZR * 0.65);

      leftLeg.hip.rotation.set(hipXL, hipYL, hipZL);
      leftLeg.knee.rotation.set(kneeL, 0, 0);
      leftLeg.ankle.rotation.set(ankleL, 0, -hipZL * 0.65);

      // Exact 8-corner shoe-sole ground contact solver: guarantees zero floor
      // penetration across standing, running, deep squats, lunges, and landings.
      root.updateMatrixWorld(true);
      let minSoleY = Infinity;
      const ankles = [rightLeg.ankle, leftLeg.ankle];
      for (let a = 0; a < 2; a++) {
        const mat = ankles[a].matrixWorld;
        for (let c = 0; c < 4; c++) {
          _footPt.copy(SOLE_CORNERS[c]).applyMatrix4(mat);
          if (_footPt.y < minSoleY) minSoleY = _footPt.y;
        }
      }
      if (Number.isFinite(minSoleY)) {
        const groundSnapW = 1 - smoothstep(0.0, 0.10, jumpY);
        const snapDelta = (FOOT_GROUND_CLEARANCE - minSoleY) * groundSnapW;
        pelvis.position.y += snapDelta;
        const lowestWithJump = minSoleY + snapDelta + jumpY;
        if (lowestWithJump < FOOT_GROUND_CLEARANCE) {
          pelvis.position.y += FOOT_GROUND_CLEARANCE - lowestWithJump;
        }
      }
      root.position.y = jumpY;
      root.updateMatrixWorld(true);

      // Aim the racket head at the moving swing target (windup -> contact -> follow-through)
      // while keeping wrist anatomy natural and aligning string-bed face via wrist pronation.
      if (swing && swing.ikWeight > 0.001) {
        const ikKey = swing.event.frame ?? swing.event.time;
        const warm =
          !isTeleport &&
          ikLastKey === ikKey &&
          ikLastT !== null &&
          Math.abs(tNow - ikLastT) <= 0.05;
        _ccdTarget.set(swing.tx, swing.ty, swing.tz);
        _swingDir.set(swing.dirX, swing.dirY, swing.dirZ);
        const coldSp = applySwingPose(
          swing.shotType,
          swing.poseProg,
          swing.event.face_angle ?? 0,
          swing.isBackhand
        );
        const coldArm = {
          rsX: coldSp.rsX,
          rsY: coldSp.rsY,
          rsZ: coldSp.rsZ,
          reX: coldSp.reX,
          reY: coldSp.reY,
          rwX: coldSp.rwX,
          rwY: coldSp.rwY,
          rwZ: coldSp.rwZ,
        };
        aimRacketAt(
          _ccdTarget,
          swing.ikWeight,
          warm,
          coldArm,
          _swingDir,
          swing.faceAlignWeight,
          swing.event.face_angle ?? 0
        );
        ikLastT = tNow;
        ikLastKey = ikKey;
      } else {
        _ikWarmValid = false;
        ikLastT = null;
        ikLastKey = null;
      }

      // Shrink contact shadow when jumping
      const shScale = Math.max(0.65, 1 - jumpY * 0.55);
      shadowMesh.scale.set(shScale, shScale, 1);
      shadowMesh.material.opacity = Math.max(0.22, 0.72 - jumpY * 0.75);
    },
  };
}
