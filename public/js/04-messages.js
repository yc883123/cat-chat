// ============================================================
// 04-messages.js —— 拆分自 public/app.js 第 1212-1501 行（阶段 5.1 按域拆分，跨文件引用零改动）
// ============================================================

import { $, agentAvatarEmoji, agentAvatarSrc, api, copyText, draggedFileCache, emptyStateElement, escapeHtml, notifyComposerChanged, setMemberRevisionDraft, state, toast } from "./01-core.js";
import { markdown } from "./02-markdown.js";
import { scanMarkdownBlocks } from "./02b-markdown-stream.js";
import { isHistoryAction } from "./02c-handoff.js";
import { activityMarkup, closeImageLightbox, fileChangesSummaryMarkup, fileUrl, folderIndexMarkup, handoffMarkup, mediaKind, mediaMarkup, mediaProductsMarkup, mediaTruncatedNotice, reasoningMarkup, remainingAttachments, skillMarkup, sourcesMarkup, toolMarkup, truncationNotice, updateContextComposerLock, updateContextUsage, updateSendButtonState, uploadedFileMarkup, usageMarkup } from "./03-media.js";
import { beginConversationNavigation, conversationOpenGeneration, isConversationOpenCurrent, openConversation, renderSidebar, syncCurrentConversation } from "./08-conversations.js";
import { attachmentChips, folderChips, folderChipsFromIndexes, folderIndexMetadata, renderPendingFiles } from "./10-upload.js";
import { hideChoiceButtons, sendMessage, showChoiceButtons } from "./12-chat-input.js";
import { hideSkillPopup, renderInputMirror, renderUserContent, resizeTextarea, updateSkillPopup } from "./13-skill-refs.js";
import { hideFilePopup } from "./16-file-refs.js";
import { isQueuedInterjection, renderRunGuidance } from "./18-interjections.js";
import { goalBlocksChat, goalDraftEnabled, guardGoalChat, setGoalDraftMode } from "./31-goals.js";
// 当前会话所用 Agent 的自定义头像 URL（没有则空串 → 回退到默认的「AI」圆标）。
// 与 currentAgentFixedSkillIds 同口径：会话绑定的 Agent 优先，失效时回退默认 Agent。
export function currentAgentAvatarUrl() {
  return agentAvatarSrc(currentAgent());
}

// 内置 Agent 的 emoji 头像（avatar 字段存字形而非文件名）；与上面的 URL 互斥。
export function currentAgentAvatarEmoji() {
  return agentAvatarEmoji(currentAgent());
}

function currentAgent() {
  const agents = state.bootstrap?.agents || [];
  const conversation = state.conversations.find((item) => item.id === state.conversationId);
  let agent = agents.find((item) => item.id === String(conversation?.agent_id || ''));
  if (!agent) agent = agents.find((item) => item.id === String(state.bootstrap?.default_agent_id || ''));
  return agent;
}

function currentAgentName() {
  const name = String(currentAgent()?.name || '').trim();
  return name || 'AI 助手';
}

function formatMessageHeaderTime(ms) {
  const date = new Date(Number(ms) || 0);
  if (!date.getTime()) return '';
  const pad = (n) => String(n).padStart(2, '0');
  const now = new Date();
  const sameDay = date.getFullYear() === now.getFullYear()
    && date.getMonth() === now.getMonth()
    && date.getDate() === now.getDate();
  const hm = `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  return sameDay ? hm : `${date.getMonth() + 1}/${date.getDate()} ${hm}`;
}

// 内置默认种子模板（设置页留空时回退用它）；占位符：{handoff_path} / {task_count} / {task_list}
export const DEFAULT_CONTEXT_RESET_SEED = [
  '上一段会话已交接，交接文档：{handoff_path}',
  '请先读取该交接文档再继续。',
  '[后台任务] 当前仍有 {task_count} 个任务在运行：',
  '{task_list}',
].join('\n');

// 按分割线标记渲染「新会话」种子消息：没有后台任务时，含占位符的整行自动去掉。
export function contextResetSeedText(info = {}) {
  const template = String(state.bootstrap?.settings?.context_reset_seed_template || '').trim()
    || DEFAULT_CONTEXT_RESET_SEED;
  const tasks = Array.isArray(info.tasks) ? info.tasks : [];
  const taskList = tasks.map((task) => {
    const kind = String(task.kind || '');
    const status = String(task.status || '');
    const suffix = kind || status ? `（${kind}${kind && status ? '，' : ''}${status}）` : '';
    return `- ${String(task.id || '')}${suffix}${task.title ? `：${task.title}` : ''}`;
  }).join('\n');
  return template.split('\n')
    .filter((line) => !((line.includes('{task_count}') || line.includes('{task_list}')) && !tasks.length))
    .map((line) => line
      .replaceAll('{handoff_path}', String(info.handoff_path || ''))
      .replaceAll('{task_count}', String(tasks.length))
      .replaceAll('{task_list}', taskList))
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

// 把种子消息填进输入框——**不自动发送**，由用户确认/编辑后点发送。
export function fillContextResetSeed(info = {}) {
  const text = contextResetSeedText(info);
  const input = $('#messageInput');
  if (!input || !text) return false;
  input.value = text;
  // 程序化写值不会触发 input 事件 ⇒ 高度与镜像层必须自己补（§九.128 同族）：漏了这两行，
  // 多行种子消息会被塞进一行高的框里（正文看不见），`/ref` 高亮也不显示。
  resizeTextarea();
  renderInputMirror();
  notifyComposerChanged(input);
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
  return true;
}

// 「新会话」分割条：标在**某条消息**的 metadata 上（`session_start`），渲染在该消息正下方。
// 语义 = 此线以上的消息不再进入模型上下文，线以下的消息仍在上下文里；聊天记录一条不删。
// 兼容遗留形态：早期版本用独立的 role=session 标记行，这里照旧渲染成同款分隔条。
export function sessionDividerElement(message) {
  const legacyRow = message.role === 'session';
  const info = (message.metadata || {}).session_start || {};
  const at = Number(info.at || message.created_at || 0);
  const time = at ? new Date(at).toLocaleString('zh-CN', { hour12: false }) : '';
  const source = String(info.source || 'manual') === 'tool' ? '模型重置' : '手动';
  const handoff = String(info.handoff_path || '');
  const seedButton = message.id && (handoff || String(info.source || '') === 'tool')
    ? `<button type="button" class="session-divider-seed" data-fill-reset-seed="${escapeHtml(message.id)}" title="把「新会话」种子消息填进输入框（可编辑后再发送）">填入种子消息</button>`
    : '';
  const row = document.createElement('article');
  row.className = 'message-row session-divider';
  row.dataset.messageId = message.id || '';
  row.dataset.sessionDivider = message.id || '';
  // 注意：这里是 DOM 属性赋值（不是 innerHTML），不能 escapeHtml——转义后的 &quot; 会被
  // dataset 原样读出，JSON.parse 直接失败（实测：种子消息里路径变空）。
  row.dataset.resetSeedInfo = JSON.stringify(info);
  row.innerHTML = `
    <div class="session-divider-bar" title="此线以上的消息不再进入模型上下文；下方消息仍保留在上下文中（聊天记录全部保留）">
      <span class="session-divider-line" aria-hidden="true"></span>
      <span class="session-divider-label">新会话${legacyRow ? '开始' : ''} · ${escapeHtml(source)}${time ? ` · ${escapeHtml(time)}` : ''}</span>
      <span class="session-divider-line" aria-hidden="true"></span>
      ${seedButton}
      ${message.id ? '<button type="button" class="session-divider-cancel" data-cancel-session-start title="撤销这条分割线：此线以上的消息重新进入模型上下文">撤销</button>' : ''}
    </div>
    <div class="session-divider-hint">此线以上不再进入模型上下文${handoff ? ` · 交接文档：${escapeHtml(handoff)}` : ''}</div>`;
  return row;
}

// 整理卡放在被整理区间最后一条消息下方，可展开核对模型摘要或本地摘录、撤销整理。
export function compactionCardElement(message) {
  const info = (message.metadata || {}).compaction || (message.metadata || {}).trace_view || {};
  const at = Number(info.at || message.created_at || 0);
  const time = at ? new Date(at).toLocaleString('zh-CN', { hour12: false }) : '';
  const summary = String(info.summary || '');
  const region = Number(info.region_messages || 0);
  const freed = Number(info.freed_est || 0);
  // 本地估算可能包含超出窗口的完整工具记录，直接展示摘录大小，避免「节省」超过窗口。
  const tokenDetail = info.generator === 'local-extract' && info.context_tokens_after > 0
    ? ` · 摘录约 ${Number(info.context_tokens_after).toLocaleString()} tokens`
    : freed ? ` · 约省 ${freed} tokens` : '';
  // 原生整理保存的是模型检查点，用户看到的工作摘录由本地生成。
  const native = info.generator === 'responses-v2';
  const recovery = info.generator === 'local-recovery';
  const label = native ? '已原生整理 · 本地工作摘录'
    : recovery ? '已用本地摘录应急恢复，部分细节可能省略'
      : info.generator === 'local-extract' ? '上下文已本地精简' : '上下文已整理';
  const modelName = String(info.model_name || '');
  const modelLine = native ? '这里显示本地保留的工作摘录，不能查看模型的原生整理内容；'
    : recovery ? '上下文空间不足，已用本地摘录继续，重要细节请对照原记录核实；'
      : ['model-summary', 'smart-summary'].includes(info.generator)
        ? `这段交接总结由${modelName ? `「${escapeHtml(modelName)}」` : '当前模型'}生成，整理后原样复用、不会每轮重写；`
        : '这段摘要由本地抽取生成；';
  const row = document.createElement('article');
  row.className = 'message-row compaction-card';
  row.dataset.messageId = message.id || '';
  row.dataset.compactionCard = message.id || '';
  row.innerHTML = `
    <details class="compaction-details">
      <summary class="compaction-summary">
        <span class="compaction-label">${label}${time ? ` · ${escapeHtml(time)}` : ''}</span>
        <span class="compaction-meta">${region ? `较早的 ${region} 条消息` : '较早消息'}${tokenDetail}</span>
      </summary>
      <div class="compaction-body">${escapeHtml(summary) || '（摘要为空）'}</div>
      <p class="compaction-hint">${modelLine}上方聊天记录一条没删。</p>
      ${message.id ? '<button type="button" class="compaction-cancel" data-cancel-compaction title="撤销整理：被整理的旧消息重新进入模型上下文（下一轮会重建一次缓存）">撤销整理</button>' : ''}
    </details>`;
  return row;
}

// 该消息下方是否要跟一张整理卡（与「新会话」分割线互不冲突：两种标记可以同时存在）。
export function compactionAfter(message) {
  if (!message || message.role === 'session') return null;
  const info = (message.metadata || {}).compaction || (message.metadata || {}).trace_view;
  if (!info || typeof info !== 'object' || !String(info.summary || '').trim()) return null;
  return compactionCardElement(message);
}

// 该消息下方是否要跟一条分割线（遗留标记行由 messageElement 直接渲染，不在此列）。
export function sessionDividerAfter(message) {
  if (!message || message.role === 'session') return null;
  return (message.metadata || {}).session_start ? sessionDividerElement(message) : null;
}

// 就地替换一条消息，并按需在其下方补上分割线（终态事件渲染路径复用）。
export function replaceWithMessage(target, message, temporary = false) {
  const element = messageElement(message, temporary);
  target.replaceWith(element);
  const divider = sessionDividerAfter(message);
  if (divider) element.insertAdjacentElement('afterend', divider);
  const card = compactionAfter(message);
  if (card) (divider || element).insertAdjacentElement('afterend', card);
  return element;
}

// 后台等待状态卡：挂在原助手回复下方。只展示真实状态与可执行动作，
// 不用「任务已完成」替代自动回复是否真的派发过。
export function jobWaitMarkup(wait) {
  if (!wait || typeof wait !== 'object' || !wait.wait_id) return '';
  const id = escapeHtml(String(wait.wait_id));
  const state = String(wait.state || '');
  const reason = escapeHtml(String(wait.reason || ''));
  let label = '';
  let actions = '';
  if (state === 'waiting' || state === 'registered' || state === 'ready' || state === 'dispatched') {
    label = state === 'dispatched' ? '后台任务已结束，正在回复结果' : '等待后台任务完成，完成后回复';
    actions = `<button data-job-wait-stop="${id}" title="只取消自动回复；后台任务本身仍在任务面板里，可在那里停止">停止等待</button>`;
  } else if (state === 'completed') {
    label = '后台任务已结束，结果见后续回复';
  } else if (state === 'cancelled') {
    label = reason ? `已停止等待：${reason}` : '已停止等待';
  } else if (state === 'expired' || state === 'needs_attention') {
    label = reason ? `自动回复已暂停：${reason}` : '自动回复已暂停';
    actions = `<button data-job-wait-continue="${id}" title="只重新核对已有任务结果，不会重新生成或重新执行">继续查看结果</button>`;
  } else {
    return '';
  }
  return `<div class="job-wait-card" data-job-wait="${id}" data-state="${escapeHtml(state)}">`
    + `<span class="job-wait-label">${label}</span>${actions}</div>`;
}

export async function jobWaitAction(waitId, action) {
  if (!waitId) return;
  try {
    await api(`/api/job-waits/${encodeURIComponent(waitId)}/${action === 'continue' ? 'continue' : 'cancel'}`, {
      method: 'POST',
      body: {},
    });
    toast(action === 'continue' ? '已重新核对任务结果' : '已停止等待');
    await syncCurrentConversation();
  } catch (error) {
    toast(`操作失败：${error.message}`);
  }
}

// 用回复原文拆分，渲染后的列表在 textContent 里已经没有编号了。
function batchPromptItems(content) {
  const text = String(content || '').replace(/\r\n?/g, '\n');
  const entries = [];
  let current = null;
  for (const line of text.split('\n')) {
    const marker = line.match(/^\s*(?:\d+(?:[、．)）]|\.(?!\d))\s*|[-*+•]\s+)(.*)$/u);
    if (marker) {
      current = [marker[1]];
      entries.push(current);
    } else if (!line.trim() || /^\s*(?:#{1,6}\s|```)/.test(line)) {
      current = null;
    } else if (current) {
      current.push(line);
    }
  }
  const parts = entries.length ? entries.map((lines) => lines.join('\n')) : text.split(/\n[ \t]*\n/);
  return parts.map((part) => part.trim())
    .filter((prompt) => /\S\s*\S\s*\S/u.test(prompt) && !/^#{1,6}\s[^\n]*$/.test(prompt))
    .map((prompt, index) => ({ no: index + 1, head: '', prompt }));
}

export function sendMessageToComfyui(content) {
  const items = batchPromptItems(content);
  if (!items.length) {
    toast('没识别出提示词列表，可以手动复制粘贴');
    return;
  }
  document.dispatchEvent(new CustomEvent('naiba:batch-items-handoff', { detail: { source: 'chat', items } }));
}

export function messageElement(message, temporary = false, {
  auxConversationId = '',
  mediaView = null,
  crewAuthor = null,
  genuiMessageId = message.id,
} = {}) {
  if (message.role === 'session') return sessionDividerElement(message);
  const row = document.createElement('article');
  row.className = `message-row ${message.role}`;
  row.dataset.messageId = message.id || '';
  row.dataset.conversationId = crewAuthor ? '' : String(auxConversationId || state.conversationId || '');
  const memberActions = !!state.memberConversationId && !auxConversationId && !crewAuthor;
  const metadata = message.metadata || {};
  row.__messageMetadata = metadata;
  if (Array.isArray(metadata.attachments)) {
    metadata.attachments.forEach((attachment) => {
      if (attachment.cache_missing) return;
      const source = attachment.source || attachment.path;
      if (source && mediaKind(source, attachment.name) === 'image') preloadDraggedFile(source, attachment.name);
    });
  }
  if (message.role === 'user') {
    const supervised = metadata.supervised_source;
    const supervisedLabel = supervised && typeof supervised === 'object' && supervised.thread_id
      ? `<div class="supervised-message-source" data-supervised-thread="${escapeHtml(supervised.thread_id)}">任务总管 · 自动续办 · 第 ${Math.max(1, Number(supervised.round) || 1)} 轮</div>`
      : '';
    // 后台任务结果：程序派发的输入，不是用户刚发的新消息——显式标来源。
    const waitSource = metadata.job_wait_source;
    const waitSourceLabel = waitSource && typeof waitSource === 'object'
      ? `<div class="supervised-message-source" data-job-wait-source="${escapeHtml(String(waitSource.wait_id || ''))}">后台任务结果 · 自动回复</div>`
      : '';
    // 「编辑」（破坏性：截断这条提问及其之后）在前，「分支」（非破坏性）居中，「删除」最后——
    // 编辑最常用，删除破坏性最强（因此排在末尾，且带分级确认框）。
    const userText = metadata.display_content || message.content;
    if (memberActions || crewAuthor) row.__copyText = userText || '';
    const actions = memberActions
      ? '<div class="message-actions"><button data-copy-message>复制</button></div>'
      : message.id && !crewAuthor
      ? '<div class="message-actions">'
        + '<button data-edit-message title="编辑这条提问并从这里重新发送（其后的消息会被删除）">编辑</button>'
        + '<button data-branch-message title="从这条消息分支到新会话继续">分支</button>'
        + '<button data-delete-message title="删除这条提问（可只删这一条，或连同 AI 回复整轮删除；10 秒内可撤销）">删除</button>'
        + '</div>'
      : '';
    row.innerHTML = `<div class="message-body">${supervisedLabel}${waitSourceLabel}${renderUserContent(userText)}${uploadedFileMarkup(metadata.attachments)}${folderIndexMarkup(metadata.folder_indexes)}</div>${actions}`;
  } else {
    const abortedBadge = metadata.aborted
      ? '<span class="aborted-badge">已中止</span>'
      : metadata.partial ? '<span class="aborted-badge">未完成</span>' : '';
    // 只有已收尾的助手正文能接上卡片操作，思考、隐藏副本及未完成回复保留为代码。
    const genuiConversationId = String(auxConversationId || state.conversationId || '');
    const allowGenui = !crewAuthor && message.role === 'assistant' && !temporary && !message.pending
      && !metadata.aborted && !metadata.partial && genuiConversationId && (auxConversationId || genuiMessageId);
    if (allowGenui) {
      row.dataset.genuiConversationId = genuiConversationId;
      row.dataset.genuiMessageId = String(genuiMessageId || '');
    }
    const display = mediaView || metadata;
    const activity = Array.isArray(display.activity) ? display.activity : [];
    // 自定义头像：用该 Agent 的会话把默认「AI」圆标换成上传的图片（已中心裁切成正方形）。
    // 智能主对话固定使用出厂身份，不能把专业模式的自定义称呼或头像套到它身上。
    const smartAuthor = !crewAuthor && !auxConversationId && state.smartConversation;
    const avatarUrl = crewAuthor ? agentAvatarSrc(crewAuthor) : smartAuthor ? '' : currentAgentAvatarUrl();
    const avatarEmoji = crewAuthor ? agentAvatarEmoji(crewAuthor) : smartAuthor ? '' : currentAgentAvatarEmoji();
    const avatarHtml = avatarUrl
      ? `<img class="message-avatar message-avatar-img" src="${escapeHtml(avatarUrl)}" alt="">`
      : (avatarEmoji
        ? `<div class="message-avatar message-avatar-emoji">${escapeHtml(avatarEmoji)}</div>`
        : '<div class="message-avatar">AI</div>');
    const agentName = smartAuthor ? '全能助手' : crewAuthor?.name || currentAgentName();
    // 交接卡（assign/return/history）：作者名给卡片左侧身份用；成员名按拍板只显示 ID。
    const cardOptions = { genui: allowGenui, authorName: agentName };
    const activityHtml = activity.length ? activityMarkup(activity, cardOptions) : '';
    const activityHasProse = activity.some((item) => item && item.type === 'prose');
    const reasoningToolHtml = activityHtml || (reasoningMarkup(metadata.reasoning) + toolMarkup(display.tool_runs, cardOptions));
    // 当 activity 已内嵌正文（prose 条目）时，正文按时间交错展示，不再在末尾重复渲染；
    // 末尾的 answer-content 仅保留用于复制/检索（隐藏），避免与时间线重复。
    const hideBottomContent = activityHasProse && !temporary;
    // 没有 activity 的助手消息（后台任务写回的中间回复）也可能整段是动作 JSON：
    // 与 activity.prose 共用交接卡，解析失败仍走下面的 markdown。
    const bottomHandoff = (!temporary && !hideBottomContent)
      ? handoffMarkup(message.content, { authorName: agentName, ts: message.created_at })
      : '';
    // 媒体就地内嵌在工具调用处（toolRunMarkup 自带）；末尾网格只渲染"没有就地归属"的
    // 附件——新消息的附件都在 run.media 里（集合命中→不重复渲染），旧会话没有 run.media
    // （集合为空→末尾网格照旧），两条渲染路径互不打架。
    const bottomAttachments = remainingAttachments(display);
    const headerTime = temporary ? '' : formatMessageHeaderTime(message.created_at);
    // 「新会话」分割线入口：紧挨「复制」右侧（只有已落库的完整回复才有 id，流式临时气泡不给）。
    const sessionButton = !memberActions && !crewAuthor && (!temporary && message.id)
      ? `<button data-session-start-after="${escapeHtml(message.id)}" title="在这条回复之后划一条分割线：此线以上的消息不再进入模型上下文（下方消息仍在上下文中，聊天记录全部保留）">新会话</button>`
      : '';
    // 「重新生成」入口：夹在「复制」与「新会话」之间（操作区顺序 复制 → 重新生成 → 新会话）。
    // 显示条件与「新会话」同口径（!temporary && message.id），因此「已中止 / 未完成」的回复同样有按钮
    // ——那正是最常见的真实场景。
    const regenerateButton = !memberActions && !crewAuthor && (!temporary && message.id)
      ? `<button data-regenerate-message="${escapeHtml(message.id)}" title="用同一条提问重新生成这条回复（前面的对话历史保持不变）">重新生成</button>`
      : '';
    // 「删除」夹在「重新生成」与「新会话」之间（操作区顺序 复制 → 重新生成 → 删除 → 新会话）。
    const deleteButton = !memberActions && !crewAuthor && (!temporary && message.id)
      ? `<button data-delete-message title="删除这条回复（保留提问；10 秒内可撤销）">删除</button>`
      : '';
    const usageHtml = temporary ? '' : usageMarkup({ ...(metadata.usage || {}), performance: metadata.performance || metadata.usage?.performance }, message.created_at);
    const sendToComfyui = !memberActions && !crewAuthor && !auxConversationId && !temporary && message.id && message.role === 'assistant';
    if (sendToComfyui) row.__batchPromptText = message.content || '';
    const batchButton = sendToComfyui
      ? '<button type="button" data-send-to-comfyui title="把这条回复里的提示词带到造梦机批量生成，不会自动提交">发送到造梦机</button>'
      : '';
    const footerHtml = temporary
      ? ''
      : `<div class="message-footer">${usageHtml}<div class="message-actions"><button data-copy-message>复制</button>${regenerateButton}${deleteButton}${sessionButton}${batchButton}</div></div>`;
    row.innerHTML = `
      <div class="message-card">
        <div class="message-header">
          ${avatarHtml}
          <span class="message-author">${escapeHtml(agentName)}</span>
          ${abortedBadge}
          ${temporary ? '<div class="run-activity activity">正在准备</div>' : (headerTime ? `<time class="message-time">${escapeHtml(headerTime)}</time>` : '')}
        </div>
        <div class="message-body">
          ${skillMarkup(metadata.skills)}
          ${reasoningToolHtml}
          <div class="answer-content" data-raw="" ${hideBottomContent ? 'style="display:none"' : ''}>${temporary ? '' : (bottomHandoff || markdown(message.content, true, { genui: allowGenui && !hideBottomContent }))}</div>
          ${temporary ? '' : truncationNotice(metadata.truncated)}
          ${temporary ? '' : jobWaitMarkup(metadata.job_wait)}
          ${temporary ? '' : sourcesMarkup(metadata.sources)}
          ${mediaMarkup(bottomAttachments)}
          ${bottomAttachments.length ? mediaTruncatedNotice(metadata.attachments_truncated) : ''}
          ${temporary ? '' : mediaProductsMarkup(metadata)}
          ${temporary ? '' : fileChangesSummaryMarkup(metadata.files)}
          ${footerHtml}
        </div>
      </div>`;
  }
  return row;
}

export function preloadDraggedFile(source, name = '') {
  const url = new URL(fileUrl(source), location.href).href;
  if (draggedFileCache.has(url)) return;
  fetch(url).then((response) => response.ok ? response.blob() : Promise.reject(new Error('image fetch failed')))
    .then((blob) => draggedFileCache.set(url, new File([blob], name || 'image' + (blob.type ? '.' + blob.type.split('/')[1] : ''), { type: blob.type })))
    .catch(() => {});
}

// 编辑时把完整的底部 composer-wrap 原节点移动到用户气泡中。这样输入框、@/Skill
// 弹层、附件列表、粘贴/拖放上传和发送按钮都继续使用原有事件绑定。
// 同一时刻最多一个编辑框，退出前必须先把原节点归位。
//
// resume = true 是「重渲染前的归位」：只把节点搬回底部，**保留 stash 与占位锚点**（渲染后要按
// `[data-message-id]` 复挂回新生成的气泡），既不还原草稿也不清 stash。原因见 renderMessages：
// replaceChildren 会连坐销毁搬进气泡的 composer-wrap，所以必须先归位、再渲染、最后复挂。
function restoreInlineComposer({ restoreDraft = false, resume = false } = {}) {
  const stash = state.editComposerStash;
  const wrap = document.querySelector('.composer-wrap.is-inline-edit') || stash?.wrap;
  if (!stash || !wrap) return;
  const parent = stash.parent;
  if (parent) {
    if (stash.nextSibling && stash.nextSibling.parentNode === parent) parent.insertBefore(wrap, stash.nextSibling);
    else parent.appendChild(wrap);
  }
  wrap.hidden = false;
  wrap.classList.remove('is-inline-edit');
  wrap.querySelector('.edit-composer-header')?.remove();
  stash.row?.querySelector('.edit-composer-header')?.remove();
  if (resume) return;
  if (stash.placeholder && stash.placeholder.parentNode) stash.placeholder.remove();
  if (restoreDraft) {
    state.pendingFiles = (stash.files || []).map((file) => ({ ...file }));
    const input = $('#messageInput');
    if (input) input.value = String(stash.text || '');
    renderPendingFiles();
    resizeTextarea();
    renderInputMirror();
    updateSkillPopup();
    notifyComposerChanged(input);
  }
  state.editComposerStash = null;
}

function applyEditingState(row) {
  const editing = Boolean(row);
  if (!editing) {
    const previousRow = state.editComposerStash?.row;
    restoreInlineComposer();
    previousRow?.classList.remove('is-editing');
  }
  state.editingMessageId = editing ? String(row.dataset.messageId || '') : '';
  row?.classList.toggle('is-editing', editing);
  document.body.classList.toggle('is-editing-message', editing);
  updateContextComposerLock(state.chatBusy);
}

// 找到当前移动到消息气泡里的完整输入区。
function activeEditPair() {
  const textarea = $('#messageInput');
  const row = textarea ? textarea.closest('.message-row') : null;
  return state.editingMessageId && textarea && row ? { textarea, row } : null;
}

// 确认编辑：先保存编辑态附件，再把 composer 归位，随后交给共用重发。
function submitEdit(row, textarea) {
  const value = String(textarea?.value ?? '');
  hideSkillPopup();
  hideFilePopup();
  // 编辑框里可能同时有普通附件与文件夹 chip：附件照旧、文件夹走各自的通道（目录路径不能
  // 当附件发给模型），否则 submit 会把目录混进 attachments 里当文件发。
  const attachments = attachmentChips()
    .map(({ name, path, size, thumb_path }) => ({ name, path, size, thumb_path }));
  const folders = folderChips().map(folderIndexMetadata);
  const stash = state.editComposerStash;
  const draftBeforeEdit = stash ? { text: stash.text, files: stash.files } : null;
  restoreInlineComposer();
  row.classList.remove('is-editing');
  applyEditingState(null);
  const body = row.querySelector('.message-body');
  if (body) body.textContent = value;
  confirmEditMessage(row, value, attachments, folders, draftBeforeEdit);
}

// 取消编辑：恢复进入编辑前的底部草稿与附件，再重新渲染当前会话。
export function cancelActiveEdit() {
  const row = state.editComposerStash?.row;
  hideSkillPopup();
  hideFilePopup();
  restoreInlineComposer({ restoreDraft: true });
  row?.classList.remove('is-editing');
  applyEditingState(null);
  if (state.conversationId) void openConversation(state.conversationId, { expectedGeneration: conversationOpenGeneration() }).catch(error => toast(error.message));
}

// 底部「发送」按钮在编辑态下的回调：不发新消息，改为确认上面的编辑框。
export function confirmActiveEdit() {
  const pair = activeEditPair();
  if (!pair) {
    applyEditingState(null);
    return false;
  }
  submitEdit(pair.row, pair.textarea);
  return true;
}

// 把 composer-wrap 原节点挂进 row 的气泡并回填文字/附件。「首次进入编辑」与「重渲染后复挂」
// 共用此处，避免两条路径逻辑漂移（复挂漏一步就会出现"输入框在、附件没了/按钮没变"半残状态）。
// wrap 必须由调用方传入：进入编辑后底部还留着一个 `composer-wrap edit-placeholder` 空锚点，
// 且它被插在真 composer **前面**，再查一次 `.composer-wrap` 会抓到那个空 div（派生的坑）。
// 复挂时 stash 必须还在：把它的 row 指向新生成的那一行，取消/确认才认得出新气泡。
function mountEditComposer(row, { wrap, text = '', files = [] } = {}) {
  const body = row?.querySelector('.message-body');
  const textarea = $('#messageInput');
  if (!body || !wrap || !textarea) return false;
  body.replaceChildren();
  const header = document.createElement('div');
  header.className = 'edit-composer-header';
  header.innerHTML = '<span>正在编辑此消息</span><button type="button" class="control-button" data-edit-cancel>取消</button>';
  body.append(wrap, header);
  wrap.classList.add('is-inline-edit');
  state.pendingFiles = (files || []).map((file) => ({ ...file }));
  textarea.value = String(text ?? '');
  if (state.editComposerStash) state.editComposerStash.row = row;
  renderPendingFiles();
  applyEditingState(row);
  resizeTextarea();
  renderInputMirror();
  notifyComposerChanged(textarea);
  header.querySelector('[data-edit-cancel]').addEventListener('click', cancelActiveEdit);
  return true;
}

export function startEditMessage(row) {
  if (state.messageEditPendingIds?.has(String(state.conversationId || ''))) {
    toast('正在应用上一条编辑，请稍后再编辑消息');
    return;
  }
  if (guardGoalChat()) return;
  if (!row) return;
  // 历史消息的编辑重发仍是普通聊天，不能把底部 GOAL 草稿标签带入重发。
  if (goalDraftEnabled()) setGoalDraftMode(false);
  // #composerForm：移动真实表单节点，不复制它，确保既有事件监听与 @/附件行为全部保留。
  if (state.editingMessageId) cancelActiveEdit();
  const body = row.querySelector('.message-body');
  // 排除 edit-placeholder 占位锚点（它也是 .composer-wrap，且在文档顺序里排在前面）。
  const wrap = document.querySelector('.composer-wrap:not(.edit-placeholder)');
  if (!body || !wrap) return;
  // 提取纯文本内容（不含附件标记）。带 /ref 引用的消息优先回填原始 display_content（含引用的原文），
  // 否则退到 DOM 文本/rawContent。
  const displayContent = row.__messageMetadata?.display_content;
  const textContent = body.childNodes[0]?.textContent ?? body.textContent;
  const currentText = (displayContent !== undefined && displayContent !== '')
    ? displayContent
    : (row.dataset.rawContent || textContent.trim());
  const attachments = row.__messageMetadata?.attachments || [];
  if (attachments.some(file => file.cache_missing)) toast('已跳过不可用的附件。如需保留，请重新上传。');
  const placeholder = document.createElement('div');
  placeholder.className = 'composer-wrap edit-placeholder';
  placeholder.hidden = true;
  wrap.parentNode?.insertBefore(placeholder, wrap);
  state.editComposerStash = {
    wrap,
    row,
    placeholder,
    parent: wrap.parentNode,
    nextSibling: wrap.nextSibling,
    text: $('#messageInput')?.value || '',
    files: (state.pendingFiles || []).map((file) => ({ ...file })),
  };
  row.dataset.rawContent = currentText;
  // 文件夹索引同 attachments 一起回填：只回填附件会让"编辑后重发"悄悄丢掉那份目录清单
  // （模型上看不见这个目录了，而气泡上还印着它）。
  const files = [
    ...attachments.filter(file => !file.cache_missing).map((file) => ({ ...file, existingAttachment: true })),
    ...folderChipsFromIndexes(row.__messageMetadata?.folder_indexes),
  ];
  if (!mountEditComposer(row, { wrap, text: currentText, files })) return;
  const textarea = $('#messageInput');
  textarea.focus();
  textarea.setSelectionRange(textarea.value.length, textarea.value.length);
}

// 编辑被强制结束（被编辑的消息没了 / 换了会话）：把「进入编辑前暂存的底部草稿」还回底部输入框。
// 这是与旧行为的关键差别——以前是静默丢弃，用户改到一半的内容直接消失。
function exitEditWithDraft() {
  if (!state.editingMessageId && !state.editComposerStash) return;
  const stash = state.editComposerStash;
  const row = stash?.row;
  const hadDraft = Boolean(String(stash?.text || '').trim()) || Boolean((stash?.files || []).length);
  hideSkillPopup();
  hideFilePopup();
  restoreInlineComposer({ restoreDraft: true });
  row?.classList.remove('is-editing');
  applyEditingState(null);
  toast(hadDraft ? '编辑已取消，草稿已还原到底部输入框' : '编辑已取消');
}

// 重渲染前的编辑态分流。返回 null（本次不复挂）或复挂快照。
//   · 同会话刷新（轮询 syncCurrentConversation / 重新打开当前会话）且被编辑消息仍在
//     → 只归位、保 stash，等渲染后把 composer 复挂回新气泡：编辑框、改过的字、附件全都在。
//   · 被编辑消息已不存在（被截断/删除）或换了会话 → 退出编辑并还原草稿（exitEditWithDraft）。
// **顺序是硬要求**：replaceChildren 会连坐销毁搬进气泡的 composer-wrap，必须先归位再渲染。
function prepareEditRerender(list, switched) {
  if (!state.editingMessageId) return null;
  const stash = state.editComposerStash;
  const textarea = $('#messageInput');
  const messageId = state.editingMessageId;
  const stillThere = !switched && list.some((message) => String(message?.id || '') === messageId);
  if (stillThere && stash && textarea) {
    const snapshot = {
      messageId,
      text: String(textarea.value ?? ''),
      files: (state.pendingFiles || []).map((file) => ({ ...file })),
      selection: [textarea.selectionStart, textarea.selectionEnd],
      focused: document.activeElement === textarea,
    };
    restoreInlineComposer({ resume: true });
    return snapshot;
  }
  exitEditWithDraft();
  return null;
}

// 渲染后把 composer 复挂回（可能是新生成的）那条消息行。
// 懒加载窗口里没有它时先向前扩窗口；实在拿不到就按「退出编辑」兜底——草稿仍不会丢。
function resumeEditComposer(snapshot) {
  if (!snapshot) return;
  const container = $('#messages');
  const findRow = () => {
    const rows = container ? container.querySelectorAll('.message-row[data-message-id]') : [];
    for (const row of rows) if (row.dataset.messageId === snapshot.messageId) return row;
    return null;
  };
  let row = findRow();
  if (!row) {
    const index = (state.messages || []).findIndex((message) => String(message?.id || '') === snapshot.messageId);
    if (index >= 0 && ensureMessageRendered(index)) row = findRow();
  }
  if (!row || !state.editComposerStash) {
    exitEditWithDraft();
    return;
  }
  if (!mountEditComposer(row, { wrap: state.editComposerStash.wrap, text: snapshot.text, files: snapshot.files })) {
    exitEditWithDraft();
    return;
  }
  const textarea = $('#messageInput');
  if (textarea && snapshot.focused) {
    textarea.focus();
    try { textarea.setSelectionRange(snapshot.selection[0], snapshot.selection[1]); } catch (_) { /* 选区越界时忽略 */ }
  }
}

// 共用重发：截断到某条用户消息、恢复它的附件、回到输入框并发送。
// 「编辑后确认」与「重新生成」截断位置完全相同（都落在那条 user 消息上），只是文本不同，因此共用此处：
//   - 编辑 → text 用编辑框里的新内容
//   - 重新生成 → text 用该提问的原文（原样重发，不改字）
// 截断走 /api/messages/edit：它只接受 role == "user" 的 id，随即删除该消息及其之后所有消息，并回传原附件。
// 放行口径与 sendChatMessage/submit_chat 一致：**文字与可用附件至少有一个**——纯附件轮次
// （只发文件/图片、不写字）同样可以重发；只传空文字又无附件才拒绝。
export async function resendFromUserMessage(userMessageId, text, { successText = '已从该消息重开，编辑点之前的上下文将复用缓存', errorPrefix = '重发', attachments = [], attachmentsOverride = null, folderIndexes = [], draftBeforeEdit = null } = {}) {
  if (guardGoalChat()) return false;
  if (goalDraftEnabled()) setGoalDraftMode(false);
  // 编辑/重发最终仍走同一条输入管线：notifyComposerChanged(input) 会刷新镜像、引用弹层与发送状态。
  const content = String(text ?? '').trim();
  const knownAttachments = Array.isArray(attachments) ? attachments : [];
  const knownFolders = Array.isArray(folderIndexes) ? folderIndexes : [];
  if (knownAttachments.some(file => file.cache_missing)) {
    toast('附件已清理或不可用，原对话已保留。请编辑提问并重新上传附件。');
    return false;
  }
  if (!content && !knownAttachments.length && !knownFolders.length) {
    toast('内容不能为空');
    return false;
  }
  const conversationId = state.conversationId;
  if (!userMessageId || !conversationId) return false;
  if (state.messageEditPendingIds.has(conversationId)) return false;
  const generation = beginConversationNavigation(conversationId);
  const previousValue = String(draftBeforeEdit?.text ?? $('#messageInput').value ?? '');
  const previousDraft = previousValue.trim() === content ? '' : previousValue;
  const previousFiles = (draftBeforeEdit?.files || state.pendingFiles).map(file => ({ ...file }));
  let restoredFiles = [
    ...knownAttachments.map(file => ({ ...file })),
    ...folderChipsFromIndexes(knownFolders),
  ];
  const restoreDraft = () => {
    const input = $('#messageInput');
    const existing = String(input.value || '');
    const drafts = [existing, previousDraft].filter(value => value.trim() && value.trim() !== content);
    input.value = [...new Set(drafts), content].filter(Boolean).join('\n\n');
    const files = [...state.pendingFiles, ...previousFiles, ...restoredFiles];
    state.pendingFiles = files.filter((file, index) => files.findIndex(other => other.path === file.path && other.name === file.name) === index);
    renderPendingFiles();
    resizeTextarea();
    renderInputMirror();
    updateSkillPopup();
    notifyComposerChanged(input);
  };
  state.messageEditPendingIds.add(conversationId);
  try {
    // 先把原输入区交还给下一条草稿。截断回执到达前只锁发送，旧历史的满额状态不锁输入。
    $('#messageInput').value = '';
    state.pendingFiles = [];
    renderPendingFiles();
    resizeTextarea();
    renderInputMirror();
    updateContextComposerLock(state.chatBusy);
    const result = await api('/api/messages/edit', {
      method: 'POST',
      body: { conversation_id: conversationId, message_id: userMessageId,
        paths: knownAttachments.map(file => file.path || file.source).filter(Boolean) },
    });
    const appendRevision = result.append_revision === true && state.memberConversationId === conversationId;
    if (state.memberConversationId && isConversationOpenCurrent(generation, conversationId)) {
      setMemberRevisionDraft(appendRevision ? userMessageId : '');
    }
    // 恢复原消息的附件，供重发使用。字段口径与「分支」一致（含 thumb_path）：
    // 缺 thumb_path 时渲染层会退化成推导 `<path>_thumb.webp`，一旦缩略图不在同目录就 404。
    const restoredAttachments = Array.isArray(attachmentsOverride) ? attachmentsOverride : (result.attachments || []);
    restoredFiles = [
      ...restoredAttachments.map((f) => ({
        name: f.name,
        path: f.path,
        size: f.size,
        thumb_path: f.thumb_path,
      })),
      // 文件夹只恢复"占位 + 统计"：索引会在发送那一刻由后端重扫，不必在这里再取一次。
      ...folderChipsFromIndexes(knownFolders.length ? knownFolders : (result.folder_indexes || [])),
    ];
    // 截断后重新渲染会话（被截断的消息已从历史消失）
    let opened;
    try { opened = appendRevision ? isConversationOpenCurrent(generation, conversationId) : await openConversation(conversationId, { expectedGeneration: generation, recoverRun: false }); }
    catch (error) { restoreDraft(); toast(`${errorPrefix}后重新加载失败：${error.message}，内容已保留，尚未发送`); return false; }
    if (!opened) {
      restoreDraft();
      toast('已切到别的会话，编辑内容和附件已保留在输入区，尚未发送');
      return false;
    }
    if (String($('#messageInput').value || '').trim() || state.pendingFiles.length) {
      restoreDraft();
      toast(appendRevision ? '旧版已保留，修订内容在输入框中，请检查后发送' : '历史已截到编辑位置。编辑内容已追加到新草稿，尚未发送，请检查后发送');
      return false;
    }
    state.pendingFiles = restoredFiles;
    renderPendingFiles();
    // 填入内容并重发（纯附件轮次 text 为空，sendChatMessage 只靠 pendingFiles 放行）
    const input = $('#messageInput');
    input.value = content;
    resizeTextarea();
    renderInputMirror();
    updateSkillPopup();
    notifyComposerChanged(input);
    toast(appendRevision ? '保留原版及关联任务，本次按修订发送' : successText);
  } catch (error) {
    restoreDraft();
    toast(`${errorPrefix}失败：${error.message}`);
    if (isConversationOpenCurrent(generation, conversationId)) void openConversation(conversationId, { expectedGeneration: generation }).catch(() => {});
    return false;
  } finally {
    state.messageEditPendingIds.delete(conversationId);
    updateContextComposerLock(state.chatBusy);
  }
  await sendMessage();
  return true;
}

export async function confirmEditMessage(row, newText, editedAttachments = null, editedFolders = null, draftBeforeEdit = null) {
  const text = newText.trim();
  const messageId = row.dataset.messageId;
  if (!messageId || !state.conversationId) return;
  const metadata = row.__messageMetadata || {};
  // 编辑框现状优先（用户可能在里面加/删过附件或文件夹 chip），没有才退回原消息。
  await resendFromUserMessage(messageId, text, {
    successText: '已从该消息重开，编辑点之前的上下文将复用缓存',
    errorPrefix: '编辑',
    attachments: Array.isArray(editedAttachments) ? editedAttachments : (metadata.attachments || []),
    attachmentsOverride: editedAttachments,
    folderIndexes: Array.isArray(editedFolders) ? editedFolders : (metadata.folder_indexes || []),
    draftBeforeEdit,
  });
}

// 「重新生成」：对某条已落库的 AI 回复，用它的上一条用户提问原样重发（不改字）。
// 截断点与「编辑」相同——都从那条 user 消息处截断，因此反复点击不会累积重复提问，
// 且 U1..A(N-1) 字节级不动 → 前缀缓存照常命中（这是重发最省钱的理由）。
export async function regenerateMessage(assistantMessageId) {
  if (guardGoalChat()) return;
  if (state.chatRunId || state.abortController) {
    toast('请先等待当前回答结束或停止后再重新生成');
    return;
  }
  if (!state.conversationId) return;
  const messages = state.messages || [];
  const index = messages.findIndex((m) => String(m.id) === String(assistantMessageId));
  if (index < 0) {
    toast('重新生成失败：消息不存在');
    return;
  }
  // 往前找最近一条用户消息（session 分割线等中间消息自动跳过）。
  // 从 state.messages 而非 DOM 推导：懒加载只渲染窗口内的消息，DOM 里未必有那条提问。
  let userMessage = null;
  for (let i = index - 1; i >= 0; i -= 1) {
    if (messages[i] && messages[i].role === 'user') { userMessage = messages[i]; break; }
  }
  if (!userMessage || !userMessage.id) {
    toast('重新生成失败：找不到对应的提问');
    return;
  }
  const metadata = userMessage.metadata || {};
  // 原文取 display_content（用户原样，含 /ref）；content 是剥离引用、解析过 @ 的模型可见版，
  // 用错会把引用悄悄弄丢。
  const text = String(metadata.display_content || userMessage.content || '');
  // 这条回复之后还有多少条消息（截断它们时会一并删除），以及输入框是否已有草稿。
  const trailing = messages.slice(index + 1).length;
  const input = $('#messageInput');
  const hasDraft = Boolean(input && String(input.value || '').trim());
  if (trailing > 0 || hasDraft) {
    const lines = ['重新生成这条回复？', '', '前面的对话历史保持不变。'];
    if (trailing > 0) lines.splice(2, 0, state.memberConversationId
      ? `这条回复之后还有 ${trailing} 条消息。已关联任务或产物时将追加新版，否则从这里重发。`
      : `这条回复之后还有 ${trailing} 条消息，会一并删除。`);
    if (hasDraft) lines.push('', '输入框里的草稿会被替换成这条提问。');
    if (!window.confirm(lines.join('\n'))) return;
  }
  await resendFromUserMessage(userMessage.id, text, {
    successText: '正在重新生成（复用前缀缓存）',
    errorPrefix: '重新生成',
    attachments: metadata.attachments || [],
    folderIndexes: metadata.folder_indexes || [],
  });
}

// 分支前问「新会话用哪个 Agent」：分支会把源会话的**固化工具集**一起复制过去，而工具集
// 一旦非空，Agent 下拉就锁死（07-models-agents.js 的 locked 判据），用户再也没法换。
// 所以这里给出两条路：照旧继承（前缀缓存继续命中）／不继承（新会话回到「首轮之前」，
// 发送前可以换 Agent，代价是这一轮历史要重新缓存）。
// 与 askDeleteScope 同款 Promise 模式：close 事件兜底、防重复 settle。
function askBranchAgentChoice({ sourceAgentName } = {}) {
  const dialog = $('#branchAgentDialog');
  // 对话框缺失（浏览器缓存了旧 index.html）时按「保持当前 Agent」降级：
  // 宁可少一个新选项，也不能让「分支」这个按钮点不动。
  if (!dialog) return Promise.resolve('keep');
  const hint = $('#branchAgentHint');
  const list = $('#branchAgentNotes');
  const keepButton = $('#branchAgentKeep');
  const resetButton = $('#branchAgentReset');
  const cancelButton = $('#branchAgentCancel');
  if (hint) {
    hint.textContent = sourceAgentName
      ? `新会话会复制分支点之前的全部历史，Agent 暂为「${sourceAgentName}」`
      : '新会话会复制分支点之前的全部历史';
  }
  if (list) {
    list.innerHTML = [
      '保持当前 Agent：沿用原来的工具和权限，有利于复用缓存。要选其他 Agent，请选「更换 Agent」。',
      '更换 Agent：新分支使用专业模式。发送前可在顶栏选择 Agent，这一轮历史需重新缓存。',
    ].map((line) => `<li>${escapeHtml(line)}</li>`).join('');
  }
  return new Promise((resolve) => {
    let settled = false;
    const cleanup = () => {
      keepButton?.removeEventListener('click', onKeep);
      resetButton?.removeEventListener('click', onReset);
      cancelButton?.removeEventListener('click', onCancel);
      dialog.removeEventListener('close', onCancel);
    };
    const done = (value) => {
      if (settled) return;
      settled = true;
      cleanup();
      if (dialog.open && typeof dialog.close === 'function') dialog.close();
      resolve(value);
    };
    function onKeep() { done('keep'); }
    function onReset() { done('reset'); }
    function onCancel() { done(''); }
    keepButton?.addEventListener('click', onKeep);
    resetButton?.addEventListener('click', onReset);
    cancelButton?.addEventListener('click', onCancel);
    dialog.addEventListener('close', onCancel);
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
  });
}

// 从某条 user 消息分支：新开一个会话，复制分支点之前的历史，并把分支消息预填进输入框。
// 非破坏性（原会话保留）；运行中不显示分支按钮（见 CSS .conversation-running），此处兜底拦截。
export async function branchMessage(row) {
  if (state.chatRunId || state.abortController) {
    toast('请先等待当前任务结束或停止后再分支');
    return;
  }
  const messageId = row?.dataset.messageId;
  const sourceId = state.conversationId;
  if (!messageId || !sourceId) {
    toast('分支失败：消息或会话不存在');
    return;
  }
  const generation = beginConversationNavigation(sourceId);
  // 选择必须在 API 调用之前：取消 = 不产生新会话（否则会留下一个用户没打算要的分支）。
  const sourceConversation = state.conversations.find((c) => c.id === sourceId);
  const sourceAgentName = state.smartConversation ? '全能助手' : String(
    (state.bootstrap?.agents || []).find(
      (a) => String(a.id) === String(sourceConversation?.agent_id || ''),
    )?.name || '',
  );
  const choice = await askBranchAgentChoice({ sourceAgentName });
  if (!choice) return;
  try {
    const result = await api(`/api/conversations/${sourceId}/branch`, {
      method: 'POST',
      body: { message_id: messageId, reset_agent: choice === 'reset' },
    });
    const newConversation = result.conversation || {};
    const branch = result.branch_message || {};
    const successText = choice === 'reset' ? '已分支到专业对话，发送前可在顶栏更换 Agent' : '已从该消息分支到新会话';
    // 成员页刻意保持只读（操作区只有复制），不提供分支入口。这里只做兜底：
    // 万一将来误把按钮放回成员壳，也不能把分支会话开进 iframe 里。
    if (state.memberConversationId) {
      toast('成员页不支持分支，请在普通对话里操作');
      return;
    }
    await openBranchedConversation(newConversation, branch, successText, generation);
  } catch (error) {
    toast(`分支失败：${error.message}`);
  }
}

// The branch belongs to the ordinary chat shell, including its editable draft and attachments.
export async function openBranchedConversation(newConversation, branch, successText, generation) {
  // 让新会话进入侧栏列表
  const index = state.conversations.findIndex((c) => c.id === newConversation.id);
  if (index >= 0) state.conversations[index] = { ...state.conversations[index], ...newConversation };
  else state.conversations.unshift(newConversation);
  // 切到新会话（复用 openConversation 的完整装载逻辑）
  if (!await openConversation(newConversation.id, { expectedGeneration: generation })) {
    renderSidebar();
    toast('分支会话已创建，可从会话列表打开');
    return;
  }
  // 预填分支消息内容（原样，含 /ref），并恢复其附件为待上传（走现有输入逻辑）
  hideSkillPopup();
  const input = $('#messageInput');
  input.value = branch.display_content || branch.content || '';
  resizeTextarea();
  renderInputMirror();
  state.pendingFiles = [
    ...(branch.attachments || []).map((f) => ({ name: f.name, path: f.path, size: f.size, thumb_path: f.thumb_path })),
    ...folderChipsFromIndexes(branch.folder_indexes || branch.metadata?.folder_indexes || []),
  ];
  renderPendingFiles();
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
  toast(successText);
}

// ---- 删除单条消息 / 整轮 + 撤销 ----
// 语义：删除 = 从模型上下文剔除 + 界面移除。缓存结论（确认框按此分级提示）：
//   · 删除点**之前**的内容逐字节不变 → 前缀缓存照常命中；
//   · 之后的内容一次性重缓存（与「分割线换前缀」同模式，比「编辑」丢 tail 便宜）；
//   · 删尾部零成本；撤销按原字节插回后旧缓存可重新命中（快照带原始 metadata 文本）。
// 确认框刻意不用 window.confirm：它给不出「只删这一条 / 整轮删除」两个粒度，
// 而且原生弹窗无法截图留证（前端变更要求附截图）。
const UNDO_WINDOW_MS = 10000;
let deleteUndoState = null;   // { conversationId, removed, timer } —— 只存内存，刷新即失效

function askDeleteScope({ isUser, notes }) {
  const dialog = $('#messageDeleteDialog');
  if (!dialog) return Promise.resolve('');
  const list = $('#messageDeleteNotes');
  const singleButton = $('#messageDeleteSingle');
  const turnButton = $('#messageDeleteTurn');
  const cancelButton = $('#messageDeleteCancel');
  if (list) list.innerHTML = (notes || []).map((line) => `<li>${escapeHtml(line)}</li>`).join('');
  // assistant 消息只有「删这一条」一种粒度：删掉提问比删掉回答危险得多，不在此开放。
  // 注意两个按钮**不能都藏**（曾写成 singleButton.hidden = !isUser，结果回复一条都删不掉）：
  // 「仅删这一条」对 user / assistant 都是合法动作，「整轮」才只对 user 开放。
  if (singleButton) singleButton.hidden = false;
  if (turnButton) turnButton.hidden = !isUser;
  return new Promise((resolve) => {
    let settled = false;
    const cleanup = () => {
      singleButton?.removeEventListener('click', onSingle);
      turnButton?.removeEventListener('click', onTurn);
      cancelButton?.removeEventListener('click', onCancel);
      dialog.removeEventListener('close', onCancel);
    };
    const done = (value) => {
      if (settled) return;
      settled = true;
      cleanup();
      if (dialog.open && typeof dialog.close === 'function') dialog.close();
      resolve(value);
    };
    function onSingle() { done('single'); }
    function onTurn() { done('turn'); }
    function onCancel() { done(''); }
    singleButton?.addEventListener('click', onSingle);
    turnButton?.addEventListener('click', onTurn);
    cancelButton?.addEventListener('click', onCancel);
    dialog.addEventListener('close', onCancel);
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
  });
}

function showDeleteUndo(conversationId, removed, mode) {
  const bar = $('#undoBar');
  if (!bar || !removed.length) return;
  hideDeleteUndo();
  const text = $('#undoBarText');
  if (text) {
    text.textContent = mode === 'turn'
      ? `已删除整轮（${removed.length} 条消息）`
      : '已删除 1 条消息';
  }
  deleteUndoState = {
    conversationId,
    removed,
    timer: window.setTimeout(() => hideDeleteUndo(), UNDO_WINDOW_MS),
  };
  bar.hidden = false;
  // 重排一次再显示，确保每次都能重播淡入与进度条动画（连删两条时尤其明显）。
  void bar.offsetWidth;
  bar.classList.add('show');
}

function hideDeleteUndo() {
  const bar = $('#undoBar');
  if (deleteUndoState?.timer) window.clearTimeout(deleteUndoState.timer);
  deleteUndoState = null;
  if (!bar) return;
  bar.classList.remove('show');
  window.setTimeout(() => { if (!deleteUndoState) bar.hidden = true; }, 220);
}

// 撤销：按快照把消息原样插回（后端逐字节还原 id/content/metadata/created_at）。
export async function undoLastDelete() {
  const pending = deleteUndoState;
  if (!pending || goalBlocksChat(pending.conversationId)) return;
  hideDeleteUndo();
  try {
    await api('/api/messages/restore', {
      method: 'POST',
      body: { conversation_id: pending.conversationId, messages: pending.removed },
    });
    if (state.conversationId === pending.conversationId) await syncCurrentConversation();
    toast('已恢复删除的消息');
  } catch (error) {
    toast(`撤销失败：${error.message}`);
  }
}

export async function deleteMessageFlow(row) {
  if (guardGoalChat()) return;
  if (state.chatRunId || state.abortController) {
    toast('请先等待当前回答结束或停止后再删除');
    return;
  }
  const conversationId = state.conversationId;
  const messageId = row?.dataset.messageId || '';
  if (!conversationId || !messageId) return;
  const messages = state.messages || [];
  const index = messages.findIndex((message) => String(message?.id || '') === messageId);
  if (index < 0) {
    toast('删除失败：消息不存在');
    return;
  }
  const message = messages[index];
  const isUser = message.role === 'user';
  const metadata = message.metadata || {};
  const trailing = messages.slice(index + 1).length;
  const hasImages = Array.isArray(metadata.attachments) && metadata.attachments.some(
    (item) => item && mediaKind(item.source || item.path, item.name) === 'image'
  );
  const notes = [
    isUser
      ? '整轮删除会同时移除这条提问与其后紧随的 AI 回复；「仅删这一条」只移除提问。'
      : '这条回复会从对话与模型上下文中移除，它的提问会保留。',
  ];
  if (trailing > 0) {
    notes.push(`该消息之后还有 ${trailing} 条消息，删除后下一轮对话会重建一次缓存（一次性成本）。`);
    if (hasImages) notes.push('图片会随后续消息重新发送。');
  } else {
    notes.push('这条消息在末尾：删除不会影响任何已有缓存。');
  }
  if (metadata.session_start) {
    notes.push('这条消息带有「新会话」分割线：删除后它之前的内容会重新进入模型上下文。');
  }
  const mode = await askDeleteScope({ isUser, notes });
  if (!mode || goalBlocksChat(conversationId)) return;
  try {
    const result = await api('/api/messages/delete', {
      method: 'POST',
      body: { conversation_id: conversationId, message_id: messageId, mode },
    });
    const removed = Array.isArray(result.removed) ? result.removed : [];
    if (state.conversationId === conversationId) await syncCurrentConversation();
    showDeleteUndo(conversationId, removed, result.mode || mode);
  } catch (error) {
    toast(`删除失败：${error.message}`);
  }
}

// 在某条 AI 回复之后落一条「新会话」分割线：此线以上的消息不再进入模型上下文。
export async function startNewSession(afterMessageId) {
  if (guardGoalChat()) return;
  if (state.abortController || state.chatRunId) {
    toast('请先等待当前回答结束或停止后再划分割线');
    return;
  }
  const conversationId = state.conversationId;
  if (!conversationId || !afterMessageId) {
    toast('请先打开一个对话');
    return;
  }
  if (!window.confirm('在这条回复之后划一条分割线？\n\n此线以上的消息不再进入模型上下文；线以下的消息仍保留在上下文中。聊天记录全部保留，可随时撤销。')) return;
  try {
    await api(`/api/conversations/${conversationId}/session_start`, {
      method: 'POST',
      body: { after_message_id: afterMessageId, source: 'manual' },
    });
    await syncCurrentConversation();
    toast('已划出分割线：此线以上的内容不再进入模型上下文，上下文占用已清零，可直接继续');
  } catch (error) {
    toast(`划分割线失败：${error.message}`);
  }
}

// 撤销分割线：此线以上的消息重新进入模型上下文。
export async function cancelSessionStart(messageId) {
  if (guardGoalChat()) return;
  if (!messageId) return;
  if (!window.confirm('撤销这条分割线？\n\n此线以上的消息会重新进入模型请求。')) return;
  try {
    await api(`/api/session_start/${encodeURIComponent(messageId)}`, { method: 'DELETE' });
    await syncCurrentConversation();
    toast('已撤销分割线');
  } catch (error) {
    toast(`撤销失败：${error.message}`);
  }
}

// 预览绑定打开时的会话和请求。关掉弹窗再打开时，迟到的预览不能接管确认按钮。
let localCompactRequest = 0;
export async function openLocalCompaction() {
  const id = state.conversationId;
  if (!id || state.chatBusy || state.editingMessageId || guardGoalChat()) return;
  const dialog = $('#localCompactDialog');
  if (dialog.open) return;
  const generation = conversationOpenGeneration();
  const request = ++localCompactRequest;
  const current = () => request === localCompactRequest && dialog.open && isConversationOpenCurrent(generation, id);
  const detail = $('#localCompactDetail');
  const preview = $('#localCompactPreview');
  const apply = $('#localCompactApply');
  const url = `/api/conversations/${encodeURIComponent(id)}/compact`;
  const post = body => api(url, { method: 'POST', body: { strategy: 'local', ...body } });
  apply.disabled = true;
  apply.onclick = null;
  preview.hidden = true;
  preview.textContent = '';
  detail.textContent = '正在生成本地摘录…';
  dialog.showModal();
  let result;
  try {
    result = await post({ preview: true });
  } catch (error) {
    if (current()) detail.textContent = error.message;
    return;
  }
  if (!current()) return;
  detail.textContent = `精简 ${result.region_messages} 条消息，摘录约 ${result.context_tokens_after.toLocaleString()} tokens`;
  preview.textContent = result.summary;
  preview.hidden = false;
  preview.scrollTop = 0;
  apply.disabled = false;
  apply.onclick = async () => {
    if (!current() || apply.disabled || state.chatBusy || guardGoalChat()) return;
    apply.disabled = true;
    detail.textContent = '正在保存摘录…';
    const closeButtons = dialog.querySelectorAll('[data-close]');
    closeButtons.forEach(button => { button.disabled = true; });
    dialog.oncancel = event => event.preventDefault();
    try {
      await post({ preview: false, preview_id: result.preview_id });
    } catch (error) {
      if (current()) detail.textContent = error.message;
      return;
    } finally {
      dialog.oncancel = null;
      closeButtons.forEach(button => { button.disabled = false; });
    }
    if (!current()) return;
    dialog.close();
    await syncCurrentConversation();
    if (isConversationOpenCurrent(generation, id)) toast('已在本地精简上下文，可展开整理卡查看或撤销。');
  };
}

// 撤销整理：删掉消息上的 compaction 标记，被整理的旧消息全部回到模型上下文。
// 代价讲清楚：下一轮前缀缓存会从整理前的位置重建一次。
export async function cancelCompaction(messageId) {
  if (guardGoalChat()) return;
  if (!messageId) return;
  if (!window.confirm('撤销这次及后续整理？\n\n为避免后续摘要继续覆盖旧内容，本条及后续整理会一起撤销；完整记录重新进入模型上下文，下一轮会重建一次缓存。')) return;
  try {
    await api(`/api/compaction/${encodeURIComponent(messageId)}`, { method: 'DELETE' });
    await syncCurrentConversation();
    toast('已撤销本条及后续整理，完整记录重新进入上下文');
  } catch (error) {
    toast(`撤销失败：${error.message}`);
  }
}

export let stickToBottom = true;

// ESM 下 import 绑定只读：跨文件写入经 setter（读点保持直接引用不变）。
export function setStickToBottom(value) { stickToBottom = value; }

export function isNearBottom(threshold = 80) {
  const messages = $('#messages');
  if (!messages) return true;
  return (messages.scrollHeight - messages.scrollTop - messages.clientHeight) < threshold;
}

// 默认滚动：只在用户仍停留在底部（跟随）时才自动滚到最新内容；
// 用户滚轮上滑阅读历史时，后续任何 delta/工具事件都不再把页面强行拉回底部。
// 一律经 withInstantScroll 瞬时定位：流式期间这里每帧都会被调到，动画化的平滑滚动
// 会让容器长期处于"追赶最新内容"的状态（体感上的持续晃动）。
export function scrollToBottom() {
  if (!stickToBottom) return;
  const messages = $('#messages');
  if (messages) withInstantScroll(messages, () => { messages.scrollTop = messages.scrollHeight; });
}

// 强制滚到底部：用于确实需要展示最新内容的地方（渲染后一次性定位）。
export function forceScrollToBottom() {
  const messages = $('#messages');
  if (messages) withInstantScroll(messages, () => { messages.scrollTop = messages.scrollHeight; });
}

// ---- 流式正文的块级增量渲染 ----
// 流式渲染的两条老路都不能走：
//  - 09b3de0d 之前：每个节流周期对累计全文重跑 markdown() 并整体替换 innerHTML，单次成本
//    正比于全文长度，总量 O(n²)，长回复越输出越卡、停顿后成段吐出；
//  - 09b3de0d（v3.9.16）：流式期间只画纯文本、Markdown 留到终态——不卡了，代价是裸
//    Markdown 源码直接糊在屏幕上，结束瞬间再跳一次版。
// 本方案把每帧成本降到正比于增量：按「空行 + 围栏闭合」切块（02b-markdown-stream.js），
// **稳定块只渲染一次**（此后只做 DOM 追加，不重解析、不重排版），每个周期只重渲染最后
// 一个未完结块（尾块，通常几十字）。终态 renderMessages 仍按原规则全量排版，块级 HTML
// 与流式产物一致，结束后不再有明显跳版。
const STREAM_TAIL_FULL_MARKDOWN_CHARS = 2000;
const STREAM_TAIL_THROTTLE_MS = 200;
// 尾块还在生长：代码高亮等块稳定（稳定块路径）再做，流式期间先素着——大 JSON/长代码
// 每帧全量重跑高亮正则是旧方案里最大的一项重复成本。
const STREAM_TAIL_OPTS = { highlight: false };

// 每个流式元素一份渲染状态（WeakMap：元素随重渲染整体销毁，状态跟着失效）。
//   tail         尾块容器（恒为 element 最后一个子元素）
//   segStart     当前未完结块起始偏移（= 稳定区长度）
//   pos/fenceOpen 块边界扫描游标（02b-markdown-stream.js）
//   stableCache  raw.slice(0, segStart) 的缓存：前缀校验用，检测 raw 被外部换写
//   tailRendered 尾块当前渲染的文本（去重，避免相同内容反复 innerHTML）
//   lastTailAt   大尾块节流用的时间戳
const streamingRenderStates = new WeakMap();

// 校验失败（元素被外部整体改写、raw 被换写）时的兜底：清空重建，从头扫一遍。
// rebuild 是同步的（清空 + 立即重渲染在同一帧里），不产生可见闪烁。
function streamRenderState(element, raw) {
  let st = streamingRenderStates.get(element);
  const valid = st
    && st.tail.parentNode === element
    && element.lastElementChild === st.tail
    && raw.length >= st.segStart
    && raw.slice(0, st.segStart) === st.stableCache;
  if (valid) return st;
  st = {
    tail: document.createElement('div'),
    segStart: 0,
    pos: 0,
    fenceOpen: false,
    stableCache: '',
    tailRendered: null,
    lastTailAt: 0,
  };
  st.tail.className = 'stream-tail';
  streamingRenderStates.set(element, st);
  // 本渲染器独占 element 的子节点（answer-content / stream-prose / reasoning-content
  // 的正文都只由这里写）；外部直写 innerHTML 后状态在此自愈。
  element.replaceChildren(st.tail);
  return st;
}

// 稳定块只追加、不重写：解析出的节点插到尾块之前。
function appendStreamHtml(element, st, html) {
  if (!html) return;
  const tmp = document.createElement('div');
  tmp.innerHTML = html;
  while (tmp.firstChild) element.insertBefore(tmp.firstChild, st.tail);
}

function renderStreamingMarkdown(element, raw) {
  const st = streamRenderState(element, raw);
  const genui = element.matches('.answer-content, .stream-prose');
  const markdownOptions = { genui, genuiStreaming: genui };
  const prevSegStart = st.segStart;
  for (const [start, end] of scanMarkdownBlocks(raw, st)) {
    appendStreamHtml(element, st, markdown(raw.slice(start, end), true, markdownOptions));
  }
  if (st.segStart !== prevSegStart) st.stableCache = raw.slice(0, st.segStart);

  // 尾块：最后一个未完结块，每个周期重渲染；超长尾块（巨段/长列表/未闭合大代码块）
  // 降频到 STREAM_TAIL_THROTTLE_MS，避免单段超长时每帧都全量重画（O(n²) 复发）。
  const tailRaw = raw.slice(st.segStart);
  if (st.tailRendered === tailRaw) return;
  if (tailRaw.length > STREAM_TAIL_FULL_MARKDOWN_CHARS
    && Date.now() - st.lastTailAt < STREAM_TAIL_THROTTLE_MS) return;
  st.lastTailAt = Date.now();
  st.tailRendered = tailRaw;
  st.tail.innerHTML = markdown(tailRaw, true, { ...STREAM_TAIL_OPTS, ...markdownOptions });
}

// 流式正文渲染入口（调用方与签名保持 09b3de0d 以来的形态）：把 raw 记到 dataset 供
// 终态渲染与 moveBottomProseInline 复用，用 requestAnimationFrame 合并同一帧内的多个
// delta；帧内读取 dataset.raw，保证合并期间漏掉的 delta 一起画上。
export function scheduleStreamingMarkdown(element, raw) {
  if (!element) return;
  element.dataset.raw = String(raw || '');
  if (element.dataset.renderScheduled === '1') return;
  element.dataset.renderScheduled = '1';
  window.requestAnimationFrame(() => {
    element.dataset.renderScheduled = '0';
    if (!element.isConnected) return;
    renderStreamingMarkdown(element, element.dataset.raw || '');
    scrollToBottom();
  });
}

// 把“中途正文”作为独立兄弟块插到 answer 之前，按时间顺序与思考块/工具块交错显示。
// 只有当 answer 的前一个兄弟元素已经是流式正文块时才复用；一旦中间插入了工具/思考块，
// 之后的新正文会生成新的独立块，从而保持“思考→正文→工具→思考→正文…”的顺序，
// 而不是把所有正文统一累积到末尾的 answer-content。
export function getStreamingProseSegment(row, answer) {
  if (!answer) return null;
  const prev = answer.previousElementSibling;
  if (prev && prev.classList && prev.classList.contains('stream-prose')) {
    return prev;
  }
  const seg = document.createElement('div');
  seg.className = 'stream-prose';
  answer.before(seg);
  return seg;
}

// 首个工具出现时，把之前累计在底部（answer-content）的正文移到内联的正文块，
// 让它紧跟在该工具之前，与思考块/后续工具按时间交错，而不是停在末尾。
export function moveBottomProseInline(row, answer) {
  if (!answer) return;
  const bottomRaw = answer.dataset.raw || '';
  if (!bottomRaw.trim()) return;
  const seg = getStreamingProseSegment(row, answer);
  if (!seg) return;
  // 两处 innerHTML 都是整体重写：块级增量的渲染状态（稳定块节点清单）随之作废，
  // 下一个 delta 会走重建路径按全量 raw 重新分块。
  streamingRenderStates.delete(answer);
  streamingRenderStates.delete(seg);
  seg.dataset.raw = bottomRaw;
  seg.innerHTML = markdown(bottomRaw, true, { genui: true, genuiStreaming: true });
  answer.dataset.raw = '';
  answer.replaceChildren();
}

export function firstTurnCardMarkup(firstTurn) {
  const systemText = String((firstTurn && (firstTurn.system || firstTurn.prompt)) || '');
  if (!systemText) return '';
  const tools = Array.isArray(firstTurn.tools) ? firstTurn.tools : [];
  const skills = Array.isArray(firstTurn.skills) ? firstTurn.skills : [];
  const options = firstTurn.options || {};
  const toolChips = tools.map((tool) => `<span class="ft-chip ft-tool-chip" title="${escapeHtml(tool.description || '')}">${escapeHtml(tool.name || '')}</span>`).join('');
  const skillChips = skills.map((skill) => `<span class="ft-chip">${escapeHtml(skill.name || skill.id || '')}</span>`).join('');
  const optionText = [
    options.temperature != null ? `temperature ${options.temperature}` : '',
    options.max_tokens != null ? `max_tokens ${options.max_tokens}` : '',
    options.context_size != null ? `context ${options.context_size}` : '',
    options.reasoning_effort ? `reasoning ${options.reasoning_effort}` : '',
  ].filter(Boolean).join(' · ');
  return `<details class="first-turn-card">
    <summary>首次请求上下文 · ${escapeHtml(firstTurn.agent_name || 'Agent')} · ${escapeHtml(firstTurn.model_key || '')} · 工具 ${tools.length} 个</summary>
    <div class="ft-body">
      <div class="ft-meta">${skillChips ? `技能：${skillChips}` : '技能：无'}</div>
      <div class="ft-tools">${toolChips || '<span class="ft-note">（未启用工具）</span>'}</div>
      ${optionText ? `<div class="ft-options">生成参数：${escapeHtml(optionText)}</div>` : ''}
      <details class="ft-section">
        <summary>系统提示词（发送给模型的 system 原文）</summary>
        <pre class="ft-prompt">${escapeHtml(systemText)}</pre>
      </details>
      ${tools.length ? `<details class="ft-section">
        <summary>工具定义（${tools.length} 个，JSON）</summary>
        <pre class="ft-prompt">${escapeHtml(JSON.stringify(tools, null, 2))}</pre>
      </details>` : ''}
    </div>
  </details>`;
}

// 「首次请求上下文」折叠卡的就地刷新（终态事件后调用）：数据源与 openConversation 一致
// （GET /api/conversations/{id}/first_turn）。只增删/替换折叠卡节点、不整页重渲染，
// 避免打断已完成消息行的 DOM；renderMessages 也复用之，保证两条渲染路径同序
// （empty → 折叠卡 → 消息）。
export async function refreshFirstTurnCard(conversationId = state.conversationId) {
  if (!conversationId || conversationId !== state.conversationId) return;
  let firstTurn = null;
  try {
    const data = await api(`/api/conversations/${conversationId}/first_turn`);
    const hasSystem = data && typeof data === 'object' && Boolean(data.system || data.prompt);
    firstTurn = hasSystem ? data : null;
  } catch (_) {
    firstTurn = null; // 老会话无此数据 / 接口瞬时失败：静默（与 openConversation 同策略）
  }
  if (conversationId !== state.conversationId) return; // 拉取期间已切换会话：丢弃
  state.firstTurnInfo = firstTurn;
  upsertFirstTurnCard();
}

function upsertFirstTurnCard() {
  const container = $('#messages');
  if (!container) return;
  const existing = container.querySelector('.first-turn-card');
  const markup = state.firstTurnInfo ? firstTurnCardMarkup(state.firstTurnInfo) : '';
  if (!markup) {
    if (existing) existing.remove();
    return;
  }
  const template = document.createElement('template');
  template.innerHTML = markup.trim();
  const card = template.content.firstElementChild;
  if (!card) {
    if (existing) existing.remove();
    return;
  }
  if (existing) existing.replaceWith(card);
  else {
    const empty = $('#emptyState');
    if (empty && empty.parentNode === container) empty.insertAdjacentElement('afterend', card);
    else container.prepend(card);
  }
}

/* ---------- 消息列表懒加载（窗口恒以「轮」为边界） ---------- */

// 打开会话默认渲染最近 N 轮；向上滚动时每次再往前渲染 N 轮。
// 窗口必须以「轮」为边界：一条 AI 回复上的「新会话」分割线属于该轮，
// 不能出现"分割线在窗口内、它的锚点消息在窗口外"这种拆散（用户特别提醒过）。
const LAZY_TURNS_INITIAL = 10;
const LAZY_TURNS_STEP = 10;
const LAZY_TOP_TRIGGER = 240;
// 渲染/程序化滚动会连带触发 scroll 事件：这段时间内不把 scroll 当成"用户滚到顶"，
// 否则打开会话（内容刚填进去、scrollTop 还在 0 附近）就会立刻多渲染一段。
let lazySuppressUntil = 0;

// 轮起点 = 每条 user 消息的下标（首条不是 user 时把 0 也算一个起点）。
function turnStartIndexes(messages) {
  const starts = [];
  (messages || []).forEach((message, index) => {
    if (message?.role === 'user') starts.push(index);
  });
  if (!starts.length || starts[0] !== 0) starts.unshift(0);
  return starts;
}

function clampTurnStart(messages, wanted) {
  let result = 0;
  for (const start of turnStartIndexes(messages)) {
    if (start <= wanted) result = start;
    else break;
  }
  return result;
}

function initialRenderStart(messages) {
  const starts = turnStartIndexes(messages);
  return starts[Math.max(0, starts.length - LAZY_TURNS_INITIAL)];
}

// 一段消息的 DOM 片段（消息 + 紧跟其后的「新会话」分割线，保证两者同进同出）。
// 只投影预览。编辑、文件清单和会话状态仍读取原消息。
function resumeMediaViews(messages) {
  const views = new Map();
  const byId = new Map();
  const list = value => Array.isArray(value) ? value : [];
  const valid = value => typeof value === 'string' && value.trim();
  const key = file => file?.source || file?.path;
  for (const msg of messages) {
    if (valid(msg?.id)) byId.set(msg.id, byId.has(msg.id) ? null : msg);
  }
  for (const origin of messages) {
    const wait = origin?.metadata?.job_wait;
    if (wait?.state !== 'completed' || origin.role !== 'assistant' || byId.get(wait.origin_message_id) !== origin) continue;
    const result = byId.get(wait.result_message_id);
    if (result?.role !== 'assistant' || result === origin || !valid(wait.resume_run_id) ||
        result.metadata?.run_id !== wait.resume_run_id) continue;
    const targets = new Set(list(wait.targets).filter(valid));
    const from = views.get(origin) || origin.metadata;
    const to = views.get(result) || result.metadata;
    const owners = new Map();
    const move = new Map();
    for (const run of [...list(from.tool_runs), ...list(from.activity).map(item => item?.run)]) {
      if (!run || run.tool === 'job_wait' || !run.media?.length) continue;
      let job = null;
      if (run.tool === 'comfyui_batch') {
        try {
          job = (typeof run.result === 'string' ? JSON.parse(run.result) : run.result)?.job_id;
        } catch { /* 无法核对的来源留在原处 */ }
      }
      for (const file of list(run.media)) {
        const src = key(file);
        if (!valid(src)) continue;
        if (owners.has(src) && owners.get(src) !== job) owners.set(src, null);
        else owners.set(src, job);
        if (targets.has(job) && mediaKind(src, file.name) !== 'other') move.set(src, file);
      }
    }
    for (const src of move.keys()) if (!owners.get(src)) move.delete(src);
    if (!move.size) continue;
    const keep = file => !move.has(key(file));
    const trim = run => Array.isArray(run?.media) ? { ...run, media: run.media.filter(keep) } : run;
    const project = meta => ({ ...meta, attachments: list(meta.attachments).filter(keep),
      tool_runs: list(meta.tool_runs).map(trim),
      activity: list(meta.activity).map(item => item?.run ? { ...item, run: trim(item.run) } : item) });
    const target = project(to);
    target.attachments.push(...move.values());
    views.set(result, target);
    views.set(origin, project(from));
  }
  return views;
}

function messageRangeFragment(messages, start, end) {
  const views = state.memberConversationId ? new Map() : resumeMediaViews(messages);
  const fragment = document.createDocumentFragment();
  for (let index = start; index < end; index += 1) {
    const message = messages[index];
    if (!message) continue;
    fragment.append(messageElement(message, false, { mediaView: views.get(message) }));
    const divider = sessionDividerAfter(message);
    if (divider) fragment.append(divider);
    const card = compactionAfter(message);
    if (card) fragment.append(card);
  }
  markChoicePreviewAnsweredState(fragment, messages);
  return fragment;
}

/**
 * 给正文里的「选择题」静态块标记已答/未答：该 assistant 消息之后出现过 user 消息即为已答。
 * 判定基于完整 messages（懒加载只渲染窗口，索引仍取自全量列表，滚动补渲染时标记不会漂移）。
 */
function markChoicePreviewAnsweredState(fragment, messages) {
  const answered = new Set();
  let seenUser = false;
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (!message) continue;
    if (message.role === 'user') { seenUser = true; continue; }
    if (seenUser && message.role === 'assistant') answered.add(String(message.id || ''));
  }
  if (!answered.size) return;
  fragment.querySelectorAll('.choice-preview').forEach((preview) => {
    const row = preview.closest('.message-row[data-message-id]');
    if (row && answered.has(String(row.dataset.messageId || ''))) preview.classList.add('is-answered');
  });
}

// 程序化定位/补偿必须瞬时生效：不能依赖容器的 scroll-behavior（那是全局契约，
// 而这里是"这一刻必须立刻到位"）。即使将来有人把 `smooth` 加回 CSS，经这里写入的
// scrollTop 也不会被动画化——读回值准确，也不会在动画期间连发 scroll 事件干扰懒加载判定。
function withInstantScroll(container, mutate) {
  const previous = container.style.scrollBehavior;
  container.style.scrollBehavior = 'auto';
  try {
    mutate();
  } finally {
    container.style.scrollBehavior = previous;
  }
}

// 向上扩展渲染窗口（预渲染视界外的一段历史），并保持视口内容不跳动。
export function extendRenderedWindow() {
  const container = $('#messages');
  const messages = state.messages || [];
  const start = Number(state.renderStart) || 0;
  if (!container || start <= 0) return false;
  const starts = turnStartIndexes(messages);
  let position = starts.indexOf(start);
  if (position <= 0) position = starts.length;
  const nextStart = starts[Math.max(0, position - LAZY_TURNS_STEP)];
  if (nextStart >= start) return false;
  const beforeHeight = container.scrollHeight;
  const anchor = container.querySelector('.message-row[data-message-id]');
  const fragment = messageRangeFragment(messages, nextStart, start);
  if (anchor) anchor.before(fragment);
  else container.append(fragment);
  state.renderStart = nextStart;
  // 补进来的高度加回 scrollTop：用户正在看的那条消息仍停在原来的位置（瞬时，不动画）。
  withInstantScroll(container, () => {
    container.scrollTop += container.scrollHeight - beforeHeight;
  });
  scheduleTurnRail();
  return true;
}

// 把某条消息所在轮次渲染出来（刻度轨点击未渲染的轮次时用）。
function ensureMessageRendered(messageIndex) {
  let guard = 0;
  while ((Number(state.renderStart) || 0) > messageIndex && guard < 200) {
    if (!extendRenderedWindow()) break;
    guard += 1;
  }
  return (Number(state.renderStart) || 0) <= messageIndex;
}

// 全文搜索命中跳转：把某条消息滚到视口垂直中心并高亮 2 秒（只加 class，不改结构）。
// 定位算法与 scrollToTurn 同口径——不用 scrollIntoView：它会尽量贴边，于是被高亮的那条
// 落在视口最上/最下沿，用户看不出自己到底跳到了哪一条。懒加载窗口里没有它时先向前扩窗口。
export function revealMessage(messageId) {
  const container = $('#messages');
  const wanted = String(messageId || '');
  if (!container || !wanted) return false;
  const messages = state.messages || [];
  const index = messages.findIndex((message) => String(message?.id || '') === wanted);
  if (index < 0) return false;
  if (!ensureMessageRendered(index)) return false;
  let row = null;
  for (const candidate of container.querySelectorAll('.message-row[data-message-id]')) {
    if (candidate.dataset.messageId === wanted) { row = candidate; break; }
  }
  if (!row) return false;
  // 用户是主动跳到历史位置的：关掉"贴底跟随"，否则流式回答的新增量会立刻把他拽回底部。
  setStickToBottom(false);
  const base = container.getBoundingClientRect().top - container.scrollTop;
  const rect = row.getBoundingClientRect();
  const top = rect.top - base - Math.max(0, (container.clientHeight - rect.height) / 2);
  container.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
  row.classList.remove('message-located');
  void row.offsetWidth;   // 连点同一条命中时强制重播动画
  row.classList.add('message-located');
  window.setTimeout(() => row.classList.remove('message-located'), 2000);
  return true;
}

export function renderMemberQueue(items = []) {
  if (!state.memberConversationId) return;
  const host = $('#memberInbox');
  if (!host) return;
  // 短指纹：队列项内容不可变，seq/status/error 足够判断是否需要重绘。
  // 不再把整段 JSON（含正文与附件）塞进 DOM 属性。
  const signature = items.map((item) => `${item.seq}:${item.status || ''}:${item.error || ''}`).join('|');
  if (host.dataset.version === signature) return;
  host.dataset.version = signature;
  host.replaceChildren();
  for (const item of items) {
    const text = String(item.content || item.preview || '');
    const files = Array.isArray(item.attachments) ? item.attachments.length : 0;
    const failed = item.status === 'failed';
    const row = document.createElement('div');
    row.className = `member-queue-row${failed ? ' is-failed' : ''}`;
    row.innerHTML = `<span class="member-queue-badge">${failed ? '未执行' : '排队'}</span>`
      + `<span class="member-queue-text" title="${escapeHtml(text)}">${escapeHtml(text) || '（附件）'}${files ? ` · ${files} 个附件` : ''}</span>`
      + `<button type="button" class="member-queue-copy" data-copy-member-queue="${escapeHtml(text)}">复制</button>`
      + `<small class="member-queue-status">${failed ? escapeHtml(item.error || '未执行') : '已收到，当前步结束后优先处理'}</small>`;
    host.append(row);
  }
  host.hidden = !items.length;
  // 面板已移出 #messages，复制按钮不经过那里的事件委托，在这里单独接一次。
  if (host.dataset.copyBound !== '1') {
    host.dataset.copyBound = '1';
    host.addEventListener('click', async (event) => {
      const button = event.target.closest?.('[data-copy-member-queue]');
      if (!button) return;
      event.stopPropagation();
      try {
        await copyText(button.dataset.copyMemberQueue || '');
        toast('已复制消息');
      } catch (error) {
        toast(`复制失败：${error.message}`);
      }
    });
  }
}

export function renderMessages(messages) {
  const container = $('#messages');
  const empty = emptyStateElement;
  closeImageLightbox();
  // 插话（interjection）：未消费的插话是 role=user 真行，但既不进模型上下文
  // （core/history.py 过滤），也不该出现在消息流里——它由输入框上方的队列面板承载。
  // 在这里**一次性**把它滤掉，state.messages 才与「用户真正发出过的对话」等价：
  // 刻度轨 / 上下文用量 / 选择面板来源判定都不会被一条还没发出的指令带偏。
  const rawMessages = Array.isArray(messages) ? messages : [];
  const list = rawMessages.filter((message) => !isQueuedInterjection(message)
    // 内部历史查询是模型自己的动作，结果只回模型；不在聊天流里展示。
    && !(message?.role === 'assistant' && isHistoryAction(message.content)));
  // 切换会话 → 窗口重置为「最近 N 轮」；同一会话刷新（轮询/保存后）→ 保留当前窗口与滚动位置，
  // 否则用户正在往上翻历史时一次轮询就会把他拽回底部。
  const switched = state.messagesConversationId !== String(state.conversationId || '');
  // 编辑态分流：以前这里会无条件把编辑态退掉，于是轮询/后台任务写消息引发的一次同会话刷新
  // 就会静默吃掉编辑现场（文字掉回底部、附件丢失、按钮从「重新发送」变回「发送」）。
  // 现在同会话且被编辑消息还在 → 保现场复挂；只有消息真没了或换了会话才退出（且必还草稿）。
  const editResume = prepareEditRerender(list, switched);
  const keepScroll = !switched && !stickToBottom;
  const previousScrollTop = container.scrollTop;
  // 首屏只读最近一段时，完整历史会从前面补进来；不能沿用截短数组的下标，
  // 否则第二次渲染会一次性把上千轮全部建立为 DOM。
  const oldStart = Number(state.renderStart) || 0;
  const anchorId = !switched && state.messages?.[oldStart]?.id;
  if (anchorId && list.length > state.messages.length && list[oldStart]?.id !== anchorId) {
    const shifted = list.findIndex(item => item.id === anchorId);
    if (shifted >= 0) state.renderStart = shifted;
  }
  const wantedStart = switched ? initialRenderStart(list) : clampTurnStart(list, Number(state.renderStart) || 0);
  state.messages = list;
  state.messagesConversationId = String(state.conversationId || '');
  state.renderStart = list.length ? Math.min(wantedStart, list.length - 1) : 0;
  // 渲染/程序化滚动产生的 scroll 事件不算"用户滚到顶"：这段时间内不触发预渲染。
  lazySuppressUntil = Date.now() + 400;
  // 流式中的 run 行必须活过这次重渲染：它就是「正在进行的那条助手回复」，正文此刻只在
  // DOM 里（run 结束才落库）。此前它被 replaceChildren 连根拔掉，而重渲染后又没人把它挂回来，
  // 于是正在流式输出的回复从屏幕上凭空消失，且此后一直不回来（只有等 run 结束才会重新出现）。
  // 典型触发：后台任务跑着时点任务面板里的某一行 —— 那一步会对当前会话做整体重渲染。
  // 判据收紧到「确有活动流 + 行还挂在消息区 + 属于当前会话 + 库里还没有这轮的**助手**消息」，
  // 避免把别的会话的行误搬过来，也避免在流刚结束、库里已有终稿时多出一条重复气泡。
  // 注意必须限定 role==='assistant'：这一轮的**用户**消息 metadata 里也带同一个 run_id。
  const liveRunRow = (
    state.abortController
    && state.runRow?.isConnected
    && String(state.runConversationId || '') === String(state.conversationId || '')
    && !list.some((item) => item?.role === 'assistant'
      && String((item?.metadata || {}).run_id || '') === String(state.chatRunId || ''))
  ) ? state.runRow : null;
  try {
    container.replaceChildren();
    // 始终保留 empty 在容器中，仅切换 hidden；否则它会被移出 DOM，
    // 导致后续 sendMessage 中 $('#emptyState') 为 null 而崩溃
    empty.hidden = list.length > 0;
    container.append(empty);
    // 首轮上下文折叠卡：固定在最顶部（第一条消息上方），展示第一轮发送给模型的
    // 系统提示词与工具集（默认折叠）。
    upsertFirstTurnCard();
    if (list.length) {
      // 懒加载：只渲染 [renderStart, 末尾) 这一段（窗口恒以「轮」为边界，分割线不会与锚点分离）
      container.append(messageRangeFragment(list, state.renderStart, list.length));
      if (keepScroll) {
        withInstantScroll(container, () => { container.scrollTop = previousScrollTop; });
      } else {
        // 先瞬时定位到底部（smooth 会让几百条消息"慢慢滑"），再在下一帧布局稳定后确认；
        // 用户若已上滑（stickToBottom=false）则不再抢滚动。
        withInstantScroll(container, () => { container.scrollTop = container.scrollHeight; });
        requestAnimationFrame(() => scrollToBottom());
      }
    }
    // 把活动流的那条助手气泡挂回末尾（append 会把同一个节点搬过来，流式内容与滚动状态都保住）。
    if (liveRunRow) container.append(liveRunRow);
    // 插话队列面板：吃**未过滤**的原始数组（队列行本身是要被滤掉的那种消息）。
    // 放在消息区之外（输入框上方），所以与流式行的复挂、选择面板都不抢位置。
    renderRunGuidance(rawMessages);
    const choiceMessage = pendingChoiceMessage(list);
    const choices = choiceMessage?.metadata?.choices || [];
    const choiceGroups = choiceMessage?.metadata?.choice_groups || [];
    if ((Array.isArray(choiceGroups) && choiceGroups.length) || (Array.isArray(choices) && choices.length)) {
      // 选择面板的临时选择以「会话 + 来源消息」为键存在内存里：历史重渲染只是重新挂载
      // 面板，已答的题与草稿不会被清掉；换会话再切回来同样保留（整页刷新才从首题重来）。
      showChoiceButtons(choices, choiceGroups, {
        messageId: choiceMessage?.id,
        conversationId: state.conversationId,
      });
    }
    else hideChoiceButtons();
    updateContextUsage(list);
  } catch (error) {
    console.error('[naiba] renderMessages 渲染崩溃:', error, '消息数=', list.length);
  }
  // 复挂必须在 replaceChildren 之后：新生成的气泡才有 [data-message-id] 可挂。
  resumeEditComposer(editResume);
}

/**
 * 取当前该展示的选项面板来源消息：从末尾向前扫描。
 * - 遇到 user 消息 → 该组选项已被回答（或本就没有未回答的选项），返回 null；
 * - 遇到「带选项的 assistant」→ 返回它；
 * - 遇到「不带选项的 assistant」（followup 轮次 / 后台任务回执 / 错误重试）→ 继续向前找：
 *   用户还没回复过的那组选项，不能因为后面又追加了一条 AI 消息就整块消失。
 */
export function pendingChoiceMessage(messages) {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message?.role === 'user') return null;
    if (message?.role !== 'assistant') continue;
    const choices = message?.metadata?.choices;
    const groups = message?.metadata?.choice_groups;
    if ((Array.isArray(groups) && groups.length) || (Array.isArray(choices) && choices.length)) {
      return message;
    }
  }
  return null;
}

/* ---------- 对话刻度轨（右侧）：每个用户轮次一条横条 ---------- */

const TURN_RAIL_MAX = 30;          // 同时最多显示 30 条（以视口中心为基准的滑动窗口）
const TURN_TIP_USER_CHARS = 160;   // 概要里用户消息最多保留的字符数（再多交给 CSS 省略号）
const TURN_TIP_REPLY_CHARS = 320;

let turnRailTurns = [];            // [{ anchor, user, reply }]
let turnRailActive = -1;
let turnRailWindow = { start: -1, end: -1 };
let turnRailFrame = 0;
let turnRailBound = false;
// 手机端顶栏「轮次」下拉：刻度轨的等价出口，共用上面这份 turnRailTurns / turnRailActive。
let turnJumpSuppressUntil = 0;   // 下拉跳转后的平滑滚动期间，别被"中途轮次"改写选中项

// 消息数据的文本预览（懒加载下未渲染的轮次没有 DOM，刻度轨概要只能从数据取）。
function messagePreviewText(message, limit) {
  const raw = String((message?.metadata || {}).display_content ?? message?.content ?? '');
  const text = raw.replace(/\s+/g, ' ').trim();
  return text.length > limit ? `${text.slice(0, limit)}…` : text;
}

// 一个「用户轮次」= 一条用户消息 + 它之后（下一条用户消息之前）的助手回复。
// **从 state.messages 收集**（不是从 DOM）：懒加载只渲染窗口内的消息，刻度轨仍要覆盖全部轮次；
// 已渲染的轮次顺带记下锚点元素，供偏移计算与点击跳转使用。
function collectTurns() {
  const messages = state.messages || [];
  const anchors = new Map();
  document.querySelectorAll('#messages .message-row[data-message-id]').forEach((row) => {
    if (row.dataset.messageId) anchors.set(row.dataset.messageId, row);
  });
  const turns = [];
  messages.forEach((message, messageIndex) => {
    if (!message) return;
    if (message.role === 'user') {
      turns.push({
        messageId: String(message.id || ''),
        messageIndex,
        anchor: anchors.get(String(message.id || '')) || null,
        user: messagePreviewText(message, TURN_TIP_USER_CHARS),
        reply: '',
      });
      return;
    }
    if (!turns.length || message.role !== 'assistant') return;
    const reply = messagePreviewText(message, TURN_TIP_REPLY_CHARS);
    if (reply) turns[turns.length - 1].reply = reply;  // 一轮多条助手消息时取最后一条有正文的
  });
  return turns;
}

function turnRailOffsets(container) {
  const base = container.getBoundingClientRect().top - container.scrollTop;
  const offsets = turnRailTurns.map((turn) => (turn.anchor
    ? Math.round(turn.anchor.getBoundingClientRect().top - base)
    : null));
  // 未渲染的轮次没有锚点：按相邻已渲染轮次向上/向下均摊估算。
  // 只用于判定"视口中心在哪一轮"，不参与任何布局。
  const firstKnown = offsets.findIndex((value) => value !== null);
  if (firstKnown < 0) return offsets.map((_, index) => index * 120);
  for (let index = firstKnown - 1; index >= 0; index -= 1) {
    offsets[index] = offsets[index + 1] - 120;
  }
  for (let index = firstKnown + 1; index < offsets.length; index += 1) {
    if (offsets[index] === null) offsets[index] = offsets[index - 1] + 120;
  }
  return offsets;
}

// 视口中心落在哪一轮的垂直范围内，就高亮哪一条。
function turnRailActiveIndex(container, offsets) {
  if (!turnRailTurns.length) return -1;
  const center = container.scrollTop + container.clientHeight / 2;
  let active = 0;
  for (let index = 0; index < offsets.length; index += 1) {
    if (offsets[index] <= center) active = index;
    else break;
  }
  return active;
}

function renderTurnRail() {
  const rail = $('#turnRail');
  const container = $('#messages');
  if (!rail || !container) return;
  turnRailTurns = collectTurns();
  if (turnRailTurns.length < 2) {
    rail.hidden = true;
    turnRailWindow = { start: -1, end: -1 };
    turnRailActive = -1;
    hideTurnTip();
    hideTurnJump();
    return;
  }
  const offsets = turnRailOffsets(container);
  const active = turnRailActiveIndex(container, offsets);
  // 手机端下拉与刻度轨共用同一份轮次模型、同一个 active：不另算一遍，也不会两处漂移。
  renderTurnJump(turnRailTurns, active);
  const total = turnRailTurns.length;
  const span = Math.min(TURN_RAIL_MAX, total);
  const start = Math.max(0, Math.min(active - Math.floor(span / 2), total - span));
  const end = start + span;
  rail.hidden = false;
  if (start === turnRailWindow.start && end === turnRailWindow.end) {
    // 窗口没变：只挪高亮，不重写 DOM（教训 §九.37：每帧重写是迟滞主因）
    if (active !== turnRailActive) {
      turnRailActive = active;
      rail.querySelectorAll('.turn-tick').forEach((tick) => {
        tick.classList.toggle('active', Number(tick.dataset.turnIndex) === active);
      });
    }
    return;
  }
  turnRailWindow = { start, end };
  turnRailActive = active;
  rail.replaceChildren();
  for (let index = start; index < end; index += 1) {
    // 固定尺寸的透明块 = 判定区；可见的线是块里的内层元素（线变长变粗不影响块尺寸）
    const tick = document.createElement('button');
    tick.type = 'button';
    tick.className = 'turn-tick';
    tick.dataset.turnIndex = String(index);
    // 懒加载后"第 N 轮"与 DOM 行不再一一对应，带上该轮用户消息 id 便于定位/断言。
    tick.dataset.turnMessageId = String(turnRailTurns[index]?.messageId || '');
    tick.setAttribute('aria-label', `第 ${index + 1} 轮对话`);
    const line = document.createElement('span');
    line.className = 'turn-tick-line';
    tick.append(line);
    if (index === active) tick.classList.add('active');
    rail.append(tick);
  }
}

function scheduleTurnRail() {
  if (turnRailFrame) return;
  turnRailFrame = requestAnimationFrame(() => {
    turnRailFrame = 0;
    try {
      renderTurnRail();
    } catch (error) {
      // 刻度轨是辅助显示，坏掉不能影响消息渲染——但必须留痕，不静默吞掉。
      console.error('[naiba] 对话刻度轨渲染失败:', error);
    }
  });
}

function ensureTurnTip() {
  let tip = $('#turnTip');
  if (tip) return tip;
  tip = document.createElement('div');
  tip.id = 'turnTip';
  tip.className = 'turn-tip';
  tip.setAttribute('role', 'tooltip');
  tip.hidden = true;
  document.body.append(tip);
  return tip;
}

function showTurnTip(tick) {
  const index = Number(tick.dataset.turnIndex);
  const turn = turnRailTurns[index];
  if (!turn) return;
  const tip = ensureTurnTip();
  tip.innerHTML = `
    <div class="turn-tip-index">第 ${index + 1} 轮</div>
    <div class="turn-tip-user">${escapeHtml(turn.user || '（无文字，仅附件）')}</div>
    <div class="turn-tip-reply">${escapeHtml(turn.reply || '（暂无回复）')}</div>`;
  tip.hidden = false;
  const rect = tick.getBoundingClientRect();
  const left = Math.max(8, rect.left - tip.offsetWidth - 10);
  const top = Math.max(8, Math.min(
    rect.top + rect.height / 2 - tip.offsetHeight / 2,
    window.innerHeight - tip.offsetHeight - 8,
  ));
  tip.style.left = `${left}px`;
  tip.style.top = `${top}px`;
}

function hideTurnTip() {
  const tip = $('#turnTip');
  if (tip) tip.hidden = true;
}

/* ---------- 手机端顶栏「轮次」下拉（桌面刻度轨的等价形态） ---------- */

function turnJumpSelect() {
  return $('#turnJumpSelect');
}

// 选项摘要上限（全角字口径）：原生 <select> 弹层宽度=最长 option 且无法用 CSS 限宽，
// 一条长消息会把所有条目撑成超宽行、尾部大片空白还被窗口右缘硬裁（2026-10-07 本人实测）。
// 24 字 ≈ 顶栏闭合态 260px 能显示的量；完整原文不丢——桌面刻度轨 hover 的 turn-tip 仍显示全文。
const TURN_JUMP_TEXT_LIMIT = 24;

function turnJumpLabel(turn, index) {
  const raw = String(turn?.user || '').replace(/\s+/g, ' ').trim();
  const chars = [...raw]; // 按码点截：emoji / 生僻字不会被拦腰切碎
  const summary =
    chars.length > TURN_JUMP_TEXT_LIMIT
      ? chars.slice(0, TURN_JUMP_TEXT_LIMIT).join('') + '…'
      : raw;
  return `第 ${index + 1} 轮 · ${summary || '（无文字，仅附件）'}`;
}

function hideTurnJump() {
  const select = turnJumpSelect();
  if (!select) return;
  select.hidden = true;
  select.replaceChildren();
}

// 只在「总轮数」变化时重建 <option>：轮数没变只就地刷新文案（流式回复/编辑重渲染都会
// 反复触发刻度轨重建，每帧重写 DOM 是迟滞主因，教训 §九.37）。
function renderTurnJump(turns, active) {
  const select = turnJumpSelect();
  if (!select || !turns || turns.length < 2) return;
  select.hidden = false;
  if (select.options.length !== turns.length) {
    select.replaceChildren();
    turns.forEach((turn, index) => {
      const option = document.createElement('option');
      option.value = String(index);
      option.textContent = turnJumpLabel(turn, index);
      select.append(option);
    });
  } else {
    turns.forEach((turn, index) => {
      const option = select.options[index];
      const label = turnJumpLabel(turn, index);
      if (option && option.textContent !== label) option.textContent = label;
    });
  }
  syncTurnJump(active);
}

// 只挪选中项，不碰 options；跳转后的平滑滚动期间不回写（否则选中项会被中途轮次抢走）。
function syncTurnJump(active) {
  const select = turnJumpSelect();
  if (!select || select.hidden || Date.now() < turnJumpSuppressUntil) return;
  const value = String(Math.max(0, Number(active) || 0));
  if (select.value !== value) select.value = value;
}

// 用户从下拉里选轮次 → 复用刻度轨的 scrollToTurn（内含懒加载"先扩窗口再重收集锚点"），
// 不自己算 scrollTop（教训 §九.56）。
function applyTurnJump(value) {
  const index = Number(value);
  if (!Number.isFinite(index)) return;
  turnJumpSuppressUntil = Date.now() + 700;
  scrollToTurn(index);
  // 动画结束后再同步一次：中途被抑制，落点必须与选中项一致。
  window.setTimeout(() => {
    turnJumpSuppressUntil = 0;
    scheduleTurnRail();
  }, 720);
}

function scrollToTurn(index) {
  let turn = turnRailTurns[index];
  const container = $('#messages');
  if (!turn || !container) return;
  // 懒加载：点到的轮次可能还没渲染 → 先把窗口扩到它，再重新收集锚点。
  if (!turn.anchor) {
    if (!ensureMessageRendered(turn.messageIndex)) return;
    turnRailTurns = collectTurns();
    turn = turnRailTurns[index];
    if (!turn?.anchor) return;
  }
  // 把该轮的用户消息滚到视口垂直中心：这样"视口中心所在轮次"正好是点中的那一条，
  // 跳转后高亮不会跑到隔壁（否则跳转即高亮漂移，用户会以为点错了）。
  const base = container.getBoundingClientRect().top - container.scrollTop;
  const rowRect = turn.anchor.getBoundingClientRect();
  const top = rowRect.top - base - Math.max(0, (container.clientHeight - rowRect.height) / 2);
  container.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
}

export function initTurnRail() {
  const rail = $('#turnRail');
  const container = $('#messages');
  if (!rail || !container || turnRailBound) return;
  turnRailBound = true;
  // 手机端轮次下拉（桌面被 .mobile-only 隐藏）：选中即跳到该轮。
  const jumpSelect = turnJumpSelect();
  if (jumpSelect) jumpSelect.addEventListener('change', () => applyTurnJump(jumpSelect.value));
  container.addEventListener('scroll', scheduleTurnRail, { passive: true });
  // 懒加载：滚到接近顶部就往前预渲染一段（窗口按「轮」扩展，分割线不会与锚点分离）。
  container.addEventListener('scroll', () => {
    if (Date.now() < lazySuppressUntil) return;      // 渲染/程序化滚动，不算用户操作
    if (stickToBottom) return;                        // 仍在底部附近：没在翻历史
    if ((Number(state.renderStart) || 0) > 0 && container.scrollTop <= LAZY_TOP_TRIGGER) {
      extendRenderedWindow();
    }
  }, { passive: true });
  window.addEventListener('resize', scheduleTurnRail);
  window.addEventListener('scroll', hideTurnTip, true);
  rail.addEventListener('click', (event) => {
    const tick = event.target.closest('.turn-tick');
    if (tick) scrollToTurn(Number(tick.dataset.turnIndex));
  });
  rail.addEventListener('mouseover', (event) => {
    const tick = event.target.closest('.turn-tick');
    if (tick) showTurnTip(tick);
  });
  // 用 mouseleave（整条轨道）而不是每根线的 mouseout：块之间切换时不会闪。
  rail.addEventListener('mouseleave', hideTurnTip);
  rail.addEventListener('focusin', (event) => {
    const tick = event.target.closest('.turn-tick');
    if (tick) showTurnTip(tick);
  });
  rail.addEventListener('focusout', hideTurnTip);
  // 消息区结构变化（整轮渲染 / 流式追加 / 编辑重渲染）时重建刻度
  new MutationObserver(scheduleTurnRail).observe(container, { childList: true });
  scheduleTurnRail();
}
