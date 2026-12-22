import { $, $$, api, bus, fmt, post, state, toast } from './core.js';
import { maiden } from './geo.js';
import { aiSetupPanel } from './aisetup.js';
import { antennaForm, operatorForm, radioForm, saveProfile } from './profile.js';
import { themePicker } from './themes.js';

let getOp = null, getAnt = null, getRadio = null;
async function profileCards() {
  const c = state.config || await api('/config');
  getOp = operatorForm($('#sys-op'), c);
  getAnt = await antennaForm($('#sys-ant'), c);
  getRadio = await radioForm($('#sys-radio-form'), c);
  themePicker($('#sys-theme'));
  aiSetupPanel($('#sys-ai'), { demo: !!c.demo });
}

const SIM = { level_db: [-40, -3, 1, 'program level dB'], hiss_db: [-70, -15, 1, 'hiss dB'], hum_db: [-90, -15, 1, 'hum dB'],
  het_hz: [0, 5000, 10, 'whistle Hz (0=off)'], het_db: [-60, -10, 1, 'whistle dB'], impulses: [0, 20, 0.5, 'clicks/s'], fade_db: [0, 25, 1, 'fading dB'] };

export function init() {
  $('#h-search').onclick = geocode;
  $('#h-q').addEventListener('keydown', e => { if (e.key === 'Enter') geocode(); });
  $('#h-geo').onclick = () => navigator.geolocation.getCurrentPosition(p => { setHome(p.coords.latitude, p.coords.longitude); }, e => toast(e.message, 'err'));
  $('#h-save').onclick = saveHome;
  ['#h-lat', '#h-lon'].forEach(s => $(s).oninput = () => { $('#h-grid').textContent = maiden(+$('#h-lat').value || 0, +$('#h-lon').value || 0); });
  $('#a-start').onclick = () => start('device');
  $('#a-sim').onclick = () => start('sim');
  $('#a-stop').onclick = async () => { await post('/audio/stop'); msg('Audio stopped'); };
  $('#a-cal').onclick = async () => { msg('Measuring for 3 s… play the radio normally'); const r = await post('/audio/calibrate'); msg(`Median ${r.median_rms_db} dBFS, max ${r.max_rms_db} dBFS — <b class="a">${r.advice}</b>`); };
  $('#a-file').onchange = async e => {
    const f = e.target.files[0]; if (!f) return;
    const fd = new FormData(); fd.append('file', f);
    const r = await fetch('/api/audio/upload', { method: 'POST', body: fd }).then(x => x.json());
    msg(r.ok ? `Playing file ${fmt.esc(r.file)} as source` : 'Error: ' + r.error);
  };
  $('#hw-rescan').onclick = hw;
  $('#ai-save').onclick = saveAI;
  $('#ui-boot').onchange = e => post('/config', { ui: { boot_sequence: e.target.checked } });
  $('#ui-reduced').onchange = e => {
    document.body.classList.toggle('reduced', e.target.checked);
    document.body.classList.toggle('still', e.target.checked);      // ticked by you: map / lab animations stop too
    localStorage.setItem('dx.reduced', e.target.checked ? '1' : '0');
  };
  $('#ui-sound').onchange = e => localStorage.setItem('dx.sound', e.target.checked ? '1' : '0');
  $('#ui-sound').checked = localStorage.getItem('dx.sound') !== '0';
  $('#in-refresh').onclick = inputCard;
  $('#aim-refresh').onclick = aiModels;
  $('#op-save').onclick = async () => { await saveProfile(getOp, getAnt); toast('Operator & antenna saved', 'ok'); };
  $('#rd-save').onclick = async () => { await saveProfile(getRadio); toast('Radio saved: RECEIVE and the coach now use these controls', 'ok'); };
  $('#setup-again').onclick = () => import('./setup.js').then(m => m.openSetup());
}
export async function onShow() { await loadCfg(); devices(); hw(); simCtl(); inputCard(); aiModels(); profileCards(); }

// ---------------------------------------------------------------- radio input level & path
async function inputCard() {
  const r = await api('/audio/input_advice');
  const pk = r.raw_peak_dbfs;
  const verdict = pk == null ? '<span class="dim">no audio measured yet</span>'
    : pk > -3 ? '<b class="r">too hot</b>: peaks near full scale; AUTO-LEVEL lowers the gain, and lowering the Windows mic level gives more headroom'
    : pk < -40 ? '<b class="a">very quiet</b>: raise the Windows mic level for this device (AUTO-LEVEL adds up to +30 dB, but adds hiss)'
    : '<b class="g">good</b>';
  $('#incard').innerHTML = `
    <table>
      <tr><td class="dim">Device</td><td>${fmt.esc(r.current?.name || (r.source === 'device' ? 'unknown' : 'not using line-in (' + r.source + ')'))}</td></tr>
      <tr><td class="dim">Raw peaks (before gain)</td><td>${pk == null ? '--' : pk + ' dBFS'} · ${verdict}</td></tr>
      <tr><td class="dim">App input gain</td><td>${r.gain_db >= 0 ? '+' : ''}${r.gain_db} dB ${r.auto ? '<span class="g">(AUTO-LEVEL)</span>' : '(manual)'}</td></tr>
    </table>
    ${r.wasapi ? `<div class="row" style="margin-top:6px"><button id="in-wasapi" class="warn">SWITCH TO ${fmt.esc(r.wasapi.name.split('[')[1]?.replace(']', '') || 'WASAPI')}</button>
      <span class="tiny dim">Same USB device, newer Windows audio path: less resampling and latency than MME.</span></div>` : ''}
    ${osTips()}`;
  const b = $('#in-wasapi');
  if (b) b.onclick = async () => {
    const s = await post('/audio/start', { source: 'device', input_device: r.wasapi.id });
    toast(s.ok ? 'Switched to ' + r.wasapi.name : 'Could not open it: ' + s.error + ' (kept the old device)', s.ok ? 'ok' : 'err');
    if (!s.ok) await post('/audio/start', { source: 'device', input_device: r.current.id });
    inputCard(); devices();
  };
}

export function osTips() {
  const ua = navigator.userAgent;
  const os = /Mac/i.test(ua) ? 'mac' : /Linux/i.test(ua) && !/Android/i.test(ua) ? 'linux' : 'win';
  const common = `<li>Whine near 1 kHz or a buzz at the mains frequency (50 or 60 Hz and overtones) usually comes from USB power or a ground loop:
      DC / TONE CLEAN and HUM / BUZZ remove it; a ground-loop isolator on the audio cable stops it at the source.</li>`;
  const t = {
    win: ['Windows settings for a clean line-in', `
      <li>Settings → System → Sound → Input → your device → <b>Input volume</b> so peaks sit around −10 dBFS here.</li>
      <li>On the same page turn <b>Audio enhancements</b> OFF (noise suppression / AGC fights DX-HQ).</li>
      <li>Settings → Privacy &amp; security → Microphone: <b>Let desktop apps access your microphone</b> must be ON, or DX-HQ hears silence.</li>
      <li>Device properties → Advanced: <b>48000 Hz</b>. Turn any <b>Mic Boost</b> off when feeding a line-level signal.</li>`],
    mac: ['macOS settings for a clean line-in', `
      <li>System Settings → Sound → Input → your device → <b>Input volume</b> so peaks sit around −10 dBFS here.</li>
      <li>System Settings → Privacy &amp; Security → <b>Microphone</b>: allow <b>Terminal</b> (or the app you start DX-HQ from). macOS asks the first time; if you said no, DX-HQ hears silence.</li>
      <li>Audio MIDI Setup (Applications → Utilities) → your device → Format <b>48,000 Hz</b>.</li>
      <li>SDR on a Mac: route the SDR app's audio into DX-HQ with the free <b>BlackHole</b> virtual device.</li>`],
    linux: ['Linux settings for a clean line-in', `
      <li>pavucontrol / GNOME Sound → Input devices → set the device level so peaks sit around −10 dBFS; mute other inputs.</li>
      <li>Install PortAudio if no devices appear: <code>sudo apt install libportaudio2</code>, then restart DX-HQ.</li>
      <li>SDR: route audio with a PulseAudio/PipeWire "null sink" monitor as DX-HQ's input.</li>`],
  }[os];
  return `<details class="tiny" style="margin-top:6px"><summary class="c">${t[0]}</summary>
    <ol style="margin:4px 0 0 16px;line-height:1.5">${t[1]}${common}</ol></details>`;
}

// ---------------------------------------------------------------- local AI models
async function aiModels() {
  const r = await api('/ai/models');
  const n = r.neural;
  $('#aimodels').innerHTML = `
    <table>
      <tr><td class="dim">Speech detector</td><td>${r.vad.ok ? '<b class="g">ready</b>' : '<b class="r">unavailable</b> ' + fmt.esc(r.vad.error)} · ${fmt.esc(r.vad.name)}</td></tr>
      <tr><td class="dim">Neural NR</td><td>${n.loaded ? '<b class="g">loaded</b>' : n.present ? '<b class="a">downloaded</b> (loads when NEURAL NR is switched on)' : '<b class="dim">not downloaded</b>'}
        · ${fmt.esc(n.name)} · ${fmt.esc(n.license)} · ${(n.size / 1024).toFixed(0)} KB
        ${n.load_error || n.error ? `<div class="r tiny">${fmt.esc(n.load_error || n.error)}</div>` : ''}</td></tr>
      <tr><td class="dim">AI EAR</td><td>${r.ear.enabled ? '<b class="g">on</b>' : 'off'} · ${fmt.esc(r.ear.status)} <span class="tiny dim">(Whisper tiny, toggled in the RECEIVE rack)</span></td></tr>
    </table>
    <div class="row" style="margin-top:6px">${n.present ? '<button id="nn-del" class="danger">REMOVE MODEL</button>' : `<button id="nn-dl" class="warn" ${n.downloading ? 'disabled' : ''}>${n.downloading ? 'DOWNLOADING…' : 'DOWNLOAD NEURAL NR MODEL'}</button>`}</div>
    <div id="nn-confirm"></div>`;
  const dl = $('#nn-dl');
  if (dl) dl.onclick = () => {   // in-page confirmation (no blocking browser dialogs)
    $('#nn-confirm').innerHTML = `<div class="alert warn" style="margin-top:6px">Download <b>${fmt.esc(n.file)}</b> (${n.size.toLocaleString()} bytes, ${fmt.esc(n.license)} licence)
      from <b>${fmt.esc(n.source)}</b>?<br><span class="tiny">${fmt.esc(n.url)}</span><br>It is saved to data/models and runs only on this PC.
      <div class="row" style="margin-top:4px"><button id="nn-yes" class="warn">YES, DOWNLOAD</button><button id="nn-no">CANCEL</button></div></div>`;
    $('#nn-no').onclick = () => { $('#nn-confirm').innerHTML = ''; };
    $('#nn-yes').onclick = async () => {
      $('#nn-confirm').innerHTML = '<span class="dim">Downloading and checking the model…</span>';
      const s = await post('/ai/models/neural/download');
      toast(s.present ? 'Neural NR model ready' : 'Download failed: ' + s.error, s.present ? 'ok' : 'err');
      aiModels();
    };
  };
  const del = $('#nn-del');
  if (del) del.onclick = async () => { await api('/ai/models/neural', { method: 'DELETE' }); aiModels(); };
}

const msg = h => { $('#a-msg').innerHTML = h; };

async function loadCfg() {
  const c = await api('/config');
  state.config = c;
  $('#h-lat').value = c.home.lat; $('#h-lon').value = c.home.lon; $('#h-label').value = c.home.label || '';
  $('#h-grid').textContent = maiden(c.home.lat, c.home.lon);
  $('#ai-host').value = c.ai.ollama_host; $('#ai-wm').value = c.ai.whisper_model; $('#ai-wd').value = c.ai.whisper_device;
  $('#ui-boot').checked = c.ui.boot_sequence;
  $('#ui-reduced').checked = document.body.classList.contains('still');
  const st = await api('/ai/status');
  $('#ai-model').innerHTML = (st.models.length ? st.models : [c.ai.ollama_model]).map(m => `<option ${m === c.ai.ollama_model ? 'selected' : ''}>${m}</option>`).join('');
  $('#ai-msg').innerHTML = st.ok ? `<span class="g">● Ollama reachable</span> (${st.models.length} models)` :
    `<span class="r">● Ollama not reachable</span> — <a href="${st.install_url}" target="_blank">install Ollama</a> (free), start it, then get a model in AI SETUP above`;
  state.ollama = st.ok;
}

async function geocode() {
  const q = $('#h-q').value.trim(); if (!q) return;
  $('#h-results').innerHTML = '<span class="dim">Searching OpenStreetMap…</span>';
  try {
    const r = await api('/geocode?q=' + encodeURIComponent(q));
    $('#h-results').innerHTML = r.map((x, i) => `<div class="tip-card" style="cursor:pointer;padding:4px 6px" data-i="${i}">${fmt.esc(x.name)} <span class="dim">${x.lat.toFixed(3)}, ${x.lon.toFixed(3)}</span></div>`).join('') || 'No results';
    $$('#h-results [data-i]').forEach(el => el.onclick = () => { const x = r[+el.dataset.i]; setHome(x.lat, x.lon, x.name.split(',').slice(0, 2).join(',')); $('#h-results').innerHTML = ''; });
  } catch (e) { $('#h-results').textContent = e.message; }
}
function setHome(lat, lon, label) {
  $('#h-lat').value = (+lat).toFixed(4); $('#h-lon').value = (+lon).toFixed(4);
  if (label) $('#h-label').value = label;
  $('#h-grid').textContent = maiden(+lat, +lon);
}
async function saveHome() {
  const lat = +$('#h-lat').value, lon = +$('#h-lon').value;
  if (!(lat >= -90 && lat <= 90 && lon >= -180 && lon <= 180)) return toast('Invalid coordinates', 'err');
  await post('/config', { home: { lat, lon, label: $('#h-label').value, set: true } });
  state.home = [lat, lon];
  toast('Home location saved', 'ok');
  bus.emit('home-changed');
}

async function devices() {
  const d = await api('/audio/devices');
  const opt = (list, selId) => list.map(x => `<option value="${x.id}" ${x.id === selId || (selId == null && x.default) ? 'selected' : ''}>${fmt.esc(x.name)}${x.default ? ' (default)' : ''}</option>`).join('');
  $('#a-in').innerHTML = opt(d.inputs, d.selected_input);
  $('#a-out').innerHTML = opt(d.outputs, d.selected_output);
  msg(`Current source: <b class="c">${d.source}</b>${d.error ? ' · ' + d.error : ''}`);
}
async function start(source) {
  const body = { source };
  if (source === 'device') { body.input_device = +$('#a-in').value; body.output_device = +$('#a-out').value; }
  const r = await post('/audio/start', body);
  msg(r.ok ? `Running: <b class="g">${r.source}</b>` : `<span class="r">${fmt.esc(r.error)}</span>`);
  simCtl();
}

async function simCtl() {
  const p = await api('/audio/sim');
  $('#simctl').innerHTML = '<h4>SIMULATOR IMPAIRMENTS (teach yourself the filters)</h4>' +
    `<div class="row"><label style="width:150px">PROGRAM</label><select id="sim-prog"><option ${p.program === 'speech' ? 'selected' : ''}>speech</option><option ${p.program === 'music' ? 'selected' : ''}>music</option></select></div>` +
    Object.entries(SIM).map(([k, [lo, hi, st, lab]]) => `<div class="row"><label style="width:150px">${lab}</label><input type="range" class="grow" min="${lo}" max="${hi}" step="${st}" value="${p[k]}" data-sim="${k}"><span style="width:44px" data-simv="${k}">${p[k]}</span></div>`).join('');
  $('#sim-prog').onchange = e => post('/audio/sim', { program: e.target.value });
  $$('[data-sim]').forEach(r => r.oninput = () => {
    $(`[data-simv="${r.dataset.sim}"]`).textContent = r.value;
    clearTimeout(r._t); r._t = setTimeout(() => post('/audio/sim', { [r.dataset.sim]: +r.value }), 100);
  });
}

async function hw() {
  $('#hw').innerHTML = '<span class="dim">Scanning hardware…</span>';
  const h = await api('/hw');
  const pk = Object.entries(h.packages).map(([k, v]) => `<span class="${v ? 'g' : 'dim'}">${v ? '●' : '○'} ${k}</span>`).join(' &nbsp; ');
  $('#hw').innerHTML = `<table>
    <tr><td class="dim">SYSTEM</td><td>${fmt.esc(h.os)} · ${h.machine} · Python ${h.python} · ${h.cpu_count} CPU threads</td></tr>
    <tr><td class="dim">NVIDIA GPU</td><td>${h.gpu ? `<span class="g">${fmt.esc(h.gpu)}</span> · driver ${h.driver} · ${h.vram} · CUDA devices ${h.cuda_devices}` : '<span class="dim">none detected</span>'}</td></tr>
    <tr><td class="dim">APPLE SILICON</td><td>${h.apple_silicon ? '<span class="g">YES (MLX capable)</span>' : '<span class="dim">no</span>'}</td></tr>
    <tr><td class="dim">WHISPER</td><td>${h.whisper_backend ? `<span class="g">${h.whisper_backend}</span> on <b class="c">${h.whisper_device}</b>` : '<span class="r">not installed</span>'}</td></tr>
    <tr><td class="dim">OLLAMA</td><td>${h.ollama.ok ? `<span class="g">online</span> ${fmt.esc(h.ollama.host)}` : `<span class="r">offline</span> ${fmt.esc(h.ollama.host)}`}</td></tr>
    <tr><td class="dim">PACKAGES</td><td class="tiny">${pk}</td></tr></table>` +
    (h.recommendations.length ? '<h4 style="margin-top:8px">RECOMMENDATIONS</h4>' + h.recommendations.map((r, i) =>
      `<div class="alert">${fmt.esc(r.msg)} ${r.action === 'link' ? `<a href="${r.url}" target="_blank">open</a>` : `<button data-inst="${r.action}">INSTALL</button>`}</div>`).join('') : '');
  $$('#hw [data-inst]').forEach(b => b.onclick = async () => {
    b.disabled = true; b.textContent = 'INSTALLING (may take minutes)…';
    const r = await post('/hw/install', { action: b.dataset.inst });
    toast(r.ok ? 'Installed. ' + (r.note || '') : 'Install failed — see log', r.ok ? 'ok' : 'err');
    hw();
  });
}

async function saveAI() {
  await post('/config', { ai: { ollama_host: $('#ai-host').value.trim(), ollama_model: $('#ai-model').value, whisper_model: $('#ai-wm').value, whisper_device: $('#ai-wd').value } });
  toast('AI settings saved', 'ok'); loadCfg();
}
