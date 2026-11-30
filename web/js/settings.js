// Copyright (c) 2026 DeepBeepMeep - part of WanGP, WanGP Community License 2.0 (see LICENSE.txt)
// Dreamrunner's settings, for every production: the options most productions do without.
import { api } from './api.js';
import { t, getLang } from './i18n.js';
import { esc, h, toast } from './ui.js';

const OPTIONS = [
  ['notify_turns', 'Tell me when a task ends', '任务结束时提醒我', 'Plays a sound / notification when Dreamrunner finishes a task or stops on an error.', '当 Dreamrunner 完成任务或遇到错误停止时发出提醒。'],
  ['cast_loras', 'LoRAs on cast cards', '角色卡显示 LoRA 选项', 'Adds a LoRA choice to each cast card for character/style fine-tuned weights.', '为每个角色卡添加 LoRA 权重选择（仅对匹配的模型家族生效）。'],
  ['show_all_errors', 'Show every error', '显示所有内部重试错误', 'Lists every self-corrected internal call in the Dreamrunner tab for debugging.', '在导演面板中显示所有自动重试与纠错日志，便于排查问题。'],
  ['any_shot_length', 'Let Dreamrunner pick any shot length', '允许 AI 自由裁剪镜头时长', 'Off: keeps native PIKA H3 frame-quantum durations so actions play to their end. On: allows tighter cuts.', '关闭：严格遵循 PIKA H3 原生帧量子时长以防动作截断；开启：允许更紧凑的剪辑时长。'],
  ['show_deepy_tab', 'Show the Deepy tab', '显示思考流 (Deepy) 标签页', 'Adds a read-only tab showing the raw reasoning & step trace.', '在右侧边栏显示只读的 AI 思考链与底层步骤追踪面板。'],
  ['enable_post_shoot_vlm_audit', 'Post-render VLM take audit (overnight batch only)', '拍摄后自动 VLM 视觉审片（仅建议挂机批处理开启）', 'Off by default: you judge rendered takes directly. Turn on only for unattended batch runs.', '默认关闭：由你直接审核成片镜头；仅在无人值守批量渲染重抽时开启。'],
];

export async function openSettings(changed = () => {}, { onboarding = false } = {}) {
  let settings;
  try { settings = await api.settings(); } catch (error) { toast(error.message, 'error'); return; }
  const zh = getLang() === 'zh';
  const isFirstRun = onboarding || settings.first_run_completed === false;
  const hasScript = Boolean((settings.comfyui_startup_script || '').trim());

  const back = h(`<div class="modal-back"><div class="modal settings-modal" role="dialog" aria-modal="true" aria-label="${esc(t('settings_title'))}" style="width:min(640px,calc(100% - 32px))">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;">
      <h3 style="margin:0;">${esc(isFirstRun ? t('settings_welcome_title') : t('settings_title'))}</h3>
      <button class="btn ghost icon" data-close title="Close">✕</button>
    </div>

    ${isFirstRun ? `<div class="banner" style="margin:0;border-color:rgba(0,240,255,.35);background:rgba(0,240,255,.08);">
      <span>✨ ${esc(t('settings_welcome_desc'))}</span>
    </div>` : ''}

    <div class="studio-card">
      <div class="row" style="justify-content:space-between;flex-wrap:wrap;gap:8px;">
        <b style="font-size:13.5px;">🎬 ${esc(t('settings_comfy_title'))}</b>
        <span id="cfg-comfy-badge" class="badge-neon ${hasScript ? 'ok' : 'warn'}">${esc(hasScript ? t('settings_comfy_linked') : t('settings_comfy_unlinked'))}</span>
      </div>

      <label class="field">
        <span class="label">${esc(t('settings_comfy_folder'))}</span>
        <div class="row" style="gap:8px;flex-wrap:wrap;">
          <input class="input mono grow" id="cfg-comfy-dir" value="${esc(settings.comfyui_dir || '')}" placeholder="${esc(t('settings_comfy_folder_ph'))}">
          <button type="button" class="btn small" id="cfg-comfy-browse">📂 ${esc(t('settings_comfy_browse'))}</button>
          <button type="button" class="btn small" id="cfg-comfy-scan">🔍 ${esc(t('settings_comfy_scan'))}</button>
        </div>
      </label>

      <label class="field">
        <span class="label">${esc(t('settings_comfy_script'))}</span>
        <input class="input mono" id="cfg-comfy-script" value="${esc(settings.comfyui_startup_script || '')}" placeholder="${esc(t('settings_comfy_script_ph'))}">
        <div id="cfg-comfy-candidates" class="row" style="gap:6px;flex-wrap:wrap;margin-top:4px;"></div>
      </label>

      <div style="display:grid;grid-template-columns:1fr auto;gap:10px;align-items:end;">
        <label class="field">
          <span class="label">${esc(t('settings_comfy_url'))}</span>
          <input class="input mono" id="cfg-comfy-url" value="${esc(settings.comfyui_url || 'http://127.0.0.1:8188')}" placeholder="http://127.0.0.1:8188">
        </label>
        <label class="row" data-setting="comfyui_auto_start" style="gap:8px;cursor:pointer;padding:6px 0;">
          <span class="toggle ${settings.comfyui_auto_start ? 'on' : ''}" role="switch" aria-checked="${!!settings.comfyui_auto_start}" aria-label="${esc(t('settings_comfy_autostart'))}" tabindex="0"></span>
          <span style="font-size:12px;">${esc(t('settings_comfy_autostart'))}</span>
        </label>
      </div>
      <div id="cfg-comfy-status" class="muted" style="font-size:12px;"></div>
    </div>

    <div class="col" style="gap:10px">${OPTIONS.map(([key, enTitle, zhTitle, enText, zhText]) => {
      const title = zh ? zhTitle : enTitle;
      const text = zh ? zhText : enText;
      return `<label class="setting-row" data-setting="${key}"><span><b>${esc(title)}</b><span class="muted">${esc(text)}</span></span>
      <span class="toggle ${settings[key] ? 'on' : ''}" role="switch" aria-checked="${!!settings[key]}" aria-label="${esc(title)}" tabindex="0"></span></label>`;
    }).join('')}</div>
    <div class="actions"><button class="btn primary" id="cfg-save-done">${esc(isFirstRun ? t('settings_finish_setup') : t('mw_done'))}</button></div></div></div>`);

  const dirInput = back.querySelector('#cfg-comfy-dir');
  const scriptInput = back.querySelector('#cfg-comfy-script');
  const urlInput = back.querySelector('#cfg-comfy-url');
  const badgeEl = back.querySelector('#cfg-comfy-badge');
  const statusEl = back.querySelector('#cfg-comfy-status');
  const candidatesEl = back.querySelector('#cfg-comfy-candidates');
  const autoStartToggle = back.querySelector('[data-setting="comfyui_auto_start"] .toggle');

  function applyDiscoveryResult(res) {
    if (!res || res.cancelled) return;
    if (res.comfyui_dir) dirInput.value = res.comfyui_dir;
    if (res.found && res.startup_script) {
      scriptInput.value = res.startup_script;
      settings.comfyui_dir = res.comfyui_dir;
      settings.comfyui_startup_script = res.startup_script;
      settings.comfyui_auto_start = true;
      autoStartToggle?.classList.add('on');
      autoStartToggle?.setAttribute('aria-checked', 'true');
      badgeEl.className = 'badge-neon ok';
      badgeEl.textContent = t('settings_comfy_linked');
      const modelsNote = res.models_dir ? ` · models: ${res.models_dir}` : '';
      statusEl.textContent = `${zh ? '已自动匹配并关联启动文件' : 'Auto-matched and associated'}: ${res.startup_script}${modelsNote}`;
      const cands = res.candidates || [];
      candidatesEl.innerHTML = cands.length > 1
        ? cands.slice(0, 5).map(c => {
          const name = c.split(/[\\/]/).pop();
          const active = c === res.startup_script ? 'on' : '';
          return `<button type="button" class="chip clickable ${active}" data-cand="${esc(c)}" style="height:22px;font-size:11px;">${esc(name)}</button>`;
        }).join('')
        : '';
      candidatesEl.querySelectorAll('[data-cand]').forEach(btn => {
        btn.onclick = async () => {
          scriptInput.value = btn.dataset.cand;
          candidatesEl.querySelectorAll('[data-cand]').forEach(b => b.classList.toggle('on', b === btn));
          try {
            settings = await api.saveSettings({ comfyui_startup_script: btn.dataset.cand, comfyui_auto_start: true });
            toast(`${t('settings_comfy_linked')}: ${btn.textContent}`, 'ok');
          } catch (err) { toast(err.message, 'error'); }
        };
      });
      toast(`${t('settings_comfy_linked')}: ${res.startup_script.split(/[\\/]/).pop()}`, 'ok');
    } else {
      badgeEl.className = 'badge-neon warn';
      badgeEl.textContent = t('settings_comfy_unlinked');
      candidatesEl.innerHTML = '';
      statusEl.textContent = res.error || (zh ? '未在该目录找到 ComfyUI 启动脚本，请检查目录或手动填写启动文件路径。' : 'No ComfyUI startup file found in this folder.');
      toast(statusEl.textContent, 'error');
    }
  }

  back.querySelector('#cfg-comfy-browse').onclick = async () => {
    const btn = back.querySelector('#cfg-comfy-browse');
    btn.disabled = true;
    try {
      const res = await api.pickComfyUIFolder(dirInput.value.trim());
      applyDiscoveryResult(res);
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      btn.disabled = false;
    }
  };

  const runScan = async () => {
    const folder = dirInput.value.trim();
    if (!folder) { toast(zh ? '请先输入或选择 ComfyUI 目录' : 'Enter or choose a ComfyUI folder first', 'error'); return; }
    const btn = back.querySelector('#cfg-comfy-scan');
    btn.disabled = true;
    try {
      const res = await api.discoverComfyUI({ folder, save: true });
      applyDiscoveryResult(res);
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      btn.disabled = false;
    }
  };
  back.querySelector('#cfg-comfy-scan').onclick = runScan;
  dirInput.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); runScan(); } });

  const finishAndClose = async () => {
    try {
      const payload = {
        comfyui_dir: dirInput.value.trim(),
        comfyui_startup_script: scriptInput.value.trim(),
        comfyui_url: urlInput.value.trim() || 'http://127.0.0.1:8188',
      };
      if (!settings.first_run_completed) payload.first_run_completed = true;
      settings = await api.saveSettings(payload);
      try { localStorage.setItem('sr.onboarded', '1'); } catch { /* ignore */ }
      changed();
    } catch (error) {
      toast(error.message, 'error');
    } finally {
      back.remove();
      document.removeEventListener('keydown', keys);
    }
  };

  const keys = event => { if (event.key === 'Escape') { event.stopPropagation(); finishAndClose(); } };
  back.addEventListener('click', event => { if (event.target === back || event.target.closest('[data-close]') || event.target.closest('#cfg-save-done')) finishAndClose(); });
  back.querySelectorAll('[data-setting]').forEach(row => {
    const key = row.dataset.setting, toggle = row.querySelector('.toggle');
    const flip = async () => {
      try {
        settings = await api.saveSettings({ [key]: !settings[key] });
        toggle.classList.toggle('on', !!settings[key]);
        toggle.setAttribute('aria-checked', String(!!settings[key]));
        changed();
      } catch (error) { toast(error.message, 'error'); }
    };
    row.addEventListener('click', event => { event.preventDefault(); flip(); });
    toggle.addEventListener('keydown', event => { if (event.key === ' ' || event.key === 'Enter') { event.preventDefault(); flip(); } });
  });
  document.addEventListener('keydown', keys);
  document.getElementById('overlay-root').append(back);
  (isFirstRun ? back.querySelector('#cfg-comfy-browse') : back.querySelector('.toggle')).focus();
}
