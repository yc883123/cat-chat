"""Crew P1: real HTTP and SQLite, isolated catalog; never submit a model call."""
from __future__ import annotations

import concurrent.futures
import copy
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from naiba.app import NaibaChatApp
from naiba.crew.service import CrewService
from naiba.crew.store import CrewConflict, CrewStore
from naiba.http import AppHTTPServer, RequestHandler
from naiba.llm.runtime import ModelRuntime
from naiba.storage import store as storage_module
from naiba.storage.crews import migrate_crews
from naiba.storage.store import ChatStorage


class Catalog(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.paths.append(self.path)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({'data':[{'id':self.path.split('/')[1], 'context_window':8192}]}).encode())

    def log_message(self, *args):
        pass


class CrewP1Tests(unittest.TestCase):
    def serve(self, server):
        worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval':0.02}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return 'http://127.0.0.1:'+str(server.server_port)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        catalog = ThreadingHTTPServer(('127.0.0.1', 0), Catalog)
        catalog.paths = self.catalog_calls = []
        base = self.serve(catalog)
        self.agents = {k:{'id':k,'name':'重名','avatar':k,'tool_scope':[]} for k in ('a','b','c')}
        profiles = {'online:'+k:{'id':k,'kind':'online','base_url':base+'/'+k+'/v1', 'name':k,
                                 'api_key':'credential-never-in-response'} for k in ('p','q')}
        self.profiles = profiles
        def profile(key):
            if key not in profiles:
                raise ValueError('模型档案不存在')
            return dict(profiles[key])
        self.app = NaibaChatApp.__new__(NaibaChatApp)
        self.app.config = SimpleNamespace(lock=threading.RLock(), data={'access_token':'test-only'},
                                          profile=profile,get_agent=self.agents.get,resolve_workspace_dir=lambda:self.root)
        self.app._paths = self.app.paths = SimpleNamespace(data_dir=self.root)
        self.app._trigger_cache_clean = lambda *a,**kw: False
        self.app.models = ModelRuntime()
        self.app.storage = ChatStorage(self.root/'chat.db')
        self.app.crews = CrewService(self.app)
        self.store = self.app.crews.store
        self.base = self.serve(AppHTTPServer(('127.0.0.1',0),RequestHandler,self.app))+'/api/crews'
        self.body = {'name':'会话','request_id':'create', 'members':[
            {'agent_id':mid,'reports_to':parent,'provider_id':p,'model_key':'online:'+p,'model_name':p}
            for mid,parent,p in [('a','user','p'),('b','user','p'),('c','a','q')]]}

    def http(self, method, path='', body=None, *, headers=None):
        payload = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base+path, method=method, data=payload,
                                     headers=headers or {'Content-Type':'application/json'})
        try:
            with urllib.request.urlopen(req,timeout=8) as response:
                return response.status,json.load(response)
        except urllib.error.HTTPError as exc:
            return exc.code,json.load(exc)

    def create(self, key='create'):
        code, data = self.http('POST', body={**self.body,'request_id':key})
        self.assertEqual(code,200,data)
        return data['crew']['id']

    def test_all_members_and_catalogs_fail_closed(self):
        variants = [({'agent_id':'missing'},2),({'model_name':'p'},2),({'model_key':'online:p'},2),
                    ({'provider_id':'q','model_key':'online:missing'},2),({'reports_to':'c'},2),
                    ({'reports_to':'missing'},2),({'reports_to':'c'},1),({'agent_id':'a'},2),
                    ({'permission_mode':'deny'},0),({'reasoning_effort':None},1),({'reasoning_effort':'max'},0),
                    ({'extra':{'api_key':'bad'}},2),({'reports_to':'c'},0)]
        for fields,i in variants:
            with self.subTest(fields=fields,i=i):
                body = copy.deepcopy(self.body)
                body['members'][i].update(fields)
                self.assertEqual(400,self.http('POST',body=body)[0])
        for body in ({**self.body,'members':[]}, {**self.body,'rules':{'ask_before_execute':0}}):
            self.assertEqual(400,self.http('POST',body=body)[0])
        with patch.object(self.app.models, 'list_online_models', side_effect=RuntimeError('secret-value')):
            code, reply = self.http('POST',body=self.body)
            self.assertEqual(code,400)
            self.assertNotIn('secret-value',str(reply))
        self.assertEqual(self.store.list_crews(),[])

    def test_builtin_can_join_and_credentials_excluded_from_public_fingerprint(self):
        self.agents['c']['built_in'] = True
        crew = self.store.get_crew(self.create())
        self.assertEqual(crew['members'][2]['agent_id'], 'c')
        first = crew['members'][0]['profile_fingerprint']
        self.profiles['online:p']['api_key'] = 'rotated-local-test-key'
        self.profiles['online:p']['base_url'] += '/'
        second = self.store.get_crew(self.create('another'))['members'][0]['profile_fingerprint']
        self.assertEqual(first, second)

    def test_provider_changed_during_discovery(self):
        def catalog(profile):
            self.agents['c']['tool_scope']=['changed']
            return [{'id':profile['id']}]
        with patch.object(self.app.models,'list_online_models',side_effect=catalog):
            self.assertEqual(self.http('POST',body=self.body)[0],409)
        self.assertEqual(self.store.list_crews(),[])

    def test_versioned_history_replay_and_broadcast(self):
        cid = self.create()
        self.assertEqual(sorted(self.catalog_calls), ['/p/v1/models','/q/v1/models'])
        self.assertEqual(self.create(),cid)
        self.assertEqual(len(self.catalog_calls),2)
        self.assertEqual(409,self.http('POST',body={**self.body,'name':'另一个'})[0])
        text = '  '+('正文\n'*9000)+'  '
        send = {'request_id':'same','content':text}
        code, data = self.http('POST',f'/{cid}/messages',send)
        self.assertEqual(code,200)
        self.assertEqual(data['delivery_status'],'awaiting_runtime')
        m = data['message']
        self.assertEqual((m['recipient_ids'],m['content'],m['revision']),(['a','b'],text,1))
        old = self.store.append_message(cid,request_id='reply',kind='assistant',sender_id='c',recipient_ids=['a'],
                                        content=text,source_message_id=m['id'],revision=1)
        self.agents['c']['name']='新名字'
        update = {**self.body,'name':'新版','request_id':'edit','expected_revision':1}
        code, reply = self.http('PATCH','/'+cid,update)
        self.assertEqual(code,200,reply)
        self.assertEqual(reply['crew']['revision'],2)
        self.assertEqual(self.http('PATCH','/'+cid,update)[0],200)
        self.assertEqual(self.http('PATCH','/'+cid,{**update,'request_id':'stale'})[0],409)
        self.assertEqual(self.http('POST',f'/{cid}/messages',send)[1]['message'],m)
        self.assertEqual(self.http('POST',f'/{cid}/messages',{**send,'content':'different'})[0],409)
        self.assertEqual(self.http('GET',f'/{cid}/messages?limit=1')[1],{'messages':[m],'has_more':True})
        recovered = CrewStore(ChatStorage(self.root/'chat.db'))
        self.assertEqual(recovered.messages(cid, after=1)['messages'],[old])
        self.assertEqual(old['member_snapshot']['name'],'重名')
        self.assertEqual(old['member_snapshot']['model_name'],'q')
        self.assertNotIn('credential-never-in-response',str(self.http('GET','/'+cid)))
        new = self.http('POST',f'/{cid}/messages',{**send,'request_id':'next','recipient_ids':['c']})[1]
        self.assertEqual(new['message']['revision'],2)
        self.assertEqual(new['message']['recipient_ids'],['c'])
        self.assertEqual(self.http('GET',f'/{cid}/messages?after=-1')[0],400)
        for action in ['pause','resume','confirmations/guessed']:
            self.assertEqual(self.http('POST',f'/{cid}/{action}',{})[1]['code'],'crew_runtime_unavailable')
        self.assertEqual(self.store.get_crew(cid)['status'],'idle')

    def test_cross_crew_upload_source_and_forgery(self):
        a,b = self.create(),self.create('b')
        body = b'--bound\r\nContent-Disposition: form-data; name="file"; filename="example.txt"\r\n\r\ncontents\r\n--bound--\r\n'
        code, upload = self.http('POST',f'/{a}/uploads',body,headers={'Content-Type':'multipart/form-data; boundary=bound'})
        self.assertEqual(code,200,upload)
        reference = upload['attachment']
        with urllib.request.urlopen(self.base + f"/{a}/uploads/{reference['id']}", timeout=5) as res:
            self.assertEqual(res.read(), b'contents')
            self.assertIn('attachment', res.headers['Content-Disposition'])
        self.assertEqual(self.http('GET',f"/{b}/uploads/{reference['id']}")[0],404)
        send = {'request_id':'file','attachments':[{'id':reference['id']}]}
        code, data = self.http('POST',f'/{a}/messages',send)
        self.assertEqual(code,200,data)
        self.assertEqual(data['message']['attachments'],[reference])
        self.assertTrue(self.store.referenced_upload_paths())
        for change in ({'attachments':[reference['path']]},{'sender_id':'a'},{'kind':'approval'},
                       {'recipient_ids':['missing']},{'attachments':[{'id':reference['id'],'token':{'key':'bad'}}]}):
            self.assertEqual(self.http('POST',f'/{b}/messages',{'content':'test','request_id':'x',**change})[0],400)
        self.assertEqual(self.http('POST',f'/{b}/messages',send)[0],400)
        with self.assertRaises(ValueError):
            self.store.append_message(b,request_id='s',kind='assistant',sender_id='b',recipient_ids=['user'],
                                      content='other',revision=1,source_message_id=data['message']['id'])
        with self.assertRaises(ValueError):
            self.store.append_message(b,request_id='file',kind='assistant',sender_id='b',recipient_ids=['user'],
                                      content='other',revision=1,attachments=[reference['id']])
        self.assertEqual(self.store.messages(b)['messages'],[])

    def test_atomic_run_binding_and_foreign_runs(self):
        a,b = self.create(),self.create('b')
        source = self.http('POST',f'/{a}/messages',{'request_id':'m','content':'task'})[1]['message']['id']
        ordinary = self.app.storage.create_conversation()
        agent = self.agents['a']
        run = self.app.storage.create_run(ordinary['id'],'x',agent,{},job_bind=lambda db,rid:
                                          self.store.bind_run(db,a,1,'a',source,rid))
        args = dict(request_id='run',kind='assistant',sender_id='a',recipient_ids=['user'],
                    revision=1,content='done',run_id=run['id'])
        self.assertEqual(self.store.append_message(a,**args)['run_id'],run['id'])
        with self.assertRaises(ValueError):
            self.store.append_message(b,**args)
        with self.assertRaises(ValueError):
            self.store.append_message(a,**{**args,'request_id':'fake','sender_id':'b'})
        with self.assertRaises(ValueError):
            self.store.append_message(a,**{**args,'request_id':'unknown','run_id':'unknown'})

    def test_concurrent_request_id_and_sequence(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            cids = list(pool.map(lambda _:self.create(),range(4)))
            self.assertEqual(len(set(cids)),1)
            cid = cids[0]
            def send(i):
                return self.app.crews.post_message(cid,{'content':'x','request_id':str(i%4)})['message']
            rows = list(pool.map(send,range(12)))
        self.assertEqual(len({r['id'] for r in rows}),4)
        self.assertEqual([r['seq'] for r in self.store.messages(cid)['messages']],list(range(1,5)))

    def test_schema36_upgrade_preserves_main_chat_and_is_repeatable(self):
        path = self.root/'legacy.db'
        with patch.object(storage_module,'CURRENT_SCHEMA_VERSION',36):
            old = ChatStorage(path)
        cid = old.create_conversation()['id']
        old.add_message(cid,'user','existing')
        upgraded = ChatStorage(path)
        with upgraded._connect() as db:
            migrate_crews(db)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertGreaterEqual(upgraded.get_user_version(),37)
        self.assertEqual(upgraded.get_conversation(cid)['messages'][0]['content'],'existing')
        self.assertEqual(CrewStore(upgraded).list_crews(),[])

    def test_all_routes_require_lan_auth(self):
        with patch.object(RequestHandler,'_is_local_request',return_value=False):
            for method,path,body in [('GET','',None),('POST','',self.body),('PATCH','/x',{}),
                                     ('POST','/x/messages',{}),('POST','/x/pause',{})]:
                self.assertEqual(self.http(method,path,body)[0],401)
            self.assertEqual(self.http('POST','/x/uploads',b'foo',headers={'Content-Type':'multipart/form-data; boundary=x'})[0],401)
            self.assertEqual(self.http('GET','',headers={'Authorization':'Bearer test-only'})[0],200)
