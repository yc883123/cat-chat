"""Exercise the actual crew tab modules with delayed API replies and isolated form controls."""
from pathlib import Path
import json
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
HARNESS = r'''
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const body = JSON.parse(fs.readFileSync(0, 'utf8'));
const source = fs.readFileSync('public/js/' + body.module, 'utf8').replace(/^import .*;\r?\n/gm,'').replace(/^export /gm,'');
const elements = new Map();
function element(id = '') {
  return {id, textContent:'', value:'', hidden:false, dataset:{}, listeners:{}, children:[],
    get innerHTML(){return this.html || '';}, set innerHTML(html){this.html=html;this.children=[];},
    append(el){this.insertBefore(el,null);},
    addEventListener(k,fn){this.listeners[k]=fn;}, replaceChildren(...els){this.innerHTML=els.map(el=>el.outerHTML).join('');}, focus(){},
    insertBefore(el,before){el.remove();const i=this.children.indexOf(before);this.children.splice(i<0?this.children.length:i,0,el);el.parent=this;},
    remove(){if(this.parent){this.parent.children=this.parent.children.filter(el=>el!==this);this.parent=null;}},
    setAttribute(){}, closest:$, querySelectorAll(){return [];}, querySelector:$, classList:{toggle(){}}};
}
const $ = selector => {
  if (!elements.has(selector)) elements.set(selector,element(selector.replace(/^#/,'')));
  return elements.get(selector);
};
const ctx = {location:{href:"http://fixture.invalid/"},messageElement:(m,tmp,opts)=>({outerHTML:JSON.stringify(m),querySelector:()=>null}),assert,$,AbortController, FormData, Promise, URL, process,console,
  state:{bootstrap:{model_profiles:[{id:'P',model_key:'online:P',model:'first'},{id:'Q',model_key:'online:Q',model:'last'}]},appView:'super-agent',taskManagerTab:'crew'},
  escapeHtml:s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;'),
  agentAvatarSrc:()=>'',agentAvatarEmoji:()=>'',onProvidersChanged:()=>()=>{},sidebarDesktop:()=>true,
  setTimeout:()=>1,clearTimeout(){}, document:{visibilityState:'visible',dispatchEvent(){},addEventListener(){},createElement:tag=>Object.assign(element(),{tag})},
  requestId:(()=>{let n=0;return ()=>`request-${++n}`;})(),avatar:()=>'',markdown:s=>s,
  turn:()=>new Promise(resolve=>setImmediate(resolve)),
  deferred:()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};},
};
// An unresolved await alone does not keep Node alive. Fail if the scenario never finished.
process.exitCode=1;
vm.runInNewContext(source + '\n(async()=>{\n'+ body.test +'\n})()',ctx).then(()=>{process.exitCode=0;},e=>console.error(e));
'''


# Drive the listeners attached by bindCrewChat. No sleeps or live server are needed:
# a test chooses exactly when each upload, send, or activity read completes.
INTERACTIONS = r'''
const members = [{member_id:'director',name:'导演',reports_to:'user'},
                 {member_id:'writer',name:'提示词师',reports_to:'director'}];
const room = {id:'room',name:'短片组',members,rules:{show_handoffs:false},status:'idle'};
const posts=[], reads=[], unexpected=[];
let activeRoot = '', groupMessages=[];
const runtime=()=>({status:activeRoot?'running':'idle',active_root_id:activeRoot,active_member_ids:[],usage:{}});
let post = () => ({delivery_note:'已保存'}), attach=()=>({attachment:{id:'file',name:'稿.txt'}});
const page = (mid,items=[],next_cursor=0,has_more=false)=>({crew_id:room.id,member_id:mid,items,next_cursor,has_more});
let activity = mid => page(mid);
const bindings=[];
let bind = mid=>({crew_id:room.id,member_id:mid,conversation_id:'conv-'+mid});
api = (path,opts={}) => {
  if (opts.method==='POST' && path==='/api/crews/room/messages') {posts.push(opts.body);return post(opts.body);}
  if (opts.method==='POST' && path==='/api/crews/room/uploads') return attach(opts.body);
  if (path==='/api/crews/room') return {crew:room};
  const url = new URL(path,'http://fixture.invalid');
  const cursor = url.searchParams.get('after');
  if(url.pathname==='/api/crews/room/messages') return {messages:groupMessages.filter(m=>m.seq>Number(cursor)),runtime:runtime(),has_more:false};
  const member = url.pathname.match(/^\/api\/crews\/room\/members\/(director|writer)\/conversation$/);
  if(member) {assert.equal(opts.method,'POST'); assert.deepEqual(opts.body,{});bindings.push(member[1]);return bind(member[1]);}
  const match = url.pathname.match(/^\/api\/crews\/room\/members\/(director|writer)\/activity$/);
  if(match) {reads.push([match[1],cursor]);return activity(match[1],cursor);}
  unexpected.push(path); throw Error('Unexpected request: '+path);
};
const pane=$('#crewBody'), input=$('#crewInput');
const click = dataset => pane.listeners.click({target:{closest:()=>({dataset})}});
const tab = async id => {click({filter:id});await turn();};
const type = text => {input.value=text;pane.listeners.input({target:input});};
const file = () => pane.listeners.change({target:{id:'crewUpload', files:['fixture file']}});
const sendClick = () => {assert.equal($('[data-send]').disabled,false);click({send:''});};
const start = async () => {
  bindCrewChat(); state.taskManagerTab='crew'; await openCrew(room.id);
  assert.match($('#crewFilters').innerHTML,/data-filter="writer"/);
};
'''


@unittest.skipUnless(shutil.which('node'), 'node required for frontend behavior tests')
class CrewChatFrontend(unittest.TestCase):
    def execute(self, module, test):
        result = subprocess.run(['node', '-e', HARNESS], cwd=ROOT, input=json.dumps(dict(module=module, test=test)),
                                capture_output=True, text=True, encoding='utf-8', timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_two_level_tree_guards_and_multiple_leaders(self):
        self.execute('35a-crew-setup.js', r'''
const rows = (...parents) => parents.map((p,i)=>({member_id:String(i+1),reports_to:p,name:'m'+i}));
assert.match(hierarchyError([]),/一位/);
assert.match(hierarchyError(rows('1')),/循环/);
assert.match(hierarchyError(rows('2','3','1')),/循环/);
assert.match(hierarchyError(rows('4','')),/未加入/);
assert.match(hierarchyError(rows('','1','2')),/两层/);
assert.equal(hierarchyError(rows('','','2','1')), '');
assert.match(orgTree(rows('','1','1')),/组长/);
''')

    def test_catalog_late_reply_create_and_retry_preserve_form(self):
        self.execute('35a-crew-setup.js', r'''
api = async()=>({agents:[{id:'ignored',name:'builtin',built_in:true},{id:'a',name:'导演'},{id:'b',name:'编程'}]});
const requests=[]; loadModelCatalog = key => {const req=deferred(); requests.push({key,...req});return req.promise;};
const root=$('root'); const submits=[];
const dispose=mountSetup(root,null,{save:async body=>{submits.push(body);throw new Error('reply lost');},cancel(){}});
await turn(); assert.ok($('#crewRows').innerHTML.includes('builtin'));
$('#crewName').value='拍摄小组';
const change=(id, field, value) => root.listeners.change({target:{dataset:{field},checked:value,value,closest:()=>({dataset:{row:id}})}});
change('a','selected',true); change('a','model_key','online:Q'); change('b','selected',true);
assert.deepEqual(requests.map(r=>r.key),['online:P','online:Q','online:P']);
requests[1].resolve([{id:'last'}]);requests[2].resolve([{id:'first'}]);await turn();
requests[0].resolve([{id:'stale-model'}]);await turn();
assert.ok(!$('#crewRows').innerHTML.includes('stale-model'));assert.equal($('[data-save]').disabled,false);
change('a','reports_to','b');assert.match($('#crewSetupError').textContent,/循环/);assert.equal($('[data-save]').disabled,true);
change('a','reports_to','');change('a','permission_mode','full');change('a','reasoning_effort','high');
const submit=()=>root.listeners.click({target:{closest:q=>q==='[data-save]'}});
await submit();await submit();assert.equal(submits[0].request_id,submits[1].request_id);
assert.equal(submits[0].members[0].reports_to,'user');assert.equal(submits[0].members[1].reports_to,'a');
assert.equal(submits[0].members[0].provider_id,'Q');assert.equal(submits[0].members[0].model_name,'last');
assert.equal(submits[0].rules.wait_after_review,false);assert.equal(submits[0].rules.ask_before_execute,true);
assert.deepEqual(Object.keys(submits[0].members[0]).sort(),['agent_id','model_key','model_name','permission_mode','provider_id','reasoning_effort','reports_to']);
assert.deepEqual(submits[0].members.map(m=>[m.permission_mode,m.reasoning_effort]),[['full','high'],['confirm','auto']]);
assert.equal($('#crewName').value,'拍摄小组');assert.match($('#crewSetupError').textContent,/reply lost/);dispose();
''')

    def test_message_routing_uses_stable_ids_and_server_default(self):
        self.execute('35-crew-chat.js', r'''
const members=[{member_id:'one',name:'同名'},{member_id:'two',name:'同名'},{member_id:'three',name:'导演'}];
assert.deepEqual(resolveRecipients('hi',members,[]).ids,[]);
assert.deepEqual(resolveRecipients('@导演 核对',members,['one']).ids,['one','three']);
assert.match(resolveRecipients('@同名',members,[]).error,/多位/);
assert.deepEqual(resolveRecipients('@同名',members,['two']).ids,['two']);
assert.match(resolveRecipients('@不存在',members,[]).error,/找不到/);
assert.match(resolveRecipients('hi',members,['old']).error,/变更/);
state.token = 'test token';
const card = messageCard({sender_id:'user',content:'资料',crew_id:'room',created_at:1,
  attachments:[{id:'a',name:'资料.txt',path:'/unused'}]});
assert.ok(card.outerHTML.includes('/api/crews/room/uploads/a?token=test%20token'));
assert.ok(!card.outerHTML.includes('/unused'));
''')

    def test_mentions_send_exact_text_to_selected_member_even_while_running(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
click({mention:''});click({recipient:'writer'});
type('菜单选择后的完整正文 4938');await send();
assert.deepEqual(posts[0].recipient_ids,['writer']);assert.equal(posts[0].content,'菜单选择后的完整正文 4938');
activeRoot='other-running-task';await poll(epoch);
type('先写正文');assert.equal($('[data-send]').textContent,'发送');
type('@');assert.equal($('[data-send]').textContent,'发送');assert.equal($('#crewMention').hidden,false);
type('@提示词师 后面的完整正文 6027');
assert.equal($('[data-send]').textContent,'发送');
assert.equal($('#crewRecipients').textContent,'发给：提示词师');
await send();
assert.deepEqual(posts[1].recipient_ids,['writer']);assert.equal(posts[1].content,'@提示词师 后面的完整正文 6027');
assert.equal(posts[1].interject,undefined);assert.equal(posts[1].source_message_id,undefined);
''')

    def test_group_composer_defaults_to_queue_and_explicit_interject(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
activeRoot='other-running-task';await poll(epoch);
type('普通提问');
assert.equal($('[data-send]').textContent,'发送');
assert.equal($('[data-mode]').textContent,'改为插话');
await send();
assert.equal(posts[0].interject,undefined);
assert.equal(posts[0].source_message_id,undefined);
click({mode:''});
type('纠正一下');
assert.equal($('[data-send]').textContent,'插话');
assert.equal($('#crewRecipients').textContent,'插话 · 下步生效');
await send();
assert.equal(posts[1].interject,true);
assert.equal(posts[1].source_message_id,'other-running-task');
''')

    def test_late_list_message_and_upload_are_scoped_even_if_abort_ignored(self):
        self.execute('35-crew-chat.js', r'''
const first=deferred();api=()=>first.promise;
const entering=enter();resetPage('list');state.taskManagerTab='tasks';first.resolve({crews:[{id:'wrong'}]});await entering;
assert.equal(rows.length,0);
state.taskManagerTab='crew';selected='A';crew={id:'A',members:[]};mode='chat';const pending=deferred();api=()=>pending.promise;
const reading=poll(epoch);resetPage('list');selected='B';pending.resolve({messages:[{crew_id:'A',id:'old',seq:1}],has_more:false});await reading;assert.equal(messages.length,0);
const saving=deferred();let path;api=(p)=>{path=p;return saving.promise;};
selected='A';crew={id:'A',members:[]};mode='chat';draft().text='A only';
const post=send();assert.equal(path,'/api/crews/A/messages');resetPage('list');selected='B';draft().text='B only';saving.resolve({message:{id:'a'}});await post;
assert.equal(draft().text,'B only');assert.equal(drafts.get('A').text,'');
selected='A';crew={id:'A',members:[]};mode='chat';const up=deferred();api=p=>{path=p;return up.promise;};
const uploadDone=upload(['one-file']);assert.equal(path,'/api/crews/A/uploads');resetPage('list');selected='B';up.resolve({attachment:{id:'file-a',name:'one-file'}});await uploadDone;
assert.equal(draft().files.length,0);assert.equal(drafts.get('A').files[0].id,'file-a');
''')

    def test_member_tab_mounts_bound_document_and_keeps_group_draft_and_run_separate(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
activeRoot='group-run'; await start(); click({mode:''}); type('补充群任务');
await tab('writer'); const writer=memberFrames.get('writer');
assert.equal(writer.tag,'iframe');assert.equal(writer.src,'./?surface=crew-member');assert.equal(writer.dataset.memberConversation,'conv-writer');
assert.equal($('.crew-compose').hidden,true); assert.equal($('#crewLog').hidden,true);
writer.listeners['member-chat-ready'](); await send(); assert.equal(posts.length,0);
await tab('director'); assert.equal(writer.hidden,true);
assert.equal(memberFrames.get('director').dataset.memberConversation,'conv-director');
await tab('writer'); assert.equal(memberFrames.get('writer'),writer); assert.equal(writer.hidden,false);
assert.deepEqual(bindings,['writer','director']); assert.deepEqual(reads,[]);
await tab(''); assert.equal($('.crew-compose').hidden,false); assert.equal(writer.hidden,true);
assert.equal(input.value,'补充群任务');sendClick();await turn();assert.equal(posts[0].source_message_id,'group-run');
assert.deepEqual(unexpected,[]);
''')

    def test_member_binding_fails_closed_and_retries_after_a_stale_read(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
const old=deferred(); bind=mid=>mid==='writer'?old.promise:{crew_id:'wrong',member_id:mid,conversation_id:'private'};
await start();await tab('writer');await tab('director');
old.resolve({crew_id:'room',member_id:'writer',conversation_id:'old'});await turn();
assert.equal(memberFrames.size,0); assert.match($('#crewMemberStatus').innerHTML,/归属不匹配/);
bind=mid=>({crew_id:'room',member_id:mid,conversation_id:'correct'});click({memberRetry:''});await turn();
const frame=memberFrames.get('director'); assert.equal(frame.dataset.memberConversation,'correct');
frame.listeners['member-chat-error']({detail:'加载失败'});assert.equal(memberFrames.size,0);assert.match($('#crewMemberStatus').innerHTML,/加载失败/);
click({memberRetry:''});await turn();assert.ok(memberFrames.get('director')!==frame);
''')

    def test_member_history_preserves_legacy_handoffs_and_upserts_paginated_calls(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
const msg=(id,seq,kind,content)=>({id,seq,kind,content,crew_id:'room',sender_id:'director',recipient_ids:['writer']});
groupMessages=[msg('group',1,'member','群组公告'),msg('old',2,'handoff','旧版交接正文')];
const old={id:'item-old',order:1,type:'message',message_id:'old'};
const noSnapshot={id:'call-legacy',order:2,type:'call',snapshot_known:false,status:'completed'};
const run={id:'call-3',order:3,type:'call',snapshot_known:true,status:'running',messages:[{role:'user',content:'本次上下文标记'}]};
const done={...run,status:'completed',action:{crew_action:'history',query:'灯塔'},
            history_result:{messages:[{seq:2,content:'查回来的文本'}]},output:'最终输出标记'};
activity=(mid,after)=> after==='0' ? page(mid,[run,old,noSnapshot],'p:8:6:3',true) : page(mid,[done],'11',false);
const cards=()=>$(memberView?.history?'#crewArchive':'#crewLog').children.map(el=>el.innerHTML);
await start(); assert.match(cards().join(''),/群组公告/); assert.doesNotMatch(cards().join(''),/旧版交接正文/);
await tab('writer');assert.deepEqual(reads,[]);click({memberHistory:''});await turn();assert.deepEqual(reads,[['writer','0'],['writer','p:8:6:3']]);
assert.equal(cards().length,3); assert.match(cards()[0],/旧版交接正文/);
assert.match(cards()[1],/未保存.*快照/); assert.doesNotMatch(cards()[1],/本次收到的上下文/);
for(const text of ['本次上下文标记','灯塔','查回来的文本','最终输出标记']) assert.ok(cards()[2].includes(text));
assert.doesNotMatch(cards().join(''),/群组公告/);
await tab(''); assert.match(cards().join(''),/群组公告/);
assert.doesNotMatch(cards().join(''),/旧版交接正文|本次上下文标记|最终输出标记/);
assert.deepEqual(unexpected,[]);
''')

    def test_activity_response_is_ignored_after_leaving_and_reopening_same_member(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
const first=deferred(), second=deferred(), latest=deferred();
const tickets=[first,second,latest]; activity=()=>tickets.shift().promise;
const record=(mid,label)=>page(mid,[{id:'same',order:1,type:'call',status:'completed',snapshot_known:false,output:label}]);
await start();for (const id of ['writer','director','writer']) {await tab(id);click({memberHistory:''});await turn();}
assert.deepEqual(reads,[['writer','0'],['director','0'],['writer','0']]);
latest.resolve(record('writer','当前提示词师记录')); await turn();
second.reject(Error('迟到的导演错误')); first.resolve(record('writer','迟到的旧提示词师记录')); await turn();
const html=$('#crewArchive').children.map(el=>el.innerHTML).join('');
assert.match(html,/当前提示词师记录/); assert.doesNotMatch(html,/迟到/);
assert.equal($('#crewNotice').hidden,true); assert.deepEqual(unexpected,[]);
''')

    def test_runtime_status_uses_server_counts_and_keeps_unknown_usage_distinct(self):
        self.execute('35-crew-chat.js', r'''
crew={id:'a',status:'idle',members:[{member_id:'d',name:'导演'}]};
showRuntime({status:'running',active_member_ids:['d'],queued_count:1,usage:{calls:2,input_tokens:null,output_tokens:0}});
assert.match($('#crewRunStatus').textContent,/导演回复中.*1 项排队/);
assert.match($('#crewUsage').textContent,/调用 2 次.*输出 0 token/);
assert.ok(!$('#crewUsage').textContent.includes('输入'));
showRuntime({status:'idle',active_member_ids:[],queued_count:0,usage:{calls:3,input_tokens:50,output_tokens:12}});
assert.equal($('#crewRunStatus').textContent,'待命');assert.match($('#crewUsage').textContent,/输入 50 token/);
''')

    def test_unchanged_runtime_does_not_rebuild_composer_or_queue(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
const snapshot={status:'running',active_member_ids:['writer'],queued_count:1,member_queue:[
  {seq:1,member_id:'writer',kind:'direct',preview:'先处理新命令',status:'queued'}],usage:{}};
showRuntime(snapshot);
Object.defineProperty($('#crewFiles'),'innerHTML',{get(){return '';},set(){throw Error('unchanged composer rebuilt');}});
Object.defineProperty($('ol'),'innerHTML',{get(){return '';},set(){throw Error('unchanged queue rebuilt');}});
showRuntime({...snapshot});
''')

    def test_confirmation_card_is_scoped_to_member_message_and_offered_choices(self):
        self.execute('35-crew-chat.js', r'''
selected='one';const row={id:'card',source_message_id:'origin',card_message_id:'proposal',status:'pending',summary:'测试',detail:'<x>',choices:['allow','trial','reject']};
assert.equal(syncApprovals([row]), true);assert.equal(syncApprovals([row]), false);
assert.equal(messageApproval({id:'origin',kind:'user'}),null);
assert.equal(messageApproval({id:'proposal',kind:'tool_proposal'}).id,'card');
assert.match(approvalCard(row),/先只跑第 1 段/);assert.ok(!approvalCard(row).includes('<x>'));
assert.ok(!approvalCard({...row,choices:['allow','reject']}).includes('先只跑第 1 段'));
syncApprovals([{...row,status:'submitted',choices:[]}]);assert.ok(!approvalCard(messageApproval({metadata:{approval:row}})).includes('<button'));
''')

    def test_correction_request_stays_bound_to_the_original_run(self):
        self.execute('35-crew-chat.js', r'''
selected='one';crew={id:'one',members:[]};mode='chat';runState={active_root_id:'first'};
const d=draft();d.targetRoot='first';d.text='第七镜先别跑';let payload, count=0;
api=(path, opts)=>{count++;payload=opts.body;return Promise.reject(new Error('未提交'));};
await send();assert.equal(payload.interject,true);assert.equal(payload.source_message_id,'first');assert.deepEqual(payload.recipient_ids,[]);
runState={active_root_id:'later'};await send();assert.equal(count,1);assert.equal(d.text,'第七镜先别跑');
''')

    def test_old_task_list_does_not_replace_crew_or_returned_task_list(self):
        self.execute('28-super-agent.js', r'''
state.taskManagerTab='tasks';const pending=deferred();api=()=>pending.promise;
const loading=loadThreads();stopTaskRefresh();state.taskManagerTab='crew';
await loadThreads();state.taskManagerTab='tasks';viewState.threads=[{thread_id:'new'}];
pending.resolve({threads:[{thread_id:'old'}]});await loading;assert.equal(viewState.threads[0].thread_id,'new');
''')

    def test_group_composer_accepts_dropped_files(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
const compose = { classList:{ add(){}, remove(){} }, contains(){ return false; } };
const drop = (files, types = ['Files'], extra = {}) => pane.listeners.drop({
  target:{ closest: () => compose }, preventDefault(){},
  dataTransfer:{ files, types, items:[], getData:()=>'', ...extra },
});
drop(['dropped-file']); await turn();
assert.equal(draft().files.length, 1);
assert.equal(draft().files[0].id, 'file');
$('[data-attach]').disabled = true;
drop(['blocked-file']); await turn();
assert.equal(draft().files.length, 1);
$('[data-attach]').disabled = false;
drop(['folder'], ['Files'], { items:[{ webkitGetAsEntry: () => ({ isDirectory:true }) }] });
await turn();
assert.equal(draft().files.length, 1);
assert.match($('#crewNotice').textContent, /不支持文件夹/);
''')

    def test_super_agent_only_shows_crew_tab(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
assert.equal($('#taskTab').hidden, true);
assert.equal($('#taskPage').hidden, true);
assert.equal($('#crewPage').hidden, false);
assert.equal(state.taskManagerTab, 'crew');
changeTab('tasks');
assert.equal(state.taskManagerTab, 'crew');
''')

    def test_new_page_uses_internal_tabs_and_ime_composition_guard(self):
        html = (ROOT / 'public/index.html').read_text('utf-8')
        self.assertIn('id="crewPage"', html[html.index('id="superAgentView"'):])
        source = (ROOT / 'public/js/35-crew-chat.js').read_text('utf-8')
        self.assertIn('!e.isComposing && !composing && e.keyCode !== 229', source)
        self.assertNotIn('state.pendingFiles', source)
        self.assertNotIn('/api/uploads', source)

    def test_member_queue_lives_outside_messages_and_202_rolls_back(self):
        html = (ROOT / 'public/index.html').read_text('utf-8')
        composer = html[html.index('class="composer-wrap"'):html.index('id="composerForm"')]
        self.assertIn('id="memberInbox"', composer)
        messages = (ROOT / 'public/js/04-messages.js').read_text('utf-8')
        queue_body = messages[messages.index('export function renderMemberQueue'):]
        # CI 检出是 CRLF：函数末尾是 \r\n}，只认行首的 \n + }，不要写 \n}\n。
        queue_body = queue_body[:queue_body.index('\n}')]
        self.assertIn("$('#memberInbox')", queue_body)
        self.assertNotIn("$('#messages')", queue_body)
        self.assertNotIn('container.append(host)', queue_body)
        self.assertNotIn('scrollToBottom', queue_body)
        stream = (ROOT / 'public/js/11-run-stream.js').read_text('utf-8')
        rollback = stream[stream.index('if (response.status === 202)'):]
        rollback = rollback[:rollback.index('return;')]
        self.assertIn('optimisticRow.remove()', rollback)
        self.assertIn('state.messages = state.messages.slice(0, -1)', rollback)
        self.assertIn('renderMemberQueue(payload.member_queue || [])', rollback)
        bind = (ROOT / 'public/js/15-bind-events.js').read_text('utf-8')
        self.assertIn("dataset.sendMode === 'member-queue'", bind)
        self.assertNotIn("$('#sendButton').title === '加入成员队列'", bind)

    def test_handoff_card_parses_prose_and_trailing_json(self):
        self.execute('02c-handoff.js', r'''
const action = { crew_action:'assign', member_id:'prompter',
  content:'【任务：反推】\n\n图片（打开看）：\nD:\\work\\ref.png\n\n产出：写到这个路径：\nD:\\work\\out.md\n\n1.【正向】120 词\n2.【负面】85 词' };
const parsed = parseHandoff('图片已定位。\n\n' + JSON.stringify(action));
assert.equal(parsed.action.crew_action, 'assign');
assert.equal(parsed.action.member_id, 'prompter');
assert.equal(parsed.prose, '图片已定位。');
const view = handoffView(parsed.action, { authorName:'导演 Agent' });
assert.equal(view.verb, '派活');
assert.equal(view.from, '导演 Agent');
assert.equal(view.to, 'prompter');
assert.equal(view.title, '【任务：反推】');
assert.deepEqual(view.paths.map((item) => item.label), ['输入图片', '产出路径']);
assert.equal(view.paths[1].path, 'D:\\work\\out.md');
assert.deepEqual(view.steps, ['【正向】120 词', '【负面】85 词']);
assert.ok(view.copyText.includes('【任务：反推】'));
assert.equal(parseHandoff(JSON.stringify(action)).prose, '');
assert.equal(parseHandoff('说明\n\n```json\n' + JSON.stringify(action) + '\n```').prose, '说明');
const broken = JSON.stringify({ crew_action:'assign', member_id:'x', content:'[图]' }).replace('[', '\\[');
assert.equal(parseHandoff(broken).action.member_id, 'x');
assert.equal(parseHandoff('普通回复，没有动作'), null);
assert.equal(parseHandoff('{"crew_action":"delete"}'), null);
assert.equal(parseHandoff('说明\n\n{"crew_action":'), null);
const history = handoffView({ crew_action:'history', query:'灯塔', after_seq:3, offset:1 }, { authorName:'提示词师' });
assert.equal(history.verb, '查记录');
assert.deepEqual(history.fields, [['关键词','灯塔'],['起始序号','3'],['偏移','1']]);
const emptyHistory = handoffView({ crew_action:'history', query:'', after_seq:0, offset:0 }, { authorName:'导演' });
assert.equal(emptyHistory.fields[0][1], '（空）');
assert.match(emptyHistory.note, /全部历史/);
assert.equal(isHistoryAction(JSON.stringify({ crew_action:'history', query:'x' })), true);
assert.equal(isHistoryAction(JSON.stringify({ crew_action:'assign', member_id:'x', content:'y' })), false);
const proposal = handoffView({ crew_action:'tool_proposal', tool_name:'write_file', arguments:{path:'a.md'} }, { authorName:'导演' });
assert.equal(proposal.title, 'write_file');
assert.deepEqual(proposal.fields, [['path','a.md']]);
''')
        media = (ROOT / 'public/js/03-media.js').read_text('utf-8')
        self.assertIn('handoffCardMarkup(parseHandoff(run.result)', media)
        self.assertIn('handoffCardMarkup(parseHandoff(item.text)', media)
        self.assertIn('view.lead', media, 'JSON 前的说明必须保留为卡片首段')
        messages = (ROOT / 'public/js/04-messages.js').read_text('utf-8')
        self.assertIn('handoffMarkup(message.content', messages, '无 activity 的后台任务回复也要渲染交接卡')
        self.assertIn('isHistoryAction(message.content)', messages, '内部历史查询不进入聊天流')
        crew = (ROOT / 'public/js/35-crew-chat.js').read_text('utf-8')
        self.assertIn('isHistoryAction(m.content)', crew, '群聊不展示内部历史查询')
        self.assertIn('const CREW_ONLY = true', crew, '临时只保留协作对话页签')
        css = (ROOT / 'public/styles.css').read_text('utf-8')
        self.assertIn('.handoff {', css)
        bind = (ROOT / 'public/js/15-bind-events.js').read_text('utf-8')
        self.assertIn('data-copy-handoff', bind)


# Run with: python -m tests.test_crew_chat_frontend <screenshot-directory>
# Write a product to the assistant message after its first native DTO is read, exactly
# as a finishing Job would. The same page must then pick it up without navigation.
if __name__ == '__main__':
    import sys
    from unittest.mock import patch
    from PIL import Image, ImageDraw
    from naiba.crew.native_messages import native_replies
    from tests.test_crew_e2e import CrewWireTests

    fixture = CrewWireTests()
    fixture.setUp()
    try:
        fixture.create_team()
        art = Path(fixture.app.config.data['workspace_dir']) / '灯塔分镜.png'
        art.parent.mkdir(parents=True, exist_ok=True)
        pic = Image.new('RGB', (400, 200), '#23364c')
        draw = ImageDraw.Draw(pic)
        draw.polygon([(0,155),(155,126),(245,148),(312,135),(400,166),(400,200),(0,200)], fill='#537486')
        draw.polygon([(270,138),(278,69),(294,69),(301,139)], fill='#ebe1c4')
        draw.rectangle((275,62,297,72),fill='#ffd784')
        draw.polygon([(272,62),(286,52),(300,62)], fill='#b86558')
        pic.save(art)
        injected = set()
        # A deterministic busy member for the reload/queued-send browser check.
        original_chat = fixture.app.runs._run_chat
        def held_chat(rid,cancel):
            if fixture.app.runs.get(rid)['message'] == 'queue-browser-hold':
                cancel.wait(35)
            return original_chat(rid,cancel)
        fixture.app.runs._run_chat = held_chat

        def read_then_finish(store, crew_id, ids):
            result = native_replies(store,crew_id,ids)
            for msg in result.values():
                if msg['id'] not in injected:
                    injected.add(msg['id'])
                    from naiba.crew.artifacts import lookup
                    scope = lookup(store.storage,msg['metadata']['run_id'],msg['conversation_id'])
                    with art.open('rb') as stream:
                        source = scope.store_stream(stream,art.name)
                    item = {'name':art.name,'source':source,'path':source,'thumb_path':source}
                    fixture.app.storage.merge_message_metadata(msg['conversation_id'],msg['id'],{'attachments':[item]})
            return result

        with patch('naiba.crew.native_messages.native_replies',side_effect=read_then_finish):
            subprocess.run(['node',str(ROOT/'tests/crew_member_browser.cjs'),fixture.base.split('/api/')[0],sys.argv[1]],check=True)
    finally:
        fixture.doCleanups()
