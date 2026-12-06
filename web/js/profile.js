// Operator / radio / antenna editors, shared by SYSTEM and the first-run setup wizard.
import { $, $$, api, bus, fmt, post, state, toast } from './core.js';

let catalog = null;
export async function radioCatalog() {
  if (!catalog) catalog = await api('/radio/templates');
  return catalog;
}

const KNOBS = ['rf_gain', 'volume', 'bass', 'treble', 'tone'];

// ------------------------------------------------------------------ operator
export function operatorForm(el, cfg) {
  const o = cfg.operator || {};
  el.innerHTML = `
    <div class="row"><div class="field grow"><label>YOUR NAME / NICKNAME</label><input id="op-name" value="${fmt.esc(o.name || '')}" placeholder="shown as “logged by”"></div>
      <div class="field"><label>CALLSIGN (optional)</label><input id="op-call" value="${fmt.esc(o.callsign || '')}" placeholder="e.g. a ham or SWL call" style="width:150px"></div></div>
    <div class="tiny dim" style="margin-top:4px">Used as the default “logged by” on new log entries. Several listeners can share one DX-HQ: each picks their own name when logging.</div>`;
  return () => {
    const name = $('#op-name', el).value.trim(), callsign = $('#op-call', el).value.trim();
    return { operator: { name, callsign, default_logger: callsign || name } };
  };
}

// ------------------------------------------------------------------ radio
export async function radioForm(el, cfg, onChange) {
  const cat = await radioCatalog();
  let r = JSON.parse(JSON.stringify(cfg.radio || {}));
  const draw = () => {
    const ctl = r.controls || {};
    const tpl = Object.entries(cat.templates);
    el.innerHTML = `
      <div class="row wrap">
        <div class="field grow"><label>RADIO MODEL</label><input id="rd-model" value="${fmt.esc(r.model || '')}" placeholder="e.g. Tecsun PL-880, Sangean ATS-909X2, Airspy HF+ …"></div>
        <div class="field"><label>KIND</label><select id="rd-kind">${cat.kinds.map(k => `<option ${k === r.kind ? 'selected' : ''}>${k}</option>`).join('')}</select></div>
      </div>
      <div class="field" style="margin-top:6px"><label>START FROM A TEMPLATE <span class="dim">(you can change every tick afterwards)</span></label>
        <div class="tplrow">${tpl.map(([k, t]) => `<button class="tpl ${k === r.template ? 'on' : ''}" data-tpl="${k}" title="${fmt.esc(t.desc)}"><b>${fmt.esc(t.title)}</b><span>${fmt.esc(t.desc)}</span></button>`).join('')}</div></div>
      <div class="row wrap" style="margin-top:6px">
        <label class="row" data-tip="lineOut"><input type="checkbox" id="rd-line" ${r.line_out ? 'checked' : ''}> AUDIO FROM A FIXED-LEVEL LINE OUT <span class="dim">(untick if you use the headphone jack: then the radio's volume matters)</span></label>
        <label class="row"><input type="checkbox" id="rd-ssb" ${r.has_ssb ? 'checked' : ''}> HAS SSB / BFO</label>
      </div>
      <table class="ctltable" style="margin-top:8px">
        <tr><th>CONTROL</th><th title="the radio has it: shown on RECEIVE and saved with each log">ON MY RADIO</th><th title="the coach may suggest turning it">COACH MAY SUGGEST</th><th>NAME ON MY RADIO</th><th>SCALE / POSITIONS</th></tr>
        ${Object.entries(cat.controls).map(([k, d]) => {
          const c = ctl[k] || {};
          const scale = d.type === 'knob' ? `<input type="number" data-min="${k}" value="${c.min ?? 0}" style="width:52px"> – <input type="number" data-max="${k}" value="${c.max ?? 10}" style="width:52px">`
            : d.type === 'switch' ? `<input data-choices="${k}" value="${fmt.esc((c.choices || []).join(', '))}" style="width:170px" title="comma-separated, widest / most sensitive first">` : '<span class="dim">—</span>';
          return `<tr class="${c.has ? '' : 'off'}"><td title="${fmt.esc(d.help)}">${fmt.esc(d.label)} <span class="dim tiny">${d.type}</span></td>
            <td><input type="checkbox" data-has="${k}" ${c.has ? 'checked' : ''}></td>
            <td><input type="checkbox" data-coach="${k}" ${c.coach ? 'checked' : ''} ${c.has ? '' : 'disabled'}></td>
            <td><input data-label="${k}" value="${fmt.esc(c.label || d.label)}" style="width:130px"></td><td>${scale}</td></tr>`;
        }).join('')}
      </table>
      <div id="rd-preview" class="tiny" style="margin-top:6px"></div>`;
    $$('[data-tpl]', el).forEach(b => b.onclick = async () => {
      const model = $('#rd-model', el).value;
      const res = await post('/config', { radio: { apply_template: b.dataset.tpl, model } });
      r = res.radio; draw(); onChange?.(r);
    });
    el.querySelectorAll('input,select').forEach(i => i.addEventListener('change', () => { collect(); preview(); onChange?.(r); }));
    preview();
  };
  const collect = () => {
    r.model = $('#rd-model', el).value.trim();
    r.kind = $('#rd-kind', el).value;
    r.line_out = $('#rd-line', el).checked;
    r.has_ssb = $('#rd-ssb', el).checked;
    for (const k of Object.keys(cat.controls)) {
      const c = r.controls[k] ||= {};
      c.has = $(`[data-has="${k}"]`, el).checked;
      c.coach = c.has && $(`[data-coach="${k}"]`, el).checked;
      $(`[data-coach="${k}"]`, el).disabled = !c.has;
      $(`[data-has="${k}"]`, el).closest('tr').classList.toggle('off', !c.has);
      c.label = $(`[data-label="${k}"]`, el).value.trim() || cat.controls[k].label;
      const mn = $(`[data-min="${k}"]`, el), mx = $(`[data-max="${k}"]`, el), ch = $(`[data-choices="${k}"]`, el);
      if (mn) { c.min = +mn.value; c.max = Math.max(+mx.value, c.min + 1); }
      if (ch) c.choices = ch.value.split(',').map(s => s.trim()).filter(Boolean);
    }
  };
  const preview = () => {
    const ctl = r.controls || {};
    const sug = Object.keys(ctl).filter(k => ctl[k].has && ctl[k].coach && !(k === 'volume' && r.line_out)).map(k => ctl[k].label);
    const logs = Object.keys(ctl).filter(k => ctl[k].has && !sug.includes(ctl[k].label)).map(k => ctl[k].label);
    $('#rd-preview', el).innerHTML = `<span class="g">COACH WILL SUGGEST:</span> ${sug.length ? fmt.esc(sug.join(' · ')) : '<span class="dim">nothing (only filter changes in DX-HQ)</span>'}
      ${logs.length ? `<br><span class="dim">SAVED WITH LOGS ONLY:</span> ${fmt.esc(logs.join(' · '))}` : ''}
      ${r.line_out && ctl.volume?.has ? '<br><span class="dim">VOLUME is ignored by the coach because audio comes from a fixed line out.</span>' : ''}`;
  };
  draw();
  return () => { collect(); return { radio: r }; };
}

// ------------------------------------------------------------------ antenna
export async function antennaForm(el, cfg) {
  const cat = await radioCatalog();
  const a = cfg.antenna || {};
  el.innerHTML = `
    <div class="row wrap"><div class="field"><label>ANTENNA TYPE</label><select id="an-type"><option value="">— choose —</option>
      ${Object.entries(cat.antenna_types).map(([k, v]) => `<option value="${k}" ${k === a.type ? 'selected' : ''}>${fmt.esc(v)}</option>`).join('')}</select></div>
      <div class="field"><label>LENGTH (m, optional)</label><input id="an-len" type="number" min="0" step="0.5" value="${a.length_m || ''}" style="width:100px"></div>
      <div class="field grow"><label>DESCRIPTION</label><input id="an-desc" value="${fmt.esc(a.description || '')}" placeholder="e.g. 15 m end-fed wire to a tree, 9:1 unun"></div></div>
    <div class="field" style="margin-top:6px"><label>NOTES</label><input id="an-notes" value="${fmt.esc(a.notes || '')}" placeholder="feedline, ground, choke, where it points…"></div>
    <div class="tiny dim" style="margin-top:4px">This is your everyday antenna. Several antennas? Add profiles on the RADIO &amp; ANTENNA tab and mark the active one: logs and analytics record which was in use.</div>`;
  return () => ({ antenna: { type: $('#an-type', el).value, description: $('#an-desc', el).value.trim(),
    length_m: +$('#an-len', el).value || 0, notes: $('#an-notes', el).value.trim() } });
}

// save helper: merges the patches, posts once, tells the rest of the app
export async function saveProfile(...getters) {
  const patch = Object.assign({}, ...getters.map(g => g()));
  const c = await post('/config', patch);
  state.config = c;
  if (patch.radio) bus.emit('profile-changed', c.radio);
  if (patch.operator) bus.emit('operator-changed', c.operator);
  return c;
}

export { KNOBS };
