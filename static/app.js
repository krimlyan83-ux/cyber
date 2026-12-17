'use strict';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const wsProto = location.protocol === 'https:' ? 'wss:' : 'ws:';
const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtB = n => { if (n == null) return '—'; const u = ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ']; let i = 0; while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; } return n.toFixed(i ? 1 : 0) + ' ' + u[i]; };
const fmtUp = s => { const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60); return (d ? d + 'д ' : '') + h + 'ч ' + m + 'м'; };
const kv = (el, pairs) => { el.innerHTML = pairs.filter(Boolean).map(([k, v]) => `<div><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join(''); };
const sleep = ms => new Promise(r => setTimeout(r, ms));

let loggedIn = false, started = false;

/* ------------------------------------------------------------------ api */
async function api(path, opts = {}) {
  const o = { credentials: 'same-origin', ...opts, headers: { 'Content-Type': 'application/json' } };
  if (o.body && typeof o.body !== 'string') o.body = JSON.stringify(o.body);
  const r = await fetch(path, o);
  if (r.status === 401 && path !== '/api/login') { showLogin(); throw new Error('auth'); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || r.statusText);
  return data;
}
const post = (p, body) => api(p, { method: 'POST', body });

function showLogin() { loggedIn = false; $('#login').classList.remove('hidden'); $('#pw').focus(); }

$('#login-form').addEventListener('submit', async e => {
  e.preventDefault(); sfx.unlock();
  $('#login-err').textContent = '';
  try { await post('/api/login', { password: $('#pw').value }); $('#pw').value = ''; await enter(); }
  catch (err) { if (err.message !== 'auth') $('#login-err').textContent = err.message; }
});

/* ------------------------------------------------------------------ sound (синтез на лету, без файлов) */
const sfx = (() => {
  let ctx = null, muted = false, last = 0;
  try { muted = localStorage.getItem('cd_mute') === '1'; } catch (e) { /* ignore */ }
  const ensure = () => {
    if (!ctx) { const A = window.AudioContext || window.webkitAudioContext; if (!A) return null; ctx = new A(); }
    if (ctx.state === 'suspended') ctx.resume();
    return ctx;
  };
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
  /* «хакерский» набор: шум данных, низкие импульсы, сухие цифровые писки — без мелодий */
  return {
    unlock: ensure,
    isMuted: () => muted,
    toggle() { muted = !muted; try { localStorage.setItem('cd_mute', muted ? '1' : '0'); } catch (e) { /* ignore */ } if (!muted) this.pop(2); return muted; },
    tick() { noise(.03, 3000 + Math.random() * 3000, 2500, .05, 0, 6, 'highpass'); },
    key() { const n = performance.now(); if (n - last < 30) return; last = n; noise(.035, 2200, 900, .06, 0, 3); tone(110, .03, 'square', .012); },
    pop(i = 0) { tone(300 + i * 40, .07, 'square', .018); noise(.08, 1800, 400, .03, 0, 5); },
    whoosh() { noise(1.1, 150, 5000, .09, 0, 1.2); tone(55, 1.1, 'sawtooth', .03, 0, 60); },
    granted() {
      tone(55, .9, 'sawtooth', .06); tone(110, .7, 'square', .02, 0, -40); noise(.25, 6000, 300, .08, .05, 1);
      tone(880, .05, 'square', .02, .35); tone(880, .05, 'square', .02, .45); tone(1320, .12, 'square', .02, .55);
    },
  };
})();
['pointerdown', 'keydown'].forEach(ev => window.addEventListener(ev, () => sfx.unlock(), { once: true }));

async function boot() {
  const mods = ['pty subsystem', 'telemetry sampler', 'file service', 'python runner', 'cyber toolkit', 'globe renderer', 'geolocation bridge', 'audio engine', 'editor core', 'websocket mux'];
  const lines = ['CYBERDECK KERNEL 1.0 — COLD BOOT', 'CPU0..CPU' + ((navigator.hardwareConcurrency || 4) - 1) + ' online', 'mounting /workspace ... done', 'checking integrity ... passed'];
  mods.forEach((m, i) => { lines.push('[ OK ] loading ' + m); if (i % 3 === 2) lines.push('       0x' + Math.floor(Math.random() * 0xffffff).toString(16).padStart(6, '0') + ' -> ' + (Math.random() * 900 + 100 | 0) + ' KB'); });
  lines.push('establishing secure session ...', 'handshake ... ok', 'ACCESS GRANTED', 'WELCOME, OPERATOR.');
  const root = $('#boot'), log = $('#boot-log'), bar = $('#boot-bar'), logo = $('#boot-logo');
  root.classList.remove('hidden', 'fade'); logo.classList.remove('ok'); log.textContent = ''; bar.style.width = '0';
  for (let i = 0; i < lines.length; i++) {
    log.textContent += lines[i] + '\n'; log.scrollTop = log.scrollHeight;
    bar.style.width = ((i + 1) / lines.length * 100) + '%'; sfx.tick();
    await sleep(45 + Math.random() * 120 + (i % 6 === 0 ? 170 : 0));
  }
  logo.classList.add('ok'); sfx.granted(); await sleep(1000);
  root.classList.add('fade'); await sleep(550);
  root.classList.add('hidden'); root.classList.remove('fade');
}

async function enter() {
  if (loggedIn && started) return;
  await api('/api/me');
  loggedIn = true;
  $('#login').classList.add('hidden');
  if (started) return;
  started = true;
  await boot();
  $('#app').classList.remove('hidden');
  $('#app').classList.add('enter'); sfx.whoosh();
  [0, 1, 2, 3, 4].forEach(i => setTimeout(() => sfx.pop(i), 250 + i * 170));
  initChrome();
  newTerm();
  connectStats();
  initGlobe();
  initCyber();
  initEditorUi();
  loadSysinfo();
  locate();
}

/* ------------------------------------------------------------------ chrome: tabs, clock, badge */
function initChrome() {
  const local = ['localhost', '127.0.0.1', '::1'].includes(location.hostname);
  $('#hdr-badge').textContent = local ? 'LOCAL · ТВОЙ КОМПЬЮТЕР' : 'CLOUD · УДАЛЁННЫЙ СЕРВЕР';
  $$('#main-tabs button').forEach(b => b.onclick = () => {
    $$('#main-tabs button').forEach(x => x.classList.toggle('active', x === b));
    $$('.tab').forEach(t => t.classList.toggle('active', t.id === 'tab-' + b.dataset.tab));
    if (b.dataset.tab === 'terminal' && activeTerm) fitTerm(activeTerm);
    if (b.dataset.tab === 'editor') initEditor();
  });
  const snd = $('#btn-sound'); const paintSnd = () => { snd.textContent = sfx.isMuted() ? '♪ ЗВУК: ВЫКЛ' : '♪ ЗВУК: ВКЛ'; };
  snd.onclick = () => { sfx.toggle(); paintSnd(); }; paintSnd();
  const tick = () => { const d = new Date(); $('#hdr-clock').textContent = d.toLocaleTimeString('ru-RU') + ' · ' + d.toLocaleDateString('ru-RU'); };
  tick(); setInterval(tick, 1000);
  updateClientInfo(); setInterval(updateClientInfo, 1000);
}

/* ------------------------------------------------------------------ terminals */
const terms = []; let activeTerm = null, termSeq = 0;

function sendResize(t) { if (t.ws.readyState === 1) t.ws.send(JSON.stringify({ t: 'r', c: t.xt.cols, r: t.xt.rows })); }
function fitTerm(t) { try { t.fit.fit(); } catch (e) { /* hidden */ } }

function newTerm() {
  const id = ++termSeq;
  const el = document.createElement('div'); el.className = 'term-pane';
  $('#term-panes').appendChild(el);
  const xt = new Terminal({
    fontFamily: '"Share Tech Mono", monospace', fontSize: 14, cursorBlink: true, scrollback: 5000,
    theme: { background: '#04070b', foreground: '#aef6ff', cursor: '#00e5ff', selectionBackground: '#0b4254' },
  });
  const fit = new FitAddon.FitAddon(); xt.loadAddon(fit); xt.open(el);
  const ws = new WebSocket(`${wsProto}//${location.host}/ws/term`); ws.binaryType = 'arraybuffer';
  const t = { id, el, xt, fit, ws };
  ws.onopen = () => { fitTerm(t); sendResize(t); };
  ws.onmessage = e => xt.write(typeof e.data === 'string' ? e.data : new Uint8Array(e.data));
  ws.onclose = () => xt.write('\r\n\x1b[31m[сессия закрыта]\x1b[0m\r\n');
  xt.onData(d => { sfx.key(); if (ws.readyState === 1) ws.send(JSON.stringify({ t: 'i', d })); });
  xt.onResize(() => sendResize(t));

  const btn = document.createElement('button'); btn.textContent = 'TERM ' + id;
  btn.onclick = () => activateTerm(t);
  btn.oncontextmenu = ev => { ev.preventDefault(); closeTerm(t); };
  btn.title = 'Правый клик — закрыть';
  t.btn = btn;
  $('#term-tabs').insertBefore(btn, $('#term-new'));
  terms.push(t); activateTerm(t);
}
function activateTerm(t) {
  activeTerm = t;
  terms.forEach(x => { x.el.classList.toggle('active', x === t); x.btn.classList.toggle('active', x === t); });
  requestAnimationFrame(() => { fitTerm(t); t.xt.focus(); });
}
function closeTerm(t) {
  if (terms.length === 1) return;
  try { t.ws.close(); } catch (e) { /* ignore */ }
  t.xt.dispose(); t.el.remove(); t.btn.remove();
  terms.splice(terms.indexOf(t), 1);
  activateTerm(terms[terms.length - 1]);
}
document.addEventListener('DOMContentLoaded', () => {
  $('#term-new').onclick = () => newTerm();
  new ResizeObserver(() => activeTerm && fitTerm(activeTerm)).observe($('#term-panes'));
});

/* ------------------------------------------------------------------ live stats */
const cpuHist = [], netHist = [];
function spark(canvas, data, max, color) {
  const c = canvas.getContext('2d'), w = canvas.width, h = canvas.height;
  c.clearRect(0, 0, w, h);
  if (data.length < 2) return;
  c.strokeStyle = 'rgba(0,229,255,.1)'; c.lineWidth = 1;
  for (let i = 1; i < 4; i++) { c.beginPath(); c.moveTo(0, h * i / 4); c.lineTo(w, h * i / 4); c.stroke(); }
  c.beginPath();
  data.forEach((v, i) => { const x = i / (60 - 1) * w + (w - (data.length - 1) / (60 - 1) * w), y = h - Math.min(v / max, 1) * (h - 3) - 1; i ? c.lineTo(x, y) : c.moveTo(x, y); });
  c.strokeStyle = color; c.lineWidth = 1.5; c.shadowColor = color; c.shadowBlur = 6; c.stroke(); c.shadowBlur = 0;
  c.lineTo(w, h); c.lineTo(w - (data.length - 1) / 59 * w, h); c.fillStyle = color.replace('1)', '.12)'); c.fill();
}
const lvl = p => p > 90 ? 'bad' : p > 70 ? 'warn' : '';
function setBar(id, p) { const el = $('#bar-' + id); el.style.width = Math.min(p, 100) + '%'; el.className = lvl(p); }

function renderStats(s) {
  $('#cpu-total').textContent = s.cpu_total + '%';
  cpuHist.push(s.cpu_total); if (cpuHist.length > 60) cpuHist.shift();
  spark($('#cpu-spark'), cpuHist, 100, 'rgba(0,229,255,1)');
  const cores = $('#cores');
  if (cores.children.length !== s.cpu.length) cores.innerHTML = s.cpu.map(() => '<div><i></i></div>').join('');
  s.cpu.forEach((v, i) => { cores.children[i].firstChild.style.height = v + '%'; cores.children[i].title = 'core ' + i + ': ' + v + '%'; });
  kv($('#cpu-extra'), [
    s.load && ['load avg', s.load.join(' / ')],
    s.temp != null && ['температура', s.temp + ' °C'],
    s.battery && ['батарея', s.battery.percent + '%' + (s.battery.plugged ? ' (зарядка)' : '')],
  ]);
  setBar('mem', s.mem.percent); $('#txt-mem').textContent = `${fmtB(s.mem.used)} / ${fmtB(s.mem.total)} · ${s.mem.percent}%`;
  setBar('swap', s.swap.percent); $('#txt-swap').textContent = s.swap.total ? `${fmtB(s.swap.used)} / ${fmtB(s.swap.total)}` : 'нет';
  if (s.disk) { setBar('disk', s.disk.percent); $('#txt-disk').textContent = `${fmtB(s.disk.used)} / ${fmtB(s.disk.total)} · ${s.disk.percent}%`; }
  netHist.push(s.net.down + s.net.up); if (netHist.length > 60) netHist.shift();
  spark($('#net-spark'), netHist, Math.max(...netHist, 10240), 'rgba(57,255,156,1)');
  kv($('#net-kv'), [['↑ отдача', fmtB(s.net.up) + '/с'], ['↓ приём', fmtB(s.net.down) + '/с']]);
  $('#procs').innerHTML = '<tr><th>PID</th><th>ИМЯ</th><th>CPU</th><th>MEM</th></tr>' +
    s.procs.map(p => `<tr><td>${p.pid}</td><td>${esc(p.name)}</td><td>${p.cpu}</td><td>${p.mem}</td></tr>`).join('');
  $('#hdr-up').textContent = 'UPTIME ' + fmtUp(s.uptime);
}

function connectStats() {
  const ws = new WebSocket(`${wsProto}//${location.host}/ws/stats`);
  ws.onmessage = e => renderStats(JSON.parse(e.data));
  ws.onclose = () => { if (loggedIn) setTimeout(connectStats, 3000); };
}

async function loadSysinfo() {
  try {
    const i = await api('/api/sysinfo');
    kv($('#host-info'), [['хост', i.hostname], ['ОС', i.os], ['Python', i.python],
      ['ядра', `${i.cores_physical || '?'} физ / ${i.cores_logical} лог`], ['RAM', fmtB(i.ram_total)],
      ['IP', i.ip || '—'], ['рабочая папка', i.root]]);
  } catch (e) { /* ignore */ }
}

/* ------------------------------------------------------------------ client (browser) info */
let fps = 0, frames = 0, lastFps = performance.now(), battery = null;
if (navigator.getBattery) navigator.getBattery().then(b => { battery = b; }).catch(() => { });
function updateClientInfo() {
  const c = navigator.connection || {};
  kv($('#client-info'), [
    ['ядра CPU', navigator.hardwareConcurrency || '?'],
    navigator.deviceMemory && ['RAM (≈)', navigator.deviceMemory + ' ГБ'],
    ['платформа', navigator.platform || '—'],
    ['экран', `${screen.width}×${screen.height} @${devicePixelRatio}x`],
    c.effectiveType && ['сеть', c.effectiveType + (c.downlink ? ` · ${c.downlink} Мбит/с` : '')],
    battery && ['батарея', Math.round(battery.level * 100) + '%' + (battery.charging ? ' (зарядка)' : '')],
    ['FPS глобуса', fps],
  ]);
}

/* ------------------------------------------------------------------ globe + geolocation */
let globe = null;
const ll = (lat, lon, r) => {
  const phi = (90 - lat) * Math.PI / 180, th = (lon + 180) * Math.PI / 180;
  return new THREE.Vector3(-r * Math.sin(phi) * Math.cos(th), r * Math.cos(phi), r * Math.sin(phi) * Math.sin(th));
};
const wrapPI = a => { while (a > Math.PI) a -= 2 * Math.PI; while (a < -Math.PI) a += 2 * Math.PI; return a; };

function initGlobe() {
  const canvas = $('#globe');
  let renderer;
  try { renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true }); }
  catch (e) { canvas.replaceWith(Object.assign(document.createElement('div'), { textContent: 'WebGL недоступен', className: 'bad' })); return; }
  renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5));
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(40, 1, 0.1, 100); camera.position.z = 3.3;
  const group = new THREE.Group(); scene.add(group);

  const tex = new THREE.TextureLoader().load('https://unpkg.com/three-globe/example/img/earth-dark.jpg');
  group.add(new THREE.Mesh(new THREE.SphereGeometry(1, 64, 48), new THREE.MeshBasicMaterial({ map: tex, color: 0x4fd8ff })));
  group.add(new THREE.Mesh(new THREE.SphereGeometry(1.004, 24, 16), new THREE.MeshBasicMaterial({ color: 0x00e5ff, wireframe: true, transparent: true, opacity: 0.12 })));
  scene.add(new THREE.Mesh(new THREE.SphereGeometry(1.12, 48, 32), new THREE.MeshBasicMaterial({ color: 0x00b8d4, transparent: true, opacity: 0.07, side: THREE.BackSide })));

  const marker = new THREE.Group(); marker.visible = false; group.add(marker);
  const dot = new THREE.Mesh(new THREE.SphereGeometry(0.022, 16, 16), new THREE.MeshBasicMaterial({ color: 0xff3d6e }));
  const ring = new THREE.Mesh(new THREE.RingGeometry(0.04, 0.052, 40), new THREE.MeshBasicMaterial({ color: 0xff3d6e, transparent: true, side: THREE.DoubleSide }));
  marker.add(dot, ring);

  globe = { renderer, scene, camera, group, marker, ring, focus: null, dragging: false, idleUntil: 0 };

  const resize = () => {
    const w = canvas.clientWidth || 280, h = Math.round(w * 0.9);
    renderer.setSize(w, h, false); canvas.style.height = h + 'px';
    camera.aspect = w / h; camera.updateProjectionMatrix();
  };
  resize(); new ResizeObserver(resize).observe(canvas.parentElement);

  let px = 0, py = 0;
  canvas.addEventListener('pointerdown', e => { globe.dragging = true; px = e.clientX; py = e.clientY; canvas.setPointerCapture(e.pointerId); globe.focus = null; });
  canvas.addEventListener('pointermove', e => {
    if (!globe.dragging) return;
    group.rotation.y += (e.clientX - px) * 0.008; group.rotation.x = Math.max(-1.3, Math.min(1.3, group.rotation.x + (e.clientY - py) * 0.008));
    px = e.clientX; py = e.clientY;
  });
  canvas.addEventListener('pointerup', () => { globe.dragging = false; globe.idleUntil = performance.now() + 4000; });

  const loop = t => {
    requestAnimationFrame(loop);
    if (t - (globe.last || 0) < 32) return; globe.last = t;   // ~30 fps, экономит CPU/GPU
    frames++; if (t - lastFps >= 1000) { fps = frames; frames = 0; lastFps = t; }
    if (globe.focus) {
      group.rotation.y += wrapPI(globe.focus.y - group.rotation.y) * 0.07;
      group.rotation.x += (globe.focus.x - group.rotation.x) * 0.07;
    } else if (!globe.dragging && t > globe.idleUntil) group.rotation.y += 0.005;
    const k = (t % 1600) / 1600; ring.scale.setScalar(1 + k * 2.2); ring.material.opacity = 1 - k;
    renderer.render(scene, camera);
  };
  requestAnimationFrame(loop);
  $('#btn-locate').onclick = () => locate(true);
}

function placeMarker(lat, lon) {
  if (!globe) return;
  const p = ll(lat, lon, 1.012);
  globe.marker.position.copy(p);
  globe.marker.children[1].lookAt(p.clone().multiplyScalar(2));
  globe.marker.visible = true;
  globe.focus = { y: -(lon + 90) * Math.PI / 180, x: lat * Math.PI / 180 };
  globe.idleUntil = performance.now() + 6000;
  setTimeout(() => { if (globe) globe.focus = null; }, 3500);
}

async function locate(forceGps) {
  kv($('#geo-info'), [['статус', 'определяю…']]);
  let loc = await new Promise(res => {
    if (!navigator.geolocation) return res(null);
    navigator.geolocation.getCurrentPosition(
      p => res({ lat: p.coords.latitude, lon: p.coords.longitude, src: 'геолокация браузера', acc: p.coords.accuracy }),
      () => res(null), { timeout: 9000, maximumAge: 60000 });
  });
  if (!loc) {
    try {
      const j = await (await fetch('https://ipwho.is/')).json();
      if (j.success) loc = { lat: j.latitude, lon: j.longitude, src: 'по IP (приблизительно)', city: j.city, country: j.country, ip: j.ip, isp: j.connection && j.connection.isp };
    } catch (e) { /* offline */ }
  }
  if (!loc) { kv($('#geo-info'), [['статус', 'геолокация запрещена или недоступна']]); return; }
  placeMarker(loc.lat, loc.lon);
  kv($('#geo-info'), [
    ['источник', loc.src],
    ['координаты', loc.lat.toFixed(3) + ', ' + loc.lon.toFixed(3)],
    loc.acc && ['точность', '±' + Math.round(loc.acc) + ' м'],
    loc.city && ['место', loc.city + ', ' + loc.country],
    loc.ip && ['твой IP', loc.ip],
    loc.isp && ['провайдер', loc.isp],
  ]);
}

/* ------------------------------------------------------------------ editor + python runner */
const ed = { editor: null, models: new Map(), current: null, sel: null, ready: null };

function loadMonaco() {
  if (ed.ready) return ed.ready;
  ed.ready = new Promise(res => {
    const base = 'https://cdn.jsdelivr.net/npm/monaco-editor@0.45.0/min/';
    require.config({ paths: { vs: base + 'vs' } });
    window.MonacoEnvironment = {
      getWorkerUrl: () => 'data:text/javascript;charset=utf-8,' + encodeURIComponent(
        `self.MonacoEnvironment={baseUrl:'${base}'};importScripts('${base}vs/base/worker/workerMain.js');`),
    };
    require(['vs/editor/editor.main'], () => {
      monaco.editor.defineTheme('deck', {
        base: 'vs-dark', inherit: true, rules: [],
        colors: { 'editor.background': '#04070b', 'editor.lineHighlightBackground': '#0a1b26', 'editorLineNumber.foreground': '#3b6572' },
      });
      res();
    });
  });
  return ed.ready;
}

async function initEditor() {
  if (ed.editor) { ed.editor.layout(); return; }
  await loadMonaco();
  ed.editor = monaco.editor.create($('#monaco'), {
    theme: 'deck', automaticLayout: true, fontFamily: '"Share Tech Mono", monospace', fontSize: 14,
    minimap: { enabled: false }, scrollBeyondLastLine: false, model: null,
  });
  ed.editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, saveCurrent);
  await refreshTree();
  if (ed.models.size === 0) openFile('hello.py').catch(() => { });
}

const outWrite = t => { const o = $('#out'); o.textContent += t + '\n'; o.scrollTop = o.scrollHeight; };
const parentOf = p => p.split('/').slice(0, -1).join('/');
const targetDir = () => !ed.sel ? '' : ed.sel.dir ? ed.sel.path : parentOf(ed.sel.path);

async function renderDir(path, ul) {
  ul.innerHTML = '';
  const { entries } = await api('/api/fs/list?path=' + encodeURIComponent(path));
  for (const e of entries) {
    const li = document.createElement('li'), row = document.createElement('div');
    row.className = 'row'; row.innerHTML = `<span class="ico">${e.is_dir ? '▸' : '·'}</span>${esc(e.name)}`;
    li.appendChild(row);
    const select = () => { $$('.tree .row.sel').forEach(x => x.classList.remove('sel')); row.classList.add('sel'); ed.sel = { path: e.path, dir: e.is_dir }; };
    if (e.is_dir) {
      const sub = document.createElement('ul'); sub.className = 'hidden'; li.appendChild(sub);
      row.onclick = async () => {
        select();
        const open = sub.classList.toggle('hidden') === false;
        row.firstChild.textContent = open ? '▾' : '▸';
        if (open) await renderDir(e.path, sub);
      };
    } else row.onclick = () => { select(); openFile(e.path); };
    ul.appendChild(li);
  }
}
const refreshTree = () => renderDir('', $('#tree'));

async function openFile(path) {
  await initEditor();
  let m = ed.models.get(path);
  if (!m) {
    let data;
    try { data = await api('/api/fs/read?path=' + encodeURIComponent(path)); }
    catch (e) { outWrite('Не удалось открыть ' + path + ': ' + e.message); return; }
    m = { model: monaco.editor.createModel(data.content, undefined, monaco.Uri.file('/' + path)), dirty: false };
    m.model.onDidChangeContent(() => { if (!m.dirty) { m.dirty = true; renderFileTabs(); } });
    ed.models.set(path, m);
  }
  ed.current = path; ed.editor.setModel(m.model); renderFileTabs(); ed.editor.focus();
}

function renderFileTabs() {
  const box = $('#file-tabs'); box.innerHTML = '';
  for (const [path, m] of ed.models) {
    const b = document.createElement('button');
    b.className = path === ed.current ? 'active' : '';
    b.innerHTML = esc(path.split('/').pop()) + (m.dirty ? ' <span class="dot">●</span>' : '') + ' <span class="x">×</span>';
    b.onclick = ev => { if (ev.target.classList.contains('x')) closeFile(path); else openFile(path); };
    box.appendChild(b);
  }
}
function closeFile(path) {
  const m = ed.models.get(path); if (!m) return;
  if (m.dirty && !confirm('Закрыть без сохранения?')) return;
  m.model.dispose(); ed.models.delete(path);
  if (ed.current === path) {
    const next = [...ed.models.keys()].pop();
    if (next) openFile(next); else { ed.current = null; ed.editor.setModel(null); }
  }
  renderFileTabs();
}

async function saveCurrent() {
  const path = ed.current; if (!path) return true;
  const m = ed.models.get(path);
  try { await post('/api/fs/write', { path, content: m.model.getValue() }); m.dirty = false; renderFileTabs(); return true; }
  catch (e) { outWrite('Ошибка сохранения: ' + e.message); return false; }
}

async function runCurrent() {
  const path = ed.current;
  if (!path) { outWrite('Сначала откройте .py файл.'); return; }
  if (!path.endsWith('.py')) { outWrite('Запускаются только .py файлы.'); return; }
  if (!(await saveCurrent())) return;
  outWrite(`$ python ${path}`);
  try {
    const r = await post('/api/run', { path, timeout: 30 });
    outWrite(r.output + `[выход ${r.code}, ${r.ms} мс${r.timed_out ? ', ТАЙМАУТ' : ''}]\n`);
  } catch (e) { outWrite('Ошибка запуска: ' + e.message); }
}

function initEditorUi() {
  $('#ed-save').onclick = saveCurrent;
  $('#ed-run').onclick = runCurrent;
  $('#out-clear').onclick = () => { $('#out').textContent = ''; };
  $('#ed-refresh').onclick = () => refreshTree();
  $('#ed-newfile').onclick = async () => {
    const name = prompt('Имя файла (например script.py):'); if (!name) return;
    const path = [targetDir(), name].filter(Boolean).join('/');
    try { await post('/api/fs/write', { path, content: '' }); await refreshTree(); openFile(path); } catch (e) { outWrite(e.message); }
  };
  $('#ed-newdir').onclick = async () => {
    const name = prompt('Имя папки:'); if (!name) return;
    try { await post('/api/fs/mkdir', { path: [targetDir(), name].filter(Boolean).join('/') }); await refreshTree(); } catch (e) { outWrite(e.message); }
  };
  $('#ed-del').onclick = async () => {
    if (!ed.sel) { outWrite('Выберите файл или папку в дереве.'); return; }
    if (!confirm('Удалить «' + ed.sel.path + '»?')) return;
    try {
      await post('/api/fs/delete', { path: ed.sel.path });
      for (const p of [...ed.models.keys()]) if (p === ed.sel.path || p.startsWith(ed.sel.path + '/')) { ed.models.get(p).dirty = false; closeFile(p); }
      ed.sel = null; await refreshTree();
    } catch (e) { outWrite(e.message); }
  };
}

/* ------------------------------------------------------------------ cyber toolkit */
function human(sec) {
  if (sec < 1) return 'мгновенно';
  const u = [['лет', 31557600], ['дн', 86400], ['ч', 3600], ['мин', 60], ['с', 1]];
  if (sec > 31557600 * 1e9) return 'дольше возраста Вселенной';
  for (const [n, s] of u) if (sec >= s) return Math.floor(sec / s).toLocaleString('ru-RU') + ' ' + n;
  return '—';
}
function analyzePw(pw) {
  if (!pw) return '';
  let pool = 0;
  if (/[a-z]/.test(pw)) pool += 26; if (/[A-Z]/.test(pw)) pool += 26; if (/\d/.test(pw)) pool += 10; if (/[^A-Za-z0-9]/.test(pw)) pool += 33;
  let bits = pool ? pw.length * Math.log2(pool) : 0;
  const common = ['123456', 'password', 'qwerty', '111111', '12345678', '123456789', 'admin', 'letmein', 'welcome', 'abc123', '000000', 'qwerty123', '1q2w3e4r', 'password1', 'йцукен'];
  const isCommon = common.includes(pw.toLowerCase());
  if (isCommon) bits = Math.min(bits, 8);
  if (new Set(pw).size / pw.length < 0.5) bits *= 0.7;
  const verdict = bits < 28 ? ['ОЧЕНЬ СЛАБЫЙ', 'bad'] : bits < 36 ? ['СЛАБЫЙ', 'bad'] : bits < 60 ? ['СРЕДНИЙ', 'warn'] : bits < 80 ? ['СИЛЬНЫЙ', 'ok'] : ['ОЧЕНЬ СИЛЬНЫЙ', 'ok'];
  const secs = Math.pow(2, bits) / 2 / 1e10;
  return `<span class="${verdict[1]}">${verdict[0]}</span>\nэнтропия ≈ ${bits.toFixed(0)} бит · длина ${pw.length}\nперебор офлайн (≈10¹⁰ попыток/с): ${human(secs)}` + (isCommon ? '\n<span class="bad">входит в списки самых частых паролей</span>' : '');
}

function initCyber() {
  const run = (btn, out, fn) => { $(btn).onclick = async () => { const o = $(out); o.textContent = '…'; try { o.innerHTML = await fn(); } catch (e) { o.innerHTML = '<span class="bad">' + esc(e.message) + '</span>'; } }; };
  run('#dns-go', '#dns-out', async () => {
    const r = await api('/api/cyber/dns?host=' + encodeURIComponent($('#dns-host').value));
    return esc(r.host) + '\n' + r.reverse.map(x => `${esc(x.ip)}  ←  ${esc(x.ptr || '(нет PTR)')}`).join('\n');
  });
  run('#pc-go', '#pc-out', async () => {
    const ports = $('#pc-ports').value.split(/[ ,]+/).filter(Boolean).map(Number);
    const r = await post('/api/cyber/portcheck', { host: $('#pc-host').value, ports, confirm_owner: $('#pc-own').checked });
    return esc(r.host + ' (' + r.ip + ')') + '\n' + r.results.map(x => `${x.port}\t` + (x.open ? '<span class="ok">ОТКРЫТ</span>' : '<span class="dim">закрыт/фильтр</span>')).join('\n');
  });
  run('#ls-go', '#ls-out', async () => {
    const r = await api('/api/cyber/listening');
    return r.rows.map(x => `${esc(x.addr).padEnd(24)} pid ${x.pid ?? '?'}  ${esc(x.name)}`).join('\n') || 'пусто';
  });
  run('#cn-go', '#ls-out', async () => {
    const r = await api('/api/cyber/connections');
    return r.rows.map(x => `${esc(x.local)} → ${esc(x.remote)}  ${esc(x.name)}`).join('\n') || 'нет активных соединений';
  });
  run('#h-go', '#h-out', async () => {
    const r = await post('/api/cyber/hash', { text: $('#h-in').value });
    return Object.entries(r).map(([k, v]) => `${k}\n  ${v}`).join('\n');
  });
  run('#e-go', '#e-out', async () => esc((await post('/api/cyber/encode', { text: $('#e-in').value, mode: $('#e-mode').value })).result));
  run('#hd-go', '#hd-out', async () => {
    const r = await post('/api/cyber/headers', { url: $('#hd-url').value });
    const rows = r.checks.map(c => `${c.present ? '<span class="ok">✔</span>' : '<span class="bad">✘</span>'} ${esc(c.name).padEnd(22)} ${c.present ? esc(c.value.slice(0, 60)) : '<span class="warn">нет</span>'}`);
    const leaks = r.leaks.map(l => `<span class="warn">⚠ раскрывает: ${esc(l)}</span>`);
    return `${esc(r.final)}  →  ${r.status}\nоценка: ${r.score}/${r.checks.length}\n${rows.join('\n')}${leaks.length ? '\n' + leaks.join('\n') : ''}`;
  });
  run('#tls-go', '#tls-out', async () => {
    const r = await post('/api/cyber/tls', { url: $('#tls-host').value });
    if (!r.valid) return `<span class="bad">✘ сертификат не прошёл проверку</span>\n${esc(r.error)}`;
    const d = r.days_left, cls = d < 14 ? 'bad' : d < 30 ? 'warn' : 'ok';
    return `<span class="${cls}">осталось ${d} дн.</span>\nдомен: ${esc(r.subject)}\nвыдан: ${esc(r.issuer)}\nс ${esc(r.not_before)}  по ${esc(r.not_after)}\n${esc(r.protocol)} · ${esc(r.cipher)}\nSAN: ${esc(r.san.slice(0, 6).join(', '))}${r.san.length > 6 ? ' …' : ''}`;
  });
  run('#cidr-go', '#cidr-out', async () => {
    const r = await api('/api/cyber/cidr?net=' + encodeURIComponent($('#cidr-in').value));
    return Object.entries(r).map(([k, v]) => `${esc(k).padEnd(10)} ${esc(v ?? '—')}`).join('\n');
  });
  const b64u = s => { s = s.replace(/-/g, '+').replace(/_/g, '/'); while (s.length % 4) s += '='; return decodeURIComponent(escape(atob(s))); };
  $('#jwt-in').oninput = e => {
    const o = $('#jwt-out'), v = e.target.value.trim(); if (!v) { o.textContent = ''; return; }
    try {
      const [h, p] = v.split('.'), hh = JSON.parse(b64u(h)), pp = JSON.parse(b64u(p)), warn = [];
      if (String(hh.alg).toLowerCase() === 'none') warn.push('alg=none — токен без подписи, опасно');
      if (pp.exp) warn.push(pp.exp * 1000 < Date.now() ? 'токен ПРОСРОЧЕН' : 'истекает ' + new Date(pp.exp * 1000).toLocaleString('ru-RU'));
      o.innerHTML = esc(JSON.stringify(hh, null, 1)) + '\n' + esc(JSON.stringify(pp, null, 1)) + (warn.length ? '\n<span class="warn">' + warn.map(esc).join('\n') + '</span>' : '') + '\n<span class="dim">подпись не проверяется</span>';
    } catch (err) { o.innerHTML = '<span class="bad">не похоже на JWT</span>'; }
  };
  $('#gen-go').onclick = () => {
    const n = Math.max(8, Math.min(+$('#gen-len').value || 20, 128));
    const set = 'abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789!@#$%^&*-_=+?';
    const lim = Math.floor(2 ** 32 / set.length) * set.length, buf = new Uint32Array(1); let out = '';
    while (out.length < n) { crypto.getRandomValues(buf); if (buf[0] < lim) out += set[buf[0] % set.length]; }
    $('#gen-out').textContent = out; $('#pw-in').value = out; $('#pw-out').innerHTML = analyzePw(out);
  };
  $('#pw-in').oninput = e => { $('#pw-out').innerHTML = analyzePw(e.target.value); };
}

/* ------------------------------------------------------------------ start */
api('/api/me').then(enter).catch(() => showLogin());
