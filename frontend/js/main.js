import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { COURT, PLAYBACK_SPEEDS } from './constants.js';
import { buildArena } from './court.js';
import { createShuttleSystem } from './shuttle.js';
import { createPlayer } from './player.js';
import { ReplayData } from './replay.js';
import { ReplayHUD } from './hud.js';

/**
 * Main 3D Badminton Arena & Offline Replay Application.
 */
class BadmintonReplayApp {
  constructor() {
    this.container = document.getElementById('viewport');
    this.replay = null;
    this.framePos = 0;
    this.isPlaying = true;
    this.speed = 1.0;
    this.cameraMode = 'broadcast';
    this.lastFrameIdxForEvents = -1;
    this.lastArenaBoardKey = '';

    this._initScene();
    this._initHUD();
    this._bindKeyboard();
    this._bindResize();
    this._animate();
    this._bootstrap();
  }

  _initScene() {
    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      powerPreference: 'high-performance',
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(window.innerWidth, window.innerHeight);
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.08;
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.container.appendChild(this.renderer.domElement);

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x060b14);
    this.scene.fog = new THREE.FogExp2(0x060b14, 0.022);

    this.camera = new THREE.PerspectiveCamera(
      46,
      window.innerWidth / window.innerHeight,
      0.1,
      90
    );
    this.camera.position.set(0, 5.7, 12.1);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.maxPolarAngle = Math.PI * 0.485;
    this.controls.minDistance = 2.4;
    this.controls.maxDistance = 26;
    this.controls.target.set(0, 0.9, -0.6);
    this.controls.enabled = false; // Enabled in 'free' camera mode

    // Build 3D arena, shuttle & articulated players
    this.arena = buildArena(this.scene);
    this.shuttleSys = createShuttleSystem(this.scene);
    this.players = [
      createPlayer(0, this.scene),
      createPlayer(1, this.scene),
    ];

    // Smooth camera transition targets
    this.camTargetPos = new THREE.Vector3(0, 5.7, 12.1);
    this.camTargetLook = new THREE.Vector3(0, 0.9, -0.6);
    this.camCurLook = new THREE.Vector3(0, 0.9, -0.6);
    this.clock = new THREE.Clock();
    this.elapsed = 0;
  }

  _initHUD() {
    this.hud = new ReplayHUD({
      onTogglePlay: () => this.togglePlay(),
      onRestart: () => this.restart(),
      onStep: (delta) => this.stepFrames(delta),
      onSetSpeed: (s) => { this.speed = s; },
      onSetCamera: (mode) => this.setCameraMode(mode),
      onSeekRatio: (ratio) => this.seekRatio(ratio),
      onRefreshServerLists: () => this.refreshServerLists(),
      onLoadReplayByName: (name) => this.loadReplayByName(name),
      onLoadLocalFile: (file) => this.loadLocalFile(file),
      onRunNewMatch: (opts) => this.runNewMatch(opts),
    });
    this.hud.setPlaying(this.isPlaying);
    this.hud.setActiveSpeed(this.speed);
    this.hud.setActiveCamera(this.cameraMode);
  }

  _bindKeyboard() {
    window.addEventListener('keydown', (ev) => {
      if (['INPUT', 'SELECT', 'TEXTAREA'].includes(ev.target?.tagName)) return;
      if (ev.code === 'Space') {
        ev.preventDefault();
        this.togglePlay();
      } else if (ev.code === 'ArrowLeft') {
        ev.preventDefault();
        this.stepFrames(ev.shiftKey ? -1 : -10);
      } else if (ev.code === 'ArrowRight') {
        ev.preventDefault();
        this.stepFrames(ev.shiftKey ? 1 : 10);
      } else if (ev.key === '1') {
        this.setCameraMode('broadcast');
        this.hud.setActiveCamera('broadcast');
      } else if (ev.key === '2') {
        this.setCameraMode('side');
        this.hud.setActiveCamera('side');
      } else if (ev.key === '3') {
        this.setCameraMode('follow');
        this.hud.setActiveCamera('follow');
      } else if (ev.key === '4') {
        this.setCameraMode('free');
        this.hud.setActiveCamera('free');
      } else if (ev.key === 'r' || ev.key === 'R') {
        this.setCameraMode('broadcast');
        this.hud.setActiveCamera('broadcast');
      } else if (ev.key === '[') {
        const idx = PLAYBACK_SPEEDS.indexOf(this.speed);
        if (idx > 0) {
          this.speed = PLAYBACK_SPEEDS[idx - 1];
          this.hud.setActiveSpeed(this.speed);
        }
      } else if (ev.key === ']') {
        const idx = PLAYBACK_SPEEDS.indexOf(this.speed);
        if (idx >= 0 && idx < PLAYBACK_SPEEDS.length - 1) {
          this.speed = PLAYBACK_SPEEDS[idx + 1];
          this.hud.setActiveSpeed(this.speed);
        }
      }
    });
  }

  _bindResize() {
    window.addEventListener('resize', () => {
      const w = window.innerWidth;
      const h = window.innerHeight;
      this.camera.aspect = w / h;
      this.camera.updateProjectionMatrix();
      this.renderer.setSize(w, h);
    });
  }

  async _bootstrap() {
    this.hud.setLoaderStatus('正在检测回放服务...', true);
    let loaded = false;

    // 1. Try backend server API (/api/replays) and load latest replay
    try {
      const res = await fetch('/api/replays', { cache: 'no-store' });
      if (res.ok) {
        const data = await res.json();
        const items = this._extractList(data, ['replays', 'items', 'files']);
        this.hud.populateReplays(items);
        if (items.length > 0) {
          const latest = items[0];
          const name = typeof latest === 'string'
            ? latest
            : (latest.filename || latest.name || latest.file || latest.id);
          if (name) {
            loaded = await this.loadReplayByName(name, false);
          }
        }
      }
    } catch {
      // Offline / static server mode — gracefully fall back to mock replay
    }

    // Load bot list in parallel without blocking playback
    this._fetchBots();

    // 2. Fallback to mock_replay.json (try relative path first, then root absolute)
    if (!loaded) {
      const candidates = ['../contracts/mock_replay.json', '/contracts/mock_replay.json', './contracts/mock_replay.json'];
      for (const url of candidates) {
        try {
          const res = await fetch(url, { cache: 'no-store' });
          if (res.ok) {
            const json = await res.json();
            this.loadReplayData(json, 'mock_replay.json');
            loaded = true;
            break;
          }
        } catch {
          // Try next candidate
        }
      }
    }

    if (loaded) {
      this.hud.setLoaderStatus('', false);
    } else {
      this.hud.setLoaderStatus('未能自动加载回放，请拖入本地 JSON 文件或通过侧边栏选择。', true);
    }
  }

  _extractList(data, keys) {
    if (Array.isArray(data)) return data;
    if (data && typeof data === 'object') {
      for (const k of keys) {
        if (Array.isArray(data[k])) return data[k];
      }
    }
    return [];
  }

  async _fetchBots() {
    try {
      const res = await fetch('/api/bots', { cache: 'no-store' });
      if (!res.ok) return;
      const data = await res.json();
      const bots = this._extractList(data, ['bots', 'items', 'files']);
      this.hud.populateBots(bots);
    } catch {
      this.hud.populateBots([]);
    }
  }

  async refreshServerLists() {
    try {
      const res = await fetch('/api/replays', { cache: 'no-store' });
      if (res.ok) {
        const data = await res.json();
        this.hud.populateReplays(this._extractList(data, ['replays', 'items', 'files']));
      }
      await this._fetchBots();
      this.hud.setStatusMessage('已刷新服务端回放与策略列表。', 'ok');
    } catch {
      this.hud.setStatusMessage('离线模式：无法连接 /api 服务。', 'warn');
    }
  }

  async loadReplayByName(name, showErrors = true) {
    try {
      const res = await fetch(`/api/replays/${encodeURIComponent(name)}`, { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const json = await res.json();
      this.loadReplayData(json, name);
      this.hud.setStatusMessage(`已加载回放: ${name}`, 'ok');
      return true;
    } catch (err) {
      if (showErrors) this.hud.setStatusMessage(`加载回放失败: ${err.message}`, 'err');
      return false;
    }
  }

  async loadLocalFile(file) {
    try {
      const text = await file.text();
      const json = JSON.parse(text);
      this.loadReplayData(json, file.name);
      this.hud.setLoaderStatus('', false);
      this.hud.setStatusMessage(`已导入本地回放: ${file.name}`, 'ok');
    } catch (err) {
      this.hud.setStatusMessage(`解析 JSON 失败: ${err.message}`, 'err');
    }
  }

  async runNewMatch({ p0Bot, p1Bot, p0File, p1File, seed, bestOf }) {
    this.hud.setStatusMessage('正在离线模拟比赛，请稍候...', 'info');
    try {
      const payload = { seed, best_of: bestOf };
      if (p0File) {
        payload.p0_code = await p0File.text();
        payload.p0_name = p0File.name.replace(/\.py$/i, '');
      } else {
        payload.p0 = p0Bot;
        payload.p0_path = p0Bot;
      }
      if (p1File) {
        payload.p1_code = await p1File.text();
        payload.p1_name = p1File.name.replace(/\.py$/i, '');
      } else {
        payload.p1 = p1Bot;
        payload.p1_path = p1Bot;
      }

      const res = await fetch('/api/run-match', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const result = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(result.error || result.message || `HTTP ${res.status}`);
      }

      // Support flexible backend response shape: inline replay JSON or filename/url to fetch
      const replayJson = result.replay || (result.frames ? result : null);
      const fname = result.filename || result.name || result.match_id || 'new_match.json';
      if (replayJson) {
        this.loadReplayData(replayJson, fname);
      } else if (fname) {
        await this.loadReplayByName(fname);
      }
      const statNote = result.stats
        ? `（${result.stats.total_frames} 帧 · 均拍 ${result.stats.avg_rally_shots} · 耗时 ${result.stats.elapsed_wall_sec}s）`
        : '';
      this.hud.setStatusMessage(`新对局已生成并开始播放: ${fname}${statNote}`, 'ok');
      this.refreshServerLists();
    } catch (err) {
      this.hud.setStatusMessage(`运行比赛失败: ${err.message}`, 'err');
    }
  }

  loadReplayData(rawJson, sourceLabel) {
    this.replay = new ReplayData(rawJson, sourceLabel);
    this.framePos = 0;
    this.lastFrameIdxForEvents = -1;
    this.lastArenaBoardKey = '';
    this.shuttleSys.clearTrail();
    this.isPlaying = true;
    this.hud.setReplay(this.replay);
    this.hud.setPlaying(true);
    this._renderCurrentFrame(0);
  }

  togglePlay() {
    if (!this.replay) return;
    if (!this.isPlaying && this.framePos >= this.replay.totalFrames - 1) {
      this.framePos = 0;
      this.shuttleSys.clearTrail();
      this.lastFrameIdxForEvents = -1;
    }
    this.isPlaying = !this.isPlaying;
    this.hud.setPlaying(this.isPlaying);
  }

  restart() {
    if (!this.replay) return;
    this.framePos = 0;
    this.lastFrameIdxForEvents = -1;
    this.shuttleSys.clearTrail();
    this.isPlaying = true;
    this.hud.setPlaying(true);
  }

  stepFrames(delta) {
    if (!this.replay) return;
    this.isPlaying = false;
    this.hud.setPlaying(false);
    this.framePos = Math.max(0, Math.min(this.replay.totalFrames - 1, Math.round(this.framePos) + delta));
    this.shuttleSys.clearTrail();
    this._renderCurrentFrame(0);
  }

  seekRatio(ratio) {
    if (!this.replay) return;
    const prev = this.framePos;
    this.framePos = ratio * Math.max(0, this.replay.totalFrames - 1);
    if (Math.abs(this.framePos - prev) > 6) {
      this.shuttleSys.clearTrail();
      this.lastFrameIdxForEvents = Math.floor(this.framePos) - 1;
    }
    this._renderCurrentFrame(0);
  }

  setCameraMode(mode) {
    this.cameraMode = mode;
    this.controls.enabled = mode === 'free';
    if (mode === 'free') {
      this.controls.target.copy(this.camCurLook);
      this.controls.update();
    }
  }

  _updateCamera(dt, sample) {
    if (this.cameraMode === 'free') {
      this.controls.update();
      return;
    }

    const sx = sample ? sample.shuttle.x : 0;
    const sy = sample ? sample.shuttle.y : 1.5;
    const sz = sample ? sample.shuttle.z : 0;

    if (this.cameraMode === 'broadcast') {
      // Classic elevated TV rear-court angle with gentle horizontal tracking
      this.camTargetPos.set(sx * 0.28, 5.75, 12.15);
      this.camTargetLook.set(sx * 0.22, 0.85 + Math.min(0.6, sy * 0.14), sz * 0.14 - 0.6);
    } else if (this.cameraMode === 'side') {
      // Side tactical view — perfect for verifying parabolic net curve & flight arc
      this.camTargetPos.set(11.6, 4.35, sz * 0.12);
      this.camTargetLook.set(0, 1.15, sz * 0.18);
    } else if (this.cameraMode === 'follow') {
      // Dynamic shuttle chase camera keeping court perspective intact
      const sideX = sx >= 0 ? -3.1 : 3.1;
      this.camTargetPos.set(
        sx * 0.62 + sideX,
        Math.max(2.1, sy * 0.55 + 2.35),
        Math.max(5.5, Math.min(11.8, sz + 5.8))
      );
      this.camTargetLook.set(sx * 0.85, Math.max(0.6, sy * 0.72), sz * 0.85);
    }

    const lerpRate = 1 - Math.exp(-dt * (this.cameraMode === 'follow' ? 4.8 : 4.2));
    this.camera.position.lerp(this.camTargetPos, lerpRate);
    this.camCurLook.lerp(this.camTargetLook, lerpRate);
    this.camera.lookAt(this.camCurLook);
  }

  _renderCurrentFrame(dt) {
    if (!this.replay) return;
    const sample = this.replay.sampleFrame(this.framePos);
    const fIdx = sample.frameIndex;

    // Trigger point landing ripples once when stepping across point frames
    if (fIdx !== this.lastFrameIdxForEvents) {
      const evs = this.replay.eventsByFrame.get(fIdx) || [];
      for (const ev of evs) {
        if (ev.type === 'point' && ev.landing_pos) {
          const isIn = ev.reason === 'in_bounds';
          this.arena.showLandingRipple(ev.landing_pos[0], ev.landing_pos[2], isIn);
        }
      }
      this.lastFrameIdxForEvents = fIdx;
    }

    // Update shuttle & ribbon trail
    const target = this.replay.getActiveTargetAt(fIdx);
    this.shuttleSys.update({
      shuttle: sample.shuttle,
      target,
      camera: this.camera,
      dt: this.isPlaying ? dt * this.speed : dt,
      isTeleport: sample.isTeleport,
      timeSec: this.elapsed,
    });

    // Update both articulated players with shot-specific animations
    for (let i = 0; i < 2; i++) {
      const activeShot = this.replay.getPlayerActiveShot(i, fIdx);
      const nextShot = this.replay.getPlayerNextShot(i, fIdx);
      this.players[i].update({
        pState: sample.players[i],
        activeShot,
        nextShot,
        shuttle: sample.shuttle,
        timeSec: this.elapsed,
        sampleTime: sample.t,
        dt,
        isTeleport: sample.isTeleport,
        frameIdx: fIdx,
      });
    }

    // Update HUD & in-arena 3D scoreboard
    const hudInfo = this.hud.update(sample);
    if (hudInfo) {
      const sn = hudInfo.scoreSnapshot;
      const spdRounded = Math.round(hudInfo.lastShotSpeedKmh);
      const bKey = `${this.replay.meta.match_id}-${sn.score[0]}-${sn.score[1]}-${sn.games[0]}-${sn.games[1]}-${sn.server}-${spdRounded}`;
      if (bKey !== this.lastArenaBoardKey) {
        this.lastArenaBoardKey = bKey;
        this.arena.scoreboard.update(
          this.replay.players[0].name,
          this.replay.players[1].name,
          sn.score,
          sn.games,
          sn.server,
          hudInfo.lastShotSpeedKmh
        );
      }
    }

    // Update camera smoothly
    this._updateCamera(dt, sample);
  }

  _animate() {
    requestAnimationFrame(() => this._animate());
    const rawDt = Math.min(0.05, this.clock.getDelta());
    this.elapsed += rawDt;

    if (this.replay) {
      if (this.isPlaying) {
        this.framePos += rawDt * this.replay.fps * this.speed;
        if (this.framePos >= this.replay.totalFrames - 1) {
          this.framePos = this.replay.totalFrames - 1;
          this.isPlaying = false;
          this.hud.setPlaying(false);
        }
      }
      this._renderCurrentFrame(rawDt);
    } else {
      // Gentle idle arena orbit before replay arrives
      this._updateCamera(rawDt, null);
    }

    this.arena.updateEffects(rawDt);
    this.renderer.render(this.scene, this.camera);
  }
}

window.addEventListener('DOMContentLoaded', () => {
  window.__badmintonApp = new BadmintonReplayApp();
});
