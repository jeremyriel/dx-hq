// Reception capture views: the frozen raw + cleaned waterfall tapes, SQI stats and the measured SINPO
// suggestion, shown on the LOG form (before saving) and in a log entry's detail view.
import { api, fitCanvas, fmt, tc } from './core.js';
import { KIND_COL, lutIndex, wfLUT } from './receive.js';

// Draw a stored spectrogram (rows oldest→newest) as a waterfall: newest at the top, like the live one.
export function drawTape(cv, rows, kinds, fmax = 6000, title = '', titleCol = tc('#2de2ff'), seconds = 30) {
  const { w, h, ctx, dpr } = fitCanvas(cv);
  ctx.fillStyle = tc('#01060a'); ctx.fillRect(0, 0, w, h);
  const L = 30 * dpr, R = w - 4 * dpr, T = 12 * dpr, B = h - 1;
  ctx.font = `${9 * dpr}px monospace`;
  ctx.fillStyle = titleCol; ctx.fillText(title, L, 9 * dpr);
  if (!rows?.length) { ctx.fillStyle = tc('#5f8b99'); ctx.fillText('no data', L, T + 14 * dpr); return; }
  const nb = rows[0].length, nr = rows.length;
  const off = document.createElement('canvas'); off.width = nb; off.height = nr;
  const o = off.getContext('2d'), img = o.createImageData(nb, nr), lut = wfLUT(), px = img.data;
  for (let r = 0; r < nr; r++) {
    const row = rows[nr - 1 - r];
    for (let i = 0; i < nb; i++) {
      const li = lutIndex(row[i]) * 3, p = (r * nb + i) * 4;
      px[p] = lut[li]; px[p + 1] = lut[li + 1]; px[p + 2] = lut[li + 2]; px[p + 3] = 255;
    }
  }
  o.putImageData(img, 0, 0);
  ctx.drawImage(off, L, T, R - L, B - T);
  if (kinds?.length) {   // content-type strip (speech / music / noise) for each moment
    const rh = (B - T) / kinds.length;
    kinds.forEach((k, i) => { ctx.fillStyle = KIND_COL[k] || KIND_COL.unknown; ctx.fillRect(L - 6 * dpr, T + (kinds.length - 1 - i) * rh, 4 * dpr, rh + 0.5); });
  }
  ctx.strokeStyle = 'rgba(232,251,255,.25)'; ctx.fillStyle = 'rgba(232,251,255,.75)';
  for (let f = 1000; f < fmax; f += 1000) {
    const x = L + f / fmax * (R - L);
    ctx.setLineDash([2 * dpr, 3 * dpr]); ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, B); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillText(`${f / 1000}k`, x + 2 * dpr, B - 3 * dpr);
  }
  ctx.fillStyle = tc('#5f8b99');
  ctx.fillText('now', 1 * dpr, T + 8 * dpr);
  ctx.fillText(`-${Math.round(seconds)}s`, 1 * dpr, B - 3 * dpr);
}

// one-line summary of the radio's controls as saved in a snapshot (labels come from the operator's profile;
// older snapshots without labels fall back to short names)
const SHORT = { rf_gain: 'RF', treble: 'TRE', bass: 'BAS', volume: 'VOL', tone: 'TONE', bandwidth: 'BW', agc: 'AGC',
  attenuator: 'ATT', preamp: 'PRE', dx_local: '', antenna_select: 'ANT', antenna: 'ANT' };
export function radioLine(r = {}) {
  const lab = r.labels || {};
  const p = [];
  if (r.model) p.push(String(r.model));
  for (const k of Object.keys(SHORT)) {
    const v = r[k];
    if (v == null || v === '') continue;
    const name = lab[k] ? lab[k] : SHORT[k];
    p.push((name ? name + ' ' : '') + String(v).toUpperCase());
  }
  if (r.heading != null && r.heading !== '') p.push('HDG ' + r.heading + '°');
  return p.join(' · ');
}

export function dspLine(d = {}) {
  const on = Object.entries(d).filter(([k, v]) => k !== 'input' && v.enabled).map(([k, v]) => k.toUpperCase() + (v.auto ? '(A)' : ''));
  return on.length ? on.join(' ') : 'none (raw)';
}

// Stats + two tapes. `el` gets the markup; the arrays are fetched and drawn after.
export async function renderCapture(el, cap) {
  const s = cap.sinpo_suggested || {};
  const why = s.why ? Object.entries(s.why).map(([k, v]) => `${k}: ${v}`).join(' · ') : '';
  const content = Object.entries(cap.content || {}).map(([k, v]) => `${k} ${Math.round(v * 100)}%`).join(', ');
  el.innerHTML = `
    <div class="capstats small">
      <span>SQI <b class="${fmt.scoreClass(cap.sqi_avg)}">${fmt.n(cap.sqi_avg, 0)}</b> avg · now ${fmt.n(cap.sqi_now, 0)} · range ${fmt.n(cap.sqi_min, 0)}–${fmt.n(cap.sqi_max, 0)}</span>
      <span>SNR <b class="c">${fmt.n(cap.metrics_avg_10s?.snr_db, 0)} dB</b></span>
      <span>FADE <b>±${fmt.n(cap.metrics_avg_10s?.fade_db, 1)} dB</b></span>
      <span>CONTENT <b class="g">${fmt.esc(content || '--')}</b></span>
      ${cap.whistles_hz?.length ? `<span class="a">WHISTLES ${cap.whistles_hz.map(f => (f / 1000).toFixed(2) + 'k').join(' ')}</span>` : ''}
    </div>
    <div class="tiny" title="${fmt.esc(why)}">MEASURED SINPO <b class="a">${fmt.esc(s.code || '--')}</b> <span class="dim">${fmt.esc(why)}</span></div>
    <div class="tiny dim">RADIO ${fmt.esc(radioLine(cap.radio))} · FILTERS ${fmt.esc(dspLine(cap.dsp))}
      · ${fmt.esc(cap.source === 'device' ? 'LINE-IN' : cap.source === 'sim' ? 'SIMULATOR (test signal)' : cap.source || '')} · ${fmt.utc(cap.captured_utc)}</div>
    <div class="capwf"><canvas data-k="raw"></canvas><canvas data-k="clean"></canvas></div>`;
  try {
    const full = await api('/capture/' + encodeURIComponent(cap.id));
    const fmax = full.spec_fmax || 6000;
    drawTape(el.querySelector('[data-k=raw]'), full.raw, null, fmax, 'RAW · from radio', tc('#2de2ff'), full.seconds);
    drawTape(el.querySelector('[data-k=clean]'), full.clean, full.kind_series, fmax, 'CLEANED · what you heard', tc('#39ff8f'), full.seconds);
  } catch (e) {
    el.querySelector('.capwf').innerHTML = `<span class="dim tiny">Tape unavailable: ${fmt.esc(e.message)}</span>`;
  }
}
