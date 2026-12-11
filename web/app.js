const $ = (id) => document.getElementById(id);
const fmt1 = (n) => n.toFixed(1);
const fmtTime = (s) => `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;

let device = null, server = null, cpChar = null;
let target = 2.0;
const series = [];
let sendTimer = null;

const diagQueue = [];
const SID = Math.random().toString(36).slice(2, 6);
let diagTimer = null;

function diag(msg, level = 'INFO') {
  const now = new Date();
  diagQueue.push(`[${SID}] ${now.toTimeString().slice(0, 8)}.${String(now.getMilliseconds()).padStart(3, '0')} ${level} ${msg}`);
  if (diagQueue.length > 200) diagQueue.shift();
  if (!diagTimer) diagTimer = setTimeout(diagFlush, 500);
}

async function diagFlush() {
  const lines = diagQueue.splice(0, 40);
  try {
    await fetch('/api/diag/log', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ lines }), keepalive: true });
  } catch (e) {}
  diagTimer = diagQueue.length ? setTimeout(diagFlush, 500) : null;
}

const errText = (e) => `${(e && e.name) || 'Error'}: ${(e && e.message) || e}`;
window.addEventListener('error', (ev) => diag(`JS error: ${ev.message} ${ev.filename}:${ev.lineno}`));
window.addEventListener('unhandledrejection', (ev) => diag(`Unhandled: ${errText(ev.reason)}`));

async function step(name, fn) {
  const t0 = performance.now();
  try {
    const result = await fn();
    diag(`step done: ${name} (${Math.round(performance.now() - t0)} ms)`);
    return result;
  } catch (e) {
    diag(`step failed: ${name} (${Math.round(performance.now() - t0)} ms) - ${errText(e)}`, 'ERROR');
    e.step = e.step || name;
    throw e;
  }
}

function log(msg, level = 'INFO') {
  diag(msg, level);
  const el = $('log');
  el.textContent = `${new Date().toLocaleTimeString('en-GB')} ${level === 'INFO' ? '' : `${level} `}${msg}\n` + el.textContent.split('\n').slice(0, 60).join('\n');
}

function setConnected(on) {
  $('state').textContent = on ? `Connected: ${device && device.name || ''}` : 'Not connected';
  $('state').classList.toggle('on', on);
  $('connect').disabled = on;
  for (const id of ['disconnect', 'start', 'pause', 'stop', 'slower', 'faster', 'slider']) $(id).disabled = !on;
}

function buildScale() {
  const s = $('slider'), box = $('scale');
  const lo = parseFloat(s.min) || 1, hi = parseFloat(s.max) || 12;
  box.textContent = '';
  for (let v = Math.ceil(lo * 2) / 2; v <= hi + 1e-9; v += 0.5) {
    const isInt = Math.abs(v - Math.round(v)) < 1e-9;
    const t = document.createElement('div');
    t.className = 'tick' + (isInt ? ' int' : '');
    const frac = (v - lo) / (hi - lo);
    t.style.left = `calc(var(--thumb) / 2 + (100% - var(--thumb)) * ${frac})`;
    t.appendChild(document.createElement('i'));
    if (isInt) { const b = document.createElement('b'); b.textContent = String(Math.round(v)); t.appendChild(b); }
    box.appendChild(t);
  }
}

const hhmmss = (ms) => new Date(ms).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' });

function drawChart() {
  const c = $('chart');
  const dpr = window.devicePixelRatio || 1;
  const w = c.clientWidth, h = c.clientHeight;
  c.width = w * dpr; c.height = h * dpr;
  const g = c.getContext('2d');
  g.scale(dpr, dpr);
  const css = getComputedStyle(document.documentElement);
  g.clearRect(0, 0, w, h);
  g.strokeStyle = css.getPropertyValue('--line'); g.fillStyle = css.getPropertyValue('--muted'); g.font = '11px system-ui';
  const max = 12, padL = 28, padB = 30;
  for (let v = 0; v <= max; v += 3) {
    const y = h - padB - (v / max) * (h - padB - 6);
    g.beginPath(); g.moveTo(padL, y); g.lineTo(w, y); g.stroke();
    g.fillText(String(v), 4, y + 3);
  }
  if (series.length < 2) return;
  const t0 = series[0].t, t1 = series[series.length - 1].t, span = Math.max(t1 - t0, 60);
  const plotW = w - padL - 12;
  const steps = [5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];
  const step = steps.find((s) => span / s <= 6) || 3600;
  g.strokeStyle = css.getPropertyValue('--line'); g.fillStyle = css.getPropertyValue('--muted'); g.lineWidth = 1;
  g.textAlign = 'center';
  for (let tt = Math.ceil(t0 / step) * step; tt <= t0 + span; tt += step) {
    const x = padL + ((tt - t0) / span) * plotW;
    g.beginPath(); g.moveTo(x, h - padB); g.lineTo(x, h - padB + 4); g.stroke();
    g.fillText(hhmmss(tt * 1000), Math.min(Math.max(x, padL + 22), w - 22), h - 8);
  }
  g.textAlign = 'start';
  g.strokeStyle = css.getPropertyValue('--accent'); g.lineWidth = 2; g.beginPath();
  series.forEach((p, i) => {
    const x = padL + ((p.t - t0) / span) * plotW;
    const y = h - padB - (p.v / max) * (h - padB - 6);
    i ? g.lineTo(x, y) : g.moveTo(x, y);
  });
  g.stroke();
}

const PROFILE_NAMES = {};
let profile = null;
const last = { dist: null, time: null, kcal: null };
const acc = { dist: 0, time: 0, kcal: 0, max: 0 };
let flushTimer = null;

function track(d) {
  for (const [k, key] of [['dist', 'distance'], ['time', 'time'], ['kcal', 'kcal']]) {
    if (d[key] === undefined) continue;
    if (last[k] !== null && d[key] >= last[k]) acc[k] += d[key] - last[k];
    last[k] = d[key];
  }
  if (d.speed !== undefined && d.speed > acc.max) acc.max = d.speed;
}

async function flush() {
  if (!profile || (!acc.dist && !acc.time && !acc.kcal)) return;
  const body = { profile, dist_m: acc.dist, time_s: acc.time, kcal: acc.kcal, max_speed: acc.max };
  acc.dist = acc.time = acc.kcal = acc.max = 0;
  try {
    const r = await fetch('/api/log', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), keepalive: true });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    refreshSummary();
  } catch (e) {
    acc.dist += body.dist_m; acc.time += body.time_s; acc.kcal += body.kcal; acc.max = Math.max(acc.max, body.max_speed);
    const why = /HTTP 401/.test(e.message) ? 'the login expired, reload the page'
      : /HTTP 429/.test(e.message) ? 'too many failed logins, wait 10 minutes'
        : /HTTP/.test(e.message) ? `the server returned an error (${e.message})` : 'the server is unreachable';
    log(`[SAVE-FAILED] Could not save the activity: ${why}. Retrying in 10 s.`, 'ERROR');
  }
}

function selectProfile(p) {
  flush();
  profile = p;
  try { localStorage.setItem('profile', p); } catch (e) {}
  document.querySelectorAll('button.profile').forEach((b) => b.classList.toggle('active', b.dataset.profile === p));
}

async function refreshSummary() {
  try {
    const r = await fetch('/api/summary', { cache: 'no-store' });
    if (!r.ok) return;
    const s = await r.json();
    const cell = (v) => `${(v.dist_m / 1000).toFixed(2)} km · ${Math.round(v.time_s / 60)} min`;
    const cols = ['day', 'week', 'month', 'year', 'all'];
    const ids = Object.keys(PROFILE_NAMES);
    const sum = (g) => ids.reduce((a, id) => ({ dist_m: a.dist_m + s[id][g].dist_m, time_s: a.time_s + s[id][g].time_s }), { dist_m: 0, time_s: 0 });
    $('summary').querySelector('tbody').innerHTML = ids.map((id) =>
      `<tr><td>${PROFILE_NAMES[id]}</td>${cols.map((g) => `<td>${cell(s[id][g])}</td>`).join('')}</tr>`).join('') +
      `<tr class="sum"><td>Total</td>${cols.map((g) => `<td>${cell(sum(g))}</td>`).join('')}</tr>`;
  } catch (e) {}
  refreshDaily();
}

const DAY_NAMES = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const pad2 = (n) => String(n).padStart(2, '0');

async function refreshDaily() {
  try {
    const r = await fetch('/api/stats?group=day', { cache: 'no-store' });
    if (!r.ok) return;
    const rows = await r.json();
    const by = {};
    for (const x of rows) (by[x.bucket] = by[x.bucket] || {})[x.profile] = x;
    const cell = (x) => (x ? `${(x.dist_m / 1000).toFixed(2)} km · ${Math.round(x.time_s / 60)} min` : '-');
    let html = '';
    const d = new Date();
    for (let i = 0; i < 90; i++, d.setDate(d.getDate() - 1)) {
      const key = `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
      const wd = d.getDay();
      const b = by[key] || {};
      html += `<tr${wd === 0 || wd === 6 ? ' class="we"' : ''}><td>${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${DAY_NAMES[wd]}</td>` +
        Object.keys(PROFILE_NAMES).map((id) => `<td>${cell(b[id])}</td>`).join('') + '</tr>';
    }
    $('daily').querySelector('tbody').innerHTML = html;
  } catch (e) {}
}

let connectedAt = 0, lastDataAt = 0, lastSpeed = null, stallLogged = false;

setInterval(() => {
  if (!connectedAt || !device || !device.gatt.connected) return;
  const idle = Date.now() - (lastDataAt || connectedAt);
  if (idle > 10000 && !stallLogged) {
    stallLogged = true;
    log(`No data from the treadmill for ${Math.round(idle / 1000)} s`, 'WARN');
  }
}, 2000);

function onData(ev) {
  if (stallLogged) log('The treadmill is sending data again');
  stallLogged = false;
  lastDataAt = Date.now();
  const d = parseTreadmill(ev.target.value);
  if (d.speed !== undefined && d.speed !== lastSpeed) {
    log(`Speed: ${fmt1(d.speed)} km/h (distance ${d.distance ?? '-'} m, time ${d.time === undefined ? '-' : fmtTime(d.time)})`);
    lastSpeed = d.speed;
  }
  track(d);
  if (d.speed !== undefined) {
    $('t-speed').textContent = fmt1(d.speed);
    const lo = parseFloat($('slider').min) || 1;
    if (d.speed >= lo && Date.now() - lastUserChange > 3000) setTarget(d.speed, false);
    series.push({ t: Date.now() / 1000, v: d.speed });
    if (series.length > 1800) series.shift();
    drawChart();
  }
  if (d.distance !== undefined) $('t-dist').textContent = d.distance;
  if (d.time !== undefined) $('t-time').textContent = fmtTime(d.time);
  if (d.kcal !== undefined) $('t-kcal').textContent = d.kcal;
}

function commandName(bytes) {
  if (bytes[0] === 0x02) return `speed ${fmt1((bytes[1] | (bytes[2] << 8)) / 100)} km/h`;
  if (bytes[0] === 0x08) return bytes[1] === 0x02 ? 'pause' : 'stop';
  return { 0x00: 'request control', 0x07: 'start' }[bytes[0]] || `0x${bytes[0].toString(16)}`;
}

async function send(bytes) {
  const what = commandName(bytes);
  if (!cpChar || !device || !device.gatt.connected) {
    log(`Cannot send (${what}): not connected to the treadmill`, 'WARN');
    return;
  }
  diag(`send: ${what}`);
  try {
    await cpChar.writeValueWithoutResponse(bytes);
  } catch (e) {
    const x = explainError(e);
    log(`Failed to send (${what}) [${x.code}] ${x.text}`, 'ERROR');
    diag(`original error: ${errText(e)}`, 'ERROR');
  }
}

let lastUserChange = 0;

function setTarget(v, push) {
  if (push) lastUserChange = Date.now();
  const lo = parseFloat($('slider').min) || 1, hi = parseFloat($('slider').max) || 12;
  target = Math.min(hi, Math.max(lo, Math.round(v * 2) / 2));
  $('slider').value = target;
  $('target').textContent = fmt1(target);
  if (push) {
    clearTimeout(sendTimer);
    sendTimer = setTimeout(() => send(CP.speed(target)).catch((e) => reportError(e)), 250);
  }
}

let userDisconnect = false, connecting = false;

function onDisconnected() {
  const lived = connectedAt ? Math.round((Date.now() - connectedAt) / 1000) : null;
  const silent = lastDataAt ? Math.round((Date.now() - lastDataAt) / 1000) : null;
  clearInterval(flushTimer);
  flush();
  cpChar = null;
  if (connecting) {
    diag('the treadmill disconnected during connection setup', 'WARN');
    return;
  }
  setConnected(false);
  const detail = lived === null ? '' : ` (after ${lived} s, last data ${silent === null ? '-' : `${silent} s ago`}, ${lastSpeed === null ? '-' : fmt1(lastSpeed)} km/h)`;
  if (userDisconnect) log(`Disconnected${detail}`);
  else log(`[CONNECTION-LOST] The connection dropped${detail}. Check that the treadmill is on, then press Connect.`, 'ERROR');
  userDisconnect = false;
  connectedAt = lastDataAt = 0;
}

function onControl(ev) {
  const v = ev.target.value;
  if (v.byteLength < 3 || v.getUint8(0) !== 0x80) return;
  const r = controlText(v.getUint8(1), v.getUint8(2));
  log(r.text, r.ok ? 'INFO' : 'ERROR');
}

function onMachineStatus(ev) {
  log(machineStatusText(ev.target.value));
}

async function openGatt() {
  server = await step('gatt.connect', () => device.gatt.connect());
  const svc = await step('treadmill service', () => server.getPrimaryService(FTMS.service));
  const data = await step('data characteristic', () => svc.getCharacteristic(FTMS.data));
  data.addEventListener('characteristicvaluechanged', onData);
  await step('data notifications', () => data.startNotifications());
  cpChar = await step('control point', () => svc.getCharacteristic(FTMS.control));
  cpChar.addEventListener('characteristicvaluechanged', onControl);
  await step('control notifications', () => cpChar.startNotifications());
  await step('request control', () => send(CP.requestControl()));
  try {
    const rng = await svc.getCharacteristic(FTMS.speedRange);
    const v = await rng.readValue();
    $('slider').min = v.getUint16(0, true) / 100;
    $('slider').max = v.getUint16(2, true) / 100;
    $('slider').step = v.getUint16(4, true) / 100;
    buildScale();
    diag(`speed range: ${$('slider').min}-${$('slider').max} km/h, step ${$('slider').step}`);
  } catch (e) { log(`Cannot read the speed range, keeping 1-12 km/h: ${e.message}`, 'WARN'); }
  try {
    const status = await svc.getCharacteristic(FTMS.status);
    status.addEventListener('characteristicvaluechanged', onMachineStatus);
    await status.startNotifications();
  } catch (e) { diag(`status notifications unavailable: ${errText(e)}`, 'WARN'); }
  last.dist = last.time = last.kcal = null;
  clearInterval(flushTimer);
  flushTimer = setInterval(flush, 10000);
  connectedAt = Date.now();
  lastDataAt = 0;
  lastSpeed = null;
  stallLogged = false;
  setConnected(true);
  log(`Connected: ${device.name}`);
}

async function connect() {
  $('connect').disabled = true;
  try {
    const available = navigator.bluetooth.getAvailability ? await navigator.bluetooth.getAvailability() : true;
    if (!available) throw Object.assign(new Error('Bluetooth adapter not available.'), { name: 'NotFoundError' });
    log('Device chooser opened');
    device = await step('device selection', () => navigator.bluetooth.requestDevice({ filters: [{ services: [FTMS.service] }] }));
    log(`Selected: ${device.name}, connecting`);
    device.addEventListener('gattserverdisconnected', onDisconnected);
    await openWithRetry();
  } catch (e) {
    setConnected(false);
    throw e;
  }
}

const CONNECT_TRIES = 5;

async function openWithRetry() {
  $('connect').disabled = true;
  connecting = true;
  try {
    for (let i = 1; ; i++) {
      try {
        await openGatt();
        if (i > 1) log(`Attempt ${i} succeeded`);
        return;
      } catch (e) {
        if (device.gatt.connected) device.gatt.disconnect();
        if (i >= CONNECT_TRIES) {
          setConnected(false);
          throw e;
        }
        log(`Attempt ${i}/${CONNECT_TRIES} failed [${explainError(e).code}] at step "${e.step || '-'}", retrying`, 'WARN');
        $('state').textContent = `Reconnecting ${i + 1}/${CONNECT_TRIES}`;
        await new Promise((r) => setTimeout(r, 600 * i));
      }
    }
  } finally {
    connecting = false;
  }
}

async function diagStatus() {
  const available = navigator.bluetooth && navigator.bluetooth.getAvailability ? await navigator.bluetooth.getAvailability() : null;
  diag(`status: bt=${!!navigator.bluetooth} available=${available} device=${device ? device.name : '-'} gatt=${!!(device && device.gatt.connected)} visibility=${document.visibilityState} ua=${navigator.userAgent}`);
}

async function diagInfo() {
  if (!device || !device.gatt.connected) { diag('info: not connected'); return; }
  const svc = await device.gatt.getPrimaryService(FTMS.service);
  for (const c of await svc.getCharacteristics()) {
    let value = '';
    if (c.properties.read) {
      try {
        const v = await c.readValue();
        value = Array.from(new Uint8Array(v.buffer), (x) => x.toString(16).padStart(2, '0')).join(' ');
      } catch (e) { value = errText(e); }
    }
    diag(`info: ${c.uuid} ${value}`);
  }
}

const DIAG_ACTIONS = {
  status: diagStatus,
  info: diagInfo,
  connect: async () => {
    if (!device && navigator.bluetooth.getDevices) {
      device = (await navigator.bluetooth.getDevices())[0] || null;
      if (device) device.addEventListener('gattserverdisconnected', onDisconnected);
    }
    if (!device) { diag('connect: no device selected, press the Connect button'); return; }
    if (device.gatt.connected) device.gatt.disconnect();
    await openWithRetry();
  },
  disconnect: async () => { if (device && device.gatt.connected) device.gatt.disconnect(); },
  stop: async () => send(CP.stop()),
  pause: async () => send(CP.pause()),
  reload: async () => { await diagFlush(); location.reload(); },
};

async function diagPoll() {
  try {
    const r = await fetch('/api/diag/cmd', { cache: 'no-store' });
    const c = r.ok ? await r.json() : {};
    if (c.cmd && DIAG_ACTIONS[c.cmd]) {
      diag(`command: ${c.cmd}`);
      await DIAG_ACTIONS[c.cmd]();
      diag(`command done: ${c.cmd}`);
    }
  } catch (e) { diag(`command failed: ${errText(e)}`); }
  setTimeout(diagPoll, 2000);
}

function reportError(e) {
  const x = explainError(e);
  log(`[${x.code}] ${x.text}${e && e.step ? ` (step: ${e.step})` : ''}`, 'ERROR');
  diag(`original error: ${errText(e)}`, 'ERROR');
}
const act = (fn) => () => fn().catch(reportError);
$('connect').onclick = act(connect);
$('disconnect').onclick = () => {
  if (!device || !device.gatt.connected) return;
  userDisconnect = true;
  device.gatt.disconnect();
};
$('start').onclick = act(async () => {
  const lo = parseFloat($('slider').min) || 1;
  setTarget(lo, true);
  clearTimeout(sendTimer);
  await send(CP.start());
  setTimeout(() => send(CP.speed(lo)).catch(() => {}), 600);
});
$('pause').onclick = act(() => send(CP.pause()));
$('stop').onclick = act(() => send(CP.stop()));
$('slower').onclick = () => setTarget(target - 0.5, true);
$('faster').onclick = () => setTarget(target + 0.5, true);
$('slider').oninput = (e) => setTarget(parseFloat(e.target.value), true);
window.addEventListener('resize', drawChart);
window.addEventListener('pagehide', flush);
async function loadProfiles() {
  try {
    const r = await fetch('/api/profiles', { cache: 'no-store' });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    for (const p of await r.json()) PROFILE_NAMES[p.id] = p.name;
  } catch (e) {
    log(`[PROFILE-LOAD] Cannot load the profiles: ${e.message}`, 'ERROR');
    return;
  }
  const head = $('daily').querySelector('thead tr');
  for (const [id, name] of Object.entries(PROFILE_NAMES)) {
    const b = document.createElement('button');
    b.className = 'profile';
    b.dataset.profile = id;
    b.textContent = name;
    b.onclick = () => selectProfile(id);
    $('profiles').appendChild(b);
    const th = document.createElement('th');
    th.textContent = name;
    head.appendChild(th);
  }
  let saved = null;
  try { saved = localStorage.getItem('profile'); } catch (e) {}
  selectProfile(PROFILE_NAMES[saved] ? saved : Object.keys(PROFILE_NAMES)[0]);
  refreshSummary();
  setInterval(refreshSummary, 30000);
}
loadProfiles();
buildScale();

if (!navigator.bluetooth) {
  $('state').textContent = 'Web Bluetooth unavailable';
  $('connect').disabled = true;
  const x = explainError(null, { noBluetooth: true });
  log(`[${x.code}] ${x.text}`, 'ERROR');
}
setTarget(target, false);
drawChart();
diag(`page loaded: profile=${profile}, bt=${!!navigator.bluetooth}`);
if (new URLSearchParams(location.search).has('diag')) {
  log('Diagnostic mode');
  diagStatus();
  diagPoll();
}
