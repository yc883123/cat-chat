"""Real managed tools/SQLite and a fake ComfyUI worker, with no generation traffic."""
import concurrent.futures
import json
from pathlib import Path
import re
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from naiba.crew.approvals import CrewApprovals
from naiba.crew.runtime_member import MemberError
from naiba.crew.service import CrewService
from naiba.crew.store import CrewConflict
from naiba.core.paths import resolved_path_key
from naiba.jobs import JobRegistry
from naiba.storage.crew_approvals import invalidate_approvals, job_owner
from naiba.tools.executor import ToolExecutor
from naiba.tools.providers.comfyui import ComfyUIProvider
from tests import test_crew_p1 as fixtures
from tests.tool_testkit import assembled_registry


def graph(color):
    return {'1':{'class_type':'PreviewImage','inputs':{'images':['2',0]}},
            '2':{'class_type':'EmptyImage','inputs':{'width':64,'height':64,'batch_size':1,'color':color}}}


class ApprovalTests(unittest.TestCase):
    serve = fixtures.CrewP1Tests.serve
    http = fixtures.CrewP1Tests.http
    create = fixtures.CrewP1Tests.create

    def setUp(self):
        fixtures.CrewP1Tests.setUp(self)
        self.workspace = self.root / 'workspace'
        self.workspace.mkdir()
        self.app.config.resolve_workspace_dir = lambda:self.workspace
        self.app.tool_registry = assembled_registry(self.workspace)
        self.app.tool_registry.register_provider(ComfyUIProvider(self.app))
        self.app.executor = ToolExecutor(self.workspace,sys.executable,30,None)
        self.app.executor.set_def_resolver(self.app.tool_registry.get)
        self.app.executor.set_alias_resolver(self.app.tool_registry.resolve)
        self.app.web_search = SimpleNamespace(is_available=lambda:False)
        self.app.crews = CrewService(self.app,enable_runtime=True)
        self.addCleanup(self.app.crews.runtime.shutdown)
        self.service = CrewApprovals(self.app,self.store)
        self.ledger = self.service.ledger
        self.calls = []
        self.app.jobs = JobRegistry(self.app)
        self.app.jobs._workers['comfyui'] = lambda job,spec,cancel:self.calls.append(spec)
        self.sequence = 0

    def proposal(self, cid, tool='comfyui_batch', args=None):
        self.sequence += 1
        root, _, _ = self.ledger.admit(cid,dict(request_id=str(self.sequence), kind='user',sender_id='user',
            recipient_ids=['a'],content='test'),{},True)
        self.ledger.set_state(root['id'],'running','a')
        rid = self.ledger.begin_call(root['id'],root,'a')
        self.assertTrue(self.ledger.mark_send(rid, root['id'], {'mid':'a'}, []))
        p = {'tool_name':tool,'arguments':{'workflows':[graph(i) for i in range(8)]} if args is None else args}
        return (cid,root['id'],'a',rid,p)

    def decide(self,cid,card,choice,**changes):
        return self.service.decide(cid, card['id'], {'source_message_id':card['source_message_id'],
            'request_id':'decision-'+card['id'], 'choice':choice, **changes})['approval']

    def test_trial_freezes_exact_graph_and_only_creates_one_real_job(self):
        cid = self.create()
        args = self.proposal(cid)
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            proposed = list(pool.map(lambda _:self.service.propose(*args)['approval'], range(4)))
        card = proposed[0]
        self.assertTrue(all(c == card for c in proposed))
        self.assertEqual(card['choices'],['allow','trial','reject'])
        self.assertNotEqual(card['source_message_id'],card['card_message_id'])
        self.assertEqual(self.store.get_message(cid,card['card_message_id'])['metadata']['approval'],card)
        args[-1]['arguments']['workflows'][0] = graph(999)
        with self.assertRaises(CrewConflict):
            self.service.propose(*args)
        decision = self.decide(cid,card,'trial')
        self.assertEqual((decision['status'],decision['choice'],decision['decided_by']),('approved','trial','user'))
        self.assertGreater(decision['decided_at'],0)
        self.assertEqual(self.calls,[])
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda _:self.service.execute(cid,card['id']),range(8)))
        after = self.decide(cid,card,'trial')
        self.assertEqual(after['status'],'submitted',after)
        self.app.jobs._threads[after['job_id']].join(3)
        self.assertEqual(after['submitted_count'],1)
        self.assertEqual(after['choice'],'trial')
        self.assertEqual(after['decided_at'],decision['decided_at'])
        self.assertEqual(after['source_message_id'],decision['source_message_id'])
        self.assertIn('7 段未提交',after['detail'])
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.calls[0].params['workflows'],[graph(0)])
        row = self.app.storage.get_background_task(after['job_id'])
        self.assertEqual(row['conversation_id'],job_owner(cid))
        self.assertEqual(row['owner_session_id'],job_owner(cid))
        self.assertEqual(row['parent_job_id'],args[3])
        self.assertEqual(self.app.storage.list_conversations(),[])
        self.assertEqual(self.service.cards(cid),[after])
        self.assertEqual(self.store.get_message(cid,card['card_message_id'])['metadata']['approval'],after)
        with self.assertRaises(CrewConflict):
            self.decide(cid,card,'allow')

    def test_binding_foreign_source_decision_extra_args_and_receipt_conflicts(self):
        cid, other = self.create(), self.create('other')
        args = self.proposal(cid)
        foreign = self.proposal(other)
        for bad in ((cid,args[1],'b',args[3],args[4]), (cid,args[1],'a',foreign[3],args[4])):
            with self.assertRaises((ValueError,MemberError)):
                self.service.propose(*bad)
        card = self.service.propose(*args)['approval']
        for wrong_cid,changes in ((other,{}),(cid,{'source_message_id':foreign[1]}),(cid,{'arguments':{}})):
            with self.assertRaises((LookupError,ValueError)):
                self.decide(wrong_cid,card,'allow',**changes)
        rejection = self.decide(cid,card,'reject')
        self.assertEqual((rejection['status'],rejection['choice'],rejection['decided_by']),('rejected','reject','user'))
        self.assertEqual(self.decide(cid,card,'reject'),rejection)
        self.assertEqual(self.store.get_message(cid,card['card_message_id'])['metadata']['approval'],rejection)
        self.service.execute(cid,card['id'])
        self.assertFalse(self.calls)
        second = self.service.propose(*self.proposal(cid))['approval']
        with self.assertRaises(CrewConflict):
            self.decide(cid,second,'allow',request_id='decision-'+card['id'])

    def test_write_permission_ask_off_and_bounded_path(self):
        self.body['rules'] = {'ask_before_execute':False}
        self.agents['a']['tool_scope'] = ['write_file','pwsh']
        file = self.workspace/'note.txt'
        file.write_text('旧稿',encoding='utf8')
        other = self.create('same-name-other-id')
        args = {'path':'note.txt','content':'hello','append':True}
        for mode,expected in [('confirm','pending'),('auto','approved')]:
            self.body['members'][0]['permission_mode'] = mode
            cid = self.create('team-'+mode)
            card = self.service.propose(*self.proposal(cid,'write_file',args))['approval']
            self.assertEqual(card['status'],expected)
            if expected=='pending':
                with self.assertRaises(ValueError):
                    self.decide(cid,card,'trial')
                self.decide(cid,card,'allow')
            self.assertEqual(self.service.execute(cid,card['id'])['approval']['status'],'completed')
            self.service.execute(cid,card['id'])
            dest = self.workspace/'协作产物'/cid/card['root_message_id']/'note.txt'
            self.assertEqual(dest.read_text(),'hello')
            # CI 临时目录可能是 8.3 短名（RUNNER~1），summary 里是长名；按同一路径键比较。
            match = re.search(r'[A-Za-z]:\\[^\n（]+', card['summary'])
            self.assertIsNotNone(match, card['summary'])
            self.assertEqual(resolved_path_key(match.group(0)), resolved_path_key(dest))
        second = self.service.propose(*self.proposal(cid,'write_file',args))['approval']
        self.assertEqual(self.service.execute(cid,second['id'])['approval']['status'],'completed')
        self.assertEqual(file.read_text('utf8'),'旧稿')
        listing = self.http('GET',f'/{cid}/artifacts')
        self.assertEqual(len(listing[1]['items']),2)
        self.assertEqual(self.http('GET',f'/{other}/artifacts')[1]['items'],[])
        self.assertEqual(self.http('GET',f"/{other}/artifacts/{listing[1]['items'][0]['id']}")[0],404)
        for mode,tool,arguments in [('full','write_file',dict(args,path='../bad.txt')),
            ('deny','write_file',args),('full','pwsh',{'command':'unused'}),('full','comfyui_batch',{})]:
            self.app.config.data['permission_mode']=mode
            with self.assertRaises((ValueError,MemberError)):
                self.service.propose(*self.proposal(cid,tool,arguments))
        self.assertFalse((self.root/'bad.txt').exists())

    def test_full_permission_ignores_extra_crew_confirmation(self):
        self.body['members'][0]['permission_mode'] = 'full'
        cid = self.create()
        card = self.service.propose(*self.proposal(cid))['approval']
        self.assertEqual((card['status'], card['choices'], card['decided_by']), ('approved', [], 'policy'))
        result = self.service.execute(cid, card['id'])['approval']
        self.assertEqual((result['status'], result['submitted_count']), ('submitted', 8))
        self.app.jobs._threads[result['job_id']].join(3)
        self.assertEqual(len(self.calls), 1)

    def test_pending_approval_keeps_original_policy(self):
        self.body['members'][0]['permission_mode'] = 'auto'
        cid = self.create()
        old = self.service.propose(*self.proposal(cid))['approval']
        self.assertEqual(old['status'], 'pending')
        self.body['rules'] = {'ask_before_execute':False}
        self.app.crews.configure(cid,{**self.body,'expected_revision':1,'request_id':'change'})
        self.assertEqual(self.service.cards(cid), [old])
        new = self.service.propose(*self.proposal(cid))['approval']
        self.assertEqual(new['status'], 'approved')
        self.decide(cid, old, 'trial')
        result = self.service.execute(cid,old['id'])['approval']
        self.assertEqual((result['status'], result['submitted_count']), ('submitted',1))
        self.app.jobs._threads[result['job_id']].join(3)

    def test_independent_approval_collects_remote_bytes_without_member_message(self):
        from http.server import ThreadingHTTPServer
        import threading
        from tests.test_crew_native_media_e2e import Loopback, PID, OUTPUT, landscape

        class Renderer(Loopback):
            def do_POST(self):
                self.server.prompts.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.reply({'prompt_id':PID})

        renderer = ThreadingHTTPServer(('127.0.0.1',0),Renderer)
        renderer.prompts, renderer.views = [], []
        renderer.late, renderer.history, renderer.output = False, threading.Event(), landscape(False)
        endpoint = self.serve(renderer)
        self.app.config.data['comfyui_url'] = endpoint
        self.app.jobs._workers['comfyui'] = self.app.jobs._run_comfyui
        cid = self.create()
        card = self.service.propose(*self.proposal(cid,args={'workflows':[graph(0)]}))['approval']
        self.decide(cid,card,'allow')
        result = self.service.execute(cid,card['id'])['approval']
        self.app.jobs._threads[result['job_id']].join(5)
        artifact, = self.http('GET',f'/{cid}/artifacts')[1]['items']
        output = Path(artifact['path'])
        self.assertEqual((artifact['name'],artifact['task_id']),(OUTPUT,card['root_message_id']))
        self.assertEqual(resolved_path_key(output.parent),
                         resolved_path_key(self.workspace/'协作产物'/cid/card['root_message_id']))
        self.assertEqual(output.read_bytes(),renderer.output)
        self.assertEqual(self.app.storage.list_conversations(),[])

    def test_policy_endpoint_workspace_and_member_drift(self):
        cid = self.create()
        for what in ('endpoint','mode','workspace','member','profile'):
            card = self.service.propose(*self.proposal(cid))['approval']
            decision = self.decide(cid,card,'allow')
            context = {'endpoint':patch.dict(self.app.config.data,comfyui_url='http://127.0.0.1:9999'),
                       'mode':patch.dict(self.app.config.data,permission_mode='deny'),
                       'workspace':patch.object(self.app.config,'resolve_workspace_dir',lambda:self.root),
                       'member':patch.dict(self.agents['a'],tool_scope=['write_file']),
                       'profile':patch.dict(self.profiles['online:p'],api_key='changed')}
            with context[what]:
                result = self.service.execute(cid,card['id'])['approval']
                self.assertEqual(result['status'],'failed')
                self.assertEqual(result['choice'],'allow')
                self.assertEqual(result['decided_at'],decision['decided_at'])
                self.assertEqual(self.store.get_message(cid,card['card_message_id'])['metadata']['approval'],result)
            self.service.execute(cid,card['id'])
        self.assertFalse(self.calls)

    def test_decision_hold_blocks_approved_submission(self):
        cid = self.create()
        proposal = self.proposal(cid)
        card = self.service.propose(*proposal)['approval']
        self.decide(cid,card,'allow')
        with self.app.storage._connect() as db:
            seq = db.execute('''INSERT INTO crew_decisions(crew_id,request_id,fingerprint,message_id,body)
                VALUES(?,?,?,?,?)''',(cid,'pause','test',proposal[1],'{}')).lastrowid
            db.execute('INSERT INTO crew_decision_holds VALUES(?,?,?,?,?)',
                       (cid,seq,'approval:'+card['id'],'a',proposal[1]))
        with patch.object(self.service,'_executor') as executor:
            self.assertEqual(self.service.execute(cid,card['id'])['approval']['status'],'approved')
            executor.assert_not_called()

    def test_expiry_pause_interjection_crash_and_recovery(self):
        cid = self.create()
        card = self.service.propose(*self.proposal(cid))['approval']
        with patch('naiba.storage.crew_approvals.now_ms',return_value=card['expires_at']):
            self.assertEqual(self.service.cards(cid)[0]['status'],'expired')
        with self.assertRaises(CrewConflict):
            self.decide(cid,card,'allow')
        card = self.service.propose(*self.proposal(cid))['approval']
        self.decide(cid,card,'allow')
        with self.app.storage._connect() as db:
            invalidate_approvals(db,cid)
        self.assertEqual(self.service.execute(cid,card['id'])['approval']['status'],'invalidated')
        card = self.service.propose(*self.proposal(cid))['approval']
        self.decide(cid,card,'allow')
        with self.app.storage._connect() as db:
            db.execute('INSERT OR REPLACE INTO crew_pauses VALUES(?,1)',(cid,))
        self.assertEqual(self.service.execute(cid,card['id'])['approval']['status'],'failed')
        with self.app.storage._connect() as db:
            db.execute('DELETE FROM crew_pauses WHERE crew_id=?',(cid,))
        other = self.service.propose(*self.proposal(cid))['approval']
        self.decide(cid,other,'allow')
        with self.app.storage._connect() as db:
            db.execute("UPDATE crew_approvals SET status='executing' WHERE id=?",(other['id'],))
        self.service.recover()
        self.assertEqual(self.service.execute(cid,other['id'])['approval']['status'],'unknown')
        self.assertFalse(self.calls)

    def test_allow_submits_exact_eight_and_ambiguous_failure_does_not_resubmit(self):
        cid = self.create()
        args = self.proposal(cid)
        card = self.service.propose(*args)['approval']
        self.decide(cid,card,'allow')
        result = self.service.execute(cid,card['id'])['approval']
        self.assertEqual((result['status'],result['submitted_count']),('submitted',8))
        self.app.jobs._threads[result['job_id']].join(3)
        self.assertEqual(self.calls[0].params['workflows'], args[-1]['arguments']['workflows'])
        other = self.service.propose(*self.proposal(cid))['approval']
        decision = self.decide(cid,other,'trial')
        with patch.object(self.app.jobs,'start',side_effect=OSError('unknown acceptance')) as start:
            unknown = self.service.execute(cid,other['id'])['approval']
            self.assertEqual(unknown['status'],'unknown')
            self.assertEqual(unknown['choice'],'trial')
            self.assertEqual(unknown['decided_at'],decision['decided_at'])
            self.assertEqual(self.service.execute(cid,other['id'])['approval'],unknown)
            self.assertEqual(self.decide(cid,other,'trial'),unknown)
            start.assert_called_once()

    def test_reject_unbounded_batch_forms_and_nested_commands(self):
        cid = self.create()
        for bad in ({'workflow_paths':['missing.json']},{'workflows':[graph(1)],'shots':8},
                    {'workflow':graph(0),'comfyui_url':'http://other.invalid'},
                    {'workflow':{'1':{'class_type':'RunScript','inputs':{}}}},
                    {'workflow':{**graph(1),'3':{'class_type':'SaveVideo','inputs':{}}}},
                    {'workflow':{'1':graph(1)['1'],'2':{'class_type':'EmptyImage','inputs':{'batch_size':8}}}}):
            with self.assertRaises(ValueError):
                self.service.propose(*self.proposal(cid,args=bad))
        self.assertFalse(self.service.cards(cid))
