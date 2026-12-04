"""Member detail -> native chat -> vision/tool HTTP -> asynchronous job media writeback."""
import base64
import hashlib
import io
import json
import random
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlencode
from urllib.request import Request, urlopen

from PIL import Image, ImageDraw

from naiba.app import NaibaChatApp
from naiba.config import ConfigStore
from naiba.core.history import encode_image_for_model
from naiba.core.paths import resolved_path_key
from naiba.http import AppHTTPServer, RequestHandler
from naiba.paths import PathContext

ROOT = Path(__file__).resolve().parents[1]
REQUEST = '请从参考图反推提示词，并用 ComfyUI 生成一张图。'
PROMPT = 'A vermilion sun over layered indigo mountains, grainy dusk sky, landscape poster.'
REPLY = '反推提示词：' + PROMPT + '\n已提交出图。'
OUTPUT = 'mountains-at-dusk.png'
PID = 'offline-mountain-1'


def landscape(reference):
    # The reference exceeds 2 MiB through pixel data, without padding or metadata.
    size = (1440, 960) if reference else (480, 320)
    if reference:
        image = Image.frombytes('RGB', size, random.Random(124).randbytes(size[0] * size[1] * 3))
    else:
        image = Image.new('RGB', size, '#e6b49b')
    draw = ImageDraw.Draw(image)
    w, h = size
    draw.ellipse((w*0.37, h*0.15, w*0.63, h*0.54), fill='#db4b34')
    draw.polygon([(0,h*.91),(w*.25,h*.71),(w*.48,h*.89),(w*.72,h*.63),(w,h*.82),(w,h),(0,h)], fill='#504b79')
    draw.polygon([(0,h*.97),(w*.32,h*.84),(w*.59,h*.93),(w*.81,h*.79),(w,h*.94),(w,h),(0,h)], fill='#262946')
    buf = io.BytesIO()
    image.save(buf, format='PNG')
    return buf.getvalue()


def graph(prompt):
    return {
        '1': {'class_type':'CheckpointLoaderSimple','inputs':{'ckpt_name':'offline.safetensors'}},
        '2': {'class_type':'CLIPTextEncode','inputs':{'text':prompt,'clip':['1',1]}},
        '3': {'class_type':'CLIPTextEncode','inputs':{'text':'','clip':['1',1]}},
        '4': {'class_type':'EmptyLatentImage','inputs':{'width':480,'height':320,'batch_size':1}},
        '5': {'class_type':'KSampler','inputs':{'model':['1',0],'positive':['2',0],'negative':['3',0],
              'latent_image':['4',0],'seed':42,'steps':12,'cfg':6,'sampler_name':'euler','scheduler':'normal','denoise':1}},
        '6': {'class_type':'VAEDecode','inputs':{'vae':['1',2],'samples':['5',0]}},
        '7': {'class_type':'SaveImage','inputs':{'images':['6',0],'filename_prefix':'mountains-at-dusk'}},
    }


class Loopback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, payload, mime='application/json', status=200):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        wire = self.server
        path = urlsplit(self.path)
        if path.path == '/v1/models':
            self.reply({'data':[{'id':'vision-fixture','supports_images':True}]})
        elif path.path == '/queue':
            self.reply({'queue_running':[[0, PID]], 'queue_pending':[]})
        elif path.path == '/system_stats':
            self.reply({})
        elif path.path == '/history/' + PID and wire.prompts:
            wire.history.set()
            if wire.late and not wire.release.is_set():
                self.reply({})
                return
            self.reply({PID:{'status':{'status_str':'success'},'outputs':{'7':{'images':[
                {'filename':OUTPUT,'subfolder':'','type':'output'}]}}}})
        elif path.path == '/view' and parse_qs(path.query).get('filename') == [OUTPUT] and wire.prompts:
            wire.views.append(self.path)
            self.reply(wire.output, 'image/png')
        else:
            self.send_error(404)

    def do_POST(self):
        wire = self.server
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/prompt':
            workflow = body.get('prompt', {})
            if workflow != graph(PROMPT) or not wire.seen_jpeg:
                self.reply({'error':'expected the image-derived positive conditioning'}, status=400)
                return
            wire.prompts.append(workflow)
            self.reply({'prompt_id':PID})
            return
        if self.path != '/v1/chat/completions':
            self.send_error(404)
            return
        messages = body['messages']
        if wire.late and wire.seen_jpeg and messages[-1]['role'] != 'tool':
            # The agent may append its host job-status reminder after the receipt.
            delta, reason = {'content':REPLY}, 'stop'
        elif messages[-1]['role'] == 'tool':
            receipt = json.loads(messages[-1]['content'])
            snapshot = json.JSONDecoder().raw_decode(receipt['result'])[0] if receipt.get('success') else {}
            if not wire.late and (snapshot.get('status') != 'completed' or snapshot.get('result', {}).get('prompt_ids') != [PID]):
                wire.error = 'Model did not receive the completed ComfyUI job'
                self.reply({'error':wire.error}, status=400)
                return
            delta, reason = {'content':REPLY}, 'stop'
        else:
            user = next(m['content'] for m in reversed(messages) if m['role'] == 'user')
            parts = user if isinstance(user, list) else []
            images = [p['image_url']['url'] for p in parts if p['type'] == 'image_url']
            texts = [p['text'] for p in parts if p['type'] == 'text']
            tools = [t['function']['name'] for t in body.get('tools', [])]
            if (len(images) != 1 or not images[0].startswith('data:image/jpeg;base64,') or
                    REQUEST not in '\n'.join(texts) or 'comfyui_batch' not in tools):
                wire.error = f'Unexpected vision request: text={texts!r}, images={len(images)}, tools={tools}'
                self.reply({'error':wire.error}, status=400)
                return
            jpeg = base64.b64decode(images[0].split(',', 1)[1], validate=True)
            wire.seen_jpeg.append(hashlib.sha256(jpeg).hexdigest())
            if wire.seen_jpeg[-1] != wire.expected_digest:
                wire.error = 'Reference did not match native history JPEG'
                self.reply({'error':wire.error}, status=400)
                return
            args = {'workflow':graph(PROMPT),'comfyui_url':wire.url,'wait':not wire.late, 'timeout':15}
            delta = {'tool_calls':[{'index':0,'type':'function','id':'render-mountain',
                                    'function':{'name':'comfyui_batch','arguments':json.dumps(args)}}]}
            reason = 'tool_calls'
        chunks = [{'choices':[{'index':0,'delta':delta}]}, {'choices':[{'index':0,'delta':{},'finish_reason':reason}]}]
        self.reply((''.join('data: ' + json.dumps(c) + '\n\n' for c in chunks) + 'data: [DONE]\n\n').encode(), 'text/event-stream')


class CrewNativeMediaTests(unittest.TestCase):
    app_port = 0
    def serve(self, server):
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval':.03}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f'http://127.0.0.1:{server.server_port}'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='crew-native-media-', ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.ref = root / 'mountain-reference.png'
        self.ref.write_bytes(landscape(True))
        self.wire = wire = ThreadingHTTPServer(('127.0.0.1', 0), Loopback)
        wire.output = landscape(False)
        jpeg = base64.b64decode(encode_image_for_model(str(self.ref))['data'])
        wire.expected_digest = hashlib.sha256(jpeg).hexdigest()
        wire.seen_jpeg, wire.prompts, wire.views, wire.error = [], [], [], ''
        wire.history = threading.Event()
        wire.late, wire.release = False, threading.Event()
        wire.url = self.serve(wire)
        paths = PathContext.local(root, root/'config.json')
        paths.public_dir, paths.resource_dir = ROOT/'public', ROOT
        cfg = ConfigStore(paths.config_path, paths=paths)
        cfg.data.update(data_dir=str(root/'data'), workspace_dir=str(root/'work'), access_token='',
                        mcp_servers=[], skills_dirs=[], permission_mode='full', providers=[
                            dict(id='fixture', name='本机参考图模型', kind='online', base_url=wire.url+'/v1',
                                 api_key='fixture', request_format='openai_chat', model='vision-fixture', supports_images=True)],
                        agents=[dict(id='artist', name='绘图师', system_prompt='读图后按用户要求调用工具。',
                                     tool_scope=['comfyui_batch'], skill_ids=[])])
        cfg.save()
        cfg.set_default_model_key('online:fixture')
        app = NaibaChatApp(paths=paths)
        self.addCleanup(app.stop)
        self.base = self.serve(AppHTTPServer(('127.0.0.1', self.app_port), RequestHandler, app))

    def request(self, path, body=None, mime='application/json'):
        data = json.dumps(body).encode() if body is not None and not isinstance(body, bytes) else body
        req = Request(self.base+path, data=data, headers={'Content-Type':mime})
        with urlopen(req, timeout=20) as r:
            if r.headers.get_content_type() == 'application/x-ndjson':
                return [json.loads(line) for line in r if line.strip()]
            return json.load(r)

    def test_reference_to_generated_image_in_member_detail(self):
        self.exercise_render()

    def test_late_remote_result_updates_original_task_and_group(self):
        from unittest.mock import patch
        from naiba.skills.agent import SkillAgent
        self.wire.late = True
        # Release the parent first, independent of the agent's unrelated pending-job reminder.
        # Actual queue, HTTP download, SQLite writeback and group polling all remain live.
        with patch.object(SkillAgent,'_pending_background_jobs',return_value=[]):
            self.exercise_render()

    def exercise_render(self):
        wire = self.wire
        self.cid = self.request('/api/crews', {'name':'参考图验收组','request_id':'create','members':[
            dict(agent_id='artist', reports_to='user', permission_mode='full', provider_id='fixture', model_key='online:fixture', model_name='vision-fixture')]})['crew']['id']
        path = f'/api/crews/{self.cid}/members/artist/conversation'
        binding = self.request(path, {})
        self.conv = conv = binding['conversation_id']
        self.assertEqual(binding, {'crew_id':self.cid, 'member_id':'artist', 'conversation_id':conv})
        blob = self.ref.read_bytes()
        self.assertGreater(len(blob), 2*1024*1024)
        part = b'--ref\r\nContent-Disposition: form-data; name="file"; filename="mountain-reference.png"\r\nContent-Type: image/png\r\n\r\n'
        upload = self.request('/api/uploads', part+blob+b'\r\n--ref--\r\n', 'multipart/form-data; boundary=ref')
        events = self.request('/api/chat', {'conversation_id':conv, 'message':REQUEST, 'attachments':[upload]})
        self.assertEqual(events[-1]['type'], 'done', wire.error or str(events[-1])[:800])
        self.assertEqual(wire.seen_jpeg, [wire.expected_digest], wire.error)
        detail_path = '/api/conversations/'+conv
        user, reply = self.request(detail_path)['messages']
        self.assertEqual((user['role'], user['content']), ('user', REQUEST))
        self.assertEqual((reply['role'], reply['content']), ('assistant', REPLY))
        meta = reply['metadata']
        tool, = meta['tool_runs']
        self.assertEqual((tool['tool'], tool['success']), ('comfyui_batch', True))
        snapshot = json.JSONDecoder().raw_decode(tool['result'])[0]
        job_id = snapshot.get('id') or snapshot['job_id']
        if wire.late:
            page = self.request(f'/api/crews/{self.cid}/messages')
            self.assertEqual(page['artifacts']['items'],[])
            self.assertFalse(meta.get('attachments'))
            wire.release.set()
            deadline = time.monotonic()+10
            while time.monotonic()<deadline:
                delta = self.request(f"/api/crews/{self.cid}/messages?after={page['messages'][-1]['seq']}&native_after={page['native_cursor']}")
                if delta['native_updates']:
                    break
                time.sleep(.05)
            self.assertEqual(delta['native_updates'][0]['native_message']['id'],reply['id'])
        else:
            self.assertEqual(snapshot['status'], 'completed')
        self.assertEqual(self.request('/api/runs/'+meta['run_id'])['status'], 'completed')
        self.assertTrue(wire.history.is_set(), 'Job did not poll the submitted prompt')
        self.assertEqual(self.request(path, {}), binding)
        updated = self.request(detail_path)['messages'][-1]
        self.assertEqual(updated['id'], reply['id'])
        result = updated['metadata']
        self.assertTrue(result.get('attachments'), 'No generated attachment written to the original reply')
        media, = result['attachments']
        self.assertEqual((media['kind'],media['source']), ('image',result['tool_runs'][0]['media'][0]['source']))
        job = self.request('/api/tasks/'+job_id)
        self.assertEqual((job['kind'],job['status'],job['parent_job_id'],job['conversation_id']),
                         ('comfyui','completed',meta['run_id'],conv))
        self.assertEqual(wire.prompts, [graph(PROMPT)])
        listing = self.request(f'/api/crews/{self.cid}/artifacts')['items']
        artifact, = listing
        product = Path(media['source'])
        self.assertEqual(resolved_path_key(product.parent),
                         resolved_path_key(self.ref.parent/'work'/'协作产物'/self.cid/artifact['task_id']))
        self.assertEqual((resolved_path_key(artifact['path']),artifact['name']),
                         (resolved_path_key(product),OUTPUT))
        self.assertNotIn(str(self.ref),str(listing))
        self.assertEqual(self.request(f'/api/crews/{self.cid}/messages')['artifacts']['items'],listing)
        with urlopen(self.base+'/api/file?'+urlencode({'path':str(product)}), timeout=5) as r:
            self.assertEqual(r.headers.get_content_type(), 'image/png')
            png = r.read()
        self.assertEqual(hashlib.sha256(png).digest(), hashlib.sha256(wire.output).digest())
        with Image.open(io.BytesIO(png)) as im:
            im.load()
            self.assertEqual((im.format, im.size), ('PNG',(480,320)))
        self.assertTrue(wire.views)
