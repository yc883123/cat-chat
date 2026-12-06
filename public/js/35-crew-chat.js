// 协作对话属于任务总管的内部页。任何在途读取只可写回启动它的页面代次。
import { $, api, state, escapeHtml, copyText, localFileUrl } from './01-core.js';
import { isHistoryAction } from './02c-handoff.js';
import { messageElement } from './04-messages.js';
import { openSidebar, closeSidebar, sidebarDesktop, setLeftSidebarCollapsed } from './14-file-panel.js';
import { avatar, mountSetup, requestId } from './35a-crew-setup.js';

const esc = value => escapeHtml(String(value ?? ''));
// 临时：任务总管只保留「协作对话」。恢复「任务」页签时把 CREW_ONLY 改为 false。
const CREW_ONLY = true;
const pathFor = id => `/api/crews/${encodeURIComponent(id)}`;
const active = () => state.appView === 'super-agent' && state.taskManagerTab === 'crew';
const statusName = key => ({idle:'待命',queued:'排队中',running:'运行中',failed:'回复失败',interrupted:'回复中断',paused:'已暂停',archived:'已归档',waiting_approval:'待审批',waiting_user:'等你回复',active:'进行中'})[key] || key || '';
const routeName = m => [m.provider_name || m.provider_id || m.model_key,m.model_name].filter(Boolean).join(' · ');
const time = t => t ? new Date(t).toLocaleString(undefined,{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}) : '';
// 显示交接三档：全部 / 只看交接 / 只看回复。默认取会话规则，规则只决定初始档位。
const HANDOFF_MODES = [['all','全部'],['handoff','只看交接'],['reply','只看回复']];
const TASK_VERBS = {assign:'派活',deliver:'交付',accept:'通过',return:'退回修改'};
const AUTO_STATES = {idle:'空闲',running:'回复中',approval:'等你确认',failed:'本轮失败'};
const drafts = new Map();
// 汇总卡展开状态按根消息记：重绘（轮询/状态变化）不能把用户点开的列表收回去。
const summaryOpen = new Set();
let epoch = 0, controller, timer, pollingEpoch, refreshPending = false, disposeSetup, rows = [], selected = '', crew, messages = [], mode = 'list';
let memberId = '', handoffMode = 'all', menuOpen = false, panelOpen = false, memberFind = '', composing = false, showMenu = false;
// 真并发后可以有多条根同时推进，「改为插话」必须先选补给哪一条（payload 仍只带一个根）。
let targetPickerOpen = false;
let memberView = null, nativeCursor = null, runtimeCursor = null;
let olderArtifacts = [], latestArtifacts = [], hasOlderArtifacts = false, loadingArtifacts = false;
// 连接状态与任务状态分开：断线只是看不到最新状态，不代表后端停了。
let linkState = 'ok', lastSync = 0;
// Keep the actual chat documents mounted while switching members in this crew.
const memberFrames = new Map();
let runState = null, approvals = new Map(), controlVersion = 0;
// 占位卡按 member_id 记：一位成员同时只有一张，回复落库（或退出 active）就带走它。
const ghosts = new Map();
const approvalsSince = new Map();
let uiClock = 0, logRows = 0, lastLiveSig = '';
const decisionsInFlight = new Map();
const approvalLabels = {allow:'允许这次', trial:'先只跑第 1 段', reject:'不行'};
const approvalStates = {pending:'等待确认',approved:'已批准',running:'正在执行',executing:'正在执行',submitted:'已提交',completed:'执行完成',succeeded:'执行完成',rejected:'已拒绝',expired:'已过期',invalidated:'已失效',stale:'已失效',failed:'执行失败',interrupted:'执行中断',unknown:'执行结果待核对'};
const narrowScreen = () => { try { return !!globalThis.matchMedia?.('(max-width:700px)')?.matches; } catch (_) { return false; } };
// 管理页的响应式只认 `task-workspace` 容器宽度，不新增视口判定（计划 §4.9）。
// 容器名声明在 .super-agent-view 上；页面隐藏时量到 0 宽，退回宽档，等重绘再校准。
const manageNarrow = () => {
  try {
    const host = $('#crewPage');
    const container = host?.closest?.('.super-agent-view') || host?.parentElement;
    const width = container?.clientWidth || host?.clientWidth || 0;
    return width > 0 && width <= 700;
  } catch (_) { return false; }
};
// 管理页最近一次量到的窄/宽档：搜索框就地重绘列表时要沿用同一档位。
let manageNarrowed = false;
// 容器变窄/变宽（窗口缩放、侧栏开合）时重算档位：只在档位翻转时重绘一次，
// 否则 right/left 来回改宽度会和 ResizeObserver 打成死循环。
let manageWatch = null;
function watchManageWidth() {
  if (manageWatch || typeof ResizeObserver !== 'function') return;
  const container = $('#crewPage')?.closest?.('.super-agent-view');
  if (!container) return;
  let queued = false;
  manageWatch = new ResizeObserver(() => {
    if (queued) return;
    queued = true;
    globalThis.requestAnimationFrame?.(() => {
      queued = false;
      if (mode !== 'manage' || !active()) return;
      if (manageNarrow() !== manageNarrowed) renderManage();
    });
  });
  manageWatch.observe(container);
}
// 红卡兜底存活时间：正常由后端那条 system 消息替换，等不到时也要自己消失。
const ghostFailedHoldMs = 20000;

// ── 协作对话管理页（mode='manage'）────────────────────────────────────────────
// 只做「有哪些协作对话、叫什么、留不留」；改成员/模型/规则仍走「成员与 API」。
const MANAGE_FILTERS = [['active','全部'],['running','进行中'],['waiting','待确认'],['paused','已暂停'],['failed','失败'],['archived','已归档']];
const MANAGE_SORTS = [['recent','最近更新'],['name','名称'],['size','成员数']];
const MANAGE_BUSY = ['queued','running','active'];
const MANAGE_WAITING = ['waiting_approval','waiting_user'];
const MANAGE_CALM = ['idle','completed','failed','interrupted','awaiting_runtime'];
const PERM_LABELS = {confirm:'每次问我', auto:'自动执行', full:'完全权限'};
const EFFORT_LABELS = {auto:'自动', off:'关闭', low:'低', medium:'中', high:'高'};
const MANAGE_RULES = [['show_handoffs','显示成员间的交接'],['ask_before_execute','执行前先问我'],['wait_after_review','组长审完后等我确认']];
const manage = {
  rows: [], q: '', filter: 'active', sort: 'recent', multi: false, picked: new Set(),
  current: '', menu: '', renamed: null, deleting: [], busy: '', q_token: 0, batch: null, expanded: '',
};
function resetManage() {
  manage.q = ''; manage.filter = 'active'; manage.sort = 'recent'; manage.multi = false;
  manage.picked = new Set(); manage.current = ''; manage.menu = ''; manage.renamed = null;
  manage.deleting = []; manage.batch = null; manage.expanded = '';
}
function draft() {
  const key = selected;
  if (!drafts.has(key)) drafts.set(key,{text:'',files:[],ids:[],uploading:0,sending:false,error:''});
  return drafts.get(key);
}
function resetPage(next) {
  epoch++; controller?.abort(); controller = new AbortController(); clearTimeout(timer); disposeSetup?.(); disposeSetup = null;
  runState = null; approvals = new Map(); controlVersion++;
  memberFrames.clear(); nativeCursor = null; runtimeCursor = null; linkState = 'ok'; lastSync = 0;
  summaryOpen.clear();
  ghosts.clear(); approvalsSince.clear(); stopUiClock(); logRows = 0; lastLiveSig = '';
  olderArtifacts = []; latestArtifacts = []; hasOlderArtifacts = loadingArtifacts = false;
  mode = next; messages = []; crew = null; memberId = ''; memberView?.controller.abort(); memberView = null;
  menuOpen = panelOpen = composing = showMenu = false; memberFind = '';
  resetManage();
  $('#crewBody').replaceChildren(); notice('');
  return epoch;
}
const current = token => active() && token === epoch;
function notice(text) { $('#crewNotice').textContent = text; $('#crewNotice').hidden = !text; }
function displayTab(name) {
  if (CREW_ONLY) name = 'crew';
  state.taskManagerTab = name;
  const isCrew = name === 'crew';
  $('#taskPage').hidden = isCrew; $('#crewPage').hidden = !isCrew;
  $('#crewSidebar').hidden = !isCrew; $('#crewActions').hidden = !isCrew;
  $('#sidebarSuperAgentNav').classList.toggle('crew-sidebar-active',isCrew);
  $('#taskTab').hidden = CREW_ONLY;
  $('#taskTab').setAttribute('aria-pressed',String(!isCrew)); $('#crewTab').setAttribute('aria-pressed',String(isCrew));
}
function changeTab(name) {
  if (CREW_ONLY && name !== 'crew') return;
  if (name === state.taskManagerTab) return;
  displayTab(name); document.dispatchEvent(new CustomEvent('naiba:task-tab'));
  if (name === 'crew') void enter(); else resetPage('list');
}
// 管理页动作分发。返回 true 表示已处理，交回 handleAction 的分支不执行。
// 只认自己的 data-* 键：未知按钮落回 false，让上层当普通动作处理。
function handleManageAction(el, data, e) {
  const keys = ['new','refresh','manageBack','manageFilter','manageMulti','managePick','manageMenu',
    'manageAll','manageExit','manageClear','manageOpen','manageEdit','manageRename','manageArchive',
    'manageDelete','manageBatchArchive','manageBatchDelete','manageRenameSave','manageDeleteSave',
    'manageModalClose','manageRow'];
  if (!keys.some(key => key in data)) {
    // 行本身可点（选中看编制），但不是 button 时不走这里。
    return false;
  }
  if ('manageBack' in data) { closeManageModal(); if (selected && rows.some(r => r.id === selected)) void openCrew(selected); else void enter(); return true; }
  if ('manageFilter' in data) {
    manage.filter = data.manageFilter; manage.menu = ''; cleanPicked();
    renderManage();
    const seg = $('#crewBody')?.querySelector?.(`[data-manage-filter="${manage.filter}"]`);
    seg?.focus?.();
    return true;
  }
  if ('manageMulti' in data) {
    manage.multi = !manage.multi; manage.picked = new Set(); manage.menu = '';
    renderManage(); return true;
  }
  if ('manageExit' in data) { manage.multi = false; manage.picked = new Set(); manage.menu = ''; renderManage(); return true; }
  if ('manageClear' in data) { manage.q = ''; manage.filter = 'active'; renderManage(); return true; }
  if ('managePick' in data) {
    const id = data.managePick;
    if (manage.picked.has(id)) manage.picked.delete(id); else manage.picked.add(id);
    renderManage(); return true;
  }
  if ('manageAll' in data) {
    const shown = visibleCrews();
    if (managePickAll() === 'all') manage.picked = new Set();
    else manage.picked = new Set(shown.map(c => c.id));
    renderManage(); return true;
  }
  if ('manageMenu' in data) {
    manage.menu = manage.menu === data.manageMenu ? '' : data.manageMenu;
    // 点开某行菜单时把该行设为当前，右侧编制跟着换，避免「菜单和面板说的不是同一组」。
    if (manage.menu) manage.current = manage.menu;
    renderManage();
    $('#crewBody')?.querySelector?.(`[data-manage-menu="${manage.menu}"]`)?.focus?.();
    return true;
  }
  if ('manageOpen' in data) { manage.menu = ''; void openCrew(data.manageOpen); return true; }
  if ('manageEdit' in data) {
    const target = manage.rows.find(c => c.id === data.manageEdit);
    if (target) { edit(target, 'manage'); } return true;
  }
  if ('manageRename' in data) {
    const target = manage.rows.find(c => c.id === data.manageRename);
    if (!target) return true;
    manage.renamed = target; manage.menu = ''; renderManage();
    $('#crewManageName')?.focus?.();
    return true;
  }
  if ('manageArchive' in data) {
    const target = manage.rows.find(c => c.id === data.manageArchive);
    if (!target) return true;
    void manageArchive(target.id, !target.archived, el);
    return true;
  }
  if ('manageDelete' in data) {
    const target = manage.rows.find(c => c.id === data.manageDelete);
    if (!target) return true;
    manage.menu = ''; manage.deleting = [target.id]; renderManage(); return true;
  }
  if ('manageBatchArchive' in data) { void manageBatch(manageBatchLabel() === '取消归档' ? 'unarchive' : 'archive'); return true; }
  if ('manageBatchDelete' in data) { manage.deleting = managePickedCrews().map(c => c.id); renderModal(); return true; }
  if ('manageRenameSave' in data) {
    void manageRename(data.manageRenameSave, $('#crewManageName')?.value, el);
    return true;
  }
  if ('manageDeleteSave' in data) { void manageDelete([...manage.deleting]); return true; }
  if ('manageModalClose' in data) { closeManageModal(); renderManage(); return true; }
  if ('manageRow' in data) {
    manage.current = data.manageRow; manage.menu = '';
    // 手机单列：点一行就地展开它的编制；再点一次收起。
    if (manageNarrow()) {
      const opened = manage.expanded === data.manageRow;
      manage.expanded = opened ? '' : data.manageRow;
    }
    renderManage(); return true;
  }
  return false;
}
function cleanPicked() {
  const ids = new Set(manage.rows.map(c => c.id));
  for (const id of [...manage.picked]) if (!ids.has(id)) manage.picked.delete(id);
}
function closeManageModal() {
  manage.renamed = null; manage.deleting = [];
  renderModal();
}
function renderList() {
  $('#crewList').innerHTML = rows.map(c => `<button class="crew-list-item" data-crew-id="${esc(c.id)}" aria-current="${c.id === selected && mode === 'chat'}"><span class="crew-stack">${c.members.slice(0,3).map(avatar).join('')}</span><span><b>${esc(c.name)}</b><small>${esc(statusName(c.status))} · ${c.members.length} 位成员</small></span></button>`).join('') || '<small>还没有协作对话</small>';
}
function empty() {
  $('#crewBody').innerHTML = '<div class="crew-empty"><h2>协作对话</h2><p>从设置中的预设或自建 Agent 里选择成员。</p><button class="crew-primary" data-new>＋ 新建协作对话</button><button class="crew-empty-link" data-manage>管理已有协作对话</button></div>';
}
async function enter() {
  const token = resetPage('list'); $('#crewBody').textContent = '正在读取协作对话…';
  try {
    const result = await api('/api/crews',{signal:controller.signal}); if (!current(token)) return;
    rows = result.crews; renderList();
    const id = rows.some(r=>r.id === selected) ? selected : rows[0]?.id;
    if (id) await openCrew(id); else empty();
  } catch (e) { if (current(token)) { notice(e.message); $('#crewBody').innerHTML = '<button data-refresh>重试读取对话</button>'; } }
}
// 成员与 API / 新建是从哪一页进来的：返回键与「取消」都回到那一页。
// 从群聊进就回群聊，从管理页进就回管理页，而不是一律落到群聊。
let setupReturn = 'list';
function edit(existing, from = 'list') {
  const token = resetPage('setup'); setupReturn = from; renderList(); if (!sidebarDesktop()) closeSidebar();
  disposeSetup = mountSetup($('#crewBody'), existing, {
    cancel: () => { if (setupReturn === 'manage') void openManage(); else void enter(); },
    save: async body => {
      const result = await api(existing ? pathFor(existing.id) : '/api/crews',{method:existing ? 'PATCH':'POST',body});
      if (!current(token)) return;
      rows = [result.crew,...rows.filter(r => r.id !== result.crew.id)]; await openCrew(result.crew.id);
    },
  });
}
async function openCrew(id) {
  const token = resetPage('chat'); selected = id; renderList(); $('#crewBody').textContent = '正在读取记录…';
  if (!sidebarDesktop()) closeSidebar();
  try {
    const result = await api(pathFor(id),{signal:controller.signal}); if (!current(token)) return;
    crew = result.crew; handoffMode = crew.rules.show_handoffs === false ? 'reply' : 'all';
    renderChat(); await poll(token);
  } catch (e) { if (current(token)) { notice(e.message); $('#crewBody').innerHTML = '<button data-refresh>重试读取对话</button>'; } }
}

// ── 管理页 ──────────────────────────────────────────────────────────────────
async function openManage() {
  const token = resetPage('manage');
  manage.multi = false; manage.picked = new Set(); manage.menu = '';
  if (!manage.current && rows.length) manage.current = rows[0].id;
  renderManage();
  if (!sidebarDesktop()) closeSidebar();
  await loadManage(token);
}
async function loadManage(token) {
  const seq = ++manage.q_token;
  try {
    const result = await api('/api/crews',{signal:controller.signal});
    if (!current(token) || seq !== manage.q_token) return;
    rows = Array.isArray(result.crews) ? result.crews : [];
    // 管理页自己持有一份列表：改名/归档/删除会就地改这份，重读只在这一处覆盖。
    manage.rows = rows;
    // 选中的组可能已经被别处删掉：退回第一条可见组，不留空白面板。
    if (manage.current && !rows.some(r => r.id === manage.current)) manage.current = '';
    if (!manage.current) manage.current = visibleCrews()[0]?.id || rows[0]?.id || '';
    renderList(); renderManage();
  } catch (e) {
    if (current(token) && seq === manage.q_token) { notice(`读取失败，将重试。${e.message}`); renderManage(); }
  }
}
// 编制摘要与排序都只用列表接口已有的字段，不再多开请求。
function crewLeaders(c) { return (c.members || []).filter(m => m.reports_to === 'user'); }
function crewChildrenOf(c, lead) {
  const first = crewLeaders(c)[0];
  return (c.members || []).filter(m => m.reports_to !== 'user'
    && (m.reports_to === lead.member_id || (!m.reports_to && lead === first)));
}
function crewModelCount(c) {
  const seen = new Set((c.members || []).map(m => `${m.provider_id || m.model_key}/${m.model_name}`));
  return seen.size;
}
function crewSummaryText(c) {
  const leads = crewLeaders(c), kids = (c.members || []).length - leads.length;
  const who = leads.length > 1 ? `${leads.length} 位组长` : `组长 ${leads[0]?.name || '—'}`;
  const models = `共 ${crewModelCount(c)} 个模型`;
  return kids ? `${who} · ${kids} 组员 · ${models}` : `${who} · ${models}`;
}
function crewWhen(t) {
  if (!t) return '';
  const date = new Date(t), now = Date.now();
  const diff = now - t;
  if (diff < 60000) return '刚刚';
  if (diff < 3600000) return `${Math.floor(diff / 60000)} 分钟前`;
  if (diff < 86400000 && date.toDateString() === new Date(now).toDateString()) {
    return date.toLocaleTimeString(undefined,{hour:'2-digit',minute:'2-digit'});
  }
  return date.toLocaleDateString(undefined,{month:'2-digit',day:'2-digit'});
}
// 护栏只是镜像：真正的判定在服务端，按钮禁用与文案对不上时以 409 为准。
function whyNotArchive(c) {
  if (c.archived) return '';
  if (c.status === 'waiting_approval' || c.status === 'waiting_user') return '先处理待确认项';
  if (MANAGE_BUSY.includes(c.status)) return '还有成员在跑，等这一轮收尾';
  return '';
}
function whyNotDelete(c) {
  if (c.status === 'waiting_approval' || c.status === 'waiting_user') return '先处理待确认项';
  if (MANAGE_BUSY.includes(c.status) || c.status === 'queued') return '还有成员在跑，等这一轮收尾';
  return '';
}
function inManageFilter(c) {
  if (manage.filter === 'archived') return !!c.archived;
  if (c.archived) return false;
  if (manage.filter === 'active') return true;
  if (manage.filter === 'running') return MANAGE_BUSY.includes(c.status);
  if (manage.filter === 'waiting') return MANAGE_WAITING.includes(c.status);
  if (manage.filter === 'paused') return c.status === 'paused';
  if (manage.filter === 'failed') return c.status === 'failed' || c.status === 'interrupted';
  return true;
}
function inManageSearch(c) {
  const q = manage.q.trim().toLowerCase();
  if (!q) return true;
  const hay = [c.name, ...(c.members || []).map(m => `${m.name} ${m.provider_name || ''} ${m.model_name || ''}`)]
    .join(' ').toLowerCase();
  return hay.includes(q);
}
function manageSorter(a, b) {
  if (manage.sort === 'name') return String(a.name).localeCompare(String(b.name), 'zh-Hans-CN');
  if (manage.sort === 'size') return (b.members || []).length - (a.members || []).length || (b.updated_at || 0) - (a.updated_at || 0);
  return (b.updated_at || 0) - (a.updated_at || 0);
}
function visibleCrews() {
  return manage.rows.filter(c => c && inManageFilter(c) && inManageSearch(c)).sort(manageSorter);
}
function managePickAll() {
  const shown = visibleCrews();
  if (!shown.length) return 'none';
  const picked = shown.filter(c => manage.picked.has(c.id)).length;
  return picked === 0 ? 'none' : picked === shown.length ? 'all' : 'some';
}
const CHECK_ICON = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8.4 6.6 11.5 12.5 5"></path></svg>';
function manageStatusPill(c) {
  const key = c.archived ? 'archived' : c.status;
  return `<span class="crew-status crew-manage-pill" data-state="${esc(statusState(key))}">${esc(statusName(key))}</span>`;
}
function statusState(key) {
  if (key === 'running' || key === 'queued' || key === 'active') return 'running';
  if (key === 'waiting_approval' || key === 'waiting_user') return 'approval';
  if (key === 'failed' || key === 'interrupted') return 'failed';
  if (key === 'paused') return 'paused';
  return 'idle';
}
function manageRow(c) {
  const picked = manage.picked.has(c.id), menu = manage.menu === c.id;
  const noArchive = whyNotArchive(c), noDelete = whyNotDelete(c);
  const lead = manage.multi
    ? `<button type="button" class="crew-check" role="checkbox" aria-checked="${picked}" data-manage-pick="${esc(c.id)}" aria-label="选择 ${esc(c.name)}">${CHECK_ICON}</button>`
    : '';
  const more = manage.multi ? '' : `<button type="button" class="crew-row-more" data-manage-menu="${esc(c.id)}" aria-haspopup="menu" aria-expanded="${menu}" aria-label="${esc(c.name)} 的更多操作">⋯</button>`;
  const menuMarkup = menu ? `<div class="crew-row-menu" role="menu">`
    + `<button type="button" role="menuitem" data-manage-rename="${esc(c.id)}">改名</button>`
    + `<button type="button" role="menuitem" data-manage-archive="${esc(c.id)}"${noArchive ? ` disabled title="${esc(noArchive)}"` : ''}>${c.archived ? '取消归档' : '归档'}</button>`
    + `<button type="button" role="menuitem" class="crew-danger" data-manage-delete="${esc(c.id)}"${noDelete ? ` disabled title="${esc(noDelete)}"` : ''}>删除</button>`
    + (noDelete ? `<small>${esc(noDelete)}</small>` : noArchive ? `<small>${esc(noArchive)}</small>` : '')
    + `</div>` : '';
  return `<div class="crew-manage-row${c.archived ? ' is-archived' : ''}" data-manage-row="${esc(c.id)}" aria-current="${c.id === manage.current}">`
    + lead
    + `<div class="crew-manage-main"><div class="crew-manage-title"><b>${esc(c.name)}</b>${manageStatusPill(c)}${c.archived ? '<span class="crew-manage-tag">已归档</span>' : ''}<span class="crew-manage-ver">v${esc(c.revision)}</span></div>`
    + `<div class="crew-manage-meta"><span class="crew-stack">${(c.members || []).slice(0,3).map(avatar).join('')}</span><span>${esc(crewSummaryText(c))}</span></div></div>`
    + `<time>${esc(crewWhen(c.updated_at))}</time>${more}${menuMarkup}</div>`;
}
function managePerson(m, role) {
  return `<div class="crew-manage-person">${avatar(m)}<div class="crew-manage-person-main">`
    + `<div class="crew-manage-person-name"><b>${esc(m.name)}</b><small>${esc(role)}</small></div>`
    + `<div class="crew-manage-route">${esc(routeName(m))}</div>`
    + `<div class="crew-manage-tags"><span class="crew-manage-mini${m.permission_mode === 'full' ? ' is-full' : ''}">权限 ${esc(PERM_LABELS[m.permission_mode] || m.permission_mode)}</span>`
    + `<span class="crew-manage-mini">思考 ${esc(EFFORT_LABELS[m.reasoning_effort] || m.reasoning_effort)}</span></div></div></div>`;
}
function manageRoster(c) {
  if (!c) return '<div class="crew-manage-empty">点左边任意一组，看它的成员编制。</div>';
  let html = `<div class="crew-manage-roster-head"><b>${esc(c.name)}</b>${manageStatusPill(c)}<span class="crew-manage-ver">v${esc(c.revision)}</span></div>`;
  html += `<section><h5>成员编制（${(c.members || []).length} 位）</h5><div class="crew-manage-org"><span class="crew-manage-you">你</span><div class="crew-manage-leads">`;
  for (const lead of crewLeaders(c)) {
    html += managePerson(lead, '组长');
    const kids = crewChildrenOf(c, lead);
    if (kids.length) html += `<div class="crew-manage-kids">${kids.map(m => managePerson(m, '组员')).join('')}</div>`;
  }
  html += '</div></div></section>';
  html += `<section><h5>对话规则</h5><ul class="crew-manage-rules">`
    + MANAGE_RULES.map(([key,label]) => `<li class="${c.rules?.[key] === false ? 'off' : ''}"><i aria-hidden="true"></i>${esc(label)}</li>`).join('')
    + '</ul></section>';
  html += `<div class="crew-manage-roster-foot"><button type="button" class="crew-primary" data-manage-open="${esc(c.id)}">打开对话</button>`
    + `<button type="button" class="crew-btn" data-manage-edit="${esc(c.id)}">成员与 API</button></div>`;
  return html;
}
function managePickedCrews() {
  const ids = new Set(manage.picked);
  return manage.rows.filter(c => ids.has(c.id));
}
function manageBatchLabel() {
  const picked = managePickedCrews();
  if (!picked.length) return '归档';
  return picked.every(c => c.archived) ? '取消归档' : '归档';
}
function manageBatchBar() {
  if (!manage.multi) return '';
  const picked = manage.picked.size;
  const state = managePickAll();
  const progress = manage.batch ? `<small role="status">${esc(manage.batch.text)}</small>` : '';
  return `<div class="crew-manage-batch" role="group" aria-label="批量操作">`
    + `<button type="button" class="crew-check" role="checkbox" aria-checked="${state === 'all'}" data-manage-all aria-label="全选">${CHECK_ICON}</button>`
    + `<span>已选 ${picked} 个</span><span class="crew-manage-gap"></span>${progress}`
    + `<button type="button" class="crew-btn" data-manage-batch-archive${picked ? '' : ' disabled'}>${esc(manageBatchLabel())}</button>`
    + `<button type="button" class="crew-danger-button" data-manage-batch-delete${picked ? '' : ' disabled'}>删除</button>`
    + `<button type="button" class="crew-btn crew-btn-ghost" data-manage-exit>退出多选</button></div>`;
}
// 列表主体：窄档把编制挂在被点开的那一行下面，不再渲染右栏（§4.8）。
// 搜索框就地重绘列表时也走这里，展开态不会因为一次输入而丢掉。
function manageListMarkup(shown, narrow) {
  if (!shown.length) return '<div class="crew-manage-empty">没有匹配的协作对话 <button type="button" data-manage-clear>清空筛选</button></div>';
  return shown.map(c => manageRow(c) + (narrow && manage.expanded === c.id
    ? `<div class="crew-manage-inline">${manageRoster(manage.rows.find(r => r.id === c.id))}</div>` : '')).join('');
}
// 搜索框每次按键只换列表，不重建外壳（否则输入框失焦、光标跳走）。
// 但这样 DOM 就和缓存的 shell 对不上了：之后「清空筛选」算出的 shell 恰好与缓存相同，
// 于是整页不重绘，列表停在上一次的空状态。局部更新后必须让整体缓存失效。
function patchManageList() {
  const host = $('#crewBody');
  if (!host) return;
  const list = host.querySelector?.('#crewManageList');
  if (list) list.innerHTML = manageListMarkup(visibleCrews(), manageNarrowed);
  const count = host.querySelector?.('.crew-manage-count');
  if (count) count.textContent = `${visibleCrews().length} / ${manage.rows.length} 组`;
  host.dataset.manageMarkup = '';
}
function renderManage() {
  const host = $('#crewBody');
  if (!host) return;
  // 侧栏「管理」按钮跟着当前页面走：在管理页时是按下态，否则普通态。
  const rail = $('#crewManage');
  if (rail) { rail.setAttribute('aria-pressed', String(mode === 'manage')); }
  const shown = visibleCrews();
  const narrow = manageNarrow();
  manageNarrowed = narrow;
  const shell = `<div class="crew-manage${narrow ? ' is-narrow' : ''}" data-manage-narrow="${narrow}">`
    + `<header class="crew-manage-top"><button type="button" class="crew-manage-back" data-manage-back aria-label="返回">‹</button>`
    + `<h2>协作对话管理</h2><span class="crew-manage-count">${shown.length} / ${manage.rows.length} 组</span><span class="crew-manage-gap"></span>`
    + `<button type="button" class="crew-primary" data-new>＋ 新建协作对话</button></header>`
    + `<div class="crew-manage-tools"><label class="crew-manage-search"><input type="search" id="crewManageQuery" placeholder="搜索组名、成员或模型" aria-label="搜索协作对话" value="${esc(manage.q)}"></label>`
    + `<div class="crew-manage-segs" role="group" aria-label="筛选">${MANAGE_FILTERS.map(([key,label]) => `<button type="button" class="crew-manage-seg" data-manage-filter="${key}" aria-pressed="${manage.filter === key}">${esc(label)}</button>`).join('')}</div>`
    + `<select id="crewManageSort" aria-label="排序">${MANAGE_SORTS.map(([key,label]) => `<option value="${key}"${manage.sort === key ? ' selected' : ''}>${esc(label)}</option>`).join('')}</select>`
    + `<button type="button" class="crew-btn" data-manage-multi aria-pressed="${manage.multi}">${manage.multi ? '退出多选' : '多选'}</button></div>`
    + manageBatchBar()
    + `<div class="crew-manage-body"><div class="crew-manage-list" id="crewManageList">${manageListMarkup(shown, narrow)}</div>`
    + `<aside class="crew-manage-roster" id="crewManageRoster"${narrow ? ' hidden' : ''}>${manageRoster(manage.rows.find(c => c.id === manage.current))}</aside></div></div>`;
  // 缓存键挂在 #crewBody 上，而每次进入页面都会 replaceChildren 清空内容；
  // 只比对 shell 字符串会让第二次进入以为「已经渲染过」，结果白屏。
  // 内容已被清掉时缓存失效，必须重画。
  const stale = !host.childElementCount;
  if (stale || host.dataset.manageMarkup !== shell) {
    host.innerHTML = shell;
    host.dataset.manageMarkup = shell;
  }
  renderModal();
}
// 手机单列时编制就地展开，不再渲染右栏（§4.8）。
function renderModal() {
  const host = $('#crewBody');
  if (!host) return;
  let modal = host.querySelector?.('#crewManageModal');
  const wantRename = manage.renamed, wantDelete = manage.deleting.length > 0;
  if (!wantRename && !wantDelete) {
    if (modal) { modal.hidden = true; modal.innerHTML = ''; }
    return;
  }
  // 待删清单以 manage.deleting 为准：单条删除只写 deleting、不写 picked，
  // 看 picked 会得到空列表 → 弹层只有遮罩没有按钮，整页被挡住。
  const targets = manage.deleting.map(id => manage.rows.find(c => c.id === id)).filter(Boolean);
  const markup = wantRename ? renameModal(manage.renamed) : deleteModal(targets);
  // 空弹层会变成一层挡住整页的遮罩：没有内容就当没有弹层，直接收起。
  if (!markup) {
    if (modal) { modal.hidden = true; modal.innerHTML = ''; }
    return;
  }
  if (modal && modal.dataset.markup === markup) return;
  const dialog = `<div class="crew-manage-modal" id="crewManageModal" role="dialog" aria-modal="true" aria-label="${wantRename ? '改名' : '删除协作对话'}">${markup}</div>`;
  if (modal) { modal.outerHTML = dialog; }
  else host.insertAdjacentHTML('beforeend', dialog);
}
function renameModal(crew) {
  if (!crew) return '';
  return `<div class="crew-manage-modal-card"><header><h3>改名</h3><button type="button" data-manage-modal-close aria-label="关闭">×</button></header>`
    + `<label class="crew-manage-field"><span>对话名称</span><input type="text" id="crewManageName" value="${esc(crew.name)}" maxlength="160" aria-label="对话名称"></label>`
    + `<p class="crew-manage-error" id="crewManageNameError" role="alert" hidden></p>`
    + `<footer><button type="button" class="crew-btn" data-manage-modal-close>取消</button><button type="button" class="crew-primary" data-manage-rename-save="${esc(crew.id)}">保存</button></footer></div>`;
}
// ── 管理页动作：改名 / 归档 / 删除 / 批量 ─────────────────────────────────────
// 每次提交都带 epoch 与 request_id：离开页面后的迟到回包不写回，同一请求重试复用同一 ID。
function manageRequestId() {
  return globalThis.crypto?.randomUUID?.() || `manage-${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
}
async function manageRename(id, name, button) {
  const token = epoch;
  const crew = manage.rows.find(c => c.id === id);
  if (!crew || !current(token)) return;
  const error = $('#crewManageNameError');
  const showError = text => { if (error) { error.textContent = text; error.hidden = !text; } };
  const value = String(name || '').trim();
  if (!value) return showError('名称不能为空');
  if (value.length > 160) return showError('名称最多 160 个字符');
  if (value === crew.name) { manage.renamed = null; renderModal(); return; }
  if (button) button.disabled = true;
  try {
    const result = await api(`${pathFor(id)}/name`,{method:'PATCH',
      body:{name:value,expected_revision:crew.revision,request_id:manageRequestId()}});
    if (!current(token)) return;
    manage.rows = manage.rows.map(c => c.id === id ? {...c, ...result.crew} : c);
    manage.renamed = null;
    notice('名称已更新');
    renderList(); renderManage();
  } catch (e) {
    if (!current(token)) return;
    // 版本冲突：刷新一次列表，保留输入让用户决定，不重复提交旧 revision。
    if (/版本/.test(e.message)) await loadManage(token);
    if (button) button.disabled = false;
    showError(e.message);
  }
}
async function manageArchive(id, archived, button) {
  const token = epoch;
  if (!current(token)) return;
  if (button) button.disabled = true;
  try {
    const result = await api(`${pathFor(id)}/archive`,{method:'POST',
      body:{archived,request_id:manageRequestId()}});
    if (!current(token)) return;
    manage.rows = manage.rows.map(c => c.id === id ? {...c, ...result.crew} : c);
    manage.menu = '';
    notice(archived ? '已归档，可在「已归档」里找' : '已取消归档');
    renderList(); renderManage();
  } catch (e) {
    if (!current(token)) return;
    if (button) button.disabled = false;
    notice(e.message);
    renderManage();
  }
}
async function manageDelete(ids) {
  const token = epoch;
  if (!ids.length || !current(token)) return;
  const error = $('#crewManageDeleteError');
  manage.deleting = [...ids];
  renderManage();
  manage.batch = {text:`正在删除 0/${ids.length}`,done:0};
  renderManage();
  let failed = [];
  for (let index = 0; index < ids.length; index += 1) {
    if (!current(token)) return;
    const id = ids[index];
    try {
      await api(pathFor(id),{method:'DELETE'});
      manage.rows = manage.rows.filter(c => c.id !== id);
      manage.picked.delete(id);
      if (manage.current === id) manage.current = '';
    } catch (e) {
      if (!current(token)) return;
      failed.push({id, error:e.message});
    }
    manage.batch = {text:`正在删除 ${index + 1}/${ids.length}`,done:index + 1};
    renderManage();
  }
  if (!current(token)) return;
  manage.deleting = []; manage.batch = null;
  if (failed.length) {
    // 某一条失败就如实说出是哪一条、为什么，不整批吞掉。
    manage.renamed = null;
    notice(`有 ${failed.length} 组没删掉：${failed[0].error}`);
    if (error) { error.textContent = failed.map(f => `${f.id.slice(0,8)}：${f.error}`).join('；'); error.hidden = false; }
    renderList(); renderManage(); renderModal();
    return;
  }
  if (!manage.current) manage.current = visibleCrews()[0]?.id || '';
  notice(`已删除 ${ids.length} 组协作对话`);
  renderList(); renderManage();
}
async function manageBatch(action) {
  const token = epoch;
  const picked = managePickedCrews();
  if (!picked.length || !current(token)) return;
  if (action === 'delete') { manage.deleting = picked.map(c => c.id); renderModal(); return; }
  const archive = action === 'archive';
  manage.batch = {text:`正在${archive ? '归档' : '取消归档'} 0/${picked.length}`,done:0};
  renderManage();
  const result = await api('/api/crews/batch',{method:'POST',
    body:{action:archive ? 'archive' : 'unarchive',ids:picked.map(c => c.id)}}).catch(e => ({error:e.message}));
  if (!current(token)) return;
  manage.batch = null;
  if (result?.error) { notice(result.error); renderManage(); return; }
  const changed = new Set(result.succeeded || []);
  manage.rows = manage.rows.map(c => changed.has(c.id)
    ? {...c, archived:archive} : c);
  manage.picked = new Set((result.failed || []).map(f => f.id));
  if (result.failed?.length) {
    notice(`${changed.size} 组已${archive ? '归档' : '取消归档'}，${result.failed.length} 组没动：${result.failed[0].error}`);
  } else {
    notice(`${changed.size} 组已${archive ? '归档' : '取消归档'}`);
  }
  renderList(); renderManage();
}
function deleteModal(crews) {
  if (!crews?.length) return '';
  const rows = crews.map(c => `<li><span>${esc(c.name)}</span><small>${esc(whyNotDelete(c) || '可以删除')}</small></li>`).join('');
  const blocked = crews.filter(c => !!whyNotDelete(c)).length;
  return `<div class="crew-manage-modal-card"><header><h3>删除 ${crews.length} 组协作对话</h3><button type="button" data-manage-modal-close aria-label="关闭">×</button></header>`
    + `<p class="crew-manage-lead">会一起清掉这些组的群聊记录、成员会话、产物目录和上传文件，<b>不可恢复</b>。</p>`
    + `<ul class="crew-manage-dellist">${rows}</ul>`
    + (blocked ? `<p class="crew-manage-note">${blocked} 组还在跑或等你确认，确定后会被服务端拒绝；先处理它们再删。</p>` : '')
    + `<p class="crew-manage-error" id="crewManageDeleteError" role="alert" hidden></p>`
    + `<footer><button type="button" class="crew-btn" data-manage-modal-close>取消</button><button type="button" class="crew-danger-button" data-manage-delete-save>删除</button></footer></div>`;
}
async function poll(token) {
  if (!current(token)) return;
  if (pollingEpoch === token) { refreshPending = true; return; }
  pollingEpoch = token;
  refreshPending = false;
  clearTimeout(timer);
  let delay = 4000;
  try {
    let more = document.visibilityState !== 'hidden';
    while (more) {
      const after = messages.at(-1)?.seq || 0;
      const version = controlVersion;
      const delta = nativeCursor === null ? '' : `&native_after=${encodeURIComponent(nativeCursor)}`;
      const page = await api(`${pathFor(selected)}/messages?after=${after}&limit=100${delta}`,{signal:controller.signal});
      if (!current(token)) return;
      markLink('ok');
      if (version !== controlVersion) { refreshPending = true; break; }
      if (page.artifacts) {
        // Preserve already displayed rows when a late result pushes one off the first page.
        const fresh = page.artifacts.items;
        if (olderArtifacts.length) olderArtifacts = mergeArtifacts(latestArtifacts,olderArtifacts);
        latestArtifacts = fresh;
        if (!olderArtifacts.length) hasOlderArtifacts = page.artifacts.more;
        renderArtifacts();
      }
      const cardsChanged = syncApprovals(page.approvals,{ prune: true });
      if (page.runtime) {
        applyRuntime(page.runtime, page.runtime.runtime_cursor);
        delay = pollDelay(page.runtime);
      }
      const next = page.messages.filter(m => m.crew_id === selected && m.seq > after);
      if (next.length) messages.push(...next);
      // 群聊里出现这位成员的正文/交接，占位卡原地让位给真正的卡片。
      deliverGhosts(next);
      const previousCursor = nativeCursor;
      nativeCursor = page.native_cursor ?? nativeCursor;
      const updated = applyNativeUpdates(page.native_updates);
      if (cardsChanged || next.length || updated) renderStream();
      more = (page.has_more && next.length > 0) || (page.native_has_more && nativeCursor !== previousCursor);
    }
    await pollRuntime(token);
    if (current(token) && document.visibilityState !== 'hidden' && memberView?.history) void loadMember(memberView);
    if (current(token)) notice('');
  } catch (e) {
    if (current(token)) { markLink('lost'); notice(`消息读取失败，将重试。${e.message}`); }
  }
  finally {
    if (pollingEpoch === token) pollingEpoch = null;
    if (current(token)) timer = setTimeout(() => void poll(token),refreshPending ? 0 : delay);
  }
}
// 运行投影单独一条游标：没有新聊天正文时任务状态也要动。
// 消息响应里已经带了 runtime 就不再多开一次请求；只有服务端没给时才单独取。
async function pollRuntime(token) {
  if (!current(token) || runState) return;
  try {
    const result = await api(`${pathFor(selected)}/runtime`,{signal:controller.signal});
    if (!current(token) || !result?.runtime) return;
    markLink('ok');
    applyRuntime(result.runtime, result.runtime.runtime_cursor);
  } catch (e) {
    if (current(token)) markLink('lost');
  }
}
function applyRuntime(runtime, cursor) {
  // 只有服务端给了非空游标才算一条独立变化；旧响应没有这个字段时不额外重绘。
  const known = typeof cursor === 'string' && cursor !== '';
  const changed = known && cursor !== runtimeCursor;
  if (known) runtimeCursor = cursor;
  showRuntime(runtime);
  // 游标变了但聊天正文没变：任务卡/汇总卡靠自己的行签名重绘，不依赖新消息。
  if (changed && !memberId) renderStream();
}
function pollDelay(runtime) {
  // 有活动任务或游标在动就快一点；全部空闲再退回慢档。
  if (runtime?.paused) return 4000;
  if (runtimeCursor && runtime?.active_tasks?.length) return 900;
  if (runtime?.queued_count) return 900;
  return 4000;
}
function markLink(state) {
  lastSync = Date.now();
  linkState = state;
  const badge = $('#crewLinkState');
  if (!badge) { renderMenu(); return; }
  badge.hidden = state === 'ok';
  badge.textContent = state === 'lost' ? '连接中断 · 显示最后同步状态' : '';
  badge.dataset.state = state;
  if (state === 'ok') $('#crewRunStatus')?.removeAttribute?.('data-stale');
  renderMenu();
}
// Job writeback has a separate cursor: the group message sequence stays unchanged.
function applyNativeUpdates(updates) {
  if (!updates?.length) return false;
  const rowsById = new Map(messages.map(m => [m.id,m]));
  let changed = false;
  for (const {message_id,native_message} of updates) {
    const msg = rowsById.get(message_id);
    if (!msg || !native_message) continue;
    msg.native_message = native_message;
    msg.nativeVersion = (msg.nativeVersion || 0) + 1;
    changed = true;
  }
  return changed;
}
function syncApprovals(list, { prune = false } = {}) {
  if (!Array.isArray(list)) return false;
  let changed = false;
  const seen = new Set();
  for (const card of list) {
    if (!card?.id || (card.crew_id && card.crew_id !== selected)) continue;
    seen.add(card.id);
    if (!approvalsSince.has(card.id)) approvalsSince.set(card.id,Date.now());
    if (JSON.stringify(approvals.get(card.id)) !== JSON.stringify(card)) {
      approvals.set(card.id,card); changed = true;
    }
  }
  // 只有「整组审批清单」才能判断谁不在了；单张回执（决定后）不能把别的卡一起删掉。
  if (prune) for (const id of approvals.keys()) if (!seen.has(id)) { approvals.delete(id); changed = true; }
  if (changed) renderApprovalBar();
  return changed;
}
function pendingApprovals() {
  return [...approvals.values()].filter(card => card?.status === 'pending' && Array.isArray(card.choices) && card.choices.length);
}
function renderApprovalBar() {
  const bar = $('#crewApprovalBar');
  if (!bar) return;
  const pending = pendingApprovals();
  bar.hidden = pending.length === 0;
  if (!pending.length) { bar.innerHTML = ''; return; }
  const markup = `<button type="button" class="crew-approval-bar-btn" data-approval-focus="${esc(pending[0].id)}">⚠ ${pending.length} 项工具操作等你确认<span>查看</span></button>`;
  if (bar.dataset.markup !== markup) { bar.innerHTML = markup; bar.dataset.markup = markup; }
}
function focusApproval(id) {
  const log = $('#crewLog');
  if (!log) return;
  for (const row of log.children) {
    const target = row.querySelector?.(`[data-approval="${id}"]`) || row.querySelector?.('.crew-approval');
    if (!target) continue;
    row.scrollIntoView?.({block:'center',behavior:'smooth'});
    target.focus?.({preventScroll:true});
    return;
  }
}
// 审批详情是「一句话 + 若干 键：值」的原文：一句话当结论，其余按表格排，指纹之类不再折成三行。
function approvalDetail(text) {
  const lines = String(text || '').split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  const lead = [], rows = [];
  for (const line of lines) {
    const match = /^([^：:]{1,14})[：:]\s*(.+)$/u.exec(line);
    if (match) rows.push([match[1],match[2]]); else lead.push(line);
  }
  const leadHtml = lead.length ? `<p class="crew-approval-lead">${lead.map(esc).join('<br>')}</p>` : '';
  const rowsHtml = rows.length ? `<dl class="crew-approval-kv">${rows.map(([key,value]) => `<div><dt>${esc(key)}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>` : '';
  return leadHtml + rowsHtml;
}
function approvalHint(card) {
  const member = crew?.members?.find(m => m.member_id === card.member_id);
  const who = member?.name || '成员';
  const strict = crew?.rules?.ask_before_execute !== false && member?.permission_mode !== 'full';
  return strict
    ? `${who}要调用工具。按你设的规则（「执行前先问我」开着，且成员权限不是「完全」），得你点头才执行。`
    : `${who}要调用工具，确认后才会执行。`;
}
function waitText(card) {
  const since = approvalsSince.get(card.id);
  return since ? `已等 ${elapsed(since)}` : '';
}
function approvalCard(card) {
  const key = `approval:${selected}:${card.id}`;
  const choices = Array.isArray(card.choices) ? card.choices : [];
  const buttons = choices.filter(k => Object.hasOwn(approvalLabels,k)).map(k => {
    const disabled = decisionsInFlight.get(key)?.busy || (runState?.paused && k !== 'reject');
    const danger = k === 'reject' ? ' crew-danger' : '';
    return `<button type="button" class="${danger.trim()}" data-approval="${esc(card.id)}" data-choice="${esc(k)}"${disabled ? ' disabled' : ''}>${approvalLabels[k]}</button>`;
  }).join('');
  const decision = card.choice === 'auto' ? '按工具权限允许' : approvalLabels[card.choice];
  const receipt = decision ? `<small class="crew-approval-receipt">${esc(decision)} ${esc(time(card.decided_at))}</small>` : '';
  const pending = card.status === 'pending' && choices.length > 0;
  const state = approvalStates[card.status] || card.status;
  const wait = pending ? waitText(card) : '';
  return `<section class="crew-approval" data-status="${esc(card.status || 'pending')}" aria-label="工具确认"><strong>${pending ? '⚠ 需要你确认 · ' : ''}${esc(card.summary || '执行前确认')}</strong>${pending ? `<p class="crew-approval-hint">${esc(approvalHint(card))}</p>` : ''}${approvalDetail(card.detail)}${receipt}<small class="crew-approval-state">${esc(state)}${wait ? `<span class="crew-approval-wait" data-approval-wait="${esc(card.id)}">${esc(wait)}</span>` : ''}</small>${buttons ? `<div class="crew-approval-choices">${buttons}</div>` : ''}</section>`;
}
function messageApproval(m) {
  const saved = m.metadata?.approval;
  const cardId = saved?.id || m.metadata?.approval_id;
  if (cardId) return approvals.get(cardId) || (saved?.id ? saved : null);
  if (m.kind === 'approval' || m.kind === 'tool_proposal') {
    for (const card of approvals.values()) if (card.card_message_id === m.id) return card;
  }
  return null;
}
async function control(action, card, choice) {
  const token = epoch, id = selected;
  if (!runState || !current(token)) return;
  if (card && (!card.choices?.includes(choice) || (runState.paused && choice !== 'reject'))) return;
  const key = card ? `approval:${id}:${card.id}` : `pause:${id}`;
  let op = decisionsInFlight.get(key);
  if (op?.busy) return;
  const intent = card ? choice : action;
  if (op?.intent !== intent) op = {intent,request_id:requestId()};
  op.busy = true; decisionsInFlight.set(key,op);
  controlVersion++;
  refreshControls(); renderStream();
  try {
    const suffix = card ? `confirmations/${encodeURIComponent(card.id)}` : action;
    const body = {request_id:op.request_id};
    if (card) Object.assign(body,{source_message_id:card.source_message_id,choice});
    const result = await api(`${pathFor(id)}/${suffix}`,{method:'POST',body});
    decisionsInFlight.delete(key);
    if (!current(token)) return;
    controlVersion++;
    if (result.approval) syncApprovals([result.approval]);
    if (result.runtime) showRuntime(result.runtime);
  } catch (e) {
    if (current(token)) { draft().error = e.message; renderComposer(); }
  } finally {
    op.busy = false;
    if (current(token)) { refreshControls(); renderStream(); void poll(token); }
  }
}
function refreshControls() {
  const paused = !!runState?.paused, busy = !!decisionsInFlight.get(`pause:${selected}`)?.busy;
  const btn = $('#crewPause');
  if (btn) {
    btn.disabled = !runState || busy;
    btn.textContent = paused ? '继续' : '暂停';
    btn.title = paused ? '继续当前协作' : '暂停后，已提交的操作可以收尾';
  }
  for (const item of document.querySelectorAll?.('[data-run-control]') || []) {
    item.disabled = !runState || busy;
    if (item.id === 'crewPause') continue;
    item.textContent = paused ? '继续当前协作' : '暂停';
  }
}
// ── 占位卡：谁在回复、回复了多久 ─────────────────────────────────────────────
function activeIds() {
  return Array.isArray(runState?.active_member_ids) ? runState.active_member_ids : [];
}
function memberById(id) {
  return crew?.members?.find(m => m.member_id === id) || null;
}
function memberName(id) {
  if (id === 'user') return '你';
  return memberById(id)?.name || id;
}
function pendingApprovalFor(id) {
  for (const card of pendingApprovals()) if (card.member_id === id) return card;
  return null;
}
// 「这位成员此刻真的在回复」的**唯一判据**：圆点、胶囊、成员面板、任务卡状态脚全用它。
//
// 为什么只认 active_member_ids：它是后端按「已经真正接棒、正在跑」的成员段算出来的；
// 任务投影里的 `running` 只是该段的当前状态，排在后面的成员还没接手。把它也算成
// 「回复中」，界面就会只亮一盏绿灯、却写着「N 位成员回复中」、汇总卡写着「N 项在做」。
// 真并发下这里仍只有一个判据，只是名单可以同时有多个成员——同一 root 同一时刻仍只有一位。
function memberReplying(memberId) {
  return activeIds().includes(memberId);
}
// 本轮失败的成员：取任务投影里 status=failed 的那些段（按成员，不看根级全局状态）。
// 并发时 A 失败、B 还在跑，根级 status 是 running，只看它会漏掉 A 的失败红卡。
function failedMembers() {
  const ids = [];
  for (const summary of Array.isArray(runState?.root_summaries) ? runState.root_summaries : []) {
    for (const task of Array.isArray(summary?.tasks) ? summary.tasks : []) {
      if (task?.status === 'failed' && task.member_id) ids.push(task.member_id);
    }
  }
  return ids;
}
function memberState(m) {
  if (pendingApprovalFor(m.member_id)) return 'approval';
  const ghost = ghosts.get(m.member_id);
  if (ghost?.failedUntil && ghost.failedUntil > Date.now()) return 'failed';
  if (memberReplying(m.member_id)) return 'running';
  return 'idle';
}
function elapsed(start) {
  const seconds = Math.max(1, Math.floor((Date.now() - start) / 1000));
  if (seconds < 60) return `${seconds} 秒`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return seconds % 60 ? `${minutes} 分 ${seconds % 60} 秒` : `${minutes} 分`;
  return `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分`;
}
function stepText(id) {
  const step = (Array.isArray(runState?.active_steps) ? runState.active_steps : []).find(item => item?.member_id === id);
  return step?.step === 'model' ? '正在调用模型' : '正在回复…';
}
// 任务卡状态脚依赖「谁在跑 / 谁等你确认 / 谁失败了」，这些都不进消息，所以单独算一份签名，
// 轮询里只要它变了就重绘一次消息流——否则卡片会永远停在首次渲染时的那句话。
function liveSignature() {
  const active = Array.isArray(runState?.active_member_ids) ? runState.active_member_ids : [];
  const waiting = [...approvals.values()].filter(card => card?.status === 'pending').map(card => card.member_id || '').sort();
  const failed = [...ghosts].filter(([,ghost]) => ghost.failedUntil).map(([id]) => id).sort();
  const delivered = messages.filter(item => item.metadata?.action === 'deliver').map(item => (item.seq || 0) + ':' + (item.sender_id || '')).sort();
  // 任务状态与结果版本服务端单独给（runtime_cursor），不靠新消息也能让卡片改口。
  const tasks = [...activeTasks()].map(t => [t.task_key, t.status, t.waiting_on]).sort();
  return JSON.stringify([active, runState?.status || '', waiting, failed, delivered, tasks, runtimeCursor || '']);
}
function syncGhosts(previous, next) {
  const now = Date.now();
  const ids = Array.isArray(next?.active_member_ids) ? next.active_member_ids : [];
  const before = Array.isArray(previous?.active_member_ids) ? previous.active_member_ids : [];
  const failed = failedMembers();
  for (const id of ids) {
    const ghost = ghosts.get(id);
    if (ghost?.failedUntil) ghosts.delete(id);
    if (!ghosts.has(id)) ghosts.set(id,{since:now});
  }
  for (const [id,ghost] of ghosts) {
    if (ids.includes(id)) continue;
    if (ghost.failedUntil) { if (ghost.failedUntil <= now) ghosts.delete(id); continue; }
    // 成员这一轮失败且没写出可见回复：留住红卡，等后端那条 system（带 member_id）替换它；
    // 那条一直不来就在 GHOST_FAILED_HOLD_MS 后自己收掉，不能永远挂着一张红卡。
    // 判据必须按成员：并发时 A 失败、B 还在跑，根级状态仍是 running。
    if (!ghost.hidden && before.includes(id) && failed.includes(id)) {
      ghosts.set(id,{since:ghost.since,failedUntil:now + ghostFailedHoldMs});
      continue;
    }
    ghosts.delete(id);
  }
  if (ghosts.size || pendingApprovals().length) startUiClock();
}
function deliverGhosts(next) {
  for (const message of next) {
    // 后端失败时写的那条 system（metadata.member_id = 出错成员）到了，就换成正式的失败提示；
    // 别人本轮的正常记录不算数，不能顺手把所有红卡都清掉。
    if (message.kind === 'system' && message.metadata?.member_id) { ghosts.delete(message.metadata.member_id); continue; }
    const ghost = ghosts.get(message.sender_id);
    if (ghost && !ghost.failedUntil && (message.kind === 'assistant' || message.kind === 'handoff' || message.kind === 'review')) ghost.hidden = true;
  }
}
function visibleGhosts() {
  const now = Date.now(), list = [];
  for (const [id,ghost] of ghosts) {
    if (ghost.hidden || (ghost.failedUntil && ghost.failedUntil <= now) || !memberById(id)) continue;
    list.push([id,ghost]);
  }
  return list;
}
function ghostMarkup(id, ghost) {
  const member = memberById(id), failed = !!ghost.failedUntil;
  return `<article class="crew-ghost${failed ? ' crew-ghost-failed' : ''}">${avatar(member)}<button type="button" class="crew-ghost-card" data-filter="${esc(id)}" aria-label="打开 ${esc(member.name)} 的对话">`
    + `<span class="crew-ghost-lead">${failed ? '' : '<span class="crew-ghost-dots" aria-hidden="true"><i></i><i></i><i></i></span>'}<b>${esc(member.name)}</b><span class="crew-ghost-step">${failed ? '本轮失败' : esc(stepText(id))}</span></span>`
    + `<span class="crew-ghost-el" data-ghost-el="${esc(id)}">${failed ? '' : esc(`已 ${elapsed(ghost.since)}`)}</span>`
    + `<span class="crew-ghost-go">${failed ? '看原因 ›' : '查看 ›'}</span></button></article>`;
}
function renderGhosts() {
  const host = $('#crewGhosts');
  if (!host) return;
  const list = visibleGhosts();
  const signature = list.map(([id,ghost]) => `${id}:${ghost.failedUntil ? 'failed' : 'waiting'}`).join('|');
  if (host.dataset.signature !== signature) {
    host.innerHTML = list.map(([id,ghost]) => ghostMarkup(id,ghost)).join('');
    host.dataset.signature = signature;
  } else if (list.length) {
    const now = Date.now();
    for (const node of host.querySelectorAll?.('[data-ghost-el]') || []) {
      const ghost = ghosts.get(node.getAttribute('data-ghost-el'));
      if (ghost && !ghost.failedUntil) node.textContent = `已 ${elapsed(ghost.since)}`;
    }
    void now;
  }
  syncLogEmpty();
}
function syncLogEmpty() {
  const empty = $('#crewLogEmpty');
  if (!empty) return;
  empty.hidden = logRows > 0 || visibleGhosts().length > 0;
}
function ghostTick() {
  if (!ghosts.size) { stopUiClock(); return; }
  renderGhosts();
}
// 审批卡「已等 N」和占位卡「已 N 秒」共用一支 1 秒表：只改文本节点，不动结构，
// 否则每次刷新都会把卡片（和里面的按钮焦点）重建一遍。
function updateWaitTexts() {
  for (const node of document.querySelectorAll?.('[data-approval-wait]') || []) {
    const card = approvals.get(node.getAttribute('data-approval-wait'));
    const text = card ? waitText(card) : '';
    if (node.textContent !== text) node.textContent = text;
  }
}
function tickUi() {
  const waiting = pendingApprovals().length;
  if (!ghosts.size && !waiting) { stopUiClock(); return; }
  if (ghosts.size) renderGhosts();
  if (waiting) updateWaitTexts();
}
function startUiClock() {
  if (uiClock || typeof globalThis.setInterval !== 'function') return;
  uiClock = globalThis.setInterval(tickUi,1000);
}
function stopUiClock() {
  if (!uiClock) return;
  if (typeof globalThis.clearInterval === 'function') globalThis.clearInterval(uiClock);
  uiClock = 0;
}
function showRuntime(runtime) {
  const previous = runState;
  const same = JSON.stringify(previous) === JSON.stringify(runtime);
  runState = runtime;
  syncGhosts(previous,runtime);
  refreshControls();
  renderFilters(); renderMenu(); renderApprovalBar(); renderGhosts();
  if (same && $('#crewRunStatus').dataset.member === memberId) return;
  $('#crewRunStatus').dataset.member = memberId;
  const live = liveSignature();
  if (live !== lastLiveSig) { lastLiveSig = live; if (!memberId) renderStream(); }
  const names = activeMemberNames();
  const state = runtime.paused ? 'paused'
    : mixedState(runtime);
  $('#crewRunStatus').dataset.state = state;
  const summary = [];
  if (runtime.paused) summary.push(names.length ? '已暂停 · 当前步收尾中' : '已暂停');
  else if (names.length === 1) summary.push(`${names[0]}回复中`);
  else if (names.length > 1) summary.push(`${names.length} 位成员回复中`);
  // 混合态：没有成员在跑也不能只说「待命」，几个等验收/等确认/失败要一眼看出。
  else if (mixedState(runtime) === 'approval') summary.push('等你确认');
  else if (mixedState(runtime) === 'failed') summary.push('有任务失败');
  else if (mixedState(runtime) === 'running') summary.push('等验收');
  else summary.push(statusName(runtime.status));
  const counts = rootCounts(runtime);
  if (runtime.queued_count > 0) summary.push(`${runtime.queued_count} 项排队`);
  // 混合态：几个在跑、几个等验收、几个失败要一眼看出，不再压成单值胶囊。
  if (counts.delivered) summary.push(`${counts.delivered} 项等验收`);
  if (counts.waiting_approval) summary.push(`${counts.waiting_approval} 项等确认`);
  if (counts.failed || counts.cancelled) summary.push(`${(counts.failed || 0) + (counts.cancelled || 0)} 项失败或取消`);
  if ($('#crewInput') && crew && mode === 'chat') renderComposer();
  const tickets = (runtime.member_queue || []).filter(item => !memberId || item.member_id === memberId);
  const details = $('#crewQueueDetails');
  if (details) {
    details.hidden = tickets.length === 0;
    details.querySelector('summary').textContent = `成员队列（${tickets.length}）`;
    const markup = tickets.map(item => `<li>${esc(memberName(item.member_id))} · ${queueKind(item)} · ${item.status === 'failed' ? esc(item.error) : esc(queueWait(item))}：${esc(item.preview)}</li>`).join('');
    const list = details.querySelector('ol');
    if (list.dataset.markup !== markup) { list.innerHTML = markup; list.dataset.markup = markup; }
  }
  $('#crewRunStatus').textContent = summary.join(' · ');
  $('#crewUsage').innerHTML = usageMarkup(runtime.usage || {});
  if (crew.status !== runtime.status) {
    crew.status = runtime.status;
    const row = rows.find(item => item.id === crew.id);
    if (row) row.status = runtime.status;
    renderList();
  }
}
// 队列里「排队」和「等前置」不是一回事：分母、等待对象都要写出来。
function queueWait(item) {
  const task = (runState?.active_tasks || []).find(t => t.member_id === item.member_id && t.waiting_on);
  return item.status === 'failed' ? '已失败' : (task?.waiting_on || '已排队');
}
function queueKind(item) {
  return item.kind === 'direct' ? '直发' : '群指令';
}
function activeTasks() {
  return Array.isArray(runState?.active_tasks) ? runState.active_tasks : [];
}
// 真正在跑的成员：等确认的成员没在跑（那一步被卡住了），不能算进「回复中」；
// 投影里「轮到你了」的 running 也不算——那一位还没接手。真并发下同一时刻可以有
// 多位成员各自在不同根上跑，但同一 root 里仍然只有一位。
function activeMemberNames() {
  return activeIds().map(memberName);
}
function rootCounts(runtime) {
  const counts = {};
  for (const summary of runtime?.root_summaries || []) {
    for (const [key, value] of Object.entries(summary.counts || {})) {
      if (typeof value === 'number') counts[key] = (counts[key] || 0) + value;
    }
  }
  return counts;
}
function mixedState(runtime) {
  const counts = rootCounts(runtime);
  if (counts.waiting_approval) return 'approval';
  if (counts.failed || counts.cancelled) return 'failed';
  if (activeMemberNames().length) return 'running';
  if (counts.delivered || counts.accepted) return 'running';
  if (runtime?.status === 'failed') return 'failed';
  if (runtime?.status === 'waiting_approval') return 'approval';
  return 'idle';
}
function usageMarkup(usage) {
  const compact = value => value >= 10000 ? `${Math.round(value / 1000)}k` : value >= 1000 ? `${(value / 1000).toFixed(1)}k` : String(value);
  const cells = [];
  if (usage.calls > 0) cells.push(`<div><b>${usage.calls}</b><small>调用次数</small></div>`);
  if (Number.isFinite(usage.input_tokens)) cells.push(`<div><b>${compact(usage.input_tokens)}</b><small>输入 token</small></div>`);
  if (Number.isFinite(usage.output_tokens)) cells.push(`<div><b>${compact(usage.output_tokens)}</b><small>输出 token</small></div>`);
  return cells.length ? `<div class="crew-usage">${cells.join('')}</div>` : '<small>暂无调用记录</small>';
}
function mergeArtifacts(first, rest) {
  return [...new Map([...rest,...first].map(a=>[a.id,a])).values()].sort((a,b)=>b.id-a.id);
}
const ARTIFACT_ICONS = {image:'图',video:'影',audio:'音',text:'文'};
function renderArtifacts() {
  const host = $('#crewArtifacts');
  if (!host) return;
  const items = mergeArtifacts(latestArtifacts,olderArtifacts);
  const markup = items.map(a=>{
    const member = crew.members.find(m=>m.member_id === a.member_id)?.name || a.member_id;
    const href = `${pathFor(selected)}/artifacts/${encodeURIComponent(a.id)}?token=${encodeURIComponent(state.token || '')}`;
    return `<div class="crew-artifact"><span class="crew-artifact-ic" data-kind="${esc(a.kind || 'file')}" aria-hidden="true">${ARTIFACT_ICONS[a.kind] || '文'}</span><span class="crew-artifact-copy"><a href="${esc(href)}" download="${esc(a.name)}" title="${esc(a.path)}">${esc(a.name)}</a><small>${esc(member)} · 任务 ${esc(String(a.task_id).slice(0,8))}</small></span></div>`;
  }).join('') || '<small>暂无已关联产物</small>';
  const html = markup + (hasOlderArtifacts ? `<button data-older-artifacts ${loadingArtifacts?'disabled':''}>查看更多产物</button>` : '');
  if (host.dataset.markup !== html) { host.innerHTML = html; host.dataset.markup = html; }
}
async function moreArtifacts() {
  if (loadingArtifacts) return;
  const token = epoch;
  loadingArtifacts = true; renderArtifacts();
  try {
    const before = mergeArtifacts(latestArtifacts,olderArtifacts).at(-1)?.id;
    const page = await api(`${pathFor(selected)}/artifacts?before=${before}`,{signal:controller.signal});
    if (!current(token)) return;
    olderArtifacts = mergeArtifacts(olderArtifacts,page.items);
    hasOlderArtifacts = page.more;
  } catch(e) { if (current(token)) notice(e.message); }
  finally { if (current(token)) { loadingArtifacts=false; renderArtifacts(); } }
}
function renderChat() {
  $('#crewBody').innerHTML = `<div class="crew-chat"><div class="crew-column">`
    + `<header class="crew-chat-head"><h2 title="${esc(crew.name)}">${esc(crew.name)}</h2>`
    + `<span id="crewRunStatus" class="crew-status" role="status" data-state="idle">${esc(statusName(crew.status))}</span>`
    + `<div class="crew-switcher"><button type="button" class="crew-grp" data-filter="" aria-pressed="true">群聊</button><span class="crew-switcher-sep" aria-hidden="true"></span><div id="crewFilters" class="crew-avs" role="group" aria-label="切换页面"></div><span class="crew-pop"><button type="button" id="crewMemberMore" class="crew-avs-more" data-members hidden aria-haspopup="dialog" aria-expanded="false"></button><div id="crewMemberPanel" class="crew-mpanel" role="dialog" aria-label="成员列表" hidden></div></span></div>`
    + `<span id="crewLinkState" class="crew-link-state" role="status" hidden></span>`
    + `<span class="crew-head-gap"></span>`
    + `<button type="button" id="crewPause" class="crew-btn" data-run-control disabled>暂停</button>`
    + `<span class="crew-pop"><button type="button" id="crewMenuBtn" class="crew-btn crew-btn-ghost" data-menu aria-haspopup="menu" aria-expanded="false" aria-controls="crewMenu" aria-label="更多操作" title="更多操作">⋯</button><div id="crewMenu" class="crew-menu" role="menu" hidden></div></span>`
    + `</header>`
    + `<div id="crewApprovalBar" class="crew-approval-bar" hidden></div>`
    + `<details id="crewQueueDetails" class="crew-queue" hidden><summary></summary><ol></ol></details>`
    + `<section id="crewTaskDetail" class="crew-task-detail-host" hidden aria-label="任务详情"></section>`
    + `<section id="crewMemberHost" class="crew-member-host" hidden aria-label="成员对话"><div id="crewMemberStatus" role="status"></div></section>`
    + `<section id="crewArchive" class="crew-log" aria-label="成员协作记录" hidden></section>`
    + `<section id="crewLog" class="crew-log" aria-label="协作记录"><p id="crewLogEmpty" class="crew-muted">还没有协作记录。</p><div id="crewGhosts" class="crew-ghosts" aria-live="polite"></div></section>`
    + `<div class="crew-compose"><div id="crewMention" class="crew-mention" hidden></div>`
    + `<div class="crew-to-bar"><span class="crew-to-label">发给</span><button type="button" id="crewToChip" class="crew-to-chip" data-pick title="更换收件人"></button><span id="crewToMode" class="crew-to-mode">· 新任务</span><span class="crew-to-gap"></span><button type="button" class="crew-mode-switch" data-mode hidden>改为插话</button></div>`
    + `<div class="crew-input-box"><textarea id="crewInput" rows="2" aria-label="协作消息" placeholder="发给组长，或 @ 一位成员"></textarea><div id="crewFiles" class="crew-files"></div><div class="crew-input-actions"><button type="button" data-mention aria-label="选择收件人">@ <span>成员</span></button><button type="button" data-attach aria-label="添加附件">＋ <span>附件</span></button><input id="crewUpload" type="file" multiple hidden><span class="crew-actions-gap"></span><span id="crewRecipients" class="crew-sr" aria-live="polite"></span><button type="button" data-send class="crew-primary">发送</button></div></div></div>`
    + `</div><aside id="crewSide" class="crew-side"><button data-side class="crew-side-toggle">返回对话</button><section><h3>成员与汇报关系</h3><div id="crewSideMembers">${sideMembersMarkup()}</div></section><section><h3>产物</h3><div id="crewArtifacts"><small>暂无已关联产物</small></div></section><section><h3>用量</h3><div id="crewUsage"><small>暂无调用记录</small></div></section></aside></div>`;
  $('#crewInput').value = draft().text; $('#crewInput').addEventListener('compositionstart',()=>{composing=true;}); $('#crewInput').addEventListener('compositionend',()=>{composing=false;});
  renderFilters(); renderMenu(); renderStream(); renderComposer(); renderApprovalBar();
}
function sideMembersMarkup() {
  return crew.members.filter(m=>m.reports_to === 'user').map(m => sideMember(m) + crew.members.filter(r=>r.reports_to === m.member_id).map(sideMember).join('')).join('');
}
function sideMember(m) {
  const state = memberState(m);
  return `<div class="crew-person ${m.reports_to === 'user' ? '' : 'crew-child'}">${avatar(m)}<span><b>${esc(m.name)}</b><small>${esc(routeName(m))}</small></span><span class="crew-person-state" data-state="${state}">${AUTO_STATES[state] || ''}</span></div>`;
}
function renderSideMembers() {
  const host = $('#crewSideMembers');
  if (!host) return;
  const markup = sideMembersMarkup();
  if (host.dataset.markup !== markup) { host.innerHTML = markup; host.dataset.markup = markup; }
}
function switchMember(id) {
  if (!crew || memberId === id || (id && !crew.members.some(m => m.member_id === id))) return;
  memberView?.controller.abort();
  memberId = id;
  closeTaskDetail();
  const view = id ? {id,crewId:selected,controller:new AbortController(),cursor:0,items:new Map(),history:false} : null;
  memberView = view;
  menuOpen = panelOpen = composing = showMenu = false;
  // 右栏覆盖层不跨页面保留：带着上一页的 crew-open 切到成员页会把对话挤成半截。
  $('#crewSide')?.classList.toggle('crew-open', false);
  $('#crewSide [data-side]')?.setAttribute?.('aria-expanded','false');
  $('#crewLog').hidden = !!id;
  $('.crew-compose').hidden = !!id;
  $('#crewArchive').hidden = true;
  $('#crewArchive').replaceChildren();
  $('.crew-chat').classList.toggle('crew-member-open', !!id);
  $('#crewMemberHost').hidden = !id;
  for (const [key, frame] of memberFrames) frame.hidden = key !== id;
  renderFilters(); renderMenu(); renderMemberPanel(); renderComposer();
  if (!id) renderStream();
  if (runState) showRuntime(runState);
  if (view) void openMemberChat(view);
}
async function openMemberChat(view) {
  const status = $('#crewMemberStatus');
  status.replaceChildren();
  const existing = memberFrames.get(view.id);
  if (existing?.dataset.ready) { existing.dispatchEvent?.(new Event('member-inbox-refresh')); return; }
  status.textContent = '正在打开成员对话…';
  if (existing) return;
  try {
    const url = `${pathFor(view.crewId)}/members/${encodeURIComponent(view.id)}/conversation`;
    const session = await api(url,{method:'POST',body:{},signal:view.controller.signal});
    if (view !== memberView || !active()) return;
    if (session.crew_id !== view.crewId || session.member_id !== view.id || !session.conversation_id) {
      throw new Error('成员会话归属不匹配');
    }
    const frame = document.createElement('iframe');
    frame.className = 'crew-member-frame';
    frame.title = `${crew.members.find(m => m.member_id === view.id).name}的对话`;
    frame.dataset.memberConversation = session.conversation_id;
    frame.src = './?surface=crew-member';
    frame.addEventListener('member-chat-ready', () => {
      frame.dataset.ready = 'true';
      if (memberFrames.get(memberId) === frame) status.replaceChildren();
    });
    frame.addEventListener('member-chat-error', event => {
      if (memberFrames.get(view.id) !== frame) return;
      memberFrames.delete(view.id);
      frame.remove();
      if (memberId === view.id) status.innerHTML = `${esc(event.detail)} <button data-member-retry>重试打开</button>`;
    });
    memberFrames.set(view.id, frame);
    $('#crewMemberHost').append(frame);
  } catch (error) {
    if (view !== memberView || !active()) return;
    status.innerHTML = `${esc(error.message)} <button data-member-retry>重试打开</button>`;
  }
}
function toggleMemberHistory() {
  const view = memberView;
  if (!view) return;
  view.history = !view.history;
  $('#crewMemberHost').hidden = view.history;
  $('#crewArchive').hidden = !view.history;
  renderMenu();
  if (view.history) { renderMemberStream(view); void loadMember(view); }
}
async function loadMember(view) {
  if (view.loading || view !== memberView) return;
  view.loading = true;
  try {
    let more = true;
    while (more && view === memberView) {
      const url = `${pathFor(view.crewId)}/members/${encodeURIComponent(view.id)}/activity?after=${encodeURIComponent(view.cursor)}&limit=30`;
      const page = await api(url,{signal:view.controller.signal});
      if (view !== memberView || !active()) return;
      if (page.crew_id !== view.crewId || page.member_id !== view.id) throw new Error('成员记录归属不匹配');
      const changed = !view.ready || view.error || page.items.length;
      for (const item of page.items) {
        item.localVersion = (view.items.get(item.id)?.localVersion || 0) + 1;
        view.items.set(item.id,item);
      }
      more = page.has_more && page.next_cursor !== view.cursor;
      view.cursor = page.next_cursor;
      view.ready = true; view.error = '';
      if (changed) renderMemberStream(view);
    }
  } catch (e) {
    if (view === memberView) { view.error = e.message; renderMemberStream(view); }
  } finally { view.loading = false; }
}
// 页面切换器：群聊单独一颗胶囊，成员用头像；超过上限的收进「+N」成员面板。
function avatarButton(m) {
  const state = memberState(m);
  return `<button type="button" class="crew-av" data-filter="${esc(m.member_id)}" aria-pressed="${m.member_id === memberId}" title="${esc(m.name)}${state === 'idle' ? '' : ' · ' + AUTO_STATES[state]}" aria-label="打开 ${esc(m.name)} 的对话"><span class="crew-av-box">${avatar(m)}<i class="crew-av-dot" data-state="${state}" aria-hidden="true"></i></span></button>`;
}
function urgentRank(m) {
  const state = memberState(m);
  return state === 'approval' ? 0 : state === 'failed' ? 1 : state === 'running' ? 2 : 3;
}
function renderFilters() {
  const host = $('#crewFilters');
  if (!host || !crew) return;
  const limit = narrowScreen() ? 2 : 3;
  const pinned = [];
  const lead = crew.members.find(m => m.reports_to === 'user');
  if (lead) pinned.push(lead);
  const currentMember = memberById(memberId);
  if (currentMember && !pinned.includes(currentMember)) pinned.push(currentMember);
  const rest = crew.members.filter(m => !pinned.includes(m))
    .map((m,index) => ({m,index,rank:urgentRank(m)}))
    .sort((a,b) => a.rank - b.rank || a.index - b.index)
    .map(item => item.m);
  const ordered = [...pinned,...rest];
  const shown = ordered.slice(0,limit);
  const hidden = crew.members.filter(m => !shown.includes(m));
  const markup = shown.map(avatarButton).join('');
  if (host.dataset.markup !== markup) { host.innerHTML = markup; host.dataset.markup = markup; }
  const grp = $('.crew-grp');
  if (grp) { grp.setAttribute('aria-pressed',String(!memberId)); if (grp.dataset) grp.dataset.state = memberId ? 'member' : 'group'; }
  const more = $('#crewMemberMore');
  if (more) {
    more.hidden = hidden.length === 0;
    more.setAttribute('aria-expanded',String(panelOpen));
    const urgent = hidden.map(memberState).sort((a,b) => (a === 'approval' ? 0 : a === 'failed' ? 1 : a === 'running' ? 2 : 3) - (b === 'approval' ? 0 : b === 'failed' ? 1 : b === 'running' ? 2 : 3))[0] || 'idle';
    const markupMore = `<i class="crew-av-dot" data-state="${urgent}" aria-hidden="true"></i>+${hidden.length}`;
    if (more.dataset.markup !== markupMore) { more.innerHTML = markupMore; more.dataset.markup = markupMore; }
  }
  renderSideMembers();
}
function panelRow(m) {
  const state = memberState(m);
  const child = m.reports_to !== 'user';
  return `<button type="button" class="crew-mpanel-row${child ? ' crew-child' : ''}" data-filter="${esc(m.member_id)}" aria-current="${m.member_id === memberId}">${avatar(m)}<span class="crew-mpanel-copy"><b>${esc(m.name)}</b><small>${m.reports_to === 'user' ? '组长' : `组员 · 向 ${esc(memberName(m.reports_to))} 汇报`}</small></span><span class="crew-person-state" data-state="${state}">${AUTO_STATES[state] || ''}</span></button>`;
}
function renderMemberPanel() {
  const panel = $('#crewMemberPanel');
  if (!panel) return;
  $('#crewMemberMore')?.setAttribute?.('aria-expanded',String(panelOpen));
  panel.hidden = !panelOpen;
  if (!panelOpen) { panel.innerHTML = ''; panel.dataset.markup = ''; return; }
  // 外壳（标题 + 搜索框 + 两个容器）只建一次：输入时只换列表，否则每敲一个字输入框
  // 都会被替换、焦点掉到 body，搜索框等于只能打一个字。
  const shell = `<div class="crew-mpanel-top"><b>成员 ${crew.members.length}</b><input id="crewMemberFind" class="crew-mpanel-find" type="search" placeholder="搜索成员…" aria-label="搜索成员"></div>`
    + `<div class="crew-mpanel-list" id="crewMemberPanelList"></div><div class="crew-mpanel-foot" id="crewMemberPanelFoot"></div>`;
  if (panel.dataset.markup !== shell) {
    panel.innerHTML = shell; panel.dataset.markup = shell;
    const field = $('#crewMemberFind');
    if (field) field.value = memberFind;
  }
  renderMemberPanelList();
}
function renderMemberPanelList() {
  const list = $('#crewMemberPanelList');
  if (!list) return;
  const query = memberFind.trim().toLowerCase();
  const shown = crew.members.filter(m => !query || m.name.toLowerCase().includes(query));
  const markup = shown.map(panelRow).join('') || '<small>没有匹配的成员</small>';
  if (list.dataset.markup !== markup) { list.innerHTML = markup; list.dataset.markup = markup; }
  const foot = $('#crewMemberPanelFoot');
  if (foot) foot.textContent = shown.length === crew.members.length ? '点一行切到该成员的对话' : `已筛选 ${shown.length} / ${crew.members.length}`;
}
// ⋯ 菜单：不常用项收进来，状态仍然跟当前运行态一致。
function menuMarkup() {
  const items = [];
  if (narrowScreen()) items.push(`<button type="button" class="crew-menu-item" data-run-control${runState ? '' : ' disabled'}>${runState?.paused ? '继续当前协作' : '暂停'}</button>`);
  items.push('<button type="button" class="crew-menu-item" data-edit>成员与 API</button>');
  items.push('<button type="button" class="crew-menu-item" data-side>成员与产物</button>');
  if (memberId) items.push(`<button type="button" class="crew-menu-item" data-member-history>${memberView?.history ? '返回成员对话' : '协作记录'}</button>`);
  else {
    items.push('<div class="crew-menu-sep" role="presentation"></div>');
    items.push(`<div class="crew-menu-seg" role="group" aria-label="显示交接"><span>显示交接</span>${HANDOFF_MODES.map(([key,label]) => `<button type="button" data-handoff="${key}" aria-pressed="${handoffMode === key}">${label}</button>`).join('')}</div>`);
  }
  // 断线时把「先对账再重发」摆到菜单里：丢回执用原请求 ID 查，不换 ID 重发。
  if (linkState === 'lost') {
    items.push('<div class="crew-menu-sep" role="presentation"></div>');
    items.push('<button type="button" class="crew-menu-item" data-resync>重新同步状态</button>');
  }
  return items.join('');
}
function renderMenu() {
  const menu = $('#crewMenu'), btn = $('#crewMenuBtn');
  if (!menu) return;
  menu.hidden = !menuOpen;
  if (btn) btn.setAttribute('aria-expanded',String(menuOpen));
  if (!menuOpen) { menu.innerHTML = ''; menu.dataset.markup = ''; return; }
  const markup = menuMarkup();
  if (menu.dataset.markup !== markup) { menu.innerHTML = markup; menu.dataset.markup = markup; }
}
function publicText(value) {
  return typeof value === 'string' ? value : JSON.stringify(value,null,2) || '';
}
function memberCall(item) {
  const labels = {history:'查阅群聊记录',tool_proposal:'提出工具操作',assign:'分派任务',return:'退回修改'};
  const title = labels[item.action?.crew_action] || '模型调用';
  const wrap = (heading,body) => `<details><summary>${esc(heading)}</summary><pre>${esc(body)}</pre></details>`;
  const role = {system:'成员指令',user:'任务和资料',assistant:'上轮回复',tool:'工具结果'};
  const prompt = (item.messages || []).map(m=>`${role[m.role] || m.role}\n${publicText(m.content)}`).join('\n\n');
  let body = item.snapshot_known ? wrap('本次收到的上下文',prompt || '无文字') : '<small>这次调用未保存上下文快照。</small>';
  if (item.attachments?.length) body += `<p>本次附件：${item.attachments.map(a=>esc(a.name)).join('、')}</p>`;
  if (item.action?.query) body += `<p>查询：${esc(item.action.query)}</p>`;
  if (item.history_result) body += wrap('查到的记录', (item.history_result.messages || []).map(m=>`#${m.seq} ${m.content}`).join('\n\n') || '没有匹配记录');
  if (item.output) body += wrap('本次返回',publicText(item.output));
  if (item.error) body += `<p role="alert">${esc(publicText(item.error))}</p>`;
  return `<details class="crew-call"><summary>${esc(title)} · ${esc(({completed:'已完成',running:'进行中',interrupted:'已中断',failed:'失败',unknown:'旧记录'})[item.status] || item.status)}</summary>${body}</details>`;
}
// 对账：重取会话快照与运行投影，不重发任何请求。丢回执时先走这里，再决定要不要重发。
async function resync() {
  const token = epoch, id = selected;
  if (!current(token)) return;
  notice('正在重新同步…');
  try {
    const crewResult = await api(pathFor(id),{signal:controller.signal});
    if (!current(token)) return;
    crew = crewResult.crew;
    const page = await api(`${pathFor(id)}/messages?after=0&limit=100`,{signal:controller.signal});
    if (!current(token)) return;
    markLink('ok');
    messages = page.messages.filter(m => m.crew_id === id);
    nativeCursor = page.native_cursor ?? null;
    if (page.runtime) applyRuntime(page.runtime, page.runtime.runtime_cursor);
    renderChat();
    notice('已按服务端状态重新同步');
  } catch (e) {
    if (current(token)) { markLink('lost'); notice(`同步失败：${e.message}`); }
  }
}
function renderMemberStream(view) {
  if (view !== memberView) return;
  const log = $('#crewArchive'), pinned = log.scrollHeight - log.scrollTop - log.clientHeight < 75;
  const existing = new Map(Array.from(log.children).map(el => [el.dataset.mid,el]));
  const byId = new Map(messages.map(m=>[m.id,m]));
  const items = [...view.items.values()].sort((a,b)=>a.order-b.order);
  let index = 0;
  function put(id,signature,make,cls) {
    const el = existing.get(id) || document.createElement('article');
    existing.delete(id); el.dataset.mid = id; el.className = cls;
    if (el.dataset.version !== signature) {
      const open = Array.from(el.querySelectorAll('details')).map(d=>d.open);
      el.innerHTML = make(); el.dataset.version = signature;
      Array.from(el.querySelectorAll('details')).forEach((d,i)=>{if(open[i]) d.open=true;});
    }
    if (log.children[index] !== el) log.insertBefore(el, log.children[index] || null);
    index++;
  }
  for (const item of items) {
    if (item.type === 'call') {
      put(item.id,String(item.localVersion),()=>memberCall(item),'crew-member-step');
    } else if (item.type === 'message') {
      const m = byId.get(item.message_id) || {...item,id:item.message_id,crew_id:selected,recipient_ids:item.recipient_ids || [],attachments:item.attachments || [],member_snapshot:item.member_snapshot || {},content:item.content || ''};
      const card = messageApproval(m);
      const sig = JSON.stringify([item.status,!!byId.get(item.message_id),m.nativeVersion || 0,card,runState?.paused,card && decisionsInFlight.get(`approval:${selected}:${card.id}`)?.busy]);
      put(item.id,sig,()=>messageCard(m,card).outerHTML,'crew-message'+(m.sender_id==='user'?' crew-user':'')+(isHandoff(m)?' crew-internal':''));
    }
  }
  if (view.error || !index) {
    const label = view.error ? `读取失败，将重试。${view.error}` : view.ready ? '还没有与这位成员的对话。' : '正在读取成员对话…';
    put('status',label,()=>esc(label),'crew-muted');
  }
  existing.forEach(el=>el.remove());
  if (pinned) log.scrollTop = log.scrollHeight;
}
const isHandoff = m => ['handoff','assignment','delivery','review','return'].includes(m.kind);
function renderStream() {
  if (memberView?.history) renderMemberStream(memberView);
  if (memberId) { renderGhosts(); return; }
  const log = $('#crewLog');
  if (!log) return;
  const pinned = log.scrollHeight - log.scrollTop - log.clientHeight < 75;
  const old = new Map();
  for (const el of log.children) if (el.dataset?.mid) old.set(el.dataset.mid, el);
  let n = 0;
  for (const m of messages) {
    // 内部历史查询是模型自己的动作，结果只回模型；群聊不展示这条记录。
    if (m.kind === 'assistant' && isHistoryAction(m.content)) continue;
    const handoff = isHandoff(m);
    if (handoffMode === 'reply' && handoff) continue;
    // 「只看交接」保留人工消息和失败提示，否则整页只剩卡片。
    if (handoffMode === 'handoff' && !handoff && m.sender_id !== 'user' && m.sender_id !== 'system') continue;
    let row = old.get(m.id); old.delete(m.id);
    const card = messageApproval(m);
    const signature = JSON.stringify([
      m.nativeVersion || 0,
      String(m.content || '').length,
      (m.attachments || []).length,
      m.metadata?.delivery_note || '',
      m.member_snapshot || null,
      isHandoff(m) ? liveSignature() : '',
      // 汇总卡的展开状态也算行签名：点开/收起要立刻重绘，轮询又不该把它收回去。
      m.sender_id === 'user' ? summaryOpen.has(m.id) : '',
      card ? [card,runState?.paused,!!decisionsInFlight.get(`approval:${selected}:${card.id}`)?.busy] : null,
    ]);
    if (!row) { row = document.createElement('article'); row.dataset.mid = m.id; row.className = 'crew-message' + (m.sender_id === 'user' ? ' crew-user' : ''); }
    if (row.dataset.approvalState !== signature) {
      const opened = [...row.querySelectorAll('details')].map(d=>d.open);
      row.replaceChildren(messageCard(m,card));
      [...row.querySelectorAll('details')].forEach((d,i)=>{ if (opened[i]) d.open=true; });
      row.dataset.approvalState = signature;
    }
    if (log.children[n] !== row) log.insertBefore(row,log.children[n] || null); n++;
  }
  old.forEach(el => el.remove());
  logRows = n;
  syncLogEmpty();
  renderGhosts();
  if (pinned) log.scrollTop = log.scrollHeight;
}
// 交接卡：四种动作四种左边条，自带状态脚——等谁、卡在哪，不用切页面看。
// 状态脚优先读服务端任务投影；没有投影时退回消息推导，绝不假装知道更多。
function taskFor(memberId, rootId) {
  return activeTasks().find(t => t.member_id === memberId && (!rootId || t.root_id === rootId)) || null;
}
function rootSummaryFor(rootId) {
  return (runState?.root_summaries || []).find(s => s.root_id === rootId) || null;
}
// 汇总卡需要逐项任务：优先用服务端 root_summaries[].tasks（契约 CrewRootSummary），
// 老服务端没有这项时退回 active_tasks 里本根的记录（只覆盖活动项）。
// 只取本根的那几条，不在前端重新数。
function rootTasks(rootId) {
  const summary = rootSummaryFor(rootId);
  if (Array.isArray(summary?.tasks) && summary.tasks.length) return summary.tasks;
  return activeTasks().filter(t => t.root_id === rootId);
}
const TASK_STATUS_TEXT = {
  pending: '等前置交付', queued: '排队中', assigned: '已派出', running: '',
  waiting_approval: '工具待确认', delivered: '已交付，等验收', accepted: '验收通过',
  returned: '已退回修改', failed: '本轮失败', cancelled: '已取消',
};
function projectionFoot(task) {
  if (!task) return '';
  const warn = ['waiting_approval', 'failed', 'returned'].includes(task.status);
  const live = task.status === 'running';
  const text = task.waiting_on || TASK_STATUS_TEXT[task.status] || task.status;
  if (!text) return '';
  if (warn) return `<span class="crew-task-warn"><i class="crew-dot" data-state="${task.status === 'waiting_approval' ? 'approval' : 'failed'}" aria-hidden="true"></i>${esc(text)}</span>`;
  if (live) return `<span class="crew-task-live"><i class="crew-dot" data-state="running" aria-hidden="true"></i>${esc(text)}</span>`;
  return `<span class="crew-task-wait">${esc(text)}</span>`;
}
function taskFoot(m) {
  const action = m.metadata?.action || '';
  const targetId = (m.recipient_ids || [])[0] || '';
  const rootId = m.metadata?.root_message_id || m.id;
  const projected = taskFor(targetId, rootId);
  if (projected) {
    const s = projected.status;
    if (action === 'assign') {
      if (s === 'accepted') return '<span class="crew-task-wait">已验收</span>';
      if (s === 'delivered') return '<span class="crew-task-wait">已交付，等验收</span>';
      return projectionFoot(projected);
    }
    if (action === 'deliver' || action === 'return' || action === 'accept') return projectionFoot(projected);
  }
  const later = messages.filter(item => (item.seq || 0) > (m.seq || 0));
  const target = targetId && targetId !== 'user' ? memberById(targetId) || { member_id: targetId, name: targetId } : null;
  const state = target ? memberState(target) : 'idle';
  if (action === 'assign') {
    if (later.some(item => item.sender_id === targetId && item.metadata?.action === 'deliver')) return '<span class="crew-task-wait">已交付，等验收</span>';
    if (state === 'approval') return '<span class="crew-task-warn"><i class="crew-dot" data-state="approval" aria-hidden="true"></i>工具有待确认</span>';
    if (state === 'failed') return '<span class="crew-task-warn"><i class="crew-dot" data-state="failed" aria-hidden="true"></i>本轮失败</span>';
    if (state === 'running') return `<span class="crew-task-live"><i class="crew-dot" data-state="running" aria-hidden="true"></i>${esc(memberName(targetId))} 正在处理</span>`;
    return `<span class="crew-task-wait">等 ${esc(memberName(targetId))} 处理</span>`;
  }
  if (action === 'deliver') {
    const verdict = later.find(item => item.sender_id === targetId && ['accept','return'].includes(item.metadata?.action));
    if (verdict?.metadata?.action === 'accept') return '<span class="crew-task-wait">已验收</span>';
    if (verdict?.metadata?.action === 'return') return '<span class="crew-task-warn">已退回修改</span>';
    return '<span class="crew-task-wait">已交付，等组长验收</span>';
  }
  if (action === 'accept') return '<span class="crew-task-wait">验收通过</span>';
  if (action === 'return') return '<span class="crew-task-warn">已退回修改</span>';
  return '<span class="crew-task-wait">交接已记录</span>';
}
function taskCard(m) {
  const person = m.member_snapshot || {};
  const action = m.metadata?.action || '';
  const tone = action === 'deliver' || m.kind === 'delivery' ? 'deliver' : action === 'accept' ? 'accept' : action === 'return' ? 'return' : 'assign';
  const verb = TASK_VERBS[action] || (m.kind === 'review' ? '评审' : '交接');
  const from = person.name || m.sender_id;
  const targetId = (m.recipient_ids || [])[0] || '';
  const to = targetId ? memberName(targetId) : '全组';
  const files = (m.attachments || []).map(a => a.name).filter(Boolean);
  const row = messageElement({id:m.id,role:'assistant',content:m.content,created_at:m.created_at,metadata:{}},false,{crewAuthor:{name:from,avatar:person.avatar}});
  row.className = `message-row assistant crew-task-row crew-task-${tone}`;
  row.__copyText = m.content || '';
  const targetAvatar = targetId && targetId !== 'user' ? avatar(memberById(targetId) || {name:to}) : '';
  row.innerHTML = `<div class="crew-task"><div class="crew-task-top"><span class="crew-task-verb">${esc(verb)}</span><span class="crew-task-route">${avatar({name:from,avatar:person.avatar})}<b>${esc(from)}</b><span class="crew-task-arrow" aria-hidden="true">→</span>${targetAvatar}<b>${esc(to)}</b></span><time>${esc(time(m.created_at))}</time></div>`
    + `<div class="crew-task-body">${esc(String(m.content || '').trim())}${files.length ? `<small class="crew-task-files">附件：${esc(files.join('、'))}</small>` : ''}${m.metadata?.delivery_note ? `<small class="crew-task-note">${esc(m.metadata.delivery_note)}</small>` : ''}</div>`
    + `<div class="crew-task-foot">${taskFoot(m)}<span class="crew-task-gap"></span><button type="button" class="crew-task-more" data-filter="${esc(targetId && targetId !== 'user' ? targetId : m.sender_id)}">查看</button></div></div>`;
  return row;
}
function messageCard(m, card = messageApproval(m)) {
  const user = m.sender_id === 'user', person = m.member_snapshot || {};
  if (!user && isHandoff(m)) return taskCard(m);
  const name = user ? '我' : m.sender_id === 'system' ? '系统' : person.name || m.sender_id;
  const role = person.reports_to === 'user' ? '组长' : person.reports_to ? `组员 · 向 ${person.reports_to_name || person.reports_to} 汇报` : '';
  const dto = m.native_message || {role:user ? 'user' : 'assistant',content:m.content,created_at:m.created_at,metadata:{}};
  const files = (m.attachments || []).filter(a => a.id).map(a => ({name:a.name, source:new URL(
    `${pathFor(m.crew_id)}/uploads/${encodeURIComponent(a.id)}?token=${encodeURIComponent(state.token)}`,location.href).href}));
  const meta = {...dto.metadata};
  if (!meta.attachments?.length && files.length) meta.attachments = files;
  const row = messageElement({...dto, role:user ? 'user' : 'assistant', metadata:meta},false,{crewAuthor:{...person,name}});
  const info = [role,routeName(person)].filter(Boolean).join(' · ');
  if (info) row.querySelector('.message-header')?.insertAdjacentHTML('beforeend',`<small class="crew-message-context">${esc(info)}</small>`);
  const body = row.querySelector('.message-body');
  if (m.metadata?.delivery_note) body?.insertAdjacentHTML('beforeend',`<small>${esc(m.metadata.delivery_note)}</small>`);
  if (card) body?.insertAdjacentHTML('beforeend', approvalCard(card));
  // 用户那条安排下挂一张汇总卡：20 项默认不展开，点「看看」才逐项列。
  if (user) body?.insertAdjacentHTML('beforeend', summaryCard(m));
  return row;
}
// 根任务汇总卡：主条与主文字单位一致（都是「项」），阶段进度另列，不再用章数配阶段条。
//
// 计数口径与服务端投影一致，但「在做」只认真正在跑的成员：同一 root 的收件人顺序执行，
// 投影里排在后面的 `running` 其实是「等前面交付」。这里把两者分开写，
// 否则会出现「2 项在做」而屏幕上只有一盏绿灯（实际只有 1 人在跑）。
function summaryCounts(summary) {
  const counts = {...(summary.counts || {})};
  const tasks = rootTasks(summary.root_id);
  if (tasks.length) {
    const waitingTurn = tasks.filter(t => t.status === 'running' && !memberReplying(t.member_id)).length;
    counts.running = Math.max(0, (counts.running || 0) - waitingTurn);
    if (waitingTurn) counts.pending = (counts.pending || 0) + waitingTurn;
  }
  return counts;
}
function summaryCard(m) {
  const summary = rootSummaryFor(m.id);
  if (!summary || !summary.total) return '';
  const counts = summaryCounts(summary);
  const done = (counts.accepted || 0) + (counts.failed || 0) + (counts.cancelled || 0);
  const percent = Math.round((done / summary.total) * 100);
  const open = summaryOpen.has(m.id);
  const parts = [];
  if (counts.running) parts.push(`${counts.running} 项在做`);
  if (counts.queued) parts.push(`${counts.queued} 项排队`);
  if (counts.waiting_approval) parts.push(`${counts.waiting_approval} 项等确认`);
  if (counts.delivered) parts.push(`${counts.delivered} 项已交付待验收`);
  if (counts.accepted) parts.push(`${counts.accepted} 项已验收`);
  if (counts.returned) parts.push(`${counts.returned} 项被退回`);
  if (counts.failed || counts.cancelled) parts.push(`${(counts.failed || 0) + (counts.cancelled || 0)} 项失败或取消`);
  if (counts.pending) parts.push(`${counts.pending} 项等前置`);
  return `<section class="crew-summary" data-root="${esc(m.id)}" aria-label="任务安排汇总">`
    + `<div class="crew-summary-head"><strong>本次安排 ${summary.total} 项</strong><span>${percent}%</span></div>`
    + `<div class="crew-summary-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}"><i style="width:${percent}%"></i></div>`
    + `<p class="crew-summary-line">${esc(parts.join(' · ') || '还没有开始')}</p>`
    + `<div class="crew-summary-foot"><button type="button" data-summary-toggle="${esc(m.id)}" aria-expanded="${open}">${open ? '收起' : `看看 ${summary.total} 项`}</button>${summary.status === 'completed' && done < summary.total ? '<span class="crew-task-warn">还没全部验收</span>' : ''}</div>`
    + (open ? `<ol class="crew-summary-list">${rootTasks(m.id).map(taskRow).join('')}</ol>` : '')
    + '</section>';
}
function taskRow(task) {
  return `<li data-task="${esc(task.task_key)}"><span class="crew-dot" data-state="${esc(taskState(task.status))}" aria-hidden="true"></span>`
    + `<span class="crew-summary-name">${esc(task.name)}</span>`
    + `<span class="crew-summary-state">${esc(task.waiting_on || TASK_STATUS_TEXT[task.status] || task.status)}</span>`
    + `<button type="button" data-task-key="${esc(task.task_key)}">详情</button></li>`;
}
function taskState(status) {
  if (status === 'waiting_approval') return 'approval';
  if (['failed', 'returned', 'cancelled'].includes(status)) return 'failed';
  if (['running', 'queued', 'assigned'].includes(status)) return 'running';
  return 'idle';
}
// 任务详情来自服务端投影（成员、状态、等待原因、交接事实、产物），本地不编造进度。
async function openTaskDetail(key) {
  if (!key) return;
  const token = epoch, id = selected;
  try {
    const result = await api(`${pathFor(id)}/tasks/${encodeURIComponent(key)}`,{signal:controller.signal});
    if (!current(token) || result?.task?.task?.task_key !== key) return;
    renderTaskDetail(result.task);
  } catch (e) { if (current(token)) notice(`任务详情读取失败：${e.message}`); }
}
const TASK_ACTION_TEXT = {assign:'派活', deliver:'交付', accept:'通过', return:'退回修改', failed:'失败'};
function renderTaskDetail(payload) {
  const task = payload.task || {};
  const panel = $('#crewTaskDetail');
  if (!panel) return;
  const facts = (payload.facts || []).map(f => `<li><b>${esc(TASK_ACTION_TEXT[f.action] || '记录')}</b> ${esc(memberName(f.sender_id))} → ${esc((f.recipient_ids || []).map(memberName).join('、') || '—')}${f.note ? `<small>${esc(f.note)}</small>` : ''}</li>`).join('');
  const artifacts = (payload.artifacts || []).map(a => `<li><a href="${esc(`${pathFor(selected)}/artifacts/${encodeURIComponent(a.id)}?token=${encodeURIComponent(state.token || '')}`)}" download="${esc(a.name)}">${esc(a.name)}</a></li>`).join('');
  panel.innerHTML = `<div class="crew-task-detail"><header><h3>${esc(task.name || task.member_id)}</h3><button type="button" data-task-close aria-label="关闭">×</button></header>`
    + `<p class="crew-task-detail-state" data-state="${esc(taskState(task.status))}">${esc(task.waiting_on || TASK_STATUS_TEXT[task.status] || task.status)}</p>`
    + (payload.root_excerpt ? `<blockquote>${esc(payload.root_excerpt)}</blockquote>` : '')
    + `<h4>交接记录</h4>${facts ? `<ol>${facts}</ol>` : '<small>还没有交接记录</small>'}`
    + `<h4>产物</h4>${artifacts ? `<ul>${artifacts}</ul>` : '<small>这一项还没有产物</small>'}</div>`;
  panel.hidden = false;
}
function closeTaskDetail() {
  const panel = $('#crewTaskDetail');
  if (!panel) return;
  panel.hidden = true;
  panel.replaceChildren();
}
// 用户手输的 @ 与候选共用同一解析。重名只通过候选确定 ID，未知名称不能悄悄退回广播。
export function resolveRecipients(text, members, ids) {
  const result = new Set(ids);
  if (ids.some(id => !members.some(m => m.member_id === id))) return {error:'收件人已变更，请重新选择。'};
  for (const token of text.matchAll(/(?:^|\s)@([^\s@，。！？、,;；]+)/gu)) {
    const matched = members.filter(m => m.name === token[1]);
    if (!matched.length) return {error:`找不到成员 @${token[1]}`};
    if (matched.length > 1 && !matched.some(m=>ids.includes(m.member_id))) return {error:`有多位成员叫 ${token[1]}，请从 @ 菜单选择。`};
    if (matched.length === 1) result.add(matched[0].member_id);
  }
  return {ids:[...result]};
}
// 还在推进的根任务集合。多个根可以同时在跑，插话目标从这份集合里选。
function interjectRoots() {
  const roots = (runState?.root_summaries || [])
    .filter(s => ['queued', 'running', 'waiting_approval'].includes(s.status))
    .map(s => s.root_id);
  const single = runState?.active_root_id;
  if (single && !roots.includes(single)) roots.push(single);
  return roots;
}
// 这条插话会落到哪些在跑任务上：写出来比「下步生效」四个字有用。
function interjectTargetText(root) {
  const tasks = activeTasks().filter(t => t.root_id === root && ['running', 'waiting_approval', 'queued'].includes(t.status));
  return tasks.map(t => t.name).join('、');
}
// 「改为插话」要补给哪一条根：并发时有多个根在跑，得让用户自己选。
// 只选一条，payload 仍带单个 source_message_id——补错了会污染无关任务的上下文。
function interjectRootLabel(root) {
  const summary = (runState?.root_summaries || []).find(s => s.root_id === root);
  const message = messages.find(m => m.id === root);
  const text = String(message?.content || '').replace(/\s+/gu, ' ').trim();
  const targets = interjectTargetText(root);
  const slot = summary ? `第 ${summary.seq} 条任务` : '任务';
  return {lead: text ? text.slice(0, 40) : slot, meta: `${slot}${targets ? ` · ${targets}` : ''}`};
}
function interjectRootButton(root) {
  const label = interjectRootLabel(root);
  return `<button type="button" data-interject-root="${esc(root)}"><span><b>${esc(label.lead)}</b><small>${esc(label.meta)}</small></span></button>`;
}
function renderComposer() {
  const d = draft(), picked = resolveRecipients(d.text,crew.members,d.ids);
  if (!$('#crewInput')) return;
  const to = picked.ids?.length ? crew.members.filter(m => picked.ids.includes(m.member_id)) : crew.members.filter(m=>m.reports_to==='user');
  const root = d.targetRoot ?? '';
  const interject = !!root;
  // 过期按「这条插话的目标根还在不在进行中」判，不再跟唯一活动根比：
  // 同时在跑多个根时，别的根结束不该把这条插话判死。
  const liveRoots = interjectRoots();
  const stale = interject && !liveRoots.includes(root);
  const modeBtn = $('[data-mode]');
  modeBtn.hidden = liveRoots.length === 0 && !interject;
  modeBtn.textContent = interject ? '改为新任务' : '改为插话';
  modeBtn.disabled = d.sending || !!d.files.length || !!d.ids.length || !!d.uploading;
  $('[data-mention]').disabled = interject || d.sending;
  $('[data-attach]').disabled = interject || d.sending;
  const interjectTargets = interject ? interjectTargetText(root) : '';
  $('#crewInput').placeholder = interject
    ? '补充当前任务的要求，下步生效'
    : (liveRoots.length ? '当前任务结束后处理；需要插话点「改为插话」' : '发给组长，或 @ 一位成员');
  const recipients = $('#crewRecipients');
  const addressed = to.map(m => m.name).join('、');
  const correctionError = interject && (stale ? '原任务已结束，可另发消息。' : d.text.length > 8000 ? '插话最多 8000 字。' : '');
  recipients.textContent = correctionError || (interject
    ? `插话 · 下步生效${interjectTargets ? ` · ${interjectTargets}` : ''}`
    : (picked.error || `${d.files.length ? '附件原件发给' : '发给'}${picked.ids?.length ? '' : '组长'}：${addressed}`));
  recipients.title = '群聊文字和附件名可供全组查阅，原件只随任务发给收件人。';
  // 收件人条：谁收这条、现在是新任务还是插话，都写在输入框上面一行。
  const chip = $('#crewToChip');
  if (chip) {
    chip.hidden = interject;
    const first = to[0];
    chip.innerHTML = first ? `${avatar(first)}<span>${esc(addressed)}</span>` : '<span>组长</span>';
    chip.title = picked.error || `收件人：${addressed || '组长'}（点这里更换，或在输入框里 @ 成员）`;
    chip.setAttribute('aria-label',`收件人：${addressed || '组长'}`);
  }
  const mode = $('#crewToMode');
  if (mode) mode.textContent = interject ? '· 补充给当前任务，下一步生效' : '· 新任务';
  $('.crew-compose').classList.toggle('is-interject', interject);
  $('#crewFiles').innerHTML = d.ids.map(id=>`<button type="button" data-remove-id="${esc(id)}">@${esc(memberName(id))} ×</button>`).join('') + d.files.map(f => `<button type="button" data-remove-file="${esc(f.id)}">${esc(f.name)} ×</button>`).join('') + (d.uploading ? `<small>正在上传 ${d.uploading} 个文件</small>` : '') + (d.error ? `<small role="alert">${esc(d.error)}</small>` : '');
  $('#crewInput').disabled = d.sending;
  $('[data-send]').textContent = interject ? '插话' : '发送';
  $('[data-send]').disabled = !!(correctionError || (!interject && picked.error) || d.sending || d.uploading || (!d.text.trim() && !d.files.length));
  if (interject) { showMenu = false; targetPickerOpen = false; }
  // 浮层只有一块地方：要么是 @ 成员候选，要么是「补给哪条根」的选择器。
  const picking = targetPickerOpen && !interject && liveRoots.length > 1;
  $('#crewMention').hidden = !(showMenu || picking);
  if (picking) $('#crewMention').innerHTML = liveRoots.map(interjectRootButton).join('');
  else if (showMenu) $('#crewMention').innerHTML = crew.members.map(m => `<button type="button" data-recipient="${esc(m.member_id)}">${avatar(m)}<span><b>${esc(m.name)}</b><small>${m.reports_to === 'user' ? '组长' : '组员'} · ${esc(routeName(m))} · ${esc(m.member_id)}</small></span></button>`).join('');
}
async function send() {
  if (memberId) return;
  const d = draft(), token = epoch, id = selected, picked = resolveRecipients(d.text,crew.members,d.ids);
  const root = d.targetRoot ?? '';
  if (composing || d.sending || d.uploading || (!root && picked.error) || (!d.text.trim() && !d.files.length)) return;
  // 插话只在目标根仍在进行中时提交；多根并发时不再拿单一 active_root_id 静默挡掉。
  if (root && (!interjectRoots().includes(root) || d.files.length || d.ids.length || d.text.length > 8000)) return;
  const payload = {content:d.text.trim(),recipient_ids:root ? [] : picked.ids,attachments:d.files.map(f=>({id:f.id}))};
  if (root) Object.assign(payload,{interject:true,source_message_id:root});
  const signature = JSON.stringify(payload);
  if (d.signature !== signature) { d.request_id = requestId(); d.signature = signature; }
  d.sending = true; d.error = ''; renderComposer();
  try {
    const result = await api(`${pathFor(id)}/messages`,{method:'POST',body:{...payload,request_id:d.request_id}});
    d.text = ''; d.files = []; d.ids = []; d.signature = ''; delete d.targetRoot;
    if (current(token)) {
      for (const mid of result.message?.recipient_ids || picked.ids || []) {
        memberFrames.get(mid)?.dispatchEvent?.(new Event('member-inbox-refresh'));
      }
      if (draft() === d) { $('#crewInput').value = ''; notice(result.delivery_note || '消息已保存'); }
      void poll(token);
    }
  } catch (e) { d.error = e.message; }
  finally { d.sending = false; if (active() && crew?.id === id && mode === 'chat' && draft() === d) { $('#crewInput').value = d.text; renderComposer(); } }
}
async function upload(files) {
  if (memberId) return;
  const id = selected, d = draft(); if (d.sending) return;
  d.targetRoot = ''; // Files belong to a new addressed task, even if a run begins during upload.
  d.uploading += files.length; d.error = ''; renderComposer();
  for (const file of files) {
    try {
      const body = new FormData(); body.set('file',file);
      const result = await api(`${pathFor(id)}/uploads`,{method:'POST',body}); d.files.push(result.attachment);
    } catch (e) { d.error = `${file.name}：${e.message}`; }
    finally { d.uploading--; if (active() && mode === 'chat' && crew?.id === id && draft() === d) renderComposer(); }
  }
}

// 群聊输入区拖拽：文件直传成员上传口；文件夹/外部 URL 明确拒绝（成员上传口只收单文件）。
function crewDropCompose(event) {
  return event.target?.closest?.('.crew-compose') || null;
}

function crewAcceptsFiles() {
  if (!active() || !crew || mode !== 'chat' || memberId) return false;
  const attach = $('[data-attach]');
  if (!attach || attach.disabled) return false;
  return !draft().sending;
}

function droppedDirectory(event) {
  const items = event.dataTransfer?.items;
  if (!items) return false;
  return [...items].some((item) => {
    try { return Boolean(item.webkitGetAsEntry?.()?.isDirectory); } catch (_) { return false; }
  });
}

async function uploadDroppedTarget(target) {
  if (!target) return;
  try {
    const url = /^https?:\/\//i.test(target) ? target : localFileUrl(target);
    if (new URL(url, location.href).origin !== location.origin) throw new Error('只支持本机文件');
    const response = await fetch(url, { headers: state.token ? { Authorization: `Bearer ${state.token}` } : {} });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const blob = await response.blob();
    const name = target.split(/[\\/]/).pop() || '附件';
    await upload([new File([blob], name, { type: blob.type || 'application/octet-stream' })]);
  } catch (error) {
    notice(`拖入的文件读取失败：${error.message}`);
  }
}

function bindCrewDrop() {
  const body = $('#crewBody');
  body.addEventListener('dragover', (event) => {
    const compose = crewDropCompose(event);
    if (!compose || !crewAcceptsFiles()) return;
    const types = event.dataTransfer?.types || [];
    if (!types.includes('Files') && !types.includes('application/x-naiba-file-path') && !types.includes('text/uri-list')) return;
    event.preventDefault();
    compose.classList.add('dragover');
  });
  body.addEventListener('dragleave', (event) => {
    const compose = crewDropCompose(event);
    if (!compose) return;
    if (event.relatedTarget && compose.contains(event.relatedTarget)) return;
    compose.classList.remove('dragover');
  });
  body.addEventListener('drop', (event) => {
    const compose = crewDropCompose(event);
    if (!compose) return;
    const files = event.dataTransfer?.files ? [...event.dataTransfer.files] : [];
    const droppedPath = String(event.dataTransfer?.getData?.('application/x-naiba-file-path') || '')
      .split('\n').find((item) => item && !item.startsWith('#'));
    const droppedUrl = String(event.dataTransfer?.getData?.('text/uri-list') || '')
      .split('\n').find((item) => item && !item.startsWith('#'));
    if (!files.length && !droppedPath && !droppedUrl) return;
    event.preventDefault();
    compose.classList.remove('dragover');
    if (!crewAcceptsFiles()) return;
    if (files.length && droppedDirectory(event)) { notice('群聊暂不支持文件夹，请拖入文件或先压缩'); return; }
    if (files.length) { void upload(files); return; }
    void uploadDroppedTarget(droppedPath || droppedUrl);
  });
}
function closeMenus() {
  if (!menuOpen && !panelOpen) return;
  menuOpen = panelOpen = false; renderMenu(); renderMemberPanel();
}
function handleAction(e) {
  const el = e.target.closest('button');
  if (!active()) return;
  // 管理页整行可点：点到行主体（不是按钮）就选中并展开它的编制。
  // 与按钮动作共用同一个监听器，不多挂一个 click——多挂会把按钮动作覆盖掉。
  if (!el) {
    if (mode !== 'manage') return;
    const row = e.target.closest?.('[data-manage-row]');
    if (!row) return;
    manage.current = row.dataset.manageRow; manage.menu = '';
    // 手机单列：点一行就地展开它的编制；再点一次收起。
    if (manageNarrow()) manage.expanded = manage.expanded === row.dataset.manageRow ? '' : row.dataset.manageRow;
    renderManage();
    return;
  }
  const data = el.dataset;
  // 管理页有一整套自己的动作，先分流，避免下面的 chat 分支把按钮吞掉。
  if (mode === 'manage' && handleManageAction(el, data, e)) return;
  if ('new' in data) return edit(null, mode === 'manage' ? 'manage' : 'list');
  if ('manage' in data) return void openManage();
  if ('olderArtifacts' in data) return void moreArtifacts();
  if ('refresh' in data) return void enter();
  if (!crew || mode !== 'chat') return;
  // 菜单/成员面板里的动作执行完就收起；切换显示交接留在原地，方便连点。
  if (el.closest?.('#crewMenu, #crewMemberPanel') && !('handoff' in data) && !('members' in data)) closeMenus();
  if ('menu' in data) { menuOpen = !menuOpen; panelOpen = false; renderMenu(); renderMemberPanel(); return; }
  if ('members' in data) { panelOpen = !panelOpen; menuOpen = false; memberFind = ''; renderMenu(); renderMemberPanel(); return; }
  if ('handoff' in data) {
    handoffMode = data.handoff; renderMenu(); renderStream();
    // 重绘把按钮换掉了，焦点要回到刚点的档位上。
    $('#crewMenu')?.querySelector?.(`[data-handoff="${handoffMode}"]`)?.focus?.();
    return;
  }
  if ('approvalFocus' in data) return focusApproval(data.approvalFocus);
  if ('summaryToggle' in data) {
    const root = data.summaryToggle;
    if (summaryOpen.has(root)) summaryOpen.delete(root); else summaryOpen.add(root);
    renderStream();
    $('#crewLog')?.querySelector?.(`[data-summary-toggle="${root}"]`)?.focus?.();
    return;
  }
  if ('taskKey' in data) return void openTaskDetail(data.taskKey);
  if ('taskClose' in data) return closeTaskDetail();
  if ('resync' in data) { closeMenus(); void resync(); return; }
  if ('runControl' in data) return void control(runState?.paused ? 'resume' : 'pause');
  if ('approval' in data) {
    const card = approvals.get(data.approval);
    if (card) void control('',card,data.choice);
    return;
  }
  if ('edit' in data) return edit(crew);
  if ('side' in data) { const opened = $('#crewSide').classList.toggle('crew-open'); $('[data-side]')?.setAttribute('aria-expanded',String(opened)); return; }
  if ('filter' in data) return switchMember(data.filter);
  if ('memberHistory' in data) return toggleMemberHistory();
  if ('memberRetry' in data && memberView) return void openMemberChat(memberView);
  if ('copyMessage' in data) {
    // 协作卡片是真实消息 DOM（带 data-copy-message）。这里处理后拦住冒泡：
    // 一旦卡片将来被放进 #messages（或别处再挂一套委托），也不会被第二个通道复制一遍。
    e.stopPropagation();
    const row = el.closest('.message-row');
    return void copyText(row?.__copyText ?? row?.querySelector('.answer-content')?.textContent ?? '');
  }
  if ('copyCode' in data) {
    e.stopPropagation();
    return void copyText(el.closest('.code-block')?.querySelector('code')?.textContent || '');
  }
  const d = draft(); if (memberId || d.sending) return;
  if ('mode' in data) {
    // 退出插话：清掉目标。进入插话：只有一个在跑根就直接选中，多个就弹出选择器，
    // 不能默认拿 active_root_id——并发时那只是其中一条，用户想补另一条就发不出去。
    targetPickerOpen = false;
    if (d.targetRoot) d.targetRoot = '';
    else {
      const live = interjectRoots();
      if (live.length > 1) { targetPickerOpen = true; showMenu = false; }
      else d.targetRoot = live[0] || '';
    }
    d.error = '';
  }
  else if ('interjectRoot' in data) { d.targetRoot = data.interjectRoot; targetPickerOpen = false; d.error = ''; }
  else if ('pick' in data) { d.targetRoot = ''; targetPickerOpen = false; showMenu = !showMenu; }
  else if ('mention' in data) { d.targetRoot = ''; targetPickerOpen = false; showMenu = !showMenu; }
  else if ('recipient' in data) { d.ids = [...new Set([...d.ids,data.recipient])]; d.text = d.text.replace(/(?:^|\s)@[^\s@]*$/u,' '); $('#crewInput').value = d.text; showMenu = false; $('#crewInput').focus(); }
  else if ('removeId' in data) d.ids = d.ids.filter(id=>id!==data.removeId);
  else if ('attach' in data) return $('#crewUpload').click();
  else if ('removeFile' in data) d.files = d.files.filter(f=>f.id!==data.removeFile);
  else if ('send' in data) return void send();
  else return;
  renderComposer();
}
export function bindCrewChat() {
  displayTab(CREW_ONLY ? 'crew' : 'tasks');
  // 协作对话是唯一没有标准侧栏入口的视图：页签行就是它的视图顶栏，侧栏入口挂在这里。
  $('#crewExpandSidebar').addEventListener('click',()=>setLeftSidebarCollapsed(false));
  $('#crewOpenSidebar').addEventListener('click',()=>openSidebar());
  $('#taskTab').addEventListener('click',()=>changeTab('tasks')); $('#crewTab').addEventListener('click',()=>changeTab('crew'));
  bindCrewDrop();
  document.addEventListener('naiba:app-view',e=> { if (e.detail.previousView === 'super-agent') resetPage('list'); if (active()) void enter(); });
  $('#crewNew').addEventListener('click',()=>edit(null));
  $('#crewManage').addEventListener('click',()=>{ void openManage(); });
  $('#crewList').addEventListener('click',e=>{ const row = e.target.closest('[data-crew-id]'); if (row) { closeManageModal(); void openCrew(row.dataset.crewId); } });
  $('#crewActions').addEventListener('click',handleAction); $('#crewBody').addEventListener('click',handleAction);
  $('#crewBody').addEventListener('input',e=> {
    if (e.target.id === 'crewMemberFind') { memberFind = String(e.target.value || ''); renderMemberPanelList(); return; }
    // 管理页搜索：只改本地状态并重绘列表，不重读接口。
    if (e.target.id === 'crewManageQuery' && mode === 'manage') {
      manage.q = String(e.target.value || '');
      // 就地重绘列表：保留窄档展开态、⋯ 菜单与多选状态，只换可见行。
      manage.menu = '';
      patchManageList();
      return;
    }
    if (memberId || e.target.id !== 'crewInput') return;
    const d = draft(); d.text = e.target.value;
    targetPickerOpen = false;
    if (d.ids.length || /(?:^|\s)@/u.test(d.text)) d.targetRoot = '';
    showMenu = !d.targetRoot && /(?:^|\s)@[^\s@]*$/u.test(d.text); renderComposer();
  });
  $('#crewBody').addEventListener('change',e=> {
    if (e.target.id === 'crewUpload') { const files = Array.from(e.target.files); e.target.value = ''; void upload(files); return; }
    if (e.target.id === 'crewManageSort' && mode === 'manage') { manage.sort = String(e.target.value || 'recent'); renderManage(); }
  });
  // 管理页行点击已由 handleAction 统一处理（无按钮时落到行展开），这里不再重挂。
  $('#crewBody').addEventListener('keydown',e=> {
    if (e.key === 'Escape' && (showMenu || menuOpen || panelOpen || targetPickerOpen)) { showMenu = menuOpen = panelOpen = targetPickerOpen = false; renderComposer(); renderMenu(); renderMemberPanel(); return; }
    if (e.target.id === 'crewInput' && e.key === 'Enter' && !e.shiftKey && !e.isComposing && !composing && e.keyCode !== 229) { e.preventDefault(); void send(); }
    // 管理页：Esc 收浮层与弹层；改名输入框回车直接保存。
    if (mode === 'manage') {
      if (e.key === 'Escape' && (manage.menu || manage.renamed || manage.deleting.length)) {
        e.preventDefault(); manage.menu = ''; closeManageModal(); renderManage(); return;
      }
      if (e.target.id === 'crewManageName' && e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        const crew = manage.renamed;
        if (crew) void manageRename(crew.id, e.target.value);
        return;
      }
    }
  });
  // 点空白处收起浮层。⋯ 与「+N」自己负责开关，别被这里立刻关掉。
  // 已经因为这次点击重绘过（节点脱离文档）时不算「点空白」。
  document.addEventListener('click',e=> {
    if ((!menuOpen && !panelOpen) || !active()) return;
    if (e.target?.isConnected === false) return;
    if (e.target?.closest?.('#crewMenu,#crewMenuBtn,#crewMemberPanel,#crewMemberMore')) return;
    closeMenus();
  });
  // 浮层重绘后焦点会落回 body，Esc 必须在 document 上收，不能只靠 #crewBody 的委托。
  document.addEventListener('keydown',e=> {
    if (e.key !== 'Escape' || (!menuOpen && !panelOpen)) return;
    closeMenus();
  });
  try {
    globalThis.matchMedia?.('(max-width:700px)')?.addEventListener?.('change',()=>{ if (crew && mode === 'chat') { renderFilters(); renderMenu(); renderMemberPanel(); } });
  } catch (_) { /* 老内核没有 MediaQueryList 事件，忽略 */ }
  watchManageWidth();
}
