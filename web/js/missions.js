import { $, $$, api, bus, fmt, modal, post, toast, c4 } from './core.js';
import { renderPlan } from './missionplan.js';

export function init() {
  $('#wish-refresh').onclick = () => loadWish(true);
  $('#wish-add').onclick = addWish;
  bus.on('log-changed', () => { if ($('#t-missions').classList.contains('active')) { loadRecheck(); loadWish(); } });
}
export function onShow() { loadRecheck(); loadWish(); }

const countdown = iso => {
  const ms = new Date(iso) - Date.now();
  if (ms < 0) return 'now';
  const h = Math.floor(ms / 3600e3), m = Math.floor(ms % 3600e3 / 60e3);
  return `in ${h}h ${String(m).padStart(2, '0')}m`;
};

async function loadRecheck() {
  const list = await api('/missions/recheck');
  $('#recheck').innerHTML = list.length ? list.map(r => `
    <div class="tip-card ${r.score_now >= 55 ? 'top' : ''}">
      <div class="row"><div class="grow"><div class="ctl">${fmt.khz(r.freq_khz)} kHz · ${r.band} · ${fmt.km(r.distance_km)}</div>
        <div class="act">${fmt.esc(r.station)} <span class="dim small">${fmt.esc(r.country)}</span></div></div>
        <div class="right"><div class="${fmt.scoreClass(r.score_now ?? 0)}" style="font-size:20px">${fmt.n(r.score_now, 0)}</div><div class="tiny dim">NOW</div></div></div>
      <div class="why">Logged ${r.times_logged}× · last ${fmt.utc(r.last)}${r.hit_rate != null ? ` · re-check hit rate <b class="c">${r.hit_rate}%</b>` : ''}</div>
      <div class="small" style="margin-top:4px">⟲ SAME TIME: <b class="a">${fmt.hm(r.same_time_next)}</b> (${countdown(r.same_time_next)})
        ${r.best_window ? ` · ★ BEST: <b class="g">${fmt.hm(r.best_window.t)}</b> (${countdown(r.best_window.t)}, score ${fmt.n(r.best_window.score, 0)})` : ''}</div>
      ${r.best_window?.reason ? `<div class="tiny dim">${fmt.esc(r.best_window.reason)}</div>` : ''}
      <div class="plan" data-rplan="${list.indexOf(r)}"></div>
      <div class="row" style="margin-top:6px"><button data-heard="${r.log_id}" class="warn">✓ HEARD</button><button data-miss="${r.log_id}">✕ MISSED</button>
        <input data-note="${r.log_id}" placeholder="note (optional)" class="grow">
        <button data-tune="${r.freq_khz}">TUNE</button></div>
      <div class="tiny">${r.attempts.slice(-8).map(a => `<span class="${a.heard ? 'g' : 'r'}" title="${fmt.utc(a.ts)} ${fmt.esc(a.notes)}">${a.heard ? '●' : '○'}</span>`).join(' ')}</div>
    </div>`).join('') : '<div class="dim">Nothing logged yet. Every station you log appears here with the best times to try again.</div>';
  const attempt = async (id, heard) => {
    const notes = $(`[data-note="${id}"]`).value;
    await post('/missions/attempt', { log_id: +id, heard, notes, logger: localStorage.getItem('dx.logger') || '' });
    toast(heard ? 'Marked HEARD (snapshot captured)' : 'Marked MISSED (snapshot captured)', 'ok');
    loadRecheck();
  };
  $$('#recheck [data-heard]').forEach(b => b.onclick = () => attempt(b.dataset.heard, true));
  $$('#recheck [data-miss]').forEach(b => b.onclick = () => attempt(b.dataset.miss, false));
  $$('#recheck [data-tune]').forEach(b => b.onclick = async () => { await post('/radio', { freq_khz: +b.dataset.tune }); toast('Frequency set: tune your radio to ' + b.dataset.tune); });
  $$('#recheck [data-rplan]').forEach(el => { const r = list[+el.dataset.rplan]; renderPlan(el, r); });
}

async function loadWish(refresh = false) {
  if (refresh) $('#tonight').innerHTML = '<span class="dim">Computing predictions for thousands of schedules…</span>';
  const d = await api('/missions/wishlist?limit=80' + (refresh ? '&refresh=true' : ''));
  const card = (w, i, src) => `<div class="tip-card ${i === 0 ? 'top' : ''}"><div class="row"><div class="grow">
      <div class="ctl">${fmt.khz(w.freq_khz)} kHz · ${w.band || ''} · ${fmt.km(w.distance_km)} · BRG ${w.bearing ?? '--'}°</div>
      <div class="act">${fmt.esc(w.station)} <span class="dim small">${fmt.esc(w.country)} · ${fmt.esc(w.language || '')}</span></div>
      <div class="why">★ ${fmt.hm(w.best_t)} (${countdown(w.best_t)}) · ${fmt.esc(w.time || '')} · ${fmt.esc(w.reason)}</div></div>
      <div class="right"><div class="${fmt.scoreClass(w.score)}" style="font-size:20px">${fmt.n(w.score, 0)}</div>
      <button data-${src}="${i}" style="margin-top:4px">◇ WISH</button></div></div>
      <div class="plan" data-${src}plan="${i}"></div></div>`;
  $('#tonight').innerHTML = d.tonight.map((w, i) => card(w, i, 'tw')).join('') || '<span class="dim">No targets computed yet.</span>';
  $('#mywish').innerHTML = d.mine.length ? d.mine.map((w, i) => `<div style="border-bottom:1px solid var(--line);padding:3px 0"><div class="row small">
      <span class="${w.achieved ? 'g' : 'a'}">${w.achieved ? '✓' : '◇'}</span><b class="grow">${fmt.esc(w.station)}</b><span>${fmt.khz(w.freq_khz)} kHz</span>
      <span class="dim">${fmt.esc(w.country)}</span><span class="${fmt.scoreClass(w.score_now ?? 0)}">${fmt.n(w.score_now, 0)}</span>
      <button data-wdel="${w.id}" class="danger">✕</button></div>${w.achieved ? '' : `<div class="plan" data-mplan="${i}"></div>`}</div>`).join('')
    : '<div class="dim small">Your wishlist is empty — add from suggestions, the DATABASE, or the map.</div>';
  $('#wishtable').innerHTML = '<tr><th>kHz</th><th>STATION</th><th>COUNTRY</th><th>BEST</th><th>SCORE</th><th></th></tr>' + d.suggested.map((w, i) => `
    <tr><td class="c">${fmt.khz(w.freq_khz)}</td><td>${fmt.esc(w.station)}<div class="tiny dim">${fmt.esc(w.site)}</div></td><td>${fmt.esc(w.country)}</td>
    <td>${fmt.hm(w.best_t)}</td><td class="${fmt.scoreClass(w.score)}">${fmt.n(w.score, 0)}</td>
    <td style="white-space:nowrap"><button data-splan="${i}" title="24 h plan: windows, best 30 min and band">PLAN</button> <button data-sw="${i}">◇</button></td></tr>`).join('');
  $$('[data-twplan]').forEach(el => renderPlan(el, d.tonight[+el.dataset.twplan]));
  $$('[data-mplan]').forEach(el => renderPlan(el, d.mine[+el.dataset.mplan]));
  $$('[data-splan]').forEach(b => b.onclick = () => {
    const w = d.suggested[+b.dataset.splan];
    const body = modal(`24 H PLAN — ${w.station}`, '<div class="plan" id="pl-full"></div>');
    renderPlan(body.querySelector('#pl-full'), w, false);
  });
  const add = w => post('/wish', { station: w.station, freq_khz: w.freq_khz, country: w.country, lat: w.lat, lon: w.lon, schedule_id: w.schedule_id }).then(() => { toast('Added to wishlist', 'ok'); loadWish(); });
  $$('[data-tw]').forEach(b => b.onclick = () => add(d.tonight[+b.dataset.tw]));
  $$('[data-sw]').forEach(b => b.onclick = () => add(d.suggested[+b.dataset.sw]));
  $$('[data-wdel]').forEach(b => b.onclick = async () => { await api('/wish/' + b.dataset.wdel, { method: 'DELETE' }); loadWish(); });
}

function addWish() {
  const body = modal('ADD WISHLIST STATION', `<form id="wf" class="col"><div class="field"><label>STATION</label><input name="station" required></div>
    <div class="row"><div class="field"><label>FREQ kHz</label><input name="freq_khz" type="number" step="0.1"></div><div class="field grow"><label>COUNTRY</label><input name="country"></div></div>
    <div class="row"><div class="field"><label>LAT</label><input name="lat" type="number" step="any"></div><div class="field"><label>LON</label><input name="lon" type="number" step="any"></div></div>
    <div class="field"><label>NOTES</label><input name="notes"></div><button class="warn">ADD</button></form>`);
  body.querySelector('#wf').onsubmit = async e => {
    e.preventDefault();
    const d = {}; new FormData(e.target).forEach((v, k) => { if (v !== '') d[k] = v; });
    for (const k of ['freq_khz', 'lat', 'lon']) if (d[k]) d[k] = (k === 'lat' || k === 'lon') ? c4(d[k]) : parseFloat(d[k]);
    await post('/wish', d); $('#modal').classList.remove('open'); loadWish();
  };
}
