// Shared model selection: persisted per device and reused by home and chat.

import { api } from './api.js';
import { esc, icon, openSheet, toast } from './ui.js';

const MODEL_KEY = 'podex.model.v1';
const LEGACY_MODEL_KEY = 'pocketdex.model.v1';
try {
  if (!localStorage.getItem(MODEL_KEY) && localStorage.getItem(LEGACY_MODEL_KEY)) {
    localStorage.setItem(MODEL_KEY, localStorage.getItem(LEGACY_MODEL_KEY));
  }
} catch { /* private mode */ }
export const EFFORT_LABELS = {
  minimal: '最低', low: '低', medium: '中', high: '高', xhigh: '很高', max: '最高', ultra: '超高',
};

let modelsCache = null;
let modelsPending = null;

export function effortLabel(effort) {
  return EFFORT_LABELS[effort] || effort || '';
}

function cleanChoice(raw) {
  if (!raw || typeof raw !== 'object' || typeof raw.id !== 'string' || !raw.id.trim()) return null;
  return {
    id: raw.id.trim().slice(0, 100),
    displayName: String(raw.displayName || raw.id).slice(0, 120),
    effort: typeof raw.effort === 'string' ? raw.effort.slice(0, 24) : '',
  };
}

export function getModelChoice() {
  try {
    return cleanChoice(JSON.parse(localStorage.getItem(MODEL_KEY) || 'null'));
  } catch {
    return null;
  }
}

export function saveModelChoice(choice) {
  const cleaned = cleanChoice(choice);
  try {
    if (cleaned) localStorage.setItem(MODEL_KEY, JSON.stringify(cleaned));
    else localStorage.removeItem(MODEL_KEY);
  } catch { /* private mode or storage full */ }
  try {
    window.dispatchEvent(new CustomEvent('podex:model-changed', { detail: cleaned }));
  } catch { /* ignore */ }
  return cleaned;
}

export function modelChoiceText(choice) {
  if (!choice) return '';
  const effort = effortLabel(choice.effort);
  return `${choice.displayName || choice.id}${effort ? ` · ${effort}` : ''}`;
}

export async function fetchModels(force = false) {
  if (!force && modelsCache) return modelsCache;
  if (!force && modelsPending) return modelsPending;
  const pending = api.models(force).then((res) => {
    modelsCache = res;
    return res;
  }).finally(() => {
    if (modelsPending === pending) modelsPending = null;
  });
  modelsPending = pending;
  return pending;
}

export function defaultModelInfo() {
  if (!modelsCache || !Array.isArray(modelsCache.models) || !modelsCache.models.length) return null;
  const model = modelsCache.models.find((item) => item.id === modelsCache.default) || modelsCache.models[0];
  return {
    id: model.id,
    displayName: model.displayName || model.id,
    effort: model.defaultReasoningEffort || '',
    isDefault: true,
  };
}

export function currentModelView(choice = getModelChoice()) {
  if (choice) {
    return {
      title: choice.displayName || choice.id,
      detail: choice.effort ? `推理强度：${effortLabel(choice.effort)}` : '自定义模型',
      text: modelChoiceText(choice),
      isDefault: false,
    };
  }
  const def = defaultModelInfo();
  if (def) {
    return {
      title: def.displayName,
      detail: 'Codex 默认模型',
      text: `${def.displayName} · 默认`,
      isDefault: true,
    };
  }
  return {
    title: '默认模型',
    detail: '点按选择模型与推理强度',
    text: '默认模型',
    isDefault: true,
  };
}

export function openModelPicker({ title = '切换模型', onSelect = null } = {}) {
  let data = null;
  let errorText = '';
  let loading = true;
  let closed = false;
  const initial = getModelChoice();
  let draft = initial ? { ...initial } : null;
  const body = document.createElement('div');
  body.className = 'model-picker';
  const sheet = openSheet({ title, body, onClose: () => { closed = true; } });
  const findModel = (id) => (data && Array.isArray(data.models) ? data.models.find((model) => model.id === id) : null);

  const render = () => {
    if (closed) return;
    if (loading) {
      body.innerHTML = '<div class="menu-hint"><span class="spinner"></span>正在读取模型列表…</div>';
      return;
    }
    if (errorText) {
      body.innerHTML = `<div class="menu-hint menu-error">${esc(errorText)}</div><div class="sheet-actions"><button type="button" class="btn btn-primary" data-act="retry">重试</button></div>`;
      return;
    }
    if (!data || !Array.isArray(data.models) || !data.models.length) {
      body.innerHTML = '<div class="menu-hint">没有可用的模型</div>';
      return;
    }
    if (!draft) {
      const def = findModel(data.default) || data.models[0];
      draft = { id: def.id, displayName: def.displayName || def.id, effort: def.defaultReasoningEffort || 'medium' };
    }
    const current = findModel(draft.id) || data.models[0];
    if (draft.id !== current.id) draft.id = current.id;
    draft.displayName = current.displayName || current.id;
    const efforts = Array.isArray(current.reasoningEfforts) ? current.reasoningEfforts : [];
    if (efforts.length && !efforts.some((option) => option.effort === draft.effort)) {
      draft.effort = current.defaultReasoningEffort || efforts[0].effort;
    }
    if (!draft.effort) draft.effort = current.defaultReasoningEffort || (efforts[0] && efforts[0].effort) || '';
    body.innerHTML = `
      <div class="model-list">${data.models.map((model) => `
        <button type="button" class="model-item${model.id === draft.id ? ' selected' : ''}" data-model="${esc(model.id)}">
          <span class="model-main">
            <span class="model-name">${esc(model.displayName || model.id)}${model.isDefault ? '<span class="model-default-tag">默认</span>' : ''}</span>
            ${model.description ? `<span class="model-desc">${esc(model.description)}</span>` : ''}
          </span>
          ${model.id === draft.id ? `<span class="model-check">${icon('check', 16)}</span>` : ''}
        </button>`).join('')}</div>
      <div class="model-effort-head">推理强度</div>
      <div class="effort-list">${efforts.map((option) => `
        <button type="button" class="effort-chip${option.effort === draft.effort ? ' selected' : ''}" data-effort="${esc(option.effort)}" title="${esc(option.description || '')}">
          ${esc(EFFORT_LABELS[option.effort] || option.effort)}<span>${esc(option.effort)}</span>
        </button>`).join('')}</div>
      <div class="model-note">选择后用于后续发送的消息</div>
      <div class="model-actions">
        <button type="button" class="btn btn-ghost" data-act="reset">恢复默认</button>
        <button type="button" class="btn btn-primary" data-act="apply">使用此模型</button>
      </div>`;
  };

  const load = (force = false) => {
    loading = true;
    errorText = '';
    render();
    fetchModels(force).then((res) => {
      if (closed) return;
      data = res;
      loading = false;
      render();
    }).catch((error) => {
      if (closed) return;
      loading = false;
      errorText = (error && error.message) || '模型列表加载失败';
      render();
    });
  };

  body.addEventListener('click', (event) => {
    const modelBtn = event.target.closest('[data-model]');
    if (modelBtn) {
      const model = findModel(modelBtn.dataset.model);
      if (model) {
        draft = { id: model.id, displayName: model.displayName || model.id, effort: model.defaultReasoningEffort || 'medium' };
        render();
      }
      return;
    }
    const effortBtn = event.target.closest('[data-effort]');
    if (effortBtn && draft) {
      draft.effort = effortBtn.dataset.effort;
      render();
      return;
    }
    const actBtn = event.target.closest('[data-act]');
    if (!actBtn) return;
    const act = actBtn.dataset.act;
    if (act === 'retry') {
      load(true);
    } else if (act === 'reset') {
      saveModelChoice(null);
      if (onSelect) onSelect(null);
      sheet.close();
      toast('已恢复默认模型', 'success');
    } else if (act === 'apply' && draft) {
      const choice = saveModelChoice({
        id: draft.id,
        displayName: draft.displayName || draft.id,
        effort: draft.effort || '',
      });
      if (onSelect) onSelect(choice);
      sheet.close();
      toast(`已切换模型：${modelChoiceText(choice)}`, 'success');
    }
  });

  load(false);
}
