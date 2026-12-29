"""执行真实前端函数，守住批量异步归属与素材口编号。"""
from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARNESS = r"""
import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import { buildBatchConvertRequest, BATCH_H3_REFERENCE_TEMPLATE } from './public/js/24a-comfyui-convert.js';
import * as draftCodec from './public/js/24b-comfyui-draft.js';
const defer=()=>{let resolve,reject;const promise=new Promise((r,j)=>{resolve=r;reject=j;});return {promise,resolve,reject};};
const flush=async()=>{for(let i=0;i<8;i++)await Promise.resolve();};
const timers=new Map(),messages=[],root={dataset:{comfyuiPane:'batch'}};
let timer=0,page='comfyui',open=true;
const context=vm.createContext({console,FormData,File,URLSearchParams,buildBatchConvertRequest,BATCH_H3_REFERENCE_TEMPLATE,...draftCodec,
  setTimeout:fn=>{timers.set(++timer,fn);return timer;},clearTimeout:id=>timers.delete(id),
  setInterval:fn=>{timers.set(++timer,fn);return timer;},clearInterval:id=>timers.delete(id),
  document:{querySelector:()=>null,querySelectorAll:()=>[]},
  window:{confirm:()=>true},localStorage:{getItem:()=>null,setItem(){},removeItem(){}},state:{providerModelCatalogs:{},bootstrap:{model_profiles:[]}},
  $:selector=>selector==='#studioPageComfyui'?root:null,toast:text=>messages.push(text),
  currentStudioPage:()=>page,isStudioOpen:()=>open,api:async()=>({})});
const source=fs.readFileSync('public/js/24-comfyui.js','utf8').replace(/^import .*;\r?\n/gm,'').replace(/^export /gm,'');
vm.runInContext(source+`
  renderBatch=()=>{};loadBatchHistories=async()=>{};renderWorkflowList=()=>{};renderParamForm=()=>{};
  renderHistory=()=>{};renderHistoryFooters=()=>{};refreshHistoryViews=()=>{};
  globalThis.p={batch,startBatchPolling,stopBatchPolling,batchConvert,batchConvertAll,
    histories,loadHistoryPage,mergeHistoryRows,forgetHistoryRows,refreshActiveTasks,
    comfyui,selectWorkflow,submitTask,openRerunSnapshot,dropRerunDraft,
    changeBatchMediaPorts,onBatchChange,onBatchClick,onBatchInput,submitBatch,batchUploadTiles,loadBatchWorkflowDetail,
    openBatchForEdit,cancelBatchHistoryEdit,exitBatchHistoryEdit,ensureBatchDraft,addBatchScheme,loadBatchDraft,flushBatchDraft,scheduleBatchDraftSave,clearBatchDraft,checkBatchRestoredFiles,
    setWait(fn){batchWaitStudioTask=fn;}};
`,context);
const p=context.p;
function fixture(){
  const ports=['1','2','3'].map(node_id=>({node_id,field_name:'image',checked:true}));
  const item={name:'条目1',script:'旧剧本',prompt:'',duration:'6',resolution:'',shots:1,
    files:{'0':{path:'/managed/a.png'},'1':{path:'/managed/b.png'},'2':{path:'/managed/c.png'}}};
  const scheme={id:'s1',workflow_id:'workflow1',detail:{params:ports.map(port=>({...port,media:'image',media_optional:true}))},
    mapping:{media_ports:ports},fixed:{},items:[item]};
  p.batch.draft={schemes:[scheme]};p.batch.convert={template:'',provider:'online:fixture',model:'fixture'};
  p.batch.converting.clear();return {scheme,item,ports};
}
"""


@unittest.skipUnless(shutil.which("node"), "需要 Node.js 执行前端逻辑")
class ComfyuiAsyncStateTests(unittest.TestCase):
    def run_case(self, body: str):
        result = subprocess.run(
            [shutil.which("node"), "--input-type=module", "-"], input=HARNESS + body,
            cwd=ROOT, text=True, encoding="utf-8", capture_output=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_prompt_handoff_parses_raw_text_and_only_consumes_on_success(self):
        self.run_case(r"""
const chat=fs.readFileSync('public/js/04-messages.js','utf8');
const novel=fs.readFileSync('public/js/25-novel.js','utf8');
const events=[],calls=[],dialogs=[];
context.CustomEvent=CustomEvent;
context.document.dispatchEvent=event=>{events.push(event);context.onBatchItemsHandoff(event);};
context.openStudioView=opts=>{assert.equal(opts.localOnly,true);page=opts.page;open=true;p.comfyui.localHandoff=true;};
context.setStudioPage=name=>{page=name;p.comfyui.localHandoff=false;};
context.api=async path=>{calls.push(path);return {};};
context.window.confirm=message=>{dialogs.push(message);return false;};
vm.runInContext(chat.slice(chat.indexOf('function batchPromptItems('),chat.indexOf('export function messageElement(')).replace('export ',''),context);
const fromChat=context.sendMessageToComfyui;
const prompts=text=>Array.from(context.batchPromptItems(text),row=>row.prompt);
assert.deepEqual(prompts('## 分镜提示词\r\n\r\n标题\r\n\r\n雾中的城市\r\n\r\n1.5 倍速推进'),['雾中的城市','1.5 倍速推进']);
assert.deepEqual(prompts('- 海上日出\n- 空\n- 码头夜景'),['海上日出','码头夜景']);
open=false;page='library';root.dataset.comfyuiPane='run';p.batch.view='run';
fromChat('1. 空\n2、  ');assert.equal(open,false);assert.equal(events.length,0);assert.match(messages.at(-1),/没识别出提示词列表/);
fromChat('下面是两条：\n\n1. 远处的灯塔\n  缓慢推进\n2、岸边的帆船\n\n结束语');
assert.equal(events[0].type,'naiba:batch-items-handoff');assert.equal(page,'comfyui');
assert.equal(root.dataset.comfyuiPane,'batch');assert.equal(p.batch.view,'draft');
assert.equal(context.batchHandoffLabel(),'从对话导入（2 条）');
const old=p.comfyui.batchHandoffQueue;
assert.equal(old.items[0].head,'');assert.equal(old.items[1].no,2);
assert.deepEqual(Array.from(old.items,i=>i.prompt),['远处的灯塔\n  缓慢推进','岸边的帆船']);
context.importBatchHandoff();assert.equal(p.comfyui.batchHandoffQueue,old);
assert.deepEqual(calls,[]);assert.equal(dialogs.length,0);
const stage={parsed:true,rows:[{scene_no:4,scene_head:'第四场',prompt:'保留分镜标题'},{scene_no:5,prompt:'没有勾选'}],checked:new Set([4])};
Object.assign(context,{stageState:()=>stage,storyboardDisplayTask:()=>({}),syncStoryboardRows(){},storyboardRowKey:row=>row.scene_no});
vm.runInContext(novel.slice(novel.indexOf('function sendStoryboardToComfyui('),novel.indexOf('function toggleStoryboardAll(')),context);
page='novel';const before=messages.length;context.sendStoryboardToComfyui();
assert.equal(page,'novel');assert.equal(messages.length,before);assert.equal(p.comfyui.batchHandoffQueue,old);
assert.match(dialogs[0],/2 条.*对话/);
const scheme=p.batch.draft.schemes[0];scheme.detail={params:[]};scheme.mapping={media_ports:[]};
scheme.items=[context.newBatchItem(1),context.newBatchItem(2,{script:'已填剧本'})];
context.importBatchHandoff();assert.equal(p.comfyui.batchHandoffQueue,null);
assert.equal(scheme.items.length,3);assert.equal(scheme.items[0].script,'已填剧本');
assert.equal(scheme.items[1].name,'条目 2');assert.equal(scheme.items[2].prompt,'岸边的帆船');
context.importBatchHandoff();assert.equal(scheme.items.length,3);
context.sendStoryboardToComfyui();assert.equal(dialogs.length,1);
assert.equal(context.batchHandoffLabel(),'从拆书匠导入（1 条）');
context.importBatchHandoff();assert.equal(scheme.items.at(-1).name,'第四场');
context.sendStoryboardToComfyui();context.window.confirm=m=>{dialogs.push(m);return true;};
fromChat('改用另一段提示词');assert.match(dialogs.at(-1),/1 条.*拆书匠/);
assert.equal(context.batchHandoffLabel(),'从对话导入（1 条）');assert.deepEqual(calls,[]);
""")

    def test_ambiguous_mapping_options_keep_dropdown_and_remember_only_same_workflow(self):
        self.run_case(r"""
const storage=new Map();context.localStorage={getItem:key=>storage.get(key),setItem:(key,value)=>storage.set(key,value)};
const prompts=['1','2','3','4'].map(node_id=>({node_id,field_name:'text',field_type:'text',control:'multiline',role:'positive_prompt'}));
const negative={...prompts[0],node_id:'5',role:'negative_prompt'};
const numbers=['duration A','片尾时长','width','height'].map((label,i)=>({node_id:String(i+6),field_name:'n',field_type:'number',label}));
const params=[...prompts,negative,...numbers];
const detail={params,workflow_fingerprint:'first',params_fingerprint:'same'};
const one=context.batchMappingFromWorkflow({params:[negative,prompts[1],numbers[0],numbers[2]]});
assert.equal(one.prompt_slot.node_id,'2');assert.equal(one.duration_slot.node_id,'6');assert.equal(one.resolution_slot.node_id,'8');
const s=p.ensureBatchDraft().schemes[0];context.api=async()=>({workflow:detail});
await p.loadBatchWorkflowDetail(s,'workA');
for(const key of ['prompt_slot','duration_slot','resolution_slot'])assert.equal(s.mapping[key],null);
const html=context.batchMappingAreaMarkup(s);
assert.equal((html.match(/data-batch-action="choose-mapping"/g)||[]).length,7);
assert.ok(html.includes('<option value="4|text"'));assert.ok(!html.includes('data-point="prompt" value="4|text"'));
for(const [point,value] of [['prompt','2|text'],['duration','7|n'],['resolution','8|n']]){
  const target={dataset:{batchAction:'choose-mapping',scheme:s.id,point},value,closest:key=>key==='[data-batch-action]'?target:null};
  p.onBatchClick({target,preventDefault(){}});
  assert.equal(s.mapping[point+'_slot'].node_id,value.split('|')[0]);
}
assert.ok(!context.batchMappingAreaMarkup(s).includes('choose-mapping'));
detail.workflow_fingerprint='changed';await p.loadBatchWorkflowDetail(s,'workB');assert.equal(s.mapping.prompt_slot,null);
await p.loadBatchWorkflowDetail(s,'workA');assert.equal(s.mapping.prompt_slot.node_id,'2');
assert.equal(s.mapping.duration_slot.node_id,'7');assert.equal(s.mapping.resolution_slot.node_id,'8');
detail.params_fingerprint='new';await p.loadBatchWorkflowDetail(s,'workA');assert.equal(s.mapping.prompt_slot,null);
""")

    def test_submitting_task_preserves_loaded_history_and_tail_cursor(self):
        self.run_case(r"""
vm.runInContext('renderTasks=()=>{};setComfyuiPane=()=>{};startPolling=()=>{};',context);
const history=p.histories.tasks;
Object.assign(history,{initialized:true,cursor:'older-page',hasMore:true});
const oldRows=Array.from({length:40},(_,i)=>({id:`old-${i}`,created_at:100-i,status:'completed'}));
p.comfyui.tasks=[...oldRows];
p.comfyui.detail={id:'workflow',params:[]};p.comfyui.selectedId='workflow';
const fresh={id:'fresh',created_at:200,status:'completed'};
context.api=async(url,options)=>{
  if(options?.method==='POST')return {task:fresh};
  const query=new URL('http://local'+url).searchParams;
  if(query.has('active_only'))return {tasks:[]};
  if(query.has('cursor'))return {tasks:[{id:'old-40',created_at:60,status:'completed'}],has_more:false,next_cursor:''};
  return {tasks:[fresh,...oldRows.slice(0,19)],has_more:true,next_cursor:'first-page-tail'};
};
await p.submitTask();
assert.ok(messages.some(message=>message.startsWith('已提交')),messages.join(';'));
assert.equal(p.comfyui.tasks.length,41,'提交不能清掉已经分页加载的旧任务');
assert.equal(history.cursor,'older-page');
await p.loadHistoryPage('tasks',true);
assert.equal(p.comfyui.tasks.map(row=>row.id).join(','),['fresh',...oldRows.map(row=>row.id),'old-40'].join(','));
""")

    def test_empty_initialized_history_can_grow_to_multiple_pages(self):
        self.run_case(r"""
for(const kind of ['tasks','batches']){
  const history=p.histories[kind];
  Object.assign(history,{initialized:true,cursor:'',hasMore:false});
  context.api=async url=>{
    const cursor=new URL('http://local'+url).searchParams.get('cursor');
    return cursor
      ? {[kind]:[{id:'old',created_at:1}],has_more:false,next_cursor:''}
      : {[kind]:[{id:'new',created_at:2}],has_more:true,next_cursor:'next-page'};
  };
  await p.loadHistoryPage(kind);
  assert.equal(history.hasMore,true,`${kind}: 空历史增长后必须恢复继续加载入口`);
  assert.equal(history.cursor,'next-page');
  await p.loadHistoryPage(kind,true);
  const rows=kind==='tasks'?p.comfyui.tasks:p.batch.histories;
  assert.equal(rows.map(row=>row.id).join(','),'new,old');
  assert.equal(history.hasMore,false);
}
""")

    def test_history_refresh_catches_new_pages_without_losing_old_cursor(self):
        self.run_case(r"""
const history=p.histories.tasks;
Object.assign(history,{initialized:true,cursor:'older-page',hasMore:true});
p.comfyui.tasks=[{id:'old',created_at:100,status:'completed'}];
const requests=[];
context.api=async url=>{
  const cursor=new URL('http://local'+url).searchParams.get('cursor')||'';
  requests.push(cursor);
  if(cursor==='')return {tasks:[{id:'newest',created_at:400}],has_more:true,next_cursor:'new-page-2'};
  if(cursor==='new-page-2')return {tasks:[{id:'middle',created_at:300}],has_more:true,next_cursor:'new-page-3'};
  return {tasks:[{id:'new',created_at:200},{id:'old',created_at:100,status:'completed'}],has_more:true,next_cursor:'different'};
};
await p.loadHistoryPage('tasks');
assert.deepEqual(requests,['','new-page-2','new-page-3']);
assert.equal(p.comfyui.tasks.map(row=>row.id).join(','),'newest,middle,new,old');
assert.equal(history.cursor,'older-page','刷新只补头部，不能跳过已加载末尾之后的历史');
assert.equal(history.hasMore,true);
""")

    def test_history_delete_invalidates_late_page_and_can_continue(self):
        self.run_case(r"""
const history=p.histories.tasks;
Object.assign(history,{initialized:true,cursor:'next',hasMore:true});
p.comfyui.tasks=[{id:'keep',created_at:3},{id:'deleted',created_at:2}];
p.comfyui.activeTasks=[{id:'deleted',status:'running'},{id:'active',status:'queued'}];
const pending=defer();context.api=()=>pending.promise;
const load=p.loadHistoryPage('tasks',true);
p.forgetHistoryRows('tasks',['deleted']);
assert.equal(p.comfyui.activeTasks.map(row=>row.id).join(','),'active');
pending.resolve({tasks:[{id:'deleted',created_at:2},{id:'old',created_at:1}],has_more:false,next_cursor:''});
await load;
assert.equal(p.comfyui.tasks.map(row=>row.id).join(','),'keep');
assert.equal(history.cursor,'next');
context.api=async()=>({tasks:[{id:'old',created_at:1}],has_more:false,next_cursor:''});
await p.loadHistoryPage('tasks',true);
assert.equal(p.comfyui.tasks.map(row=>row.id).join(','),'keep,old');
assert.equal(history.hasMore,false);
""")

    def test_old_history_and_active_responses_do_not_restore_running_state(self):
        self.run_case(r"""
const pending=defer();context.api=()=>pending.promise;
const refresh=p.refreshActiveTasks();
p.mergeHistoryRows('tasks',[{id:'task',created_at:1,updated_at:9,status:'completed'}]);
pending.resolve({tasks:[{id:'task',created_at:1,updated_at:8,status:'running'}]});
await refresh;
assert.equal(p.comfyui.tasks[0].status,'completed');
assert.equal(p.comfyui.activeTasks.length,0);
p.mergeHistoryRows('tasks',[{id:'task',created_at:1,updated_at:7,status:'queued'}]);
assert.equal(p.comfyui.tasks[0].status,'completed');
p.mergeHistoryRows('batches',[{id:'batch',title:'新状态'}],8);
p.mergeHistoryRows('batches',[{id:'batch',title:'旧状态'}],7);
assert.equal(p.batch.histories[0].title,'新状态');
""")

    def test_convert_all_freezes_settings_and_stops_after_manual_change(self):
        self.run_case(r"""
const {scheme,item}=fixture();
scheme.items.push({...item,name:'条目2',files:{...item.files}});
p.batch.convert.system_prompt='点击时规则';
const pending=defer(),sent=[];
context.api=async(path,options)=>{sent.push(JSON.parse(JSON.stringify(options.body)));return {task:{id:'local'}};};
p.setWait(()=>pending.promise);
const first=p.batchConvertAll();await flush();
await p.batchConvertAll();assert.equal(sent.length,1,'全部转换忙碌期间不重复创建');
p.batch.convert.system_prompt='后来的新规则';pending.resolve('旧规则结果');await first;
assert.equal(sent.length,1);assert.equal(sent[0].system_prompt,'点击时规则');
assert.equal(item.prompt,'');assert.equal(scheme.items[1].prompt,'');
assert.equal(p.batch.convertAllBusy,false);
assert.equal(p.batch.convert.system_prompt,'后来的新规则');
""")

    def test_single_workflow_ignores_stale_success_failure_and_same_id_reselection(self):
        self.run_case(r"""
for(const oldFails of [false,true]){
  for(const sameId of [false,true]){
    const old=defer(),next=defer();let requests=0,posts=0;
    context.api=(path,options)=>{if(options?.method==='POST'){posts++;return Promise.resolve({});}
      return ++requests===1?old.promise:next.promise;};
    const first=p.selectWorkflow('old');
    assert.equal(p.comfyui.detail,null);assert.equal(p.comfyui.detailLoading,true);
    await p.submitTask();assert.equal(posts,0,'加载期间不能提交旧表单');
    const id=sameId?'old':'next',second=p.selectWorkflow(id);
    next.resolve({workflow:{id,name:'new details',params:[]}});await second;
    if(oldFails)old.reject(new Error('late failure'));
    else old.resolve({workflow:{id:'old',name:'stale details',params:[]}});
    await first;
    assert.equal(p.comfyui.selectedId,id);assert.equal(p.comfyui.detail.name,'new details');
    assert.equal(p.comfyui.detailLoading,false);
  }
}
""")

    def test_single_workflow_failure_or_wrong_identity_cannot_submit_previous_form(self):
        self.run_case(r"""
for(const response of [new Error('network'),{workflow:{id:'wrong',params:[]}}]){
  p.comfyui.detail={id:'previous',params:[]};p.comfyui.selectedId='previous';let posts=0;
  context.api=async(path,options)=>{if(options?.method==='POST'){posts++;return {};}
    if(response instanceof Error)throw response;return response;};
  await p.selectWorkflow('next');await p.submitTask();
  assert.equal(p.comfyui.detail,null);assert.equal(p.comfyui.detailLoading,false);assert.equal(posts,0);
}
""")

    def test_rerun_and_workflow_loads_share_request_ownership(self):
        self.run_case(r"""
const snapshot={source_task_id:'done',workflow_id:'frozen',workflow_name:'frozen',prompt:{},
  params:[],overrides:[],media_inputs:[],media_skip:[]};
let workflow=defer(),rerun=defer();
context.api=path=>path.includes('rerun-snapshot')?rerun.promise:workflow.promise;
let first=p.selectWorkflow('old'),second=p.openRerunSnapshot('done');
rerun.resolve({snapshot});await second;
workflow.resolve({workflow:{id:'old',params:[]}});await first;
assert.equal(p.comfyui.detail.id,'frozen');assert.equal(p.comfyui.rerun.sourceTaskId,'done');
workflow=defer();rerun=defer();
first=p.openRerunSnapshot('done');second=p.selectWorkflow('next');
workflow.resolve({workflow:{id:'next',params:[]}});await second;
rerun.resolve({snapshot});await first;
assert.equal(p.comfyui.detail.id,'next');assert.equal(p.comfyui.rerun,null);
assert.equal(p.comfyui.rerunLoading,'');assert.equal(p.comfyui.detailLoading,false);
rerun=defer();first=p.openRerunSnapshot('done');p.dropRerunDraft();
rerun.resolve({snapshot});await first;
assert.equal(p.comfyui.detail,null);assert.equal(p.comfyui.rerun,null);
""")

    def test_late_submit_success_preserves_new_workflow_form(self):
        self.run_case(r"""
const submitted=defer();
context.api=async(path,options)=>options?.method==='POST'?submitted.promise:
  path.endsWith('/next')?{workflow:{id:'next',params:[]}}:{tasks:[]};
p.comfyui.selectedId='old';p.comfyui.detail={id:'old',params:[]};
const pending=p.submitTask();await p.selectWorkflow('next');
submitted.resolve({task:{id:'accepted-old'}});await pending;
assert.equal(p.comfyui.detail.id,'next');assert.equal(p.comfyui.selectedId,'next');
assert.equal(p.comfyui.submitting,false);
""")

    def test_workflow_detail_ignores_old_success_failure_clear_and_removed_scheme(self):
        self.run_case(r"""
for(const oldFails of [false,true]){
  const {scheme}=fixture(),old=defer(),next=defer();
  context.api=path=>path.endsWith('/old')?old.promise:next.promise;
  const first=p.loadBatchWorkflowDetail(scheme,'old');
  const second=p.loadBatchWorkflowDetail(scheme,'next');
  next.resolve({workflow:{id:'next',params:[]}});await second;
  if(oldFails)old.reject(new Error('旧请求失败'));else old.resolve({workflow:{id:'old',params:[]}});
  await first;
  assert.equal(scheme.workflow_id,'next');assert.equal(scheme.detail.id,'next');
  assert.equal(scheme.loading,false);assert.equal(p.batch.blockedMessage,'');
}
for(const remove of [false,true]){
  const {scheme}=fixture(),old=defer();context.api=()=>old.promise;
  const pending=p.loadBatchWorkflowDetail(scheme,'old');
  if(remove)p.batch.draft.schemes=[];else await p.loadBatchWorkflowDetail(scheme,'');
  const loading=scheme.loading;
  old.resolve({workflow:{id:'old',params:[]}});await pending;
  assert.equal(scheme.detail,null);assert.equal(scheme.mapping,null);
  assert.equal(scheme.loading,loading,'旧响应不能改写已失效方案的loading');
  if(!remove)assert.equal(scheme.loading,false,'清空选择应立即结束加载态');
}
""")

    def test_late_batch_responses_and_repeated_entry_cannot_stop_new_poll(self):
        self.run_case(r"""
const old=defer(),next=defer();let calls=0;
context.api=path=>{calls++;return path.endsWith('/old')?old.promise:next.promise;};
p.batch.view='run';p.batch.runId='old';p.startBatchPolling();p.startBatchPolling();
assert.equal(calls,1,'同一代请求未完成时重复进入不能叠加请求');
p.batch.runId='next';p.startBatchPolling();
next.resolve({batch:{id:'next',items:[{status:'running'}]}});await flush();
const activeTimer=p.batch.runTimer;
old.resolve({batch:{id:'old',items:[{status:'completed'}]}});await flush();
assert.equal(p.batch.runData.id,'next');assert.equal(p.batch.runTimer,activeTimer);
assert.ok(timers.has(activeTimer),'过期终态不得停止新轮询');
const again=defer();context.api=()=>again.promise;
timers.get(activeTimer)();p.stopBatchPolling();
again.resolve({batch:{id:'next',items:[{status:'completed'}]}});await flush();
assert.equal(p.batch.runData.items[0].status,'running','离开后返回的响应不得落地');
open=false;p.startBatchPolling();assert.equal(p.batch.runPoll,null,'关闭工作台不得新开轮询');
open=true;page='library';p.startBatchPolling();assert.equal(p.batch.runPoll,null);
page='comfyui';root.dataset.comfyuiPane='run';p.startBatchPolling();assert.equal(p.batch.runPoll,null);
""")

    def test_conversion_preserves_edited_or_removed_items_and_changed_inputs(self):
        self.run_case(r"""
for(const mutate of [
  ({item})=>{item.prompt='手填提示词';},({item})=>{item.script='新剧本';},
  ({item})=>{item.files['0']={path:'/managed/replaced.png'};},
  ({scheme})=>{scheme.mapping.media_ports.reverse();},
  ({scheme})=>{scheme.fixed.extra='new';},
  ()=>{p.batch.convert.template=BATCH_H3_REFERENCE_TEMPLATE;},
  ()=>{p.batch.convert.model='changed-model';},
  ({scheme})=>{scheme.detail={...scheme.detail};},
  ({scheme})=>{scheme.items=[];},
]){
  const f=fixture(),done=defer();context.api=async()=>({task:{id:'convert1'}});p.setWait(()=>done.promise);
  const pending=p.batchConvert(f.scheme,0);await flush();mutate(f);done.resolve('过期模型结果');
  assert.equal(await pending,false);assert.notEqual(f.item.prompt,'过期模型结果');
}
const f=fixture(),done=defer();context.api=async()=>({task:{id:'convert2'}});p.setWait(()=>done.promise);
const pending=p.batchConvert(f.scheme,0);await flush();
f.scheme.items.unshift({script:'前方新增',prompt:'',files:{}});done.resolve('正确条目结果');
assert.equal(await pending,true);assert.equal(f.item.prompt,'正确条目结果');assert.equal(f.scheme.items[0].prompt,'');
""")

    def test_convert_all_tracks_original_objects_after_row_deletion(self):
        self.run_case(r"""
const f=fixture(),first=defer(),sent=[];
const second={...f.item,script:'第二条',files:{},prompt:''},third={...f.item,script:'第三条',files:{},prompt:''};
f.scheme.items.push(second,third);let waits=0;
context.api=async(_path,options)=>{sent.push(options.body.user_request);return {task:{id:String(sent.length)}};};
p.setWait(()=>++waits===1?first.promise:Promise.resolve('后续转换结果'));
const pending=p.batchConvertAll();await flush();f.scheme.items.splice(1,1);first.resolve('首条结果');await pending;
assert.equal(sent.length,2);assert.match(sent[1],/第三条/);assert.equal(third.prompt,'后续转换结果');assert.equal(second.prompt,'');
""")

    def test_port_toggle_reorder_and_retarget_keep_correct_files_for_request_and_submission(self):
        self.run_case(r"""
const {scheme,item,ports}=fixture();
p.changeBatchMediaPorts(scheme,()=>{ports[0].checked=false;});
assert.deepEqual(JSON.parse(JSON.stringify(item.files)),{'0':{path:'/managed/b.png'},'1':{path:'/managed/c.png'}});
p.changeBatchMediaPorts(scheme,()=>{ports[0].checked=true;});
assert.equal(item.files['0'],undefined);assert.equal(item.files['1'].path,'/managed/b.png');
p.changeBatchMediaPorts(scheme,()=>{[ports[1],ports[2]]=[ports[2],ports[1]];});
assert.equal(item.files['1'].path,'/managed/c.png');assert.equal(item.files['2'].path,'/managed/b.png');
p.changeBatchMediaPorts(scheme,()=>{ports[1].node_id='4';});
assert.equal(item.files['1'],undefined);assert.equal(item.files['2'].path,'/managed/b.png');
const request=buildBatchConvertRequest(scheme.detail,scheme.mapping,item,p.batch.convert);
assert.deepEqual(request.images.map(file=>file.path),['/managed/b.png']);
let submitted;context.api=async(_path,options)=>{submitted=options.body;return {batch:{id:'submitted'}};};
open=false;await p.submitBatch();
assert.equal(submitted.schemes[0].items[0].media_inputs[0].node_id,'2');
assert.equal(submitted.schemes[0].items[0].media_inputs[0].path,request.images[0].path);
""")

    def test_upload_uses_selected_port_ordinal_and_revalidates_after_await(self):
        self.run_case(r"""
const {scheme,item,ports}=fixture();p.changeBatchMediaPorts(scheme,()=>{ports[0].checked=false;});
const tile={dataset:{scheme:scheme.id,item:'0',port:'0'}};
const file=new File(['bytes'],'image.png',{type:'image/png'});
context.api=async()=>({path:'/managed/replaced-b.png',name:'image.png'});
await p.batchUploadTiles([{tile,file}]);assert.equal(item.files['0'].path,'/managed/replaced-b.png');assert.equal(item.files['1'].path,'/managed/c.png');
const later=defer();context.api=()=>later.promise;
const pending=p.batchUploadTiles([{tile,file}]);await flush();
p.changeBatchMediaPorts(scheme,()=>{ports[1].node_id='changed';});
later.resolve({path:'/managed/stale.png'});await pending;
assert.equal(item.files['0'],undefined);assert.equal(item.files['1'].path,'/managed/c.png');
const f=fixture(),first=defer();let uploads=0;
context.api=()=>{uploads++;return uploads===1?first.promise:Promise.resolve({path:'/managed/second-upload.png'});};
const tile0={dataset:{scheme:f.scheme.id,item:'0',port:'0'}};
const tile1={dataset:{scheme:f.scheme.id,item:'0',port:'1'}};
const queued=p.batchUploadTiles([{tile:tile0,file},{tile:tile1,file}]);await flush();
p.changeBatchMediaPorts(f.scheme,()=>{f.ports[1].checked=false;});
first.resolve({path:'/managed/first-upload.png'});await queued;
assert.equal(uploads,1,'排队中原目标已失效时不能把旧序号用于另一口');
assert.equal(f.item.files['1'].path,'/managed/c.png');
""")


if __name__ == "__main__":
    unittest.main()
