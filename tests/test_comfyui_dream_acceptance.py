"""造梦机助手下线验收：旧数据可读，原工具、配置入口不可用。"""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from naiba.config import ConfigStore, OPT_IN_TOOLS, built_in_agent_ids
from naiba.http import AppHTTPServer, RequestHandler
from naiba.run.job_waits import JOB_WAIT_RESULT_TOOLS, parse_wait_target
from naiba.run.session import resolve_allowed_tools
from naiba.storage.store import ChatStorage
from naiba.tools.registry import build_tool_registry


class RetiredDreamTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_removed_tools_do_not_reappear_or_expand_frozen_permissions(self):
        registry = build_tool_registry()
        self.assertNotIn('dreamer', built_in_agent_ids())
        self.assertFalse(any(row['name'].startswith('dream_') for row in registry.schemas()))
        self.assertFalse(any(name.startswith('dream_') for name in (*OPT_IN_TOOLS, *JOB_WAIT_RESULT_TOOLS)))
        self.assertTrue(registry.has('comfyui_prepare_workflow'))
        self.assertTrue(registry.has('comfyui_batch'))
        app = SimpleNamespace(tool_registry=registry)
        snapshot = ['dream_submit', 'dream_task_wait']
        self.assertEqual(resolve_allowed_tools(app, 'craft', {}, False, enabled_tool_ids=snapshot), [])
        self.assertEqual(resolve_allowed_tools(app, 'craft', {}, False, enabled_tool_ids=[*snapshot, 'read_file']), ['read_file'])
        self.assertEqual(snapshot, ['dream_submit', 'dream_task_wait'])

    def test_old_default_and_edited_override_no_longer_offer_the_retired_agent(self):
        path = self.root / 'config.json'
        override = {'id': 'dreamer', 'name': '我的旧助手', 'system_prompt': '个人提示词',
                    'built_in': True, 'tool_scope': ['dream_submit'], 'tool_opt_ins': ['dream_submit']}
        for agents in ([], [override]):
            with self.subTest(saved_override=bool(agents)):
                path.write_text(json.dumps({'default_agent_id': 'dreamer', 'agents': agents}), encoding='utf-8')
                for _ in range(2):
                    config = ConfigStore(path)
                    self.assertEqual(config.data['default_agent_id'], 'master')
                    self.assertIsNone(config.get_agent('dreamer'))
                    self.assertNotIn('dreamer', [a['id'] for a in config.public_agents()])
                    if agents:
                        self.assertEqual(config.data['retired_agent_overrides']['dreamer']['system_prompt'], '个人提示词')

    def test_workbench_keeps_manual_handoff_but_not_chat_settings(self):
        public = Path(__file__).resolve().parents[1] / 'public'
        html = (public / 'index.html').read_text(encoding='utf-8')
        js = (public / 'js' / '24-comfyui.js').read_text(encoding='utf-8')
        for removed in ('comfyuiChatConfig', 'dreamerChatConfigEntry', '对话参数', '造梦机助手'):
            self.assertNotIn(removed, html)
            self.assertNotIn(removed, js)
        self.assertNotIn('/chat-config', js)
        self.assertIn('naiba:batch-items-handoff', js)
        self.assertIn('发送到造梦机', (public / 'js' / '04-messages.js').read_text(encoding='utf-8'))

    def test_chat_config_routes_are_gone_without_touching_workflows(self):
        comfy = Mock(spec=['api_workflow', 'api_workflow_delete'])
        comfy.api_workflow.return_value = ({'workflow': {}}, 200)
        comfy.api_workflow_delete.return_value = ({'ok': True}, 200)
        app = SimpleNamespace(comfyui=comfy, config=SimpleNamespace(data={'access_token': ''}))
        server = AppHTTPServer(('127.0.0.1', 0), RequestHandler, app)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        workflow = f'http://127.0.0.1:{server.server_port}/api/comfyui/workflows/cw-1'
        for method in ('GET', 'PUT', 'DELETE'):
            request = urllib.request.Request(workflow + '/chat-config', method=method,
                                             data=b'{}' if method == 'PUT' else None)
            with self.subTest(method=method), self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request, timeout=5)
            self.assertEqual(caught.exception.code, 404)
            caught.exception.close()
        comfy.api_workflow.assert_not_called()
        comfy.api_workflow_delete.assert_not_called()
        for method in ('GET', 'DELETE'):
            with urllib.request.urlopen(urllib.request.Request(workflow, method=method), timeout=5) as result:
                self.assertEqual(result.status, 200)
        comfy.api_workflow.assert_called_once_with('cw-1')
        comfy.api_workflow_delete.assert_called_once_with('cw-1')

    def test_restart_pauses_wait_and_keeps_typed_target(self):
        storage = ChatStorage(self.root / 'chat.db')
        conversation_id = storage.create_conversation('造梦机重启验收')['id']
        target = 'comfy-task:cf-1'
        record, note = storage.create_job_wait(conversation_id=conversation_id, origin_run_id='run-1',
                                               target_job_ids=[target], snapshot={})
        self.assertEqual(note, '')
        self.assertIsNotNone(record)
        self.assertEqual(storage.pause_job_waits_after_restart(), 1)
        paused = storage.get_job_wait(record['id'])
        self.assertEqual(paused['status'], 'needs_attention')
        self.assertEqual(paused['target_job_ids'], [target])
        self.assertEqual(parse_wait_target(target), ('comfy-task', 'cf-1'))
        self.assertEqual(storage.list_job_waits(('dispatched',)), [])


if __name__ == '__main__':
    unittest.main()
