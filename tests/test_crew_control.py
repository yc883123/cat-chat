"""Control boundaries: deterministic transport barriers, independent crews, restart."""
import json
import threading
import time
import unittest

from naiba.crew.store import CrewConflict
from naiba.crew.runtime_member import MemberError, split_action
from tests import test_crew_runtime as fixture


class CrewControlTests(unittest.TestCase):
    setUp = fixture.RuntimeTests.setUp
    enable = fixture.RuntimeTests.enable
    serve = fixture.RuntimeTests.serve
    http = fixture.RuntimeTests.http
    create = fixture.RuntimeTests.create
    send = fixture.RuntimeTests.send
    done = fixture.RuntimeTests.done

    def released(self, cid):
        lane = self.runtime.lane(cid)
        deadline = time.monotonic()+5
        while time.monotonic()<deadline:
            with lane.lock:
                if lane.worker is None:
                    return
            time.sleep(.01)
        self.fail('worker did not release its crew')

    def pause(self,cid,action,key):
        reply,status = self.app.crews.api('POST',[cid,action],{'request_id':key},{})
        self.assertEqual(status,200,reply)
        return reply['runtime']

    def input(self,cid,root,content,key):
        return self.app.crews.post_message(cid,{'request_id':key,'source_message_id':root,
                                                'interject':True,'content':content})

    def test_stop_drops_late_assignment_and_accepts_followup(self):
        cid = self.create()
        entered, release = threading.Event(), threading.Event()
        def old_reply():
            entered.set()
            self.assertTrue(release.wait(5))
            return fixture.RuntimeTests.action('assign')
        self.outputs = [old_reply, '新消息已收到']
        self.send(cid)
        try:
            self.assertTrue(entered.wait(5))
            stopped = self.pause(cid,'stop','stop-button')
            self.assertFalse(stopped['paused'])
            self.assertFalse(stopped['active_root_ids'])
            self.send(cid,'followup')
            self.pause(cid,'stop','stop-button')
        finally:
            release.set()
        self.assertEqual(self.done(cid)['status'],'idle')
        rows = self.store.messages(cid)['messages']
        self.assertFalse(any(m['kind']=='handoff' for m in rows))
        self.assertEqual(rows[-1]['content'],'新消息已收到')

    def test_pause_before_transport_and_input_survive_restart(self):
        cid = self.create()
        ready, gate = threading.Event(),threading.Event()
        sends = []
        def model(_,messages,options):
            ready.set()
            if not gate.wait(5):
                raise RuntimeError('barrier timeout')
            if not options['before_request_send']():
                raise RuntimeError('transport refused')
            sends.append(messages)
            return '按新要求处理'
        self.app.models.complete = model
        root = self.send(cid)['message']['id']
        self.assertTrue(ready.wait(5))
        self.assertTrue(self.pause(cid,'pause','stop')['paused'])
        gate.set()
        self.released(cid)
        self.assertFalse(sends)
        first = self.input(cid,root,'从动画改为静帧','clarify')
        self.runtime.shutdown()
        self.enable()
        self.assertTrue(self.runtime.ledger.summary(cid)['paused'])
        self.pause(cid,'resume','continue')
        self.assertEqual(self.done(cid)['status'],'idle')
        self.assertEqual(len(sends),1)
        self.assertIn('从动画改为静帧',sends[0][-1]['content'])
        duplicate = self.input(cid,root,'从动画改为静帧','clarify')
        self.assertEqual(duplicate['message']['id'],first['message']['id'])
        self.assertEqual(duplicate['delivery_status'],'interjection_delivered')
        self.assertFalse(self.pause(cid,'pause','stop')['paused'])  # old receipt never toggles again
        with self.assertRaises(CrewConflict):
            self.input(cid,root,'太晚','late')

    def test_inflight_assignment_corrected_other_crew_does_not_wait(self):
        a = self.create()
        b = self.create('second-crew')
        self.assertNotEqual(a,b)
        entered,release = threading.Event(),threading.Event()
        def old_reply():
            entered.set()
            self.assertTrue(release.wait(5))
            return fixture.RuntimeTests.action('assign')
        self.outputs = [old_reply,'另一组答复','修正后的答复']
        root = self.send(a)['message']['id']
        self.assertTrue(entered.wait(5))
        try:
            self.input(a,root,'不派给组员，直接总结','correct')
            self.input(a,root,'保留原名','second')
            self.send(b)
            self.assertEqual(self.done(b)['status'],'idle')
            self.assertNotIn('不派给组员',json.dumps(self.calls[1],ensure_ascii=False))
            with self.assertRaises((LookupError,CrewConflict)):
                self.input(b,root,'串组','bad')
            self.pause(a,'pause','stop')
        finally:
            release.set()
        self.released(a)
        self.assertEqual(len(self.calls),2)
        self.pause(a,'resume','continue')
        self.assertEqual(self.done(a)['status'],'idle')
        self.assertEqual(len(self.calls),3)
        self.assertIn('不派给组员，直接总结\n保留原名',self.calls[-1][1][-1]['content'])
        self.assertFalse(any(m['kind']=='handoff' for m in self.store.messages(a)['messages']))

    def test_history_continuation_keeps_effective_input_without_consuming_twice(self):
        cid = self.create()
        self.pause(cid,'pause','hold')
        root = self.send(cid)['message']['id']
        self.input(cid, root, '按一页摘要写', 'amend')
        self.outputs = [json.dumps({'crew_action':'history','query':'处理'}), '摘要']
        self.pause(cid,'resume','go')
        self.assertEqual(self.done(cid)['status'],'idle')
        self.assertEqual(len(self.calls),2)
        for _, messages in self.calls:
            self.assertIn('按一页摘要写',messages[-1]['content'])
        with self.app.storage._connect() as db:
            ids = [row[0] for row in db.execute('SELECT run_id FROM crew_model_calls WHERE root_id=? ORDER BY rowid',(root,))]
            self.assertEqual(db.execute('SELECT consumed_by FROM crew_inputs WHERE root_id=?',(root,)).fetchone()[0], ids[0])

    def test_crash_after_transport_admission_never_resends(self):
        cid = self.create()
        self.pause(cid,'pause','pause')
        root = self.send(cid)['message']['id']
        self.released(cid)
        with self.store.storage._connect() as db:
            db.execute("UPDATE crew_checkpoints SET inflight='unacknowledged' WHERE root_id=?",(root,))
        self.runtime.shutdown()
        self.enable()
        self.pause(cid,'resume','explicit')
        self.assertEqual(self.done(cid)['status'],'interrupted')
        self.assertFalse(self.calls)

    def test_pause_invalidates_approved_write_before_worker_admission(self):
        from types import SimpleNamespace
        from naiba.tools.executor import ToolExecutor
        from tests.tool_testkit import assembled_registry
        import sys

        self.app.tool_registry = assembled_registry(self.root)
        self.app.executor = ToolExecutor(self.root,sys.executable,30,None)
        self.app.executor.set_def_resolver(self.app.tool_registry.get)
        self.app.executor.set_alias_resolver(self.app.tool_registry.resolve)
        self.app.web_search = SimpleNamespace(is_available=lambda:False)
        self.agents['a']['tool_scope'] = ['write_file']
        cid = self.create()
        self.outputs = [json.dumps({'crew_action':'tool_proposal','tool_name':'write_file',
                                    'arguments':{'path':'crew-output.txt','content':'should not be written'}})]
        self.send(cid)
        self.assertEqual(self.done(cid)['status'],'waiting_approval')
        self.released(cid)
        lane = self.runtime.lane(cid)
        with lane.lock:
            card = self.runtime.approvals.cards(cid)[0]
            decision = {'source_message_id':card['source_message_id'],'request_id':'allow-once','choice':'allow'}
            self.assertEqual(self.runtime.decide(cid,card['id'],decision)['approval']['status'],'approved')
            self.pause(cid,'pause','pause')
        self.released(cid)
        self.pause(cid,'resume','go')
        self.released(cid)
        self.assertEqual(self.done(cid)['status'],'waiting_user')
        self.assertEqual(self.runtime.approvals.cards(cid)[0]['status'],'invalidated')
        self.assertFalse((self.root/'crew-output.txt').exists())
        self.assertEqual(len(self.calls),1)

    def test_inflight_tool_proposal_discarded_on_input(self):
        cid = self.create()
        entered, release = threading.Event(),threading.Event()
        def old_proposal():
            entered.set()
            self.assertTrue(release.wait(5))
            return json.dumps({'crew_action':'tool_proposal','tool_name':'write_file','arguments':{}})
        self.outputs = [old_proposal,'取消工具']
        root = self.send(cid)['message']['id']
        self.assertTrue(entered.wait(5))
        try:
            self.input(cid,root,'取消工具','correction')
        finally:
            release.set()
        self.assertEqual(self.done(cid)['status'],'idle')
        self.assertEqual(self.runtime.page(cid,0,100)['approvals'],[])
        self.assertEqual(len(self.calls),2)


class CrewActionParseTests(unittest.TestCase):
    """动作 JSON 的识别口径：整条 / 末尾块都要认，未知动作与坏 JSON 必须原样回退。"""

    def test_prose_then_trailing_json_keeps_both(self):
        raw = json.dumps({'crew_action':'assign','member_id':'writer','content':'任务'}, ensure_ascii=False)
        action, visible = split_action('先说明。\n\n'+raw)
        self.assertEqual(action['crew_action'],'assign')
        self.assertEqual(visible,'先说明。')

    def test_whole_json_and_fenced_tail(self):
        raw = json.dumps({'crew_action':'history','query':'灯塔'}, ensure_ascii=False)
        self.assertEqual(split_action(raw), ({'crew_action':'history','query':'灯塔'}, ''))
        action, visible = split_action('说明\n\n```json\n'+raw+'\n```')
        self.assertEqual(action['crew_action'],'history')
        self.assertEqual(visible,'说明')

    def test_invalid_bracket_escape_is_repaired(self):
        raw = json.dumps({'crew_action':'assign','member_id':'writer','content':'[图]'},
                         ensure_ascii=False).replace('[','\\[')
        action, _ = split_action(raw)
        self.assertEqual(action['content'],'[图]')

    def test_unknown_or_broken_tail_stays_visible(self):
        text = '说明\n\n{"crew_action":"delete"}'
        self.assertEqual(split_action(text), (None, text))
        self.assertEqual(split_action('普通回复'), (None, '普通回复'))

    def test_empty_output_rejected(self):
        with self.assertRaises(MemberError):
            split_action('   ')
