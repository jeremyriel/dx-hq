import { $, $$, api, applyTheme, audioSink, bus, connectWS, fmt, initTooltips, modal, post, setTips, state, toast, wsSend } from './core.js';
import { aboutHTML, VERSION } from './about.js';
import * as receive from './receive.js';
import * as logbook from './log.js';
import * as tmap from './map.js';
import * as sky from './skywatch.js';
import * as lab from './lab.js';
import * as db from './database.js';
import * as missions from './missions.js';
import * as radio from './radio.js';
import * as system from './system.js';

const TABS = { receive, log: logbook, map: tmap, sky, lab, db, missions, radio, system };
const inited = new Set();

function showTab(name) {
  $$('#tabs button').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  $$('.tab').forEach(t => t.classList.toggle('active', t.id === 't-' + name));
  const mod = TABS[name];
  if (!inited.has(name)) { inited.add(name); mod.init?.(); }
  mod.onShow?.();
  localStorage.setItem('dx.tab', name);
  bus.emit('tab', name);
}
export function gotoTab(name) { showTab(name); }
bus.on('goto', showTab);

// ---------------------------------------------------------------- clocks & topbar
function tickClocks() {
  const d = new Date();
  $('#clk-utc').textContent = d.toISOString().slice(11, 19);
  $('#clk-loc').textContent = d.toTimeString().slice(0, 8);
}
function updateTop() {
  const s = state.space || {};
  $('#st-sfi').textContent = fmt.n(s.sfi, 0);
  const kp = s.kp;
  const kel = $('#st-kp');
  kel.textContent = fmt.n(kp, 1);
  kel.className = kp >= 5 ? 'r' : kp >= 4 ? 'a' : 'g';
  const x = $('#st-xray');
  x.textContent = s.xray_class || '--';
  x.className = s.xray_class && 'MX'.includes(s.xray_class[0]) ? 'r' : 'a';
}
bus.on('space', updateTop);
bus.on('meters', m => {
  const sqi = m.heard?.sqi ?? m.metrics?.sqi;
  const el = $('#st-sqi');
  el.textContent = fmt.n(sqi, 0);
  el.className = sqi >= 55 ? 'g' : sqi >= 30 ? 'a' : 'r';
});
async function refreshSun() {
  try {
    const s = await api('/sun');
    $('#st-sun').textContent = s.elevation + '°';
    state.sun = s;
    $('#sb-home').textContent = `HOME ${s.home[0].toFixed(2)}, ${s.home[1].toFixed(2)}  ${s.grid}`;
  } catch (_) {}
}

// ---------------------------------------------------------------- browser audio (WebAudio)
let actx, nextT = 0, listening = false;
function startListen() {
  actx ||= new AudioContext({ sampleRate: 48000 });
  actx.resume();
  nextT = 0;
  audioSink.onPacket = buf => {
    const i16 = new Int16Array(buf);
    const ab = actx.createBuffer(1, i16.length, 16000);
    const ch = ab.getChannelData(0);
    for (let i = 0; i < i16.length; i++) ch[i] = i16[i] / 32768;
    const src = actx.createBufferSource();
    src.buffer = ab; src.connect(actx.destination);
    const now = actx.currentTime;
    if (nextT < now + 0.05 || nextT > now + 1.0) nextT = now + 0.25;   // (re)prime jitter buffer
    src.start(nextT); nextT += ab.duration;
  };
  wsSend({ listen: true });
}
function stopListen() { audioSink.onPacket = null; wsSend({ listen: false }); }

// ---------------------------------------------------------------- boot sequence
// In the standalone app window (no address bar), size the window to 90% of the screen, centred, once per
// session. Chrome ignores --window-size when it's already running, so the page does it itself.
function fitAppWindow() {
  if (window.locationbar?.visible !== false || sessionStorage.getItem('dx.sized')) return;
  sessionStorage.setItem('dx.sized', '1');
  const s = window.screen;
  const W = s.availWidth, H = s.availHeight, w = Math.round(W * 0.9), h = Math.round(H * 0.9);
  if (Math.abs(window.outerWidth - w) < 20 && Math.abs(window.outerHeight - h) < 20) return;
  try {
    window.resizeTo(w, h);
    window.moveTo((s.availLeft || 0) + Math.round((W - w) / 2), (s.availTop || 0) + Math.round((H - h) / 2));
  } catch (_) { /* not allowed in a normal tab - fine */ }
}

function boot() {
  if (!state.config?.ui?.boot_sequence || sessionStorage.getItem('dx.booted') || location.search.includes('noboot')) return;
  sessionStorage.setItem('dx.booted', '1');
  const el = $('#boot');
  el.classList.remove('hidden');
  const op = state.config?.operator || {};
  const lines = [`DX-HQ v${VERSION} // DX HEADQUARTERS — SW/MW RECEPTION OPERATIONS`, '  (c) 2026 Jeremy Riel · MIT License', '', '> POWER-ON SELF TEST ............ OK',
    `> RECEIVER: ${(state.config?.radio?.model || 'NOT SET (SYSTEM → RADIO)').toUpperCase().slice(0, 34)}`,
    '> DSP CHAIN 48 kHz / 11 MODULES ... OK', '> IONOSPHERIC MODEL ............. ONLINE', '> SPACE WEATHER UPLINK (NOAA SWPC)  LINKED',
    '> IONOSONDE NETWORK (GIRO/KC2G) .. LINKED', '> STATION DATABASE (EiBi / FCC) .. LOADED', '> MAP DISPLAY .................... READY',
    '', `  ALL SYSTEMS NOMINAL. GOOD HUNTING, ${(op.callsign || op.name || 'OPERATOR').toUpperCase()}.`];
  let i = 0;
  el.innerHTML = '<button class="skip">SKIP</button>';
  const pre = document.createElement('div'); el.appendChild(pre);
  const done = () => { el.classList.add('hidden'); clearInterval(t); };
  el.querySelector('.skip').onclick = done;
  const t = setInterval(() => { pre.textContent += (lines[i++] ?? '') + '\n'; if (i > lines.length + 4) done(); }, 170);
}

// ---------------------------------------------------------------- init
async function init() {
  const [tips, gloss, cfg] = await Promise.all([
    fetch('/static/js/help/tooltips.json').then(r => r.json()),
    fetch('/static/js/help/glossary.json').then(r => r.json()),
    api('/config'),
  ]);
  state.config = cfg;
  state.home = [cfg.home.lat, cfg.home.lon];
  applyTheme(cfg.ui?.theme || localStorage.getItem('dx.theme') || 'classic', false);
  localStorage.setItem('dx.theme', document.documentElement.dataset.theme);
  if (cfg.demo) { $('#demo-badge').classList.remove('hidden'); document.title = 'DX-HQ // DEMO STATION'; }
  initTooltips(tips, gloss);
  setTips(localStorage.getItem('dx.tips') !== '0');
  // decorative CSS animation (glows, logo sweep, pulses) is off by default: on RECEIVE it cost ~20% of a CPU core the
  // audio engine needs on a busy PC. The MAP / PROPAGATION LAB animations only run while their tab is on screen, so
  // they stay on unless you tick SYSTEM → REDUCED MOTION yourself ('still').
  const rm = localStorage.getItem('dx.reduced');
  if (rm !== '0') document.body.classList.add('reduced');
  if (rm === '1') document.body.classList.add('still');
  fitAppWindow();
  boot();

  $('#btn-tips').onclick = () => setTips(!state.tipsOn);
  $('#about-body').innerHTML = aboutHTML();
  $('#btn-about').onclick = () => modal('ABOUT // DX-HQ', aboutHTML());
  $$('#tabs button').forEach(b => b.onclick = () => showTab(b.dataset.tab));
  document.addEventListener('keydown', e => {
    if (e.target.matches('input, textarea, select')) return;
    if (e.code === 'Space' || e.key === 'r' || e.key === 'R') { e.preventDefault(); bus.emit('toggle-raw'); }
    if (/^[1-9]$/.test(e.key) && !e.ctrlKey && !e.altKey) showTab(Object.keys(TABS)[+e.key - 1]);
    if (e.key === 'Escape') { $('#modal').classList.remove('open'); $('#glossary').classList.remove('open'); }
  });
  $('#modal-x').onclick = () => $('#modal').classList.remove('open');

  // speakers / browser audio
  const mon = $('#btn-monitor');
  const setMon = on => mon.querySelector('.lamp').className = 'lamp' + (on ? ' on' : '');
  setMon(cfg.audio.output_enabled);
  mon.onclick = async () => {
    const on = !mon.querySelector('.lamp').classList.contains('on');
    const r = await post('/audio/output', { on });
    setMon(r.on);
    toast(r.on ? 'PC speakers ON' : 'PC speakers OFF');
  };
  const lis = $('#btn-listen');
  lis.onclick = () => {
    listening = !listening;
    lis.querySelector('.lamp').className = 'lamp' + (listening ? ' on' : '');
    listening ? startListen() : stopListen();
  };
  bus.on('ws-open', () => { if (listening) wsSend({ listen: true }); });

  connectWS();
  bus.on('hello', m => { $('#sb-ver').textContent = 'v' + m.version; });
  api('/ai/status').then(s => { state.ollama = s.ok; }).catch(() => {});
  api('/codes').then(c => state.codes = c).catch(() => {});
  setInterval(tickClocks, 250); tickClocks();
  refreshSun(); setInterval(refreshSun, 60000);
  bus.on('home-changed', refreshSun);
  ticker();
  const fromHash = location.hash.slice(1);
  showTab(TABS[fromHash] ? fromHash : (localStorage.getItem('dx.tab') || 'receive'));
  window.addEventListener('hashchange', () => { const h = location.hash.slice(1); if (TABS[h]) showTab(h); });
  // first run: guided setup (location, radio + controls, antenna, audio, AI)
  if (!cfg.setup?.done && !cfg.demo && !location.search.includes('nosetup')) import('./setup.js').then(m => m.openSetup());
}

async function ticker() {
  const upd = async () => {
    try {
      const s = await api('/space');
      const sm = s.summary;
      const al = (s.alerts || []).slice(0, 3).map(a => a.headline).filter(Boolean);
      $('#ticker-text').textContent = [`SFI ${fmt.n(sm.sfi, 0)}`, `SSN~${fmt.n(sm.ssn, 0)}`, `Kp ${fmt.n(sm.kp, 1)}`, `A ${fmt.n(sm.a_index, 0)}`,
        `X-RAY ${sm.xray_class}`, `SOLAR WIND ${fmt.n(sm.wind_speed, 0)} km/s`, `Bz ${fmt.n(sm.bz, 1)} nT`, `QRN RISK ${sm.qrn_risk || '--'}`,
        ...al].join('   ///   ');
      state.space = { ...state.space, ...sm };
      updateTop();
    } catch (_) {}
  };
  upd(); setInterval(upd, 120000);
}

init().catch(e => { console.error(e); toast('Startup error: ' + e.message, 'err'); });
