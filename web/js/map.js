import { $, api, bandColor, bus, fitCanvas, fmt, modal, post, scoreColor, state, toast, tc } from './core.js';
import { bearing, dist, maiden, subsolar } from './geo.js';
import { openLogDetail, openLogEdit } from './log.js';

let svg, gRoot, W = 800, H = 500, proj, path, mode = 'map';
let world = null, countries = null, borders = null, coast = null, usStates = null, otherStates = null, land = null, cities = [];
let logs = [], onair = [], wish = [], iono = [], aurora = [];
let k = 1, tx = 0, ty = 0, rot = [0, 0];
let animId = null, replayIdx = null, replayTimer = null;
const graticule = d3.geoGraticule10();

export async function init() {
  svg = d3.select('#mapsvg');
  const defs = svg.append('defs');
  const f = defs.append('filter').attr('id', 'glow').attr('x', '-50%').attr('y', '-50%').attr('width', '200%').attr('height', '200%');
  f.append('feGaussianBlur').attr('stdDeviation', 1.6).attr('result', 'b');
  const m = f.append('feMerge'); m.append('feMergeNode').attr('in', 'b'); m.append('feMergeNode').attr('in', 'SourceGraphic');
  gRoot = svg.append('g');

  const [w50, sl, pl] = await Promise.all([
    fetch('/static/geo/countries-50m.json').then(r => r.json()),
    fetch('/static/geo/states-lines.geojson').then(r => r.json()).catch(() => null),
    fetch('/static/geo/places.json').then(r => r.json()).catch(() => []),
  ]);
  world = w50;
  countries = topojson.feature(world, world.objects.countries);
  borders = topojson.mesh(world, world.objects.countries, (a, b) => a !== b);
  land = topojson.merge(world, world.objects.countries.geometries);
  coast = topojson.mesh(world, world.objects.countries, (a, b) => a === b);
  if (sl) {
    const fc = feats => ({ type: 'FeatureCollection', features: feats });
    usStates = fc(sl.features.filter(f => f.properties.ADM0_A3 === 'USA'));
    otherStates = fc(sl.features.filter(f => f.properties.ADM0_A3 !== 'USA'));
  }
  cities = pl;

  // zoom / pan / rotate
  // clickDistance: a click with a few pixels of mouse wobble is still a click, not a pan
  const zoom = d3.zoom().scaleExtent([0.6, 40]).clickDistance(6).on('zoom', ev => {
    const t = ev.transform;
    if (mode === 'globe') {
      if (ev.sourceEvent && ev.sourceEvent.type === 'mousemove') {
        rot = [rot[0] + ev.sourceEvent.movementX / (2 * t.k) * 0.6, Math.max(-85, Math.min(85, rot[1] - ev.sourceEvent.movementY / (2 * t.k) * 0.6))];
      }
      k = t.k;
    } else { k = t.k; tx = t.x; ty = t.y; }
    scheduleDraw();
  });
  svg.call(zoom).on('dblclick.zoom', null);
  $('#zin').onclick = () => svg.transition().duration(300).call(zoom.scaleBy, 1.6);
  $('#zout').onclick = () => svg.transition().duration(300).call(zoom.scaleBy, 1 / 1.6);
  $('#zhome').onclick = () => { rot = [-state.home[1], -state.home[0]]; svg.transition().duration(400).call(zoom.transform, d3.zoomIdentity); };
  $('#zfull').onclick = () => document.fullscreenElement ? document.exitFullscreen() : $('#mapwrap').requestFullscreen();
  document.addEventListener('fullscreenchange', () => setTimeout(resize, 100));

  svg.on('mousemove', ev => {
    const [mx, my] = d3.pointer(ev);
    svg.style('cursor', iconAt(mx, my) ? 'pointer' : 'crosshair');
    const p = proj.invert([mx, my]);
    if (!p || Number.isNaN(p[0])) return;
    const [lon, lat] = p, [hl, ho] = state.home;
    $('#mr-pos').innerHTML = `<span class="c">${lat.toFixed(2)}°, ${lon.toFixed(2)}°</span> · <span class="a">${maiden(lat, lon)}</span>`;
    $('#mr-dist').textContent = `${fmt.km(dist(hl, ho, lat, lon))} · BRG ${bearing(hl, ho, lat, lon).toFixed(0)}° from home  (SHIFT+CLICK = set home)`;
  });
  // Click handling by gesture, not by the browser's 'click' event: if draw() replaces the element
  // under the pointer between press and release (data arriving, 60 s refresh), Chrome drops the click.
  // So: remember where the press happened; on release within 6 px, act on the nearest icon.
  let press = null;
  svg.node().addEventListener('pointerdown', ev => {
    if (ev.button !== 0) return;
    const [x, y] = d3.pointer(ev, svg.node());
    press = { x, y, shift: ev.shiftKey };
  }, true);
  window.addEventListener('pointerup', ev => {
    if (!press || ev.button !== 0) return;
    const p0 = press; press = null;
    const [x, y] = d3.pointer(ev, svg.node());
    if (Math.hypot(x - p0.x, y - p0.y) > 6) return;          // it was a pan/drag
    if (mode === 'radar' || !isVisible()) return;
    onMapClick(p0.x, p0.y, p0.shift || ev.shiftKey);
  });
  async function onMapClick(mx, my, shift) {
    if (!shift) {
      const icon = iconAt(mx, my);
      if (icon) icon.onClick();
      return;
    }
    const p = proj.invert([mx, my]);
    if (!p) return;
    await post('/config', { home: { lat: +p[1].toFixed(4), lon: +p[0].toFixed(4), set: true } });
    state.home = [+p[1].toFixed(4), +p[0].toFixed(4)];
    toast(`Home set to ${state.home[0]}, ${state.home[1]}`, 'ok');
    bus.emit('home-changed');
    loadData();
  }

  ['logs', 'onair', 'wish', 'iono', 'cities', 'night', 'aurora', 'rings'].forEach(id => $('#ly-' + id).onchange = () => {
    if (id === 'aurora' && $('#ly-aurora').checked && !aurora.length) api('/space/aurora').then(a => { aurora = a.points || []; draw(); });
    if (id === 'onair' && $('#ly-onair').checked && !onair.length) api('/map/onair').then(d => { onair = d; draw(); });
    draw();
  });
  $('#mv-map').onclick = () => setMode('map');
  $('#mv-globe').onclick = () => setMode('globe');
  $('#mv-radar').onclick = () => setMode('radar');
  $('#rp-play').onclick = replay;
  $('#rp-slider').oninput = e => { replayIdx = +e.target.value >= 100 ? null : Math.round(+e.target.value / 100 * logs.length); updateReplayLabel(); draw(); };
  window.addEventListener('resize', resize);
  bus.on('log-changed', loadData);
  bus.on('home-changed', () => { state.home && (rot = [-state.home[1], -state.home[0]]); draw(); });
  rot = [-state.home[1], -state.home[0]];
  resize();
  loadData();
  setInterval(() => { if (isVisible()) draw(); }, 60000);   // terminator moves
}
export function onShow() { resize(); startAnim(); }
const isVisible = () => $('#t-map').classList.contains('active');

async function loadData() {
  const cfg = await api('/config');
  state.home = [cfg.home.lat, cfg.home.lon];
  const [l, w, sp] = await Promise.all([api('/map/logs'), api('/missions/wishlist?limit=60').catch(() => ({ suggested: [], mine: [] })), api('/space').catch(() => ({}))]);
  logs = l;
  wish = [...(w.mine || []).filter(x => x.lat != null && !x.achieved).map(x => ({ ...x, score: x.score_now ?? 50, mine: true })), ...(w.suggested || [])];
  iono = sp.iono || [];
  if ($('#ly-onair').checked) onair = await api('/map/onair');
  if ($('#ly-aurora').checked) aurora = (await api('/space/aurora')).points || [];
  $('#rp-slider').max = 100;
  draw();
}

function setMode(m) {
  mode = m;
  ['map', 'globe', 'radar'].forEach(x => $('#mv-' + x).classList.toggle('on', x === m));
  $('#radar').classList.toggle('hidden', m !== 'radar');
  if (m === 'globe') rot = [-state.home[1], -Math.max(-60, Math.min(60, state.home[0]))];
  k = 1; tx = ty = 0;
  d3.select('#mapsvg').call(d3.zoom().transform, d3.zoomIdentity);
  resize();
}

function resize() {
  const r = $('#mapsvg').getBoundingClientRect();
  W = r.width || 800; H = r.height || 500;
  draw();
}

function makeProj() {
  if (mode === 'globe') {
    const s = Math.min(W, H) / 2.15 * k;
    return d3.geoOrthographic().scale(s).translate([W / 2, H / 2]).rotate(rot).clipAngle(90);
  }
  const p = d3.geoEquirectangular().fitExtent([[10, 10], [W - 10, H - 10]], { type: 'Sphere' });
  const s = p.scale(), t = p.translate();
  return p.scale(s * k).translate([t[0] * k + tx, t[1] * k + ty]);
}

// coalesce rapid zoom/pan events into one redraw per animation frame (keeps the map responsive)
let drawPending = false;
function scheduleDraw() {
  if (drawPending) return;
  drawPending = true;
  requestAnimationFrame(() => { drawPending = false; draw(); });
}

const WISH_COLOR = () => tc('#fff200');   // bright yellow: distinct from amber cities

// Click targets are resolved by screen position, not by DOM element: draw() rebuilds the SVG when data
// arrives, and a rebuild between mouse-down and mouse-up would otherwise swallow the click.
// Each icon registers its screen position; a click picks the nearest icon within HIT_PX.
const HIT_PX = 16;
let iconHits = [];   // [{x, y, prio, onClick}]  (later-drawn = higher priority on ties)
function hit(el, onClick) {
  el.insert('circle', ':first-child').attr('class', 'hit').attr('r', 13);   // hover ring (visual feedback)
  const m = /translate\(([-\d.]+),([-\d.]+)\)/.exec(el.attr('transform'));
  if (m) iconHits.push({ x: +m[1], y: +m[2], prio: iconHits.length, onClick });
}
function iconAt(px, py) {
  let best = null, bd = HIT_PX * HIT_PX;
  for (const h of iconHits) {
    const d = (h.x - px) ** 2 + (h.y - py) ** 2;
    if (d < bd || (d === bd && best && h.prio > best.prio)) { bd = d; best = h; }
  }
  return best;
}

const visible = (lon, lat) => mode !== 'globe' || d3.geoDistance([lon, lat], [-rot[0], -rot[1]]) < Math.PI / 2 - 0.02;

function draw() {
  if (!world || mode === 'radar' && !isVisible()) return;
  if (mode === 'radar') { drawRadarStatic(); return; }
  proj = makeProj();
  path = d3.geoPath(proj);
  gRoot.selectAll('*').remove();
  iconHits = [];
  const g = gRoot;
  g.append('path').datum({ type: 'Sphere' }).attr('class', 'sphere').attr('d', path).style('fill', mode === 'globe' ? tc('#020b12') : 'none');
  g.append('path').datum(graticule).attr('class', 'grat').attr('d', path);
  g.append('path').datum(land).attr('class', 'land').attr('d', path);

  const now = new Date();
  if ($('#ly-night').checked) {
    const [sl, so] = subsolar(now);
    const anti = [so + 180, -sl];
    g.append('path').datum(d3.geoCircle().center(anti).radius(90)()).attr('class', 'night').attr('d', path);
    g.append('path').datum(d3.geoCircle().center(anti).radius(84)()).attr('class', 'night').attr('d', path).style('fill', 'rgba(0,0,10,.25)');
    g.append('path').datum(d3.geoCircle().center(anti).radius(90)()).attr('class', 'grey').attr('d', path);
    // subsolar marker
    if (visible(so, sl)) {
      const [x, y] = proj([so, sl]);
      g.append('circle').attr('cx', x).attr('cy', y).attr('r', 6).attr('fill', tc('#ffb627')).attr('filter', 'url(#glow)').attr('opacity', .8)
        .append('title').text('Subsolar point (Sun overhead)');
    }
  }
  // boundaries drawn above the night shading so they stay crisp day or night:
  // other countries' provinces only when zoomed in; USA states always, in white
  if (otherStates && k > 1.6) g.append('path').datum(otherStates).attr('class', 'states').attr('d', path);
  if (usStates) g.append('path').datum(usStates).attr('class', 'us-states').attr('d', path);
  g.append('path').datum(coast).attr('class', 'coast').attr('d', path);
  g.append('path').datum(borders).attr('class', 'country').attr('d', path);
  if ($('#ly-aurora').checked && aurora.length) {
    const ag = g.append('g');
    for (const [lon, lat, p] of aurora) {
      if (!visible(lon, lat)) continue;
      const xy = proj([lon, lat]); if (!xy) continue;
      ag.append('circle').attr('class', 'aurora').attr('cx', xy[0]).attr('cy', xy[1]).attr('r', 2.2 + k * 0.4).style('opacity', Math.min(1, p / 50));
    }
  }
  const [hl, ho] = state.home;
  if ($('#ly-rings').checked) {
    for (let km = 1000; km <= 15000; km += (km < 5000 ? 1000 : 2500)) {
      g.append('path').datum(d3.geoCircle().center([ho, hl]).radius(km / 111.2)()).attr('class', 'ring').attr('d', path);
      const p = proj([ho, hl + km / 111.2 > 89 ? 89 : hl + km / 111.2]);
      if (p && km % 2000 === 0 && visible(ho, Math.min(89, hl + km / 111.2))) g.append('text').attr('class', 'ringlbl').attr('x', p[0] + 3).attr('y', p[1] - 2).text(km / 1000 + 'k km');
    }
  }
  if ($('#ly-cities').checked) {
    const maxRank = k < 1.3 ? 1 : k < 2.5 ? 3 : k < 5 ? 5 : k < 10 ? 7 : 10;
    const cg = g.append('g');
    let n = 0;
    for (const c of cities) {
      if (c.r > maxRank && !(c.cap && k > 1.8)) continue;
      if (!visible(c.lon, c.lat)) continue;
      const xy = proj([c.lon, c.lat]);
      if (!xy || xy[0] < 0 || xy[1] < 0 || xy[0] > W || xy[1] > H) continue;
      const s = c.cap ? 4 : 3;
      const el = cg.append('g').attr('class', 'city' + (c.cap ? ' cap' : '')).attr('transform', `translate(${xy[0]},${xy[1]})`);
      el.append('rect').attr('x', -s / 2).attr('y', -s / 2).attr('width', s).attr('height', s);
      if (k > 1.3 || c.r <= 0) el.append('text').attr('x', 5).attr('y', 3).text(c.n.toUpperCase());
      if (++n > 400) break;
    }
  }
  if ($('#ly-iono').checked) {
    const ig = g.append('g');
    for (const s of iono) {
      if (!visible(s.lon, s.lat)) continue;
      const xy = proj([s.lon, s.lat]); if (!xy) continue;
      const el = ig.append('g').attr('class', 'muf').attr('transform', `translate(${xy[0]},${xy[1]})`);
      el.append('path').attr('d', d3.symbol(d3.symbolTriangle, 36)()).attr('fill', 'none').attr('stroke', tc('#ff4fd8')).attr('filter', 'url(#glow)');
      el.append('text').attr('x', 6).attr('y', -4).text(`${fmt.n(s.fof2, 1)}`);
      el.append('title').text(`${s.name}\nfoF2 ${s.fof2} MHz · MUF(3000) ${fmt.n(s.mufd, 1)} MHz · hmF2 ${fmt.n(s.hmf2, 0)} km\n${s.time}Z`);
    }
  }
  if ($('#ly-onair').checked) {
    const og = g.append('g');
    for (const s of onair) {
      if (!visible(s.lon, s.lat)) continue;
      const xy = proj([s.lon, s.lat]); if (!xy) continue;
      const el = og.append('g').attr('class', 'tx').attr('transform', `translate(${xy[0]},${xy[1]})`).attr('data-tip', 'icon-onair').style('cursor', 'pointer');
      el.append('rect').attr('x', -4).attr('y', -4).attr('width', 8).attr('height', 8).attr('fill', 'none')
        .attr('stroke', scoreColor(s.score)).attr('stroke-width', 1.2).attr('opacity', .35 + s.score / 160).attr('filter', 'url(#glow)');
      if (k > 3) el.append('text').attr('x', 7).attr('y', 3).attr('fill', tc('#2de2ff')).text(`${s.station} ${fmt.khz(s.freq_khz)}`);
      el.append('title').text(`${s.station} — ${fmt.khz(s.freq_khz)} kHz\n${s.site} (${s.country})\n${s.language}\nscore ${s.score}`);
      hit(el, () => popup(s, 'onair'));
    }
  }
  if ($('#ly-wish').checked) {
    const wg = g.append('g');
    for (const s of wish.slice(0, 80)) {
      if (s.lat == null || !visible(s.lon, s.lat)) continue;
      const xy = proj([s.lon, s.lat]); if (!xy) continue;
      const el = wg.append('g').attr('class', 'tx').attr('transform', `translate(${xy[0]},${xy[1]})`).attr('data-tip', 'icon-wish').style('cursor', 'pointer');
      el.append('path').attr('d', d3.symbol(d3.symbolDiamond, 64)()).attr('fill', s.mine ? 'rgba(255,242,0,.35)' : 'rgba(255,242,0,.08)')
        .attr('stroke', WISH_COLOR).attr('stroke-width', 1.4).attr('opacity', .45 + (s.score || 0) / 180).attr('filter', 'url(#glow)');
      el.append('title').text(`WISH: ${s.station} — ${fmt.khz(s.freq_khz)} kHz\n${s.country}\nbest ${fmt.hm(s.best_t)} score ${s.score}`);
      hit(el, () => popup(s, 'wish'));
    }
  }
  // logged DX + arcs
  const shown = replayIdx == null ? logs : logs.slice(0, replayIdx);
  if ($('#ly-logs').checked) {
    const lg = g.append('g');
    const uniq = new Map();
    shown.forEach(e => uniq.set(`${e.station}|${Math.round(e.freq_khz)}`, e));
    for (const e of uniq.values()) {
      const col = bandColor(e.freq_khz);
      const sinpoO = e.sinpo && e.sinpo.length === 5 ? +e.sinpo[4] / 5 : 0.6;
      lg.append('path').datum({ type: 'LineString', coordinates: [[e.lon, e.lat], [ho, hl]] }).attr('class', 'arc')
        .attr('d', path).attr('stroke', col).style('opacity', 0.35 + sinpoO * 0.6);
    }
    for (const e of uniq.values()) {
      if (!visible(e.lon, e.lat)) continue;
      const xy = proj([e.lon, e.lat]); if (!xy) continue;
      const col = bandColor(e.freq_khz);
      const el = lg.append('g').attr('class', 'dx').attr('transform', `translate(${xy[0]},${xy[1]})`).attr('data-tip', 'icon-dx').style('cursor', 'pointer');
      el.append('path').attr('d', 'M-6,-6L6,6M-6,6L6,-6').attr('stroke', col).attr('stroke-width', 2.4).attr('filter', 'url(#glow)');
      if (k > 1.4) el.append('text').attr('x', 9).attr('y', 4).attr('fill', col).text(`${e.station} · ${fmt.khz(e.freq_khz)}`);
      el.append('title').text(`${e.station} — ${fmt.khz(e.freq_khz)} kHz (${e.band})\n${e.country}\nlogged ${fmt.utc(e.ts)}`);
      hit(el, () => popup(e, 'log'));
    }
    lg.append('g').attr('id', 'pulses');
  }
  // home reticle
  if (visible(ho, hl)) {
    const xy = proj([ho, hl]);
    const hg = g.append('g').attr('class', 'home').attr('transform', `translate(${xy[0]},${xy[1]})`).attr('data-tip', 'icon-home');
    hg.append('circle').attr('r', 9).attr('stroke-width', 1.5).attr('filter', 'url(#glow)');
    hg.append('circle').attr('r', 2.5).style('fill', tc('#39ff8f'));
    hg.append('path').attr('d', 'M-16,0H-11M11,0H16M0,-16V-11M0,11V16').attr('stroke', tc('#39ff8f')).attr('stroke-width', 1.5);
    hg.append('circle').attr('id', 'homepulse').attr('r', 9).attr('stroke-width', 1).attr('opacity', .8);
  }
  startAnim();
}

function startAnim() {
  if (animId) return;
  const t0 = performance.now();
  let last = 0;
  const step = t => {
    animId = requestAnimationFrame(step);
    if (!isVisible() || t - last < 50) return;        // ~20 fps is smooth enough and far lighter on the GPU
    last = t;
    if (document.body.classList.contains('reduced')) return;
    if (mode === 'radar') { drawRadar(t); return; }
    const hp = document.getElementById('homepulse');
    if (hp) { const f = ((t - t0) / 1600) % 1; hp.setAttribute('r', 9 + f * 22); hp.setAttribute('opacity', 1 - f); }
    const pg = d3.select('#pulses');
    if (pg.empty() || !proj) return;
    const [hl, ho] = state.home;
    const shown = replayIdx == null ? logs : logs.slice(0, replayIdx);
    const uniq = new Map(); shown.forEach(e => uniq.set(`${e.station}|${Math.round(e.freq_khz)}`, e));
    const data = [...uniq.values()].map((e, i) => {
      const period = 4200 - Math.min(2800, e.freq_khz / 10);    // higher freq -> faster pulse
      const f = (((t - t0) / period) + i * 0.137) % 1;
      const p = d3.geoInterpolate([e.lon, e.lat], [ho, hl])(f);
      return { p, c: bandColor(e.freq_khz), f };
    }).filter(d => visible(d.p[0], d.p[1]));
    const sel = pg.selectAll('circle').data(data);
    sel.enter().append('circle').attr('class', 'pulse').merge(sel)
      .attr('cx', d => proj(d.p)[0]).attr('cy', d => proj(d.p)[1]).attr('r', 2.6).attr('fill', d => d.c).attr('opacity', d => Math.sin(d.f * Math.PI));
    sel.exit().remove();
  };
  animId = requestAnimationFrame(step);
}

// every earlier log of this station: same name, or the same transmitter site (within 5 km)
function priorLogs(e) {
  const nm = s => (s || '').toLowerCase().replace(/[^a-z0-9]/g, '');
  const key = nm(e.station);
  return logs.filter(l => (key && nm(l.station) === key) ||
    (e.lat != null && l.lat != null && dist(e.lat, e.lon, l.lat, l.lon) < 5))
    .sort((a, b) => new Date(b.ts) - new Date(a.ts));
}
function priorLogsHTML(list) {
  if (!list.length) return '<div class="tiny dim" style="margin-top:8px">No prior logs of this station.</div>';
  const heardBy = [...new Set(list.map(l => l.logger).filter(Boolean))];
  const freqs = [...new Set(list.map(l => fmt.khz(l.freq_khz)))];
  return `<h4 style="margin-top:10px">PRIOR LOGS (${list.length})
      <span class="tiny dim">· first ${fmt.utc(list[list.length - 1].ts).slice(0, 10)} · ${freqs.join(', ')} kHz${heardBy.length ? ' · heard by ' + heardBy.map(fmt.esc).join(', ') : ''}</span></h4>
    <div style="max-height:260px;overflow:auto"><table class="small">
      <tr><th>UTC</th><th>BY</th><th>kHz</th><th>SINPO</th><th>SQI</th><th>NOTES</th><th></th></tr>
      ${list.map(l => `<tr><td>${fmt.utc(l.ts)}</td><td class="a">${fmt.esc(l.logger || '—')}</td><td class="c">${fmt.khz(l.freq_khz)}</td>
        <td class="a">${fmt.esc(l.sinpo || '')}</td><td>${fmt.n(l.sqi, 0)}</td>
        <td class="tiny" style="max-width:260px">${l.verified ? '<span class="g">✓ </span>' : ''}${fmt.esc(l.notes || '')}</td>
        <td style="white-space:nowrap"><button class="tiny" data-plog="${l.id}" title="open the full entry (snapshot, capture)">OPEN</button>
          <button class="tiny" data-pedit="${l.id}" title="edit this entry">✎</button></td></tr>`).join('')}
    </table></div>`;
}

function popup(e, kind) {
  const isLog = kind === 'log';
  const prior = priorLogs(e);
  const body = modal(`${isLog ? 'LOGGED' : kind === 'wish' ? 'WISHLIST' : 'ON AIR'} // ${e.station}`, `
    ${!isLog && prior.length ? `<div class="g small" style="margin-bottom:6px">✕ You've logged this station ${prior.length}× before.</div>` : ''}
    <table>
      <tr><td class="dim">FREQUENCY</td><td class="c">${fmt.khz(e.freq_khz)} kHz (${e.band || ''})</td></tr>
      <tr><td class="dim">COUNTRY</td><td>${fmt.esc(e.country || '')}</td></tr>
      <tr><td class="dim">SITE</td><td>${fmt.esc(e.site || '')}</td></tr>
      ${isLog ? `<tr><td class="dim">LAST LOGGED</td><td>${fmt.utc(prior[0]?.ts || e.ts)}${prior[0]?.logger ? ' by ' + fmt.esc(prior[0].logger) : ''}</td></tr>
        <tr><td class="dim">SINPO / SQI</td><td>${fmt.esc((prior[0] || e).sinpo)} / ${fmt.n((prior[0] || e).sqi, 0)}</td></tr>` : ''}
      ${e.score != null ? `<tr><td class="dim">SCORE</td><td class="${fmt.scoreClass(e.score)}">${fmt.n(e.score, 0)}</td></tr>` : ''}
      ${e.best_t ? `<tr><td class="dim">BEST TIME</td><td>${fmt.utc(e.best_t)}</td></tr>` : ''}
      <tr><td class="dim">DISTANCE</td><td>${fmt.km(dist(state.home[0], state.home[1], e.lat, e.lon))} · BRG ${bearing(state.home[0], state.home[1], e.lat, e.lon).toFixed(0)}°</td></tr>
    </table>
    ${priorLogsHTML(prior)}
    <div class="row" style="margin-top:10px"><button id="pp-path" class="warn">▶ ANIMATE PROPAGATION PATH</button>
    ${!isLog ? '<button id="pp-wish">ADD TO WISHLIST</button>' : ''}</div>`);
  body.querySelectorAll('[data-plog]').forEach(b => b.onclick = () => openLogDetail(+b.dataset.plog));
  body.querySelectorAll('[data-pedit]').forEach(b => b.onclick = () => openLogEdit(+b.dataset.pedit));
  body.querySelector('#pp-path').onclick = () => {
    $('#modal').classList.remove('open');
    state.labPending = { lat: e.lat, lon: e.lon, freq: e.freq_khz, label: e.station };
    bus.emit('lab-path', state.labPending);
    bus.emit('goto', 'lab');
  };
  const w = body.querySelector('#pp-wish');
  if (w) w.onclick = async () => {
    await post('/wish', { station: e.station, freq_khz: e.freq_khz, country: e.country, lat: e.lat, lon: e.lon, schedule_id: e.schedule_id || e.id });
    toast('Added to wishlist', 'ok'); $('#modal').classList.remove('open');
  };
}

function updateReplayLabel() {
  $('#rp-label').textContent = replayIdx == null ? 'ALL' : replayIdx ? fmt.utc(logs[replayIdx - 1].ts).slice(0, 10) : 'START';
}
function replay() {
  if (replayTimer) { clearInterval(replayTimer); replayTimer = null; $('#rp-play').textContent = '▶ REPLAY LOG'; return; }
  if (!logs.length) return toast('No logged DX with coordinates yet');
  replayIdx = 0;
  $('#rp-play').textContent = '■ STOP';
  replayTimer = setInterval(() => {
    replayIdx++;
    $('#rp-slider').value = replayIdx / logs.length * 100;
    updateReplayLabel(); draw();
    if (replayIdx >= logs.length) { clearInterval(replayTimer); replayTimer = null; replayIdx = null; $('#rp-play').textContent = '▶ REPLAY LOG'; updateReplayLabel(); }
  }, Math.max(250, 6000 / logs.length));
}

// =================================================================== RADAR
let radarBase = null;
function radarProj(w, h) {
  const [hl, ho] = state.home;
  const R = Math.min(w, h) / 2 - 24;
  return d3.geoAzimuthalEquidistant().rotate([-ho, -hl]).scale(R / Math.PI).translate([w / 2, h / 2]).clipAngle(179.9);
}
function drawRadarStatic() {
  const cv = $('#radarcv');
  const { w, h, ctx, dpr } = fitCanvas(cv);
  const off = document.createElement('canvas'); off.width = w; off.height = h;
  const o = off.getContext('2d');
  const p = radarProj(w, h);
  const pth = d3.geoPath(p, o);
  const R = Math.min(w, h) / 2 - 24, cx = w / 2, cy = h / 2;
  o.fillStyle = tc('#000805'); o.beginPath(); o.arc(cx, cy, R, 0, 7); o.fill();
  o.beginPath(); pth(land); o.fillStyle = 'rgba(20,90,50,.18)'; o.fill();
  if (usStates) { o.beginPath(); pth(usStates); o.strokeStyle = 'rgba(255,255,255,.55)'; o.lineWidth = 0.7 * dpr; o.stroke(); }
  o.beginPath(); pth(coast); o.strokeStyle = 'rgba(57,255,143,.55)'; o.lineWidth = 1.0 * dpr; o.stroke();
  o.beginPath(); pth(borders); o.strokeStyle = 'rgba(57,255,143,.8)'; o.lineWidth = 1.3 * dpr; o.stroke();
  o.strokeStyle = 'rgba(57,255,143,.25)'; o.fillStyle = 'rgba(57,255,143,.6)'; o.font = `${10 * dpr}px monospace`;
  for (let km = 2500; km <= 20000; km += 2500) {
    const r = km / 20015 * R; o.beginPath(); o.arc(cx, cy, r, 0, 7); o.setLineDash([4, 4]); o.stroke(); o.setLineDash([]);
    o.fillText(`${km / 1000}k`, cx + 3, cy - r - 2);
  }
  for (let b = 0; b < 360; b += 10) {
    const a = (b - 90) * Math.PI / 180, r1 = R, r0 = R - (b % 30 ? 6 : 14) * dpr;
    o.beginPath(); o.moveTo(cx + Math.cos(a) * r0, cy + Math.sin(a) * r0); o.lineTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1); o.stroke();
    if (b % 30 === 0) o.fillText(String(b).padStart(3, '0'), cx + Math.cos(a) * (R + 10 * dpr) - 10 * dpr, cy + Math.sin(a) * (R + 10 * dpr) + 4 * dpr);
  }
  radarBase = { off, p, w, h, cx, cy, R, dpr,
    blips: [
      ...onair.filter(s => s.score > 40).map(s => ({ s, c: tc('#2de2ff'), kind: 'sq' })),
      ...wish.slice(0, 50).map(s => ({ s, c: WISH_COLOR(), kind: 'di' })),
      ...logs.map(s => ({ s, c: bandColor(s.freq_khz), kind: 'x' })),
    ].filter(b => b.s.lat != null).map(b => {
      const xy = p([b.s.lon, b.s.lat]);
      const ang = (Math.atan2(xy[1] - cy, xy[0] - cx) * 180 / Math.PI + 90 + 360) % 360;
      return { ...b, xy, ang };
    }) };
}
function drawRadar(t) {
  if (!radarBase || radarBase.w !== $('#radarcv').width) drawRadarStatic();
  const { off, w, h, cx, cy, R, dpr, blips } = radarBase;
  const ctx = $('#radarcv').getContext('2d');
  ctx.drawImage(off, 0, 0);
  const sweep = (t / 25) % 360;     // ~9 s per revolution
  const a = (sweep - 90) * Math.PI / 180;
  const grad = ctx.createConicGradient ? ctx.createConicGradient(a - 0.9, cx, cy) : null;
  if (grad) {
    grad.addColorStop(0, 'rgba(57,255,143,0)'); grad.addColorStop(0.143, 'rgba(57,255,143,.28)'); grad.addColorStop(0.1431, 'rgba(57,255,143,0)');
    ctx.fillStyle = grad; ctx.beginPath(); ctx.moveTo(cx, cy); ctx.arc(cx, cy, R, a - 0.9, a); ctx.closePath(); ctx.fill();
  }
  ctx.strokeStyle = tc('#39ff8f'); ctx.lineWidth = 2 * dpr; ctx.shadowColor = tc('#39ff8f'); ctx.shadowBlur = 10;
  ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + Math.cos(a) * R, cy + Math.sin(a) * R); ctx.stroke(); ctx.shadowBlur = 0;
  ctx.font = `${10 * dpr}px monospace`;
  for (const b of blips) {
    const since = (sweep - b.ang + 360) % 360;
    const glow = Math.max(0.18, 1 - since / 300);
    ctx.globalAlpha = glow;
    ctx.strokeStyle = ctx.fillStyle = b.c; ctx.lineWidth = 1.6 * dpr;
    const [x, y] = b.xy, s = 4 * dpr;
    ctx.beginPath();
    if (b.kind === 'x') { ctx.moveTo(x - s, y - s); ctx.lineTo(x + s, y + s); ctx.moveTo(x - s, y + s); ctx.lineTo(x + s, y - s); }
    else if (b.kind === 'sq') ctx.rect(x - s, y - s, 2 * s, 2 * s);
    else { ctx.moveTo(x, y - s); ctx.lineTo(x + s, y); ctx.lineTo(x, y + s); ctx.lineTo(x - s, y); ctx.closePath(); }
    ctx.stroke();
    if (since < 40 && b.kind === 'x') ctx.fillText(b.s.station, x + 7 * dpr, y + 3 * dpr);
  }
  ctx.globalAlpha = 1;
  ctx.fillStyle = tc('#39ff8f'); ctx.beginPath(); ctx.arc(cx, cy, 3 * dpr, 0, 7); ctx.fill();
  ctx.fillText(`HDG ${sweep.toFixed(0).padStart(3, '0')}°  ·  CONTACTS ${logs.length}  ·  TARGETS ${blips.length - logs.length}`, 14 * dpr, h - 14 * dpr);
}
