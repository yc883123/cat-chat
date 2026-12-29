"""执行真实批量函数，检查草稿保存、恢复与迟到回包的归属。"""
from __future__ import annotations

import shutil
import subprocess
import unittest

from tests.test_comfyui_async_state import HARNESS, ROOT


SETUP = r"""
const storage = new Map();
context.localStorage={getItem:key=>storage.get(key)||null,setItem:(key,value)=>storage.set(key,value),removeItem:key=>storage.delete(key)};
context.state.bootstrap.data_location={data_dir:'/managed'};
function savedFixture(){
  const f=fixture();
  f.scheme.detail.workflow_fingerprint='fingerprint1';
  f.scheme.detail.params.forEach(slot=>{slot.field_type='image';slot.control='media';});
  f.item.files={'0':{path:'/managed/uploads/a.png',name:'a.png',thumb_path:''}};
  f.item.prompt='保留的提示词';p.batch.draft.title='恢复批次';p.batch.draft.unload_after=true;
  const detail=JSON.parse(JSON.stringify(f.scheme.detail));
  const raw=context.encodeBatchDraft(p.batch.draft,p.batch.convert);
  return {...f,detail,raw};
}
function reload(raw){
  if(raw)storage.set(context.BATCH_DRAFT_KEY,raw);
  p.batch.draft=null;p.batch.draftLoaded=false;p.batch.draftSavedText='';p.batch.draftStatus='';p.batch.draftError='';
  p.ensureBatchDraft();
}
"""


@unittest.skipUnless(shutil.which("node"), "需要 Node.js 执行前端逻辑")
class ComfyuiDraftStateTests(unittest.TestCase):
    def run_case(self, body: str):
        result = subprocess.run(
            [shutil.which("node"), "--input-type=module", "-"], input=HARNESS + SETUP + body,
            cwd=ROOT, text=True, encoding="utf-8", capture_output=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_chat_handoff_defers_workflow_and_file_checks_until_explicit_load(self):
        self.run_case(r"""
const f=savedFixture(), calls=[];
context.api=async path=>{calls.push(path);return path==='/api/uploads/check'?{missing:[]}:{workflow:f.detail};};
p.comfyui.localHandoff=true;reload(f.raw);context.enterBatchPane();await flush();
const s=p.batch.draft.schemes[0];
assert.deepEqual(calls,[]);assert.equal(s.restoreDraft.fingerprint,'fingerprint1');
assert.match(context.batchSchemeMarkup(s,0),/读取工作流/);
p.flushBatchDraft();assert.equal(storage.get(context.BATCH_DRAFT_KEY),f.raw);
p.comfyui.localHandoff=false;context.enterBatchPane();context.enterBatchPane();await flush();
assert.deepEqual(calls,['/api/comfyui/workflows/workflow1','/api/uploads/check']);
assert.equal(s.items[0].prompt,'保留的提示词');assert.equal(s.restoreDraft,null);
""")

    def test_restore_loads_authoritative_workflow_and_checks_uploaded_files(self):
        self.run_case(r"""
const f=savedFixture(),calls=[];
context.api=async(path,options)=>{calls.push({path,body:options?.body});return path==='/api/uploads/check'?{missing:[]}:{workflow:f.detail};};
reload(f.raw);await flush();
const s=p.batch.draft.schemes[0];
assert.equal(p.batch.draft.title,'恢复批次');assert.equal(p.batch.draft.unload_after,true);
assert.equal(s.items[0].prompt,'保留的提示词');assert.equal(s.items[0].files['0'].path,'/managed/uploads/a.png');
assert.notEqual(s.detail,null);assert.equal(s.loading,false);assert.equal(s.filesUnverified,false);
assert.equal(s.restoreDraft,null);assert.equal(s.restoreNeedsReview,false);
assert.deepEqual(calls.map(row=>row.path),['/api/comfyui/workflows/workflow1','/api/uploads/check']);
assert.deepEqual(Array.from(calls[1].body.paths),['/managed/uploads/a.png']);
""")

    def test_parameter_fingerprint_keeps_mapping_when_only_the_graph_changes(self):
        self.run_case(r"""
const f=savedFixture();
f.scheme.detail.params_fingerprint='same-params';
f.scheme.detail.params.push({node_id:'7',field_name:'seed',field_type:'number'});
f.scheme.fixed={'7|seed':21};
f.scheme.mapping.media_ports.reverse();
const raw=context.encodeBatchDraft(p.batch.draft,p.batch.convert);
const detail={...f.scheme.detail,workflow_fingerprint:'new-graph'};
context.api=async path=>path==='/api/uploads/check'?{missing:[]}:{workflow:detail};
reload(raw);await flush();
const s=p.batch.draft.schemes[0];
assert.equal(s.restoreNeedsReview,false);assert.equal(s.mapping.media_ports[0].node_id,'3');
assert.equal(s.fixed['7|seed'],21);assert.equal(s.items[0].files['0'].name,'a.png');
detail.params_fingerprint='new-params';reload(raw);await flush();
const changed=p.batch.draft.schemes[0];
assert.equal(changed.restoreNeedsReview,true);assert.deepEqual(Object.keys(changed.fixed),[]);
assert.equal(changed.items[0].prompt,'保留的提示词');
""")

    def test_changed_workflow_preserves_text_and_blocks_submit_until_review(self):
        self.run_case(r"""
const f=savedFixture();let submitted=0;f.detail.workflow_fingerprint='fingerprint2';
context.api=async(path)=>{if(path==='/api/comfyui/batches'){submitted++;return {batch:{id:'new'}};}return {workflow:f.detail};};
reload(f.raw);await flush();const s=p.batch.draft.schemes[0];
assert.equal(s.restoreNeedsReview,true);assert.deepEqual(Object.keys(s.items[0].files),[]);
assert.equal(s.items[0].script,'旧剧本');assert.equal(s.items[0].prompt,'保留的提示词');
await p.submitBatch();assert.equal(submitted,0);assert.match(messages.at(-1),/先完成草稿/);
const target={dataset:{batchAction:'confirm-restored-workflow',scheme:s.id},closest:selector=>selector==='[data-batch-action]'?target:null};
p.onBatchClick({target,preventDefault(){}});assert.equal(s.restoreNeedsReview,false);
open=false;await p.submitBatch();assert.equal(submitted,1);
""")

    def test_clear_invalidates_late_detail_and_conversion_and_does_not_revive_storage(self):
        self.run_case(r"""
const f=savedFixture(),later=defer();context.api=()=>later.promise;
reload(f.raw);const old=p.batch.draft.schemes[0];
p.scheduleBatchDraftSave();p.clearBatchDraft();p.flushBatchDraft();
later.resolve({workflow:f.detail});await flush();
assert.equal(old.detail,null);assert.equal(storage.has(context.BATCH_DRAFT_KEY),false);
assert.equal(p.batch.draft.title,'');assert.equal(p.batch.draft.schemes[0].items.length,0);
reload();assert.equal(p.batch.draft.schemes[0].items.length,0);
const second=savedFixture(),done=defer();p.batch.draftLoaded=true;second.item.prompt='';
context.api=async()=>({task:{id:'old-convert'}});p.setWait(()=>done.promise);
const pending=p.batchConvert(second.scheme,0);await flush();p.clearBatchDraft();done.resolve('迟到结果');
assert.equal(await pending,false);assert.notEqual(second.item.prompt,'迟到结果');
p.flushBatchDraft();assert.equal(storage.has(context.BATCH_DRAFT_KEY),false);
""")

    def test_missing_foreign_or_unverifiable_files_never_restore_as_ready(self):
        self.run_case(r"""
const f=savedFixture();let checks=0;
context.api=async(path)=>{if(path==='/api/uploads/check'){checks++;return {missing:['/managed/uploads/a.png']};}return {workflow:f.detail};};
reload(f.raw);await flush();let s=p.batch.draft.schemes[0];
assert.deepEqual(Object.keys(s.items[0].files),[]);assert.match(s.restoreNotice,/失效/);
context.state.bootstrap.data_location.data_dir='/other-instance';checks=0;
reload(f.raw);await flush();s=p.batch.draft.schemes[0];
assert.deepEqual(Object.keys(s.items[0].files),[]);assert.equal(checks,0,'不把外部目录交给只检查当前缓存树的接口');
context.state.bootstrap.data_location.data_dir='/managed';
context.api=async(path)=>{if(path==='/api/uploads/check')throw new Error('断线');return {workflow:f.detail};};
reload(f.raw);await flush();s=p.batch.draft.schemes[0];assert.equal(s.filesUnverified,true);
await p.submitBatch();assert.match(messages.at(-1),/先完成草稿/);
context.api=async()=>({missing:[]});await p.checkBatchRestoredFiles(s);assert.equal(s.filesUnverified,false);
""")

    def test_input_debounce_pagehide_flush_and_storage_failure_keep_live_draft(self):
        self.run_case(r"""
const f=savedFixture();p.batch.draftLoaded=true;p.batch.draftSavedText='';
const target={dataset:{scheme:f.scheme.id,item:'0',batchItem:'script'},value:'用户新写的剧本',matches:()=>false,closest:()=>null};
p.onBatchInput({target});const timerId=p.batch.draftSaveTimer;
target.value='最后一次输入';p.onBatchInput({target});assert.notEqual(p.batch.draftSaveTimer,timerId);
assert.equal(timers.has(timerId),false,'防抖取消旧保存');p.flushBatchDraft();
assert.equal(context.decodeBatchDraft(storage.get(context.BATCH_DRAFT_KEY)).draft.schemes[0].items[0].script,'最后一次输入');
context.localStorage.setItem=()=>{const error=new Error('Quota');error.name='QuotaExceededError';throw error;};
f.item.script='空间不足时仍留在界面';p.flushBatchDraft();
assert.match(p.batch.draftStatus,/草稿未保存/);assert.equal(f.item.script,'空间不足时仍留在界面');
const count=messages.length;p.flushBatchDraft();assert.equal(messages.length,count,'同一错误不反复刷提示');
context.localStorage.setItem=(key,value)=>storage.set(key,value);p.flushBatchDraft();assert.equal(p.batch.draftStatus,'草稿已保存到本机');
""")

    def test_fixed_parameter_input_is_recorded_and_corrupt_or_unknown_storage_does_not_break_entry(self):
        self.run_case(r"""
const f=savedFixture();p.batch.draftLoaded=true;
const target={dataset:{scheme:f.scheme.id,batchFixed:'7|steps'},value:'24',matches:selector=>selector==='[data-batch-fixed]'};
p.onBatchInput({target});assert.equal(f.scheme.fixed['7|steps'],'24');
for(const raw of ['{bad','{"version":42}','{"version":1,"draft":null}']){
  reload(raw);assert.equal(p.batch.draft.schemes.length,1);assert.equal(p.batch.draft.schemes[0].items.length,0);
  assert.match(p.batch.draftStatus,/草稿未恢复/);
}
""")

    def test_copy_keeps_review_and_file_restrictions_and_restarts_pending_detail(self):
        self.run_case(r"""
const f=savedFixture();f.scheme.restoreNeedsReview=true;
const reviewed=p.addBatchScheme(f.scheme);assert.equal(reviewed.restoreNeedsReview,true);
f.scheme.restoreNeedsReview=false;f.scheme.filesUnverified=true;
context.api=async()=>{throw new Error('仍断线');};
const unchecked=p.addBatchScheme(f.scheme);await flush();assert.equal(unchecked.filesUnverified,true);
const later=defer();context.api=()=>later.promise;
f.scheme.detail=null;f.scheme.loading=true;
const pending=p.addBatchScheme(f.scheme);assert.equal(pending.loading,true);
later.resolve({workflow:f.detail});await flush();assert.notEqual(pending.detail,null);assert.equal(pending.loading,false);
const saved=context.decodeBatchDraft(f.raw).draft.schemes[0];
f.scheme.restoreDraft=saved;f.scheme.restoreNeedsReview=true;f.scheme.detail=null;
context.api=async(path)=>path==='/api/uploads/check'?{missing:[]}:{workflow:{...f.detail,workflow_fingerprint:'changed'}};
const restoring=p.addBatchScheme(f.scheme);await flush();assert.equal(restoring.restoreNeedsReview,true);
assert.equal(restoring.items[0].prompt,'保留的提示词');
""")

    def test_restoring_many_schemes_does_not_rely_on_clock_or_random_for_identity(self):
        self.run_case(r"""
const f=savedFixture(),saved=context.decodeBatchDraft(f.raw);
saved.draft.schemes=Array.from({length:50},()=>JSON.parse(JSON.stringify(saved.draft.schemes[0])));
const raw=context.encodeBatchDraft(saved.draft,saved.convert);
vm.runInContext('Date.now=()=>123456;Math.random=()=>0;',context);
const later=defer();let loads=0;context.api=()=>{loads++;return later.promise;};
reload(raw);const ids=p.batch.draft.schemes.map(scheme=>scheme.id);
assert.equal(ids.length,50);assert.equal(new Set(ids).size,50);assert.equal(loads,50);
later.resolve({workflow:f.detail});await flush();
assert.ok(p.batch.draft.schemes.every(scheme=>scheme.detail!==null&&scheme.loading===false));
""")

    def test_history_edit_flushes_ordinary_backup_and_cancel_keeps_interaction(self):
        self.run_case(r"""
const f=savedFixture();p.batch.draftLoaded=true;
p.batch.convert.system_prompt='普通草稿转换规则';
const ordinary=p.batch.draft,convert={...p.batch.convert};
p.scheduleBatchDraftSave();
vm.runInContext('setComfyuiPane=()=>{};',context);
context.api=async()=>({batch:{id:'history',title:'历史批次临时稿',items:[],schemes:[]}});
await p.openBatchForEdit('history');
assert.equal(p.batch.editMode,true);assert.equal(p.batch.editBackup.draft,ordinary);
p.batch.draft.schemes[0].items[0].prompt='历史编辑中新增的内容';
p.batch.convert.system_prompt='历史临时转换规则';
p.flushBatchDraft();
let saved=context.decodeBatchDraft(storage.get(context.BATCH_DRAFT_KEY));
assert.equal(saved.draft.title,'恢复批次');
assert.equal(saved.draft.schemes[0].items[0].prompt,'保留的提示词');
assert.equal(saved.convert.system_prompt,'普通草稿转换规则');
const savedRaw=storage.get(context.BATCH_DRAFT_KEY);
p.clearBatchDraft();assert.equal(p.batch.editMode,true);
assert.equal(storage.get(context.BATCH_DRAFT_KEY),savedRaw);
p.exitBatchHistoryEdit();
assert.equal(p.batch.draft,ordinary);assert.equal(p.batch.editMode,false);
assert.equal(JSON.stringify(p.batch.convert),JSON.stringify(convert));
p.flushBatchDraft();assert.equal(storage.get(context.BATCH_DRAFT_KEY),savedRaw);
// 没有普通稿时也不能把历史临时稿写入本机。
p.batch.draft=null;await p.openBatchForEdit('history');
p.batch.draft.title='不得保存的历史稿';p.flushBatchDraft();
assert.equal(storage.get(context.BATCH_DRAFT_KEY),savedRaw);
""")

    def test_pending_restore_keeps_latest_text_extras_fixed_and_replaced_file(self):
        self.run_case(r"""
const f=savedFixture(),detail=defer(),files=defer();
f.detail.params.push({node_id:'7',field_name:'steps',field_type:'number'});
context.api=path=>path==='/api/uploads/check'?files.promise:detail.promise;
reload(f.raw);const scheme=p.batch.draft.schemes[0],item=scheme.items[0];
item.script='恢复期间的新剧本';item.prompt='恢复期间的新提示词';
item.extras={'7|steps':'新扩展输入'};scheme.fixed={'7|steps':'24'};
p.flushBatchDraft();
let saved=context.decodeBatchDraft(storage.get(context.BATCH_DRAFT_KEY)).draft.schemes[0];
assert.equal(saved.fixed['7|steps'],'24');assert.equal(saved.items[0].prompt,'恢复期间的新提示词');
detail.resolve({workflow:f.detail});await flush();
assert.equal(item.script,'恢复期间的新剧本');assert.equal(item.prompt,'恢复期间的新提示词');
assert.equal(item.extras['7|steps'],'新扩展输入');assert.equal(scheme.fixed['7|steps'],'24');
assert.equal(scheme.checkingFiles,true);
item.files['0']={path:'/managed/uploads/new.png',name:'new.png'};
files.resolve({missing:['/managed/uploads/a.png']});await flush();
assert.equal(item.files['0'].path,'/managed/uploads/new.png');
p.flushBatchDraft();saved=context.decodeBatchDraft(storage.get(context.BATCH_DRAFT_KEY)).draft.schemes[0];
assert.equal(saved.items[0].files['0'].path,'/managed/uploads/new.png');
""")

    def test_ordinary_restore_can_finish_while_parked_in_history_edit(self):
        self.run_case(r"""
const f=savedFixture(),later=defer();
context.api=path=>path.startsWith('/api/comfyui/workflows/')?later.promise:
  Promise.resolve(path==='/api/uploads/check'?{missing:[]}:{batch:{id:'history',title:'历史',items:[],schemes:[]}});
reload(f.raw);const ordinary=p.batch.draft,scheme=ordinary.schemes[0];
vm.runInContext('setComfyuiPane=()=>{};',context);
await p.openBatchForEdit('history');assert.equal(p.batch.editMode,true);
later.resolve({workflow:f.detail});await flush();
assert.equal(scheme.loading,false);assert.notEqual(scheme.detail,null);
assert.equal(scheme.restoreDraft,null);assert.equal(scheme.filesUnverified,false);
p.flushBatchDraft();assert.equal(context.decodeBatchDraft(storage.get(context.BATCH_DRAFT_KEY)).draft.title,'恢复批次');
p.exitBatchHistoryEdit();assert.equal(p.batch.draft,ordinary);assert.equal(scheme.loading,false);
""")
