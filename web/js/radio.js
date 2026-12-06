import { $, $$, api, bus, fmt, modal, post, state, toast } from './core.js';
import { radioCatalog } from './profile.js';

// Reception tips per control. Only the controls the operator's radio has are shown (SYSTEM → RADIO & CONTROLS).
const TIPS = {
  rf_gain: 'Max for weak daytime DX; back off 2–3 steps on crowded evening bands, when static crashes dominate, or when a big antenna overloads the receiver (stations appearing where they shouldn\'t).',
  volume: 'Headphone-jack users: set it so the DX-HQ input meter sits mid-scale (peaks around −10 dBFS) and never clips. With a fixed line out, leave it alone.',
  bass: 'Down to reduce hum, buzz and rumble below the voice.',
  treble: 'Down to tame hiss; up a step when a clean signal sounds muffled.',
  tone: 'Darker to hide hiss on weak signals, brighter for clean, strong stations.',
  bandwidth: 'Narrower when a neighbour whistles or splatters; wider for strong, clean stations and music.',
  agc: 'Slow usually rides shortwave fading more smoothly; fast recovers quicker after static crashes.',
  attenuator: 'On when very strong signals overload the receiver at night (mushy audio, stations everywhere). Off for weak DX.',
  preamp: 'On for weak signals on a quiet band; off when the band is busy or noisy (it amplifies noise and overload too).',
  dx_local: 'DX for weak stations. LOCAL when strong signals overload the radio (mushy audio, stations appearing everywhere).',
  antenna_select: 'Compare antennas on the same station: DX-HQ records which one was in use for every log.',
  ferrite_rotate: 'MW (AM) uses the internal ferrite bar: broadside = loudest, end-on = null. Use the null to reject an interfering station; the COACH ROTATE SWEEP finds both.',
};
const GENERAL = [
  ['FINE TUNING', 'Step ±1 kHz either side: some stations are slightly off-frequency, and moving away from an interfering neighbour can help (if your radio allows fine steps).'],
  ['SSB', 'Without SSB/BFO, utility and amateur SSB signals sound like garbled “Donald Duck” audio. That is normal and not a fault.'],
  ['AUDIO CABLE', 'Line out or headphone jack → computer input. Add a ground-loop isolator if you hear hum or a whine that changes when you touch the cable.'],
  ['STORMS', 'Disconnect outdoor antennas during thunderstorms (or use a grounded lightning arrestor).'],
];
// Antenna build notes per antenna type
const ANT_NOTES = {
  telescopic: ['Extend fully for SW; on MW the whip does little (the ferrite bar does the work).', 'Stand near a window, away from chargers, LED lamps, TVs and routers.', 'Clip a few metres of wire to the whip tip for an easy boost; watch for overload on strong stations.'],
  wire: ['Use a non-resonant length with a 9:1 unun (e.g. 29, 35.5, 41, 58, 71 or 84 ft / 9, 11, 12.5, 17.7, 21.6 or 25.6 m).', 'Common-mode choke at the radio end (8–12 turns of coax through a type-31/43 ferrite): often the #1 noise fix.', 'Ground or counterpoise wire on the unun ground lug.', 'Run it high, straight and away from house wiring and electronics.'],
  longwire: ['Longer wires bring more MW/low-SW signal but also more noise and overload: use RF GAIN / attenuator / LOCAL as needed.', 'A 9:1 unun and a good ground make a big difference.', 'Disconnect in storms.'],
  loop_passive: ['Directional on MW and low SW: turn it to peak the station or null interference.', 'Tune the loop capacitor for maximum noise on an empty channel, then find your station.', 'Indoors it often beats a wire because it picks up less local electrical noise.'],
  loop_active: ['Mount it away from the house (even a few metres helps) and feed it with coax plus a choke.', 'The amplifier can overload on strong local stations: use its gain control or the radio\'s attenuator.', 'Rotate it to null local noise sources.'],
  ferrite: ['Rotate the radio: broadside is loudest, end-on is the null.', 'Move the radio around the room: a metre can change noise dramatically.', 'Try a passive loop placed next to the radio (inductive coupling, no wires).'],
  dipole: ['Cut for the band you listen to most, or use a fan dipole for several bands.', 'Feed with coax and a 1:1 current balun / choke.', 'Broadside directions are favoured: orient it toward your target regions.'],
  vertical: ['Omnidirectional: good all-round DX, but picks up more local noise than a loop.', 'Radials or a good ground are essential.'],
  sdr: ['Use the antenna advice for your physical antenna; in the SDR software keep the gain just below where the noise floor jumps.', 'Route the SDR audio to DX-HQ with a virtual audio cable (VB-CABLE / BlackHole).'],
  other: ['Keep the antenna away from household electronics; a common-mode choke on the feed line is often the biggest noise improvement.'],
};
const NOISE_HUNT = 'Noise hunt: tune an empty frequency, watch the NOISE value on RECEIVE, and switch devices or breakers off one at a time.';

export function init() {
  $('#preset-save').onclick = () => prompt_('SAVE CURRENT RADIO SETTINGS AS PRESET');
  $('#ant-new').onclick = () => editAnt({ name: '', kind: state.config?.antenna?.type || '', active: true });
  bus.on('profile-changed', () => { if ($('#t-radio').classList.contains('active')) onShow(); });
}
export async function onShow() {
  state.config = await api('/config');
  renderRef(); loadPresets(); loadAnts(); loadAnalytics();
}

function renderRef() {
  const c = state.config, r = c.radio || {}, ctl = r.controls || {};
  const has = Object.keys(ctl).filter(k => ctl[k].has);
  $('#radio-title').textContent = `${(r.model || 'YOUR RADIO').toUpperCase()} // QUICK REFERENCE`;
  $('#preset-title').textContent = `${(r.model || 'RADIO').toUpperCase()} SETTING PRESETS`;
  $('#etonref').innerHTML = (r.model ? '' : '<div class="alert">Describe your radio in SYSTEM → RADIO &amp; CONTROLS and this page fills in for it.</div>') +
    `<table>${has.map(k => `<tr><td class="c">${fmt.esc(ctl[k].label)}${ctl[k].coach ? '' : ' <span class="dim tiny">(log only)</span>'}</td><td>${fmt.esc(TIPS[k] || '')}</td></tr>`).join('')}
      ${GENERAL.filter(([k]) => !(k === 'SSB' && r.has_ssb)).map(([k, v]) => `<tr><td class="c">${k}</td><td>${fmt.esc(v)}</td></tr>`).join('')}</table>`;
  const a = c.antenna || {};
  radioCatalog().then(cat => {
    const notes = ANT_NOTES[a.type] || ANT_NOTES.other;
    $('#ant-title').textContent = `${(a.type ? cat.antenna_types[a.type] : 'ANTENNA').toUpperCase()} // BUILD NOTES`;
    $('#anttips').innerHTML = `<ol style="padding-left:18px;margin:0;line-height:1.6">${notes.map(n => `<li>${fmt.esc(n)}</li>`).join('')}
      <li>${fmt.esc(NOISE_HUNT)}</li><li>Compare antennas with the profiles above: DX-HQ records which profile was active for every log and quality sample.</li></ol>`;
  });
}

function prompt_(title) {   // non-blocking prompt via modal
  const body = modal(title, `<div class="row"><input id="pn" class="grow" placeholder="e.g. MW night DX"><button id="pok" class="warn">SAVE</button></div>`);
  body.querySelector('#pok').onclick = async () => {
    const name = body.querySelector('#pn').value.trim();
    if (!name) return;
    await post('/presets', { name });
    $('#modal').classList.remove('open'); toast('Preset saved', 'ok'); loadPresets();
  };
  body.querySelector('#pn').focus();
  return null;
}

function describeSettings(s) {
  const ctl = state.config?.radio?.controls || {};
  const parts = Object.keys(ctl).filter(k => ctl[k].has && s[k] != null && s[k] !== '').map(k => `${ctl[k].label} ${s[k]}`);
  if (s.freq_khz) parts.push(s.freq_khz + ' kHz');
  return parts.join(' · ') || '—';
}

async function loadPresets() {
  const ps = await api('/presets');
  $('#presets').innerHTML = ps.length ? '<table><tr><th>NAME</th><th>SETTINGS</th><th></th></tr>' + ps.map(p => {
    const s = JSON.parse(p.settings_json);
    return `<tr><td class="c">${fmt.esc(p.name)}</td><td class="tiny">${fmt.esc(describeSettings(s))}</td>
      <td style="white-space:nowrap"><button data-apply="${p.id}">APPLY</button> <button data-del="${p.id}" class="danger">✕</button></td></tr>`;
  }).join('') + '</table>' : '<div class="dim small">No presets yet: set your controls on RECEIVE, then SAVE CURRENT.</div>';
  $$('#presets [data-apply]').forEach(b => b.onclick = async () => {
    const p = ps.find(x => x.id === +b.dataset.apply);
    const s = JSON.parse(p.settings_json); delete s.band;
    await post('/radio', s); toast('Preset applied: set your radio to match', 'ok');
  });
  $$('#presets [data-del]').forEach(b => b.onclick = async () => { await api('/presets/' + b.dataset.del, { method: 'DELETE' }); loadPresets(); });
}

async function loadAnts() {
  const [as, cat] = await Promise.all([api('/antennas'), radioCatalog()]);
  const len = a => a.length_m ? `${a.length_m} m` : a.wire_ft ? `${a.wire_ft} ft` : '--';
  const det = a => [a.unun && `unun ${a.unun}`, a.coax_ft && `coax ${a.coax_ft} ft`, a.choke && 'choke', a.ground].filter(Boolean).join(' · ');
  $('#ants').innerHTML = as.length ? '<table><tr><th></th><th>NAME</th><th>TYPE</th><th>LENGTH</th><th>DETAILS</th><th></th></tr>' + as.map(a => `
    <tr><td>${a.active ? '<span class="lamp on" title="active"></span>' : ''}</td><td class="c">${fmt.esc(a.name)}</td><td>${fmt.esc(cat.antenna_types[a.kind] || a.kind || '--')}</td>
    <td>${len(a)}</td><td class="tiny">${fmt.esc(det(a))}${a.notes ? `<br><span class="dim">${fmt.esc(a.notes)}</span>` : ''}</td>
    <td style="white-space:nowrap">${a.active ? '' : `<button data-act="${a.id}">ACTIVATE</button>`} <button data-edit="${a.id}">EDIT</button> <button data-del="${a.id}" class="danger">✕</button></td></tr>`).join('') + '</table>'
    : '<div class="dim small">Add your antenna(s) so every log records which one was used, and the analytics below can compare them.</div>';
  $$('#ants [data-act]').forEach(b => b.onclick = async () => { await post('/antennas', { id: +b.dataset.act, active: true }); loadAnts(); });
  $$('#ants [data-edit]').forEach(b => b.onclick = () => editAnt(as.find(a => a.id === +b.dataset.edit)));
  $$('#ants [data-del]').forEach(b => b.onclick = async () => { await api('/antennas/' + b.dataset.del, { method: 'DELETE' }); loadAnts(); });
}
async function editAnt(a) {
  const cat = await radioCatalog();
  const body = modal(a.id ? 'EDIT ANTENNA' : 'NEW ANTENNA', `<form id="af" class="col">
    <div class="row"><div class="field grow"><label>NAME</label><input name="name" value="${fmt.esc(a.name || '')}" placeholder="e.g. Backyard end-fed wire"></div>
      <div class="field"><label>TYPE</label><select name="kind"><option value="">—</option>${Object.entries(cat.antenna_types).map(([k, v]) => `<option value="${k}" ${k === a.kind ? 'selected' : ''}>${fmt.esc(v)}</option>`).join('')}</select></div></div>
    <div class="row"><div class="field"><label>LENGTH m</label><input name="length_m" type="number" step="0.5" value="${a.length_m ?? ''}"></div>
      <div class="field"><label>UNUN / BALUN</label><input name="unun" value="${fmt.esc(a.unun || '')}" placeholder="e.g. 9:1"></div>
      <div class="field"><label>COAX ft</label><input name="coax_ft" type="number" value="${a.coax_ft ?? ''}"></div></div>
    <div class="field"><label>GROUND / COUNTERPOISE</label><input name="ground" value="${fmt.esc(a.ground || '')}" placeholder="e.g. 8 m counterpoise, ground rod"></div>
    <div class="field"><label>NOTES</label><input name="notes" value="${fmt.esc(a.notes || '')}" placeholder="routing, height, orientation…"></div>
    <label class="row"><input type="checkbox" name="choke" ${a.choke ? 'checked' : ''}> COMMON-MODE CHOKE INSTALLED</label>
    <label class="row"><input type="checkbox" name="active" ${a.active ? 'checked' : ''}> ACTIVE (used for new logs)</label>
    <button class="warn">SAVE</button></form>`);
  body.querySelector('#af').onsubmit = async e => {
    e.preventDefault();
    const f = e.target;
    const d = { id: a.id, name: f.name.value || 'Antenna', kind: f.kind.value, unun: f.unun.value, ground: f.ground.value, notes: f.notes.value,
      choke: f.choke.checked, active: f.active.checked, length_m: f.length_m.value ? +f.length_m.value : null, coax_ft: f.coax_ft.value ? +f.coax_ft.value : null };
    await post('/antennas', d); $('#modal').classList.remove('open'); loadAnts();
  };
}

async function loadAnalytics() {
  const [a, ex] = await Promise.all([api('/analytics'), api('/coach/stats')]);
  $('#analytics').innerHTML = `<div class="dim">${a.samples} quality samples collected (one every 10 s while audio runs).</div>
    <div class="grid" style="grid-template-columns:1fr 1fr 1fr;margin-top:6px">
    <div><h4>BEST SETTINGS PER BAND</h4><table><tr><th>BAND</th><th>SWITCH POSITIONS</th><th>n</th><th>AVG SQI</th></tr>${a.settings.slice(0, 30).map(r =>
      `<tr><td class="c">${r.band}</td><td class="tiny">${fmt.esc(r.setting)}</td><td>${r.n}</td><td class="${fmt.scoreClass(r.avg_sqi)}">${r.avg_sqi}</td></tr>`).join('')}</table></div>
    <div><h4>ANTENNA COMPARISON</h4><table><tr><th>BAND</th><th>ANTENNA</th><th>n</th><th>AVG SQI</th></tr>${a.antennas.map(r =>
      `<tr><td class="c">${r.band}</td><td>${fmt.esc(r.antenna)}</td><td>${r.n}</td><td class="${fmt.scoreClass(r.avg_sqi)}">${r.avg_sqi}</td></tr>`).join('')}</table></div>
    <div><h4>A/B EXPERIMENT RESULTS</h4><table><tr><th>BAND</th><th>CONTROL</th><th>CHANGE</th><th>n</th><th>ΔSQI</th></tr>${ex.map(r =>
      `<tr><td class="c">${r.band}</td><td>${fmt.esc(r.control)}</td><td class="tiny">${fmt.esc(r.change)}</td><td>${r.n}</td><td class="${r.avg_delta > 0 ? 'g' : 'r'}">${r.avg_delta > 0 ? '+' : ''}${r.avg_delta}</td></tr>`).join('')}</table></div></div>`;
}
