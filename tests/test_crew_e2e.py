"""Exercise the crew API through two real provider wire routes on loopback."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from naiba.app import NaibaChatApp
from naiba.config import ConfigStore
from naiba.http import AppHTTPServer, RequestHandler
from naiba.paths import PathContext


class LocalCrewProvider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if not self.path.endswith('/models'):
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"data":[{"id":"story-model"}]}')

    def do_POST(self):
        if not self.path.endswith('/chat/completions'):
            self.send_error(404)
            return
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        with self.server.lock:
            member = self.path.split('/')[1]
            self.server.requests.append((member, body))
            turn = sum(1 for sender, _ in self.server.requests if sender == member)
        if self.server.script:
            replies = self.server.script.get(member, [])
            if turn > len(replies):
                self.send_error(400)
                return
            reply = replies[turn - 1]
        elif member == 'director':
            reply = '收到，已记下拍摄要求。'
        elif turn == 1:
            reply = json.dumps({'crew_action':'history','query':'灯塔暗号'}, ensure_ascii=False)
        else:
            reply = '镜头放在深夜的灯塔。'
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream' if body.get('stream') else 'application/json')
        self.end_headers()
        usage = {'prompt_tokens':31, 'completion_tokens':9, 'total_tokens':40}
        if body.get('stream'):
            chunk = {'choices':[{'index':0, 'delta':{'content':reply}, 'finish_reason':'stop'}], 'usage':usage}
            self.wfile.write(('data: '+json.dumps(chunk)+'\n\ndata: [DONE]\n\n').encode())
        else:
            self.wfile.write(json.dumps({'choices':[{'index':0,'message':{'role':'assistant','content':reply},
                                                    'finish_reason':'stop'}], 'usage':usage}).encode())


class CrewWireTests(unittest.TestCase):
    # 成员 id 取自 Agent id。真实安装里 Agent id 是生成的，默认值与内置 Agent 同名也没关系；
    # 需要「一定不和内置撞名」的夹具（浏览器保存成员配置）设一个后缀即可。
    AGENT_SUFFIX = ''

    def agent_id(self, mid):
        return mid + self.AGENT_SUFFIX
    def serve(self, server):
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval':0.03}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f'http://127.0.0.1:{server.server_port}'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        paths = PathContext.local(base, base/'config.json')
        repo = Path(__file__).resolve().parents[1]
        paths.public_dir = repo/'public'
        paths.resource_dir = repo
        fixture = ThreadingHTTPServer(('127.0.0.1', 0), LocalCrewProvider)
        fixture.requests = self.requests = []
        fixture.script = self.script = {}
        fixture.lock = threading.Lock()
        url = self.serve(fixture)
        cfg = ConfigStore(paths.config_path, paths=paths)
        self.names = [('director','导演'),('writer','提示词师')]
        cfg.data.update(data_dir=str(base/'data'), workspace_dir=str(base/'workspace'), mcp_servers=[], providers=[
            {'id':mid,'name':name,'kind':'online','base_url':f'{url}/{mid}/v1','api_key':'loopback-only',
             'request_format':'openai_chat','model':'story-model'} for mid,name in self.names], agents=[
            {'id':self.agent_id(mid),'name':name,'system_prompt':f'你是{name}', 'tool_scope':['read_file'], 'skill_ids':[]} for mid,name in self.names])
        cfg.save()
        self.app = NaibaChatApp(paths=paths)
        self.addCleanup(self.app.stop)
        self.base = self.serve(AppHTTPServer(('127.0.0.1',0), RequestHandler,self.app))+'/api/crews'

    def api(self, suffix='', body=None, mime='application/json'):
        data = body if isinstance(body,bytes) else json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base+suffix,data=data,headers={'Content-Type':mime})
        with urllib.request.urlopen(req,timeout=8) as res:
            return json.load(res)

    def wait_for_reply(self, cid, text):
        deadline = time.monotonic()+12
        while time.monotonic()<deadline:
            page = self.api(f'/{cid}/messages')
            if any(m['content']==text for m in page['messages']):
                return page
            if page.get('runtime',{}).get('status') in ('failed','interrupted'):
                break
            time.sleep(.1)
        self.fail(f'Missing {text!r}: {page}')

    def create_team(self):
        # provider_id / model_key 仍按原供应商 id（种子供应商就叫 director）；只有 agent_id 可能带后缀。
        return self.api(body={'request_id':'create','name':'灯塔分组','members':[
            {'agent_id':self.agent_id(mid),'reports_to':'user' if mid=='director' else self.agent_id('director'),'provider_id':mid,
             'model_key':'online:'+mid,'model_name':'story-model'} for mid,_ in self.names]})['crew']['id']

    def crew_member_ids(self):
        """本次协作里真实的成员 id（夹具给 agent id 加了后缀时用得上）。"""
        return [self.agent_id(mid) for mid, _ in self.names]

    def test_addressed_text_reaches_only_the_selected_member_over_the_wire(self):
        cid = self.create_team()
        self.script.update(writer=['已收到指定正文。', '已收到第二条正文。'])
        for index, content in enumerate(('菜单选择后的完整正文 4938', '@提示词师 后面的完整正文 6027')):
            self.api(f'/{cid}/messages', {'request_id':f'mention-{index}', 'content':content,
                                        'recipient_ids':['writer']})
            page = self.wait_for_reply(cid, self.script['writer'][index])
            self.assertEqual([mid for mid, _ in self.requests], ['writer'] * (index + 1))
            self.assertIn(content, json.dumps(self.requests[-1][1]['messages'], ensure_ascii=False))
            source = next(m for m in page['messages'] if m['content'] == content)
            self.assertEqual(source['recipient_ids'], ['writer'])

    def test_broadcast_ticket_does_not_block_its_own_leader_assignment_after_stop(self):
        import time
        cid = self.create_team()
        assign = json.dumps({'crew_action':'assign','member_id':'writer','content':'组长派发的新任务'})
        self.script.update(director=[assign,'审核通过'],writer=['完成组长任务','完成群内原消息'])
        self.api(f'/{cid}/pause',{'request_id':'stop-before-next'})
        self.api(f'/{cid}/messages',{'request_id':'broadcast','content':'请导演安排，提示词师执行',
                                   'recipient_ids':['director','writer']})
        self.api(f'/{cid}/resume',{'request_id':'resume-next'})
        page = self.wait_for_reply(cid,'完成群内原消息')
        self.assertEqual([mid for mid,_ in self.requests],['director','writer','director','writer'])
        self.assertIn('组长派发的新任务',json.dumps(self.requests[1][1]['messages'],ensure_ascii=False))
        self.assertEqual(page['runtime']['member_queue'],[])

    def test_handoffs_return_to_the_original_leader_over_the_wire(self):
        cid = self.create_team()
        def assign(action, request):
            return json.dumps({'crew_action':action, 'member_id':'writer', 'content':request}, ensure_ascii=False)
        self.script.update(director=[assign('assign','写一句灯塔镜头。'), assign('return','改为近景。'), '灯塔近景稿通过。'],
                           writer=['灯塔远景。','灯塔近景。'])
        self.api(f'/{cid}/messages', {'request_id':'wire-handoff','content':'安排提示词师完成镜头。'})
        page = self.wait_for_reply(cid, '灯塔近景稿通过。')
        self.assertEqual([mid for mid,_ in self.requests], ['director','writer','director','writer','director'])
        self.assertEqual([m['metadata']['action'] for m in page['messages'] if 'action' in m['metadata']],
                         ['assign','deliver','return','deliver','accept'])
        self.assertEqual(page['runtime']['usage']['calls'],5)

    def test_prose_then_trailing_assignment_still_dispatches(self):
        # 模型把动作写成「一段说明 + 末尾 JSON」：说明落成普通回复，派活仍必须真的发生。
        cid = self.create_team()
        assign = json.dumps({'crew_action':'assign','member_id':'writer','content':'prose-tail task'},
                            ensure_ascii=False)
        self.script.update(director=['先说明一下。\n\n'+assign, '收到'], writer=['完成'])
        self.api(f'/{cid}/messages', {'request_id':'prose-tail','content':'安排提示词师'})
        page = self.wait_for_reply(cid, '收到')
        self.assertEqual([mid for mid,_ in self.requests], ['director','writer','director'])
        self.assertIn('先说明一下。', [m['content'] for m in page['messages']])
        self.assertEqual([m['metadata']['action'] for m in page['messages'] if 'action' in m['metadata']],
                         ['assign','deliver','accept'])

    def test_member_bubble_and_model_both_keep_group_text(self):
        # 人看的用户气泡与模型输入都用群里原文；脱敏只处理凭据，不再打码用户给的路径。
        cid = self.create_team()
        self.script.update(director=['收到'])
        text = '看图 D:\\secret\\ref.png 再答'
        self.api(f'/{cid}/messages', {'request_id':'masked-bubble','content':text})
        self.wait_for_reply(cid, '收到')
        with self.app.storage._connect() as db:
            conv = db.execute(
                "SELECT conversation_id FROM crew_member_sessions WHERE crew_id=? AND member_id='director'",
                (cid,)).fetchone()[0]
            row = db.execute(
                "SELECT content,metadata FROM messages WHERE conversation_id=? AND role='user' "
                "ORDER BY created_at,rowid LIMIT 1", (conv,)).fetchone()
        self.assertEqual(json.loads(row[1])['display_content'], text)
        self.assertIn(text, row[0])

    def test_noop_history_query_gets_model_hint_instead_of_failing(self):
        # 空关键词 + 0/0 的历史查询只提示模型继续，不能让整轮失败。
        cid = self.create_team()
        self.script.update(director=[json.dumps({'crew_action':'history','query':'','after_seq':0,'offset':0}),
                                     '继续完成'])
        self.api(f'/{cid}/messages', {'request_id':'noop-history','content':'继续做第二轮'})
        page = self.wait_for_reply(cid, '继续完成')
        self.assertFalse(any('历史查询超过次数' in (m.get('content') or '') for m in page['messages']))

    def prepare_control_fixture(self):
        # Capture the exact managed job specification. No ComfyUI server is started.
        jobs = []
        def enqueue(spec, owner=None, **kwargs):
            jobs.append(spec)
            return 'local-job-'+str(len(jobs))
        self.app.jobs.start = enqueue
        agent = self.app.config.get_agent('writer')
        self.app.config.upsert_agent({**agent, 'tool_scope':['comfyui_batch']})
        self.app.config.data['permission_mode'] = 'confirm'
        graph = lambda shot: {'1':{'class_type':'PreviewImage','inputs':{'images':['2',0]}},
                              '2':{'class_type':'EmptyImage','inputs':{'width':64,'height':64,'batch_size':1,'color':shot}}}
        proposal = {'crew_action':'tool_proposal','tool_name':'comfyui_batch',
                    'arguments':{'workflows':[graph(i) for i in range(8)]}}
        self.script.update(writer=[json.dumps(proposal), '已收到执行回执。'])
        return self.create_team(), jobs

    def wait_for_card(self, cid, predicate):
        deadline = time.monotonic()+10
        while time.monotonic()<deadline:
            page = self.api(f'/{cid}/messages')
            match = next((card for card in page.get('approvals',[]) if predicate(card)), None)
            if match:
                return match
            if page.get('runtime',{}).get('status')=='failed':
                break
            time.sleep(.04)
        self.fail(f'Expected approval not found: {page}')

    def test_persistent_first_only_approval_executes_one_managed_item(self):
        cid, jobs = self.prepare_control_fixture()
        self.api(f'/{cid}/messages',{'content':'提议八段','request_id':'eight','recipient_ids':['writer']})
        card = self.wait_for_card(cid, lambda c:'trial' in c['choices'])
        self.assertEqual(jobs,[])
        fresh = self.api(f'/{cid}/messages')['approvals']
        self.assertTrue(any(c['id']==card['id'] for c in fresh))
        activity = self.api(f'/{cid}/members/writer/activity')
        proposed = next(i for i in activity['items'] if i.get('kind')=='tool_proposal')
        call = next(i for i in activity['items'] if i['type']=='call')
        self.assertEqual(proposed['status'],'pending')
        self.assertEqual(call['action']['arguments']['workflows'][7]['2']['inputs']['color'],7)
        self.assertEqual(call['run_id'],proposed['run_id'])
        self.assertNotIn('comfyui_url',str(call['action']))
        path = f"/{cid}/confirmations/{card['id']}"
        decision = {'request_id':'only-first','source_message_id':card['source_message_id'],'choice':'trial'}
        self.api(path,decision)
        deadline = time.monotonic()+6
        while not jobs and time.monotonic()<deadline:
            time.sleep(.04)
        self.assertEqual(len(jobs),1)
        self.assertEqual([w['2']['inputs']['color'] for w in jobs[0].params['workflows']],[0])
        self.wait_for_card(cid,lambda c:c['status']=='submitted')
        delta = self.api(f"/{cid}/members/writer/activity?after={activity['next_cursor']}")
        final = next(i for i in delta['items'] if i['id']==proposed['id'])
        self.assertEqual((final['status'],final['order']),('submitted',proposed['order']))
        self.assertIn('其余 7 段未提交',final['tool_detail'])
        self.api(path,decision)
        paused = self.api(f'/{cid}/pause',{'request_id':'stop-after-first'})
        self.assertTrue(paused['runtime']['paused'])
        self.assertTrue(self.api(f'/{cid}/messages')['runtime']['paused'])
        self.assertEqual(len(jobs),1)

    def test_group_text_search_and_original_only_on_addressed_wire(self):
        cid = self.create_team()
        blob = b'--fixture\r\nContent-Disposition: form-data; name="file"; filename="props.txt"\r\n\r\nATTACHMENT_ONLY_753951\r\n--fixture--\r\n'
        attached = self.api(f'/{cid}/uploads',blob,'multipart/form-data; boundary=fixture')['attachment']
        original = {'request_id':'crew-request-one','content':'灯塔暗号是紫雨，第七镜改为夜景。','recipient_ids':['director'],'attachments':[attached['id']]}
        self.api(f'/{cid}/messages',original)
        self.wait_for_reply(cid,'收到，已记下拍摄要求。')
        # Move the original outside the recent-message window without paying a model turn per filler.
        for i in range(30):
            self.app.crews.store.append_message(cid,request_id=f'fixture-gap-{i}',kind='member',sender_id='director',
                recipient_ids=['user'],content=f'场务场次 {i} 记录已归档。')
        self.api(f'/{cid}/messages',{'request_id':'crew-request-two','content':'回查灯塔暗号，再写一句镜头说明。','recipient_ids':['writer']})
        page = self.wait_for_reply(cid,'镜头放在深夜的灯塔。')
        self.assertEqual([m for m,_ in self.requests],['director','writer','writer'])
        wires = [json.dumps(req['messages'],ensure_ascii=False) for _,req in self.requests]
        self.assertIn('ATTACHMENT_ONLY_753951', wires[0])
        self.assertNotIn('紫雨', wires[1], '旧消息应在查历史后才出现在请求里')
        self.assertIn('紫雨', wires[2])
        self.assertIn('props.txt', wires[2])
        for wire in wires[1:]:
            self.assertNotIn('ATTACHMENT_ONLY_753951',wire)
            self.assertNotIn('loopback-only',wire)
            self.assertNotIn(str(self.app.paths.data_dir),wire)
        self.assertEqual(page['runtime']['usage']['calls'],3)
        detail = self.api(f'/{cid}/members/writer/activity')
        calls = [item for item in detail['items'] if item['type']=='call']
        self.assertEqual(len(calls),2)
        for call, (_, request) in zip(calls,self.requests[1:]):
            from naiba.crew.activity import request_snapshot, secrets
            # The actual standard Run prompt contains the workspace. Activity retains
            # the public projection of that exact wire request, including the history query.
            expected = request_snapshot(request['messages'], [], secrets(self.app.config))
            self.assertEqual(call['messages'], expected['messages'])
            self.assertEqual(call['attachments'],[])
        self.assertEqual(calls[0]['history_result'],json.loads(calls[1]['messages'][-1]['content']))
        self.assertEqual(calls[1]['output'],'镜头放在深夜的灯塔。')
        self.assertEqual(calls[1]['usage'],{'input_tokens':31,'output_tokens':9})
        self.assertEqual(len([m for m in page['messages'] if m['content']=='镜头放在深夜的灯塔。']),1)
        self.api(f'/{cid}/messages',original)
        self.assertEqual(len(self.requests),3)
