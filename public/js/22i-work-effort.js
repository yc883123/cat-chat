import { api, onProvidersChanged, state, toast } from './01-core.js';
import { REASONING_LABELS as labels, REASONING_DESCRIPTIONS as descriptions, renderReasoningStops } from './12a-reasoning-range.js';

const memory = new Map();
const bindings = new WeakMap();
let opened = null;
let installed = false;

function storageKey(scope, provider, model) {
  return `naibaWorkEffort:${JSON.stringify([scope, provider, model])}`;
}
function valid(value) {
  return Object.hasOwn(labels, value) ? value : 'auto';
}
export function workEffort(scope, provider, model) {
  if (!provider || !model) return 'auto';
  const key = storageKey(scope, provider, model);
  if (memory.has(key)) return memory.get(key);
  try { return valid(localStorage.getItem(key)); } catch { return 'auto'; }
}
function defaultLevel(provider, model) {
  const profiles = state.bootstrap?.model_profiles || state.bootstrap?.providers || [];
  const row = profiles.find(p => (p.model_key || `online:${p.id}`) === provider);
  const entry = row?.model_overrides?.[model];
  return valid(entry?.reasoning_effort || row?.reasoning_effort);
}
export function effortText(task) {
  const used = task?.used_reasoning_efforts;
  const levels = list => list.map(v => labels[v] || '未知').join(' → ');
  if (Array.isArray(used) && used.length) return `思考：${levels(used)}`;
  if (used && !Array.isArray(used)) {
    const entries = Object.entries(used).filter(([, list]) => Array.isArray(list) && list.length);
    if (entries.length) return '思考：' + entries.map(([key, list]) => {
      const who = key === 'supervisor' ? '监督员 ' : key.startsWith('worker:') ? `打标员 ${Number(key.split(':')[1]) + 1} ` : '';
      return who + levels(list);
    }).join('、');
  }
  const level = task?.input?.reasoning_effort || task?.reasoning_effort || task?.model?.reasoning_effort || task?.input?.config?.reasoning_effort;
  return labels[level] ? `设定思考：${labels[level]}` : '';
}

function close(restore = false) {
  if (!opened) return;
  const { button, menu } = opened;
  opened = null;
  button.setAttribute('aria-expanded', 'false');
  menu.remove();
  if (restore && button.isConnected) button.focus({ preventScroll: true });
}
function position() {
  if (!opened) return;
  const { button, menu, key, getKey } = opened;
  const rect = button.getBoundingClientRect();
  if (!rect.width || key !== getKey()) return close();
  const { width, height } = menu.getBoundingClientRect();
  const left = Math.max(10, Math.min(rect.right - width, innerWidth - width - 10));
  const y = rect.bottom + height + 16 < innerHeight ? rect.bottom + 6 : rect.top - height - 6;
  menu.style.left = `${left}px`;
  menu.style.top = `${Math.max(10, Math.min(y, innerHeight - height - 10))}px`;
}
export function refreshWorkEfforts() {
  document.querySelectorAll('[data-work-effort]').forEach(button => bindings.get(button)?.refresh());
  if (opened) position();
}
function installEvents() {
  if (installed) return;
  installed = true;
  document.addEventListener('pointerdown', e => {
    if (opened && !opened.menu.contains(e.target) && !opened.button.contains(e.target)) close();
  }, true);
  document.addEventListener('keydown', e => {
    if (opened && e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(true); }
  }, true);
  document.addEventListener('focusin', e => {
    if (opened && !opened.menu.contains(e.target) && !opened.button.contains(e.target)) close();
  });
  document.addEventListener('change', e => { if (e.target.tagName === 'SELECT') refreshWorkEfforts(); });
  const reset = () => { close(); refreshWorkEfforts(); };
  document.addEventListener('cat-chat:model-overrides-updated', reset);
  onProvidersChanged(reset);
  window.addEventListener('resize', position);
  window.addEventListener('scroll', position, true);
}

// Each menu is a fresh copy of the chat range, without its ids, state or event handlers.
async function show(binding) {
  const { button, getRef, getKey, read, save } = binding;
  if (opened?.button === button) return close(true);
  close();
  const { provider, model } = getRef();
  if (!provider || !model) return toast('请先选择供应商和模型');
  const menu = document.querySelector('#reasoningMenu').cloneNode(true);
  menu.removeAttribute('id');
  menu.querySelectorAll('[id]').forEach(node => node.removeAttribute('id'));
  menu.classList.add('work-effort-menu');
  menu.hidden = false;
  menu.setAttribute('popover', 'manual');
  const title = menu.querySelector('.reasoning-menu-head b');
  const note = menu.querySelector('.reasoning-unsupported');
  const modes = menu.querySelector('.reasoning-menu-modes');
  menu.querySelector('.reasoning-range-wrap').hidden = true;
  modes.hidden = note.hidden = true;
  title.textContent = '读取中…';
  const key = getKey();
  opened = { button, menu, key, getKey };
  button.setAttribute('aria-expanded', 'true');
  (button.closest('dialog[open]') || document.body).append(menu);
  menu.showPopover?.();
  position();
  try {
    const result = await api(`/api/reasoning-efforts?model_key=${encodeURIComponent(provider)}&model_name=${encodeURIComponent(model)}`);
    if (opened?.menu !== menu) return;
    if (!button.isConnected || getKey() !== key) return close();
    const options = result.options;
    const choice = read();
    const inherited = defaultLevel(provider, model);
    const steps = renderReasoningStops(menu, options, choice);
    note.hidden = options.includes(choice);
    modes.hidden = false;
    const range = menu.querySelector('input[type=range]');
    const update = value => {
      const actual = value === 'auto' ? inherited : value;
      const index = Math.max(0, steps.indexOf(actual));
      title.textContent = value === 'auto' ? `跟随模型 · ${labels[actual]}` : labels[value];
      range.value = String(index);
      range.setAttribute('aria-valuetext', title.textContent);
      menu.style.setProperty('--reasoning-progress', String(steps.length > 1 ? index / (steps.length - 1) : 0));
      menu.querySelector('.reasoning-range-description').textContent = descriptions[actual] || (value === 'auto' ? '按模型配置生成' : '不主动开启思考');
      menu.querySelectorAll('[data-reasoning-effort]').forEach(item => {
        item.setAttribute('aria-checked', String(item.dataset.reasoningEffort === value));
      });
    };
    const commit = value => {
      if (opened?.menu !== menu || !button.isConnected || key !== getKey()) return close();
      if (!options.includes(value)) return;
      save(value);
      close(true);
      refreshWorkEfforts();
    };
    menu.addEventListener('click', event => commit(event.target.closest('[data-reasoning-effort]')?.dataset.reasoningEffort));
    range.addEventListener('input', () => update(steps[Number(range.value)]));
    range.addEventListener('change', () => commit(steps[Number(range.value)]));
    modes.querySelector('[data-reasoning-effort=auto]').textContent = '跟随模型';
    update(choice);
    position();
    (menu.querySelector('[aria-checked=true]') || range).focus({ preventScroll: true });
  } catch (error) {
    if (opened?.menu === menu) { close(true); toast(`读取思考档位失败：${error.message}`); }
  }
}

// Static selects, cloned stage panels and dynamic worker rows share this binding.
export function bindWorkEffort(scope, providerSelect, modelSelect, opts = {}) {
  const anchor = opts.anchor || modelSelect?.closest('label') || modelSelect;
  if (!anchor) return;
  installEvents();
  const getRef = opts.getRef || (() => ({ provider: providerSelect.value, model: modelSelect.value }));
  const getKey = () => { const { provider, model } = getRef(); return storageKey(scope, provider, model); };
  const read = () => {
    const { provider, model } = getRef();
    return opts.read ? valid(opts.read()) : workEffort(scope, provider, model);
  };
  const save = choice => {
    if (opts.save) return opts.save(choice);
    memory.set(getKey(), choice);
    try { localStorage.setItem(getKey(), choice); } catch { toast('本次选择已生效，浏览器无法记住设置'); }
  };
  const button = document.createElement('button');
  button.type = 'button';
  button.dataset.workEffort = scope;
  button.className = 'control-button work-effort';
  button.setAttribute('aria-expanded', 'false');
  const refresh = () => {
    const { provider, model } = getRef();
    button.disabled = !provider || !model || Boolean(modelSelect?.disabled);
    const value = read();
    const level = value === 'auto' ? defaultLevel(provider, model) : value;
    const shown = `思考：${labels[level]}`;
    if (button.textContent !== shown) button.textContent = shown;
    button.dataset.choice = value;
    button.title = `${opts.label || ''}思考强度：${value === 'auto' ? '跟随模型 · ' : ''}${labels[level]}`;
    button.setAttribute('aria-label', button.title);
  };
  const binding = { button, getRef, getKey, read, save, refresh };
  bindings.set(button, binding);
  button.addEventListener('click', () => void show(binding));
  anchor.after(button);
  if (modelSelect && opts.observe !== false) {
    const observer = new MutationObserver(() => { refresh(); position(); });
    for (const el of [providerSelect, modelSelect]) observer.observe(el, { childList: true, attributes: true, attributeFilter: ['disabled'] });
  }
  refresh();
  return binding;
}
