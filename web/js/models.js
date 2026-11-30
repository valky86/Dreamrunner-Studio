// Copyright (c) 2026 DeepBeepMeep - part of WanGP, WanGP Community License 2.0 (see LICENSE.txt)
// Model API Providers (OpenAI-compatible), ComfyUI Workflows (PIKA H3 & Custom Import Auto-Matcher), and Default Slots.
import { api } from './api.js';
import { t, getLang } from './i18n.js';
import { esc, h, toast, promptDialog } from './ui.js';

export function choiceLabel(role, choice) {
  const flags = [['refs', 'keeps faces'], ['audio', 'lip sync']].filter(([key]) => choice[key] && !role.choices.every(item => item[key])).map(([, text]) => text).join(', ');
  return `${choice.label}${flags ? ` (${flags})` : ''}`;
}

export function templateLabel(template) {
  if (template === 'draw_svg') return 'Drawn by Dreamrunner (card, diagram, map)';
  const [task, ...name] = String(template || 'gen_video').split('/');
  return name.join('/') || {
    gen_video: "Deepy's video template",
    gen_video_with_refs: "Deepy's template for scenes with the cast",
    gen_video_with_speech: "Deepy's lip-sync template",
    gen_image: "Deepy's image template",
    edit_image: "Deepy's image editing template",
    llm_director: 'Director LLM',
  }[task] || `${task.replaceAll('_', ' ')} (Template)`;
}

export function modelRows(roles) {
  return roles.map(role => `<label class="model-row"><span><b>${esc(role.label)}</b><span class="muted">${esc(role.hint)}</span></span>
    <select class="select" data-role="${role.id}" title="${esc(role.label)}: ${esc(role.hint)}"><option value="">Auto${role.auto ? ` · ${esc(role.choices.find(choice => choice.value === role.auto)?.label || role.auto)}` : ''}</option>
      ${role.choices.map(choice => `<option value="${esc(choice.value)}" ${choice.value === role.value ? 'selected' : ''} title="${esc(choice.value)}">${esc(choiceLabel(role, choice))}</option>`).join('')}</select></label>`).join('');
}

export async function openDefaultModels() {
  let roles, settings, msModels = [], providersRes = { providers: [] }, wfRes = { workflows: [], slots: {} };
  try {
    const [templatesRes, settingsRes, msModelsRes, provRes, workflowsRes] = await Promise.all([
      api.defaultTemplates(),
      api.settings(),
      api.modelscopeModels().catch(() => ({ models: [], current: '' })),
      api.modelProviders().catch(() => ({ providers: [] })),
      api.workflows().catch(() => ({ workflows: [], slots: {} })),
    ]);
    roles = templatesRes.roles || [];
    settings = settingsRes || {};
    msModels = (msModelsRes.models && msModelsRes.models.length) ? msModelsRes.models : [];
    providersRes = provRes || { providers: [] };
    wfRes = workflowsRes || { workflows: [], slots: {} };
  } catch (error) { toast(error.message, 'error'); return; }

  const providers = providersRes.providers || [];
  const activeProvider = settings.api_provider || providersRes.active_provider || 'modelscope';
  const curBaseUrl = settings.modelscope_base_url || settings.llm_base_url || 'https://api-inference.modelscope.cn/v1';
  const curModel = settings.modelscope_model || settings.llm_model || 'Qwen/Qwen3.8-Flash-Next';
  const curVisionModel = settings.modelscope_vision_model || settings.vision_model || 'Qwen/Qwen3.8-27B';
  const tokensList = Array.isArray(settings.modelscope_tokens)
    ? settings.modelscope_tokens
    : (Array.isArray(settings.llm_api_keys) ? settings.llm_api_keys : (settings.modelscope_token ? [settings.modelscope_token] : []));
  const tokensText = tokensList.filter(k => !String(k).startsWith('YOUR_')).join('\n');
  const thinkingMode = settings.thinking_mode !== false;
  const comfyUrl = settings.comfyui_url || wfRes.comfyui_url || 'http://127.0.0.1:8188';
  const genRoles = roles.filter(r => r.id !== 'llm_director');
  const isZh = getLang() === 'zh';

  let activeTab = 'api';
  let pendingImport = null;

  const back = h(`<div class="modal-back"><div class="modal default-models" role="dialog" aria-modal="true" aria-label="${esc(t('mw_title'))}">
    <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;">
      <div>
        <h3 style="margin:0 0 4px 0;">${esc(t('mw_title'))}</h3>
        <p style="margin:0;font-size:13px;">${esc(t('mw_subtitle'))}</p>
      </div>
      <button class="btn ghost icon" data-close title="Close">✕</button>
    </div>

    <div class="studio-tabs" role="tablist">
      <button type="button" class="on" data-tab="api">🧠 ${esc(t('mw_tab_api'))}</button>
      <button type="button" data-tab="wf">🎬 ${esc(t('mw_tab_wf'))}</button>
      <button type="button" data-tab="tpl">⚙️ ${esc(t('mw_tab_tpl'))}</button>
    </div>

    <!-- TAB 1: MODEL API & PROVIDERS -->
    <div class="studio-card" data-pane="api">
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px;">
        <label class="field">
          <span class="label">${esc(t('mw_provider'))}</span>
          <select class="select" id="ms-provider">
            ${providers.map(p => `<option value="${esc(p.id)}" ${p.id === activeProvider ? 'selected' : ''}>${esc(isZh && p.name_zh ? p.name_zh : p.name)}</option>`).join('')}
          </select>
        </label>
        <label class="field">
          <span class="label">${esc(t('mw_base_url'))}</span>
          <input class="input mono" id="ms-base-url" value="${esc(curBaseUrl)}" placeholder="https://api-inference.modelscope.cn/v1">
        </label>
      </div>

      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px;">
        <label class="field">
          <span class="label">${esc(t('mw_llm_model'))}</span>
          <input class="input mono" id="ms-model" list="ms-models-datalist" value="${esc(curModel)}" placeholder="Qwen/Qwen3.8-Flash-Next">
          <datalist id="ms-models-datalist">
            ${msModels.map(m => `<option value="${esc(m)}">`).join('')}
          </datalist>
        </label>
        <label class="field">
          <span class="label">${esc(t('mw_vision_model'))}</span>
          <input class="input mono" id="ms-vision-model" value="${esc(curVisionModel)}" placeholder="Qwen/Qwen3.8-27B">
        </label>
      </div>

      <label class="field">
        <div class="row" style="justify-content:space-between;">
          <span class="label" style="margin:0;">${esc(t('mw_keys'))}</span>
          <span class="muted" style="font-size:11px;">${esc(t('mw_keys_hint'))}</span>
        </div>
        <textarea id="ms-tokens" class="textarea mono" rows="2" placeholder="sk-... or ms-...">${esc(tokensText)}</textarea>
      </label>

      <label class="row" style="gap:8px;cursor:pointer;font-size:12.5px;">
        <input type="checkbox" id="ms-thinking" ${thinkingMode ? 'checked' : ''} style="width:16px;height:16px;">
        <span><b>${esc(t('mw_thinking'))}</b> <span class="muted">(${esc(t('mw_thinking_hint'))})</span></span>
      </label>

      <div class="row" style="justify-content:space-between;flex-wrap:wrap;gap:8px;">
        <div class="row" style="gap:8px;">
          <button type="button" class="btn small" id="ms-test-btn">⚡ ${esc(t('mw_test_conn'))}</button>
          <span id="ms-test-status" class="muted" style="font-size:12px;"></span>
        </div>
        <button type="button" class="btn primary small" id="ms-save-btn">${esc(t('mw_save_api'))}</button>
      </div>
    </div>

    <!-- TAB 2: COMFYUI WORKFLOWS & AUTO-MATCHER -->
    <div class="col" data-pane="wf" hidden style="gap:12px;">
      <div class="studio-card">
        <div class="row" style="gap:10px;flex-wrap:wrap;">
          <label class="field grow">
            <span class="label">${esc(t('mw_comfy_url'))}</span>
            <input class="input mono" id="wf-comfy-url" value="${esc(comfyUrl)}" placeholder="http://127.0.0.1:8188">
          </label>
          <button type="button" class="btn small" id="wf-save-url" style="align-self:flex-end;">Save URL</button>
        </div>

        <div style="font-weight:650;font-size:13px;">${esc(t('mw_wf_import_title'))}</div>
        <div class="muted" style="font-size:12px;">${esc(t('mw_wf_import_desc'))}</div>

        <div class="wf-dropzone" id="wf-dropzone">
          <div style="font-weight:600;font-size:13px;">📥 ${esc(t('mw_wf_drop_cta'))}</div>
          <input type="file" id="wf-file-input" accept=".json,application/json" hidden>
        </div>

        <div id="wf-preview" hidden class="col" style="gap:10px;padding-top:4px;"></div>
      </div>

      <div class="studio-card">
        <div style="font-weight:650;font-size:13px;">${esc(t('mw_wf_registered'))}</div>
        <div id="wf-list" class="col" style="gap:8px;"></div>
      </div>
    </div>

    <!-- TAB 3: DEFAULT SLOT ROLES -->
    <div class="studio-card" data-pane="tpl" hidden>
      <div class="models">${modelRows(genRoles)}</div>
    </div>

    <div class="actions">
      <button class="btn primary" data-close>${esc(t('mw_done'))}</button>
    </div>
  </div></div>`);

  const close = () => { back.remove(); document.removeEventListener('keydown', keys); };
  const keys = event => { if (event.key === 'Escape') { event.stopPropagation(); close(); } };
  back.addEventListener('click', event => { if (event.target === back || event.target.closest('[data-close]')) close(); });

  // Tab switching
  back.querySelectorAll('[data-tab]').forEach(btn => btn.onclick = () => {
    activeTab = btn.dataset.tab;
    back.querySelectorAll('[data-tab]').forEach(b => b.classList.toggle('on', b.dataset.tab === activeTab));
    back.querySelectorAll('[data-pane]').forEach(p => { p.hidden = p.dataset.pane !== activeTab; });
  });

  // Provider preset auto-fill
  const provSel = back.querySelector('#ms-provider');
  const baseInput = back.querySelector('#ms-base-url');
  const modelInput = back.querySelector('#ms-model');
  const visionInput = back.querySelector('#ms-vision-model');
  const thinkingCheck = back.querySelector('#ms-thinking');
  const tokensArea = back.querySelector('#ms-tokens');

  provSel.onchange = () => {
    const p = providers.find(item => item.id === provSel.value);
    if (!p) return;
    if (p.base_url) baseInput.value = p.base_url;
    if (p.default_model) modelInput.value = p.default_model;
    if (p.default_vision_model !== undefined) visionInput.value = p.default_vision_model || p.default_model || '';
    if (typeof p.supports_thinking === 'boolean') thinkingCheck.checked = p.supports_thinking;
    const dl = back.querySelector('#ms-models-datalist');
    dl.innerHTML = (p.suggested_models || []).map(m => `<option value="${esc(m)}">`).join('');
  };

  // Test connection
  const testBtn = back.querySelector('#ms-test-btn');
  const testStatus = back.querySelector('#ms-test-status');
  testBtn.onclick = async () => {
    const rawKeys = tokensArea.value.split(/[\r\n,]+/).map(s => s.trim()).filter(Boolean);
    testBtn.disabled = true;
    testStatus.innerHTML = `<span class="badge-neon">${esc(t('mw_testing'))}</span>`;
    try {
      const res = await api.testModelProvider({
        provider_id: provSel.value,
        base_url: baseInput.value.trim(),
        api_key: rawKeys[0] || '',
        model: modelInput.value.trim(),
      });
      if (res.ok) {
        testStatus.innerHTML = `<span class="badge-neon ok">✓ OK (${esc(res.reply || 'Connected')})</span>`;
      } else {
        testStatus.innerHTML = `<span class="badge-neon err">✕ ${esc(res.error || 'Failed')}</span>`;
      }
    } catch (err) {
      testStatus.innerHTML = `<span class="badge-neon err">✕ ${esc(err.message)}</span>`;
    } finally {
      testBtn.disabled = false;
    }
  };

  // Save Model API
  back.querySelector('#ms-save-btn').onclick = async () => {
    const tokens = tokensArea.value.split(/[\r\n,]+/).map(s => s.trim()).filter(Boolean);
    try {
      await api.saveSettings({
        api_provider: provSel.value,
        modelscope_base_url: baseInput.value.trim(),
        llm_base_url: baseInput.value.trim(),
        modelscope_model: modelInput.value.trim(),
        llm_model: modelInput.value.trim(),
        modelscope_vision_model: visionInput.value.trim(),
        vision_model: visionInput.value.trim(),
        modelscope_tokens: tokens,
        llm_api_keys: tokens,
        thinking_mode: thinkingCheck.checked,
      });
      toast(`Saved ${provSel.value} (${modelInput.value.trim()})`, 'ok');
    } catch (err) {
      toast(err.message, 'error');
    }
  };

  // Workflows tab helpers
  function renderWorkflowList(data) {
    const listEl = back.querySelector('#wf-list');
    const items = data?.workflows || [];
    const slots = data?.slots || {};
    const boundFor = rel => Object.entries(slots).filter(([, p]) => p === rel).map(([s]) => s.toUpperCase());
    listEl.innerHTML = items.map(item => {
      const prof = item.profile || {};
      const bound = boundFor(item.path);
      const inputs = Object.keys(prof.inputs || {});
      const outputs = (prof.outputs?.all || []).map(o => `${o.class_type}(${o.kind})`);
      const suggestedSlot = ['t2v', 'i2v', 'r2v', 'fl2v', 'music'].includes(prof.detected_slot) ? prof.detected_slot : 't2v';
      return `<div class="model-row" style="gap:6px;">
        <div class="row" style="justify-content:space-between;flex-wrap:wrap;gap:6px;">
          <div><b>${esc(item.name)}</b> <span class="badge-neon">${esc(prof.engine_family || 'custom')}</span> <span class="badge-neon">${esc((prof.detected_slot || 'custom').toUpperCase())}</span></div>
          <div class="row" style="gap:6px;flex-wrap:wrap;">
            ${bound.map(b => `<span class="badge-neon ok">Active: ${b}</span>`).join('')}
            <select class="select wf-bind-slot" data-path="${esc(item.path)}" style="width:auto;padding:3px 8px;font-size:11.5px;">
              ${['t2v', 'i2v', 'r2v', 'fl2v', 'music'].map(s => `<option value="${s}" ${s === suggestedSlot ? 'selected' : ''}>${s.toUpperCase()}</option>`).join('')}
            </select>
            <button type="button" class="btn small wf-bind-btn" data-path="${esc(item.path)}">${esc(isZh ? '设为默认' : 'Bind')}</button>
          </div>
        </div>
        <div class="muted" style="font-size:11.5px;">Inputs: ${esc(inputs.join(', ') || 'none')} · Outputs: ${esc(outputs.join(', ') || 'none')}</div>
      </div>`;
    }).join('') || '<div class="muted">No workflows found in workflows/.</div>';

    listEl.querySelectorAll('.wf-bind-btn').forEach(btn => {
      btn.onclick = async () => {
        const path = btn.dataset.path;
        const sel = [...listEl.querySelectorAll('.wf-bind-slot')].find(el => el.dataset.path === path);
        const slot = sel?.value || 't2v';
        try {
          await api.bindWorkflow({ slot, path });
          toast(`${slot.toUpperCase()} -> ${path}`, 'ok');
          renderWorkflowList(await api.workflows());
        } catch (err) {
          toast(err.message, 'error');
        }
      };
    });
  }
  renderWorkflowList(wfRes);

  back.querySelector('#wf-save-url').onclick = async () => {
    const url = back.querySelector('#wf-comfy-url').value.trim();
    if (!url) return;
    await api.saveSettings({ comfyui_url: url });
    toast(`ComfyUI URL saved: ${url}`, 'ok');
  };

  async function previewWorkflowFile(file) {
    if (!file) return;
    try {
      const text = await file.text();
      const json = JSON.parse(text);
      const report = await api.inspectWorkflow({ name: file.name, workflow: json });
      pendingImport = { name: file.name, workflow: json, report };
      const previewEl = back.querySelector('#wf-preview');
      previewEl.hidden = false;
      const inputs = Object.entries(report.inputs || {});
      const outputs = report.outputs?.all || [];
      const warns = report.warnings || [];
      previewEl.innerHTML = `
        <div class="row" style="justify-content:space-between;flex-wrap:wrap;gap:8px;">
          <div><b>${esc(file.name)}</b> · <span class="badge-neon ${report.api_ready ? 'ok' : 'warn'}">${esc(report.format)}</span> <span class="badge-neon">${esc(report.engine_family)}</span></div>
          <span class="muted" style="font-size:11.5px;">${report.node_count || 0} nodes</span>
        </div>
        ${warns.length ? `<div class="stale-note">${warns.map(w => `<div>⚠️ ${esc(w)}</div>`).join('')}</div>` : ''}
        <div><b style="font-size:12px;">${esc(t('mw_wf_matched_inputs'))}</b>
          <table class="wf-table"><thead><tr><th>Slot</th><th>Node ID</th><th>Class Type</th><th>Field</th><th>Reason</th></tr></thead>
            <tbody>${inputs.map(([k, b]) => `<tr><td><b>${esc(k)}</b></td><td class="mono">${esc(b.node_id)}</td><td class="mono">${esc(b.class_type)}</td><td class="mono">${esc(b.field)}</td><td class="muted">${esc(b.reason)}</td></tr>`).join('') || '<tr><td colspan="5" class="muted">No standard inputs matched</td></tr>'}</tbody>
          </table>
        </div>
        <div class="row" style="gap:12px;flex-wrap:wrap;font-size:12px;">
          <span><b>${esc(t('mw_wf_matched_outputs'))}:</b> ${outputs.map(o => `${esc(o.class_type)} [${esc(o.node_id)}]`).join(', ') || 'None'}</span>
          <span><b>${esc(t('mw_wf_models_req'))}:</b> ${(report.required_models || []).map(m => esc(m.model_file)).join(', ') || 'None'}</span>
        </div>
        <div class="row" style="gap:10px;flex-wrap:wrap;align-items:center;">
          <label class="row" style="gap:6px;font-size:12px;"><span>${esc(t('mw_wf_slot'))}:</span>
            <select class="select" id="wf-target-slot" style="width:auto;">
              ${['t2v', 'i2v', 'r2v', 'fl2v', 'music', 'custom'].map(s => `<option value="${s}" ${s === report.detected_slot ? 'selected' : ''}>${s.toUpperCase()}</option>`).join('')}
            </select>
          </label>
          <label class="row" style="gap:6px;font-size:12px;cursor:pointer;">
            <input type="checkbox" id="wf-bind-slot" ${report.api_ready ? 'checked' : ''}>
            <span>${esc(t('mw_wf_bind_check'))}</span>
          </label>
          <span class="grow"></span>
          <button type="button" class="btn primary small" id="wf-confirm-import">${esc(t('mw_wf_import_btn'))}</button>
        </div>`;

      previewEl.querySelector('#wf-confirm-import').onclick = async () => {
        if (!pendingImport) return;
        try {
          const slot = previewEl.querySelector('#wf-target-slot').value;
          const bind_slot = previewEl.querySelector('#wf-bind-slot').checked;
          const res = await api.importWorkflow({
            name: pendingImport.name,
            workflow: pendingImport.workflow,
            inputs: pendingImport.report.inputs,
            slot,
            bind_slot,
          });
          toast(`Imported ${res.saved} (${slot.toUpperCase()})`, 'ok');
          renderWorkflowList(await api.workflows());
        } catch (err) {
          toast(err.message, 'error');
        }
      };
    } catch (err) {
      toast(`Workflow parse error: ${err.message}`, 'error');
    }
  }

  const dropzone = back.querySelector('#wf-dropzone');
  const fileInput = back.querySelector('#wf-file-input');
  dropzone.onclick = () => fileInput.click();
  fileInput.onchange = () => { if (fileInput.files?.[0]) previewWorkflowFile(fileInput.files[0]); };
  dropzone.ondragover = e => { e.preventDefault(); dropzone.classList.add('over'); };
  dropzone.ondragleave = () => dropzone.classList.remove('over');
  dropzone.ondrop = e => {
    e.preventDefault();
    dropzone.classList.remove('over');
    if (e.dataTransfer?.files?.[0]) previewWorkflowFile(e.dataTransfer.files[0]);
  };

  // Handle Generator Template roles
  back.querySelectorAll('[data-role]').forEach(select => select.onchange = async () => {
    const role = roles.find(item => item.id === select.dataset.role);
    try {
      roles = (await api.chooseDefaultTemplate(role.id, select.value || null)).roles;
      toast(`${role.label} -> ${select.value ? select.selectedOptions[0].textContent : 'Auto'}.`, 'ok');
    } catch (error) { toast(error.message, 'error'); select.value = role.value || ''; }
  });

  document.addEventListener('keydown', keys);
  document.getElementById('overlay-root').append(back);
  back.querySelector('[data-close]').focus();
}
