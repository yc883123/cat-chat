// 组队草稿只活在这一张表单。目录请求按成员和供应商计代，切行不共享选中值。
import { api, state, escapeHtml, onProvidersChanged, agentAvatarSrc, agentAvatarEmoji } from './01-core.js';
import { loadModelCatalog } from './07-models-agents.js';

const esc = v => escapeHtml(String(v ?? ''));
const profiles = () => state.bootstrap?.model_profiles || state.bootstrap?.providers || [];
export const requestId = () => globalThis.crypto?.randomUUID?.() || `crew-${Date.now()}-${Math.random().toString(36).slice(2)}`;
export function avatar(member) {
  const name = member?.name || member?.member_id || '我';
  const color = Array.from(name).reduce((hash, ch) => hash + ch.codePointAt(0), 0) % 5;
  const src = agentAvatarSrc(member);
  return `<span class="crew-avatar crew-color-${color}" aria-hidden="true">${src ? `<img src="${esc(src)}" alt="">` : esc(agentAvatarEmoji(member) || Array.from(name)[0])}</span>`;
}
export function hierarchyError(rows) {
  if (!rows.length) return '请至少勾选一位成员。';
  const byId = new Map(rows.map(r => [r.member_id, r]));
  for (const member of rows) {
    const seen = new Set([member.member_id]);
    let parent = member.reports_to;
    while (parent) {
      if (seen.has(parent)) return '汇报关系形成了循环。请让至少一位组长直接向你汇报。';
      const next = byId.get(parent);
      if (!next) return '汇报对象未加入本次对话，请重新选择。';
      seen.add(parent); parent = next.reports_to;
    }
  }
  return rows.some(r => byId.get(r.reports_to)?.reports_to) ? '只支持两层汇报，组员请选择直接向你汇报的组长。' : '';
}
export function orgTree(rows) {
  const node = r => `<span class="crew-org-node">${avatar(r)}<span><b>${esc(r.name)}</b><small>${r.reports_to ? '组员' : '组长'}</small></span></span>`;
  const branch = leader => {
    const children = rows.filter(r => r.reports_to === leader.member_id);
    return `<div class="crew-branch">${node(leader)}${children.length ? `<div class="crew-level">${children.map(node).join('')}</div>` : ''}</div>`;
  };
  return `<div class="crew-org"><b class="crew-org-node">你</b><div class="crew-level">${rows.filter(r => !r.reports_to).map(branch).join('')}</div></div>`;
}
// 名称留空时的默认名：一位组长独占用「X 的协作对话」，有组员或多位组长用「X 等 N 位的协作对话」。
// 组长口径与 orgTree 一致（reports_to 为空）；总长远小于后端 160 字上限。
export function defaultCrewName(selected) {
  if (!selected.length) return '协作对话';
  const leader = selected.find(r => !r.reports_to) || selected[0];
  const name = Array.from(leader.name || leader.member_id || '组长').slice(0, 24).join('');
  return selected.length === 1 ? `${name} 的协作对话` : `${name} 等 ${selected.length} 位的协作对话`;
}
const RULES = [
  ['show_handoffs','显示成员间的交接','在对话里查看派活、交付与退回。'],
  ['ask_before_execute','执行前先问我','审批、自动权限的成员执行工具前先确认；完全权限的成员直接执行。'],
  ['wait_after_review','组长审完后等我确认','审核完先等你决定是否继续。'],
];
const MEMBER_POLICY = [
  ['permission_mode', '权限', [['confirm','审批'],['auto','自动'],['full','完全']]],
  ['reasoning_effort', '思考强度', [['auto','跟随 API'],['off','关闭'],['low','低'],['medium','中'],['high','高']]],
];
const options = (items, value) => items.map(([v,n]) => `<option value="${esc(v)}"${v === value ? ' selected' : ''}>${esc(n)}</option>`).join('');

export function mountSetup(root, existing, { save, cancel }) {
  const controller = new AbortController();
  const { signal } = controller;
  const rules = Object.fromEntries(RULES.map(([key], i) => [key,existing?.rules?.[key] ?? i !== 2]));
  let rows = [], saving = false, fingerprint = '', submitId, ready = false, error = '';
  root.innerHTML = `<div class="crew-setup"><div class="crew-setup-main"><div class="crew-setup-head"><button type="button" class="crew-setup-back" data-back aria-label="返回" title="返回"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 6l-6 6 6 6"></path></svg></button><div><h2>${existing ? '成员与 API' : '新建协作对话'}</h2><p>选择这次参加的 Agent，指定汇报对象和每位成员使用的模型。</p></div></div><label>对话名称<input id="crewName" maxlength="160" placeholder="给这次协作起个名字" value="${esc(existing?.name)}"></label><div><h3>选择成员</h3><div class="crew-table" id="crewRows">正在读取 Agent…</div></div><div><h3>对话规则</h3>${RULES.map(([k,label,hint]) => `<label class="crew-switch"><input type="checkbox" role="switch" data-rule="${k}" ${rules[k] ? 'checked' : ''}><span>${label}<small>${hint}</small></span></label>`).join('')}</div></div><aside class="crew-setup-side"><h3>这样组出来的上下级</h3><div id="crewOrg"></div><div class="crew-warning" id="crewSetupError" role="alert" hidden></div><p class="crew-note">不 @ 时，消息发给所有组长。成员可以查阅群聊文字，相关内容会发给该成员使用的模型。全组可见附件名，原件只随对应任务提供给收件人。</p><div class="crew-buttons"><button data-cancel>取消</button><button class="crew-primary" data-save disabled>${existing ? '保存成员配置' : '建好，开始对话'}</button></div></aside></div>`;
  const find = selector => root.querySelector(selector);
  const chosen = () => rows.filter(r => r.selected);
  function validate() {
    const selected = chosen();
    const graphError = hierarchyError(selected);
    const modelError = selected.some(r => r.missing || !profiles().some(p => p.model_key === r.model_key) || !r.models.includes(r.model_name));
    const missing = selected.find(r => r.missing);
    const message = error || (ready && graphError) || (missing ? `「${missing.name}」已从设置删除，请取消勾选后再保存。` : '');
    const nameInput = find('#crewName');
    nameInput.disabled = saving;
    // 名称可以留空：留空就按勾选的成员自动生成，提示里直接写出会用到的名字。
    nameInput.placeholder = existing?.name ? '留空则沿用现在的名称' : `留空则用「${defaultCrewName(selected)}」`;
    for (const control of root.querySelectorAll('[data-rule], [data-cancel], [data-back]')) control.disabled = saving;
    find('#crewSetupError').textContent = message;
    find('#crewSetupError').hidden = !message;
    find('#crewOrg').innerHTML = orgTree(graphError ? [] : selected);
    find('[data-save]').disabled = saving || !ready || !!graphError || modelError;
  }
  function renderRows() {
    if (signal.aborted) return;
    const selected = chosen();
    const head = '<div class="crew-row crew-table-head"><span></span><b>Agent</b><b>向谁汇报</b><b>API 供应商</b><b>模型</b></div>';
    find('#crewRows').innerHTML = rows.length ? head + rows.map(r => {
      const disabled = r.selected && !saving ? '' : ' disabled';
      const possible = selected.filter(other => other !== r).map(other => [other.member_id, other.name]);
      if (r.reports_to && !possible.some(([id]) => id === r.reports_to)) possible.push([r.reports_to,'原汇报对象未选']);
      return `<div class="crew-row ${r.selected ? '' : 'crew-off'}" data-row="${esc(r.member_id)}"><input type="checkbox" data-field="selected" aria-label="选择 ${esc(r.name)}"${r.selected ? ' checked' : ''}${saving ? ' disabled' : ''}><div class="crew-who">${avatar(r)}<span><b>${esc(r.name)}</b><small>${esc(r.summary)}</small></span></div><label><small>向谁汇报</small><select data-field="reports_to" aria-label="${esc(r.name)} 向谁汇报"${disabled}>${options([['','直接向我汇报（组长）'], ...possible], r.reports_to)}</select></label><label><small>API 供应商</small><select data-field="model_key" aria-label="${esc(r.name)} API 供应商"${disabled}>${options([['','请选择供应商'],...profiles().map(p => [p.model_key,p.name || p.model_key])], r.model_key)}</select></label><label><small>模型</small><select data-field="model_name" aria-label="${esc(r.name)} 模型"${disabled || (!r.models.length ? ' disabled' : '')}>${options([['',r.loading ? '正在读取目录…' : r.modelError || '请选择模型'],...r.models.map(m=>[m,m])], r.model_name)}</select>${r.selected && r.model_key && !r.models.length && !r.loading ? '<button type="button" data-retry>重试目录</button>' : ''}</label><div class="crew-row-policy">${MEMBER_POLICY.map(([key,label,values]) => `<label><small>${label}</small><select data-field="${key}" aria-label="${esc(r.name)} ${label}"${disabled}>${options(values,r[key])}</select></label>`).join('')}</div></div>`;
    }).join('') : '<p>暂无可选 Agent，请先到设置中添加。</p>';
    validate();
  }
  async function catalog(r, preferred = '', force = false) {
    const generation = ++r.generation, key = r.model_key;
    r.model_name = ''; r.models = []; r.modelError = ''; r.loading = !!key;
    renderRows(); if (!key) return;
    try {
      const models = await loadModelCatalog(key,{force});
      if (signal.aborted || r.generation !== generation) return;
      r.models = models.map(m => typeof m === 'string' ? m : m.id).filter(Boolean);
      const wanted = preferred || profiles().find(p => p.model_key === key)?.model;
      r.model_name = r.models.includes(wanted) ? wanted : r.models[0] || '';
      if (!r.models.length) r.modelError = '目录没有可用模型';
    } catch (e) { if (r.generation === generation) r.modelError = '读取失败：' + e.message; }
    finally { if (!signal.aborted && r.generation === generation) { r.loading = false; renderRows(); } }
  }
  async function load() {
    try {
      const {agents} = await api('/api/agents',{signal});
      if (signal.aborted) return;
      rows = (agents || []).map(a => {
        const old = existing?.members?.find(m => m.agent_id === a.id);
        return {member_id:old?.member_id || a.id, agent_id:a.id,name:a.name,avatar:a.avatar,summary:a.system_prompt?.slice(0,55) || `${a.skill_ids?.length || 0} 个 Skill`,selected:!!old,reports_to:old?.reports_to === 'user' ? '' : old?.reports_to || '',model_key:old?.model_key || state.bootstrap?.default_model_key || profiles()[0]?.model_key || '',model_name:old?.model_name || '',permission_mode:old?.permission_mode || 'confirm',reasoning_effort:old?.reasoning_effort || 'auto',models:[],generation:0};
      });
      for (const old of existing?.members || []) {
        if (!rows.some(r => r.agent_id === old.agent_id)) rows.push({...old, reports_to:old.reports_to === 'user' ? '' : old.reports_to, missing:true, summary:'此 Agent 已删除', selected:true, models:[],generation:0});
      }
      ready = true; error = ''; renderRows();
      for (const r of chosen().filter(r => !r.missing)) void catalog(r,r.model_name);
    } catch (e) { if (!signal.aborted) { find('#crewRows').innerHTML = '<button data-reload>重试读取 Agent</button>'; error = e.message; validate(); } }
  }
  root.addEventListener('change', event => {
    const el = event.target;
    if (el.dataset.rule) { rules[el.dataset.rule] = el.checked; return; }
    const r = rows.find(row => row.member_id === el.closest('[data-row]')?.dataset.row);
    if (!r || saving) return;
    error = '';
    if (el.dataset.field === 'selected') {
      r.selected = el.checked;
      if (r.selected && !r.models.length) { if (!existing && !r.reports_to) r.reports_to = chosen().find(other => other !== r && !other.reports_to)?.member_id || ''; void catalog(r); }
    } else if (el.dataset.field === 'model_key') { r.model_key = el.value; void catalog(r); }
    else if (el.dataset.field === 'model_name') r.model_name = el.value;
    else if (MEMBER_POLICY.some(([key]) => key === el.dataset.field)) r[el.dataset.field] = el.value;
    else if (el.dataset.field === 'reports_to') r.reports_to = el.value;
    renderRows();
  },{signal});
  find('#crewName').addEventListener('input',validate,{signal});
  root.addEventListener('click',async event => {
    if (saving) return;
    if (event.target.closest('[data-cancel]')) return cancel();
    if (event.target.closest('[data-back]')) return cancel();
    if (event.target.closest('[data-reload]')) return load();
    if (event.target.closest('[data-retry]')) return catalog(rows.find(r => r.member_id === event.target.closest('[data-row]').dataset.row),'',true);
    if (!event.target.closest('[data-save]') || find('[data-save]').disabled) return;
    const members = chosen().map(({agent_id,reports_to,model_key,model_name,permission_mode,reasoning_effort}) => ({agent_id,permission_mode,reasoning_effort,reports_to:reports_to || 'user',model_key,model_name,provider_id:profiles().find(p=>p.model_key === model_key)?.id}));
    const body = {name:find('#crewName').value.trim() || existing?.name || defaultCrewName(chosen()), members,rules:{...rules}};
    if (existing) body.expected_revision = existing.revision;
    const signature = JSON.stringify(body);
    if (fingerprint !== signature) { submitId = requestId(); fingerprint = signature; }
    saving = true; renderRows();
    try { await save({...body,request_id:submitId}); }
    catch (e) { error = e.message; }
    finally { if (!signal.aborted) { saving = false; renderRows(); } }
  },{signal});
  const unsubscribe = onProvidersChanged(() => {
    for (const row of rows) {
      if (!profiles().some(p=>p.model_key === row.model_key)) row.model_key = '';
      if (row.selected) void catalog(row,row.model_name);
    }
    renderRows();
  });
  void load();
  return () => { controller.abort(); unsubscribe(); };
}
