// ============================================================
// 05-bootstrap.js —— 拆分自 public/app.js 第 1502-1605 行（阶段 5.1 按域拆分，跨文件引用零改动）
// ============================================================

import { $, $$, api, initializeAppearance, setAppView, setServerStatus, state, syncAppearanceFromBootstrap, syncSidebarPrefsFromBootstrap, toast } from "./01-core.js";
import { loadTasks, startTaskSync } from "./06-tasks-plans.js";
import { populateModels, renderAgents, renderUpdateStatus, startUpdatePoll as startFastUpdatePoll } from "./07-models-agents.js";
import { loadConversationPromptPresets, loadConversations, openConversation, restoreSidebarWidth, setSidebarScrollToActive, startConversationSync, syncCurrentConversation } from "./08-conversations.js";
import { loadProviderPresets, migrateLegacyToolTemplates, populateAppearanceSettings, populateRuntimeSettings, populateSearchSettings, populateSkillSizeSetting, populateVisionSettings, renderAgentManager, renderAgentSkillPicker, renderMcp, renderProviders, renderSkills, startMcpPoll } from "./09-settings.js";
import { renderInputMirror } from "./13-skill-refs.js";
import { loadStarterPrompts } from "./12-chat-input.js";
import { restoreStudioViewFromPrefs } from "./22-navigation.js";
import { maybeShowOnboarding } from "./19-onboarding.js";
export async function authenticate(token) {
  const response = await fetch('/api/auth', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token }),
  });
  if (!response.ok) throw new Error('访问口令不正确');
  state.token = token;
  try { localStorage.setItem('naibaChatToken', token); } catch (_) { /* 仅当前页面有效 */ }
}

export function renderNetworkAccess() {
  const access = state.bootstrap || {};
  const configuredHost = String(access.settings?.host || '0.0.0.0');
  const pendingRestart = Boolean(access.lan_restart_required);
  const pending = access.deferred?.includes('network');
  const address = pending ? '正在获取地址' : access.lan_enabled && access.lan_url
    ? access.lan_url
    : (pendingRestart || configuredHost === '127.0.0.1' ? '当前仅本机访问' : '手机访问不可用');
  const reason = pendingRestart
    ? '手机访问已启用，请完全退出并重新启动 Cat Chat。'
    : (access.lan_reason || '手机与电脑需连接同一局域网。');
  $('#lanAddress').textContent = address;
  $('#connectionAddress').textContent = access.lan_url || access.local_url || '未检测到可用地址';
  $('#connectionReason').textContent = reason;
  $('#enableLanActions').hidden = pending || access.lan_enabled || pendingRestart || configuredHost === '0.0.0.0';
  const copyButton = $('#copyAddress');
  copyButton.disabled = !access.lan_enabled || !access.lan_url;
  copyButton.title = copyButton.disabled ? reason : '复制手机访问地址';
}

// 只补自己的字段。重试、手动重扫或修改 Skill 后，旧请求不能覆盖新目录或用户输入。
function loadHomeExtras(home, headers) {
  const read = async path => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 30000);
    try { return await api(path, { headers, signal: controller.signal }); }
    finally { clearTimeout(timer); }
  };
  const originalSkills = home.skills;
  if (home.deferred?.includes('skills')) {
    read('/api/bootstrap/skills').then(data => {
      if (state.bootstrap !== home || home.skills !== originalSkills) return;
      if (!Array.isArray(data.skills)) throw new Error('Skill 目录响应无效');
      home.skills = data.skills;
      home.deferred = home.deferred.filter(key => key !== 'skills');
      renderSkills($('#skillSearch')?.value || '');
      if ($('#agentDialog')?.open) renderAgentSkillPicker();
      renderInputMirror();
      document.dispatchEvent(new Event('naiba:skills-loaded'));
    }).catch(error => {
      if (state.bootstrap !== home || home.skills !== originalSkills) return;
      home.deferred = home.deferred.filter(key => key !== 'skills');
      home.skillsUnavailable = true;
      renderSkills();
      document.dispatchEvent(new Event('naiba:skills-loaded'));
      toast('Skill 目录加载失败，可在设置 → Skills 管理中重新扫描');
      console.debug('[naiba] Skill 目录加载失败:', error.message);
    });
  }
  if (home.deferred?.includes('network')) {
    read('/api/bootstrap/network').then(access => {
      if (state.bootstrap === home) Object.assign(home, access);
    }).catch(() => {
      home.lan_reason = '暂时无法获取手机访问地址';
    }).finally(() => {
      if (state.bootstrap !== home) return;
      home.deferred = home.deferred.filter(key => key !== 'network');
      renderNetworkAccess();
    });
  }
}

export async function enableLanAccess() {
  try {
    const result = await api('/api/settings', { method: 'POST', body: { host: '0.0.0.0' } });
    Object.assign(state.bootstrap.settings, result.settings || {});
    state.bootstrap.lan_restart_required = Boolean(result.restart_required);
    renderNetworkAccess();
    toast('手机访问已启用，请完全退出并重新启动 Cat Chat');
  } catch (error) {
    toast(`启用手机访问失败：${error.message}`);
  }
}

// 成员 iframe 与宿主同源，但这里**不能**把宿主的原生桥整个交出去：
// iframe 里渲染的是模型输出的 markdown/HTML，一旦这条渲染链出现 XSS，
// 直接把 window.pywebview 传过去等于把原生文件读写也一起交出去。
// 只转发成员对话真正用到的几个方法，其余一律不暴露。
const MEMBER_BRIDGE_METHODS = [
  'naibaSaveFileAs',        // 图片/附件「另存为」
  'naibaOpenFile',          // 文件 chip「打开」
  'naibaRevealInFolder',    // 文件 chip「打开所在文件夹」
  'naibaOpenFolder',        // 产物目录定位
  'copy_image_to_clipboard',
  'naibaClipboardPayload',  // 右键「粘贴」图片/文件
  'naibaUploadLocalPaths',  // 拖入/粘贴文件的 spool 上传
  'naibaFolderDrop',        // 拖入文件夹的路径回传
  'naibaWindowHidden',      // 完成提醒前判断窗口是否隐藏
  'naibaNotifyTaskDone',
];

function memberNativeBridge(parent) {
  const source = parent?.api;
  if (!source) return null;
  const api = {};
  for (const name of MEMBER_BRIDGE_METHODS) {
    const method = source[name];
    if (typeof method === 'function') api[name] = (...args) => method.apply(source, args);
  }
  return { api };
}

function adoptMemberNativeBridge() {
  if (window.pywebview) return;
  const bridge = memberNativeBridge(window.parent?.pywebview);
  if (bridge) window.pywebview = bridge;
}

export async function initialize() {
  // 尽早应用本地偏好，避免首屏闪烁；bootstrap 返回后再以服务端配置同步。
  if (state.memberConversationId) {
    document.documentElement.classList.add('member-chat-document');
    // Desktop file actions and clipboard use the same native bridge as the host.
    adoptMemberNativeBridge();
    // 宿主的桥可能晚于 iframe 就绪（pywebviewready 在顶层文档触发）。
    try { window.parent?.addEventListener?.('pywebviewready', adoptMemberNativeBridge); } catch (_) { /* 跨源保护 */ }
  }
  setAppView('chat');
  initializeAppearance();
  restoreSidebarWidth();
  setSidebarScrollToActive(true);
  const headers = { 'X-Cat-Startup': String(Date.now()) };
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 20000);
  try {
    state.bootstrap = await api('/api/bootstrap', { signal: controller.signal, headers });
  } catch (error) {
    if (controller.signal.aborted) throw new Error(`首页数据加载超时（启动编号 ${headers['X-Cat-Startup']}）`);
    if (state.memberConversationId || ![401, 403].includes(error.status)) throw error;
    state.token = '';
    try {
      localStorage.removeItem('naibaChatToken');
      localStorage.removeItem('lanSkillToken');
    } catch (_) { /* 禁用存储时仍允许重新验证。 */ }
    $('#authDialog').showModal();
    return false;
  } finally {
    clearTimeout(timer);
  }
  syncAppearanceFromBootstrap(state.bootstrap);
  // 侧栏「分组与排序」三项偏好：服务端 settings.sidebar 覆盖默认值（loadConversations
  // 之前必须就位，否则首次渲染会用默认口径画一遍再跳）。
  syncSidebarPrefsFromBootstrap(state.bootstrap);
  populateAppearanceSettings();
  const migration = state.bootstrap.data_location?.migration;
  if (migration?.migrated) {
    const restored = [
      migration.config ? 'API 配置' : '',
      migration.data ? '对话数据' : '',
    ].filter(Boolean).join('和');
    toast(`已从旧目录恢复${restored || '数据'}`);
  }
  setServerStatus(true);
  state.workspaces = Array.isArray(state.bootstrap?.workspaces) ? state.bootstrap.workspaces : [];
  // 「我的工具集」随 bootstrap 带回（后端 config.json 的 tool_sets），卡片渲染不再依赖额外请求。
  state.toolTemplates = Array.isArray(state.bootstrap?.tool_sets) ? state.bootstrap.tool_sets : [];
  renderNetworkAccess();
  populateModels();
  renderAgents();
  renderAgentManager();
  // 老版本把工具集存在 localStorage（冻结版每次退出都会清空）：这里做一次性搬迁，不阻塞启动。
  if (!state.memberConversationId) void migrateLegacyToolTemplates();
  // 恢复模式 Tab 状态
  $$('.mode-tab').forEach(tab => tab.classList.toggle('active', tab.dataset.mode === state.mode));
  populateRuntimeSettings();
  populateVisionSettings();
  populateSearchSettings();
  populateSkillSizeSetting();
  renderSkills();
  renderProviders();
  renderMcp();
  renderUpdateStatus(state.bootstrap.update || {});
  loadHomeExtras(state.bootstrap, headers);
  // 会话同步独立启动，快捷提示词、开场白和任务列表的加载不能挡住轮询。
  startConversationSync();
  void loadConversationPromptPresets().catch(error => console.debug('[naiba] 快捷提示词加载失败:', error.message));
  if (state.memberConversationId) {
    if (!await openConversation(state.memberConversationId)) throw new Error('成员对话未打开');
    window.frameElement?.addEventListener('member-inbox-refresh', () => { void syncCurrentConversation(); });
    window.frameElement?.dispatchEvent(new Event('member-chat-ready'));
    await loadTasks();
    startTaskSync();
    return;
  }
  await loadConversations({ startupHeaders: headers });
  // 上次停在哪个视图（对话 / 工作台）由服务端偏好恢复：放在会话加载之后，
  // 侧栏与各功能页才有数据可渲染；早于会话说不上「回到原处」。
  restoreStudioViewFromPrefs();
  await loadStarterPrompts();
  await loadTasks();
  startTaskSync();
  startMcpPoll();
  // 供应商模板（「只填 API Key」的接入名单）与首启引导：设置弹层与向导共用同一份名单，
  // 拿不到名单时退化成全手填路径，不弹空窗、不阻塞启动。
  await loadProviderPresets();
  await maybeShowOnboarding();
  startUpdatePoll();
}

// 后台检查可能启动时才开始（checking 阶段），前端以 30 秒间隔轮询感知结果。
const UPDATE_BUSY = ['checking', 'downloading', 'restarting'];
const updateBusy = (status) => UPDATE_BUSY.includes((status || {}).phase);
export function startUpdatePoll() {
  if (state.updatePollTimer) return;
  // 处于检查/下载/重启中时必须接上 07 的 500ms 快速轮询：本函数下面的慢轮询遇到 busy 会
  // 直接跳过，只靠它的话，重开页面或另一个客户端发起更新后，界面会永远停在旧进度上。
  if (updateBusy(state.bootstrap.update)) startFastUpdatePoll();
  state.updatePollTimer = window.setInterval(async () => {
    const status = state.bootstrap.update || {};
    if (updateBusy(status)) return;
    try {
      const next = await api('/api/update');
      if (next.checked_at !== status.checked_at || next.phase !== status.phase) {
        state.bootstrap.update = next;
        renderUpdateStatus(next);
        if (updateBusy(next)) startFastUpdatePoll();
      }
    } catch (_) { /* 网络抖动时忽略，下一轮重试 */ }
  }, 30000);
}
