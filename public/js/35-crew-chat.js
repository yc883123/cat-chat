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
const drafts = new Map();
let epoch = 0, controller, timer, pollingEpoch, refreshPending = false, disposeSetup, rows = [], selected = '', crew, messages = [], mode = 'list';
let memberId = '', showHandoffs = true, showMenu = false, composing = false;
let memberView = null, nativeCursor = null;
let olderArtifacts = [], latestArtifacts = [], hasOlderArtifacts = false, loadingArtifacts = false;
// Keep the actual chat documents mounted while switching members in this crew.
const memberFrames = new Map();
let runState = null, approvals = new Map(), controlVersion = 0;
const decisionsInFlight = new Map();
const approvalLabels = {allow:'允许这次', trial:'先只跑第 1 段', reject:'不行'};
const approvalStates = {pending:'等待确认',approved:'已批准',running:'正在执行',executing:'正在执行',submitted:'已提交',completed:'执行完成',succeeded:'执行完成',rejected:'已拒绝',expired:'已过期',invalidated:'已失效',stale:'已失效',failed:'执行失败',interrupted:'执行中断',unknown:'执行结果待核对'};
function draft() {
  const key = selected;
  if (!drafts.has(key)) drafts.set(key,{text:'',files:[],ids:[],uploading:0,sending:false,error:''});
  return drafts.get(key);
}
function resetPage(next) {
  epoch++; controller?.abort(); controller = new AbortController(); clearTimeout(timer); disposeSetup?.(); disposeSetup = null;
  runState = null; approvals = new Map(); controlVersion++;
  memberFrames.clear(); nativeCursor = null;
  olderArtifacts = []; latestArtifacts = []; hasOlderArtifacts = loadingArtifacts = false;
  mode = next; messages = []; crew = null; memberId = ''; memberView?.controller.abort(); memberView = null; showMenu = composing = false;
  $('#crewBody').replaceChildren(); $('#crewActions').replaceChildren(); notice('');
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
function renderList() {
  $('#crewList').innerHTML = rows.map(c => `<button class="crew-list-item" data-crew-id="${esc(c.id)}" aria-current="${c.id === selected && mode === 'chat'}"><span class="crew-stack">${c.members.slice(0,3).map(avatar).join('')}</span><span><b>${esc(c.name)}</b><small>${esc(statusName(c.status))} · ${c.members.length} 位成员</small></span></button>`).join('') || '<small>还没有协作对话</small>';
}
const actions = html => { $('#crewActions').innerHTML = `<button data-nav aria-label="打开协作对话列表">☰</button>${html}`; };
function empty() {
  actions(''); $('#crewBody').innerHTML = '<div class="crew-empty"><h2>协作对话</h2><p>从设置中的预设或自建 Agent 里选择成员。</p><button class="crew-primary" data-new>＋ 新建协作对话</button></div>';
}
async function enter() {
  const token = resetPage('list'); actions(''); $('#crewBody').textContent = '正在读取协作对话…';
  try {
    const result = await api('/api/crews',{signal:controller.signal}); if (!current(token)) return;
    rows = result.crews; renderList();
    const id = rows.some(r=>r.id === selected) ? selected : rows[0]?.id;
    if (id) await openCrew(id); else empty();
  } catch (e) { if (current(token)) { notice(e.message); $('#crewBody').innerHTML = '<button data-refresh>重试读取对话</button>'; } }
}
function edit(existing) {
  const token = resetPage('setup'); renderList(); actions(''); if (!sidebarDesktop()) closeSidebar();
  disposeSetup = mountSetup($('#crewBody'), existing, {
    cancel: () => { void enter(); },
    save: async body => {
      const result = await api(existing ? pathFor(existing.id) : '/api/crews',{method:existing ? 'PATCH':'POST',body});
      if (!current(token)) return;
      rows = [result.crew,...rows.filter(r => r.id !== result.crew.id)]; await openCrew(result.crew.id);
    },
  });
}
async function openCrew(id) {
  const token = resetPage('chat'); selected = id; renderList(); actions(''); $('#crewBody').textContent = '正在读取记录…';
  if (!sidebarDesktop()) closeSidebar();
  try {
    const result = await api(pathFor(id),{signal:controller.signal}); if (!current(token)) return;
    crew = result.crew; showHandoffs = !!crew.rules.show_handoffs;
    renderChat(); await poll(token);
  } catch (e) { if (current(token)) { notice(e.message); $('#crewBody').innerHTML = '<button data-refresh>重试读取对话</button>'; } }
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
      if (version !== controlVersion) { refreshPending = true; break; }
      if (page.artifacts) {
        // Preserve already displayed rows when a late result pushes one off the first page.
        const fresh = page.artifacts.items;
        if (olderArtifacts.length) olderArtifacts = mergeArtifacts(latestArtifacts,olderArtifacts);
        latestArtifacts = fresh;
        if (!olderArtifacts.length) hasOlderArtifacts = page.artifacts.more;
        renderArtifacts();
      }
      const cardsChanged = syncApprovals(page.approvals);
      if (page.runtime) {
        showRuntime(page.runtime);
        delay = ['running','queued'].includes(page.runtime.status) ? 900 : 4000;
      }
      const next = page.messages.filter(m => m.crew_id === selected && m.seq > after);
      if (next.length) messages.push(...next);
      const previousCursor = nativeCursor;
      nativeCursor = page.native_cursor ?? nativeCursor;
      const updated = applyNativeUpdates(page.native_updates);
      if (cardsChanged || next.length || updated) renderStream();
      more = (page.has_more && next.length > 0) || (page.native_has_more && nativeCursor !== previousCursor);
    }
    if (current(token) && document.visibilityState !== 'hidden' && memberView?.history) void loadMember(memberView);
    if (current(token)) notice('');
  } catch (e) { if (current(token)) notice(`消息读取失败，将重试。${e.message}`); }
  finally {
    if (pollingEpoch === token) pollingEpoch = null;
    if (current(token)) timer = setTimeout(() => void poll(token),refreshPending ? 0 : delay);
  }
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
function syncApprovals(list) {
  if (!Array.isArray(list)) return false;
  let changed = false;
  for (const card of list) {
    if (!card?.id || (card.crew_id && card.crew_id !== selected)) continue;
    if (JSON.stringify(approvals.get(card.id)) !== JSON.stringify(card)) {
      approvals.set(card.id,card); changed = true;
    }
  }
  return changed;
}
function approvalCard(card) {
  const key = `approval:${selected}:${card.id}`;
  const choices = Array.isArray(card.choices) ? card.choices : [];
  const buttons = choices.filter(k => Object.hasOwn(approvalLabels,k)).map(k => {
    const disabled = decisionsInFlight.get(key)?.busy || (runState?.paused && k !== 'reject');
    return `<button type="button" data-approval="${esc(card.id)}" data-choice="${esc(k)}"${disabled ? ' disabled' : ''}>${approvalLabels[k]}</button>`;
  }).join('');
  const decision = card.choice === 'auto' ? '按工具权限允许' : approvalLabels[card.choice];
  const receipt = decision ? `<small>${esc(decision)} ${esc(time(card.decided_at))}</small>` : '';
  return `<section class="crew-approval" aria-label="工具确认"><strong>${esc(card.summary || '执行前确认')}</strong><pre>${esc(card.detail)}</pre>${receipt}<small>${esc(approvalStates[card.status] || card.status)}</small>${buttons ? `<div class="crew-approval-choices">${buttons}</div>` : ''}</section>`;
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
  const btn = $('#crewPause'); if (!btn) return;
  btn.disabled = !runState || !!decisionsInFlight.get(`pause:${selected}`)?.busy;
  btn.textContent = runState?.paused ? '继续' : '暂停';
  btn.title = runState?.paused ? '继续当前协作' : '暂停后，已提交的操作可以收尾';
}
function showRuntime(runtime) {
  const same = JSON.stringify(runState) === JSON.stringify(runtime);
  runState = runtime;
  refreshControls();
  if (same && $('#crewRunStatus').dataset.member === memberId) return;
  $('#crewRunStatus').dataset.member = memberId;
  const names = (runtime.active_member_ids || []).map(id => crew.members.find(m => m.member_id === id)?.name || id);
  const summary = [runtime.paused ? (names.length ? '已暂停 · 当前步收尾中' : '已暂停') : names.length ? `${names.join('、')}回复中` : statusName(runtime.status)];
  if ($('#crewInput') && crew && mode === 'chat') renderComposer();
  if (runtime.queued_count > 0) summary.push(`${runtime.queued_count} 项排队`);
  const tickets = (runtime.member_queue || []).filter(item => !memberId || item.member_id === memberId);
  const details = $('#crewQueueDetails');
  if (details) {
    details.hidden = tickets.length === 0;
    details.querySelector('summary').textContent = `成员队列（${tickets.length}）`;
    const markup = tickets.map(item => `<li>${esc(crew.members.find(m => m.member_id === item.member_id)?.name || item.member_id)} · ${item.kind === 'direct' ? '直发' : '群指令'} · ${item.status === 'failed' ? esc(item.error) : '已排队'}：${esc(item.preview)}</li>`).join('');
    const list = details.querySelector('ol');
    if (list.dataset.markup !== markup) { list.innerHTML = markup; list.dataset.markup = markup; }
  }
  $('#crewRunStatus').textContent = summary.join(' · ');
  const usage = runtime.usage || {};
  const counts = [];
  if (usage.calls > 0) counts.push(`已调用 ${usage.calls} 次`);
  if (Number.isFinite(usage.input_tokens)) counts.push(`输入 ${usage.input_tokens.toLocaleString()} token`);
  if (Number.isFinite(usage.output_tokens)) counts.push(`输出 ${usage.output_tokens.toLocaleString()} token`);
  $('#crewUsage').textContent = counts.join(' · ') || '暂无调用记录';
  if (crew.status !== runtime.status) {
    crew.status = runtime.status;
    const row = rows.find(item => item.id === crew.id);
    if (row) row.status = runtime.status;
    renderList();
  }
}
function mergeArtifacts(first, rest) {
  return [...new Map([...rest,...first].map(a=>[a.id,a])).values()].sort((a,b)=>b.id-a.id);
}
function renderArtifacts() {
  const host = $('#crewArtifacts');
  if (!host) return;
  const items = mergeArtifacts(latestArtifacts,olderArtifacts);
  const markup = items.map(a=>{
    const member = crew.members.find(m=>m.member_id === a.member_id)?.name || a.member_id;
    const href = `${pathFor(selected)}/artifacts/${encodeURIComponent(a.id)}?token=${encodeURIComponent(state.token || '')}`;
    return `<div class="crew-artifact"><a href="${esc(href)}" download="${esc(a.name)}" title="${esc(a.path)}">${esc(a.name)}</a><small>${esc(member)} · 任务 ${esc(a.task_id.slice(0,8))}</small></div>`;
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
  actions('<button id="crewPause" data-run-control disabled>暂停</button><button data-edit>成员与 API</button><button class="crew-side-toggle" data-side aria-controls="crewSide" aria-expanded="false">成员与产物</button>');
  $('#crewBody').innerHTML = `<div class="crew-chat"><div class="crew-column"><header class="crew-chat-head"><button class="crew-back" data-nav aria-label="返回对话列表">‹</button><h2>${esc(crew.name)}</h2><span id="crewRunStatus" class="crew-badge" role="status">${esc(statusName(crew.status))}</span><div id="crewFilters" class="crew-filters" role="group" aria-label="选择对话"></div><label class="crew-handoffs"><input type="checkbox" role="switch" id="crewShow"${showHandoffs ? ' checked' : ''}>显示交接</label><button data-member-history hidden>协作记录</button></header><details id="crewQueueDetails" hidden><summary></summary><ol></ol></details><section id="crewMemberHost" class="crew-member-host" hidden aria-label="成员对话"><div id="crewMemberStatus" role="status"></div></section><section id="crewArchive" class="crew-log" aria-label="成员协作记录" hidden></section><section id="crewLog" class="crew-log" aria-label="协作记录"></section><div class="crew-compose"><div id="crewMention" class="crew-mention" hidden></div><div class="crew-input-box"><textarea id="crewInput" rows="2" aria-label="协作消息" placeholder="发给组长，或 @ 一位成员"></textarea><div id="crewFiles" class="crew-files"></div><div class="crew-input-actions"><button data-mention aria-label="选择收件人">@ <span>成员</span></button><button data-attach aria-label="添加附件">＋ <span>附件</span></button><input id="crewUpload" type="file" multiple hidden><button data-mode hidden>另发消息</button><span id="crewRecipients"></span><button data-send class="crew-primary">发送</button></div></div></div></div><aside id="crewSide" class="crew-side"><button data-side class="crew-side-toggle">返回对话</button><section><h3>成员与汇报关系</h3>${crew.members.filter(m=>m.reports_to === 'user').map(m => sideMember(m) + crew.members.filter(r=>r.reports_to === m.member_id).map(sideMember).join('')).join('')}</section><section><h3>产物</h3><div id="crewArtifacts"><small>暂无已关联产物</small></div></section><section><h3>用量</h3><small id="crewUsage">暂无调用记录</small></section></aside></div>`;
  $('#crewInput').value = draft().text; $('#crewInput').addEventListener('compositionstart',()=>{composing=true;}); $('#crewInput').addEventListener('compositionend',()=>{composing=false;});
  renderFilters(); renderStream(); renderComposer();
}
function sideMember(m) {
  return `<div class="crew-person ${m.reports_to === 'user' ? '' : 'crew-child'}">${avatar(m)}<span><b>${esc(m.name)}</b><small>${esc(routeName(m))}</small></span><small>${m.reports_to === 'user' ? '组长' : '组员'}</small></div>`;
}
function switchMember(id) {
  if (!crew || memberId === id || (id && !crew.members.some(m => m.member_id === id))) return;
  memberView?.controller.abort();
  memberId = id;
  const view = id ? {id,crewId:selected,controller:new AbortController(),cursor:0,items:new Map(),history:false} : null;
  memberView = view;
  showMenu = composing = false;
  $('#crewLog').hidden = !!id;
  $('.crew-compose').hidden = !!id;
  $('#crewShow').closest('label').hidden = !!id;
  $('[data-member-history]').hidden = !id;
  $('[data-member-history]').textContent = '协作记录';
  $('#crewMemberHost').hidden = !id;
  $('#crewArchive').hidden = true;
  $('#crewArchive').replaceChildren();
  $('.crew-chat').classList.toggle('crew-member-open', !!id);
  for (const [key, frame] of memberFrames) frame.hidden = key !== id;
  renderFilters(); renderComposer();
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
  $('[data-member-history]').textContent = view.history ? '返回成员对话' : '协作记录';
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
function renderFilters() {
  $('#crewFilters').innerHTML = [['',memberId ? '返回群聊' : '群聊'],...crew.members.map(m=>[m.member_id,m.name])].map(([id,n])=>`<button data-filter="${esc(id)}" aria-pressed="${id === memberId}">${esc(n)}</button>`).join('');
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
  if (memberId) return;
  const log = $('#crewLog'), pinned = log.scrollHeight - log.scrollTop - log.clientHeight < 75;
  const old = new Map(Array.from(log.children).map(el => [el.dataset.mid, el]));
  let n = 0;
  for (const m of messages) {
    if (!showHandoffs && isHandoff(m)) continue;
    // 内部历史查询是模型自己的动作，结果只回模型；群聊不展示这条记录。
    if (m.kind === 'assistant' && isHistoryAction(m.content)) continue;
    let row = old.get(m.id); old.delete(m.id);
    const card = messageApproval(m);
    const signature = JSON.stringify([
      m.nativeVersion || 0,
      String(m.content || '').length,
      (m.attachments || []).length,
      m.metadata?.delivery_note || '',
      m.member_snapshot || null,
      card ? [card,runState?.paused,!!decisionsInFlight.get(`approval:${selected}:${card.id}`)?.busy] : null,
    ]);
    if (!row) { row = document.createElement('article'); row.dataset.mid = m.id; row.className = 'crew-message' + (m.sender_id === 'user' ? ' crew-user' : '') + (isHandoff(m) ? ' crew-internal' : ''); }
    if (row.dataset.approvalState !== signature) {
      const opened = [...row.querySelectorAll('details')].map(d=>d.open);
      row.replaceChildren(messageCard(m,card));
      [...row.querySelectorAll('details')].forEach((d,i)=>{ if (opened[i]) d.open=true; });
      row.dataset.approvalState = signature;
    }
    if (log.children[n] !== row) log.insertBefore(row,log.children[n] || null); n++;
  }
  old.forEach(el => el.remove());
  if (!n) log.innerHTML = `<p class="crew-muted">还没有协作记录。</p>`;
  if (pinned) log.scrollTop = log.scrollHeight;
}
function messageCard(m, card = messageApproval(m)) {
  const user = m.sender_id === 'user', person = m.member_snapshot || {};
  const name = user ? '我' : m.sender_id === 'system' ? '系统' : person.name || m.sender_id;
  const role = person.reports_to === 'user' ? '组长' : person.reports_to ? `组员 · 向 ${person.reports_to_name || person.reports_to} 汇报` : '';
  const recipientNames = m.recipient_ids?.map(id => person.recipient_names?.[id] || id).join('、');
  const handoffLabel = ({assign:'派活',deliver:'交付',accept:'通过',return:'退回修改'})[m.metadata?.action] || '交接';
  const dto = m.native_message || {role:user ? 'user' : 'assistant',content:m.content,created_at:m.created_at,metadata:{}};
  const files = (m.attachments || []).filter(a => a.id).map(a => ({name:a.name, source:new URL(
    `${pathFor(m.crew_id)}/uploads/${encodeURIComponent(a.id)}?token=${encodeURIComponent(state.token)}`,location.href).href}));
  const meta = {...dto.metadata};
  if (!meta.attachments?.length && files.length) meta.attachments = files;
  const row = messageElement({...dto, role:user ? 'user' : 'assistant', metadata:meta},false,{crewAuthor:{...person,name}});
  const info = [role,routeName(person),isHandoff(m) ? `→ ${recipientNames} · ${handoffLabel}` : ''].filter(Boolean).join(' · ');
  if (info) row.querySelector('.message-header')?.insertAdjacentHTML('beforeend',`<small class="crew-message-context">${esc(info)}</small>`);
  const body = row.querySelector('.message-body');
  if (m.metadata?.delivery_note) body?.insertAdjacentHTML('beforeend',`<small>${esc(m.metadata.delivery_note)}</small>`);
  if (card) body?.insertAdjacentHTML('beforeend', approvalCard(card));
  return row;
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
function renderComposer() {
  const d = draft(), picked = resolveRecipients(d.text,crew.members,d.ids);
  if (!$('#crewInput')) return;
  const to = picked.ids?.length ? crew.members.filter(m => picked.ids.includes(m.member_id)) : crew.members.filter(m=>m.reports_to==='user');
  const root = d.targetRoot ?? '';
  const interject = !!root;
  const stale = interject && !!runState && root !== runState.active_root_id;
  const modeBtn = $('[data-mode]');
  modeBtn.hidden = !runState?.active_root_id && !interject;
  modeBtn.textContent = interject ? '另发消息' : '改为插话';
  modeBtn.disabled = d.sending || !!d.files.length || !!d.ids.length || !!d.uploading;
  $('[data-mention]').disabled = interject || d.sending;
  $('[data-attach]').disabled = interject || d.sending;
  $('#crewInput').placeholder = interject
    ? '补充当前任务的要求，下步生效'
    : (runState?.active_root_id ? '当前任务结束后处理；需要插话点「改为插话」' : '发给组长，或 @ 一位成员');
  const recipients = $('#crewRecipients');
  const addressed = to.map(m => m.name).join('、');
  const correctionError = interject && (stale ? '原任务已结束，可另发消息。' : d.text.length > 8000 ? '插话最多 8000 字。' : '');
  recipients.textContent = correctionError || (interject
    ? '插话 · 下步生效'
    : (picked.error || `${d.files.length ? '附件原件发给' : '发给'}${picked.ids?.length ? '' : '组长'}：${addressed}`));
  recipients.title = '群聊文字和附件名可供全组查阅，原件只随任务发给收件人。';
  $('#crewFiles').innerHTML = d.ids.map(id=>`<button data-remove-id="${esc(id)}">@${esc(crew.members.find(m=>m.member_id===id)?.name || id)} ×</button>`).join('') + d.files.map(f => `<button data-remove-file="${esc(f.id)}">${esc(f.name)} ×</button>`).join('') + (d.uploading ? `<small>正在上传 ${d.uploading} 个文件</small>` : '') + (d.error ? `<small role="alert">${esc(d.error)}</small>` : '');
  $('#crewInput').disabled = d.sending;
  $('[data-send]').textContent = interject ? '插话' : '发送';
  $('[data-send]').disabled = !!(correctionError || (!interject && picked.error) || d.sending || d.uploading || (!d.text.trim() && !d.files.length));
  if (interject) showMenu = false;
  $('#crewMention').hidden = !showMenu;
  if (showMenu) $('#crewMention').innerHTML = crew.members.map(m => `<button data-recipient="${esc(m.member_id)}">${avatar(m)}<span><b>${esc(m.name)}</b><small>${m.reports_to === 'user' ? '组长' : '组员'} · ${esc(routeName(m))} · ${esc(m.member_id)}</small></span></button>`).join('');
}
async function send() {
  if (memberId) return;
  const d = draft(), token = epoch, id = selected, picked = resolveRecipients(d.text,crew.members,d.ids);
  const root = d.targetRoot ?? '';
  if (composing || d.sending || d.uploading || (!root && picked.error) || (!d.text.trim() && !d.files.length)) return;
  if (root && (root !== runState?.active_root_id || d.files.length || d.ids.length || d.text.length > 8000)) return;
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
function handleAction(e) {
  const el = e.target.closest('button'); if (!el || !active()) return;
  const data = el.dataset;
  if ('nav' in data) { if (sidebarDesktop()) setLeftSidebarCollapsed(false); else openSidebar(); return; }
  if ('new' in data) return edit(null);
  if ('olderArtifacts' in data) return void moreArtifacts();
  if ('refresh' in data) return void enter();
  if (!crew || mode !== 'chat') return;
  if ('runControl' in data) return void control(runState?.paused ? 'resume' : 'pause');
  if ('approval' in data) {
    const card = approvals.get(data.approval);
    if (card) void control('',card,data.choice);
    return;
  }
  if ('edit' in data) return edit(crew);
  if ('side' in data) { const opened = $('#crewSide').classList.toggle('crew-open'); $('#crewActions [data-side]')?.setAttribute('aria-expanded',String(opened)); return; }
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
  if ('mode' in data) { d.targetRoot = d.targetRoot ? '' : (runState?.active_root_id || ''); d.error = ''; }
  else if ('mention' in data) { d.targetRoot = ''; showMenu = !showMenu; }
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
  $('#taskTab').addEventListener('click',()=>changeTab('tasks')); $('#crewTab').addEventListener('click',()=>changeTab('crew'));
  bindCrewDrop();
  document.addEventListener('naiba:app-view',e=> { if (e.detail.previousView === 'super-agent') resetPage('list'); if (active()) void enter(); });
  $('#crewNew').addEventListener('click',()=>edit(null));
  $('#crewList').addEventListener('click',e=>{ const row = e.target.closest('[data-crew-id]'); if (row) void openCrew(row.dataset.crewId); });
  $('#crewActions').addEventListener('click',handleAction); $('#crewBody').addEventListener('click',handleAction);
  $('#crewBody').addEventListener('input',e=> {
    if (memberId || e.target.id !== 'crewInput') return;
    const d = draft(); d.text = e.target.value;
    if (d.ids.length || /(?:^|\s)@/u.test(d.text)) d.targetRoot = '';
    showMenu = !d.targetRoot && /(?:^|\s)@[^\s@]*$/u.test(d.text); renderComposer();
  });
  $('#crewBody').addEventListener('change',e=> { if (e.target.id === 'crewShow') { showHandoffs = e.target.checked; renderStream(); } if (e.target.id === 'crewUpload') { const files = Array.from(e.target.files); e.target.value = ''; void upload(files); } });
  $('#crewBody').addEventListener('keydown',e=> { if (showMenu && e.key === 'Escape') { showMenu = false; renderComposer(); return; } if (e.target.id === 'crewInput' && e.key === 'Enter' && !e.shiftKey && !e.isComposing && !composing && e.keyCode !== 229) { e.preventDefault(); void send(); } });
}
