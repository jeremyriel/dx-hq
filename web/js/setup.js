// First-run setup wizard: welcome → location → radio & controls → antenna & operator → audio → AI → done.
// Every step can be skipped and changed later in SYSTEM. Nothing is downloaded without a button press.
import { $, $$, api, bus, fmt, post, state, toast } from './core.js';
import { maiden } from './geo.js';
import { aiSetupPanel } from './aisetup.js';
import { antennaForm, operatorForm, radioForm, saveProfile } from './profile.js';
import { themePicker } from './themes.js';
import { osTips } from './system.js';

const STEPS = ['WELCOME', 'LOCATION', 'RADIO', 'ANTENNA', 'AUDIO', 'AI', 'READY'];
let step = 0, cfg = null, getters = {}, meterFn = null;

export async function openSetup() {
  cfg = await api('/config');
  let el = $('#setup');
  if (!el) {
    el = document.createElement('div');
    el.id = 'setup';
    document.body.appendChild(el);
  }
  el.innerHTML = `<div class="su-box panel">
      <div class="su-head"><svg viewBox="0 0 64 64" class="su-mark"><circle cx="32" cy="32" r="28" style="fill:none;stroke:var(--grn);stroke-width:2.5"/>
        <circle cx="32" cy="32" r="18" style="fill:none;stroke:var(--grn);stroke-width:1.2;opacity:.55"/>
        <g class="sweep"><path d="M32 32 L32 4 A28 28 0 0 1 56.2 18 Z" style="fill:var(--grn);opacity:.28"/><line x1="32" y1="32" x2="56.2" y2="18" style="stroke:var(--grn);stroke-width:2.5"/></g></svg>
        <div><div class="su-title">DX-HQ // FIRST-TIME SETUP</div><div class="su-steps">${STEPS.map((s, i) => `<span data-s="${i}">${i + 1} ${s}</span>`).join('')}</div></div>
        <button class="su-x" id="su-close" title="close (you can run setup again from SYSTEM)">✕</button></div>
      <div id="su-body" class="su-body"></div>
      <div class="su-foot"><button id="su-back">◀ BACK</button><span class="grow"></span><button id="su-skip">SKIP STEP</button><button id="su-next" class="warn">NEXT ▶</button></div>
    </div>`;
  el.classList.add('open');
  $('#su-close').onclick = close;
  $('#su-back').onclick = () => go(step - 1);
  $('#su-skip').onclick = () => go(step + 1);
  $('#su-next').onclick = next;
  go(0);
}

function close() { $('#setup')?.classList.remove('open'); meterFn = null; }

async function next() {
  try {
    if (step === 1) await saveLocation();
    if (step === 2 && getters.radio) await saveProfile(getters.radio);
    if (step === 3) await saveProfile(getters.op, getters.ant);
    if (step === STEPS.length - 1) {
      await post('/config', { setup: { done: true } });
      toast('Setup complete. Good hunting!', 'ok');
      close();
      setTimeout(() => location.reload(), 400);
      return;
    }
  } catch (e) { return toast(e.message, 'err'); }
  go(step + 1);
}

async function go(n) {
  step = Math.max(0, Math.min(STEPS.length - 1, n));
  meterFn = null;
  $$('#setup .su-steps span').forEach(s => s.classList.toggle('on', +s.dataset.s === step));
  $$('#setup .su-steps span').forEach(s => s.classList.toggle('done', +s.dataset.s < step));
  $('#su-back').disabled = step === 0;
  $('#su-skip').classList.toggle('hidden', step === 0 || step === STEPS.length - 1);
  $('#su-next').textContent = step === STEPS.length - 1 ? 'START LISTENING ▶' : step === 0 ? 'SET UP MY STATION ▶' : 'SAVE & NEXT ▶';
  const b = $('#su-body');
  cfg = await api('/config');
  b.innerHTML = '';
  await [welcome, location_, radio, antenna, audio, ai, ready][step](b);
}

// ------------------------------------------------------------------ steps
function welcome(b) {
  b.innerHTML = `
    <h2 class="g">Welcome, listener.</h2>
    <p>DX-HQ is a listening post for <b>shortwave</b> and <b>medium-wave (AM)</b> radio. Connect your receiver's audio to this
      computer and DX-HQ cleans it up, helps you <b>identify</b> what you hear, <b>logs</b> it with the conditions at that moment,
      draws it on a <b>map</b>, and tells you <b>what to try next</b>: which stations are likely now, and which control on your radio to turn.</p>
    <p>This setup takes about three minutes:</p>
    <ol class="su-list"><li><b>Location</b>: distances, bearings, day/night and propagation are all worked out from your home.</li>
      <li><b>Radio</b>: tell DX-HQ which controls your receiver has; the coach only suggests those.</li>
      <li><b>Antenna &amp; you</b>: saved with every log entry.</li>
      <li><b>Audio</b>: pick the input your radio is plugged into.</li>
      <li><b>AI</b>: optional local models for speech-to-text and plain-English briefings, sized for this computer.</li></ol>
    <p class="dim">Everything stays on this computer. You can change any of it later in SYSTEM.</p>
    <div class="alert" style="margin-top:10px">Just looking around first? <button id="su-demo">OPEN THE DEMO STATION</button>
      <span class="tiny dim">A separate window with a made-up station in Chicago: full logbook, map traces and missions. Your own data is not touched.</span></div>
    <h4 style="margin-top:14px">PICK A LOOK (change any time in SYSTEM)</h4><div id="su-theme" class="themegrid"></div>`;
  themePicker($('#su-theme'));
  $('#su-demo').onclick = async () => {
    try { const r = await post('/demo/launch'); toast(r.message || 'Opening the demo station…', 'ok'); } catch (e) { toast(e.message, 'err'); }
  };
}

function location_(b) {
  const h = cfg.home;
  b.innerHTML = `
    <h2>Where do you listen from?</h2>
    <p class="dim">Your home location stays on this computer. It is used for distances, bearings, sunrise/sunset, greyline and the propagation model.
      A city-level position is plenty.</p>
    <div class="row" style="margin-top:8px"><input id="su-q" class="grow" placeholder="search a city or address (OpenStreetMap)"><button id="su-search">SEARCH</button><button id="su-geo">USE THIS DEVICE'S LOCATION</button></div>
    <div id="su-res" class="small" style="margin-top:4px"></div>
    <div class="row" style="margin-top:8px"><div class="field"><label>LATITUDE</label><input id="su-lat" type="number" step="0.0001" value="${h.set ? h.lat : ''}"></div>
      <div class="field"><label>LONGITUDE</label><input id="su-lon" type="number" step="0.0001" value="${h.set ? h.lon : ''}"></div>
      <div class="field grow"><label>LABEL</label><input id="su-label" value="${fmt.esc(h.set ? h.label : '')}" placeholder="e.g. Home, Cabin, Club station"></div>
      <div class="field"><label>GRID</label><b id="su-grid" class="c" style="padding:6px 0">${h.set ? maiden(h.lat, h.lon) : '--'}</b></div></div>`;
  const upd = () => { const la = +$('#su-lat').value, lo = +$('#su-lon').value; $('#su-grid').textContent = ($('#su-lat').value && $('#su-lon').value) ? maiden(la, lo) : '--'; };
  ['#su-lat', '#su-lon'].forEach(s => $(s).oninput = upd);
  const set = (la, lo, lab) => { $('#su-lat').value = (+la).toFixed(4); $('#su-lon').value = (+lo).toFixed(4); if (lab) $('#su-label').value = lab; upd(); };
  const search = async () => {
    const q = $('#su-q').value.trim(); if (!q) return;
    $('#su-res').innerHTML = '<span class="dim">Searching…</span>';
    try {
      const r = await api('/geocode?q=' + encodeURIComponent(q));
      $('#su-res').innerHTML = r.map((x, i) => `<div class="tip-card" style="cursor:pointer;padding:4px 6px" data-i="${i}">${fmt.esc(x.name)}</div>`).join('') || 'No results';
      $$('#su-res [data-i]').forEach(el => el.onclick = () => { const x = r[+el.dataset.i]; set(x.lat, x.lon, x.name.split(',').slice(0, 2).join(',')); $('#su-res').innerHTML = ''; });
    } catch (e) { $('#su-res').textContent = e.message; }
  };
  $('#su-search').onclick = search;
  $('#su-q').onkeydown = e => { if (e.key === 'Enter') search(); };
  $('#su-geo').onclick = () => navigator.geolocation.getCurrentPosition(p => set(p.coords.latitude, p.coords.longitude, 'Home'), e => toast(e.message, 'err'));
}
async function saveLocation() {
  if (!$('#su-lat').value || !$('#su-lon').value) return;
  const lat = +$('#su-lat').value, lon = +$('#su-lon').value;
  if (!(lat >= -90 && lat <= 90 && lon >= -180 && lon <= 180)) throw new Error('Invalid coordinates');
  await post('/config', { home: { lat, lon, label: $('#su-label').value || 'Home', set: true } });
  state.home = [lat, lon];
  bus.emit('home-changed');
}

async function radio(b) {
  b.innerHTML = `<h2>Your radio</h2>
    <p class="dim">Pick the template closest to your receiver, type its model, then tick what it really has. <b>COACH MAY SUGGEST</b> controls are the
      ones you are happy to adjust during a session; untick any you never touch (they are still saved with your logs).</p><div id="su-radio"></div>`;
  getters.radio = await radioForm($('#su-radio'), cfg);
}

async function antenna(b) {
  b.innerHTML = `<h2>Antenna &amp; operator</h2><div id="su-ant"></div><h3 style="margin-top:14px">YOU</h3><div id="su-op"></div>`;
  getters.ant = await antennaForm($('#su-ant'), cfg);
  getters.op = operatorForm($('#su-op'), cfg);
}

async function audio(b) {
  const d = await api('/audio/devices');
  b.innerHTML = `<h2>Connect the audio</h2>
    <div class="su-hook"><div><b>RADIO</b><span>line out / headphone jack</span></div><i>→ 3.5 mm cable →</i>
      <div><b>COMPUTER</b><span>line-in, mic jack or a USB audio adapter</span></div><i>→</i><div><b>DX-HQ</b><span>input below</span></div></div>
    <p class="dim tiny">Using the headphone jack? Start with the radio's volume low. An SDR? Route its audio here with a virtual audio cable (VB-CABLE on Windows, BlackHole on macOS).</p>
    <div class="row wrap" style="margin-top:8px"><div class="field grow"><label>INPUT DEVICE</label><select id="su-in">${d.inputs.map(x =>
      `<option value="${x.id}" ${x.id === d.selected_input || (d.selected_input == null && x.default) ? 'selected' : ''}>${fmt.esc(x.name)}</option>`).join('')}</select></div>
      <button id="su-listen" class="warn">USE THIS INPUT</button><button id="su-sim">USE THE SIMULATOR FOR NOW</button></div>
    <div class="su-meter" style="margin-top:10px"><div class="bar"><i id="su-lvl" style="width:0"></i></div><span id="su-lvlt" class="small dim">no audio yet</span></div>
    <p class="tiny dim">Aim for peaks around −10 dBFS while a station plays. DX-HQ's speakers stay OFF unless you switch MONITOR on in the top bar.</p>
    ${osTips()}`;
  $('#su-listen').onclick = async () => {
    const r = await post('/audio/start', { source: 'device', input_device: +$('#su-in').value });
    toast(r.ok ? 'Listening on ' + $('#su-in').selectedOptions[0].text : 'Could not open it: ' + r.error, r.ok ? 'ok' : 'err');
  };
  $('#su-sim').onclick = async () => { await post('/audio/start', { source: 'sim' }); toast('Simulator running (silent unless MONITOR is on)'); };
  meterFn = m => {
    const db = (m.metrics || {}).rms_db;
    if (db == null || !$('#su-lvl')) return;
    $('#su-lvl').style.width = Math.max(0, Math.min(100, (db + 70) / 70 * 100)) + '%';
    $('#su-lvlt').textContent = `${db.toFixed(0)} dBFS · ${db > -6 ? 'too hot: lower the level' : db < -55 ? 'very quiet: raise the level' : 'good'}`;
  };
}
bus.on('meters', m => meterFn && meterFn(m));

async function ai(b) {
  b.innerHTML = `<h2>Local AI (optional)</h2>
    <p class="dim">DX-HQ works without any AI. With it, recordings get transcripts and language ID, the filter rack gets a neural denoiser, and the
      onboard assistant can write briefings in plain English. DX-HQ looked at this computer and recommends a tier; press <b>GET</b> on the
      models you want (each shows its source and size first). You can come back to this in SYSTEM → AI SETUP.</p><div id="su-ai"></div>`;
  aiSetupPanel($('#su-ai'), { demo: !!cfg.demo });
}

function ready(b) {
  b.innerHTML = `<h2 class="g">Ready.</h2>
    <p>A quick tour of the tabs (number keys 1–9 jump between them):</p>
    <table class="su-tour">
      <tr><td class="a">1 RECEIVE</td><td>Live spectrum and waterfalls, the filter rack, your radio's controls and the COACH. ⌖ IDENTIFY names what you hear, ● REC records, ✎ LOG IT logs it.</td></tr>
      <tr><td class="a">2 LOG</td><td>Your logbook with SINPO, recordings, transcripts and a full snapshot of conditions for each entry.</td></tr>
      <tr><td class="a">3 MAP</td><td>Great-circle traces to every station you've heard, greyline, ionosondes and the aurora oval.</td></tr>
      <tr><td class="a">4 SKYWATCH</td><td>Space weather: the live Sun, flares, Kp, solar wind and band conditions.</td></tr>
      <tr><td class="a">5 LAB</td><td>Ray traces, 24-hour band heatmaps and path forecasts: why a path is open or closed.</td></tr>
      <tr><td class="a">6 DATABASE</td><td>Every scheduled broadcast, ranked by your chance of hearing it now or in the next hours.</td></tr>
      <tr><td class="a">7 MISSIONS</td><td>Tonight's targets, stations to re-check and your wishlist.</td></tr>
      <tr><td class="a">8 RADIO</td><td>Presets, antenna profiles and which settings worked best per band.</td></tr>
      <tr><td class="a">9 SYSTEM</td><td>Everything you just set up, plus themes, audio devices and AI.</td></tr></table>
    <p class="dim">Hover any control for 4 seconds for an explanation; the ? button opens the glossary.</p>`;
}
