const app = {
  model: null,
  view: 'home',
  campaignTab: 'stages',
  clubTab: 'workshop',
  selectedAthlete: null,
  editingLineup: null,
  activeStage: null,
  prepContext: null,
  pendingImport: null,
  modalView: null,
  coachSession: null,
  coachDrafts: {},
  coachCancelArmed: false,
  reopenCoachSession: false,
  lastResult: null,
  dailySeedInput: '',
  labDraft: null,
  labResult: null,
  knownUnlockedAchievements: null,
  lastResources: null,
  lastRenderedView: null,
};

const $ = (selector) => document.querySelector(selector);
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;',
}[char]));
const state = () => app.model?.state;
const content = () => app.model.content;
const typeInfo = (key) => content().types.find((item) => item.key === key) || {};
const qualityInfo = (key) => content().qualities.find((item) => item.key === key) || {};
const tacticInfo = (key) => content().tactics.find((item) => item.key === key) || {};
const athleteById = (id) => state()?.roster.find((item) => item.id === id);
const racketInfo = (key) => (content().equipment?.rackets || []).find((item) => item.key === key) || null;
const tensionInfo = (key) => (content().equipment?.tensions || []).find((item) => item.key === key) || null;
const modifierInfo = (key) => (key && content().stage_modifiers?.[key]) ? content().stage_modifiers[key] : null;
const cupBuffInfo = (key) => (content().cup_buffs || []).find((item) => item.key === key) || null;

const SOFT_COUNTERS = { attack: 'control', control: 'counter', counter: 'attack' };
function tacticMatchup(myTactic, oppTactic) {
  if (!myTactic || !oppTactic || myTactic === oppTactic) return { cls: 'even', text: '战术均势' };
  if (SOFT_COUNTERS[myTactic] === oppTactic) return { cls: 'adv', text: '软克制优势' };
  return { cls: 'dis', text: '受对手软克制' };
}
function statSum(attrs) {
  return Object.values(attrs || {}).reduce((acc, v) => acc + (Number(v) || 0), 0);
}
function starStripHtml(earned, total = 3) {
  let out = '<span class="star-strip" aria-label="' + earned + '星">';
  for (let i = 0; i < total; i++) out += `<i class="${i < earned ? 'on' : 'off'}">★</i>`;
  return out + '</span>';
}
function equippedRacketCount(racketKey, excludeId = null) {
  return (state()?.roster || []).filter((a) => a.id !== excludeId && a.equipment?.racket === racketKey).length;
}
function ownedRacketCount(racketKey) {
  return Number(state()?.inventory?.rackets?.[racketKey] || 0);
}
function availableRacketStock(racketKey, forAthleteId = null) {
  return Math.max(0, ownedRacketCount(racketKey) - equippedRacketCount(racketKey, forAthleteId));
}
function totalStarsEarned() {
  return Object.values(state()?.stage_stars || {}).reduce((acc, arr) => acc + (Array.isArray(arr) ? arr.length : 0), 0);
}
function readyMilestonesCount() {
  const claimed = new Set(state()?.claimed_milestones || []);
  const chStars = app.model?.chapter_stars || {};
  return (content().chapter_milestones || []).filter((m) => !claimed.has(m.id) && Number(chStars[m.chapter] || chStars[String(m.chapter)] || 0) >= m.stars).length;
}
function readyAchievementsCount() {
  return (app.model?.achievements || []).filter((a) => a.unlocked && !a.claimed).length;
}
const traitInfo = (trait) => {
  if (!trait) return null;
  const table = content().traits;
  let found = null;
  if (typeof trait === 'string') {
    if (Array.isArray(table)) found = table.find((item) => item.key === trait);
    else if (table && typeof table === 'object') found = table[trait];
    return { name: found?.name || trait, description: found?.description || '' };
  }
  if (typeof trait === 'object') {
    if (trait.key) {
      if (Array.isArray(table)) found = table.find((item) => item.key === trait.key);
      else if (table && typeof table === 'object') found = table[trait.key];
    }
    return {
      name: trait.name || found?.name || trait.key || '',
      description: trait.description ?? found?.description ?? '',
    };
  }
  return null;
};

const SERVE_PLAN_OPTIONS = [
  { key: 'auto', name: '自动发球' },
  { key: 'short', name: '短发球' },
  { key: 'long', name: '发后场高远' },
  { key: 'body', name: '追身发球' },
];
const RECEIVE_PLAN_OPTIONS = [
  { key: 'auto', name: '自动接发' },
  { key: 'net', name: '网前抢点' },
  { key: 'push', name: '推挑后场' },
  { key: 'attack', name: '接发抢攻' },
];
const INSTRUCTION_OPTIONS = [
  { key: 'balanced', name: '均衡执行' },
  { key: 'wide_move', name: '大范围调动' },
  { key: 'front_control', name: '网前控制' },
  { key: 'deep_stamina', name: '拉吊消耗' },
];

function planOptions(kind, fallback) {
  const source = content()?.[kind];
  if (Array.isArray(source) && source.length) {
    return source.map((item) => typeof item === 'string'
      ? { key: item, name: item }
      : { key: item.key || item.value, name: item.name || item.label || item.key || item.value });
  }
  if (source && typeof source === 'object' && !Array.isArray(source)) {
    return Object.entries(source).map(([key, val]) => ({
      key,
      name: typeof val === 'string' ? val : (val?.name || val?.label || key),
    }));
  }
  return fallback;
}
const serveOptions = () => planOptions('serve_plans', SERVE_PLAN_OPTIONS);
const receiveOptions = () => planOptions('receive_plans', RECEIVE_PLAN_OPTIONS);
const instructionOptions = () => planOptions('instructions', INSTRUCTION_OPTIONS);

function optionsHtml(options, current, dataAttrs) {
  return `<select ${dataAttrs}>${options.map((option) => `<option value="${esc(option.key)}" ${String(option.key) === String(current) ? 'selected' : ''}>${esc(option.name)}</option>`).join('')}</select>`;
}

function affixBox(affix, compact = false) {
  if (!affix) return '';
  const isLegacy = affix.category !== 'behavior' || affix.attribute != null || affix.value != null;
  const label = isLegacy ? '数值词条 · 旧版' : '行为词条';
  if (compact) {
    return `<div class="scout-affix"><b>${label} · ${esc(affix.name)}</b> · ${esc(affix.description)}</div>`;
  }
  return `<div class="trait-box affix-box"><b>${label} · ${esc(affix.name)}</b><p>${esc(affix.description)}</p><small>${isLegacy ? '旧版词条保留原属性记录，仅作纪念展示，不再预扣或叠加属性预算。' : '行为词条只影响场上决策与行为倾向，不预扣基础属性。'}</small></div>`;
}

const ATTR_COLORS = {
  power: '#E64833',
  speed: '#F59E0B',
  stamina: '#2F8F76',
  technique: '#2563EB',
  anticipation: '#8B5CF6',
  composure: '#0EA5E9',
};

const RACKET_COLORS = {
  blade_power: '#E64833',
  silk_control: '#2563EB',
  wing_speed: '#0EA5E9',
  fortress_arc: '#2F8F76',
  gilded_crest: '#D97706',
  apex_sovereign: '#9333EA',
};

function iconSvg(name) {
  const paths = {
    trophy: '<path d="M8 21h8m-4-4v4m-5-16h10v5a5 5 0 0 1-10 0V5zm-3 1h3v3a3 3 0 0 1-3-3zm13 0h3a3 3 0 0 1-3 3V6z"/>',
    racket: '<ellipse cx="14.5" cy="8.5" rx="4.5" ry="5.5" transform="rotate(35 14.5 8.5)"/><path d="M10.5 13.5L5 19m1.5-1.5l1 1"/>',
    bolt: '<path d="M13 2L4 14h7l-1 8 9-12h-7l1-8z"/>',
    shield: '<path d="M12 3l7 3v5c0 4.5-3 8.2-7 10-4-1.8-7-5.5-7-10V6l7-3z"/>',
    star: '<path d="M12 3l2.7 5.5 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.8 1-6.1-4.4-4.3 6.1-.9L12 3z"/>',
    chest: '<rect x="3" y="8" width="18" height="12" rx="2"/><path d="M3 12h18M10 12v3h4v-3M6 8V6a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v2"/>',
    flask: '<path d="M9 3h6m-5 0v5l-5 9a2 2 0 0 0 1.7 3h10.6a2 2 0 0 0 1.7-3l-5-9V3"/>',
    spark: '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3z"/>',
    check: '<path d="M5 13l4 4L19 7"/>',
  };
  return `<svg class="svg-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || paths.star}</svg>`;
}

function miniBarsHtml(attrs) {
  return `<div class="mini-bars">${content().attributes.map((attr) => {
    const val = Math.max(0, Math.min(100, Number(attrs?.[attr.key] || 0)));
    const c = ATTR_COLORS[attr.key] || '#2F8F76';
    return `<div class="mini-bar-item"><div class="mini-bar-top"><span>${esc(attr.short)}</span><b>${val}</b></div><div class="mini-bar-track"><i style="width:${val}%;--bar-c:${c}"></i></div></div>`;
  }).join('')}</div>`;
}

function renderRadarSvg(attrs, { size = 148, theme = 'dark', compareAttrs = null } = {}) {
  const keys = content().attributes.map((a) => a.key);
  const labels = content().attributes.map((a) => a.short);
  const cx = size / 2;
  const cy = size / 2;
  const r = size * 0.34;
  const point = (i, frac) => {
    const ang = -Math.PI / 2 + (i * Math.PI * 2) / 6;
    return [cx + Math.cos(ang) * r * frac, cy + Math.sin(ang) * r * frac];
  };
  const poly = (source) => keys.map((k, i) => {
    const v = Math.max(8, Math.min(100, Number(source?.[k] || 0))) / 100;
    const [x, y] = point(i, v);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(' ');
  const gridStroke = theme === 'dark' ? 'rgba(255,255,255,0.14)' : 'rgba(20,30,48,0.12)';
  const labelFill = theme === 'dark' ? '#CBD5E1' : '#5B687E';
  const fillMain = theme === 'dark' ? 'rgba(245,158,11,0.34)' : 'rgba(230,72,51,0.22)';
  const strokeMain = theme === 'dark' ? '#FBBF24' : '#E64833';
  const rings = [0.33, 0.66, 1.0].map((frac) => {
    const pts = keys.map((_, i) => point(i, frac).map((n) => n.toFixed(1)).join(',')).join(' ');
    return `<polygon points="${pts}" fill="none" stroke="${gridStroke}" stroke-width="1"/>`;
  }).join('');
  const axes = keys.map((_, i) => {
    const [x, y] = point(i, 1);
    return `<line x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="${gridStroke}" stroke-width="1"/>`;
  }).join('');
  const labelNodes = labels.map((lbl, i) => {
    const [x, y] = point(i, 1.24);
    return `<text x="${x.toFixed(1)}" y="${(y + 3).toFixed(1)}" text-anchor="middle" font-size="10" font-weight="800" fill="${labelFill}">${esc(lbl)}</text>`;
  }).join('');
  const comparePoly = compareAttrs
    ? `<polygon points="${poly(compareAttrs)}" fill="rgba(37,99,235,0.20)" stroke="#2563EB" stroke-width="1.5" stroke-dasharray="3 2"/>`
    : '';
  const dots = keys.map((k, i) => {
    const v = Math.max(8, Math.min(100, Number(attrs?.[k] || 0))) / 100;
    const [x, y] = point(i, v);
    return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.6" fill="${strokeMain}"/>`;
  }).join('');
  return `<div class="radar-wrap"><svg class="radar-svg" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" aria-hidden="true">${rings}${axes}${comparePoly}<polygon points="${poly(attrs)}" fill="${fillMain}" stroke="${strokeMain}" stroke-width="2"/>${dots}${labelNodes}</svg></div>`;
}

function toast(message, kind = 'info') {
  const node = document.createElement('div');
  node.className = `toast ${kind === 'error' ? 'error' : ''}`;
  node.textContent = message;
  $('#toast-stack').append(node);
  window.setTimeout(() => node.remove(), 3600);
}

function syncAchievementBaseline(model) {
  const list = Array.isArray(model?.achievements) ? model.achievements : [];
  app.knownUnlockedAchievements = new Set(list.filter((a) => a.unlocked).map((a) => a.id));
  const res = model?.state?.resources;
  app.lastResources = res ? { funds: Number(res.funds || 0), tickets: Number(res.tickets || 0) } : null;
}

function showAchievementPopup(ach, delayIndex = 0) {
  const stack = $('#achievement-stack');
  if (!stack || !ach) return;
  window.setTimeout(() => {
    const rw = ach.rewards || {};
    const chips = [];
    if (rw.funds) chips.push(`<span class="ach-popup-chip">+${rw.funds} 经费</span>`);
    if (rw.tickets) chips.push(`<span class="ach-popup-chip">+${rw.tickets} 球探券</span>`);
    const card = document.createElement('article');
    card.className = 'ach-popup';
    card.dataset.achPopupId = ach.id;
    card.innerHTML = `
      <div class="ach-popup-badge">${iconSvg('trophy')}</div>
      <div class="ach-popup-body">
        <span class="ach-popup-kicker">ACHIEVEMENT UNLOCKED · 成就达成</span>
        <h4 class="ach-popup-title">${esc(ach.title)}</h4>
        <div class="ach-popup-meta">${chips.join('')}</div>
      </div>
      <div class="ach-popup-actions">
        <button class="ach-popup-close" type="button" aria-label="关闭">✕</button>
        <button class="ach-popup-claim" type="button" data-action="claim-ach-popup" data-id="${esc(ach.id)}">领取</button>
      </div>
      <div class="ach-popup-bar"><i></i></div>`;

    let closed = false;
    let remaining = 6500;
    let startedAt = Date.now();
    let timer = 0;
    const dismiss = () => {
      if (closed) return;
      closed = true;
      window.clearTimeout(timer);
      card.classList.add('leaving');
      window.setTimeout(() => card.remove(), 260);
    };
    const startTimer = () => {
      startedAt = Date.now();
      timer = window.setTimeout(dismiss, remaining);
    };
    card.addEventListener('mouseenter', () => {
      window.clearTimeout(timer);
      remaining = Math.max(800, remaining - (Date.now() - startedAt));
    });
    card.addEventListener('mouseleave', () => {
      if (!closed) startTimer();
    });
    card.querySelector('.ach-popup-close')?.addEventListener('click', (e) => {
      e.stopPropagation();
      dismiss();
    });
    card.addEventListener('click', (e) => {
      if (e.target.closest('[data-action="claim-ach-popup"]') || e.target.closest('.ach-popup-close')) return;
      dismiss();
      closeModal();
      app.clubTab = 'honors';
      setView('club');
    });
    stack.append(card);
    startTimer();
  }, delayIndex * 350);
}

function checkNewAchievements(model) {
  const list = Array.isArray(model?.achievements) ? model.achievements : [];
  if (!app.knownUnlockedAchievements) {
    syncAchievementBaseline(model);
    return;
  }
  const newly = list.filter((a) => a.unlocked && !a.claimed && !app.knownUnlockedAchievements.has(a.id));
  newly.forEach((a, idx) => {
    app.knownUnlockedAchievements.add(a.id);
    showAchievementPopup(a, idx);
  });
}

function animateResourceDelta(nextResources) {
  if (!nextResources) {
    app.lastResources = null;
    return;
  }
  const prev = app.lastResources;
  app.lastResources = { funds: Number(nextResources.funds || 0), tickets: Number(nextResources.tickets || 0) };
  if (!prev) return;
  const pairs = [
    ['#res-funds', app.lastResources.funds - prev.funds],
    ['#res-tickets', app.lastResources.tickets - prev.tickets],
  ];
  for (const [sel, delta] of pairs) {
    if (!delta) continue;
    const node = $(sel);
    if (!node) continue;
    node.classList.remove('res-bump');
    void node.offsetWidth;
    node.classList.add('res-bump');
    const host = node.closest('.resource');
    if (host) {
      const chip = document.createElement('span');
      chip.className = `res-delta ${delta > 0 ? 'pos' : 'neg'}`;
      chip.textContent = delta > 0 ? `+${delta}` : `${delta}`;
      host.append(chip);
      window.setTimeout(() => chip.remove(), 1200);
    }
  }
}

function updateNavBadges() {
  const campaignBtn = document.querySelector('.nav-item[data-view="campaign"]');
  const clubBtn = document.querySelector('.nav-item[data-view="club"]');
  const setBadge = (btn, count) => {
    if (!btn) return;
    let dot = btn.querySelector('.nav-dot');
    if (count > 0) {
      if (!dot) {
        dot = document.createElement('i');
        dot.className = 'nav-dot';
        btn.append(dot);
      }
      dot.textContent = count > 9 ? '9+' : String(count);
    } else if (dot) {
      dot.remove();
    }
  };
  if (!state()) {
    setBadge(campaignBtn, 0);
    setBadge(clubBtn, 0);
    return;
  }
  setBadge(campaignBtn, readyMilestonesCount());
  setBadge(clubBtn, readyAchievementsCount());
}

async function refresh() {
  const response = await fetch('/api/game/state', { cache: 'no-store' });
  if (!response.ok) throw new Error('无法连接游戏服务。');
  app.model = await response.json();
  syncAchievementBaseline(app.model);
  if (!app.selectedAthlete && state()?.roster.length) app.selectedAthlete = state().roster[0].id;
  render();
}

async function command(type, payload, { loading = false } = {}) {
  const id = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}_${Math.random().toString(16).slice(2)}`;
  if (loading) $('#loading').hidden = false;
  try {
    const response = await fetch('/api/game/command', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id, type, payload }),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.error?.message || '操作失败，请稍后重试。');
    app.model = body;
    if (type === 'new_game' || type === 'import_save') {
      syncAchievementBaseline(body);
    } else {
      animateResourceDelta(body.state?.resources);
      checkNewAchievements(body);
    }
    if (state()?.roster.length && !athleteById(app.selectedAthlete)) app.selectedAthlete = state().roster[0].id;
    render();
    return body.result;
  } catch (error) {
    toast(error.message || '网络连接失败。', 'error');
    return null;
  } finally {
    if (loading) $('#loading').hidden = true;
  }
}

function setView(view) {
  app.view = view;
  render();
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

const titles = {
  home: ['COACH DESK', '教练室'],
  roster: ['ATHLETE ROSTER', '选手名册'],
  scout: ['SCOUTING BOARD', '球探招募'],
  campaign: ['TOURNAMENT & CAMPAIGN', '赛事征程'],
  club: ['WORKSHOP & HONORS', '工坊与荣誉'],
  history: ['MATCH ARCHIVE', '比赛记录'],
};

function render() {
  document.querySelectorAll('.nav-item').forEach((node) => {
    node.classList.toggle('active', node.dataset.view === app.view);
  });
  updateNavBadges();
  const [eyebrow, title] = titles[app.view] || titles.home;
  $('#page-eyebrow').textContent = eyebrow;
  $('#page-title').textContent = title;
  $('#res-funds').textContent = state() ? state().resources.funds : '—';
  $('#res-tickets').textContent = state() ? state().resources.tickets : '—';
  const container = $('#content');
  if (!app.model?.exists) {
    container.innerHTML = renderWelcome();
    return;
  }
  const viewKey = `${app.view}:${app.campaignTab}:${app.clubTab}`;
  if (app.view === 'roster') container.innerHTML = renderRoster();
  else if (app.view === 'scout') container.innerHTML = renderScout();
  else if (app.view === 'campaign') container.innerHTML = renderCampaign();
  else if (app.view === 'club') container.innerHTML = renderClub();
  else if (app.view === 'history') container.innerHTML = renderHistory();
  else container.innerHTML = renderHome();
  if (app.lastRenderedView !== viewKey) {
    app.lastRenderedView = viewKey;
    container.classList.remove('view-enter');
    void container.offsetWidth;
    container.classList.add('view-enter');
  }
}

function renderWelcome() {
  const error = app.model?.error ? `<div class="study-note">发现无法读取的存档：${esc(app.model.error)}。可以导入备份或开始新游戏。</div>` : '';
  return `<section class="welcome">
    <div>
      <span class="hero-tag">从青训营到全国总决赛</span>
      <h2>选中的人，<br>打出你的羽球。</h2>
      <p>你是一名新任教练。观察对手、安排三人的出场顺序、选择临场战术，再用比赛赢来的资源招募和培养选手。每一场胜负都会真实发生，也可以进入 3D 场馆逐拍复盘。</p>
      <div class="welcome-list">
        <div>四类打法 · 六项属性</div><div>五档品质 · 传奇赛场自适应</div>
        <div>固定种子 · 不靠反复重抽</div><div>本地存档 · 无付费抽取</div>
      </div>
    </div>
    <div class="welcome-card">
      <label for="coach-name">教练称谓</label>
      <input id="coach-name" maxlength="16" value="新晋教练" autocomplete="off">
      ${error}
      <button class="btn" data-action="create-game" style="width:100%;margin-top:6px">签订执教合同</button>
      <button class="btn ghost" data-action="pick-import" style="width:100%;margin-top:8px">导入已有存档</button>
    </div>
  </section>`;
}

function firstOpenStage() {
  return content().stages.find((stage) => !state().cleared.includes(stage.id));
}

function renderHome() {
  const cleared = state().cleared.length;
  const next = firstOpenStage();
  const chapterNumbers = [...new Set(content().stages.map((stage) => stage.chapter))].sort((a, b) => a - b);
  const activeChapter = next ? next.chapter : chapterNumbers[chapterNumbers.length - 1];
  const starters = defaultLineup()
    .map((entry) => athleteById(entry.athlete_id))
    .filter(Boolean)
    .slice(0, 3);
  const roster = starters.map((athlete) => athleteCard(athlete)).join('');
  const activeMatch = state().active_match;
  const resumeBanner = activeMatch?.session_id
    ? `<div class="resume-banner"><div><b>进行中 · ${esc(activeMatch.title || activeMatch.stage_id)}</b><span>大比分 ${(activeMatch.team_wins || [0, 0]).join(' : ')}（已打 ${(activeMatch.completed_games || []).length} 场）</span></div><button class="btn small" data-action="resume-coach-bench">返回教练席</button></div>`
    : '';
  const totalStars = totalStarsEarned();
  const maxStars = content().stages.length * 3;
  const readyMs = readyMilestonesCount();
  const readyAch = readyAchievementsCount();
  const activeCup = state().active_cup;
  const daily = app.model?.daily_challenge;
  const endlessBest = Number(state().club_stats?.endless_best_floor || 0);
  const unlockedEndless = state().cleared.includes('c4_05');
  return `
    ${resumeBanner}
    <section class="hero">
      <div class="hero-copy">
        <span class="hero-tag">${next ? `下一战 · ${{tutorial:'教学',normal:'正式',training:'训练',elite:'精英',boss:'首领'}[next.kind] || '正式'}` : '主线全通'}</span>
        <h2>${next ? esc(next.title) : '世界之巅'}</h2>
        <p>${next ? esc(next.subtitle) : '冲刺满星宝箱、巡回杯赛与无尽名人堂'}</p>
        <div class="hero-actions">
          ${next ? `<button class="btn" data-action="open-stage" data-id="${esc(next.id)}">赛前排阵</button>` : `<button class="btn" data-action="jump-campaign-tab" data-tab="endless">无尽名人堂</button>`}
          <button class="btn secondary" data-action="nav" data-view="roster">选手名册</button>
          <button class="btn ghost" data-action="jump-campaign-tab" data-tab="daily">${daily?.cleared ? '每日谜题 ✓' : '今日谜题'}</button>
        </div>
      </div>
      <div class="hero-art" aria-hidden="true">
        <span class="hero-ghost">${String(cleared + 1).padStart(2, '0')}</span>
        <div class="shuttle-art"><i></i><i></i><i></i><i></i><i></i><b></b></div>
      </div>
      <div class="hero-side">
        <div class="record-orbit"><b>${cleared}<small>/${content().stages.length}</small></b><span>关卡</span></div>
        <div class="hero-chapter">第 ${activeChapter} 章<b>${['青训营', '城市赛', '全国赛', '名人堂'][activeChapter - 1]}</b></div>
      </div>
    </section>

    <div class="home-dash">
      <button class="dash-tile ${readyMs > 0 ? 'highlight' : ''}" data-action="jump-campaign-tab" data-tab="stages">
        <div class="dash-top"><span class="dash-icon">${iconSvg('star')}</span>${readyMs > 0 ? `<span class="tag elite">可领 ${readyMs}</span>` : `<span class="tag">${Math.round(totalStars / maxStars * 100)}%</span>`}</div>
        <div class="dash-val">${totalStars}<small style="font-size:13px;color:var(--muted)"> / ${maxStars}</small></div>
        <div class="progress"><i style="width:${Math.round(totalStars / maxStars * 100)}%"></i></div>
        <span class="dash-lbl">主线星级 & 章节宝箱</span>
      </button>
      <button class="dash-tile ${activeCup ? 'highlight' : ''}" data-action="jump-campaign-tab" data-tab="cup">
        <div class="dash-top"><span class="dash-icon">${iconSvg('trophy')}</span><span class="tag ${activeCup ? 'elite' : ''}">${activeCup ? '进行中' : '6人轮换'}</span></div>
        <div class="dash-val">${activeCup ? esc(activeCup.rounds?.[activeCup.round_index]?.name || '杯赛') : `${Number(state().club_stats?.cup_titles || 0)} 冠`}</div>
        <span class="dash-lbl">${activeCup ? esc(activeCup.name) : '巡回杯赛'}</span>
      </button>
      <button class="dash-tile ${readyAch > 0 ? 'highlight' : ''}" data-action="jump-club-tab" data-tab="honors">
        <div class="dash-top"><span class="dash-icon">${iconSvg('chest')}</span>${readyAch > 0 ? `<span class="tag elite">可领 ${readyAch}</span>` : `<span class="tag">${(state().achievements_claimed || []).length}/${(content().achievements || []).length}</span>`}</div>
        <div class="dash-val">${readyAch > 0 ? `${readyAch} 项待领` : `${(state().achievements_claimed || []).length} 已达成`}</div>
        <span class="dash-lbl">俱乐部荣誉墙</span>
      </button>
      <button class="dash-tile ${daily && !daily.cleared ? 'highlight' : ''}" data-action="jump-campaign-tab" data-tab="${unlockedEndless ? 'endless' : 'daily'}">
        <div class="dash-top"><span class="dash-icon">${iconSvg('bolt')}</span><span class="tag">${unlockedEndless ? `最高 ${endlessBest} 层` : (daily?.cleared ? '已完成' : 'NEW')}</span></div>
        <div class="dash-val">${unlockedEndless ? `第 ${state().endless_floor || 1} 层` : '每日谜题'}</div>
        <span class="dash-lbl">${unlockedEndless ? '无尽名人堂' : esc(daily?.theme_name || '战术考题')}</span>
      </button>
    </div>

    <div class="section-head"><div><h3>当前首发</h3></div><button class="btn ghost small" data-action="nav" data-view="roster">全部 ${state().roster.length} 人</button></div>
    <div class="home-roster">${roster}</div>`;
}

function botBadgeInfo(athlete, quality) {
  if (athlete.bot === 'apex') {
    return { mark: 'X', ribbon: '旧版 ApexBot', title: 'ApexBot', desc: '旧版兼容内嵌控制器（早点拦截与抢点速胜）。' };
  }
  if (athlete.bot === 'tactician') {
    return { mark: 'T', ribbon: '旧版 TacticianBot', title: 'TacticianBot', desc: '旧版兼容内嵌控制器（抢点下压与读对手）。' };
  }
  if (quality.special) {
    return { mark: 'A', ribbon: quality.special, title: quality.special, desc: '传奇专属：约 2 倍速更新对手画像，针对性落点适应更强。' };
  }
  return null;
}

function athleteCard(athlete, extra = '') {
  const type = typeInfo(athlete.type);
  const quality = qualityInfo(athlete.quality);
  const badge = botBadgeInfo(athlete, quality);
  const selected = app.selectedAthlete === athlete.id ? 'selected' : '';
  const rk = athlete.equipment?.racket ? racketInfo(athlete.equipment.racket) : null;
  const dual = athlete.secondary_affix ? `<span class="equip-pill" style="background:rgba(245,158,11,0.16);color:#9A6700">${iconSvg('spark')} 双词条</span>` : '';
  return `<button class="athlete-card ${selected}" data-action="select-athlete" data-id="${esc(athlete.id)}" data-mark="${esc(type.mark)}" style="--type-color:${esc(type.color)};--quality-color:${esc(quality.color)}" ${extra}>
    <div class="card-top">
      <div class="type-seal">${esc(type.mark)}</div>
      <div><h4>${esc(athlete.name)}</h4><div class="sub">${esc(type.name)} · Lv.${athlete.level}</div></div>
      <span class="quality">${esc(quality.grade)} · ${esc(quality.name)}</span>
    </div>
    ${badge || rk || dual ? `<div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;position:relative;z-index:1">${badge ? `<span class="legend-ribbon" style="margin-top:0"><b>${esc(badge.mark)}</b>${esc(badge.ribbon)}</span>` : ''}${rk ? `<span class="equip-pill" style="margin-top:0">${iconSvg('racket')} ${esc(rk.name)}</span>` : ''}${dual}</div>` : ''}
    ${miniBarsHtml(athlete.attributes)}
    <div class="level-line"><span>上限 Lv.${quality.level_cap}</span><span>${athlete.attribute_points ? `★ 可加点 ${athlete.attribute_points}` : `${athlete.career?.wins || 0}胜/${athlete.career?.matches || 0}场`}</span></div>
  </button>`;
}

function renderRoster() {
  const athlete = athleteById(app.selectedAthlete) || state().roster[0];
  app.selectedAthlete = athlete.id;
  const type = typeInfo(athlete.type);
  const quality = qualityInfo(athlete.quality);
  const friendlyOpponents = state().roster.filter((item) => item.id !== athlete.id);
  const defaultTactic = type.tactic || 'control';
  const firstOpponent = friendlyOpponents[0];
  const opponentDefaultTactic = firstOpponent ? (typeInfo(firstOpponent.type).tactic || 'control') : 'control';
  const needed = 30 + (athlete.level - 1) * 16;
  const career = athlete.career || {};
  const cMatches = Number(career.matches || 0);
  const cWins = Number(career.wins || 0);
  const winPct = cMatches > 0 ? `${Math.round(cWins / cMatches * 100)}%` : '—';
  const eq = athlete.equipment || { racket: null, tension: 'medium' };
  const rackets = content().equipment?.rackets || [];
  const tensions = content().equipment?.tensions || [];
  const costs = content().training_costs || {};
  const minLv2 = Number(costs.secondary_affix_min_level || 8);
  const minWins2 = Number(costs.secondary_affix_min_wins || 3);
  const canUnlock2 = !athlete.secondary_affix && athlete.level >= minLv2 && cWins >= minWins2;

  const racketOptions = `<option value="">未装配球拍</option>` + rackets.map((rk) => {
    const owned = ownedRacketCount(rk.key);
    const avail = availableRacketStock(rk.key, athlete.id);
    const isMine = eq.racket === rk.key;
    if (!owned && !isMine) return '';
    return `<option value="${esc(rk.key)}" ${isMine ? 'selected' : ''} ${avail <= 0 && !isMine ? 'disabled' : ''}>${esc(rk.name)}（${avail}/${owned}）</option>`;
  }).join('');

  const attrs = content().attributes.map((attr) => {
    const current = athlete.attributes[attr.key];
    const can = athlete.attribute_points > 0 && current < 100;
    return `<div class="attr-row">
      <label data-tip="${esc(attr.description)}">${esc(attr.name)}</label>
      <div class="attr-bar"><i style="width:${current}%;background:${ATTR_COLORS[attr.key] || 'var(--gold)'}"></i></div>
      <b>${current}</b>
      <button class="plus-btn" data-action="train" data-athlete="${esc(athlete.id)}" data-attribute="${esc(attr.key)}" ${can ? '' : 'disabled'} title="+1">＋</button>
    </div>`;
  }).join('');

  const badge = botBadgeInfo(athlete, quality);
  const pills = [];
  if (athlete.trait) pills.push(`<span class="pill-badge trait" data-tip="${esc(athlete.trait.description)}">${iconSvg('bolt')} ${esc(athlete.trait.name)}</span>`);
  if (athlete.affix) {
    const isLegacy = athlete.affix.category !== 'behavior' || athlete.affix.attribute != null;
    pills.push(`<span class="pill-badge affix" data-tip="${esc(athlete.affix.description)}">${iconSvg('spark')} ${esc(athlete.affix.name)}${isLegacy ? '·旧' : ''}</span>`);
  }
  if (athlete.secondary_affix) {
    pills.push(`<span class="pill-badge gold" data-tip="${esc(athlete.secondary_affix.description)}">${iconSvg('spark')} ${esc(athlete.secondary_affix.name)}</span>`);
  } else {
    pills.push(`<span class="pill-badge locked" data-tip="Lv.${minLv2} 且正式 ${minWins2} 胜解锁（当前 Lv.${athlete.level} / ${cWins}胜）">+ 双词条槽</span>`);
  }
  if (badge) pills.push(`<span class="pill-badge gold" data-tip="${esc(badge.desc)}">${iconSvg('star')} ${esc(badge.ribbon)}</span>`);

  return `<div class="roster-layout">
    <div class="roster-board">
      <div class="section-head"><div><h3>我的名册</h3></div><span class="tag">${state().roster.length} / ${content().economy.roster_cap} 人</span></div>
      <div class="athlete-grid roster-list">${state().roster.map((item) => athleteCard(item)).join('')}</div>
    </div>
    <aside class="panel detail-panel dossier">
      <div class="detail-head">
        <div class="type-seal" style="background:${esc(type.color)}">${esc(type.mark)}</div>
        <div><h3>${esc(athlete.name)}</h3><p data-tip="${esc(type.description)}">${esc(type.name)}型 · ${esc(quality.name)} · Lv.${athlete.level}/${quality.level_cap}</p></div>
      </div>

      <div class="dossier-hero-visual">
        ${renderRadarSvg(athlete.attributes, { size: 148, theme: 'dark' })}
        <div class="career-grid">
          <div class="career-cell"><span>胜率</span><b>${cWins}/${cMatches} · ${winPct}</b></div>
          <div class="career-cell"><span>杀球极速</span><b>${career.max_smash_kmh ? `${career.max_smash_kmh}` : '—'} <small>km/h</small></b></div>
          <div class="career-cell"><span>最长连分</span><b>${career.best_streak || 0} 连</b></div>
        </div>
      </div>

      <div class="tag-pills">${pills.join('')}</div>

      <div class="level-line"><span>EXP ${athlete.xp}/${needed}</span><span>自由点 <b>${athlete.attribute_points}</b></span></div>
      <div class="progress" style="margin:6px 0 14px"><i style="width:${Math.min(100, athlete.xp / needed * 100)}%"></i></div>
      <div class="attr-list">${attrs}</div>

      <div class="dossier-section">
        <h4>${iconSvg('racket')} 球拍与穿线</h4>
        <div class="equip-grid">
          <label>球拍<select data-equip-field="racket" data-athlete="${esc(athlete.id)}">${racketOptions}</select></label>
          <label>磅数<select data-equip-field="tension" data-athlete="${esc(athlete.id)}">${tensions.map((t) => `<option value="${esc(t.key)}" ${t.key === (eq.tension || 'medium') ? 'selected' : ''}>${esc(t.name)}</option>`).join('')}</select></label>
        </div>
      </div>

      <div class="dossier-section">
        <h4>${iconSvg('bolt')} 特训营</h4>
        <div class="train-actions">
          <button class="btn small secondary" data-action="camp-train" data-athlete="${esc(athlete.id)}" ${athlete.level >= quality.level_cap ? 'disabled' : ''}>集训 +${costs.camp_xp_amount || 60}XP · ${costs.camp_xp_funds || 90}</button>
          <button class="btn small secondary" data-action="open-respec" data-athlete="${esc(athlete.id)}">洗点重塑 · ${costs.respec_funds || 80}</button>
          <button class="btn small secondary" data-action="open-retrain-affix" data-athlete="${esc(athlete.id)}" data-slot="primary">研习主词条 · ${costs.retrain_affix_funds || 120}</button>
          ${athlete.secondary_affix
            ? `<button class="btn small secondary" data-action="open-retrain-affix" data-athlete="${esc(athlete.id)}" data-slot="secondary">研习副词条 · ${costs.retrain_affix_funds || 120}</button>`
            : `<button class="btn small" data-action="open-unlock-secondary" data-athlete="${esc(athlete.id)}" ${canUnlock2 ? '' : 'disabled'}>解锁双词条 · ${costs.secondary_affix_funds || 280}</button>`}
        </div>
        <button class="btn ghost small" style="width:100%;margin-top:8px;color:#F6F3EC;border-color:rgba(255,255,255,0.24)" data-action="open-lab-for" data-athlete="${esc(athlete.id)}">${iconSvg('flask')} A/B 战术实验室对照</button>
      </div>

      ${friendlyOpponents.length ? `<details class="dossier-fold">
        <summary>队内切磋（自由对抗）</summary>
        <div class="friendly-box">
          <div class="friendly-grid" style="margin-top:0">
            <label>对手<select id="friendly-opponent">${friendlyOpponents.map((item) => `<option value="${esc(item.id)}">${esc(item.name)} · Lv.${item.level}</option>`).join('')}</select></label>
            <label>己方战术<select id="friendly-athlete-tactic">${content().tactics.map((tactic) => `<option value="${esc(tactic.key)}" ${tactic.key === defaultTactic ? 'selected' : ''}>${esc(tactic.name)}</option>`).join('')}</select></label>
            <label>对手战术<select id="friendly-opponent-tactic">${content().tactics.map((tactic) => `<option value="${esc(tactic.key)}" ${tactic.key === opponentDefaultTactic ? 'selected' : ''}>${esc(tactic.name)}</option>`).join('')}</select></label>
          </div>
          <button class="btn secondary small" data-action="play-friendly" data-athlete="${esc(athlete.id)}">开始切磋</button>
        </div>
      </details>` : ''}
    </aside>
  </div>`;
}

function renderScout() {
  const cards = state().scouts.map((candidate, slot) => {
    const type = typeInfo(candidate.type);
    const quality = qualityInfo(candidate.quality);
    const total = statSum(candidate.attributes);
    const pills = [];
    if (candidate.trait) pills.push(`<span class="pill-badge trait" data-tip="${esc(candidate.trait.description)}">${iconSvg('bolt')} ${esc(candidate.trait.name)}</span>`);
    if (candidate.affix) pills.push(`<span class="pill-badge affix" data-tip="${esc(candidate.affix.description)}">${iconSvg('spark')} ${esc(candidate.affix.name)}</span>`);
    if (quality.special) pills.push(`<span class="pill-badge gold" data-tip="传奇专属：2倍速对手画像学习与适应">${iconSvg('star')} ${esc(quality.special)}</span>`);
    return `<article class="scout-card" style="--type-color:${esc(type.color)};--quality-color:${esc(quality.color)}">
      <div class="card-top"><div class="type-seal">${esc(type.mark)}</div><div><div class="sub">${esc(type.name)}型 · 上限 Lv.${quality.level_cap}</div></div><span class="quality">${esc(quality.grade)} · ${esc(quality.name)}</span></div>
      <div style="display:flex;align-items:baseline;justify-content:space-between;margin-top:8px"><h3 style="margin:0">${esc(candidate.name)}</h3><span class="tag">总评 ${total}</span></div>
      <div class="scout-visual-row">
        ${renderRadarSvg(candidate.attributes, { size: 124, theme: 'light' })}
        <div class="scout-compact-stats">${content().attributes.map((attr) => `<div><span>${esc(attr.short)}</span><b>${candidate.attributes[attr.key]}</b></div>`).join('')}</div>
      </div>
      <div class="tag-pills" style="margin:6px 0 10px">${pills.join('')}</div>
      <div class="scout-buy"><div class="price">${candidate.recruit_cost} 经费<small>+ 1 球探券</small></div><button class="btn small" data-action="recruit" data-slot="${slot}">签约</button></div>
    </article>`;
  }).join('');
  const refreshLabel = state().free_scout_refresh > 0 ? `免费刷新 (${state().free_scout_refresh})` : `刷新 · ${content().economy.refresh_cost}`;
  return `<div class="scout-hero"><div><span class="eyebrow">SCOUTING BOARD</span><h2>球探候选</h2></div><button class="btn secondary" data-action="refresh-scouts">${refreshLabel}</button></div>
    <div class="scout-grid">${cards}</div>`;
}

const chapterNames = ['青训营 · 从第一拍开始', '城市赛 · 找到自己的节奏', '全国赛 · 完成最后的拼图', '名人堂 · 挑战世界之巅'];

function renderCampaign() {
  const activeMatch = state().active_match;
  const resumeBanner = activeMatch?.session_id
    ? `<div class="resume-banner"><div><b>团体赛场间进行中（${esc(activeMatch.title || activeMatch.stage_id)}）</b><span>已完成 ${(activeMatch.completed_games || []).length} 局，大比分 ${(activeMatch.team_wins || [0, 0]).join(' : ')}，可继续调整未打场次或换人。</span></div><button class="btn small" data-action="resume-coach-bench">返回场间教练席</button></div>`
    : '';
  const readyMs = readyMilestonesCount();
  const activeCup = state().active_cup;
  const daily = app.model?.daily_challenge;
  const subtabs = `<div class="subtabs">
    <button class="subtab-btn ${app.campaignTab === 'stages' ? 'active' : ''}" data-action="campaign-tab" data-tab="stages">主线 20 关${readyMs ? `<span class="subtab-pill">${readyMs}</span>` : ''}</button>
    <button class="subtab-btn ${app.campaignTab === 'cup' ? 'active' : ''}" data-action="campaign-tab" data-tab="cup">巡回杯赛（轮换）${activeCup ? '<span class="subtab-pill">进行中</span>' : ''}</button>
    <button class="subtab-btn ${app.campaignTab === 'endless' ? 'active' : ''}" data-action="campaign-tab" data-tab="endless">无尽名人堂</button>
    <button class="subtab-btn ${app.campaignTab === 'daily' ? 'active' : ''}" data-action="campaign-tab" data-tab="daily">每日战术谜题${daily && !daily.cleared ? '<span class="subtab-pill">NEW</span>' : ''}</button>
  </div>`;

  let body = '';
  if (app.campaignTab === 'cup') body = renderCupTab();
  else if (app.campaignTab === 'endless') body = renderEndlessTab();
  else if (app.campaignTab === 'daily') body = renderDailyTab();
  else body = renderStagesTab();
  return `<div class="campaign-wrap">${resumeBanner}${subtabs}${body}</div>`;
}

function renderStagesTab() {
  const chapterNumbers = [...new Set(content().stages.map((stage) => stage.chapter))].sort((a, b) => a - b);
  const chStarsMap = app.model?.chapter_stars || {};
  const claimedMs = new Set(state().claimed_milestones || []);
  return `<div class="campaign-line">${chapterNumbers.map((chapter) => {
    const stages = content().stages.filter((stage) => stage.chapter === chapter);
    const chStars = Number(chStarsMap[chapter] || chStarsMap[String(chapter)] || 0);
    const milestones = (content().chapter_milestones || []).filter((m) => m.chapter === chapter).map((m) => {
      const done = claimedMs.has(m.id);
      const ready = !done && chStars >= m.stars;
      const rw = m.rewards || {};
      const parts = [];
      if (rw.funds) parts.push(`+${rw.funds}经费`);
      if (rw.tickets) parts.push(`+${rw.tickets}券`);
      if (rw.free_refresh) parts.push(`+${rw.free_refresh}刷新`);
      if (rw.racket) parts.push(`限定拍·${racketInfo(rw.racket)?.name || rw.racket}`);
      return `<div class="milestone-card ${done ? 'claimed' : ready ? 'ready' : ''}">
        <div><b>${m.stars}★ · ${esc(m.title)}</b><span>${esc(parts.join(' / '))}</span></div>
        ${done ? '<span class="tag cleared">已领</span>' : ready ? `<button class="btn small" data-action="claim-milestone" data-id="${esc(m.id)}">领取</button>` : `<span class="tag">${chStars}/${m.stars}★</span>`}
      </div>`;
    }).join('');
    const cards = stages.map((stage) => {
      const index = content().stages.indexOf(stage) + 1;
      const cleared = state().cleared.includes(stage.id);
      const previous = index === 1 || state().cleared.includes(content().stages[index - 2].id);
      const available = !cleared && previous;
      const kindLabel = {tutorial: '教学', normal: '普通', training: '训练', elite: '精英', boss: '首领'}[stage.kind] || '正式赛';
      const stars = (state().stage_stars?.[stage.id] || []).length;
      const mod = modifierInfo(stage.modifier);
      return `<button class="stage-card ${cleared ? 'cleared' : available ? 'available' : ''}" data-action="open-stage" data-id="${esc(stage.id)}" ${previous ? '' : 'disabled'}>
        <span class="stage-no">${cleared ? '✓' : String(index).padStart(2, '0')}</span>
        <span class="stage-info"><h3>${esc(stage.title)} ${starStripHtml(stars)}</h3><p>${esc(stage.subtitle)}</p></span>
        <span class="stage-tags">${mod ? `<span class="tag" style="background:rgba(37,99,235,0.12);color:var(--cobalt)">${esc(mod.badge || mod.name)}</span>` : ''}<span class="tag ${esc(stage.kind)}">${kindLabel}</span>${cleared ? '<span class="tag cleared">已通过</span>' : available ? '<span class="tag">可挑战</span>' : '<span class="tag">未解锁</span>'}</span>
      </button>`;
    }).join('');
    return `<section><div class="chapter-title"><h2>第 ${chapter} 章 · ${chapterNames[chapter - 1]}</h2><span>${stages.filter((s) => state().cleared.includes(s.id)).length} / ${stages.length} 关 · ${chStars} / ${stages.length * 3} ★</span></div>${milestones ? `<div class="milestone-bar">${milestones}</div>` : ''}<div class="stage-list">${cards}</div></section>`;
  }).join('')}</div>`;
}

function renderCupTab() {
  const active = state().active_cup;
  if (active) {
    const rIdx = Number(active.round_index || 0);
    const curRound = active.rounds?.[rIdx];
    const restedNames = (active.rested_ids || []).map((id) => athleteById(id)?.name).filter(Boolean);
    const activeBuffs = (active.buffs || []).map((k) => {
      const b = cupBuffInfo(k);
      return `<span class="pill-badge gold" data-tip="${esc(b?.description || '')}">${iconSvg('spark')} ${esc(b?.name || k)}</span>`;
    }).join('');
    const bracket = (active.rounds || []).map((rnd, idx) => {
      const isCur = idx === rIdx && !rnd.completed;
      const mod = modifierInfo(rnd.modifier);
      return `<div class="cup-round-card ${rnd.completed ? 'done' : isCur ? 'active' : ''}">
        <div style="display:flex;justify-content:space-between;align-items:center"><b>${esc(rnd.name)}</b><span class="tag ${rnd.completed ? (rnd.won ? 'cleared' : 'boss') : ''}">${rnd.completed ? (rnd.won ? `晋级 ${rnd.team_score.join(':')}` : `止步 ${rnd.team_score.join(':')}`) : isCur ? '当前' : '待定'}</span></div>
        <div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap;align-items:center"><span class="tag">${esc(rnd.theme_name)}</span>${mod ? `<span class="tag" style="background:rgba(37,99,235,0.12);color:var(--cobalt)" data-tip="${esc(mod.description)}">${esc(mod.badge || mod.name)}</span>` : ''}</div>
      </div>`;
    }).join('');

    if (active.status === 'awaiting_buff') {
      const cards = (active.offered_buffs || []).map((k) => {
        const b = cupBuffInfo(k);
        return `<article class="buff-card">
          <div style="display:flex;justify-content:space-between;align-items:center"><h4>${iconSvg('spark')} ${esc(b?.name || k)}</h4><span class="tag">${esc(b?.tag || '增益')}</span></div>
          <p style="margin:0;font-size:12px;color:var(--muted);line-height:1.5">${esc(b?.description || '')}</p>
          <button class="btn small" style="margin-top:auto" data-action="pick-cup-buff" data-key="${esc(k)}">选用此卡</button>
        </article>`;
      }).join('');
      return `<div>
        <div class="section-head" style="margin-top:0"><div><h3>${esc(active.name)} · 战术卡 3 选 1</h3></div><button class="btn ghost small" data-action="confirm-abandon-cup">放弃杯赛</button></div>
        <div class="cup-bracket">${bracket}</div>
        ${restedNames.length ? `<div class="rested-banner"><b>休整名单：</b>${esc(restedNames.join('、'))}</div>` : ''}
        <div class="buff-grid">${cards}</div>
      </div>`;
    }

    const oppPreview = (curRound?.opponents || []).map((opp) => {
      const t = typeInfo(opp.type);
      return `<div class="opponent">
        <div class="opponent-head"><div class="type-seal" style="width:30px;height:30px;border-radius:8px;background:${esc(t.color)}">${esc(t.mark)}</div><div><h4>${esc(opp.name)}</h4><small>${esc(t.name)} · Lv.${opp.level} · ${esc(tacticName(opp.tactic))}</small></div></div>
        ${miniBarsHtml(opp.attributes)}
      </div>`;
    }).join('');

    return `<div>
      <div class="section-head" style="margin-top:0"><div><h3>${esc(active.name)} · ${esc(curRound?.name || '')}</h3></div><button class="btn ghost small" data-action="confirm-abandon-cup">放弃杯赛</button></div>
      <div class="cup-bracket">${bracket}</div>
      ${activeBuffs ? `<div class="tag-pills" style="margin:6px 0 10px">${activeBuffs}</div>` : ''}
      ${restedNames.length ? `<div class="rested-banner"><b>本轮休整中：</b>${esc(restedNames.join('、'))}</div>` : ''}
      <div class="opponents">${oppPreview}</div>
      <div style="margin-top:16px"><button class="btn" data-action="open-cup-prep">排阵出战 ${esc(curRound?.name || '')}</button></div>
    </div>`;
  }

  const cups = content().cups || [];
  const wonIds = new Set(state().club_stats?.cups_won_ids || []);
  const rosterLen = state().roster.length;
  return `<div>
    <div class="section-head" style="margin-top:0"><div><h3>巡回杯赛</h3></div><span class="tag">3 轮淘汰 · 6 人轮换 · 轮间战术卡</span></div>
    <div class="cup-grid">${cups.map((c) => {
      const unlocked = !c.unlock_stage || state().cleared.includes(c.unlock_stage);
      const enoughRoster = rosterLen >= (c.min_roster || 6);
      const champ = c.rewards?.champion || {};
      const unlockStage = content().stages.find((s) => s.id === c.unlock_stage);
      return `<article class="cup-card">
        <div style="display:flex;justify-content:space-between;align-items:center"><h4>${iconSvg('trophy')} ${esc(c.name)}</h4>${wonIds.has(c.id) ? '<span class="tag cleared">已夺冠</span>' : unlocked ? '<span class="tag">已开放</span>' : '<span class="tag">未解锁</span>'}</div>
        <div class="reward-chips" style="margin:4px 0">
          <span class="reward-chip gold">冠军 +${champ.funds}经费</span>
          <span class="reward-chip">+${champ.tickets}券</span>
          <span class="reward-chip">+${champ.xp}XP</span>
          ${c.first_champion_racket ? `<span class="reward-chip blue">首冠赠拍</span>` : ''}
        </div>
        <div class="cup-foot">
          <span>${unlocked ? (enoughRoster ? `名册 ${rosterLen} 人 ✓` : `需名册 ≥ ${c.min_roster || 6}（${rosterLen}）`) : `通关「${esc(unlockStage?.title || c.unlock_stage)}」解锁`}</span>
          <button class="btn small" data-action="start-cup" data-id="${esc(c.id)}" ${unlocked && enoughRoster ? '' : 'disabled'}>参赛</button>
        </div>
      </article>`;
    }).join('')}</div>
  </div>`;
}

function renderEndlessTab() {
  const unlocked = state().cleared.includes('c4_05');
  if (!unlocked) {
    return `<div class="empty"><h3>无尽名人堂未解锁</h3><p>通关第 4 章「世界之巅」后开放</p></div>`;
  }
  const spec = app.model?.endless_preview;
  if (!spec) return '<div class="empty">正在生成对阵…</div>';
  const best = Number(state().club_stats?.endless_best_floor || 0);
  const mod = modifierInfo(spec.modifier);
  const oppPreview = (spec.opponents || []).map((opp) => {
    const t = typeInfo(opp.type);
    return `<div class="opponent">
      <div class="opponent-head"><div class="type-seal" style="width:30px;height:30px;border-radius:8px;background:${esc(t.color)}">${esc(t.mark)}</div><div><h4>${esc(opp.name)}</h4><small>${esc(t.name)} · Lv.${opp.level} · ${esc(tacticName(opp.tactic))}</small></div></div>
      ${miniBarsHtml(opp.attributes)}
    </div>`;
  }).join('');
  return `<div>
    <div class="section-head" style="margin-top:0"><div><h3>${esc(spec.title)} · ${esc(spec.theme_name)}</h3></div><span class="tag elite">最高第 ${best} 层</span></div>
    <div class="reward-chips" style="margin-bottom:12px">
      <span class="reward-chip gold">经费 +${spec.reward.funds}</span>
      ${spec.reward.tickets ? `<span class="reward-chip">球探券 +${spec.reward.tickets}</span>` : ''}
      <span class="reward-chip">经验 +${spec.reward.xp}</span>
      ${mod ? `<span class="reward-chip blue" data-tip="${esc(mod.description)}">规则 · ${esc(mod.badge || mod.name)}</span>` : ''}
    </div>
    <div class="opponents">${oppPreview}</div>
    <div style="margin-top:16px"><button class="btn" data-action="open-endless-prep">挑战第 ${spec.floor} 层</button></div>
  </div>`;
}

function renderDailyTab() {
  const spec = app.model?.daily_challenge;
  if (!spec) return '<div class="empty">无法加载今日谜题</div>';
  const mod = modifierInfo(spec.modifier);
  const oppPreview = (spec.opponents || []).map((opp) => {
    const t = typeInfo(opp.type);
    return `<div class="opponent">
      <div class="opponent-head"><div class="type-seal" style="width:30px;height:30px;border-radius:8px;background:${esc(t.color)}">${esc(t.mark)}</div><div><h4>${esc(opp.name)}</h4><small>${esc(t.name)} · Lv.${opp.level} · ${esc(tacticName(opp.tactic))}</small></div></div>
      ${miniBarsHtml(opp.attributes)}
    </div>`;
  }).join('');
  return `<div>
    <div class="section-head" style="margin-top:0"><div><h3>${esc(spec.title)} · ${esc(spec.theme_name)}</h3></div>${spec.cleared ? '<span class="tag cleared">今日已通关</span>' : '<span class="tag elite">首胜双倍奖励</span>'}</div>
    <div class="reward-chips" style="margin-bottom:12px">
      <span class="reward-chip gold">限定 · ${esc(spec.constraint?.label || '自由排阵')}</span>
      ${mod ? `<span class="reward-chip blue" data-tip="${esc(mod.description)}">规则 · ${esc(mod.badge || mod.name)}</span>` : ''}
      <span class="reward-chip">+${spec.reward.funds}经费 / +${spec.reward.tickets}券 / +${spec.reward.xp}XP</span>
    </div>
    <div class="opponents">${oppPreview}</div>
    <div style="margin-top:16px"><button class="btn" data-action="open-daily-prep">排阵挑战</button></div>
  </div>`;
}

function renderClub() {
  const readyAch = readyAchievementsCount();
  const subtabs = `<div class="subtabs">
    <button class="subtab-btn ${app.clubTab === 'workshop' ? 'active' : ''}" data-action="club-tab" data-tab="workshop">${iconSvg('racket')} 装备工坊</button>
    <button class="subtab-btn ${app.clubTab === 'honors' ? 'active' : ''}" data-action="club-tab" data-tab="honors">${iconSvg('trophy')} 荣誉墙${readyAch ? `<span class="subtab-pill">${readyAch}</span>` : ''}</button>
    <button class="subtab-btn ${app.clubTab === 'lab' ? 'active' : ''}" data-action="club-tab" data-tab="lab">${iconSvg('flask')} 战术实验室</button>
  </div>`;
  let body = '';
  if (app.clubTab === 'honors') body = renderHonorsTab();
  else if (app.clubTab === 'lab') body = renderLabTab();
  else body = renderWorkshopTab();
  return `<div>${subtabs}${body}</div>`;
}

const RACKET_SHORT_TAGS = {
  blade_power: ['+ 高点重杀下压/纵深', '- 非甜区偏耗体'],
  silk_control: ['+ 甜区贴边/被动稳过渡', '- 主动强杀略收'],
  wing_speed: ['+ 中前场平抽/回位快', '- 深区重杀保守'],
  fortress_arc: ['+ 低体续航/高远稳健', '- 抢攻爆发略收'],
  gilded_crest: ['+ 关键分稳/发球多变', '- 常规回合偏稳'],
  apex_sovereign: ['+ 甜区精准/适应提速', '- 需高体能支撑'],
};

function renderWorkshopTab() {
  const rackets = content().equipment?.rackets || [];
  const tensions = content().equipment?.tensions || [];
  const curChapter = firstOpenStage()?.chapter || 4;
  return `<div>
    <div class="section-head" style="margin-top:0"><div><h3>球拍工坊</h3></div><span class="tag">悬停卡片查看完整参数</span></div>
    <div class="gear-grid">${rackets.map((rk) => {
      const owned = ownedRacketCount(rk.key);
      const inUse = equippedRacketCount(rk.key);
      const unlocked = curChapter >= (rk.unlock_chapter || 1);
      const canBuy = unlocked && !(rk.unique && owned >= 1) && state().resources.funds >= rk.cost;
      const [proShort, conShort] = RACKET_SHORT_TAGS[rk.key] || [rk.pros, rk.cons];
      const c = RACKET_COLORS[rk.key] || '#141E30';
      return `<article class="gear-card ${owned > 0 ? 'owned' : ''}" data-tip="优势：${esc(rk.pros)}｜取舍：${esc(rk.cons)}">
        <div class="gear-head">
          <div class="gear-emblem" style="--gear-c:${c}">${iconSvg('racket')}</div>
          <div><h4>${esc(rk.name)}</h4><span class="tag">${esc(rk.style)}${rk.unique ? ' · 唯一' : ''}</span></div>
        </div>
        <div class="gear-tags">
          <div class="gear-tag-line pro">${esc(proShort)}</div>
          <div class="gear-tag-line con">${esc(conShort)}</div>
        </div>
        <div class="gear-foot">
          <span>库存 <b>${owned}</b>（在用 ${inUse}）</span>
          ${rk.unique && owned >= 1
            ? '<span class="tag cleared">已拥有</span>'
            : !unlocked
              ? `<span class="tag">第 ${rk.unlock_chapter} 章</span>`
              : `<button class="btn small" data-action="buy-racket" data-key="${esc(rk.key)}" ${canBuy ? '' : 'disabled'}>¥${rk.cost}</button>`}
        </div>
      </article>`;
    }).join('')}</div>
    <div class="section-head"><div><h3>穿线磅数</h3></div><span class="tag">名册内免费切换</span></div>
    <div class="tension-strip">${tensions.map((t) => `<div class="tension-pill-card" data-tip="${esc(t.description)}"><b>${esc(t.name)}</b><span>${t.key === 'low' ? '高容错' : t.key === 'high' ? '高精准' : '标准均衡'}</span></div>`).join('')}</div>
  </div>`;
}

function renderHonorsTab() {
  const stats = state().club_stats || {};
  const achs = app.model?.achievements || [];
  const totalStars = totalStarsEarned();
  return `<div>
    <div class="club-kpi-row">
      <div class="club-kpi"><span>主线星数</span><b>${totalStars}/${content().stages.length * 3}</b></div>
      <div class="club-kpi"><span>2:0 零封</span><b>${stats.sweeps || 0}</b></div>
      <div class="club-kpi"><span>极速杀球</span><b>${stats.max_smash_kmh ? `${stats.max_smash_kmh}` : '—'} <small style="font-size:11px">km/h</small></b></div>
      <div class="club-kpi"><span>杯赛冠军</span><b>${stats.cup_titles || 0} 座</b></div>
      <div class="club-kpi"><span>无尽最高</span><b>${stats.endless_best_floor || 0} 层</b></div>
    </div>
    <div class="ach-grid">${achs.map((a) => {
      const pct = Math.min(100, Math.round((Number(a.current) / Math.max(1, Number(a.target))) * 100));
      const rw = a.rewards || {};
      return `<article class="ach-card ${a.claimed ? 'claimed' : a.unlocked ? 'ready' : ''}">
        <div class="ach-head">
          <div class="ach-medal">${iconSvg(a.claimed ? 'check' : 'trophy')}</div>
          <div style="min-width:0;flex:1"><h4 style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(a.title)}</h4><span style="font-size:11px;color:var(--muted)">${esc(a.description)}</span></div>
        </div>
        <div class="progress"><i style="width:${pct}%"></i></div>
        <div class="ach-foot">
          <span>+${rw.funds || 0}经费${rw.tickets ? ` · +${rw.tickets}券` : ''}</span>
          ${a.claimed ? '<span class="tag cleared">已领</span>' : a.unlocked ? `<button class="btn small" data-action="claim-achievement" data-id="${esc(a.id)}">领取</button>` : `<span class="tag">${a.current}/${a.target}</span>`}
        </div>
      </article>`;
    }).join('')}</div>
  </div>`;
}

function defaultLabDraft() {
  const roster = state().roster;
  const first = roster[0];
  const second = roster[1] || first;
  if (!app.labDraft || !athleteById(app.labDraft.athlete_id)) {
    app.labDraft = {
      athlete_id: first.id,
      opponent_kind: 'roster',
      opponent_id: second.id,
      opponent_tactic: typeInfo(second.type).tactic || 'control',
      stage_id: state().cleared[0] || '',
      opponent_index: 0,
      seed: '2026',
      plan_a: { tactic: 'attack', serve_plan: 'short', receive_plan: 'attack', instruction: 'balanced', racket: first.equipment?.racket || '', tension: first.equipment?.tension || 'medium' },
      plan_b: { tactic: 'control', serve_plan: 'long', receive_plan: 'push', instruction: 'wide_move', racket: first.equipment?.racket || '', tension: first.equipment?.tension || 'medium' },
    };
  }
  return app.labDraft;
}

function renderLabTab() {
  const d = defaultLabDraft();
  const roster = state().roster;
  const clearedStages = content().stages.filter((s) => state().cleared.includes(s.id));
  const serves = serveOptions();
  const receives = receiveOptions();
  const instructions = instructionOptions();
  const rackets = [{ key: '', name: '无球拍（标准）' }, ...(content().equipment?.rackets || [])];
  const tensions = content().equipment?.tensions || [];

  const planForm = (prefix, label, plan) => `<div class="lab-panel">
    <h4>${label}</h4>
    <div class="lab-fields">
      <label>战术<select data-lab-plan="${prefix}" data-lab-field="tactic">${content().tactics.map((t) => `<option value="${esc(t.key)}" ${t.key === plan.tactic ? 'selected' : ''}>${esc(t.name)}</option>`).join('')}</select></label>
      <label>发球策略${optionsHtml(serves, plan.serve_plan, `data-lab-plan="${prefix}" data-lab-field="serve_plan"`)}</label>
      <label>接发策略${optionsHtml(receives, plan.receive_plan, `data-lab-plan="${prefix}" data-lab-field="receive_plan"`)}</label>
      <label>临场指令${optionsHtml(instructions, plan.instruction, `data-lab-plan="${prefix}" data-lab-field="instruction"`)}</label>
      <label>测试球拍<select data-lab-plan="${prefix}" data-lab-field="racket">${rackets.map((r) => `<option value="${esc(r.key)}" ${r.key === (plan.racket || '') ? 'selected' : ''}>${esc(r.name)}</option>`).join('')}</select></label>
      <label>穿线磅数<select data-lab-plan="${prefix}" data-lab-field="tension">${tensions.map((t) => `<option value="${esc(t.key)}" ${t.key === (plan.tension || 'medium') ? 'selected' : ''}>${esc(t.name)}</option>`).join('')}</select></label>
    </div>
  </div>`;

  const res = app.labResult;
  const resultHtml = res ? `<div class="lab-compare-results">
    <div class="result-game-card">
      <div style="margin-bottom:8px;font-weight:800;color:var(--coral)">方案 A 结果 · 种子 ${esc(res.seed)}</div>
      ${gameRowHtml(res.plan_a)}
      ${analyticsBlock(res.plan_a)}
      ${diagnosisItems(res.plan_a)}
    </div>
    <div class="result-game-card">
      <div style="margin-bottom:8px;font-weight:800;color:var(--cobalt)">方案 B 结果 · 种子 ${esc(res.seed)}</div>
      ${gameRowHtml(res.plan_b)}
      ${analyticsBlock(res.plan_b)}
      ${diagnosisItems(res.plan_b)}
    </div>
  </div>` : '';

  const stageOpps = d.stage_id ? (app.model.stage_previews?.[d.stage_id] || []) : [];
  return `<div>
    <div class="section-head" style="margin-top:0"><div><h3>战术实验室</h3></div><span class="tag">同种子 A/B 对照 · 零消耗</span></div>
    <div class="lab-panel">
      <div class="lab-fields" style="grid-template-columns:repeat(4,minmax(0,1fr))">
        <label>测试选手<select data-lab-root="athlete_id">${roster.map((a) => `<option value="${esc(a.id)}" ${a.id === d.athlete_id ? 'selected' : ''}>${esc(a.name)} · Lv.${a.level}</option>`).join('')}</select></label>
        <label>陪练对象来源<select data-lab-root="opponent_kind"><option value="roster" ${d.opponent_kind === 'roster' ? 'selected' : ''}>队内选手</option><option value="stage" ${d.opponent_kind === 'stage' ? 'selected' : ''} ${clearedStages.length ? '' : 'disabled'}>已通关首领/关卡镜像</option></select></label>
        ${d.opponent_kind === 'stage' && clearedStages.length
          ? `<label>关卡<select data-lab-root="stage_id">${clearedStages.map((s) => `<option value="${esc(s.id)}" ${s.id === d.stage_id ? 'selected' : ''}>${esc(s.title)}</option>`).join('')}</select></label>
             <label>关卡对手<select data-lab-root="opponent_index">${stageOpps.map((o, idx) => `<option value="${idx}" ${idx === Number(d.opponent_index) ? 'selected' : ''}>G${idx + 1} ${esc(o.name)} (${esc(tacticName(o.tactic))})</option>`).join('')}</select></label>`
          : `<label>队内对手<select data-lab-root="opponent_id">${roster.filter((a) => a.id !== d.athlete_id).map((a) => `<option value="${esc(a.id)}" ${a.id === d.opponent_id ? 'selected' : ''}>${esc(a.name)} · Lv.${a.level}</option>`).join('')}</select></label>
             <label>对手战术<select data-lab-root="opponent_tactic">${content().tactics.map((t) => `<option value="${esc(t.key)}" ${t.key === d.opponent_tactic ? 'selected' : ''}>${esc(t.name)}</option>`).join('')}</select></label>`}
      </div>
      <div style="display:flex;gap:12px;align-items:flex-end;margin-top:10px;flex-wrap:wrap">
        <label style="font-size:11px;color:var(--muted)">场景种子（留空自动生成）<input type="text" data-lab-root="seed" value="${esc(d.seed)}" style="width:140px;margin-top:4px;display:block"></label>
        <button class="btn" data-action="run-lab-compare">运行同种子 A/B 对照</button>
      </div>
    </div>
    <div class="lab-grid">
      ${planForm('plan_a', '方案 A（对照组）', d.plan_a)}
      ${planForm('plan_b', '方案 B（实验组）', d.plan_b)}
    </div>
    ${resultHtml}
  </div>`;
}

// ============================================================================
// Analytics / Diagnosis / History shared helpers
// ============================================================================
const num = (value) => {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
};
const pairOf = (analytics, key, altP, altO) => {
  const raw = analytics?.[key];
  if (Array.isArray(raw)) return [num(raw[0]), num(raw[1])];
  if (raw && typeof raw === 'object') return [num(raw.player ?? raw.p), num(raw.opponent ?? raw.o)];
  if (raw != null && Number.isFinite(Number(raw))) return [num(raw), 0];
  if (altP && (analytics?.[altP] != null || analytics?.[altO] != null)) return [num(analytics[altP]), num(analytics[altO])];
  return null;
};
const fmtRate = (value) => {
  const n = Number(value);
  if (!Number.isFinite(n)) return '—';
  const pct = n >= 0 && n <= 1 ? n * 100 : n;
  return `${Math.round(pct)}%`;
};

function analyticsBlock(game, compact = false) {
  const a = game?.analytics;
  if (!a || typeof a !== 'object') return '';
  const winners = pairOf(a, 'winners', 'player_winners', 'opponent_winners') || [0, 0];
  const ueOut = pairOf(a, 'ue_out') || [0, 0];
  const ueNet = pairOf(a, 'ue_net') || [0, 0];
  const ueTotal = pairOf(a, 'ue_total') || [ueOut[0] + ueNet[0], ueOut[1] + ueNet[1]];
  const avgRally = a.avg_rally_shots != null ? num(a.avg_rally_shots).toFixed(1) : '—';
  const longRate = Array.isArray(a.long_win_rate) ? `${fmtRate(a.long_win_rate[0])} : ${fmtRate(a.long_win_rate[1])}` : fmtRate(a.long_win_rate);
  const smash = pairOf(a, 'smash_count') || [0, 0];
  const smashMax = pairOf(a, 'smash_max_kmh') || [0, 0];
  const minStam = pairOf(a, 'min_stamina') || [0, 0];
  const streak = pairOf(a, 'max_streak') || [0, 0];
  const items = [
    `<div class="an-item"><span>主动得分</span><b>${winners[0]} : ${winners[1]}</b></div>`,
    `<div class="an-item"><span>非受迫失误</span><b>${ueTotal[0]} : ${ueTotal[1]}</b><small>下网 ${ueNet[0]}/${ueNet[1]} · 出界 ${ueOut[0]}/${ueOut[1]}</small></div>`,
    `<div class="an-item"><span>平均回合拍数</span><b>${avgRally}</b></div>`,
    `<div class="an-item"><span>长回合胜率</span><b>${longRate}</b></div>`,
    `<div class="an-item"><span>杀球次数</span><b>${smash[0]} : ${smash[1]}</b><small>峰值 ${Math.round(smashMax[0])} / ${Math.round(smashMax[1])} km/h</small></div>`,
    `<div class="an-item"><span>最低体力</span><b>${Math.round(minStam[0])} : ${Math.round(minStam[1])}</b><small>最大连得分 ${streak[0]} / ${streak[1]}</small></div>`,
  ];
  return `<div class="analytics-grid${compact ? ' compact' : ''}" title="数值顺序均为：我方 / 对方">${items.join('')}</div>`;
}

function fmtSeconds(seconds) {
  const s = Math.max(0, Number(seconds) || 0);
  const m = Math.floor(s / 60);
  const rest = (s % 60).toFixed(1).padStart(4, '0');
  return `${m}:${rest}`;
}

function diagnosisItems(game, { limit = Infinity } = {}) {
  const raw = Array.isArray(game?.diagnoses) ? game.diagnoses.slice(0, limit) : [];
  if (!raw.length) return '';
  const replayId = game.replay_id || '';
  return `<ul class="diagnosis-list">${raw.map((entry) => {
    const text = typeof entry === 'string' ? entry : (entry?.text || '');
    const rawT = typeof entry === 'object' && entry !== null ? entry.t : null;
    const t = rawT != null && rawT !== '' && Number.isFinite(Number(rawT)) && Number(rawT) >= 0 ? Number(rawT) : null;
    const jump = t !== null && replayId
      ? `<button class="btn ghost tiny" data-action="watch-replay-at" data-replay="${esc(replayId)}" data-t="${t}">回放 ${fmtSeconds(t)}</button>`
      : '';
    return `<li><span>${esc(text)}</span>${jump}</li>`;
  }).join('')}</ul>`;
}

function replayButton(game) {
  if (game?.replay_id) {
    return `<button class="btn ghost small" data-action="watch-replay" data-replay="${esc(game.replay_id)}">观看回放</button>`;
  }
  return '<button class="btn ghost small replay-gone" disabled title="录像文件已被清理，文字与数据仍然保留">录像已清理（数据保留）</button>';
}

function tacticName(key) {
  return tacticInfo(key).name || key || '—';
}

function renderHistory() {
  const list = Array.isArray(state()?.history) ? state().history.slice(0, 20) : [];
  if (!list.length) return '<div class="empty">还没有比赛记录。先去赛事征程打一场，数据和诊断会保留在这里。</div>';
  return `<div class="history-list">${list.map((entry, index) => {
    const games = Array.isArray(entry.games) ? entry.games : [];
    const kind = entry.kind || 'stage';
    const stage = kind === 'stage' ? content().stages.find((s) => s.id === entry.stage_id) : null;
    const title = kind === 'friendly'
      ? '队内对抗'
      : kind === 'cup'
        ? `${entry.cup_name || '巡回杯赛'} · ${entry.round_name || ''}`
        : kind === 'endless'
          ? `无尽名人堂 · 第 ${entry.floor || '?'} 层（${entry.theme_name || ''}）`
          : kind === 'daily'
            ? `每日战术谜题 · ${entry.seed_key || ''}`
            : (stage?.title || entry.stage_title || entry.stage_id || '团体赛');
    let ts = Array.isArray(entry.team_score) ? entry.team_score : null;
    if (!ts) {
      ts = [games.filter((g) => g.player_won).length, games.filter((g) => !g.player_won).length];
    }
    const lineupText = (getter) => {
      const seen = new Set();
      const parts = [];
      for (const g of games) {
        const name = getter(g, 'name');
        const tac = tacticName(getter(g, 'tactic'));
        const label = `${name || '?'}（${tac}）`;
        if (!seen.has(label)) { seen.add(label); parts.push(label); }
      }
      return parts.join('、') || '—';
    };
    const perGameScore = games.map((g) => `${Array.isArray(g.score) ? g.score[0] : 0}:${Array.isArray(g.score) ? g.score[1] : 0}`).join(' · ');
    const detailGames = games.length ? games.map((g) => `<div class="history-game">
      ${gameRowHtml(g)}
      ${analyticsBlock(g)}
      ${diagnosisItems(g)}
    </div>`).join('') : '<p class="study-note">该场记录没有逐局详情。</p>';
    return `<article class="history-card">
      <div class="history-head">
        <div class="history-no"><span>场次编号</span><b>#${esc(entry.counter ?? entry.id ?? index + 1)}</b></div>
        <div class="history-title"><h3>${esc(title)}</h3><p>双方阵容：${esc(lineupText((g) => g.player_name))}<br>对方出战：${esc(lineupText((g) => g.opponent_name))}</p></div>
        <div class="history-score"><b class="score ${entry.won ? 'win' : 'loss'}">${ts[0]} : ${ts[1]}</b><span class="tag ${entry.won ? 'cleared' : 'boss'}">${entry.won ? '胜利' : '失利'}</span>${perGameScore ? `<small>各局 ${esc(perGameScore)}</small>` : ''}</div>
      </div>
      <details class="history-details"><summary>查看逐局数据与诊断（${games.length} 局）</summary><div class="history-game-list">${detailGames}</div></details>
    </article>`;
  }).join('')}</div>`;
}

function defaultLineup(excludedIds = []) {
  const excluded = new Set(excludedIds || []);
  const owned = new Set(state().roster.map((item) => item.id));
  const saved = Array.isArray(state().lineup) ? state().lineup : [];
  let lineup = saved.filter((item) => item && owned.has(item.athlete_id) && !excluded.has(item.athlete_id)).slice(0, 3).map((item) => {
    const athlete = athleteById(item.athlete_id);
    return {
      athlete_id: item.athlete_id,
      tactic: item.tactic || typeInfo(athlete?.type).tactic || 'control',
      serve_plan: item.serve_plan || 'auto',
      receive_plan: item.receive_plan || 'auto',
      instruction: item.instruction || 'balanced',
    };
  });
  const used = new Set(lineup.map((item) => item.athlete_id));
  for (const athlete of state().roster) {
    if (lineup.length >= 3) break;
    if (!used.has(athlete.id) && !excluded.has(athlete.id)) {
      lineup.push({
        athlete_id: athlete.id,
        tactic: typeInfo(athlete.type).tactic || 'control',
        serve_plan: 'auto',
        receive_plan: 'auto',
        instruction: 'balanced',
      });
      used.add(athlete.id);
    }
  }
  return lineup;
}

function openStage(stageId) {
  const stage = content().stages.find((item) => item.id === stageId);
  if (!stage) return;
  const active = state()?.active_match;
  if (active?.session_id && active.stage_id === stageId && active.status !== 'settled') {
    app.activeStage = stageId;
    app.coachSession = active;
    renderCoachBench(active);
    return;
  }
  app.activeStage = stageId;
  app.editingLineup = defaultLineup();
  app.prepContext = {
    mode: 'stage',
    stageId,
    title: stage.title,
    subtitle: stage.subtitle,
    tag: state().cleared.includes(stage.id) ? '重复训练' : '赛前准备',
    modifier: stage.modifier || '',
    opponents: app.model.stage_previews?.[stage.id] || [],
    stage,
    restedIds: [],
    constraint: null,
  };
  showPrepModal();
}

function openCupPrep() {
  const active = state().active_cup;
  if (!active || active.status !== 'ready') return;
  const activeMatch = state()?.active_match;
  if (activeMatch?.session_id && activeMatch.mode === 'cup' && activeMatch.status !== 'settled') {
    app.coachSession = activeMatch;
    renderCoachBench(activeMatch);
    return;
  }
  const rnd = active.rounds?.[active.round_index];
  if (!rnd) return;
  const rested = active.rested_ids || [];
  app.editingLineup = defaultLineup(rested);
  app.prepContext = {
    mode: 'cup',
    title: `${active.name} · ${rnd.name}`,
    subtitle: `主题：${rnd.theme_name}`,
    tag: '巡回杯赛 · 轮换出战',
    modifier: rnd.modifier || '',
    opponents: rnd.opponents || [],
    restedIds: rested,
    constraint: null,
  };
  showPrepModal();
}

function openEndlessPrep() {
  const spec = app.model?.endless_preview;
  if (!spec) return;
  const activeMatch = state()?.active_match;
  if (activeMatch?.session_id && activeMatch.mode === 'endless' && activeMatch.status !== 'settled') {
    app.coachSession = activeMatch;
    renderCoachBench(activeMatch);
    return;
  }
  app.editingLineup = defaultLineup();
  app.prepContext = {
    mode: 'endless',
    title: spec.title,
    subtitle: `主题：${spec.theme_name}`,
    tag: spec.is_boss ? '名人堂首领层' : '无尽挑战',
    modifier: spec.modifier || '',
    opponents: spec.opponents || [],
    endlessSpec: spec,
    restedIds: [],
    constraint: null,
  };
  showPrepModal();
}

function openDailyPrep() {
  const spec = app.model?.daily_challenge;
  if (!spec) return;
  const activeMatch = state()?.active_match;
  if (activeMatch?.session_id && activeMatch.mode === 'daily' && activeMatch.status !== 'settled') {
    app.coachSession = activeMatch;
    renderCoachBench(activeMatch);
    return;
  }
  app.editingLineup = defaultLineup();
  if (spec.constraint?.key === 'manual_plan') {
    app.editingLineup.forEach((e) => {
      if (e.serve_plan === 'auto') e.serve_plan = 'short';
      if (e.receive_plan === 'auto') e.receive_plan = 'net';
    });
  } else if (spec.constraint?.key === 'no_attack') {
    app.editingLineup.forEach((e) => {
      if (e.tactic === 'attack') e.tactic = 'control';
    });
  }
  app.prepContext = {
    mode: 'daily',
    title: spec.title,
    subtitle: `主题：${spec.theme_name}`,
    tag: '每日战术谜题',
    modifier: spec.modifier || '',
    opponents: spec.opponents || [],
    dailySpec: spec,
    restedIds: [],
    constraint: spec.constraint || null,
  };
  showPrepModal();
}

function lineupEditor() {
  const serves = serveOptions();
  const receives = receiveOptions();
  const instructions = instructionOptions();
  const ctx = app.prepContext || {};
  const opponents = ctx.opponents || [];
  const rested = new Set(ctx.restedIds || []);
  return app.editingLineup.map((entry, index) => {
    const opp = opponents[index];
    const ath = athleteById(entry.athlete_id);
    const mu = opp ? tacticMatchup(entry.tactic, opp.tactic) : null;
    const diff = (ath && opp) ? (statSum(ath.attributes) - statSum(opp.attributes)) : null;
    return `<div class="lineup-row">
      <span class="order">G${index + 1}</span>
      <label class="lineup-field"><small>出场选手${diff != null ? ` <b style="color:${diff >= 0 ? '#1E6B56' : '#B42318'}">(${diff >= 0 ? '+' : ''}${diff})</b>` : ''}</small><select data-lineup-athlete="${index}" aria-label="第${index + 1}局选手">
        ${state().roster.map((athlete) => `<option value="${esc(athlete.id)}" ${athlete.id === entry.athlete_id ? 'selected' : ''} ${rested.has(athlete.id) ? 'disabled' : ''}>${esc(athlete.name)} · Lv.${athlete.level} ${typeInfo(athlete.type).name}${rested.has(athlete.id) ? '（休整中）' : ''}</option>`).join('')}
      </select></label>
      <label class="lineup-field"><small>战术 ${mu ? `<span class="matchup-chip ${mu.cls}">${mu.text}</span>` : ''}</small><select data-lineup-tactic="${index}" aria-label="第${index + 1}局战术">
        ${content().tactics.map((tactic) => `<option value="${esc(tactic.key)}" ${tactic.key === entry.tactic ? 'selected' : ''}>${esc(tactic.name)}</option>`).join('')}
      </select></label>
      <label class="lineup-field"><small>发球计划</small>${optionsHtml(serves, entry.serve_plan || 'auto', `data-lineup-serve="${index}" aria-label="第${index + 1}局发球计划"`)}</label>
      <label class="lineup-field"><small>接发计划</small>${optionsHtml(receives, entry.receive_plan || 'auto', `data-lineup-receive="${index}" aria-label="第${index + 1}局接发计划"`)}</label>
      <label class="lineup-field"><small>赛前默认指令</small>${optionsHtml(instructions, entry.instruction || 'balanced', `data-lineup-instruction="${index}" aria-label="第${index + 1}局赛前默认指令"`)}</label>
    </div>`;
  }).join('');
}

function showPrepModal() {
  const ctx = app.prepContext;
  if (!ctx) return;
  const opponents = (ctx.opponents || []).map((opponent) => {
    const type = typeInfo(opponent.type);
    const trait = traitInfo(opponent.trait);
    const oppAffix = opponent.affix;
    const pills = [];
    if (trait) pills.push(`<span class="pill-badge trait" data-tip="${esc(trait.description)}">${iconSvg('bolt')} ${esc(trait.name)}</span>`);
    if (oppAffix) pills.push(`<span class="pill-badge affix" data-tip="${esc(oppAffix.description)}">${iconSvg('spark')} ${esc(oppAffix.name)}</span>`);
    return `<div class="opponent">
      <div class="opponent-head"><div class="type-seal" style="width:32px;height:32px;border-radius:10px;background:${esc(type.color)}">${esc(type.mark)}</div><div><h4>${esc(opponent.name)}</h4><small>${esc(type.name)} · Lv.${opponent.level} · ${esc(tacticInfo(opponent.tactic).name || opponent.tactic)}</small></div></div>
      ${miniBarsHtml(opponent.attributes)}
      ${pills.length ? `<div class="tag-pills" style="margin:8px 0 0">${pills.join('')}</div>` : ''}
    </div>`;
  }).join('');

  const mod = modifierInfo(ctx.modifier);
  const modHtml = mod ? `<div class="modifier-banner" data-tip="${esc(mod.description)}"><b>${iconSvg('shield')} 赛场规则 · ${esc(mod.name)}</b><p>${esc(mod.description)}</p></div>` : '';
  const constraintHtml = ctx.constraint ? `<div class="rested-banner"><b>限定：</b>${esc(ctx.constraint.label)}</div>` : '';
  const restedNames = (ctx.restedIds || []).map((id) => athleteById(id)?.name).filter(Boolean);
  const restedHtml = restedNames.length ? `<div class="rested-banner"><b>休整中：</b>${esc(restedNames.join('、'))}</div>` : '';

  let challengesHtml = '';
  const chips = [];
  if (ctx.mode === 'stage' && ctx.stage) {
    const stage = ctx.stage;
    const cleared = state().cleared.includes(stage.id);
    const earnedSet = new Set(state().stage_stars?.[stage.id] || []);
    if (Array.isArray(stage.challenges) && stage.challenges.length) {
      challengesHtml = `<div class="challenge-list">${stage.challenges.map((c, idx) => `<div class="challenge-item ${earnedSet.has(c.id) ? 'done' : ''}"><b>${earnedSet.has(c.id) ? '★' : '☆'} 挑战 ${idx + 1}</b>${esc(c.label)}</div>`).join('')}</div>`;
    }
    const reward = cleared ? stage.repeat_reward : stage.first_reward;
    const xp = cleared ? (reward.xp || Math.floor(stage.xp / 2)) : stage.xp;
    const study = Number(state().study?.[stage.id] || 0);
    chips.push(`<span class="reward-chip gold">${cleared ? '重复' : '首通'} +${reward.funds}经费</span>`);
    if (reward.tickets) chips.push(`<span class="reward-chip">+${reward.tickets}球探券</span>`);
    chips.push(`<span class="reward-chip">+${xp}XP</span>`);
    if (study > 0) chips.push(`<span class="reward-chip blue" data-tip="仅学习型选手生效">研究 Lv.${study}</span>`);
  } else if (ctx.mode === 'endless' && ctx.endlessSpec) {
    const rw = ctx.endlessSpec.reward;
    chips.push(`<span class="reward-chip gold">+${rw.funds}经费</span>`, `<span class="reward-chip">+${rw.tickets}券</span>`, `<span class="reward-chip">+${rw.xp}XP</span>`);
  } else if (ctx.mode === 'daily' && ctx.dailySpec) {
    const rw = ctx.dailySpec.reward;
    chips.push(`<span class="reward-chip gold">${ctx.dailySpec.cleared ? '重复挑战' : `首胜 +${rw.funds}经费 / +${rw.tickets}券`}</span>`, `<span class="reward-chip">+${rw.xp}XP</span>`);
  }

  openModal(`<div class="modal-top"><div><span class="hero-tag">${esc(ctx.tag)}</span><h2 id="modal-title">${esc(ctx.title)}</h2></div><button class="icon-close" data-close-modal aria-label="关闭">✕</button></div>
    ${modHtml}${constraintHtml}${restedHtml}${challengesHtml}
    <div class="section-head" style="margin-top:0"><div><h3>对手对位</h3></div><span class="tag">攻克控 · 控克防 · 防克攻</span></div>
    <div class="opponents">${opponents}</div>
    <div class="section-head"><div><h3>己方排阵</h3></div><span class="tag">场间可换人调指令</span></div>
    <div class="lineup-editor" id="lineup-editor">${lineupEditor()}</div>
    ${chips.length ? `<div class="reward-chips">${chips.join('')}</div>` : ''}
    <div class="modal-actions"><button class="btn ghost" data-close-modal>稍后</button><button class="btn" data-action="launch-prep-match">开始比赛</button></div>`, false, 'stage');
}

// ============================================================================
// Interactive stage/cup/endless/daily match session & between-game coach bench
// ============================================================================
function isSettledMatch(result) {
  if (!result || typeof result !== 'object') return false;
  const r = result.settled_result && typeof result.settled_result === 'object' ? result.settled_result : result;
  return Boolean(r.status === 'settled' || result.status === 'settled' || r.won !== undefined || result.won !== undefined);
}

function unwrapSettled(result, fallbackStageId) {
  const inner = result?.settled_result && typeof result.settled_result === 'object' ? result.settled_result : result;
  return {
    ...inner,
    stage_id: inner.stage_id || result?.stage_id || fallbackStageId || app.activeStage,
    session_id: inner.session_id || result?.session_id,
  };
}

function handleSessionResponse(result, fallbackStageId) {
  if (!result) return;
  if (isSettledMatch(result)) {
    app.coachSession = null;
    app.coachDrafts = {};
    app.coachCancelArmed = false;
    app.reopenCoachSession = false;
    app.view = 'campaign';
    if (result.mode === 'cup') app.campaignTab = 'cup';
    else if (result.mode === 'endless') app.campaignTab = 'endless';
    else if (result.mode === 'daily') app.campaignTab = 'daily';
    render();
    showResult(unwrapSettled(result, fallbackStageId));
    return;
  }
  app.coachSession = result;
  if (!Array.isArray(result.lineup)) app.coachSession = { ...result, lineup: (app.editingLineup || []).map((e) => ({ ...e })) };
  app.view = 'campaign';
  render();
  renderCoachBench(app.coachSession);
}

function coachDraftFor(index, session) {
  const lineupEntry = (Array.isArray(session.lineup) ? session.lineup[index] : null) || app.editingLineup?.[index] || {};
  const base = app.coachDrafts[index] || {};
  return {
    athlete_id: base.athlete_id || lineupEntry.athlete_id || '',
    tactic: base.tactic || lineupEntry.tactic || 'control',
    serve_plan: base.serve_plan || lineupEntry.serve_plan || 'auto',
    receive_plan: base.receive_plan || lineupEntry.receive_plan || 'auto',
    instruction: base.instruction || lineupEntry.instruction || app.editingLineup?.[index]?.instruction || 'balanced',
  };
}

function renderCoachBench(session) {
  if (!session) return;
  app.coachSession = session;
  app.modalView = 'coach';

  const completed = Array.isArray(session.completed_games) ? session.completed_games : [];
  const wins = Array.isArray(session.team_wins) ? session.team_wins : [
    completed.filter((g) => g.player_won).length,
    completed.filter((g) => !g.player_won).length,
  ];
  const stage = content().stages.find((s) => s.id === session.stage_id);
  const title = session.title || stage?.title || '团体赛';
  const lineup = Array.isArray(session.lineup) && session.lineup.length
    ? session.lineup
    : (app.editingLineup || []);
  const opponents = Array.isArray(session.opponents) && session.opponents.length
    ? session.opponents
    : (app.model.stage_previews?.[session.stage_id] || []);
  const lockedAthleteIds = new Set(lineup.slice(0, completed.length).map((e) => e.athlete_id));
  const restedIds = new Set(session.rested_ids || []);
  const totalSlots = Math.min(3, Math.max(completed.length, lineup.length || 3, (session.next_game_index ?? completed.length) + 1));
  const nextGameNo = (session.next_game_index ?? completed.length) + 1;
  const serves = serveOptions();
  const receives = receiveOptions();
  const instructions = instructionOptions();
  const mod = modifierInfo(session.modifier);

  const completedCards = completed.map((g, idx) => `<div class="coach-done-card">
    <div class="coach-done-head">
      <span class="order">G${esc(g.game ?? idx + 1)}</span>
      <b>${esc(g.player_name || '我方选手')} vs ${esc(g.opponent_name || '对手')}</b>
      <span class="tag ${g.player_won ? 'cleared' : 'boss'}">${g.player_won ? '胜' : '负'} ${formatGameScore(g)}</span>
      <span class="lock-chip">已锁定</span>
      ${replayButton(g)}
    </div>
    <p class="coach-tactic-line">战术：${esc(tacticName(g.player_tactic))} vs ${esc(tacticName(g.opponent_tactic))}</p>
    ${analyticsBlock(g, true)}
    ${diagnosisItems(g, { limit: 2 })}
  </div>`).join('');

  const editable = [];
  for (let i = completed.length; i < totalSlots; i++) {
    const draft = coachDraftFor(i, session);
    app.coachDrafts[i] = draft;
    const athlete = athleteById(draft.athlete_id);
    const opp = opponents[i];
    const mu = opp ? tacticMatchup(draft.tactic, opp.tactic) : null;
    const diff = (athlete && opp) ? (statSum(athlete.attributes) - statSum(opp.attributes)) : null;
    const isNext = i === session.next_game_index || (session.next_game_index == null && i === completed.length);
    const oppStrip = opp ? `<div class="coach-opp-preview">
      <span>对位 G${i + 1} 对手：<b>${esc(opp.name)}</b>（${esc(typeInfo(opp.type).name)} · Lv.${opp.level} · ${esc(tacticName(opp.tactic))}${opp.trait?.name ? ` · ${esc(opp.trait.name)}` : ''}）</span>
      <span>${mu ? `<span class="matchup-chip ${mu.cls}">${mu.text}</span>` : ''}${diff != null ? ` <b style="color:${diff >= 0 ? '#1E6B56' : '#B42318'}">总属性 ${diff >= 0 ? '+' : ''}${diff}</b>` : ''}</span>
    </div>` : '';
    const subOptions = state().roster.map((item) => {
      const disabled = lockedAthleteIds.has(item.id) || restedIds.has(item.id);
      const why = lockedAthleteIds.has(item.id) ? '（已出战）' : restedIds.has(item.id) ? '（休整中）' : '';
      return `<option value="${esc(item.id)}" ${item.id === draft.athlete_id ? 'selected' : ''} ${disabled ? 'disabled' : ''}>${esc(item.name)} · Lv.${item.level} ${esc(typeInfo(item.type).name)}${why}</option>`;
    }).join('');
    editable.push(`<div class="coach-edit-card">
      <div class="coach-edit-head"><span class="order">G${i + 1}</span><div><b>${esc(athlete?.name || `第 ${i + 1} 位出场选手`)}</b><small>${athlete ? `${esc(typeInfo(athlete.type).name)}型 · Lv.${athlete.level}${athlete.equipment?.racket && racketInfo(athlete.equipment.racket) ? ` · ${esc(racketInfo(athlete.equipment.racket).name)}` : ''}` : '未打场次 · 可换人或调战术'}</small></div>${isNext ? '<span class="tag">下一场</span>' : ''}${i === 2 && session.modifier === 'decider_bo3' ? '<span class="tag" style="background:rgba(37,99,235,0.12);color:var(--cobalt)">决胜场 Bo3</span>' : ''}</div>
      ${oppStrip}
      <div class="coach-fields" style="grid-template-columns:repeat(5,minmax(0,1fr))">
        <label class="lineup-field"><small>奇兵换人</small><select data-coach-index="${i}" data-coach-field="athlete_id">${subOptions}</select></label>
        <label class="lineup-field"><small>战术</small><select data-coach-index="${i}" data-coach-field="tactic">${content().tactics.map((t) => `<option value="${esc(t.key)}" ${t.key === draft.tactic ? 'selected' : ''}>${esc(t.name)}</option>`).join('')}</select></label>
        <label class="lineup-field"><small>发球计划</small>${optionsHtml(serves, draft.serve_plan, `data-coach-index="${i}" data-coach-field="serve_plan"`)}</label>
        <label class="lineup-field"><small>接发计划</small>${optionsHtml(receives, draft.receive_plan, `data-coach-index="${i}" data-coach-field="receive_plan"`)}</label>
        <label class="lineup-field"><small>场间指令</small>${optionsHtml(instructions, draft.instruction, `data-coach-index="${i}" data-coach-field="instruction"`)}</label>
      </div>
    </div>`);
  }

  const confirmBar = app.coachCancelArmed
    ? `<div class="coach-cancel-confirm"><span>确认放弃本场团体赛？已模拟的进度与后续奖励按放弃处理。</span><button class="btn danger small" data-action="coach-cancel-confirm">确认放弃</button><button class="btn ghost small" data-action="coach-cancel-back">继续执教</button></div>`
    : '';

  openModal(`<div class="modal-top"><div><span class="hero-tag">场间教练席 · ${esc(title)}</span><h2 id="modal-title">大比分 ${wins[0]} : ${wins[1]}</h2></div><button class="icon-close" data-close-modal aria-label="暂存并关闭">✕</button></div>
    ${mod ? `<div class="modifier-banner"><b>${iconSvg('shield')} ${esc(mod.name)}</b><p>${esc(mod.description)}</p></div>` : ''}
    ${completed.length ? `<div class="section-head" style="margin-top:0"><div><h3>已完成</h3></div><span class="tag">已锁定</span></div><div class="coach-done-list">${completedCards}</div>` : ''}
    ${editable.length ? `<div class="section-head"><div><h3>未打场次（G${nextGameNo} 起）</h3></div><span class="tag">可临场换人</span></div><div class="coach-edit-list">${editable.join('')}</div>` : ''}
    ${confirmBar}
    <div class="modal-actions">
      <button class="btn ghost" data-action="coach-cancel">放弃</button>
      <button class="btn" data-action="coach-advance">${editable.length ? `继续 G${nextGameNo}` : '继续'}</button>
    </div>`, false, 'coach');
}

async function launchPrepMatch() {
  const ctx = app.prepContext;
  const lineup = app.editingLineup || [];
  if (!ctx || lineup.length !== 3 || new Set(lineup.map((item) => item.athlete_id)).size !== 3) {
    toast('三名出场选手不能重复。', 'error');
    return;
  }
  const payloadLineup = lineup.map((item) => ({
    athlete_id: item.athlete_id,
    tactic: item.tactic,
    serve_plan: item.serve_plan || 'auto',
    receive_plan: item.receive_plan || 'auto',
    instruction: item.instruction || 'balanced',
  }));
  let cmdType = 'start_stage_match';
  let payload = { stage_id: ctx.stageId, lineup: payloadLineup };
  if (ctx.mode === 'cup') {
    cmdType = 'start_cup_round';
    payload = { lineup: payloadLineup };
  } else if (ctx.mode === 'endless') {
    cmdType = 'start_endless_match';
    payload = { lineup: payloadLineup };
  } else if (ctx.mode === 'daily') {
    cmdType = 'start_daily_match';
    payload = { lineup: payloadLineup, seed_key: ctx.dailySpec?.seed_key };
  }
  const result = await command(cmdType, payload, { loading: true });
  if (!result) return;
  app.coachDrafts = {};
  app.coachCancelArmed = false;
  handleSessionResponse(result, ctx.stageId);
}

async function advanceCoachMatch() {
  const session = app.coachSession;
  if (!session?.session_id) return;
  const completedCount = Array.isArray(session.completed_games) ? session.completed_games.length : 0;
  const adjustments = {};
  for (let i = completedCount; i < 3; i++) {
    const draft = coachDraftFor(i, session);
    adjustments[String(i)] = {
      athlete_id: draft.athlete_id,
      tactic: draft.tactic,
      serve_plan: draft.serve_plan,
      receive_plan: draft.receive_plan,
      instruction: draft.instruction,
    };
  }
  const stageId = session.stage_id || app.activeStage;
  const result = await command('advance_stage_match', { session_id: session.session_id, adjustments }, { loading: true });
  if (!result) return;
  app.coachCancelArmed = false;
  handleSessionResponse(result, stageId);
}

async function cancelCoachMatch() {
  const session = app.coachSession;
  if (!session?.session_id) return;
  const result = await command('cancel_stage_match', { session_id: session.session_id }, { loading: true });
  if (!result) return;
  app.coachSession = null;
  app.coachDrafts = {};
  app.coachCancelArmed = false;
  closeModal();
  toast('已放弃本场团体赛，可以重新排阵再挑战。');
  render();
}

function openModal(html, compact = false, view = '') {
  const card = $('#modal-card');
  card.className = `modal-card ${compact ? 'compact' : ''}`;
  card.innerHTML = html;
  $('#modal-layer').hidden = false;
  app.modalView = view || null;
}

function closeModal() {
  $('#modal-layer').hidden = true;
  $('#modal-card').innerHTML = '';
  app.modalView = null;
}

function showConfirm(title, text, action, payload = {}, danger = false) {
  openModal(`<div class="modal-top"><div><h2 id="modal-title">${esc(title)}</h2><p>${esc(text)}</p></div><button class="icon-close" data-close-modal>✕</button></div>
    <div class="modal-actions"><button class="btn ghost" data-close-modal>取消</button><button class="btn ${danger ? 'danger' : ''}" data-action="${esc(action)}">确认</button></div>
    ${payload.slot !== undefined ? `<input type="hidden" data-confirm-slot value="${payload.slot}">` : ''}`, true);
}

function showRecruit(slot) {
  const candidate = state().scouts[slot];
  if (!candidate) return;
  const type = typeInfo(candidate.type);
  const full = state().roster.length >= content().economy.roster_cap;
  openModal(`<div class="modal-top"><div><span class="hero-tag">招募确认</span><h2 id="modal-title">签下 ${esc(candidate.name)}？</h2><p>${esc(type.name)}型 · ${esc(qualityInfo(candidate.quality).name)}品质 · 上限 Lv.${qualityInfo(candidate.quality).level_cap}</p></div><button class="icon-close" data-close-modal>✕</button></div>
    <div class="scout-attrs">${content().attributes.map((attr) => `<div class="scout-attr"><span>${esc(attr.name)}</span><b>${candidate.attributes[attr.key]}</b></div>`).join('')}</div>
    <div class="trait-box"><b>${esc(candidate.trait?.name)}</b><p>${esc(candidate.trait?.description)}</p></div>
    ${affixBox(candidate.affix)}
    ${qualityInfo(candidate.quality).special ? `<div class="legend-ability"><b>LEGENDARY · ${esc(qualityInfo(candidate.quality).special)}</b><p>所有选手共享轨迹预测与甜区击球；传奇的「赛场自适应」能更快更新对手画像、做出更强的针对性适应。</p></div>` : ''}
    ${full ? `<label class="detail-head" style="display:block"><p>队伍已满，请选择要移出的选手：</p><select id="drop-athlete" style="margin-top:8px">${state().roster.map((item) => `<option value="${esc(item.id)}">${esc(item.name)} · ${typeInfo(item.type).name} · ${qualityInfo(item.quality).name}</option>`).join('')}</select></label>` : ''}
    <p class="study-note">签下后将消耗 ${candidate.recruit_cost} 经费和 1 张球探券，该席位会立即补入一名新候选人。移出选手不会返还培养资源。</p>
    <div class="modal-actions"><button class="btn ghost" data-close-modal>取消</button><button class="btn" data-action="confirm-recruit" data-slot="${slot}" ${state().resources.funds < candidate.recruit_cost || state().resources.tickets < 1 ? 'disabled' : ''}>确认签约</button></div>`);
}

function showLegendReveal(candidate, result) {
  const type = typeInfo(candidate.type);
  const quality = qualityInfo(candidate.quality);
  const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const sparks = Array.from({ length: 22 }, (_, index) => {
    const angle = (index * 360 / 22 + (index % 4) * 9) * Math.PI / 180;
    const distance = 180 + (index % 6) * 44;
    const dx = (Math.cos(angle) * distance).toFixed(1);
    const dy = (Math.sin(angle) * distance).toFixed(1);
    return `<i class="legend-spark" style="--dx:${dx}px;--dy:${dy}px;--delay:${(0.98 + (index % 5) * 0.07).toFixed(2)}s"></i>`;
  }).join('');
  const affix = candidate.affix
    ? `${candidate.affix.category === 'behavior' ? '行为词条' : '数值词条 · 旧版'}：${candidate.affix.name} · ${candidate.affix.description}`
    : '暂无词条';

  const layer = document.createElement('div');
  layer.className = 'legend-reveal';
  layer.setAttribute('role', 'dialog');
  layer.setAttribute('aria-modal', 'true');
  layer.setAttribute('aria-label', `传奇选手 ${candidate.name} 签约`);
  layer.innerHTML = `
    <div class="legend-rays" aria-hidden="true"></div>
    <div class="legend-ring" aria-hidden="true"></div>
    <div class="legend-ring ring-late" aria-hidden="true"></div>
    <div class="legend-sparks" aria-hidden="true">${sparks}</div>
    <article class="legend-card">
      <div class="legend-kicker"><span>LEGENDARY SIGNING</span><b>传奇签约</b></div>
      <div class="legend-emblem" aria-hidden="true"><span>L</span></div>
      <p class="legend-pre">球探报告已确认 · ${esc(type.name)}型 · 上限 Lv.${quality.level_cap}</p>
      <h2 class="legend-name">${esc(candidate.name)}</h2>
      <div class="legend-title-line"><i></i><span>${esc(quality.special || '赛场自适应')}</span><i></i></div>
      <div class="legend-details">
        <div class="legend-detail"><small>随机词条</small><b>${esc(affix)}</b></div>
        <div class="legend-detail"><small>个人特长</small><b>${esc(candidate.trait?.name)} · ${esc(candidate.trait?.description)}</b></div>
      </div>
      <div class="legend-cta">点击任意处继续</div>
    </article>`;
  document.body.append(layer);

  let closed = false;
  let timer = 0;
  const dismiss = () => {
    if (closed) return;
    closed = true;
    window.clearTimeout(timer);
    document.removeEventListener('keydown', onKey);
    layer.classList.add('leaving');
    window.setTimeout(() => layer.remove(), 420);
    if (result?.athlete_id) app.selectedAthlete = result.athlete_id;
    render();
    toast(`传奇选手 ${candidate.name} 已加入名册。`);
  };
  const onKey = (event) => {
    if (event.key === 'Escape' || event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      dismiss();
    }
  };
  layer.addEventListener('click', dismiss);
  document.addEventListener('keydown', onKey);
  timer = window.setTimeout(dismiss, reduceMotion ? 3600 : 5800);
}

function formatGameScore(game) {
  if (Array.isArray(game?.set_scores) && game.set_scores.length > 1) {
    return game.set_scores.map((s) => `${s[0]}:${s[1]}`).join(' / ');
  }
  return Array.isArray(game?.score) ? `${game.score[0]} : ${game.score[1]}` : '—';
}

function gameRowHtml(game) {
  const bo3Tag = game?.best_of > 1 ? ' <span class="tag" style="font-size:10px">Bo3</span>' : '';
  return `<div class="game-row"><span>G${esc(game.game ?? '')}</span><span>${esc(game.player_name)} vs ${esc(game.opponent_name)}${bo3Tag}<br><small>${esc(tacticName(game.player_tactic))} / ${esc(tacticName(game.opponent_tactic))}</small></span><b class="score ${game.player_won ? 'win' : 'loss'}">${esc(formatGameScore(game))}</b>${replayButton(game)}</div>`;
}

function showAffixPickerModal(athleteId, mode, slot = 'primary') {
  const athlete = athleteById(athleteId);
  if (!athlete) return;
  const behaviorAffixes = (content().affixes || []).filter((a) => a.category === 'behavior');
  const blocked = new Set();
  if (mode === 'unlock') {
    if (athlete.affix?.key) blocked.add(athlete.affix.key);
  } else {
    if (slot === 'primary' && athlete.affix?.key) blocked.add(athlete.affix.key);
    if (slot === 'primary' && athlete.secondary_affix?.key) blocked.add(athlete.secondary_affix.key);
    if (slot === 'secondary' && athlete.secondary_affix?.key) blocked.add(athlete.secondary_affix.key);
    if (slot === 'secondary' && athlete.affix?.key) blocked.add(athlete.affix.key);
  }
  const costs = content().training_costs || {};
  const cost = mode === 'unlock' ? (costs.secondary_affix_funds || 280) : (costs.retrain_affix_funds || 120);
  const title = mode === 'unlock' ? `为 ${athlete.name} 解锁第二行为词条` : `为 ${athlete.name} 研习${slot === 'secondary' ? '副' : '主'}行为词条`;
  const cards = behaviorAffixes.map((a) => {
    const dis = blocked.has(a.key) || state().resources.funds < cost;
    return `<div class="buff-card" style="border-color:var(--line)">
      <h4>${esc(a.name)}</h4>
      <p style="margin:0;font-size:12px;color:var(--muted);line-height:1.5">${esc(a.description)}</p>
      <button class="btn small" style="margin-top:auto" data-action="${mode === 'unlock' ? 'confirm-unlock-secondary' : 'confirm-retrain-affix'}" data-athlete="${esc(athleteId)}" data-slot="${esc(slot)}" data-affix="${esc(a.key)}" ${dis ? 'disabled' : ''}>${blocked.has(a.key) ? '已装备' : `选择（${cost}经费）`}</button>
    </div>`;
  }).join('');
  openModal(`<div class="modal-top"><div><span class="hero-tag">专项词条研习</span><h2 id="modal-title">${esc(title)}</h2><p>信息完全透明，直接定向研习所需打法词条，无随机抽取。</p></div><button class="icon-close" data-close-modal>✕</button></div>
    <div class="buff-grid">${cards}</div>`, false, 'affix');
}

function showResult(result) {
  app.lastResult = result;
  const mode = result.mode || 'stage';
  const gamesList = result.battle?.games || result.games || [];
  const teamScore = result.team_score || result.battle?.team_score || [gamesList.filter((g) => g.player_won).length, gamesList.filter((g) => !g.player_won).length];
  const games = gamesList.map((game) => `<div class="result-game-card">${gameRowHtml(game)}${analyticsBlock(game)}${diagnosisItems(game)}</div>`).join('');
  const growth = (result.growth || []).map((item) => {
    const athlete = athleteById(item.athlete_id);
    return `${esc(athlete?.name || '首发选手')} +${item.xp} 经验${item.levels ? `，升级（+${item.points} 点属性）` : ''}`;
  }).join('<br>');
  const rewards = result.rewards;
  const stageId = result.stage_id || app.activeStage;
  const stageExists = Boolean(mode === 'stage' && stageId && content().stages.some((s) => s.id === stageId));
  const cleared = Boolean(stageExists && state()?.cleared?.includes(stageId));
  const retryLabel = cleared || result.won ? '调整阵容/战术' : '立即再战（重新排阵）';

  let headline = result.won ? '这一场，拿下了。' : '输掉的每一局，也会留下答案。';
  let subline = result.won ? '奖励已经发放并存档。' : result.study ? `学习型选手研究推进至 Lv.${result.study}（上限 2）；调整阵容、发接发或指令后再来。` : '失败仍有经费和经验，培养或调整战术后可以再挑战。';
  let kicker = `${result.won ? (result.first_clear ? '首次通关' : '比赛胜利') : '本场失利'} · 大比分 ${teamScore[0]} : ${teamScore[1]}`;

  if (mode === 'cup') {
    if (!result.cup_finished) {
      kicker = `巡回杯赛晋级 · ${result.round_name || ''} ${teamScore[0]} : ${teamScore[1]}`;
      headline = '成功晋级下一轮！';
      subline = '上场队员将进入 1 轮休整，请前往「巡回杯赛」三选一临时战术卡！';
    } else if (result.tier === 'champion') {
      kicker = `巡回杯赛夺冠 · 大比分 ${teamScore[0]} : ${teamScore[1]}`;
      headline = '捧起冠军奖杯！';
      subline = rewards?.racket ? `首次夺冠额外获赠限定球拍「${racketInfo(rewards.racket)?.name || rewards.racket}」！` : '全队轮换默契配合，圆满夺得本届杯赛冠军！';
    } else {
      kicker = `巡回杯赛结束 · ${result.round_name || ''} ${teamScore[0]} : ${teamScore[1]}`;
      headline = '本届杯赛止步于此。';
      subline = '已发放保底淘汰赛奖励，调整板凳阵容随时再次出征！';
    }
  } else if (mode === 'endless') {
    kicker = `无尽名人堂 第 ${result.floor || '?'} 层 · ${teamScore[0]} : ${teamScore[1]}`;
    headline = result.won ? `成功突破第 ${result.floor} 层！` : `止步第 ${result.floor} 层。`;
    subline = result.won ? `已开启第 ${result.next_floor} 层挑战，继续刷新俱乐部极限纪录！` : '可随时调整装备与阵容再次冲击本层。';
  } else if (mode === 'daily') {
    kicker = `每日战术谜题 · ${result.seed_key || ''} · ${teamScore[0]} : ${teamScore[1]}`;
    headline = result.won ? '谜题攻破！' : '战术考验尚未过关。';
  }

  const newStarsHtml = Array.isArray(result.new_stars) && result.new_stars.length
    ? `<div class="rested-banner"><b>★ 新点亮 ${result.new_stars.length} 颗关卡挑战星！</b>记得在章节列表领取对应星级宝箱奖励。</div>`
    : '';

  openModal(`<div class="result-banner ${result.won ? '' : 'lost'}"><small>${esc(kicker)}</small><h2 id="modal-title">${esc(headline)}</h2><p>${esc(subline)}</p></div>
    ${newStarsHtml}
    <div class="game-list result-game-list">${games || '<p class="study-note">暂无逐局记录。</p>'}</div>
    ${rewards ? `<div class="reward-row"><div class="reward"><span>训练经费</span><b>+${rewards.funds ?? 0}</b></div><div class="reward"><span>球探券</span><b>+${rewards.tickets ?? 0}</b></div><div class="reward"><span>每人经验</span><b>+${rewards.xp ?? 0}</b></div></div>` : ''}
    ${growth ? `<div class="growth-list">${growth}</div>` : ''}
    <div class="modal-actions"><button class="btn ghost" data-close-modal>返回赛事</button>${stageExists ? `<button class="btn secondary" data-action="retry-stage" data-id="${esc(stageId)}">${retryLabel}</button>` : ''}<button class="btn" data-action="nav" data-view="history" data-close-modal>查看比赛记录</button></div>`, false, 'result');
}

function showFriendlyResult(result) {
  const battle = result.battle || result;
  const gamesList = battle.games || [];
  const athlete = athleteById(result.athlete_id);
  const opponent = athleteById(result.opponent_id);
  const winner = result.won ? athlete : opponent;
  const games = gamesList.map((game) => `<div class="result-game-card">${gameRowHtml(game)}${analyticsBlock(game)}${diagnosisItems(game)}</div>`).join('');
  const ts = battle.team_score || [gamesList.filter((g) => g.player_won).length, gamesList.filter((g) => !g.player_won).length];
  openModal(`<div class="result-banner ${result.won ? '' : 'lost'}"><small>队内对抗 · 三局两胜</small><h2 id="modal-title">${esc(winner?.name || (result.won ? athlete?.name : opponent?.name) || '己方')} 赢下了这场切磋</h2><p>${esc(athlete?.name || '我方')} ${ts[0]} : ${ts[1]} ${esc(opponent?.name || '对手')}。本场不产生奖励、经验或关卡进度。</p></div>
    <div class="game-list result-game-list">${games}</div>
    <div class="modal-actions"><button class="btn" data-close-modal>返回名册</button></div>`, false, 'result');
}

function watchReplay(replayId, startTime) {
  if (!replayId) return;
  const fromCoach = Boolean(app.coachSession && app.modalView === 'coach');
  app.reopenCoachSession = fromCoach;
  closeModal();
  const rawId = String(replayId);
  const replayTarget = /^(?:https?:\/\/|\/)/.test(rawId) || rawId.includes('/') ? rawId : `/api/game/replays/${rawId}`;
  let url = `/arena.html?replay=${encodeURIComponent(replayTarget)}`;
  if (startTime != null && startTime !== '' && isFinite(Number(startTime)) && Number(startTime) >= 0) {
    url += `&t=${encodeURIComponent(Number(startTime))}`;
  }
  $('#viewer-frame').src = url;
  $('#viewer-layer').hidden = false;
}

document.addEventListener('click', async (event) => {
  const nav = event.target.closest('.nav-item');
  if (nav) { setView(nav.dataset.view); return; }
  const target = event.target.closest('[data-action]');
  if (!target) {
    if (event.target.closest('[data-close-modal]')) closeModal();
    return;
  }
  if (target.disabled) return;
  const action = target.dataset.action;
  if (action === 'nav') {
    closeModal();
    setView(target.dataset.view);
  } else if (action === 'campaign-tab') {
    app.campaignTab = target.dataset.tab; render();
  } else if (action === 'club-tab') {
    app.clubTab = target.dataset.tab; render();
  } else if (action === 'jump-campaign-tab') {
    app.campaignTab = target.dataset.tab; setView('campaign');
  } else if (action === 'jump-club-tab') {
    app.clubTab = target.dataset.tab; setView('club');
  } else if (action === 'create-game') {
    const result = await command('new_game', { coach_name: $('#coach-name')?.value || '新晋教练' });
    if (result) toast('执教合同已签下，先去球探室补强队伍吧。');
  } else if (action === 'pick-import') {
    $('#import-file').click();
  } else if (action === 'select-athlete') {
    app.selectedAthlete = target.dataset.id; render();
  } else if (action === 'train') {
    const result = await command('allocate_attribute', { athlete_id: target.dataset.athlete, attribute: target.dataset.attribute });
    if (result) toast('已分配 1 点自由属性。');
  } else if (action === 'claim-milestone') {
    const result = await command('claim_chapter_milestone', { milestone_id: target.dataset.id });
    if (result) toast('章节星级宝箱奖励已领取！');
  } else if (action === 'claim-achievement') {
    const result = await command('claim_achievement', { achievement_id: target.dataset.id });
    if (result) toast('荣誉奖励已领取！');
  } else if (action === 'claim-ach-popup') {
    event.stopPropagation();
    const popupCard = target.closest('.ach-popup');
    const result = await command('claim_achievement', { achievement_id: target.dataset.id });
    if (result) {
      if (popupCard) {
        popupCard.classList.add('leaving');
        window.setTimeout(() => popupCard.remove(), 240);
      }
      toast('成就奖励已领取！');
    }
  } else if (action === 'buy-racket') {
    const result = await command('buy_equipment', { racket: target.dataset.key });
    if (result) toast(`已购置球拍「${racketInfo(target.dataset.key)?.name || target.dataset.key}」，可前往选手名册装配。`);
  } else if (action === 'camp-train') {
    const result = await command('camp_train_athlete', { athlete_id: target.dataset.athlete });
    if (result) toast(`封闭集训完成：+${result.xp} 经验${result.levels ? `，升级并获得 +${result.points} 属性点！` : '。'}`);
  } else if (action === 'open-respec') {
    const ath = athleteById(target.dataset.athlete);
    app.pendingRespecId = target.dataset.athlete;
    showConfirm(`重塑 ${ath?.name || '选手'} 的属性？`, `将消耗 ${content().training_costs?.respec_funds || 80} 经费，把已分配的自由属性点全部返还以重新构筑。`, 'confirm-respec');
  } else if (action === 'confirm-respec') {
    const result = await command('respec_athlete', { athlete_id: app.pendingRespecId });
    if (result) { closeModal(); toast(`属性重塑完成，返还 ${result.refunded_points} 点自由属性。`); }
  } else if (action === 'open-retrain-affix') {
    showAffixPickerModal(target.dataset.athlete, 'retrain', target.dataset.slot || 'primary');
  } else if (action === 'confirm-retrain-affix') {
    const result = await command('retrain_affix', { athlete_id: target.dataset.athlete, affix_key: target.dataset.affix, slot: target.dataset.slot || 'primary' });
    if (result) { closeModal(); toast(`词条研习成功：已装配「${result.affix?.name || ''}」。`); }
  } else if (action === 'open-unlock-secondary') {
    showAffixPickerModal(target.dataset.athlete, 'unlock', 'secondary');
  } else if (action === 'confirm-unlock-secondary') {
    const result = await command('unlock_secondary_affix', { athlete_id: target.dataset.athlete, affix_key: target.dataset.affix });
    if (result) { closeModal(); toast(`双词条解锁成功：第二词条「${result.secondary_affix?.name || ''}」已生效！`); }
  } else if (action === 'open-lab-for') {
    defaultLabDraft();
    app.labDraft.athlete_id = target.dataset.athlete;
    if (app.labDraft.opponent_id === target.dataset.athlete) {
      const other = state().roster.find((a) => a.id !== target.dataset.athlete);
      if (other) app.labDraft.opponent_id = other.id;
    }
    app.clubTab = 'lab';
    setView('club');
  } else if (action === 'run-lab-compare') {
    const d = defaultLabDraft();
    const payload = {
      athlete_id: d.athlete_id,
      opponent_kind: d.opponent_kind,
      opponent_id: d.opponent_id,
      opponent_tactic: d.opponent_tactic,
      stage_id: d.stage_id,
      opponent_index: Number(d.opponent_index || 0),
      seed: d.seed,
      plan_a: d.plan_a,
      plan_b: d.plan_b,
    };
    const result = await command('compare_tactics', payload, { loading: true });
    if (result) {
      app.labResult = result;
      render();
      toast(`A/B 同种子对照完成（种子 ${result.seed}）。`);
    }
  } else if (action === 'start-cup') {
    const result = await command('start_cup', { cup_id: target.dataset.id });
    if (result) { app.campaignTab = 'cup'; render(); toast('已报名巡回杯赛，八强对阵已生成！'); }
  } else if (action === 'pick-cup-buff') {
    const result = await command('pick_cup_buff', { buff_key: target.dataset.key });
    if (result) toast(`已选用杯赛战术卡「${cupBuffInfo(target.dataset.key)?.name || target.dataset.key}」！`);
  } else if (action === 'confirm-abandon-cup') {
    showConfirm('放弃当前巡回杯赛？', '放弃后将按已胜轮次发放少量保底经费，杯赛进度将清空。', 'abandon-cup', {}, true);
  } else if (action === 'abandon-cup') {
    const result = await command('abandon_cup', {});
    if (result) { closeModal(); toast(`已放弃杯赛${result.consolation_funds ? `，获得保底 ${result.consolation_funds} 经费。` : '。'}`); }
  } else if (action === 'open-cup-prep') {
    openCupPrep();
  } else if (action === 'open-endless-prep') {
    openEndlessPrep();
  } else if (action === 'open-daily-prep') {
    openDailyPrep();
  } else if (action === 'open-stage') {
    openStage(target.dataset.id);
  } else if (action === 'launch-prep-match' || action === 'play-stage') {
    await launchPrepMatch();
  } else if (action === 'retry-stage') {
    closeModal();
    openStage(target.dataset.id);
  } else if (action === 'coach-advance') {
    await advanceCoachMatch();
  } else if (action === 'coach-cancel') {
    if (app.coachSession) {
      app.coachCancelArmed = true;
      renderCoachBench(app.coachSession);
    }
  } else if (action === 'coach-cancel-back') {
    app.coachCancelArmed = false;
    if (app.coachSession) renderCoachBench(app.coachSession);
  } else if (action === 'coach-cancel-confirm') {
    await cancelCoachMatch();
  } else if (action === 'resume-coach-bench') {
    const session = app.coachSession || state()?.active_match;
    if (session) {
      app.coachSession = session;
      app.coachCancelArmed = false;
      renderCoachBench(session);
    } else {
      toast('当前没有待处理的场间比赛。');
    }
  } else if (action === 'play-friendly') {
    const opponentId = $('#friendly-opponent')?.value;
    if (!opponentId) { toast('至少需要两名选手才能进行队内对抗。', 'error'); return; }
    const result = await command('play_friendly', {
      athlete_id: target.dataset.athlete,
      opponent_id: opponentId,
      athlete_tactic: $('#friendly-athlete-tactic')?.value,
      opponent_tactic: $('#friendly-opponent-tactic')?.value,
    }, { loading: true });
    if (result) showFriendlyResult(result);
  } else if (action === 'recruit') {
    showRecruit(Number(target.dataset.slot));
  } else if (action === 'confirm-recruit') {
    const slot = Number(target.dataset.slot);
    const candidate = state().scouts[slot];
    const drop = $('#drop-athlete')?.value;
    const result = await command('recruit', { slot, drop_id: drop || null });
    if (result) {
      closeModal();
      if (candidate?.quality === 'legend') showLegendReveal(candidate, result);
      else toast('选手已加入名册，球探板也补入了新候选人。');
    }
  } else if (action === 'refresh-scouts') {
    showConfirm('刷新球探板？', state().free_scout_refresh > 0 ? '本次使用一次免费刷新。' : `本次会消耗 ${content().economy.refresh_cost} 经费。`, 'confirm-refresh');
  } else if (action === 'confirm-refresh') {
    const result = await command('refresh_scouts', {});
    if (result) { closeModal(); toast(result.used_free_refresh ? '已使用免费刷新。' : '球探板已刷新。'); }
  } else if (action === 'watch-replay') {
    watchReplay(target.dataset.replay, target.dataset.t != null ? Number(target.dataset.t) : undefined);
  } else if (action === 'watch-replay-at') {
    const t = Number(target.dataset.t);
    watchReplay(target.dataset.replay, Number.isFinite(t) ? t : undefined);
  } else if (action === 'confirm-import') {
    const result = await command('import_save', { save: app.pendingImport });
    if (result) { closeModal(); app.selectedAthlete = null; render(); toast('存档已导入。'); }
  } else if (action === 'confirm-new-game') {
    const result = await command('new_game', { coach_name: state()?.coach_name || '新晋教练' });
    if (result) { closeModal(); app.selectedAthlete = null; app.view = 'home'; render(); toast('新的执教生涯已经开始。'); }
  } else if (action === 'confirm-clear-replays') {
    const result = await command('clear_replays', {});
    if (result) {
      closeModal();
      if (!result.removed) {
        toast('没有可清理的比赛录像。');
      } else {
        const size = result.freed_bytes >= 1024 * 1024
          ? `${(result.freed_bytes / 1024 / 1024).toFixed(1)} MB`
          : `${Math.max(1, Math.round(result.freed_bytes / 1024))} KB`;
        toast(`已清理 ${result.removed} 个录像，释放 ${size}。`);
      }
    }
  }
});

document.addEventListener('change', async (event) => {
  const equipField = event.target.closest('[data-equip-field]');
  if (equipField) {
    const payload = { athlete_id: equipField.dataset.athlete };
    payload[equipField.dataset.equipField] = equipField.value;
    const result = await command('equip_athlete', payload);
    if (result) toast('装备配置已更新。');
    return;
  }
  const labRoot = event.target.closest('[data-lab-root]');
  if (labRoot) {
    const d = defaultLabDraft();
    d[labRoot.dataset.labRoot] = labRoot.value;
    if (labRoot.dataset.labRoot === 'athlete_id' && d.opponent_id === d.athlete_id) {
      const other = state().roster.find((a) => a.id !== d.athlete_id);
      if (other) d.opponent_id = other.id;
    }
    if (labRoot.dataset.labRoot === 'stage_id') d.opponent_index = 0;
    render();
    return;
  }
  const labPlan = event.target.closest('[data-lab-plan]');
  if (labPlan) {
    const d = defaultLabDraft();
    d[labPlan.dataset.labPlan][labPlan.dataset.labField] = labPlan.value;
    return;
  }
  const coachField = event.target.closest('[data-coach-field]');
  if (coachField) {
    const index = Number(coachField.dataset.coachIndex);
    const field = coachField.dataset.coachField;
    const session = app.coachSession;
    const current = coachDraftFor(index, session || {});
    if (field === 'athlete_id' && session) {
      const oldId = current.athlete_id;
      const newId = coachField.value;
      const completedCount = (session.completed_games || []).length;
      for (let j = completedCount; j < 3; j++) {
        if (j !== index) {
          const other = coachDraftFor(j, session);
          if (other.athlete_id === newId) {
            other.athlete_id = oldId;
            app.coachDrafts[j] = other;
          }
        }
      }
      current.athlete_id = newId;
      app.coachDrafts[index] = current;
      renderCoachBench(session);
      return;
    }
    current[field] = coachField.value;
    app.coachDrafts[index] = current;
    if (field === 'tactic' && session) renderCoachBench(session);
    return;
  }
  if (!app.editingLineup) return;
  const athleteSelect = event.target.closest('[data-lineup-athlete]');
  const tacticSelect = event.target.closest('[data-lineup-tactic]');
  const serveSelect = event.target.closest('[data-lineup-serve]');
  const receiveSelect = event.target.closest('[data-lineup-receive]');
  const instructionSelect = event.target.closest('[data-lineup-instruction]');
  if (athleteSelect) {
    const index = Number(athleteSelect.dataset.lineupAthlete);
    const oldId = app.editingLineup[index].athlete_id;
    const newId = athleteSelect.value;
    const other = app.editingLineup.findIndex((item, i) => i !== index && item.athlete_id === newId);
    if (other >= 0) app.editingLineup[other].athlete_id = oldId;
    app.editingLineup[index].athlete_id = newId;
    const editor = $('#lineup-editor');
    if (editor) editor.innerHTML = lineupEditor();
  } else if (tacticSelect) {
    app.editingLineup[Number(tacticSelect.dataset.lineupTactic)].tactic = tacticSelect.value;
    const editor = $('#lineup-editor');
    if (editor) editor.innerHTML = lineupEditor();
  } else if (serveSelect) {
    app.editingLineup[Number(serveSelect.dataset.lineupServe)].serve_plan = serveSelect.value;
  } else if (receiveSelect) {
    app.editingLineup[Number(receiveSelect.dataset.lineupReceive)].receive_plan = receiveSelect.value;
  } else if (instructionSelect) {
    app.editingLineup[Number(instructionSelect.dataset.lineupInstruction)].instruction = instructionSelect.value;
  }
});

$('#btn-export').addEventListener('click', () => {
  if (!state()) { toast('还没有可以导出的存档。', 'error'); return; }
  window.location.assign('/api/game/export');
});
$('#btn-import').addEventListener('click', () => $('#import-file').click());
$('#import-file').addEventListener('change', async (event) => {
  const file = event.target.files?.[0];
  event.target.value = '';
  if (!file) return;
  try {
    app.pendingImport = JSON.parse(await file.text());
    showConfirm('导入这份存档？', '导入会替换当前进度。导入前建议先导出当前存档。', 'confirm-import', {}, true);
  } catch { toast('文件不是有效的 JSON 存档。', 'error'); }
});
$('#btn-new').addEventListener('click', () => {
  if (state()) showConfirm('重新开始？', '当前本地进度会被新的教练存档替换，且无法撤销。', 'confirm-new-game', {}, true);
  else setView('home');
});
$('#btn-clear-replays').addEventListener('click', () => {
  showConfirm('清空比赛录像？', '会删除所有回放文件，但保留历史记录中的比分、数据与诊断；不影响球员、资源与关卡进度。', 'confirm-clear-replays', {}, true);
});

$('#close-viewer').addEventListener('click', () => {
  $('#viewer-layer').hidden = true;
  $('#viewer-frame').src = 'about:blank';
  if (app.reopenCoachSession && app.coachSession) {
    app.reopenCoachSession = false;
    renderCoachBench(app.coachSession);
  } else {
    app.reopenCoachSession = false;
  }
});
document.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape') return;
  if (!$('#viewer-layer').hidden) { $('#close-viewer').click(); return; }
  if (!$('#modal-layer').hidden) closeModal();
});

refresh().catch((error) => {
  $('#content').innerHTML = `<div class="empty">无法加载游戏：${esc(error.message)}</div>`;
});
