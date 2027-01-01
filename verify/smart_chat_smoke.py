"""用隔离的会话库验证智能/专业切换和纯文字框图，不读取真实模型配置。"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from naiba.app import NaibaChatApp
from naiba.config import ConfigStore
from naiba.http import AppHTTPServer, RequestHandler
from naiba.paths import PathContext

DIAGRAM = """┌──────────────────────────────┐
│  对话    工作台    任务总管  │
├─────────┬────────────────────┤
│ 工作区  │ 智能模式           │
│ 历史    │ 自动整理长对话     │
│ 设置    │ 输入消息      ↑    │
└─────────┴────────────────────┘"""


def main():
    output = Path(os.environ.get('NAIBA_SMOKE_OUTPUT') or ROOT / 'build' / 'smart-chat-smoke').resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='smart-chat-') as tmp:
        paths = PathContext.local(Path(tmp), Path(tmp) / 'config.json')
        paths.public_dir = ROOT / 'public'
        config = ConfigStore(paths.config_path, paths=paths)
        config.data.update({
            'workspace_dir': str(Path(tmp) / 'workspace'), 'mcp_servers': [], 'skills_dirs': [],
            'providers': [{'id': 'fixture', 'kind': 'online', 'name': '本地测试', 'api_key': 'fixture',
                           'base_url': 'http://127.0.0.1:1/v1', 'model': 'cat-chat-test',
                           'request_format': 'openai_chat', 'context_window': 64000, 'supports_images': False}],
            'default_model_key': 'online:fixture', 'new_conversation_model_key': 'online:fixture',
            'new_conversation_model_name': 'cat-chat-test',
        })
        config.save()
        app = NaibaChatApp(paths=paths)
        app.models.list_online_models = lambda *args, **kwargs: [{'id': 'cat-chat-test', 'name': 'cat-chat-test'}]
        app.models.complete = lambda *args, **kwargs: '本地替身已回复。'
        conv, status = app.api_create_conversation({'title': '智能模式与文字示意图', 'chat_mode': 'smart',
                                                  'model_key': 'online:fixture', 'model_name': 'cat-chat-test'})
        assert status == 201, status
        cid = conv['id']
        app.storage.add_message(cid, 'user', '帮我用文字画一张对话页面的布局图，只做预览。')
        app.storage.add_message(cid, 'assistant', '保留左侧工作区，右边显示对话和输入框。\n\n```text\n'
                                + DIAGRAM + '\n```\n\n点击「对话」旁的箭头，可以切换新对话的模式。')
        server = AppHTTPServer(('127.0.0.1', 0), RequestHandler, app)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        env = {**os.environ, 'NAIBA_SMOKE_BASE': f'http://127.0.0.1:{server.server_port}',
               'NAIBA_SMOKE_OUTPUT': str(output), 'NAIBA_SMOKE_DIAGRAM': DIAGRAM}
        try:
            subprocess.run(['node', str(ROOT / 'verify' / 'smart_chat_smoke.cjs')], cwd=ROOT,
                           env=env, check=True, timeout=180)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            app.stop()


if __name__ == '__main__':
    main()
