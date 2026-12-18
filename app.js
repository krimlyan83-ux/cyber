'use strict';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const wsProto = location.protocol === 'https:' ? 'wss:' : 'ws:';
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtB = n => { if (n == null) return '—'; const u = ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ']; let i = 0; while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; } return n.toFixed(i ? 1 : 0) + ' ' + u[i]; };
const fmtUp = s => { const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60); return (d ? d + 'д ' : '') + h + 'ч ' + m + 'м'; };
const kv = (el, pairs) => { el.innerHTML = pairs.filter(Boolean).map(([k, v]) => `<div><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join(''); };
const sleep = ms => new Promise(r => setTimeout(r, ms));
let ME = null, CFG = {}, started = false;

/* ---------------------------------------------------------------- api */
async function api(path, opts = {}) {
  const o = { credentials: 'same-origin', ...opts, headers: { 'Content-Type': 'application/json' } };
  if (o.body && typeof o.body !== 'string') o.body = JSON.stringify(o.body);
  const r = await fetch(path, o);
  if (r.status === 401 && !path.startsWith('/api/auth') && path !== '/api/login') { showLogin(); throw new Error('auth'); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : r.statusText);
  return data;
}
const post = (p, body) => api(p, { method: 'POST', body });

/* ---------------------------------------------------------------- sound */
const sfx = (() => {
  let ctx = null, muted = false, last = 0;
  try { muted = localStorage.getItem('cd_mute') === '1'; } catch (e) { }
  const ensure = () => { if (!ctx) { const A = window.AudioContext || window.webkitAudioContext; if (!A) return null; ctx = new A(); } if (ctx.state === 'suspended') ctx.resume(); return ctx; };
  const tone = (f, d, type = 'sine', v = .05, when = 0, slide = 0) => {
    if (muted) return; const c = ensure(); if (!c) return;
    const t = c.currentTime + when, o = c.createOscillator(), g = c.createGain();
    o.type = type; o.frequency.setValueAtTime(f, t);
    if (slide) o.frequency.exponentialRampToValueAtTime(Math.max(20, f + slide), t + d);
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(v, t + .01); g.gain.exponentialRampToValueAtTime(.0001, t + d);
    o.connect(g); g.connect(c.destination); o.start(t); o.stop(t + d + .03);
  };
  let nbuf = null;
  const noise = (d, f1, f2, v, when = 0, q = 4, type = 'bandpass') => {
    if (muted) return; const c = ensure(); if (!c) return;
    if (!nbuf) { nbuf = c.createBuffer(1, c.sampleRate, c.sampleRate); const a = nbuf.getChannelData(0); for (let i = 0; i < a.length; i++) a[i] = Math.random() * 2 - 1; }
    const t = c.currentTime + when, s = c.createBufferSource(), f = c.createBiquadFilter(), g = c.createGain();
    s.buffer = nbuf; f.type = type; f.Q.value = q;
    f.frequency.setValueAtTime(f1, t); f.frequency.exponentialRampToValueAtTime(Math.max(30, f2), t + d);
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(v, t + Math.min(.02, d / 4)); g.gain.exponentialRampToValueAtTime(.0001, t + d);
    s.connect(f); f.connect(g); g.connect(c.destination); s.start(t, Math.random() * .5); s.stop(t + d + .02);
  };
  return {
    unlock: ensure, isMuted: () => muted,
    toggle() { muted = !muted; try { localStorage.setItem('cd_mute', muted ? '1' : '0'); } catch (e) { } if (!muted) this.pop(2); return muted; },
    tick() { noise(.03, 3000 + Math.random() * 3000, 2500, .05, 0, 6, 'highpass'); },
    key() { const n = performance.now(); if (n - last < 30) return; last = n; noise(.035, 2200, 900, .06, 0, 3); tone(110, .03, 'square', .012); },
    pop(i = 0) { tone(300 + i * 40, .07, 'square', .018); noise(.08, 1800, 400, .03, 0, 5); },
    whoosh() { noise(1.1, 150, 5000, .09, 0, 1.2); tone(55, 1.1, 'sawtooth', .03, 0, 60); },
    granted() { tone(55, .9, 'sawtooth', .06); tone(110, .7, 'square', .02, 0, -40); noise(.25, 6000, 300, .08, .05, 1); tone(880, .05, 'square', .02, .35); tone(880, .05, 'square', .02, .45); tone(1320, .12, 'square', .02, .55); },
  };
})();
['pointerdown', 'keydown'].forEach(ev => window.addEventListener(ev, () => sfx.unlock(), { once: true }));

/* ---------------------------------------------------------------- login: только Google, авто-вход для вернувшихся */
const seen = () => { try { return localStorage.getItem('cd_seen') === '1'; } catch (e) { return false; } };
const loadGis = () => new Promise((res, rej) => {
  if (window.google && google.accounts) return res();
  const s = document.createElement('script'); s.src = 'https://accounts.google.com/gsi/client'; s.async = true; s.onload = res; s.onerror = () => rej(new Error('gsi')); document.head.appendChild(s);
});
async function onCred(resp) {
  $('#login-err').textContent = ''; $('#recog').classList.remove('hidden'); $('#g-btn').classList.add('hidden');
  try {
    const r = await post('/api/auth/google', { credential: resp.credential });
    try { localStorage.setItem('cd_seen', '1'); } catch (e) { }
    ME = await api('/api/me'); await enter(r.new);
  } catch (e) { $('#recog').classList.add('hidden'); $('#g-btn').classList.remove('hidden'); $('#login-err').textContent = e.message; }
}
async function showLogin() {
  if (started) { location.reload(); return; }
  $('#login').classList.remove('hidden');
  if (CFG.password_login) { $('#pw-form').classList.remove('hidden'); $('#login-sub').textContent = 'ЛОКАЛЬНЫЙ ВХОД ПО ПАРОЛЮ (GOOGLE_CLIENT_ID не задан)'; $('#pw').focus(); return; }
  const returning = seen();
  if (returning) { $('#recog').classList.remove('hidden'); $('#g-btn').classList.add('hidden'); $('#login-hint').classList.add('hidden'); }
  const reveal = () => { $('#recog').classList.add('hidden'); $('#g-btn').classList.remove('hidden'); $('#login-hint').classList.remove('hidden'); };
  try {
    await loadGis();
    google.accounts.id.initialize({ client_id: CFG.google_client_id, callback: onCred, auto_select: true, cancel_on_tap_outside: false, itp_support: true });
    google.accounts.id.renderButton($('#g-btn'), { theme: 'filled_black', size: 'large', shape: 'rectangular', text: 'continue_with', width: 280, locale: 'ru' });
    google.accounts.id.prompt(n => { if (n.isNotDisplayed && (n.isNotDisplayed() || n.isSkippedMoment())) reveal(); });
    if (returning) setTimeout(reveal, 6000);
  } catch (e) { reveal(); $('#login-err').textContent = 'Не удалось загрузить вход Google (проверь интернет / блокировщик).'; }
}
$('#pw-form').addEventListener('submit', async e => {
  e.preventDefault(); sfx.unlock(); $('#login-err').textContent = '';
  try { await post('/api/login', { password: $('#pw').value }); $('#pw').value = ''; ME = await api('/api/me'); await enter(false); }
  catch (err) { if (err.message !== 'auth') $('#login-err').textContent = err.message; }
});

async function boot(first) {
  const mods = ['pty subsystem', 'telemetry sampler', 'file service', 'polyglot runner', 'cyber lab', 'globe renderer', 'geoip bridge', 'audio engine', 'editor core', 'websocket mux'];
  const lines = ['CYBERDECK KERNEL 2.0 — COLD BOOT', 'CPU0..CPU' + ((navigator.hardwareConcurrency || 4) - 1) + ' online', 'mounting /workspace ... done', 'checking integrity ... passed'];
  mods.forEach((m, i) => { lines.push('[ OK ] loading ' + m); if (i % 3 === 2) lines.push('       0x' + Math.floor(Math.random() * 0xffffff).toString(16).padStart(6, '0') + ' -> ' + (Math.random() * 900 + 100 | 0) + ' KB'); });
  lines.push(first ? 'registering operator ' + ME.email + ' ... done' : 'google identity ... recognized', 'handshake ... ok', 'ACCESS GRANTED', (first ? 'WELCOME, ' : 'WELCOME BACK, ') + ME.name.toUpperCase());
  const root = $('#boot'), log = $('#boot-log'), bar = $('#boot-bar'), logo = $('#boot-logo');
  root.classList.remove('hidden', 'fade'); logo.classList.remove('ok'); log.textContent = ''; bar.style.width = '0';
  for (let i = 0; i < lines.length; i++) {
    log.textContent += lines[i] + '\n'; log.scrollTop = log.scrollHeight; bar.style.width = ((i + 1) / lines.length * 100) + '%'; sfx.tick();
    await sleep(40 + Math.random() * 100 + (i % 6 === 0 ? 140 : 0));
  }
  logo.classList.add('ok'); sfx.granted(); await sleep(900);
  root.classList.add('fade'); await sleep(550); root.classList.add('hidden'); root.classList.remove('fade');
}

async function enter(first) {
  if (started) return; started = true;
  $('#login').classList.add('hidden');
  await boot(first);
  $('#app').classList.remove('hidden'); $('#app').classList.add('enter'); sfx.whoosh();
  [0, 1, 2, 3, 4].forEach(i => setTimeout(() => sfx.pop(i), 250 + i * 170));
  initChrome(); if (ME.shell) newTerm(); else $('#term-panes').innerHTML = '<div class="note">Терминал и запуск кода отключены владельцем сервера для публичных аккаунтов.<br>Редактор файлов и «Кибер-лаборатория» работают.</div>';
  connectStats(); initGlobe(); initCyber(); initEditorUi(); loadSysinfo(); locate(); startLoop();
}

/* ---------------------------------------------------------------- chrome */
function initChrome() {
  $$('#main-tabs button').forEach(b => b.onclick = () => switchTab(b.dataset.tab));
  const snd = $('#btn-sound'); const paint = () => { snd.textContent = sfx.isMuted() ? '♪ ЗВУК: ВЫКЛ' : '♪ ЗВУК: ВКЛ'; };
  snd.onclick = () => { sfx.toggle(); paint(); }; paint();
  const tick = () => { const d = new Date(); $('#hdr-clock').textContent = d.toLocaleTimeString('ru-RU') + ' · ' + d.toLocaleDateString('ru-RU'); };
  tick(); setInterval(tick, 1000); updateClientInfo(); setInterval(updateClientInfo, 1000);
  const u = $('#btn-user'); u.innerHTML = (ME.picture ? `<img src="${esc(ME.picture)}" referrerpolicy="no-referrer" alt="">` : '') + `<span>${esc(ME.name)}</span>`;
  u.onclick = async () => { if (!confirm('Выйти из аккаунта?')) return; try { await post('/api/logout', {}); } catch (e) { } try { localStorage.removeItem('cd_seen'); google.accounts.id.disableAutoSelect(); } catch (e) { } location.reload(); };
  $('#btn-agent').onclick = openAgent; $('#agent-x').onclick = () => $('#agent-modal').classList.add('hidden');
  window.addEventListener('resize', () => { if (activeTerm) fitTerm(activeTerm); });
}
function switchTab(name) {
  $$('#main-tabs button').forEach(x => x.classList.toggle('active', x.dataset.tab === name));
  $$('.tab').forEach(t => t.classList.toggle('active', t.id === 'tab-' + name));
  if (name === 'terminal' && activeTerm) requestAnimationFrame(() => { fitTerm(activeTerm); activeTerm.xt.focus(); });
  if (name === 'editor') initEditor();
}
async function openAgent() {
  const m = $('#agent-modal'), b = $('#agent-body'); m.classList.remove('hidden');
  if (!ME.cloud) { b.innerHTML = '<p class="ok">CYBERDECK запущен локально — ты уже видишь метрики этого компьютера. Агент нужен только для облачной версии.</p>'; return; }
  b.textContent = '…';
  try {
    const t = await api('/api/agent/token');
    b.innerHTML = `<p>Сайт работает в облаке, поэтому он видит <b>облачный сервер</b>, а не твой ноутбук. Чтобы видеть реальные данные ноутбука:</p>
    <p>1) Установи Python и <code>pip install psutil</code><br>2) Скачай папку проекта (нужны agent.py и statscol.py)<br>3) Запусти на ноутбуке:</p>
    <code>python agent.py --url ${esc(location.origin)} --token ${esc(t.token)}</code>
    <p class="${t.online ? 'ok' : 'warn'}">${t.online ? 'Агент сейчас онлайн ✔' : 'Агент пока не подключён'}</p><p class="dim">Токен личный — не показывай его другим.</p>`;
  } catch (e) { b.textContent = e.message; }
}

/* ---------------------------------------------------------------- terminals + выбор языка (Ctrl+Alt) */
const terms = []; let activeTerm = null, termSeq = 0;
const sendResize = t => { if (t.ws.readyState === 1) t.ws.send(JSON.stringify({ t: 'r', c: t.xt.cols, r: t.xt.rows })); };
const fitTerm = t => { try { t.fit.fit(); } catch (e) { } };
function newTerm() {
  const id = ++termSeq, el = document.createElement('div'); el.className = 'term-pane'; $('#term-panes').appendChild(el);
  const xt = new Terminal({ fontFamily: '"Share Tech Mono", monospace', fontSize: 14, cursorBlink: true, scrollback: 5000, theme: { background: '#04070b', foreground: '#aef6ff', cursor: '#00e5ff', selectionBackground: '#0b4254' } });
  const fit = new FitAddon.FitAddon(); xt.loadAddon(fit); xt.open(el);
  const ws = new WebSocket(`${wsProto}//${location.host}/ws/term`); ws.binaryType = 'arraybuffer';
  const t = { id, el, xt, fit, ws, label: 'TERM ' + id };
  t.ready = new Promise(res => { ws.onopen = () => { fitTerm(t); sendResize(t); setTimeout(res, 450); }; });
  ws.onmessage = e => xt.write(typeof e.data === 'string' ? e.data : new Uint8Array(e.data));
  ws.onclose = ev => xt.write(ev.code === 4429 ? '\r\n\x1b[33m[лимит терминалов для аккаунта]\x1b[0m\r\n' : '\r\n\x1b[31m[сессия закрыта]\x1b[0m\r\n');
  xt.onData(d => { sfx.key(); if (ws.readyState === 1) ws.send(JSON.stringify({ t: 'i', d })); });
  xt.onResize(() => sendResize(t));
  const btn = document.createElement('button'); btn.onclick = () => activateTerm(t);
  btn.oncontextmenu = ev => { ev.preventDefault(); closeTerm(t); }; btn.title = 'Правый клик — закрыть';
  t.btn = btn; setLabel(t, t.label); $('#term-tabs').insertBefore(btn, $('#term-new'));
  terms.push(t); activateTerm(t); document.fonts && document.fonts.ready.then(() => fitTerm(t));
  return t;
}
const setLabel = (t, s) => { t.label = s; t.btn.textContent = s; };
function activateTerm(t) {
  activeTerm = t; terms.forEach(x => { x.el.classList.toggle('active', x === t); x.btn.classList.toggle('active', x === t); });
  requestAnimationFrame(() => { fitTerm(t); t.xt.focus(); });
}
function closeTerm(t) {
  if (terms.length === 1) return;
  try { t.ws.close(); } catch (e) { }
  t.xt.dispose(); t.el.remove(); t.btn.remove(); terms.splice(terms.indexOf(t), 1); activateTerm(terms[terms.length - 1]);
}
document.addEventListener('DOMContentLoaded', () => {
  $('#term-new').onclick = () => { if (ME && ME.shell) newTerm(); };
  $('#term-lang').onclick = () => togglePicker();
  let raf = 0; new ResizeObserver(() => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => activeTerm && fitTerm(activeTerm)); }).observe($('#term-panes'));
});

const pk = { open: false, sel: 0, list: [], all: null };
async function togglePicker() {
  if (!ME || !ME.shell) return;
  if (pk.open) return closePicker();
  pk.open = true; switchTab('terminal'); $('#lang-pick').classList.remove('hidden'); $('#pick-q').value = ''; $('#pick-q').focus();
  if (!pk.all) { try { pk.all = (await api('/api/langs')).langs; } catch (e) { pk.all = []; } }
  renderPicker();
}
function closePicker() { pk.open = false; $('#lang-pick').classList.add('hidden'); if (activeTerm) activeTerm.xt.focus(); }
function renderPicker() {
  const q = $('#pick-q').value.trim().toLowerCase();
  pk.list = (pk.all || []).filter(l => !q || l.name.toLowerCase().includes(q) || l.id.includes(q));
  pk.list.sort((a, b) => (b.installed - a.installed));
  pk.sel = Math.min(pk.sel, Math.max(pk.list.length - 1, 0));
  $('#pick-list').innerHTML = pk.list.map((l, i) => `<li data-i="${i}" class="${i === pk.sel ? 'sel' : ''} ${l.installed ? '' : 'off'}"><span>${esc(l.name)}</span><span class="${l.installed ? 'ok' : 'dim'}">${l.installed ? '✔' : '✘'}</span></li>`).join('');
  $$('#pick-list li').forEach(li => { li.onclick = ev => pickLang(pk.list[+li.dataset.i], ev.shiftKey); });
  const s = $('#pick-list li.sel'); if (s) s.scrollIntoView({ block: 'nearest' });
}
async function pickLang(l, fresh) {
  if (!l) return; closePicker();
  const t = (fresh || !activeTerm) ? newTerm() : activeTerm;
  try {
    const r = await api('/api/langs/launch?id=' + encodeURIComponent(l.id)); await t.ready;
    if (t.ws.readyState === 1) t.ws.send(JSON.stringify({ t: 'i', d: r.cmd + '\r' }));
    setLabel(t, `TERM ${t.id} · ${l.name.split(' ')[0]}`); sfx.pop(3); t.xt.focus();
  } catch (e) { t.xt.write('\r\n\x1b[31m' + e.message + '\x1b[0m\r\n'); }
}
$('#pick-q').addEventListener('input', () => { pk.sel = 0; renderPicker(); });
$('#pick-q').addEventListener('keydown', e => {
  if (e.key === 'ArrowDown') { pk.sel = Math.min(pk.sel + 1, pk.list.length - 1); renderPicker(); e.preventDefault(); }
  else if (e.key === 'ArrowUp') { pk.sel = Math.max(pk.sel - 1, 0); renderPicker(); e.preventDefault(); }
  else if (e.key === 'Enter') { pickLang(pk.list[pk.sel], e.shiftKey); e.preventDefault(); }
  else if (e.key === 'Escape') closePicker();
});
window.addEventListener('keydown', e => {
  if (e.ctrlKey && e.altKey && !e.repeat && (e.key === 'Control' || e.key === 'Alt') && $('#app') && !$('#app').classList.contains('hidden')) { e.preventDefault(); e.stopPropagation(); togglePicker(); }
}, true);

/* ---------------------------------------------------------------- плавные графики (рисуются каждый кадр, время идёт непрерывно) */
const WIN = 60000, LAG = 1300;
const mkChart = rgb => ({ pts: [], rgb, dmax: 100 });
const charts = { cpu: mkChart('0,229,255'), net: mkChart('57,255,156') };
let anchor = null, lastSrc = null, lastStats = null;
function pushPt(c, t, v) { c.pts.push({ t, v }); const cut = performance.now() - WIN - LAG - 3000; while (c.pts.length > 3 && c.pts[1].t < cut) c.pts.shift(); }
function valueAt(pts, rt) {
  if (rt <= pts[0].t) return pts[0].v;
  for (let i = pts.length - 1; i > 0; i--) if (pts[i - 1].t <= rt) { const a = pts[i - 1], b = pts[i]; return rt >= b.t ? b.v : a.v + (b.v - a.v) * (rt - a.t) / (b.t - a.t); }
  return pts[pts.length - 1].v;
}
function drawChart(canvas, c, now, fixedMax) {
  const dpr = Math.min(devicePixelRatio || 1, 2), w = canvas.clientWidth, h = canvas.clientHeight; if (!w || !h) return;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
  const g = canvas.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
  g.strokeStyle = 'rgba(0,229,255,.1)'; g.lineWidth = 1; g.beginPath();
  for (let i = 1; i < 4; i++) { g.moveTo(0, Math.round(h * i / 4) + .5); g.lineTo(w, Math.round(h * i / 4) + .5); }
  const off = ((now / 1000) % 10) / 10 * (w / 6); for (let x = -off; x < w; x += w / 6) { g.moveTo(Math.round(x) + .5, 0); g.lineTo(Math.round(x) + .5, h); } g.stroke();
  const p = c.pts; if (p.length < 2) return;
  const rt = now - LAG, X = t => w - (rt - t) / WIN * w;
  const vis = p.filter(q => q.t <= rt && q.t >= rt - WIN - 2000); vis.push({ t: rt, v: valueAt(p, rt) });
  if (vis.length < 2) return;
  const target = fixedMax || Math.max(10240, ...vis.map(q => q.v)) * 1.25; c.dmax += (target - c.dmax) * .08; const max = fixedMax || c.dmax;
  const Y = v => h - 2 - Math.min(v / max, 1) * (h - 5);
  const path = () => { g.beginPath(); g.moveTo(X(vis[0].t), Y(vis[0].v)); for (let i = 1; i < vis.length - 1; i++) { const mx = (X(vis[i].t) + X(vis[i + 1].t)) / 2, my = (Y(vis[i].v) + Y(vis[i + 1].v)) / 2; g.quadraticCurveTo(X(vis[i].t), Y(vis[i].v), mx, my); } const l = vis[vis.length - 1]; g.lineTo(X(l.t), Y(l.v)); };
  path(); g.strokeStyle = `rgba(${c.rgb},.18)`; g.lineWidth = 5; g.lineJoin = 'round'; g.stroke();
  path(); g.strokeStyle = `rgb(${c.rgb})`; g.lineWidth = 1.6; g.stroke();
  const l = vis[vis.length - 1]; g.lineTo(X(l.t), h); g.lineTo(X(vis[0].t), h); g.closePath(); g.fillStyle = `rgba(${c.rgb},.12)`; g.fill();
}
let lastDraw = 0, rafOn = false;
function startLoop() {
  if (rafOn) return; rafOn = true;
  const loop = t => { requestAnimationFrame(loop); if (document.hidden || t - lastDraw < 33) return; lastDraw = t;
    drawChart($('#cpu-spark'), charts.cpu, performance.now(), 100); drawChart($('#net-spark'), charts.net, performance.now(), 0); };
  requestAnimationFrame(loop);
}

/* ---------------------------------------------------------------- live stats */
const lvl = p => p > 90 ? 'bad' : p > 70 ? 'warn' : '';
function setBar(id, p) { const el = $('#bar-' + id); el.style.width = Math.min(p, 100) + '%'; el.className = lvl(p); }
function renderStats(s) {
  const nowp = performance.now();
  if (s.source !== lastSrc || !anchor || s.ts - anchor.ts0 > 1e5 || s.ts < anchor.last) { anchor = { t0: nowp, ts0: s.ts, last: s.ts }; charts.cpu.pts = []; charts.net.pts = []; lastSrc = s.source; }
  anchor.last = s.ts; const t = anchor.t0 + (s.ts - anchor.ts0) * 1000;
  pushPt(charts.cpu, t, s.cpu_total); pushPt(charts.net, t, s.net.up + s.net.down);
  const i = s.info || {}, laptop = s.source === 'laptop';
  const hb = $('#hdr-badge'); hb.className = 'badge ' + (laptop || !s.cloud ? 'ok' : 'warn');
  hb.textContent = laptop ? 'ДАННЫЕ: ТВОЙ НОУТБУК (АГЕНТ)' : s.cloud ? 'ДАННЫЕ: ОБЛАЧНЫЙ СЕРВЕР, НЕ НОУТБУК' : 'ДАННЫЕ: ЭТОТ КОМПЬЮТЕР (ЛОКАЛЬНО)';
  $('#cpu-total').textContent = s.cpu_total.toFixed(0) + '%';
  const cores = $('#cores'); if (cores.children.length !== s.cpu.length) cores.innerHTML = s.cpu.map(() => '<div><i></i></div>').join('');
  s.cpu.forEach((v, k) => { cores.children[k].firstChild.style.height = v + '%'; cores.children[k].title = 'ядро ' + k + ': ' + v + '%'; });
  kv($('#cpu-extra'), [i.cpu_model && ['модель', i.cpu_model], s.freq && ['частота', s.freq + ' МГц'], ['ядра', `${i.cores_physical || '?'} физ / ${i.cores_logical || s.cpu.length} лог`],
    s.load && ['load avg', s.load.join(' / ')], ['температура', s.temp != null ? s.temp + ' °C' : 'н/д (ОС не отдаёт)'], s.battery && ['батарея', s.battery.percent + '%' + (s.battery.plugged ? ' (зарядка)' : '')], s.nproc && ['процессов', s.nproc]]);
  setBar('mem', s.mem.percent); $('#txt-mem').textContent = `${fmtB(s.mem.used)} / ${fmtB(s.mem.total)} · ${s.mem.percent}%`;
  setBar('swap', s.swap.percent); $('#txt-swap').textContent = s.swap.total ? `${fmtB(s.swap.used)} / ${fmtB(s.swap.total)}` : 'нет';
  if (s.disk) { setBar('disk', s.disk.percent); $('#txt-disk').textContent = `${fmtB(s.disk.used)} / ${fmtB(s.disk.total)} · ${s.disk.percent}%`; }
  kv($('#net-kv'), [['↑ отдача', fmtB(s.net.up) + '/с'], ['↓ приём', fmtB(s.net.down) + '/с']]);
  $('#procs').innerHTML = '<tr><th>PID</th><th>ИМЯ</th><th>CPU</th><th>MEM</th></tr>' + s.procs.map(p => `<tr><td>${p.pid}</td><td>${esc(p.name)}</td><td>${p.cpu}</td><td>${p.mem}</td></tr>`).join('');
  $('#hdr-up').textContent = 'UPTIME ' + fmtUp(s.uptime);
  kv($('#host-info'), [['источник', laptop ? 'ноутбук (агент)' : s.cloud ? 'облачный сервер' : 'локальный ПК'], ['хост', i.hostname], ['ОС', i.os], ['Python', i.python], ['RAM', fmtB(i.ram_total)], ['IP', i.ip || '—']]);
}
function connectStats() {
  const ws = new WebSocket(`${wsProto}//${location.host}/ws/stats`);
  ws.onmessage = e => renderStats(JSON.parse(e.data));
  ws.onclose = () => setTimeout(connectStats, 3000);
}
async function loadSysinfo() { /* данные хоста приходят вместе со статистикой */ }

let fps = 0, frames = 0, lastFps = performance.now(), battery = null;
if (navigator.getBattery) navigator.getBattery().then(b => { battery = b; }).catch(() => { });
function updateClientInfo() {
  const c = navigator.connection || {};
  kv($('#client-info'), [['ядра CPU', navigator.hardwareConcurrency || '?'], navigator.deviceMemory && ['RAM (≈)', navigator.deviceMemory + ' ГБ'], ['платформа', navigator.platform || '—'],
    ['экран', `${screen.width}×${screen.height} @${devicePixelRatio}x`], c.effectiveType && ['сеть', c.effectiveType + (c.downlink ? ` · ${c.downlink} Мбит/с` : '')],
    battery && ['батарея', Math.round(battery.level * 100) + '%' + (battery.charging ? ' (зарядка)' : '')], ['FPS глобуса', fps]]);
}

/* ---------------------------------------------------------------- глобус: реальная карта Земли + поиск по IP */
let globe = null, me = null;
const ll = (lat, lon, r) => { const phi = (90 - lat) * Math.PI / 180, th = (lon + 180) * Math.PI / 180; return new THREE.Vector3(-r * Math.sin(phi) * Math.cos(th), r * Math.cos(phi), r * Math.sin(phi) * Math.sin(th)); };
const wrapPI = a => { while (a > Math.PI) a -= 2 * Math.PI; while (a < -Math.PI) a += 2 * Math.PI; return a; };
const TEX = ['https://cdn.jsdelivr.net/gh/mrdoob/three.js@r149/examples/textures/planets/earth_atmos_2048.jpg', 'https://cdn.jsdelivr.net/gh/vasturiano/three-globe/example/img/earth-blue-marble.jpg',
  'https://unpkg.com/three-globe/example/img/earth-blue-marble.jpg', 'https://threejs.org/examples/textures/planets/earth_atmos_2048.jpg'];
function marker(color) { const g = new THREE.Group(); g.visible = false; g.add(new THREE.Mesh(new THREE.SphereGeometry(0.022, 12, 12), new THREE.MeshBasicMaterial({ color })), new THREE.Mesh(new THREE.RingGeometry(0.04, 0.052, 32), new THREE.MeshBasicMaterial({ color, transparent: true, side: THREE.DoubleSide }))); return g; }
function initGlobe() {
  const canvas = $('#globe'); let renderer;
  try { renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true }); } catch (e) { canvas.replaceWith(Object.assign(document.createElement('div'), { textContent: 'WebGL недоступен', className: 'bad' })); return; }
  renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5)); renderer.outputEncoding = THREE.sRGBEncoding;
  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(40, 1, 0.1, 100); camera.position.z = 3.3;
  const group = new THREE.Group(); scene.add(group);
  const mat = new THREE.MeshBasicMaterial({ color: 0x1b3d4d }); group.add(new THREE.Mesh(new THREE.SphereGeometry(1, 64, 48), mat));
  const loader = new THREE.TextureLoader(); loader.setCrossOrigin('anonymous');
  const tryTex = i => { if (i >= TEX.length) { kv($('#geo-info'), [['карта', 'текстура Земли не загрузилась (CDN недоступен)']]); return; }
    loader.load(TEX[i], t => { t.encoding = THREE.sRGBEncoding; t.anisotropy = 4; mat.map = t; mat.color.set(0xd2f2ff); mat.needsUpdate = true; }, undefined, () => tryTex(i + 1)); };
  tryTex(0);
  group.add(new THREE.Mesh(new THREE.SphereGeometry(1.004, 36, 24), new THREE.MeshBasicMaterial({ color: 0x00e5ff, wireframe: true, transparent: true, opacity: 0.07 })));
  scene.add(new THREE.Mesh(new THREE.SphereGeometry(1.12, 40, 28), new THREE.MeshBasicMaterial({ color: 0x00b8d4, transparent: true, opacity: 0.08, side: THREE.BackSide })));
  const mk = marker(0xff3d6e), tg = marker(0xffb300); group.add(mk, tg);
  globe = { renderer, scene, camera, group, mk, tg, focus: null, dragging: false, idleUntil: 0, spin: false, arc: null, last: 0 };
  const resize = () => { const w = canvas.clientWidth || 280, h = canvas.clientHeight || Math.round(w * .9); renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix(); };
  resize(); new ResizeObserver(resize).observe(canvas);
  let px = 0, py = 0;
  canvas.addEventListener('pointerdown', e => { globe.dragging = true; px = e.clientX; py = e.clientY; canvas.setPointerCapture(e.pointerId); globe.focus = null; });
  canvas.addEventListener('pointermove', e => { if (!globe.dragging) return; group.rotation.y += (e.clientX - px) * 0.008; group.rotation.x = Math.max(-1.3, Math.min(1.3, group.rotation.x + (e.clientY - py) * 0.008)); px = e.clientX; py = e.clientY; });
  canvas.addEventListener('pointerup', () => { globe.dragging = false; globe.idleUntil = performance.now() + 4000; });
  const loop = t => {
    requestAnimationFrame(loop); if (document.hidden || $('#app').classList.contains('hidden') || t - globe.last < 33) return; globe.last = t;
    frames++; if (t - lastFps >= 1000) { fps = frames; frames = 0; lastFps = t; }
    if (globe.spin) group.rotation.y += 0.14;
    else if (globe.focus) { group.rotation.y += wrapPI(globe.focus.y - group.rotation.y) * 0.08; group.rotation.x += (globe.focus.x - group.rotation.x) * 0.08; }
    else if (!globe.dragging && t > globe.idleUntil) group.rotation.y += 0.004;
    const k = (t % 1600) / 1600; for (const m of [mk, tg]) if (m.visible) { m.children[1].scale.setScalar(1 + k * 2.2); m.children[1].material.opacity = 1 - k; }
    renderer.render(scene, camera);
  };
  requestAnimationFrame(loop);
  $('#btn-locate').onclick = () => locate();
  $('#ip-form').addEventListener('submit', e => { e.preventDefault(); ipLookup($('#ip-in').value.trim()); });
}
function putMarker(m, lat, lon) { const p = ll(lat, lon, 1.012); m.position.copy(p); m.children[1].lookAt(p.clone().multiplyScalar(2)); m.visible = true; }
function focusOn(lat, lon) { globe.focus = { y: -(lon + 90) * Math.PI / 180, x: lat * Math.PI / 180 }; globe.idleUntil = performance.now() + 7000; setTimeout(() => { if (globe) globe.focus = null; }, 4000); }
function drawArc(a, b) {
  if (globe.arc) { globe.group.remove(globe.arc); globe.arc.geometry.dispose(); globe.arc = null; }
  const A = ll(a.lat, a.lon, 1.012), B = ll(b.lat, b.lon, 1.012), d = A.distanceTo(B); if (d < 0.02) return;
  const mid = A.clone().add(B).multiplyScalar(.5).setLength(1 + d * 0.5);
  const pts = new THREE.QuadraticBezierCurve3(A, mid, B).getPoints(48);
  globe.arc = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color: 0xffb300, transparent: true, opacity: .9 })); globe.group.add(globe.arc);
}
async function ipLookup(q) {
  const out = $('#ip-out'); if (!q) { kv(out, [['подсказка', 'введи IP, например 8.8.8.8']]); return; }
  kv(out, [['статус', 'сканирую сеть…']]); if (globe) globe.spin = true; const t0 = performance.now();
  try {
    const r = await api('/api/cyber/geoip?q=' + encodeURIComponent(q)); await sleep(Math.max(0, 1100 - (performance.now() - t0)));
    if (globe) { globe.spin = false; putMarker(globe.tg, r.lat, r.lon); focusOn(r.lat, r.lon); if (me) drawArc(me, r); }
    kv(out, [['IP', r.ip], ['страна', [r.country, r.cc && '(' + r.cc + ')'].filter(Boolean).join(' ')], ['город', [r.city, r.region].filter(Boolean).join(', ') || '—'], ['провайдер', r.org || '—'], r.asn && ['ASN', 'AS' + r.asn],
      ['координаты', r.lat.toFixed(3) + ', ' + r.lon.toFixed(3)], r.tz && ['часовой пояс', r.tz], r.ptr && ['PTR', r.ptr], ['точность', 'до города (по IP точнее нельзя)']]); sfx.pop(4);
  } catch (e) { if (globe) globe.spin = false; if (e.message !== 'auth') kv(out, [['ошибка', e.message]]); }
}
async function locate() {
  kv($('#geo-info'), [['статус', 'определяю…']]);
  let loc = await new Promise(res => { if (!navigator.geolocation) return res(null); navigator.geolocation.getCurrentPosition(p => res({ lat: p.coords.latitude, lon: p.coords.longitude, src: 'геолокация браузера', acc: p.coords.accuracy }), () => res(null), { timeout: 9000, maximumAge: 60000 }); });
  if (!loc) { try { const j = await (await fetch('https://ipwho.is/')).json(); if (j.success) loc = { lat: j.latitude, lon: j.longitude, src: 'по IP (приблизительно)', city: j.city, country: j.country, ip: j.ip, isp: j.connection && j.connection.isp }; } catch (e) { } }
  if (!loc) { kv($('#geo-info'), [['статус', 'геолокация запрещена или недоступна']]); return; }
  me = loc; if (globe) { putMarker(globe.mk, loc.lat, loc.lon); focusOn(loc.lat, loc.lon); }
  kv($('#geo-info'), [['я', loc.src], ['координаты', loc.lat.toFixed(3) + ', ' + loc.lon.toFixed(3)], loc.acc && ['точность', '±' + Math.round(loc.acc) + ' м'], loc.city && ['место', loc.city + ', ' + loc.country], loc.ip && ['мой IP', loc.ip], loc.isp && ['провайдер', loc.isp]]);
}

/* ---------------------------------------------------------------- editor + запуск любого языка */
const ed = { editor: null, models: new Map(), current: null, sel: null, ready: null };
function loadMonaco() {
  if (ed.ready) return ed.ready;
  ed.ready = new Promise(res => {
    const base = 'https://cdn.jsdelivr.net/npm/monaco-editor@0.45.0/min/'; require.config({ paths: { vs: base + 'vs' } });
    window.MonacoEnvironment = { getWorkerUrl: () => 'data:text/javascript;charset=utf-8,' + encodeURIComponent(`self.MonacoEnvironment={baseUrl:'${base}'};importScripts('${base}vs/base/worker/workerMain.js');`) };
    require(['vs/editor/editor.main'], () => { monaco.editor.defineTheme('deck', { base: 'vs-dark', inherit: true, rules: [], colors: { 'editor.background': '#04070b', 'editor.lineHighlightBackground': '#0a1b26', 'editorLineNumber.foreground': '#3b6572' } }); res(); });
  });
  return ed.ready;
}
async function initEditor() {
  if (ed.editor) { ed.editor.layout(); return; }
  await loadMonaco();
  ed.editor = monaco.editor.create($('#monaco'), { theme: 'deck', automaticLayout: true, fontFamily: '"Share Tech Mono", monospace', fontSize: 14, minimap: { enabled: false }, scrollBeyondLastLine: false, model: null,
    scrollbar: { vertical: 'hidden', horizontal: 'hidden', useShadows: false, handleMouseWheel: true }, overviewRulerLanes: 0, hideCursorInOverviewRuler: true, overviewRulerBorder: false });
  ed.editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, saveCurrent);
  await refreshTree(); if (ed.models.size === 0) openFile('hello.py').catch(() => { });
}
const outWrite = t => { const o = $('#out'); o.textContent += t + '\n'; o.scrollTop = o.scrollHeight; };
const parentOf = p => p.split('/').slice(0, -1).join('/');
const targetDir = () => !ed.sel ? '' : ed.sel.dir ? ed.sel.path : parentOf(ed.sel.path);
async function renderDir(path, ul) {
  ul.innerHTML = ''; const { entries } = await api('/api/fs/list?path=' + encodeURIComponent(path));
  for (const e of entries) {
    const li = document.createElement('li'), row = document.createElement('div'); row.className = 'row'; row.innerHTML = `<span class="ico">${e.is_dir ? '▸' : '·'}</span>${esc(e.name)}`; li.appendChild(row);
    const select = () => { $$('.tree .row.sel').forEach(x => x.classList.remove('sel')); row.classList.add('sel'); ed.sel = { path: e.path, dir: e.is_dir }; };
    if (e.is_dir) { const sub = document.createElement('ul'); sub.className = 'hidden'; li.appendChild(sub);
      row.onclick = async () => { select(); const open = sub.classList.toggle('hidden') === false; row.firstChild.textContent = open ? '▾' : '▸'; if (open) await renderDir(e.path, sub); }; }
    else row.onclick = () => { select(); openFile(e.path); };
    ul.appendChild(li);
  }
}
const refreshTree = () => renderDir('', $('#tree'));
async function openFile(path) {
  await initEditor(); let m = ed.models.get(path);
  if (!m) { let data; try { data = await api('/api/fs/read?path=' + encodeURIComponent(path)); } catch (e) { outWrite('Не удалось открыть ' + path + ': ' + e.message); return; }
    m = { model: monaco.editor.createModel(data.content, undefined, monaco.Uri.file('/' + path)), dirty: false }; m.model.onDidChangeContent(() => { if (!m.dirty) { m.dirty = true; renderFileTabs(); } }); ed.models.set(path, m); }
  ed.current = path; ed.editor.setModel(m.model); renderFileTabs(); ed.editor.focus();
}
function renderFileTabs() {
  const box = $('#file-tabs'); box.innerHTML = '';
  for (const [path, m] of ed.models) { const b = document.createElement('button'); b.className = path === ed.current ? 'active' : '';
    b.innerHTML = esc(path.split('/').pop()) + (m.dirty ? ' <span class="dot">●</span>' : '') + ' <span class="x">×</span>';
    b.onclick = ev => { if (ev.target.classList.contains('x')) closeFile(path); else openFile(path); }; box.appendChild(b); }
}
function closeFile(path) {
  const m = ed.models.get(path); if (!m) return; if (m.dirty && !confirm('Закрыть без сохранения?')) return;
  m.model.dispose(); ed.models.delete(path);
  if (ed.current === path) { const next = [...ed.models.keys()].pop(); if (next) openFile(next); else { ed.current = null; ed.editor.setModel(null); } }
  renderFileTabs();
}
async function saveCurrent() { const path = ed.current; if (!path) return true; const m = ed.models.get(path);
  try { await post('/api/fs/write', { path, content: m.model.getValue() }); m.dirty = false; renderFileTabs(); return true; } catch (e) { outWrite('Ошибка сохранения: ' + e.message); return false; } }
async function runCurrent() {
  const path = ed.current; if (!path) { outWrite('Сначала откройте файл.'); return; } if (!(await saveCurrent())) return;
  outWrite('$ run ' + path);
  try { const r = await post('/api/run', { path, timeout: 30 }); outWrite(`[${r.lang}]\n` + r.output + `[выход ${r.code}, ${r.ms} мс${r.timed_out ? ', ТАЙМАУТ' : ''}]\n`); } catch (e) { outWrite('Ошибка запуска: ' + e.message); }
}
function initEditorUi() {
  $('#ed-save').onclick = saveCurrent; $('#ed-run').onclick = runCurrent; $('#out-clear').onclick = () => { $('#out').textContent = ''; }; $('#ed-refresh').onclick = () => refreshTree();
  $('#ed-newfile').onclick = async () => { const name = prompt('Имя файла (script.py, main.go, app.rs, a.c …):'); if (!name) return; const path = [targetDir(), name].filter(Boolean).join('/');
    try { await post('/api/fs/write', { path, content: '' }); await refreshTree(); openFile(path); } catch (e) { outWrite(e.message); } };
  $('#ed-newdir').onclick = async () => { const name = prompt('Имя папки:'); if (!name) return; try { await post('/api/fs/mkdir', { path: [targetDir(), name].filter(Boolean).join('/') }); await refreshTree(); } catch (e) { outWrite(e.message); } };
  $('#ed-del').onclick = async () => { if (!ed.sel) { outWrite('Выберите файл или папку.'); return; } if (!confirm('Удалить «' + ed.sel.path + '»?')) return;
    try { await post('/api/fs/delete', { path: ed.sel.path }); for (const p of [...ed.models.keys()]) if (p === ed.sel.path || p.startsWith(ed.sel.path + '/')) { ed.models.get(p).dirty = false; closeFile(p); } ed.sel = null; await refreshTree(); } catch (e) { outWrite(e.message); } };
}

/* ---------------------------------------------------------------- КИБЕР-ЛАБОРАТОРИЯ (аудит и разведка своих систем / с разрешения) */
const human = sec => { if (sec < 1) return 'мгновенно'; if (sec > 31557600 * 1e9) return 'дольше возраста Вселенной'; for (const [n, s] of [['лет', 31557600], ['дн', 86400], ['ч', 3600], ['мин', 60], ['с', 1]]) if (sec >= s) return Math.floor(sec / s).toLocaleString('ru-RU') + ' ' + n; return '—'; };
function analyzePw(pw) {
  if (!pw) return ''; let pool = 0; if (/[a-z]/.test(pw)) pool += 26; if (/[A-Z]/.test(pw)) pool += 26; if (/\d/.test(pw)) pool += 10; if (/[^A-Za-z0-9]/.test(pw)) pool += 33;
  let bits = pool ? pw.length * Math.log2(pool) : 0; const common = ['123456', 'password', 'qwerty', '111111', '12345678', '123456789', 'admin', 'letmein', 'welcome', 'abc123', '000000', 'qwerty123', '1q2w3e4r', 'password1', 'йцукен'];
  const isCommon = common.includes(pw.toLowerCase()); if (isCommon) bits = Math.min(bits, 8); if (new Set(pw).size / pw.length < 0.5) bits *= 0.7;
  const v = bits < 28 ? ['ОЧЕНЬ СЛАБЫЙ', 'bad'] : bits < 36 ? ['СЛАБЫЙ', 'bad'] : bits < 60 ? ['СРЕДНИЙ', 'warn'] : bits < 80 ? ['СИЛЬНЫЙ', 'ok'] : ['ОЧЕНЬ СИЛЬНЫЙ', 'ok'];
  return `<span class="${v[1]}">${v[0]}</span> · энтропия ≈ ${bits.toFixed(0)} бит · перебор офлайн: ${human(Math.pow(2, bits) / 2 / 1e10)}` + (isCommon ? '\n<span class="bad">входит в списки самых частых паролей</span>' : '');
}
const b64u = s => { s = s.replace(/-/g, '+').replace(/_/g, '/'); while (s.length % 4) s += '='; return decodeURIComponent(escape(atob(s))); };
const hex = buf => [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, '0')).join('');
const printable = s => s.length > 0 && [...s].filter(c => /[\x20-\x7e\n\r\tА-Яа-яЁё]/.test(c)).length / s.length > 0.92;
const rot = (t, n) => t.replace(/[a-z]/gi, c => { const b = c <= 'Z' ? 65 : 97; return String.fromCharCode((c.charCodeAt(0) - b + n) % 26 + b); });
const rot47 = t => t.replace(/[!-~]/g, c => String.fromCharCode(33 + (c.charCodeAt(0) + 14) % 94));
const OPS = {
  b64e: t => btoa(unescape(encodeURIComponent(t))), b64d: t => decodeURIComponent(escape(atob(t.trim()))),
  hexe: t => hex(new TextEncoder().encode(t)), hexd: t => new TextDecoder().decode(new Uint8Array(t.trim().replace(/\s|0x/g, '').match(/../g).map(h => parseInt(h, 16)))),
  urle: encodeURIComponent, urld: decodeURIComponent, rot13: t => rot(t, 13), rot47, rev: t => [...t].reverse().join(''),
  bine: t => [...new TextEncoder().encode(t)].map(b => b.toString(2).padStart(8, '0')).join(' '), bind: t => new TextDecoder().decode(new Uint8Array(t.trim().split(/\s+/).map(b => parseInt(b, 2)))),
  caesar: t => Array.from({ length: 25 }, (_, i) => `ROT${i + 1}: ${rot(t, i + 1)}`).join('\n'),
  xor: (t, k) => { if (!k) throw new Error('введите ключ'); return [...t].map((c, i) => String.fromCharCode(c.charCodeAt(0) ^ k.charCodeAt(i % k.length))).join(''); },
};
function magic(t) {
  const res = [], seen = new Set([t]);
  const go = (s, path, d) => { for (const [n, f] of [['base64', OPS.b64d], ['hex', OPS.hexd], ['url', OPS.urld], ['rot13', OPS.rot13], ['binary', OPS.bind]]) { try { const o = f(s); if (o && !seen.has(o) && printable(o)) { seen.add(o); const p = [...path, n]; res.push(p.join(' → ') + ':\n  ' + o.slice(0, 300)); if (d < 2) go(o, p, d + 1); } } catch (e) { } } };
  go(t, [], 0); return res.length ? res.join('\n') : 'ничего осмысленного не найдено';
}
function hashId(h) {
  h = h.trim(); const L = []; const r = (re, n) => re.test(h) && L.push(n);
  r(/^\$2[aby]\$\d\d\$/, 'bcrypt'); r(/^\$argon2/, 'Argon2'); r(/^\$6\$/, 'SHA-512 crypt'); r(/^\$5\$/, 'SHA-256 crypt'); r(/^\$1\$/, 'MD5 crypt'); r(/^\$apr1\$/, 'Apache MD5'); r(/^\$pbkdf2/, 'PBKDF2'); r(/^\{SHA\}/, 'LDAP SHA-1');
  if (/^[a-f0-9]+$/i.test(h)) { const n = { 32: 'MD5 / NTLM / MD4', 40: 'SHA-1 / RIPEMD-160', 56: 'SHA-224 / SHA3-224', 64: 'SHA-256 / SHA3-256 / BLAKE2s', 96: 'SHA-384 / SHA3-384', 128: 'SHA-512 / SHA3-512 / BLAKE2b / Whirlpool' }[h.length]; n && L.push(n + ` (${h.length} hex)`); }
  return L.length ? L.join('\n') : 'формат не распознан';
}
const MAGIC = [['4d5a', 'Windows PE (exe/dll)'], ['7f454c46', 'ELF (Linux)'], ['cffaedfe', 'Mach-O'], ['25504446', 'PDF'], ['504b0304', 'ZIP / docx / jar / apk'], ['89504e47', 'PNG'], ['ffd8ff', 'JPEG'], ['47494638', 'GIF'], ['1f8b', 'GZIP'], ['526172211a', 'RAR'], ['377abcaf', '7z'], ['d0cf11e0', 'OLE (старый Office)'], ['2321', 'Скрипт (shebang)'], ['cafebabe', 'Java class']];
async function triage(file) {
  const buf = await file.arrayBuffer(), u = new Uint8Array(buf), freq = new Array(256).fill(0); for (const b of u) freq[b]++;
  let H = 0; for (const f of freq) if (f) { const p = f / u.length; H -= p * Math.log2(p); }
  const head = hex(u.slice(0, 8)), type = (MAGIC.find(([m]) => head.startsWith(m)) || [0, 'неизвестно / текст'])[1];
  const sha256 = hex(await crypto.subtle.digest('SHA-256', buf)), sha1 = hex(await crypto.subtle.digest('SHA-1', buf));
  const txt = new TextDecoder('latin1').decode(u.slice(0, 4_000_000)), strs = txt.match(/[\x20-\x7e]{6,}/g) || [];
  const uniq = (re) => [...new Set(txt.match(re) || [])].slice(0, 25);
  const urls = uniq(/https?:\/\/[^\s"'<>\x00-\x1f]{4,120}/g), ips = uniq(/\b(?:\d{1,3}\.){3}\d{1,3}\b/g), mails = uniq(/[\w.+-]+@[\w-]+\.[\w.-]+/g);
  const susp = ['powershell', 'cmd.exe', 'CreateRemoteThread', 'VirtualAlloc', 'WriteProcessMemory', 'LoadLibrary', 'base64', 'eval(', 'WScript.Shell', '/bin/sh', 'wget ', 'curl ', 'chmod +x'].filter(k => txt.includes(k));
  return `<b>${esc(file.name)}</b> · ${fmtB(file.size)}\nтип: ${esc(type)}\nSHA-256: ${sha256}\nSHA-1:   ${sha1}\nэнтропия: ${H.toFixed(2)}/8 ` + (H > 7.2 ? '<span class="warn">— похоже на упакованное/зашифрованное</span>' : '<span class="ok">— обычная</span>') +
    `\nстрок ASCII: ${strs.length}` + (susp.length ? `\n<span class="warn">подозрительные API/строки: ${esc(susp.join(', '))}</span>` : '') +
    (urls.length ? '\n\nURL:\n' + urls.map(esc).join('\n') : '') + (ips.length ? '\n\nIP:\n' + ips.map(esc).join('\n') : '') + (mails.length ? '\n\nEmail:\n' + mails.map(esc).join('\n') : '') +
    '\n\nпервые строки:\n' + esc(strs.slice(0, 25).map(s => s.slice(0, 100)).join('\n')) + '\n<span class="dim">Анализ статический, файл не запускается и никуда не отправляется.</span>';
}
const sevCls = s => /CRIT|HIGH/i.test(s || '') ? 'bad' : /MED/i.test(s || '') ? 'warn' : 'ok';

function initCyber() {
  const root = $('#cyber-root'), A = ME.admin;
  const grp = t => { const d = document.createElement('div'); d.className = 'grp'; d.textContent = t; root.appendChild(d); };
  const card = (title, note, inputs, btns, extra = '') => {
    const d = document.createElement('div'); d.className = 'card';
    d.innerHTML = `<h4>${title}</h4>${note ? `<small>${note}</small>` : ''}${inputs.map(i => i.area ? `<textarea data-k="${i.id}" rows="${i.rows || 2}" placeholder="${esc(i.ph || '')}"></textarea>` : i.sel ? `<select data-k="${i.id}">${i.sel.map(([v, n]) => `<option value="${v}">${n}</option>`).join('')}</select>` : i.file ? `<input type="file" data-k="${i.id}">` : `<input data-k="${i.id}" placeholder="${esc(i.ph || '')}" value="${esc(i.val || '')}" autocomplete="off" spellcheck="false">`).join('')}${extra}<div class="row">${btns.map((b, n) => `<button data-b="${n}">${b[0]}</button>`).join('')}</div><pre></pre>`;
    root.appendChild(d); const pre = $('pre', d);
    const vals = () => Object.fromEntries($$('[data-k]', d).map(e => [e.dataset.k, e.type === 'file' ? e.files[0] : e.value]));
    $$('[data-b]', d).forEach(b => b.onclick = async () => { pre.textContent = '…'; try { pre.innerHTML = await btns[+b.dataset.b][1](vals(), d); } catch (e) { pre.innerHTML = '<span class="bad">' + esc(e.message) + '</span>'; } });
    return d;
  };
  const G = (u, p) => api(u + encodeURIComponent(p));
  grp('РАЗВЕДКА · пассивная (ничего не трогает на цели)');
  card('DNS + ПОЧТОВАЯ ЗАЩИТА', 'A/AAAA/MX/NS/TXT/CAA/SOA, проверка SPF и DMARC', [{ id: 'h', ph: 'example.com' }], [['АНАЛИЗ', async v => { const r = await G('/api/cyber/dns?host=', v.h);
    return Object.entries(r.records).filter(([, a]) => a.length).map(([k, a]) => `<b>${k}</b>\n  ` + a.map(esc).join('\n  ')).join('\n') + '\n\n' + r.notes.map(n => `<span class="${/нет|слаб/.test(n) ? 'warn' : 'ok'}">• ${esc(n)}</span>`).join('\n'); }]]);
  card('WHOIS / RDAP', 'владелец домена или сети по IP', [{ id: 'q', ph: 'example.com или 8.8.8.8' }], [['ЗАПРОС', async v => { const r = await G('/api/cyber/whois?q=', v.q);
    return [['имя', r.name], ['handle', r.handle], ['страна', r.country], ['диапазон', r.range], ['статус', (r.status || []).join(', ')], ...Object.entries(r.events || {}), ['NS', (r.ns || []).join(', ')], ...(r.entities || []).map(e => [(e.roles || []).join('/'), e.name])].filter(x => x[1]).map(([k, x]) => `${esc(k).padEnd(14)} ${esc(x)}`).join('\n'); }]]);
  card('ПОИСК ПОДДОМЕНОВ', 'по журналам сертификатов (crt.sh) — до 400 имён', [{ id: 'd', ph: 'example.com' }], [['НАЙТИ', async v => { const r = await G('/api/cyber/subdomains?domain=', v.d); return `найдено: ${r.count}\n` + r.names.map(esc).join('\n'); }]]);
  card('ВЕБ-РАЗВЕДКА', 'технологии, cookie-флаги, robots/security.txt, заголовки защиты (только свои сайты)', [{ id: 'u', ph: 'https://example.com' }], [
    ['РАЗВЕДКА', async v => { const r = await post('/api/cyber/webrecon', { url: v.u }); return `${esc(r.host)} → ${esc(r.status)}\nзаголовок: ${esc(r.title || '—')}\n\n<b>технологии</b>\n${r.tech.map(esc).join('\n') || '—'}\n\n<b>cookie</b>\n` + (r.cookies.map(c => `${esc(c.name)}  ${c.secure ? '<span class="ok">Secure</span>' : '<span class="bad">no-Secure</span>'} ${c.httponly ? '<span class="ok">HttpOnly</span>' : '<span class="warn">no-HttpOnly</span>'} SameSite=${esc(c.samesite || '—')}`).join('\n') || '—') + '\n\n<b>файлы</b>\n' + Object.entries(r.files).map(([k, x]) => `${esc(k)}  ${esc(x.status)}`).join('\n'); }],
    ['ЗАГОЛОВКИ', async v => { const r = await post('/api/cyber/headers', { url: v.u }); return `${esc(r.final)} → ${esc(r.status)}\nоценка: ${r.score}/${r.checks.length}\n` + r.checks.map(c => `${c.present ? '<span class="ok">✔</span>' : '<span class="bad">✘</span>'} ${esc(c.name).padEnd(20)} ${c.present ? esc(c.value.slice(0, 50)) : ''}`).join('\n') + r.leaks.map(l => `\n<span class="warn">⚠ раскрывает: ${esc(l)}</span>`).join(''); }]]);
  card('TLS-СЕРТИФИКАТ И ПРОТОКОЛЫ', 'срок, издатель, поддержка TLS 1.2 / 1.3', [{ id: 'h', ph: 'example.com' }], [['ПРОВЕРИТЬ', async v => { const r = await post('/api/cyber/tls', { url: v.h }); if (!r.valid) return `<span class="bad">✘ сертификат не прошёл проверку</span>\n${esc(r.error)}`; const d = r.days_left;
    return `<span class="${d < 14 ? 'bad' : d < 30 ? 'warn' : 'ok'}">осталось ${d} дн.</span>\nдомен: ${esc(r.subject)}\nвыдан: ${esc(r.issuer)}\nпо ${esc(r.not_after)}\n${esc(r.protocol)} · ${esc(r.cipher)}\n` + Object.entries(r.supported).map(([k, ok]) => `${k}: ${ok ? '<span class="ok">да</span>' : '<span class="dim">нет</span>'}`).join('  ') + `\nSAN: ${esc(r.san.slice(0, 6).join(', '))}`; }]]);
  card('БАЗА УЯЗВИМОСТЕЙ (NVD / CVE)', 'CVE-ID или продукт: «CVE-2024-3094», «openssl 3.0»', [{ id: 'q', ph: 'CVE-2021-44228' }], [['ИСКАТЬ', async v => { const r = await G('/api/cyber/cve?q=', v.q); return `всего: ${r.total}\n\n` + r.rows.map(x => `<b>${esc(x.id)}</b> <span class="${sevCls(x.sev)}">${esc(x.sev || '?')} ${x.score ?? ''}</span> · ${esc(x.published)}\n${esc(x.desc)}`).join('\n\n'); }]]);

  grp('СЕТЬ · аудит' + (A ? '' : ' (владелец сервера)'));
  card('CIDR-КАЛЬКУЛЯТОР', '', [{ id: 'n', ph: '192.168.1.0/24', val: '192.168.1.0/24' }], [['РАСЧЁТ', async v => Object.entries(await G('/api/cyber/cidr?net=', v.n)).map(([k, x]) => `${esc(k).padEnd(10)} ${esc(x ?? '—')}`).join('\n')]]);
  if (A) {
    card('СКАНЕР ПОРТОВ + БАННЕРЫ', 'top = 70 частых портов · 22,80,443 · 1-1024. Только свои хосты или с письменного разрешения!', [{ id: 'h', ph: 'хост или IP' }, { id: 'p', ph: 'top', val: 'top' }],
      [['СКАНИРОВАТЬ', async (v, d) => { const r = await post('/api/cyber/portscan', { host: v.h, ports: v.p, confirm_owner: $('.own', d).checked });
        return `${esc(r.host)} (${esc(r.ip)}) · ${r.scanned} портов · ${r.sec} с\n` + (r.open.map(o => `${String(o.port).padEnd(6)} <span class="${o.risky ? 'bad' : 'ok'}">ОТКРЫТ</span> ${esc(o.service).padEnd(12)} ${esc(o.banner)}${o.risky ? ' <span class="bad">⚠ рискованный сервис</span>' : ''}`).join('\n') || 'открытых портов не найдено'); }]],
      '<label class="chk"><input type="checkbox" class="own"> это мой хост / есть разрешение владельца</label>');
    card('LAN-РАДАР', 'находит устройства в твоей подсети /24 (TCP-пробы типовых портов)', [], [['СКАНИРОВАТЬ СЕТЬ', async () => { const r = await post('/api/cyber/lan', {}); return `сеть ${esc(r.net)} · я ${esc(r.me)}\n` + r.hosts.map(h => `${esc(h.ip).padEnd(16)} ${esc(h.name || '')}\n   порты: ${h.ports.join(', ')}`).join('\n'); }]]);
    card('АУДИТ ЭТОЙ МАШИНЫ', 'какие порты слушают наружу и кто куда подключён', [], [
      ['СЛУШАЮЩИЕ ПОРТЫ', async () => (await api('/api/cyber/listening')).rows.map(x => `${esc(x.addr).padEnd(24)} pid ${x.pid ?? '?'} ${esc(x.name)} ${x.exposed ? '<span class="warn">[наружу]</span>' : ''}${x.risk ? ` <span class="bad">⚠ ${esc(x.risk)}</span>` : ''}`).join('\n') || 'пусто'],
      ['СОЕДИНЕНИЯ', async () => (await api('/api/cyber/connections')).rows.map(x => `${esc(x.local)} → ${esc(x.remote)}  ${esc(x.name)}`).join('\n') || 'нет']]);
  }

  grp('АНАЛИЗ · всё считается у тебя в браузере');
  card('ТРИАЖ ФАЙЛА (статический анализ)', 'хеши, тип по сигнатуре, энтропия, строки, URL/IP/email, подозрительные API. Файл не запускается и не загружается', [{ id: 'f', file: 1 }], [['АНАЛИЗ', async v => { if (!v.f) throw new Error('выберите файл'); if (v.f.size > 60e6) throw new Error('файл больше 60 МБ'); return triage(v.f); }]]);
  card('ДЕКОДЕР · CyberChef-lite', 'авто-«магия» перебирает Base64/Hex/URL/ROT13/Binary в 3 уровня', [{ id: 't', area: 1, rows: 3, ph: 'данные' }, { id: 'k', ph: 'ключ (для XOR)' }, { id: 'o', sel: [['b64d', 'Base64 ←'], ['b64e', 'Base64 →'], ['hexd', 'Hex ←'], ['hexe', 'Hex →'], ['urld', 'URL ←'], ['urle', 'URL →'], ['rot13', 'ROT13'], ['rot47', 'ROT47'], ['bind', 'Binary ←'], ['bine', 'Binary →'], ['rev', 'Реверс'], ['caesar', 'Цезарь: перебор'], ['xor', 'XOR (ключ)']] }],
    [['ВЫПОЛНИТЬ', async v => esc(OPS[v.o](v.t, v.k))], ['✦ МАГИЯ', async v => esc(magic(v.t))]]);
  card('ХЕШИ', 'вычисление и определение типа хеша', [{ id: 't', area: 1, ph: 'текст или хеш' }], [['ПОСЧИТАТЬ', async v => Object.entries(await post('/api/cyber/hash', { text: v.t })).map(([k, x]) => `${k}\n  ${x}`).join('\n')], ['ОПРЕДЕЛИТЬ ТИП', async v => esc(hashId(v.t))]]);
  card('JWT-АНАЛИЗАТОР', 'расшифровка и поиск слабостей (alg=none, срок)', [{ id: 't', area: 1, ph: 'eyJhbGciOi...' }], [['РАЗОБРАТЬ', async v => { const [h, p] = v.t.trim().split('.'), hh = JSON.parse(b64u(h)), pp = JSON.parse(b64u(p)), w = [];
    if (String(hh.alg).toLowerCase() === 'none') w.push('alg=none — токен без подписи, КРИТИЧНО'); if (/^HS/i.test(hh.alg)) w.push('HMAC-подпись: нужен длинный случайный секрет'); if (!pp.exp) w.push('нет exp — токен вечный'); else w.push(pp.exp * 1000 < Date.now() ? 'токен ПРОСРОЧЕН' : 'истекает ' + new Date(pp.exp * 1000).toLocaleString('ru-RU'));
    return esc(JSON.stringify(hh, null, 1)) + '\n' + esc(JSON.stringify(pp, null, 1)) + '\n<span class="warn">' + w.map(esc).join('\n') + '</span>'; }]]);

  grp('ПАРОЛИ');
  card('ПАРОЛЬ: СТОЙКОСТЬ + УТЕЧКИ', 'проверка по базе утечек HIBP методом k-anonymity: наружу уходят только 5 символов хеша', [{ id: 'p', ph: 'тестовый пароль' }], [
    ['СТОЙКОСТЬ', async v => analyzePw(v.p)],
    ['УТЕЧКИ (HIBP)', async v => { if (!v.p) throw new Error('введите пароль'); const h = hex(await crypto.subtle.digest('SHA-1', new TextEncoder().encode(v.p))).toUpperCase(); const r = await G('/api/cyber/pwned?prefix=', h.slice(0, 5));
      const m = r.range.split('\n').map(l => l.trim().split(':')).find(([s]) => s === h.slice(5)); return m && +m[1] > 0 ? `<span class="bad">✘ найден в утечках ${(+m[1]).toLocaleString('ru-RU')} раз — не используйте</span>` : '<span class="ok">✔ в известных утечках не найден</span>'; }]]);
  card('ГЕНЕРАТОР ПАРОЛЕЙ', 'криптостойкий (crypto.getRandomValues)', [{ id: 'n', ph: 'длина', val: '20' }], [['СОЗДАТЬ', async v => { const n = Math.max(8, Math.min(+v.n || 20, 128)), set = 'abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789!@#$%^&*-_=+?', lim = Math.floor(2 ** 32 / set.length) * set.length, buf = new Uint32Array(1); let out = '';
    while (out.length < n) { crypto.getRandomValues(buf); if (buf[0] < lim) out += set[buf[0] % set.length]; } return esc(out) + '\n' + analyzePw(out); }]]);
  if (!A) { const d = document.createElement('div'); d.className = 'grp dim'; d.textContent = 'Сканер портов, LAN-радар и аудит машины доступны только владельцу сервера (CYBERDECK_ADMIN_EMAILS) — чтобы публичный сайт нельзя было использовать как сканер.'; root.appendChild(d); }
}

/* ---------------------------------------------------------------- start */
(async () => {
  try { CFG = await (await fetch('/api/config')).json(); } catch (e) { CFG = {}; }
  const r = await fetch('/api/me', { credentials: 'same-origin' });
  if (r.ok) { ME = await r.json(); await enter(false); } else showLogin();
})();
