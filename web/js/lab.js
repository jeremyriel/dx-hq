import { $, $$, api, bandColor, bus, fitCanvas, fmt, scoreColor, state, toast, tc } from './core.js';
import { dist, zenith } from './geo.js';
import { showWindow } from './propwin.js';

let P = null;            // current path prediction
let sel = null;          // {lat, lon, freq, label}
let txList = [];
let anim = null, playTimer = null, fetchTimer = null;
let globeRot = [0, -20], globeData = [], globeWorld = null;
let manual = false;      // SFI/Kp overridden by user
const bgCache = { key: '', cv: null };   // offscreen static background of the cross-section

const LESSONS = [
  { t: 'Why AM (MW) DX only works at night', b: `In daylight the Sun creates the <b>D layer</b> 60–90 km up. It doesn't reflect MW — it <b>absorbs</b> it, and absorption grows with 1/f², so 1 MHz loses ~100× more than 10 MHz. About 30 minutes after sunset the D layer recombines and vanishes, and MW waves reach the E layer (~100 km), which reflects them hundreds to thousands of km. That's why distant AM stations "appear" at dusk.`,
    show: { f: 1000, dt: 'noon' }, show2: { f: 1000, dt: 'midnight' } },
  { t: 'MUF — the maximum usable frequency', b: `The ionosphere can only bend a wave back if it's dense enough. Hitting it at a shallow angle (long path) needs less bending, so the usable limit is about foF2 × 3 for a 3000 km hop. Above the <b>MUF</b> the wave punches through into space. Watch the steep rays escape while low rays return.`, show: { f: 21600, dt: 'now' } },
  { t: 'The skip zone', b: `Between where the groundwave dies out and where the first skywave hop comes down, there's a dead zone. Higher frequencies have a bigger skip zone: they need a shallower angle to reflect. That's why a station 300 km away may be inaudible while one 3000 km away booms in.`, show: { f: 11800, dt: 'now' } },
  { t: 'Day bands vs night bands', b: `By day, the F2 layer is dense (high MUF) and the D layer absorbs low frequencies → use 13–21 MHz. At night, F2 thins (MUF drops) and D vanishes → use 3–10 MHz. Slide the time and watch the path open and close.`, show: { f: 15400, dt: 'noon' } },
  { t: 'Greyline magic', b: `Along the day/night line (dawn and dusk), the D layer at your end is thin or gone while the F2 layer is still charged from daytime. Long paths along the greyline can open unexpectedly for a short window — great time to hunt.`, show: { f: 6050, dt: 'dusk' } },
  { t: 'Solar flares & storms', b: `A flare (M/X class) suddenly thickens the D layer on the sunlit half of Earth: shortwave fades out within minutes ("SWF"). A geomagnetic storm (Kp 5+) disturbs the polar ionosphere for a day or two: paths crossing high latitudes go weak and fluttery. Raise Kp in the sandbox to see the penalty.`, show: { f: 9650, kp: 7 } },
  { t: 'Hops', b: `One bounce off the F2 layer covers up to ~4000 km. Longer paths need multiple hops, and each ground reflection and each pass through the D layer costs some signal. Very long paths at night can be surprisingly strong because there's no D layer to cross.`, show: { f: 9650, dt: 'midnight' } },
  { t: 'Fading (QSB)', b: `Skywave often arrives by several paths at once (different hops, layers, polarizations). As the ionosphere moves, these add and cancel, so the signal swells and fades every few seconds. The FADE AGC filter evens it out; you can't eliminate it at the antenna.` },
];

export async function init() {
  // controls
  const s = state.space || {};
  $('#xs-sfi').value = s.sfi || 100; $('#xs-kp').value = s.kp ?? 2;
  $('#xs-f').oninput = () => { if (sel) sel.freq = +$('#xs-f').value; labels(); queue(); };
  $('#xs-t').oninput = () => { labels(); queue(); };
  $('#xs-sfi').oninput = $('#xs-kp').oninput = () => { manual = true; labels(); queue(); };
  $('#xs-live').onclick = () => { manual = false; $('#xs-t').value = 0; const s2 = state.space || {}; $('#xs-sfi').value = s2.sfi || 100; $('#xs-kp').value = s2.kp ?? 2; labels(); queue(); };
  $('#xs-play').onclick = play;
  $('#xs-tx').onchange = () => { const o = txList[+$('#xs-tx').value]; if (o) setPath(o); };
  bus.on('lab-path', d => { state.labPending = null; setPath(d); });
  if (state.labPending) { const p = state.labPending; state.labPending = null; setPath(p); }
  $('#xs-q').oninput = () => { clearTimeout(searchT); searchT = setTimeout(search, 250); };
  $('#xs-q').onfocus = () => { if ($('#xs-q').value.trim()) search(); };
  document.addEventListener('pointerdown', e => { if (!e.target.closest('#xs-res') && e.target !== $('#xs-q')) $('#xs-res').innerHTML = ''; });
  $('#fc-win').onclick = () => sel && showWindow({ ...sel, freq_khz: +$('#xs-f').value, station: sel.label });
  $('#lessons').innerHTML = LESSONS.map((l, i) => `<div class="lesson" data-i="${i}"><b class="c">▸ ${l.t}</b><div class="lbody">${l.b}
     ${l.show ? `<div class="row" style="margin-top:6px"><button data-show="${i}">SHOW ME</button>${l.show2 ? `<button data-show2="${i}">…AND THEN</button>` : ''}</div>` : ''}</div></div>`).join('');
  $$('#lessons .lesson').forEach(el => el.onclick = e => { if (!e.target.closest('button')) el.classList.toggle('open'); });
  $$('#lessons [data-show]').forEach(b => b.onclick = () => lesson(LESSONS[+b.dataset.show].show));
  $$('#lessons [data-show2]').forEach(b => b.onclick = () => lesson(LESSONS[+b.dataset.show2].show2));
  window.addEventListener('resize', () => draw(performance.now()));
  await loadTx();
  heatmap(); column(); initGlobe();
}
export function onShow() { heatmap(); column(); loadTx(false); startAnim(); }

function lesson(o) {
  if (o.f) { $('#xs-f').value = o.f; if (sel) sel.freq = o.f; }
  if (o.kp != null) { manual = true; $('#xs-kp').value = o.kp; }
  if (o.dt) $('#xs-t').value = hoursTo(o.dt);
  labels(); queue(true);
}
function hoursTo(which) {      // hours from now until local solar noon/midnight/dusk at home
  if (which === 'now') return 0;
  const now = new Date(), lon = state.home[1];
  const solarNow = (now.getUTCHours() + now.getUTCMinutes() / 60 + lon / 15 + 24) % 24;
  const target = { noon: 12, midnight: 0, dusk: 18.2 }[which];
  return Math.round(((target - solarNow + 24) % 24) * 4) / 4;
}

// ---------------------------------------------------------------- transmitter search
let searchT = null;
const normName = s => (s || '').toLowerCase().replace(/[^a-z0-9]/g, '');
async function search() {
  const q = $('#xs-q').value.trim();
  const box = $('#xs-res');
  if (!q) { box.innerHTML = ''; return; }
  const num = /^\d+(\.\d+)?$/.test(q);
  const rows = await api(num ? `/schedule?freq=${q}&tol=5&limit=40` : `/schedule?q=${encodeURIComponent(q)}&limit=40`).catch(() => []);
  const ql = q.toLowerCase();
  const local = txList.filter(t => num ? Math.abs(t.freq - +q) <= 5 : t.label.toLowerCase().includes(ql));
  const wishNames = new Set(txList.filter(t => t.wish).map(t => normName(t.station)));
  const loggedNames = new Set(txList.filter(t => t.logged).map(t => normName(t.station)));
  const items = [...local.map(t => ({ ...t, kind: 'list' })),
    ...rows.filter(r => r.lat != null).map(r => ({ lat: r.lat, lon: r.lon, freq: r.freq_khz, station: r.station, schedule_id: r.id,
      label: r.station, country: r.country, site: r.site, on_air: r.on_air, score: r.score, sched: `${String(r.start_utc).padStart(4, '0')}-${String(r.end_utc).padStart(4, '0')}`, kind: 'db' }))];
  box.innerHTML = items.length ? items.slice(0, 50).map((t, i) => {
    const mark = t.kind === 'list' ? '' : (wishNames.has(normName(t.station)) ? '◇ ' : '') + (loggedNames.has(normName(t.station)) ? '✕ ' : '');
    return `<div data-i="${i}"><b>${mark}${fmt.esc(t.label)}</b> <span class="c">${fmt.khz(t.freq)}</span>
      <span class="dim">${fmt.esc(t.country || '')} · ${fmt.esc(t.site || '')}${t.sched ? ' · ' + t.sched + 'Z' : ''}</span>
      ${t.on_air === true ? '<span class="g tiny">ON AIR</span>' : t.on_air === false ? '<span class="dim tiny">off</span>' : ''}
      ${t.score != null ? `<span class="${fmt.scoreClass(t.score)} tiny">${fmt.n(t.score, 0)}</span>` : ''}</div>`;
  }).join('') : '<div class="dim">No transmitters with coordinates match.</div>';
  box.querySelectorAll('[data-i]').forEach(el => el.onclick = () => { setPath(items[+el.dataset.i]); box.innerHTML = ''; });
}

async function loadTx(selectFirst = true) {
  const [logs, w] = await Promise.all([api('/map/logs'), api('/missions/wishlist?limit=25').catch(() => ({ suggested: [], mine: [] }))]);
  const uniq = new Map(); logs.forEach(e => uniq.set(e.station + e.freq_khz, e));
  txList = [...[...uniq.values()].map(e => ({ lat: e.lat, lon: e.lon, freq: e.freq_khz, station: e.station, label: `✕ ${e.station}`, logged: true })),
    ...(w.mine || []).filter(e => e.lat != null && !e.achieved).map(e => ({ lat: e.lat, lon: e.lon, freq: e.freq_khz, station: e.station, schedule_id: e.schedule_id, label: `★ ${e.station}`, wish: true })),
    ...w.suggested.slice(0, 25).map(e => ({ lat: e.lat, lon: e.lon, freq: e.freq_khz, station: e.station, schedule_id: e.schedule_id ?? e.id, label: `◇ ${e.station}`, wish: true }))];
  if (!txList.length) txList = [{ lat: 52.65, lon: 12.91, freq: 9650, label: 'Example: Nauen, Germany' }];
  $('#xs-tx').innerHTML = txList.map((t, i) => `<option value="${i}">${fmt.esc(t.label)} · ${fmt.khz(t.freq)} kHz</option>`).join('');
  if (selectFirst && !sel) setPath(txList[0]);
  globeData = logs;
}

function setPath(o) {
  sel = { ...o };
  $('#xs-f').value = o.freq;
  $('#xs-title').textContent = `${o.label || ''} → HOME`;
  labels(); queue(true); forecast();
}
function labels() {
  const t = new Date(Date.now() + (+$('#xs-t').value) * 3600e3);
  $('#xs-tv').textContent = t.toISOString().slice(5, 16).replace('T', ' ') + 'Z';
  $('#xs-fv').textContent = $('#xs-f').value;
  $('#xs-sv').textContent = $('#xs-sfi').value + (manual ? '*' : '');
  $('#xs-kv').textContent = (+$('#xs-kp').value).toFixed(1) + (manual ? '*' : '');
}
function queue(now = false) {
  clearTimeout(fetchTimer);
  fetchTimer = setTimeout(fetchPath, now ? 0 : 120);
}
async function fetchPath() {
  if (!sel) return;
  const t = new Date(Date.now() + (+$('#xs-t').value) * 3600e3).toISOString().slice(0, 19);
  const q = new URLSearchParams({ lat: sel.lat, lon: sel.lon, freq: $('#xs-f').value, ...(+$('#xs-t').value ? { t } : {}),
    ...(manual ? { sfi: $('#xs-sfi').value, kp: $('#xs-kp').value } : {}) });
  P = await api('/prop/path?' + q);
  P.when = new Date(P.t);
  state.tipExtra = { muf: P.muf_mhz, xf: (+$('#xs-f').value / 1000).toFixed(2), absorb: P.absorption_db, hops: P.hops };
  const sc = P.score;
  const v = P.verdict || {};
  const vc = { OPEN: tc('#39ff8f'), MARGINAL: tc('#ffb627'), CLOSED: tc('#ff3b4e') }[v.state] || '#9cc';
  $('#xs-info').innerHTML = `<div style="margin-bottom:4px"><span class="verdict" style="color:${vc};border-color:${vc}">PATH ${v.state || '?'}</span>
    <span style="color:${vc}">${fmt.esc(v.text || '')}</span></div>
    <span class="${fmt.scoreClass(sc)}" style="font-size:16px">SCORE ${fmt.n(sc, 0)}</span> · ${P.mode.toUpperCase()} · ${fmt.km(P.distance_km)} · ${P.hops} HOP(S) @ ${P.elevation}° ·
    MUF <b class="c">${P.muf_mhz} MHz</b> · D-ABSORPTION <b class="a">${P.absorption_db} dB</b> · PATH DARK ${Math.round(P.dark_fraction * 100)}% · SNR ${P.snr_db} dB
    <div class="dim">${P.reasons.map(fmt.esc).join(' · ')}</div>`;
  startAnim();
}

function play() {
  if (playTimer) { clearInterval(playTimer); playTimer = null; $('#xs-play').textContent = '▶ 24H'; return; }
  $('#xs-play').textContent = '■ STOP';
  let h = +$('#xs-t').value;
  playTimer = setInterval(() => {
    h += 0.25; if (h > 36) h = -12;
    $('#xs-t').value = h; labels(); fetchPath();
  }, 220);
}

// ======================================================================== cross-section
function startAnim() {
  if (anim) return;
  let last = 0;
  const step = t => {                    // ~20 fps is plenty for the pulses and saves the CPU
    anim = requestAnimationFrame(step);
    if (t - last < 50 || !$('#t-lab').classList.contains('active')) return;
    last = t; draw(t);
  };
  anim = requestAnimationFrame(step);
}

function draw(t) {
  const cv = $('#xsec');
  const { w, h, ctx: mctx, dpr } = fitCanvas(cv);
  let ctx = mctx;
  ctx.clearRect(0, 0, w, h);
  if (!P) { ctx.fillStyle = tc('#5f8b99'); ctx.font = `${12 * dpr}px monospace`; ctx.fillText('Select a transmitter…', 20, 30); return; }
  const D = P.distance_km, f = +$('#xs-f').value / 1000;
  const L = 50 * dpr, Rr = w - 50 * dpr;
  const base = h - 26 * dpr, top = 24 * dpr;
  const sag = Math.min(70 * dpr, D / 20000 * 220 * dpr);     // visual Earth curvature
  const xOf = km => L + km / D * (Rr - L);
  const gY = x => base - sag * (1 - ((x - (L + Rr) / 2) / ((Rr - L) / 2)) ** 2);
  const aY = (x, km) => gY(x) - km / 480 * (base - top - sag * 0.2);
  const reduced = document.body.classList.contains('reduced');
  // day/night sky along the path
  const N = 80;
  const interp = d3.geoInterpolate([P.tx[1], P.tx[0]], [P.rx[1], P.rx[0]]);
  const zen = [];
  for (let i = 0; i <= N; i++) { const [lo, la] = interp(i / N); zen.push(zenith(la, lo, P.when)); }
  // the sky, layers and ground only change with the prediction: draw them once into an offscreen canvas
  const bgKey = `${P.t}|${P.tx}|${P.layer_height_km}|${(P.fof2_profile || []).join(',')}|${w}x${h}`;
  const fresh = bgKey !== bgCache.key;
  if (fresh) {
    bgCache.cv = bgCache.cv || document.createElement('canvas');
    bgCache.cv.width = w; bgCache.cv.height = h; bgCache.key = bgKey;
    ctx = bgCache.cv.getContext('2d'); ctx.clearRect(0, 0, w, h);
  }
  if (fresh) for (let i = 0; i < N; i++) {
    const x0 = L + i / N * (Rr - L), x1 = L + (i + 1) / N * (Rr - L);
    const cz = Math.cos(Math.min(95, zen[i]) * Math.PI / 180);
    const day = Math.max(0, cz);
    const g = ctx.createLinearGradient(0, top, 0, base);
    g.addColorStop(0, '#000');
    g.addColorStop(1, day > 0.02 ? `rgba(${30 + day * 40},${70 + day * 60},${120 + day * 60},${0.18 + day * 0.4})` : zen[i] < 102 ? 'rgba(80,40,30,.25)' : 'rgba(5,10,25,.4)');
    ctx.fillStyle = g; ctx.fillRect(x0, top, x1 - x0 + 1, base - top);
  }
  // layers
  const layerBand = (kmFn, thick, densFn, rgb) => {
    for (let i = 0; i < N; i++) {
      const x = L + (i + 0.5) / N * (Rr - L);
      const d = densFn(zen[i]);
      if (d < 0.02) continue;
      const y = aY(x, kmFn(zen[i]));
      const g = ctx.createLinearGradient(0, y - thick, 0, y + thick);
      g.addColorStop(0, `rgba(${rgb},0)`); g.addColorStop(0.5, `rgba(${rgb},${Math.min(0.85, 0.1 + d * 0.7)})`); g.addColorStop(1, `rgba(${rgb},0)`);
      ctx.fillStyle = g; ctx.fillRect(x - (Rr - L) / N / 2, y - thick, (Rr - L) / N + 1, thick * 2);
    }
  };
  const cosz = z => Math.max(0, Math.cos(Math.min(95, z) * Math.PI / 180));
  const sfi = P.sfi || 100;
  // foF2 along the path comes from the server model (with its ionosonde correction); the local formula is
  // only a fallback for old servers
  const prof = P.fof2_profile;
  const foAt = i => prof && prof.length ? prof[Math.min(prof.length - 1, Math.round(i / N * (prof.length - 1)))] : null;
  const fo = z => { const c = Math.cos(z * Math.PI / 180); const pk = 3 + 0.055 * sfi, nt = 2 + 0.012 * sfi; return c >= 0.05 ? Math.max(pk * c ** 0.25, nt) : Math.max(nt, pk * 0.05 ** 0.25 + (nt - pk * 0.05 ** 0.25) * Math.min(1, (0.05 - c) / 0.35)); };
  if (fresh) {
    layerBand(() => 75, 8 * dpr, z => cosz(z) ** 1.3, '255,59,78');
    layerBand(() => 110, 7 * dpr, z => 0.15 + 0.85 * cosz(z) ** 0.5, '255,182,39');
  }
  const zi = new Map(zen.map((z, i) => [i, z]));
  if (fresh) { // F2 band drawn from the model's foF2 profile
    for (let i = 0; i < N; i++) {
      const x = L + (i + 0.5) / N * (Rr - L);
      const fv = foAt(i) ?? fo(zi.get(i));
      const y = aY(x, (P.layer_height_km || 300));
      const d = fv / 12, thick = 20 * dpr;
      const g = ctx.createLinearGradient(0, y - thick, 0, y + thick);
      g.addColorStop(0, 'rgba(57,255,143,0)'); g.addColorStop(0.5, `rgba(57,255,143,${Math.min(0.85, 0.1 + d * 0.7)})`); g.addColorStop(1, 'rgba(57,255,143,0)');
      ctx.fillStyle = g; ctx.fillRect(x - (Rr - L) / N / 2, y - thick, (Rr - L) / N + 1, thick * 2);
    }
  }
  // ground
  if (fresh) {
    ctx.beginPath(); ctx.moveTo(L - 30 * dpr, base + 30 * dpr);
    for (let x = L - 30 * dpr; x <= Rr + 30 * dpr; x += 4) ctx.lineTo(x, gY(x));
    ctx.lineTo(Rr + 30 * dpr, base + 30 * dpr); ctx.closePath();
    ctx.fillStyle = tc('#04141c'); ctx.fill(); ctx.strokeStyle = tc('#1fb7d6'); ctx.lineWidth = 1.2 * dpr; ctx.stroke();
  }
  ctx = mctx;
  ctx.drawImage(bgCache.cv, 0, 0);
  // layer labels
  ctx.font = `${10 * dpr}px monospace`;
  [['D 75km', 75, tc('#ff3b4e')], ['E 110km', 110, tc('#ffb627')], ['F2', 280, tc('#39ff8f')]].forEach(([s, km, c]) => { ctx.fillStyle = c; ctx.fillText(s, 4 * dpr, aY(L, km) + 3 * dpr); });
  // distance ticks
  ctx.fillStyle = tc('#3a6878');
  const tick = D > 8000 ? 2000 : D > 3000 ? 1000 : D > 1000 ? 250 : 100;
  for (let km = tick; km < D; km += tick) { const x = xOf(km); ctx.fillRect(x, gY(x), 1, 5 * dpr); ctx.fillText(`${km}`, x - 10 * dpr, gY(x) + 16 * dpr); }

  const now = reduced ? 0 : t;
  // use the propagation model's own foF2 (incl. ionosonde correction) so the picture always agrees with the verdict
  const foModel = P.fof2_points && P.fof2_points.length ? Math.min(...P.fof2_points) : null;   // the controlling (lowest) point, as the MUF uses
  const fo0 = foModel ?? fo(zen[0]);
  // groundwave
  if (f < 6) {
    const gwKm = Math.min(D, f < 2 ? 320 : 90);
    const gg = ctx.createLinearGradient(xOf(0), 0, xOf(gwKm), 0);
    gg.addColorStop(0, 'rgba(45,226,255,.9)'); gg.addColorStop(1, 'rgba(45,226,255,0)');
    ctx.strokeStyle = gg; ctx.lineWidth = 4 * dpr; ctx.beginPath();
    for (let km = 0; km <= gwKm; km += gwKm / 30) { const x = xOf(km); km ? ctx.lineTo(x, gY(x) - 3 * dpr) : ctx.moveTo(x, gY(x) - 3 * dpr); }
    ctx.stroke();
  }
  // fan of rays from TX (first hop) at several elevation angles
  const hF = P.layer_height_km || (250 + 80 * (1 - cosz(zen[0])));
  const absorbTx = cosz(zen[0]) ** 1.3 * 677 / ((f + 1.2) ** 1.98 + 10.2);
  // a ray at elevation β meets the layer at incidence i with sin i = R cos β / (R + h) (curved Earth);
  // it returns if f ≤ foF2 · sec i  (secant law) — the same physics the model uses for the MUF
  const Re = 6371;
  const returns = el => { const si = Re * Math.cos(el * Math.PI / 180) / (Re + hF); return f <= fo0 / Math.sqrt(Math.max(1e-6, 1 - si * si)); };
  // curved-Earth hop length for a takeoff angle β: d = 2R(π/2 − β − asin(R cos β / (R + h)))
  const hopKm = el => { const b = el * Math.PI / 180; return 2 * Re * (Math.PI / 2 - b - Math.asin(Re * Math.cos(b) / (Re + hF))); };
  for (const el of [4, 8, 14, 22, 35, 55, 75]) {
    const be = el * Math.PI / 180;
    const reflects = returns(el);
    const halfKm = hopKm(el) / 2;
    const xs = xOf(0), ys = gY(xs);
    const apexX = xOf(Math.min(halfKm, D * 1.2));
    const alpha = Math.max(0.08, Math.exp(-absorbTx / (12 + f * 2)) * 0.6);
    ctx.lineWidth = 1 * dpr; ctx.setLineDash(reflects ? [] : [4 * dpr, 4 * dpr]);
    ctx.strokeStyle = reflects ? `rgba(45,226,255,${alpha})` : `rgba(255,59,78,${0.45})`;
    ctx.beginPath(); ctx.moveTo(xs, ys);
    if (reflects) {
      const ax = apexX, ay = aY(ax, hF);
      const lx = xOf(Math.min(2 * halfKm, D * 1.5));
      ctx.quadraticCurveTo(ax, ay - (ay - ys) * 0.15, ax, ay);
      ctx.quadraticCurveTo(ax, ay - (ay - ys) * 0.15, lx, gY(Math.min(lx, Rr + 30 * dpr)));
    } else {
      const ex = xOf(Math.min(halfKm * 1.6, D)), ey = top - 4 * dpr;
      ctx.quadraticCurveTo(xOf(Math.min(halfKm, D)), aY(xOf(Math.min(halfKm, D)), hF), ex, ey);
    }
    ctx.stroke(); ctx.setLineDash([]);
  }
  // skip zone (curved Earth): steepest returning ray has cos β_s = ((R+h)/R)·sqrt(1 − (foF2/f)²)
  let skipKm = 0;
  if (f > fo0) {
    const cb = (Re + hF) / Re * Math.sqrt(1 - (fo0 / f) ** 2);
    skipKm = cb >= 1 ? Infinity : hopKm(Math.acos(cb) * 180 / Math.PI);
  }
  const gwEnd = f < 6 ? (f < 2 ? 320 : 90) : 20;
  if (skipKm > gwEnd && gwEnd < D) {
    const x0 = xOf(gwEnd), x1 = xOf(Math.min(skipKm, D));
    ctx.fillStyle = 'rgba(255,59,78,.10)'; ctx.fillRect(x0, top, x1 - x0, base - top);
    ctx.fillStyle = tc('#ff3b4e');
    const lbl = skipKm < D ? `SKIP ZONE to ~${Math.round(skipKm)} km (too close for skywave) · you are beyond it`
      : isFinite(skipKm) ? `SKIP ZONE ~${Math.round(skipKm)} km: you are INSIDE it` : 'NO RAY RETURNS: frequency far above the MUF';
    ctx.fillText(lbl, Math.max(L, (x0 + x1) / 2 - ctx.measureText(lbl).width / 2), gY((x0 + x1) / 2) - 8 * dpr);
  }
  // the actual takeoff angle of YOUR path (from the model) — this is the ray that matters
  if (P.mode !== 'groundwave' && P.elevation != null && P.hops) {
    const el = P.elevation, ok2 = returns(el);
    const xs = xOf(0), ys = gY(xs), xm = xOf(D / P.hops / 2);
    ctx.save(); ctx.strokeStyle = ok2 ? tc('#ffffff') : tc('#ff3b4e'); ctx.lineWidth = 1.6 * dpr; ctx.setLineDash([2 * dpr, 3 * dpr]);
    ctx.beginPath(); ctx.moveTo(xs, ys); ctx.lineTo(xm, aY(xm, hF)); ctx.stroke(); ctx.restore();
    ctx.fillStyle = ok2 ? tc('#ffffff') : tc('#ff3b4e');
    ctx.fillText(`YOUR PATH: ${el}° takeoff → ${ok2 ? 'reflects' : 'escapes'}`, xs + 14 * dpr, ys - 48 * dpr);
  }
  // main path hops (TX -> RX)
  const ok = P.score > 5;
  const hops = P.hops, hLayer = P.layer_height_km || 300;
  const pts = [];
  for (let i = 0; i < hops; i++) {
    const x0 = xOf(D * i / hops), x1 = xOf(D * (i + 1) / hops), xm = (x0 + x1) / 2;
    const zi = zen[Math.round((i + 0.5) / hops * N)];
    const hh = hLayer > 200 ? 250 + 80 * (1 - cosz(zi)) : hLayer;
    pts.push([x0, gY(x0)], [xm, aY(xm, hh)]);
    if (i === hops - 1) pts.push([x1, gY(x1)]);
  }
  const pathAlpha = ok ? Math.max(0.35, P.score / 100) : 0.5;
  const col = ok ? tc('#39ff8f') : tc('#ff3b4e');
  ctx.strokeStyle = col; ctx.globalAlpha = pathAlpha; ctx.lineWidth = 2.2 * dpr; ctx.shadowColor = col; ctx.shadowBlur = 10;
  if (!ok) ctx.setLineDash([6 * dpr, 5 * dpr]);
  ctx.beginPath(); pts.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)); ctx.stroke();
  ctx.setLineDash([]); ctx.shadowBlur = 0; ctx.globalAlpha = 1;
  // bounce flashes + traveling packets
  pts.forEach(([x, y], i) => {
    if (i % 2 === 1) {
      const pulse = 0.5 + 0.5 * Math.sin(now / 300 + i);
      ctx.fillStyle = `rgba(255,255,255,${ok ? 0.4 + pulse * 0.5 : 0.25})`; ctx.beginPath(); ctx.arc(x, y, (3 + pulse * 3) * dpr, 0, 7); ctx.fill();
    } else if (i > 0 && i < pts.length - 1) {
      ctx.strokeStyle = 'rgba(57,255,143,.5)'; ctx.beginPath(); ctx.arc(x, y, 5 * dpr, Math.PI, 0); ctx.stroke();
    }
  });
  if (ok) {
    const seg = [];
    let total = 0;
    for (let i = 1; i < pts.length; i++) { const d = Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]); seg.push(d); total += d; }
    for (let k = 0; k < 3; k++) {
      let s = ((now / 9 + k * total / 3) % total);
      let i = 0; while (i < seg.length - 1 && s > seg[i]) { s -= seg[i]; i++; }
      const fr = s / seg[i], x = pts[i][0] + (pts[i + 1][0] - pts[i][0]) * fr, y = pts[i][1] + (pts[i + 1][1] - pts[i][1]) * fr;
      ctx.fillStyle = bandColor(f * 1000); ctx.shadowColor = ctx.fillStyle; ctx.shadowBlur = 12;
      ctx.beginPath(); ctx.arc(x, y, 3.5 * dpr, 0, 7); ctx.fill(); ctx.shadowBlur = 0;
    }
  }
  // TX / RX markers
  const tx = xOf(0), rx = xOf(D);
  ctx.strokeStyle = tc('#2de2ff'); ctx.lineWidth = 2 * dpr;
  ctx.beginPath(); ctx.moveTo(tx, gY(tx)); ctx.lineTo(tx, gY(tx) - 22 * dpr); ctx.moveTo(tx - 7 * dpr, gY(tx)); ctx.lineTo(tx, gY(tx) - 22 * dpr); ctx.lineTo(tx + 7 * dpr, gY(tx)); ctx.stroke();
  for (let r = 1; r <= 3; r++) { const ph = ((now / 600) + r / 3) % 1; ctx.strokeStyle = `rgba(45,226,255,${1 - ph})`; ctx.beginPath(); ctx.arc(tx, gY(tx) - 22 * dpr, ph * 18 * dpr, -Math.PI * 0.9, -Math.PI * 0.1); ctx.stroke(); }
  ctx.fillStyle = tc('#2de2ff'); ctx.fillText('TX', tx - 6 * dpr, gY(tx) + 16 * dpr);
  ctx.strokeStyle = col; ctx.beginPath(); ctx.arc(rx, gY(rx) - 6 * dpr, 6 * dpr, 0, 7); ctx.stroke();
  ctx.fillStyle = col; ctx.fillText(ok ? 'HOME ✓' : 'HOME ✕', rx - 22 * dpr, gY(rx) + 16 * dpr);
  // HUD readout
  ctx.fillStyle = tc('#e8fbff'); ctx.font = `bold ${12 * dpr}px monospace`;
  ctx.fillText(`${f.toFixed(3)} MHz   MUF ${P.muf_mhz} MHz   foF2 ${fo0.toFixed(2)} MHz @ ${Math.round(hF)} km   ${P.mode.toUpperCase()}`, L, 16 * dpr);
  ctx.font = `${10 * dpr}px monospace`; ctx.fillStyle = tc('#5f8b99');
  ctx.fillText('cyan = rays that return · red dashed = rays too steep for this frequency, they escape (normal: only low rays come back) · green = your path', L, 30 * dpr);
}

// ======================================================================== heatmap / forecast / column
async function heatmap() {
  const d = await api('/prop/heatmap');
  const el = $('#heat');
  el.style.gridTemplateColumns = `46px repeat(${d.rows.length}, 1fr)`;
  let html = '<div></div>' + d.rows.map(r => `<div class="dim">${r.t.slice(11, 13)}</div>`).join('');
  for (const b of d.bands) {
    html += `<div class="c" style="text-align:left">${b}</div>` + d.rows.map(r => {
      const s = r[b];
      return `<div title="${b} ${r.t.slice(11, 16)}Z score ${s}" style="background:${scoreColor(s)}${Math.round(20 + s * 1.6).toString(16).padStart(2, '0')};color:${s > 50 ? '#001' : '#9cc'}">${s}</div>`;
    }).join('');
  }
  el.innerHTML = html;
}
async function forecast() {
  if (!sel) return;
  const d = await api(`/prop/forecast?lat=${sel.lat}&lon=${sel.lon}&freq=${sel.freq}&hours=48${sel.schedule_id ? '&schedule_id=' + sel.schedule_id : ''}`);
  const s = d3.select('#fc'); s.selectAll('*').remove();
  const r = s.node().getBoundingClientRect(), w = r.width || 340, h = 150, m = { l: 26, r: 6, t: 8, b: 18 };
  const x = d3.scaleTime().domain(d3.extent(d, p => new Date(p.t))).range([m.l, w - m.r]);
  const y = d3.scaleLinear().domain([0, 100]).range([h - m.b, m.t]);
  s.append('g').attr('transform', `translate(0,${h - m.b})`).call(d3.axisBottom(x).ticks(6).tickFormat(d3.utcFormat('%H'))).attr('color', tc('#3a6878')).attr('font-size', 9);
  s.append('g').attr('transform', `translate(${m.l},0)`).call(d3.axisLeft(y).ticks(4)).attr('color', tc('#3a6878')).attr('font-size', 9);
  s.append('path').datum(d).attr('d', d3.area().x(p => x(new Date(p.t))).y0(h - m.b).y1(p => y(p.score)).curve(d3.curveMonotoneX)).attr('fill', 'rgba(57,255,143,.18)');
  s.append('path').datum(d).attr('d', d3.line().x(p => x(new Date(p.t))).y(p => y(p.score)).curve(d3.curveMonotoneX)).attr('fill', 'none').attr('stroke', tc('#39ff8f')).attr('stroke-width', 1.6);
  const best = d.reduce((a, b) => b.score > a.score ? b : a, d[0]);
  s.append('circle').attr('cx', x(new Date(best.t))).attr('cy', y(best.score)).attr('r', 4).attr('fill', tc('#ffb627'));
  $('#fc-best').innerHTML = `BEST WINDOW: <b class="a">${fmt.utc(best.t)}</b> (score ${best.score}, MUF ${best.muf} MHz)`;
}
async function column() {
  const d = await api('/prop/layers');
  const cv = $('#column');
  const { w, h, ctx, dpr } = fitCanvas(cv);
  ctx.clearRect(0, 0, w, h);
  const y = km => h - 16 * dpr - km / 420 * (h - 30 * dpr);
  const bar = (name, L, c, txt) => {
    const yy = y(L.h), bw = (w - 120 * dpr) * Math.min(1, L.density);
    ctx.fillStyle = c + '33'; ctx.fillRect(70 * dpr, yy - 9 * dpr, w - 120 * dpr, 18 * dpr);
    ctx.fillStyle = c; ctx.shadowColor = c; ctx.shadowBlur = 8; ctx.fillRect(70 * dpr, yy - 9 * dpr, bw, 18 * dpr); ctx.shadowBlur = 0;
    ctx.font = `${10 * dpr}px monospace`; ctx.fillText(`${name} ${L.h}km`, 4 * dpr, yy + 4 * dpr);
    ctx.fillStyle = tc('#e8fbff'); ctx.fillText(txt, 76 * dpr, yy + 4 * dpr);
  };
  bar('D', d.D, tc('#ff3b4e'), d.D.density > 0.05 ? `absorbing ${(d.D.density * 100).toFixed(0)}%` : 'gone (night)');
  bar('E', d.E, tc('#ffb627'), `foE≈${d.E.foE} MHz`);
  if (d.F1.density > 0.05) bar('F1', d.F1, tc('#2de2ff'), 'daytime');
  bar('F2', d.F2, tc('#39ff8f'), `foF2≈${d.F2.foF2} MHz`);
  ctx.fillStyle = tc('#04141c'); ctx.fillRect(0, h - 14 * dpr, w, 14 * dpr);
  ctx.fillStyle = tc('#5f8b99'); ctx.font = `${10 * dpr}px monospace`; ctx.fillText(`solar zenith ${d.zenith}°`, 4 * dpr, h - 3 * dpr);
}

// ======================================================================== globe of connections
async function initGlobe() {
  const w50 = await fetch('/static/geo/countries-110m.json').then(r => r.json());
  globeWorld = { land: topojson.feature(w50, w50.objects.countries), mesh: topojson.mesh(w50, w50.objects.countries, (a, b) => a !== b) };
  globeRot = [-state.home[1], -Math.max(-50, Math.min(50, state.home[0]))];
  const svg = d3.select('#globe');
  svg.call(d3.drag().on('drag', ev => { globeRot = [globeRot[0] + ev.dx * 0.4, Math.max(-80, Math.min(80, globeRot[1] - ev.dy * 0.4))]; }));
  const t0 = performance.now();
  const loop = t => {
    requestAnimationFrame(loop);
    if (!$('#t-lab').classList.contains('active')) return;
    if (!document.body.classList.contains('reduced')) globeRot[0] += 0.04;
    drawGlobe(t - t0);
  };
  requestAnimationFrame(loop);
}
let gTick = 0, globeVisible = true, globeSize = null;
function drawGlobe(t) {
  // ~10 fps, and only while the globe is actually on screen (it rebuilds the whole SVG each frame)
  if (!globeWorld || (gTick++ % 6) || !globeVisible) return;
  const svg = d3.select('#globe');
  if (!globeSize) {
    const node = svg.node();
    if ('IntersectionObserver' in window) new IntersectionObserver(es => { globeVisible = es[0].isIntersecting; }).observe(node);
    const measure = () => { const b = node.getBoundingClientRect(); globeSize = { width: b.width, height: b.height }; };
    measure();
    if ('ResizeObserver' in window) new ResizeObserver(measure).observe(node);
  }
  const r = globeSize, w = r.width || 600, h = r.height || 420;
  const proj = d3.geoOrthographic().scale(Math.min(w, h) / 2.1).translate([w / 2, h / 2]).rotate(globeRot).clipAngle(90);
  const path = d3.geoPath(proj);
  svg.selectAll('*').remove();
  svg.append('path').datum({ type: 'Sphere' }).attr('d', path).attr('fill', tc('#020b12')).attr('stroke', tc('#12697a'));
  svg.append('path').datum(d3.geoGraticule10()).attr('d', path).attr('fill', 'none').attr('stroke', tc('#0d2a36')).attr('stroke-width', .5);
  svg.append('path').datum(globeWorld.land).attr('d', path).attr('fill', tc('#04141c'));
  svg.append('path').datum(globeWorld.mesh).attr('d', path).attr('fill', 'none').attr('stroke', tc('#1fb7d6')).attr('stroke-width', .6);
  const [hl, ho] = state.home;
  const center = [-globeRot[0], -globeRot[1]];
  const vis = p => d3.geoDistance(p, center) < Math.PI / 2 - 0.02;
  for (const e of globeData) {
    const col = bandColor(e.freq_khz);
    svg.append('path').datum({ type: 'LineString', coordinates: [[e.lon, e.lat], [ho, hl]] }).attr('d', path).attr('fill', 'none').attr('stroke', col).attr('stroke-width', 1.4).attr('opacity', .8)
      .style('filter', `drop-shadow(0 0 3px ${col})`);
    const n = Math.max(1, Math.ceil(dist(e.lat, e.lon, hl, ho) / 4000));
    const ip = d3.geoInterpolate([e.lon, e.lat], [ho, hl]);
    for (let i = 0; i < n; i++) {
      const b = ip((2 * i + 1) / (2 * n));
      if (vis(b)) { const [x, y] = proj(b); svg.append('circle').attr('cx', x).attr('cy', y).attr('r', 2.5).attr('fill', '#fff').attr('opacity', .7); }
    }
    const fr = ((t / (3500 - Math.min(2500, e.freq_khz / 10))) + e.id * 0.17) % 1;
    const pp = ip(fr);
    if (vis(pp)) { const [x, y] = proj(pp); svg.append('circle').attr('cx', x).attr('cy', y).attr('r', 3).attr('fill', col).style('filter', `drop-shadow(0 0 4px ${col})`); }
    if (vis([e.lon, e.lat])) { const [x, y] = proj([e.lon, e.lat]); svg.append('path').attr('d', `M${x - 4},${y - 4}L${x + 4},${y + 4}M${x - 4},${y + 4}L${x + 4},${y - 4}`).attr('stroke', col).attr('stroke-width', 2); }
  }
  if (vis([ho, hl])) { const [x, y] = proj([ho, hl]); svg.append('circle').attr('cx', x).attr('cy', y).attr('r', 6).attr('fill', 'none').attr('stroke', tc('#39ff8f')).attr('stroke-width', 2); }
  if (!globeData.length) svg.append('text').attr('x', w / 2).attr('y', h - 10).attr('text-anchor', 'middle').attr('fill', tc('#5f8b99')).attr('font-size', 11).text('Log stations with coordinates to see your connections here');
}
