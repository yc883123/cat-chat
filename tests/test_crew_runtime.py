"""Crew dispatch regression tests. The only inference transport is a deterministic double."""
import concurrent.futures
import json
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from naiba.crew.service import CrewService
from naiba.crew.store import CrewConflict
from tests import test_crew_p1 as fixtures


class RuntimeTests(unittest.TestCase):
    serve = fixtures.CrewP1Tests.serve
    http = fixtures.CrewP1Tests.http
    create = fixtures.CrewP1Tests.create

    def setUp(self):
        fixtures.CrewP1Tests.setUp(self)
        self.calls = []
        self.outputs = []
        self.enable()
        def complete(profile, messages, options):
            self.assertEqual(options['tools'], [])
            self.assertTrue(options['before_request_send']())
            self.assertFalse(options['before_request_send']())
            self.calls.append((profile, messages))
            self.app.models.last_usage = {'input_tokens':7,'output_tokens':2}
            out = self.outputs.pop(0)
            return out() if callable(out) else out
        self.app.models.complete = complete
        for mid, agent in self.agents.items():
            agent['system_prompt'] = 'identity-'+mid

    def enable(self):
        self.app.crews = CrewService(self.app, enable_runtime=True)
        self.runtime = self.app.crews.runtime
        self.addCleanup(self.runtime.shutdown)

    def send(self, cid, key='task', mid='a'):
        return self.app.crews.post_message(cid, {'content':'请处理','request_id':key,'recipient_ids':[mid]})

    def done(self, cid):
        # 120 秒只影响超时兜底：多阶段流水线包含大量串行成员调用，慢 runner 上不能用较短等待误判为卡死。
        deadline = time.monotonic()+120
        while time.monotonic()<deadline:
            summary = self.runtime.ledger.summary(cid)
            if summary['status'] not in ('queued','running'):
                return summary
            time.sleep(.01)
        self.fail('worker did not finish')

    @staticmethod
    def action(op, target='c'):
        return json.dumps({'crew_action':op,'member_id':target,'content':'修改灯光'})

    def test_stopped_first_review(self):
        cid = self.create()
        plan = dict(crew_action='pipeline', stages=['c'], items=['第一稿','第二稿','第三稿'], mode='first')
        self.outputs = [json.dumps(plan),'样稿','请确认']
        self.send(cid)
        self.done(cid)
        rows = self.store.messages(cid)['messages']
        self.assertEqual(len(self.calls),3)
        self.assertEqual(rows[-1]['content'],'请确认')
        sample = next(row for row in rows if row['content'] == '样稿')
        status, result = self.http('POST', f'/{cid}/stop', {'request_id': 'stop-first'})
        self.assertEqual(status, 200, result)
        self.outputs = [json.dumps(dict(crew_action='continue_batch', batch=rows[0]['id']))] + ['unexpected'] * 4
        self.app.crews.post_message(cid, dict(request_id='continue-stopped', content='继续该批次', recipient_ids=['a']))
        self.done(cid)
        self.assertEqual(len(self.calls), 4)
        after = self.store.messages(cid)['messages']
        self.assertIn((sample['id'], '样稿'), [(row['id'], row['content']) for row in after])
        with self.app.storage._connect() as db:
            states = db.execute("""SELECT json_extract(m.metadata,'$.work.item'), d.status
                FROM crew_messages m JOIN crew_dispatches d ON m.id=d.source_id
                WHERE m.crew_id=? AND json_extract(m.metadata,'$.action')='assign'
                AND json_extract(m.metadata,'$.work.batch')=? AND d.member_id='c' ORDER BY m.seq""",
                (cid, rows[0]['id'])).fetchall()
        self.assertEqual([tuple(row) for row in states], [(1, 'completed'), (2, 'interrupted'), (3, 'interrupted')])

    def test_pipeline_first_review(self):
        cid = self.create()
        plan = dict(crew_action='pipeline', stages=['c'], items=['第一稿','第二稿','第三稿'], mode='first')
        self.outputs = [json.dumps(plan),'样稿','请确认']
        self.send(cid)
        self.done(cid)
        rows = self.store.messages(cid)['messages']
        self.assertEqual(len(self.calls),3)
        self.assertEqual(rows[-1]['content'],'请确认')
        self.outputs = [json.dumps(dict(crew_action='continue_batch',batch=rows[0]['id']))]+['完成']*4
        self.send(cid,key='continue')
        self.done(cid)
        self.assertEqual(len(self.calls),8)

    def test_pipeline_early_batch_failure_blocks_later_transfers(self):
        self.body['members'][1]['reports_to']='a'
        cid = self.create()
        plan = dict(crew_action='pipeline', stages=['c','b'], items=['一','二','三'], mode='batch')
        self.outputs = [json.dumps(plan), self.action('assign'),'第二稿','第三稿']
        self.send(cid)
        self.assertEqual(self.done(cid)['status'],'failed')
        self.assertEqual(len(self.calls),4)
        self.assertTrue(all('identity-c' in messages[0]['content'] for _,messages in self.calls[1:]))

    def test_pipeline_serial_failure_does_not_leave_dependents_running(self):
        cid = self.create()
        plan = dict(crew_action='pipeline', stages=['c'], items=['第一稿','第二稿','第三稿'], mode='serial')
        self.outputs = [json.dumps(plan), self.action('assign')]
        self.send(cid)
        self.assertEqual(self.done(cid)['status'],'failed')
        self.assertEqual(len(self.calls),2)
        self.outputs = ['正常答复']
        self.send(cid,key='unrelated')
        self.done(cid)
        self.assertEqual(self.store.messages(cid)['messages'][-1]['content'],'正常答复')

    def test_pipeline_batch_waits_for_all_previous_deliveries(self):
        self.body['members'][1]['reports_to']='a'
        cid = self.create()
        plan = dict(crew_action='pipeline', stages=['c','b'], items=['第一稿','第二稿','第三稿'], mode='batch')
        self.outputs = [json.dumps(plan)]+['完成']*9
        self.send(cid)
        self.done(cid)
        self.assertEqual(len(self.calls),10)
        self.assertTrue(all('identity-c' in messages[0]['content'] for _,messages in self.calls[1:4]))

    def test_pipeline_three_stages_overlap_and_read_predecessor(self):
        import tempfile
        from pathlib import Path
        from collections import Counter

        self.body['members'][1]['reports_to'] = 'a'
        self.agents['d'] = dict(self.agents['c'], id='d', system_prompt='identity-d')
        self.body['members'].append(dict(self.body['members'][2], agent_id='d', reports_to='a'))
        cid = self.create()
        stages = ['c','b','d']
        items = [f'shot-{n:02}' for n in range(1,21)]
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        counts, active, checked, errors = Counter(), set(), set(), []
        lock = threading.Lock()
        overlap = threading.Barrier(3, timeout=10)

        def complete(profile, messages, options):
            self.assertTrue(options['before_request_send']())
            self.app.models.last_usage = {}
            mid = next(k for k in ['a',*stages] if 'identity-'+k in messages[0]['content'])
            with lock:
                if mid in active:
                    errors.append('concurrent '+mid)
                active.add(mid)
                counts[mid] += 1
                n = counts[mid]
            try:
                if mid == 'a':
                    if n == 1:
                        return json.dumps(dict(crew_action='pipeline', stages=stages, items=items))
                    return '通过'
                step = stages.index(mid)
                if n + step == 3:
                    overlap.wait()
                body = messages[-1]['content']
                item = items[n-1]
                self.assertIn(item, body)
                if step:
                    prior = stages[step-1]+'-'+item
                    path = Path(folder.name)/prior/'draft.txt'
                    self.assertIn('draft:'+prior, body)
                    self.assertIn(path.as_posix(), body)
                    self.assertEqual(path.read_text(encoding='utf-8'), prior)
                    checked.add((mid,n))
                mark = mid+'-'+item
                path = Path(folder.name)/mark/'draft.txt'
                path.parent.mkdir()
                path.write_text(mark, encoding='utf-8')
                return 'draft:'+mark+' '+path.as_posix()
            except Exception as exc:
                errors.append(str(exc)[:240])
                raise
            finally:
                with lock:
                    active.remove(mid)

        self.app.models.complete = complete
        self.app.crews.post_message(cid,dict(content='逐项制作：'+'\n'.join(items),request_id='shots',recipient_ids=['a']))
        self.done(cid)
        self.assertFalse(errors, errors[:2])
        self.assertEqual(len(checked),40)
        self.assertEqual(counts,dict(a=21,b=20,c=20,d=20))

    def test_pipeline_revision_ignores_late_reply(self):
        cid = self.create()
        started, release = threading.Event(), threading.Event()
        def slow():
            started.set()
            self.assertTrue(release.wait(10))
            return 'obsolete draft'
        plan = dict(crew_action='pipeline', stages=['c'], items=['第一项','第二项'])
        self.outputs = [json.dumps(plan),slow]
        self.send(cid)
        try:
            self.assertTrue(started.wait(5))
            batch = self.store.messages(cid)['messages'][0]['id']
            change = dict(crew_action='revise_item',batch=batch,item=1,version=1,content='重写第一项')
            self.outputs = [json.dumps(change)]+['current']*4
            self.send(cid,key='revision')
            deadline = time.monotonic()+5
            while time.monotonic()<deadline:
                rows = self.store.messages(cid)['messages']
                if any(m['metadata'].get('work',{}).get('version')==2 for m in rows):
                    break
                self.assertNotEqual(rows[-1]['sender_id'],'system',rows[-1]['content'])
                time.sleep(.02)
            else:
                self.fail('revision was not admitted while the old call was pending')
        finally:
            release.set()
        self.done(cid)
        rows = self.store.messages(cid)['messages']
        self.assertFalse(any(m['content']=='obsolete draft' for m in rows))
        for action in ('deliver','accept'):
            works = [m['metadata']['work'] for m in rows if m['metadata'].get('action')==action]
            self.assertEqual(sorted((w['item'],w['version']) for w in works),[(1,2),(2,1)])

    def test_pipeline_single_request(self):
        self.body['members'][1]['reports_to']='a'
        cid = self.create()
        items = [f'镜头{i:02}' for i in range(1,21)]
        self.outputs = [json.dumps(dict(crew_action='pipeline', stages=['c','b'], items=items))] + ['稿件']*60
        self.app.crews.post_message(cid,dict(content='逐项制作：'+'\n'.join(items),request_id='batch',recipient_ids=['a']))
        self.done(cid)
        rows = self.store.messages(cid,limit=200)['messages']
        self.assertEqual(sum(m['sender_id']=='user' for m in rows),1)
        for action in ('assign','transfer','deliver','accept'):
            records = [m['metadata'] for m in rows if m['metadata'].get('action')==action]
            self.assertEqual(len(records),20,rows[-1]['content'])
            self.assertEqual(sorted(m['work']['item'] for m in records),list(range(1,21)))
        self.assertEqual(len(self.calls),61)
        batch = rows[0]['id']
        change = dict(crew_action='revise_item', batch=batch, item=8, version=1, content='镜头08改近景')
        self.outputs = [json.dumps(change),'新分镜','新版稿件','通过']
        self.send(cid,key='change')
        self.done(cid)
        updates = self.store.messages(cid,after=rows[-1]['seq'])['messages']
        changes = [m['metadata']['work'] for m in updates if 'work' in m['metadata']]
        self.assertEqual(len(changes),5,updates[-1]['content'])
        self.assertEqual({(w['batch'],w['item'],w['version']) for w in changes},{(batch,8,2)})
        self.assertEqual(len(self.calls),65)
        self.outputs = [json.dumps(change)]
        self.send(cid,key='stale')
        self.done(cid)
        self.assertEqual(len(self.calls),66)
        self.assertEqual(self.store.messages(cid,limit=200)['messages'][-1]['sender_id'],'system')

    def test_transfer_to_peer_reports_to_user(self):
        self.body['members'][1]['reports_to']='a'
        cid = self.create()
        self.outputs = [self.action('transfer','b'),'给用户的稿件']
        self.send(cid,mid='c')
        self.done(cid)
        last = self.store.messages(cid)['messages'][-1]
        self.assertEqual((last['content'],last['recipient_ids']),('给用户的稿件',['user']))

    def test_transfer_disabled_by_default(self):
        self.agents['d'] = dict(self.agents['c'],id='d')
        self.body['members'].append(dict(self.body['members'][2],agent_id='d',reports_to='b'))
        cid = self.create()
        self.outputs = [self.action('transfer','d'),'不得执行']
        self.send(cid,mid='c')
        self.done(cid)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.store.messages(cid)['messages'][-1]['sender_id'],'system')

    def test_transfer_returns_to_original_leader(self):
        self.agents['d'] = dict(self.agents['c'],id='d')
        self.body['members'].append(dict(self.body['members'][2],agent_id='d',reports_to='b'))
        self.body['rules'] = {'cross_group':True}
        cid = self.create()
        self.outputs = [self.action('assign'),self.action('transfer','d'),'跨组稿','原组长验收']
        self.send(cid)
        self.done(cid)
        rows = self.store.messages(cid)['messages']
        self.assertEqual(rows[-1]['sender_id'],'a')
        self.assertEqual(rows[-1]['content'],'原组长验收')
        self.assertEqual(next(m for m in rows if m['content']=='跨组稿')['recipient_ids'],['a'])

    def test_assign_return_receive_and_distinct_member_configs(self):
        self.outputs = [self.action('assign'),'一稿',self.action('return'),'二稿','最终回复']
        self.body['members'][0]['reasoning_effort'] = 'high'
        self.profiles['online:q']['reasoning_effort'] = 'low'
        self.agents['c']['skill_ids'] = ['lighting']
        self.app.catalog = SimpleNamespace(by_id=lambda:{'lighting':{'name':'灯光','path':'fake'}},
                                           read_skill_content=lambda _:'skill-only-for-c')
        cid = self.create()
        root = self.send(cid)['message']
        self.assertEqual(self.done(cid)['usage'],{'calls':5,'input_tokens':35,'output_tokens':10, 'judge_calls': 0, 'summary_calls': 0})
        rows = self.store.messages(cid)['messages'][1:]
        self.assertEqual([m['metadata'].get('action') for m in rows], ['assign','deliver','return','deliver','accept',None])
        self.assertEqual(rows[-1]['source_message_id'],rows[-3]['id'])
        self.assertEqual(rows[-1]['content'],'最终回复')
        for (profile,messages), mid in zip(self.calls, 'acaca'):
            self.assertEqual(profile['reasoning_effort'], 'low' if mid == 'c' else 'high')
            self.assertIn('identity-'+mid, messages[0]['content'])
            self.assertNotIn('identity-b', messages[0]['content'])
            self.assertEqual('skill-only-for-c' in messages[0]['content'], mid=='c')
            self.assertEqual(profile['model'], 'q' if mid=='c' else 'p')
        with self.store.storage._connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM crew_run_bindings').fetchone()[0],5)
        self.assertTrue(all(m['run_id'] and m['metadata']['root_message_id']==root['id'] for m in rows))

    def test_freeze_agent_skill_endpoint_and_old_config(self):
        self.agents['a']['skill_ids'] = ['s']
        self.app.catalog = SimpleNamespace(by_id=lambda:{'s':{'name':'s','path':'fake'}}, read_skill_content=lambda p:'v1')
        cid = self.create()
        self.app.catalog.read_skill_content = lambda p:'v2'
        self.send(cid)
        self.assertEqual(self.done(cid)['status'],'failed')
        self.assertIn('Skill', self.store.messages(cid)['messages'][-1]['content'])
        self.app.catalog.read_skill_content = lambda p:'v1'
        self.profiles['online:p']['base_url'] += '/replaced'
        self.send(cid,'changed')
        self.assertEqual(self.done(cid)['usage']['calls'],0)
        self.assertIn('冻结绑定',self.store.messages(cid)['messages'][-1]['content'])
        self.agents['a']['tool_scope'] = ['different']
        self.send(cid,'changed-again')
        self.assertEqual(self.done(cid)['status'],'failed')
        self.assertFalse(self.calls)

    def test_wait_after_review_blocks_every_new_work_order(self):
        self.body['rules'] = {'wait_after_review':True,'ask_before_execute':False}
        cid = self.create()
        for op in ['assign','return']:
            self.outputs = [self.action('assign'),'交付',self.action(op)]
            self.send(cid,op)
            self.assertEqual(self.done(cid)['status'],'waiting_user')
            self.assertIn('发下一条消息后继续',self.store.messages(cid)['messages'][-1]['content'])
            self.assertEqual(self.send(cid,op)['delivery_status'],'waiting_user')
        self.outputs = ['按用户意见收工']
        self.send(cid,'follow-up')
        self.assertEqual(self.done(cid)['status'],'idle')
        self.assertEqual(len(self.calls),7)

    def test_reject_foreign_target_external_action_and_history_loop(self):
        cid = self.create()
        for i, attempt in enumerate([self.action('assign','b'),self.action('run_shell'),self.action('assign','missing')]):
            self.outputs = [attempt]
            self.send(cid,str(i))
            self.assertEqual(self.done(cid)['status'],'failed')
        self.outputs = [json.dumps({'crew_action':'history','query':'处理'})]*3
        self.send(cid,'loop')
        self.assertEqual(self.done(cid)['status'],'failed')
        self.assertEqual(len(self.calls),6)
        self.assertEqual([r for r in self.store.messages(cid)['messages'] if r['kind']=='handoff'],[])

    def test_old_time_balance_does_not_cancel_a_new_member_call(self):
        from naiba.crew.runtime import _Turn
        original = _Turn.call
        def old_checkpoint(turn):
            turn.p['seconds'] = 0  # Persisted positions from the previous version can have no time left.
            return original(turn)
        self.outputs = [self.action('assign'), '交付', '收到']
        cid = self.create()
        with patch.object(_Turn, 'call', old_checkpoint):
            self.send(cid)
            self.assertEqual(self.done(cid)['status'], 'idle')
        self.assertEqual(len(self.calls), 3)

    def test_recursive_assignments_consume_the_round_budget(self):
        cid = self.create()
        self.outputs = [self.action('assign'), '交付'] * 8
        self.send(cid)
        self.assertEqual(self.done(cid)['status'],'failed')
        self.assertEqual(len(self.calls),13)
        self.assertIn('调用已达上限', self.store.messages(cid)['messages'][-1]['content'])

    def test_broadcast_failure_receipts_are_independent(self):
        cid = self.create()
        self.agents['a']['name'] = self.agents['b']['name'] = '已修改'
        self.app.crews.post_message(cid, {'request_id':'broadcast','content':'hello'})
        self.assertEqual(self.done(cid)['status'],'failed')
        errors = self.store.messages(cid)['messages'][1:]
        self.assertEqual([r['metadata']['member_id'] for r in errors],['a','b'])
        self.assertFalse(self.calls)

    def test_concurrent_duplicates_queue_full_and_unknown_request(self):
        cid = self.create()
        started, release = threading.Event(), threading.Event()
        def lost():
            started.set()
            release.wait(5)
            raise OSError('fake-provider-secret')
        self.outputs = [lost]
        with patch('naiba.crew.runtime.MAX_PENDING',1):
            first = self.send(cid)
            self.assertTrue(started.wait(5))
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                    replies = list(pool.map(lambda _:self.send(cid),range(6)))
                self.assertTrue(all(r['message']['id']==first['message']['id'] for r in replies))
                self.outputs.append('next')
                self.send(cid,'next')
                with self.assertRaises(CrewConflict):
                    self.send(cid,'full')
                summary = self.runtime.ledger.summary(cid)
                self.assertEqual((summary['active_member_ids'],summary['queued_count']),(['a'],1))
                # 群聊占位卡靠这一项把「正在回复」细化为「正在调用模型」；模型回包后必须清掉。
                self.assertEqual(summary['active_steps'],[{'member_id':'a','step':'model'}])
            finally:
                release.set()
        self.assertEqual(self.done(cid)['usage']['input_tokens'],None)
        self.assertEqual(self.send(cid)['delivery_status'],'failed')
        self.assertNotIn('fake-provider-secret',str(self.store.messages(cid)))
        self.assertEqual(len(self.calls),2)
        self.assertEqual(len([m for m in self.store.messages(cid)['messages'] if m['kind']=='user']),2)

    def test_restart_keeps_unfinished_decision_held(self):
        cid = self.create()
        self.runtime.shutdown()
        with self.store.storage._connect() as db:
            decision = db.execute('''INSERT INTO crew_decisions(crew_id,request_id,fingerprint,message_id,body)
                VALUES(?,?,?,?,?)''',(cid,'pending','fingerprint','source','{}')).lastrowid
            db.execute('INSERT INTO crew_decision_holds VALUES(?,?,?,?,?)',(cid,decision,'wait:job','a',''))
        for _ in range(2):
            self.enable()
            with self.store.storage._connect() as db:
                row = db.execute('''SELECT d.status,h.run_id FROM crew_decisions d JOIN crew_decision_holds h
                    ON d.seq=h.decision_id WHERE d.seq=?''',(decision,)).fetchone()
                self.assertEqual(tuple(row),('failed','wait:job'))
            self.runtime.shutdown()
        self.assertFalse(self.calls)

    def test_v45_copy_preserves_crew_history(self):
        import sqlite3
        import tempfile
        from pathlib import Path
        from contextlib import closing
        from naiba.storage.store import ChatStorage, CURRENT_SCHEMA_VERSION
        from naiba.crew.store import CrewStore
        cid = self.create()
        self.outputs = ['历史答复']
        self.send(cid)
        self.done(cid)
        original = self.store.messages(cid)['messages']
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'copy.db'
            with self.store.storage._connect() as src, closing(sqlite3.connect(path)) as db:
                src.backup(db)
                for name, in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'bump_crew_%'").fetchall():
                    db.execute('DROP TRIGGER "'+name.replace('"','""')+'"')
                for table in ('crew_decision_holds','crew_decisions','collaboration_presets','crew_projection_versions'):
                    db.execute('DROP TABLE '+table)
                db.execute('PRAGMA user_version=45')
                db.commit()
            for _ in range(2):
                storage = ChatStorage(path)
                self.assertEqual(storage.get_user_version(),CURRENT_SCHEMA_VERSION)
                self.assertEqual(CrewStore(storage).messages(cid)['messages'],original)

    def test_restart_only_marks_interrupted_and_replay_of_p1_never_submits(self):
        cid = self.create()
        plain = CrewService(self.app)
        body = {'request_id':'legacy','content':'请处理','recipient_ids':['a']}
        legacy = plain.post_message(cid,body)
        self.assertEqual(self.send(cid,'legacy')['message'],legacy['message'])
        with self.store.storage._connect() as db:
            db.execute("INSERT INTO crew_dispatches(source_id,member_id,crew_id,status) VALUES(?,?,?,'running')",
                       (legacy['message']['id'],'a',cid))
        self.runtime.shutdown()
        self.enable()
        self.assertEqual(self.send(cid,'legacy')['delivery_status'],'interrupted')
        self.assertEqual(self.runtime.ledger.summary(cid)['status'],'interrupted')
        self.assertFalse(self.calls)
