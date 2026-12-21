import { openPath } from './propwin.js';
import { $, $$, api, bus, fmt, modal, post, state, toast, c4 } from './core.js';

const BANDS = ['MW', '120m', '90m', '75m', '60m', '49m', '41m', '31m', '25m', '22m', '19m', '16m', '15m', '13m', '11m', 'SW', 'LW'];
let rows = [];

export function init() {
  $('#db-band').innerHTML += BANDS.map(b => `<option>${b}</option>`).join('');
  $('#db-go').onclick = search;
  ['#db-f', '#db-q'].forEach(s => $(s).addEventListener('keydown', e => { if (e.key === 'Enter') search(); }));
  $('#db-add').onclick = addStation;
  ['#db-when', '#db-min', '#db-sort'].forEach(s => $(s).addEventListener('change', search));
  sources();
}
export function onShow() { sources(); if (!rows.length) search(); }

let sortKey = 'possibility', searchReq = 0;
const hhmm = iso => iso ? iso.slice(11, 13) + iso.slice(14, 16) : '--';
function inTime(iso) {
  if (!iso) return '';
  const m = Math.round((new Date(iso) - Date.now()) / 60000);
  if (m <= 1) return 'now';
  return m < 60 ? `in ${m} min` : `in ${Math.floor(m / 60)} h${m % 60 >= 5 ? ` ${m % 60} min` : ''}`;
}
const num = v => (v == null ? -1 : v);
const SORTS = {
  possibility: (a, b) => num(b.possibility) - num(a.possibility) || a.freq_khz - b.freq_khz,
  now: (a, b) => (b.on_air - a.on_air) || num(b.score) - num(a.score) || a.freq_khz - b.freq_khz,
  soonest: (a, b) => (a.next_on_utc || (a.on_air ? '0' : '9')).localeCompare(b.next_on_utc || (b.on_air ? '0' : '9')) || num(b.possibility) - num(a.possibility),
  freq: (a, b) => a.freq_khz - b.freq_khz || a.start_utc - b.start_utc,
  distance: (a, b) => num(a.distance_km ?? 1e9) - num(b.distance_km ?? 1e9),
};

async function search() {
  const q = new URLSearchParams();
  const f = $('#db-f').value;
  if (f) { q.set('freq', f); q.set('tol', $('#db-tol').value || 2); }
  if ($('#db-q').value) q.set('q', $('#db-q').value);
  if ($('#db-band').value) q.set('band', $('#db-band').value);
  if ($('#db-src').value) q.set('source', $('#db-src').value);
  const when = $('#db-when').value;
  if (when === 'now') q.set('onair', 'true');
  else { q.set('within_h', when || 24); if (!when) q.set('keep_off', 'true'); }
  if (+$('#db-min').value) q.set('min_chance', $('#db-min').value);
  sortKey = $('#db-sort').value;
  q.set('sort', sortKey);
  q.set('limit', 400);
  const my = ++searchReq;
  $('#dbtable').innerHTML = `<tr><td class="dim">${when === 'now' ? 'Searching…' : 'Working out each station\'s on-air hours and its chance of reaching you in them… (the first search can take several seconds)'}</td></tr>`;
  let res;
  try { res = await api('/schedule?' + q); } catch (e) { if (my === searchReq) $('#dbtable').innerHTML = `<tr><td class="r">${fmt.esc(e.message)}</td></tr>`; return; }
  if (my !== searchReq) return;          // a newer search replaced this one
  rows = res;
  render();
}

function render() {
  rows.sort(SORTS[sortKey] || SORTS.possibility);
  const name = c => state.codes?.languages?.[c] || c;
  const win = $('#db-when').value !== 'now';
  const th = (k, label, tip) => `<th data-sort="${k}" ${tip ? `data-tip="${tip}"` : ''} style="cursor:pointer" title="sort by this">${label}${sortKey === k ? ' ▾' : ''}</th>`;
  const winCell = r => {
    if (!win) return '';
    if (!r.next_on_utc) return '<td class="tiny dim">not on air in this window</td>';
    const best = r.best != null ? `best <b class="${fmt.scoreClass(r.best)}">${fmt.n(r.best, 0)}</b> at ${hhmm(r.best_utc)}${inTime(r.best_utc) !== 'now' && r.best_utc !== r.next_on_utc ? ` <span class="dim">(${inTime(r.best_utc)})</span>` : ''}` : '';
    const open = r.open_from_utc ? `<div class="tiny g">open ${hhmm(r.open_from_utc)}–${hhmm(r.open_to_utc)} UTC${inTime(r.open_from_utc) === 'now' ? ' · open now' : r.open_from_utc !== r.next_on_utc ? ` · ${inTime(r.open_from_utc)}` : ''}</div>`
      : r.best != null ? '<div class="tiny dim">no open window: weak all the way</div>' : '';
    const next = r.on_air ? '' : `<div class="tiny a">on air ${inTime(r.next_on_utc)} (${hhmm(r.next_on_utc)} UTC)</div>`;
    return `<td class="tiny" style="min-width:170px">${best}${open}${next}</td>`;
  };
  $('#dbtable').innerHTML = `<tr><th data-tip="dbRank">#</th>${th('freq', 'kHz')}<th>UTC</th><th>DAYS</th><th>STATION</th><th>COUNTRY</th><th>LANGUAGE</th><th>TARGET</th><th>SITE</th>
    ${th('distance', 'DIST')}<th>BRG</th>${th('now', 'NOW', 'score')}${win ? th('soonest', 'WINDOW', 'dbWindow') : ''}${th('possibility', 'POSSIBILITY', 'dbPossibility')}<th>SRC</th><th></th></tr>` + rows.map((r, i) => `
    <tr${r.on_air ? '' : ' style="opacity:.82"'}><td class="tiny dim">${i + 1}</td><td class="c">${fmt.khz(r.freq_khz)}</td><td>${String(r.start_utc).padStart(4, '0')}-${String(r.end_utc).padStart(4, '0')}${r.on_air ? ' <span class="g" title="on air now">●</span>' : ''}</td>
    <td>${fmt.esc(r.days)}</td><td><b>${fmt.esc(r.station)}</b>${r.power_kw ? ` <span class="tiny dim">${r.power_kw} kW</span>` : ''}</td><td>${fmt.esc(r.country)}</td>
    <td>${fmt.esc(name(r.language))}</td><td class="tiny">${fmt.esc(state.codes?.targets?.[r.target] || r.target)}</td><td class="tiny">${fmt.esc(r.site)}</td>
    <td>${fmt.km(r.distance_km)}</td><td>${r.bearing ?? '--'}°</td>
    <td class="${r.on_air && r.score != null ? fmt.scoreClass(r.score) : 'dim'}" title="${r.on_air ? 'chance right now' : 'path chance right now, but this broadcast is off the air now'}">${r.score != null ? fmt.n(r.score, 0) : '--'}</td>
    ${winCell(r)}
    <td class="${r.possibility != null ? fmt.scoreClass(r.possibility) : 'dim'}" title="${fmt.esc((r.reasons || []).join(' · '))}"><b>${r.possibility != null ? fmt.n(r.possibility, 0) : '--'}</b></td>
    <td class="tiny dim" title="${fmt.esc((r.also_known_as || []).length ? 'also listed as: ' + r.also_known_as.join(' · ') : '')}">${fmt.esc((r.sources || [r.source]).join('+'))}${(r.sources || []).length > 1 ? ' <span class="g" title="listed in several schedules">✓</span>' : ''}</td>
    <td style="white-space:nowrap"><button data-tune="${i}" title="set radio frequency + identify">TUNE</button> <button data-wish="${i}" title="add to wishlist">◇</button> <button data-path="${i}" title="propagation">⟿</button></td></tr>`).join('')
    + (rows.length ? '' : '<tr><td colspan="16" class="dim">Nothing matches. Try a longer ON AIR window or a lower MIN CHANCE.</td></tr>');
  $$('#dbtable [data-sort]').forEach(h => h.onclick = () => {
    sortKey = h.dataset.sort; $('#db-sort').value = sortKey;
    if (rows.length >= 400) search(); else render();   // a cut-off list must be re-ranked on the server
  });
  $$('#dbtable [data-tune]').forEach(b => b.onclick = async () => {
    const r = rows[+b.dataset.tune];
    await post('/radio', { freq_khz: r.freq_khz });
    bus.emit('prefill-log', { freq_khz: r.freq_khz, station: r.station, country: r.country, language: r.language, site: r.site, lat: r.lat, lon: r.lon, schedule_id: r.id });
    toast(`Radio set to ${fmt.khz(r.freq_khz)} kHz: tune your radio there`);
  });
  $$('#dbtable [data-wish]').forEach(b => b.onclick = async () => {
    const r = rows[+b.dataset.wish];
    await post('/wish', { station: r.station, freq_khz: r.freq_khz, country: r.country, lat: r.lat, lon: r.lon, schedule_id: r.id });
    toast('Added to wishlist', 'ok');
  });
  $$('#dbtable [data-path]').forEach(b => b.onclick = () => {
    const r = rows[+b.dataset.path];
    if (r.lat == null) return toast('No coordinates for this site', 'err');
    openPath({ lat: r.lat, lon: r.lon, freq_khz: r.freq_khz, station: r.station, schedule_id: r.id });
  });
}

async function sources() {
  const s = await api('/sources');
  $('#srcs').innerHTML = Object.entries(s).map(([k, v]) => `<div style="margin-bottom:8px;border-bottom:1px solid var(--line);padding-bottom:6px">
    <b class="c">${k}</b> <span class="g">${v.count.toLocaleString()}</span> entries ${v.season ? `<span class="a">${v.season}</span>` : ''}
    <div class="tiny dim">${v.desc}</div><div class="tiny">${v.updated ? 'updated ' + fmt.utc(v.updated) : ''}${v.error ? ` <span class="r">${fmt.esc(v.error)}</span>` : ''}</div>
    ${k !== 'USER' ? `<button data-src="${k}" style="margin-top:4px">REFRESH ${k}</button>` : ''}</div>`).join('');
  $$('#srcs [data-src]').forEach(b => b.onclick = async () => {
    b.disabled = true; b.textContent = 'DOWNLOADING…';
    try { const r = await post(`/sources/${b.dataset.src}/refresh`); toast(`${b.dataset.src}: ${r.count} entries`, 'ok'); }
    catch (e) { toast(e.message, 'err'); }
    sources();
  });
}

function addStation() {
  const body = modal('ADD STATION (USER)', `<form id="addf" class="col">
    <div class="row"><div class="field"><label>FREQ kHz</label><input name="freq_khz" type="number" step="0.1" required></div>
    <div class="field grow"><label>STATION</label><input name="station" required></div></div>
    <div class="row"><div class="field grow"><label>COUNTRY</label><input name="country"></div><div class="field grow"><label>LANGUAGE</label><input name="language"></div></div>
    <div class="row"><div class="field grow"><label>SITE</label><input name="site"></div><div class="field"><label>POWER kW</label><input name="power_kw" type="number"></div></div>
    <div class="row"><div class="field"><label>LAT</label><input name="lat" type="number" step="any"></div><div class="field"><label>LON</label><input name="lon" type="number" step="any"></div>
    <div class="field"><label>START UTC</label><input name="start_utc" value="0000"></div><div class="field"><label>END UTC</label><input name="end_utc" value="2400"></div></div>
    <button class="warn">SAVE</button></form>`);
  body.querySelector('#addf').onsubmit = async e => {
    e.preventDefault();
    const d = {}; new FormData(e.target).forEach((v, k) => { if (v !== '') d[k] = v; });
    for (const k of ['freq_khz', 'lat', 'lon', 'power_kw']) if (d[k]) d[k] = (k === 'lat' || k === 'lon') ? c4(d[k]) : parseFloat(d[k]);
    for (const k of ['start_utc', 'end_utc']) d[k] = parseInt(d[k] || 0);
    await post('/schedule', d); toast('Station added', 'ok'); $('#modal').classList.remove('open'); sources();
  };
}
