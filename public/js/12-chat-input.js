// ============================================================
// 12-chat-input.js —— 拆分自 public/app.js 第 5238-6068 行（阶段 5.1 按域拆分，跨文件引用零改动）
// ============================================================

import { $, $$, api, escapeHtml, state, toast } from "./01-core.js";
import { markdown } from "./02-markdown.js";
import { setContextUsage, toolMediaMarkup, updateContextComposerLock, updateContextUsage, usageMarkup } from "./03-media.js";
import { fillContextResetSeed, getStreamingProseSegment, messageElement, moveBottomProseInline, refreshFirstTurnCard, replaceWithMessage, scheduleStreamingMarkdown, scrollToBottom } from "./04-messages.js";
import { loadTasks, renderPermissionModeSwitch } from "./06-tasks-plans.js";
import { effectiveModelReasoningEffort, selectedProvider, updateUnloadModelButton } from "./07-models-agents.js";
import { conversationOpenGeneration, isConversationOpenCurrent, createConversation, openConversation, renderSidebar } from "./08-conversations.js";
import { uploadFiles, renderPendingFiles } from "./10-upload.js";
import { SKILL_INSTALL_PRESET, clearElapsedStatus, clearRunReconnectTimers, clearVisionProgress, collapseToolReasoningBlock, createStreamingReasoningBlock, detachRunConnection, sendChatMessage, setConnectionState, settleReconnectStatus, showCompactionStatus, showElapsedStatus, stopRunWatchdog } from "./11-run-stream.js";
import { insertTextAtCursor, renderInputMirror, resizeTextarea, updateSkillPopup } from "./13-skill-refs.js";
import { normalizeChoiceGroups } from "./17-choice-groups.js";
import { freezeQueuedInterjections, handleInterjectionConsumedEvent, handleUserGuidanceEvent, queuedInterjectionStats } from "./18-interjections.js";
import { SKILL_SCRIPT_RULES } from "./skill-script-rules.js";
import { changeGoal, goalBlocksChat, goalInputGoal, goalInputLocked } from "./31-goals.js";
export async function startSkillInstall() {
  if (state.chatRunId || state.abortController) {
    toast('请先等待当前任务结束或停止后再安装 Skill');
    return;
  }
  if (!state.conversationId && !await createConversation()) return;
  const cid = state.conversationId;
  try {
    const result = await api(`/api/conversations/${cid}/tools`, {
      method: 'POST',
      body: { tools: ['install_skill', 'unpack_skill_archive', 'read_file', 'edit_file', 'write_file'] },
    });
    toast(`已启用 Skill 安装工具${result.added?.length ? `（新增 ${result.added.length} 个）` : ''}`);
  } catch (error) {
    toast(`启用安装工具失败：${error.message}`);
    return;
  }
  sendMessage(SKILL_INSTALL_PRESET);
}

// ---- 自定义指令（开始新对话页的卡片）：内置预设与用户条目同在 config.starter_prompts，
// 因此两者都可编辑、可删除；删除内置预设后可用「恢复默认预设」补回。 ----
// 图标名 → SVG 内容（内置预设的 icon 字段随条目存在用户 config 里）。
const STARTER_ICONS = {
  list: '<path d="M4 6h16M4 12h16M4 18h10"></path>',
  sparkle: '<circle cx="12" cy="12" r="3"></circle><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1"></path>',
  link: '<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"></path><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"></path>',
  wrench: '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18v3h3l6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-2.4 2.6-2.6Z"></path>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z"></path>',
  clock: '<circle cx="12" cy="12" r="9"></circle><path d="M12 7v5l3 3"></path>',
  plus: '<path d="M12 5v14M5 12h14"></path>',
};
const STARTER_DEFAULT_DESC = '自定义指令';

function starterIconSvg(name) {
  const inner = STARTER_ICONS[String(name || '')] || STARTER_ICONS.plus;
  return `<svg viewBox="0 0 24 24" aria-hidden="true">${inner}</svg>`;
}

export async function loadStarterPrompts() {
  try {
    const r = await api('/api/starter-prompts');
    state.customPrompts = Array.isArray(r.prompts) ? r.prompts : [];
    state.missingStarterPresets = Number(r.missing_presets || 0);
    renderStarterPrompts();
  } catch (error) {
    state.customPrompts = [];
    state.missingStarterPresets = 0;
  }
}

export async function restoreStarterPresets() {
  try {
    const r = await api('/api/starter-prompts/restore', { method: 'POST', body: {} });
    state.customPrompts = Array.isArray(r.prompts) ? r.prompts : [];
    state.missingStarterPresets = 0;
    renderStarterPrompts();
    toast('已恢复默认预设');
  } catch (error) {
    toast(`恢复默认预设失败：${error.message}`);
  }
}

export function renderStarterPrompts() {
  const grid = document.querySelector('.starter-grid');
  const addBtn = $('#starterAddBtn');
  if (!grid || !addBtn) return;
  grid.querySelectorAll('.custom-starter').forEach((el) => el.remove());
  // 卡片插在静态动作按钮（安装/编辑 Skill）之前，保持"预设 → 动作 → 自定义指令"的原顺序。
  const anchor = grid.querySelector('.starter-action') || addBtn;
  state.customPrompts.forEach((p, i) => {
    if (!p || !p.text) return;
    const wrap = document.createElement('div');
    wrap.className = 'custom-starter';
    const main = document.createElement('button');
    main.type = 'button';
    main.title = `点击复用：${p.title || '自定义指令'}`;
    main.innerHTML = `<span class="starter-icon">${starterIconSvg(p.icon)}</span><span class="starter-title">${escapeHtml(p.title || '自定义指令')}</span><span class="starter-desc">${escapeHtml(p.desc || STARTER_DEFAULT_DESC)}</span>`;
    main.addEventListener('click', () => sendMessage(p.text));
    const edit = document.createElement('button');
    edit.type = 'button';
    edit.className = 'starter-edit';
    edit.title = '编辑此指令';
    edit.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4L19.5 8.5a2.12 2.12 0 0 0-3-3L5 17l-1 4Z"></path><path d="M13.5 6.5l3 3"></path></svg>';
    edit.addEventListener('click', (e) => { e.stopPropagation(); openStarterPromptDialog(i, 'starter'); });
    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'starter-del';
    del.title = '删除此指令';
    del.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"></path></svg>';
    del.addEventListener('click', (e) => { e.stopPropagation(); removeStarterPrompt(i); });
    wrap.appendChild(main);
    wrap.appendChild(edit);
    wrap.appendChild(del);
    grid.insertBefore(wrap, anchor);
  });
  const restoreBtn = $('#starterRestoreBtn');
  if (restoreBtn) restoreBtn.hidden = !(state.missingStarterPresets > 0);
}

export function openStarterPromptDialog(index = -1, target = 'starter') {
  const quick = target === 'quick';
  state.editingPromptTarget = quick ? 'quick' : 'starter';
  state.editingStarterPrompt = index;
  const list = quick ? quickPanelState.items : state.customPrompts;
  // 按原始序号查找（快捷消息列表按权重排序后，数组下标不等于 index）。
  const p = (index >= 0
    ? list.find((item) => Number(item?.index ?? list.indexOf(item)) === Number(index))
    : null) || {};
  const heading = $('#starterPromptHeading');
  const hint = $('#starterPromptHint');
  const titleField = $('#starterPromptTitleField');
  const textLabel = $('#starterPromptTextLabel');
  if (heading) heading.textContent = index >= 0
    ? (quick ? '编辑快捷消息' : '编辑自定义指令')
    : (quick ? '添加快捷消息' : '添加自定义指令');
  if (hint) hint.textContent = quick
    ? '保存后可在会话输入区「快捷消息」面板中点击插入'
    : '保存后可在「开始新对话」页快速复用';
  // 快捷消息只有正文，不设标题。
  if (titleField) titleField.hidden = quick;
  if (textLabel) textLabel.textContent = quick ? '正文' : '指令内容';
  $('#starterPromptTitle').value = quick ? '' : (p.title || '');
  $('#starterPromptText').value = p.text || '';
  $('#starterPromptDialog').showModal();
  (quick ? $('#starterPromptText') : $('#starterPromptTitle')).focus();
}

export async function saveStarterPrompt() {
  const title = $('#starterPromptTitle').value;
  const text = $('#starterPromptText').value;
  if (!text.trim()) { toast('内容不能为空'); return; }
  const editing = state.editingStarterPrompt;
  const quick = state.editingPromptTarget === 'quick';
  const base = quick ? '/api/quick-messages' : '/api/starter-prompts';
  try {
    const url = editing >= 0 ? `${base}/${editing}` : base;
    const body = quick ? { text } : { title, text };
    const r = await api(url, { method: 'POST', body });
    if (quick) {
      quickPanelState.items = r.messages || [];
      state.editingStarterPrompt = -1;
      renderQuickMessages();
    } else {
      state.customPrompts = r.prompts || [];
      state.missingStarterPresets = Number(r.missing_presets || 0);
      state.editingStarterPrompt = -1;
      renderStarterPrompts();
    }
    $('#starterPromptDialog').close();
    toast(quick
      ? (editing >= 0 ? '已更新快捷消息' : '已添加快捷消息')
      : (editing >= 0 ? '已更新自定义指令' : '已保存自定义指令'));
  } catch (error) {
    toast(`保存失败：${error.message}`);
  }
}

export async function removeStarterPrompt(index) {
  try {
    const r = await api(`/api/starter-prompts/${index}`, { method: 'DELETE' });
    state.customPrompts = r.prompts || [];
    state.missingStarterPresets = Number(r.missing_presets || 0);
    renderStarterPrompts();
    toast('已删除自定义指令');
  } catch (error) {
    toast(`删除失败：${error.message}`);
  }
}

// ---- 快捷消息面板（独立列表：不复用「开始新对话」页的自定义指令）----
// 排序由后端 GET /api/quick-messages?sort=usage 给出：min(次数,50)×2 + 新鲜度加分，
// 并列取新增时间倒序——新条目有曝光窗口，高频条目稳定靠前。
export const quickPanelState = { open: false, items: [], loading: false };

const QUICK_EDIT_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4L19.5 8.5a2.12 2.12 0 0 0-3-3L5 17l-1 4Z"></path><path d="M13.5 6.5l3 3"></path></svg>';
const QUICK_DELETE_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"></path></svg>';

function renderQuickMessages() {
  const list = $('#quickMessageList');
  if (!list) return;
  if (quickPanelState.loading) {
    // 每次打开都重新取：先占位，避免闪出上一轮的旧顺序。
    list.innerHTML = '<div class="quick-msg-empty">正在读取快捷消息…</div>';
    return;
  }
  if (!quickPanelState.items.length) {
    list.innerHTML = '<div class="quick-msg-empty">还没有快捷消息，点右上角「＋ 新建」添加</div>';
    return;
  }
  list.innerHTML = quickPanelState.items.map((item) => {
    // 快捷消息只有正文：首行作标题行、其余行折叠成一行预览（都截断）。
    const lines = String(item.text || '').split('\n').map((line) => line.trim()).filter(Boolean);
    const headline = (lines[0] || '').slice(0, 60);
    const preview = lines.slice(1).join(' ').slice(0, 80);
    return `<div class="quick-msg-item" role="menuitem" tabindex="-1" data-quick-index="${item.index}" title="点击插入到输入框">
      <div class="quick-msg-main">
        <span class="quick-msg-title"><b>${escapeHtml(headline)}</b>${item.preset_id ? '<em class="quick-msg-tag" title="内置预设：可编辑、可删除，改动与删除都不会被版本更新覆盖">默认</em>' : ''}</span>
        ${preview ? `<small>${escapeHtml(preview)}</small>` : ''}
      </div>
      <button type="button" class="quick-msg-action" data-quick-edit="${item.index}" title="编辑" aria-label="编辑">${QUICK_EDIT_SVG}</button>
      <button type="button" class="quick-msg-action" data-quick-delete="${item.index}" title="删除" aria-label="删除">${QUICK_DELETE_SVG}</button>
    </div>`;
  }).join('');
}

async function loadQuickMessages() {
  quickPanelState.loading = true;
  renderQuickMessages();
  try {
    const result = await api('/api/quick-messages?sort=usage');
    quickPanelState.items = Array.isArray(result.messages) ? result.messages : [];
  } catch (error) {
    quickPanelState.items = [];
    toast(`读取快捷消息失败：${error.message}`);
  } finally {
    quickPanelState.loading = false;
  }
}

export async function removeQuickMessage(index) {
  try {
    const result = await api(`/api/quick-messages/${index}`, { method: 'DELETE' });
    quickPanelState.items = result.messages || [];
    renderQuickMessages();
    toast('已删除快捷消息');
  } catch (error) {
    toast(`删除失败：${error.message}`);
  }
}

export function closeQuickMessagePanel() {
  quickPanelState.open = false;
  quickPanelState.loading = false;
  const panel = $('#quickMessagePanel');
  const button = $('#quickMessageButton');
  if (panel) panel.hidden = true;
  button?.setAttribute('aria-expanded', 'false');
}

// 面板固定定位：右对齐按钮、优先向上展开，贴边时夹在视口内（不依赖 composer 的 overflow）。
// 定位前必须先挂到 body：它原来在 .composer-wrap 里，而那个容器是 z-index:2 的层叠上下文，
// 面板自己的 z-index:40 只在这个上下文内部有效 —— 对外整体仍低于侧栏（z-index:20）和
// 输入框磨砂层，窄窗口下按钮靠左时面板一半被侧栏/输入框盖住（2026-11-27 报障）。
// 与 @ / Skill 弹层同一套路；左侧下限取对话列左缘，不横跨到侧栏上。
export function positionQuickMessagePanel() {
  const panel = $('#quickMessagePanel');
  const button = $('#quickMessageButton');
  if (!panel || !button || panel.hidden) return;
  if (panel.parentElement !== document.body) document.body.appendChild(panel);
  const rect = button.getBoundingClientRect();
  const width = panel.offsetWidth;
  const height = panel.offsetHeight;
  const margin = 8;
  let top = rect.top - height - 6;
  if (top < margin) top = Math.min(rect.bottom + 6, window.innerHeight - height - margin);
  const columnLeft = document.querySelector('.messages')?.getBoundingClientRect().left ?? margin;
  const minLeft = Math.max(margin, Math.round(columnLeft));
  const rightBound = Math.max(minLeft, window.innerWidth - width - margin);
  const left = Math.max(minLeft, Math.min(rect.right - width, rightBound));
  panel.style.top = `${Math.max(margin, top)}px`;
  panel.style.left = `${left}px`;
}

export async function toggleQuickMessagePanel() {
  if (quickPanelState.open) {
    closeQuickMessagePanel();
    return;
  }
  quickPanelState.open = true;
  const panel = $('#quickMessagePanel');
  const button = $('#quickMessageButton');
  if (panel) panel.hidden = false;
  button?.setAttribute('aria-expanded', 'true');
  // 每次打开都重新取：排序随使用次数与新增时间变化。
  await loadQuickMessages();
  if (!quickPanelState.open) return;
  renderQuickMessages();
  positionQuickMessagePanel();
}

// 点击插入到输入框（不自动发送），并记一次使用（失败只记日志，不阻断插入）。
export function insertQuickMessage(index) {
  const entry = quickPanelState.items.find((item) => Number(item.index) === Number(index));
  if (!entry) return;
  insertTextAtCursor(entry.text);
  closeQuickMessagePanel();
  $('#messageInput')?.focus();
  api(`/api/quick-messages/${entry.index}/use`, { method: 'POST', body: {} }).catch((error) => {
    console.debug('[naiba] 记录快捷消息使用失败:', error.message);
  });
}

export function handleQuickMessagePanelClick(event) {
  const editButton = event.target.closest('[data-quick-edit]');
  if (editButton) {
    event.stopPropagation();
    openStarterPromptDialog(Number(editButton.dataset.quickEdit), 'quick');
    return;
  }
  const deleteButton = event.target.closest('[data-quick-delete]');
  if (deleteButton) {
    event.stopPropagation();
    removeQuickMessage(Number(deleteButton.dataset.quickDelete));
    return;
  }
  if (event.target.closest('#quickMessageAdd')) {
    event.stopPropagation();
    openStarterPromptDialog(-1, 'quick');
    return;
  }
  const item = event.target.closest('[data-quick-index]');
  if (!item) return;
  insertQuickMessage(Number(item.dataset.quickIndex));
}

export const SKILL_EDIT_PRESET =
  '用户希望编辑本应用内一个已安装的 Skill。本会话已为你启用 inspect_installed_skill（以及读取/编辑/写入文件）工具。'
  + '请按以下流程执行，并【先等待用户指定要编辑哪个 Skill】：\n'
  + '1. 等待用户给出目标 Skill（支持名称或 id）。\n'
  + '2. 调用 inspect_installed_skill{skill: <名称或id>} 拿到该 Skill 的 path（SKILL.md）与 root（所在目录）。\n'
  + '3. 用 read_file 读取 SKILL.md 及其相关脚本/资源，向用户概述当前内容。\n'
  + '4. 按用户要求，用 edit_file/write_file 修改 SKILL.md、描述、脚本等；修改前可先与用户确认改动点，改完说明改了什么。\n'
  + '5. 若涉及附带脚本：按下面的脚本规范整理——脚本统一放到该 Skill 目录的 scripts/ 子目录，读写文件显式 UTF-8；'
  + '发现旧脚本裸用 open()（冻结版下会按 GBK 读写、中文乱码）时，顺手改成 encoding="utf-8" 并告知用户。\n'
  + '6. 提醒用户：改动会持久化到该 Skill 文件；切换/重开会话或重新引用（/技能名）后生效。\n'
  + '7. 若用户给的 Skill 不存在（inspect_installed_skill 返回未找到），向用户说明可用的 Skill，不要凭空编造。\n\n'
  + SKILL_SCRIPT_RULES;

export async function startSkillEdit(skill = null) {
  if (state.chatRunId || state.abortController) {
    toast('请先等待当前任务结束或停止后再编辑 Skill');
    return;
  }
  if (!state.conversationId && !await createConversation()) return;
  const cid = state.conversationId;
  try {
    const result = await api(`/api/conversations/${cid}/tools`, {
      method: 'POST',
      body: { tools: ['inspect_installed_skill', 'read_file', 'edit_file', 'write_file'] },
    });
    toast(`已启用编辑 Skill 工具${result.added?.length ? `（新增 ${result.added.length} 个）` : ''}`);
  } catch (error) {
    toast(`启用编辑工具失败：${error.message}`);
    return;
  }
  // 从管理页详情卡进入时可带目标 Skill：预填一条指向该 Skill 的编辑指令。
  const target = skill && (skill.ref || skill.name)
    ? `请编辑 Skill「/${skill.ref || skill.name}」（目录：${skill.root || skill.path || ''}）。`
    : '';
  sendMessage(target ? `${target}\n${SKILL_EDIT_PRESET}` : SKILL_EDIT_PRESET);
}

export async function sendMessage(textOverride = '', options = {}) {
  await sendChatMessage(textOverride, options);
}

// 思考强度等级的中文名（按钮下方标签 + 菜单高亮共用同一份，避免两处各写一套）。
export const REASONING_LABELS = {
  auto: '自动',
  off: '关闭',
  low: '低',
  medium: '中',
  high: '高',
  xhigh: '极高',
  max: '最高',
};

const REASONING_DESCRIPTIONS = {
  low: '轻量推理，优先响应速度',
  medium: '兼顾响应速度与思考深度',
  high: '复杂问题深度思考',
  xhigh: '投入更多思考处理复杂问题',
  max: '使用模型支持的最高思考强度',
};
let reasoningOptions = ['auto', 'off', 'low', 'medium', 'high'];
let reasoningOptionsKey = '';
let reasoningOptionsGeneration = 0;
let reasoningOptionsFailedKey = '';

function renderReasoningMenu() {
  const menu = $('#reasoningMenu');
  const labels = $('#reasoningRangeLabels');
  const dots = $('#reasoningRangeDots');
  const rangeWrap = $('#reasoningRangeWrap');
  if (!menu || !labels || !dots || !rangeWrap) return;
  const efforts = reasoningOptions.filter((effort) => ['low', 'medium', 'high', 'xhigh', 'max'].includes(effort));
  rangeWrap.hidden = !efforts.length;
  labels.replaceChildren(...efforts.map((effort, index) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.reasoningEffort = effort;
    button.setAttribute('role', 'radio');
    button.setAttribute('aria-checked', String(state.reasoningEffort === effort));
    button.textContent = REASONING_LABELS[effort];
    button.setAttribute('aria-label', `思考强度：${REASONING_LABELS[effort]}`);
    button.dataset.reasoningIndex = String(index);
    return button;
  }));
  dots.replaceChildren(...efforts.map(() => {
    const dot = document.createElement('span');
    dot.className = 'reasoning-range-dot';
    return dot;
  }));
  const range = $('#reasoningRange');
  if (range) range.max = String(Math.max(0, efforts.length - 1));
  updateDeepReasoningButton();
}

async function refreshReasoningOptions(provider, modelName, { force = false } = {}) {
  const modelKey = String(provider?.model_key || '');
  const model = String(modelName || '');
  const key = `${modelKey}\u0000${model}`;
  if (!force && (!modelKey || (key === reasoningOptionsKey && reasoningOptionsFailedKey !== key))) return;
  const generation = ++reasoningOptionsGeneration;
  reasoningOptionsKey = key;
  reasoningOptionsFailedKey = '';
  reasoningOptions = ['auto', 'off', 'low', 'medium', 'high'];
  renderReasoningMenu();
  try {
    const result = await api(`/api/reasoning-efforts?model_key=${encodeURIComponent(modelKey)}&model_name=${encodeURIComponent(model)}`);
    if (generation !== reasoningOptionsGeneration || key !== reasoningOptionsKey
      || selectedProvider()?.model_key !== modelKey
      || ($('#composerModelSelect')?.value || '') !== model) return;
    reasoningOptions = Array.isArray(result.options) ? result.options : ['auto', 'off', 'low', 'medium', 'high'];
    reasoningOptionsFailedKey = '';
    renderReasoningMenu();
  } catch (_error) {
    if (generation !== reasoningOptionsGeneration) return;
    reasoningOptionsFailedKey = key;
    reasoningOptions = ['auto', 'off', 'low', 'medium', 'high'];
    renderReasoningMenu();
  }
}

export function updateDeepReasoningButton() {
  const btn = $('#deepReasoningButton');
  if (!btn) return;
  const disabled = Boolean(state.chatRunId || state.abortController);
  btn.disabled = disabled;
  const effort = state.reasoningEffort || (state.deepReasoningEnabled ? 'medium' : 'auto');
  const auto = effort === 'auto';
  const inherited = auto ? effectiveModelReasoningEffort(selectedProvider(), $('#composerModelSelect')?.value || '') : effort;
  const effectiveEffort = auto ? inherited : effort;
  const active = effectiveEffort !== 'off';
  const label = REASONING_LABELS[effort] || REASONING_LABELS.auto;
  const inheritedLabel = REASONING_LABELS[inherited] || REASONING_LABELS.auto;
  btn.classList.toggle('active', active);
  btn.dataset.reasoningEffort = effort;
  btn.setAttribute('aria-pressed', String(active));
  btn.title = auto
    ? (inherited !== 'auto' ? `思考强度：跟随模型配置（${inheritedLabel}）` : '思考强度：跟随 API（自动）')
    : `思考强度：${label}`;
  const shownLabel = auto && inherited !== 'auto' ? inheritedLabel : label;
  const valueEl = $('#reasoningValue');
  const labelEl = $('#reasoningLabel');
  if (valueEl) {
    valueEl.textContent = shownLabel;
  } else if (labelEl) {
    labelEl.textContent = `思考 ${shownLabel}`;
  }
  const menu = $('#reasoningMenu');
  if (menu) {
    const rangeEfforts = reasoningOptions.filter((key) => ['low', 'medium', 'high', 'xhigh', 'max'].includes(key));
    const current = $('#reasoningMenuCurrent');
    if (current) current.textContent = REASONING_LABELS[effort] || REASONING_LABELS.auto;
    const unsupported = $('#reasoningUnsupported');
    if (unsupported) unsupported.hidden = reasoningOptions.includes(effort);
    const index = rangeEfforts.indexOf(effort);
    const range = $('#reasoningRange');
    if (range) {
      range.max = String(Math.max(0, rangeEfforts.length - 1));
      range.value = String(Math.max(0, index));
      range.setAttribute('aria-valuetext', REASONING_LABELS[rangeEfforts[index]] || '');
      range.disabled = !rangeEfforts.length || Boolean(state.chatRunId || state.abortController);
    }
    const progress = rangeEfforts.length > 1 && index >= 0 ? index / (rangeEfforts.length - 1) : 0;
    menu.style.setProperty('--reasoning-progress', String(progress));
    const description = $('#reasoningRangeDescription');
    if (description) description.textContent = REASONING_DESCRIPTIONS[effort] || '';
    document.querySelectorAll('#reasoningMenu [data-reasoning-effort]').forEach((item) => {
      const isCurrent = item.dataset.reasoningEffort === effort;
      item.setAttribute('aria-checked', String(isCurrent));
      if (item.dataset.reasoningIndex !== undefined) item.setAttribute('aria-pressed', String(isCurrent));
    });
  }
  refreshReasoningOptions(selectedProvider(), $('#composerModelSelect')?.value || '');
}

export async function refreshCurrentReasoningOptions({ force = false } = {}) {
  await refreshReasoningOptions(selectedProvider(), $('#composerModelSelect')?.value || '', { force });
}

// 点击思考按钮只做一件事：弹开/收起强度列表（不再顺带切换等级——用户实测反馈）。
export function toggleDeepReasoning() {
  if (state.chatRunId || state.abortController) return;
  const menu = $('#reasoningMenu');
  if (!menu) return;
  if (!menu.hidden) {
    closeReasoningMenu({ restoreFocus: true });
    return;
  }
  // 弹层挂到 body 并 fixed 定位：避免被 .composer-wrap 的 overflow 裁剪（教训 §九.27）。
  if (menu.parentElement !== document.body) document.body.appendChild(menu);
  menu.hidden = false;
  $('#deepReasoningButton')?.setAttribute('aria-expanded', 'true');
  document.dispatchEvent(new CustomEvent('naiba:close-chat-status'));
  updateDeepReasoningButton();
  positionReasoningMenu();
  renderReasoningMenu();
  const items = [...menu.querySelectorAll('[role="radio"]')];
  (items.find(item => item.getAttribute('aria-checked') === 'true') || $('#reasoningRange') || items[0])?.focus();
}

export function handleReasoningMenuKey(event) {
  const menu = $('#reasoningMenu');
  if (!menu || menu.hidden) return;
  if (event.key === 'Tab') {
    closeReasoningMenu({ restoreFocus: true });
    return;
  }
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    closeReasoningMenu({ restoreFocus: true });
    return;
  }
  if (!['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
  const items = [...menu.querySelectorAll('[role="radio"]')];
  const current = items.indexOf(document.activeElement);
  if (current < 0) return;
  event.preventDefault();
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1
    : (current + (['ArrowDown', 'ArrowRight'].includes(event.key) ? 1 : -1) + items.length) % items.length;
  items[next].focus();
  const effort = items[next].dataset.reasoningEffort;
  if (effort) void setReasoningEffort(effort);
}

// 强度列表的定位（fixed + 按底部思考胶囊左对齐，夹在视口内；优先向上展开，贴顶则下翻）。
export function positionReasoningMenu() {
  const menu = $('#reasoningMenu');
  const btn = $('#deepReasoningButton');
  if (!menu || !btn || menu.hidden) return;
  const rect = btn.getBoundingClientRect();
  const menuRect = menu.getBoundingClientRect();
  const edge = 12;
  const left = Math.min(
    Math.max(edge, rect.left),
    Math.max(edge, window.innerWidth - menuRect.width - edge),
  );
  let top = rect.top - menuRect.height - 8;
  if (top < edge) {
    top = Math.min(rect.bottom + 8, Math.max(edge, window.innerHeight - menuRect.height - edge));
  }
  menu.style.left = `${Math.round(left)}px`;
  menu.style.top = `${Math.round(top)}px`;
}

export function closeReasoningMenu({ restoreFocus = false } = {}) {
  const menu = $('#reasoningMenu');
  if (!menu || menu.hidden) return;
  menu.hidden = true;
  const trigger = $('#deepReasoningButton');
  trigger?.setAttribute('aria-expanded', 'false');
  if (restoreFocus) trigger?.focus({ preventScroll: true });
}

// ---- 审批模式上拉框（与思考强度列表同套路：挂 body + fixed 定位 + 夹在视口内）----
// 收起态只有一个触发按钮；点开才在按钮上方弹出选项列表（原为平铺四段，占位又拥挤）。
export const permissionMenuState = { open: false };

export function togglePermissionModeMenu() {
  const menu = $('#permissionModeMenu');
  const button = $('#permissionModeButton');
  if (!menu) return;
  if (permissionMenuState.open) { closePermissionModeMenu(); return; }
  if (button?.disabled) return;
  document.dispatchEvent(new CustomEvent('naiba:close-chat-status'));
  // 弹层挂到 body 并 fixed 定位：避免被 .composer-wrap 的 overflow 裁剪（教训 §九.27）。
  if (menu.parentElement !== document.body) document.body.appendChild(menu);
  permissionMenuState.open = true;
  menu.hidden = false;
  button?.setAttribute('aria-expanded', 'true');
  // 打开前按会话数据刷新一次当前档高亮，避免沿用上一轮的旧高亮。
  renderPermissionModeSwitch();
  positionPermissionModeMenu();
}

// 审批列表定位（fixed + 右对齐按钮、夹在视口内；优先向上展开，贴顶则下翻）。
export function positionPermissionModeMenu() {
  const menu = $('#permissionModeMenu');
  const button = $('#permissionModeButton');
  if (!menu || !button || menu.hidden) return;
  const rect = button.getBoundingClientRect();
  const menuRect = menu.getBoundingClientRect();
  const edge = 12;
  const left = Math.min(
    Math.max(edge, rect.right - menuRect.width),
    Math.max(edge, window.innerWidth - menuRect.width - edge),
  );
  let top = rect.top - menuRect.height - 8;
  if (top < edge) {
    top = Math.min(rect.bottom + 8, Math.max(edge, window.innerHeight - menuRect.height - edge));
  }
  menu.style.left = `${Math.round(left)}px`;
  menu.style.top = `${Math.round(top)}px`;
}

export function closePermissionModeMenu() {
  permissionMenuState.open = false;
  const menu = $('#permissionModeMenu');
  if (menu) menu.hidden = true;
  $('#permissionModeButton')?.setAttribute('aria-expanded', 'false');
}

// 选择一档思考强度（菜单项点击）。思考强度是**会话级**设置：没有会话时先建会话再保存。
export async function setReasoningEffort(effort) {
  if (!REASONING_LABELS[effort] || !reasoningOptions.includes(effort)) return;
  if (state.chatRunId || state.abortController) return;
  if (!state.conversationId && !await createConversation()) return;
  if (!state.conversationId) return;
  const previous = state.reasoningEffort || 'auto';
  const previousEnabled = Boolean(state.deepReasoningEnabled);
  state.reasoningEffort = effort;
  state.deepReasoningEnabled = effort !== 'off';
  updateDeepReasoningButton();
  closeReasoningMenu({ restoreFocus: true });
  try {
    const updated = await api(`/api/conversations/${state.conversationId}/settings`, {
      method: 'POST',
      body: { reasoning_effort: effort, deep_reasoning_enabled: state.deepReasoningEnabled },
    });
    const index = state.conversations.findIndex((item) => item.id === state.conversationId);
    if (index >= 0) state.conversations[index] = { ...state.conversations[index], ...updated };
    toast(effort === 'auto' ? '思考强度：跟随 API（自动）' : `思考强度：${REASONING_LABELS[effort]}`);
  } catch (error) {
    state.reasoningEffort = previous;
    state.deepReasoningEnabled = previousEnabled;
    updateDeepReasoningButton();
    toast(`思考设置保存失败：${error.message}`);
  }
}

export function markdownFilePreview(text) {
  return markdown(text, false);
}

export async function handlePasteImage(event) {
  // 目标运行中仍可把截图粘贴成目标输入附件；只有状态无法核验时挡下。
  if (goalInputGoal() ? goalInputLocked() : goalBlocksChat()) return;
  const items = (event.clipboardData && event.clipboardData.items) || [];
  const imageFiles = [];
  for (const item of items) {
    if (item.type && item.type.startsWith('image/') && item.kind === 'file') {
      const file = item.getAsFile();
      if (file) imageFiles.push(file);
    }
  }
  if (!imageFiles.length) return;
  event.preventDefault();
  if (!state.conversationId && !await createConversation()) return;
  await uploadFiles(imageFiles);
  toast('已粘贴图片，可发送');
}

// ---- 输入区右键「粘贴」：桌面壳里问原生剪贴板，图片直接上传、文件直接挂成路径附件 ----
// 为什么不在 01-core.js 里直接调桥：01-core 是底层模块，反向 import 这里会成环——
// 所以把驱动对象注入进去（见 15-bind-events.js 的 setClipboardPasteDriver）。
// 手机/浏览器里没有桥：驱动返回 null，调用方退回原有的文本粘贴通道（§九.85 口径不变）。
//
// **刻意不做探测缓存**（曾经有 2 秒缓存，被真浏览器冒烟当场抓出"文案说谎"）：菜单文案与
// 点击动作都必须按**此刻**的剪贴板算——缓存窗口内先复制图片再复制文本，文案会停在
// 「粘贴图片并上传」而实际粘的是文本。读一次剪贴板是毫秒级、且只发生在右键/点击时，
// 不值得为它冒"标签骗人/按旧内容动手"的风险。
function nativeClipboardBridge() {
  const api = window.pywebview?.api;
  return typeof api?.naibaClipboardPayload === 'function' ? api : null;
}

async function probeNativeClipboard() {
  const bridge = nativeClipboardBridge();
  if (!bridge) return null;
  try {
    return await bridge.naibaClipboardPayload();
  } catch (error) {
    return { ok: false, error: `读取系统剪贴板失败：${error.message}` };
  }
}

/** 菜单项文案：让用户点之前就知道这一下会把图片/文件粘进来（而不是只写"粘贴"）。 */
function clipboardPasteLabelFor(payload) {
  if (!payload) return '';
  if (payload.kind === 'image') return '粘贴图片并上传';
  const count = payload.kind === 'files' ? (payload.paths || []).length : 0;
  if (count > 1) return `粘贴 ${count} 个文件`;
  if (count === 1) return '粘贴文件';
  return '';
}

function pngFileFromBase64(base64Data, name) {
  const binary = atob(String(base64Data || ''));
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return new File([bytes], name || '粘贴的图片.png', { type: 'image/png' });
}

/** 复制文件的情况走**服务端落盘**：与拖入一个文件完全相同（缩略图/压缩/去重/清理保护全套）。
 *
 * 为什么要落盘而不是"把路径当附件"（我曾经这么做、被用户实测否掉）：`/api/file` 只服务
 * **工作区与 data 目录**内的路径（其余一律 403），工作区外的图片在前端只能显示成**破图**——
 * 模型反而看得见（走绝对路径 + 工具），于是表现为"模型看到了、前端看不到"。**看得见是硬要求**。
 */
async function uploadClipboardPaths(paths) {
  const api = window.pywebview?.api;
  if (typeof api?.naibaUploadLocalPaths !== 'function') {
    return { handled: false, message: '' };   // 没有上传通道：别硬造一条前端看不见的附件
  }
  let response = null;
  try {
    response = await api.naibaUploadLocalPaths(paths);
  } catch (error) {
    return { handled: true, message: `粘贴上传失败：${error.message}` };
  }
  if (response?.ok === false) {
    return { handled: true, message: response.error || '粘贴上传失败' };
  }
  const results = Array.isArray(response?.results) ? response.results : [];
  const errors = [];
  let added = 0;
  let duplicated = 0;
  for (const item of results) {
    if (item && item.path) {
      const path = String(item.path);
      if (state.pendingFiles.some((pending) => String(pending.path || '') === path)) {
        duplicated += 1;
        continue;
      }
      // 与上传成功时的 chip 同形状（`uploadOne` 也是 Object.assign(payload)），
      // 这样缩略图/名称/大小都按落盘后的真值渲染——前端因此**看得见**。
      state.pendingFiles.push({ ...item, uploading: false, progress: 100 });
      added += 1;
    } else if (item) {
      errors.push(`${item.name || '文件'}：${item.error || '上传失败'}`);
    }
  }
  if (added) renderPendingFiles();
  if (errors.length) {
    return {
      handled: true,
      message: `已粘贴 ${added} 个文件；${errors.length} 个失败（${errors[0]}）`,
    };
  }
  if (!added && duplicated) return { handled: true, message: '这些文件已在待发送列表里' };
  return { handled: true, message: added ? `已粘贴 ${added} 个文件` : '没有可粘贴的文件' };
}

/** 执行粘贴：返回 `{handled, message}`；`handled=false` 表示交给原有的文本通道。 */
async function applyNativeClipboardPaste() {
  const payload = await probeNativeClipboard();
  if (!payload) return { handled: false, message: '' };
  if (payload.ok === false) return { handled: true, message: payload.error || '读取系统剪贴板失败' };
  if (payload.kind === 'image') {
    if (!state.conversationId && !await createConversation()) return;
    await uploadFiles([pngFileFromBase64(payload.base64, payload.name)]);
    return { handled: true, message: '已粘贴图片并上传' };
  }
  if (payload.kind === 'files') {
    const paths = payload.paths || [];
    if (!paths.length) return { handled: false, message: '' };
    return uploadClipboardPaths(paths);
  }
  return { handled: false, message: '' };   // text / empty：交给既有 readText 通道
}

export const clipboardPasteDriver = {
  probe: () => probeNativeClipboard(),
  labelFor: clipboardPasteLabelFor,
  apply: () => applyNativeClipboardPaste(),
};

// ---- Run 事件流渲染：类型路由表（阶段 3：巨型 if-else → type→handler 表）----
// 约定：handler 返回 false 表示“本事件不触发滚动”（原 debug_cache/reasoning_delta
// 空内容分支的 return 语义）；其余事件按原实现在分派后统一滚动到底部。
const CHAT_EVENT_HANDLERS = {
  debug_cache: handleDebugCacheEvent,
  run_started: handleRunStartedEvent,
  status: handleStatusEvent,
  skills: handleSkillsEvent,
  skill_warning: handleSkillWarningEvent,
  tools_available: handleToolsAvailableEvent,
  delta: handleDeltaEvent,
  reasoning_start: handleReasoningStartEvent,
  reasoning_delta: handleReasoningDeltaEvent,
  reasoning_end: handleReasoningEndEvent,
  reasoning: handleReasoningEvent,
  tool_start: handleToolStartEvent,
  tool_progress: handleToolProgressEvent,
  tool_result: handleToolResultEvent,
  tool_confirm: handleToolConfirmEvent,
  choice: handleChoiceEvent,
  // 插话（插话队列面板的实时反馈；实现见 18-interjections.js）
  user_guidance: handleUserGuidanceEvent,
  interjection_consumed: handleInterjectionConsumedEvent,
  cancelled: handleCancelledEvent,
  run_failed: handleRunFailedEvent,
  context_full: handleContextFullEvent,
  // 自动整理上下文（2026-10-26 计划）：hint = 提醒模式提示；compacted = 已整理，
  // 本轮结束后会重载会话，整理卡由消息 metadata 渲染。
  compaction: handleCompactionEvent,
  done: handleDoneEvent,
  error: handleErrorEvent,
  usage: handleUsageEvent,
};

export function handleChatEvent(event, row, conversationId = state.conversationId, runId = state.chatRunId) {
  if (conversationId !== state.conversationId) return;
  if (state.cancelRequested || state.cancelledRunIds.has(String(event.run_id || runId || ''))) return;
  // 重连已恢复：任何真实事件到达即撤销「重连中…」滞留。挂在这里（而不是各个 handler 里）
  // 是唯一不漏的挂法——reasoning_delta / reasoning_end / reasoning / tool_progress /
  // tool_result / usage 六个 handler 本来都不清计时，逐个补调用必漏；未知类型也一样算
  // 「流活着」。只清 'reconnect' 来源：「正在思考 · 已等待 X 秒」是设计特性（见 settleReconnectStatus）。
  settleReconnectStatus();
  const answer = row.querySelector('.answer-content');
  const activity = row.querySelector('.run-activity');
  const setActivity = (content, html = false) => {
    if (!activity) return;
    activity.hidden = !content;
    if (html) activity.innerHTML = content;
    else activity.textContent = content || '';
  };
  const collapseReasoning = () => {
    row.querySelectorAll('.reasoning-block').forEach((block) => { block.open = false; });
  };
  const handler = CHAT_EVENT_HANDLERS[String(event.type || '')];
  if (!handler) {
    // 未知类型：可观测（console）而非静默；原实现未知事件同样直接落到末尾滚动。
    console.debug('[naiba] 未识别的运行事件类型:', String(event.type || ''));
    scrollToBottom();
    return;
  }
  if (handler(event, { row, answer, setActivity, collapseReasoning, conversationId, runId }) !== false) {
    scrollToBottom();
  }
}

function handleDebugCacheEvent(event) {
  // 缓存诊断（NAIBA_DEBUG_CACHE=1 时由后端推送）：逐条 [索引:角色:字节数:哈希]
  console.groupCollapsed(`[CACHE] ${event.label || ''}`);
  (event.lines || []).forEach((line) => console.log(line));
  console.groupEnd();
  window.__CACHE_DEBUG__ ??= [];
  window.__CACHE_DEBUG__.push({ label: event.label || '', lines: event.lines || [] });
  return false;
}

function handleRunStartedEvent(event, { row, conversationId }) {
  state.chatRunId = String(event.run_id || '');
  state.runConversationId = conversationId;
  state.activeConversationRunIds ||= new Set();
  state.activeConversationRunIds.add(String(conversationId || ''));
  renderSidebar();
  row.dataset.runId = state.chatRunId;
}

function handleStatusEvent(event, { setActivity, row }) {
  clearVisionProgress();
  const statusMessage = String(event.message || '');
  if (!statusMessage.includes('正在整理较早的对话')) clearCompactionIndicator(row);
  setActivity(statusMessage);
  // 思考等待计时：显示 “正在思考 … · 已等待 X 秒”，收到进展事件即清除。
  // 走统一入口并标记来源 'status'——与重连计时区分，避免重连恢复后状态栏被
  // 一个已失效的「重连中…」独占（清计时的判据见 11-run-stream.js settleReconnectStatus）。
  showElapsedStatus(statusMessage || '正在思考', 'status');
}

function handleSkillsEvent(event, { setActivity }) {
  const all = event.skills || [];
  // 本会话已引用集合（弹窗头部计数 + 行内「已引用」标签）：skills 事件是后端
  // 「本轮实际装载了哪些技能」的权威口径，并集跨轮累计，切会话时清空（见 clearQuotedSkills）。
  const ids = all.map((s) => String(s?.id || '')).filter(Boolean);
  if (ids.length) {
    state.quotedSkillIds = [...new Set([...(state.quotedSkillIds || []), ...ids])];
  }
  // 分组显示（docs/skill-frozen-appended-badge-plan.md）：
  // frozen=true = 会话固化名单（首轮固化全程有效）；false = 本轮追加。
  // 追加技能同样随 trace 全程留在上下文里（与固化组同效），差别只在注入位置：
  // 固化组进 system 前端（字节稳定、优先级最高），追加组以尾部系统指令进入历史，
  // 模型注意力上的优先级/保真度略不同——所以这里只区分「哪一批、怎么注入」，
  // 不再标注「仅当轮」（那是旧理解，实际全程有效）。
  // 兼容期：旧记录回放没有 frozen 字段时全部按固化组显示（frozen !== false 视为固化）。
  const frozen = all.filter((s) => s?.source !== 'auto' && s?.frozen !== false);
  const appended = all.filter((s) => s?.source !== 'auto' && s?.frozen === false);
  const auto = all.filter((s) => s?.source === 'auto');
  const chip = (name, cls) => `<span class="ft-chip ${cls}">${escapeHtml(String(name || ''))}</span>`;
  const names = (list, cls) => list.map((s) => chip(s?.name, cls)).join('');
  const parts = [];
  if (frozen.length) parts.push(`已启用固化 Skill：${names(frozen, 'ft-chip-skill')}`);
  if (appended.length) parts.push(`本轮追加：${names(appended, 'ft-chip-appended')}`);
  if (auto.length) parts.push(`已自动匹配 ${names(auto, 'ft-chip-skill')}`);
  // 无技能装载时不渲染任何内容（维持旧行为：空串即隐藏状态条）。
  setActivity(parts.join('<span class="skills-sep">·</span>'), true);
}

function handleSkillWarningEvent(event, { setActivity }) {
  const warning = String(event.message || '本次引用的技能体积较大，已完整注入但可能影响响应速度');
  toast(warning);
  setActivity(warning);
}

function handleToolsAvailableEvent() {
  // Tool schemas are runtime state, not user-facing message content.
  // Keep tool execution/result details available without dumping the full
  // capability list into every response.
}

function handleDeltaEvent(event, { row, answer, setActivity }) {
  clearElapsedStatus();
  setActivity('');
  const content = String(event.content || '');
  if (row.dataset.sawTool === 'true') {
    // 已出现工具：中途正文插入事件流（与思考/工具块按时间交错），不再全部堆到底部。
    const seg = getStreamingProseSegment(row, answer);
    if (seg) scheduleStreamingMarkdown(seg, (seg.dataset.raw || '') + content);
  } else {
    // 尚无工具：正文即整段回复，累积到底部（避免正文跑到思考前面的倒序）。
    const current = answer.dataset.raw || '';
    const next = current + content;
    answer.dataset.raw = next;
    scheduleStreamingMarkdown(answer, next);
  }
}

function handleReasoningStartEvent(event, { row }) {
  clearElapsedStatus();
  state.streamingReasoningBlock = null;
  row.querySelectorAll('.reasoning-block[data-active="true"]').forEach((block) => {
    block.dataset.active = 'false';
    if (!(block.querySelector('.reasoning-content')?.dataset.raw || '').trim()) block.remove();
  });
}

// ---- 流式渲染的模型请求轮次断点：每次新请求（usage 事件边界后）的第一个块左侧画「·」 ----
// row.dataset.requestsDone = 已完成的请求数（usage 事件更新）；requestsMarked = 已标记起点数。
function markRequestStart(row, block) {
  if (!row || !block) return;
  const done = Number(row.dataset.requestsDone || 0);
  const marked = Number(row.dataset.requestsMarked || 0);
  if (marked < done + 1) {
    row.dataset.requestsMarked = String(marked + 1);
    block.classList.add('request-start');
  }
}

function handleReasoningDeltaEvent(event, { row, answer }) {
  if (!String(event.content || '').trim()) return false;
  let block = row.querySelector('.reasoning-block[data-active="true"]');
  if (!block) {
    block = createStreamingReasoningBlock(answer);
    markRequestStart(row, block);
  }
  state.streamingReasoningBlock = block;
  const content = block.querySelector('.reasoning-content');
  scheduleStreamingMarkdown(content, (content.dataset.raw || '') + String(event.content || ''));
  row.dataset.reasoningStreamed = 'true';
}

function handleReasoningEndEvent() {
  // 工具 vs 正式的分类不在此处做（正文 delta 无法可靠区分：模型可能在工具前
  // 先叙说一句）。这里保持展开；接下来若 tool_start 到来，由 collapseToolReasoningBlock
  // 坍缩成单行；若一直无 tool_start（正式回复）则保持展开。
  const block = state.streamingReasoningBlock;
  if (block) {
    block.dataset.active = 'false';
    const content = block.querySelector('.reasoning-content');
    const clean = (content?.dataset.raw || '').trim();
    if (!clean) {
      block.remove();
    } else {
      const tag = block.querySelector('summary .reasoning-tag');
      if (tag) tag.textContent = '思考';
    }
  }
}

function handleReasoningEvent(event, { row, answer }) {
  if (row.dataset.reasoningStreamed) return;
  // 实时显示推理内容到可折叠块
  let block = row.querySelector('.reasoning-block');
  if (!block) {
    block = document.createElement('details');
    block.className = 'reasoning-block';
    block.open = true;
    block.innerHTML = '<summary><span class="reasoning-tag">思考</span></summary><div class="reasoning-content"></div>';
    answer.before(block);
  }
  const content = block.querySelector('.reasoning-content');
  content.innerHTML = markdown((content.dataset.raw || '') + (content.dataset.raw ? '\n\n---\n\n' : '') + event.content);
  content.dataset.raw = (content.dataset.raw || '') + (content.dataset.raw ? '\n\n---\n\n' : '') + event.content;
}

// ---- 工具实时输出（tool_progress）：卡片内滚动输出区 + 运行计时 ----
// 后端已按时间片节流，这里再做两件事：限制保留行数、只在用户贴着底部时自动跟随
// （否则用户往上翻看命令输出时，每一行新内容都会把他拽回底部）。
const TOOL_LIVE_MAX_LINES = 200;
// 卡片 DOM → 计时器 id。用 Map 而不是往 dataset 里写 timer id：dataset 会被整体
// 序列化进快照/调试输出，塞一个不透明的整数进去只会让现场更难读。
const toolLiveTimers = new Map();

function toolLiveElapsed(card) {
  const startedAt = Number(card.dataset.startTs || 0);
  return startedAt ? Math.max(0, Math.round((Date.now() - startedAt) / 1000)) : 0;
}

function toolSummaryMarkup({ statusText, tool, reason = '', seconds = null }) {
  const reasonHtml = reason ? `<span class="tool-step-reason">${escapeHtml(reason)}</span>` : '';
  const timeHtml = seconds === null ? '' : `<span class="tool-step-time">${seconds}s</span>`;
  return `<span class="tool-step-dot" aria-hidden="true"></span><span class="tool-step-status">${escapeHtml(statusText)}</span><code class="tool-step-name">${escapeHtml(tool)}</code>${reasonHtml}${timeHtml}`;
}

function startToolLiveTimer(card) {
  const tick = () => {
    const summary = card.querySelector('summary');
    if (!summary) return;
    summary.innerHTML = toolSummaryMarkup({
      statusText: '执行中',
      tool: card.dataset.tool || '',
      reason: card.dataset.reason || '',
      seconds: toolLiveElapsed(card),
    });
  };
  tick();
  toolLiveTimers.set(card, setInterval(tick, 1000));
}

function stopToolLiveTimer(card) {
  const timer = toolLiveTimers.get(card);
  if (timer === undefined) return toolLiveElapsed(card);
  clearInterval(timer);
  toolLiveTimers.delete(card);
  return toolLiveElapsed(card);
}

function findToolCard(row, event) {
  const cards = row.querySelectorAll('.tool-run');
  if (!cards.length) return null;
  const raw = event.seq;
  const seq = raw === undefined || raw === null ? '' : String(raw);
  if (seq) {
    // 优先按实例序号定位：一轮里并行调用多个同名工具时，只有序号能唯一确定是哪一张卡
    //（“最后一个 .tool-run”会把结果贴到别的卡片上）。
    for (let i = cards.length - 1; i >= 0; i -= 1) {
      if (cards[i].dataset.seq === seq && cards[i].dataset.state === 'running') return cards[i];
    }
    for (let i = cards.length - 1; i >= 0; i -= 1) {
      if (cards[i].dataset.seq === seq) return cards[i];
    }
  }
  for (let i = cards.length - 1; i >= 0; i -= 1) {
    if (cards[i].dataset.state === 'running') return cards[i];
  }
  return cards[cards.length - 1];
}

function handleToolProgressEvent(event, { row }) {
  const card = findToolCard(row, event);
  if (!card) return false;
  const line = String(event.line || '');
  if (!line) return false;
  let live = card.querySelector('.tool-live');
  if (!live) {
    live = document.createElement('div');
    live.className = 'tool-live';
    const anchor = card.querySelector('pre');
    if (anchor) anchor.after(live);
    else card.appendChild(live);
  }
  live.hidden = false;
  // 贴底判定必须在插入之前算：插入之后 scrollHeight 已经变了。
  const pinned = live.scrollTop + live.clientHeight >= live.scrollHeight - 24;
  const item = document.createElement('div');
  item.className = 'tool-live-line';
  item.textContent = line;
  live.appendChild(item);
  while (live.childElementCount > TOOL_LIVE_MAX_LINES) live.removeChild(live.firstElementChild);
  if (pinned) live.scrollTop = live.scrollHeight;
  // 返回 false：进度事件不触发整页滚动——命令刷屏时把页面一直拽到底，用户没法看别处。
  return false;
}

function handleToolStartEvent(event, { row, answer }) {
  clearElapsedStatus();
  // 首个工具出现：把之前累计在底部的正文移到内联块（紧跟该工具前），并切换为“有工具”模式。
  if (row.dataset.sawTool !== 'true') {
    moveBottomProseInline(row, answer);
    row.dataset.sawTool = 'true';
  }
  collapseToolReasoningBlock();
  // 每次工具调用作为一个独立兄弟节点插到 answer 之前，与思考块按时间顺序交错摆放，
  // 而不是全部塞进同一个 .tool-stack（那样会把所有工具挤在一起，破坏与思考块的交错）。
  const details = document.createElement('details');
  details.className = 'tool-run';
  details.open = true;
  // 实例序号 + 原始工具名/原因：tool_progress / tool_result 靠它们回到正确的卡片，
  // 终态摘要也要复用（不再依赖渲染时的字符串，避免与后续事件拼出来的文本不一致）。
  details.dataset.seq = event.seq === undefined || event.seq === null ? '' : String(event.seq);
  details.dataset.tool = String(event.tool || '');
  details.dataset.reason = String(event.reason || '');
  details.dataset.state = 'running';
  details.dataset.startTs = String(Date.now());
  const toolArguments = typeof event.arguments === 'string'
    ? event.arguments
    : JSON.stringify(event.arguments || {}, null, 2);
  // 摘要文本由计时器写入（含「已运行 Ns」），这里只留空壳 + 参数 + 实时输出区。
  details.innerHTML = `<summary></summary><pre>${escapeHtml(toolArguments)}</pre><div class="tool-live" hidden></div>`;
  markRequestStart(row, details);
  answer.before(details);
  startToolLiveTimer(details);
  // 让新插入的工具块始终位于末尾（紧贴 answer），从而保持时间顺序。
  scrollToBottom();
}

function handleToolResultEvent(event, { row, conversationId }) {
  const card = findToolCard(row, event);
  if (!card) return;
  const seconds = stopToolLiveTimer(card);
  card.dataset.state = event.success ? 'completed' : 'failed';
  const tool = String(event.tool || card.dataset.tool || '');
  if (tool === 'todo_write' && event.success) {
    try {
      const parsed = JSON.parse(String(event.result || ''));
      if (parsed && Array.isArray(parsed.todos)) {
        const cid = String(conversationId || state.conversationId || '');
        if (cid) {
          state.conversationTodos ||= {};
          state.conversationTodos[cid] = parsed.todos;
          document.dispatchEvent(new CustomEvent('naiba:todos-changed', { detail: { id: cid } }));
        }
      }
    } catch (_) {}
  }
  const summary = card.querySelector('summary');
  if (summary) {
    summary.innerHTML = toolSummaryMarkup({
      statusText: event.success ? '已执行' : '执行失败',
      tool,
      reason: card.dataset.reason || '',
      seconds,
    });
  }
  const live = card.querySelector('.tool-live');
  // 实时输出区留在卡片内（卡片折叠，展开仍能看到这次命令真实打了什么），空则不留空块。
  if (live && !live.childElementCount) live.hidden = true;
  const toolArguments = typeof event.arguments === 'string'
    ? event.arguments
    : JSON.stringify(event.arguments || {}, null, 2);
  const pre = card.querySelector('pre') || document.createElement('pre');
  pre.textContent = `${toolArguments}\n\n${String(event.result || '')}`;
  if (!pre.parentNode) card.appendChild(pre);
  card.open = false;
  // 媒体就地出现在本次工具块下方（流式期间即可见，不必等整轮结束）。
  // 工具块本身保持折叠；终态 done 会用 messageElement 全量重渲染，toolRunMarkup
  // 从同一份 run.media 重建同位置的媒体块，位置与内容不变。
  const markup = toolMediaMarkup(event);
  const next = card.nextElementSibling;
  if (next && next.classList && next.classList.contains('tool-media')) {
    if (markup) next.outerHTML = markup;
    else next.remove();
  } else if (markup) {
    card.insertAdjacentHTML('afterend', markup);
  }
}

function handleToolConfirmEvent(event, { row, answer, runId }) {
  clearElapsedStatus();
  if (row.dataset.sawTool !== 'true') {
    moveBottomProseInline(row, answer);
    row.dataset.sawTool = 'true';
  }
  // 同样保留已输出的正式回复，避免在等待确认时被吞掉。
  const confirmId = event.confirm_id;
  const toolName = event.tool_name;
  const toolDesc = event.tool_desc;
  const toolArguments = typeof event.arguments === 'string'
    ? event.arguments
    : JSON.stringify(event.arguments || {}, null, 2);
  // 去重：重连/重渲染若把同一确认事件再投一次，不能插第二张卡（两张卡的按钮点哪个
  // 另一个都会变成「已失效」，纯属惊吓）。
  const existing = confirmId && row.querySelector(`.tool-confirm[data-confirm-id="${CSS.escape(String(confirmId))}"]`);
  if (existing) {
    if (event.confirm_resolved || event.confirm_processing) {
      existing.dataset.confirmState = event.confirm_resolved ? 'resolved' : 'processing';
      existing.querySelector('.tool-confirm-title').textContent = event.confirm_resolved ? '确认已结束' : '已确认';
      existing.querySelector('.tool-confirm-actions').innerHTML = `<div class="tool-confirm-status">${event.confirm_resolved ? '该确认已处理或已失效，无需再次操作' : '已允许，工具正在执行，请等待结果'}</div>`;
    }
    return;
  }
  // 后端在回放时已标注「该确认不再待决」（confirm_resolved）：渲染成历史回执、不给按钮——
  // 否则页面重载后旧确认卡「复活」，点了只会收到 409「确认请求不属于该运行或已失效」。
  // fenced（代码块来源）的确认额外给一个「允许本轮继续执行后续操作」：批准后本 Run 内的
  // 后续围栏动作不再逐个询问（后端按 Run + 工作区 + 工具集合授权，换其一即失效）。
  const confirmButtons = (allowRun) => `
        <button class="tool-confirm-btn tool-confirm-reject" data-confirm-id="${escapeHtml(confirmId)}" data-run-id="${escapeHtml(event.run_id || runId)}">拒绝</button>
        <button class="tool-confirm-btn tool-confirm-approve${allowRun ? ' tool-confirm-approve-run' : ''}" data-confirm-id="${escapeHtml(confirmId)}" data-run-id="${escapeHtml(event.run_id || runId)}" data-allow-run="${allowRun ? '1' : '0'}">${allowRun ? '允许本轮继续执行后续操作' : '允许执行'}</button>`;
  const actionsMarkup = event.confirm_resolved
    ? '<div class="tool-confirm-status">该确认已处理或已超时失效（历史回执，无需操作）</div>'
    : event.confirm_processing
      ? '<div class="tool-confirm-status">已允许，工具正在执行，请等待结果</div>'
      : (event.action_source === 'fenced'
      ? confirmButtons(true)
      : confirmButtons(false));
  const confirmHint = event.action_source === 'fenced'
    ? '<div class="tool-confirm-hint">这段动作来自代码块（围栏）文本，可能是说明里的示例。允许后本轮的后续同类动作不再重复询问。</div>'
    : '';
  const confirmMarkup = `
    <div class="tool-confirm" data-confirm-id="${escapeHtml(confirmId)}" data-confirm-state="${event.confirm_resolved ? 'resolved' : event.confirm_processing ? 'processing' : 'pending'}">
      <div class="tool-confirm-header">
        <span class="tool-confirm-icon">⚠️</span>
        <span class="tool-confirm-title">${event.confirm_resolved ? '确认已结束' : event.confirm_processing ? '已确认' : '需要确认'}</span>
      </div>
      <div class="tool-confirm-body">
        <div class="tool-confirm-tool">工具：${escapeHtml(toolName)}</div>
        <div class="tool-confirm-desc">${escapeHtml(toolDesc)}</div>
        ${confirmHint}
        ${toolArguments ? `<div class="tool-confirm-args"><pre>${escapeHtml(toolArguments)}</pre></div>` : ''}
      </div>
      <div class="tool-confirm-actions">
        ${actionsMarkup}
      </div>
    </div>`;
  answer.insertAdjacentHTML('beforebegin', confirmMarkup);
  scrollToBottom();
}

function handleChoiceEvent(event) {
  // AI回复包含可选项，显示选择面板。带上来源消息 id（后端 choice 事件已带 message_id），
  // 面板据此绑定「会话 + 来源消息」，避免同会话多条提问互相串题。
  showChoiceButtons(event.choices, event.choice_groups, {
    messageId: event.message_id,
    conversationId: state.conversationId,
  });
}

function handleCancelledEvent(event, { row, answer, setActivity, conversationId }) {
  clearElapsedStatus();
  clearVisionProgress();
  // 取消发生在整理过程中时，后端只发过 `started`、永远不会再发 `compacted`/`failed`——
  // 不在这里收，琥珀色脉动（消息活动栏 / 状态栏 / 圆环）会一直亮到下一个无关的 status
  // 事件才被顺手清掉，看起来像「还在整理」或「整理卡住了」。
  clearCompactionIndicator(row);
  setActivity('');
  if (event.aborted_message) {
    // 取消时后端已把累积内容持久化为"已中止"assistant 消息，直接用其渲染，保留已展示的思考与工具。
    try {
      const cancelledRow = replaceWithMessage(row, event.aborted_message);
      updateContextUsage(null, event.aborted_message);
    } catch (error) {
      console.error('[naiba] cancelled 事件渲染崩溃:', error, 'message=', event.aborted_message);
    }
  } else {
    // 新契约（run/chat.py 的 cancelled 发射点）与 forced-cancel 兜底都**不再带**
    // `aborted_message`——整份消息写进 run_events 再被终态瘦身删掉是空转，完整消息由收尾重载
    // 会话从 API 取。这里绝不能清空已展示的中途输出：只在真正无任何内容时才显示占位提示，
    // 否则会抹掉 AI 已输出的回复（存量事件仍带 aborted_message，走上面的老路径）。
    const hasContent = Boolean((answer.dataset.raw || '').trim())
      || row.querySelector('.reasoning-block, .tool-run, .stream-prose, .tool-confirm');
    if (!hasContent) {
      answer.innerHTML = `<p>${escapeHtml(event.message || '任务已取消')}</p>`;
    }
    setActivity(event.message || '任务已取消');
  }
  // 首轮上下文折叠卡：终态事件前后端已把 first_turn 落盘，即时拉取展示（首轮取消同样有上下文可看）。
  if (conversationId) void refreshFirstTurnCard(conversationId);
  // 队列随 Run 一起冻结：残留插话只剩「取回输入框 / 删除」两个出口（本版无自动 follow-up）。
  freezeQueuedInterjections();
}

function handleRunFailedEvent(event, { row, answer, setActivity }) {
  clearElapsedStatus();
  clearVisionProgress();
  // 同取消路径：整理中的任意失败收尾都必须收走琥珀色脉动。
  clearCompactionIndicator(row);
  setActivity('');
  // 工具协议解析失败：只展示可读错误，不显示原始 XML/JSON 或命令参数。
  // 但**不能**在已有正文时清空它：末次解析失败会把模型最后一轮原文保留在答复里
  // （后端已落库，收尾重载会话时按落库版本渲染本行），这里清屏会让正文先闪掉。
  const hasContent = Boolean((answer.dataset.raw || '').trim());
  if (!hasContent) {
    answer.innerHTML = `<p>执行失败：${escapeHtml(event.error || '任务执行失败')}</p>`;
  } else {
    setActivity(`执行失败：${event.error || '任务执行失败'}`);
  }
  $('#runtimeStatus').textContent = '执行失败';
  // 失败同样意味着一轮结束：队列不再有消费者，冻结成「已停止」（同时撤掉引导按钮）。
  freezeQueuedInterjections();
}

export function clearCompactionIndicator(row = state.runRow) {
  row?.classList.remove('compaction-running');
  const runtimeStatus = $('#runtimeStatus');
  if (runtimeStatus?.classList.contains('compaction-running')) {
    runtimeStatus.classList.remove('compaction-running');
    clearElapsedStatus();
    runtimeStatus.textContent = state.chatBusy ? '正在处理' : '就绪';
  }
  $('#contextUsageRing')?.classList.remove('compaction-running');
}

function handleCompactionEvent(event, { setActivity, row }) {
  const action = String(event.action || '');
  const runtimeStatus = $('#runtimeStatus');
  const ring = $('#contextUsageRing');
  if (action === 'hint') {
    setActivity('');
    clearCompactionIndicator(row);
    toast('上下文接近上限：可在「设置 → 运行设置」把自动整理设为「自动整理」，或点消息上的「新会话」重开上下文');
    return false;
  }
  if (action === 'started') {
    if (row) row.classList.add('compaction-running');
    runtimeStatus?.classList.add('compaction-running');
    if (ring) ring.classList.add('compaction-running');
    showCompactionStatus();
    setActivity(event.message || '正在整理较早的对话，当前轮会继续…');
    return true;
  }
  if (action === 'compacted' || action === 'failed' || action === 'estimated') {
    if (action !== 'estimated') clearCompactionIndicator(row);
    if (action === 'failed') {
      const message = event.message || '上下文整理没有完成，本轮将沿用原上下文继续。';
      setActivity(message);
      toast(message);
      return false;
    }
    const contextTokens = Number(event.context_tokens);
    if (event.context_tokens !== undefined && Number.isFinite(contextTokens) && contextTokens >= 0) {
      // 整理已改变下一次请求的上下文；保留真实计费统计，只更新这一份估算占用。
      const previous = state.contextUsage || {};
      setContextUsage({
        ...previous,
        context_tokens: contextTokens,
        context_limit: Number(event.limit || previous.context_limit || 0),
        context_limit_source: String(event.context_limit_source || previous.context_limit_source || 'unknown'),
        model_key: String(event.model_key || previous.model_key || ''),
        context_estimated: true,
        context_pending: false,
      });
    } else if (action === 'compacted') {
      // 请求尚未组装完成：清掉失效的占用，保留真实计费，等完整估算或真实 usage。
      setContextUsage({ ...(state.contextUsage || {}), context_tokens: null,
        context_estimated: false, context_pending: true });
    }
    if (action === 'estimated') return false;
    setActivity('上下文已整理，正在继续本轮…');
    const region = Number(event.region_messages || 0);
    toast(region
      ? `已把较早的 ${region} 条消息整理成摘要，对话继续往下走（完整记录都在）`
      : '已整理较早的对话内容，对话继续往下走（完整记录都在）');
    return false;
  }
  return false;
}

function handleContextFullEvent() {
  // 上下文已达上限：后端已阻止本次请求，立即锁定输入并提示新建对话。
  state.contextAtCeiling = true;
  updateContextComposerLock(Boolean(state.chatBusy));
}

function handleUsageEvent(event, { row, answer }) {
  // 用量框常驻流式消息尾端：首次请求完成时挂载，之后每完成一次请求原位更新
  // （命中率为最后一次请求口径，与终态 metadata.usage 同构）。
  row.dataset.requestsDone = String(Math.max(
    Number(row.dataset.requestsDone || 0),
    Number(event.usage?.requests || 0),
  ));
  let box = answer.nextElementSibling;
  if (!box || !(box.classList && box.classList.contains('usage-stream'))) {
    box = document.createElement('div');
    box.className = 'usage-stream';
    answer.insertAdjacentElement('afterend', box);
  }
  box.innerHTML = usageMarkup(event.usage || {});
  // 上下文圆环随每次模型请求即时刷新（不再等整轮结束）：usage 事件本就是
  // 「最后一次请求」口径（含 context_tokens），与终态 metadata.usage 同构。
  setContextUsage(event.usage || null);
}

/* 模型调用 reset_context 成功后的「种子消息预填」：只在终态瞬间做一次，不自动发送
 * （种子消息可以很长，用户要能改完再发；刷新后仍可从分割线上的按钮找回）。
 * 两条来源都要认：存量/重放事件（done 带完整 message 的 metadata）与新契约
 * （done 只带 session_start，见 run/chat.py 终态发射点）。 */
function prefillResetSeed(resetInfo) {
  if (!resetInfo || String(resetInfo.source || '') !== 'tool') return;
  if (fillContextResetSeed(resetInfo)) {
    toast('模型已交接并重置上下文：种子消息已填入输入框，确认后发送即可继续');
  }
}

function handleDoneEvent(event, { row, answer, collapseReasoning, conversationId }) {
  clearElapsedStatus();
  clearVisionProgress();
  // 一轮正常结束：整理脉动必须收走（正常路径上 compacted 已经清过，这里兜住
  // 「整理完成后本轮没有后续 status 事件」的收尾形态）。
  clearCompactionIndicator(row);
  collapseReasoning();
  if (event.message) {
    // 存量形态（重放旧事件流/旧库）：done 曾携带完整消息对象，按老路径就地渲染一次。
    try {
      const completedRow = replaceWithMessage(row, event.message);
      updateContextUsage(null, event.message);
      const metadata = event.message.metadata || {};
      prefillResetSeed(metadata.session_start);
      if ((Array.isArray(metadata.choice_groups) && metadata.choice_groups.length)
        || (Array.isArray(metadata.choices) && metadata.choices.length)) {
        // 与 choice 事件同口径：同一个来源消息 → 同一份临时选择（重复事件只更新数据）。
        showChoiceButtons(metadata.choices, metadata.choice_groups, {
          messageId: event.message.id,
          conversationId: state.conversationId,
        });
      }
    } catch (error) {
      console.error('[naiba] done 事件渲染崩溃:', error, 'message=', event.message);
    }
  } else if (event.plan) {
    answer.innerHTML = '<p>计划执行完成</p>';
  } else {
    // 新契约（run/chat.py 的 done 发射点）：终态事件**不再带完整消息**——那份副本连同
    // metadata.trace 会被写进 run_events 再被终态瘦身删掉，纯属白写。完整消息改由收尾路径
    // 紧接着的会话重载从 API 取（11-run-stream.js::finishRunSubscription →
    // openConversation → GET /api/conversations/<id>），选择面板 / 用量圆环 / 思考与工具
    // 卡片都由那条重渲染路径负责。这里**不写任何占位文案**：流式行上已经有正在显示的回答，
    // 覆盖它才是真的丢内容；只补「只有事件能给」的种子预填。
    prefillResetSeed(event.session_start);
  }
  $('#runtimeStatus').textContent = '就绪';
  // 共存守卫（与「选择」面板）：本轮结束时队列里还有未引导的插话——**只提示不消费**。
  // 旧版在这里自动 claim 队列开一个 follow-up run，若终态带选择题，刚弹出的选择面板会
  // 被新 run 立刻锁死、用户点选项又变成新插话，两个意图互相打架（本版明确不做）。
  // 顺序要紧：先取统计（此时还是 pending，才能报出「还有 N 条未引导」），再冻结面板
  // ——冻结后残留行转「已停止」，只剩「取回输入框 / 删除」两个出口。
  const leftover = queuedInterjectionStats();
  if (leftover.pending) {
    toast(`本轮已结束，还有 ${leftover.pending} 条插话未引导：点「取回输入框」后作为新消息发送，或删除`);
  }
  freezeQueuedInterjections();
  // 首轮上下文折叠卡：后端在终态事件落盘之前已抢先写入 first_turn（见 run/chat.py），
  // done 后立即拉取展示，不必等下次 openConversation / 同步轮询。
  if (conversationId) void refreshFirstTurnCard(conversationId);
}

function handleErrorEvent(event, { row, answer, collapseReasoning, conversationId }) {
  clearElapsedStatus();
  clearVisionProgress();
  // 同 done：错误终态必须收走整理脉动。
  clearCompactionIndicator(row);
  collapseReasoning();
  if (event.partial_message) {
    // 存量形态（重放旧事件流/旧库）：失败时后端把累积内容持久化成了 partial assistant 消息，
    // 直接用其渲染，保留已展示的思考/正文/工具。
    try {
      const partialRow = replaceWithMessage(row, event.partial_message);
      updateContextUsage(null, event.partial_message);
    } catch (error) {
      console.error('[naiba] error 事件渲染崩溃:', error, 'message=', event.partial_message);
    }
  } else {
    // 新契约（run/chat.py 的 error 发射点）**不再带** `partial_message`：整份消息写进
    // run_events 是会长久留库的重复副本（它连终态瘦身都没覆盖过），完整消息由前端收尾重载
    // 会话从 API 取。这里绝不能清空已展示的中途输出，只在真正无任何内容时才显示错误占位。
    const hasContent = Boolean((answer.dataset.raw || '').trim())
      || row.querySelector('.reasoning-block, .tool-run, .stream-prose, .tool-confirm');
    if (hasContent) {
      const errNode = document.createElement('p');
      errNode.className = 'run-error';
      errNode.textContent = `执行失败：${event.message || '任务执行失败'}`;
      answer.appendChild(errNode);
    } else {
      answer.innerHTML = `<p>执行失败：${escapeHtml(event.message || '任务执行失败')}</p>`;
    }
  }
  $('#runtimeStatus').textContent = '执行失败';
  // 失败轮次同样可能是首轮：first_turn 已由收尾路径落盘，即时拉取展示。
  if (conversationId) void refreshFirstTurnCard(conversationId);
}

/* ---------- 交互选择面板：单选 / 多选 / 多组 ----------
 * 后端只提供数据（消息 metadata.choices / metadata.choice_groups），面板只做「收集答案 →
 * 直接作为一轮消息发送」（2026-09-16 起不再经输入框中转：长答案平铺在输入框里太占地方）。
 * 输入框里已有的草稿会拼在答案前面一起发出（口径见 sendChatMessage 的 textOverride 合并）。
 * 状态以「会话 + 来源消息」为键存在前端内存里：重渲染 / 重复事件 / 会话切换都不清空
 * （切回来还能接着答）；整页刷新即从首题重来，不落任何半成品。实时 choice 事件、done 事件
 * metadata、历史渲染三个入口统一汇入 showChoiceButtons（选择状态的唯一同步入口）。
 */
const choiceSelections = new Map();  // key → { groups, answers, index, collapsed, done }
const CHOICE_MEMORY_MAX = 24;        // 内存里最多保留多少条临时选择（按插入序淘汰最旧）
let activeChoiceKey = '';            // 当前**显示在输入区上方**的面板（会话切换即清空）
// 提交事务绑定「原会话 + 原 key + 打开代次」：失败回滚只还给原视图，成功只失效原会话的
// 临时选择；迟到的旧回包不能把 A 的题画进 B，也不能删 B 的选择缓存。
let choicePendingSubmit = null;      // { key, conversationId, messageId, generation }
let pendingChoiceCustomFocus = -1;   // 刚展开「自定义回复」的题号：下次渲染后把焦点落进输入框
let choiceSubmitting = false;        // 「发送」防连点：一轮发送流程结束前不再受理

function choiceKeyOf(conversationId, messageId) {
  const conversation = String(conversationId ?? '');
  const message = String(messageId || '');
  return `${conversation}::${message || 'legacy'}`;
}

function choiceKeyConversation(key) {
  const text = String(key || '');
  const index = text.indexOf('::');
  return index < 0 ? '' : text.slice(0, index);
}

function choiceKeyMessage(key) {
  const text = String(key || '');
  const index = text.indexOf('::');
  return index < 0 ? '' : text.slice(index + 2);
}

function choiceKeyIsCurrent(key) {
  return Boolean(key) && choiceKeyConversation(key) === String(state.conversationId || '');
}

function currentChoiceEntry() {
  return choiceKeyIsCurrent(activeChoiceKey) ? choiceSelections.get(activeChoiceKey) || null : null;
}

function pruneChoiceSelections() {
  while (choiceSelections.size > CHOICE_MEMORY_MAX) {
    const oldest = choiceSelections.keys().next().value;
    if (oldest === activeChoiceKey) break;
    choiceSelections.delete(oldest);
  }
}

/** 前端侧规范化：与后端 normalize_choice_groups 同口径，实现见 17-choice-groups.js。 */

function choicePicked(entry, index) {
  const picked = entry.answers[index];
  return Array.isArray(picked) ? picked : [];
}

/** 该题的自定义回复（与预设选项并存；空串表示未填）。 */
function choiceCustom(entry, index) {
  const value = Array.isArray(entry.customs) ? entry.customs[index] : '';
  return String(value ?? '').trim();
}

/** 该题是否已有答案：预设选项或自定义回复任一非空。 */
function choiceHasAnswer(entry, index) {
  return Boolean(choicePicked(entry, index).length || choiceCustom(entry, index));
}

/** 该题是否被显式跳过（跳过题不参与"未答"拦截，也不写进答案块）。 */
function choiceSkipped(entry, index) {
  return Boolean(Array.isArray(entry.skipped) ? entry.skipped[index] : false);
}

/** 该题是否已处理（答了或明确跳过）——「下一题 / 完成」的门槛。 */
function choiceResolved(entry, index) {
  return choiceHasAnswer(entry, index) || choiceSkipped(entry, index);
}

/** 该题的有效答案项 = 预设选项 + 自定义回复（自定义永远作为额外一项，单选也并存）。 */
function choiceAnswerItems(entry, index) {
  const group = entry.groups[index];
  const values = group.choice_values || group.choices;
  const items = choicePicked(entry, index).map((choiceIndex) => values[choiceIndex]).filter((value) => value != null);
  const custom = choiceCustom(entry, index);
  if (custom) items.push(custom);
  return items;
}

/** 提示文案（已选数量含自定义项；跳过题有独立提示）。 */
function choiceHintText(entry, index) {
  const picked = choicePicked(entry, index).length;
  const custom = choiceCustom(entry, index) ? 1 : 0;
  const total = picked + custom;
  const multi = entry.groups[index]?.mode === 'multi';
  if (total) return `已选 ${total} 项`;
  if (choiceSkipped(entry, index)) return '已跳过本题';
  return multi ? '可多选，勾选后进入下一题（也可自己写）' : '请选择一项、写自定义回复，或点「跳过」';
}

/** 答案块：一行一题（`视觉：写实`），多选同行用「、」连接；自定义回复作为该题最后一项。 */
function choiceAnswerBlock(entry) {
  return entry.groups
    .map((group, index) => {
      const values = choicePicked(entry, index);
      const labels = values.map((choiceIndex) => {
        const label = group.choices[choiceIndex];
        const value = (group.choice_values || group.choices)[choiceIndex];
        return value === label ? label : `${label}（值：${value}）`;
      });
      const custom = choiceCustom(entry, index);
      if (custom) labels.push(custom);
      const text = labels.join('、');
      if (!text) return '';
      if (!group.prompt) return text;
      // 题目自带冒号结尾（"请选择下一步："）时不重复追加分隔符
      const separator = /[：:]$/.test(group.prompt) ? '' : '：';
      return `${group.prompt}${separator}${text}`;
    })
    .filter(Boolean)
    .join('\n');
}

/**
 * 选项面板是否可作答 —— 初次渲染、总锁刷新、局部刷新、折叠/展开、翻题、跳过、
 * 自定义输入和点击处理全部走这一处，避免「重绘后忽然能点」或「目标解锁了选项还灰着」。
 */
export function choiceCanInteract() {
  const entry = currentChoiceEntry();
  if (!entry || entry.done) return false;
  if (choiceSubmitting) return false;
  // 普通 Run 正在流式执行时不能答题；GOAL 停在 needs_user 时没有活动 Run，面板可用。
  if (state.abortController) return false;
  // 目标写入中 / 状态尚未确认 / 上次读取失败：归属无法核验，先不允许提交。
  if (goalInputLocked()) return false;
  return true;
}

/** GOAL 状态 / 会话切换 / Run 恢复完成后统一调用：按同一判定刷新面板。 */
export function refreshChoicePanelLock() {
  if (!choiceKeyIsCurrent(activeChoiceKey)) return;
  const host = $('#choiceButtons');
  if (host && host.dataset.choiceKey !== activeChoiceKey) return;
  syncChoicePanelLock();
  const entry = choiceSelections.get(activeChoiceKey);
  if (entry) syncChoiceSelectionUi(entry);
}

function syncChoicePanelLock() {
  const host = $('#choiceButtons');
  if (!host) return;
  const entry = currentChoiceEntry();
  const can = choiceCanInteract();
  const hasAnswer = entry ? choiceResolved(entry, entry.index) : false;
  host.classList.toggle('is-busy', !can);
  host.classList.toggle('is-submitting', choiceSubmitting);
  const customInput = host.querySelector('.choice-custom-input');
  if (customInput) customInput.disabled = !can;
  $$('#choiceButtons button').forEach((button) => {
    const nav = button.dataset.choiceNav;
    if (nav === 'collapse') return;            // 折叠是纯显示操作，任何状态都允许
    if (nav === 'next' || nav === 'done') button.disabled = !can || !hasAnswer;
    else button.disabled = !can;               // 选项卡片 / 上一题 / 跳过 / 自定义
  });
}

/**
 * 就地刷新当前题的选中态 / 已选摘要 / 提示与主按钮禁用（不重建 DOM）。
 * 自定义输入框正在打字时点选项、或边打边看已选摘要，都不该被打断——重建会丢焦点。
 */
function syncChoiceSelectionUi(entry) {
  const host = $('#choiceButtons');
  if (!host) return;
  const index = entry.index;
  const picked = choicePicked(entry, index);
  host.querySelectorAll('.choice-btn').forEach((button) => {
    const selected = picked.includes(Number(button.dataset.choiceIndex));
    button.classList.toggle('is-selected', selected);
    button.setAttribute('aria-checked', String(selected));
  });
  const hint = host.querySelector('.choice-hint');
  if (hint) hint.textContent = choiceHintText(entry, index);
  const go = host.querySelector('.choice-nav-primary');
  if (go) go.disabled = !choiceCanInteract() || !choiceResolved(entry, index);
}

/** 跳过/取消跳过当前题：跳过即前进（与单选点选项一致），最后一题停在原地等「完成」。 */
function toggleChoiceSkip(entry, index) {
  if (!choiceCanInteract()) return;            // 运行中/无法核验归属时不接受操作
  if (!Array.isArray(entry.skipped)) entry.skipped = [];
  entry.skipped[index] = !choiceSkipped(entry, index);
  if (entry.skipped[index] && index < entry.groups.length - 1) {
    entry.index = index + 1;
    renderChoicePanel();
    scrollToBottom();
    return;
  }
  renderChoicePanel();
}

function onChoiceOptionClick(entry, choice) {
  if (!choiceCanInteract()) return;            // 运行中/无法核验归属时不接受答题
  const group = entry.groups[entry.index];
  const picked = choicePicked(entry, entry.index);
  const choiceIndex = Number(choice);
  const selected = Number.isInteger(choiceIndex) && choiceIndex >= 0 && choiceIndex < group.choices.length;
  if (group.mode === 'multi') {
    entry.answers[entry.index] = picked.includes(choiceIndex)
      ? picked.filter((item) => item !== choiceIndex)
      : [...picked, choiceIndex];
    syncChoiceSelectionUi(entry);
    return;
  }
  // 再点一次已选中的单选选项 = 取消该题选择（停在原题，不进入下一题；此前是"选中了取消不掉"）
  if (picked.length === 1 && picked[0] === choiceIndex) {
    entry.answers[entry.index] = [];
    syncChoiceSelectionUi(entry);
    return;
  }
  entry.answers[entry.index] = selected ? [choiceIndex] : [];

  // 单选点击即进入下一题；最后一题停在原地，等用户统一点「完成」。
  if (entry.index < entry.groups.length - 1) {
    entry.index += 1;
    renderChoicePanel();
    scrollToBottom();
    return;
  }
  syncChoiceSelectionUi(entry);
}

/** 收尾：把答案直接作为一轮消息发送（失败时面板连答案一起还给用户，见 rollbackChoiceSubmit）。 */
function completeChoicePanel() {
  const key = activeChoiceKey;
  const entry = choiceSelections.get(key);
  if (!entry || choiceSubmitting) return;      // 防连点：一轮发送流程结束前不再受理
  if (!choiceKeyIsCurrent(key) || !choiceCanInteract()) {
    // 面板显示的题不属于当前会话、或当前状态无法核验归属：不提交、不猜。
    if (!choiceKeyIsCurrent(key)) hideChoiceButtons();
    return;
  }
  const unanswered = entry.groups.findIndex((_, index) => !choiceResolved(entry, index));
  if (unanswered >= 0) {                       // 每题要么作答、要么显式跳过
    entry.index = unanswered;
    renderChoicePanel();
    toast(`第 ${unanswered + 1} 题还没有选择（也可以点「跳过」）`);
    return;
  }
  const block = choiceAnswerBlock(entry);
  // 全部跳过时答案块为空：发一条明确的跳过说明，而不是空白消息
  const text = block || '（已跳过全部选择题）';
  entry.collapsed = false;
  choiceSubmitting = true;
  const choiceSource = {
    key,
    conversationId: String(state.conversationId || ''),
    messageId: choiceKeyMessage(key),
    generation: conversationOpenGeneration(),
  };
  // 面板不在这里提前隐藏：sendChatMessage 的守卫（模型未选 / 回复进行中 / 上下文提醒）都在
  // beginChoiceSubmit 之前 return，被拦下时面板与答案保持原样，用户可修正后重试。
  Promise.resolve(sendMessage(text, { choiceSource })).finally(() => {
    choiceSubmitting = false;
    // 新题或失败回滚的面板可能已在提交期间渲染，解锁后就地刷新。
    refreshChoicePanelLock();
  });
}

function renderChoicePanel() {
  const entry = currentChoiceEntry();
  const composerWrap = $('.composer-wrap');
  const composer = $('#composerForm');
  if (!entry || !composerWrap || !composer) {
    // 活动面板属于别的会话（或已失效）：整块摘掉，绝不在当前会话里重建旧题。
    $('#choiceButtons')?.remove();
    return;
  }
  let host = $('#choiceButtons');
  if (!host) {
    host = document.createElement('div');
    host.className = 'choice-buttons';
    host.id = 'choiceButtons';
    host.setAttribute('role', 'group');
    composerWrap.insertBefore(host, composer);
  }
  const group = entry.groups[entry.index];
  const picked = choicePicked(entry, entry.index);
  const multi = group.mode === 'multi';
  const last = entry.index === entry.groups.length - 1;
  const busy = !choiceCanInteract();
  host.dataset.choiceKey = activeChoiceKey;
  host.classList.toggle('is-collapsed', entry.collapsed);
  host.classList.toggle('is-busy', busy);
  host.classList.toggle('is-submitting', choiceSubmitting);
  host.setAttribute('aria-label', group.prompt || `第 ${entry.index + 1} 组选项`);
  host.replaceChildren();

  const header = document.createElement('div');
  header.className = 'choice-header';
  const collapse = document.createElement('button');
  collapse.type = 'button';
  collapse.className = 'choice-collapse';
  collapse.dataset.choiceNav = 'collapse';
  collapse.textContent = entry.collapsed ? '▸' : '▾';
  collapse.title = entry.collapsed ? '展开选项' : '折叠选项（已选保留）';
  collapse.setAttribute('aria-expanded', String(!entry.collapsed));
  collapse.setAttribute('aria-label', collapse.title);
  collapse.addEventListener('click', () => {
    entry.collapsed = !entry.collapsed;        // 折叠只改显示，已选照旧保留
    renderChoicePanel();
  });
  header.appendChild(collapse);

  const prompt = document.createElement('strong');
  prompt.className = 'choice-prompt';
  prompt.textContent = group.prompt || '请选择';
  header.appendChild(prompt);

  const mode = document.createElement('span');
  mode.className = `choice-mode-badge is-${multi ? 'multi' : 'single'}`;
  mode.textContent = multi ? '多选' : '单选';
  header.appendChild(mode);

  if (choiceSkipped(entry, entry.index)) {
    const skipBadge = document.createElement('span');
    skipBadge.className = 'choice-mode-badge is-skip';
    skipBadge.textContent = '已跳过';
    header.appendChild(skipBadge);
  }

  if (entry.groups.length > 1) {
    const progress = document.createElement('span');
    progress.className = 'choice-progress';
    progress.textContent = `${entry.index + 1}/${entry.groups.length}`;
    header.appendChild(progress);
  }
  host.appendChild(header);

  const body = document.createElement('div');
  body.className = 'choice-body';
  body.hidden = entry.collapsed;

  const options = document.createElement('div');
  options.className = 'choice-options';
  options.classList.toggle('has-long-choices', group.choices.some((choice) => choice.length > 90));
  group.choices.forEach((choice, index) => {
    const selected = picked.includes(index);
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'choice-btn';
    btn.classList.toggle('is-selected', selected);
    btn.dataset.choiceIndex = String(index);
    btn.setAttribute('role', multi ? 'checkbox' : 'radio');
    btn.setAttribute('aria-checked', String(selected));
    btn.textContent = choice;
    btn.disabled = busy;
    if (multi) {
      const box = document.createElement('span');
      box.className = 'choice-check';
      box.setAttribute('aria-hidden', 'true');
      btn.prepend(box);
    }
    btn.addEventListener('click', () => onChoiceOptionClick(entry, index));
    options.appendChild(btn);
  });
  body.appendChild(options);

  // 「自定义回复」：与预设选项并存的一项；就地展开输入框（展开态存 entry.customOpen，按题号对齐）
  const customBlock = document.createElement('div');
  customBlock.className = 'choice-custom';
  const customValue = Array.isArray(entry.customs) ? String(entry.customs[entry.index] ?? '') : '';
  if (!(entry.customOpen && entry.customOpen[entry.index])) {
    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'choice-custom-toggle';
    toggle.dataset.choiceNav = 'custom';
    toggle.textContent = customValue.trim() ? `自定义：${customValue.trim()}（点击修改）` : '＋ 自定义回复…';
    toggle.disabled = busy;
    toggle.addEventListener('click', () => {
      entry.customOpen[entry.index] = true;
      pendingChoiceCustomFocus = entry.index;   // 重建后把焦点落回输入框
      renderChoicePanel();
    });
    customBlock.appendChild(toggle);
  } else {
    const input = document.createElement('textarea');
    input.className = 'choice-custom-input';
    input.rows = 2;
    input.placeholder = '输入你自己的回复（与上面选项并存，随「完成」一起填入输入框）';
    input.value = customValue;
    input.disabled = busy;
    input.addEventListener('input', () => {
      entry.customs[entry.index] = input.value;
      syncChoiceSelectionUi(entry);
    });
    customBlock.appendChild(input);
    if (customValue.trim()) {
      const clear = document.createElement('button');
      clear.type = 'button';
      clear.className = 'choice-custom-clear';
      clear.dataset.choiceNav = 'custom';
      clear.textContent = '清除自定义回复';
      clear.disabled = busy;
      clear.addEventListener('click', () => {
        entry.customs[entry.index] = '';
        entry.customOpen[entry.index] = false;
        renderChoicePanel();
      });
      customBlock.appendChild(clear);
    }
  }
  body.appendChild(customBlock);

  // 不再渲染「已选：…」摘要：选项选中态 + 自定义输入框已表达全部答案，摘要与按钮高亮重复。
  host.appendChild(body);

  const actions = document.createElement('div');
  actions.className = 'choice-actions';
  actions.hidden = entry.collapsed;
  if (entry.index > 0) {
    const back = document.createElement('button');
    back.type = 'button';
    back.className = 'choice-nav';
    back.dataset.choiceNav = 'prev';
    back.textContent = '上一题';
    back.disabled = busy;
    back.addEventListener('click', () => {
      entry.index -= 1;                        // 返回修改，已选保留
      renderChoicePanel();
    });
    actions.appendChild(back);
  }
  const skip = document.createElement('button');
  skip.type = 'button';
  skip.className = 'choice-nav';
  skip.dataset.choiceNav = 'skip';
  skip.textContent = choiceSkipped(entry, entry.index) ? '取消跳过' : '跳过';
  skip.title = choiceSkipped(entry, entry.index) ? '恢复本题（需要作答）' : '跳过本题（不写进发送内容）';
  skip.disabled = busy;
  skip.addEventListener('click', () => toggleChoiceSkip(entry, entry.index));
  actions.appendChild(skip);
  const hint = document.createElement('span');
  hint.className = 'choice-hint';
  hint.textContent = choiceHintText(entry, entry.index);
  actions.appendChild(hint);

  const go = document.createElement('button');
  go.type = 'button';
  go.className = 'choice-nav choice-nav-primary';
  go.dataset.choiceNav = last ? 'done' : 'next';
  go.textContent = last ? '完成' : '下一题';
  go.title = last
    ? '点「完成」后直接发送（输入框里已有的草稿会拼在答案前面）'
    : '进入下一题';
  go.disabled = busy || !choiceResolved(entry, entry.index);
  go.addEventListener('click', () => {
    if (last) {
      completeChoicePanel();
      return;
    }
    entry.index += 1;
    renderChoicePanel();
  });
  actions.appendChild(go);
  host.appendChild(actions);

  // 重建末尾再统一套一次总锁：折叠/翻题/局部刷新都不能改变「能不能作答」。
  syncChoicePanelLock();

  // 刚点开「自定义回复」：把焦点落进输入框（光标置尾），省得用户再点一次
  if (pendingChoiceCustomFocus === entry.index) {
    pendingChoiceCustomFocus = -1;
    const input = host.querySelector('.choice-custom-input');
    if (input) {
      input.focus();
      const end = input.value.length;
      try { input.setSelectionRange(end, end); } catch (_) { /* 个别输入类型不支持选区 */ }
    }
  }
}

export function showChoiceButtons(choices, choiceGroups = [], context = {}) {
  const conversationId = String(context.conversationId ?? state.conversationId ?? '');
  // 迟到的旧会话事件/旧渲染不能把面板挂到当前会话上（A 的题不得出现在 B）。
  if (conversationId !== String(state.conversationId || '')) return;
  const groups = normalizeChoiceGroups(choices, choiceGroups);
  if (!groups.length) {
    hideChoiceButtons();
    return;
  }
  const key = choiceKeyOf(conversationId, context.messageId);
  const known = choiceSelections.get(key);
  if (known?.done) return;                     // 已完成（答案已在输入框里）：重复事件/重渲染不再弹
  if (known) {
    // 同一来源重复同步：只更新数据，不重建已选状态（撤回多选后事件重放也不会被清空）。
    known.groups = groups;
    known.answers = groups.map((group, index) => choicePicked(known, index).filter((choiceIndex) => Number.isInteger(choiceIndex) && choiceIndex >= 0 && choiceIndex < group.choices.length));
    // 自定义回复与展开态按题号对齐：题目数变化时不越界、不串题。
    known.customs = groups.map((_, index) => String((known.customs || [])[index] ?? ''));
    known.customOpen = groups.map((_, index) => Boolean((known.customOpen || [])[index]));
    known.skipped = groups.map((_, index) => Boolean((known.skipped || [])[index]));
    if (known.index >= groups.length) known.index = groups.length - 1;
    if (known.index < 0) known.index = 0;
  } else {
    choiceSelections.set(key, { groups, answers: [], customs: [], customOpen: [], skipped: [], index: 0, collapsed: false, done: false });
    pruneChoiceSelections();
  }
  activeChoiceKey = key;
  renderChoicePanel();
  scrollToBottom();
}

/**
 * 只移除 DOM，不清内存：会话切换后切回来仍能接着答（整页刷新才真正丢弃）。
 * 同时清掉「当前显示绑定」——否则切到 B 后 activeChoiceKey 还指向 A，
 * 下一次普通发送的回滚会把 A 的题重绘到 B 上。
 */
export function hideChoiceButtons({ keepActive = false } = {}) {
  const existing = $('#choiceButtons');
  if (existing) existing.remove();
  if (!keepActive && !choicePendingSubmit) activeChoiceKey = '';
}

/** 提交路径①：本轮已带上面板的答案发出，先只隐藏不销毁（失败可回退）。 */
export function beginChoiceSubmit(source = null) {
  const conversationId = String(state.conversationId || '');
  const generation = conversationOpenGeneration();
  const key = String(source?.key || activeChoiceKey || '');
  if (!key || !choiceSelections.has(key)) { hideChoiceButtons(); return false; }
  if (choiceKeyConversation(key) !== conversationId) { hideChoiceButtons(); return false; }
  if (source && (String(source.conversationId || '') !== conversationId
      || Number(source.generation) !== generation)) return false;
  // 只有面板真的挂在本会话的输入区上才建立提交事务（普通消息不得拿无关 key 回滚）。
  const host = $('#choiceButtons');
  if (!host || host.dataset.choiceKey !== key) { hideChoiceButtons(); return false; }
  hideChoiceButtons({ keepActive: true });
  choicePendingSubmit = {
    key,
    conversationId,
    messageId: choiceKeyMessage(key),
    generation,
  };
  return true;
}

/** 提交路径②：请求被受理 → 原提交会话里的旧面板与其临时选择一起失效。 */
export function commitChoiceSubmit() {
  const pending = choicePendingSubmit;
  choicePendingSubmit = null;
  // 只删原提交所属会话的选择，不能用响应时的 state.conversationId 去删别的会话。
  const conversationId = pending?.conversationId || '';
  if (conversationId) {
    const prefix = `${conversationId}::`;
    [...choiceSelections.keys()].forEach((key) => {
      if (key.startsWith(prefix)) choiceSelections.delete(key);
    });
    if (activeChoiceKey.startsWith(prefix)) activeChoiceKey = '';
  }
}

/** 提交路径③：请求被拒（网络错误 / 409）→ 面板连答案一起还给用户（仅原视图）。 */
export function rollbackChoiceSubmit() {
  const pending = choicePendingSubmit;
  choicePendingSubmit = null;
  if (!pending) return;
  // 响应迟到或会话已切走：只恢复原会话缓存，不在当前页面挂旧面板，也不删当前会话缓存。
  if (String(state.conversationId || '') !== pending.conversationId
      || conversationOpenGeneration() !== pending.generation) return;
  if (!choiceSelections.has(pending.key)) return;
  activeChoiceKey = pending.key;
  renderChoicePanel();
}



export async function approveTool(confirmId, runId = state.chatRunId, allowRun = undefined) {
  const confirmEl = document.querySelector(`.tool-confirm[data-confirm-id="${CSS.escape(String(confirmId))}"]`);
  try {
    if (confirmEl) {
      confirmEl.querySelector('.tool-confirm-actions').innerHTML = '<div class="tool-confirm-status">正在提交确认…</div>';
    }
    const body = { run_id: runId, confirm_id: confirmId };
    // allow_run 只在确认卡明确给了选择时才发送：缺省由后端按「围栏来源 ⇒ 允许本轮继续」处理，
    // 老前端（不知道这个字段）行为不变。
    if (typeof allowRun === 'boolean') body.allow_run = allowRun;
    const response = await api('/api/tool/confirm', { method: 'POST', body });
    if (confirmEl && confirmEl.dataset.confirmState !== 'resolved') {
      confirmEl.dataset.confirmState = response.success ? 'processing' : 'resolved';
      confirmEl.querySelector('.tool-confirm-title').textContent = response.success ? '已确认' : '确认未受理';
      confirmEl.querySelector('.tool-confirm-status').textContent = response.success ? '已允许，工具正在执行，请等待结果' : `确认失败：${response.result}`;
    }
  } catch (error) {
    // 失败必须落回卡片（典型：确认已超时/被处理 → 409）——只 toast 会让卡片永远停在
    // 「正在执行...」，用户以为已批准、实际上什么都没发生。
    const actions = confirmEl?.querySelector('.tool-confirm-actions');
    if (actions) actions.innerHTML = `<div class="tool-confirm-status">确认失败：${escapeHtml(error.message)}</div>`;
    toast(`确认失败：${error.message}`);
  }
}

export async function rejectTool(confirmId, runId = state.chatRunId) {
  const confirmEl = document.querySelector(`.tool-confirm[data-confirm-id="${CSS.escape(String(confirmId))}"]`);
  try {
    if (confirmEl) {
      confirmEl.querySelector('.tool-confirm-actions').innerHTML = '<div class="tool-confirm-status">已拒绝</div>';
    }
    const response = await api('/api/tool/reject', {
      method: 'POST', body: { run_id: runId, confirm_id: confirmId },
    });
    if (confirmEl) confirmEl.querySelector('.tool-confirm-status').textContent = response.result || '已拒绝';
  } catch (error) {
    const actions = confirmEl?.querySelector('.tool-confirm-actions');
    if (actions) actions.innerHTML = `<div class="tool-confirm-status">操作失败：${escapeHtml(error.message)}</div>`;
    toast(`拒绝失败：${error.message}`);
  }
}

// 确认卡按钮事件委托：模块（ESM）作用域函数不能经内联 onclick 访问（全局查找 ReferenceError），
// 统一在模块内委托分派（import 绑定只读红线：不做跨文件赋值）。
document.addEventListener('click', (event) => {
  const button = event.target.closest('.tool-confirm-btn');
  if (!button || !button.dataset.confirmId) return;
  event.preventDefault();
  const confirmId = button.dataset.confirmId;
  const runId = button.dataset.runId || state.chatRunId;
  if (button.classList.contains('tool-confirm-reject')) {
    rejectTool(confirmId, runId);
  } else if (button.classList.contains('tool-confirm-approve')) {
    // data-allow-run 只在围栏确认卡上存在（"1" = 允许本轮继续；"0" = 仅这一次）。
    const flag = button.dataset.allowRun;
    approveTool(confirmId, runId, flag === undefined ? undefined : flag === '1');
  }
});

// 用量"请求明细"展开/收起（与确认卡同模式：data-* + 模块内委托）。
document.addEventListener('click', (event) => {
  const button = event.target.closest('[data-usage-toggle]');
  if (!button) return;
  const scope = button.closest('.usage-stream, .message-body');
  const box = scope && scope.querySelector('.usage-requests');
  if (!box) return;
  box.hidden = !box.hidden;
  button.setAttribute('aria-expanded', String(!box.hidden));
  const arrow = button.querySelector('.usage-toggle-arrow');
  if (arrow) arrow.textContent = box.hidden ? '▸' : '▾';
});

export function setBusy(busy) {
  state.chatBusy = busy;
  const mc = $('#messages');
  if (mc) mc.classList.toggle('conversation-running', busy);
  // 选择面板：运行中禁用答题，结束时按「是否已选/目标状态」恢复（单一判定见 choiceCanInteract）。
  syncChoicePanelLock();
  // 输入框的 disabled/placeholder 与发送按钮一律由 updateContextComposerLock /
  // updateSendButtonState 单点维护（含「上下文已满」与「正在编辑消息」两种锁定原因），
  // 此处不再写图标与停止态，统一交给 updateSendButtonState，避免覆盖目标级暂停。
  updateContextComposerLock(busy);
  updateDeepReasoningButton();
  updateUnloadModelButton();
  if (!busy && $('#runtimeStatus').textContent !== '执行失败') $('#runtimeStatus').textContent = '就绪';
}

export async function cancelCurrentRun() {
  if (goalBlocksChat()) { await changeGoal('pause'); return; }
  const openGeneration = conversationOpenGeneration();
  if (state.cancelRequested) return;
  const runId = String(state.chatRunId || '');
  const conversationId = String(state.runConversationId || state.conversationId || '');
  if (!runId && !conversationId) return;
  state.cancelRequested = true;
  state.cancelConversationId = conversationId;
  if (runId) state.cancelledRunIds.add(runId);
  state.checkRunEligible = false;
  clearRunReconnectTimers();
  detachRunConnection();
  state.runReconnectAt = 0;
  state.runAttempt = 0;
  state.runRecovering = false;
  setConnectionState('connected');
  clearCompactionIndicator();
  setBusy(true);
  $('#runtimeStatus').textContent = '正在停止';

  let terminalConfirmed = false;
  let failureMessage = '';
  try {
    let result = null;
    for (const delay of [0, 100, 250, 500, 1000]) {
      if (delay) await new Promise((resolve) => window.setTimeout(resolve, delay));
      try {
        result = await api('/api/chat/cancel', {
          method: 'POST', body: { run_id: runId, conversation_id: conversationId },
        });
        break;
      } catch (error) {
        // The initial /api/chat request and this fallback request are served by
        // different threads.  Before run_started there is a tiny window where
        // the conversation Run has not been committed yet.
        if (runId || error.status !== 404 || delay === 1000) throw error;
      }
    }
    const resolvedRunId = String(result?.run?.id || runId || '');
    if (resolvedRunId) state.cancelledRunIds.add(resolvedRunId);
    for (let attempt = 0; attempt < 100; attempt += 1) {
      const active = await api(`/api/runs?conversation_id=${encodeURIComponent(conversationId)}&active_only=1`);
      if (!(active.runs || []).length) {
        terminalConfirmed = true;
        break;
      }
      await new Promise((resolve) => window.setTimeout(resolve, 250));
    }
    if (!terminalConfirmed) throw new Error('服务端尚未确认任务已停止');
    await loadTasks();
    if (isConversationOpenCurrent(openGeneration, conversationId)) await openConversation(conversationId, { expectedGeneration: openGeneration });
  } catch (error) {
    console.debug('[naiba] cancel chat failed:', error.message);
    failureMessage = error.message;
  } finally {
    // 无论成功与否都必须把界面放回可操作状态：本地模型正在 prefill 时后端可能
    // 迟迟确认不了停止，而界面一旦停留在「回复进行中」，输入框与「分支 / 重新
    // 生成 / 新会话」三个救援入口会被永久挡住，用户只能重启应用（2026-09-14）。
    // 解锁后若后端其实仍在运行，再次发送会被 ACTIVE_RUN 拒绝并给出明确提示，
    // 比界面永久冻结可诊断得多。
    if (state.cancelConversationId === conversationId) {
      state.chatRunId = '';
      state.runConversationId = '';
      state.runSequence = 0;
      state.runRow = null;
      state.cancelRequested = false;
      state.cancelConversationId = '';
      state.checkRunEligible = false;
      setBusy(false);
    }
    if (failureMessage) toast(`停止任务失败：${failureMessage}`);
  }
}

// 显式刷新页面（内嵌 pywebview 无法 F5 时的退路，浏览器同样可用）。
// URL 中的 token 与对话/工作区状态由后端持久化，reload 后可恢复。
export function reloadPage() {
  if (state.runWatchdogTimer) stopRunWatchdog();
  if (state.elapsedTimer) clearElapsedStatus();
  window.location.reload();
}

// ============================================================
// Skill 快速引用（/ 索引 + 蓝色高亮 + 顶栏点击插入 + 发送解析）
// ============================================================
