"""启动容错：使用真实入口脚本、隔离 SQLite 和本机 HTTP，不连接供应商。"""
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from naiba.app import NaibaChatApp
from naiba.config import ConfigStore
from naiba.core.diagnostics import startup_trace
from naiba.http import AppHTTPServer, RequestHandler
from naiba.paths import PathContext

ROOT = Path(__file__).resolve().parents[1]


class FrontendStartupTests(unittest.TestCase):
    def test_guard_before_modules(self):
        html = (ROOT / 'public/index.html').read_text(encoding='utf-8')
        self.assertLess(html.index('id="startupGuard"'), html.index('</head>'))
        self.assertLess(html.index('naibaStartup.begin()'), html.index('src="/js/main.js'))

    @unittest.skipUnless(shutil.which('node'), 'requires Node.js')
    def test_startup_faults(self):
        result = subprocess.run(['node', '--experimental-vm-modules', 'tests/frontend_startup.cjs'],
                                cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=25)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class HomeReadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        paths = PathContext.local(root, root / 'config.json')
        config = ConfigStore(paths.config_path, paths=paths)
        config.data.update(host='127.0.0.1', mcp_servers=[], skills_dirs=[], providers=[], workspaces=[])
        config.save()
        self.app = NaibaChatApp(paths=paths)
        self.addCleanup(self.app.stop)
        self.app.super_agent_domain.runtime.shutdown()

    def serve(self):
        class Handler(RequestHandler):
            def log_message(self, *_args):
                pass

        server = AppHTTPServer(('127.0.0.1', 0), Handler, self.app)
        server.daemon_threads = False
        worker = threading.Thread(target=server.serve_forever, args=(0.02,))
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        self.port = server.server_port

    def get(self, path, expected=200):
        client = HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            client.request('GET', path, headers={'X-Cat-Startup': '12345'})
            response = client.getresponse()
            result = json.loads(response.read())
            self.assertEqual(response.status, expected, path)
            return result
        finally:
            client.close()

    def test_home_never_opens_database_scans_cache_skills_or_resolves_lan(self):
        self.serve()
        with (patch.object(self.app.storage, '_connect', side_effect=AssertionError),
              patch.object(self.app.catalog, 'scan', side_effect=AssertionError),
              patch('naiba.app.cache_scope_bytes', side_effect=AssertionError),
              patch('naiba.app.network_access_status', side_effect=AssertionError)):
            for _ in range(2):
                data = self.get('/api/bootstrap')
                self.assertEqual(data['deferred'], ['skills', 'network'])
                self.assertIsNone(data['data_migration']['healthy'])
                self.assertIsNone(data['image_cache_bytes'])
                self.assertEqual(data['resolved_workspace_dir'], data['settings']['resolved_workspace_dir'])
                self.assertNotIn('access_token', data['settings'])
                self.assertTrue(data['agents'])
        with patch.object(self.app.storage, 'check_integrity', return_value={'ok': False, 'details': ['bad']}):
            health = self.get('/api/migration/health')
            self.assertFalse(health['healthy'])
            self.assertEqual(health['integrity_details'], ['bad'])
        with patch('naiba.app.cache_scope_bytes', side_effect=[1300, 4]):
            self.assertEqual(self.get('/api/imaging/stats')['image_cache_bytes'], 1304)
        self.assertFalse(self.get('/api/bootstrap/network')['lan_enabled'])
        with patch.object(self.app.catalog, 'scan', return_value=[{'id': 'one'}]) as scan:
            self.assertEqual(self.get('/api/bootstrap/skills')['skills'], [{'id': 'one'}])
            scan.assert_called_once_with()

    def test_shared_read_coalesces_inflight_not_failures_or_sequential_reads(self):
        entered, release, joined = threading.Event(), threading.Event(), threading.Event()

        def slow():
            entered.set()
            self.assertTrue(release.wait(5))
            raise RuntimeError('fixture')

        read = self.app.shared_startup_read
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(read, 'skills', slow)
            try:
                self.assertTrue(entered.wait(5))
                future = self.app._startup_reads['skills']
                wait = future.result

                def joining():
                    joined.set()
                    return wait()

                with patch.object(future, 'result', joining):
                    second = pool.submit(read, 'skills', lambda: self.fail('duplicate read'))
                    self.assertTrue(joined.wait(5))
                    self.assertEqual(read('bootstrap', lambda: 1), 1)
            finally:
                release.set()
            for result in (first, second):
                with self.assertRaisesRegex(RuntimeError, 'fixture'):
                    result.result(timeout=5)
        self.assertEqual(read('skills', lambda: 2), 2)
        self.assertEqual(read('skills', lambda: 3), 3)

    def test_default_workspace_keyset_pages_and_long_conversation(self):
        self.serve()
        storage = self.app.storage
        with storage._connect() as db:
            db.executemany('INSERT INTO conversations(id,title,mode,created_at,updated_at) VALUES (?,?,\'online\',1,?)',
                           [(f'c{i:04d}', 'fixture', i // 350) for i in range(1001)])
            db.execute("UPDATE conversations SET branched_from_id='c0000' WHERE id='c1000'")
            db.executemany("INSERT INTO messages(id,conversation_id,role,content,metadata,created_at) "
                           "VALUES (?,'c1000','user',?,'{}',?)", [(f'm{i}', str(i), i // 4) for i in range(401)])
        storage.create_conversation('aux', conv_kind='aux')
        query = {'page_size': 100}
        ids = []
        for _ in range(12):
            page = self.get('/api/conversations?' + urlencode(query))
            items = page['conversations']
            if not ids:
                self.assertEqual(items[0]['branch_source_title'], 'fixture')
            ids.extend(row['id'] for row in items)
            if not page['has_more']:
                self.assertEqual(items[-1]['branch_count'], 1)
                break
            query['before'] = f"{items[-1]['updated_at']}:{items[-1]['id']}"
        self.assertEqual(ids, [f'c{i:04d}' for i in reversed(range(1001))])
        self.assertEqual(len(self.get('/api/conversations')['conversations']), 1001)
        recent = self.get('/api/conversations/c1000?page_size=60')
        full = self.get('/api/conversations/c1000')
        self.assertTrue(recent['has_more'])
        self.assertNotIn('has_more', full)
        self.assertEqual(recent['messages'], full['messages'][-60:])
        self.assertEqual(len(full['messages']), 401)
        for invalid in ('page_size=0', 'page_size=201', 'page_size=foo', 'before=foo', 'page_size=10&before=-1:x'):
            self.get('/api/conversations?' + invalid, 400)
        self.get('/api/conversations/c1000?page_size=-1', 400)

    def test_trace_on_disconnect_is_bounded_and_does_not_log_exception_text(self):
        folder = self.app.paths.data_dir
        log = folder / 'startup.log'
        log.write_bytes(b'x' * (256 * 1024))
        with self.assertRaises(BrokenPipeError):
            with startup_trace(folder, 'migration', '12345'):
                self.app.migration_health()
                raise BrokenPipeError('private fixture text')
        row = json.loads(log.read_text(encoding='utf-8'))
        self.assertTrue((folder / 'startup.log.1').exists())
        self.assertNotIn('private', str(row))
        self.assertEqual(row['status'], 'BrokenPipeError')
        self.assertTrue({'total', 'db_open', 'integrity_check'} <= row['ms'].keys())
        with startup_trace(folder / 'missing', 'bootstrap'):
            self.assertIn('agents', self.app.bootstrap())
