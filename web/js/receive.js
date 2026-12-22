import { $, $$, api, bandOf, bus, cssSize, fitCanvas, fmt, modal, post, setHTML, setText, state, toast, tc, themed, themeWF } from './core.js';
import { openPath, showWindow, verdictBadge } from './propwin.js';

// parameter slider specs per module key
const SPEC = {
  input: { gain_db: [-24, 30, 0.5, 'dB'], target_db: [-18, -3, 1, 'dB'] },
  tones: {},
  highpass: { cutoff: [40, 400, 5, 'Hz'] },
  hum: { mains: [49.5, 60.5, 0.01, 'Hz'], harmonics: [1, 33, 1, '×'], bw_hz: [1, 10, 0.5, 'Hz'] },
  blanker: { threshold: [4, 14, 0.5, 'σ'] },
  het: { q: [10, 80, 1, 'Q'] },
  bandpass: { low: [50, 600, 10, 'Hz'], high: [1800, 6000, 50, 'Hz'] },
  nr: { strength: [0.2, 2.0, 0.05, ''], max_atten_db: [4, 24, 1, 'dB'], comb_db: [0, 14, 1, 'dB'] },
  neural: { mix: [0, 1, 0.05, ''] },
  fadeeq: { depth_db: [0, 10, 0.5, 'dB'] },
  lms: { mu: [0.005, 0.2, 0.005, ''], mix: [0, 1, 0.05, ''] },
  agc: { target_db: [-30, -10, 1, 'dB'], max_gain_db: [0, 30, 1, 'dB'], release_ms: [200, 3000, 50, 'ms'], gap_db: [0, 14, 1, 'dB'] },
  comp: { threshold_db: [-40, -6, 1, 'dB'], ratio: [1, 10, 0.5, ':1'], makeup_db: [0, 18, 1, 'dB'] },
  eq: { presence_db: [-6, 12, 0.5, 'dB'], presence_hz: [800, 4000, 50, 'Hz'], treble_db: [-15, 6, 0.5, 'dB'] },
  limiter: { ceiling_db: [-6, 0, 0.5, 'dB'] },
};
const NO_BULK = new Set(['input', 'limiter']);   // ALL AUTO / ALL OFF leave these alone
let built = false;
let gaugeVal = 0;
let wfGen = 0;      // bump to reset the waterfall tapes (resize / tab shown)
const METERS_HZ = 5;  // server UI snapshot rate (dxhq/audio/engine.py AudioEngine.METERS_HZ)
const WF_DIV = 2;     // waterfalls are drawn at 1/2 CSS resolution (1 row per update) and stretched: ~1/8 the pixels at DPR 1.25
const WF_PX_PER_S = METERS_HZ * WF_DIV;   // CSS px of waterfall per second
let radio = null;
let prof = null;     // the operator's radio profile (which controls exist / may be suggested)
let radioTimer = null;
let topCandidate = null;

export function init() {
  $('#rawbtn').onclick = toggleRaw;
  bus.on('toggle-raw', toggleRaw);
  bus.on('meters', onMeters);
  bus.on('coach', onCoach);
  $('#gainmatch').onchange = e => post('/audio/gainmatch', { on: e.target.checked });
  $('#nrlearn').onclick = () => post('/audio/nr/learn').then(() => toast('Noise profile learned'));
  $('#allauto').onclick = async () => { for (const k of Object.keys(SPEC)) if (!NO_BULK.has(k)) await post('/audio/block/' + k, { auto: true }); };
  $('#alloff').onclick = async () => { for (const k of Object.keys(SPEC)) if (!NO_BULK.has(k)) await post('/audio/block/' + k, { enabled: false, auto: false }); };
  api('/audio/presets').then(ps => { $('#preset').innerHTML += ps.map(p => `<option>${p}</option>`).join(''); });
  $('#preset').onchange = e => { if (e.target.value) post('/audio/preset', { name: e.target.value }).then(() => toast('Preset: ' + e.target.value)); e.target.value = ''; };

  // radio state controls
  api('/coach').then(c => { radio = c.radio; prof = c.profile; renderControls(); renderRadio(); });
  $('#rc-edit').onclick = () => { bus.emit('goto', 'system'); setTimeout(() => $('#sys-radio')?.scrollIntoView({ block: 'start' }), 250); };
  bus.on('profile-changed', p => { prof = p; renderControls(); renderRadio(); });
  $('#r-freq').oninput = e => { const f = parseFloat(e.target.value) || 0; setRadio({ freq_khz: f }); dropStaleCandidates(f); };
  $('#id-freq').style.cursor = 'pointer';
  $('#id-freq').title = 'click to type a new frequency';
  $('#id-freq').onclick = () => { const i = $('#r-freq'); i.scrollIntoView({ block: 'nearest' }); i.focus(); i.select(); };

  // coach actions
  $('#exp-go').onclick = () => post('/coach/experiment/start', { control: $('#exp-ctl').value, change: $('#exp-chg').value || 'adjust it' });
  $$('#smartbar [data-smart]').forEach(b => b.onclick = async () => {
    const k = b.dataset.smart;
    const on = !b.classList.contains('on');
    if (k === 'ai_ear' && on) toast('AI EAR on: the first check downloads Whisper tiny (~75 MB) and uses some CPU every ~25 s');
    renderSmart(await post('/smart', { [k]: on }));
  });
  api('/smart').then(renderSmart);
  $('#ai-interp').onclick = async () => {
    $('#ai-out').textContent = 'Consulting onboard AI…';
    try { $('#ai-out').textContent = (await post('/ai/interpret')).text; } catch (e) { $('#ai-out').textContent = 'AI unavailable: ' + e.message; }
  };
  $('#idbtn').onclick = identify;
  $('#langbtn').onclick = detectLanguage;
  $('#g-speech').onclick = () => guide({ speech: !$('#g-speech').classList.contains('on') });
  $('#g-music').onclick = () => guide({ music: !$('#g-music').classList.contains('on') });
  $('#g-time').onclick = () => guide({ time: !$('#g-time').classList.contains('on') });
  $('#g-new').onclick = () => guide({ try_new: true });
  $('#g-better').onclick = () => guide({ feedback: 'better' });
  $('#g-worse').onclick = () => guide({ feedback: 'worse' });
  $('#g-hold').onclick = () => guide({ hold: !$('#g-hold').classList.contains('on') });
  $('#g-faint').onclick = () => guide({ faint: !$('#g-faint').classList.contains('on') });
  $('#g-stab').onclick = () => guide({ stabilize: true });
  $('#g-capture').onclick = () => guide({ capture_voice: true });
  $$('#g-timebar [data-tmode]').forEach(b => { b.onclick = () => guide({ time_mode: b.dataset.tmode }); });
  $('#recbtn').onclick = toggleRec;
  setInterval(() => { if ($('#t-receive').classList.contains('active')) refreshPending(); }, 10000);
  $('#quicklog').onclick = () => captureAndLog(topCandidate);
  window.addEventListener('resize', () => { wfGen++; });
  for (const [id, on] of [['#specwrap', 'spec'], ['#wfwrap', 'wf'], ['#wfcwrap', 'wfc']]) {
    const el = $(id);
    el.addEventListener('mousemove', ev => {
      const r = el.getBoundingClientRect();
      hover = { x: ev.clientX - r.left, y: ev.clientY - r.top, on };
      if (lastM) drawOverlays(lastM);
    });
    el.addEventListener('mouseleave', () => { hover = null; if (lastM) drawOverlays(lastM); $('#specread').textContent = 'Hover over the spectrum or waterfall for a readout at any pitch.'; });
  }
  $('#howto').onclick = howToRead;
}

export function onShow() { wfGen++; }

// ------------------------------------------------------------------ radio state
function setRadio(patch) {
  Object.assign(radio ||= {}, patch);
  renderRadio();
  clearTimeout(radioTimer);
  radioTimer = setTimeout(() => post('/radio', patch).then(r => { radio = r; }), 250);
}
// the control panel is built from the operator's radio profile (SYSTEM → RADIO & CONTROLS)
const CTL_TIP = { rf_gain: 'rfgain', bass: 'bass', treble: 'treble', volume: 'volume', tone: 'tone', bandwidth: 'bandwidth',
  agc: 'agc', attenuator: 'attenuator', preamp: 'preamp', dx_local: 'dxlocal', antenna_select: 'antenna', ferrite_rotate: 'sweep' };
const KNOB_KEYS = ['rf_gain', 'volume', 'bass', 'treble', 'tone'];
let ctlSig = '';
function renderControls() {
  if (!prof) return;
  const sig = JSON.stringify(prof);
  if (sig === ctlSig) return;
  ctlSig = sig;
  const ctl = prof.controls || {};
  const has = k => ctl[k] && ctl[k].has;
  const coachOK = k => has(k) && ctl[k].coach && !(k === 'volume' && prof.line_out);
  $('#rc-title').textContent = `${(prof.model || 'YOUR RADIO').toUpperCase()} — CONTROLS`;
  const knobs = KNOB_KEYS.filter(has);
  $('#rc-knobs').innerHTML = knobs.map(k => `<div class="field ${coachOK(k) ? '' : 'logonly'}" data-tip="${CTL_TIP[k]}">
      <label>${fmt.esc(ctl[k].label)} <span id="v-${k}"></span></label>
      <input type="range" min="${ctl[k].min ?? 0}" max="${ctl[k].max ?? 10}" data-k="${k}"></div>`).join('')
    || '<div class="tiny dim">No knobs ticked for this radio. ⚙ EDIT to describe your radio.</div>';
  const sw = Object.keys(ctl).filter(k => has(k) && ctl[k].choices);
  let shtml = sw.map(k => `<div class="field ${coachOK(k) ? '' : 'logonly'}" data-tip="${CTL_TIP[k] || ''}"><label>${fmt.esc(ctl[k].label)}</label>
      <div class="seg" data-k="${k}">${ctl[k].choices.map(c => `<button data-v="${fmt.esc(c)}">${fmt.esc(String(c).toUpperCase())}</button>`).join('')}</div></div>`).join('');
  if (has('ferrite_rotate')) {
    shtml += `<div class="field" data-tip="heading"><label>HEADING°</label><input id="r-heading" type="number" min="0" max="359" step="15"></div>
      <div class="field" data-tip="sweep"><label>MW FERRITE</label><button id="sw-go">↻ ROTATE SWEEP</button></div>`;
  }
  $('#rc-switches').innerHTML = shtml;
  const logOnly = Object.keys(ctl).filter(k => has(k) && !coachOK(k) && k !== 'ferrite_rotate').map(k => ctl[k].label);
  $('#rc-log').textContent = logOnly.length ? `Dimmed = saved with your logs, never suggested by the coach: ${logOnly.join(', ')}` : '';
  $$('#rc-switches .seg[data-k] button').forEach(b => b.onclick = () => setRadio({ [b.parentElement.dataset.k]: b.dataset.v }));
  $$('#rc-knobs input[type=range][data-k]').forEach(r => r.oninput = () => setRadio({ [r.dataset.k]: +r.value }));
  $('#r-heading') && ($('#r-heading').oninput = e => setRadio({ heading: e.target.value === '' ? null : +e.target.value }));
  $('#sw-go') && ($('#sw-go').onclick = () => post('/coach/sweep/start', { step: 30 }));
  const ab = knobs.filter(coachOK);
  $('#exp-ctl').innerHTML = (ab.length ? ab : knobs).map(k => `<option>${fmt.esc(ctl[k].label)}</option>`).join('');
  $('#exp-go').disabled = !knobs.length;
}

function renderRadio() {
  if (!radio) return;
  if (document.activeElement !== $('#r-freq')) $('#r-freq').value = radio.freq_khz || '';
  $('#r-band').textContent = bandOf(radio.freq_khz) || '--';
  $('#id-freq').textContent = radio.freq_khz ? `${radio.freq_khz} kHz ${bandOf(radio.freq_khz)}` : 'set freq →';
  if ($('#r-heading') && document.activeElement !== $('#r-heading')) $('#r-heading').value = radio.heading ?? '';
  $$('.seg[data-k]').forEach(s => s.querySelectorAll('button').forEach(b => b.classList.toggle('on', radio[s.dataset.k] === b.dataset.v)));
  $$('input[type=range][data-k]').forEach(r => { r.value = radio[r.dataset.k]; const v = $('#v-' + r.dataset.k); if (v) v.textContent = radio[r.dataset.k]; });
}

// ------------------------------------------------------------------ RAW
async function toggleRaw() {
  const r = await post('/audio/raw', {});
  renderRaw(r.raw_mode);
}
function renderRaw(raw) {
  const b = $('#rawbtn');
  b.classList.toggle('raw', raw);
  b.innerHTML = raw ? '■ RAW AUDIO<br><span class="tiny">NO FILTERS — [SPACE]</span>' : '▶ PROCESSED<br><span class="tiny">[SPACE] = RAW</span>';
}

// ------------------------------------------------------------------ rack
function buildRack(rack) {
  const el = $('#rack');
  el.innerHTML = '';
  for (const b of rack) {
    const d = document.createElement('div');
    d.className = 'module';
    d.dataset.key = b.key;
    d.dataset.tip = 'mod-' + b.key;
    const prm = Object.entries(SPEC[b.key] || {}).map(([p, [lo, hi, st, u]]) =>
      `<div class="prm"><span>${p.replace(/_/g, ' ')}</span><input type="range" min="${lo}" max="${hi}" step="${st}" data-p="${p}"><span data-v="${p}"></span></div>`).join('');
    d.innerHTML = `<div class="mhead"><span class="led"></span><span class="mname" title="click for settings">${b.name}</span></div>
      <div class="mtext">—</div><div class="meter"><i></i></div>
      <div class="mbtns">${b.key === 'input' ? '<button data-act="auto" data-tip="modAuto">AUTO LEVEL</button>' :
        b.key === 'limiter' ? '<button data-act="on" data-tip="modOn">ON</button>' :
        '<button data-act="on" data-tip="modOn">ON</button><button data-act="auto" data-tip="modAuto">AUTO</button>'}<button data-act="cfg">⚙</button></div>
      <div class="sugg" data-tip="suggested"></div><div class="params">${prm}</div>`;
    d.querySelector('.mname').onclick = () => d.classList.toggle('open');
    d.querySelector('[data-act=cfg]').onclick = () => d.classList.toggle('open');
    const on = d.querySelector('[data-act=on]');
    if (on) on.onclick = () => {
      if (b.key === 'neural' && !d.classList.contains('enabled') && /not downloaded/.test(d.querySelector('.mtext').textContent))
        toast('Download the neural model first: SYSTEM → AI MODELS', 'err');
      post('/audio/block/' + b.key, { enabled: !d.classList.contains('enabled') });
    };
    const au = d.querySelector('[data-act=auto]');
    if (au) au.onclick = () => post('/audio/block/' + b.key, { auto: !au.classList.contains('on') });
    d.querySelector('.sugg').onclick = () => post('/audio/accept/' + b.key).then(() => toast(b.name + ' engaged'));
    d.querySelectorAll('input[data-p]').forEach(inp => {
      inp.oninput = () => {
        d.querySelector(`[data-v="${inp.dataset.p}"]`).textContent = inp.value;
        clearTimeout(inp._t);
        inp._t = setTimeout(() => post('/audio/block/' + b.key, { params: { [inp.dataset.p]: +inp.value } }), 120);
      };
    });
    el.appendChild(d);
  }
  built = true;
}
function updateRack(rack, suggest) {
  for (const b of rack) {
    const d = $(`.module[data-key="${b.key}"]`);
    if (!d) continue;
    const enabled = b.key === 'input' ? true : b.enabled;
    d.classList.toggle('enabled', enabled);
    const sg = suggest[b.key];
    d.classList.toggle('suggested', !!sg && (!b.enabled || b.key === 'input'));
    if (sg) d.querySelector('.sugg').textContent = sg;
    const on = d.querySelector('[data-act=on]');
    if (on) on.classList.toggle('on', b.enabled);
    d.querySelector('[data-act=auto]')?.classList.toggle('on', b.auto);
    const a = enabled ? b.activity : 0;
    const aq = Math.round(a * 20) / 20;      // 5 % steps: LED / meter restyled only when they visibly change
    if (d._aq !== aq || d._en !== enabled) {
      d._aq = aq; d._en = enabled;
      const led = d.querySelector('.led');
      led.style.background = aq > 0.02 ? `rgba(57,255,143,${0.25 + aq * 0.75})` : enabled ? tc('#0f3a22') : tc('#0c1a14');
      led.style.boxShadow = aq > 0.05 ? `0 0 ${4 + aq * 10}px rgba(57,255,143,${aq})` : 'none';
      d.querySelector('.meter i').style.transform = `scaleX(${aq.toFixed(2)})`;
    }
    setText(d.querySelector('.mtext'), b.text);
    if (d.classList.contains('open')) d.querySelectorAll('input[data-p]').forEach(inp => {   // sliders: only when the panel is open
      if (document.activeElement === inp) return;
      const v = b.params[inp.dataset.p];
      if (v !== undefined && typeof v !== 'object') { inp.value = v; d.querySelector(`[data-v="${inp.dataset.p}"]`).textContent = +(+v).toFixed(2); }
    });
  }
}

// ------------------------------------------------------------------ meters
function onMeters(m) {
  if (!built && m.rack) buildRack(m.rack);
  if (!$('#t-receive').classList.contains('active')) return;
  updateRack(m.rack, m.smart.suggest || {});
  renderRaw(m.raw_mode);
  $('#gainmatch').checked = m.gain_match;
  $('#srclabel').textContent = (m.source === 'device' ? 'LINE-IN (live radio)' : m.source === 'sim' ? (state.config?.demo ? 'DEMO STATION — simulated reception' : '⚠ SIMULATOR — test signal, not your radio') : 'AUDIO FILE') +
    (m.running ? '' : ' (STOPPED)') + (m.error ? ' — ' + m.error : '');
  $('#srclabel').className = 'small ' + (m.source === 'device' ? 'g' : 'a');
  const lv = x => Math.max(0, Math.min(100, (x + 60) / 60 * 100));
  $('#inbar').style.width = lv(m.levels.in_db) + '%';
  $('#inbar').style.background = m.levels.in_db > -3 ? 'var(--red)' : '';
  $('#outbar').style.width = lv(m.levels.out_db) + '%';
  setHTML($('#events'), m.smart.events.map(e => `<div><b>${e.ts}</b> ${fmt.esc(e.msg)}</div>`).join(''));
  const x = m.metrics || {};
  setText($('#m-snr'), fmt.n(x.snr_db, 0));
  setText($('#m-noise'), fmt.n(x.noise_db, 0));
  setText($('#m-flat'), fmt.n(x.flatness, 2));
  setText($('#m-hum'), fmt.n(x.hum_db, 0));
  setText($('#m-imp'), fmt.n(x.impulse_rate, 1));
  setText($('#m-fade'), fmt.n(x.fade_db, 1));
  setText($('#m-kind'), (x.kind || '--').toUpperCase());
  setText($('#m-bw'), x.bw_hi ? (x.bw_hi / 1000).toFixed(1) + 'k' : '--');
  setText($('#m-het'), x.hets?.length ? x.hets.map(h => (h.f / 1000).toFixed(2)).join(' ') : '0');
  drawSpectrum(m);
  const heard = m.heard || {};
  drawGauge(heard.sqi ?? x.sqi ?? 0);
  renderSmartEar(m, x, heard);
  const r = m.recording;
  $('#recbtn').classList.toggle('rec', r.active);
  $('#recbtn').textContent = r.active ? `■ ${r.elapsed.toFixed(0)}s` : '● REC';
  $('#recinfo').textContent = r.active ? 'Recording → ' + r.file : '';
}

// ------------------------------------------------------------------ SMART EAR
function renderSmart(s) {
  if (!s) return;
  $$('#smartbar [data-smart]').forEach(b => b.classList.toggle('on', !!s[b.dataset.smart]));
  if (s.latency_ms != null) {
    const el = $('#smartlat');
    el.textContent = `delay ${s.latency_ms} ms` + (s.dsp_load_pct != null ? ` · audio CPU ${s.dsp_load_pct}%` : '')
      + (s.busy ? ' · BUSY: background jobs paused' : '') + (s.vad_ok === false ? ' · speech detector unavailable' : '');
    el.className = 'tiny ' + (s.dsp_load_pct > 75 ? 'r' : s.dsp_load_pct > 50 ? 'a' : 'dim');
  }
}
// ---------------------------------------------------------------- YOU GUIDE: speech hint + BETTER / WORSE
function renderGuide(g) {
  if (!g) return;
  const mmss = s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  const b = $('#g-speech');
  b.classList.toggle('on', !!g.speech);
  b.textContent = g.speech ? `🗣 SPEECH (you) ${mmss(g.speech_left_s || 0)}` : '🗣 I HEAR SPEECH';
  const mb = $('#g-music');
  mb.classList.toggle('on', !!g.music);
  mb.textContent = g.music ? `♪ MUSIC (you) ${mmss(g.music_left_s || 0)}` : '♪ I HEAR MUSIC';
  const tb = $('#g-time');
  tb.classList.toggle('on', !!g.time);
  tb.textContent = g.time ? `⏱ TIME STATION (${g.time_auto ? 'auto' : 'you'})` + (g.voice_window ? ' · VOICE' : '') : '⏱ TIME STATION';
  const fb = $('#g-faint');
  fb.classList.toggle('on', !!g.faint);
  fb.textContent = g.faint ? `👂 FAINT (you) ${mmss(g.faint_left_s || 0)}` : '👂 FAINT SIGNAL';
  const sb = $('#g-stab'), st = g.stabilize;
  sb.classList.toggle('on', !!(st && st.running));
  sb.textContent = st && st.running ? `⚓ STABILIZING ${st.step}/${st.steps}` : '⚓ STABILIZE';
  const cb = $('#g-capture');
  cb.classList.toggle('on', !!g.capture_pending);
  cb.textContent = g.capture_pending ? (g.voice_window ? '🎙 RECORDING…' : '🎙 WAITING FOR VOICE') : '🎙 CAPTURE VOICE';
  renderTimebar(g);
  const lc = g.last_change;
  const parts = [];
  if (lc && lc.ago_s < 600) {
    const ago = lc.ago_s < 60 ? lc.ago_s + ' s' : Math.round(lc.ago_s / 60) + ' min';
    parts.push(`last change ${ago} ago: <b>${fmt.esc(lc.source)}</b> ${fmt.esc(lc.changes.slice(0, 3).join(', '))}`);
  } else parts.push('no automatic change in the last 10 min');
  const hb = $('#g-hold');
  hb.classList.toggle('on', !!g.hold);
  hb.textContent = g.hold ? '▶ RESUME' : '⏸ HOLD';
  if (g.hold) parts.unshift('<b class="a">HOLD: rack frozen, no experiments</b>');
  const push = Object.entries(g.pushing || {});
  if (push.length) parts.push(`<span class="g">pushing ${fmt.esc(push.map(([k, d]) => `${k} ${d === 'up' ? '↑' : '↓'}`).join(', '))}</span>`);
  if ((g.avoiding || []).length) parts.push(`<span class="dim" title="${fmt.esc(g.avoiding.join(', '))}">avoiding ${g.avoiding.length} direction(s)</span>`);
  if (g.reference_age_s != null) parts.push(`<span class="dim">reference sound ${g.reference_age_s < 60 ? g.reference_age_s + ' s' : Math.round(g.reference_age_s / 60) + ' min'} old</span>`);
  setHTML($('#g-status'), parts.join(' · '));
}
function renderTimebar(g) {
  const bar = $('#g-timebar');
  bar.hidden = !g.time;
  if (!g.time) return;
  $$('#g-timebar [data-tmode]').forEach(b => b.classList.toggle('on', b.dataset.tmode === g.time_mode));
  const L = g.timelock || {};
  const conf = L.conf ? Object.entries(L.conf).map(([k, v]) => `${k} ${Math.round(v * 100)}%`).join(' · ') : '';
  const seg = L.segment || {};
  const segTxt = { tone: `TONE ${seg.tone} Hz`, ticks: 'TICKS', voice: 'VOICE', id: 'STATION ID', fsk: 'TIME CODE',
    minute_mark: 'MINUTE MARK', hour_mark: 'HOUR MARK' }[seg.kind] || '';
  const d = g.drift || {};
  setHTML($('#g-tlock'), !L.station ? `<b class="nolock">NO LOCK</b> <span class="dim">${fmt.esc(L.why || 'listening for the seconds ticks…')}</span>`
    : `<b class="${L.locked ? 'lock' : 'nolock'}">${L.locked ? 'LOCKED' : 'SEARCHING'}</b> ${fmt.esc(L.name || '')}`
      + ` <span class="dim">${fmt.esc(conf)} · ticks ${L.tick_z ?? '--'}σ · arrival ${L.phase_ms ?? '--'} ms`
      + (L.clock_s ? ` · PC clock ${L.clock_s > 0 ? '+' : ''}${L.clock_s} s` : '') + '</span>'
      + (segTxt ? ` · <b class="c">${segTxt}</b>` : '')
      + (d.tone_offset_hz != null ? ` <span class="dim">· tone ${d.tone_offset_hz >= 0 ? '+' : ''}${d.tone_offset_hz} Hz</span>` : ''));
  const c = g.last_capture;
  setHTML($('#g-tcap'), c ? `last capture ${fmt.esc(c.utc)} UTC ${fmt.esc(c.station || '')}: `
    + (c.text ? `“${fmt.esc(c.text.slice(0, 90))}”` + (c.matched ? ` <b class="g">✓ ${fmt.esc(c.matched)}</b>` : '') : `<span class="dim">${fmt.esc(c.status)}</span>`)
    : (g.capture_ids ? 'station IDs are recorded and transcribed automatically' : ''));
}
async function guide(body) {
  try {
    const r = await post('/smart/guide', body);
    if (body.feedback === 'worse') toast((r.undone ? `${r.source === 'back to your last BETTER' ? 'Back to your last BETTER sound' : 'Undone'}: ${r.undone.slice(0, 4).join(', ')}` : 'Nothing recent to undo')
      + (r.hold ? ' (HOLD is on: no new experiments)' : ' · trying a different direction now'), 'ok');
    else if ('hold' in body) toast(r.hold ? 'HOLD: the rack stays exactly as it is' : 'Resumed: experiments and AUTO back on', 'ok');
    else if (body.feedback === 'better') toast(r.credited ? `Right direction. Kept as reference` + (r.pushing_text ? `, pushing further: ${r.pushing_text}` : ', refining around it') : 'Current sound saved as your reference', 'ok');
    else if ('speech' in body) toast(r.speech ? 'Speech focus ON for 5 min: voice band, NR protects speech, hunt experiments start now' : 'Speech hint cleared', 'ok');
    else if ('music' in body) toast(r.music ? 'Music focus ON for 5 min: full band, gentle NR, no voice-only processing, music recipes start now' : 'Music hint cleared', 'ok');
    else if ('time' in body) toast(r.time ? 'TIME STATION: tones protected, gentle NR, tick / tone hunting, band opens for the voice each minute (until you retune)' : 'Time-station mode off for this frequency', 'ok');
    else if (body.try_new) toast(r.tried ? `Trying: ${r.tried} · ▲ BETTER keeps it, ▼ WORSE undoes it` : 'Nothing new to try', 'ok');
    else if ('faint' in body) toast(r.faint ? 'FAINT SIGNAL: listening longer, finding the bands that carry it, keeping those and cutting the noise elsewhere (10 min)' : 'Faint-signal hint cleared', 'ok');
    else if (body.stabilize) toast(r.stabilize ? `STABILIZE: nothing undone or blamed; re-tuning for ${({ time: 'TONES + TICKS', music: 'MUSIC', faint: 'THE FAINT SIGNAL' })[r.stabilize] || 'VOICE'} now` : (r.message || 'Could not stabilize'), r.stabilize ? 'ok' : 'err');
    else if (body.capture_voice) toast({ now: 'Recording the announcement now running → Recordings + transcript', next: 'Will record the next announcement → Recordings + transcript', saved: 'Last 15 s saved to Recordings; transcribing', 'no audio yet': 'No audio yet to capture' }[r.capture] || 'Capture unavailable', r.capture && r.capture !== 'unavailable' ? 'ok' : 'err');
    else if ('time_mode' in body) toast({ strict: 'TIME FILTER STRICT: only the tones and ticks', emphasis: 'TIME FILTER EMPHASIS: tones and ticks lifted, the rest 20 dB down', focus: 'TIME FILTER off: gentle time focus only' }[r.time_mode], 'ok');
    renderGuide(r);
  } catch (e) { toast('Guide failed: ' + e.message, 'err'); }
}

// STATION MEMORY: what this frequency starts from
function memLine(se) {
  const ms = se.memory && se.memory_state;
  if (!ms) return '';
  const r = ms.restored, k = ms.known;
  if (ms.pending) return '<br><span class="dim">memory:</span> <b class="c">restoring this frequency\'s settings…</b>';
  if (r) return `<br><span class="dim">memory:</span> <b class="g">started from ${fmt.esc(r.utc)}</b> <span class="dim">(${fmt.esc(r.source || '')}${r.q != null ? ', quality ' + r.q : ''}${r.changes ? '' : ', already set'}) · still optimising</span>`;
  if (k) return `<br><span class="dim">memory: remembered ${fmt.esc(k.utc)} (${fmt.esc(k.source || '')}, ${k.visits} visit${k.visits === 1 ? '' : 's'})</span>`;
  return '<br><span class="dim">memory: new frequency; its best settings are remembered after 30 s</span>';
}
function renderSmartEar(m, x, heard) {
  const se = m.smartear || {};
  lastSmart = se;
  renderSmart(se);
  setText($('#se-radio'), fmt.n(x.sqi, 0));
  setText($('#se-heard'), fmt.n(heard.sqi, 0));
  const d = (heard.sqi ?? 0) - (x.sqi ?? 0);
  $('#se-heard').className = d > 3 ? 'g' : d < -3 ? 'r' : 'c';
  $('#se-vad').style.transform = `scaleX(${(m.vad ?? 0).toFixed(2)})`;
  $('#se-vad').parentElement.title = m.vad == null ? 'speech detector unavailable' : `speech probability ${Math.round(m.vad * 100)}%`
    + (se.guide?.speech ? ' · YOU flagged speech: the rack treats it as speech even when the detector cannot hear it' : '')
    + (se.guide?.music ? ' · YOU flagged music: the rack treats it as music (the speech bar stays low on music, which is normal)' : '');
  $('#se-vad').parentElement.classList.toggle('you', !!se.guide?.speech);
  setText($('#se-fade'), x.fade_period_s ? `~${Math.round(x.fade_period_s)} s cycles` : '--');
  $('#se-risk').classList.toggle('on', (x.fade_risk || 0) > 0.6);
  const t = se.tuner;
  setHTML($('#se-tuner'), !se.self_tune ? 'SELF-TUNE off' : !t ? 'SELF-TUNE: listening (first test after ~8 s of audio)…'
    : t.error ? `SELF-TUNE: ${fmt.esc(t.error)}`
    : `SELF-TUNE tried ${fmt.esc(t.block)} ${fmt.esc(t.param.replace(/_/g, ' '))}: ` +
      Object.entries(t.scores).map(([v, s]) => `${(+v).toFixed(2).replace(/\.?0+$/, '')}→${s}`).join(' ') +
      (t.applied ? ` <b class="g">kept ${(+t.to).toFixed(2).replace(/\.?0+$/, '')}</b>` : ' <span class="dim">(no change)</span>'));
  const hs = se.hunter || {};
  renderGuide(se.guide);
  const hcol = { found: 'g', guided: 'c', hunting: 'a', listening: 'c', waiting: 'dim', idle: 'dim', off: 'dim', error: 'r' }[hs.status] || 'dim';
  const tg = (hs.targets || []).map(t => `${fmt.esc(t.station)} (${t.state})`).join(', ');
  setHTML($('#se-hunt'), !se.hunt ? '<span class="dim">SIGNAL HUNT off</span>'
    : `HUNT <b class="${hcol}">${fmt.esc((hs.status || 'idle').toUpperCase())}</b> <span class="dim">· ${fmt.esc(hs.why || '')}</span>`
      + (tg ? `<br><span class="dim">expecting:</span> ${tg}` : '')
      + (['hunting', 'found', 'guided'].includes(hs.status) ? `<br><span class="dim">run ${hs.runs ?? 0} · next test in ${hs.next_in ?? '--'} s</span>` : '')
      + (hs.current ? `<br><span class="dim">on the rack:</span> <b>${fmt.esc(hs.current)}</b>` : '')
      + (se.hunt_explore && hs.explore_in != null ? ` <span class="dim">· ${hs.keeping ? `kept (your BETTER), exploring again in ${hs.explore_in} s` : `next EXPLORE in ${hs.explore_in} s`}</span>` : '')
      + (hs.reacquire && hs.reacquire.anchor ? `<br><span class="dim">anchor:</span> ${fmt.esc(hs.reacquire.anchor)} <span class="dim">(quality ${hs.reacquire.q ?? '--'} vs ${hs.reacquire.anchor_q ?? '--'})${hs.reacquire.note ? ' · ' + fmt.esc(hs.reacquire.note) : ''}</span>` : '')
      + (se.guide?.faint && se.guide.faint_bands ? `<br><span class="dim">faint signal energy in</span> <b class="c">${(se.guide.faint_bands.active || []).length ? se.guide.faint_bands.lo + '–' + se.guide.faint_bands.hi + ' Hz' : 'nothing found yet, still listening'}</b>` : '')
      + (se.guide?.drift?.hint ? `<br><span class="a">${fmt.esc(se.guide.drift.hint)}</span>` : '')
      + (hs.ai && hs.ai.bonus != null ? `<br><span class="dim">AI EAR judged '${fmt.esc(hs.ai.recipe)}': ${hs.ai.bonus >= 0 ? '+' : ''}${hs.ai.bonus}${hs.ai.text ? ` “${fmt.esc(hs.ai.text.slice(0, 60))}”` : ''}</span>` : '')
      + (hs.try_knob ? `<br><span class="a">try meanwhile:</span> ${fmt.esc(hs.try_knob)}` : '')
      + memLine(se));
  const e = se.ear;
  setHTML($('#se-ear'), !se.ai_ear ? '' : e
    ? `AI EAR: <b class="${e.delta > 0.05 ? 'g' : e.delta < -0.05 ? 'r' : 'c'}">${fmt.esc(e.verdict)}</b> <span class="dim">[${fmt.esc(e.lang || '?')}] “${fmt.esc(e.text || '…')}”${e.reliable === false ? ' <span class="a">(uncertain)</span>' : ''}</span>
       <span class="dim">· checked ${Math.round((Date.now() / 1000 - e.ts))} s ago</span>${se.ear_status && !se.ear_status.startsWith('ok') ? `<br><span class="dim">${fmt.esc(se.ear_status)}</span>` : ''}`
    : `AI EAR: ${fmt.esc(se.ear_status || 'starting')}`);
}

// Spectrum analyser: every trace is measured, not decorative.
//  cyan  = FFT of the audio arriving from the radio (input)
//  green = FFT of the audio you are actually hearing (after the rack, or RAW)
//  red   = energy the rack removed at that frequency (input above output)
//  amber dashed = per-frequency noise floor (what's left between words / with no signal)
//  white = the rack's current combined filter shape incl. live noise-reduction gain (0 dB at top line)
//  markers = detected whistles (amber), mains hum harmonics (magenta), end of station audio (dim)
function drawSpectrum(m) {
  const spec = m.spectrum;
  if (!spec || !spec.length) return;
  const out = m.out_spectrum?.length === spec.length ? m.out_spectrum : null;
  const floor = m.floor?.length === spec.length ? m.floor : null;
  const filt = m.filter_db?.length === spec.length ? m.filter_db : null;
  const fmax = m.spec_fmax || 6000;
  const cv = $('#spec');
  const { w, h, ctx, dpr } = fitCanvas(cv);
  const L = 34 * dpr, R = w - 30 * dpr, T = 4 * dpr, B = h - 14 * dpr;
  const lo = -120, hi = -20;
  const n = spec.length;
  const X = i => L + i / (n - 1) * (R - L);
  const XF = f => L + f / fmax * (R - L);
  const Y = v => B - (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo) * (B - T);
  ctx.font = `${9 * dpr}px monospace`;
  // static background (voice band, grid, axes, zone labels): drawn once per size / theme, then copied
  const bgSig = [w, h, dpr, fmax, wfGen].join('|');
  if (!specBg || specBg._sig !== bgSig) {
    specBg = document.createElement('canvas');
    specBg.width = w; specBg.height = h; specBg._sig = bgSig;
    const b = specBg.getContext('2d');
    b.fillStyle = tc('#01060a'); b.fillRect(0, 0, w, h);
    b.font = `${9 * dpr}px monospace`;
    b.fillStyle = 'rgba(57,255,143,0.05)'; b.fillRect(XF(300), T, XF(3000) - XF(300), B - T);
    b.strokeStyle = tc('#0d2a36'); b.lineWidth = 1; b.fillStyle = tc('#3a6878');
    for (let f = 1000; f < fmax; f += 1000) { const x = XF(f); b.beginPath(); b.moveTo(x, T); b.lineTo(x, B); b.stroke(); b.fillText(`${f / 1000}k`, x - 6 * dpr, h - 3 * dpr); }
    for (let d = -100; d <= -20; d += 20) { const yy = Y(d); b.beginPath(); b.moveTo(L, yy); b.lineTo(R, yy); b.stroke(); b.fillText(String(d), 2 * dpr, yy + 3 * dpr); }
    b.fillText('Hz', R + 4 * dpr, h - 3 * dpr);
    // reference zones: what each part of the audio range means for AM listening
    for (const [f0, f1, label, c] of ZONES) {
      if (f0 >= fmax) continue;
      const x0 = XF(f0), x1 = XF(Math.min(f1, fmax));
      b.strokeStyle = 'rgba(95,139,153,.35)'; b.setLineDash([2 * dpr, 4 * dpr]);
      if (f0 > 0) { b.beginPath(); b.moveTo(x0, T); b.lineTo(x0, B); b.stroke(); }
      b.setLineDash([]);
      b.fillStyle = c; b.globalAlpha = 0.55;
      const tw = b.measureText(label).width;
      if (tw < x1 - x0 - 4 * dpr) b.fillText(label, (x0 + x1) / 2 - tw / 2, B - 3 * dpr);
      b.globalAlpha = 1;
    }
  }
  ctx.drawImage(specBg, 0, 0);
  // input (filled cyan)
  const grad = ctx.createLinearGradient(0, T, 0, B);
  grad.addColorStop(0, 'rgba(45,226,255,0.35)'); grad.addColorStop(1, 'rgba(45,226,255,0.02)');
  ctx.beginPath(); ctx.moveTo(L, B); spec.forEach((v, i) => ctx.lineTo(X(i), Y(v))); ctx.lineTo(R, B); ctx.closePath(); ctx.fillStyle = grad; ctx.fill();
  // removed energy (red) between input and output
  if (out) {
    ctx.fillStyle = 'rgba(255,59,78,0.45)';
    const bw = (R - L) / (n - 1) + 0.5;
    for (let i = 0; i < n; i++) {
      const a = Y(spec[i]), b = Y(out[i]);
      if (b - a > 1.5 * dpr) ctx.fillRect(X(i) - bw / 2, a, bw, b - a);
    }
  }
  ctx.beginPath(); spec.forEach((v, i) => i ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v)));
  ctx.strokeStyle = tc('#2de2ff'); ctx.lineWidth = 1.1 * dpr; ctx.stroke();
  // output (green)
  if (out) {
    ctx.beginPath(); out.forEach((v, i) => i ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v)));
    // glow as a wide translucent stroke under the line (canvas shadowBlur is very expensive at 10 fps)
    ctx.strokeStyle = 'rgba(57,255,143,.22)'; ctx.lineWidth = 4 * dpr; ctx.stroke();
    ctx.strokeStyle = tc('#39ff8f'); ctx.lineWidth = 1.4 * dpr; ctx.stroke();
  }
  // noise floor (amber dashed)
  if (floor) {
    ctx.beginPath(); floor.forEach((v, i) => i ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v)));
    ctx.strokeStyle = tc('#ffb627'); ctx.lineWidth = 1 * dpr; ctx.setLineDash([4 * dpr, 3 * dpr]); ctx.stroke(); ctx.setLineDash([]);
  }
  // filter shape (white), own scale on the right: 0 dB at top, -40 dB at mid-height
  if (filt) {
    const FY = d => T + Math.min(1, -Math.min(0, d) / 40) * (B - T) * 0.55 - Math.max(0, d) / 40 * (B - T) * 0.55;
    ctx.fillStyle = tc('#9fb9c2');
    ctx.fillText('0dB', R + 3 * dpr, FY(0) + 6 * dpr); ctx.fillText('-40', R + 3 * dpr, FY(-40) + 3 * dpr);
    ctx.beginPath(); filt.forEach((v, i) => i ? ctx.lineTo(X(i), FY(v)) : ctx.moveTo(X(i), FY(v)));
    ctx.strokeStyle = 'rgba(232,251,255,0.85)'; ctx.lineWidth = 1.2 * dpr; ctx.stroke();
  }
  // markers
  const mt = state.metrics || {};
  let nLabel = 0;
  const marker = (f, col, label) => {
    if (f <= 0 || f >= fmax) return;
    const x = XF(f); ctx.strokeStyle = col; ctx.setLineDash([3 * dpr, 3 * dpr]);
    ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, B); ctx.stroke(); ctx.setLineDash([]);
    if (label) {   // stagger labels so neighbouring markers don't overlap
      ctx.fillStyle = 'rgba(1,6,10,.75)';
      const tw = ctx.measureText(label).width, ly = T + (10 + 11 * (nLabel++ % 4)) * dpr;
      ctx.fillRect(x + 2 * dpr, ly - 9 * dpr, tw + 3 * dpr, 11 * dpr);
      ctx.fillStyle = col; ctx.fillText(label, x + 3 * dpr, ly);
    }
  };
  for (const ht of (mt.hets || [])) marker(ht.f, tc('#ffb627'), `${(ht.f / 1000).toFixed(2)}k WHISTLE`);
  if (mt.hum_db > 10) for (let k = 1; k <= 5; k++) marker(mt.mains * k, tc('#ff4fd8'), k === 1 ? `${mt.mains}Hz HUM` : '');
  if (mt.bw_hi && mt.bw_hi < fmax - 200) marker(mt.bw_hi, tc('#5f8b99'), 'STATION AUDIO ENDS');
  if (m.source !== 'device' && !state.config?.demo) {   // make it impossible to mistake test audio for the radio
    const msg = m.source === 'sim' ? 'SIMULATED TEST SIGNAL (not your radio) — SYSTEM → USE LINE-IN for real audio'
      : 'PLAYING AN AUDIO FILE (not live radio)';
    ctx.font = `bold ${10 * dpr}px monospace`;
    const tw = ctx.measureText(msg).width;
    ctx.fillStyle = 'rgba(40,25,0,.85)'; ctx.fillRect(L + 4 * dpr, T + 2 * dpr, tw + 10 * dpr, 14 * dpr);
    ctx.strokeStyle = tc('#ffb627'); ctx.strokeRect(L + 4 * dpr, T + 2 * dpr, tw + 10 * dpr, 14 * dpr);
    ctx.fillStyle = tc('#ffb627'); ctx.fillText(msg, L + 9 * dpr, T + 12.5 * dpr);
    ctx.font = `${9 * dpr}px monospace`;
  }
  if (m.raw_mode) { ctx.fillStyle = tc('#ffb627'); ctx.font = `bold ${11 * dpr}px monospace`; ctx.fillText('RAW — no filtering (green = cyan)', L + 6 * dpr, B - 6 * dpr); }
  // waterfalls: raw (radio in) and cleaned (what you hear), same frequency axis as the spectrum above
  scrollWF('#wfall', 'raw', spec);
  scrollWF('#wfclean', 'clean', out || spec, (m.metrics || {}).kind);
  lastM = m;
  drawOverlays(m);
}

export const KIND_COL = themed({ speech: '#39ff8f', music: '#ff4fd8', noisy: '#ffb627', noise: '#3a6878', silence: '#3a6878', unknown: '#1d3440' });
const wfImgs = {};
let specBg = null;   // cached static spectrum background
// Low-cost waterfall: the canvas holds 1/WF_DIV of the CSS pixels and CSS stretches it; one new row per update.
// (Full-resolution tapes redrawn 10x/s were ~30% of a CPU core in the browser.)
function scrollWF(sel, key, spec, kind) {
  const wc = $(sel);
  const r = cssSize(wc);
  const w = Math.max(32, Math.round(r.width / WF_DIV)), h = Math.max(8, Math.round(r.height / WF_DIV));
  const wctx = wc._ctx ||= wc.getContext('2d', { willReadFrequently: true });   // CPU canvas: no GPU read-back per row
  let img = wfImgs[key];
  if (wc.width !== w || wc.height !== h || !img || img.width !== w || img._gen !== wfGen) {
    wc.width = w; wc.height = h;
    img = wfImgs[key] = wctx.createImageData(w, 1);
    img._gen = wfGen;
    wctx.fillStyle = '#000'; wctx.fillRect(0, 0, w, h);
  }
  wctx.drawImage(wc, 0, 0, w, h - 1, 0, 1, w, h - 1);
  const lut = wfLUT(), px = img.data;
  const wl = 34 / WF_DIV, wr = w - 30 / WF_DIV;
  const kc = kind ? d3.rgb(KIND_COL[kind] || KIND_COL.unknown) : null;
  const n = spec.length, span = wr - wl;
  for (let x = 0; x < w; x++) {
    const o = x * 4;
    px[o + 3] = 255;
    if (x < wl || x > wr) {   // margins; the cleaned tape gets a content-type strip just left of the plot
      const strip = kc && x >= wl - 7 / WF_DIV && x < wl - 2 / WF_DIV;
      px[o] = strip ? kc.r : 1; px[o + 1] = strip ? kc.g : 6; px[o + 2] = strip ? kc.b : 10;
      continue;
    }
    const li = lutIndex(spec[Math.min(n - 1, Math.floor((x - wl) / span * n))]) * 3;
    px[o] = lut[li]; px[o + 1] = lut[li + 1]; px[o + 2] = lut[li + 2];
  }
  wctx.putImageData(img, 0, 0);
}

// ------------------------------------------------------------------ analyzer reference points & explainers
const ZONES = themed([
  [0, 300, 'HUM · RUMBLE', '#ff4fd8'],
  [300, 1000, 'VOICE BODY', '#39ff8f'],
  [1000, 3000, 'INTELLIGIBILITY', '#39ff8f'],
  [3000, 4500, 'CONSONANTS · SPLATTER', '#2de2ff'],
  [4500, 6000, 'HISS · NEIGHBOURS', '#5f8b99'],
]);
const ZONE_INFO = {
  'HUM · RUMBLE': 'below the voice: mains hum (50 or 60 Hz + overtones) and rumble live here; HIGH-PASS / HUM NOTCH clean it',
  'VOICE BODY': 'fundamental pitch and warmth of voices; keep it',
  'INTELLIGIBILITY': 'where words are understood (consonant/vowel formants 1–3 kHz); protect this range',
  'CONSONANTS · SPLATTER': 's/t/f sounds, but also splatter from adjacent stations; NARROW bandwidth trims it',
  'HISS · NEIGHBOURS': 'above most AM broadcast audio: mostly hiss and adjacent-channel whine; BAND-PASS removes it',
};
const WF_LO = -115, WF_HI = -35;
let WF_STOPS = themeWF();   // per-theme ramp (hud.css --wf), quiet -> loud
let _wfCol = null;
bus.on('theme-changed', () => { WF_STOPS = themeWF(); _wfCol = null; _lut = null; wfGen++; });
export const wfColor = () => (_wfCol ||= d3.scaleSequential(d3.interpolateRgbBasis(WF_STOPS)).domain([WF_LO, WF_HI]));
// 256-entry RGB lookup table for the waterfalls (parsing a colour string per pixel is far too slow at 10 fps)
let _lut = null;
export function wfLUT() {
  if (_lut) return _lut;
  const col = wfColor();
  _lut = new Uint8ClampedArray(256 * 3);
  for (let i = 0; i < 256; i++) {
    const c = d3.rgb(col(WF_LO + (WF_HI - WF_LO) * i / 255));
    _lut[i * 3] = c.r; _lut[i * 3 + 1] = c.g; _lut[i * 3 + 2] = c.b;
  }
  return _lut;
}
export const lutIndex = v => Math.max(0, Math.min(255, Math.round((v - WF_LO) / (WF_HI - WF_LO) * 255)));
let lastM = null;
let hover = null;   // {x, y, on: 'spec'|'wf'} in CSS px relative to the scope

function scopeGeom(el) {     // must match drawSpectrum / waterfall margins (34 px left, 30 px right)
  const r = el.getBoundingClientRect();
  return { r, L: 34, R: r.width - 30 };
}

function drawOverlays(m) {
  const fmax = m.spec_fmax || 6000;
  const W = wfOverlay('#wfov', m, false);
  const WC = wfOverlay('#wfcov', m, true);
  // --- spectrum overlay + crosshair readout (cleared only when there is something to clear)
  const specov = $('#specov');
  const S = fitCanvas(specov);
  if (specov._dirty || hover) { S.ctx.clearRect(0, 0, S.w, S.h); specov._dirty = !!hover; }
  if (!hover) return;
  const gs = scopeGeom($(hover.on === 'spec' ? '#specwrap' : hover.on === 'wf' ? '#wfwrap' : '#wfcwrap'));
  const fx = (hover.x - gs.L) / (gs.R - gs.L);
  if (fx < 0 || fx > 1) { $('#specread').textContent = 'Move along the frequency axis for a readout.'; return; }
  const f = fx * fmax;
  for (const cv of [S, W, WC]) {
    const x = (cv.dpr * 34) + fx * (cv.w - cv.dpr * 64);
    cv.ctx.strokeStyle = tc('#ffffff'); cv.ctx.lineWidth = 1; cv.ctx.beginPath(); cv.ctx.moveTo(x, 0); cv.ctx.lineTo(x, cv.h); cv.ctx.stroke();
  }
  const onWF = hover.on === 'wf' ? W : hover.on === 'wfc' ? WC : null;
  if (onWF) {
    const d = onWF.dpr;
    onWF.ctx.strokeStyle = 'rgba(255,255,255,.5)'; onWF.ctx.beginPath(); onWF.ctx.moveTo(34 * d, hover.y * d); onWF.ctx.lineTo(onWF.w - 30 * d, hover.y * d); onWF.ctx.stroke();
  }
  readout(m, f, onWF ? hover.y / WF_PX_PER_S : null);
}

// waterfall overlay: kHz grid aligned with the spectrum, time scale, loudness colour key;
// the cleaned tape also brackets where the station's program audio (speech/music) actually sits.
// Redrawn only when something on it changes (size, program band, RAW, hover), not on every update.
function wfOverlay(sel, m, clean) {
  const fmax = m.spec_fmax || 6000;
  const cv = $(sel);
  const W = fitCanvas(cv);
  const mt0 = m.metrics || {};
  const sig = hover ? 'hover' : [W.w, W.h, fmax, wfGen, clean && m.raw_mode,
    clean && mt0.kind, clean && Math.round((mt0.bw_lo || 0) / 100), clean && Math.round((mt0.bw_hi || 0) / 100)].join('|');
  if (!hover && cv._sig === sig) return W;
  cv._sig = sig;
  const c = W.ctx, d = W.dpr;
  c.clearRect(0, 0, W.w, W.h);
  const L = 34 * d, R = W.w - 30 * d;
  c.font = `${9 * d}px monospace`;
  c.strokeStyle = 'rgba(232,251,255,.22)'; c.fillStyle = 'rgba(232,251,255,.75)';
  for (let f = 1000; f < fmax; f += 1000) {
    const x = L + f / fmax * (R - L);
    c.setLineDash([2 * d, 3 * d]); c.beginPath(); c.moveTo(x, 0); c.lineTo(x, W.h); c.stroke(); c.setLineDash([]);
    c.fillText(`${f / 1000}k`, x + 2 * d, W.h - 3 * d);
  }
  const pxPerSec = WF_PX_PER_S * d;                // device px per second on the overlay
  const step = Math.max(1, Math.ceil(12 * d / pxPerSec));   // keep second labels at least ~12 px apart
  c.fillStyle = tc('#5f8b99'); c.fillText('NOW', 3 * d, 9 * d);
  for (let s = step; s * pxPerSec < W.h - 6 * d; s += step) {
    const y = s * pxPerSec;
    c.fillRect(L - 4 * d, y, 4 * d, 1);
    c.fillText(`-${s}s`, 3 * d, y + 3 * d);
  }
  // colour key (right margin): top = loud, bottom = quiet
  const g = c.createLinearGradient(0, 4 * d, 0, W.h - 4 * d);
  WF_STOPS.slice().reverse().forEach((s, i, a) => g.addColorStop(i / (a.length - 1), s));
  c.fillStyle = g; c.fillRect(R + 6 * d, 4 * d, 8 * d, W.h - 8 * d);
  c.fillStyle = tc('#9fb9c2'); c.font = `${8 * d}px monospace`;
  c.fillText('LOUD', R + 2 * d, 11 * d);
  c.fillText('QUIET', R + 1 * d, W.h - 2 * d);
  if (clean) {
    const mt = m.metrics || {};
    const XF = f => L + f / fmax * (R - L);
    c.font = `${9 * d}px monospace`;
    if (m.raw_mode) {
      c.fillStyle = tc('#ffb627'); c.fillText('RAW MODE: no filtering, so this matches the raw tape', L + 6 * d, 11 * d);
    } else if (mt.bw_hi && mt.bw_hi > (mt.bw_lo || 0) + 300 && mt.kind !== 'noise' && mt.kind !== 'silence') {
      const x0 = XF(Math.max(0, mt.bw_lo || 0)), x1 = XF(Math.min(fmax, mt.bw_hi));
      c.strokeStyle = 'rgba(57,255,143,.8)'; c.lineWidth = 1 * d;
      c.beginPath(); c.moveTo(x0, 9 * d); c.lineTo(x0, 4 * d); c.lineTo(x1, 4 * d); c.lineTo(x1, 9 * d); c.stroke();
      c.setLineDash([2 * d, 4 * d]); c.strokeStyle = 'rgba(57,255,143,.35)';
      for (const x of [x0, x1]) { c.beginPath(); c.moveTo(x, 9 * d); c.lineTo(x, W.h); c.stroke(); }
      c.setLineDash([]);
      const lab = `PROGRAM AUDIO ${((mt.bw_lo || 0) / 1000).toFixed(1)}–${(mt.bw_hi / 1000).toFixed(1)} kHz · ${(mt.kind || '').toUpperCase()}`;
      const tw = c.measureText(lab).width;
      c.fillStyle = 'rgba(1,6,10,.8)'; c.fillRect((x0 + x1) / 2 - tw / 2 - 3 * d, 6 * d, tw + 6 * d, 11 * d);
      c.fillStyle = tc('#39ff8f'); c.fillText(lab, (x0 + x1) / 2 - tw / 2, 15 * d);
    }
  }
  return W;
}

function readout(m, f, secAgo) {
  const n = m.spectrum.length;
  const i = Math.max(0, Math.min(n - 1, Math.round(f / (m.spec_fmax || 6000) * (n - 1))));
  const vin = m.spectrum[i], vout = m.out_spectrum?.[i], fl = m.floor?.[i], fd = m.filter_db?.[i];
  const zone = ZONES.find(z => f >= z[0] && f < z[1]) || ZONES[ZONES.length - 1];
  const above = fl != null ? vin - fl : null;
  const removed = vout != null ? vin - vout : null;
  const mt = state.metrics || {};
  const notes = [];
  const het = (mt.hets || []).find(hh => Math.abs(hh.f - f) < 40);
  if (het) notes.push(`<b class="a">this is the ${(het.f / 1000).toFixed(2)} kHz WHISTLE</b>`);
  if (mt.hum_db > 10 && f < 400 && Math.abs(f / mt.mains - Math.round(f / mt.mains)) * mt.mains < 15) notes.push('<b style="color:var(--mag)">mains HUM harmonic</b>');
  if (above != null) notes.push(above > 20 ? `<b class="g">strong content: ${above.toFixed(0)} dB above the noise</b>`
    : above > 8 ? `<b class="a">audible but noisy: ${above.toFixed(0)} dB above the noise</b>`
    : (zone[2].startsWith('HUM') || zone[2].startsWith('HISS'))
      ? `<b class="r">mostly noise here (${above.toFixed(0)} dB above floor), safe to cut</b>`
      : `<b class="r">only noise at this moment (${above.toFixed(0)} dB above floor), e.g. a pause between words; don't cut this range</b>`);
  if (removed != null && removed > 3) notes.push(`filters remove <b class="r">${removed.toFixed(0)} dB</b> here`);
  $('#specread').innerHTML = `<b class="c">${(f / 1000).toFixed(2)} kHz</b> · <b style="color:${zone[3]}">${zone[2]}</b>` +
    (secAgo != null ? ` · ${secAgo.toFixed(1)} s ago` : '') +
    ` · in <b class="c">${fmt.n(vin, 0)} dB</b> · out <b class="g">${fmt.n(vout, 0)} dB</b> · floor <b class="a">${fmt.n(fl, 0)} dB</b> · filter ${fmt.n(fd, 0)} dB` +
    `<br>${notes.join(' · ')} <span class="dim">· ${ZONE_INFO[zone[2]]}</span>`;
}

function howToRead() {
  modal('HOW TO READ THE AUDIO ANALYZER', `<div class="small" style="line-height:1.6">
  <p>Everything here is <b class="g">measured live</b> from the audio your radio sends to the PC (10 updates per second). The horizontal axis is
  <b>pitch</b>: 0 Hz at the left to 6 kHz at the right. The spectrum (top) and waterfall (bottom) share <b>exactly the same axis</b>, so a stripe in the
  waterfall under the <b>2k</b> line is sound at 2,000 Hz.</p>
  <h4>SPECTRUM (top): a snapshot of right now</h4>
  <ul>
    <li><b>Height = loudness</b> at that pitch (dB, left scale; −20 is loud, −100 is near silent).</li>
    <li><span class="c">Cyan</span> = what the radio sends · <span class="g">green</span> = what you hear after the filters · <span class="r">red</span> = what the filters removed.</li>
    <li><span class="a">Amber dashes</span> = the <b>noise floor</b>: the quietest level at each pitch. Station audio rises well above it; hiss sits on it.
      The gap between cyan and amber is the signal-to-noise at that pitch.</li>
    <li><b>White line</b> = the filter rack's shape (right scale, 0 dB at top = untouched). A dip is a cut, e.g. a narrow V at a whistle.</li>
    <li>Labelled zones along the bottom: <b>HUM · RUMBLE</b> &lt;300 Hz, <b>VOICE BODY</b> 0.3–1 kHz, <b>INTELLIGIBILITY</b> 1–3 kHz (protect this),
      <b>CONSONANTS · SPLATTER</b> 3–4.5 kHz, <b>HISS · NEIGHBOURS</b> above 4.5 kHz.</li>
  </ul>
  <h4>WATERFALL (bottom): history</h4>
  <ul>
    <li>Each row is one moment; <b>newest at the top</b>, scrolling down (the left scale shows seconds ago).</li>
    <li><b>Colour = loudness, not pitch.</b> See the key on the right: dark blue = quiet → cyan → amber → red = loud.</li>
  </ul>
  <h4>ADAPTIVE AUDIO (SMART EAR)</h4>
  <ul>
    <li><b>RADIO SQI → HEARD SQI</b> (right panel): quality before and after the filter rack. Green HEARD SQI above RADIO SQI = the rack is helping.</li>
    <li><b>SPEECH bar</b>: a speech detector (local AI) lights while someone talks. Noise reduction learns the hiss in the pauses; the leveler never turns pauses up.</li>
    <li><b>SELF-TUNE</b> line: the last silent A/B test, e.g. “nr strength 0.8→3.1 1.0→4.2 1.2→3.9 kept 1.0”. Higher score = words stand out more.</li>
    <li><b>DSP EVENT FEED</b>: every automatic change with its reason (hum locked to 59.99 Hz, a USB whine notched near 1 kHz, learned settings loaded…).</li>
    <li><b>Your controls</b>: the panel shows the controls you described in SYSTEM → RADIO &amp; CONTROLS, and the coach only suggests the ones you allowed. When DX-HQ hears a tone or gain change it asks you to confirm, then measures whether it helped.</li>
  </ul>
  <h4>PATTERNS TO RECOGNISE</h4>
  <table>
    <tr><td class="a">Thin steady vertical line</td><td>a <b>whistle / heterodyne</b> (neighbouring carrier) → switch radio to NARROW, enable HETERODYNE NOTCH</td></tr>
    <tr><td style="color:var(--mag)">Lines at 50/60 Hz and overtones</td><td><b>mains hum</b> from a ground loop → ground-loop isolator, HUM NOTCH</td></tr>
    <tr><td class="c">Busy blobs 300–3000 Hz in bursts</td><td><b>speech</b>: syllables. Music looks smoother and wider.</td></tr>
    <tr><td>Even speckle everywhere</td><td><b>hiss</b> (noise floor) → SPECTRAL NR, treble down, band-pass</td></tr>
    <tr><td>Bright full-width horizontal flashes</td><td><b>static crashes / clicks</b> (lightning, electric fences) → IMPULSE BLANKER, RF gain down</td></tr>
    <tr><td>Whole picture slowly brightening/dimming</td><td><b>fading</b> (QSB) from the ionosphere → FADE AGC</td></tr>
    <tr><td>Energy stops sharply at one pitch</td><td>the <b>station's audio bandwidth</b> (or your radio's Wide/Narrow filter); everything above is noise</td></tr>
  </table>
  <p class="dim">Tip: hover over either display for a readout at that pitch: loudness in/out, noise floor, what the filters are doing, and what that zone means.</p></div>`);
}

function drawGauge(target) {
  gaugeVal += (target - gaugeVal) * 0.25;
  const cv = $('#sqigauge');
  const { w, h, ctx, dpr } = fitCanvas(cv);
  ctx.clearRect(0, 0, w, h);
  const cx = w / 2, cy = h * 0.9, R = Math.min(w / 2 - 10 * dpr, h * 0.82);
  const a0 = Math.PI, a1 = 2 * Math.PI;
  // zones
  const zones = [[0, 30, tc('#ff3b4e')], [30, 55, tc('#ffb627')], [55, 100, tc('#39ff8f')]];
  for (const [lo, hi, c] of zones) {
    ctx.beginPath(); ctx.arc(cx, cy, R, a0 + lo / 100 * Math.PI, a0 + hi / 100 * Math.PI);
    ctx.strokeStyle = c + '55'; ctx.lineWidth = 10 * dpr; ctx.stroke();
  }
  ctx.beginPath(); ctx.arc(cx, cy, R, a0, a0 + gaugeVal / 100 * Math.PI);
  const c = gaugeVal >= 55 ? tc('#39ff8f') : gaugeVal >= 30 ? tc('#ffb627') : tc('#ff3b4e');
  ctx.strokeStyle = c + '40'; ctx.lineWidth = 16 * dpr; ctx.stroke();
  ctx.strokeStyle = c; ctx.lineWidth = 10 * dpr; ctx.stroke();
  // ticks
  ctx.strokeStyle = tc('#3a6878'); ctx.lineWidth = 1 * dpr;
  for (let t = 0; t <= 100; t += 10) {
    const a = a0 + t / 100 * Math.PI;
    ctx.beginPath(); ctx.moveTo(cx + Math.cos(a) * (R - 16 * dpr), cy + Math.sin(a) * (R - 16 * dpr));
    ctx.lineTo(cx + Math.cos(a) * (R - 8 * dpr), cy + Math.sin(a) * (R - 8 * dpr)); ctx.stroke();
  }
  // needle
  const a = a0 + gaugeVal / 100 * Math.PI;
  ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + Math.cos(a) * (R - 20 * dpr), cy + Math.sin(a) * (R - 20 * dpr));
  ctx.strokeStyle = tc('#e8fbff'); ctx.lineWidth = 2 * dpr; ctx.stroke();
  ctx.beginPath(); ctx.arc(cx, cy, 5 * dpr, 0, 7); ctx.fillStyle = tc('#e8fbff'); ctx.fill();
  ctx.fillStyle = c; ctx.font = `bold ${34 * dpr}px monospace`; ctx.textAlign = 'center';
  ctx.fillText(gaugeVal.toFixed(0), cx, cy - R * 0.32);
  ctx.font = `${10 * dpr}px monospace`; ctx.fillStyle = tc('#5f8b99'); ctx.fillText('HEARD QUALITY (SQI)', cx, cy - R * 0.12);
}

// ------------------------------------------------------------------ coach
function onCoach(c) {
  if (!radio) { radio = c.radio; renderRadio(); }
  if (c.profile && JSON.stringify(c.profile) !== ctlSig) { prof = c.profile; renderControls(); renderRadio(); }
  if (!$('#t-receive').classList.contains('active')) return;
  const t = c.trend || {};
  const tr = $('#trend');
  tr.className = 'trend ' + (t.label || '');
  setText(tr, t.label === 'improving' ? `▲ IMPROVING  +${fmt.n(t.d10, 0)}` : t.label === 'worsening' ? `▼ WORSENING  ${fmt.n(t.d10, 0)}` : '— STEADY —');
  setHTML($('#alerts'), (c.alerts || []).slice(0, 2).map(a => `<div class="alert ${a.level}"><b>${a.ts}</b> ${fmt.esc(a.msg)}</div>`).join(''));
  // steady advice: redraw only when the tips themselves change (not on every meter update)
  const cw = c.window || {};
  const adv = c.advice || [];
  const sig = adv.map(a => a.id + a.action).join('|') + '#' + (cw.settle_knob || '') + (cw.seconds ? '' : 'wait');
  const tipBox = $('#coachtips');
  if (tipBox.dataset.sig !== sig) {
    tipBox.dataset.sig = sig;
    const head = cw.settle_knob
      ? `<div class="tiny a">Measuring the effect of your ${fmt.esc(cw.settle_knob)} change… (fresh audio only, ~${cw.settle_s} s)</div>`
      : !cw.seconds ? '<div class="tiny dim">Listening: tips appear after ~10 s of audio, judged over the last 45 s.</div>'
      : '<div class="tiny dim">Based on the last 45 s · a tip appears only if it holds up for ~20 s and stays at least a minute</div>';
    tipBox.innerHTML = head + (adv.map((a, i) => `<div class="tip-card ${i === 0 ? 'top' : ''}">
      <span class="x" data-dismiss="${a.id}" title="dismiss 2 min">✕</span><div class="ctl">${i === 0 ? '▶ NEXT: ' : ''}${fmt.esc(a.control)}</div>
      <div class="act">${fmt.esc(a.action)}</div><div class="why">${fmt.esc(a.why)}</div></div>`).join('') ||
      (cw.seconds ? '<div class="dim small">No suggestions: reception looks as good as the settings allow. Keep listening!</div>' : ''));
    $$('#coachtips [data-dismiss]').forEach(x => x.onclick = () => { tipBox.dataset.sig = ''; post('/coach/dismiss/' + x.dataset.dismiss); });
  }
  // knob-move detection: "did you just turn TREBLE down?"
  const kp = c.knob_prompt;
  const kpBox = $('#knobprompt');
  const kpKey = kp ? String(kp.id) : '';
  if (kpBox.dataset.k !== kpKey) {
    kpBox.dataset.k = kpKey;
    const nm = kp ? ((prof?.controls || {})[kp.knob]?.label || kp.knob.toUpperCase()) : '';
    kpBox.innerHTML = kp ? `<span>Did you just turn <b class="a">${nm} ${kp.dir > 0 ? 'UP' : 'DOWN'}</b>?</span>
      <button data-y="1">YES</button><button data-y="0">NO</button>` : '';
    kpBox.querySelectorAll('[data-y]').forEach(b => b.onclick = async () => {
      const r = await post('/coach/knob', { id: kp.id, yes: b.dataset.y === '1' });
      if (r.radio) { radio = r.radio; renderRadio(); }
      if (b.dataset.y === '1') toast('Noted: DX-HQ will measure whether it helped and learn from it', 'ok');
    });
  }
  // experiment / sweep
  const e = c.experiment, s = c.sweep;
  let html = '';
  if (e) {
    html += `<div class="alert ${e.phase === 'done' ? (e.keep ? 'good' : 'warn') : ''}">A/B: ${fmt.esc(e.msg)}</div><div class="row">`;
    if (e.phase === 'change') html += '<button class="warn" id="exp-done">DONE — MEASURE</button>';
    html += `<button id="exp-x">${e.phase === 'done' ? 'CLOSE' : 'CANCEL'}</button></div>`;
  }
  if (s) {
    html += `<div class="alert ${s.phase === 'done' ? 'good' : ''}">SWEEP: ${fmt.esc(s.msg)}</div><div class="row">`;
    if (s.phase === 'wait') html += '<button class="warn" id="sw-m">MEASURE</button>';
    html += `<button id="sw-x">${s.phase === 'done' ? 'CLOSE' : 'CANCEL'}</button></div>`;
    if (Object.keys(s.results || {}).length) html += '<svg id="polar" width="200" height="200" style="display:block;margin:6px auto"></svg>';
  }
  const box = $('#expbox');
  if (box.dataset.h !== html) {
    box.innerHTML = html; box.dataset.h = html;
    $('#exp-done') && ($('#exp-done').onclick = () => post('/coach/experiment/done'));
    $('#exp-x') && ($('#exp-x').onclick = () => post('/coach/experiment/cancel'));
    $('#sw-m') && ($('#sw-m').onclick = () => post('/coach/sweep/measure'));
    $('#sw-x') && ($('#sw-x').onclick = () => post('/coach/sweep/cancel'));
    if (s && $('#polar')) drawPolar(s.results, s.best);
  }
  // sparkline
  const cv = $('#sqispark');
  const hist = c.sqi_history || [];
  const hsig = hist.length + ':' + hist[hist.length - 1];
  const { w, h, ctx } = fitCanvas(cv);
  if (cv._sig === hsig + w) return;          // unchanged: keep what is drawn
  cv._sig = hsig + w;
  ctx.clearRect(0, 0, w, h);
  if (hist.length > 1) {
    ctx.beginPath();
    hist.forEach((v, i) => { const x = i / (hist.length - 1) * w, y = h - v / 100 * h; i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    ctx.strokeStyle = tc('#39ff8f'); ctx.lineWidth = 1.5; ctx.stroke();
  }
}

function drawPolar(results, best) {
  const svg = d3.select('#polar'), R = 85, cx = 100, cy = 100;
  svg.selectAll('*').remove();
  [0.33, 0.66, 1].forEach(f => svg.append('circle').attr('cx', cx).attr('cy', cy).attr('r', R * f).attr('fill', 'none').attr('stroke', tc('#12394a')));
  const pts = Object.entries(results).map(([hd, v]) => [+hd, v]).sort((a, b) => a[0] - b[0]);
  const xy = ([hd, v]) => [cx + Math.sin(hd * Math.PI / 180) * R * v / 100, cy - Math.cos(hd * Math.PI / 180) * R * v / 100];
  svg.append('path').attr('d', d3.line()(pts.map(xy)) + (pts.length > 2 ? 'Z' : '')).attr('fill', 'rgba(57,255,143,.15)').attr('stroke', tc('#39ff8f'));
  pts.forEach(p => svg.append('circle').attr('cx', xy(p)[0]).attr('cy', xy(p)[1]).attr('r', 3).attr('fill', p[0] === best ? tc('#ffb627') : tc('#39ff8f')));
  ['N', 'E', 'S', 'W'].forEach((t, i) => svg.append('text').attr('x', cx + Math.sin(i * Math.PI / 2) * (R + 9)).attr('y', cy - Math.cos(i * Math.PI / 2) * (R + 9) + 4)
    .attr('fill', tc('#5f8b99')).attr('font-size', 10).attr('text-anchor', 'middle').text(t));
}

// ------------------------------------------------------------------ identify / record
export function altOf(c) {
  return { station: c.station, schedule_id: c.id, confidence: c.confidence, language: c.language, country: c.country,
           site: c.site, lat: c.lat, lon: c.lon, freq_khz: c.freq_khz, on_air: c.on_air, path: c.path?.state };
}
function candToLog(c) {
  return { station: c.station, country: c.country, language: c.language, site: c.site, lat: c.lat, lon: c.lon, schedule_id: c.id, freq_khz: c.freq_khz };
}
// language heard: from 🗣 LANGUAGE (Whisper language-ID) or the AI EAR's last check if recent
let heardLang = null;      // {lang, name, prob, src, ts}
function currentLang() {
  const e = lastSmart?.ear;
  const fresh = l => l && Date.now() / 1000 - l.ts < 180;
  if (fresh(heardLang)) return heardLang;
  if (fresh(e) && e.lang && (e.speech_share ?? 0) >= 0.25) return { lang: e.lang, name: e.lang, prob: 0, src: 'AI EAR', ts: e.ts, weak: true };
  return null;
}
async function detectLanguage() {
  $('#id-lang').textContent = 'listening for the language…';
  try {
    const r = await post('/ai/language');
    heardLang = { lang: r.lang, name: r.name, prob: r.prob, src: 'Whisper', ts: r.ts, top: r.top };
    $('#id-lang').innerHTML = `heard <b class="${r.prob >= 0.6 ? 'g' : 'a'}">${fmt.esc(r.name)}</b> ${Math.round(r.prob * 100)}%`
      + (r.top?.length > 1 ? ` <span class="dim">(${r.top.slice(1, 3).map(([k, p]) => `${k} ${Math.round(p * 100)}%`).join(', ')})</span>` : '');
    if (radio?.freq_khz) identify();
  } catch (e) { $('#id-lang').textContent = 'language: ' + e.message; }
}
let lastSmart = null;

async function identify() {
  const f = radio?.freq_khz;
  if (!f) { toast('Enter the frequency in the radio settings first', 'err'); return; }
  $('#idlist').innerHTML = '<span class="dim">Scanning schedules…</span>';
  const L = currentLang();
  const cands = await api('/identify?freq=' + f + (L ? `&language=${encodeURIComponent(L.lang)}&lang_prob=${L.weak ? 0.5 : L.prob}` : ''));
  // nothing is assumed: the most likely station is only a suggestion until you pick one. A station you already
  // picked on this frequency stays picked when the list is refreshed (🗣 LANGUAGE re-ranks it, for example).
  const prev = topCandidate && Math.abs((topCandidate.freq_khz || 0) - f) <= freqTol(f) ? topCandidate : null;
  const same = c => prev && ((prev.id != null && c.id === prev.id) || (c.station === prev.station && c.site === prev.site));
  topCandidate = prev ? (cands.find(same) || prev) : null;
  lastCands = cands;
  candsFreq = f;
  $('#idnote').innerHTML = idVerdict(cands, L);
  $('#idlist').innerHTML = cands.length ? cands.slice(0, 10).map((c, i) => `<div class="chip" data-i="${i}"
      title="${fmt.esc(`${c.language} · ${c.site} · ${fmt.km(c.distance_km)} · listed by ${(c.sources || [c.source]).join(', ')}${(c.also_known_as || []).length ? `\nalso listed as: ${c.also_known_as.join(' · ')}` : ''}\n${c.why.join('\n')}\nClick to select this station; ✎ log it, ⟿ animate its path, ⏱ listening window`)}">
      <span class="chiptxt"><b class="${fmt.scoreClass(c.confidence)}">${fmt.n(c.confidence, 0)}%</b> ${fmt.esc(c.station)} <span class="dim">${fmt.esc(c.country)} · ${fmt.khz(c.freq_khz)}${c.on_air ? '' : ' · off sched'}</span></span>
      ${verdictBadge(c.path)}
      <span class="chipbtns"><button data-act="log" title="capture the signal and log as this station">✎</button><button data-act="path" title="animate the propagation path" ${c.lat == null ? 'disabled' : ''}>⟿</button><button data-act="win" title="listening window: when is it on air with the path open?" ${c.lat == null ? 'disabled' : ''}>⏱</button></span></div>`).join('')
    : '<span class="dim">No schedule entries near this frequency. Log it with your own notes!</span>';
  if (topCandidate) { const i = cands.slice(0, 10).indexOf(topCandidate); if (i >= 0) $(`#idlist [data-i="${i}"]`)?.classList.add('sel'); }
  renderPick();
  $$('#idlist [data-i]').forEach(el => el.onclick = ev => {
    const c = cands[+el.dataset.i];
    const act = ev.target.closest('button')?.dataset.act;
    if (act === 'path') return openPath(c);
    if (act === 'win') return showWindow(c);
    topCandidate = c;
    $$('#idlist .chip').forEach(x => x.classList.toggle('sel', x === el));
    renderPick();
    if (act === 'log') captureAndLog(c);
    else toast(`Selected ${c.station}: REC and ✎ LOG IT will use it`);
  });
}
// the station you picked stays shown (and used by REC and ✎ LOG IT) until you change frequency or clear it
function renderPick() {
  const el = $('#idpick');
  if (!el) return;
  const c = topCandidate;
  el.innerHTML = c ? `<span class="g">✓ SELECTED:</span> <b>${fmt.esc(c.station)}</b> <span class="dim">${fmt.esc(c.country || '')} · ${fmt.khz(c.freq_khz)}</span>
    <button id="idpick-x" title="clear the selection (✎ LOG IT then lists every candidate)">✕</button>` : '';
  if (c) $('#idpick-x').onclick = () => { topCandidate = null; $$('#idlist .chip').forEach(x => x.classList.remove('sel')); renderPick(); };
}
let lastCands = [];
let candsFreq = null;     // the frequency the candidate list was made for
const freqTol = f => (f <= 1710 ? 1.0 : 3.0);
// A new frequency means a new station: forget the old candidates and any station you clicked.
function dropStaleCandidates(f) {
  if (candsFreq == null || Math.abs(f - candsFreq) <= freqTol(candsFreq)) return;
  topCandidate = null; lastCands = []; candsFreq = null; renderPick();
  $('#idlist').innerHTML = '<span class="dim">Frequency changed: press ⌖ IDENTIFY for this frequency.</span>';
  $('#idnote').innerHTML = '';
}

// How clear is the pick? Ambiguous when the top two are close or everything is weak; flags off-schedule cases.
export function idAssess(cands) {
  const [a, b] = cands;
  if (!a) return { ambiguous: false, close: [], noneOnAir: false };
  const close = cands.filter(c => c.confidence >= a.confidence / 1.5 && c.confidence > 0).slice(0, 5);
  return { ambiguous: close.length > 1 || a.confidence < 25, close, noneOnAir: !cands.slice(0, 5).some(c => c.on_air), top: a, second: b };
}
function idVerdict(cands, L) {
  if (!cands.length) return '';
  const A = idAssess(cands);
  const parts = [];
  if (L) parts.push(`<span class="c">language: ${fmt.esc(L.name)}${L.prob ? ' ' + Math.round(L.prob * 100) + '%' : ''} (${L.src})</span>`);
  else parts.push('<span class="dim">tip: press 🗣 LANGUAGE to use the broadcast language</span>');
  if (A.noneOnAir) parts.push('<b class="a">none of these is scheduled right now</b> <span class="dim">(irregular / extended / unlisted broadcast, or a schedule change)</span>');
  if (A.ambiguous) parts.push(`<b class="a">AMBIGUOUS</b> <span class="dim">${A.close.length > 1 ? `top ${A.close.length} within 1.5×` : `best only ${fmt.n(A.top.confidence, 0)}%`}: logging will default to TENTATIVE with the others as alternates</span>`);
  else parts.push(`<b class="g">clear pick:</b> ${fmt.esc(A.top.station)}`);
  return parts.join(' · ');
}
// Freeze the last 30 s of the signal (raw + cleaned waterfall, SQI stats, SINPO suggestion, radio + filter
// settings as they are right now) and carry it, with the station, into the LOG form.
// Which recordings will go with the log: unattached takes on this frequency in the last 20 min + the running one.
let pendingRecs = null;
export async function refreshPending() {
  try {
    pendingRecs = await api('/recordings/pending?freq=' + (radio?.freq_khz || 0));
  } catch { return null; }
  const p = pendingRecs, el = $('#recattach');
  const n = p.recent.length, a = p.active;
  const parts = [];
  if (a) parts.push(a.log_id ? `<span class="g">● take → log #${a.log_id} on stop</span>`
    : a.matches ? '<span class="a">● take will attach to your log</span>' : '<span class="r">● take is on another frequency</span>');
  if (n) parts.push(`<span class="g">🎙 ${n} take${n > 1 ? 's' : ''} ready to attach</span>`);
  el.innerHTML = parts.join(' · ');
  el.title = (n ? p.recent.map(r => `#${r.id} ${r.file} (${r.duration_s.toFixed(0)} s, ${r.ago_min} min ago)`).join('\n') + '\n' : '')
    + `Pressing ✎ LOG IT attaches these to the log entry (you can untick any in the LOG form).`;
  return p;
}

export async function captureAndLog(c) {
  let cap = null;
  const tuned = radio?.freq_khz || 0;
  // never carry another frequency's station. The SELECTED one is kept as long as it is still shown: changing
  // frequency clears it (dropStaleCandidates), but fine-tuning a kHz or two while recording does not.
  if (c && c !== topCandidate && tuned && Math.abs((c.freq_khz || 0) - tuned) > freqTol(tuned)) c = null;
  if (candsFreq != null && tuned && Math.abs(tuned - candsFreq) > freqTol(candsFreq)) { lastCands = []; candsFreq = null; }
  const recs = await refreshPending();
  try {
    cap = await post('/capture', { freq_khz: radio?.freq_khz || null, station: c?.station, country: c?.country, schedule_id: c?.id });
    toast(`Signal captured: last ${cap.seconds.toFixed(0)} s, SQI avg ${fmt.n(cap.sqi_avg, 0)}`, 'ok');
  } catch (e) { toast('Signal capture failed: ' + e.message, 'err'); }
  // with no station chosen, only the frequency carries over and the LOG form lists every candidate to pick from.
  // If the pick was ambiguous, the entry starts as TENTATIVE with the other close candidates as alternates.
  const A = idAssess(lastCands);
  const L = currentLang();
  const alternates = c && A.ambiguous ? A.close.filter(x => x !== c).map(altOf) : [];
  bus.emit('prefill-log', {
    freq_khz: radio?.freq_khz || '', ...(c ? candToLog(c) : { station: '', country: '', language: '', site: '', lat: '', lon: '', schedule_id: '' }),
    capture: cap, id_status: c ? (A.ambiguous ? 'tentative' : 'probable') : undefined, alternates, recordings: recs,
    language_heard: L ? `${L.name}${L.prob ? ' ' + Math.round(L.prob * 100) + '%' : ''} (${L.src})` : undefined,
  });
  bus.emit('goto', 'log');
}
async function toggleRec() {
  if ($('#recbtn').classList.contains('rec')) {
    const r = await post('/record/stop');
    if (r.ok) {
      toast(`Saved ${r.recording.path} (${r.recording.duration_s}s)` + (r.linked_log ? ` · ✓ attached to log #${r.linked_log}` : ' · ready to attach: press ✎ LOG IT'), 'ok');
      bus.emit('recordings-changed'); bus.emit('log-changed');
      refreshPending();
    }
  } else {
    const c = topCandidate || {};
    const r = await post('/record/start', { freq_khz: radio?.freq_khz || null, station: c.station || '', lat: c.lat, lon: c.lon });
    toast('Recording…' + (c.station ? ' as ' + c.station : ' (no station selected)') + ' · snapshot captured' + (r.saved_previous ? ` · previous take saved as #${r.saved_previous.id}` : ''));
    refreshPending();
  }
}
