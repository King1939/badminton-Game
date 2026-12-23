import { PLAYER_STATES, POINT_REASON_LABELS, SHOT_LABELS, TEAM_COLORS } from './constants.js';

/**
 * Manages the broadcast-grade overlay HUD, timeline event markers, and New Match panel.
 */
export class ReplayHUD {
  constructor(callbacks) {
    this.cb = callbacks;
    this.replay = null;
    this.isScrubbing = false;
    this.lastBannerKey = null;
    this.lastScoreKey = null;
    this.el = this._bindElements();
    this._bindEvents();
  }

  _bindElements() {
    const $ = (id) => document.getElementById(id);
    return {
      // Scoreboard
      matchTitle: $('match-title'),
      matchMetaBadge: $('match-meta-badge'),
      p0Name: $('p0-name'),
      p1Name: $('p1-name'),
      p0Games: $('p0-games'),
      p1Games: $('p1-games'),
      p0Points: $('p0-points'),
      p1Points: $('p1-points'),
      p0ServeDot: $('p0-serve-dot'),
      p1ServeDot: $('p1-serve-dot'),
      gameLabel: $('game-label'),

      // Player telemetry cards
      p0StamBar: $('p0-stamina-bar'),
      p0StamVal: $('p0-stamina-val'),
      p0State: $('p0-state-badge'),
      p1StamBar: $('p1-stamina-bar'),
      p1StamVal: $('p1-stamina-val'),
      p1State: $('p1-state-badge'),

      // Live speed & shot pill
      speedVal: $('speed-val'),
      speedPeak: $('speed-peak'),
      shotPill: $('shot-pill'),
      mishitBadge: $('mishit-badge'),
      eventToast: $('event-toast'),
      eventToastTitle: $('event-toast-title'),
      eventToastSub: $('event-toast-sub'),

      // Transport bar
      btnPlay: $('btn-play'),
      iconPlay: $('icon-play'),
      iconPause: $('icon-pause'),
      btnRestart: $('btn-restart'),
      btnPrev: $('btn-prev'),
      btnNext: $('btn-next'),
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

      // Side drawer
      drawer: $('side-drawer'),
      btnToggleDrawer: $('btn-toggle-drawer'),
      btnCloseDrawer: $('btn-close-drawer'),
      replaySelect: $('replay-select'),
      btnRefreshLists: $('btn-refresh-lists'),
      btnLoadSelectedReplay: $('btn-load-replay'),
      fileReplayInput: $('file-replay-input'),

      // New match form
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

      // Drag drop overlay
      dropOverlay: $('drop-overlay'),
      loaderStatus: $('loader-status'),
    };
  }

  _bindEvents() {
    this.el.btnPlay.addEventListener('click', () => this.cb.onTogglePlay());
    this.el.btnRestart.addEventListener('click', () => this.cb.onRestart());
    this.el.btnPrev.addEventListener('click', () => this.cb.onStep(-1));
    this.el.btnNext.addEventListener('click', () => this.cb.onStep(1));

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

    // Timeline scrubbing (pointer events)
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

    // Side drawer toggle
    this.el.btnToggleDrawer.addEventListener('click', () => {
      this.el.drawer.classList.toggle('open');
    });
    this.el.btnCloseDrawer.addEventListener('click', () => {
      this.el.drawer.classList.remove('open');
    });

    this.el.btnRefreshLists.addEventListener('click', () => this.cb.onRefreshServerLists());
    this.el.btnLoadSelectedReplay.addEventListener('click', () => {
      const val = this.el.replaySelect.value;
      if (val) this.cb.onLoadReplayByName(val);
    });
    this.el.fileReplayInput.addEventListener('change', (ev) => {
      const file = ev.target.files?.[0];
      if (file) this.cb.onLoadLocalFile(file);
      ev.target.value = '';
    });

    // Uploaded .py bot display names
    this.el.p0FileInput.addEventListener('change', () => {
      const f = this.el.p0FileInput.files?.[0];
      this.el.p0FileName.textContent = f ? `已选: ${f.name}` : '未上传本地文件（使用下拉策略）';
    });
    this.el.p1FileInput.addEventListener('change', () => {
      const f = this.el.p1FileInput.files?.[0];
      this.el.p1FileName.textContent = f ? `已选: ${f.name}` : '未上传本地文件（使用下拉策略）';
    });

    this.el.btnRandSeed.addEventListener('click', () => {
      this.el.inputSeed.value = String(Math.floor(Math.random() * 100000));
    });

    this.el.btnRunMatch.addEventListener('click', async () => {
      const p0File = this.el.p0FileInput.files?.[0] || null;
      const p1File = this.el.p1FileInput.files?.[0] || null;
      const seed = parseInt(this.el.inputSeed.value, 10) || 42;
      const bestOf = parseInt(this.el.selectBestOf.value, 10) || 1;
      await this.cb.onRunNewMatch({
        p0Bot: this.el.p0BotSelect.value,
        p1Bot: this.el.p1BotSelect.value,
        p0File,
        p1File,
        seed,
        bestOf,
      });
    });

    // Global drag-and-drop JSON replay
    let dragCounter = 0;
    window.addEventListener('dragenter', (ev) => {
      ev.preventDefault();
      dragCounter++;
      this.el.dropOverlay.classList.add('visible');
    });
    window.addEventListener('dragover', (ev) => {
      ev.preventDefault();
    });
    window.addEventListener('dragleave', () => {
      dragCounter = Math.max(0, dragCounter - 1);
      if (dragCounter === 0) this.el.dropOverlay.classList.remove('visible');
    });
    window.addEventListener('drop', (ev) => {
      ev.preventDefault();
      dragCounter = 0;
      this.el.dropOverlay.classList.remove('visible');
      const file = ev.dataTransfer?.files?.[0];
      if (file) this.cb.onLoadLocalFile(file);
    });
  }

  _updateTooltip(ev, ratio) {
    if (!this.replay) return;
    const rect = this.el.timelineTrack.getBoundingClientRect();
    const frameIdx = Math.round(ratio * Math.max(0, this.replay.totalFrames - 1));
    const timeSec = this.replay.frames[frameIdx]?.[0] ?? 0;

    // Check nearby event within ±4 frames
    let nearEv = null;
    for (const e of this.replay.events) {
      if (Math.abs(e.frame - frameIdx) <= 4) {
        nearEv = e;
        if (e.type === 'point' || e.type === 'match_end') break;
      }
    }

    let text = `${timeSec.toFixed(2)}s · #${frameIdx}`;
    if (nearEv) {
      if (nearEv.type === 'serve') {
        text += ` · 发球 ${SHOT_LABELS[nearEv.shot_type]?.zh || nearEv.shot_type}`;
        text += ` · ${this._formatFaceAngle(nearEv)}`;
      } else if (nearEv.type === 'hit') {
        text += ` · P${nearEv.player} ${SHOT_LABELS[nearEv.shot_type]?.zh || nearEv.shot_type}`;
        text += ` · ${this._formatFaceAngle(nearEv)}`;
        if (nearEv.is_mishit) text += ' [MISHIT]';
      } else if (nearEv.type === 'point') {
        text += ` · 得分 P${nearEv.scorer} (${POINT_REASON_LABELS[nearEv.reason] || nearEv.reason}) ${nearEv.score[0]}-${nearEv.score[1]}`;
      } else if (nearEv.type === 'game_end') {
        text += ` · 单局结束 ${nearEv.games_score[0]}:${nearEv.games_score[1]}`;
      } else if (nearEv.type === 'match_end') {
        text += ` · 比赛结束 胜者 P${nearEv.winner}`;
      } else if (nearEv.type === 'side_switch') {
        text += ` · 换边`;
      }
    }

    this.el.timelineTooltip.textContent = text;
    this.el.timelineTooltip.style.left = `${Math.max(40, Math.min(rect.width - 40, ratio * rect.width))}px`;
    this.el.timelineTooltip.classList.remove('hidden');
  }

  setReplay(replay) {
    this.replay = replay;
    this.lastBannerKey = null;
    this.lastScoreKey = null;

    this.el.matchTitle.textContent = replay.meta.match_id || replay.sourceLabel;
    this.el.matchMetaBadge.textContent = `Bo${replay.meta.best_of} · Seed ${replay.meta.seed} · ${replay.sourceLabel}`;
    this.el.p0Name.textContent = replay.players[0].name;
    this.el.p1Name.textContent = replay.players[1].name;
    this.el.timeTotal.textContent = this._formatTime(replay.duration);
    this.el.speedPeak.textContent = `峰值 ${Math.round(replay.peakSpeedMs * 3.6)} km/h`;

    this._renderTimelineMarkers();
  }

  _renderTimelineMarkers() {
    const container = this.el.timelineMarkers;
    container.innerHTML = '';
    if (!this.replay || this.replay.totalFrames <= 1) return;
    const denom = this.replay.totalFrames - 1;

    for (const ev of this.replay.events) {
      if (ev.type !== 'serve' && ev.type !== 'hit' && ev.type !== 'point' && ev.type !== 'game_end' && ev.type !== 'match_end' && ev.type !== 'side_switch') {
        continue;
      }
      const pct = Math.max(0, Math.min(100, (ev.frame / denom) * 100));
      const dot = document.createElement('div');
      dot.className = `timeline-marker marker-${ev.type}`;
      if (ev.type === 'hit' && ev.is_mishit) {
        dot.classList.add('marker-mishit');
      }
      dot.style.left = `${pct}%`;
      dot.title = `${ev.type} @ ${ev.time?.toFixed(2) ?? 0}s`;
      container.appendChild(dot);
    }
  }

  setPlaying(isPlaying) {
    this.el.iconPlay.classList.toggle('hidden', isPlaying);
    this.el.iconPause.classList.toggle('hidden', !isPlaying);
    this.el.btnPlay.title = isPlaying ? '暂停 (Space)' : '播放 (Space)';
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
    }
  }

  setLoaderStatus(msg, visible = true) {
    if (!this.el.loaderStatus) return;
    this.el.loaderStatus.textContent = msg;
    this.el.loaderStatus.classList.toggle('hidden', !visible);
  }

  populateReplays(items) {
    const sel = this.el.replaySelect;
    sel.innerHTML = '';
    if (!items || items.length === 0) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = '暂无服务端回放（可拖入本地 JSON）';
      sel.appendChild(opt);
      return;
    }
    for (const item of items) {
      const name = typeof item === 'string' ? item : (item.filename || item.name || item.file || item.id);
      const opt = document.createElement('option');
      opt.value = name;
      if (typeof item === 'object' && item.players) {
        opt.textContent = `${name} (${item.players[0]?.name || 'P0'} vs ${item.players[1]?.name || 'P1'})`;
      } else {
        opt.textContent = name;
      }
      sel.appendChild(opt);
    }
  }

  populateBots(items) {
    const selects = [this.el.p0BotSelect, this.el.p1BotSelect];
    for (let idx = 0; idx < selects.length; idx++) {
      const sel = selects[idx];
      const prev = sel.value;
      sel.innerHTML = '';
      if (!items || items.length === 0) {
        const opt = document.createElement('option');
        opt.value = '';
        opt.textContent = '离线模式（请启动 backend/server.py）';
        sel.appendChild(opt);
        continue;
      }
      items.forEach((item, i) => {
        const path = typeof item === 'string' ? item : (item.path || item.file || item.name);
        const label = typeof item === 'string' ? item : (item.name || item.path || item.file);
        const opt = document.createElement('option');
        opt.value = path;
        opt.textContent = label;
        sel.appendChild(opt);
      });
      if (prev && [...sel.options].some((o) => o.value === prev)) {
        sel.value = prev;
      } else if (items.length > idx) {
        sel.selectedIndex = idx;
      }
    }
  }

  update(sample) {
    if (!this.replay) return;
    const fIdx = sample.frameIndex;
    const ratio = this.replay.totalFrames > 1 ? sample.framePos / (this.replay.totalFrames - 1) : 0;

    // Progress bar & clock
    this.el.timelineProgress.style.width = `${ratio * 100}%`;
    this.el.timelineThumb.style.left = `${ratio * 100}%`;
    this.el.timeCurrent.textContent = this._formatTime(sample.t);
    this.el.frameInfo.textContent = `#${fIdx}/${this.replay.totalFrames - 1}`;

    // Scoreboard snapshot
    const snap = this.replay.getScoreStateAt(fIdx);
    const scoreKey = `${snap.score[0]}-${snap.score[1]}-${snap.games[0]}-${snap.games[1]}-${snap.server}-${snap.gameIndex}`;
    if (scoreKey !== this.lastScoreKey) {
      this.lastScoreKey = scoreKey;
      this.el.p0Games.textContent = String(snap.games[0]);
      this.el.p1Games.textContent = String(snap.games[1]);
      this.el.p0Points.textContent = String(snap.score[0]);
      this.el.p1Points.textContent = String(snap.score[1]);
      this.el.p0ServeDot.classList.toggle('active', snap.server === 0);
      this.el.p1ServeDot.classList.toggle('active', snap.server === 1);
      this.el.gameLabel.textContent = `G${snap.gameIndex + 1}`;
    }

    // Stamina & State cards
    this._updateStamina(this.el.p0StamBar, this.el.p0StamVal, sample.players[0].stamina);
    this._updateStamina(this.el.p1StamBar, this.el.p1StamVal, sample.players[1].stamina);
    this.el.p0State.textContent = PLAYER_STATES[sample.players[0].state]?.label || 'IDLE';
    this.el.p1State.textContent = PLAYER_STATES[sample.players[1].state]?.label || 'IDLE';

    // Shuttle speed (km/h) & active shot badge
    const speedKmh = sample.shuttle.speed * 3.6;
    this.el.speedVal.textContent = `${Math.round(speedKmh)}`;
    this.el.speedVal.classList.toggle('speed-hot', speedKmh >= 85);

    const lastShot = this.replay.getLastShotAt(fIdx);
    if (lastShot) {
      const meta = SHOT_LABELS[lastShot.shot_type] || { zh: lastShot.shot_type, color: '#38bdf8' };
      const teamColor = TEAM_COLORS[lastShot.player]?.hex || '#38bdf8';
      this.el.shotPill.textContent = `P${lastShot.player} · ${meta.zh} · ${this._formatFaceAngle(lastShot)}`;
      this.el.shotPill.style.borderColor = teamColor;
      this.el.shotPill.style.color = meta.color;
      this.el.shotPill.classList.remove('hidden');

      const faceAngle = this._normalizeFaceAngle(lastShot);
      this.el.shotPill.classList.toggle('face-open', faceAngle > 0);
      this.el.shotPill.classList.toggle('face-closed', faceAngle < 0);

      const showMishit = Boolean(lastShot.is_mishit && fIdx - lastShot.frame <= 75);
      this.el.mishitBadge.classList.toggle('hidden', !showMishit);
    } else {
      this.el.shotPill.classList.add('hidden');
      this.el.mishitBadge.classList.add('hidden');
    }

    // Event banner toast (point / side_switch / game_end / match_end)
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
      lastShotSpeedKmh: lastShot ? lastShot.speed * 3.6 : speedKmh,
    };
  }

  _updateStamina(barEl, valEl, value) {
    const clamped = Math.max(0, Math.min(100, value));
    barEl.style.width = `${clamped}%`;
    valEl.textContent = `${Math.round(clamped)}`;
    barEl.classList.toggle('low', clamped < 25);
    barEl.classList.toggle('warn', clamped >= 25 && clamped < 50);
  }

  _renderBanner(ev) {
    const toast = this.el.eventToast;
    toast.classList.remove('toast-p0', 'toast-p1', 'toast-gold');
    if (ev.type === 'match_end') {
      const name = this.replay.players[ev.winner]?.name || `P${ev.winner}`;
      this.el.eventToastTitle.textContent = `比赛结束 · ${name} 获胜`;
      this.el.eventToastSub.textContent = `总局分 ${ev.games_score[0]} : ${ev.games_score[1]}`;
      toast.classList.add('toast-gold');
    } else if (ev.type === 'game_end') {
      const name = this.replay.players[ev.game_winner]?.name || `P${ev.game_winner}`;
      this.el.eventToastTitle.textContent = `第 ${ev.game_index + 1} 局结束 · ${name}`;
      this.el.eventToastSub.textContent = `局分 ${ev.score[0]} - ${ev.score[1]} · 大比分 ${ev.games_score[0]} : ${ev.games_score[1]}`;
      toast.classList.add('toast-gold');
    } else if (ev.type === 'side_switch') {
      this.el.eventToastTitle.textContent = '交换场地';
      this.el.eventToastSub.textContent = ev.reason === 'deciding_game_mid' ? '决胜局 11 分换边' : '局间休息换边';
    } else if (ev.type === 'point') {
      const name = this.replay.players[ev.scorer]?.name || `P${ev.scorer}`;
      const reason = POINT_REASON_LABELS[ev.reason] || ev.reason;
      this.el.eventToastTitle.textContent = `${name} 得分 · ${reason}`;
      this.el.eventToastSub.textContent = `${ev.score[0]} - ${ev.score[1]} · 共 ${ev.rally_shots} 拍`;
      toast.classList.add(ev.scorer === 0 ? 'toast-p0' : 'toast-p1');
    }
  }

  _normalizeFaceAngle(ev) {
    const raw = Number(ev?.face_angle ?? 0);
    if (!Number.isFinite(raw)) return 0;
    return Math.max(-45, Math.min(45, raw));
  }

  _formatFaceAngle(ev) {
    const deg = Math.round(this._normalizeFaceAngle(ev));
    const signed = deg > 0 ? `+${deg}` : String(deg);
    return `拍面 ${signed}°`;
  }

  _formatTime(sec) {
    const s = Math.max(0, sec || 0);
    const m = Math.floor(s / 60);
    const rem = s - m * 60;
    return `${m}:${rem.toFixed(2).padStart(5, '0')}`;
  }
}
