import { $, $$, api, bus, c4, fmt, modal, newContact, post, state, toast } from './core.js';
import { renderCapture } from './capview.js';
import { openPath, showWindow, verdictBadge } from './propwin.js';
const altOf = c => ({ station: c.station, schedule_id: c.id, confidence: c.confidence, language: c.language, country: c.country,
  site: c.site, lat: c.lat, lon: c.lon, freq_khz: c.freq_khz, on_air: c.on_air, path: c.path?.state });

const STATUS_BADGE = { verified: '<span class="g" title="verified ID: heard the station identify">✓</span>',
  probable: '', tentative: '<span class="a" title="tentative: not sure which station (not counted in totals)">?</span>',
  unidentified: '<span class="r" title="unidentified (not counted in totals)">UNID</span>' };

let logs = [];

// A hand-off (✎ LOG IT on RECEIVE, LOG on DATABASE) can arrive before this page has ever been opened. Listen from
// the start and keep the latest one until init() has built the form, so the picked station is never dropped.
let ready = false, queued = null;
bus.on('prefill-log', d => { if (ready) prefill(d); else queued = d; });

export function init() {
  const f = $('#logform');
  $('#lf-now').onclick = () => { f.ts_utc.value = new Date().toISOString().slice(0, 16); };
  $('#lf-now').click();
  $('#lf-cands').onclick = () => cands(parseFloat(f.freq_khz.value));
  f.onsubmit = save;
  // several people share DX-HQ: remember who is logging on this browser
  f.logger.value = localStorage.getItem('dx.logger') || state.config?.operator?.default_logger || '';
  bus.on('operator-changed', o => { if (!f.logger.value) f.logger.value = o.default_logger || ''; });
  f.logger.onchange = () => localStorage.setItem('dx.logger', f.logger.value.trim());
  $('#logq').oninput = () => { clearTimeout($('#logq')._t); $('#logq')._t = setTimeout(load, 250); };
  $('#lf-capnow').onclick = async () => {
    try {
      const cap = await post('/capture', { freq_khz: parseFloat(f.freq_khz.value) || null, station: f.station.value || undefined });
      setCapture(cap, true);
      toast(`Signal captured: last ${cap.seconds.toFixed(0)} s`, 'ok');
    } catch (e) { toast('Capture failed: ' + e.message, 'err'); }
  };
  $('#lf-capx').onclick = () => setCapture(null);
  $('#lf-recsrefresh').onclick = loadPendingRecs;
  f.freq_khz.addEventListener('change', () => {
    loadPendingRecs();
    if (candListFreq != null && +f.freq_khz.value !== candListFreq) { $('#lf-candlist').innerHTML = ''; candListFreq = null; candReq++; }
  });
  bus.on('recordings-changed', loadRecs);
  bus.on('transcript', () => loadRecs());
  bus.on('log-changed', () => { recentAt = 0; });
  stationPicker(f);
  load(); loadRecs();
  ready = true;
  if (queued) { const d = queued; queued = null; prefill(d); }
}

// Station dropdown: your recently logged stations, shown as soon as you click the box (even when a name is
// already filled in, which the browser's own autocomplete refuses to do). Ones logged on this frequency first.
let recent = [], recentAt = 0;
async function recentStations() {
  if (Date.now() - recentAt > 30000) {
    try { recent = await api('/log?limit=500'); recentAt = Date.now(); } catch { /* keep the last list */ }
  }
  const seen = new Map();
  for (const e of [...recent].sort((a, b) => String(b.ts_utc).localeCompare(String(a.ts_utc)))) {
    if (e.station && !seen.has(e.station.toLowerCase())) seen.set(e.station.toLowerCase(), e);
  }
  return [...seen.values()];
}
function stationPicker(f) {
  const inp = f.station, box = $('#lf-stpick');
  let items = [], hi = -1, typed = false;
  const close = () => { box.classList.add('hidden'); hi = -1; };
  const pick = e => {
    f.station.value = e.station;
    for (const k of ['country', 'language', 'site', 'lat', 'lon']) if (e[k] != null && e[k] !== '') f[k].value = k === 'lat' || k === 'lon' ? c4(e[k]) : e[k];
    f.schedule_id.value = '';
    close();
    inp.dispatchEvent(new Event('change', { bubbles: true }));
  };
  const show = async () => {
    const all = await recentStations();
    const q = typed ? inp.value.trim().toLowerCase() : '';           // on click: everything; while typing: filter
    const fq = parseFloat(f.freq_khz.value) || 0, tol = fq <= 1710 ? 1 : 3;
    const onF = e => fq && Math.abs((e.freq_khz || 0) - fq) <= tol;
    items = all.filter(e => !q || e.station.toLowerCase().includes(q) || (e.country || '').toLowerCase().includes(q))
      .sort((a, b) => onF(b) - onF(a)).slice(0, 14);
    if (!items.length) return close();
    box.innerHTML = items.map((e, i) => `<div class="opt${i === hi ? ' hi' : ''}" data-i="${i}"><b>${fmt.esc(e.station)}</b>
      <span class="dim">${fmt.esc(e.country || '')} · ${fmt.khz(e.freq_khz)} kHz · ${fmt.esc(String(e.ts_utc || '').slice(0, 10))}</span>${onF(e) ? ' <span class="g">this freq</span>' : ''}</div>`).join('');
    box.querySelectorAll('.opt').forEach(o => o.onmousedown = ev => { ev.preventDefault(); pick(items[+o.dataset.i]); });
    box.classList.remove('hidden');
  };
  inp.addEventListener('focus', () => { typed = false; show(); });
  inp.addEventListener('click', () => { if (box.classList.contains('hidden')) { typed = false; show(); } });
  inp.addEventListener('input', () => { typed = true; hi = -1; show(); });
  inp.addEventListener('blur', () => setTimeout(close, 120));
  inp.addEventListener('keydown', ev => {
    if (box.classList.contains('hidden')) { if (ev.key === 'ArrowDown') { typed = false; show(); } return; }
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
      ev.preventDefault();
      hi = (hi + (ev.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
      box.querySelectorAll('.opt').forEach((o, i) => o.classList.toggle('hi', i === hi));
    } else if (ev.key === 'Enter' && hi >= 0) { ev.preventDefault(); pick(items[hi]); }
    else if (ev.key === 'Escape') close();
  });
}
export function onShow() { load(); loadRecs(); }

function prefill(d) {
  const f = $('#logform');
  f.ts_utc.value = new Date().toISOString().slice(0, 16);
  const handoff = 'capture' in d;        // a fresh LOG IT from RECEIVE: start a clean entry (notes are kept)
  if (handoff) {
    for (const k of ['station', 'country', 'language', 'site', 'lat', 'lon', 'schedule_id', 'recording_id', 'language_heard']) f[k].value = '';
    f.id_status.value = 'probable';
    setAlts([]);
  }
  // any candidate list on screen belongs to the previous frequency / entry
  if (handoff || (d.freq_khz && +d.freq_khz !== candListFreq)) { $('#lf-candlist').innerHTML = ''; candListFreq = null; candReq++; }
  for (const k of ['freq_khz', 'station', 'country', 'language', 'site', 'lat', 'lon', 'schedule_id', 'recording_id', 'id_status', 'language_heard']) {
    if (d[k] !== undefined && d[k] !== null && f[k]) f[k].value = k === 'lat' || k === 'lon' ? c4(d[k]) : d[k];
  }
  if (d.alternates !== undefined) setAlts(d.alternates);
  if (d.recordings !== undefined) setRecs(d.recordings);
  else if (d.freq_khz) loadPendingRecs();
  if ('capture' in d) setCapture(d.capture, true);
  if (d.freq_khz && !d.station) cands(+d.freq_khz);
}

// Alternates: other stations this catch could have been (kept with the entry; promote one if it turns out right)
let alts = [];
function setAlts(list) {
  alts = (list || []).filter(a => a && a.station);
  const f = $('#logform');
  f.alternates.value = JSON.stringify(alts);
  const box = $('#lf-alts');
  if (!alts.length) { box.innerHTML = ''; return; }
  box.innerHTML = `<div class="tiny a">ALSO POSSIBLE (saved with the entry):</div>` + alts.map((a, i) =>
    `<div class="tiny row" data-i="${i}">${fmt.n(a.confidence ?? 0, 0)}% · <b>${fmt.esc(a.station)}</b>
       <span class="dim">${fmt.esc(a.language || '')} · ${fmt.esc(a.country || '')}${a.on_air === false ? ' · not scheduled now' : ''}</span>
       <button data-act="swap" title="Use this one as the station instead (the current one becomes an alternate)">⇄ USE</button>
       <button data-act="drop" title="Rule it out">✕</button></div>`).join('');
  box.querySelectorAll('[data-i]').forEach(el => el.onclick = ev => {
    const i = +el.dataset.i, act = ev.target.closest('button')?.dataset.act;
    if (act === 'drop') { alts.splice(i, 1); setAlts(alts); }
    if (act === 'swap') {
      const a = alts[i];
      const cur = f.station.value ? { station: f.station.value, country: f.country.value, language: f.language.value, site: f.site.value,
        lat: f.lat.value ? +f.lat.value : null, lon: f.lon.value ? +f.lon.value : null, schedule_id: f.schedule_id.value ? +f.schedule_id.value : null } : null;
      alts.splice(i, 1, ...(cur ? [cur] : []));
      prefill({ station: a.station, country: a.country || '', language: a.language || '', site: a.site || '', lat: a.lat ?? '', lon: a.lon ?? '', schedule_id: a.schedule_id ?? '' });
      setAlts(alts);
    }
  });
}

// Recordings that go with this entry: ticked takes are attached explicitly on save; a running take is
// tagged with the new entry and attaches the moment you stop it.
let recSel = { recent: [], active: null };
async function loadPendingRecs() {
  const f = $('#logform').freq_khz.value;
  try { setRecs(await api('/recordings/pending?freq=' + (parseFloat(f) || 0))); } catch { /* offline */ }
}
function setRecs(p) {
  recSel = p || { recent: [], active: null };
  const box = $('#lf-recs');
  const rows = recSel.recent.map(r => `<label class="row tiny" style="gap:6px"><input type="checkbox" data-rid="${r.id}" checked>
      <b>#${r.id}</b> ${fmt.esc(r.file)} <span class="dim">${r.duration_s.toFixed(0)} s · ${r.ago_min} min ago</span>
      ${r.analysis ? anaBadge(r.analysis) : `<button type="button" data-ana="${r.id}" class="tiny" title="measure the signal in this recording">📈 ANALYZE</button>`}</label>`);
  const a = recSel.active;
  if (a) rows.push(`<label class="row tiny" style="gap:6px"><input type="checkbox" id="lf-recactive" ${a.matches ? 'checked' : ''}>
      <span class="a">● still recording</span> ${fmt.esc(a.file)} <span class="dim">${a.elapsed_s.toFixed(0)} s so far: attaches when you press ■</span></label>`);
  box.innerHTML = rows.length
    ? `<div class="tiny g">🎙 ${recSel.recent.length + (a && a.matches ? 1 : 0)} recording(s) will be attached to this entry</div>` + rows.join('')
    : '<span class="dim tiny">No recent recordings on this frequency (last 20 min). Press ● REC on RECEIVE to record one.</span>';
  box.querySelectorAll('input[data-rid], #lf-recactive').forEach(cb => cb.onchange = () => {
    const n = box.querySelectorAll('input[data-rid]:checked').length + ($('#lf-recactive')?.checked ? 1 : 0);
    box.querySelector('.g').textContent = `🎙 ${n} recording(s) will be attached to this entry`;
  });
  box.querySelectorAll('[data-ana]').forEach(b => b.onclick = ev => { ev.preventDefault(); analyzeRec(+b.dataset.ana, b); });
}
export function anaBadge(a) {
  if (a.error) return `<span class="dim">${fmt.esc(a.error)}</span>`;
  const sp = a.speech_share != null ? ` · speech ${Math.round(a.speech_share * 100)}%` : '';
  return `<span class="${fmt.scoreClass(a.sqi_avg)}" title="${fmt.esc(`Measured from the recording (${a.source || ''}):
SQI avg ${a.sqi_avg} (min ${a.sqi_min}, max ${a.sqi_max}) · SNR ${a.snr_db} dB · noise ${a.noise_db} dB
content ${Object.entries(a.content || {}).map(([k, v]) => `${k} ${Math.round(v * 100)}%`).join(', ')}
program bandwidth ${a.program_bw_hz ?? '?'} Hz · hum ${a.hum_db} dB · clicks ${a.clicks_per_s}/s · fades ±${a.fade_db} dB` +
    (a.best_10s ? `\nbest 10 s starts at ${a.best_10s.start_s.toFixed(0)} s (SQI ${a.best_10s.sqi})` : ''))}">📈 SQI ${fmt.n(a.sqi_avg, 0)} (${fmt.n(a.sqi_min, 0)}–${fmt.n(a.sqi_max, 0)}) · SNR ${fmt.n(a.snr_db, 0)} dB${sp} · ${fmt.esc(a.content_main || '')}</span>`;
}
export async function analyzeRec(rid, btn) {
  if (btn) { btn.disabled = true; btn.textContent = 'analyzing…'; }
  await post(`/recordings/${rid}/analyze`);
  for (let i = 0; i < 120; i++) {
    await new Promise(r => setTimeout(r, 1500));
    const s = await api(`/recordings/${rid}/analyze`);
    if (s.status === 'done' && s.analysis) {
      if (btn) btn.outerHTML = anaBadge(s.analysis);
      const it = recSel.recent.find(r => r.id === rid); if (it) it.analysis = s.analysis;
      return s.analysis;
    }
    if (String(s.status).startsWith('error')) { toast('Analysis failed: ' + s.status, 'err'); if (btn) { btn.disabled = false; btn.textContent = '📈 ANALYZE'; } return null; }
  }
  return null;
}

const CAP_EMPTY = $('#capcard')?.innerHTML;
let sinpoAuto = '';   // the SINPO we filled in from measurements (replaced on recapture unless you edited it)
function setCapture(cap, fillSinpo = false) {
  const f = $('#logform');
  f.capture_id.value = cap?.id || '';
  if (!cap) { $('#capcard').innerHTML = CAP_EMPTY; return; }
  renderCapture($('#capcard'), cap);
  const code = cap.sinpo_suggested?.code;
  if (fillSinpo && code && (!f.sinpo.value || f.sinpo.value === sinpoAuto)) { f.sinpo.value = code; sinpoAuto = code; }
}

// Candidate cards: on-air status AND ionosphere verdict for that time; pick one, or animate / window it.
function candCards(list) {
  return list.slice(0, 10).map((c, i) =>
    `<div class="tip-card cand" data-i="${i}"><b>${fmt.esc(c.station)}</b> <span class="dim">${fmt.esc(c.country)} · ${fmt.esc(c.language)} · ${fmt.khz(c.freq_khz)}</span>
     <span class="${fmt.scoreClass(c.confidence)}" style="float:right">${fmt.n(c.confidence, 0)}%</span>
     <div class="tiny">${verdictBadge(c.path)} <span class="dim">${fmt.esc(c.site || '')} · ${fmt.km(c.distance_km)}</span></div>
     <div class="tiny dim">${c.why.map(fmt.esc).join(' · ')}</div>
     <div class="row tiny" style="margin-top:3px"><button data-act="pick">USE THIS STATION</button>
       <button data-act="path" ${c.lat == null ? 'disabled' : ''}>⟿ PATH</button><button data-act="win" ${c.lat == null ? 'disabled' : ''}>⏱ WINDOW</button></div></div>`).join('')
    || '<span class="dim">No schedule entries near this frequency.</span>';
}
function wireCands(box, list, onPick) {
  box.querySelectorAll('[data-i]').forEach(el => el.onclick = ev => {
    const c = list[+el.dataset.i];
    const act = ev.target.closest('button')?.dataset.act;
    if (act === 'path') { openPath(c); document.querySelector('#modal')?.classList.remove('open'); return; }
    if (act === 'win') return showWindow(c);
    if (act === 'pick') onPick(c);
  });
}

let candListFreq = null, candReq = 0;
async function cands(freq) {
  if (!freq) return toast('Enter a frequency first', 'err');
  const ts = $('#logform').ts_utc.value;
  const my = ++candReq;
  $('#lf-candlist').innerHTML = `<span class="dim">Checking schedules and the ionosphere for ${fmt.khz(freq)} kHz…</span>`;
  const list = await api(`/identify?freq=${freq}` + (ts ? `&t=${ts}:00` : ''));
  if (my !== candReq || +$('#logform').freq_khz.value !== +freq) return;     // a newer request / frequency won
  candListFreq = +freq;
  $('#lf-candlist').innerHTML = (list.length ? `<div class="tiny dim">Pick the station you actually heard on <b class="c">${fmt.khz(freq)} kHz</b> (the top one is only the most likely):</div>` : '') + candCards(list);
  wireCands($('#lf-candlist'), list, c => {
    // if the pick wasn't clear, keep the other close candidates as alternates and start as TENTATIVE
    const top = list[0]?.confidence || 0;
    const close = list.filter(x => x !== c && x.confidence >= top / 1.5 && x.confidence > 0).slice(0, 4);
    const ambiguous = close.length > 0 || top < 25;
    prefill({ station: c.station, country: c.country, language: c.language, site: c.site, lat: c.lat, lon: c.lon, schedule_id: c.id,
              id_status: ambiguous ? 'tentative' : 'probable', alternates: ambiguous ? close.map(altOf) : [] });
    $('#lf-candlist').innerHTML = '';
  });
}

async function save(e) {
  e.preventDefault();
  const f = e.target;
  const body = {};
  new FormData(f).forEach((v, k) => { if (v !== '') body[k] = v; });
  body.freq_khz = parseFloat(body.freq_khz);
  for (const k of ['lat', 'lon']) if (body[k] !== undefined) body[k] = c4(body[k]) === '' ? undefined : c4(body[k]);
  for (const k of ['schedule_id', 'recording_id']) if (body[k] !== undefined) body[k] = parseInt(body[k]);
  body.alternates = alts;
  body.recording_ids = [...$$('#lf-recs input[data-rid]:checked')].map(cb => +cb.dataset.rid);
  body.attach_active = !!$('#lf-recactive')?.checked;
  body.verified = body.id_status === 'verified';
  if (!body.station) body.id_status = 'unidentified';
  else if (body.id_status === 'unidentified') body.id_status = 'tentative';
  if (body.ts_utc) body.ts_utc = body.ts_utc + ':00';
  body.logger = (f.logger.value || '').trim();
  if (!body.logger) { toast('Enter who is logging (LOGGED BY, at the top)', 'err'); f.logger.focus(); return; }
  localStorage.setItem('dx.logger', body.logger);
  const btns = [...f.querySelectorAll('[type=submit]')];
  const labels = btns.map(b => b.textContent);
  btns.forEach(b => { b.disabled = true; b.textContent = 'SAVING…'; });
  try {
    const r = await post('/log', body);
    if (r.new_country) newContact('NEW COUNTRY', `${r.country} — ${r.station}`);
    else if (r.new_station) newContact('NEW CONTACT', `${r.station} · ${fmt.khz(r.freq_khz)} kHz`);
    else if (r.id_status === 'tentative' || r.id_status === 'unidentified')
      toast(`Logged as ${r.id_status.toUpperCase()}${r.station ? ': ' + r.station : ''}. Not counted until you confirm it (edit → ID STATUS)`, 'ok');
    else toast('Logged ' + r.station, 'ok');
    const nrec = r.linked_recordings?.length || 0;
    if (nrec || r.recording_pending)
      toast(`🎙 ✓ ${nrec} recording(s) attached to log #${r.id}` + (nrec ? ` (${r.linked_recordings.map(x => '#' + x).join(', ')})` : '')
        + (r.recording_pending ? ' · ● the running take attaches when you press ■' : '') + '. Open the entry to play, transcribe or analyze.', 'ok');
    else if (recSel.recent.length) toast('No recordings attached (you unticked them)', 'ok');
    bus.emit('recordings-changed');
    for (const k of ['station', 'country', 'language', 'site', 'lat', 'lon', 'sinpo', 'notes', 'schedule_id', 'recording_id', 'language_heard']) f[k].value = '';
    f.id_status.value = 'probable'; setAlts([]); setRecs(null);
    setCapture(null); sinpoAuto = '';
    bus.emit('log-changed', r);
    load();
  } catch (err) { toast('Save failed: ' + err.message, 'err'); }
  btns.forEach((b, i) => { b.disabled = false; b.textContent = labels[i]; });
}

async function load() {
  const q = $('#logq').value;
  logs = await api('/log' + (q ? '?q=' + encodeURIComponent(q) : ''));
  const st = await api('/log/stats');
  $('#logstats').innerHTML = `<span class="g">${st.counted ?? st.total}</span> LOGS${st.total > (st.counted ?? st.total) ? ` <span class="a" title="tentative / unidentified entries are kept but not counted">(+${st.total - st.counted} unclear)</span>` : ''} · <span class="c">${st.stations}</span> STATIONS · <span class="a">${st.countries}</span> COUNTRIES` +
    (st.farthest ? ` · FARTHEST <span class="g">${fmt.esc(st.farthest.station)}</span> ${fmt.km(st.farthest.km)}` : '') +
    ' · ' + Object.entries(st.by_band).map(([b, n]) => `${b}:${n}`).join(' ');
  const names = [...new Set(logs.map(e => e.logger).filter(Boolean))].sort();
  $('#lf-loggers').innerHTML = names.map(n => `<option value="${fmt.esc(n)}">`).join('');
  $('#logtable').innerHTML = `<tr><th>UTC</th><th data-tip="logger">BY</th><th>kHz</th><th>STATION</th><th>COUNTRY</th><th>DIST</th><th>SINPO</th><th>SQI</th>
    <th data-tip="snapshot">CONDITIONS @ LOG</th><th>NOTES</th><th></th></tr>` + logs.map(e => {
    const c = e.conditions || {};
    return `<tr class="click" data-id="${e.id}"><td>${fmt.utc(e.ts_utc)}</td><td class="a">${fmt.esc(e.logger || '—')}</td><td class="c">${fmt.khz(e.freq_khz)}</td>
      <td><b>${fmt.esc(e.station || '(unidentified)')}</b> ${STATUS_BADGE[e.id_status] ?? ''}<div class="tiny dim">${fmt.esc(e.site || '')}</div>${e.alternates?.length ? `<div class="tiny a" title="${fmt.esc(e.alternates.map(a => `${a.station} (${a.language || '?'}) ${fmt.n(a.confidence ?? 0, 0)}%`).join('\n'))}">or ${e.alternates.length} other${e.alternates.length > 1 ? 's' : ''}: ${fmt.esc(e.alternates.map(a => a.station).slice(0, 2).join(', '))}</div>` : ''}${e.language_heard ? `<div class="tiny c">🗣 ${fmt.esc(e.language_heard)}</div>` : ''}</td>
      <td>${fmt.esc(e.country)}</td><td>${fmt.km(e.distance_km)}</td><td class="a">${fmt.esc(e.sinpo)}</td><td>${fmt.n(e.sqi, 0)}${e.reception ? `<div class="tiny g" title="signal capture attached: SQI ${fmt.n(e.reception.sqi_min, 0)}–${fmt.n(e.reception.sqi_max, 0)}, ${fmt.esc(e.reception.content_main || '')}">📸 ${fmt.n(e.reception.sqi_min, 0)}–${fmt.n(e.reception.sqi_max, 0)}</div>` : ''}</td>
      <td class="tiny">SFI ${fmt.n(c.sfi, 0)} · Kp ${fmt.n(c.kp, 1)} · ${c.xray_class || ''}<br>pred ${fmt.n(c.pred_score, 0)} · MUF ${fmt.n(c.muf, 1)} · ${fmt.n(c.temp_c, 0)}°C ${c.qrn_risk || ''}</td>
      <td class="tiny" style="max-width:260px">${fmt.esc(e.notes)}${e.recordings.length ? `<div class="g">🎙 ${e.recordings.length} recording(s)</div>` : ''}</td>
      <td style="white-space:nowrap"><button data-edit="${e.id}" title="edit this entry">✎</button> <button data-path="${e.id}" title="propagation path">⟿</button> <button data-del="${e.id}" class="danger">✕</button></td></tr>`;
  }).join('');
  $$('#logtable [data-del]').forEach(b => b.onclick = async ev => {
    ev.stopPropagation();
    if (!confirmDel()) return;
    await api('/log/' + b.dataset.del, { method: 'DELETE' }); load(); bus.emit('log-changed');
  });
  $$('#logtable [data-path]').forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    const e = logs.find(x => x.id === +b.dataset.path);
    if (e?.lat != null) { openPath({ lat: e.lat, lon: e.lon, freq_khz: e.freq_khz, station: e.station, schedule_id: e.schedule_id }); }
    else toast('No transmitter coordinates for this entry', 'err');
  });
  $$('#logtable [data-edit]').forEach(b => b.onclick = ev => { ev.stopPropagation(); editEntry(+b.dataset.edit); });
  $$('#logtable tr[data-id]').forEach(tr => tr.onclick = () => detail(+tr.dataset.id));
}

// ---------------------------------------------------------------- edit an existing entry
async function editEntry(id) {
  const e = logs.find(x => x.id === id);
  if (!e) return;
  const ts = String(e.ts_utc).replace(' ', 'T').slice(0, 16);
  const v = x => fmt.esc(x ?? '');
  const body = modal(`EDIT LOG #${id} — ${e.station}`, `
    <form id="le-form" class="col small" style="gap:6px">
      <div class="row"><div class="field grow"><label>UTC DATE/TIME</label><input name="ts_utc" type="datetime-local" step="60" value="${ts}"></div>
        <div class="field grow"><label>FREQ kHz</label><input name="freq_khz" type="number" step="0.1" value="${v(e.freq_khz)}"></div>
        <button type="button" id="le-cands">FIND OTHER CANDIDATES</button></div>
      <div id="le-candlist" class="col" style="gap:4px;max-height:260px;overflow:auto"></div>
      <div class="row"><div class="field grow"><label>STATION</label><input name="station" value="${v(e.station)}"></div>
        <div class="field"><label>LOGGED BY</label><input name="logger" value="${v(e.logger)}" list="lf-loggers"></div></div>
      <div class="row"><div class="field grow"><label>COUNTRY</label><input name="country" value="${v(e.country)}"></div>
        <div class="field grow"><label>LANGUAGE</label><input name="language" value="${v(e.language)}"></div></div>
      <div class="field"><label>TRANSMITTER SITE</label><input name="site" value="${v(e.site)}"></div>
      <div class="row"><div class="field grow"><label>TX LAT</label><input name="lat" type="number" step="any" value="${c4(e.lat)}"></div>
        <div class="field grow"><label>TX LON</label><input name="lon" type="number" step="any" value="${c4(e.lon)}"></div>
        <div class="field grow"><label>SINPO</label><input name="sinpo" maxlength="5" value="${v(e.sinpo)}"></div></div>
      <div class="field"><label>NOTES</label><textarea name="notes" rows="4">${v(e.notes)}</textarea></div>
      <div class="row"><div class="field grow"><label>ID STATUS</label><select name="id_status">${["verified", "probable", "tentative", "unidentified"].map(s =>
          `<option value="${s}" ${(e.id_status || "probable") === s ? "selected" : ""}>${s.toUpperCase()}</option>`).join("")}</select></div>
        <div class="field grow"><label>LANGUAGE HEARD</label><input name="language_heard" value="${v(e.language_heard)}"></div></div>
      ${e.alternates?.length ? `<div class="tiny a">ALSO POSSIBLE: ${e.alternates.map(a => `${fmt.esc(a.station)} <span class="dim">(${fmt.esc(a.language || "?")}, ${fmt.n(a.confidence ?? 0, 0)}%)</span>`).join(" · ")}
        <div class="dim">If you confirm one of these, use FIND OTHER CANDIDATES to pick it and set ID STATUS to VERIFIED.</div></div>` : ""}
      <input type="hidden" name="schedule_id" value="${v(e.schedule_id)}">
      <div class="tiny dim">Changing the station, site, coordinates, frequency or time re-runs the propagation prediction for this entry
        using the space weather stored with it (what the ionosphere was doing then). The original environment snapshot is kept.</div>
      <div class="row"><button type="submit" class="warn">SAVE CHANGES</button><button type="button" id="le-cancel">CANCEL</button></div>
    </form>`);
  const f = body.querySelector('#le-form');
  body.querySelector('#le-cancel').onclick = () => $('#modal').classList.remove('open');
  body.querySelector('#le-cands').onclick = async () => {
    const box = body.querySelector('#le-candlist');
    box.innerHTML = '<span class="dim">Checking who was on air then, and whether the ionosphere was open…</span>';
    const list = await api(`/identify?freq=${f.freq_khz.value}&t=${f.ts_utc.value}:00`);
    box.innerHTML = candCards(list);
    wireCands(box, list, c => {
      for (const k of ['station', 'country', 'language', 'site', 'lat', 'lon']) f[k].value = k === 'lat' || k === 'lon' ? c4(c[k]) : c[k] ?? '';
      f.schedule_id.value = c.id;
      box.innerHTML = `<span class="g tiny">Selected ${fmt.esc(c.station)} — press SAVE CHANGES to keep it.</span>`;
    });
  };
  f.onsubmit = async ev => {
    ev.preventDefault();
    const b = {};
    new FormData(f).forEach((val, k) => { b[k] = val; });
    b.verified = b.id_status === 'verified';
    if (!b.station) b.id_status = 'unidentified';
    // picking a different station keeps the old one as an alternate
    if (b.station && b.station !== e.station && e.station)
      b.alternates = [{ station: e.station, schedule_id: e.schedule_id, language: e.language, country: e.country, site: e.site, lat: e.lat, lon: e.lon },
                      ...(e.alternates || []).filter(a => a.station !== b.station)].slice(0, 6);
    b.ts_utc = b.ts_utc ? b.ts_utc + ':00' : undefined;
    for (const k of ['freq_khz', 'lat', 'lon']) b[k] = b[k] === '' ? null : k === 'freq_khz' ? parseFloat(b[k]) : c4(b[k]);
    b.schedule_id = b.schedule_id ? parseInt(b.schedule_id) : undefined;
    if (b.schedule_id === e.schedule_id) delete b.schedule_id;
    try {
      const r = await api('/log/' + id, { method: 'PUT', body: b });
      toast(`Saved #${id}: ${r.station}` + (r.conditions?.prediction?.recomputed_after_edit ? ` · path re-predicted (score ${fmt.n(r.conditions.pred_score, 0)})` : ''), 'ok');
      $('#modal').classList.remove('open');
      bus.emit('log-changed', r);
      load();
    } catch (err) { toast('Save failed: ' + err.message, 'err'); }
  };
}
let delArm = 0;
function confirmDel() {   // double-click-to-confirm (no blocking browser dialogs)
  if (Date.now() - delArm < 3000) return true;
  delArm = Date.now(); toast('Click ✕ again within 3 s to delete'); return false;
}

// other tabs (e.g. the MAP) can open a log entry even if the LOG tab was never shown
async function ensureLog(id) {
  if (!logs.find(x => x.id === id)) logs = await api('/log');
  return logs.find(x => x.id === id);
}
export async function openLogDetail(id) { if (await ensureLog(id)) detail(id); }
export async function openLogEdit(id) { if (await ensureLog(id)) editEntry(id); }

async function detail(id) {
  const e = logs.find(x => x.id === id);
  const snap = await api(`/log/${id}/snapshot`);
  const sp = snap.space?.summary || {}, wh = snap.weather_home || {}, wt = snap.weather_tx || {}, p = snap.prediction || {};
  const kv = (k, v) => `<tr><td class="dim">${k}</td><td>${v == null || v === '' || /^(undefined|null|NaN|--)\b/.test(String(v)) ? '--' : v}</td></tr>`;
  const body = modal(`${e.station} — ${fmt.khz(e.freq_khz)} kHz — ${fmt.utc(e.ts_utc)}`, `
    <div class="grid" style="grid-template-columns:1fr 1fr 1fr;gap:10px">
      <div><h4>RECEPTION</h4><table>${kv('Logged by', fmt.esc(e.logger))}${kv('SINPO', e.sinpo)}${kv('SQI', fmt.n(e.sqi, 0))}${kv('Distance', fmt.km(e.distance_km))}${kv('Bearing', fmt.n(e.bearing, 0) + '°')}
        ${kv('Band', e.band)}${kv('Site', fmt.esc(e.site))}${kv('Notes', fmt.esc(e.notes))}</table>
        <h4 style="margin-top:8px">RADIO</h4><table>${radioRows(snap.radio || {}, kv)}</table></div>
      <div><h4>SPACE WEATHER</h4><table>${kv('SFI', sp.sfi)}${kv('SSN est', sp.ssn)}${kv('Kp', sp.kp)}${kv('A index', sp.a_index)}${kv('X-ray', sp.xray_class)}
        ${kv('Solar wind', fmt.n(sp.wind_speed, 0) + ' km/s')}${kv('Bz', fmt.n(sp.bz, 1) + ' nT')}</table>
        <h4 style="margin-top:8px">PREDICTION${p.recomputed_after_edit ? ' <span class="tiny a">(re-run after edit)</span>' : ''}</h4><table>${kv('Path', p.score == null ? null : verdictBadge({ state: p.score >= 45 ? 'OPEN' : p.score >= 15 ? 'MARGINAL' : 'CLOSED', text: (p.reasons || [])[0] || '' }))}${kv('Score', p.score)}${kv('Mode', p.mode)}${kv('MUF', p.muf_mhz + ' MHz')}${kv('Hops', p.hops)}
        ${kv('Absorption', p.absorption_db + ' dB')}${kv('Path dark', Math.round((p.dark_fraction || 0) * 100) + '%')}${kv('Why', (p.reasons || []).map(fmt.esc).join('<br>'))}</table></div>
      <div><h4>WEATHER — HOME</h4><table>${kv('Temp', wh.temperature_2m + ' °C')}${kv('Humidity', wh.relative_humidity_2m + ' %')}${kv('Pressure', wh.pressure_msl + ' hPa')}
        ${kv('Wind', wh.wind_speed_10m + ' km/h')}${kv('Cloud', wh.cloud_cover + ' %')}${kv('CAPE', wh.cape)}${kv('QRN risk', wh.qrn_risk)}</table>
        <h4 style="margin-top:8px">WEATHER — TRANSMITTER</h4><table>${kv('Temp', wt.temperature_2m + ' °C')}${kv('Pressure', wt.pressure_msl + ' hPa')}${kv('CAPE', wt.cape)}${kv('QRN risk', wt.qrn_risk)}</table>
        <h4 style="margin-top:8px">SUN</h4><table>${kv('Home elev', snap.sun?.home_elevation + '°')}${kv('TX elev', snap.path?.tx_sun_elevation + '°')}${kv('Sunrise', fmt.hm(snap.sun?.sunrise))}${kv('Sunset', fmt.hm(snap.sun?.sunset))}</table></div>
    </div>
    <h4 style="margin-top:10px" data-tip="recordings">RECORDINGS</h4><div id="d-recs" class="small"><span class="dim">loading…</span></div>
    ${snap.reception ? '<h4 style="margin-top:10px">SIGNAL CAPTURE: the 30 s before you logged it</h4><div class="capview" id="d-cap"></div>'
      : '<div class="tiny dim" style="margin-top:8px">No signal capture with this entry (logged before captures existed, or without LOG IT).</div>'}
    <details style="margin-top:10px"><summary class="c" style="cursor:pointer">FULL RAW SNAPSHOT (JSON)</summary><pre class="tiny" style="max-height:300px;overflow:auto">${fmt.esc(JSON.stringify(snap, null, 1))}</pre></details>
    <div class="row" style="margin-top:8px"><button id="d-edit" class="warn">✎ EDIT ENTRY</button><button id="d-path">VIEW PROPAGATION PATH</button><button id="d-win">⏱ LISTENING WINDOW</button><button id="d-wish">ADD SAME STATION TO RE-CHECK</button></div>`);
  body.querySelector('#d-edit').onclick = () => editEntry(id);
  body.querySelector('#d-win').onclick = () => showWindow({ lat: e.lat, lon: e.lon, freq_khz: e.freq_khz, station: e.station, schedule_id: e.schedule_id });
  if (snap.reception) renderCapture(body.querySelector('#d-cap'), snap.reception);
  renderEntryRecordings(body.querySelector('#d-recs'), id);
  body.querySelector('#d-path').onclick = () => { if (e.lat != null) { openPath({ lat: e.lat, lon: e.lon, freq_khz: e.freq_khz, station: e.station, schedule_id: e.schedule_id }); $('#modal').classList.remove('open'); } };
  body.querySelector('#d-wish').onclick = () => { bus.emit('goto', 'missions'); $('#modal').classList.remove('open'); };
}

// recordings attached to one log entry: play, transcribe, detach; attach nearby unlinked ones
async function renderEntryRecordings(el, id) {
  const d = await api(`/log/${id}/recordings`);
  const row = (r, attached) => `<div class="recrow">
      <div class="row"><b>${fmt.utc(r.started)}</b> <span class="c">${fmt.khz(r.freq_khz)} kHz</span> <span class="dim">${r.duration_s.toFixed(0)} s · ${r.processed ? 'processed' : 'raw'}${r.station ? ' · ' + fmt.esc(r.station) : ''}</span>
        <span class="grow"></span>
        ${attached ? (r.analysis ? anaBadge(r.analysis) + ' ' : `<button class="tiny" data-rana="${r.id}" title="measure the signal in this recording">📈 ANALYZE</button>`) : ''}
        ${attached ? `<button class="tiny" data-rtr="${r.id}">${r.transcript ? 'RE-TRANSCRIBE' : 'TRANSCRIBE'}</button><button class="tiny" data-runlink="${r.id}" title="detach from this entry">DETACH</button>`
                   : `<button class="tiny warn" data-rlink="${r.id}">ATTACH TO THIS ENTRY</button>`}</div>
      <audio controls preload="none" src="/api/recordings/${r.id}/audio" style="width:100%;height:30px;margin-top:3px"></audio>
      ${attached ? `<div class="tiny" data-rtxt="${r.id}">${r.transcript ? `${r.language ? `<span class="a">[${fmt.esc(r.language)}]</span> ` : ''}${fmt.esc(r.transcript)}` : '<span class="dim">Not transcribed yet.</span>'}</div>` : ''}
    </div>`;
  el.innerHTML = (d.attached.length ? d.attached.map(r => row(r, true)).join('') : '<div class="dim">No recording attached to this entry.</div>')
    + (d.nearby.length ? `<details style="margin-top:6px"${d.attached.length ? '' : ' open'}><summary class="c tiny">Unattached recordings from around this time (${d.nearby.length})</summary>${d.nearby.map(r => row(r, false)).join('')}</details>` : '');
  el.querySelectorAll('[data-rana]').forEach(b => b.onclick = () => analyzeRec(+b.dataset.rana, b));
  el.querySelectorAll('[data-rlink]').forEach(b => b.onclick = async () => {
    await api('/recordings/' + b.dataset.rlink, { method: 'PATCH', body: { log_id: id } });
    toast('Recording attached', 'ok'); renderEntryRecordings(el, id); loadRecs(); load();
  });
  el.querySelectorAll('[data-runlink]').forEach(b => b.onclick = async () => {
    await api('/recordings/' + b.dataset.runlink, { method: 'PATCH', body: { log_id: null } });
    renderEntryRecordings(el, id); loadRecs(); load();
  });
  el.querySelectorAll('[data-rtr]').forEach(b => b.onclick = async () => {
    const rid = +b.dataset.rtr;
    b.disabled = true; b.textContent = 'TRANSCRIBING…';
    el.querySelector(`[data-rtxt="${rid}"]`).innerHTML = '<span class="dim">Transcribing with Whisper (the first run downloads the model)…</span>';
    await post(`/recordings/${rid}/transcribe`);
    const poll = async () => {
      const s = await api(`/recordings/${rid}/transcribe`);
      if (s.status === 'running') return setTimeout(poll, 2500);
      if (String(s.status).startsWith('error')) toast(s.status, 'err'); else toast('Transcript ready', 'ok');
      renderEntryRecordings(el, id); loadRecs();
    };
    poll();
  });
}

// RECORDINGS filter: station, frequency, kind (auto voice captures / your REC takes), text (station, notes, transcript)
const TIME_KHZ = new Set([2500, 3330, 5000, 7850, 10000, 14670, 15000, 20000, 25000]);
const recFilter = Object.assign({ station: '', freq: '', kind: '', q: '' },
  (() => { try { return JSON.parse(localStorage.getItem('dxhq.recFilter') || '{}'); } catch { return {}; } })());
let allRecs = [];

function recMatches(r) {
  const f = recFilter;
  if (f.station === '__time') { if (!TIME_KHZ.has(Math.round(r.freq_khz || 0))) return false; }
  else if (f.station && (r.station || '') !== f.station) return false;
  if (f.freq && String(Math.round(r.freq_khz || 0)) !== f.freq) return false;
  const auto = (r.notes || '').startsWith('auto ');
  if (f.kind === 'auto' && !auto) return false;
  if (f.kind === 'rec' && auto) return false;
  if (f.q) {
    const hay = `${r.station || ''} ${r.notes || ''} ${r.transcript || ''} ${r.freq_khz || ''}`.toLowerCase();
    if (!f.q.toLowerCase().split(/\s+/).filter(Boolean).every(w => hay.includes(w))) return false;
  }
  return true;
}

function recFilterBar(recs) {
  const count = (key) => recs.reduce((m, r) => { const k = key(r); if (k) m.set(k, (m.get(k) || 0) + 1); return m; }, new Map());
  const st = [...count(r => r.station || '').entries()].sort((a, b) => a[0].localeCompare(b[0]));
  const fq = [...count(r => r.freq_khz ? String(Math.round(r.freq_khz)) : '').entries()].sort((a, b) => +a[0] - +b[0]);
  const top = {};      // most common station name on each frequency, to label the kHz list
  recs.forEach(r => { if (!r.freq_khz || !r.station) return; const k = String(Math.round(r.freq_khz)); (top[k] ||= {})[r.station] = (top[k][r.station] || 0) + 1; });
  const lbl = k => { const t = top[k]; return t ? ' · ' + Object.entries(t).sort((a, b) => b[1] - a[1])[0][0] : ''; };
  const ntime = recs.filter(r => TIME_KHZ.has(Math.round(r.freq_khz || 0))).length;
  const opt = (v, text, cur) => `<option value="${fmt.esc(v)}"${v === cur ? ' selected' : ''}>${fmt.esc(text)}</option>`;
  return `<div id="recfilter" class="tiny" style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin:2px 0 6px" data-tip="recfilter">
    <select data-rf="station">${opt('', 'ALL STATIONS', recFilter.station)}${ntime ? opt('__time', `⏱ TIME STATIONS (${ntime})`, recFilter.station) : ''}${st.map(([k, n]) => opt(k, `${k} (${n})`, recFilter.station)).join('')}</select>
    <select data-rf="freq">${opt('', 'ALL kHz', recFilter.freq)}${fq.map(([k, n]) => opt(k, `${k} kHz${lbl(k)} (${n})`, recFilter.freq)).join('')}</select>
    <select data-rf="kind">${opt('', 'ALL TAKES', recFilter.kind)}${opt('auto', '🎙 AUTO VOICE CAPTURES', recFilter.kind)}${opt('rec', '● MY REC TAKES', recFilter.kind)}</select>
    <input data-rf="q" type="search" placeholder="search station / notes / transcript" value="${fmt.esc(recFilter.q)}" style="flex:1;min-width:140px">
    <span class="dim" id="recfilter-n"></span>
    <button data-rf-clear title="show every recording">CLEAR</button></div>`;
}

async function loadRecs() {
  allRecs = await api('/recordings');
  const host = $('#rectable');
  let bar = $('#recfilter');
  const html = recFilterBar(allRecs);
  if (bar) bar.outerHTML = html; else host.insertAdjacentHTML('beforebegin', html);
  bar = $('#recfilter');
  // a station / kHz that no longer exists (recordings deleted): drop it rather than show an empty table
  if (recFilter.station && recFilter.station !== '__time' && !allRecs.some(r => (r.station || '') === recFilter.station)) recFilter.station = '';
  if (recFilter.freq && !allRecs.some(r => String(Math.round(r.freq_khz || 0)) === recFilter.freq)) recFilter.freq = '';
  const save = () => { localStorage.setItem('dxhq.recFilter', JSON.stringify(recFilter)); renderRecs(); };
  bar.querySelectorAll('[data-rf]').forEach(el => {
    el.value = recFilter[el.dataset.rf];
    el.addEventListener(el.tagName === 'INPUT' ? 'input' : 'change', () => { recFilter[el.dataset.rf] = el.value; save(); });
  });
  bar.querySelector('[data-rf-clear]').onclick = () => { Object.assign(recFilter, { station: '', freq: '', kind: '', q: '' }); loadRecs(); save(); };
  renderRecs();
}

function renderRecs() {
  const recs = allRecs.filter(recMatches);
  const n = $('#recfilter-n');
  if (n) n.textContent = recs.length === allRecs.length ? `${allRecs.length} recordings` : `${recs.length} of ${allRecs.length}`;
  $('#rectable').innerHTML = '<tr><th>STARTED</th><th>kHz</th><th>STATION</th><th>LEN</th><th>PLAY</th><th>TRANSCRIPT</th><th></th></tr>' + recs.map(r => `
    <tr><td>${fmt.utc(r.started)}</td><td>${fmt.khz(r.freq_khz)}</td><td>${fmt.esc(r.station)}${r.log_id ? ' <span class="g tiny">LOG#' + r.log_id + '</span>' : ''}</td>
    <td>${r.duration_s.toFixed(0)}s</td><td><audio controls preload="none" src="/api/recordings/${r.id}/audio" style="height:26px;width:200px"></audio></td>
    <td class="tiny" style="max-width:340px">${(r.notes || '').startsWith('auto ') ? `<span class="c">🎙 ${fmt.esc(r.notes.slice(5))}</span><br>` : ''}${r.language ? `<span class="a">[${fmt.esc(r.language)}]</span> ` : ''}${fmt.esc(r.transcript || '')}</td>
    <td style="white-space:nowrap"><button data-tr="${r.id}">TRANSCRIBE</button> <button data-lk="${r.id}" title="log this recording">LOG</button> <button data-rd="${r.id}" class="danger">✕</button></td></tr>`).join('');
  $$('#rectable [data-tr]').forEach(b => b.onclick = async () => {
    b.disabled = true; b.textContent = 'WORKING…';
    await post(`/recordings/${b.dataset.tr}/transcribe`);
    toast('Transcription started (first run downloads the Whisper model)');
    poll(+b.dataset.tr);
  });
  $$('#rectable [data-lk]').forEach(b => b.onclick = () => {
    const r = recs.find(x => x.id === +b.dataset.lk);
    prefill({ freq_khz: r.freq_khz, station: r.station, recording_id: r.id });
  });
  $$('#rectable [data-rd]').forEach(b => b.onclick = async () => { if (!confirmDel()) return; await api('/recordings/' + b.dataset.rd, { method: 'DELETE' }); loadRecs(); });
  if (!recs.length && allRecs.length) $('#rectable').insertAdjacentHTML('beforeend', '<tr><td colspan="7" class="dim">No recordings match the filter (CLEAR shows all).</td></tr>');
}
async function poll(id) {
  const s = await api(`/recordings/${id}/transcribe`);
  if (s.status === 'running') return setTimeout(() => poll(id), 2500);
  if (s.status.startsWith('error')) toast(s.status, 'err'); else toast('Transcript ready', 'ok');
  loadRecs();
}

// radio settings in a log snapshot, with the operator's own control names (older snapshots: raw keys)
const RADIO_META = { model: 'Model', kind: 'Kind', has_ssb: 'SSB', freq_khz: 'Frequency kHz', band: 'Band', heading: 'Heading °' };
function radioRows(r, kv) {
  const lab = r.labels || {};
  return Object.entries(r).filter(([k, v]) => k !== 'labels' && v !== null && v !== '' && typeof v !== 'object')
    .map(([k, v]) => kv(RADIO_META[k] || lab[k] || k.replace(/_/g, ' '), fmt.esc(k === 'has_ssb' ? (v ? 'yes' : 'no') : v))).join('');
}
