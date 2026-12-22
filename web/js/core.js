// DX-HQ core: API, websocket bus, shared state, UI helpers, tooltips, glossary.
export const $ = (s, el = document) => el.querySelector(s);
export const $$ = (s, el = document) => [...el.querySelectorAll(s)];

export const state = {
  config: null, space: {}, metrics: {}, meters: null, coach: null, home: [39.8, -98.6],
  tipsOn: true, ollama: false, codes: null,
};

// ---------------------------------------------------------------- events
const handlers = {};
export const bus = {
  on(ev, fn) { (handlers[ev] ||= []).push(fn); },
  emit(ev, data) { (handlers[ev] || []).forEach(fn => { try { fn(data); } catch (e) { console.error(ev, e); } }); },
};

// ---------------------------------------------------------------- api
export async function api(path, opts = {}) {
  const o = { method: opts.method || (opts.body !== undefined ? 'POST' : 'GET'), headers: {} };
  if (opts.body !== undefined) { o.body = JSON.stringify(opts.body); o.headers['content-type'] = 'application/json'; }
  const r = await fetch('/api' + path, o);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch (_) {}
    throw new Error(msg);
  }
  const ct = r.headers.get('content-type') || '';
  return ct.includes('json') ? r.json() : r.text();
}
export const post = (p, body = {}) => api(p, { body });

// ---------------------------------------------------------------- websocket
let ws, wsTimer;
export const audioSink = { onPacket: null };
export function wsSend(obj) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj)); }
export function connectWS() {
  ws = new WebSocket(`ws://${location.host}/ws`);
  ws.binaryType = 'arraybuffer';
  ws.onopen = () => { setLink(true); bus.emit('ws-open'); };
  ws.onclose = () => { setLink(false); clearTimeout(wsTimer); wsTimer = setTimeout(connectWS, 2000); };
  ws.onmessage = ev => {
    if (typeof ev.data !== 'string') { audioSink.onPacket && audioSink.onPacket(ev.data); return; }
    const m = JSON.parse(ev.data);
    if (m.type === 'meters') { state.meters = m; state.metrics = m.metrics || {}; }
    if (m.type === 'coach') state.coach = m;
    if (m.type === 'space' || m.type === 'hello') { state.space = m.space || m; bus.emit('space', state.space); }
    bus.emit(m.type, m);
  };
}
function setLink(on) {
  const el = $('#sb-conn .lamp');
  if (el) el.className = 'lamp ' + (on ? 'on' : 'red');
}

// ---------------------------------------------------------------- formatting
// coordinates are kept to 4 decimals (~11 m); '' / null stay empty
export const c4 = v => (v === '' || v == null || !isFinite(+v)) ? '' : Math.round(+v * 1e4) / 1e4;
export const fmt = {
  n: (v, d = 1) => (v === null || v === undefined || Number.isNaN(v)) ? '--' : Number(v).toFixed(d),
  khz: v => v == null ? '--' : (v >= 10000 ? Number(v).toFixed(0) : Number(v).toFixed(v % 1 ? 1 : 0)),
  utc: iso => iso ? iso.replace('T', ' ').slice(0, 16) + 'Z' : '--',
  hm: iso => iso ? iso.slice(11, 16) + 'Z' : '--',
  km: v => v == null ? '--' : Math.round(v).toLocaleString() + ' km',
  scoreClass: s => s >= 55 ? 's-hi' : s >= 30 ? 's-mid' : 's-lo',
  esc: s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])),
};
export function bandOf(f) {
  if (!f) return '';
  if (f < 520) return 'LW'; if (f <= 1710) return 'MW';
  const b = [[2300, 2495, '120m'], [3200, 3400, '90m'], [3900, 4000, '75m'], [4750, 5060, '60m'], [5900, 6200, '49m'], [7200, 7450, '41m'],
    [9400, 9900, '31m'], [11600, 12100, '25m'], [13570, 13870, '22m'], [15100, 15800, '19m'], [17480, 17900, '16m'],
    [18900, 19020, '15m'], [21450, 21850, '13m'], [25670, 26100, '11m']];
  for (const [lo, hi, n] of b) if (f >= lo && f <= hi) return n;
  return f < 30000 ? 'SW' : 'VHF';
}
// ---------------------------------------------------------------- themes
// Canvas / SVG drawing code uses the CLASSIC colours as names: tc('#39ff8f') returns the current theme's value
// of that role (read from the CSS custom properties in hud.css, so one stylesheet defines each theme).
export const THEMES = {
  classic: { title: 'CLASSIC', desc: 'The DX-HQ HUD: phosphor green, cyan and amber on deep navy.' },
  phosphor: { title: 'PHOSPHOR', desc: 'One-colour green-screen CRT: VT323 type, heavy scanlines, curved-glass glow.' },
  modern: { title: 'MODERN', desc: 'Deep teal-green sonar console: Oxanium + Nova Mono, calm and clean.' },
  tactical: { title: 'TACTICAL', desc: 'Olive-drab field radio: stencil headings, typewriter data, orange alerts.' },
  deepspace: { title: 'DEEP SPACE', desc: 'Mission-control navy with green primary and blue secondary, Orbitron headings.' },
};
const ROLE = {   // classic hex -> CSS custom property
  '#39ff8f': '--grn', '#ffb627': '--amber', '#5f8b99': '--txt-dim', '#ff3b4e': '--red', '#2de2ff': '--cyan',
  '#3a6878': '--tick', '#ff4fd8': '--mag', '#e8fbff': '--hi', '#12394a': '--line', '#1d5a70': '--line2',
  '#12697a': '--cyan-dim', '#1fb7d6': '--cyan-dim', '#0a5a6a': '--cyan-dim', '#9fb9c2': '--txt', '#b8e6f0': '--txt',
  '#ff2d45': '--mw', '#fff200': '--wish', '#7a2330': '--closed', '#13222b': '--off', '#1d3440': '--off',
  '#04141c': '--bg2', '#0d2a36': '--bg2', '#021a2a': '--bg2', '#0c1a14': '--bg2', '#0f3a22': '--grn-deep',
  '#020b12': '--bg', '#01060a': '--bg', '#000306': '--bg', '#020610': '--bg', '#000805': '--bg',
};
let themeVals = {};
export function tc(hex) {
  const k = String(hex).toLowerCase();
  return themeVals[k] || hex;
}
/** Deep proxy: every classic hex string inside `obj` is mapped through tc() when read (for module constants). */
export function themed(obj) {
  return new Proxy(obj, { get(o, p) { const v = o[p]; return typeof v === 'string' && v[0] === '#' ? tc(v) : (v && typeof v === 'object') ? themed(v) : v; } });
}
export function themeWF() {   // waterfall colour ramp of the current theme (quiet -> loud)
  const s = getComputedStyle(document.documentElement).getPropertyValue('--wf').trim();
  return s ? s.split(',').map(x => x.trim()) : ['#000306', '#021a2a', '#0a5a6a', '#2de2ff', '#ffb627', '#ff3b4e'];
}
export function applyTheme(name, save = true) {
  if (!THEMES[name]) name = 'classic';
  document.documentElement.dataset.theme = name;
  const cs = getComputedStyle(document.documentElement);
  themeVals = {};
  for (const [hex, prop] of Object.entries(ROLE)) { const v = cs.getPropertyValue(prop).trim(); if (/^#[0-9a-f]{6}$/i.test(v)) themeVals[hex] = v; }
  if (save) { localStorage.setItem('dx.theme', name); api('/config', { body: { ui: { theme: name } } }).catch(() => {}); }
  bus.emit('theme-changed', name);
}

export function bandColor(f) {
  if (f <= 1710) return tc('#ff2d45');
  const t = Math.min(1, Math.max(0, (Math.log(f) - Math.log(2300)) / (Math.log(26000) - Math.log(2300))));
  return d3.interpolateRgb(tc('#2de2ff'), tc('#ff4fd8'))(t);
}
export function scoreColor(s) {
  return s >= 55 ? tc('#39ff8f') : s >= 30 ? tc('#ffb627') : tc('#ff3b4e');
}

// ---------------------------------------------------------------- toast / modal
export function toast(msg, kind = '') {
  const d = document.createElement('div');
  d.className = 'toast ' + kind;
  d.textContent = msg;
  $('#toasts').appendChild(d);
  setTimeout(() => d.remove(), kind === 'err' ? 7000 : 4000);
}
export function modal(title, html) {
  $('#modal-title').textContent = title;
  const body = $('#modal-body');
  if (typeof html === 'string') body.innerHTML = html; else { body.innerHTML = ''; body.appendChild(html); }
  $('#modal').classList.add('open');
  return body;
}
export function closeModal() { $('#modal').classList.remove('open'); }

// ---------------------------------------------------------------- contact effect
let actx;
export function beep(seq = [[880, .08], [1320, .12]], vol = .06) {
  if (localStorage.getItem('dx.sound') === '0') return;
  actx ||= new AudioContext();
  let t = actx.currentTime;
  for (const [f, d] of seq) {
    const o = actx.createOscillator(), g = actx.createGain();
    o.type = 'square'; o.frequency.value = f; g.gain.value = vol;
    o.connect(g); g.connect(actx.destination); o.start(t); o.stop(t + d); t += d + .03;
  }
}
export function newContact(title, sub) {
  const c = $('#contact');
  $('#contact-text').innerHTML = `${fmt.esc(title)}<small>${fmt.esc(sub)}</small>`;
  c.classList.remove('show'); void c.offsetWidth; c.classList.add('show');
  // Hide on a timer, not via the CSS fade: with REDUCED MOTION the animation never runs and the flash would stay up.
  clearTimeout(newContact.t);
  newContact.t = setTimeout(() => c.classList.remove('show'), document.body.classList.contains('reduced') ? 2000 : 2600);
  beep([[660, .07], [990, .07], [1320, .18]]);
}

// ---------------------------------------------------------------- tooltips
let TIPS = {}, GLOSS = {};
const tipbox = () => $('#tipbox');
let tipTarget = null, hideTimer = null;

function liveCtx() {
  const m = state.metrics || {}, s = state.space || {}, c = state.coach || {};
  return { ...m, sfi: s.sfi, kp: s.kp, xray: s.xray_class, a_index: s.a_index, wind: s.wind_speed, bz: s.bz,
    qrn: s.qrn_risk, trend: c.trend?.label, freq: c.radio?.freq_khz, band: c.radio?.band,
    hets_txt: (m.hets || []).map(h => (h.f / 1000).toFixed(2) + ' kHz').join(', ') || 'none',
    ...(state.tipExtra || {}) };
}
function fill(tpl, ctx) {
  // {key} -> value ; {key|1} -> toFixed(1); sections in [[cond?text]] shown only when ctx[cond] truthy
  let out = tpl.replace(/\[\[(!?)(\w+)\?([^\]]*)\]\]/g, (_, neg, k, t) => ((!!ctx[k]) !== !!neg ? t : ''));
  out = out.replace(/\{(\w+)(?:\|(\d))?\}/g, (_, k, d) => {
    const v = ctx[k];
    if (v === undefined || v === null || v === '') return '—';
    return d !== undefined && typeof v === 'number' ? v.toFixed(+d) : v;
  });
  return out;
}
function whyText(t, ctx) {
  if (!t.why) return '';
  if (typeof t.why === 'string') return fill(t.why, ctx);
  // array of [condition expression, text]
  for (const [cond, txt] of t.why) {
    try {
      // eslint-disable-next-line no-new-func
      if (cond === 'else' || Function('c', `with(c){return (${cond});}`)(ctx)) return fill(txt, ctx);
    } catch (_) {}
  }
  return '';
}
export function showTip(el, keyOverride) {
  const key = keyOverride || el.dataset.tip;
  const t = TIPS[key];
  if (!t) return;
  const ctx = liveCtx();
  const box = tipbox();
  const why = whyText(t, ctx);
  box.innerHTML = `<div class="t-title">${fmt.esc(t.title || key)}</div><div class="t-plain">${t.plain || ''}</div>` +
    (t.tech ? `<div class="t-tech">${t.tech}</div>` : '') + (why ? `<div class="t-why">${why}</div>` : '') +
    `<div class="t-more">${state.ollama ? '<button data-more>EXPLAIN MORE (AI)</button>' : ''}` +
    `${t.gloss ? `<button data-gloss="${t.gloss}">GLOSSARY: ${fmt.esc(t.gloss)}</button>` : ''}</div><div class="t-ai"></div>`;
  box.querySelector('.t-ai').style.display = 'none';
  box.style.display = 'block';
  const r = el.getBoundingClientRect(), bw = box.offsetWidth, bh = box.offsetHeight;
  let x = r.left, y = r.bottom + 6;
  if (x + bw > innerWidth - 8) x = innerWidth - bw - 8;
  if (y + bh > innerHeight - 8) y = Math.max(8, r.top - bh - 6);
  box.style.left = Math.max(8, x) + 'px'; box.style.top = y + 'px';
  const more = box.querySelector('[data-more]');
  if (more) more.onclick = async () => {
    const out = box.querySelector('.t-ai');
    out.style.display = 'block'; out.textContent = 'Consulting onboard AI…';
    try { out.textContent = (await post('/ai/explain', { topic: t.title || key, context: { tooltip: t.plain, why } })).text; }
    catch (e) { out.textContent = 'AI unavailable: ' + e.message; }
  };
  const g = box.querySelector('[data-gloss]');
  if (g) g.onclick = () => openGlossary(g.dataset.gloss);
}
function hideTip() { tipbox().style.display = 'none'; tipTarget = null; }

const TIP_DELAY_MS = 4000;   // hover must rest on a control this long before its tooltip appears
let showTimer = null;

export function initTooltips(tips, gloss) {
  TIPS = tips; GLOSS = gloss;
  document.addEventListener('mouseover', e => {
    if (!state.tipsOn) return;
    if (e.target.closest('#tipbox')) { clearTimeout(hideTimer); return; }
    const el = e.target.closest('[data-tip]');
    if (el && el !== tipTarget) {
      clearTimeout(hideTimer);
      clearTimeout(showTimer);
      if (tipbox().style.display !== 'none') hideTip();   // moving to another control: its tip waits the full delay too
      tipTarget = el;
      showTimer = setTimeout(() => { if (tipTarget === el) showTip(el); }, TIP_DELAY_MS);
    } else if (!el) {
      clearTimeout(showTimer);
      clearTimeout(hideTimer);
      hideTimer = setTimeout(hideTip, 250);
    }
  });
  // a press anywhere outside the tooltip closes it (and cancels a pending one), so it never sits on top of what you're clicking
  document.addEventListener('pointerdown', e => { if (!e.target.closest('#tipbox')) { clearTimeout(showTimer); tipTarget = null; hideTip(); } }, true);
  renderGlossary('');
  $('#gloss-q').oninput = e => renderGlossary(e.target.value);
  $('#gloss-x').onclick = () => $('#glossary').classList.remove('open');
  $('#btn-gloss').onclick = () => $('#glossary').classList.toggle('open');
}
export function setTips(on) {
  state.tipsOn = on;
  document.body.classList.toggle('tips', on);
  $('#btn-tips .lamp').className = 'lamp' + (on ? ' on' : '');
  localStorage.setItem('dx.tips', on ? '1' : '0');
  if (!on) hideTip();
}
function renderGlossary(q) {
  q = q.toLowerCase();
  $('#gloss-list').innerHTML = Object.entries(GLOSS).sort().filter(([k, v]) => !q || k.toLowerCase().includes(q) || v.toLowerCase().includes(q))
    .map(([k, v]) => `<dt id="g-${k.replace(/\W/g, '')}">${fmt.esc(k)}</dt><dd>${v}</dd>`).join('');
}
export function openGlossary(term) {
  $('#glossary').classList.add('open');
  $('#gloss-q').value = ''; renderGlossary('');
  const el = document.getElementById('g-' + term.replace(/\W/g, ''));
  if (el) { el.scrollIntoView({ block: 'center' }); el.style.textShadow = '0 0 10px var(--grn)'; setTimeout(() => el.style.textShadow = '', 2000); }
}

// ---------------------------------------------------------------- canvas helper
// Canvas sizes are cached by a ResizeObserver: reading layout (getBoundingClientRect) in every 10 Hz frame
// right after DOM updates forced a full page reflow each time and kept the UI thread ~60% busy.
const _sizes = new WeakMap();
const _ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(entries => {
  for (const e of entries) {
    const b = e.borderBoxSize && e.borderBoxSize[0];
    _sizes.set(e.target, b ? { width: b.inlineSize, height: b.blockSize } : { width: e.contentRect.width, height: e.contentRect.height });
  }
}) : null;
// CSS size of a canvas from the ResizeObserver cache (no layout read per frame)
export function cssSize(cv) {
  if (!cv.dataset.fixed) {   // lock CSS height from the height attribute so DPR scaling doesn't grow it
    if (cv.hasAttribute('height') && !cv.style.height) cv.style.height = cv.getAttribute('height') + 'px';
    cv.dataset.fixed = '1';
    if (_ro) _ro.observe(cv);
  }
  let r = _sizes.get(cv);
  if (!r) { r = cv.getBoundingClientRect(); r = { width: r.width, height: r.height || cv.height }; _sizes.set(cv, r); }
  return r;
}
// set innerHTML / textContent only when it changed: rewriting identical text still costs a style + layout pass
export function setHTML(el, html) { if (el && el._h !== html) { el._h = html; el.innerHTML = html; } }
export function setText(el, t) { t = String(t); if (el && el._t !== t) { el._t = t; el.textContent = t; } }
export function fitCanvas(cv) {
  const r = cssSize(cv);
  const dpr = window.devicePixelRatio || 1;
  const w = Math.max(10, Math.round(r.width * dpr)), h = Math.max(10, Math.round((r.height || cv.height) * dpr));
  if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
  return { w, h, dpr, ctx: cv.getContext('2d') };
}
export function utcNow() { return new Date(); }
