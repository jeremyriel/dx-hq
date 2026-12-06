// Station working plan: 24 h in 30-minute slots across ALL of a station's frequencies/sites.
// Shows a timeline (green open / amber marginal / red closed / grey off air), the maximum-output 30-min slot
// with its frequency and band, the listening windows (which band to work when) and the band ranking.
import { api, fmt, post, toast, tc, themed } from './core.js';
import { openPath, showWindow } from './propwin.js';

const COL = themed({ OPEN: '#39ff8f', MARGINAL: '#ffb627', CLOSED: '#7a2330', OFF: '#13222b' });
const hm = iso => iso.slice(11, 16);
const local = iso => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
const until = iso => {
  const ms = new Date(iso) - Date.now();
  if (ms <= 0) return 'now';
  const h = Math.floor(ms / 3600e3), m = Math.floor(ms % 3600e3 / 60e3);
  return h ? `in ${h}h${String(m).padStart(2, '0')}` : `in ${m} min`;
};

// small concurrency queue so a page full of cards doesn't fire 30 heavy requests at once
const queue = [];
let running = 0;
function enqueue(fn) {
  return new Promise((res, rej) => { queue.push([fn, res, rej]); pump(); });
}
function pump() {
  while (running < 2 && queue.length) {
    const [fn, res, rej] = queue.shift();
    running++;
    fn().then(res, rej).finally(() => { running--; pump(); });
  }
}

export function planQuery(o) {
  const q = new URLSearchParams();
  if (o.station) q.set('station', o.station);
  if (o.lat != null) { q.set('lat', o.lat); q.set('lon', o.lon); }
  if (o.freq_khz) q.set('freq', o.freq_khz);
  if (o.schedule_id) q.set('schedule_id', o.schedule_id);
  return q.toString();
}

export async function renderPlan(el, o, compact = true) {
  el.innerHTML = '<span class="tiny dim">computing 24 h plan…</span>';
  let p;
  try { p = await enqueue(() => api('/missions/plan?' + planQuery(o))); } catch (e) { el.innerHTML = `<span class="tiny r">plan failed: ${fmt.esc(e.message)}</span>`; return; }
  if (!p.slots.some(s => s.score != null)) {
    el.innerHTML = `<span class="tiny dim">${p.n_schedules ? 'Not scheduled on air in the next 24 h.' : 'No schedule or coordinates known for this station.'}</span>`;
    return;
  }
  const nowIdx = Math.max(0, Math.floor((Date.now() - new Date(p.slots[0].t)) / (p.step_min * 60e3)));
  const cells = p.slots.map((s, i) => `<i style="background:${COL[s.state] || COL.OFF}${i === nowIdx ? ';outline:1px solid #fff' : ''}"
      title="${hm(s.t)}Z (${local(s.t)} local) · ${s.state === 'OFF' ? 'not on air' : `${s.state} · ${fmt.khz(s.freq_khz)} kHz ${s.band} · score ${fmt.n(s.score, 0)} · SNR ${fmt.n(s.snr_db, 0)} dB · MUF ${s.muf} MHz`}"></i>`).join('');
  const ticks = p.slots.map((s, i) => i % 12 === 0 ? `<span style="left:${i / p.slots.length * 100}%">${hm(s.t)}Z</span>` : '').join('');
  const b = p.best;
  const upcoming = p.windows.filter(w => new Date(w.end) > Date.now()).slice(0, compact ? 3 : 8);
  el.innerHTML = `
    <div class="planbar">${cells}</div><div class="planticks">${ticks}</div>
    ${b ? `<div class="small planmax">★ MAX OUTPUT <b class="g">${hm(b.t)}–${hm(b.end)}Z</b> <span class="dim">(${local(b.t)} local, ${until(b.t)})</span>
      · <b class="c">${fmt.khz(b.freq_khz)} kHz</b> <b class="a">${b.band}</b> · score <b>${fmt.n(b.score, 0)}</b> · SNR ${fmt.n(b.snr_db, 0)} dB · MUF ${b.muf} MHz
      ${b.site ? `<span class="tiny dim">· ${fmt.esc(b.site)}</span>` : ''}
      <button class="tiny" data-pact="tune" title="set the radio frequency">TUNE</button>
      <button class="tiny" data-pact="path" title="animate this path">⟿</button>
      <button class="tiny" data-pact="win" title="detailed listening window">⏱</button></div>` : ''}
    <div class="tiny">${upcoming.length ? 'WINDOWS: ' + upcoming.map(w => `<span class="planwin" style="border-color:${COL[w.quality]}">
      ${hm(w.start)}–${hm(w.end)}Z <b>${w.band}</b> ${fmt.khz(w.freq_khz)}${w.freqs.length > 1 ? ` <span class="dim">(+${w.freqs.length - 1} freq)</span>` : ''}</span>`).join(' ')
      : '<span class="dim">No open window in the next 24 h.</span>'}</div>
    ${!compact || p.bands.length > 1 ? `<div class="tiny dim">BANDS: ${p.bands.slice(0, 5).map(x => `<span class="${fmt.scoreClass(x.score)}">${x.band} ${fmt.n(x.score, 0)}</span>`).join(' · ')}
      ${p.assumed_always_on ? ' · <span class="a">no schedule found: assumed always on air</span>' : ''}</div>` : ''}`;
  const sel = { station: o.station, freq_khz: b?.freq_khz, lat: b?.lat ?? o.lat, lon: b?.lon ?? o.lon, schedule_id: b?.schedule_id };
  el.querySelectorAll('[data-pact]').forEach(btn => btn.onclick = async ev => {
    ev.stopPropagation();
    const a = btn.dataset.pact;
    if (a === 'tune') { await post('/radio', { freq_khz: b.freq_khz }); toast(`Radio set to ${b.freq_khz} kHz (${b.band}): tune your radio there at ${hm(b.t)}Z`); }
    if (a === 'path') openPath(sel);
    if (a === 'win') showWindow(sel);
  });
}
