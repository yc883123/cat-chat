"""Public member activity via real HTTP/SQLite, including pre-v40 records."""
import base64
import json
import threading
import unittest
from unittest.mock import patch

from naiba.crew.service import CrewService
from naiba.http import RequestHandler
from naiba.storage import store as storage_module
from naiba.storage.crew_activity import migrate_activity
from tests import test_crew_runtime as fixture


class MemberActivityTests(unittest.TestCase):
    setUp = fixture.RuntimeTests.setUp
    enable = fixture.RuntimeTests.enable
    serve = fixture.RuntimeTests.serve
    http = fixture.RuntimeTests.http
    create = fixture.RuntimeTests.create
    done = fixture.RuntimeTests.done
    send = fixture.RuntimeTests.send

    def page(self, cid, mid='a', after='0', limit=30):
        status, data = self.http('GET', f'/{cid}/members/{mid}/activity?after={after}&limit={limit}')
        self.assertEqual(status, 200, data)
        self.assertEqual((data['crew_id'],data['member_id']),(cid,mid))
        return data

    def test_history_matches_actual_calls_attachments_and_confidential_fields(self):
        from PIL import Image
        key = self.profiles['online:p']['api_key']
        self.profiles['online:p']['supports_images'] = True
        self.app.config.data['providers'] = list(self.profiles.values())
        self.agents['a']['system_prompt'] = '身份 '+key
        cid = self.create()
        files = []
        for name,mime in [('分镜.png','image/png'),('对白.txt','text/plain'),('未读.pdf','application/pdf')]:
            path = self.root/name
            if mime=='image/png':
                Image.new('RGB',(3,3),'green').save(path)
            else:
                path.write_text('只能看到这些\napi_key="file-private-value"',encoding='utf-8')
            files.append(self.store.record_upload(cid,{'name':name,'path':str(path),'mime':mime,'type':'file'}))
        old = self.store.append_message(cid,request_id='legacy',kind='user',sender_id='user',recipient_ids=['b'],content='灯光为蓝色')
        self.outputs = [json.dumps({'crew_action':'history','query':'灯光'},ensure_ascii=False), '最终'+key]
        self.app.crews.post_message(cid,{'request_id':'new','recipient_ids':['a'],'content':'查旧要求','attachments':[f['id'] for f in files]})
        self.assertEqual(self.done(cid)['status'],'idle')
        page = self.page(cid)
        calls = [i for i in page['items'] if i['type']=='call']
        self.assertEqual(len(calls),2)
        first, second = calls
        self.assertEqual(first['attachments'],[{'name':'分镜.png','kind':'image'},{'name':'对白.txt','kind':'text'}])
        self.assertIn('只能看到这些',first['messages'][1]['content'])
        self.assertEqual([i['role'] for i in second['messages']],['system','user','assistant','user'])
        self.assertEqual(first['action'],{'crew_action':'history','query':'灯光'})
        self.assertEqual(first['history_result']['messages'][0]['content'],old['content'])
        self.assertEqual(json.loads(second['messages'][-1]['content']),first['history_result'])
        self.assertEqual(second['usage'],{'input_tokens':7,'output_tokens':2})
        self.assertEqual(second['output'],'最终[已隐藏]')
        with self.store.storage._connect() as db:
            snapshots = str([tuple(row) for row in db.execute('SELECT * FROM crew_call_snapshots')])
        for secret in [key,'file-private-value',str(self.root),files[0]['id'],base64.b64encode((self.root/'分镜.png').read_bytes()).decode()]:
            self.assertNotIn(secret,str(page))
            self.assertNotIn(secret,snapshots)
        # A member may have read a shared historical message. Its call and
        # retrieved inputs still belong only to the run binding's member.
        self.assertEqual([x['message_id'] for x in self.page(cid,'b')['items']],[old['id']])
        self.assertFalse(self.page(self.create('other'))['items'])

    def test_incremental_status_and_bootstrap_paging_race(self):
        cid = self.create()
        started, release = threading.Event(),threading.Event()
        def blocked():
            started.set()
            self.assertTrue(release.wait(5))
            return '完成'
        self.outputs = [blocked]
        self.send(cid)
        self.assertTrue(started.wait(5))
        try:
            first = self.page(cid,limit=1)
            self.assertTrue(first['has_more'])
            live = self.page(cid)
            self.assertEqual([x['type'] for x in live['items']],['message','call'])
            self.assertTrue(all(x['status']=='running' for x in live['items']))
            self.assertIsNone(live['items'][1]['output'])
        finally:
            release.set()
        self.assertEqual(self.done(cid)['status'],'idle')
        last = self.page(cid,after=first['next_cursor'],limit=1)
        self.assertFalse(last['has_more'])
        self.assertEqual(last['items'][0]['id'],live['items'][1]['id'])
        self.assertLess(first['items'][0]['order'],last['items'][0]['order'])
        seen = []
        cursor = last['next_cursor']
        while True:
            delta = self.page(cid,after=cursor,limit=1)
            seen.extend(delta['items'])
            cursor = delta['next_cursor']
            if not delta['has_more']:
                break
        self.assertEqual(len(seen),3)
        for x in live['items']:
            new = next(i for i in seen if i['id']==x['id'])
            self.assertEqual((new['status'],new['order']),('completed',x['order']))
        self.assertFalse(self.page(cid,after=cursor)['items'])
        self.assertFalse(self.page(cid,'b')['items'])

    def test_failures_and_no_send_no_snapshot(self):
        cid = self.create()
        self.app.models.complete = lambda *_: (_ for _ in ()).throw(OSError('never-admitted-secret'))
        self.send(cid)
        self.assertEqual(self.done(cid)['status'],'failed')
        self.assertFalse(any(i['type']=='call' for i in self.page(cid)['items']))
        def reasoning_only(profile,messages,options):
            self.assertTrue(options['before_request_send']())
            self.app.models.last_reasoning = 'never-store-my-thought'
            options['raw_content_sink']({'type':'done','content':''})
            return '{"type":"final","content":"never-store-my-thought"}'
        self.app.models.complete = reasoning_only
        self.send(cid,'reasoning-only')
        self.assertEqual(self.done(cid)['status'],'failed')
        row = next(i for i in self.page(cid)['items'] if i['type']=='call')
        self.assertEqual(row['status'],'failed')
        self.assertTrue(row['error'])
        self.assertIsNone(row['usage']['input_tokens'])
        self.assertEqual(row['output'],'')
        self.assertNotIn('never-store-my-thought',str(self.store.messages(cid)))
        self.assertFalse(self.page(cid,'b')['items'])
        with self.store.storage._connect() as db:
            persisted = str([tuple(r) for r in db.execute('SELECT * FROM crew_call_snapshots')])
            self.assertNotIn('never-store-my-thought',persisted)
            self.assertNotIn('never-admitted-secret',persisted)

    def test_first_member_page_uses_saved_sender_identity_and_original_timestamp(self):
        self.agents['c']['name'] = '编剧'
        self.agents['a']['name'] = '导演'
        cid = self.create()
        reply = self.store.append_message(cid,request_id='delivery',kind='assistant',sender_id='c',
                                          recipient_ids=['a'],content='交付分镜')
        self.agents['c']['name'] = '新名字'
        self.assertEqual(self.http('PATCH','/'+cid,{**self.body,'request_id':'rename','expected_revision':1})[0],200)
        item, = self.page(cid,'c')['items']
        self.assertEqual(item['created_at'],reply['created_at'])
        self.assertEqual(item['member_snapshot'],{'name':'编剧','avatar':'c','reports_to':'a',
                         'reports_to_name':'导演','recipient_names':{'a':'导演'},'provider_name':'q','model_name':'q'})

    def test_recovery_revises_only_the_admitted_run(self):
        cid = self.create()
        other = self.create('other')
        ledger = self.runtime.ledger
        args = dict(request_id='manual',kind='user',sender_id='user',recipient_ids=['a'],content='任务')
        source = ledger.admit(cid,args,{},8)[0]
        foreign = ledger.admit(other,args,{},8)[0]
        with self.assertRaises(ValueError):
            ledger.begin_call(foreign['id'],source,'a')
        ledger.set_state(source['id'],'running','a')
        rid = ledger.begin_call(source['id'],source,'a')
        self.assertFalse(ledger.mark_send(rid,foreign['id'],{'mid':'a'},[]))
        self.assertTrue(ledger.mark_send(rid,source['id'],{'mid':'a'},[],snapshot={'messages':[],'attachments':[]}))
        page = self.page(cid)
        self.runtime.shutdown()
        self.enable()
        delta = self.page(cid,after=page['next_cursor'])
        call = next(i for i in delta['items'] if i['type']=='call')
        self.assertEqual((call['run_id'],call['status'],call['output']),(rid,'interrupted',None))
        self.assertFalse(any(i['type']=='call' for i in self.page(other)['items']))
        self.assertFalse(self.calls)

    def test_v39_upgrade_indexes_old_messages_members_and_known_usage_only(self):
        path = self.root/'before.db'
        with patch.object(storage_module,'CURRENT_SCHEMA_VERSION',39):
            self.app.storage = storage_module.ChatStorage(path)
        self.app.crews = CrewService(self.app)
        cid = self.create()
        old = self.app.crews.store.append_message(cid,request_id='old',kind='user',sender_id='user',recipient_ids=['c'],content='旧消息')
        with self.app.storage._connect() as db:
            db.execute('INSERT INTO crew_run_bindings VALUES(?,?,?,?,?)',('oldrun',cid,1,'c',old['id']))
            db.execute('INSERT INTO crew_dispatches(source_id,crew_id,status) VALUES(?,?,?)',(old['id'],cid,'completed'))
            db.execute('INSERT INTO crew_model_calls VALUES(?,?,1,11,NULL)',('oldrun',old['id']))
        updated = {**self.body,'members':self.body['members'][:2],'expected_revision':1,'request_id':'remove-c'}
        self.assertEqual(self.http('PATCH','/'+cid,updated)[0],200)
        self.app.storage = storage_module.ChatStorage(path)
        self.app.crews = CrewService(self.app)
        with self.app.storage._connect() as db:
            migrate_activity(db)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
        msg, call = self.page(cid,'c')['items']
        self.assertEqual(msg['content'],'旧消息')
        self.assertEqual(call['usage'],{'input_tokens':11,'output_tokens':None})
        self.assertEqual(call['status'],'unknown')
        self.assertFalse(call['snapshot_known'])
        for field in ('messages','attachments','output','history_result','action','error'):
            self.assertIsNone(call[field])
        self.assertFalse(self.page(cid,'a')['items'])
        base = f'/{cid}/members/c/activity'
        for args in ('limit=101','after=-1','after=p:9:oops:1','after=9223372036854775808'):
            self.assertEqual(self.http('GET',base+'?'+args)[0],400)
        self.assertEqual(self.http('GET',f'/{cid}/members/missing/activity')[0],404)
        with patch.object(RequestHandler,'_is_local_request',return_value=False):
            self.assertEqual(self.http('GET',base)[0],401)
