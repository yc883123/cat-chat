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
        # 30 秒只影响超时兜底：CI 的 2 核 runner 上，多成员接棒 + 每次唤醒的选段查询
        # 比本机慢一个量级，8 秒会把「慢」误报成「卡死」。
        deadline = time.monotonic()+30
        while time.monotonic()<deadline:
            summary = self.runtime.ledger.summary(cid)
            if summary['status'] not in ('queued','running'):
                return summary
            time.sleep(.01)
        self.fail('worker did not finish')

    @staticmethod
    def action(op, target='c'):
        return json.dumps({'crew_action':op,'member_id':target,'content':'修改灯光'})

    def test_assign_return_receive_and_distinct_member_configs(self):
        self.outputs = [self.action('assign'),'一稿',self.action('return'),'二稿','最终回复']
        self.body['members'][0]['reasoning_effort'] = 'high'
        self.profiles['online:q']['reasoning_effort'] = 'low'
        self.agents['c']['skill_ids'] = ['lighting']
        self.app.catalog = SimpleNamespace(by_id=lambda:{'lighting':{'name':'灯光','path':'fake'}},
                                           read_skill_content=lambda _:'skill-only-for-c')
        cid = self.create()
        root = self.send(cid)['message']
        self.assertEqual(self.done(cid)['usage'],{'calls':5,'input_tokens':35,'output_tokens':10})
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
