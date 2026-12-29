"""Run workbench tests against a local OpenAI-compatible fixture, never a configured provider."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from naiba.app import NaibaChatApp
from naiba.config import ConfigStore
from naiba.http import AppHTTPServer, RequestHandler
from naiba.paths import PathContext


def main():
    runtime = Path(tempfile.mkdtemp(prefix='generation_', dir=ROOT / 'verify'))
    calls = []
    model = 'vision-demo'

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if self.path != '/v1/models':
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'data': [{'id': model}, {'id': 'plain-demo'}]}).encode())

        def do_POST(self):
            if self.path != '/v1/chat/completions':
                self.send_error(404)
                return
            data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            messages = data['messages']
            imgs = sum(1 for row in messages if isinstance(row.get('content'), list)
                       for part in row['content'] if part.get('type') == 'image_url')
            n = len(calls) + 1
            calls.append({'n': n, 'model': data['model'], 'images': imgs, 'effort': data.get('reasoning_effort'),
                          'system': messages[0]['content'] if messages[0]['role'] == 'system' else '',
                          'prompt': str(messages[-1]['content'])[-96:]})
            result = f'试图 {n}：窗边的橘猫\n\n第二段保留换行。'
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream' if data.get('stream') else 'application/json')
            self.end_headers()
            if data.get('stream'):
                for row in [{'choices': [{'delta': {'content': result}, 'finish_reason': 'stop'}]},
                            {'usage': {'prompt_tokens': 31, 'completion_tokens': 22, 'total_tokens': 53}}]:
                    self.wfile.write(('data: ' + json.dumps(row) + '\n\n').encode())
                self.wfile.write(b'data: [DONE]\n\n')
            else:
                self.wfile.write(json.dumps({'choices': [{'message': {'content': result}, 'finish_reason': 'stop'}]}).encode())

    class Handler(RequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if urlparse(self.path).path == '/_fixture/calls':
                self._json({'calls': calls})
            elif self.path == '/favicon.ico':
                self.send_response(204)
                self.end_headers()
            else:
                super().do_GET()

    mock = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
    paths = PathContext.local(runtime, runtime / 'config.json')
    paths.public_dir = ROOT / 'public'
    config = ConfigStore(paths.config_path, paths=paths)
    config.data.update({'host': '127.0.0.1', 'port': 0, 'data_dir': str(runtime / 'data'),
                        'workspace_dir': str(runtime / 'workspace'), 'skills_dirs': [], 'mcp_servers': [],
                        'providers': [{'id': 'generation', 'kind': 'online', 'name': '本机测试',
                                       'base_url': f'http://127.0.0.1:{mock.server_port}/v1',
                                       'api_key': 'fixture-only', 'model': model, 'request_format': 'openai_chat',
                                       'model_overrides': {model: {'reasoning_efforts': ['xhigh', 'max'],
                                                                   'reasoning_effort': 'max', 'supports_images': True},
                                                           'plain-demo': {'supports_images': False}}}]})
    config.save()
    config.set_default_model_key('online:generation')
    app = NaibaChatApp(paths=paths)
    app.super_agent_domain.runtime.shutdown()
    preview = len(sys.argv) == 3 and sys.argv[1] == '--preview'
    server = AppHTTPServer(('127.0.0.1', int(sys.argv[2]) if preview else 0), Handler, app)
    server.daemon_threads = True
    threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in (mock, server)]
    for t in threads:
        t.start()
    base = f'http://127.0.0.1:{server.server_port}'
    print('Workbench', base, runtime, flush=True)
    try:
        if preview:
            threads[1].join()
        else:
            env = {**os.environ, 'NAIBA_SMOKE_BASE': base, 'NAIBA_SMOKE_OUTPUT': str(runtime)}
            env.setdefault('NODE_PATH', str(Path.home() / 'node_modules'))
            for name in ('workbench_generation_smoke.cjs', 'browser_smoke.cjs'):
                subprocess.run(['node', str(ROOT / 'verify' / name)], cwd=ROOT, env=env, timeout=240, check=True)
    finally:
        for s in (mock, server):
            s.shutdown()
            s.server_close()
        for t in threads:
            t.join(4)
        app.stop()


if __name__ == '__main__':
    main()
