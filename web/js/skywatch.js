import { $, $$, api, bus, fitCanvas, fmt, post, state, toast, tc } from './core.js';

const LEARN = {
  sun: `<b>Why the Sun matters:</b> Extreme-ultraviolet light from the Sun knocks electrons off gas molecules 60–400 km up, creating the <b>ionosphere</b>. Those free electrons bend radio waves back to Earth. More sunspots and active regions (bright patches here) = more ionization = higher frequencies work. <br><br><span class="c">TECH:</span> SDO/AIA 193 Å shows the corona at ~1.2 MK. SFI (F10.7) is a proxy for the EUV flux that ionizes the F2 layer.`,
  flux: `<b>Solar Flux Index trend.</b> Rising SFI over days means the ionosphere is getting denser — the Maximum Usable Frequency climbs, and the 19/16/13 m bands open longer by day. Below ~80, upper SW is often dead; above ~150, it's great.<br><br><span class="c">TECH:</span> daily 10.7 cm flux (sfu) at local noon, Penticton BC.`,
  xray: `<b>Solar flares.</b> X-rays from a flare reach Earth in 8 minutes and over-ionize the low <b>D layer</b> on the sunlit half of the planet, absorbing shortwave — a <i>Short-Wave Fade-out</i>. Night-side paths are unaffected. Fades last minutes to an hour or two.<br><br><span class="c">TECH:</span> GOES 0.1–0.8 nm flux; class letters are decades: A,B,C,M,X = 10⁻⁸…10⁻⁴ W/m².`,
  kp: `<b>Geomagnetic storms.</b> When a burst of solar wind hits Earth's magnetic field, the polar ionosphere is disturbed: signals crossing high latitudes (e.g. Europe → North America) get weak, watery and fluttery. MW at night also suffers. Calm Kp (0–2) is ideal, especially for AM DX.<br><br><span class="c">TECH:</span> planetary 3-hour K index; Kp 5 = G1, 9 = G5. Storm effects: auroral absorption, F2 depletion ("negative phase").`,
  wind: `<b>Solar wind: early warning.</b> The DSCOVR satellite sits 1.5 million km sunward and measures the wind ~30–60 minutes before it hits us. Speed above ~500 km/s with <b>Bz negative</b> (southward) lets energy pour into the magnetosphere → storms.<br><br><span class="c">TECH:</span> proton speed/density; IMF Bz in GSM coordinates (nT).`,
  iono: `<b>Real ionosphere measurements.</b> An ionosonde is a radar that sweeps upward in frequency; echoes reveal each layer's height and density. <b>foF2</b> is the highest frequency that bounces straight back. Over a long path, signals hit the layer at a shallow angle, so frequencies up to ~3× foF2 still reflect — that's <b>MUF(3000)</b>.<br><br><span class="c">TECH:</span> GIRO network via KC2G; MUF = foF2 × M(3000)F2; hmF2 = peak height.`,
  local: `<b>Your sky.</b> MW (AM) skywave needs darkness along the path because the absorbing D layer only exists in sunlight; it fades ~30 minutes after sunset. Thunderstorms within ~1000 km create static crashes (QRN), worst on MW and in summer.<br><br><span class="c">TECH:</span> solar elevation; CAPE (convective energy) &gt;1000 J/kg and weather codes 95–99 = thunderstorm risk.`,
  board: `<b>Band status board.</b> DX-HQ's model checks sample paths in 8 directions from your home for every band. GREEN = open (good chance), AMBER = marginal, RED = closed. Low bands go green at night, high bands by day.<br><br><span class="c">TECH:</span> average of best-direction modelled scores at 2 distances per band, with live SFI/Kp/X-ray and ionosonde correction for "NOW".`,
  cycle: `<b>The 11-year solar cycle.</b> Sunspot numbers rise and fall roughly every 11 years. Cycle 25 peaked around 2024–25; in late 2026 we're on the way down, so the high SW bands open less often while MW and the 49/41/31 m bands stay reliable — and MW DX improves toward solar minimum.<br><br><span class="c">TECH:</span> monthly international sunspot number with NOAA predicted range.`,
  alerts: `<b>Official alerts</b> from NOAA's Space Weather Prediction Center: flare (radio blackout R-scale), geomagnetic storm (G-scale) and radiation storm (S-scale) messages.`,
  layers: `<b>The ionosphere through the day.</b> Watch the time-lapse: at sunrise the <span class="r">D layer</span> forms and starts absorbing AM; the <span class="a">E</span> and <span class="c">F</span> layers thicken; at night D vanishes, E weakens and F2 rises higher and thins — so lower frequencies work for long distance.<br><br><span class="c">TECH:</span> relative densities from the model vs local solar time at your location.`,
};

let data = {}, board = {}, sun = {}, layersAnim = null;

// ---- live Sun: NASA SDO 48-hour movies (looping), with the HUD scanlines and a halo that reacts to flares
const SUN_CH = {
  '0193': ['193 CORONA', 'AIA 193 Å: the corona at ~1.2 million °C. Bright patches = active regions (they drive the SFI); dark patches = coronal holes, the source of fast solar wind that can stir up Kp 2-4 days later.'],
  '0171': ['171 LOOPS', 'AIA 171 Å: magnetic loops arching above active regions. Twisting, brightening loops are where flares start.'],
  '0304': ['304 PROMINENCES', 'AIA 304 Å: the chromosphere. Prominences on the edge and dark filaments on the disc; when one lifts off, it can become a CME.'],
  '0131': ['131 FLARES', 'AIA 131 Å: only the hottest plasma (~10 million °C) glows, so flares light up here first; that is the moment the dayside shortwave can fade out.'],
  'HMIIC': ['SPOTS', 'HMI visible light: what the Sun looks like to the eye (filtered). The dark sunspots are the strong magnetic regions counted in the sunspot number.'],
};
let sunCh = SUN_CH[localStorage.getItem('dxhq.sunch')] ? localStorage.getItem('dxhq.sunch') : '0193';
let sunPaused = localStorage.getItem('dxhq.sunpaused') === '1', sunVisible = false, sunRetry = null, sunTries = 0;

function sunPlay() {
  const v = $('#sunvid');
  if (!v || !v.classList.contains('on')) return;
  if (sunVisible && !sunPaused && !document.hidden) v.play().catch(() => {});
  else v.pause();
  $('#sunpause').textContent = sunPaused ? '▶' : '⏸';
}

function setSun(ch, retry = false) {
  sunCh = ch; localStorage.setItem('dxhq.sunch', ch);
  if (!retry) { sunTries = 0; $('#sunimg').src = `/api/space/sun.jpg?ch=${ch}`; }
  clearTimeout(sunRetry);
  const v = $('#sunvid');
  if (!retry) v.classList.remove('on');
  $('#sunlive').innerHTML = '<span class="a">LOADING 48 H MOVIE…</span>';
  v.onloadeddata = () => {
    if (sunCh !== ch) return;
    v.classList.add('on');
    $('#sunlive').innerHTML = '<span class="r blink">●</span> <b>LIVE</b> <span class="dim">· last 48 h, looping</span>';
    sunPlay();
  };
  v.onerror = () => {
    if (sunCh !== ch) return;
    if (state.config?.demo) { $('#sunlive').innerHTML = '<span class="dim">STILL IMAGE · demo station (the live 48 h movie plays in your own station)</span>'; return; }
    $('#sunlive').innerHTML = '<span class="dim">STILL IMAGE · movie downloading from NASA…</span>';
    if (++sunTries < 20) sunRetry = setTimeout(() => setSun(ch, true), 15000);   // the server fetches it in the background
    else $('#sunlive').innerHTML = '<span class="dim">STILL IMAGE (live movie unavailable)</span>';
  };
  v.src = `/api/space/sun.mp4?ch=${ch}&v=${Math.floor(Date.now() / 9e5)}`;     // new copy at most every 15 min
  $$('[data-sunch]').forEach(b => b.classList.toggle('active', b.dataset.sunch === ch));
  $('#sundesc').textContent = SUN_CH[ch][1];
}

function initSun() {
  $$('[data-sunch]').forEach(b => b.onclick = () => setSun(b.dataset.sunch));
  $('#sunpause').onclick = () => { sunPaused = !sunPaused; localStorage.setItem('dxhq.sunpaused', sunPaused ? '1' : '0'); sunPlay(); };
  // only decode the movie while you can see it (saves CPU for the audio)
  new IntersectionObserver(es => { sunVisible = es[0].isIntersecting; sunPlay(); }).observe($('#sunbox'));
  document.addEventListener('visibilitychange', sunPlay);
  setSun(sunCh);
}

export function init() {
  const grid = $('#skygrid');
  const inst = (id, title, tip, body, span = 1) =>
    `<div class="panel inst" id="i-${id}" data-tip="${tip}" style="grid-column: span ${span}"><h3>${title}</h3><span class="learn">ⓘ LEARN</span>
     <div class="front">${body}</div><div class="back">${LEARN[id]}</div></div>`;
  grid.innerHTML = [
    inst('sun', 'THE SUN // SDO LIVE', 'sky-sun', `<div class="row"><div class="sunbox" id="sunbox"><div class="sunhalo"></div><div class="sundisc">
         <img id="sunimg" alt="Sun" src="/api/space/sun.jpg?ch=${sunCh}"><video id="sunvid" muted loop playsinline preload="auto" disablepictureinpicture></video>
         <div class="sunscan"></div><div class="sunbeam"></div></div></div>
       <div class="col" style="min-width:110px">
       <div><span class="dim small">SFI</span><div class="bignum c" id="sk-sfi">--</div></div><div><span class="dim small">SUNSPOTS ~</span><div class="bignum a" id="sk-ssn">--</div></div>
       <div class="tiny" id="sunlive"><span class="dim">STILL IMAGE</span></div></div></div>
       <div class="sunch" data-tip="sunChannel">${Object.entries(SUN_CH).map(([k, v]) => `<button data-sunch="${k}">${v[0]}</button>`).join('')}
         <button id="sunpause" title="pause / play the movie">⏸</button></div>
       <div class="tiny dim" id="sundesc"></div>`),
    inst('flux', 'SOLAR FLUX // 30 DAYS', 'sky-flux', '<svg id="sk-fluxc" style="width:100%;height:170px"></svg>'),
    inst('xray', 'X-RAY FLUX // GOES 24H', 'sky-xray', '<div class="row"><span class="bignum" id="sk-xc">--</span><span id="sk-xmsg" class="small"></span></div><svg id="sk-xrayc" style="width:100%;height:150px"></svg>'),
    inst('kp', 'GEOMAGNETIC // Kp', 'sky-kp', '<div class="row"><span class="bignum" id="sk-kp">--</span><span class="small dim">A-index <b id="sk-a" class="c">--</b></span></div><svg id="sk-kpc" style="width:100%;height:150px"></svg>'),
    inst('wind', 'SOLAR WIND // DSCOVR L1', 'sky-wind', `<div class="row" style="justify-content:space-around"><div><span class="dim small">SPEED km/s</span><div class="bignum c" id="sk-v">--</div></div>
       <div><span class="dim small">DENSITY p/cm³</span><div class="bignum" id="sk-n">--</div></div><div><span class="dim small">Bz nT</span><div class="bignum" id="sk-bz">--</div></div></div><svg id="sk-windc" style="width:100%;height:110px"></svg>`),
    inst('iono', 'IONOSONDES NEAREST YOU', 'sky-iono', '<div id="sk-iono"></div>'),
    inst('local', 'LOCAL CONDITIONS', 'sky-local', '<div id="sk-local"></div>'),
    inst('board', 'BAND CONDITIONS BOARD', 'sky-board', '<div id="sk-board" class="board"></div>'),
    inst('layers', 'IONOSPHERE TIME-LAPSE', 'sky-layers', '<canvas id="sk-layers" height="230" style="width:100%"></canvas>'),
    inst('cycle', 'SOLAR CYCLE 25', 'sky-cycle', '<svg id="sk-cycle" style="width:100%;height:170px"></svg>'),
    inst('alerts', 'NOAA ALERTS', 'sky-alerts', '<div id="sk-alerts" class="small scroll" style="max-height:200px"></div>'),
  ].join('');
  initSun();
  $$('.inst .learn').forEach(l => l.onclick = () => { const p = l.parentElement; p.classList.toggle('flipped'); l.textContent = p.classList.contains('flipped') ? '◀ BACK' : 'ⓘ LEARN'; });
  $('#sky-refresh').onclick = async () => { toast('Refreshing space-weather feeds…'); await post('/space/refresh'); load(); };
  $('#sky-brief').onclick = async () => {
    const o = $('#sky-brief-out'); o.classList.remove('hidden'); o.textContent = 'Generating operator briefing with local AI…';
    try { o.textContent = (await post('/ai/briefing')).text; } catch (e) { o.textContent = 'AI unavailable: ' + e.message + '\nInstall Ollama (ollama.com) and pull a model, then set it in SYSTEM.'; }
  };
  bus.on('space', () => { if ($('#t-sky').classList.contains('active')) load(); });
}
export function onShow() { load(); startLayers(); }

async function load() {
  [data, board, sun] = await Promise.all([api('/space'), api('/prop/board'), api('/sun')]);
  const sm = data.summary || {};
  $('#sky-upd').textContent = 'FEEDS ' + fmt.utc(sm.fetched_utc) + (Object.keys(sm.errors || {}).length ? ' · errors: ' + Object.keys(sm.errors).join(',') : '');
  $('#sk-sfi').textContent = fmt.n(sm.sfi, 0); $('#sk-ssn').textContent = fmt.n(sm.ssn, 0);
  // xray
  const x = data.xray || {};
  $('#sunbox').dataset.flare = (x.class || 'A')[0] + (x.blackout ? ' fade' : '');   // the halo reacts to flares
  const xc = $('#sk-xc'); xc.textContent = x.class || '--'; xc.className = 'bignum ' + (x.class && 'MX'.includes(x.class[0]) ? 'r' : 'a');
  $('#sk-xmsg').innerHTML = x.blackout ? '<span class="r">⚠ FLARE: dayside HF fade-out likely</span>' : `6h peak ${x.peak_class || '--'} · no blackout`;
  // kp
  const kp = data.kp || {};
  const ke = $('#sk-kp'); ke.textContent = fmt.n(kp.current, 1); ke.className = 'bignum ' + (kp.current >= 5 ? 'r' : kp.current >= 4 ? 'a' : 'g');
  $('#sk-a').textContent = fmt.n(kp.a_index, 0);
  // wind
  const w = data.wind || {};
  $('#sk-v').textContent = fmt.n(w.speed, 0); $('#sk-n').textContent = fmt.n(w.density, 1);
  const bz = $('#sk-bz'); bz.textContent = fmt.n(w.bz, 1); bz.className = 'bignum ' + (w.bz < -5 ? 'r' : w.bz < 0 ? 'a' : 'g');
  lineChart('#sk-fluxc', (data.flux?.series || []).map(d => [new Date(d.t), d.flux]), { color: tc('#2de2ff'), yLabel: 'sfu' });
  xrayChart(x.series || []);
  kpChart(kp.series || [], kp.forecast || []);
  lineChart('#sk-windc', (w.series || []).map(d => [new Date(d.t), d.v]), { color: tc('#2de2ff'), yLabel: 'km/s', second: (w.bz_series || []).map(d => [new Date(d.t), d.bz]), secondColor: tc('#ff4fd8') });
  cycleChart(data.cycle || {});
  // ionosondes
  const [hl, ho] = state.home;
  const near = (data.iono || []).map(s => ({ ...s, d: Math.hypot(s.lat - hl, (s.lon - ho) * Math.cos(hl * Math.PI / 180)) })).sort((a, b) => a.d - b.d).slice(0, 4);
  $('#sk-iono').innerHTML = near.length ? near.map(s => `<div class="row" style="margin-bottom:6px;border-bottom:1px solid var(--line);padding-bottom:4px">
      <div class="grow"><b class="c">${fmt.esc(s.name)}</b><div class="tiny dim">${s.code} · ${fmt.hm(s.time)}</div></div>
      ${dial('foF2', s.fof2, 15, 'MHz')}${dial('MUF', s.mufd, 40, 'MHz')}${dial('hmF2', s.hmf2, 500, 'km')}</div>`).join('') : '<span class="dim">No recent ionosonde data.</span>';
  // local
  const wx = data.weather || {};
  const el = sun.elevation;
  $('#sk-local').innerHTML = `<div class="row"><svg width="120" height="70" id="sk-elev"></svg><div class="col small">
      <div>SUNRISE <b class="a">${fmt.hm(sun.sunrise)}</b> · SUNSET <b class="a">${fmt.hm(sun.sunset)}</b></div>
      <div>DAWN ${fmt.hm(sun.dawn)} · DUSK ${fmt.hm(sun.dusk)}</div>
      <div>GRID <b class="c">${sun.grid}</b> · SUN ${el}° ${el < -6 ? '<span class="g">DARK — MW DX TIME</span>' : el < 6 ? '<span class="a">GREYLINE</span>' : '<span class="dim">DAYLIGHT</span>'}</div></div></div>
    <table class="small" style="margin-top:6px"><tr><td class="dim">TEMP</td><td>${fmt.n(wx.temperature_2m, 1)} °C</td><td class="dim">HUMIDITY</td><td>${fmt.n(wx.relative_humidity_2m, 0)} %</td></tr>
    <tr><td class="dim">PRESSURE</td><td>${fmt.n(wx.pressure_msl, 0)} hPa</td><td class="dim">WIND</td><td>${fmt.n(wx.wind_speed_10m, 0)} km/h</td></tr>
    <tr><td class="dim">CLOUD</td><td>${fmt.n(wx.cloud_cover, 0)} %</td><td class="dim">CAPE</td><td>${fmt.n(wx.cape, 0)} J/kg</td></tr>
    <tr><td class="dim">QRN RISK</td><td colspan="3" class="${wx.qrn_risk === 'HIGH' ? 'r' : wx.qrn_risk === 'MODERATE' ? 'a' : 'g'}">${wx.qrn_risk || '--'} ${wx.storm_hours_today ? `(${wx.storm_hours_today} storm hrs today)` : ''}</td></tr></table>`;
  elevDial(el);
  // board
  const cols = ['now', '+3h', '+6h', '+12h'];
  $('#sk-board').innerHTML = `<div></div>${cols.map(c => `<div class="cell dim">${c.toUpperCase()}</div>`).join('')}` +
    Object.keys(board.now || {}).map(b => `<div class="cell c">${b}</div>` + cols.map(c => `<div class="cell ${board[c][b].status}" title="score ${board[c][b].score}">${board[c][b].status[0]}${board[c][b].score}</div>`).join('')).join('');
  $('#sk-alerts').innerHTML = (data.alerts || []).map(a => `<div class="alert"><b class="a">${fmt.esc(a.t?.slice(0, 16))}</b> ${fmt.esc(a.headline || a.id)}</div>`).join('') || '<span class="dim">No alerts.</span>';
}

function dial(label, v, max, unit) {
  const f = Math.max(0, Math.min(1, (v || 0) / max)), r = 18, c = 2 * Math.PI * r;
  return `<svg width="56" height="56" viewBox="0 0 56 56"><circle cx="28" cy="28" r="${r}" fill="none" stroke="${tc('#12394a')}" stroke-width="5"/>
    <circle cx="28" cy="28" r="${r}" fill="none" stroke="${tc('#ff4fd8')}" stroke-width="5" stroke-dasharray="${c * f} ${c}" transform="rotate(-90 28 28)" style="filter:drop-shadow(0 0 3px #ff4fd8)"/>
    <text x="28" y="30" text-anchor="middle" fill="${tc('#e8fbff')}" font-size="10">${v == null ? '--' : (+v).toFixed(v > 100 ? 0 : 1)}</text>
    <text x="28" y="54" text-anchor="middle" fill="${tc('#5f8b99')}" font-size="8">${label}</text></svg>`;
}
function elevDial(el) {
  const s = d3.select('#sk-elev'); s.selectAll('*').remove();
  const cx = 60, cy = 62, R = 52;
  s.append('path').attr('d', d3.arc()({ innerRadius: R - 1, outerRadius: R, startAngle: -Math.PI / 2, endAngle: Math.PI / 2 })).attr('transform', `translate(${cx},${cy})`).attr('fill', tc('#1d5a70'));
  s.append('line').attr('x1', 4).attr('x2', 116).attr('y1', cy).attr('y2', cy).attr('stroke', tc('#ffb627')).attr('stroke-dasharray', '3 3');
  const a = Math.max(-20, Math.min(90, el)) * Math.PI / 180;
  const d = new Date();
  const solarHr = (d.getUTCHours() + d.getUTCMinutes() / 60 + state.home[1] / 15 + 24) % 24;
  const side = solarHr < 12 ? -1 : 1;       // morning sun on the east (left) side
  const px = cx + side * R * Math.cos(a), py = cy - R * Math.sin(a);
  s.append('circle').attr('cx', px).attr('cy', py).attr('r', 6).attr('fill', el > 0 ? tc('#ffb627') : tc('#5f8b99')).style('filter', 'drop-shadow(0 0 5px #ffb627)');
  s.append('text').attr('x', cx).attr('y', 12).attr('text-anchor', 'middle').attr('fill', tc('#5f8b99')).attr('font-size', 9).text('SUN ' + el + '°');
}

function axes(svgSel, x, y, h, m) {
  svgSel.append('g').attr('transform', `translate(0,${h - m.b})`).call(d3.axisBottom(x).ticks(5).tickSizeOuter(0)).attr('color', tc('#3a6878')).attr('font-size', 9);
  svgSel.append('g').attr('transform', `translate(${m.l},0)`).call(d3.axisLeft(y).ticks(4).tickSizeOuter(0)).attr('color', tc('#3a6878')).attr('font-size', 9);
}
function lineChart(sel, pts, o = {}) {
  const s = d3.select(sel); s.selectAll('*').remove();
  const r = s.node().getBoundingClientRect(), w = r.width || 300, h = r.height || 150, m = { l: 34, r: 8, t: 8, b: 18 };
  if (!pts.length) return;
  const x = d3.scaleTime().domain(d3.extent(pts, d => d[0])).range([m.l, w - m.r]);
  const y = d3.scaleLinear().domain(d3.extent(pts, d => d[1])).nice().range([h - m.b, m.t]);
  axes(s, x, y, h, m);
  s.append('path').datum(pts).attr('d', d3.area().x(d => x(d[0])).y0(h - m.b).y1(d => y(d[1]))).attr('fill', o.color + '22');
  s.append('path').datum(pts).attr('d', d3.line().x(d => x(d[0])).y(d => y(d[1]))).attr('fill', 'none').attr('stroke', o.color).attr('stroke-width', 1.6).style('filter', `drop-shadow(0 0 3px ${o.color})`);
  if (o.second?.length) {
    const y2 = d3.scaleLinear().domain(d3.extent(o.second, d => d[1])).nice().range([h - m.b, m.t]);
    s.append('path').datum(o.second).attr('d', d3.line().x(d => x(d[0])).y(d => y2(d[1]))).attr('fill', 'none').attr('stroke', o.secondColor).attr('stroke-width', 1.2).attr('opacity', .85);
    s.append('line').attr('x1', m.l).attr('x2', w - m.r).attr('y1', y2(0)).attr('y2', y2(0)).attr('stroke', o.secondColor).attr('stroke-dasharray', '2 3').attr('opacity', .5);
    s.append('text').attr('x', w - m.r).attr('y', m.t + 8).attr('text-anchor', 'end').attr('fill', o.secondColor).attr('font-size', 9).text('Bz');
  }
}
function xrayChart(series) {
  const s = d3.select('#sk-xrayc'); s.selectAll('*').remove();
  const r = s.node().getBoundingClientRect(), w = r.width || 300, h = r.height || 150, m = { l: 30, r: 8, t: 6, b: 18 };
  if (!series.length) return;
  const pts = series.map(d => [new Date(d.t), Math.max(1e-9, d.flux)]);
  const x = d3.scaleTime().domain(d3.extent(pts, d => d[0])).range([m.l, w - m.r]);
  const y = d3.scaleLog().domain([1e-8, 1e-3]).range([h - m.b, m.t]);
  [['A', 1e-8], ['B', 1e-7], ['C', 1e-6], ['M', 1e-5], ['X', 1e-4]].forEach(([c, v]) => {
    s.append('line').attr('x1', m.l).attr('x2', w - m.r).attr('y1', y(v)).attr('y2', y(v)).attr('stroke', c === 'M' || c === 'X' ? tc('#ff3b4e') : tc('#12394a')).attr('stroke-dasharray', '2 3');
    s.append('text').attr('x', m.l - 4).attr('y', y(v * 3.16)).attr('text-anchor', 'end').attr('fill', c >= 'M' ? tc('#ff3b4e') : tc('#5f8b99')).attr('font-size', 10).text(c);
  });
  s.append('g').attr('transform', `translate(0,${h - m.b})`).call(d3.axisBottom(x).ticks(5)).attr('color', tc('#3a6878')).attr('font-size', 9);
  s.append('path').datum(pts).attr('d', d3.line().x(d => x(d[0])).y(d => y(d[1]))).attr('fill', 'none').attr('stroke', tc('#ffb627')).attr('stroke-width', 1.4).style('filter', 'drop-shadow(0 0 3px #ffb627)');
}
function kpChart(series, fc) {
  const s = d3.select('#sk-kpc'); s.selectAll('*').remove();
  const r = s.node().getBoundingClientRect(), w = r.width || 300, h = r.height || 150, m = { l: 22, r: 6, t: 6, b: 18 };
  const all = [...series.map(d => ({ ...d, f: false })), ...fc.map(d => ({ ...d, f: true }))];
  if (!all.length) return;
  const x = d3.scaleBand().domain(all.map(d => d.t)).range([m.l, w - m.r]).padding(0.15);
  const y = d3.scaleLinear().domain([0, 9]).range([h - m.b, m.t]);
  s.append('g').attr('transform', `translate(${m.l},0)`).call(d3.axisLeft(y).ticks(5)).attr('color', tc('#3a6878')).attr('font-size', 9);
  s.selectAll('rect').data(all).enter().append('rect').attr('x', d => x(d.t)).attr('width', x.bandwidth()).attr('y', d => y(d.kp)).attr('height', d => y(0) - y(d.kp))
    .attr('fill', d => d.kp >= 5 ? tc('#ff3b4e') : d.kp >= 4 ? tc('#ffb627') : tc('#39ff8f')).attr('opacity', d => d.f ? 0.4 : 0.85).append('title').text(d => `${d.t} Kp ${d.kp}${d.f ? ' (forecast)' : ''}`);
  const nowX = x(fc[0]?.t);
  if (nowX) s.append('line').attr('x1', nowX - 1).attr('x2', nowX - 1).attr('y1', m.t).attr('y2', h - m.b).attr('stroke', tc('#2de2ff')).attr('stroke-dasharray', '3 2');
  s.append('text').attr('x', w - m.r).attr('y', h - 4).attr('text-anchor', 'end').attr('fill', tc('#5f8b99')).attr('font-size', 9).text('observed │ forecast');
}
function cycleChart(c) {
  const s = d3.select('#sk-cycle'); s.selectAll('*').remove();
  const r = s.node().getBoundingClientRect(), w = r.width || 300, h = r.height || 170, m = { l: 30, r: 8, t: 8, b: 18 };
  const obs = (c.observed || []).filter(d => d.t >= '2015').map(d => [new Date(d.t + '-15'), d.ssn]);
  const pr = (c.predicted || []).filter(d => d.high != null).map(d => [new Date(d.t + '-15'), d.low, d.high]);
  if (!obs.length) return;
  const x = d3.scaleTime().domain([obs[0][0], pr.length ? pr[pr.length - 1][0] : obs[obs.length - 1][0]]).range([m.l, w - m.r]);
  const y = d3.scaleLinear().domain([0, d3.max([...obs.map(d => d[1]), ...pr.map(d => d[2])])]).nice().range([h - m.b, m.t]);
  axes(s, x, y, h, m);
  s.append('path').datum(pr).attr('d', d3.area().x(d => x(d[0])).y0(d => y(d[1])).y1(d => y(d[2]))).attr('fill', 'rgba(255,79,216,.15)');
  s.append('path').datum(obs).attr('d', d3.line().x(d => x(d[0])).y(d => y(d[1]))).attr('fill', 'none').attr('stroke', tc('#ffb627')).attr('stroke-width', 1.2);
  const last = obs[obs.length - 1];
  s.append('circle').attr('cx', x(last[0])).attr('cy', y(last[1])).attr('r', 5).attr('fill', tc('#39ff8f')).style('filter', 'drop-shadow(0 0 5px #39ff8f)');
  s.append('text').attr('x', x(last[0]) - 6).attr('y', y(last[1]) - 9).attr('text-anchor', 'end').attr('fill', tc('#39ff8f')).attr('font-size', 10).text('YOU ARE HERE');
}

// ionosphere time-lapse (local solar day in ~12 s)
function startLayers() {
  if (layersAnim) return;
  const t0 = performance.now();
  const step = async t => {
    layersAnim = requestAnimationFrame(step);
    if (!$('#t-sky').classList.contains('active')) return;
    const cv = $('#sk-layers');
    const { w, h, ctx, dpr } = fitCanvas(cv);
    const hr = ((t - t0) / 500) % 24;          // local solar hour
    const chi = Math.abs(hr - 12) / 12 * 180 - 90 + 0;  // crude zenith proxy: 0 at noon, 90 at 6/18
    const cosx = Math.max(0, Math.cos(Math.max(0, Math.min(95, Math.abs(hr - 12) * 15 + 20 * Math.abs(state.home[0]) / 45)) * Math.PI / 180));
    ctx.clearRect(0, 0, w, h);
    const sky = ctx.createLinearGradient(0, 0, 0, h);
    sky.addColorStop(0, '#000'); sky.addColorStop(1, cosx > 0.05 ? `rgba(20,60,110,${0.25 + cosx * 0.5})` : tc('#020610'));
    ctx.fillStyle = sky; ctx.fillRect(0, 0, w, h);
    const yk = km => h - 18 * dpr - km / 420 * (h - 30 * dpr);
    const layer = (name, km, thick, dens, col) => {
      const y = yk(km), g = ctx.createLinearGradient(0, y - thick, 0, y + thick);
      g.addColorStop(0, 'transparent'); g.addColorStop(0.5, col.replace('A', (0.08 + dens * 0.75).toFixed(2))); g.addColorStop(1, 'transparent');
      ctx.fillStyle = g; ctx.fillRect(60 * dpr, y - thick, w - 70 * dpr, thick * 2);
      ctx.fillStyle = col.replace('A', '1'); ctx.font = `${10 * dpr}px monospace`;
      ctx.fillText(`${name} ${km.toFixed(0)}km`, 4 * dpr, y + 3 * dpr);
    };
    layer('D', 75, 10 * dpr, cosx ** 1.3, 'rgba(255,59,78,A)');
    layer('E', 110, 10 * dpr, 0.15 + 0.85 * cosx ** 0.5, 'rgba(255,182,39,A)');
    if (cosx > 0.1) layer('F1', 190, 14 * dpr, cosx ** 0.6, 'rgba(45,226,255,A)');
    const sfi = state.space?.sfi || 100;
    const fo = Math.max(2 + 0.012 * sfi, (3 + 0.055 * sfi) * Math.max(cosx, 0.05) ** 0.25);
    layer('F2', 250 + 80 * (1 - cosx), 26 * dpr, fo / 12, 'rgba(57,255,143,A)');
    // ground + sun
    ctx.fillStyle = tc('#04141c'); ctx.fillRect(0, h - 18 * dpr, w, 18 * dpr);
    const sx = 60 * dpr + (hr / 24) * (w - 70 * dpr);
    ctx.fillStyle = cosx > 0 ? tc('#ffb627') : tc('#5f8b99'); ctx.beginPath(); ctx.arc(sx, h - 9 * dpr, 5 * dpr, 0, 7); ctx.fill();
    ctx.fillStyle = tc('#e8fbff'); ctx.font = `bold ${12 * dpr}px monospace`;
    ctx.fillText(`LOCAL SOLAR ${String(Math.floor(hr)).padStart(2, '0')}:${String(Math.floor((hr % 1) * 60)).padStart(2, '0')}   foF2≈${fo.toFixed(1)} MHz   ${cosx > 0.05 ? 'DAY: D-layer absorbs MW' : 'NIGHT: MW skywave open'}`, 60 * dpr, 16 * dpr);
  };
  layersAnim = requestAnimationFrame(step);
}
