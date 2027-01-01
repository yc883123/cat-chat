"""主对话模式：离线执行前端的真实模式、创建、窗口恢复和参数逻辑。"""
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ChatModeUiTests(unittest.TestCase):
    def run_js(self, test):
        result = subprocess.run(
            [shutil.which('node'), '-'], input=HARNESS + '\n(async () => {\n' + test
            + '\n})().catch(e => { console.error(e); process.exitCode = 1; });',
            text=True, encoding='utf-8', cwd=ROOT, capture_output=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_preference_is_separate_from_conversation_and_survives_reload(self):
        self.run_js(r"""
load('08a-chat-mode');
const smart = $('#smart'), pro = $('#pro');
smart.dataset.chatModeChoice = 'smart'; pro.dataset.chatModeChoice = 'pro';
ctx.$$ = () => [smart, pro];
const old = {id:'old', agent_id:'custom', enabled_tool_ids:['read_file']};
state.conversations = [old]; state.conversationId = old.id;
state.chatRunId = 'running'; state.pendingFiles = [{path:'attached'}];
$('#messageInput').value = 'draft';
ctx.bindChatMode(noop);
assert.equal(state.chatModePreference, 'smart');
assert.equal(state.smartConversation, false, '缺省 chat_mode 的旧会话仍为专业');
assert.match($('#chatModeNote').textContent, /当前对话沿用专业模式/);
assert.equal($('#chatModeLabel').textContent, '专业对话');
ctx.markChatModeFirstVisit(true);
assert.equal($('#chatModeUpgrade').hidden, false);
pro.click();
assert.equal($('#chatModeUpgrade').hidden, true);
assert.equal($('#chatModeNote').hidden, true);
assert.equal(storage.get('naibaChatMode'), 'pro');
state.chatModePreference = 'smart'; ctx.bindChatMode(noop); ctx.markChatModeFirstVisit(true);
assert.equal(state.chatModePreference, 'pro');
assert.equal($('#chatModeUpgrade').hidden, true, '刷新不再提示');
old.chat_mode = 'smart'; document.dispatchEvent({type:'naiba:conversation-changed'});
assert.equal(state.smartConversation, true);
assert.match($('#chatModeNote').textContent, /当前对话沿用智能模式/);
mobile.matches = true; smart.click();
assert.equal($('#chatModeLabel').textContent, '智能模式');
assert.equal($('#openAuxChats').parentNode, $('#smartMoreMenu'));
assert.equal($('#reloadPage').parentNode, $('#smartMoreMenu'));
pro.click();
assert.equal($('#openAuxChats').parentNode, $('.topbar-actions'));
assert.equal($('#messageInput').value, 'draft'); assert.equal(state.chatRunId, 'running');
assert.equal(state.pendingFiles[0].path, 'attached'); assert.equal($('#messages').scrollTop, 120);
assert.deepEqual(old, {id:'old', chat_mode:'smart', agent_id:'custom', enabled_tool_ids:['read_file']});
assert.equal(requests.length, 0); assert.equal(notices.length, 0, '模式切换不弹遮挡操作的 toast');
storage.clear(); ctx.markChatModeFirstVisit(false); ctx.markChatModeFirstVisit(true);
assert.equal($('#chatModeUpgrade').hidden, true, '首次 API 引导后不补发升级提示');
""")

    def test_smart_creation_skips_previous_agent_preset_but_preserves_manual_references(self):
        self.run_js(r"""
load('08-conversations', 'let openGeneration', 'let listRevision');
load('08-conversations', 'export async function createConversation(', 'export async function openConversation(');
load('13-skill-refs', 'export function skillList()', 'export function highlightSkillRefsHtml(');
load('13-skill-refs', 'let presetRefs', '// 镜像层（可见文字）');
load('13-skill-refs', 'export function prefillPresetSkillsInComposer(', 'export function parseSkillReferences(');
load('08a-chat-mode'); ctx.bindChatMode(noop);
state.bootstrap.default_agent_id = 'custom';
state.bootstrap.agents = [{id:'master',skill_ids:['master']}, {id:'custom',skill_ids:['preset']}];
state.bootstrap.skills = [{id:'preset',ref:'preset'}, {id:'manual',ref:'manual'}, {id:'master',ref:'master'}];
const input = $('#messageInput');
// 无 ID 首发走真实发送入口；新建后模拟尚未确认目标状态，停在发送给模型之前。
load('11-run-stream','export async function sendChatMessage(', 'export { SKILL_SCRIPT_RULES }');
Object.assign(ctx,{guardGoalChat:()=>false, goalBlocksChat:()=>Boolean(state.conversationId),
  attachmentChips:()=>[], folderChips:()=>[], composerModelIsValidated:()=>true, pendingConversationModelSave:noop});
input.value='首条消息'; await ctx.sendChatMessage();
assert.equal(requests[0].path,'/api/conversations'); assert.equal(requests[0].method,'POST');
assert.equal(requests[0].body.chat_mode,'smart'); assert.equal(requests[0].body.agent_id,'master');
input.value='';
state.chatModePreference = 'pro';
await ctx.createConversation('', '', true);
assert.equal(requests[1].body.chat_mode,'pro'); assert.equal(requests[1].body.agent_id,'custom');
assert.equal(input.value, '/preset ');
input.value += '/manual 保留手写内容'; ctx.renderInputMirror();
state.chatModePreference = 'smart';
await ctx.createConversation('workspace','dir',true);
assert.equal(requests[2].body.workspace_group, 'workspace');
assert.equal(requests[2].body.agent_id,'master'); assert.equal(requests[2].body.chat_mode,'smart');
assert.equal(input.value, '/manual 保留手写内容');
assert.equal(state.bootstrap.default_agent_id, 'custom');
input.value = '/preset 这是手写引用'; ctx.renderInputMirror();
assert.equal(ctx.withoutAgentPresets(input.value), input.value);
state.memberConversationId = 'crew'; assert.equal(await ctx.createConversation(), false);
assert.equal(state.smartConversation, false); assert.equal(requests.length,3);
""")

    def test_reset_branch_shows_agent_in_smart_ui_only_until_it_is_frozen(self):
        self.run_js(r"""
load('08a-chat-mode'); load('07-models-agents', 'export function applyConversationAgent(');
mobile.matches=true; storage.set('naibaChatMode','smart');
ctx.bindChatMode(noop); ctx.renderSkills=noop;
const select=$('#agentSelect'); select.options=[{value:'reader'}];
const conv={id:'branch',chat_mode:'pro',agent_id:'reader', enabled_tool_ids:[]};
state.bootstrap.agents=[{id:'reader',name:'限读'}];
state.conversations=[conv]; state.conversationId=conv.id;
function update(expected){
  ctx.applyConversationAgent(conv); document.dispatchEvent({type:'naiba:conversation-changed'});
  assert.equal(document.body.dataset.branchAgentPick,String(expected));
  assert.equal(document.body.dataset.chatMode,'smart'); assert.equal(storage.get('naibaChatMode'),'smart');
}
update(false); conv.branched_from_id='source'; update(true); assert.equal(select.disabled,false);
conv.enabled_tool_ids=['read_file']; update(false); assert.equal(select.disabled,true);
conv.chat_mode='smart'; conv.enabled_tool_ids=[]; update(false); assert.equal(select.disabled,true);
assert.equal(requests.length,0);
""")

    def test_professional_ui_shows_a_frozen_smart_agent_without_custom_defaults(self):
        self.run_js(r"""
load('07-models-agents', 'export function applyConversationAgent(');
load('07-models-agents', 'function currentAbilityAgent(', 'function appendAbilityCan(');
load('08-conversations', 'export function currentAgentFixedSkillIds()', 'export function effectiveSkillIds(');
state.bootstrap.agents=[{id:'master',name:'自定义身份',skill_ids:['custom'],tool_scope:['custom_tool']}];
state.chatModePreference='pro'; state.conversationId='c';
const conv={id:'c',chat_mode:'smart',agent_id:'master',enabled_tool_ids:['read_file']};
state.conversations=[conv];
const select=$('#agentSelect'); select.options=[{value:'master'}]; ctx.renderSkills=noop;
ctx.applyConversationAgent(conv);
assert.equal(select.disabled,true); assert.equal($('#agentAbilityEditTools').disabled,true);
assert.match(select.options[0].textContent,/智能/); assert.equal(ctx.currentAgentFixedSkillIds().length,0);
assert.deepEqual([...ctx.currentAbilityAgent().agent.tool_scope],['read_file']);
await ctx.saveAgentSelection(); assert.equal(requests.length,0);
delete conv.chat_mode; conv.enabled_tool_ids=[]; ctx.applyConversationAgent(conv);
assert.equal(select.disabled,false); assert.equal(select.options[0].textContent,'自定义身份');
assert.deepEqual([...ctx.currentAgentFixedSkillIds()],['custom']);
""")

    def test_full_smart_window_can_send_and_professional_keeps_warnings_and_lock(self):
        self.run_js(r"""
load('03-media', 'export function setContextUsage(', 'export function positionContextUsagePopover(');
load('12-chat-input', 'export function clearCompactionIndicator(', 'function handleUsageEvent(');
load('04-messages', 'export function compactionCardElement(', 'export function compactionAfter(');
state.conversationId = 'c'; state.messages = [{id:'m'}];
state.conversations = [{id:'c', chat_mode:'smart'}]; state.chatModePreference = 'pro';
state.bootstrap.settings = {context_warning_percent:60,auto_compaction:{mode:'off'}};
$('#messageInput').value = 'continue';
const usage = {model_key:'fake',context_limit:100,context_limit_source:'configured',context_tokens:85};
ctx.setContextUsage(usage); assert.equal(ctx.pendingContextWarning(), null);
state.chatBusy = true; ctx.setContextUsage(usage);
assert.equal($('#contextWarningDialog').open, false);
const eventContext = {row:node(), setActivity:noop};
ctx.handleCompactionEvent({action:'compacted'}, eventContext);
assert.equal(notices.length, 0);
ctx.handleCompactionEvent({action:'compacted',generator:'local-recovery'}, eventContext);
assert.match(notices.pop(), /应急恢复/);
ctx.handleCompactionEvent({action:'failed', message:'未完成'}, eventContext);
assert.match(notices.pop(), /未完成/);
state.chatBusy = false; ctx.setContextUsage({...usage,context_tokens:100});
assert.equal($('#contextRecovery').hidden,false);
for (const id of ['#sendButton','#messageInput','#attachButton']) assert.equal($(id).disabled,false);
state.chatModePreference = 'smart'; delete state.conversations[0].chat_mode;
ctx.setContextUsage(usage); assert.equal(ctx.pendingContextWarning().percent,85);
ctx.setContextUsage({...usage,context_tokens:100});
for (const id of ['#sendButton','#messageInput','#attachButton']) assert.equal($(id).disabled,true);
const card = generator => ctx.compactionCardElement({id:'m', metadata:{trace_view:{generator,summary:'excerpt'}}}).innerHTML;
assert.match(card('local-recovery'), /应急恢复/); assert.match(card('smart-summary'), /当前模型/);
assert.match(card('responses-v2'), /本地工作摘录/); assert.match(card('responses-v2'), /data-cancel-compaction/);
""")

    def test_runtime_and_model_overrides_preserve_independent_booleans(self):
        self.run_js(r"""
load('09-settings', 'function fillModelOverrideFields(', 'function updateModelOverrideDisplayName(');
load('09-settings', 'export async function saveRuntimeSettings(', 'export async function saveWorkspaceSettings(');
const checkbox = $('#modelOverrideNativeCompaction'); $('#modelOverrideModel').value='m';
ctx.modelOverrideSession={provider:{request_format:'codex_responses'},existingOverrides:{m:{native_compaction:true}}};
ctx.fillModelOverrideFields({native_compaction:true});
assert.equal(checkbox.checked,true); assert.equal($('#modelOverrideNativeField').hidden,false);
$('#modelOverrideTemperature').value='0.3';
assert.equal(ctx.collectModelOverrideFormValue().override.native_compaction,true);
checkbox.checked=false; assert.equal(ctx.collectModelOverrideFormValue().override.native_compaction,false);
load('09-settings', 'export function bindModelOverrideDialog(');
Object.assign(ctx,{modelOverrideBound:false,HTMLDialogElement:class {},updateModelOverrideDisplayName:noop});
ctx.bindModelOverrideDialog(); checkbox.checked=true;
$('#modelOverrideModel').value='different'; $('#modelOverrideModel').dispatchEvent({type:'input'});
assert.equal(checkbox.checked,false,'不能把已确认的能力带给另一个模型');
$('#modelOverrideModel').value='m';
ctx.fillModelOverrideFields({native_compaction:'true'}); assert.equal(checkbox.checked,false);
ctx.modelOverrideSession.provider.request_format='openai_chat';
ctx.fillModelOverrideFields({native_compaction:true}); assert.equal($('#modelOverrideNativeField').hidden,true);
assert.equal(ctx.collectModelOverrideFormValue().override.native_compaction,true);
ctx.modelOverrideSession.existingOverrides={}; ctx.fillModelOverrideFields({});
assert.equal('native_compaction' in ctx.collectModelOverrideFormValue().override,false);
$('#autoCompactionAdaptive').checked=true; $('#autoCompactionMode').value='auto';
$('#autoCompactionThreshold').value='65'; $('#autoCompactionRetain').value='4';
state.bootstrap.settings.auto_compaction={summary_max_tokens:5678};
await ctx.saveRuntimeSettings();
assert.deepEqual({...requests[0].body.auto_compaction},
  {mode:'auto', adaptive:true, threshold_percent:65, retain_turns:4, summary_max_tokens:5678});
""")


HARNESS = r"""
const assert=require('node:assert/strict'), vm=require('node:vm'), fs=require('node:fs');
const noop=()=>{}, storage=new Map(), nodes=new Map(), requests=[], notices=[];
function node() {
  const listeners = {}, classes=new Set();
  return {dataset:{},style:{setProperty:noop},value:'',textContent:'',children:[],open:false,hidden:true,
    scrollTop:120,scrollHeight:600,clientHeight:300,getBoundingClientRect:()=>({top:0,bottom:10}),
    querySelector:selector=>$(selector),querySelectorAll:()=>[],classList:{add:k=>classes.add(k),
      contains:k=>classes.has(k), remove:k=>classes.delete(k),toggle:noop},
    addEventListener(type, fn){listeners[type]=fn;},dispatchEvent(event){listeners[event.type]?.(event);},
    click(){listeners.click?.();},setAttribute:noop,focus:noop,setSelectionRange:noop,
    showModal(){this.open=true;},close(){this.open=false;},
    append(...els){for(const el of els)el.parentNode=this;},prepend(...els){this.append(...els);},
    insertBefore(el){this.append(el);},scrollTo({top}){this.scrollTop=top;},scrollBy({top}){this.scrollTop+=top;}};
}
function $(key){if(!nodes.has(key))nodes.set(key,node());return nodes.get(key);}
const document=Object.assign(node(),{body:node(),createElement:node}), mobile=Object.assign(node(),{matches:false});
const localStorage={getItem:key=>storage.get(key)??null,setItem:(key,value)=>storage.set(key,value)};
const read=name=>fs.readFileSync('public/js/'+name+'.js','utf8');
const state=vm.runInNewContext(read('01-core').replace(/^import .*;\r?$/gm,'').replace(/^export /gm,'')+'\nstate;',
  {localStorage,location:{search:''},window:{},document,URLSearchParams,console});
state.bootstrap={settings:{},agents:[]};
const ctx=vm.createContext({state,$,$$:()=>[],document,localStorage,window:{matchMedia:()=>mobile,addEventListener:noop},
  CustomEvent:class {constructor(type){this.type=type;}}, readStoredValue:localStorage.getItem,
  api:async(path,opts)=>{requests.push({path,...opts}); return {id:String(requests.length),...opts.body};},
  toast:text=>notices.push(text),escapeHtml:String,notifyComposerChanged:()=>ctx.renderInputMirror?.(),
  isCoarsePointer:()=>false, withoutAgentPresets:value=>value, conversationSnapshot:noop,
  currentConversationWorkspaceGroup:()=>'', resolveNewConversationModel:async()=>({model_key:'test',model_name:'m'}),
  resizeTextarea:noop,syncComposerMirrorScroll:noop,highlightComposerRefsHtml:String,
  detachRunSubscription:noop,hideChoiceButtons:noop,renderComposerWorkspace:noop,renderSidebar:noop,
  applyConversationModel:noop,applyConversationAgent:noop,updateDeepReasoningButton:noop,renderMessages:noop,
  renderPermissionModeSwitch:noop,closeSidebar:noop,goalIsActive:()=>false,goalDraftEnabled:()=>false,
  goalBlocksChat:()=>false,goalInputGoal:noop,selectedProvider:()=>({}),effectiveModelContextWindow:()=>0,
  updateModelOverrideCapabilityHints:noop,renderWorkspaceControl:noop,snapshotRuntimeBaseline:noop});
function load(file, from, to){
  const source=read(file), start=from?source.indexOf(from):0, end=to?source.indexOf(to,start):source.length;
  assert(start>=0 && end>start, file+' section missing');
  vm.runInContext(source.slice(start,end).replace(/^import .*;\r?$/gm,'').replace(/^export /gm,''),ctx,{filename:file});
}
"""
