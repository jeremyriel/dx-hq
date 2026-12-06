// AI SETUP panel (SYSTEM card + setup wizard step): machine scan, tier, consented downloads with progress.
import { $, $$, api, fmt, post, toast } from './core.js';

const MB = b => b >= 1e9 ? (b / 1073741824).toFixed(1) + ' GB' : Math.max(1, Math.round(b / 1048576)) + ' MB';
let poll = null;

export async function aiSetupPanel(el, opts = {}) {
  el.innerHTML = '<span class="dim">Scanning this computer…</span>';
  let p;
  try { p = await api('/ai/setup' + (opts.tier ? '?tier=' + opts.tier : '')); }
  catch (e) { el.innerHTML = `<span class="r">${fmt.esc(e.message)}</span>`; return; }
  const m = p.machine;
  const gpu = m.gpu ? `${fmt.esc(m.gpu)} (${m.vram_gb} GB${m.cuda_devices ? ', CUDA ready' : ', CUDA not usable yet'})`
    : m.apple_silicon ? 'Apple Silicon (Metal / MLX)' : 'none (CPU only)';
  el.innerHTML = `
    <table class="small">
      <tr><td class="dim">COMPUTER</td><td>${fmt.esc(m.cpu || '')} · ${m.cpu_count} threads · ${m.ram_gb ?? '?'} GB RAM · ${fmt.esc(m.os)}</td></tr>
      <tr><td class="dim">GPU</td><td>${gpu}</td></tr>
      <tr><td class="dim">DISK FREE</td><td>${m.disk_free_gb} GB in the data folder</td></tr>
      <tr><td class="dim">SPEECH DETECTOR</td><td><span class="g">●</span> ${fmt.esc(p.speech_detector)}</td></tr>
    </table>
    <div class="tierrow" style="margin-top:8px">${Object.entries(p.tiers).map(([k, t]) => `
      <button class="tier ${k === p.tier ? 'on' : ''}" data-tier="${k}"><b>${t.title}${k === p.recommended ? ' <span class="badge">RECOMMENDED</span>' : ''}</b>
        <span>Whisper ${t.whisper} · ${t.ollama}</span><span class="dim">${fmt.esc(t.why)}</span></button>`).join('')}</div>
    <h4 style="margin-top:10px">MODELS FOR THIS TIER <span class="dim tiny">nothing downloads until you press GET for it · all run locally on this computer</span></h4>
    <div class="ailist">${p.items.map(i => `
      <div class="aiitem" data-item="${fmt.esc(i.id)}">
        <div class="grow"><b>${fmt.esc(i.name)}</b>${i.optional ? ' <span class="dim tiny">optional</span>' : ''}<br>
          <span class="tiny dim">${fmt.esc(i.role)} · ${fmt.esc(i.source)} · ${i.size_exact ? '' : '≈'}${MB(i.bytes)}${i.license ? ' · ' + fmt.esc(i.license) : ''}</span>
          <div class="prog hidden"><i></i></div><div class="tiny st"></div></div>
        ${i.present ? '<span class="g small">✓ READY</span>'
          : i.needs_ollama ? `<a class="btn" href="https://ollama.com/download" target="_blank" title="Ollama is a free local AI runner; install it, start it, then press RESCAN">INSTALL OLLAMA ↗</a>`
          : `<button class="warn" data-get="${fmt.esc(i.id)}" data-bytes="${i.bytes}" ${opts.demo ? 'disabled title="disabled in the demo"' : ''}>GET ${MB(i.bytes)}</button>`}
      </div>`).join('')}</div>
    <div class="row" style="margin-top:8px"><button id="ais-apply" class="warn">USE ${p.tiers[p.tier].title} SETTINGS</button>
      <button id="ais-rescan">RESCAN</button><span class="tiny dim grow">Sets which Whisper and Ollama models DX-HQ uses. Change any time.</span></div>
    <div id="ais-confirm"></div>`;
  $$('[data-tier]', el).forEach(b => b.onclick = () => aiSetupPanel(el, { ...opts, tier: b.dataset.tier }));
  $('#ais-rescan', el).onclick = () => aiSetupPanel(el, opts);
  $('#ais-apply', el).onclick = async () => { await post('/ai/setup/tier', { tier: p.tier }); toast(`AI set to ${p.tiers[p.tier].title}`, 'ok'); opts.onApply?.(p.tier); };
  $$('[data-get]', el).forEach(b => b.onclick = () => {
    const it = p.items.find(i => i.id === b.dataset.get);
    $('#ais-confirm', el).innerHTML = `<div class="alert warn" style="margin-top:6px">Download <b>${fmt.esc(it.name)}</b>
      (${it.size_exact ? '' : 'about '}${MB(it.bytes)}) from <b>${fmt.esc(it.source)}</b>? It is stored on this computer and used only locally.
      <div class="row" style="margin-top:4px"><button class="warn" id="ais-yes">YES, DOWNLOAD</button><button id="ais-no">CANCEL</button></div></div>`;
    $('#ais-no', el).onclick = () => { $('#ais-confirm', el).innerHTML = ''; };
    $('#ais-yes', el).onclick = async () => {
      $('#ais-confirm', el).innerHTML = '';
      try { await post('/ai/setup/download', { item: it.id, bytes: it.bytes }); } catch (e) { return toast(e.message, 'err'); }
      watch(el, p, opts);
    };
  });
  if (Object.values(p.jobs || {}).some(j => j.state === 'running')) watch(el, p, opts);
}

function watch(el, p, opts) {
  clearInterval(poll);
  const tick = async () => {
    if (!el.isConnected) return clearInterval(poll);
    const jobs = await api('/ai/setup/jobs');
    let running = false;
    for (const [id, j] of Object.entries(jobs)) {
      const row = el.querySelector(`[data-item="${CSS.escape(id)}"]`);
      if (!row) continue;
      const bar = row.querySelector('.prog'), st = row.querySelector('.st');
      const total = j.total_bytes || 1, done = j.done_bytes_ollama ?? j.done_bytes ?? 0;
      bar.classList.remove('hidden');
      bar.querySelector('i').style.width = Math.min(100, done / total * 100).toFixed(1) + '%';
      if (j.state === 'running') { running = true; st.textContent = `${MB(done)} / ${MB(total)} ${j.status && j.status !== 'starting' ? '· ' + j.status : ''}`; }
      else if (j.state === 'done') { st.innerHTML = '<span class="g">✓ downloaded</span>'; row.querySelector('[data-get]')?.remove(); }
      else if (j.state === 'error') st.innerHTML = `<span class="r">failed: ${fmt.esc(j.error || '')}</span>`;
    }
    if (!running) { clearInterval(poll); setTimeout(() => el.isConnected && aiSetupPanel(el, opts), 1500); }
  };
  poll = setInterval(tick, 1000);
  tick();
}
