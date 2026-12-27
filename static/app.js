const $ = (sel) => document.querySelector(sel);

const LS = {
  apiKey: 'suiveur.apiKey',
  userKey: 'suiveur.userKey',
  env: 'suiveur.env',
  budget: 'suiveur.budget',
};

const PERIOD_LABELS = {
  CurrMonth: 'Mois en cours',
  OneMonthAgo: 'Mois dernier (-1)',
  TwoMonthsAgo: 'Il y a 2 mois',
  CurrQuarter: 'Trimestre en cours',
  ThreeMonthsAgo: 'Il y a 3 mois',
  SixMonthsAgo: 'Il y a 6 mois',
  CurrYear: 'Année en cours',
  OneYearAgo: 'Année dernière (-1)',
  LastYear: 'Année dernière',
  LastTwoYears: '2 dernières années',
  AbsOneYear: '12 mois glissants',
  AbsTwoYears: '24 mois glissants',
};

const app = {
  apiKey: localStorage.getItem(LS.apiKey) || '',
  userKey: localStorage.getItem(LS.userKey) || '',
  env: localStorage.getItem(LS.env) === 'real' ? 'real' : 'demo',
  budget: Number(localStorage.getItem(LS.budget)) > 0 ? Number(localStorage.getItem(LS.budget)) : 250,
  period: 'CurrYear',
  sort: '-gain',
  preset: 'equilibre',
  popularOnly: false,
  traders: [],
  account: null,
  sample: false,
  config: null,
  pending: null,
};

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
}

function fmtGain(value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  const pct = value * 100;
  return (pct > 0 ? '+' : '') + pct.toFixed(1).replace('.', ',') + ' %';
}

function fmtFlexiblePct(value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  const pct = Math.abs(value) <= 1 ? value * 100 : value;
  return pct.toFixed(0) + ' %';
}

function fillSelect(el, entries, value) {
  el.innerHTML = entries.map(([v, label]) => `<option value="${esc(v)}">${esc(label)}</option>`).join('');
  if (value && entries.some(([v]) => v === value)) el.value = value;
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (!app.sample) {
    headers['X-Etoro-Api-Key'] = app.apiKey;
    headers['X-Etoro-User-Key'] = app.userKey;
    headers['X-Etoro-Env'] = app.env;
  }
  if (app.env === 'real' && options.realConfirmed) headers['X-Etoro-Confirm-Real'] = 'REEL';
  let body;
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(options.body);
  }
  const res = await fetch(path, { method: options.method || 'GET', headers, body });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Erreur ${res.status}`);
  return data;
}

function log(text, ok = true) {
  const list = $('#logList');
  if (list.dataset.empty !== 'no') {
    list.innerHTML = '';
    list.dataset.empty = 'no';
  }
  const li = document.createElement('li');
  li.className = ok ? 'ok' : 'ko';
  const time = new Date().toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  li.innerHTML = `<span class="muted">${time}</span> ${esc(text)}`;
  list.prepend(li);
  while (list.children.length > 12) list.lastElementChild.remove();
}

function renderEnv() {
  const badge = $('#envBadge');
  badge.textContent = app.env === 'real' ? 'Réel' : 'Démo';
  badge.className = 'badge ' + (app.env === 'real' ? 'real' : 'demo');
}

function mirrors() {
  const portfolio = (app.account && app.account.clientPortfolio) || {};
  return portfolio.mirrors || [];
}

function followedNames() {
  const set = new Set();
  for (const mirror of mirrors()) {
    if (mirror.parentUsername) set.add(String(mirror.parentUsername).toLowerCase());
  }
  return set;
}

function engagedAmount() {
  if (app.sample) return 0;
  let sum = 0;
  for (const mirror of mirrors()) {
    for (const position of mirror.positions || []) sum += Number(position.amount || 0);
  }
  return Math.round(sum * 100) / 100;
}

function renderSummary() {
  const list = mirrors();
  $('#engagedLabel').textContent = app.sample ? '—' : engagedAmount().toFixed(2);
  $('#copiesCountLabel').textContent = app.sample ? '—' : String(list.length);
}

function renderTraders() {
  const tbody = $('#tradersBody');
  const followed = followedNames();
  if (!app.traders.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="empty">Aucun trader ne passe les filtres de ce profil.</td></tr>';
    return;
  }
  tbody.innerHTML = '';
  for (const trader of app.traders) {
    const name = trader.username || '—';
    const key = String(name).toLowerCase();
    const isFollowed = followed.has(key);
    const tr = document.createElement('tr');
    const sub = trader.fullName ? `<small class="muted">${esc(trader.fullName)}</small>` : '';
    const pill = isFollowed ? ' <span class="pill">déjà suivi</span>' : '';
    tr.innerHTML = `
      <td><strong>${esc(name)}</strong>${pill}${sub}</td>
      <td>${trader.type === 'smart-portfolio' ? 'Portefeuille' : 'Trader'}</td>
      <td class="num gain">${fmtGain(trader.gain)}</td>
      <td class="num">${trader.riskScore != null ? esc(trader.riskScore) + '/10' : '—'}</td>
      <td class="num">${trader.copiers != null ? Number(trader.copiers).toLocaleString('fr-FR') : '—'}</td>
      <td class="num">${fmtFlexiblePct(trader.profitableMonthsPct)}</td>
      <td class="num"></td>`;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'primary small-btn';
    button.textContent = isFollowed ? 'Suivi' : 'Copier';
    button.disabled = app.sample || isFollowed;
    if (!button.disabled) button.addEventListener('click', () => openCopyDialog(trader));
    tr.lastElementChild.appendChild(button);
    tbody.appendChild(tr);
  }
}

function renderAccount() {
  const tbody = $('#copiesBody');
  if (app.sample) {
    tbody.innerHTML = '<tr><td colspan="7" class="empty">Exemple : aucune copie réelle.</td></tr>';
    return;
  }
  const list = mirrors();
  if (!list.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="empty">Aucune copie en cours.</td></tr>';
    return;
  }
  const STATUS = { 0: 'Actif', 1: 'En pause', 2: 'Fermeture', 3: 'Alignement' };
  tbody.innerHTML = '';
  for (const mirror of list) {
    const positions = mirror.positions || [];
    const invested = positions.reduce((sum, p) => sum + Number(p.amount || 0), 0);
    const pnl = Number(mirror.closedPositionsNetProfit || 0);
    const status = STATUS[mirror.mirrorStatusID] ?? (mirror.isPaused ? 'En pause' : 'Statut ' + (mirror.mirrorStatusID ?? '?'));
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><strong>${esc(mirror.parentUsername || 'CID ' + (mirror.parentCID ?? '?'))}</strong><small class="muted">miroir ${esc(mirror.mirrorID ?? '—')}</small></td>
      <td>${esc(status)}</td>
      <td class="num">${positions.length}</td>
      <td class="num">${invested.toFixed(2)}</td>
      <td class="num ${pnl >= 0 ? 'gain' : 'loss'}">${(pnl >= 0 ? '+' : '') + pnl.toFixed(2)}</td>
      <td>${mirror.startedCopyDate ? esc(String(mirror.startedCopyDate).slice(0, 10)) : '—'}</td>
      <td class="num"></td>`;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'danger small-btn';
    button.textContent = 'Fermer';
    button.addEventListener('click', () => closeCopy(mirror));
    tr.lastElementChild.appendChild(button);
    tbody.appendChild(tr);
  }
}

async function loadTraders() {
  const tbody = $('#tradersBody');
  tbody.innerHTML = '<tr><td colspan="7" class="empty">Chargement…</td></tr>';
  try {
    if (app.sample) {
      const data = await fetch('sample_rankings.json').then((r) => r.json());
      app.traders = data.results || [];
      $('#filtersHint').textContent = "Données fictives : elles servent seulement à montrer l'interface.";
    } else {
      const params = new URLSearchParams({ period: app.period, sort: app.sort, preset: app.preset });
      if (app.popularOnly) params.set('popularOnly', '1');
      const data = await api('/api/rankings?' + params.toString());
      app.traders = data.traders || [];
      const cfg = app.config.presets[app.preset];
      $('#filtersHint').textContent =
        `Profil ${cfg.label} : risque ≤ ${cfg.risk_score_max}/10, copieurs ≥ ${cfg.copiers_min}, ` +
        `mois positifs ≥ ${Math.round(cfg.profitable_months_min * 100)} %. ` +
        `${app.traders.length} trader(s) passent les filtres.`;
    }
    renderTraders();
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty error">${esc(err.message)}</td></tr>`;
    log('Classement : ' + err.message, false);
  }
}

async function loadAccount() {
  if (app.sample) {
    app.account = null;
    renderAccount();
    renderSummary();
    return;
  }
  try {
    app.account = await api('/api/account');
    renderAccount();
    renderSummary();
  } catch (err) {
    log('Compte : ' + err.message, false);
    renderSummary();
  }
}

function openCopyDialog(trader) {
  app.pending = trader;
  const cfg = app.config.presets[app.preset];
  const limits = app.config.limits;
  const minPerTrader = Number(limits.minPerTrader) || 0;
  const remaining = Math.max(0, app.budget - engagedAmount());
  const perTrader = Math.floor(Math.min(remaining, app.budget / cfg.max_traders));
  const suggested = remaining >= minPerTrader ? Math.min(limits.maxPerTrader, Math.max(minPerTrader, perTrader)) : 0;
  $('#dialogAmount').min = String(minPerTrader || 1);
  $('#dialogTrader').textContent = trader.username;
  $('#dialogMeta').textContent =
    `Gain ${fmtGain(trader.gain)} sur la période · risque ${trader.riskScore ?? '—'}/10 · ` +
    `${trader.copiers ?? '—'} copieurs. ` +
    (app.env === 'real' ? 'MODE RÉEL : argent réel.' : 'Mode démo : argent virtuel.');
  $('#dialogAmount').value = suggested > 0 ? suggested : '';
  $('#dialogBudgetHint').textContent =
    `Budget ${app.budget} · exposition ouverte ${engagedAmount().toFixed(2)} · disponible ${remaining.toFixed(2)} ` +
    `· minimum eToro ${minPerTrader} par trader (montants dans la devise du compte).`;
  $('#dialogError').hidden = true;
  $('#realConfirmWrap').hidden = app.env !== 'real';
  $('#realConfirmInput').value = '';
  $('#copyDialog').showModal();
}

async function submitCopy() {
  const trader = app.pending;
  if (!trader) return;
  const errBox = $('#dialogError');
  const showErr = (message) => {
    errBox.textContent = message;
    errBox.hidden = false;
  };
  const amount = Number($('#dialogAmount').value);
  if (!Number.isFinite(amount) || amount <= 0) return showErr('Entre un montant positif.');
  const minPerTrader = Number(app.config.limits.minPerTrader) || 0;
  if (amount < minPerTrader) {
    return showErr(`Minimum eToro : ${minPerTrader} par trader.`);
  }
  if (amount > app.config.limits.maxPerTrader) {
    return showErr(`Plafond par trader : ${app.config.limits.maxPerTrader}.`);
  }
  const remaining = Math.max(0, app.budget - engagedAmount());
  if (amount > remaining + 0.005) return showErr('Ce montant dépasse le budget restant.');
  if (app.env === 'real' && $('#realConfirmInput').value.trim().toUpperCase() !== 'REEL') {
    return showErr('Tape REEL pour confirmer le mode réel.');
  }
  const button = $('#dialogSubmit');
  button.disabled = true;
  try {
    const body = { amount, ...(trader.cid != null ? { cid: trader.cid } : { username: trader.username }) };
    const data = await api('/api/copies', { method: 'POST', body, realConfirmed: true });
    log(`Copie lancée : ${trader.username} pour ${amount} (réf. ${data.referenceID}).`, true);
    $('#copyDialog').close();
    await loadAccount();
    renderTraders();
  } catch (err) {
    showErr(err.message);
    log(`Copie ${trader.username} : ${err.message}`, false);
  } finally {
    button.disabled = false;
  }
}

async function closeCopy(mirror) {
  const name = mirror.parentUsername || `miroir ${mirror.mirrorID}`;
  if (app.env === 'real' && !confirm(`MODE RÉEL : fermer la copie de ${name} ? Les positions seront vendues.`)) return;
  if (!confirm(`Fermer la copie de ${name} ? eToro vend les positions de cette copie.`)) return;
  try {
    const body = mirror.mirrorID
      ? { mirrorID: mirror.mirrorID, unregisterType: 'Close' }
      : { username: mirror.parentUsername, unregisterType: 'Close' };
    await api('/api/copies/close', { method: 'POST', body, realConfirmed: true });
    log(`Fermeture demandée : ${name}.`, true);
    await loadAccount();
    renderTraders();
  } catch (err) {
    log(`Fermeture ${name} : ${err.message}`, false);
  }
}

function renderLoggedOut() {
  $('#keysPanel').hidden = false;
  $('#app').hidden = true;
  $('#sampleBanner').hidden = true;
}

async function enterApp() {
  $('#keysPanel').hidden = true;
  $('#sampleBanner').hidden = !app.sample;
  $('#app').hidden = false;
  if (!app.sample) {
    await loadTraders();
    await loadAccount();
  } else {
    await loadTraders();
    renderAccount();
    renderSummary();
  }
}

function bindEvents() {
  $('#keysForm').addEventListener('submit', (event) => {
    event.preventDefault();
    const apiKey = $('#apiKeyInput').value.trim();
    const userKey = $('#userKeyInput').value.trim();
    const env = $('#envSelect').value === 'real' ? 'real' : 'demo';
    if (!apiKey || !userKey) return;
    app.apiKey = apiKey;
    app.userKey = userKey;
    app.env = env;
    app.sample = false;
    localStorage.setItem(LS.apiKey, apiKey);
    localStorage.setItem(LS.userKey, userKey);
    localStorage.setItem(LS.env, env);
    renderEnv();
    log(`Compte connecté en mode ${env === 'real' ? 'réel' : 'démo'}.`, true);
    enterApp();
  });

  $('#sampleBtn').addEventListener('click', () => {
    app.sample = true;
    enterApp();
  });

  $('#disconnectBtn').addEventListener('click', () => {
    for (const key of Object.values(LS)) localStorage.removeItem(key);
    app.apiKey = '';
    app.userKey = '';
    app.env = 'demo';
    app.sample = false;
    app.account = null;
    app.traders = [];
    app.budget = 250;
    $('#budgetInput').value = 250;
    $('#apiKeyInput').value = '';
    $('#userKeyInput').value = '';
    renderEnv();
    renderLoggedOut();
  });

  $('#refreshBtn').addEventListener('click', loadTraders);
  $('#refreshAccountBtn').addEventListener('click', loadAccount);

  $('#presetSelect').addEventListener('change', (event) => {
    app.preset = event.target.value;
    loadTraders();
  });
  $('#periodSelect').addEventListener('change', (event) => {
    app.period = event.target.value;
    loadTraders();
  });
  $('#sortSelect').addEventListener('change', (event) => {
    app.sort = event.target.value;
    loadTraders();
  });
  $('#popularCheck').addEventListener('change', (event) => {
    app.popularOnly = event.target.checked;
    loadTraders();
  });

  $('#budgetInput').addEventListener('change', (event) => {
    const value = Number(event.target.value);
    if (Number.isFinite(value) && value > 0) {
      app.budget = value;
      localStorage.setItem(LS.budget, String(value));
    } else {
      event.target.value = app.budget;
    }
    renderSummary();
  });

  $('#copyForm').addEventListener('submit', (event) => {
    event.preventDefault();
    submitCopy();
  });
  $('#dialogCancel').addEventListener('click', () => $('#copyDialog').close());
}

async function init() {
  app.config = await fetch('/api/config').then((r) => r.json());
  fillSelect(
    $('#presetSelect'),
    Object.entries(app.config.presets).map(([key, cfg]) => [key, `${cfg.label} — risque ≤ ${cfg.risk_score_max}, ${cfg.max_traders} traders max`]),
    app.preset,
  );
  fillSelect($('#periodSelect'), app.config.periods.map((p) => [p, PERIOD_LABELS[p] || p]), app.period);
  fillSelect($('#sortSelect'), app.config.sorts.map((s) => [s, app.config.sortLabels[s] || s]), app.sort);
  $('#budgetInput').value = app.budget;
  $('#envSelect').value = app.env;
  renderEnv();
  bindEvents();
  if (app.apiKey && app.userKey) {
    enterApp();
  } else {
    renderLoggedOut();
  }
}

init().catch((err) => {
  log('Initialisation : ' + err.message, false);
});
