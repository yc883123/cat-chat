// ============================================================
// 07-models-agents.js —— 拆分自 public/app.js 第 1966-2329 行（阶段 5.1 按域拆分，跨文件引用零改动）
// ============================================================

import { $, api, applyModelSkinFor, state, toast } from "./01-core.js";

export const KVMEM_STATUS_LABELS = { stopped: '未运行', starting: '启动中', stopping: '停止中', ready: '就绪', running: '运行中', failed: '异常', port_mismatch: '端口不一致', model_missing: '缺少模型', error: '不可达', unknown: '未知' };
// 操作后的有界轮询：启动要等模型加载（可能数十秒），停止由控制程序确认进程退出后回包。
export const KVMEM_POLL_INTERVAL_MS = 1600;
export const KVMEM_POLL_LIMITS = { start: 90_000, stop: 35_000 };
export const KVMEM_FAIL_STATES = ['failed', 'error', 'port_mismatch', 'model_missing'];
let kvmemState = { providerId: '', payload: null, busy: false, request: 0, operation: null, operations: new Map() };

function kvmemStatusPending(payload, action) {
  const status = payload?.status || 'unknown';
  if (status === 'error') return true;
  if (action === 'start' && status === 'failed' && ['ready', 'running', 'healthy'].includes(payload.raw_status)) return true;
  const target = action === 'start' ? ['ready', 'running'] : ['stopped'];
  return !target.includes(status) && !KVMEM_FAIL_STATES.includes(status);
}

function currentKvmemProvider() {
  const key = String($('#modelSelect')?.value || '');
  const provider = (state.bootstrap?.model_profiles || []).find((item) => item.model_key === key);
  return provider && ['kvmem', 'basalt'].includes(provider.service_manager) ? provider : null;
}

function kvmemLabel(status) { return KVMEM_STATUS_LABELS[status] || 'KVMem'; }
export { kvmemLabel };

// 顶栏药丸跟随「当前对话所用供应商」：KVMem 或 Basalt，最多一个；在线 API 时不显示。
const serviceKind = (provider) => (provider?.service_manager === 'basalt' ? 'basalt' : 'kvmem');
const serviceName = (provider) => (serviceKind(provider) === 'basalt' ? 'Basalt' : 'KVMem');

// —— RAM / VRAM 占用条：气泡和设置页的启停行共用（数据同工作台 /api/system/resources）。
const RES_HOT_PERCENT = 85;
const RES_POLL_MS = 3000;
let resTimer = null;
function resGiB(bytes) { return (bytes / 1073741824).toFixed(1); }
function resItem(label, metric) {
  const item = document.createElement('div');
  item.className = 'res-item';
  const ok = metric && Number.isFinite(metric.total_bytes) && metric.total_bytes > 0 && Number.isFinite(metric.percent);
  const title = document.createElement('span');
  title.textContent = label;
  const value = document.createElement('b');
  value.textContent = ok ? `${Math.round(metric.percent)}%` : '不可用';
  title.append(value);
  item.append(title);
  if (!ok) { item.classList.add('res-na'); return item; }
  const bar = document.createElement('progress');
  bar.max = 100; bar.value = metric.percent;
  if (metric.percent >= RES_HOT_PERCENT) bar.classList.add('hot');
  const detail = document.createElement('small');
  detail.textContent = `${resGiB(metric.used_bytes)} / ${resGiB(metric.total_bytes)} GiB`;
  item.append(bar, detail);
  return item;
}
export function paintResourceMeters(data) {
  const gpus = Array.isArray(data?.gpus) ? data.gpus : [];
  // 多显卡取占用最高的一张：关心的是「还剩多少显存能装下模型」。
  const gpu = gpus.reduce((top, item) => (!top || item.percent > top.percent ? item : top), null);
  document.querySelectorAll('[data-res]').forEach((box) => {
    box.replaceChildren(resItem('RAM', data?.memory?.available === false ? null : data?.memory), resItem('VRAM', gpu));
  });
}
export async function refreshResourceMeters() {
  try { paintResourceMeters(await api('/api/system/resources')); } catch (_error) { paintResourceMeters(null); }
}
function resMonitorWanted() {
  const popover = $('#kvmemPopover');
  const row = $('#providerBasaltServiceRow');
  return Boolean((popover && !popover.hidden) || (row && row.offsetParent));
}
export function ensureResourceMonitor() {
  if (resTimer || !resMonitorWanted()) return;
  void refreshResourceMeters();
  resTimer = setInterval(() => {
    // 气泡和设置页都不可见时不轮询，也不占后台。
    if (!resMonitorWanted()) { clearInterval(resTimer); resTimer = null; return; }
    void refreshResourceMeters();
  }, RES_POLL_MS);
}

export function renderKvmemControl() {
  const root = $('#kvmemControl');
  const provider = currentKvmemProvider();
  if (!root) return;
  const providerId = String(provider?.id || '');
  if (kvmemState.providerId !== providerId) {
    kvmemState.providerId = providerId;
    const pending = kvmemState.operations.get(providerId);
    kvmemState.payload = pending?.payload || null;
    kvmemState.request += 1;
    kvmemState.operation = null;
    kvmemState.busy = Boolean(pending);
  }
  root.hidden = !provider;
  if (!provider) { $('#kvmemPopover')?.setAttribute('hidden', ''); return; }
  const status = kvmemState.payload?.status || 'unknown';
  const name = serviceName(provider);
  // 运行中只显示绿点和名字；未启动 / 加载中 / 失败等需要注意的状态仍带文字。
  $('#kvmemStatusLabel').textContent = ['ready', 'running'].includes(status) ? name : `${name} · ${kvmemLabel(status)}`;
  const popoverTitle = $('#kvmemPopoverTitle'); if (popoverTitle) popoverTitle.textContent = `${name} 本地服务`;
  $('#kvmemStatusDot').dataset.status = status;
  const payload = kvmemState.payload || {};
  const port = payload.actual_port || payload.port || '—';
  $('#kvmemSummary').textContent = payload.model || payload.backend
    ? (serviceKind(provider) === 'basalt'
      ? `模型：${payload.model || '未知'} · 端口：${port}`
      : `后端：${payload.backend || '未知'} · 模型：${payload.model || '未知'} · 端口：${port}`)
    : '读取服务状态后显示启动摘要。';
  const error = $('#kvmemError'); error.hidden = !payload.error; error.textContent = payload.error || '';
  $('#kvmemRefresh').disabled = kvmemState.busy;
  $('#kvmemStart').disabled = kvmemState.busy || ['ready', 'running', 'starting', 'stopping'].includes(status);
  $('#kvmemStop').disabled = kvmemState.busy || ['stopped', 'stopping', 'unknown', 'error'].includes(status);
}

export async function refreshKvmemStatus({ quiet = false, operation = null, publish = true } = {}) {
  const provider = currentKvmemProvider();
  renderKvmemControl();
  if (!provider) return null;
  if (kvmemState.busy && !operation) return kvmemState.payload;
  const request = ++kvmemState.request;
  const current = () => request === kvmemState.request
    && String(currentKvmemProvider()?.id || '') === String(provider.id)
    && (!operation || kvmemState.operation === operation);
  try {
    const payload = await api(`/api/providers/${encodeURIComponent(provider.id)}/${serviceKind(provider)}/status`);
    if (!current()) return null;
    if (publish) {
      const display = operation && kvmemStatusPending(payload, operation.action)
        ? { ...payload, status: operation.action === 'start' ? 'starting' : 'stopping', error: '' } : payload;
      kvmemState.payload = operation ? { ...kvmemState.payload, ...display } : display;
      renderKvmemControl();
    }
    return payload;
  } catch (error) {
    if (!current()) return null;
    const payload = { ...(error.payload || {}), status: 'error', error: error.message };
    if (publish && !operation) { kvmemState.payload = payload; renderKvmemControl(); }
    if (!quiet && !operation) toast(`KVMem 状态读取失败：${error.message}`);
    return payload;
  }
}

// 状态请求和启停命令各自判归属，切走再切回同一张卡也不能恢复旧命令。
function kvmemAlive(providerId, operation) {
  return kvmemState.busy && kvmemState.operation === operation
    && String(currentKvmemProvider()?.id || '') === String(providerId);
}

async function kvmemPollUntil(alive, operation, limit) {
  // 有界轮询：直到目标状态、明确失败或超时；偶发状态读取失败继续等，不提前判负。
  const deadline = Date.now() + limit;
  let last = null;
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, KVMEM_POLL_INTERVAL_MS));
    if (!alive()) return null;
    const payload = await refreshKvmemStatus({ quiet: true, operation });
    if (!alive()) return null;
    if (!payload) continue;
    last = payload;
    if (!kvmemStatusPending(payload, operation.action)) return payload;
  }
  return last;
}

async function kvmemAction(action) {
  renderKvmemControl();
  const provider = currentKvmemProvider(); if (!provider || kvmemState.busy) return;
  const providerId = String(provider.id);
  if (kvmemState.operations.has(providerId)) return;
  const payload = { ...(kvmemState.payload || {}), status: action === 'start' ? 'starting' : 'stopping', error: '' };
  const operation = { action, payload };
  const alive = () => kvmemAlive(providerId, operation);
  kvmemState.operations.set(providerId, operation);
  kvmemState.operation = operation;
  kvmemState.busy = true;
  kvmemState.payload = payload;
  renderKvmemControl();
  try {
    const target = action === 'start' ? ['ready', 'running'] : ['stopped'];
    const current = await refreshKvmemStatus({ quiet: true, operation, publish: false });
    if (!alive() || !current) return;
    if (target.includes(current.status) || (action === 'start' && current.status === 'stopping')) {
      kvmemState.payload = { ...kvmemState.payload, ...current };
      return;
    }
    let accepted = null;
    if (action !== 'start' || current.status !== 'starting') {
      // 控制台尚未运行时状态读取可能失败，启动请求仍可由后端后台拉起控制台。
      accepted = await api(`/api/providers/${encodeURIComponent(provider.id)}/${serviceKind(provider)}/${action}`, { method: 'POST', body: { confirm: true } });
      if (!alive()) return;
    }
    // 启动回执可能仅来自控制程序；就绪必须再经过状态接口的推理服务检查。
    const final = action === 'stop' && accepted?.status === 'stopped' ? accepted
      : await kvmemPollUntil(alive, operation, KVMEM_POLL_LIMITS[action]);
    if (!alive()) return;
    if (final) kvmemState.payload = { ...kvmemState.payload, ...final };
    if (final && target.includes(final.status)) {
      toast(action === 'start' ? `${serviceName(provider)} 模型已就绪` : `${serviceName(provider)} 模型已停止，显存已释放`);
    } else if (final && KVMEM_FAIL_STATES.includes(final.status)) {
      toast(`KVMem ${action === 'start' ? '启动' : '停止'}未完成：${final.error || kvmemLabel(final.status)}`);
    } else {
      toast(action === 'start'
        ? 'KVMem 启动尚未就绪，可稍后点「刷新」查看状态'
        : 'KVMem 停止仍未确认，可稍后点「刷新」查看状态');
    }
  } catch (error) {
    if (!alive()) return;
    kvmemState.payload = { ...kvmemState.payload, ...(error.payload || {}), status: 'error', error: error.message };
    toast(`KVMem 操作失败：${error.message}`);
  } finally {
    if (kvmemState.operations.get(providerId) === operation) kvmemState.operations.delete(providerId);
    if (kvmemState.operation === operation) {
      kvmemState.busy = false;
      kvmemState.operation = null;
      renderKvmemControl();
    } else if (String(currentKvmemProvider()?.id || '') === providerId && !kvmemState.operation) {
      // 切回仍在收尾的卡，只保留请求锁；旧命令结束后重新读取，不恢复旧提示。
      kvmemState.busy = false;
      renderKvmemControl();
      void refreshKvmemStatus({ quiet: true });
    }
  }
}

export function bindKvmemControls() {
  $('#kvmemStatusButton')?.addEventListener('click', () => { $('#kvmemPopover')?.toggleAttribute('hidden'); ensureResourceMonitor(); });
  // 点控制台外任何地方自动收起（冒泡阶段判定，control 内点击含 popover 按钮不收）。
  document.addEventListener('click', (event) => {
    const popover = $('#kvmemPopover');
    if (!popover || popover.hidden) return;
    if (event.target instanceof Element && event.target.closest('.kvmem-control')) return;
    popover.setAttribute('hidden', '');
  });
  $('#kvmemRefresh')?.addEventListener('click', () => void refreshKvmemStatus());
  $('#kvmemStart')?.addEventListener('click', () => void kvmemAction('start'));
  $('#kvmemStop')?.addEventListener('click', () => void kvmemAction('stop'));
}
import { renderSidebar } from "./08-conversations.js";
import { renderSkills } from "./09-settings.js";
import { appendPresetSkillsToComposer } from "./13-skill-refs.js";

const UPDATE_BUSY_PHASES = ['checking', 'downloading', 'restarting'];
const UPDATE_RELEASE_URL = 'https://github.com/yc883123/cat-chat/releases';

/* Agent 说明弹层（顶栏 Agent 选择器左侧的「?」）：与 contextUsagePopover 同一模式——
   fixed 定位 + 打开时挂到 body（顶栏容器有 overflow 裁剪），内容是静态文案，无需动态生成。 */
export function positionAgentHelpPopover() {
  const popover = $('#agentHelpPopover');
  const button = $('#agentHelpButton');
  if (!popover || !button || popover.hidden) return;
  const edge = 12;
  const gap = 9;
  const buttonRect = button.getBoundingClientRect();
  const popoverRect = popover.getBoundingClientRect();
  const maxLeft = Math.max(edge, window.innerWidth - popoverRect.width - edge);
  const left = Math.min(Math.max(edge, buttonRect.left), maxLeft);
  let top = buttonRect.bottom + gap;
  if (top + popoverRect.height > window.innerHeight - edge) {
    top = Math.max(edge, buttonRect.top - popoverRect.height - gap);
  }
  popover.style.left = `${Math.round(left)}px`;
  popover.style.top = `${Math.round(top)}px`;
}

export function toggleAgentHelpPopover(event) {
  event.stopPropagation();
  const popover = $('#agentHelpPopover');
  const button = $('#agentHelpButton');
  if (!popover || !button) return;
  const open = popover.hidden;
  if (open && popover.parentElement !== document.body) document.body.appendChild(popover);
  popover.hidden = !open;
  button.setAttribute('aria-expanded', String(open));
  if (open) positionAgentHelpPopover();
}

export function closeAgentHelpPopover() {
  const popover = $('#agentHelpPopover');
  const button = $('#agentHelpButton');
  if (!popover || popover.hidden) return;
  popover.hidden = true;
  button?.setAttribute('aria-expanded', 'false');
}

// 当前能力只读投影：唯一事实来源是当前会话已经落盘的 first_turn 工具快照。
// 这里不读取 Agent 配置来“猜”能力，也不触碰 enabled_tool_ids / tool_opt_ins。
// 面板只给用户看能干什么，不显示调用名、分组、数量或快照状态。
const ABILITY_TOOL_LABELS = new Map([
  ['read_file', '读文件'], ['list_directory', '列文件夹'], ['search_files', '搜文件'],
  ['read_pdf', '读 PDF'], ['pdf_render_pages', 'PDF 转图片'], ['pdf_zoom_region', '放大 PDF'],
  ['novel_outline', '读小说'], ['novel_chunks', '读小说分段'], ['novel_split_text', '拆长文'],
  ['probe_video', '看视频'], ['extract_frames', '视频截图'], ['extract_video_frames_exact', '视频逐帧截图'],
  ['write_file', '写文件'], ['edit_file', '改文件'],
  ['pwsh', '跑命令'], ['run_skill_script', '跑技能脚本'],
  ['http_request', '发网络请求'], ['web_search', '联网搜索'], ['register_mcp', '接 MCP 服务'],
  ['comfyui_prepare_workflow', '准备 ComfyUI 工作流'], ['comfyui_batch', '批量跑 ComfyUI'],
  ['dream_workflows', '看造梦机工作流'], ['dream_workflow_details', '看造梦机参数'],
  ['dream_prepare', '预检造梦机参数'], ['dream_submit', '提交造梦机生成'],
  ['dream_task_status', '查造梦机进度'], ['dream_task_cancel', '取消造梦机任务'], ['dream_task_wait', '等造梦机完成'],
  ['vision_analyze', '看图'], ['vision_image_ops', '处理图片'], ['show_media', '显示图片/视频'],
  ['run_in_background', '后台运行'], ['job_output', '看输出'], ['job_status', '查任务'],
  ['job_wait', '等任务'], ['job_kill', '停任务'],
  ['subagent', '派子 Agent'], ['subagent_spawn', '派子 Agent'], ['todo_write', '记待办'],
  ['install_skill', '装技能'], ['unpack_skill_archive', '解压技能包'], ['inspect_installed_skill', '看已装技能'],
  ['find_conversations', '找会话'], ['recall_history', '回忆历史'],
  ['read_conversation', '读会话'], ['reset_context', '清空上下文'],
]);

function abilityToolLabel(tool) {
  const name = String(tool?.name || '').trim();
  if (!name) return '';
  if (name.startsWith('mcp__')) {
    const [, server, action] = name.match(/^mcp__([^_]+(?:_[^_]+)*)__([^_].*)$/) || [];
    return server && action ? `${server} · ${action}` : name.replace(/^mcp__/, '');
  }
  const label = ABILITY_TOOL_LABELS.get(name);
  if (label) return label;
  // 未登记的工具用自带描述第一句兜底；没有描述才退回调用名。
  const brief = String(tool?.description || '').split(/[：:。\n]/)[0].trim();
  if (!brief) return name;
  return brief.length > 24 ? `${brief.slice(0, 24)}…` : brief;
}

function renderAbilityEmptyState(body, text) {
  const empty = document.createElement('p');
  empty.className = 'agent-ability-empty';
  empty.textContent = text;
  body.append(empty);
}

// 首轮快照优先；还没发过消息的会话按当前 Agent 的配置预览，不显示空面板。
// 预览只读：不写 enabled_tool_ids / tool_opt_ins，也不改 Agent。
function currentAbilityAgent() {
  const conversation = state.conversations.find(
    (item) => String(item.id) === String(state.conversationId || ''),
  ) || null;
  const agentId = String(
    conversation?.agent_id || $('#agentSelect')?.value || state.bootstrap?.default_agent_id || '',
  );
  const agent = (state.bootstrap?.agents || []).find((item) => String(item.id) === agentId) || null;
  return { conversation, agent };
}

function appendAbilityCan(body, tools) {
  const labels = tools.map(abilityToolLabel).filter(Boolean);
  const line = document.createElement('p');
  line.className = 'agent-ability-tools';
  line.textContent = labels.length ? `能做：${labels.join('、')}。` : '本会话没有可用工具。';
  body.append(line);
}

function appendAbilitySkills(body, snapshot, agent) {
  const names = snapshot
    ? (Array.isArray(snapshot.skills) ? snapshot.skills : [])
      .filter((item) => item && typeof item === 'object')
      .map((item) => String(item.name || item.id || ''))
      .filter(Boolean)
    : (Array.isArray(agent?.skill_ids) ? agent.skill_ids : [])
      .map((id) => (state.bootstrap?.skills || []).find((skill) => String(skill.id) === String(id))?.name || '')
      .filter(Boolean);
  if (!names.length) return;
  const line = document.createElement('p');
  line.className = 'agent-ability-skills';
  line.textContent = `技能：${names.join('、')}`;
  body.append(line);
}

// 工具目录只在打开面板时取一次：它包含本机所有已注册工具（含当前连着的 MCP），
// 拿它和首轮快照的差集就是「本会话不能做」的部分。取不到就只显示能做的。
let abilityCatalogPromise = null;
async function abilityCatalogTools() {
  if (Array.isArray(state.toolCatalog?.tools) && state.toolCatalog.tools.length) return state.toolCatalog.tools;
  if (!abilityCatalogPromise) {
    abilityCatalogPromise = api('/api/tool_catalog', { method: 'GET' })
      .then((data) => {
        if (data?.tools) {
          state.toolCatalog = data;
          state.toolCatalogAt = Date.now();
        }
        return state.toolCatalog?.tools || null;
      })
      .catch(() => null)
      .finally(() => { abilityCatalogPromise = null; });
  }
  return abilityCatalogPromise;
}

let abilityRenderToken = 0;

export async function renderAgentAbilityPopover() {
  const body = $('#agentAbilityBody');
  if (!body) return;
  const token = ++abilityRenderToken;
  const snapshot = state.firstTurnInfo && typeof state.firstTurnInfo === 'object'
    ? state.firstTurnInfo : null;
  const { agent } = currentAbilityAgent();
  body.replaceChildren();
  if (!snapshot && !agent) {
    renderAbilityEmptyState(
      body,
      state.conversationId ? '当前 Agent 不可用，去设置里检查工具集。' : '打开一个会话后显示当前能力。',
    );
    return;
  }

  let enabledTools = [];
  let needCatalogForList = false;
  if (snapshot) {
    enabledTools = (Array.isArray(snapshot.tools) ? snapshot.tools : [])
      .filter((item) => item && typeof item === 'object');
    appendAbilityCan(body, enabledTools);
    appendAbilitySkills(body, snapshot, agent);
  } else {
    const scope = Array.isArray(agent.tool_scope) ? agent.tool_scope.map(String).filter(Boolean) : [];
    const optIns = Array.isArray(agent.tool_opt_ins) ? agent.tool_opt_ins.map(String).filter(Boolean) : [];
    if (scope.length) {
      enabledTools = [...new Set([...scope, ...optIns])].map((name) => ({ name }));
      appendAbilityCan(body, enabledTools);
      appendAbilitySkills(body, snapshot, agent);
    } else {
      // 未限制工具集的 Agent 要先拿到目录才知道「全部」是多少。
      needCatalogForList = true;
    }
  }

  const catalogTools = await abilityCatalogTools();
  if (token !== abilityRenderToken) return;
  const catalog = Array.isArray(catalogTools) ? catalogTools : [];
  if (needCatalogForList) {
    if (!catalog.length) {
      body.replaceChildren();
      renderAbilityEmptyState(body, '工具目录读不到，稍后再试。');
      return;
    }
    const optIns = Array.isArray(agent.tool_opt_ins) ? agent.tool_opt_ins.map(String).filter(Boolean) : [];
    const names = [
      ...catalog.filter((item) => item && !item.opt_in).map((item) => String(item.name || '')).filter(Boolean),
      ...optIns,
    ];
    enabledTools = [...new Set(names)].map((name) => catalog.find((item) => item.name === name) || { name });
    appendAbilityCan(body, enabledTools);
    appendAbilitySkills(body, snapshot, agent);
  }

  const enabled = new Set(enabledTools.map((item) => String(item.name || '')).filter(Boolean));
  const missing = catalog
    .filter((item) => item && item.name && !enabled.has(String(item.name)))
    .map(abilityToolLabel)
    .filter(Boolean);
  if (missing.length) {
    const line = document.createElement('p');
    line.className = 'agent-ability-cannot';
    line.textContent = `不能做：${missing.join('、')}。`;
    body.append(line);
  }
  positionAgentAbilityPopover();
}

export function positionAgentAbilityPopover() {
  const popover = $('#agentAbilityPopover');
  const button = $('#agentAbilityButton');
  if (!popover || !button || popover.hidden) return;
  const edge = 12;
  const gap = 9;
  const buttonRect = button.getBoundingClientRect();
  const popoverRect = popover.getBoundingClientRect();
  const maxLeft = Math.max(edge, window.innerWidth - popoverRect.width - edge);
  const left = Math.min(Math.max(edge, buttonRect.left), maxLeft);
  let top = buttonRect.bottom + gap;
  if (top + popoverRect.height > window.innerHeight - edge) {
    top = Math.max(edge, buttonRect.top - popoverRect.height - gap);
  }
  popover.style.left = `${Math.round(left)}px`;
  popover.style.top = `${Math.round(top)}px`;
}

export function toggleAgentAbilityPopover(event) {
  event.stopPropagation();
  const popover = $('#agentAbilityPopover');
  const button = $('#agentAbilityButton');
  if (!popover || !button) return;
  const open = popover.hidden;
  if (open) {
    renderAgentAbilityPopover();
    if (popover.parentElement !== document.body) document.body.appendChild(popover);
  }
  popover.hidden = !open;
  button.setAttribute('aria-expanded', String(open));
  if (open) positionAgentAbilityPopover();
}

export function closeAgentAbilityPopover() {
  const popover = $('#agentAbilityPopover');
  const button = $('#agentAbilityButton');
  if (!popover) return;
  popover.hidden = true;
  button?.setAttribute('aria-expanded', 'false');
}

function updateVersionAllowed(release) {
  if (!release || release.installable === false) return false;
  const value = String(release.version || release.tag || '').trim().replace(/^v/i, '');
  const match = value.match(/^(\d+)\.(\d+)\.(\d+)/);
  if (!match) return false;
  const major = Number(match[1]);
  const minor = Number(match[2]);
  const patch = Number(match[3]);
  return major > 2 || (major === 2 && (minor > 0 || (minor === 0 && patch > 0)));
}

function versionLabel(release) {
  const label = release.current ? `${release.version}（当前）` : release.version;
  return release.published_at ? `${label} · ${String(release.published_at).slice(0, 10)}` : label;
}

/* ---- 版本列表（左栏）与更新说明（右栏） ----
   选中值仍写回原生 #updateVersionSelect：installUpdate() 读 select.value 的逻辑一行不动。
   筛选词与按需取到的说明都放在模块内，重渲染不丢。 */
let updateVersionFilterValue = '';
const updateNotesCache = new Map();
let updateNotesPendingTag = '';

function formatUpdateDate(value) {
  const text = String(value || '').trim();
  return text ? text.slice(0, 10) : '';
}

/* 「来源条」用本地时间展示拉到列表的时刻（epoch 秒 → M-D HH:MM）。 */
function formatUpdateFetchedAt(seconds) {
  const value = Number(seconds) || 0;
  if (!value) return '';
  const date = new Date(value * 1000);
  if (Number.isNaN(date.getTime())) return '';
  const pad = (part) => String(part).padStart(2, '0');
  return `${date.getMonth() + 1}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function renderUpdateSource(meta) {
  const text = $('#updateSourceText');
  if (!text) return;
  const info = meta && typeof meta === 'object' ? meta : {};
  const labels = {
    api: '版本列表来自 GitHub',
    html: '版本列表来自 GitHub 发布页',
    cache: '版本列表来自本地缓存',
  };
  let message = labels[String(info.source || '')] || '版本列表来自 GitHub';
  const when = formatUpdateFetchedAt(info.fetched_at);
  if (when) message += `（${when}）`;
  if (String(info.source || '') === 'cache' || info.truncated) message += '，可能不全';
  if (info.legacy_cache) message += '，缓存沿用旧格式';
  text.textContent = message;
}

function renderUpdateVersionList(options, releases, selectedTag, disabled) {
  const list = $('#updateVersionList');
  const count = $('#updateVersionCount');
  if (!list) return;
  const query = String(updateVersionFilterValue || '').trim().toLowerCase();
  const visible = query
    ? options.filter((option) => option.text.toLowerCase().includes(query))
    : options;
  if (count) {
    count.textContent = query
      ? `匹配 ${visible.length} / ${options.length} 个版本`
      : `可安装版本 ${options.length} 个`;
  }
  if (!visible.length) {
    const empty = document.createElement('p');
    empty.className = 'update-version-empty';
    empty.textContent = options.length ? '没有匹配的版本' : '暂无可安装版本';
    list.replaceChildren(empty);
    return;
  }
  const byTag = new Map(releases.map((release) => [release.tag, release]));
  list.replaceChildren(...visible.map((option) => {
    const release = byTag.get(option.value) || {};
    const item = document.createElement('button');
    item.type = 'button';
    item.className = 'update-version-item';
    item.dataset.value = option.value;
    item.setAttribute('role', 'option');
    item.setAttribute('aria-selected', option.value === selectedTag ? 'true' : 'false');
    const name = document.createElement('span');
    name.className = 'update-version-name';
    name.textContent = release.version || option.text;
    item.append(name);
    if (release.current) {
      const badge = document.createElement('span');
      badge.className = 'update-version-badge is-current';
      badge.textContent = '当前';
      item.append(badge);
    } else if (release.synthetic) {
      // 合成条目来自静态直连清单，不是发布列表里的一条：如实标注，别让它假装是同源发布。
      const badge = document.createElement('span');
      badge.className = 'update-version-badge is-latest';
      badge.textContent = '最新';
      item.append(badge);
    }
    const date = formatUpdateDate(release.published_at);
    if (date) {
      const when = document.createElement('span');
      when.className = 'update-version-date';
      when.textContent = date.slice(5);
      item.append(when);
    }
    item.disabled = disabled;
    item.addEventListener('click', () => {
      const native = $('#updateVersionSelect');
      if (!native || native.value === option.value) return;
      native.value = option.value;
      // 选中值统一走 change 事件：15-bind-events.js 已在该事件上重渲染，
      // 这里再直接调用会渲染两次。
      native.dispatchEvent(new Event('change', { bubbles: true }));
    });
    return item;
  }));
  list.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
}

function renderUpdateNotes(release, latestVersion) {
  const versionEl = $('#updateNotesVersion');
  const dateEl = $('#updateNotesDate');
  const badgeEl = $('#updateNotesBadge');
  const linkEl = $('#updateNotesLink');
  const body = $('#updateNotesBody');
  if (!body) return;
  if (!release) {
    if (versionEl) versionEl.textContent = '未选择版本';
    if (dateEl) dateEl.textContent = '';
    if (badgeEl) badgeEl.hidden = true;
    if (linkEl) linkEl.hidden = true;
    body.replaceChildren();
    return;
  }
  const version = String(release.version || release.tag || '');
  if (versionEl) versionEl.textContent = version || '—';
  const date = formatUpdateDate(release.published_at);
  if (dateEl) dateEl.textContent = date ? `发布于 ${date}` : '';
  const isLatest = Boolean(latestVersion) && version === String(latestVersion);
  if (badgeEl) {
    badgeEl.hidden = !isLatest;
    badgeEl.textContent = release.synthetic ? '最新 · 来自直连清单' : '最新';
  }
  if (linkEl) {
    const url = String(release.release_url || '').trim();
    linkEl.hidden = !url;
    if (url) linkEl.href = url;
  }
  const notes = Array.isArray(release.release_notes)
    ? release.release_notes.map((note) => String(note || '').trim()).filter(Boolean)
    : (release.release_notes ? [String(release.release_notes).trim()] : []);
  if (!notes.length) {
    const empty = document.createElement('p');
    empty.className = 'update-notes-empty';
    empty.textContent = '该版本没有更新说明。';
    body.replaceChildren(empty);
    return;
  }
  // 首行作为标题、其余逐条列出（与 GitHub Release 正文的写法一致）。
  const title = document.createElement('p');
  title.className = 'update-notes-title';
  title.textContent = notes[0];
  const list = document.createElement('ul');
  for (const note of notes.slice(1)) {
    const item = document.createElement('li');
    item.textContent = note;
    list.append(item);
  }
  body.replaceChildren(title, list);
}

/* 列表来自静态发布页时没有更新说明：选中那一版时才去取（走静态清单，不占 API 配额）。 */
async function ensureUpdateNotes(tag) {
  const status = state.bootstrap.update || {};
  const releases = Array.isArray(status.releases) ? status.releases : [];
  const release = releases.find((item) => item.tag === tag);
  if (!release || tag === 'latest') return;
  if (updateNotesCache.has(tag) || updateNotesPendingTag === tag) return;
  updateNotesPendingTag = tag;
  try {
    const data = await api(`/api/update/notes?tag=${encodeURIComponent(tag)}`);
    const notes = Array.isArray(data?.release_notes)
      ? data.release_notes.map((note) => String(note || '').trim()).filter(Boolean)
      : [];
    updateNotesCache.set(tag, notes);
    release.release_notes = notes;
    // 用户已经切到别的版本就别把旧说明画回来。
    if ($('#updateVersionSelect')?.value === tag) renderUpdateNotes(release, status.latest_version);
  } catch (_) {
    // 取不到就保留占位文案，不影响其它交互。
    updateNotesCache.set(tag, []);
  } finally {
    updateNotesPendingTag = '';
  }
}

function initUpdateBrowserControls() {
  const filter = $('#updateVersionFilter');
  if (filter && !filter.dataset.bound) {
    filter.dataset.bound = '1';
    filter.addEventListener('input', () => {
      updateVersionFilterValue = filter.value;
      renderUpdateStatus(state.bootstrap.update || {});
    });
  }
  const refresh = $('#refreshUpdateList');
  if (refresh && !refresh.dataset.bound) {
    refresh.dataset.bound = '1';
    // 复用「检查更新」：它就是 force 拉取，列表与最新版判断一起刷新，不需要新路由。
    refresh.addEventListener('click', () => { checkUpdate(); });
  }
}

export function renderUpdateStatus(status) {
  const current = status.current_version || '开发版';
  $('#currentVersion').textContent = status.current_commit ? `${current} · ${status.current_commit.slice(0, 7)}` : current;
  const select = $('#updateVersionSelect');
  const releases = Array.isArray(status.releases) ? status.releases : [];
  const latestVersion = String(status.latest_version || '').trim();
  const hasNewVersion = status.phase === 'available' && latestVersion;
  $('#latestVersion').textContent = hasNewVersion
    ? latestVersion
    : (status.phase === 'current' ? `${current}（当前）`
      : (status.phase === 'checking' ? '正在检查…' : '尚未检查'));
  const previousValue = select.value;
  // 重建版本列表（原生 select 只做选中值载体）：仅保留可安装项。
  const options = releases
    .filter(updateVersionAllowed)
    .map((release) => {
      const option = document.createElement('option');
      option.value = release.tag;
      option.textContent = versionLabel(release);
      return option;
    });
  select.replaceChildren(...options);
  select.disabled = options.length === 0 || UPDATE_BUSY_PHASES.includes(status.phase);
  // 检查完成后优先选中新版本，而不是保留检查前的"当前版本"。否则在不展开
  // 下拉框时看不出已经有更新。手动选择版本后仍按用户选择保留。
  const newerOption = options.find((option) => {
    const release = releases.find((item) => item.tag === option.value);
    return release && !release.current;
  });
  if (state.updateAutoSelectLatest && status.phase !== 'checking') {
    const currentOption = options.find((option) => {
      const release = releases.find((item) => item.tag === option.value);
      return release && release.current;
    });
    const latestOption = options.find((option) => {
      const release = releases.find((item) => item.tag === option.value);
      return release && release.version === latestVersion;
    });
    const preferred = status.phase === 'current'
      ? (currentOption || latestOption || options[0])
      : (latestOption || newerOption || options[0]);
    if (preferred) select.value = preferred.value;
    state.updateAutoSelectLatest = false;
  } else if (previousValue && options.some((option) => option.value === previousValue)) {
    select.value = previousValue;
  } else if (options.length > 0) {
    select.value = options[0].value;
  }
  const selectedTag = select.value;
  const selected = releases.find((release) => release.tag === selectedTag);
  initUpdateBrowserControls();
  // 未拿到任何可安装版本时保持上面的单栏概览卡，不出现空的两栏框。
  const browser = $('#updateBrowser');
  if (browser) browser.hidden = options.length === 0;
  renderUpdateSource(status.releases_meta);
  const refreshButton = $('#refreshUpdateList');
  if (refreshButton) refreshButton.disabled = UPDATE_BUSY_PHASES.includes(status.phase);
  renderUpdateVersionList(options, releases, selectedTag, select.disabled);
  renderUpdateNotes(selected, latestVersion);
  // 列表来自静态发布页时条目没有说明：选中那一刻按需取（同一版本只取一次）。
  if (selected && !(selected.release_notes || []).length && !updateNotesCache.has(selectedTag)) {
    ensureUpdateNotes(selectedTag);
  }
  const messages = {
    idle: '点「检查更新」才会去查新版本（启动不再自动检查）；不会自动安装，请手动选择版本后点击「立即更新」。',
    checking: '正在检查更新…',
    current: '当前已经是最新版本。',
    available: '发现新版本，可以立即安装。',
    downloading: '正在下载并校验更新，可随时取消。',
    ready: '更新已下载并校验通过，可选择立即重启或稍后手动重启。',
    restarting: '更新已准备好，程序即将重启。',
    error: status.error || '检查更新失败。',
  };
  const manualUrl = status.manual_release_url || status.release_url || UPDATE_RELEASE_URL;
  $('#updateMessage').textContent = !status.supported
    ? '当前运行目录不支持自动更新，请确认它来自受支持的 Git 仓库。'
    : (messages[status.phase] || messages.idle);
  const manualDownload = status.manual_download_required || status.manual_update_available || status.phase === 'manual' || (releases.length && !options.length);
  const pending = status.pending_verification;
  if (status.error) {
    $('#updateMessage').textContent = status.error;
  } else if (pending && pending.pending) {
    $('#updateMessage').textContent = pending.ok
      ? `上次更新已完成并验证通过（${pending.target_version}）。`
      : `上次更新到 ${pending.target_version} 后版本校验失败，请重新检查更新或手动安装。`;
  } else if (status.mode === 'source') {
    $('#updateMessage').textContent = '源码模式不支持一键更新，请在终端中执行 git pull --ff-only origin master。';
  } else if (selected && selected.current) {
    $('#updateMessage').textContent = '当前已安装该版本，无需更新。';
  } else if (status.phase === 'available' && selected) {
    $('#updateMessage').textContent = `将安装 ${selected.version}，下载完成后可选择立即重启。`;
  }
  if (manualDownload && !status.error) {
    const message = $('#updateMessage');
    message.replaceChildren(document.createTextNode('2.0.0 及更早版本不支持自动更新，请前往 '));
    const link = document.createElement('a');
    link.href = manualUrl;
    link.target = '_blank';
    link.rel = 'noopener';
    link.textContent = 'GitHub Release';
    message.append(link, document.createTextNode(' 手动下载。'));
  }
  // ---- 下载进度（MB / 速度 / 卡死提示）----
  const download = status.download || {};
  const downloading = status.phase === 'downloading';
  const progress = $('#updateProgress');
  if (progress) progress.hidden = !downloading;
  if (downloading) {
    const percent = Math.max(0, Math.min(100, Number(download.percent) || 0));
    const fill = $('#updateProgressFill');
    if (fill) {
      fill.style.width = `${percent}%`;
      fill.classList.toggle('stalled', Boolean(download.stalled));
    }
    const text = $('#updateProgressText');
    if (text) {
      text.textContent = download.total
        ? `${formatUpdateSize(download.received)} / ${formatUpdateSize(download.total)}`
        : `${formatUpdateSize(download.received)} / 大小未知`;
    }
    const speed = $('#updateProgressSpeed');
    if (speed) {
      speed.innerHTML = download.stalled
        ? '<span class="update-stall">连接疑似卡死，可取消后检查「更新代理」</span>'
        : `${formatUpdateSize(download.speed)}/s`;
    }
  }
  // ---- 更新产物：文件放在哪、占多大 ----
  renderUpdateArtifacts(status.artifacts);
  // ---- 下载中 / 已下载待重启：按钮与常驻入口 ----
  const ready = status.ready && status.ready.version ? status.ready : null;
  // "稍后重启"只对当时那个版本生效：又下完一个新版本就重新提醒（否则 vB 完成会被 vA 的稍后压成横幅）。
  if (ready && updateReadyDismissed && String(ready.version) !== updateReadyDismissedVersion) {
    updateReadyDismissed = false;
    updateReadyDismissedVersion = '';
  }
  const canInstall = updateInstallAllowed(status, selected);
  const offerRestartChoice = Boolean(ready) && !updateReadyDismissed && status.phase !== 'restarting';
  const installButton = $('#installUpdate');
  installButton.hidden = !canInstall;
  // 文案跟着所选版本走：同一屏里左侧选哪一版，按钮就写清会装哪一版。
  installButton.textContent = selected && !selected.current
    ? `立即更新到 ${selected.version}`
    : '立即更新';
  // disabled 必须和 hidden 一起翻。点「立即更新」时会先置灰防重复提交；此后若是下载中途
  // 断网失败、或下载完选择「不要更新」，按钮会重新出现——这里若只清 hidden 不清 disabled，
  // 它就会永远停在点不动的状态（2026-10-23 真实事故：断网失败/放弃更新后都无法再点）。
  installButton.disabled = !canInstall || installRequestPending;
  $('#cancelUpdate').hidden = !Boolean(status.can_cancel);
  $('#restartNow').hidden = !offerRestartChoice;
  $('#restartLater').hidden = !offerRestartChoice;
  const readyBanner = $('#updateReady');
  if (readyBanner) {
    // 点过「稍后重启」后转为常驻入口（跨重启也在：后端把标记落在数据目录）。
    readyBanner.hidden = !(ready && updateReadyDismissed);
    const label = $('#updateReadyText');
    if (label && ready) label.textContent = `${ready.version} 已下载并校验通过，重启后生效。`;
  }
  $('#checkUpdate').disabled = ['checking', 'downloading', 'restarting'].includes(status.phase);
  renderUpdateProxyState();
  syncUpdateFloat(status);
}

function formatUpdateSize(bytes) {
  const value = Number(bytes) || 0;
  if (value <= 0) return '0 MB';
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(0)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

/* 「更新产物」：目录 + 当前包名 + 实际体积。字段全部来自 /api/update 的 artifacts，
   前端不自己拼路径；接口短暂缺这一段时保留上一次的有效信息，避免误报「已清理」。 */
function renderUpdateArtifacts(artifacts) {
  if (!artifacts || typeof artifacts !== 'object') return;
  const directory = String(artifacts.directory || '');
  const dirEl = $('#updateArtifactsDir');
  if (dirEl) {
    dirEl.textContent = directory || '未知';
    dirEl.title = directory;
  }
  const fileEl = $('#updateArtifactsFile');
  if (!fileEl) return;
  const name = String(artifacts.file_name || '');
  const size = formatUpdateSize(artifacts.size_bytes);
  const state = String(artifacts.state || 'absent');
  let text = '当前没有保留的更新包';
  if (state === 'downloading' && name) {
    text = `正在下载 ${name}（已写入 ${size}）`;
  } else if (state === 'ready' && name) {
    text = `${name} · ${size} · 重启后生效`;
  } else if (state === 'cleanup_failed' && name) {
    text = `未能清理 ${name}（${size}），文件可能仍被其他程序占用`;
  }
  fileEl.textContent = text;
  fileEl.classList.toggle('update-artifacts-warn', state === 'cleanup_failed');
}

/* 「立即更新」是否可用：可见性与可点性必须走同一口径。
   ready 非空时一律不给装——包已下好，该走「立即重启」。装包请求在途的禁用由调用方叠加。 */
function updateInstallAllowed(status, selected) {
  return Boolean(
    status.supported
    && status.mode !== 'source'
    && selected
    && !selected.current
    && !(status.ready && status.ready.version)
    && !UPDATE_BUSY_PHASES.includes(status.phase)
  );
}

/* 「已下载待重启」的一次性提示已读标记：只在本次会话内有效——
   点过「稍后重启」后切换为常驻横幅入口，避免两个位置重复出现同一动作。
   dismissedVersion 记录"稍后"的是哪个版本：之后又下完**另一个**版本时重置已读，
   否则新版本的完成提醒会被上一个版本的"稍后"误伤（vA 稍后 → vB 完成也不提醒）。 */
let updateReadyDismissed = false;
let updateReadyDismissedVersion = '';
let updatePollTimer = null;
// 「立即更新」请求在途标记：防重复提交；结束后必须回到 false，否则按钮会一直保持置灰。
let installRequestPending = false;

export function dismissUpdateReady() {
  updateReadyDismissed = true;
  updateReadyDismissedVersion = String(state.bootstrap.update?.ready?.version || '');
  renderUpdateStatus(state.bootstrap.update || {});
}

function updatePhaseBusy(status) {
  return Boolean(status) && ['downloading', 'restarting'].includes(status.phase);
}

/* 下载/重启期间轮询更新状态：进度条、卡死提示、取消与待重启都靠它推进。
   与设置窗口是否打开无关——关窗后由悬浮卡接着显示。 */
export function startUpdatePoll() {
  if (updatePollTimer) return;
  const tick = async () => {
    updatePollTimer = null;
    let status;
    try {
      status = await api('/api/update');
    } catch (_) {
      // 单次取状态失败不能让进度条和「取消下载」就此停摆：只要后端仍在忙，继续轮询。
      if (updatePhaseBusy(state.bootstrap.update)) updatePollTimer = setTimeout(tick, 1000);
      return;
    }
    state.bootstrap.update = status;
    renderUpdateStatus(status);
    if (updatePhaseBusy(status)) updatePollTimer = setTimeout(tick, 500);
  };
  updatePollTimer = setTimeout(tick, 300);
}

/* 悬浮进度卡：设置窗口关闭时接管显示（下载中=进度+取消；待重启=立即重启/放弃）。 */
export function syncUpdateFloat(status = state.bootstrap.update || {}) {
  const card = $('#updateFloat');
  if (!card) return;
  const dialogOpen = Boolean($('#settingsDialog')?.open);
  const downloading = status.phase === 'downloading';
  const ready = Boolean(status.ready && status.ready.version) && status.phase !== 'restarting';
  // ready 卡必须尊重「稍后重启」的已读标记：点过稍后还弹卡，等于把用户的选择当耳旁风
  // （真实事故：设置页点稍后 → 关设置 → close 监听触发本函数 → 卡又弹出来）。
  // downloading 不受影响——关窗看下载进度是刚需，与稍后重启的语义无关。
  const show = !dialogOpen && (downloading || (ready && !updateReadyDismissed));
  card.hidden = !show;
  if (!show) return;
  const title = $('#updateFloatTitle');
  if (title) title.textContent = ready ? '更新待重启' : '正在下载更新';
  const track = $('#updateFloatTrack');
  if (track) track.hidden = ready;
  if (downloading) {
    const download = status.download || {};
    const percent = Math.max(0, Math.min(100, Number(download.percent) || 0));
    const fill = $('#updateFloatFill');
    if (fill) {
      fill.style.width = `${percent}%`;
      fill.classList.toggle('stalled', Boolean(download.stalled));
    }
    const meta = $('#updateFloatMeta');
    if (meta) {
      meta.textContent = download.stalled
        ? '连接疑似卡死'
        : `${percent}% · ${formatUpdateSize(download.speed)}/s`;
    }
  } else {
    const meta = $('#updateFloatMeta');
    if (meta) meta.textContent = status.error || `${status.ready.version} 已下载，重启后生效`;
  }
  $('#updateFloatCancel').hidden = !downloading;
  $('#updateFloatApply').hidden = !ready;
  $('#updateFloatDiscard').hidden = !ready;
}

/* ---- 更新代理（只作用于更新链路，独立于全局网络代理） ---- */
const UPDATE_PROXY_MODES = ['inherit', 'system', 'direct', 'manual'];

export function syncUpdateProxyControls() {
  const proxy = (state.bootstrap.settings || {}).update_proxy || {};
  const mode = UPDATE_PROXY_MODES.includes(proxy.mode) ? proxy.mode : 'inherit';
  for (const value of UPDATE_PROXY_MODES) {
    const el = $(`#updateProxy${value.charAt(0).toUpperCase()}${value.slice(1)}`);
    if (el) el.checked = value === mode;
  }
  const urlInput = $('#updateProxyUrl');
  if (urlInput) urlInput.value = proxy.url || '';
  const row = $('#updateProxyUrlRow');
  if (row) row.hidden = mode !== 'manual';
  renderUpdateProxyState();
}

export function renderUpdateProxyState() {
  const note = (state.bootstrap.update || {}).proxy?.note || '';
  const el = $('#updateProxyState');
  if (!el) return;
  el.textContent = note ? `本次更新走：${note}` : '本次更新走：跟随全局网络代理设置。';
}

/* 单键即时保存（与「插话直达」「侧栏分组排序」同款：POST /api/settings 单项提交）。 */
export async function saveUpdateProxy() {
  const mode = [...document.querySelectorAll('input[name="updateProxyMode"]')].find((el) => el.checked)?.value || 'inherit';
  const payload = { mode, url: String($('#updateProxyUrl')?.value || '').trim() };
  try {
    const result = await api('/api/settings', { method: 'POST', body: { update_proxy: payload } });
    if (result.settings) state.bootstrap.settings = result.settings;
    toast('更新代理设置已保存');
  } catch (error) {
    toast(`保存失败：${error.message}`);
  }
  syncUpdateProxyControls();
  try {
    const status = await api('/api/update');
    state.bootstrap.update = status;
    renderUpdateStatus(status);
  } catch (_) {
    /* 状态刷新失败不影响已保存的设置 */
  }
}

export async function cancelUpdate() {
  const button = $('#cancelUpdate');
  if (button) button.disabled = true;
  try {
    const status = await api('/api/update/cancel', { method: 'POST', body: {} });
    state.bootstrap.update = status;
    renderUpdateStatus(status);
    startUpdatePoll();
    toast('已取消下载，未做任何更改');
  } catch (error) {
    toast(`取消失败：${error.message}`);
  } finally {
    if (button) button.disabled = false;
  }
}

export async function applyUpdate() {
  try {
    const status = await api('/api/update/apply', { method: 'POST', body: {} });
    state.bootstrap.update = status;
    renderUpdateStatus(status);
    toast('正在应用更新，程序即将重启');
    startUpdatePoll();
  } catch (error) {
    toast(`重启失败：${error.message}`);
    // 准备替换失败时后端仍在，立即刷新持久状态，别只留一个短暂 toast。
    try {
      const status = await api('/api/update');
      state.bootstrap.update = status;
      renderUpdateStatus(status);
    } catch (_) { /* 服务已退出时保留原始失败提示。 */ }
  }
}

export async function discardUpdate() {
  try {
    const status = await api('/api/update/discard', { method: 'POST', body: {} });
    state.bootstrap.update = status;
    updateReadyDismissed = false;
    updateReadyDismissedVersion = '';
    renderUpdateStatus(status);
    toast('已放弃本次更新');
  } catch (error) {
    toast(`放弃失败：${error.message}`);
  }
}

export async function checkUpdate() {
  const button = $('#checkUpdate');
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  // 重新检查更新视为放弃上一次悬挂的安装请求（断网时请求可能迟迟不返回），
  // 否则那个在途标记会让「立即更新」一直保持置灰。
  installRequestPending = false;
  button.disabled = true;
  state.updateAutoSelectLatest = true;
  renderUpdateStatus({ ...(state.bootstrap.update || {}), phase: 'checking' });
  try {
    let status = await api('/api/update/check', { method: 'POST', body: {}, signal: controller.signal });
    state.bootstrap.update = status;
    renderUpdateStatus(status);
    const startedAt = Date.now();
    while (status.phase === 'checking' && Date.now() - startedAt < 30000) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      status = await api('/api/update');
      state.bootstrap.update = status;
      renderUpdateStatus(status);
    }
    if (status.phase === 'checking') {
      renderUpdateStatus({ ...status, phase: 'error', error: '检查更新超时，请稍后重试。' });
    }
  } catch (error) {
    try {
      const status = await api('/api/update');
      state.bootstrap.update = status;
      renderUpdateStatus(status.phase === 'checking'
        ? { ...status, phase: 'error', error: '检查更新超时，请稍后重试。' }
        : status);
    } catch (_) {
      renderUpdateStatus({ ...(state.bootstrap.update || {}), phase: 'error', error: error.message });
    }
  } finally {
    clearTimeout(timeout);
    button.disabled = false;
  }
}

export async function installUpdate() {
  if (installRequestPending) return;
  const button = $('#installUpdate');
  const select = $('#updateVersionSelect');
  const tag = select.value;
  const status = state.bootstrap.update || {};
  const releases = Array.isArray(status.releases) ? status.releases : [];
  const selected = releases.find((release) => release.tag === tag);
  if (!selected || !updateVersionAllowed(selected)) {
    toast(selected ? '2.0.0 及更早版本请前往 GitHub Release 手动下载' : '请先选择要安装的版本');
    return;
  }
  if (!confirm(`确定要安装版本 ${selected.version} 吗？下载完成后可选择立即重启。`)) {
    return;
  }
  installRequestPending = true;
  button.disabled = true;
  try {
    const newStatus = await api('/api/update/install', { method: 'POST', body: { tag } });
    state.bootstrap.update = newStatus;
    renderUpdateStatus(newStatus);
    toast('正在下载更新，可随时取消');
    startUpdatePoll();
  } catch (error) {
    toast(`更新失败：${error.message}`);
  } finally {
    installRequestPending = false;
    // 请求结束必须按当前状态重算可点性：成功时新状态是 downloading（继续置灰由 phase 保证），
    // 失败（含断网中断）则要立刻恢复可点，让用户能直接重试。
    const latest = state.bootstrap.update || {};
    const latestReleases = Array.isArray(latest.releases) ? latest.releases : [];
    button.disabled = !updateInstallAllowed(latest, latestReleases.find((release) => release.tag === select.value));
  }
}

export function populateModels() {
  const select = $('#modelSelect');
  const previous = select.value;
  const profiles = state.bootstrap.model_profiles || state.bootstrap.providers || [];
  const defaultKey = String(state.bootstrap.default_model_key || '');
  select.innerHTML = '';

  if (!profiles.length) {
    const opt = document.createElement('option');
    opt.value = '';
    opt.textContent = '请先在设置中添加模型';
    select.append(opt);
  } else {
    const online = profiles.filter((p) => (p.kind || 'online') === 'online');
    const local = profiles.filter((p) => p.kind === 'local');
    const group = (label, list) => {
      if (!list.length) return;
      const og = document.createElement('optgroup');
      og.label = label;
      list.forEach((p) => {
        const option = document.createElement('option');
        option.value = p.model_key;
        option.textContent = p.name || p.model_key;
        og.append(option);
      });
      select.append(og);
    };
    group('在线 API', online);
    group('本地模型', local);
  }

  if ([...select.options].some((o) => o.value === previous)) {
    select.value = previous;
  } else if (defaultKey && [...select.options].some((o) => o.value === defaultKey)) {
    select.value = defaultKey;
  } else if (select.options.length) {
    select.selectedIndex = 0;
  }
  updateUnloadModelButton();
  renderKvmemControl();
  void refreshKvmemStatus({ quiet: true });
  const conversation = state.conversations.find(item => item.id === state.conversationId);
  if (conversation) applyConversationModel(conversation);
  else void populateComposerModels();
}

export function selectedProvider() {
  const value = $('#modelSelect')?.value || '';
  if (!value) return null;
  const profiles = state.bootstrap?.model_profiles || state.bootstrap?.providers || [];
  return profiles.find((p) => p.model_key === value) || null;
}

export function modelOverrideFor(provider, modelName = '') {
  const overrides = provider?.model_overrides;
  const name = String(modelName || provider?.model || '').trim();
  if (!overrides || typeof overrides !== 'object' || !name) return null;
  const entry = overrides[name];
  return entry && typeof entry === 'object' && Object.keys(entry).length ? entry : null;
}

export function effectiveModelContextWindow(provider, modelName = '') {
  const ov = modelOverrideFor(provider, modelName);
  const ovCw = Number(ov?.context_window || 0);
  if (Number.isFinite(ovCw) && ovCw > 0) return ovCw;
  return Number(provider?.context_window || provider?.context_size || 0);
}

export function effectiveModelReasoningEffort(provider, modelName = '') {
  const ov = modelOverrideFor(provider, modelName);
  const ovEff = String(ov?.reasoning_effort || '').trim().toLowerCase();
  if (['auto', 'off', 'low', 'medium', 'high'].includes(ovEff)) return ovEff;
  const base = String(provider?.reasoning_effort || 'auto').trim().toLowerCase();
  return ['auto', 'off', 'low', 'medium', 'high'].includes(base) ? base : 'auto';
}

// 「重新检测模型」伪选项：它只是下拉框里的一个触发器，**绝不落库、绝不发给模型**。
const COMPOSER_MODEL_REFRESH = '__refresh_composer_models__';
// 下拉框最后一次有效选择（'' = 未选择）：刷新前记下，强制重拉目录后还原。
let composerModelLastChoice = '';
let composerModelRefreshBusy = false;
let modelSelectionGeneration = 0;
let composerCatalogGeneration = 0;
const modelSaveQueues = new Map();
const modelSaveGenerations = new Map();
const modelSaveChoices = new Map();
const catalogGenerations = new Map();
const catalogRequests = new Map();
export function pendingConversationModelSave(id) { return modelSaveQueues.get(id); }
export function conversationModelGeneration(id) { return modelSaveGenerations.get(id) || 0; }
export function mergeConversationModelSelection(conversation, generation) {
  const id = conversation.id;
  return conversationModelGeneration(id) !== generation && modelSaveChoices.has(id)
    ? { ...conversation, ...modelSaveChoices.get(id) } : conversation;
}

function queueConversationModelSave(id, values) {
  if (!id) return Promise.resolve(null);
  const generation = (modelSaveGenerations.get(id) || 0) + 1;
  modelSaveGenerations.set(id, generation);
  modelSaveChoices.set(id, values);
  const previous = modelSaveQueues.get(id) || Promise.resolve();
  const pending = previous.catch(() => {}).then(() => api(`/api/conversations/${id}/settings`, {
    method: 'POST', body: values,
  })).then(updated => {
    if (modelSaveGenerations.get(id) === generation) {
      const index = state.conversations.findIndex(item => item.id === id);
      if (index >= 0) state.conversations[index] = { ...state.conversations[index], ...updated };
    }
    return updated;
  }).catch(error => {
    if (modelSaveGenerations.get(id) === generation) modelSaveChoices.delete(id);
    throw error;
  }).finally(() => { if (modelSaveQueues.get(id) === pending) modelSaveQueues.delete(id); });
  modelSaveQueues.set(id, pending);
  return pending;
}

export function invalidateModelCatalogs(providerKeys) {
  for (const key of providerKeys) {
    catalogGenerations.set(key, (catalogGenerations.get(key) || 0) + 1);
    catalogRequests.delete(key);
    delete state.providerModelCatalogs[key];
  }
}

export async function loadModelCatalog(providerKey, { force = false, values = null } = {}) {
  if (!force && catalogRequests.has(providerKey)) return catalogRequests.get(providerKey);
  if (!force && (state.providerModelCatalogs[providerKey] || []).length) return state.providerModelCatalogs[providerKey];
  const generation = (catalogGenerations.get(providerKey) || 0) + 1;
  catalogGenerations.set(providerKey, generation);
  const pending = api('/api/providers/models', { method: 'POST', body: values || { model_key: providerKey } }).then(result => {
    if (catalogGenerations.get(providerKey) !== generation) return catalogRequests.get(providerKey) || state.providerModelCatalogs[providerKey] || [];
    state.providerModelCatalogs[providerKey] = Array.isArray(result.models) ? result.models : [];
    // 托管的本地服务（KVMem / Basalt）没启动：空目录是预期状态，各处据此静默，不弹「无法连接」。
    (state.providerServiceOffline ||= {})[providerKey] = Boolean(result.service_offline);
    return state.providerModelCatalogs[providerKey];
  }).catch(error => {
    if (catalogGenerations.get(providerKey) !== generation) return catalogRequests.get(providerKey) || state.providerModelCatalogs[providerKey] || [];
    throw error;
  }).finally(() => { if (catalogRequests.get(providerKey) === pending) catalogRequests.delete(providerKey); });
  catalogRequests.set(providerKey, pending);
  return pending;
}

export function newConversationDefault() {
  const settings = state.bootstrap?.settings || {};
  const model_key = String(settings.new_conversation_model_key || '');
  const model_name = String(settings.new_conversation_model_name || '');
  const profile = (state.bootstrap?.model_profiles || state.bootstrap?.providers || []).find(p => p.model_key === model_key);
  const catalog = state.providerModelCatalogs[model_key];
  const valid = Boolean(model_key && model_name && profile && Array.isArray(catalog) && catalog.some(m => m.id === model_name));
  return { model_key, model_name, profile, valid, configured: Boolean(model_key || model_name) };
}

export async function resolveNewConversationModel(explicit = null) {
  if (explicit?.model_key && explicit?.model_name) return { model_key: explicit.model_key, model_name: explicit.model_name };
  const fallback = { model_key: $('#modelSelect')?.value || '', model_name: composerModelChoice() };
  const saved = newConversationDefault();
  // 默认值保存时已检查目录；重新打开页面后直接使用持久选择，建会话不等待供应商。
  // 会话视图仍在后台加载目录；本页已有目录明确表明模型失效时沿用输入区。
  const catalogKnown = Array.isArray(state.providerModelCatalogs[saved.model_key]);
  if (saved.profile && saved.model_name && (!catalogKnown || saved.valid)) {
    return { model_key: saved.model_key, model_name: saved.model_name };
  }
  return fallback;
}
// 输入区模型「可搜索下拉」浮层的状态（原生 select 仍是唯一值来源，这里只是它的投影）。
export const composerPickerState = { open: false, activeIndex: -1, items: [] };

export function composerModelChoice() {
  const select = $('#composerModelSelect');
  if (!select) return '';
  const value = String(select.value || '').trim();
  return value === COMPOSER_MODEL_REFRESH ? '' : value;
}

function composerModelEntries(provider) {
  const entries = [];
  const seen = new Set();
  const add = (id, name = id) => {
    const clean = String(id || '').trim();
    if (!clean || seen.has(clean)) return;
    seen.add(clean);
    entries.push({ id: clean, name: String(name || clean) });
  };
  (state.providerModelCatalogs[provider?.model_key] || []).forEach((model) => {
    add(model?.id, model?.name || model?.id);
  });
  return entries;
}

function renderComposerModels(provider, preferredModel = '') {
  const select = $('#composerModelSelect');
  if (!select) return;
  const desired = String(preferredModel || '').trim();
  const entries = composerModelEntries(provider);
  select.replaceChildren();
  const savedMissing = Boolean(desired) && !entries.some((item) => item.id === desired);
  // 会话没有明确选择时给一个占位项，**不再默认选中目录第一项**——目录顺序由供应商
  // `/v1/models` 的返回顺序决定，没有任何语义（teynex 实测把最弱那个排第一）。
  if (savedMissing) {
    const saved = document.createElement('option');
    saved.value = desired;
    saved.textContent = `已保存：${desired}（请重新检查模型）`;
    select.append(saved);
  } else if (!desired) {
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = entries.length ? '请选择模型…' : '请先在设置中检查模型';
    placeholder.disabled = true;
    select.append(placeholder);
  }
  entries.forEach((model) => {
    const option = document.createElement('option');
    option.value = model.id;
    option.textContent = model.name;
    select.append(option);
  });
  // 会话内直接重拉目录的入口：供应商新上架的模型不必再进设置页点「检查模型」。
  const refresh = document.createElement('option');
  refresh.value = COMPOSER_MODEL_REFRESH;
  refresh.textContent = '↻ 重新检测模型';
  select.append(refresh);
  const matched = Boolean(desired) && [...select.options].some((option) => option.value === desired);
  select.value = matched ? desired : '';
  composerModelLastChoice = select.value;
  // 目录/会话/API 变了：触发按钮文案与浮层候选一起对齐到新的 options。
  syncComposerModelPicker();
}

export function composerModelIsValidated() {
  const provider = selectedProvider();
  const choice = composerModelChoice();
  const catalog = provider?.model_key ? state.providerModelCatalogs[provider.model_key] : null;
  return Boolean(choice && Array.isArray(catalog)
    && catalog.some((model) => String(model?.id || '').trim() === choice));
}

export async function populateComposerModels(preferredModel = null, { force = false } = {}) {
  const generation = ++composerCatalogGeneration;
  const provider = selectedProvider();
  const providerKey = String(provider?.model_key || '');
  // 记下发请求时的会话：目录返回后会话可能已经切走。两个会话共用同一 API 时，
  // 先返回的旧请求若照旧重绘，会把旧会话的模型顶到新会话的下拉框上。
  const conversationId = state.conversationId;
  // null = 未指定：保持当前下拉框选择；字符串则按它重绘。
  const desired = preferredModel === null
    ? composerModelChoice()
    : String(preferredModel || '').trim();
  renderComposerModels(provider, desired);
  if (!providerKey) {
    if (force) toast('请先在设置页配置 API 供应商，再重新检测模型');
    return;
  }
  // 目录缓存判据是「**有没有模型**」而不是「有没有查过」：供应商返回 200 但列表为空
  // （本地模型还没 pull/加载）时不能被当成已缓存，否则本页会永久卡在「请先在设置中
  // 检查模型」，模型后来上架了也刷不出来。force = 用户点了「↻ 重新检测模型」。
  if (!force && (state.providerModelCatalogs[providerKey] || []).length) return;
  try {
    await loadModelCatalog(providerKey, { force });
    // 目录本身只写缓存；仅当「API 未变 且 会话未变」时才重绘，且选中项一律按
    // 当前下拉框的实际值重算，不再回填旧请求的 preferredModel。
    if ($('#modelSelect')?.value !== providerKey) return;
    if (state.conversationId !== conversationId) return;
    if (generation !== composerCatalogGeneration) return;
    renderComposerModels(selectedProvider(), composerModelChoice());
    if (force) {
      const count = state.providerModelCatalogs[providerKey].length;
      toast(count ? `已重新检测到 ${count} 个模型`
        : (state.providerServiceOffline?.[providerKey] ? '本地服务还没启动，启动后再检测模型' : '该 API 当前没有可用模型'));
    }
  } catch (error) {
    if (generation !== composerCatalogGeneration || state.conversationId !== conversationId || $('#modelSelect')?.value !== providerKey) return;
    // 用户主动点「重新检测模型」时必须出声，不能只藏在控制台里。
    if (force) toast(`无法获取模型目录：${error.message}`);
    else console.debug('[naiba] 获取 API 模型目录失败:', error.message);
  }
}

async function persistConversationModelName(modelName) {
  const id = state.conversationId;
  const modelKey = String(selectedProvider()?.model_key || '');
  if (!modelKey) throw new Error('请先选择有效的 API');
  return queueConversationModelSave(id, { model_key: modelKey, model_name: modelName });
}

// 「↻ 重新检测模型」：强制重拉目录（绕过缓存），完成后还原刷新前的选择。
async function refreshComposerModels() {
  const select = $('#composerModelSelect');
  if (!select || composerModelRefreshBusy) return;
  const keep = composerModelLastChoice;
  composerModelRefreshBusy = true;
  select.disabled = true;
  try {
    await populateComposerModels(keep, { force: true });
  } finally {
    composerModelRefreshBusy = false;
    select.disabled = false;
    // 触发按钮的可用态跟着 select 走：刷新结束要恢复可点。
    syncComposerModelPicker();
  }
}

export async function saveComposerModelSelection() {
  const select = $('#composerModelSelect');
  if (!select) return;
  // 刷新项是动作不是选择：不进「已保存的会话模型」。
  if (select.value === COMPOSER_MODEL_REFRESH) {
    await refreshComposerModels();
    return;
  }
  composerModelLastChoice = composerModelChoice();
  const id = state.conversationId;
  const generation = ++modelSelectionGeneration;
  const choice = composerModelChoice();
  const key = $('#modelSelect')?.value;
  const pending = persistConversationModelName(composerModelChoice());
  const saveGeneration = conversationModelGeneration(id);
  const stillSelected = () => state.conversationId === id && $('#modelSelect')?.value === key
    && composerModelChoice() === choice && conversationModelGeneration(id) === saveGeneration;
  try {
    await pending;
  } catch (error) {
    if (stillSelected()) toast(`保存模型失败：${error.message}`);
  }
  // 自动换肤：只有走到这里才是「用户主动换了具体模型」——初始化、目录刷新、
  // 会话恢复都在别处（renderComposerModels / applyConversationModel）赋值，
  // 不经过本函数，因此不会误触发。识别不出家族时内部直接返回，皮肤保持不动。
  if (generation === modelSelectionGeneration && state.conversationId === id) await applyModelSkinFor(composerModelChoice());
}

// ---- 输入区模型「可搜索下拉」 -------------------------------------------------
// 中转站未分组时 /v1/models 能返回 400+ 个模型，原生 select 只能靠滚动定位。这里把原生
// select 降级为「隐藏的值容器」（唯一值来源，样式见 styles.css #composerModelSelect），
// 在它之上叠一层可搜索浮层：输入即过滤、↑↓ 选择、Enter 确认、Esc 关闭。
// 选中与刷新一律回写 select.value + 派发 change，复用既有落库/重拉链路，不开第二条路径。

// 候选数据源 = select 的 options 本身，保证浮层与值容器**永不分叉**。
function composerPickerSource() {
  const select = $('#composerModelSelect');
  if (!select) return [];
  return [...select.options]
    // 空值占位项不是模型、「↻ 重新检测模型」是动作（各有独立入口），都不进候选列表。
    .filter((option) => option.value !== '' && option.value !== COMPOSER_MODEL_REFRESH)
    .map((option) => ({
      id: option.value,
      label: option.textContent.trim() || option.value,
      selected: option.selected,
    }));
}

function setComposerPickerActive(index) {
  const list = $('#composerModelList');
  const total = composerPickerState.items.length;
  if (!list || !total) {
    composerPickerState.activeIndex = -1;
    return;
  }
  // 环绕取模：到底继续按 ↓ 回到第一项（与 @ 文件弹层同一口径）。
  const next = ((index % total) + total) % total;
  composerPickerState.activeIndex = next;
  list.querySelectorAll('[data-model-index]').forEach((element) => {
    element.classList.toggle('is-active', Number(element.dataset.modelIndex) === next);
  });
  list.querySelector('.is-active')?.scrollIntoView({ block: 'nearest' });
}

// 按关键字重建候选列表（模型 id 与显示名任一命中即可）；query 为空 = 列出全部。
export function filterComposerModelPicker(query = '') {
  const list = $('#composerModelList');
  if (!list) return;
  const source = composerPickerSource();
  const needle = String(query || '').trim().toLowerCase();
  const items = needle
    ? source.filter((item) => item.id.toLowerCase().includes(needle)
      || item.label.toLowerCase().includes(needle))
    : source;
  composerPickerState.items = items;
  // 400+ 条一次性构建：与原生 select 本就要渲染同样数量的 option 同量级，
  // 用 fragment 只插一次，不做虚拟滚动（过滤是单次线性扫描，无需防抖）。
  const provider = selectedProvider();
  const fragment = document.createDocumentFragment();
  items.forEach((item, index) => {
    const row = document.createElement('div');
    row.className = 'composer-model-row';
    const option = document.createElement('button');
    option.type = 'button';
    option.className = 'composer-model-option';
    option.setAttribute('role', 'option');
    option.setAttribute('aria-selected', item.selected ? 'true' : 'false');
    option.dataset.modelIndex = String(index);
    option.title = item.id;
    option.textContent = item.label;
    row.append(option);
    if (provider) {
      const hasOverride = Boolean(modelOverrideFor(provider, item.id));
      const cfgBtn = document.createElement('button');
      cfgBtn.type = 'button';
      cfgBtn.className = `composer-model-config-btn${hasOverride ? ' has-override' : ''}`;
      cfgBtn.dataset.modelConfig = item.id;
      cfgBtn.title = hasOverride ? `${item.id}：已设置独立参数（点击编辑）` : `为 ${item.id} 单独设置参数`;
      cfgBtn.setAttribute('aria-label', cfgBtn.title);
      cfgBtn.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h10M18 7h2M4 17h4M12 17h8M4 12h16"></path><circle cx="16" cy="7" r="2"></circle><circle cx="10" cy="17" r="2"></circle></svg>';
      row.append(cfgBtn);
    }
    fragment.append(row);
  });
  list.replaceChildren(fragment);
  list.hidden = items.length === 0;
  const empty = $('#composerModelEmpty');
  if (empty) empty.hidden = items.length > 0;
  const count = $('#composerModelCount');
  if (count) count.textContent = needle ? `${items.length}/${source.length}` : String(source.length);
  // 光标优先落在「当前已选模型」上：400+ 条时打开浮层就能看见自己在用的那个，
  // 不会一按 Enter 就把模型换成目录第一项（目录顺序由供应商决定，没有语义）。
  const selectedIndex = items.findIndex((item) => item.selected);
  setComposerPickerActive(selectedIndex >= 0 ? selectedIndex : 0);
}

// 把触发按钮与浮层对齐到 select 的当前状态。renderComposerModels 末尾、change 之后、
// 刷新结束时都会调用，所以「目录/会话/API 变了」与「程序直接改 select.value」两条路都不会留下过期显示。
export function syncComposerModelPicker() {
  const select = $('#composerModelSelect');
  const trigger = $('#composerModelTrigger');
  if (!select || !trigger) return;
  const value = String(select.value || '');
  const label = select.selectedOptions[0]?.textContent.trim() || '';
  // 刷新伪选项只是动作、不是模型：按钮文案保持上一个模型名，不闪成「↻ 重新检测模型」。
  if (value !== COMPOSER_MODEL_REFRESH) {
    const text = $('#composerModelTriggerText');
    if (text) text.textContent = label || '请先在设置中检查模型';
  }
  trigger.disabled = select.disabled;
  trigger.title = value && value !== COMPOSER_MODEL_REFRESH ? `当前模型：${label || value}（点击搜索切换）` : '选择模型';
  if (!composerPickerState.open) return;
  // 刷新进行中（select 被禁用）不能继续选：直接收起，避免选到过期项。
  if (select.disabled) {
    closeComposerModelPicker();
    return;
  }
  filterComposerModelPicker($('#composerModelSearch')?.value || '');
}

export function positionComposerModelPicker() {
  const panel = $('#composerModelPanel');
  const trigger = $('#composerModelTrigger');
  if (!panel || !trigger || panel.hidden) return;
  const rect = trigger.getBoundingClientRect();
  const gap = 8;
  const edge = 12;
  const above = rect.top - gap - edge;
  const below = window.innerHeight - rect.bottom - gap - edge;
  // 输入区在底部 → 默认朝上展开；朝上的空间不足 180px（列太扁没法挑）时改朝下。
  let openUp = above >= below;
  if ((openUp ? above : below) < 180) openUp = !openUp;
  // 高度上限 = 该侧可用空间，候选列自己滚。**不能只把 top 夹进视口**：400+ 条时面板
  // 比按钮上方还高，那样会把整块夹到视口边缘、离按钮几百像素（实测过的「弹层到处飘」）。
  panel.style.maxHeight = `${Math.round(Math.max(120, openUp ? above : below))}px`;
  const panelRect = panel.getBoundingClientRect();
  // 朝上时锚**底边**（bottom）而不是算 top：过滤后高度会从 426 缩到 134，
  // 锚底边高度变化就只往上长，永远贴着触发按钮；只算 top 会原地收缩、留一大截空白。
  if (openUp) {
    panel.style.bottom = `${Math.round(window.innerHeight - rect.top + gap)}px`;
    panel.style.top = 'auto';
  } else {
    panel.style.top = `${Math.round(Math.min(rect.bottom + gap, Math.max(edge, window.innerHeight - panelRect.height - edge)))}px`;
    panel.style.bottom = 'auto';
  }
  // 与审批模式菜单同一口径：左对齐触发按钮、夹在视口内（窄屏按钮靠边时不溢出）。
  const left = Math.min(
    Math.max(edge, rect.left),
    Math.max(edge, window.innerWidth - panelRect.width - edge),
  );
  panel.style.left = `${Math.round(left)}px`;
}

export function closeComposerModelPicker() {
  composerPickerState.open = false;
  composerPickerState.activeIndex = -1;
  composerPickerState.items = [];
  const panel = $('#composerModelPanel');
  if (panel) panel.hidden = true;
  $('#composerModelTrigger')?.setAttribute('aria-expanded', 'false');
}

export function openComposerModelPicker() {
  const panel = $('#composerModelPanel');
  const trigger = $('#composerModelTrigger');
  const select = $('#composerModelSelect');
  if (!panel || !trigger || !select || select.disabled) return;
  document.dispatchEvent(new CustomEvent('naiba:close-chat-status'));
  // 浮层挂到 body 并 fixed 定位：避免被 .composer-wrap 的 overflow 裁剪（教训 §九.27）；
  // 编辑历史消息时整个 composer 会被搬进 .message-row，也只有挂 body 才躲得开。
  if (panel.parentElement !== document.body) document.body.appendChild(panel);
  composerPickerState.open = true;
  panel.hidden = false;
  trigger.setAttribute('aria-expanded', 'true');
  const search = $('#composerModelSearch');
  if (search) search.value = '';
  // 先定位再填列表：定位锚的是底边、高度上限看的是可用空间，都与内容高度无关；
  // 反过来（先填列表）会让「滚到当前已选模型」在面板还没定位时执行。
  positionComposerModelPicker();
  filterComposerModelPicker('');
  search?.focus();
}

export function toggleComposerModelPicker() {
  if (composerPickerState.open) closeComposerModelPicker();
  else openComposerModelPicker();
}

// 关面板 → 回写 select → 派发 change：落库/强制重拉都仍走 saveComposerModelSelection 那一条链路。
function commitComposerModelPicker(id, { focusInput = true } = {}) {
  const select = $('#composerModelSelect');
  if (!select) return;
  closeComposerModelPicker();
  // 目录可能在面板打开期间变了：过期项直接丢弃，不写进 select。
  if (![...select.options].some((option) => option.value === id)) return;
  select.value = id;
  select.dispatchEvent(new Event('change'));
  if (focusInput) $('#messageInput')?.focus();
}

export function handleComposerModelPickerKey(event) {
  if (!composerPickerState.open) return;
  if (event.isComposing) return; // 输入法组词期间不抢键（与 @ 文件弹层同口径）
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    if (!composerPickerState.items.length) return;
    setComposerPickerActive(composerPickerState.activeIndex + (event.key === 'ArrowDown' ? 1 : -1));
    return;
  }
  if (event.key === 'Enter') {
    event.preventDefault();
    const item = composerPickerState.items[composerPickerState.activeIndex];
    if (item) commitComposerModelPicker(item.id);
    return;
  }
  if (event.key === 'Escape') {
    // stopPropagation：文档级另有审批菜单/会话菜单的 Esc 处理，不能被连带触发。
    event.preventDefault();
    event.stopPropagation();
    closeComposerModelPicker();
    $('#composerModelTrigger')?.focus();
  }
}

export function handleComposerModelPickerClick(event) {
  const configButton = event.target.closest?.('[data-model-config]');
  if (configButton) {
    event.preventDefault();
    event.stopPropagation();
    const modelName = String(configButton.dataset.modelConfig || '').trim();
    const provider = selectedProvider();
    closeComposerModelPicker();
    if (provider && modelName) {
      document.dispatchEvent(new CustomEvent('cat-chat:open-model-override', {
        detail: { modelKey: provider.model_key || '', modelName },
      }));
    }
    return;
  }
  // 「↻ 重新检测模型」走原有伪选项链路（saveComposerModelSelection 里早退到强制重拉）。
  if (event.target.closest?.('#composerModelRefresh')) {
    commitComposerModelPicker(COMPOSER_MODEL_REFRESH, { focusInput: false });
    return;
  }
  const option = event.target.closest?.('[data-model-index]');
  if (!option) return;
  const item = composerPickerState.items[Number(option.dataset.modelIndex)];
  if (item) commitComposerModelPicker(item.id);
}

export function localProviderKind(provider) {
  if (!provider) return '';
  const requestFormat = String(provider.request_format || '').toLowerCase();
  return ['ollama', 'lm_studio'].includes(requestFormat) ? requestFormat : '';
}

export function updateUnloadModelButton() {
  const busy = Boolean(state.chatRunId || state.taskSubmitting);
  // 顶栏的「卸载模型」按钮已移除（本地模型卸载统一在「设置 → API 供应商」里操作）。
  const settingsButton = $('#unloadProviderModel');
  if (settingsButton) {
    const providerId = $('#providerId')?.value || '';
    const provider = (state.bootstrap?.providers || []).find((item) => item.id === providerId);
    const kind = localProviderKind(provider);
    settingsButton.hidden = !kind;
    settingsButton.disabled = busy;
    settingsButton.title = kind ? `卸载${kind === 'ollama' ? ' Ollama' : ' LM Studio'} 当前模型` : '';
  }
}

export async function unloadProviderModel(provider) {
  const kind = localProviderKind(provider);
  if (!provider || !kind) {
    toast('当前供应商不是支持卸载的本地模型');
    return;
  }
  if (state.chatRunId || state.taskSubmitting) {
    toast('请先等待当前对话结束');
    return;
  }
  if (!confirm(`卸载${kind === 'ollama' ? ' Ollama' : ' LM Studio'} 模型"${provider.model}"？`)) return;
  $('#unloadProviderModel').disabled = true;
  try {
    const result = await api('/api/models/unload', {
      method: 'POST',
      body: { model_key: provider.model_key },
    });
    toast(`${result.provider} 模型已卸载，显存和内存将被回收`);
  } catch (error) {
    toast(`卸载失败：${error.message}`);
  } finally {
    updateUnloadModelButton();
  }
}

export async function unloadConfiguredProviderModel() {
  const providerId = $('#providerId').value;
  const provider = (state.bootstrap.model_profiles || state.bootstrap.providers || []).find((item) => item.id === providerId);
  await unloadProviderModel(provider);
}

export async function saveModelSelection() {
  const value = $('#modelSelect').value;
  const id = state.conversationId;
  const generation = ++modelSelectionGeneration;
  if (!selectedProvider()) { toast('请选择有效的 API'); return; }
  const pending = queueConversationModelSave(id, { model_key: value, model_name: '' });
  const saveGeneration = conversationModelGeneration(id);
  updateUnloadModelButton();
  renderKvmemControl();
  void refreshKvmemStatus({ quiet: true });
  // 切换 API 后清空会话模型，等待新 API 的检测目录填充下拉。
  const catalog = populateComposerModels('');
  try {
    await Promise.all([pending, catalog]);
    if (generation === modelSelectionGeneration && state.conversationId === id) toast('API 已切换');
  } catch (error) {
    if (state.conversationId === id && $('#modelSelect')?.value === value
      && conversationModelGeneration(id) === saveGeneration) toast(`保存 API 失败：${error.message}，请重试`);
  }
}

// 历史绑定只读恢复；缺失或已删除的绑定不能冒充全局默认。
export function applyConversationModel(conversation) {
  ++modelSelectionGeneration;
  const select = $('#modelSelect');
  if (!select) return;
  select.querySelectorAll('[data-missing-binding]').forEach(option => option.remove());
  const profiles = state.bootstrap?.model_profiles || state.bootstrap?.providers || [];
  let target = String(conversation?.model_key || '');
  if (!target && conversation?.provider_id) {
    const matches = profiles.filter(p => String(p.id) === String(conversation.provider_id));
    if (matches.length === 1) target = matches[0].model_key;
  }
  if (!target || !profiles.some(p => p.model_key === target)) {
    const missing = document.createElement('option');
    missing.value = target;
    missing.textContent = target ? `已删除的 API：${target}（请重新选择）` : '未设置 API（请选择）';
    missing.dataset.missingBinding = 'true';
    select.prepend(missing);
  }
  select.value = target;
  if (state.memberConversationId) {
    select.disabled = true;
    $('#composerModelSelect').disabled = true;
  }
  select.title = target && !profiles.some(p => p.model_key === target) ? '历史 API 已失效，请重新选择' : '当前会话的 API';
  updateUnloadModelButton();
  renderKvmemControl();
  void refreshKvmemStatus({ quiet: true });
  void populateComposerModels(String(conversation?.model_name || ''));
}

export function renderAgents() {
  const select = $('#agentSelect');
  if (!select) return;
  const agents = state.bootstrap?.agents || [];
  select.innerHTML = '';
  agents.forEach((agent) => {
    const option = document.createElement('option');
    option.value = agent.id;
    option.textContent = agent.name;
    select.append(option);
  });
  if (!select.options.length) {
    const option = document.createElement('option');
    option.value = '';
    option.textContent = '暂无 Agent';
    select.append(option);
  }
  applyConversationAgent(state.conversations.find((item) => item.id === state.conversationId));
}

// 会话 Agent：首轮前可下拉选择；首轮固化工具集后只读展示（切换会破坏缓存，需新开对话）。
export function applyConversationAgent(conversation) {
  const select = $('#agentSelect');
  if (!select) return;
  const agents = state.bootstrap?.agents || [];
  const agentId = String(conversation?.agent_id || '');
  let agent = agents.find((a) => String(a.id) === agentId);
  const locked = Boolean(state.memberConversationId) || Boolean(conversation?.enabled_tool_ids && conversation.enabled_tool_ids.length);
  if (agent && [...select.options].some((o) => o.value === agent.id)) {
    select.value = agent.id;
  } else {
    const fallback = String(state.bootstrap?.default_agent_id || '');
    if ([...select.options].some((o) => o.value === fallback)) {
      select.value = fallback;
    } else if (select.options.length) {
      select.selectedIndex = 0;
    }
    agent = agents.find((a) => String(a.id) === fallback) || agents[0] || null;
  }
  select.disabled = locked;
  select.title = state.memberConversationId ? 'Agent 由协作对话的成员设置绑定' : locked
    ? `当前会话已绑定 Agent「${agent?.name || ''}」并固化工具集，会话内不可切换。如需切换，请让 AI 总结当前对话，复制总结后新开对话。`
    : '选择该会话使用的 Agent（发送首条消息后固化，之后不可切换）。';
  renderSkills($('#skillSearch')?.value || '');
}

export async function saveAgentSelection() {
  const value = $('#agentSelect').value;
  if (!state.conversationId) {
    toast('请先打开或新建一个对话');
    return;
  }
  closeAgentAbilityPopover();
  try {
    const updated = await api(`/api/conversations/${state.conversationId}/settings`, {
      method: 'POST',
      body: { agent_id: value },
    });
    const index = state.conversations.findIndex((item) => item.id === state.conversationId);
    if (index >= 0) state.conversations[index] = { ...state.conversations[index], ...updated };
    renderSidebar();
    renderSkills($('#skillSearch')?.value || '');
    // 广播会话配置已变：造梦机助手专属入口等按 agent 显示的 UI 据此同步（A6b）。
    document.dispatchEvent(new CustomEvent('naiba:conversation-changed', { detail: { id: state.conversationId } }));
    toast('Agent 已切换');
    appendPresetSkillsToComposer(value);
  } catch (error) {
    toast(`切换失败：${error.message}`);
    applyConversationAgent(state.conversations.find((item) => item.id === state.conversationId));
  }
}
