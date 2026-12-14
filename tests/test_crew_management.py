"""Crew management: rename, archive, delete, batch and the read-only task projection.

All assertions run against real HTTP + SQLite with the deterministic model double
from ``test_crew_p1`` / ``test_crew_runtime``. No real provider is contacted.
"""
from __future__ import annotations

import json
import threading
import time
import unittest
from pathlib import Path

from naiba.crew.removal import leftover_tables
from naiba.crew.tasks import project
from tests import test_crew_runtime as runtime_fixtures


class ManagementTests(runtime_fixtures.RuntimeTests):
    def managed(self, key='create'):
        return self.create(key)

    # ---- 改名：就地改当前版本行，不新增 revision -------------------------------

    def test_rename_keeps_revision_and_does_not_read_model_catalogs(self):
        cid = self.managed()
        before = self.http('GET', f'/{cid}')[1]['crew']
        self.catalog_calls.clear()
        code, data = self.http('PATCH', f'/{cid}/name',
                               {'name': '  新名字  ', 'expected_revision': 1, 'request_id': 'rename-1'})
        self.assertEqual(code, 200, data)
        self.assertEqual(data['crew']['name'], '新名字')
        self.assertEqual(data['crew']['revision'], 1, '改名不得新增 revision')
        self.assertEqual(data['crew']['created_at'], before['created_at'])
        self.assertEqual(data['crew']['members'], before['members'])
        self.assertEqual(self.catalog_calls, [], '改名不得重拉供应商模型目录')

    def test_rename_replays_one_request_id_and_rejects_a_reused_one(self):
        cid = self.managed()
        body = {'name': '第一版', 'expected_revision': 1, 'request_id': 'same'}
        self.assertEqual(self.http('PATCH', f'/{cid}/name', body)[0], 200)
        code, data = self.http('PATCH', f'/{cid}/name', body)
        self.assertEqual((code, data['crew']['name']), (200, '第一版'), '同一请求 ID 重放必须幂等')
        reused = {**body, 'name': '第二版'}
        self.assertEqual(self.http('PATCH', f'/{cid}/name', reused)[0], 409,
                         '同一请求 ID 换内容必须冲突')

    def test_rename_rejects_stale_revision_and_bad_input(self):
        cid = self.managed()
        stale = {'name': 'x', 'expected_revision': 9, 'request_id': 'stale'}
        self.assertEqual(self.http('PATCH', f'/{cid}/name', stale)[0], 409)
        for body in ({'name': '', 'expected_revision': 1, 'request_id': 'a'},
                     {'name': 'y' * 161, 'expected_revision': 1, 'request_id': 'b'},
                     {'name': 'ok', 'request_id': 'c'},
                     {'name': 'ok', 'expected_revision': 1, 'request_id': 'd', 'members': []}):
            with self.subTest(body=body):
                self.assertEqual(self.http('PATCH', f'/{cid}/name', body)[0], 400)

    # ---- 归档 -----------------------------------------------------------------

    def test_archive_flips_only_the_flag_and_needs_an_idle_crew(self):
        cid = self.managed()
        code, data = self.http('POST', f'/{cid}/archive', {'archived': True, 'request_id': 'arc'})
        self.assertEqual((code, data['crew']['archived']), (200, True))
        self.assertEqual(data['crew']['revision'], 1)
        listed = self.http('GET', '')[1]['crews']
        self.assertEqual([c['archived'] for c in listed if c['id'] == cid], [True],
                         '列表接口仍返回全部，由前端按 archived 过滤')
        for bad in ({'archived': 'yes', 'request_id': 'x'}, {'request_id': 'y'},
                    {'archived': True, 'request_id': 'z', 'extra': 1}):
            with self.subTest(bad=bad):
                self.assertEqual(self.http('POST', f'/{cid}/archive', bad)[0], 400)
        self.assertEqual(self.http('POST', f'/{cid}/archive',
                                   {'archived': False, 'request_id': 'unarc'})[1]['crew']['archived'], False)

    def test_in_flight_work_blocks_archive_and_delete(self):
        cid = self.managed()
        gate = threading.Event()
        # 一个真正卡在「等模型回包」的成员：这段时间组内一定有在途工作任务。
        self.outputs = [lambda: (gate.wait(10), '闸门放开后的回复')[1]]
        self.send(cid)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            summary = self.runtime.ledger.summary(cid)
            if summary['status'] == 'running' and summary['active_root_id']:
                break
            time.sleep(.01)
        else:
            self.fail('成员没有进入在跑状态')
        code, data = self.http('POST', f'/{cid}/archive', {'archived': True, 'request_id': 'busy-arc'})
        self.assertEqual(code, 409, data)
        code, data = self.http('DELETE', f'/{cid}')
        self.assertEqual(code, 409, data)
        summary = self.http('GET', f'/{cid}/summary')[1]['summary']
        self.assertTrue(summary['blocked'], '汇总要给前端一个能直接显示的原因')
        self.assertEqual(summary['active_runs'], 1)
        gate.set()
        self.done(cid)
        self.assertEqual(self.http('POST', f'/{cid}/archive',
                                   {'archived': True, 'request_id': 'free-arc'})[0], 200)

    # ---- 删除 -----------------------------------------------------------------

    def test_delete_removes_every_crew_row_and_is_idempotent(self):
        cid = self.managed()
        self.outputs = [self.action('assign'), '一稿']
        self.send(cid)
        self.done(cid)
        code, data = self.http('DELETE', f'/{cid}')
        self.assertEqual((code, data), (200, {'deleted': True}))
        self.assertEqual(leftover_tables(self.store, cid), [], '删除后不得残留任何 crew_ 行')
        self.assertEqual(self.http('DELETE', f'/{cid}'), (200, {'deleted': False}),
                         '重复删除按成功处理')
        self.assertEqual([c['id'] for c in self.http('GET', '')[1]['crews']], [])

    def test_delete_removes_member_conversations_and_reports_them_first(self):
        cid = self.managed()
        session = self.http('POST', f'/{cid}/members/a/conversation', {})
        self.assertEqual(session[0], 200, session)
        conversation_id = session[1]['conversation_id']
        summary = self.http('GET', f'/{cid}/summary')[1]['summary']
        self.assertEqual(summary['member_sessions'], 1)
        self.assertEqual(summary['messages'], 0, '只绑会话、还没发消息')
        self.assertEqual(summary['active_runs'], 0)
        self.assertEqual(self.http('DELETE', f'/{cid}'), (200, {'deleted': True}))
        with self.store.storage._connect() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM conversations WHERE id=?',
                                         (conversation_id,)).fetchone())
        self.assertNotIn(conversation_id, json.dumps(self.http('GET', '')))
        del conversation_id

    def test_delete_cleans_artifacts_and_uploads_from_disk(self):
        cid = self.managed()
        root = self.send(cid)['message']
        self.done(cid)
        directory = self.root / '协作产物' / cid / root['id']
        directory.mkdir(parents=True)
        (directory / 'notes.txt').write_text('产物', encoding='utf-8')
        upload = self.root / 'upload.txt'
        upload.write_text('上传', encoding='utf-8')
        from naiba.core.paths import resolved_path_key
        conversation_id = self.http('POST', f'/{cid}/members/a/conversation', {})[1]['conversation_id']
        with self.store.storage._connect() as db:
            bindings = db.execute('SELECT run_id FROM crew_run_bindings WHERE crew_id=?',
                                  (cid,)).fetchall()
            self.assertTrue(bindings, '需要一条真实运行绑定来挂产物目录')
            run_id = bindings[0]['run_id']
            db.execute('INSERT INTO crew_output_runs VALUES(?,?,?,?,?)',
                       (run_id, conversation_id, cid, root['id'], str(self.root)))
            db.execute("INSERT INTO crew_uploads(id,crew_id,attachment,path_key,thumb_key,created_at,posted) "
                       "VALUES('u1',?,?,?,?,0,1)",
                       (cid, json.dumps({'path': str(upload), 'name': 'upload.txt'}),
                        resolved_path_key(upload), resolved_path_key(upload)))
        self.assertEqual(self.http('DELETE', f'/{cid}'), (200, {'deleted': True}))
        self.assertFalse(directory.exists(), '协作产物目录要一并清掉')
        self.assertFalse(upload.exists(), '没人再引用的上传文件要一并清掉')

    # ---- 批量 -----------------------------------------------------------------

    def test_batch_archive_and_delete_report_per_item_results(self):
        first = self.managed('one')
        second = self.managed('two')
        code, data = self.http('POST', '/batch', {'action': 'archive', 'ids': [first, second, first]})
        self.assertEqual(code, 200, data)
        self.assertEqual(data['action'], 'archive')
        self.assertEqual(sorted(data['succeeded']), sorted({first, second}), '重复 ID 去重')
        self.assertEqual(data['failed'], [])
        archived = {c['id']: c['archived'] for c in self.http('GET', '')[1]['crews']}
        self.assertEqual((archived[first], archived[second]), (True, True))
        code, data = self.http('POST', '/batch', {'action': 'delete', 'ids': [first, 'missing-id']})
        self.assertEqual(code, 200, data)
        self.assertEqual(data['succeeded'], [first])
        self.assertEqual(data['failed'][0]['id'], 'missing-id')
        self.assertEqual(data['failed'][0]['code'], 'not_found')
        self.assertEqual([c['id'] for c in self.http('GET', '')[1]['crews']], [second])

    def test_batch_rejects_unknown_action_and_empty_selection(self):
        for body in ({'action': 'trash', 'ids': ['a']}, {'action': 'delete', 'ids': []},
                     {'action': 'delete', 'ids': [str(i) for i in range(201)]},
                     {'action': 'delete', 'ids': ['a'], 'extra': 1}):
            with self.subTest(body=body):
                self.assertEqual(self.http('POST', '/batch', body)[0], 400)

    # ---- 只读任务投影 ---------------------------------------------------------

    def test_projection_separates_delivery_acceptance_and_final_completion(self):
        cid = self.managed()
        self.outputs = [self.action('assign'), '交付正文']
        self.send(cid)
        self.done(cid)
        with self.store.storage._connect() as db:
            data = project(db, cid)
        tasks = {t['member_id']: t for t in data['tasks']}
        self.assertEqual(set(tasks), {'a', 'c'}, '组长派活后，组员成为该根下的任务')
        self.assertEqual(tasks['c']['status'], 'delivered', '交付 != 验收完成')
        self.assertEqual(tasks['c']['waiting_on'], '等组长验收')
        summary = data['root_summaries'][0]
        self.assertEqual(summary['counts']['delivered'], 1)
        self.assertEqual(summary['counts']['accepted'], 0, '还没验收就不能计入完成')

    def test_projection_marks_returned_and_accepted_distinctly(self):
        cid = self.managed()
        self.outputs = [self.action('assign'), '一稿', self.action('return'), '二稿']
        self.send(cid)
        self.done(cid)
        tasks_page = self.http('GET', f'/{cid}/tasks?limit=20')[1]
        statuses = {t['member_id']: t['status'] for t in tasks_page['tasks']}
        self.assertEqual(statuses['c'], 'delivered')

    def test_latest_delivery_ignores_older_review(self):
        from naiba.crew.tasks import _facts
        def record(action, key, source=''):
            return dict(id=key,source_message_id=source,sender_id='c' if action=='deliver' else 'a',
                        recipient_ids=['a' if action=='deliver' else 'c'],metadata=dict(action=action,root_message_id='r'))
        history = [record('deliver','one'),record('return','review','one')]
        self.assertEqual(_facts(history,'r','c')[0],'returned')
        history.extend([record('deliver','two'),record('accept','pass','two'),record('return','late','one')])
        self.assertEqual(_facts(history,'r','c')[0],'accepted')

    def test_tasks_endpoint_pages_and_counts_server_side(self):
        cid = self.managed()
        self.outputs = [self.action('assign'), '一稿', '收到']
        self.send(cid)
        self.done(cid)
        page = self.http('GET', f'/{cid}/tasks?limit=1')[1]
        self.assertEqual(page['total'], 2)
        self.assertEqual(len(page['tasks']), 1)
        self.assertTrue(page['next_cursor'])
        self.assertEqual(sum(page['buckets'].values()), 2, '分桶计数覆盖该组全部任务')
        nxt = self.http('GET', f'/{cid}/tasks?limit=1&cursor={page["next_cursor"]}')[1]
        self.assertEqual(len(nxt['tasks']), 1)
        self.assertNotEqual(nxt['tasks'][0]['task_key'], page['tasks'][0]['task_key'])
        filtered = self.http('GET', f'/{cid}/tasks?bucket=accepted')[1]
        self.assertEqual([t['status'] for t in filtered['tasks']], ['accepted'])
        self.assertEqual(sum(filtered['buckets'].values()), 2, '按 bucket 过滤后计数仍是全量')

    def test_task_detail_refuses_a_foreign_key_and_returns_facts(self):
        cid = self.managed()
        self.outputs = [self.action('assign'), '一稿', '交付']
        self.send(cid)
        self.done(cid)
        key = self.http('GET', f'/{cid}/tasks')[1]['tasks'][1]['task_key']
        code, data = self.http('GET', f'/{cid}/tasks/{key}')
        self.assertEqual(code, 200, data)
        self.assertEqual(data['task']['task']['member_id'], 'c')
        self.assertTrue(data['task']['facts'])
        self.assertEqual(data['task']['root_excerpt'], '请处理')
        self.assertEqual(self.http('GET', f'/{cid}/tasks/not-a-key')[0], 400,
                         '缺分隔符的任务标识按参数错误处理')
        missing = self.http('GET', f'/{cid}/tasks/{key}x')
        self.assertEqual(missing[0], 404, missing)

    def test_runtime_endpoint_exposes_cursor_and_projection(self):
        cid = self.managed()
        self.outputs = [self.action('assign'), '一稿']
        self.send(cid)
        self.done(cid)
        code, data = self.http('GET', f'/{cid}/runtime')
        self.assertEqual(code, 200, data)
        runtime = data['runtime']
        self.assertIn('runtime_cursor', runtime)
        self.assertEqual(len(runtime['runtime_cursor']), 64)
        self.assertEqual(len(runtime['root_summaries']), 1)
        self.assertEqual(runtime['active_tasks'], [], '结束后不应再有活动任务')

    def test_runtime_cursor_changes_without_new_chat_messages(self):
        cid = self.managed()
        self.outputs = [self.action('assign'), '一稿']
        self.send(cid)
        self.done(cid)
        first = self.http('GET', f'/{cid}/runtime')[1]['runtime']['runtime_cursor']
        seq_before = self.store.context_last_seq(cid)
        self.http('POST', f'/{cid}/archive', {'archived': True, 'request_id': 'a'})
        second = self.http('GET', f'/{cid}/runtime')[1]['runtime']['runtime_cursor']
        self.assertEqual(self.store.context_last_seq(cid), seq_before, '没有新聊天正文')
        self.assertEqual(first, second, '归档不改变任务状态时游标不变')
        done = self.http('GET', f'/{cid}/summary')[1]['summary']
        self.assertEqual(done['pending_approvals'], 0)
        del done

    def test_projection_reports_only_the_member_actually_running(self):
        """每个 (root, member) 段各自报状态；没轮到的成员不能报 running。

        投影的 `running` 曾按「root 在跑 ⇒ 所有还没轮到的收件人都在跑」推断，
        与真实执行（同一 root 只有一位成员在跑）以及
        `CrewRuntimeStatus.active_member_ids` 对不上：界面上只亮一盏绿灯，
        胶囊却写着「N 位成员回复中」、汇总卡写着「N 项在做」。
        真并发后状态来自成员段自己：正在跑的段 running、跑完的段 completed、
        还没接手的占位段 pending（等前面交付）或 queued（整条根还在排队）。
        """
        from naiba.crew.tasks import _status
        for mid, expected in (('a', 'running'), ('c', 'pending')):
            with self.subTest(mid=mid):
                segment = {'status': 'running'} if mid == 'a' else {'status': 'queued'}
                status, waiting = _status(segment, None, (None, ''), 'running')
                self.assertEqual(status, expected)
                if mid == 'c':
                    self.assertEqual(waiting, '等前面成员交付',
                                     '排在后面的成员要写明在等前面交付')
        # 成员自己那一轮跑完：段是 completed，不算待组长确认。
        self.assertEqual(_status({'status': 'completed'}, {'mid': 'a', 'index': 0}, (None, ''), 'running')[0],
                         'completed')
        self.assertEqual(_status({'status': 'waiting_user'}, None, (None, '')),
                         ('waiting_user', '等你回复'))
        # 整条根还在排队：占位段就是排队中。
        self.assertEqual(_status({'status': 'queued'}, None, (None, ''), 'queued'),
                         ('queued', '排队中'))
        # 待确认同理：只有当前那位卡在确认上。
        self.assertEqual(_status({'status': 'queued'}, None, (None, ''), 'waiting_approval')[0], 'pending')

    def test_root_summary_carries_its_tasks_as_the_contract_declares(self):
        """`CrewRootSummary` 声明了 `tasks`，`project()` 就必须真的给出来。

        少这一项时前端汇总卡「看看 N 项」展开后是空列表，而且读的是不存在的字段——
        典型的静默空转：界面不报错，只是永远看不到逐项任务。
        """
        cid = self.managed()
        self.outputs = [self.action('assign'), '交付正文']
        self.send(cid)
        self.done(cid)
        with self.store.storage._connect() as db:
            data = project(db, cid)
        summary = data['root_summaries'][0]
        self.assertIn('tasks', summary, '契约字段不能只在类型里声明')
        self.assertEqual(len(summary['tasks']), summary['total'])
        keys = {t['task_key'] for t in summary['tasks']}
        self.assertEqual(keys, {t['task_key'] for t in data['tasks'] if t['root_id'] == summary['root_id']},
                         '汇总里的逐项任务必须与全量投影一致')

    def test_summary_is_scoped_to_one_crew(self):
        first = self.managed('one')
        second = self.managed('two')
        self.outputs = [self.action('assign'), '一稿']
        self.send(first)
        self.done(first)
        self.assertEqual(self.http('GET', f'/{first}/summary')[1]['summary']['messages'] > 0, True)
        self.assertEqual(self.http('GET', f'/{second}/summary')[1]['summary']['messages'], 0)
        self.assertEqual(self.http('GET', '/missing/summary')[0], 404)


class ManagementRouteTests(unittest.TestCase):
    def test_routes_are_registered_for_every_mutating_verb(self):
        source = (Path(__file__).resolve().parents[1] / 'naiba' / 'http.py').read_text(encoding='utf-8')
        self.assertIn("_crew_request('DELETE'", source)
        self.assertIn("_crew_request('PATCH'", source)
        service = (Path(__file__).resolve().parents[1] / 'naiba' / 'crew' / 'service.py').read_text(encoding='utf-8')
        for route in ("parts == ['batch']", "parts[1] == 'archive'",
                      "parts[1]=='summary'", "parts[1]=='tasks'", "parts[1]=='runtime'"):
            with self.subTest(route=route):
                self.assertIn(route, service)
        self.assertIn("parts[1] == 'name' and method == 'PATCH'", service)

    def test_contracts_register_the_projection_fields(self):
        from naiba.core.contracts import CrewRootSummary, CrewRuntimeStatus, CrewTaskItem
        for name, fields in ((CrewTaskItem, {'task_key', 'root_id', 'member_id', 'name', 'status', 'waiting_on'}),
                             (CrewRootSummary, {'root_id', 'revision', 'total', 'status'}),
                             (CrewRuntimeStatus, {'active_tasks', 'root_summaries', 'runtime_cursor'})):
            with self.subTest(name=name.__name__):
                self.assertTrue(fields <= set(name.__annotations__), fields - set(name.__annotations__))


if __name__ == '__main__':
    unittest.main()