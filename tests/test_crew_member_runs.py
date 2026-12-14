"""Member chat binding and standard Run protocol against a loopback provider."""
from concurrent.futures import ThreadPoolExecutor
import json
import unittest
import urllib.error
import urllib.request

import test_crew_e2e as wire


class MemberRunsTests(unittest.TestCase):
    setUp = wire.CrewWireTests.setUp
    serve = wire.CrewWireTests.serve
    api = wire.CrewWireTests.api
    create_team = wire.CrewWireTests.create_team
    wait_for_reply = wire.CrewWireTests.wait_for_reply
    # 成员 id 由 CrewWireTests 统一生成；借用 setUp 的类必须一并借用这两个，
    # 否则夹具在 setUp 里读不到 AGENT_SUFFIX / agent_id（AttributeError 而非断言失败）。
    AGENT_SUFFIX = wire.CrewWireTests.AGENT_SUFFIX
    agent_id = wire.CrewWireTests.agent_id

    def bind(self, crew, mid='director'):
        return self.api(f'/{crew}/members/{mid}/conversation', {})['conversation_id']

    def chat(self, cid, message, **extra):
        body = json.dumps({'conversation_id':cid,'message':message,**extra}).encode()
        req = urllib.request.Request(self.base.removesuffix('/crews')+'/chat',data=body,
                                     headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=10) as response:
            self.assertIn('application/x-ndjson', response.headers['Content-Type'])
            return [json.loads(line) for line in response if line.strip()]

    def test_concurrent_binding_is_owned_hidden_and_goal_ineligible(self):
        crew = self.create_team()
        with ThreadPoolExecutor(4) as pool:
            ids = list(pool.map(lambda _:self.bind(crew),range(4)))
        self.assertEqual(len(set(ids)),1)
        cid = ids[0]
        other = self.bind(crew,'writer')
        self.assertNotEqual(cid,other)
        self.assertEqual(self.app.storage.list_conversations(),[])
        self.assertEqual(self.app.storage.find_conversations(),[])
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.bind(crew,'absent')
        self.assertEqual(err.exception.code,404)
        with self.assertRaisesRegex(ValueError,'主对话'):
            self.app.goals.submit({'conversation_id':cid,'message':'x','request_id':'no-goal'})
        self.assertEqual(self.app.api_update_conversation_settings(cid,{'agent_id':'writer'})[1],409)
        with self.assertRaisesRegex(ValueError,'模型'):
            self.app.runs.submit_chat({'conversation_id':cid,'message':'x','model_key':'online:writer'})

    def test_old_member_workspace_uses_default(self):
        from pathlib import Path
        cid = self.bind(self.create_team())
        default = self.app.config.resolve_workspace_dir()
        stale = default.parent / 'old-member-workspace'
        with self.app.storage._connect() as db:
            db.execute('UPDATE conversations SET workspace_dir=? WHERE id=?', (str(stale), cid))
        for payload in ({'workspace_dir':str(stale)}, {'workspace_group':'other'}):
            self.assertEqual(self.app.api_update_conversation_settings(cid,payload)[1],409)
        self.script['director'] = ['done']
        self.chat(cid, 'check default workspace')
        reply = self.app.storage.get_conversation(cid)['messages'][-1]
        snapshot = self.app.storage.get_run_snapshot(reply['metadata']['run_id'])
        self.assertEqual(Path(snapshot['workspace_dir']).resolve(), default.resolve())

    def test_member_policy_frozen_for_native_group_and_direct_calls(self):
        from threading import Event
        from unittest.mock import patch
        from naiba.core.contracts import CREW_MEMBER_FIELDS
        crew = self.create_team()
        config = self.app.crews.store.get_crew(crew)
        members = [{k:m[k] for k in CREW_MEMBER_FIELDS} for m in config['members']]
        members[0].update(permission_mode='full', reasoning_effort='high')
        members[1].update(permission_mode='auto', reasoning_effort='low')
        def save(rev, ask):
            self.app.crews.configure(crew,dict(name=config['name'],members=members,expected_revision=rev,
                rules={'ask_before_execute':ask},request_id='edit-'+str(rev)))
        save(1, True)
        cid = self.bind(crew)
        for key, value in [('permission_mode','auto'), ('reasoning_effort','off'), ('deep_reasoning_enabled',True)]:
            self.assertEqual(self.app.api_update_conversation_settings(cid,{key:value})[1],409)
        self.script.update(director=['original','new direct'],writer=['group writer'])
        entered, release = Event(), Event()
        original = self.app.runs._run_chat
        def paused(*args, **kwargs):
            entered.set()
            release.wait(8)
            return original(*args, **kwargs)
        with patch.object(self.app.runs, '_run_chat', paused):
            self.api(f'/{crew}/messages',dict(request_id='start',content='start',recipient_ids=['director']))
            try:
                self.assertTrue(entered.wait(5))
                members[0].update(permission_mode='confirm', reasoning_effort='off')
                save(2, False)
            finally:
                release.set()
            page = self.wait_for_reply(crew,'original')
        def policy(rid):
            snap = self.app.storage.get_run_snapshot(rid)
            return tuple(snap[k] for k in ('permission_mode','reasoning_effort','crew_ask_before_execute'))
        self.assertEqual(policy(next(m['run_id'] for m in page['messages'] if m['content']=='original')), ('full','high',True))
        self.assertEqual(self.requests[-1][1]['reasoning_effort'],'high')
        self.chat(cid,'next direct')
        msg = self.app.storage.get_conversation(cid)['messages'][-1]
        self.assertEqual(policy(msg['metadata']['run_id']), ('confirm','off',False))
        self.assertNotIn('reasoning_effort',self.requests[-1][1])
        self.api(f'/{crew}/messages',dict(request_id='writer',content='reply',recipient_ids=['writer']))
        page = self.wait_for_reply(crew,'group writer')
        self.assertEqual(policy(next(m['run_id'] for m in page['messages'] if m['content']=='group writer')), ('auto','low',False))
        self.assertEqual(self.requests[-1][1]['reasoning_effort'],'low')

    def test_standard_chat_revision_and_dispatch_attach_to_same_real_member(self):
        crew = self.create_team()
        cid = self.bind(crew)
        self.script['director'] = ['first private reply','revised private reply','group reply']
        events = self.chat(cid,'private sentinel 4938')
        self.assertIn('done', [e['type'] for e in events])
        conv = self.app.storage.get_conversation(cid)
        source = conv['messages'][0]
        self.assertEqual(conv['messages'][-1]['content'],'first private reply')
        self.assertEqual(conv['conv_kind'],'crew_member')
        self.chat(cid,'revise',revision_of_message_id=source['id'])
        revised = self.app.storage.get_conversation(cid)['messages'][-1]
        self.assertEqual(revised['metadata']['allowed_tools'],[])
        with self.assertRaisesRegex(ValueError,'修订来源'):
            self.app.runs.submit_chat({'conversation_id':self.bind(crew,'writer'),'message':'foreign','revision_of_message_id':source['id']})
        self.api(f'/{crew}/messages', {'request_id':'task','content':'current public task','recipient_ids':['director']})
        page = self.wait_for_reply(crew,'group reply')
        msg = next(m for m in page['messages'] if m['content']=='group reply')
        run = self.app.runs.get(msg['run_id'])
        self.assertEqual(run['conversation_id'],cid)
        self.assertEqual(run['agent_id'],'director')
        payload = json.dumps(self.requests[-1][1]['messages'],ensure_ascii=False)
        self.assertIn('private sentinel', payload)  # direct text is public in this crew
        self.assertEqual(msg['native_message']['id'], run['detail']['message_id'])
        self.assertIn('current public task',payload)
        self.assertFalse(self.app.storage.list_conversations())
        media = {'name':'late.png','kind':'image','source':'late.png'}
        self.app.storage.merge_message_metadata(cid,run['detail']['message_id'],{
            'attachments':[media], 'tool_runs':[{'tool':'comfyui_batch','success':True,
            'arguments':{'prompt':'private tool prompt'},'result':'private tool result',
            'media':[media,{'source':'private tool reference'}]}],
            'usage':{'input_tokens':17,'output_tokens':6,'requests_detail':['private tool detail']}})
        delta = self.api(f"/{crew}/messages?after={msg['seq']}&native_after={page['native_cursor']}")
        self.assertEqual(delta['native_updates'][0]['message_id'], msg['id'])
        public = delta['native_updates'][0]['native_message']['metadata']
        self.assertEqual(public['attachments'][0]['name'],'late.png')
        card = {'tool':'comfyui_batch','success':True,'media':[media]}
        self.assertEqual(public['tool_runs'],[card])
        self.assertEqual(public['activity'],[{'type':'tool','run':card}])
        self.assertEqual(public['usage'],{'input_tokens':17,'output_tokens':6})
        self.assertNotIn('private tool',json.dumps(public))
        self.assertEqual(self.api(f"/{crew}/messages/{msg['id']}/native")['native_message'],delta['native_updates'][0]['native_message'])
        self.app.storage.set_session_start(cid,msg['native_message']['id'])
        self.script['director'].append('after reset')
        self.api(f'/{crew}/messages',{'request_id':'fresh','content':'fresh task','recipient_ids':['director']})
        self.wait_for_reply(crew,'after reset')
        self.assertNotIn('private sentinel',json.dumps(self.requests[-1][1]['messages']))

    def independent_work(self):
        from unittest.mock import patch
        complete = self.app.models.complete
        def model(profile, messages, options, *args, **kwargs):
            if options.get('crew_decision'):
                return json.dumps({'action':'new','reply':''})
            return complete(profile,messages,options,*args,**kwargs)
        mock = patch.object(self.app.models,'complete',model)
        mock.start()
        self.addCleanup(mock.stop)

    def wait_for_decisions(self, crew):
        import time
        deadline = time.monotonic()+5
        while time.monotonic()<deadline:
            with self.app.storage._connect() as db:
                if not db.execute("SELECT 1 FROM crew_decisions WHERE crew_id=? AND status='pending'", (crew,)).fetchone():
                    return
            time.sleep(.01)
        self.fail('member input decision timed out')

    def test_member_fifo_survives_refresh_and_preempts_automatic_assignment(self):
        self.independent_work()
        import threading
        import time
        from unittest.mock import patch
        crew = self.create_team()
        cid = self.bind(crew,'writer')
        entered, release = threading.Event(), threading.Event()
        original = self.app.runs._run_chat
        calls = []
        def blocked(rid, *args, **kwargs):
            row = self.app.runs.get(rid)
            if row['conversation_id'] == cid:
                calls.append(row['message'])
                if len(calls) == 1:
                    entered.set()
                    release.wait(8)
            return original(rid,*args,**kwargs)
        self.script.update(director=[json.dumps({'crew_action':'assign','member_id':'writer','content':'auto_assignment'}),'accepted'],
                           writer=['original result','private result','group result','next private result','automatic result'])
        def direct(text):
            body = {'conversation_id':cid,'message':text,'request_id':text,'member_receipt_only':True}
            req = urllib.request.Request(self.base.removesuffix('/crews')+'/chat',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
            with urllib.request.urlopen(req,timeout=5) as res:
                return res.status,json.load(res)
        with patch.object(self.app.runs,'_run_chat',blocked):
            rid = direct('original')[1]['run_id']
            self.assertTrue(entered.wait(3))
            try:
                self.api(f'/{crew}/messages',{'request_id':'assign','content':'delegate','recipient_ids':['director']})
                deadline = time.monotonic()+6
                while not any(m['content']=='auto_assignment' for m in self.api(f'/{crew}/messages')['messages']):
                    self.assertLess(time.monotonic(),deadline)
                    time.sleep(.03)
                self.assertEqual(direct('private one')[0],202)
                self.api(f'/{crew}/messages',{'request_id':'next','content':'group two','recipient_ids':['writer']})
                receipt = direct('private three')
                self.wait_for_decisions(crew)
                self.assertEqual(receipt[0],202)
                self.assertEqual(direct('private three')[0],202)
                self.assertEqual(self.app.storage.active_run(cid)['id'],rid)
                queue = self.api(f'/{crew}/messages')['runtime']['member_queue']
                self.assertEqual([r['preview'] for r in queue],['private one','group two','private three'])
                with urllib.request.urlopen(self.base.removesuffix('/crews')+'/conversations/'+cid) as res:
                    inbox = json.load(res)['member_queue']
                    self.assertEqual([{k:v for k,v in item.items() if k not in ('content','attachments')} for item in inbox],queue)
                    self.assertEqual([item['content'] for item in inbox],['private one','group two','private three'])
                wait,note = self.app.storage.create_job_wait(conversation_id=cid,origin_run_id=rid,target_job_ids=['old'],snapshot={})
                self.assertIsNone(wait)
                self.assertIn('人工指令',note)
            finally:
                release.set()
            self.wait_for_reply(crew,'accepted')
            self.assertEqual(len(calls),5)
            self.assertEqual(calls[:2],['original','private one'])
            self.assertIn('group two',calls[2]); self.assertEqual(calls[3],'private three')
            self.assertIn('auto_assignment',calls[4])
            self.assertEqual(self.app.storage.get_conversation(cid)['member_queue'],[])
            self.assertEqual(direct('private three')[0],200)
            self.assertEqual(len(calls),5)

    def test_running_tool_finishes_before_queued_direct_command(self):
        self.independent_work()
        import threading, time
        from unittest.mock import patch
        self.app.config.upsert_agent({**self.app.config.get_agent('director'),'tool_scope':['write_file']})
        crew = self.api(body={'name':'接管验收','request_id':'takeover','members':[
            dict(agent_id='director',reports_to='user',permission_mode='full',provider_id='director',
                 model_key='online:director',model_name='story-model')]})['crew']['id']
        cid = self.bind(crew)
        entered, release = threading.Event(), threading.Event()
        spec = self.app.tool_registry.get('write_file')
        original = spec.execute
        calls = []
        def blocked(arguments, active, context):
            calls.append(arguments['content'])
            entered.set()
            release.wait(8)
            return original(arguments, active, context)
        self.script['director'] = [json.dumps({'type':'tool','tool':'write_file','arguments':{
            'path':'first.txt','content':'只写一次'}}), '第一条完成', '第二条完成']
        def direct(text, key):
            req = urllib.request.Request(self.base.removesuffix('/crews')+'/chat',data=json.dumps({
                'conversation_id':cid,'message':text,'request_id':key,'member_receipt_only':True}).encode(),
                headers={'Content-Type':'application/json'})
            with urllib.request.urlopen(req,timeout=5) as res:
                return res.status,json.load(res)
        with patch.object(spec,'execute',blocked):
            direct('先写文件', 'first')
            self.assertTrue(entered.wait(4))
            try:
                status, receipt = direct('现在先回答这一条新命令 4938', 'next')
                self.assertEqual(status,202)
                self.assertIn('member_queue_id',receipt)
                self.wait_for_decisions(crew)
                req = urllib.request.Request(self.base.removesuffix('/crews')+'/conversations/'+cid+'?member_queue_only=1')
                with urllib.request.urlopen(req,timeout=5) as res:
                    inbox=json.load(res)
                self.assertNotIn('messages',inbox)
                self.assertEqual([r['content'] for r in inbox['member_queue']],['现在先回答这一条新命令 4938'])
            finally:
                release.set()
            deadline = time.monotonic()+10
            while time.monotonic()<deadline:
                contents = [m['content'] for m in self.app.storage.get_conversation(cid)['messages']]
                if '第一条完成' in contents and '第二条完成' in contents:
                    break
                time.sleep(.05)
            else:
                self.fail(f'queued direct command not processed: {contents}')
        self.assertEqual(calls,['只写一次'])
        self.assertEqual(len(self.requests),3)
        self.assertNotIn('现在先回答这一条新命令 4938',json.dumps(self.requests[1][1]['messages'],ensure_ascii=False))
        self.assertIn('现在先回答这一条新命令 4938',json.dumps(self.requests[2][1]['messages'],ensure_ascii=False))
        self.assertEqual(self.app.storage.get_conversation(cid)['member_queue'],[])

    def test_group_tool_finishes_before_queued_direct_input(self):
        self.independent_work()
        import threading, time
        from unittest.mock import patch
        self.app.config.upsert_agent({**self.app.config.get_agent('director'),'tool_scope':['write_file']})
        crew = self.api(body={'name':'群任务接管','request_id':'takeover-group','members':[
            dict(agent_id='director',reports_to='user',permission_mode='full',provider_id='director',
                 model_key='online:director',model_name='story-model')]})['crew']['id']
        cid = self.bind(crew)
        entered, release = threading.Event(), threading.Event()
        spec = self.app.tool_registry.get('write_file')
        original = spec.execute
        calls = []
        def blocked(arguments, active, context):
            calls.append(arguments['content'])
            entered.set()
            release.wait(8)
            return original(arguments, active, context)
        self.script['director'] = [json.dumps({'type':'tool','tool':'write_file','arguments':{
            'path':'group-first.txt','content':'群任务只写一次'}}), '群任务完成', '直聊完成']
        with patch.object(spec,'execute',blocked):
            self.api(f'/{crew}/messages',{'request_id':'old-group','content':'旧群任务写文件'})
            self.assertTrue(entered.wait(4))
            try:
                self.app.runs.submit_chat({'conversation_id':cid,'message':'先处理新的人工要求','request_id':'new-direct'})
            finally:
                release.set()
            self.wait_for_reply(crew,'群任务完成')
            deadline = time.monotonic()+10
            while time.monotonic()<deadline:
                contents = [m['content'] for m in self.app.storage.get_conversation(cid)['messages']]
                if '直聊完成' in contents:
                    break
                time.sleep(.05)
            else:
                self.fail(f'queued direct input not processed: {contents}')
        self.assertEqual(calls,['群任务只写一次'])
        self.assertEqual(len(self.requests),3)
        self.assertNotIn('先处理新的人工要求',json.dumps(self.requests[1][1]['messages'],ensure_ascii=False))
        self.assertIn('先处理新的人工要求',json.dumps(self.requests[2][1]['messages'],ensure_ascii=False))
        self.assertEqual(self.api(f'/{crew}/messages')['runtime']['member_queue'],[])

    def test_new_command_for_another_member_queues_behind_running_root(self):
        import threading
        from unittest.mock import patch
        crew = self.create_team()
        cid = self.bind(crew)
        entered, release = threading.Event(), threading.Event()
        spec = self.app.tool_registry.get('read_file')
        original = spec.execute
        root = self.app.config.resolve_workspace_dir()
        root.mkdir(parents=True,exist_ok=True)
        path = root/'held.txt'
        path.write_text('done')
        def blocked(arguments, active, context):
            entered.set()
            release.wait(8)
            return original(arguments,active,context)
        self.script.update(director=[json.dumps({'type':'tool','tool':'read_file','arguments':{'path':str(path)}}),
                                     '组长继续完成'],writer=['另一位成员先收到'])
        with patch.object(spec,'execute',blocked):
            self.api(f'/{crew}/messages',{'request_id':'long-leader','content':'组长读取文件','recipient_ids':['director']})
            self.assertTrue(entered.wait(4))
            try:
                self.api(f'/{crew}/messages',{'request_id':'other-member','content':'现在先交给提示词师','recipient_ids':['writer']})
            finally:
                release.set()
            self.wait_for_reply(crew,'组长继续完成')
            self.wait_for_reply(crew,'另一位成员先收到')
        self.assertEqual([mid for mid,_ in self.requests],['director','director','writer'])
        self.assertNotIn('现在先交给提示词师',json.dumps(self.requests[1][1]['messages'],ensure_ascii=False))
        self.assertIn('现在先交给提示词师',json.dumps(self.requests[2][1]['messages'],ensure_ascii=False))

    def test_direct_leader_assignment_after_cancel_reaches_worker(self):
        import threading
        from unittest.mock import patch
        crew = self.create_team()
        cid = self.bind(crew)
        entered, release = threading.Event(), threading.Event()
        original = self.app.runs._run_chat
        def blocked(rid, *args, **kwargs):
            entered.set()
            release.wait(8)
            return original(rid,*args,**kwargs)
        with patch.object(self.app.runs,'_run_chat',blocked):
            old = self.app.runs.submit_chat({'conversation_id':cid,'message':'旧任务'})
            self.assertTrue(entered.wait(3))
            self.app.runs.cancel(old['id'])
            release.set()
            self.app.runs._threads[old['id']].join(4)
        self.script.update(director=[json.dumps({'crew_action':'assign','member_id':'writer','content':'打断后派给组员的新任务'}),
                                     '组长已验收'],writer=['组员已收到并完成'])
        self.chat(cid,'现在把这个任务派给提示词师')
        self.wait_for_reply(crew,'组长已验收')
        self.assertEqual([mid for mid,_ in self.requests],['director','writer','director'])
        self.assertIn('打断后派给组员的新任务',json.dumps(self.requests[1][1]['messages'],ensure_ascii=False))

    def test_restart_dispatches_unsent_receipt_without_replaying_sent_run(self):
        import time
        from naiba.app import NaibaChatApp
        from naiba.crew.member_queue import direct_receipt
        crew = self.create_team()
        cid = self.bind(crew)
        self.script['director'] = ['old result','restored result']
        old = {'conversation_id':cid,'message':'already sent','request_id':'old'}
        self.chat(cid,old['message'],request_id='old')
        pending = {'conversation_id':cid,'message':'still queued','request_id':'pending'}
        with self.app.storage._connect() as db:
            owner = dict(db.execute('SELECT * FROM crew_member_sessions WHERE conversation_id=?',(cid,)).fetchone())
        direct_receipt(self.app.storage,owner,pending)
        paths = self.app.paths
        self.app.stop()
        resumed = NaibaChatApp(paths=paths)
        self.addCleanup(resumed.stop)
        deadline = time.monotonic()+8
        while resumed.storage.get_conversation(cid)['messages'][-1]['content'] != 'restored result':
            self.assertLess(time.monotonic(),deadline)
            time.sleep(.05)
        self.assertEqual(resumed.runs.submit_chat(old)['status'],'completed')
        self.assertEqual(resumed.runs.submit_chat(pending)['status'],'completed')
        self.assertEqual(len(self.requests),2)

    def test_stale_pause_without_resume_point_allows_new_group_message(self):
        crew = self.create_team()
        self.bind(crew, 'director')
        storage = self.app.storage
        with storage._connect() as db:
            seq = db.execute('''INSERT INTO crew_decisions
                (crew_id,request_id,fingerprint,message_id,body,status)
                VALUES(?,?,?,?,?,'paused')''',
                (crew,'pause','fp','old-message',json.dumps({'revision':1}))).lastrowid
            db.execute('INSERT INTO crew_decision_holds VALUES(?,?,?,?,?)',
                       (crew,seq,'cancelled-run','director','old-root'))
        self.script['director'] = ['channels found']
        self.api(f'/{crew}/messages',dict(request_id='channels',content='查其他渠道',recipient_ids=['director']))
        self.wait_for_reply(crew,'channels found')
        with storage._connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM crew_decisions WHERE crew_id=?',
                                        (crew,)).fetchone()[0],1)
            self.assertFalse(db.execute('SELECT 1 FROM crew_dispatches WHERE source_id=?',
                                        ('old-root',)).fetchone())

    def test_resume_group_preserves_individual_wait(self):
        from unittest.mock import patch
        crew = self.create_team()
        storage = self.app.storage
        waits = {}
        for mid in ('writer','director'):
            cid = self.bind(crew,mid)
            self.script[mid] = ['opening']
            self.chat(cid,'open work')
            rid = storage.get_conversation(cid)['messages'][0]['metadata']['run_id']
            wait,_ = storage.create_job_wait(conversation_id=cid,origin_run_id=rid,target_job_ids=[mid],snapshot={})
            self.assertTrue(storage.update_job_wait(wait['id'],status='waiting'))
            waits[mid] = 'wait:'+wait['id']

        def instruct(key, mid, action, **fields):
            answer = dict(action=action,reply=key,**fields)
            with patch.object(self.app.models,'complete',return_value=json.dumps(answer)):
                self.api(f'/{crew}/messages',dict(request_id=key,content=key,recipient_ids=[mid]))
                self.wait_for_decisions(crew)
            with storage._connect() as db:
                return sorted(r[0] for r in db.execute('SELECT run_id FROM crew_decision_holds WHERE crew_id=?',(crew,)))

        self.assertEqual(instruct('local','writer','pause'),[waits['writer']])
        both = sorted([*waits.values(),waits['writer']])
        self.assertEqual(instruct('team','director','pause'),both)
        self.assertEqual(instruct('ambiguous','director','resume'),both)
        self.assertEqual(instruct('invalid','director','resume',target=99),both)
        self.assertEqual(instruct('group','director','resume',target='group'),[waits['writer']])
        self.assertEqual(instruct('local-resume','writer','resume'),[])
        self.assertEqual(instruct('team2','director','pause'),sorted(waits.values()))
        self.assertEqual(len(instruct('one','director','resume',target=1)),1)
        self.assertEqual(instruct('last','director','resume'),[])

    def test_progress_pause_resume_wait_without_new_ticket(self):
        from unittest.mock import patch
        crew = self.create_team()
        cid = self.bind(crew,'writer')
        self.script.update(writer=['opening'])
        self.chat(cid,'open work')
        storage = self.app.storage
        rid = storage.get_conversation(cid)['messages'][0]['metadata']['run_id']
        wait,_ = storage.create_job_wait(conversation_id=cid,origin_run_id=rid,target_job_ids=['finished'],snapshot={})
        self.assertTrue(storage.update_job_wait(wait['id'],status='waiting'))
        for action,held in [('progress',0),('pause',1),('progress',1),('resume',0)]:
            key = action+str(held)
            with patch.object(self.app.models,'complete',return_value=json.dumps(dict(action=action,reply=key))):
                self.api(f'/{crew}/messages',dict(request_id=key,content=key,recipient_ids=['writer']))
                self.wait_for_decisions(crew)
            self.assertEqual(storage.get_job_wait(wait['id'])['status'],'waiting')
            self.assertEqual(storage.count_user_messages(cid),wait['human_epoch'])
            with storage._connect() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM crew_decision_holds WHERE run_id=?',
                                            ('wait:'+wait['id'],)).fetchone()[0],held)

    def test_wait_survives_automatic_handoff_and_resumes_once_at_same_epoch(self):
        self.independent_work()
        crew = self.create_team()
        cid = self.bind(crew,'writer')
        self.script.update(writer=['opening','assignment done','background result'],director=[json.dumps({
            'crew_action':'assign','member_id':'writer','content':'automated step'}),'reviewed'])
        self.chat(cid,'open work')
        storage = self.app.storage
        rid = storage.get_conversation(cid)['messages'][0]['metadata']['run_id']
        # Wait creation normally captures the snapshot before Run completion.
        from naiba.subagent import job_wait_execution_snapshot
        snapshot = job_wait_execution_snapshot(storage.get_run_snapshot(rid))
        snapshot.update(agent=self.app.config.get_agent('writer'),skill_policy={},workspace_dir=str(self.app.config.resolve_workspace_dir()),
                        model_key='online:writer',model_name='story-model',allowed_tools=[])
        wait,_ = storage.create_job_wait(conversation_id=cid,origin_run_id=rid,target_job_ids=['finished'],snapshot=snapshot)
        self.assertTrue(storage.update_job_wait(wait['id'],status='waiting'))
        self.api(f'/{crew}/messages',{'request_id':'delegate','content':'delegate','recipient_ids':['director']})
        self.wait_for_reply(crew,'reviewed')
        self.assertEqual(storage.get_job_wait(wait['id'])['status'],'waiting')
        self.assertEqual(storage.count_user_messages(cid),wait['human_epoch'])
        self.assertTrue(storage.update_job_wait(wait['id'],status='ready'))
        self.app.runs.dispatch_job_wait(wait['id'])
        import time
        deadline = time.monotonic()+5
        while storage.get_job_wait(wait['id'])['status'] != 'completed':
            self.assertLess(time.monotonic(),deadline)
            time.sleep(.05)
        self.assertEqual(storage.count_user_messages(cid),wait['human_epoch'])
        with self.assertRaisesRegex(RuntimeError,'已处理'):
            self.app.runs.dispatch_job_wait(wait['id'])
        self.assertEqual(len([m for m,b in self.requests if m=='writer']),3)

    def test_group_and_direct_writes_use_distinct_source_tasks(self):
        from pathlib import Path
        agent = self.app.config.get_agent('director')
        self.app.config.upsert_agent({**agent,'tool_scope':['write_file']})
        self.app.config.data['permission_mode'] = 'full'
        crew = self.api(body={'name':'同名组','request_id':'files','rules':{'ask_before_execute':False},'members':[
            dict(agent_id='director',reports_to='user',permission_mode='full',provider_id='director',model_key='online:director',model_name='story-model')]})['crew']['id']
        cid = self.bind(crew)
        root = self.app.config.resolve_workspace_dir()
        root.mkdir(parents=True,exist_ok=True)
        old = root/'final.txt'
        old.write_text('original')
        def write(text):
            return json.dumps({'type':'tool','tool':'write_file','arguments':{'path':str(old),'content':text}})
        self.script['director'] = [write('direct'),'direct done',write('group'),'group done']
        self.assertEqual(self.chat(cid,'write final.txt')[-1]['type'],'done')
        self.api(f'/{crew}/messages',{'request_id':'group-write','content':'write final.txt','recipient_ids':['director']})
        listing = self.wait_for_reply(crew,'group done')['artifacts']['items']
        self.assertEqual(len(listing),2)
        self.assertEqual(len({a['task_id'] for a in listing}),2)
        for a,text in zip(listing,['group','direct']):
            product = root/'协作产物'/crew/a['task_id']/'final.txt'
            self.assertEqual((Path(a['path']),product.read_text()),(product,text))
        self.assertEqual(old.read_text(),'original')
        self.assertEqual(self.app.storage.list_conversations(),[])

    def test_crew_pause_invalidates_standard_run_confirmation(self):
        import time
        from pathlib import Path
        agent = self.app.config.get_agent('director')
        self.app.config.upsert_agent({**agent,'tool_scope':['write_file']})
        crew = self.create_team()
        cid = self.bind(crew)
        target = Path(self.app.config.resolve_workspace_dir())/'crew-confirm.txt'
        self.script['director'] = [json.dumps({'type':'tool','tool':'write_file',
            'arguments':{'path':str(target),'content':'confirmed'}}), 'done']
        self.api(f'/{crew}/messages',{'request_id':'write','content':'write the file','recipient_ids':['director']})
        deadline = time.monotonic()+8
        while time.monotonic()<deadline:
            runtime = self.api(f'/{crew}/messages')['runtime']
            if runtime['run_confirmations']:
                break
            time.sleep(.05)
        self.assertTrue(runtime['run_confirmations'], runtime)
        card = runtime['run_confirmations'][0]
        self.assertEqual(card['conversation_id'],cid)
        self.assertEqual(card['run_id'], runtime['active_run_id'])
        self.assertFalse(target.exists())
        self.api(f'/{crew}/pause',{'request_id':'pause'})
        self.assertEqual(self.app.runs.confirmation_snapshot(card['run_id']),[])
        self.assertFalse(target.exists())
