import * as THREE from 'three';
import { ANIME_GYM_PALETTE, PLAYBACK_SPEEDS } from './constants.js';
import { buildArena } from './court.js';
import { createShuttleSystem } from './shuttle.js';
import { createPlayer } from './player.js';
import { ReplayAdapter } from './replayAdapter.js';
import { ArenaCameraRig } from './camera.js';
import { MangaFXSystem } from './fx.js';
import { SoundEngine } from './sound.js';
import { ReplayHUD } from './hud.js';

/**
 * Main 3D Badminton Arena & Offline Replay Application.
 * Uses a read-only ReplayAdapter so original replay data structures and
 * playback/HUD logic remain completely intact.
 */
class BadmintonReplayApp {
  constructor() {
    this.container = document.getElementById('viewport');
    this.adapter = null;
    this.framePos = 0;
    this.isPlaying = true;
    this.speed = 1.0;
    this.cameraMode = 'broadcast';
    this.isEmbeddedReplay = Boolean(new URLSearchParams(window.location.search).get('replay'));
    this.portalView = this.isEmbeddedReplay ? 'replay' : 'landing';
    this.lastFrameIdxForEvents = -1;
    this.lastArenaBoardKey = '';

    // Visual-only hit-stop timer (seconds). Never modifies replay timeline or audio clock.
    this.hitStopRemaining = 0;

    this.sound = new SoundEngine();

    this._initScene();
    this._initHUD();
    this._bindPortalLayer();
    this._bindMuteButton();
    this._bindKeyboard();
    this._bindResize();
    this._animate();
    this._bootstrap();
  }

  _initScene() {
    // Renderer: antialias, capped DPR (max 2), ACESFilmicToneMapping with bright exposure (1.15)
    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      powerPreference: 'high-performance',
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(window.innerWidth, window.innerHeight);
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.15;
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.container.appendChild(this.renderer.domElement);

    // Bright Japanese anime gymnasium atmosphere with delicate warm cream FogExp2 (#F5EFE6)
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(ANIME_GYM_PALETTE.bgColor);
    this.scene.fog = new THREE.FogExp2(ANIME_GYM_PALETTE.fogColor, 0.0115);

    // Dedicated cinema camera rig
    this.cameraRig = new ArenaCameraRig(
      this.renderer.domElement,
      window.innerWidth / window.innerHeight
    );
    this.camera = this.cameraRig.camera;

    // Build Japanese anime gymnasium, stylized shuttle, players & manga FX system
    this.arena = buildArena(this.scene);
    this.shuttleSys = createShuttleSystem(this.scene);
    this.fx = new MangaFXSystem(this.scene);
    this.players = [
      createPlayer(0, this.scene),
      createPlayer(1, this.scene),
    ];

    this.clock = new THREE.Clock();
    this.elapsed = 0;
  }

  _initHUD() {
    this.hud = new ReplayHUD({
      onTogglePlay: () => this.togglePlay(),
      onRestart: () => this.restart(),
      onStep: (delta) => this.stepFrames(delta),
      onJumpRally: (dir) => this.jumpRally(dir),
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

  _bindPortalLayer() {
    this._portalConnBadge = document.getElementById('portal-conn-badge');
    this._portalConnText = document.getElementById('portal-conn-text');
    this._portalCamLabel = document.getElementById('portal-cam-label');

    if (this.isEmbeddedReplay) {
      document.body.classList.add('mode-embedded');
      document.body.classList.remove('mode-landing');
      this.cameraRig.setMode(this.cameraMode);
      return;
    }

    document.getElementById('btn-portal-config')?.addEventListener('click', () => {
      document.getElementById('side-drawer')?.classList.add('open');
    });

    document.getElementById('btn-portal-demo')?.addEventListener('click', () => {
      this.sound.unlock();
      this.setPortalView('replay');
      if (this.adapter && !this.isPlaying) {
        this.togglePlay();
      }
    });

    document.getElementById('btn-back-portal')?.addEventListener('click', () => {
      this.setPortalView('landing');
    });

    this.setPortalView('landing');
  }

  /**
   * Pure presentation-layer transition between Landing Portal ('landing') and
   * full Replay view ('replay'). Never alters replay data or business state.
   */
  setPortalView(view) {
    if (this.isEmbeddedReplay) return;
    this.portalView = view === 'replay' ? 'replay' : 'landing';
    const isLanding = this.portalView === 'landing';

    document.body.classList.toggle('mode-landing', isLanding);
    if (!isLanding) {
      document.getElementById('side-drawer')?.classList.remove('open');
      this.cameraRig.setMode(this.cameraMode);
    } else {
      this._resetTransientEffects();
      this.cameraRig.setMode('showcase');
    }
    this._updatePortalCamLabel();
  }

  _updatePortalCamLabel() {
    if (!this._portalCamLabel) return;
    this._portalCamLabel.textContent = this.adapter
      ? 'LIVE COURT CAM · DEMO ORBIT'
      : 'LIVE COURT CAM · IDLE ORBIT';
  }

  _setConnectionBadge(isOnline) {
    if (!this._portalConnBadge || !this._portalConnText) return;
    this._portalConnBadge.classList.toggle('is-online', isOnline);
    this._portalConnBadge.classList.toggle('is-local', !isOnline);
    this._portalConnText.textContent = isOnline ? '服务已连接 · ONLINE' : '本地模式 · LOCAL';
  }

  _bindMuteButton() {
    this._btnMute = document.getElementById('btn-mute');
    this._iconSoundOn = document.getElementById('icon-sound-on');
    this._iconSoundOff = document.getElementById('icon-sound-off');
    if (this._btnMute) {
      this._btnMute.addEventListener('click', () => this.toggleMute());
    }
    this._syncMuteIcon();
  }

  toggleMute() {
    this.sound.toggleMute();
    this._syncMuteIcon();
  }

  _syncMuteIcon() {
    const muted = this.sound.isMuted();
    if (this._iconSoundOn) this._iconSoundOn.classList.toggle('hidden', muted);
    if (this._iconSoundOff) this._iconSoundOff.classList.toggle('hidden', !muted);
    if (this._btnMute) {
      this._btnMute.setAttribute('aria-pressed', String(muted));
      this._btnMute.title = muted ? '已静音 — 点击取消静音 (M)' : '静音 / 取消静音 (M)';
    }
  }

  _resetTransientEffects() {
    this.hitStopRemaining = 0;
    this.fx.reset();
    this.shuttleSys.clearTrail();
    this.cameraRig.clearShake();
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
      } else if (ev.key === 'm' || ev.key === 'M') {
        this.toggleMute();
      } else if (ev.key === 'h' || ev.key === 'H') {
        this.hud.toggleHudHidden();
      } else if (ev.key === 't' || ev.key === 'T') {
        this.hud.toggleHeatmap();
      } else if (ev.key === 'b' || ev.key === 'B') {
        this.hud.togglePanels();
      } else if (ev.key === 'p' || ev.key === 'P') {
        this.jumpRally(-1);
      } else if (ev.key === 'n' || ev.key === 'N') {
        this.jumpRally(1);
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
      this.cameraRig.setAspect(w / h);
      this.renderer.setSize(w, h);
    });
  }

  async _bootstrap() {
    const replayUrl = new URLSearchParams(window.location.search).get('replay');
    if (replayUrl) {
      try {
        this.hud.setLoaderStatus('正在加载比赛回放…', true);
        const response = await fetch(replayUrl, { cache: 'no-store' });
        if (!response.ok) throw new Error(`回放请求失败 (${response.status})`);
        this.loadReplayData(await response.json(), 'game-replay.json');
        this.hud.setLoaderStatus('', false);
        this._applyUrlStartTime();
      } catch (error) {
        this.hud.setLoaderStatus(`无法加载回放：${error?.message || error}`, true);
      }
      return;
    }
    this.hud.setLoaderStatus('正在检测回放服务...', true);
    let loaded = false;

    // 1. Try backend server API (/api/replays) and load latest replay
    let backendOnline = false;
    try {
      const res = await fetch('/api/replays', { cache: 'no-store' });
      if (res.ok) {
        backendOnline = true;
        const data = await res.json();
        const items = this._extractList(data, ['replays', 'items', 'files']);
        this.hud.populateReplays(items);
        if (items.length > 0) {
          const latest = items[0];
          const name = this._replayRef(latest);
          if (name) {
            loaded = await this.loadReplayByName(name, false);
          }
        }
      } else {
        this.hud.populateReplays([]);
      }
    } catch {
      // Offline / static server mode — gracefully fall back to mock replay
      this.hud.populateReplays([]);
    }

    this._setConnectionBadge(backendOnline);

    // 2. Fallback to mock_replay.json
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
    this._applyUrlStartTime();
  }

  _applyUrlStartTime() {
    try {
      if (!this.adapter) return;
      const rawT = new URLSearchParams(window.location.search).get('t');
      if (rawT === null || String(rawT).trim() === '') return;
      const seconds = Number(rawT);
      if (Number.isFinite(seconds) && seconds >= 0) {
        this.seekTime(seconds);
      }
    } catch (error) {
      console.warn('忽略无效的 t 起播参数：', error);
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

  _replayRef(item) {
    if (typeof item === 'string') return item;
    return item?.id || item?.filename || item?.name || item?.file || '';
  }

  async _fetchBots() {
    // Replay browser mode: never request /api/bots.
    return [];
  }

  async refreshServerLists() {
    try {
      const res = await fetch('/api/replays', { cache: 'no-store' });
      if (res.ok) {
        const data = await res.json();
        this.hud.populateReplays(this._extractList(data, ['replays', 'items', 'files']));
        this.hud.setStatusMessage('已刷新已有回放列表。', 'ok');
      } else {
        this.hud.setStatusMessage('离线模式：无法连接回放列表服务。', 'warn');
      }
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
      if (showErrors) this.setPortalView('replay');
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
      this.setPortalView('replay');
    } catch (err) {
      this.hud.setStatusMessage(`解析 JSON 失败: ${err.message}`, 'err');
    }
  }

  async runNewMatch() {
    // The coaching game service has no /api/run-match endpoint; browse replays only.
    this.hud.setStatusMessage('回放浏览器仅支持播放已有或本地导入的回放，请前往教练室发起比赛。', 'info');
  }

  loadReplayData(rawJson, sourceLabel) {
    this.adapter = new ReplayAdapter(rawJson, sourceLabel);
    this.framePos = 0;
    this.lastFrameIdxForEvents = -1;
    this.lastArenaBoardKey = '';
    this._resetTransientEffects();
    this.sound.unlock();
    this.isPlaying = true;
    this.hud.setReplay(this.adapter.rawReplay);
    this.hud.setPlaying(true);
    this._updatePortalCamLabel();
    this._renderCurrentFrame(0, false);
  }

  togglePlay() {
    if (!this.adapter) return;
    this.sound.unlock();
    if (!this.isPlaying && this.framePos >= this.adapter.totalFrames - 1) {
      this.framePos = 0;
      this._resetTransientEffects();
      this.lastFrameIdxForEvents = -1;
    }
    this.isPlaying = !this.isPlaying;
    this.hud.setPlaying(this.isPlaying);
  }

  restart() {
    if (!this.adapter) return;
    this.sound.unlock();
    this.framePos = 0;
    this.lastFrameIdxForEvents = -1;
    this._resetTransientEffects();
    this.isPlaying = true;
    this.hud.setPlaying(true);
  }

  stepFrames(delta) {
    if (!this.adapter) return;
    this.isPlaying = false;
    this.hud.setPlaying(false);
    this.framePos = Math.max(0, Math.min(this.adapter.totalFrames - 1, Math.round(this.framePos) + delta));
    this.lastFrameIdxForEvents = Math.floor(this.framePos);
    this._resetTransientEffects();
    this._renderCurrentFrame(0, false);
  }

  jumpRally(dir) {
    if (!this.adapter) return;
    const targetFrame = this.hud.getAdjacentRallyFrame(Math.floor(this.framePos), dir);
    this.framePos = Math.max(0, Math.min(this.adapter.totalFrames - 1, targetFrame));
    this.lastFrameIdxForEvents = Math.floor(this.framePos) - 1;
    // Scrub-safe reset when jumping between rallies
    this._resetTransientEffects();
    this._renderCurrentFrame(0, false);
  }

  seekTime(seconds) {
    if (!this.adapter || !this.hud) return;
    const sec = Number(seconds);
    if (!Number.isFinite(sec)) return;
    const fps = Number(this.adapter.fps) || 60;
    const total = Math.max(1, Number(this.adapter.totalFrames) || 1);
    this.framePos = Math.max(0, Math.min(total - 1, Math.floor(Math.max(0, sec) * fps)));
    this.lastFrameIdxForEvents = Math.floor(this.framePos);
    this._resetTransientEffects();
    this._renderCurrentFrame(0, false);
    this.isPlaying = true;
    this.hud.setPlaying(true);
  }

  seekRatio(ratio) {
    if (!this.adapter) return;
    this.framePos = ratio * Math.max(0, this.adapter.totalFrames - 1);
    this.lastFrameIdxForEvents = Math.floor(this.framePos);
    // Strictly scrub-safe: immediately clear all particles, ribbon trail, hit-stop & camera shake
    this._resetTransientEffects();
    this._renderCurrentFrame(0, false);
  }

  setCameraMode(mode) {
    this.cameraMode = mode;
    if (this.portalView === 'replay') {
      this.cameraRig.setMode(mode);
    }
  }

  _processLiveEvents(fIdx) {
    if (!this.adapter || this.hud.isScrubbing || this.portalView !== 'replay') {
      this.lastFrameIdxForEvents = fIdx;
      return;
    }

    const prev = this.lastFrameIdxForEvents;
    if (fIdx === prev) return;

    // Non-contiguous jump (rewind/seek): never fire audio or stale burst FX
    const maxStep = Math.max(24, Math.ceil(this.speed * 20));
    if (fIdx < prev || fIdx - prev > maxStep) {
      this.lastFrameIdxForEvents = fIdx;
      return;
    }

    const eventsMap = this.adapter.rawReplay.eventsByFrame;
    for (let k = prev + 1; k <= fIdx; k++) {
      const evs = eventsMap.get(k);
      if (!evs || evs.length === 0) continue;

      const hasEndEvent = evs.some((e) => e.type === 'game_end' || e.type === 'match_end');

      for (const ev of evs) {
        if (ev.type === 'hit' || ev.type === 'serve') {
          const { isSmash } = this.fx.triggerHit({
            pos: ev.pos,
            vel: ev.vel,
            speed: ev.speed || 0,
            shotType: ev.shot_type,
          });
          this.sound.playHit({
            speed: ev.speed || 16,
            shotType: ev.shot_type,
            isMishit: Boolean(ev.is_mishit),
            pos: ev.pos,
          });

          if (isSmash) {
            this.shuttleSys.triggerFlash(0.12);
            this.cameraRig.triggerShake(0.095, 0.15);
            // Non-destructive visual-only hit-stop (50ms), disabled above 1.5x or while scrubbing
            if (this.speed <= 1.5 && !this.hud.isScrubbing) {
              this.hitStopRemaining = 0.05;
            }
          }
        } else if (ev.type === 'point') {
          const isIn = ev.reason === 'in_bounds';
          if (ev.landing_pos) {
            this.fx.triggerLanding(ev.landing_pos[0], ev.landing_pos[2], isIn);
          }
          const s0 = ev.score?.[0] ?? 0;
          const s1 = ev.score?.[1] ?? 0;
          const maxS = Math.max(s0, s1);
          const diff = Math.abs(s0 - s1);
          const isBigPoint = hasEndEvent || (maxS >= 20 && diff >= 1) || maxS >= 29;
          this.sound.playPoint({ isInBounds: isIn, isBigPoint });
        }
      }
    }

    this.lastFrameIdxForEvents = fIdx;
  }

  _renderCurrentFrame(dt, allowLiveTriggers = true) {
    if (!this.adapter) return;
    const snap = this.adapter.sample(this.framePos);
    const fIdx = snap.frameIndex;

    if (snap.isTeleport) {
      this.fx.clearTrail();
      this.cameraRig.clearShake();
      this.hitStopRemaining = 0;
    }

    if (allowLiveTriggers && this.isPlaying) {
      this._processLiveEvents(fIdx);
    } else {
      this.lastFrameIdxForEvents = fIdx;
    }

    // Update shuttle & ground height projection dot
    this.shuttleSys.update({
      shuttle: snap.shuttle,
      target: snap.activeTarget,
      camera: this.camera,
      dt: this.isPlaying ? dt * this.speed : dt,
      isTeleport: snap.isTeleport,
      timeSec: this.elapsed,
    });

    // Update stylized players via read-only adapted player snapshots
    for (let i = 0; i < 2; i++) {
      const pSnap = snap.players[i];
      this.players[i].update({
        pState: pSnap,
        activeShot: pSnap.activeShot,
        nextShot: pSnap.nextShot,
        shuttle: snap.shuttle,
        timeSec: this.elapsed,
        sampleTime: snap.timeSec,
        dt,
        isTeleport: snap.isTeleport,
        frameIdx: fIdx,
      });
    }

    // Update manga FX (speed-colored ribbon trail, shockwaves, speed lines, sparks, ripples)
    this.fx.update({
      shuttle: snap.shuttle,
      camera: this.camera,
      dt,
      isTeleport: snap.isTeleport,
      isPlaying: this.isPlaying && !this.hud.isScrubbing,
    });

    // Update existing HUD without modifying its contract, and sync wall scoreboard
    const hudInfo = this.hud.update(snap.rawSample);
    if (hudInfo) {
      const sn = hudInfo.scoreSnapshot;
      const spdRounded = Math.round(hudInfo.lastShotSpeedKmh);
      const bKey = `${this.adapter.meta.matchId}-${sn.score[0]}-${sn.score[1]}-${sn.games[0]}-${sn.games[1]}-${sn.server}-${spdRounded}`;
      if (bKey !== this.lastArenaBoardKey) {
        this.lastArenaBoardKey = bKey;
        this.arena.scoreboard.update(
          this.adapter.players[0].name,
          this.adapter.players[1].name,
          sn.score,
          sn.games,
          sn.server,
          hudInfo.lastShotSpeedKmh
        );
      }
    }

    // Smooth cinema camera rig update
    this.cameraRig.update(dt, snap);
  }

  _animate() {
    requestAnimationFrame(() => this._animate());
    const rawDt = Math.min(0.05, this.clock.getDelta());
    this.elapsed += rawDt;

    if (this.adapter) {
      if (this.isPlaying && !this.hud.isScrubbing) {
        // Non-destructive visual-only hit-stop: briefly pause frame advancement
        // without altering timeline math; disabled automatically at >1.5x speed.
        if (this.hitStopRemaining > 0 && this.speed <= 1.5) {
          this.hitStopRemaining = Math.max(0, this.hitStopRemaining - rawDt);
        } else {
          this.hitStopRemaining = 0;
          this.framePos += rawDt * this.adapter.fps * this.speed;
          if (this.framePos >= this.adapter.totalFrames - 1) {
            if (this.portalView === 'landing') {
              // Loop demo match silently in the background while on Landing Portal
              this.framePos = 0;
              this.lastFrameIdxForEvents = -1;
              this.fx.clearTrail();
            } else {
              this.framePos = this.adapter.totalFrames - 1;
              this.isPlaying = false;
              this.hud.setPlaying(false);
            }
          }
        }
      } else {
        this.hitStopRemaining = 0;
      }
      this._renderCurrentFrame(rawDt, true);
    } else {
      this.cameraRig.update(rawDt, null);
    }

    this.arena.updateEffects(rawDt);
    this.renderer.render(this.scene, this.camera);
  }
}

window.addEventListener('DOMContentLoaded', () => {
  try {
    window.__badmintonApp = new BadmintonReplayApp();
  } catch (error) {
    console.error('3D 球馆初始化失败（环境可能不支持 WebGL）：', error);
    const loader = document.getElementById('loader-status');
    if (loader) {
      loader.textContent = '当前浏览器无法创建 WebGL 场景；回放渲染不可用，请回到教练室查看文字数据与比赛记录。';
      loader.classList.remove('hidden');
    }
    const portal = document.getElementById('landing-portal');
    if (portal) portal.style.pointerEvents = 'none';
  }
});
