// ============================================================
// 11-run-stream.js —— 拆分自 public/app.js 第 4710-5237 行（阶段 5.1 按域拆分，跨文件引用零改动）
// ============================================================

import { $, api, escapeHtml, randomUuid, notifyComposerChanged, setMemberRevisionDraft, state, toast } from "./01-core.js";
import { pendingContextWarning, showContextWarning } from "./03-media.js";
import { messageElement, renderMemberQueue, scrollToBottom, setStickToBottom } from "./04-messages.js";
import { loadTasks, scheduleTaskSync } from "./06-tasks-plans.js";
import { conversationOpenGeneration, isConversationOpenCurrent, createConversation, loadConversations, openConversation, renderSidebar } from "./08-conversations.js";
import { composerModelChoice, composerModelIsValidated, pendingConversationModelSave, selectedProvider } from "./07-models-agents.js";
import { attachmentChips, folderChips, folderIndexMetadata, missingAttachmentPaths, renderPendingFiles } from "./10-upload.js";
import { beginChoiceSubmit, clearCompactionIndicator, closeQuickMessagePanel, commitChoiceSubmit, handleChatEvent, rollbackChoiceSubmit, setBusy } from "./12-chat-input.js";
import { collapseComposerIfExpanded, hideSkillPopup, parseSkillReferences, renderInputMirror, resizeTextarea, stripSkillReferences, withoutAgentPresets } from "./13-skill-refs.js";
import { hideFilePopup } from "./16-file-refs.js";
import { sendRunInterjection } from "./18-interjections.js";
import { notifyRunDone } from "./20-sound.js";
import { SKILL_SCRIPT_RULES } from "./skill-script-rules.js";
import { goalDraftEnabled, goalInputBlockedReason, goalInputGoal, goalInputLocked, goalIsActive, goalPlan, goalBlocksChat, guardGoalChat, submitGoalInput, submitGoal } from "./31-goals.js";

// 发送前附件存在性校验的互斥标志（模块内私有，不对外共享）：
// 校验要走一次本地 HTTP，await 期间连点发送不能被放过去。
let attachmentPrecheckPending = false;
let memberSending = false, memberRetry = null;
function memberRequest(body) {
  const fingerprint = JSON.stringify(body);
  if (memberRetry?.fingerprint !== fingerprint) memberRetry = { fingerprint, id: randomUuid() };
  return {...body, request_id:memberRetry.id};
}

export function clearRunReconnectTimers() {
  state.runReconnectTimers.forEach((timer) => window.clearTimeout(timer));
  state.runReconnectTimers.clear();
}

export function detachRunConnection() {
  state.abortController?.abort();
  clearVisionProgress();
  stopRunWatchdog();
  // 「重连中…」横幅归 connectionState 管：重连正在进行时**不能**在这里收摊——resumeRun 建立
  // 新连接之前就会调本函数，收了就会在还没连上时报「正在处理」，界面与 connectionState
  // 自相矛盾（2026-09-19 冒烟拍到：状态栏「正在处理」+ state=reconnecting）。
  // 非重连态（换会话 / 换流）才收，且顺序要先还原文本再清思考计时：反了会连条幅现场一起丢。
  if (state.connectionState !== 'reconnecting') {
    settleReconnectStatus();
    clearElapsedStatus();
  }
  state.runWaitShown = false;
  state.runWaitPrevText = '';
  state.runGeneration += 1;
  state.abortController = null;
}

export function detachRunSubscription() {
  detachRunConnection();
  // 换会话：旧订阅的横幅随订阅一起收走，别把「重连中…」带进新会话
  // （这条路径不经过 setConnectionState，见上面的注释）。
  settleReconnectStatus();
  clearElapsedStatus();
  clearCompactionIndicator();
  clearRunReconnectTimers();
  state.chatRunId = '';
  state.runConversationId = '';
  state.runSequence = 0;
  state.runRow = null;
  state.runAttempt = 0;
  state.runReconnectAt = 0;
  state.runProbeMisses = 0;
  state.checkRunEligible = false;
  state.cancelRequested = false;
  state.cancelConversationId = '';
  setConnectionState('connected');
  setBusy(false);
}

// ---- Run 事件流看门狗 / 断线自动重连 / 轮询兜底 / 等待计时 ----
export const RUN_WATCHDOG_INTERVAL = 5000;          // 看门狗扫描周期
export const RUN_WATCHDOG_IDLE = 45000;             // 超 45s 无数据 → 判定为“可能是死流”（>3 次 heartbeat）
export const RUN_WATCHDOG_PROBE_MAX = 2;            // 连续判定空闲超过该次数才真正探针动作
export const RUN_RECONNECT_BASE = 500;              // 退避基准 ms
export const RUN_RECONNECT_MAX = 10000;             // 退避上限 ms
export const RUN_RECONNECT_ATTEMPTS = 3;            // 自动重连上限，超限交还轮询兜底
export const RUN_RECONNECT_COOLDOWN = 15000;        // “服死”后的保守重连冷却 ms，防风暴
export const RUN_STREAM_OPEN_TIMEOUT = 15000;       // 建流（流式 fetch 打开）超时护栏 ms
export const RUN_WAIT_STATUS_IDLE = 6000;           // 无任何新进展字节超过此阈值 → 显示“等待中 · 已等待 X 秒”

export function backoffDelay(attempt) {
  const cap = Math.min(RUN_RECONNECT_MAX, RUN_RECONNECT_BASE * 2 ** Math.max(0, attempt - 1));
  return Math.min(cap, cap / 2 + Math.random() * (cap / 2));
}

// 校验当前仍处于“给定代际的连接所对应的活动流”。
export function isRunGenerationActive(generation, controller = null) {
  if (state.cancelRequested) return false;
  if (state.runGeneration !== generation) return false;
  if (controller && state.abortController !== controller) return false;
  return true;
}

// 带超时的 fetch，避免建流永久挂起（carrier 不 fire onOpen 也不 return）。
export async function fetchRunEvents(runId, controller) {
  let timeoutId = null;
  const timeout = new Promise((_, reject) => {
    timeoutId = window.setTimeout(
      () => reject(new Error('建立事件流超时')),
      RUN_STREAM_OPEN_TIMEOUT,
    );
  });
  try {
    const response = await Promise.race([
      fetch(`/api/runs/${encodeURIComponent(runId)}/events?after=${state.runSequence}`, {
        headers: { Authorization: `Bearer ${state.token}` },
        signal: controller.signal,
      }),
      timeout,
    ]);
    return response;
  } finally {
    if (timeoutId) window.clearTimeout(timeoutId);
  }
}

// 连接状态去重设置（角标依据）。
// 离开「重连中」时在这里统一收走状态栏横幅：横幅的入口是 `setConnectionState('reconnecting')`
// 旁边那句 showElapsedStatus('重连中…','reconnect')，出口就该是同一个状态机——挂在某个具体
// 成功回调上（如 resumeRun 的 response.ok 之后）会漏：resumeRun 建立连接**之前**会先
// 调 detachRunConnection，条幅现场可能已经不在，届时谁也认不出该收谁的场。
// 判据见 settleReconnectStatus（只收重连条幅，不越权动「正在思考 · 已等待 X 秒」）。
export function setConnectionState(next) {
  if (state.connectionState === next) return;
  const previous = state.connectionState;
  state.connectionState = next;
  if (previous === 'reconnecting' && next !== 'reconnecting') settleReconnectStatus();
}

// 显示 “{base} · 已等待 X 秒” 到 #runtimeStatus，每秒刷新；先清除旧计时。
// kind 标记来源（'reconnect' / 'status'）：只有 'reconnect' 会被「恢复出流」单点清除，
// 'status'（思考/工具等待计时）是设计特性，清除口径维持不变。
export function showElapsedStatus(base, kind = 'status') {
  clearElapsedStatus();
  const since = Date.now();
  state.elapsedBase = String(base || '');
  state.elapsedSince = since;
  // 换条幅即重新定归属：这是 elapsedReconnectShown 的唯一写入点（见 01-core.js 的注释）。
  state.elapsedReconnectShown = kind === 'reconnect';
  const update = () => {
    const seconds = Math.max(0, Math.floor((Date.now() - since) / 1000));
    const el = $('#runtimeStatus');
    if (el && state.elapsedBase) el.textContent = `${state.elapsedBase} · 已等待 ${seconds} 秒`;
  };
  update();
  state.elapsedTimer = window.setInterval(update, 1000);
}

export function clearElapsedStatus() {
  if (state.elapsedTimer) window.clearInterval(state.elapsedTimer);
  state.elapsedTimer = null;
  state.elapsedBase = '';
}

export function showCompactionStatus() {
  state.runWaitShown = false;
  state.runWaitPrevText = '';
  showElapsedStatus('正在整理上下文');
}

// 重连已恢复（重连成功或真实内容已到达）：清掉「重连中…」计时并把状态文本还原。
// 判据用 elapsedReconnectShown 而不是计时器现场：detachRunConnection() 会先一步把计时器
// 抹掉，用现场判就等于永远不收摊（见 01-core.js）。只处理重连条幅——思考计时由各自的
// handler 按既有口径清除，不在这里越权。
// 文本按「还在不在跑」还原：残留的归属标记即便晚一步被消费，也只写出当时正确的文案。
export function settleReconnectStatus() {
  if (!state.elapsedReconnectShown) return;
  state.elapsedReconnectShown = false;
  clearElapsedStatus();
  const el = $('#runtimeStatus');
  if (el) el.textContent = state.chatRunId ? '正在处理' : '就绪';
}

export function stopRunWatchdog() {
  if (state.runWatchdogTimer) window.clearInterval(state.runWatchdogTimer);
  state.runWatchdogTimer = null;
  if (state.runWaitTimer) window.clearInterval(state.runWaitTimer);
  state.runWaitTimer = null;
  state.runProbeMisses = 0;
}

export function startRunWatchdog() {
  stopRunWatchdog();
  state.runWatchdogTimer = window.setInterval(runWatchdogTick, RUN_WATCHDOG_INTERVAL);
  // 轻量等待计时：每秒检查“长时间无新进展”，用于显示“等待中 · 已等待 X 秒”。
  state.runWaitTimer = window.setInterval(runWaitTick, 1000);
}

// 无进展等待提示：run 活跃但长时间没有真实内容进展（delta/reasoning/tool/status）
// 时显示“等待中 · 已等待 X 秒”，让用户明白“还在工作而非卡死”。
// 用 runContentActivityAt（不含 heartbeat）作为依据，后台心跳不会重置计数；
// 一有真实进展事件，runContentActivityAt 被刷新，本逻辑自动恢复展示前文本。
export function runWaitTick() {
  if (!state.abortController || !state.runContentActivityAt) return;
  if (state.connectionState === 'reconnecting') return;      // 重连中已单独提示
  if (state.elapsedBase) return;                             // 已有思考/工具计时在展示，不重复
  if (!state.chatRunId && !state.runConversationId) return;
  const idle = Date.now() - state.runContentActivityAt;
  const el = $('#runtimeStatus');
  if (idle >= RUN_WAIT_STATUS_IDLE) {
    if (!state.runWaitShown) {
      state.runWaitShown = true;
      state.runWaitPrevText = el ? el.textContent : '';
    }
    const waitSeconds = Math.max(1, Math.floor(idle / 1000));
    if (el) el.textContent = `等待中 · 已等待 ${waitSeconds} 秒`;
  } else if (state.runWaitShown) {
    // 有进展了，还原此前展示（或回到就绪）。
    state.runWaitShown = false;
    if (el) el.textContent = state.runWaitPrevText || (state.chatRunId ? '正在处理' : '就绪');
    state.runWaitPrevText = '';
  }
}

// 看门狗：检测“流既不推数据也不报错”的死流，并用真实探针区分“流死/服死”。
export function runWatchdogTick() {
  if (state.cancelRequested) return;
  if (!state.abortController || !state.runLastActivityAt) return;
  if (state.runRecovering) return;
  // 冷却期内不行动，避免风暴
  if (state.runReconnectAt && Date.now() < state.runReconnectAt) return;
  if (!state.runConversationId && !state.conversationId) return;
  const idle = Date.now() - state.runLastActivityAt;
  if (idle < RUN_WATCHDOG_IDLE) {
    state.runProbeMisses = 0;
    setConnectionState('connected');
    return;
  }
  state.runProbeMisses += 1;
  if (state.runProbeMisses < RUN_WATCHDOG_PROBE_MAX) return;
  state.runProbeMisses = 0;
  void probeAndRecoverRun();
}

export async function probeAndRecoverRun() {
  if (state.cancelRequested) return;
  const controller = state.abortController;
  const conversationId = state.runConversationId || state.conversationId;
  const runId = state.chatRunId;
  const generation = state.runGeneration;
  if (!controller || !runId || !conversationId) return;
  if (!isRunGenerationActive(generation, controller)) return;
  state.runRecovering = true;
  try {
    // 真实探针：loadTasks 能否成功 → 区分“流死 server 活”与“server 死”。
    await api('/api/tasks');
    if (!isRunGenerationActive(generation, controller)) return;
    console.warn('[naiba] 看门狗：流空闲超限但服务存活，重启流续传 run=', runId);
    if (state.conversationId !== conversationId) return;
    void resumeRun({ id: runId, conversation_id: conversationId }, { fromWatchdog: true });
  } catch (error) {
    // server 死 → 进入带冷却的保守重连，等待轮询兜底
    if (!isRunGenerationActive(generation, controller)) return;
    console.warn('[naiba] 看门狗：检测到服务不可达，进入冷却重连');
    enterReconnectCoolDown(true);
  } finally {
    state.runRecovering = false;
  }
}

export function enterReconnectCoolDown(showTimer = true) {
  setConnectionState('reconnecting');
  state.runReconnectAt = Date.now() + RUN_RECONNECT_COOLDOWN;
  if (showTimer) showElapsedStatus('重连中…', 'reconnect');
}

// 断线自动重连：非 AbortError 且流仍当前时，指数退避 + 抖动后重建流。
export function scheduleRunReconnect(run, controller, generation) {
  if (state.cancelRequested || state.cancelledRunIds.has(String(run?.id || ''))) return;
  if (!run?.id) return;
  if (!isRunGenerationActive(generation, controller)) return;
  state.runAttempt += 1;
  if (state.runAttempt > RUN_RECONNECT_ATTEMPTS) {
    // 超限：解绑当前（已死）控制器，交还轮询兜底，避免状态永远“活动中”却无法被兜底。
    detachRunConnection();
    state.checkRunEligible = true;
    enterReconnectCoolDown(true);
    return;
  }
  setConnectionState('reconnecting');
  state.checkRunEligible = true;
  const delay = backoffDelay(state.runAttempt);
  showElapsedStatus('重连中…', 'reconnect');
  const timer = window.setTimeout(() => {
    state.runReconnectTimers.delete(timer);
    if (state.cancelRequested || state.cancelledRunIds.has(String(run.id))) return;
    if (!isRunGenerationActive(generation, controller)) return;
    // resumeRun 内部会自增 runGeneration，建立新一代连接
    void resumeRun(run, { fromReconnect: true, generation });
  }, delay);
  state.runReconnectTimers.add(timer);
}

export function clearVisionProgress() {
  if (state.visionTimer) window.clearInterval(state.visionTimer);
  state.visionTimer = null;
  state.visionStartedAt = 0;
}

export function createStreamingReasoningBlock(answer) {
  const block = document.createElement('details');
  block.className = 'reasoning-block';
  block.open = true;
  block.dataset.streaming = 'true';
  block.dataset.active = 'true';
  block.innerHTML = '<summary><span class="reasoning-tag">思考中</span></summary><div class="reasoning-content"></div>';
  answer.before(block);
  return block;
}

export function collapseToolReasoningBlock() {
  // 工具调用步骤的思考：坍缩为单行摘要，可点击展开（tool_start 到来时调用）。
  const block = state.streamingReasoningBlock;
  if (!block) return;
  const content = block.querySelector('.reasoning-content');
  block.open = false;
  block.classList.add('tool-reasoning');
  block.dataset.tool = 'true';
  const summary = block.querySelector('summary');
  const clean = (content?.dataset.raw || '').trim();
  const preview = clean.replace(/\s+/g, ' ').slice(0, 96);
  if (summary) {
    summary.innerHTML = preview
      ? `<span class="reasoning-tag">思考</span><span class="reasoning-preview">${escapeHtml(preview)}${clean.length > preview.length ? '…' : ''}</span>`
      : '<span class="reasoning-tag">思考</span>';
  }
  state.streamingReasoningBlock = null;
}

export function createRunRow(run) {
  const row = messageElement({ role: 'assistant', content: '' }, true);
  row.dataset.runId = String(run.id || '');
  row.dataset.runKind = String(run.kind || 'chat');
  $('#messages').append(row);
  state.runRow = row;
  scrollToBottom();
  return row;
}

export async function consumeRunStream(response, row, conversationId, runId, controller, generation = state.runGeneration) {
  state.runLastActivityAt = Date.now();
  state.runContentActivityAt = Date.now();
  startRunWatchdog();
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      const { value, done } = await reader.read();
      // 任何字节（含 heartbeat）都算活跃，防止心跳流被误判死流
      state.runLastActivityAt = Date.now();
      // 代际变了（旧流被 detach/重连取代）则立即中止本消费
      if (!isRunGenerationActive(generation, controller)) break;
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';
      for (const line of lines) {
        if (!line.trim()) continue;
        let event;
        try {
          event = JSON.parse(line);
        } catch (_) {
          continue; // 单行解析失败不致命，跳过
        }
        if (event.type === 'heartbeat') continue;
        if (state.cancelRequested || state.cancelledRunIds.has(String(event.run_id || runId || ''))) break;
        // 真实内容事件（非 heartbeat）→ 更新“内容进展”时间，供“等待中”计时使用。
        state.runContentActivityAt = Date.now();
        const eventRunId = String(event.run_id || runId || state.chatRunId || '');
        if (eventRunId) {
          const cached = state.runEvents[eventRunId] || [];
          cached.push(event);
          state.runEvents[eventRunId] = cached.slice(-2000);
        }
        state.runSequence = Math.max(state.runSequence, Number(event.sequence || 0));
        handleChatEvent(event, row, conversationId, runId);
        // 会话完成提醒（提示音 + 托盘悬浮卡）：只在成功 done 时，error/cancelled 不提醒。
        // notifyRunDone 内部按 runId 去重，重连重放不会叮两声/弹两卡。
        if (event.type === 'done') notifyRunDone(conversationId, eventRunId);
        if (eventRunId && ['done', 'error', 'cancelled'].includes(event.type)) {
          delete state.runEvents[eventRunId];
        }
      }
      if (done) break;
    }
    if (buffer.trim()) {
      let event;
      try {
        event = JSON.parse(buffer);
      } catch (_) {
        event = null;
      }
      if (event && event.type !== 'heartbeat') {
        handleChatEvent(event, row, conversationId, runId);
        // 收尾缓冲区里也可能躺着 done（同上：只认成功结局）。
        if (event.type === 'done') notifyRunDone(conversationId, String(event.run_id || runId || ''));
      }
    }
  } finally {
    // 消费循环正常结束（done/代际失效/被 abort）都停止看门狗；finishRunSubscription 还会再兜底清一次。
    if (state.runWatchdogTimer && state.abortController === controller) stopRunWatchdog();
  }
}

export async function finishRunSubscription(conversationId, controller) {
  const openGeneration = conversationOpenGeneration();
  if (state.abortController === controller) {
    stopRunWatchdog();
    clearElapsedStatus();
    state.runWaitShown = false;
    state.runWaitPrevText = '';
    clearCompactionIndicator();
    state.abortController = null;
    state.chatRunId = '';
    state.runConversationId = '';
    state.runSequence = 0;
    state.runRow = null;
    state.runAttempt = 0;
    state.runReconnectAt = 0;
    state.runProbeMisses = 0;
    state.checkRunEligible = false;
    setConnectionState('connected');
    setBusy(false);
    state.activeConversationRunIds?.delete(String(conversationId || ''));
    renderSidebar();
    scheduleTaskSync(0);
  }
  // 任务面板只是附属同步，不能阻断当前对话的终态重载：任务接口偶发超时/断开时，
  // 旧写法会在这里提前抛出，活动行已经收掉但完整助手消息要等用户手动刷新才出现。
  try {
    await loadTasks();
  } catch (error) {
    console.debug('[naiba] 终态任务同步失败，不阻断对话重载:', error?.message || error);
  }
  if (isConversationOpenCurrent(openGeneration, conversationId) && !state.abortController) {
    try {
      await loadConversations();
    } catch (error) {
      console.debug('[naiba] 终态会话列表同步失败，继续重载当前会话:', error?.message || error);
    }
    if (isConversationOpenCurrent(openGeneration, conversationId)) {
      try {
        await openConversation(conversationId, { expectedGeneration: openGeneration });
      } catch (error) {
        console.debug('[naiba] 终态会话重载失败:', error?.message || error);
      }
    }
  }
}

// ---- 断流提示（**不得改写正文**）----
// 断流只影响「连接这一跳」，不改变这一轮的成败：正文/思考/工具活动都已经在库里的
// run_events 中，重连会按 after 游标把它们原样重放回来。因此这里只加一条**状态提示**，
// 绝不写 `.answer-content`——旧行为会把已经生成好的整段回复换成一行
// 「恢复 Run 失败：network error」，还要等下一次整轮重载才恢复（手机切后台/切网几乎必中）。
const RUN_LINK_NOTICE = 'run-link-notice';

export function clearRunLinkNotice(row) {
  if (!row?.querySelectorAll) return;
  row.querySelectorAll(`.${RUN_LINK_NOTICE}`).forEach((node) => node.remove());
}

export function showRunLinkNotice(row, text) {
  if (!row?.querySelector) return;
  const message = String(text || '').trim();
  if (!message) return;
  clearRunLinkNotice(row);
  const node = document.createElement('div');
  node.className = RUN_LINK_NOTICE;
  node.textContent = message;
  const answer = row.querySelector('.answer-content');
  if (answer && answer.parentNode) answer.parentNode.insertBefore(node, answer);
  else row.append(node);
}

// 断流原因的「说人话」版本：传输层失败各端措辞不同（Failed to fetch / network error /
// Load failed / NetworkError），一律按「连接这一跳坏了」处理；HTTP 状态码是服务端明确拒绝，
// 照实说出来（那是真失败，不是抖动）。
export function runStreamFailureText(error) {
  const message = String(error?.message || '').trim();
  if (/^HTTP \d{3}$/.test(message)) return `恢复 Run 失败：${message}`;
  return '连接中断，正在重连…';
}

export async function resumeRun(run, options = {}) {
  const conversationId = String(run?.conversation_id || '');
  const runId = String(run?.id || '');
  if (!runId || !isConversationOpenCurrent(conversationOpenGeneration(), conversationId)) return;
  if (state.cancelRequested || state.cancelledRunIds.has(runId)) return;
  const sameRun = state.chatRunId === runId && state.runConversationId === conversationId;
  detachRunConnection();
  const generation = state.runGeneration;
  let row = sameRun ? state.runRow : null;
  if (!row?.isConnected) row = createRunRow(run);
  const controller = new AbortController();
  state.abortController = controller;
  state.chatRunId = runId;
  state.runConversationId = conversationId;
  state.activeConversationRunIds ||= new Set();
  state.activeConversationRunIds.add(conversationId);
  renderSidebar();
  if (!sameRun) state.runSequence = 0;
  setBusy(true);
  void (async () => {
    let reconnectScheduled = false;
    try {
      const response = await fetchRunEvents(runId, controller);
      if (!isRunGenerationActive(generation, controller) || state.conversationId !== conversationId) return;
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(payload.error || `HTTP ${response.status}`);
      }
      setConnectionState('connected');   // 离开 reconnect 态即由状态机收走「重连中…」横幅
      clearRunLinkNotice(row);           // 流重新建立：断流提示已经过期，别留在气泡里
      if (row.classList.contains('compaction-running')) showCompactionStatus();
      await consumeRunStream(response, row, conversationId, runId, controller, generation);
    } catch (error) {
      if (error.name !== 'AbortError' && !state.cancelRequested && state.conversationId === conversationId) {
        console.warn('[naiba] Run 事件流中断:', error?.name || '', error?.message || '');
        // 只挂状态提示，正文一个字都不动（重连会重放，整轮重载也会覆盖）。
        showRunLinkNotice(row, runStreamFailureText(error));
      }
      if (error.name !== 'AbortError' && isRunGenerationActive(generation, controller)) {
        // 断线自动重连（指数退避 + 抖动 + 超限交还轮询）。
        // 已排程重连时，状态由 reconnect 计时器/轮询接管，不再 finishRunSubscription 清空。
        reconnectScheduled = true;
        scheduleRunReconnect({ id: runId, conversation_id: conversationId }, controller, generation);
      }
    } finally {
      // 正常结束或被用户 abort（代际失效）时统一收尾；重连接管时不重复清空。
      if (!reconnectScheduled && state.abortController === controller) {
        await finishRunSubscription(conversationId, controller);
      }
    }
  })();
}

export async function resumeConversationRun(conversationId, { openGeneration = conversationOpenGeneration() } = {}) {
  if (!conversationId || !isConversationOpenCurrent(openGeneration, conversationId) || state.abortController || state.cancelRequested) return;
  try {
    const result = await api(`/api/runs?conversation_id=${encodeURIComponent(conversationId)}&active_only=1`);
    if (!isConversationOpenCurrent(openGeneration, conversationId) || state.abortController || state.cancelRequested) return;
    // 只认顶层对话 Run：后台子 Job（parent_job_id 非空）不该让整条会话进入
    // 「运行中」，否则一个卡住的子任务会挡住全部救援入口（后端已过滤，此处防御）。
    const run = (result.runs || []).find(
      (item) => !String(item.parent_job_id || '').trim()
        && ['chat', 'plan_execute'].includes(String(item.kind || '')),
    );
    if (run) await resumeRun(run);
    else setBusy(false);
  } catch (error) {
    console.debug('[naiba] Run 恢复失败:', error.message);
  }
}

export function sendGenuiChatAction(text, conversationId) {
  return sendChatMessage(text, {
    cardSource: { conversationId, openGeneration: conversationOpenGeneration() },
  });
}

function canSendCardAction(source) {
  if (!isConversationOpenCurrent(source.openGeneration, source.conversationId)) {
    toast('已切换对话，请回到卡片所在的会话再操作');
    return false;
  }
  if (goalDraftEnabled() || state.editingMessageId || state.messageEditPendingIds?.has(source.conversationId)) {
    toast('请先完成消息编辑或退出目标草稿，再提交卡片操作');
    return false;
  }
  if (state.chatRunId || state.abortController || state.taskSubmitting || state.cancelRequested || attachmentPrecheckPending) {
    toast('当前对话正在处理请求，操作未发送，请稍后再点卡片');
    return false;
  }
  return true;
}

export async function sendChatMessage(textOverride = '', { skipContextWarning = false, cardSource = null, choiceSource = null } = {}) {
  if (cardSource && !canSendCardAction(cardSource)) return;
  if (state.messageEditPendingIds?.has(String(state.conversationId || ''))) return;
  const revisionOf = !cardSource && state.memberConversationId === state.conversationId ? state.memberRevisionOf : '';
  const goalMode = goalDraftEnabled();
  // GOAL 运行/暂停/等待回答时，输入交给目标自己（跨轮保留）；其余情况沿用原来的
  // 「目标状态未确认」总锁，不能拿一个 goalBlocksChat() 把正常聊天和回答问题一起挡掉。
  if (!goalMode && goalIsActive()) {
    if (!goalInputGoal()) { toast(goalInputBlockedReason()); return; }
    if (goalInputLocked()) { toast('正在确认目标状态，请稍后重试'); return; }
    if (cardSource) { toast('目标未结束，卡片操作未发送'); return; }
  } else if (guardGoalChat()) return;
  const input = $('#messageInput');
  // 无 ID 首发在创建前就读草稿。与进入智能对话时相同，只排除程序插入的 Agent 预设。
  const draft = cardSource ? '' : String(input.value || '');
  const inputText = (!state.conversationId && state.chatModePreference === 'smart' && !state.memberConversationId
    ? withoutAgentPresets(draft) : draft).trim();
  const goalDraftFiles = state.pendingFiles;
  const goalFilesSnapshot = goalMode ? JSON.stringify(state.pendingFiles) : '';
  const buttonText = String(textOverride || '').trim();
  // 点击按钮发送时，把按钮附带的内容与输入框已有内容合并，避免丢失预设（如 agent 预设的 skill 引用）。
  const text = buttonText
    ? (inputText ? `${inputText}\n${buttonText}` : buttonText)
    : inputText;
  const attachmentItems = cardSource ? [] : attachmentChips();
  const folderItems = cardSource ? [] : folderChips();
  const attachments = attachmentItems.map(({ name, path, size, thumb_path }) => ({ name, path, size, thumb_path }));
  // 文件夹只带路径：索引在**发送那一刻**由后端现扫（见 app.folder_indexes_for_send），
  // 前端手上的那份只用于输入区占位与乐观气泡，不重复上传几百条清单。
  const folders = folderItems.map((item) => ({ path: item.path, name: item.name }));
  // 纯附件/纯文件夹轮次（只发文件、不写文字）合法：文字与载荷至少有一个才可发送。
  if ((!text && !attachments.length && !folders.length) || state.taskSubmitting || state.cancelRequested) return;
  const uploadingFile = cardSource ? null : state.pendingFiles.find((file) => file.uploading);
  if (uploadingFile) {
    toast(`请等待「${uploadingFile.name}」上传完成${uploadingFile.progress > 0 ? `（${uploadingFile.progress}%）` : ''}`);
    return;
  }
  if (!selectedProvider() || !composerModelIsValidated()) {
    toast('请先在设置中检查模型，并在会话底部选择检测到的模型');
    return;
  }
  if (!state.conversationId && (cardSource || !await createConversation())) return;
  const selectionConversation = state.conversationId;
  const selectionOpenGeneration = conversationOpenGeneration();
  // 一次发送在多个 await 之后都要按同一个「目标/普通」口径复核，不能只查第一道。
  const goalSendBlocked = () => {
    if (goalDraftEnabled()) return false;
    if (goalIsActive()) return !goalInputGoal() || goalInputLocked();
    return goalBlocksChat();
  };
  while (pendingConversationModelSave(selectionConversation)) {
    try { await pendingConversationModelSave(selectionConversation); }
    catch (error) { toast(`模型设置尚未保存：${error.message}`); return; }
    if (!isConversationOpenCurrent(selectionOpenGeneration, selectionConversation)) return;
  }
  if ((cardSource && !canSendCardAction(cardSource))
      || goalSendBlocked() || goalMode !== goalDraftEnabled() || !isConversationOpenCurrent(selectionOpenGeneration, selectionConversation)) return;
  if (goalMode && !stripSkillReferences(text)) { toast('写下目标后再发送'); return; }
  if ((state.chatRunId || state.abortController) && !goalIsActive()) {
    if (revisionOf) { toast('当前回复结束后才能发送修订'); return; }
    if (goalMode) return;
    if (state.memberConversationId === selectionConversation) {
      if (memberSending) return;
      memberSending = true;
      const sent = new Set(state.pendingFiles);
      try {
        const body = memberRequest({conversation_id:selectionConversation, message:stripSkillReferences(text), display_message:text,
          attachments, folders, model_key:$('#modelSelect').value, model_name:composerModelChoice(),
          skill_policy:{mode:'exclusive',referenced_ids:parseSkillReferences(text).map(tok => tok.skill.id)},member_receipt_only:true});
        const receipt = await api('/api/chat',{method:'POST',body});
        memberRetry = null;
        if (!isConversationOpenCurrent(selectionOpenGeneration, selectionConversation)) return;
        if (String(input.value || '').trim() === inputText) input.value = '';
        state.pendingFiles = state.pendingFiles.filter(file => !sent.has(file));
        renderPendingFiles(); resizeTextarea(); renderInputMirror(); notifyComposerChanged(input);
        renderMemberQueue(receipt.member_queue || []);
        if (receipt.status === 'pending') {
          toast('正在判断');
          void refreshMemberDecision(selectionConversation, selectionOpenGeneration, receipt.member_queue_id);
        } else {
          toast(receipt.member_queue_id ? '已收到，当前步结束后优先处理' : '成员已开始回复');
        }
      } catch (error) { toast(error.message); }
      finally { memberSending = false; }
      return;
    }
    // 运行中：改走**插话队列**（入队后由用户决定何时「引导」），而不是把消息丢掉。
    // 不合并 text 而是把按钮附带的那段传下去：sendRunInterjection 会自己与输入框内容
    // 做同样的拼接，这里若传已合并的结果就会把输入框里的字重复一遍。
    await sendRunInterjection(buttonText);
    return;
  }
  // 空闲会话的上下文提醒：改成"点发送才提醒"——弹窗确认前不提交、不清空草稿；
  // 点「继续发送」后带 skipContextWarning 重新进入本函数。
  if (!skipContextWarning) {
    const warning = pendingContextWarning();
    if (warning) {
      showContextWarning(warning.percent, warning.threshold, {
        mode: 'send',
        onContinue: () => { void sendChatMessage(textOverride, { skipContextWarning: true, cardSource, choiceSource }); },
      });
      return;
    }
  }
  // 附件落地校验（在清空草稿之前）：文件可能已被缓存清理——剔除丢失项、保留文字草稿，
  // 明确提示重新上传，而不是把幽灵路径发给模型（模型只会回"未找到图片文件"）。
  // 校验期间用互斥标志挡住连点（此处新增了 await，之前的守卫是同步无缝的）。
  if (attachments.length) {
    let missing = [];
    if (attachmentPrecheckPending) return;
    attachmentPrecheckPending = true;
    try {
      missing = await missingAttachmentPaths(attachments.map((item) => item.path));
    } finally {
      attachmentPrecheckPending = false;
    }
    if (!isConversationOpenCurrent(selectionOpenGeneration, selectionConversation) || goalSendBlocked()) return;
    if (goalMode && (!goalDraftEnabled() || JSON.stringify(state.pendingFiles) !== goalFilesSnapshot)) return;
    if (missing.length) {
      const missingSet = new Set(missing);
      const names = state.pendingFiles
        .filter((file) => missingSet.has(String(file.path || '')))
        .map((file) => file.name);
      state.pendingFiles = state.pendingFiles.filter((file) => !missingSet.has(String(file.path || '')));
      renderPendingFiles();
      toast(`附件文件已丢失（可能已被缓存清理）：${(names.length ? names : missing).join('、')}。已从待发送列表移除，请重新上传后再发送。`);
      return;
    }
  }
  if (state.messageEditPendingIds?.has(selectionConversation)
      || goalSendBlocked() || !isConversationOpenCurrent(selectionOpenGeneration, selectionConversation)) return;
  if (goalMode) {
    // 附件预检期间可以切会话或改草稿，迟到的预检不能启动旧目标。
    if (!goalDraftEnabled() || String(input.value || '').trim() !== inputText || state.pendingFiles !== goalDraftFiles
        || JSON.stringify(state.pendingFiles) !== goalFilesSnapshot || goalIsActive() || state.chatRunId || state.abortController) return;
    const plan = goalPlan();
    const accepted = await submitGoal({
      conversation_id: selectionConversation,
      message: stripSkillReferences(text),
      display_message: text,
      attachments,
      folders,
      model_key: $('#modelSelect').value,
      model_name: composerModelChoice(),
      skill_policy: { mode: 'exclusive', referenced_ids: parseSkillReferences(text).map(tok => tok.skill.id) },
      web_search_enabled: state.webSearchEnabled,
      ...(plan ? { plan } : {}),
    });
    if (accepted && isConversationOpenCurrent(selectionOpenGeneration, selectionConversation)) {
      collapseComposerIfExpanded();
      renderPendingFiles();
      resizeTextarea();
      renderInputMirror();
      hideSkillPopup();
      hideFilePopup();
      closeQuickMessagePanel();
      try { await openConversation(selectionConversation, { expectedGeneration: selectionOpenGeneration }); }
      catch (error) { toast(`目标已创建，加载对话失败：${error.message}`); }
    }
    return;
  }
  if (!goalMode && goalIsActive()) {
    // 目标运行/等待/暂停：输入交给目标收件箱（跨轮保留），既不另开普通 Run，也不走
    // Run 插话队列（那条通道在 GOAL 下被后端拒绝）。目标是 needs_user 且模型主动提问时，
    // 这条输入会让目标自动续办；配置/写入类 needs_user 只保存，仍要用户点「继续目标」。
    if (folders.length) { toast('文件夹不能随目标输入发送：请先移除文件夹再发送'); return; }
    if (!goalInputGoal()) { toast(goalInputBlockedReason()); return; }
    if (goalInputLocked()) { toast('正在确认目标状态，请稍后重试'); return; }
    const choiceSubmit = choiceSource ? beginChoiceSubmit(choiceSource) : false;
    const sentFilePaths = new Set(attachments.map((item) => String(item.path || '')));
    const inputSnapshot = String(input.value || '');
    const accepted = await submitGoalInput({
      conversation_id: selectionConversation,
      content: stripSkillReferences(text),
      display_content: text,
      attachments,
      kind: choiceSource ? 'answer' : 'message',
    });
    if (accepted) {
      commitChoiceSubmit();       // 有选择题提交事务时一并失效；普通输入为 no-op
      // 只移除本次确实发出去的附件；预检/提交期间新加的图片不能被一起清掉。
      state.pendingFiles = state.pendingFiles.filter((file) => !sentFilePaths.has(String(file.path || '')));
      renderPendingFiles();
      if (String(input.value || '') === inputSnapshot) input.value = '';
      collapseComposerIfExpanded();
      resizeTextarea();
      renderInputMirror();
      hideSkillPopup();
      hideFilePopup();
      closeQuickMessagePanel();
      if (isConversationOpenCurrent(selectionOpenGeneration, selectionConversation)) {
        try { await openConversation(selectionConversation, { expectedGeneration: selectionOpenGeneration }); }
        catch (error) { toast(`目标输入已保存，加载对话失败：${error.message}`); }
      }
    } else if (choiceSubmit) {
      rollbackChoiceSubmit();
    }
    return;
  }
  // 用户新发起一轮：恢复跟随，让新答复从底部开始流式显示。
  setStickToBottom(true);
  // 新消息提交使旧选择面板失效：先只隐藏（不清临时选择），请求被受理后才真正失效，
  // 被拒（网络错误 / 409）时把面板连答案一起还给用户（见 restoreRejectedSubmit）。
  beginChoiceSubmit(choiceSource);
  // 卡片载荷是模型生成的交互数据，不从其中解析用户的 /Skill 引用。
  const referencedIds = cardSource ? [] : parseSkillReferences(text).map((tok) => tok.skill.id);
  const messageText = cardSource ? text : stripSkillReferences(text);
  const conversationId = state.conversationId;
  const openGeneration = conversationOpenGeneration();
  // 提交被拒时要原样还回去的完整草稿（含文件夹 chip）：只还 attachments 会静默吞掉文件夹。
  const pendingSnapshot = cardSource ? [] : state.pendingFiles.map((item) => ({ ...item }));
  if (!cardSource) {
    state.pendingFiles = [];
    renderPendingFiles();
    input.value = '';
    // 发送后收回折叠态：内容已清空，留着大输入框没有意义（编辑态确认同样是这条路径）。
    collapseComposerIfExpanded();
    resizeTextarea();
    renderInputMirror();
    hideSkillPopup();
    hideFilePopup();
    closeQuickMessagePanel();
  }
  if ($('#emptyState')) $('#emptyState').hidden = true;
  const optimisticUser = {
    role: 'user',
    content: messageText,
    metadata: {
      attachments,
      display_content: text,
      // 乐观气泡用前端手上那份索引渲染（同一字段名，落库版本由后端在发送后写回）。
      folder_indexes: folderItems.map(folderIndexMetadata),
    },
  };
  const optimisticRow = messageElement(optimisticUser);
  $('#messages').append(optimisticRow);
  // 懒加载的渲染窗口以 state.messages 为准（刻度轨也从它收集轮次）：
  // 乐观插入的这轮同步进数组，刻度轨才会立刻多出这一条。
  state.messages = [...(state.messages || []), optimisticUser];
  const row = createRunRow({ id: '', kind: 'chat' });
  // 关闭提醒后再点发送，和直接点「继续发送」算同一次提醒。
  if (skipContextWarning || (conversationId && state.contextWarningBeforeSend === conversationId)) {
    row.dataset.contextWarningShown = '1';
    state.contextWarningBeforeSend = '';
  }
  const controller = new AbortController();
  const runGeneration = ++state.runGeneration; // 本段对话流的新一代
  state.abortController = controller;
  state.runConversationId = conversationId;
  state.activeConversationRunIds ||= new Set();
  state.activeConversationRunIds.add(String(conversationId || ''));
  renderSidebar();
  state.runSequence = 0;
  state.cancelRequested = false;
  state.cancelConversationId = '';
  setBusy(true);
  // 本轮提交被拒时的回退：把草稿文字、待发送附件与选择面板（含已选答案）放回用户手上，
  // 而不是让一次网络抖动或 409 直接吞掉用户刚答好的选择。
  const restoreRejectedSubmit = () => {
    rollbackChoiceSubmit();
    if (cardSource) return;
    if (!String(input.value || '').trim()) {
      input.value = text;
      resizeTextarea();
      renderInputMirror();
      notifyComposerChanged(input);
    }
    if (!state.pendingFiles.length && pendingSnapshot.length) {
      state.pendingFiles = pendingSnapshot.map((item) => ({ ...item }));
      renderPendingFiles();
    }
  };
  let requestAccepted = false;   // 服务端已受理（拿到 2xx、流开始）——此后的断线不是「提交失败」
  let reconnectScheduled = false;
  try {
    const response = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${state.token}` },
      body: JSON.stringify((state.memberConversationId === conversationId ? memberRequest : body => body)({
        conversation_id: conversationId,
        message: messageText,
        ...(revisionOf ? {revision_of_message_id: revisionOf} : {}),
        display_message: text,
        attachments,
        folders,
        model_key: $('#modelSelect').value,
        model_name: composerModelChoice(),
        skill_policy: {
          mode: 'exclusive',
          referenced_ids: referencedIds,
        },
        web_search_enabled: state.webSearchEnabled,
      })),
      signal: controller.signal,
    });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      if (response.status === 409 && payload.active_run_id) {
        if (!isConversationOpenCurrent(openGeneration, conversationId)) return;
        detachRunSubscription();
        if (!await openConversation(conversationId, { expectedGeneration: openGeneration })) return;
        restoreRejectedSubmit();
        toast('当前对话已有 Run，已恢复其进度');
        return;
      }
      throw new Error(payload.error || `HTTP ${response.status}`);
    }
    // 请求已被受理：旧面板与其临时选择现在才真正失效（重试/换会话都不会再弹回来）。
    commitChoiceSubmit();
    requestAccepted = true;
    if (state.memberConversationId === conversationId) memberRetry = null;
    if (response.status === 202) {
      // 202 = 已入队、尚未执行：这条消息还没有落库成会话消息，只在成员队列里。
      // 前面已经发生的乐观副作用必须对称回收，否则气泡会「发出去又消失」，
      // 队列面板里还会把同一句话再显示一遍，state.messages 也被一条未落库的行污染。
      const payload = await response.json().catch(() => ({}));
      optimisticRow.remove();
      if (state.messages?.at(-1) === optimisticUser) state.messages = state.messages.slice(0, -1);
      row.remove();
      if (state.runRow === row) state.runRow = null;
      if (revisionOf && revisionOf === state.memberRevisionOf) setMemberRevisionDraft('');
      renderMemberQueue(payload.member_queue || []);
      toast('已加入成员队列');
      return;
    }
    if (revisionOf && revisionOf === state.memberRevisionOf) setMemberRevisionDraft('');
    if (cardSource && isConversationOpenCurrent(openGeneration, conversationId)) toast('卡片操作已发送到主对话');
    await consumeRunStream(response, row, conversationId, state.chatRunId, controller, runGeneration);
  } catch (error) {
    // 提交确定性失败（请求没被受理）→ 丢掉幂等指纹：用户改主意后重发完全相同的内容
    // 不能被上一次失败的 request_id 当成重复请求吞掉。受理后的断线仍保留指纹（重连语义）。
    if (!requestAccepted && state.memberConversationId === conversationId) memberRetry = null;
    if (error.name !== 'AbortError' && isConversationOpenCurrent(openGeneration, conversationId)) {
      if (requestAccepted) {
        // 流已受理、中途断线（手机切后台杀连接是最常见诱因）：后端 Run 还在跑，
        // 绝不能按「提交被拒」把草稿回填——那会让用户以为没发出去再发一次（撞 ACTIVE_RUN），
        // 正是「切后台后上一次提问自己回到输入框」的根因。交给断线重连接回进度；
        // 还没拿到 runId（run_started 未到达）时按「会话当前活动 Run」查询兜底。
        const dropRunId = String(state.chatRunId || row.dataset.runId || '');
        if (dropRunId) {
          reconnectScheduled = true;
          scheduleRunReconnect({ id: dropRunId, conversation_id: conversationId }, controller, runGeneration);
        } else {
          // 还没拿到 runId：resumeConversationRun 要求 abortController 为空，
          // 先按「换流」口径解绑本代连接再走活动 Run 查询兜底（同 409 分支的顺序）。
          detachRunSubscription();
          await openConversation(conversationId, { expectedGeneration: openGeneration });
        }
      } else {
        row.querySelector('.answer-content').innerHTML = `<p>请求失败：${escapeHtml(error.message)}</p>`;
        restoreRejectedSubmit();
        if (cardSource) toast(`卡片操作发送失败：${error.message}`);
      }
    }
  } finally {
    // 重连已排程时状态由 reconnect 计时器/轮询接管（与 resumeRun 的收尾约定一致），
    // 这里不能 finishRunSubscription 清空，否则刚排上的重连立刻失去 runId 与代际。
    if (!reconnectScheduled && state.abortController === controller) await finishRunSubscription(conversationId, controller);
  }
}

// 保留旧导出接口；文案本体在无依赖模块中，安装/编辑初始化不再受循环导入顺序影响。
export { SKILL_SCRIPT_RULES } from "./skill-script-rules.js";

export const SKILL_INSTALL_PRESET =
  '用户希望在本应用内通过你安装一个 Skill。本会话已为你启用 install_skill / unpack_skill_archive（以及读取/编辑/写入文件）工具。'
  + '请按以下流程执行，并【先等待用户给出具体指令】：\n'
  + '1. 等待用户说明要安装来源。来源只支持：本地文件夹、单个 .md 文件、或一个 .zip 压缩包（rar/7z 暂不支持，提醒用户先转成 zip）。\n'
  + '2. 拿到来源后：\n'
  + '   - 文件夹：直接用 read_file 确认其顶层或下一级存在 SKILL.md；\n'
  + '   - 单个 .md：直接用 read_file 读取；\n'
  + '   - 压缩包：先调 unpack_skill_archive{archive_path}（后端会做强校验并解压到工作区 .skill_incoming），再用 read_file 确认解压出的 SKILL.md。\n'
  + '3. 校验 SKILL.md：确认它能被识别为 Skill——必须包含 YAML frontmatter，且同时有 name 与 description。若不合法（缺 frontmatter、缺 name/description、格式错误），用 edit_file/write_file 帮用户修正后再继续。\n'
  + '4. 附带脚本的 Skill：按下面的脚本规范检查并整理（脚本放在 scripts/ 子目录、显式 UTF-8），必要时用 write_file/edit_file 移动到 scripts/ 并修正编码写法，再继续安装。\n'
  + '5. 安装：\n'
  + '   - 文件夹/解压后的文件夹 → install_skill{source_path: <该文件夹绝对路径>}；\n'
  + '   - 单个 .md → install_skill{source_path: <该 .md 绝对路径>}。\n'
  + '6. 安装成功后：清理工作区 .skill_incoming 下的临时解压目录（unpack_skill_archive 留下的那个），并告知用户该 Skill 已安装、如何再次使用（可通过 /技能名 引用）。\n'
  + '7. 若用户给的来源不是有效的 Skill（无合法 SKILL.md 或不是上述类型），不要强行安装，向用户说明并请其提供正确的来源。\n\n'
  + SKILL_SCRIPT_RULES;


async function refreshMemberDecision(conversationId, generation, decisionId) {
  const current = () => isConversationOpenCurrent(generation, conversationId);
  const prefix = `decision:${decisionId}:`;
  for (let attempt = 0; attempt < 48 && current(); attempt++) {
    await new Promise(resolve => setTimeout(resolve, attempt < 4 ? 500 : 2000));
    if (!current()) return;
    try {
      const payload = await api(`/api/conversations/${encodeURIComponent(conversationId)}`);
      if (!current()) return;
      const messages = payload.conversation?.messages || payload.messages || [];
      if (messages.some(m => m.role === 'assistant' && m.metadata?.crew_decision_key?.startsWith(prefix))) {
        await openConversation(conversationId, {expectedGeneration:generation});
        return;
      }
    } catch (error) {
      if (current()) console.warn('成员答复刷新失败', error);
      return;
    }
  }
}
