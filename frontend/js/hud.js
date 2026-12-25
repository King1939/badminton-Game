import { COURT, PLAYER_STATES, POINT_REASON_LABELS, SHOT_LABELS, TEAM_COLORS } from './constants.js';

/**
 * Japanese Sports Anime / Modern Editorial HUD Controller.
 * Manages:
 * - Top-center compact broadcast scoreboard with score-pop animation & rally index
 * - Collapsible left/right tactical drawers (player status, speedometer, 2D landing heatmap)
 * - Custom slim bottom playback bar with key event markers & rally jumping
 * - Pure spectator mode (H), heatmap toggle (T), and drawer collapse (B)
 */
export class ReplayHUD {
  constructor(callbacks) {
    this.cb = callbacks;
    this.replay = null;
    this.isScrubbing = false;
    this.lastBannerKey = null;
    this.lastScoreKey = null;
    this.prevPoints = [0, 0];

    this.heatmapMode = 'rally'; // 'rally' | 'match'
    this.heatmapVisible = true;
    this.panelsCollapsed = false;
    this.hudHidden = false;

    this._rallies = [];
    this._allLandings = [];
    this._lastHeatmapKey = '';

    this.el = this._bindElements();
    this._bindEvents();
  }

  _bindElements() {
    const $ = (id) => document.getElementById(id);
    return {
      // Top Scoreboard
      matchTitle: $('match-title'),
      matchMetaBadge: $('match-meta-badge'),
      p0Name: $('p0-name'),
      p1Name: $('p1-name'),
      p0CardName: $('p0-card-name'),
      p1CardName: $('p1-card-name'),
      p0Games: $('p0-games'),
      p1Games: $('p1-games'),
      p0Points: $('p0-points'),
      p1Points: $('p1-points'),
      p0ServeDot: $('p0-serve-dot'),
      p1ServeDot: $('p1-serve-dot'),
      gameLabel: $('game-label'),
      rallyLabel: $('rally-label'),

      // Left Drawer: Player Live Status Cards
      p0StamBar: $('p0-stamina-bar'),
      p0StamVal: $('p0-stamina-val'),
      p0State: $('p0-state-badge'),
      p0MoveSpeed: $('p0-move-speed'),
      p0ShotTag: $('p0-shot-tag'),
      p1StamBar: $('p1-stamina-bar'),
      p1StamVal: $('p1-stamina-val'),
      p1State: $('p1-state-badge'),
      p1MoveSpeed: $('p1-move-speed'),
      p1ShotTag: $('p1-shot-tag'),

      // Right Drawer: Speedometer & 2D Heatmap
      speedVal: $('speed-val'),
      speedPeak: $('speed-peak'),
      rallySpeedPeak: $('rally-speed-peak'),
      shotPill: $('shot-pill'),
      mishitBadge: $('mishit-badge'),
      heatmapCard: $('heatmap-card'),
      heatmapCanvas: $('landing-heatmap'),
      heatmapCount: $('heatmap-count'),
      btnHmRally: $('btn-hm-rally'),
      btnHmMatch: $('btn-hm-match'),

      // Toast Banner
      eventToast: $('event-toast'),
      eventToastTitle: $('event-toast-title'),
      eventToastSub: $('event-toast-sub'),

      // Bottom Transport Bar
      btnPlay: $('btn-play'),
      iconPlay: $('icon-play'),
      iconPause: $('icon-pause'),
      btnRestart: $('btn-restart'),
      btnPrevRally: $('btn-prev-rally'),
      btnNextRally: $('btn-next-rally'),
      btnPrev: $('btn-prev'),
      btnNext: $('btn-next'),
      btnToggleHeatmap: $('btn-toggle-heatmap'),
      btnTogglePanels: $('btn-toggle-panels'),
      btnHideHud: $('btn-hide-hud'),
      btnRestoreHud: $('btn-restore-hud'),
      collapseChips: document.querySelectorAll('[data-toggle-panels]'),

      timeCurrent: $('time-current'),
      timeTotal: $('time-total'),
      frameInfo: $('frame-info'),
      timelineTrack: $('timeline-track'),
      timelineProgress: $('timeline-progress'),
      timelineThumb: $('timeline-thumb'),
      timelineMarkers: $('timeline-markers'),
      timelineTooltip: $('timeline-tooltip'),
      speedBtns: document.querySelectorAll('.speed-btn'),
      camBtns: document.querySelectorAll('.cam-btn'),

      // Legacy Side Drawer (hidden in embedded mode, kept non-breaking)
      drawer: $('side-drawer'),
      btnToggleDrawer: $('btn-toggle-drawer'),
      btnCloseDrawer: $('btn-close-drawer'),
      replaySelect: $('replay-select'),
      btnRefreshLists: $('btn-refresh-lists'),
      btnLoadSelectedReplay: $('btn-load-replay'),
      portalReplaySelect: $('portal-replay-select'),
      portalReplayCount: $('portal-replay-count'),
      portalLoadReplay: $('portal-load-replay'),
      portalRefreshReplays: $('portal-refresh-replays'),
      fileReplayInput: $('file-replay-input'),
      // Optional legacy elements (AI match builder is removed from replay browser)
      p0BotSelect: $('p0-bot-select'),
      p1BotSelect: $('p1-bot-select'),
      p0FileInput: $('p0-file-input'),
      p1FileInput: $('p1-file-input'),
      p0FileName: $('p0-file-name'),
      p1FileName: $('p1-file-name'),
      inputSeed: $('input-seed'),
      btnRandSeed: $('btn-rand-seed'),
      selectBestOf: $('select-best-of'),
      btnRunMatch: $('btn-run-match'),
      matchStatus: $('match-status'),

      dropOverlay: $('drop-overlay'),
      loaderStatus: $('loader-status'),
    };
  }

  _bindEvents() {
    this.el.btnPlay?.addEventListener('click', () => this.cb.onTogglePlay());
    this.el.btnRestart?.addEventListener('click', () => this.cb.onRestart());
    this.el.btnPrev?.addEventListener('click', () => this.cb.onStep(-1));
    this.el.btnNext?.addEventListener('click', () => this.cb.onStep(1));
    this.el.btnPrevRally?.addEventListener('click', () => this.cb.onJumpRally?.(-1));
    this.el.btnNextRally?.addEventListener('click', () => this.cb.onJumpRally?.(1));

    this.el.speedBtns.forEach((btn) => {
      btn.addEventListener('click', () => {
        const s = Number(btn.dataset.speed);
        this.setActiveSpeed(s);
        this.cb.onSetSpeed(s);
      });
    });

    this.el.camBtns.forEach((btn) => {
      btn.addEventListener('click', () => {
        const mode = btn.dataset.cam;
        this.setActiveCamera(mode);
        this.cb.onSetCamera(mode);
      });
    });

    // Heatmap range switch (Current Rally / Full Match)
    this.el.btnHmRally?.addEventListener('click', () => this.setHeatmapMode('rally'));
    this.el.btnHmMatch?.addEventListener('click', () => this.setHeatmapMode('match'));

    // Utility toggles
    this.el.btnToggleHeatmap?.addEventListener('click', () => this.toggleHeatmap());
    this.el.btnTogglePanels?.addEventListener('click', () => this.togglePanels());
    this.el.collapseChips?.forEach((btn) => {
      btn.addEventListener('click', () => this.togglePanels());
    });
    this.el.btnHideHud?.addEventListener('click', () => this.toggleHudHidden());
    this.el.btnRestoreHud?.addEventListener('click', () => this.setHudHidden(false));

    // Custom slim timeline scrubbing (pointer events)
    const scrubToEvent = (ev) => {
      const rect = this.el.timelineTrack.getBoundingClientRect();
      const ratio = Math.max(0, Math.min(1, (ev.clientX - rect.left) / Math.max(1, rect.width)));
      this.cb.onSeekRatio(ratio);
      this._updateTooltip(ev, ratio);
    };

    this.el.timelineTrack.addEventListener('pointerdown', (ev) => {
      this.isScrubbing = true;
      this.el.timelineTrack.setPointerCapture(ev.pointerId);
      scrubToEvent(ev);
    });
    this.el.timelineTrack.addEventListener('pointermove', (ev) => {
      const rect = this.el.timelineTrack.getBoundingClientRect();
      const ratio = Math.max(0, Math.min(1, (ev.clientX - rect.left) / Math.max(1, rect.width)));
      this._updateTooltip(ev, ratio);
      if (this.isScrubbing) {
        this.cb.onSeekRatio(ratio);
      }
    });
    this.el.timelineTrack.addEventListener('pointerup', (ev) => {
      if (this.isScrubbing) {
        this.isScrubbing = false;
        this.el.timelineTrack.releasePointerCapture(ev.pointerId);
      }
    });
    this.el.timelineTrack.addEventListener('pointerleave', () => {
      if (!this.isScrubbing) {
        this.el.timelineTooltip.classList.add('hidden');
      }
    });

    // Legacy side drawer bindings (safe if hidden)
    this.el.btnToggleDrawer?.addEventListener('click', () => {
      this.el.drawer?.classList.toggle('open');
    });
    this.el.btnCloseDrawer?.addEventListener('click', () => {
      this.el.drawer?.classList.remove('open');
    });
    this.el.btnRefreshLists?.addEventListener('click', () => this.cb.onRefreshServerLists());
    this.el.btnLoadSelectedReplay?.addEventListener('click', () => {
      const val = this.el.replaySelect?.value;
      if (val) this.cb.onLoadReplayByName(val);
    });
    this.el.portalLoadReplay?.addEventListener('click', () => {
      const val = this.el.portalReplaySelect?.value;
      if (val) this.cb.onLoadReplayByName(val);
    });
    this.el.portalRefreshReplays?.addEventListener('click', () => this.cb.onRefreshServerLists());
    this.el.portalReplaySelect?.addEventListener('change', () => {
      if (this.el.replaySelect) this.el.replaySelect.value = this.el.portalReplaySelect.value;
    });
    this.el.replaySelect?.addEventListener('change', () => {
      if (this.el.portalReplaySelect) this.el.portalReplaySelect.value = this.el.replaySelect.value;
    });
    this.el.fileReplayInput?.addEventListener('change', (ev) => {
      const file = ev.target.files?.[0];
      if (file) this.cb.onLoadLocalFile(file);
      ev.target.value = '';
    });
    this.el.p0FileInput?.addEventListener('change', () => {
      const f = this.el.p0FileInput.files?.[0];
      if (this.el.p0FileName) this.el.p0FileName.textContent = f ? `已选: ${f.name}` : '未上传本地文件';
    });
    this.el.p1FileInput?.addEventListener('change', () => {
      const f = this.el.p1FileInput.files?.[0];
      if (this.el.p1FileName) this.el.p1FileName.textContent = f ? `已选: ${f.name}` : '未上传本地文件';
    });
    this.el.btnRandSeed?.addEventListener('click', () => {
      if (this.el.inputSeed) this.el.inputSeed.value = String(Math.floor(Math.random() * 100000));
    });
    this.el.btnRunMatch?.addEventListener('click', async () => {
      await this.cb.onRunNewMatch({
        p0Bot: this.el.p0BotSelect?.value,
        p1Bot: this.el.p1BotSelect?.value,
        p0File: this.el.p0FileInput?.files?.[0] || null,
        p1File: this.el.p1FileInput?.files?.[0] || null,
        seed: parseInt(this.el.inputSeed?.value, 10) || 42,
        bestOf: parseInt(this.el.selectBestOf?.value, 10) || 1,
      });
    });

    // Global drag-and-drop JSON replay
    let dragCounter = 0;
    window.addEventListener('dragenter', (ev) => {
      ev.preventDefault();
      dragCounter++;
      this.el.dropOverlay?.classList.add('visible');
    });
    window.addEventListener('dragover', (ev) => {
      ev.preventDefault();
    });
    window.addEventListener('dragleave', () => {
      dragCounter = Math.max(0, dragCounter - 1);
      if (dragCounter === 0) this.el.dropOverlay?.classList.remove('visible');
    });
    window.addEventListener('drop', (ev) => {
      ev.preventDefault();
      dragCounter = 0;
      this.el.dropOverlay?.classList.remove('visible');
      const file = ev.dataTransfer?.files?.[0];
      if (file) this.cb.onLoadLocalFile(file);
    });
  }

  // =========================================================================
  // UI STATE TOGGLES (Bidirectionally synced with keyboard shortcuts)
  // =========================================================================
  setHeatmapMode(mode) {
    this.heatmapMode = mode === 'match' ? 'match' : 'rally';
    this.el.btnHmRally?.classList.toggle('active', this.heatmapMode === 'rally');
    this.el.btnHmMatch?.classList.toggle('active', this.heatmapMode === 'match');
    this._lastHeatmapKey = '';
  }

  setHeatmapVisible(visible) {
    this.heatmapVisible = Boolean(visible);
    this.el.heatmapCard?.classList.toggle('is-hidden', !this.heatmapVisible);
    this.el.btnToggleHeatmap?.classList.toggle('active', this.heatmapVisible);
    if (this.heatmapVisible && this.panelsCollapsed) {
      this.setPanelsCollapsed(false);
    }
  }

  toggleHeatmap() {
    this.setHeatmapVisible(!this.heatmapVisible);
  }

  setPanelsCollapsed(collapsed) {
    this.panelsCollapsed = Boolean(collapsed);
    document.body.classList.toggle('panels-collapsed', this.panelsCollapsed);
    this.el.btnTogglePanels?.classList.toggle('active', !this.panelsCollapsed);
  }

  togglePanels() {
    this.setPanelsCollapsed(!this.panelsCollapsed);
  }

  setHudHidden(hidden) {
    this.hudHidden = Boolean(hidden);
    document.body.classList.toggle('hud-hidden', this.hudHidden);
    this.el.btnHideHud?.classList.toggle('active', this.hudHidden);
  }

  toggleHudHidden() {
    this.setHudHidden(!this.hudHidden);
  }

  // =========================================================================
  // REPLAY INDEXING (Rallies & Tactical Landing Points)
  // =========================================================================
  setReplay(replay) {
    this.replay = replay;
    this.lastBannerKey = null;
    this.lastScoreKey = null;
    this.prevPoints = [0, 0];
    this._lastHeatmapKey = '';

    this.el.matchTitle.textContent = replay.meta.match_id || replay.sourceLabel;
    if (this.el.matchMetaBadge) {
      this.el.matchMetaBadge.textContent = `Bo${replay.meta.best_of} · Seed ${replay.meta.seed}`;
    }

    const p0Name = replay.players[0].name;
    const p1Name = replay.players[1].name;
    this.el.p0Name.textContent = p0Name;
    this.el.p1Name.textContent = p1Name;
    if (this.el.p0CardName) this.el.p0CardName.textContent = p0Name;
    if (this.el.p1CardName) this.el.p1CardName.textContent = p1Name;

    this.el.timeTotal.textContent = this._formatTime(replay.duration);
    this.el.speedPeak.textContent = `全场 ${Math.round(replay.peakSpeedMs * 3.6)}`;

    this._buildRallyAndLandingIndex(replay);
    this._renderTimelineMarkers();
  }

  _buildRallyAndLandingIndex(replay) {
    this._rallies = [];
    this._allLandings = [];

    let rallyIdx = 0;
    let curStart = 0;
    let lastHitter = 0;

    const serveFrames = replay.serveEvents.map((e) => e.frame);
    const pointFrames = replay.pointEvents.map((e) => e.frame);

    // Build rally intervals from serve events (or fallback to point boundaries)
    if (serveFrames.length > 0) {
      for (let i = 0; i < serveFrames.length; i++) {
        const start = i === 0 ? 0 : Math.max(0, serveFrames[i] - 10);
        const end = i + 1 < serveFrames.length ? Math.max(start, serveFrames[i + 1] - 11) : replay.totalFrames - 1;
        this._rallies.push({ index: i + 1, startFrame: start, endFrame: end });
      }
    } else if (pointFrames.length > 0) {
      for (let i = 0; i < pointFrames.length; i++) {
        const end = pointFrames[i];
        this._rallies.push({ index: i + 1, startFrame: curStart, endFrame: end });
        curStart = Math.min(replay.totalFrames - 1, end + 1);
      }
    } else {
      this._rallies.push({ index: 1, startFrame: 0, endFrame: Math.max(0, replay.totalFrames - 1) });
    }

    const findRallyIndex = (frame) => {
      for (let i = this._rallies.length - 1; i >= 0; i--) {
        if (frame >= this._rallies[i].startFrame) return this._rallies[i].index;
      }
      return 1;
    };

    // Extract tactical landing / placement points for 2D heatmap
    for (const ev of replay.events) {
      rallyIdx = findRallyIndex(ev.frame);
      if (ev.type === 'serve' || ev.type === 'hit') {
        lastHitter = ev.player;
        if (Array.isArray(ev.target) && ev.target.length >= 2) {
          this._allLandings.push({
            frame: ev.frame,
            rallyIndex: rallyIdx,
            player: ev.player,
            x: ev.target[0],
            z: ev.target[1],
            isPointEnd: false,
            isSmash: ev.shot_type === 'SMASH' || (ev.speed || 0) >= 26,
          });
        }
      } else if (ev.type === 'point' && Array.isArray(ev.landing_pos) && ev.landing_pos.length >= 3) {
        this._allLandings.push({
          frame: ev.frame,
          rallyIndex: rallyIdx,
          player: lastHitter,
          x: ev.landing_pos[0],
          z: ev.landing_pos[2],
          isPointEnd: true,
          isInBounds: ev.reason === 'in_bounds',
        });
      }
    }
  }

  /** Returns the target frame index for jumping to previous (-1) or next (+1) rally. */
  getAdjacentRallyFrame(currentFrame, dir) {
    if (!this._rallies.length) return 0;
    let curIdx = 0;
    for (let i = this._rallies.length - 1; i >= 0; i--) {
      if (currentFrame >= this._rallies[i].startFrame) {
        curIdx = i;
        break;
      }
    }
    if (dir < 0) {
      // If more than 25 frames into current rally, jump to start of current rally first
      if (currentFrame - this._rallies[curIdx].startFrame > 25) {
        return this._rallies[curIdx].startFrame;
      }
      return this._rallies[Math.max(0, curIdx - 1)].startFrame;
    }
    return this._rallies[Math.min(this._rallies.length - 1, curIdx + 1)].startFrame;
  }

  _getCurrentRallyInfo(frameIdx) {
    for (let i = this._rallies.length - 1; i >= 0; i--) {
      if (frameIdx >= this._rallies[i].startFrame) {
        return this._rallies[i];
      }
    }
    return { index: 1, startFrame: 0, endFrame: 0 };
  }

  _getRallyPeakSpeedMs(rallyInfo, frameIdx) {
    if (!this.replay) return 0;
    let peak = 0;
    for (const ev of this.replay.events) {
      if (ev.frame < rallyInfo.startFrame) continue;
      if (ev.frame > frameIdx) break;
      if ((ev.type === 'hit' || ev.type === 'serve') && ev.speed > peak) {
        peak = ev.speed;
      }
    }
    return peak;
  }

  // =========================================================================
  // TIMELINE MARKERS & HOVER TOOLTIP
  // =========================================================================
  _renderTimelineMarkers() {
    const container = this.el.timelineMarkers;
    container.innerHTML = '';
    if (!this.replay || this.replay.totalFrames <= 1) return;
    const denom = this.replay.totalFrames - 1;

    for (const ev of this.replay.events) {
      let cls = '';
      if (ev.type === 'point') {
        cls = 'marker-point';
      } else if (ev.type === 'hit' && (ev.shot_type === 'SMASH' || (ev.speed || 0) >= 26)) {
        cls = 'marker-smash';
      } else if (ev.type === 'serve') {
        cls = 'marker-serve';
      } else if (ev.type === 'game_end' || ev.type === 'match_end') {
        cls = `marker-${ev.type}`;
      } else {
        continue;
      }

      const pct = Math.max(0, Math.min(100, (ev.frame / denom) * 100));
      const dot = document.createElement('div');
      dot.className = `timeline-marker ${cls}`;
      dot.style.left = `${pct}%`;
      container.appendChild(dot);
    }
  }

  _updateTooltip(ev, ratio) {
    if (!this.replay) return;
    const rect = this.el.timelineTrack.getBoundingClientRect();
    const frameIdx = Math.round(ratio * Math.max(0, this.replay.totalFrames - 1));
    const timeSec = this.replay.frames[frameIdx]?.[0] ?? 0;

    let nearEv = null;
    for (const e of this.replay.events) {
      if (Math.abs(e.frame - frameIdx) <= 5) {
        nearEv = e;
        if (e.type === 'point' || e.type === 'match_end') break;
      }
    }

    let text = `${this._formatTime(timeSec)}`;
    if (nearEv) {
      if (nearEv.type === 'point') {
        text += ` · 得分 P${nearEv.scorer + 1} (${POINT_REASON_LABELS[nearEv.reason] || nearEv.reason}) ${nearEv.score[0]}-${nearEv.score[1]}`;
      } else if (nearEv.type === 'hit') {
        text += ` · P${nearEv.player + 1} ${SHOT_LABELS[nearEv.shot_type]?.zh || nearEv.shot_type} ${Math.round((nearEv.speed || 0) * 3.6)} km/h`;
      } else if (nearEv.type === 'serve') {
        text += ` · P${nearEv.player + 1} 发球`;
      } else if (nearEv.type === 'game_end') {
        text += ` · 单局结束 ${nearEv.games_score[0]}:${nearEv.games_score[1]}`;
      } else if (nearEv.type === 'match_end') {
        text += ` · 比赛结束`;
      }
    }

    this.el.timelineTooltip.textContent = text;
    this.el.timelineTooltip.style.left = `${Math.max(48, Math.min(rect.width - 48, ratio * rect.width))}px`;
    this.el.timelineTooltip.classList.remove('hidden');
  }

  // =========================================================================
  // PLAYBACK & CONTROLS SYNC
  // =========================================================================
  setPlaying(isPlaying) {
    this.el.iconPlay?.classList.toggle('hidden', isPlaying);
    this.el.iconPause?.classList.toggle('hidden', !isPlaying);
    if (this.el.btnPlay) this.el.btnPlay.title = isPlaying ? '暂停 (Space)' : '播放 (Space)';
  }

  setActiveSpeed(speed) {
    this.el.speedBtns.forEach((btn) => {
      btn.classList.toggle('active', Number(btn.dataset.speed) === speed);
    });
  }

  setActiveCamera(mode) {
    this.el.camBtns.forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.cam === mode);
    });
  }

  setStatusMessage(msg, type = 'info') {
    if (this.el.matchStatus) {
      this.el.matchStatus.textContent = msg;
      this.el.matchStatus.className = `status-text status-${type}`;
    } else if (this.el.loaderStatus && msg) {
      // Replay-browser drawer no longer hosts #match-status; reuse loader pill briefly.
      clearTimeout(this._statusPillTimer);
      this.el.loaderStatus.textContent = msg;
      this.el.loaderStatus.classList.remove('hidden');
      this._statusPillTimer = setTimeout(() => {
        if (this.el.loaderStatus) this.el.loaderStatus.classList.add('hidden');
      }, type === 'err' ? 5200 : 2600);
    }
  }

  setLoaderStatus(msg, visible = true) {
    if (!this.el.loaderStatus) return;
    this.el.loaderStatus.textContent = msg;
    this.el.loaderStatus.classList.toggle('hidden', !visible);
  }

  populateReplays(items) {
    const targets = [
      { sel: this.el.replaySelect, button: this.el.btnLoadSelectedReplay },
      { sel: this.el.portalReplaySelect, button: this.el.portalLoadReplay },
    ].filter(({ sel }) => sel);
    const previousValues = new Map(targets.map(({ sel }) => [sel, sel.value]));
    const options = [];
    for (const item of items || []) {
      const value = typeof item === 'string'
        ? item
        : (item.id || item.filename || item.name || item.file);
      if (!value) continue;
      let display = typeof item === 'string'
        ? item
        : (item.name || item.filename || item.file || value);
      if (/^[0-9a-f]{64}(?:\.json)?$/i.test(display)) {
        display = `${display.slice(0, 8)}…${display.slice(-6)}`;
      }
      const details = [];
      if (typeof item === 'object') {
        if (item.source_label) details.push(item.source_label);
        if (Number.isFinite(item.size)) {
          const mb = item.size / (1024 * 1024);
          details.push(mb >= 1 ? `${mb.toFixed(1)} MB` : `${Math.max(1, Math.round(item.size / 1024))} KB`);
        }
        if (item.modified_at) {
          const modified = new Date(item.modified_at);
          if (!Number.isNaN(modified.getTime())) {
            details.push(modified.toLocaleString('zh-CN', {
              month: '2-digit',
              day: '2-digit',
              hour: '2-digit',
              minute: '2-digit',
            }));
          }
        }
      }
      options.push({
        value,
        text: details.length > 0 ? `${display} · ${details.join(' · ')}` : display,
        title: typeof item === 'object' && item.filename ? item.filename : display,
      });
    }

    const hasItems = options.length > 0;
    for (const { sel, button } of targets) {
      sel.innerHTML = '';
      sel.disabled = !hasItems;
      if (button) button.disabled = !hasItems;
      if (!hasItems) {
        const opt = document.createElement('option');
        opt.value = '';
        opt.textContent = '暂无已有回放，可导入本地 JSON';
        sel.appendChild(opt);
        continue;
      }
      for (const data of options) {
        const opt = document.createElement('option');
        opt.value = data.value;
        opt.textContent = data.text;
        opt.title = data.title;
        sel.appendChild(opt);
      }
      const previous = previousValues.get(sel);
      if (previous && options.some((option) => option.value === previous)) {
        sel.value = previous;
      } else {
        sel.selectedIndex = 0;
      }
    }
    if (this.el.portalReplayCount) {
      this.el.portalReplayCount.textContent = hasItems ? `${options.length} 个文件可选` : '暂无 JSON 文件';
    }
  }

  populateBots(items) {
    const selects = [this.el.p0BotSelect, this.el.p1BotSelect];
    for (let idx = 0; idx < selects.length; idx++) {
      const sel = selects[idx];
      if (!sel) continue;
      sel.innerHTML = '';
      if (!items || items.length === 0) continue;
      items.forEach((item) => {
        const path = typeof item === 'string' ? item : (item.path || item.file || item.name);
        const opt = document.createElement('option');
        opt.value = path;
        opt.textContent = path;
        sel.appendChild(opt);
      });
    }
  }

  // =========================================================================
  // PER-FRAME HUD UPDATE
  // =========================================================================
  update(sample) {
    if (!this.replay) return;
    const fIdx = sample.frameIndex;
    const ratio = this.replay.totalFrames > 1 ? sample.framePos / (this.replay.totalFrames - 1) : 0;

    // 1. Timeline & clock
    this.el.timelineProgress.style.width = `${ratio * 100}%`;
    this.el.timelineThumb.style.left = `${ratio * 100}%`;
    this.el.timeCurrent.textContent = this._formatTime(sample.t);
    if (this.el.frameInfo) {
      this.el.frameInfo.textContent = `#${fIdx}/${this.replay.totalFrames - 1}`;
    }

    // 2. Scoreboard & Rally indicator + score-pop animation
    const snap = this.replay.getScoreStateAt(fIdx);
    const rallyInfo = this._getCurrentRallyInfo(fIdx);
    const scoreKey = `${snap.score[0]}-${snap.score[1]}-${snap.games[0]}-${snap.games[1]}-${snap.server}-${snap.gameIndex}-${rallyInfo.index}`;
    if (scoreKey !== this.lastScoreKey) {
      this.lastScoreKey = scoreKey;
      this.el.p0Games.textContent = String(snap.games[0]);
      this.el.p1Games.textContent = String(snap.games[1]);
      this.el.p0Points.textContent = String(snap.score[0]);
      this.el.p1Points.textContent = String(snap.score[1]);
      this.el.p0ServeDot.classList.toggle('active', snap.server === 0);
      this.el.p1ServeDot.classList.toggle('active', snap.server === 1);
      this.el.gameLabel.textContent = `G${snap.gameIndex + 1}`;
      if (this.el.rallyLabel) {
        this.el.rallyLabel.textContent = `R${String(rallyInfo.index).padStart(2, '0')}`;
      }

      if (snap.score[0] > this.prevPoints[0]) this._triggerScorePop(this.el.p0Points);
      if (snap.score[1] > this.prevPoints[1]) this._triggerScorePop(this.el.p1Points);
      this.prevPoints = [snap.score[0], snap.score[1]];
    }

    // 3. Left Drawer: Player stamina (<30% warm amber warning), move speed & shot tag
    this._updateStamina(this.el.p0StamBar, this.el.p0StamVal, sample.players[0].stamina);
    this._updateStamina(this.el.p1StamBar, this.el.p1StamVal, sample.players[1].stamina);
    this.el.p0State.textContent = PLAYER_STATES[sample.players[0].state]?.label || '待机';
    this.el.p1State.textContent = PLAYER_STATES[sample.players[1].state]?.label || '待机';

    const p0Spd = Math.hypot(sample.players[0].vx || 0, sample.players[0].vz || 0);
    const p1Spd = Math.hypot(sample.players[1].vx || 0, sample.players[1].vz || 0);
    if (this.el.p0MoveSpeed) this.el.p0MoveSpeed.textContent = `${p0Spd.toFixed(1)} m/s`;
    if (this.el.p1MoveSpeed) this.el.p1MoveSpeed.textContent = `${p1Spd.toFixed(1)} m/s`;

    this._updatePlayerShotTag(0, fIdx, this.el.p0ShotTag);
    this._updatePlayerShotTag(1, fIdx, this.el.p1ShotTag);

    // 4. Right Drawer: Live Speedometer (latest shot initial speed + rally peak)
    const lastShot = this.replay.getLastShotAt(fIdx);
    const displaySpeedKmh = lastShot ? lastShot.speed * 3.6 : sample.shuttle.speed * 3.6;
    this.el.speedVal.textContent = `${Math.round(displaySpeedKmh)}`;
    this.el.speedVal.classList.toggle('speed-hot', displaySpeedKmh >= 90);

    const rallyPeakKmh = Math.round(this._getRallyPeakSpeedMs(rallyInfo, fIdx) * 3.6);
    if (this.el.rallySpeedPeak) {
      this.el.rallySpeedPeak.textContent = `回合峰值 ${rallyPeakKmh}`;
    }

    if (lastShot) {
      const meta = SHOT_LABELS[lastShot.shot_type] || { zh: lastShot.shot_type };
      const teamColor = TEAM_COLORS[lastShot.player]?.hex || '#E8533F';
      this.el.shotPill.textContent = `P${lastShot.player + 1} · ${meta.zh}`;
      this.el.shotPill.style.borderLeftColor = teamColor;
      this.el.shotPill.classList.remove('hidden');

      const showMishit = Boolean(lastShot.is_mishit && fIdx - lastShot.frame <= 75);
      this.el.mishitBadge?.classList.toggle('hidden', !showMishit);
    } else {
      this.el.shotPill.classList.add('hidden');
      this.el.mishitBadge?.classList.add('hidden');
    }

    // 5. Right Drawer: 2D Top-Down Court Landing Heatmap
    if (this.heatmapVisible && !this.panelsCollapsed && !this.hudHidden) {
      this._renderHeatmap(fIdx, rallyInfo.index);
    }

    // 6. Transient Point / Game / Match Banner
    const bannerEv = this.replay.getActiveBannerEvent(fIdx);
    if (bannerEv) {
      const bKey = `${bannerEv.type}-${bannerEv.frame}`;
      if (bKey !== this.lastBannerKey) {
        this.lastBannerKey = bKey;
        this._renderBanner(bannerEv);
      }
      this.el.eventToast.classList.add('visible');
    } else {
      this.lastBannerKey = null;
      this.el.eventToast.classList.remove('visible');
    }

    return {
      scoreSnapshot: snap,
      lastShotSpeedKmh: displaySpeedKmh,
    };
  }

  _triggerScorePop(el) {
    if (!el) return;
    el.classList.remove('score-pop');
    void el.offsetWidth; // Force reflow to restart pop animation
    el.classList.add('score-pop');
  }

  _updateStamina(barEl, valEl, value) {
    const clamped = Math.max(0, Math.min(100, value));
    barEl.style.width = `${clamped}%`;
    valEl.textContent = `${Math.round(clamped)}`;
    barEl.classList.toggle('low', clamped < 30);
  }

  _updatePlayerShotTag(playerId, fIdx, el) {
    if (!el) return;
    const shot = this.replay.getPlayerActiveShot(playerId, fIdx);
    if (shot && fIdx - shot.frame <= 90) {
      const meta = SHOT_LABELS[shot.shot_type] || { zh: shot.shot_type };
      el.textContent = meta.zh;
      el.classList.toggle('is-smash', shot.shot_type === 'SMASH');
      el.classList.remove('hidden');
    } else {
      el.classList.add('hidden');
    }
  }

  // =========================================================================
  // 2D TOP-DOWN COURT LANDING HEATMAP (Canvas 2D)
  // =========================================================================
  _renderHeatmap(fIdx, rallyIndex) {
    const canvas = this.el.heatmapCanvas;
    if (!canvas) return;

    const pts = [];
    for (let i = 0; i < this._allLandings.length; i++) {
      const pt = this._allLandings[i];
      if (pt.frame > fIdx) break;
      if (this.heatmapMode === 'rally' && pt.rallyIndex !== rallyIndex) continue;
      pts.push(pt);
    }

    const hmKey = `${this.heatmapMode}-${rallyIndex}-${pts.length}`;
    if (hmKey === this._lastHeatmapKey) return;
    this._lastHeatmapKey = hmKey;

    if (this.el.heatmapCount) {
      this.el.heatmapCount.textContent = `${pts.length} 点`;
    }

    const ctx = canvas.getContext('2d');
    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    // Warm oak apron background
    ctx.fillStyle = '#E6D6BE';
    ctx.fillRect(0, 0, w, h);

    // Court mapping: X in [-3.05, 3.05], Z in [-6.70, 6.70]
    const padX = 18;
    const padY = 14;
    const cw = w - padX * 2;
    const ch = h - padY * 2;

    const mapX = (x) => padX + ((x + COURT.DOUBLES_HALF_WIDTH) / (COURT.DOUBLES_HALF_WIDTH * 2)) * cw;
    const mapZ = (z) => padY + ((z + COURT.HALF_LENGTH) / (COURT.HALF_LENGTH * 2)) * ch;

    // Tournament green court mat (#2F8F76)
    ctx.fillStyle = '#2F8F76';
    ctx.fillRect(padX - 6, padY - 6, cw + 12, ch + 12);

    // Crisp white BWF lines
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.88)';
    ctx.lineWidth = 1.2;

    // Outer doubles rectangle
    ctx.strokeRect(padX, padY, cw, ch);

    // Singles sidelines
    const sxL = mapX(-COURT.SINGLES_HALF_WIDTH);
    const sxR = mapX(COURT.SINGLES_HALF_WIDTH);
    ctx.beginPath();
    ctx.moveTo(sxL, padY); ctx.lineTo(sxL, padY + ch);
    ctx.moveTo(sxR, padY); ctx.lineTo(sxR, padY + ch);

    // Short service lines
    const ssT = mapZ(-COURT.SHORT_SERVICE_Z);
    const ssB = mapZ(COURT.SHORT_SERVICE_Z);
    ctx.moveTo(padX, ssT); ctx.lineTo(padX + cw, ssT);
    ctx.moveTo(padX, ssB); ctx.lineTo(padX + cw, ssB);

    // Doubles long service lines
    const dlT = mapZ(-COURT.DOUBLES_LONG_SERVICE_Z);
    const dlB = mapZ(COURT.DOUBLES_LONG_SERVICE_Z);
    ctx.moveTo(padX, dlT); ctx.lineTo(padX + cw, dlT);
    ctx.moveTo(padX, dlB); ctx.lineTo(padX + cw, dlB);

    // Center service lines
    const cx = mapX(0);
    ctx.moveTo(cx, padY); ctx.lineTo(cx, ssT);
    ctx.moveTo(cx, ssB); ctx.lineTo(cx, padY + ch);
    ctx.stroke();

    // Dashed net line at Z = 0
    const netY = mapZ(0);
    ctx.save();
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.95)';
    ctx.lineWidth = 1.8;
    ctx.setLineDash([4, 3]);
    ctx.beginPath();
    ctx.moveTo(padX - 5, netY);
    ctx.lineTo(padX + cw + 5, netY);
    ctx.stroke();
    ctx.restore();

    // Draw soft heat halos + sharp landing dots
    for (let i = 0; i < pts.length; i++) {
      const pt = pts[i];
      const px = Math.max(6, Math.min(w - 6, mapX(pt.x)));
      const py = Math.max(6, Math.min(h - 6, mapZ(pt.z)));
      const isLatest = i === pts.length - 1;
      const rgb = pt.player === 0 ? '232, 83, 63' : '37, 99, 235';

      // Soft heat halo
      const haloR = pt.isPointEnd ? 15 : 11;
      const grad = ctx.createRadialGradient(px, py, 1, px, py, haloR);
      grad.addColorStop(0, `rgba(${rgb}, ${isLatest ? 0.55 : 0.34})`);
      grad.addColorStop(1, `rgba(${rgb}, 0)`);
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(px, py, haloR, 0, Math.PI * 2);
      ctx.fill();

      // Core landing dot
      ctx.fillStyle = pt.player === 0 ? '#E8533F' : '#2563EB';
      ctx.beginPath();
      ctx.arc(px, py, isLatest ? 4.2 : pt.isPointEnd ? 3.5 : 2.6, 0, Math.PI * 2);
      ctx.fill();

      // Crisp ring for latest or point-ending landing
      if (isLatest || pt.isPointEnd) {
        ctx.strokeStyle = isLatest ? '#F59E0B' : '#FFFFFF';
        ctx.lineWidth = isLatest ? 1.8 : 1.1;
        ctx.beginPath();
        ctx.arc(px, py, isLatest ? 6.2 : 4.6, 0, Math.PI * 2);
        ctx.stroke();
      }
    }
  }

  _renderBanner(ev) {
    const toast = this.el.eventToast;
    toast.classList.remove('toast-p0', 'toast-p1', 'toast-gold');
    if (ev.type === 'match_end') {
      const name = this.replay.players[ev.winner]?.name || `P${ev.winner + 1}`;
      this.el.eventToastTitle.textContent = `比赛结束 · ${name} 获胜`;
      this.el.eventToastSub.textContent = `总局分 ${ev.games_score[0]} : ${ev.games_score[1]}`;
      toast.classList.add('toast-gold');
    } else if (ev.type === 'game_end') {
      const name = this.replay.players[ev.game_winner]?.name || `P${ev.game_winner + 1}`;
      this.el.eventToastTitle.textContent = `第 ${ev.game_index + 1} 局结束 · ${name}`;
      this.el.eventToastSub.textContent = `局分 ${ev.score[0]} - ${ev.score[1]} · 大比分 ${ev.games_score[0]} : ${ev.games_score[1]}`;
      toast.classList.add('toast-gold');
    } else if (ev.type === 'side_switch') {
      this.el.eventToastTitle.textContent = '交换场地';
      this.el.eventToastSub.textContent = ev.reason === 'deciding_game_mid' ? '决胜局 11 分换边' : '局间休息换边';
    } else if (ev.type === 'point') {
      const name = this.replay.players[ev.scorer]?.name || `P${ev.scorer + 1}`;
      const reason = POINT_REASON_LABELS[ev.reason] || ev.reason;
      this.el.eventToastTitle.textContent = `${name} 得分 · ${reason}`;
      this.el.eventToastSub.textContent = `${ev.score[0]} - ${ev.score[1]} · 共 ${ev.rally_shots} 拍`;
      toast.classList.add(ev.scorer === 0 ? 'toast-p0' : 'toast-p1');
    }
  }

  _formatTime(sec) {
    const s = Math.max(0, sec || 0);
    const m = Math.floor(s / 60);
    const rem = s - m * 60;
    return `${m}:${rem.toFixed(2).padStart(5, '0')}`;
  }
}
