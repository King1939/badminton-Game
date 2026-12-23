/**
 * Shared constants mirroring d:\badminton Game\SPEC.md (Single Source of Truth).
 * Right-handed Y-up coordinate system (X: width, Y: height, Z: length, meters).
 */

export const COURT = {
  HALF_LENGTH: 6.70,
  SINGLES_HALF_WIDTH: 2.59,
  DOUBLES_HALF_WIDTH: 3.05,
  SHORT_SERVICE_Z: 1.98,
  DOUBLES_LONG_SERVICE_Z: 5.94,
  LINE_WIDTH: 0.04,
  NET_CENTER_Y: 1.524,
  NET_POST_Y: 1.55,
  NET_HEIGHT: 0.76,
  PLAYER_MAX_X: 3.60,
  PLAYER_MAX_Z: 7.60,
};

/** Exact BWF parabolic net top curve: y(x) = 1.524 + 0.026 * (x / 3.05)^2 */
export function netTopY(x) {
  const ratio = Math.max(-1, Math.min(1, x / COURT.DOUBLES_HALF_WIDTH));
  return COURT.NET_CENTER_Y + (COURT.NET_POST_Y - COURT.NET_CENTER_Y) * ratio * ratio;
}

/** 19-tuple frame indices from contracts/replay.schema.json */
export const F = {
  T: 0,
  SX: 1,
  SY: 2,
  SZ: 3,
  SVX: 4,
  SVY: 5,
  SVZ: 6,
  P0_X: 7,
  P0_Z: 8,
  P0_YAW: 9,
  P0_STAMINA: 10,
  P0_STATE: 11,
  P0_SWING: 12,
  P1_X: 13,
  P1_Z: 14,
  P1_YAW: 15,
  P1_STAMINA: 16,
  P1_STATE: 17,
  P1_SWING: 18,
};

export const PLAYER_STATES = {
  0: { code: 'IDLE', label: '待机' },
  1: { code: 'MOVE', label: '移动' },
  2: { code: 'SWING', label: '挥拍' },
  3: { code: 'RECOVERY', label: '硬直' },
  4: { code: 'SERVE_READY', label: '准备' },
};

export const SHOT_LABELS = {
  CLEAR: { zh: '高远球', en: 'CLEAR', color: '#38bdf8' },
  DROP: { zh: '吊球', en: 'DROP', color: '#a78bfa' },
  SMASH: { zh: '杀球', en: 'SMASH', color: '#fb7185' },
  DRIVE: { zh: '平抽球', en: 'DRIVE', color: '#fbbf24' },
  NET: { zh: '网前球', en: 'NET', color: '#34d399' },
  LOB: { zh: '挑球', en: 'LOB', color: '#60a5fa' },
  SERVE_SHORT: { zh: '短发球', en: 'SERVE', color: '#22d3ee' },
  SERVE_LONG: { zh: '高发球', en: 'SERVE+', color: '#818cf8' },
};

export const POINT_REASON_LABELS = {
  in_bounds: '界内得分',
  out: '出界',
  net: '撞网/未过网',
  fault: '发球/违例',
  double_bounce: '二次触地',
};

export const TEAM_COLORS = [
  {
    primary: 0x0ea5e9,
    secondary: 0x0f172a,
    accent: 0x38bdf8,
    hex: '#38bdf8',
    skin: 0xe6b89c,
    shoe: 0xe2e8f0,
    number: '01',
  },
  {
    primary: 0xf43f5e,
    secondary: 0x1e293b,
    accent: 0xfb7185,
    hex: '#fb7185',
    skin: 0xdca785,
    shoe: 0xfef2f2,
    number: '02',
  },
];

export const PLAYBACK_SPEEDS = [0.25, 0.5, 1, 2, 4];
