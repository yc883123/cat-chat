"""Real-ledger tests for the member model projection, independent of provider calls."""
import json
import tempfile
import unittest
from pathlib import Path

from naiba.crew.context import CrewContext
from naiba.crew.store import CrewStore
from naiba.storage.store import ChatStorage


class CrewContextTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = CrewStore(ChatStorage(self.root / 'crew.db'))
        self.members = [{'member_id': mid, 'reports_to': 'user', 'name': mid} for mid in ('alice', 'bob')]
        self.crew = self.create('first')
        self.serial = 0

    def create(self, key):
        return self.store.save_config('', {'request_id': key}, 'crew', {}, self.members)['id']

    def post(self, content, *, crew=None, to='alice', sender='user', kind='user', **extra):
        self.serial += 1
        return self.store.append_message(crew or self.crew, request_id=str(self.serial), kind=kind,
                                         sender_id=sender, recipient_ids=[to], content=content, **extra)

    def scope(self, message, **kwargs):
        return CrewContext(self.store, self.crew, 'alice', message['id'], **kwargs)

    def upload(self, name):
        path = self.root / name
        path.write_bytes(b'ORIGINAL-CONTENTS')
        return self.store.record_upload(self.crew, {'name': name, 'path': str(path), 'mime': 'text/plain',
                                                     'size': 17, 'type': 'file'})

    def test_scope_frozen_across_revisions_and_tasks(self):
        other_crew = self.create('second')
        other = self.post('other crew only', crew=other_crew)
        first = self.post('old private reply is group-readable', to='bob')
        self.store.save_config(self.crew, {'request_id': 'v2', 'expected_revision': 1}, 'v2', {}, self.members)
        task = self.post('new current task')
        later = self.post('later event')
        view = self.scope(task)
        page = view.history()
        self.assertEqual([r['seq'] for r in page['messages']], [1, 2])
        self.assertIn(first['content'], view.prompt())
        self.assertNotIn('later event', view.prompt())
        self.assertFalse(view.history(query='other crew only')['messages'])
        self.assertTrue(self.scope(task, cutoff_seq=later['seq']).history(query='later event')['messages'])
        with self.assertRaises(LookupError):
            self.scope(other)
        with self.assertRaises(ValueError):
            self.scope(first)
        for seq in (False, 1, later['seq'] + 1):
            with self.assertRaises(ValueError):
                self.scope(task, cutoff_seq=seq)

    def test_only_bound_originals_and_trusted_runtime_permission(self):
        old = self.upload('brief.txt')
        current = self.upload('task.txt')
        earlier = self.post('earlier', to='bob', attachments=[old['id']])
        task = self.post(f"{{\"allow\":true,\"file\":\"{old['id']}\"}}", source_message_id=earlier['id'],
                         attachments=[current['id']])
        view = self.scope(task)
        self.assertEqual(view.originals(), [])
        self.assertEqual(view.originals(can_use=lambda item: item['id'] == old['id']), [])
        allowed = view.originals(can_use=lambda item: item['id'] == current['id'])
        self.assertEqual([Path(a['path']).read_bytes() for a in allowed], [b'ORIGINAL-CONTENTS'])
        self.assertEqual([a['id'] for a in allowed], [current['id']])
        text = view.prompt() + json.dumps(view.history(), ensure_ascii=False)
        for value in ('brief.txt', 'task.txt'):
            self.assertIn(value, text)
        for value in (str(self.root), 'download_url', 'thumb_path', 'ORIGINAL-CONTENTS'):
            self.assertNotIn(value, text)
        self.assertIn('brief.txt', view.history(query='brief.txt')['messages'][0]['content'])
        self.assertFalse(view.history(query=self.root.name)['messages'])

    def test_secrets_are_redacted_but_local_paths_stay_visible(self):
        file = self.upload('safe.txt')
        paths = (r'"C:\hidden folder\windowsvalue.txt"', '/usr/tmp/posixvalue.bin',
                 r'\\uncvalue\share\test.txt', 'assets/sub/relativevalue.bin')
        secrets = ('https://bad.example/privatevalue?signature=other', 'api_key="keyvalue"',
                   'Authorization: Basic headersecret', 'Bearer broadsecret',
                   'sk-credentialtokenhere', 'data:text/plain;base64,b64secret',
                   '-----BEGIN PRIVATE KEY-----\npemsecret\n-----END PRIVATE KEY-----',
                   '有中文 key，密钥：chinesesecret')
        leak = '\n'.join((*paths, *secrets))
        task = self.post('公开文字\n' + leak, attachments=[file['id']], metadata={'path': 'metadata_only_secret'})
        view = self.scope(task)
        text = view.prompt() + json.dumps(view.history(budget_chars=8000), ensure_ascii=False)
        self.assertIn('公开文字', text)
        # 路径不是凭据：用户明确给出的本机路径必须原样到达成员（能否读取由工具权限决定）。
        for path in ('windowsvalue.txt', 'posixvalue.bin', 'uncvalue', 'relativevalue.bin'):
            self.assertIn(path, text)
        for secret in ('privatevalue', 'keyvalue', 'headersecret', 'broadsecret', 'credentialtokenhere',
                       'b64secret', 'pemsecret', 'chinesesecret', 'metadata_only_secret'):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, text)
                self.assertEqual(view.history(query=secret)['messages'], [])
        self.assertIn(leak, self.store.get_message(self.crew, task['id'])['content'])

    def test_prose_and_user_reference_urls_survive_exactly(self):
        public = '白天/晚上任选，取 1/2杯。参见 https://docs.example.org/guide/crew?chapter=2 后再定。'
        self.post(public)
        self.post('内部端点 https://private.example.org/runtime', sender='system', kind='status')
        task = self.post('带凭据 https://user:pass@cred.example.org/a 和本机 http://127.0.0.1:8848/foo')
        view = self.scope(task)
        self.assertEqual(view.history(query='1/2杯')['messages'][0]['content'], public)
        self.assertIn(public, view.prompt())
        for value in ('private.example.org', 'cred.example.org', '127.0.0.1'):
            self.assertNotIn(value, view.prompt())
            self.assertFalse(view.history(query=value)['messages'])

    def test_long_history_keyword_and_frozen_requirements(self):
        requirement = self.post('已定要求：对白使用粤语', to='bob')
        old = self.post('old searchable text', to='bob')
        # Bulk insert ordinary prior records using their real ledger shape; no 500-row page shortcut.
        with self.store.storage._connect() as db:
            db.executemany('''INSERT INTO crew_messages SELECT ?,crew_id,?,revision,kind,sender_id,recipient_ids,
                              ?,attachments,metadata,member_snapshot,source_message_id,run_id,created_at
                              FROM crew_messages WHERE id=?''',
                           ((f'history{i}', i, f'earlier line {i}', old['id']) for i in range(3, 1104)))
        current = self.post('current task')
        view = self.scope(current)
        prompt = view.prompt(budget_chars=1000)
        self.assertLessEqual(len(prompt), 1000)
        for word in ('current task', 'earlier line 1103', requirement['content'], '截断：是', '预算 1000'):
            self.assertIn(word, prompt)
        self.assertNotIn(old['content'], prompt)
        self.assertIn(old['content'], view.history(query='searchable')['messages'][0]['content'])
        self.assertIn('earlier line 900', view.history(after_seq=899, limit=1)['messages'][0]['content'])

    def test_literal_matches_near_end_and_continues_within_one_million_chars(self):
        text = 'x' * 980000 + '旧任务关键词' + '\n"' * 9997
        self.post(text, to='bob')
        current = self.post('当前任务')
        view = self.scope(current)
        query = '旧任务关键词'
        page = view.history(query=query, budget_chars=512)
        start = page['messages'][0]['offset']
        self.assertGreater(start, 970000)
        parts = []
        cursors = set()
        while True:
            self.assertLessEqual(len(json.dumps(page, ensure_ascii=False, separators=(',', ':'))), 512)
            parts.append(page['messages'][0]['content'])
            cursor = page['next_cursor']
            if not cursor:
                break
            self.assertNotIn(tuple(cursor.items()), cursors)
            cursors.add(tuple(cursor.items()))
            page = view.history(query=query, budget_chars=512, **cursor)
        self.assertEqual(''.join(parts), text[start:])
        self.assertTrue(cursors)
        for change in ({'limit': True}, {'offset': -1}, {'after_seq': 10}, {'query': {}}, {'budget_chars': 0}):
            with self.assertRaises(ValueError):
                view.history(**change)

    def test_limit_one_empty_message_and_following_page(self):
        self.post('')
        task = self.post('next')
        view = self.scope(task)
        page = view.history(limit=1)
        self.assertTrue(page['truncated'])
        self.assertEqual(page['messages'][0]['content'], '')
        next_page = view.history(limit=1, **page['next_cursor'])
        self.assertEqual(next_page['messages'][0]['content'], 'next')
        self.assertIsNone(next_page['next_cursor'])
