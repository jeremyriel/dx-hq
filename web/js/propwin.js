// Listening-window calculator: when will this station be on air AND the path to you open?
// Deterministic: the server steps the propagation model through the next 48 h (15-min steps) with today's
// SFI/Kp, combines it with the broadcast schedule and returns contiguous windows.
import { api, bus, fmt, modal, scoreColor, state, tc, themed } from './core.js';

const STATE_COL = themed({ OPEN: '#39ff8f', MARGINAL: '#ffb627', CLOSED: '#ff3b4e', UNKNOWN: '#5f8b99' });

export function verdictBadge(v) {
  if (!v) return '';
  return `<span class="pathbadge" style="color:${STATE_COL[v.state] || '#9cc'};border-color:${STATE_COL[v.state] || '#456'}"
    title="${fmt.esc(v.text || '')}">${v.state === 'OPEN' ? '▲' : v.state === 'MARGINAL' ? '◆' : v.state === 'CLOSED' ? '▼' : '?'} PATH ${v.state}</span>`;
}

export function openPath(c) {
  if (c.lat == null) return false;
  const p = { lat: c.lat, lon: c.lon, freq: c.freq_khz ?? c.freq, label: c.station || c.label, schedule_id: c.id ?? c.schedule_id };
  state.labPending = p;            // picked up by the Lab even if it hasn't been opened yet (lazy init)
  bus.emit('lab-path', p);
  bus.emit('goto', 'lab');
  return true;
}

export async function showWindow(c) {
  const freq = c.freq_khz ?? c.freq;
  if (c.lat == null) { modal('LISTENING WINDOW', '<span class="dim">This station has no transmitter coordinates, so the path cannot be computed.</span>'); return; }
  const body = modal(`LISTENING WINDOW — ${c.station || c.label || ''} · ${fmt.khz(freq)} kHz`, '<span class="dim">Computing 48 hours of propagation…</span>');
  const sid = c.id ?? c.schedule_id;
  const d = await api(`/prop/forecast?lat=${c.lat}&lon=${c.lon}&freq=${freq}&hours=48&step_min=15&windows=1${sid ? '&schedule_id=' + sid : ''}`);
  const sch = d.schedule ? `Scheduled ${String(d.schedule.start_utc).padStart(4, '0')}–${String(d.schedule.end_utc).padStart(4, '0')} UTC ${fmt.esc(d.schedule.days || 'daily')}` : 'No schedule linked: assuming always on air';
  body.innerHTML = `
    <div class="small dim">${sch} · SFI ${fmt.n(d.sfi, 0)} · Kp ${fmt.n(d.kp, 1)} · ${fmt.esc(d.assumes)}</div>
    <svg id="pw-chart" style="width:100%;height:170px;margin-top:6px"></svg>
    <div class="tiny dim">Bars: green = path open, amber = marginal, red = closed. Striped = station not scheduled. The line is the predicted score (0–100).</div>
    <h4 style="margin-top:8px">BEST WINDOWS (on air + path open)</h4>
    <table class="small">${d.windows.length ? d.windows.map((w, i) => `<tr>
      <td class="${i === 0 ? 'g' : ''}">${i === 0 ? '★ ' : ''}${fmt.utc(w.start)} → ${fmt.utc(w.end)}</td><td>${w.hours} h</td>
      <td>peak <b style="color:${scoreColor(w.peak_score)}">${fmt.n(w.peak_score, 0)}</b> at ${fmt.utc(w.peak_t).slice(-6)}</td>
      <td>MUF ${fmt.n(w.muf, 1)} MHz</td><td style="color:${STATE_COL[w.quality]}">${w.quality}</td></tr>`).join('')
      : '<tr><td class="dim">No time in the next 48 h when the station is on air and the path is open.</td></tr>'}</table>
    <div class="row" style="margin-top:8px"><button id="pw-anim">⟿ ANIMATE THIS PATH</button></div>`;
  body.querySelector('#pw-anim').onclick = () => { openPath(c); document.querySelector('#modal')?.classList.remove('open'); };
  drawChart(body.querySelector('#pw-chart'), d.points);
}

function drawChart(svgEl, pts) {
  const s = d3.select(svgEl);
  const r = svgEl.getBoundingClientRect(), w = r.width || 640, h = 170, m = { l: 28, r: 8, t: 8, b: 20 };
  const x = d3.scaleTime().domain(d3.extent(pts, p => new Date(p.t))).range([m.l, w - m.r]);
  const y = d3.scaleLinear().domain([0, 100]).range([h - m.b, m.t]);
  const bw = Math.max(1, (w - m.l - m.r) / pts.length);
  const defs = s.append('defs');
  defs.append('pattern').attr('id', 'pw-off').attr('width', 6).attr('height', 6).attr('patternUnits', 'userSpaceOnUse')
    .append('path').attr('d', 'M0,6 L6,0').attr('stroke', '#334').attr('stroke-width', 2);
  s.selectAll('rect.st').data(pts).enter().append('rect').attr('class', 'st')
    .attr('x', p => x(new Date(p.t))).attr('width', bw + 0.5).attr('y', h - m.b - 10).attr('height', 10)
    .attr('fill', p => p.on_air ? (STATE_COL[p.state] || '#456') : 'url(#pw-off)').attr('opacity', p => p.on_air ? 0.85 : 1)
    .append('title').text(p => `${p.t.slice(5, 16)}Z · ${p.state} · score ${p.score} · MUF ${p.muf} MHz${p.on_air ? '' : ' · not scheduled'}`);
  s.append('g').attr('transform', `translate(0,${h - m.b})`).call(d3.axisBottom(x).ticks(8).tickFormat(d3.utcFormat('%H'))).attr('color', tc('#3a6878')).attr('font-size', 9);
  s.append('g').attr('transform', `translate(${m.l},0)`).call(d3.axisLeft(y).ticks(4)).attr('color', tc('#3a6878')).attr('font-size', 9);
  s.append('path').datum(pts).attr('d', d3.line().x(p => x(new Date(p.t))).y(p => y(p.score)).curve(d3.curveMonotoneX))
    .attr('fill', 'none').attr('stroke', tc('#2de2ff')).attr('stroke-width', 1.5);
  const now = x(new Date());
  s.append('line').attr('x1', now).attr('x2', now).attr('y1', m.t).attr('y2', h - m.b).attr('stroke', '#fff').attr('stroke-dasharray', '2,3');
}
