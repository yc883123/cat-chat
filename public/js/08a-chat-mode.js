// 对话模式是此浏览器的界面和新建偏好。切换时不导航、不保存会话设置，也不重建消息列表。
import { $, $$, notifyComposerChanged, readStoredValue, state } from './01-core.js';
import { withoutAgentPresets } from './13-skill-refs.js';

const MODE_KEY = 'naibaChatMode';
const label = mode => mode === 'smart' ? '智能' : '专业';

function savePreference() {
  try { localStorage.setItem(MODE_KEY, state.chatModePreference); }
  catch (_) { /* 禁用本地存储时，偏好仅在当前页面生效。 */ }
}

export function markChatModeFirstVisit(returning) {
  if (state.memberConversationId || readStoredValue(MODE_KEY) !== null) return;
  // 首次配置 API 的人只看原来的向导；这次也记下默认值，避免下次被当作升级用户。
  savePreference();
  $('#chatModeUpgrade').hidden = !returning;
}

function syncModeScope() {
  const preferred = state.chatModePreference;
  const current = state.smartConversation ? 'smart' : 'pro';
  const different = Boolean(state.conversationId) && current !== preferred;
  const activeMode = state.conversationId ? current : preferred;
  // 「更换 Agent」分支是专业对话，首发前必须能直接选择，不因此改写智能偏好。
  const conversation = state.conversations.find(item => item.id === state.conversationId);
  const branchPick = current === 'pro' && Boolean(conversation?.branched_from_id)
    && !conversation.enabled_tool_ids?.length && !state.firstTurnInfo;
  document.body.dataset.branchAgentPick = String(branchPick);
  $('#chatModeLabel').textContent = activeMode === 'smart' ? '智能模式' : '专业对话';
  const note = $('#chatModeNote');
  const scope = different
    ? `当前对话沿用${label(current)}模式，${label(preferred)}模式在新对话生效。`
    : '切换只影响界面和新对话，当前对话的权限不变。';
  note.hidden = !different;
  note.textContent = different ? scope : '';
  $('#chatModeScope').textContent = scope;
  const title = `选择对话模式（新对话：${label(preferred)}）`;
  $('#chatModeToggle').title = title;
  $('#chatModeToggle').setAttribute('aria-label', title);
}

function bindPopover(trigger, panel, right = false) {
  panel.addEventListener('beforetoggle', event => {
    const open = event.newState === 'open';
    trigger.setAttribute('aria-expanded', String(open));
    if (!open) return;
    const rect = trigger.getBoundingClientRect();
    panel.style.top = `${rect.bottom + 4}px`;
    if (right) panel.style.right = `${Math.max(8, window.innerWidth - rect.right)}px`;
    else panel.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - 312))}px`;
  });
  const close = () => { if (panel.matches(':popover-open')) panel.hidePopover(); };
  panel.addEventListener('click', event => { if (event.target.closest('button')) close(); });
  window.addEventListener('resize', close);
  document.addEventListener('naiba:app-view', close);
}

export function bindChatMode(onPreferenceChange) {
  if (state.memberConversationId) return;
  const mobile = window.matchMedia('(max-width: 760px)');
  const more = $('#smartMoreMenu');
  const actions = $('.topbar-actions');
  const files = $('#openFileTabs'), aux = $('#openAuxChats'), refresh = $('#reloadPage');
  // 挪动原按钮而非复制一套。文件标签、辅助对话的计数、显隐和事件仍由原模块负责。
  function placeActions() {
    const compact = state.chatModePreference === 'smart' && mobile.matches;
    if (compact) more.append(files, aux, refresh);
    else if (refresh.parentNode === more) {
      actions.prepend(files, aux);
      actions.insertBefore(refresh, $('#smartMoreButton'));
    }
  }
  function applyMode(mode) {
    state.chatModePreference = mode;
    document.body.dataset.chatMode = mode;
    $('#advancedCompaction').open = mode === 'pro';
    for (const button of $$('#chatModeMenu button')) {
      button.setAttribute('aria-pressed', String(button.dataset.chatModeChoice === mode));
    }
    placeActions();
    onPreferenceChange();
    syncModeScope();
  }
  function choose(mode) {
    const messages = $('#messages');
    // 切换用量行和手机顶栏会改变内容高度。阅读历史时保留首条可见消息的位置，原在底部则继续贴底。
    const top = messages.getBoundingClientRect().top;
    const bottom = messages.scrollHeight - messages.scrollTop - messages.clientHeight <= 2;
    const anchor = !bottom && [...messages.children].find(row => row.getBoundingClientRect().bottom > top);
    const offset = anchor && anchor.getBoundingClientRect().top - top;
    $('#chatModeUpgrade').hidden = true;
    applyMode(mode);
    savePreference();
    if (bottom) messages.scrollTo({ top: messages.scrollHeight, behavior: 'instant' });
    else if (anchor) messages.scrollBy({ top: anchor.getBoundingClientRect().top - messages.getBoundingClientRect().top - offset, behavior: 'instant' });
  }
  bindPopover($('#chatModeToggle'), $('#chatModeMenu'));
  bindPopover($('#smartMoreButton'), more, true);
  mobile.addEventListener('change', placeActions);
  document.addEventListener('naiba:conversation-changed', () => {
    syncModeScope();
    if (!state.smartConversation || state.editingMessageId) return;
    const input = $('#messageInput');
    const draft = withoutAgentPresets(input.value);
    if (draft !== input.value) {
      input.value = draft;
      notifyComposerChanged(input);
    }
  });
  for (const button of $$('[data-chat-mode-choice]')) {
    button.addEventListener('click', () => choose(button.dataset.chatModeChoice));
  }
  applyMode(readStoredValue(MODE_KEY) === 'pro' ? 'pro' : 'smart');
}
