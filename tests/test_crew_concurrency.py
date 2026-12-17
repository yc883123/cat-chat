"""真并发：不同根可以由不同成员同时推进，同一 root 与同一成员的互斥不变。

三条既有互斥（成员插队队列、成员普通会话的 Run 互斥、单个 root 的阶段机位）在并发下
必须原样成立；本模块只用确定性的假模型，不联网。
"""
import json
import threading
import time
import unittest
from unittest.mock import patch

from naiba.crew.service import CrewService
from naiba.storage import store as storage_module
from tests import test_crew_p1 as fixtures


def _crew_harness(test, runtime=True):
    """与 tests/test_crew_runtime.py 相同的隔离夹具：真 HTTP + 真 SQLite，假模型。"""
    fixtures.CrewP1Tests.setUp(test)
    test.calls = []
    for mid, agent in test.agents.items():
        agent['system_prompt'] = 'identity-' + mid
    if runtime:
        test.app.crews = CrewService(test.app, enable_runtime=True)
        test.runtime = test.app.crews.runtime
        test.addCleanup(test.runtime.shutdown)


class ConcurrencyTests(unittest.TestCase):
    serve = fixtures.CrewP1Tests.serve
    http = fixtures.CrewP1Tests.http
    create = fixtures.CrewP1Tests.create

    def setUp(self):
        _crew_harness(self)

    def member_of(self, messages):
        head = str(messages[0]['content'])
        for mid in ('a', 'b', 'c'):
            if 'identity-' + mid in head:
                return mid
        raise AssertionError('无法识别调用成员')

    def run_until_idle(self, cid, deadline=10):
        limit = time.monotonic() + deadline
        while time.monotonic() < limit:
            summary = self.runtime.ledger.summary(cid)
            if summary['status'] not in ('queued', 'running'):
                return summary
            time.sleep(.02)
        self.fail('并发任务没有在期限内收尾')

    def send(self, cid, root, recipients, content='任务'):
        return self.app.crews.post_message(cid, {'request_id':root, 'content':content,
                                                 'recipient_ids':recipients})['message']['id']

    def test_two_idle_members_run_two_roots_at_the_same_time(self):
        """两条根分别发给两位组长：两次模型调用必须真的同时在飞。"""
        cid = self.create()
        entered = threading.Barrier(2, timeout=5)
        state = {'active': 0, 'peak': 0}
        lock = threading.Lock()

        def complete(profile, messages, options):
            self.assertTrue(options['before_request_send']())
            with lock:
                state['active'] += 1
                state['peak'] = max(state['peak'], state['active'])
            try:
                entered.wait()
            finally:
                with lock:
                    state['active'] -= 1
            self.app.models.last_usage = {'input_tokens': 1, 'output_tokens': 1}
            return '并发回复'

        self.app.models.complete = complete
        first = self.send(cid, 'root-a', ['a'], '甲任务')
        second = self.send(cid, 'root-b', ['b'], '乙任务')
        summary = self.run_until_idle(cid)
        self.assertEqual(summary['status'], 'idle')
        self.assertEqual(state['peak'], 2, '两位空闲成员应当同时在跑各自的根')
        # 数据层：两条根各自一行段，状态独立。
        with self.app.storage._connect() as db:
            rows = {(r[0], r[1]): r[2] for r in db.execute(
                'SELECT source_id,member_id,status FROM crew_dispatches WHERE crew_id=?', (cid,))}
        self.assertEqual(rows[(first, 'a')], 'completed')
        self.assertEqual(rows[(second, 'b')], 'completed')

    def test_one_member_never_runs_two_roots_at_once(self):
        """两条根都发给同一位成员：任何时刻只有一轮在跑，两条根先后收尾。"""
        cid = self.create()
        state = {'active': 0, 'peak': 0, 'calls': 0}
        lock = threading.Lock()

        def complete(profile, messages, options):
            self.member_of(messages)
            self.assertTrue(options['before_request_send']())
            with lock:
                state['active'] += 1
                state['calls'] += 1
                state['peak'] = max(state['peak'], state['active'])
            time.sleep(.05)
            with lock:
                state['active'] -= 1
            self.app.models.last_usage = {'input_tokens': 1, 'output_tokens': 1}
            return '顺序回复'

        self.app.models.complete = complete
        self.send(cid, 'root-a', ['a'], '甲任务')
        self.send(cid, 'root-b', ['a'], '乙任务')
        summary = self.run_until_idle(cid)
        self.assertEqual(summary['status'], 'idle')
        self.assertEqual(state['calls'], 2)
        self.assertEqual(state['peak'], 1, '同一成员任意时刻只能有一轮在跑')

    def test_stop_cancels_unreviewed_items(self):
        from naiba.crew import tasks
        cid = self.create()
        storage = self.app.storage
        with storage._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            from naiba.storage.crews_runtime import in_transaction
            store = in_transaction(db)
            source = store.append_message(cid, request_id='batch-source', kind='user', sender_id='user',
                                          recipient_ids=['a'], content='batch', revision=1, transaction_started=True)

            def assign(item, previous, status):
                work = dict(mode='first_review', batch='drafts', item=item, version=2 if previous else 1, predecessor=previous)
                msg = store.append_message(cid, request_id=f'draft-{item}-{previous}', kind='handoff',
                        sender_id='a', recipient_ids=['c'], content='draft', revision=1,
                        source_message_id=source['id'], metadata={'action': 'assign', 'work': work},
                        transaction_started=True)
                db.execute('INSERT INTO crew_dispatches(source_id,member_id,crew_id,status) VALUES(?,?,?,?)',
                           (msg['id'], 'c', cid, status))
                return msg['id']

            first = assign(1, '', 'completed')
            later = [assign(n, '', 'waiting_user') for n in (2, 3)]
            ordinary = assign(4, '', 'waiting_user')
            for root in [*later, ordinary]:
                db.execute('INSERT INTO crew_checkpoints(root_id,member_id,position) VALUES(?,?,?)',
                           (root, 'c', json.dumps({'gate': 'first'} if root in later else {})))
        self.assertTrue(self.runtime.ledger.summary(cid)['can_stop'])
        status, result = self.http('POST', f'/{cid}/stop', {'request_id': 'stop-drafts'})
        self.assertEqual(status, 200, result)
        status, result = self.http('POST', f'/{cid}/resume', {'request_id': 'resume-drafts'})
        self.assertEqual(status, 200, result)
        with storage._connect() as db:
            states = dict(db.execute('SELECT source_id,status FROM crew_dispatches WHERE crew_id=?', (cid,)))
            self.assertEqual(states[first], 'completed')
            self.assertEqual(states[ordinary], 'waiting_user')
            for root in later:
                position = db.execute('SELECT position FROM crew_checkpoints WHERE root_id=?', (root,)).fetchone()[0]
                self.assertTrue(json.loads(position)['stopped'])
            self.assertEqual([states[root] for root in later], ['interrupted', 'interrupted'])
            self.assertEqual(db.execute('SELECT content FROM crew_messages WHERE id=?', (first,)).fetchone()[0], 'draft')
        self.assertFalse(self.runtime.ledger.runnable_tasks(cid))

    def test_revised_item_history(self):
        from naiba.crew import tasks
        cid = self.create()
        storage = self.app.storage
        with storage._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            from naiba.storage.crews_runtime import in_transaction
            store = in_transaction(db)
            source = store.append_message(cid, request_id='batch-source', kind='user', sender_id='user',
                                          recipient_ids=['a'], content='batch', revision=1, transaction_started=True)

            def assign(item, previous, status):
                work = dict(batch='drafts', item=item, version=2 if previous else 1, predecessor=previous)
                msg = store.append_message(cid, request_id=f'draft-{item}-{previous}', kind='handoff',
                        sender_id='a', recipient_ids=['c'], content='draft', revision=1,
                        source_message_id=source['id'], metadata={'action': 'assign', 'work': work},
                        transaction_started=True)
                db.execute('INSERT INTO crew_dispatches(source_id,member_id,crew_id,status) VALUES(?,?,?,?)',
                           (msg['id'], 'c', cid, status))
                return msg['id']

            old = assign(1, '', 'failed')
            second = assign(2, '', 'completed')
            latest = assign(1, old, 'completed')
            data = tasks.project(db, cid)
            self.assertCountEqual([r['root_id'] for r in data['root_summaries']], [second, latest])
            history = [t for t in data['tasks'] if t['root_id'] == old]
            self.assertEqual(len(history), 1)
            self.assertTrue(history[0]['superseded'])
        current = tasks.page(storage, cid)
        self.assertEqual(current['total'], 2)
        self.assertEqual(current['buckets']['completed'], 2)
        self.assertEqual(current['buckets']['failed'], 0)
        self.assertCountEqual([t['root_id'] for t in current['tasks']], [second, latest])
        self.assertEqual(tasks.page(storage, cid, root_id=old)['tasks'], history)

    def test_resume_original_queued_work(self):
        cid = self.create()
        calls = []

        def complete(profile, messages, options):
            self.assertTrue(options['before_request_send']())
            calls.append(self.member_of(messages))
            self.app.models.last_usage = {'input_tokens': 1, 'output_tokens': 1}
            return 'done'

        self.app.models.complete = complete
        self.runtime.set_paused(cid, True, 'legacy-pause')
        root = self.send(cid, 'original', ['a'])
        self.assertTrue(self.runtime.ledger.summary(cid)['paused'])
        self.assertEqual(calls, [])
        status, result = self.http('POST', f'/{cid}/resume', {'request_id': 'resume-old'})
        self.assertEqual(status, 200, result)
        self.assertFalse(result['runtime']['paused'])
        self.assertEqual(self.run_until_idle(cid)['status'], 'idle')
        self.assertEqual(calls, ['a'])
        with self.app.storage._connect() as db:
            rows = db.execute('SELECT source_id,status FROM crew_dispatches WHERE crew_id=?', (cid,))
            self.assertEqual([tuple(row) for row in rows], [(root, 'completed')])

    def test_decision_execution_order(self):
        from naiba.crew.decisions import CREW_DECISION
        from naiba.crew import decisions
        original_process = decisions.process
        finished = threading.Event()

        def process(*args):
            try:
                original_process(*args)
            finally:
                finished.set()

        calls = []

        def complete(profile, messages, options):
            mid = self.member_of(messages)
            if options.get(CREW_DECISION):
                return json.dumps(dict(action='new' if mid in expected else 'progress', reply='ok'))
            self.assertTrue(options['before_request_send']())
            calls.append(mid)
            self.app.models.last_usage = {'input_tokens': 1, 'output_tokens': 1}
            return 'done'

        self.app.models.complete = complete
        for order in (['a', 'c'], ['c', 'a']):
            for mask in range(4):
                expected = [mid for i, mid in enumerate(order) if mask & (1 << i)]
                key = f'case-{order[0]}-{mask}'
                with self.subTest(order=order, expected=expected):
                    status, result = self.http('POST', '', dict(self.body, request_id=key, name=key))
                    self.assertEqual(status, 200, result)
                    cid = result['crew']['id']
                    finished.clear()
                    calls.clear()
                    with patch.object(self.app, 'runs', object(), create=True), patch.object(self.runtime, 'kick'):
                        self.send(cid, key + '-seed', ['b'])
                        with patch.object(decisions, 'process', process):
                            root = self.send(cid, key, order)
                            self.assertTrue(finished.wait(15), key)
                        with self.app.storage._connect() as db:
                            row = db.execute('SELECT status FROM crew_decisions WHERE message_id=?', (root,)).fetchone()
                        self.assertTrue(row and row[0] == 'released')
                    self.assertEqual(self.runtime.store.get_message(cid, root)['recipient_ids'], order)
                    lane = self.runtime.lane(cid)
                    with lane.lock:
                        self.runtime.kick(cid, lane)
                    self.assertEqual(self.run_until_idle(cid)['status'], 'idle')
                    self.assertEqual(calls.count('b'), 1)
                    self.assertEqual([mid for mid in calls if mid != 'b'], expected)

    def test_pause_queued_recipients(self):
        from naiba.crew.decisions import CREW_DECISION
        cid = self.create()
        calls = []

        def complete(profile, messages, options):
            if options.get(CREW_DECISION):
                return json.dumps(dict(action=messages[-1]['content'], target='group', reply='ok'))
            self.assertTrue(options['before_request_send']())
            calls.append(self.member_of(messages))
            self.app.models.last_usage = {'input_tokens': 1, 'output_tokens': 1}
            return 'done'

        def decide(action, expected):
            self.send(cid, action, ['a'], action)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                with self.app.storage._connect() as db:
                    row = db.execute('SELECT status FROM crew_decisions WHERE crew_id=? AND request_id=?',
                                     (cid, action)).fetchone()
                if row and row[0] != 'pending':
                    self.assertEqual(row[0], expected)
                    return
                time.sleep(.02)
            self.fail('decision timed out: ' + action)

        self.app.models.complete = complete
        # Enable decision routing during admission; use the fixture's model executor after release.
        with patch.object(self.app, 'runs', object(), create=True), patch.object(self.runtime, 'kick'):
            root = self.send(cid, 'queued-pair', ['a', 'c'])
            decide('pause', 'paused')
        with self.app.storage._connect() as db:
            holds = db.execute('SELECT member_id,run_id FROM crew_decision_holds WHERE crew_id=? AND root_id=?',
                               (cid, root)).fetchall()
        self.assertCountEqual([m for m, _ in holds], ['a', 'c'])
        self.assertEqual(len({r for _, r in holds}), 2)
        self.assertFalse(self.runtime.ledger.runnable_tasks(cid))
        self.assertEqual(calls, [])
        with patch.object(self.app, 'runs', object(), create=True), patch.object(self.runtime, 'kick'):
            decide('resume', 'released')
        lane = self.runtime.lane(cid)
        with lane.lock:
            self.runtime.kick(cid, lane)
        self.assertEqual(self.run_until_idle(cid)['status'], 'idle')
        self.assertEqual(calls, ['a', 'c'])

    def test_one_root_still_walks_its_recipients_in_order(self):
        """同一 root 的收件人仍按顺序：a 跑完 b 才接手，两轮不重叠。"""
        cid = self.create()
        events, lock = [], threading.Lock()

        def complete(profile, messages, options):
            mid = self.member_of(messages)
            self.assertTrue(options['before_request_send']())
            with lock:
                events.append((mid, 'start'))
            time.sleep(.03)
            with lock:
                events.append((mid, 'end'))
            self.app.models.last_usage = {'input_tokens': 1, 'output_tokens': 1}
            return mid + ' 的回复'

        self.app.models.complete = complete
        # 只有 a 是组长；c 报给 a，所以 [a, c] 是一条根里真正的顺序链。
        self.send(cid, 'root-order', ['a', 'c'], '按顺序处理')
        summary = self.run_until_idle(cid)
        self.assertEqual(summary['status'], 'idle')
        self.assertEqual(events, [('a', 'start'), ('a', 'end'), ('c', 'start'), ('c', 'end')])
        # 同一 root 的两条段各自保留自己的终态，不再是「一行被反复覆盖」。
        with self.app.storage._connect() as db:
            statuses = {r[0]: r[1] for r in db.execute(
                'SELECT member_id,status FROM crew_dispatches WHERE crew_id=?', (cid,))}
        self.assertEqual(statuses, {'a': 'completed', 'c': 'completed'})

    def test_poll_heals_a_missing_worker(self):
        """漏唤醒兜底：登记表被清空时，下一次轮询必须把剩下没做完的活接上。

        worker 的「判定可以退出」与「注销自己」如果不在同一个临界区，就会出现这段窗口：
        kick 看到线程还在就跳过，随后线程退出，谁也不再唤醒它——慢调度上会永久卡住。
        """
        cid = self.create()
        gate, entered = threading.Event(), threading.Event()

        def complete(profile, messages, options):
            entered.set()
            gate.wait(5)
            self.app.models.last_usage = {'input_tokens': 1, 'output_tokens': 1}
            return '回复'

        self.app.models.complete = complete
        self.send(cid, 'root-a', ['a'], '甲任务')
        self.assertTrue(entered.wait(8))
        lane = self.runtime.lane(cid)
        with lane.lock:
            lane.workers.clear()
        gate.set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            page = self.runtime.page(cid, 0, 50)
            if page['runtime']['status'] not in ('queued', 'running'):
                return
            time.sleep(.02)
        self.fail('轮询没有把漏掉的 worker 接上')

    def test_pause_stops_every_concurrent_worker(self):
        """并发时暂停要把每位在跑的成员都收住，不能只停一个。"""
        cid = self.create()
        inside = {'count': 0}
        both_in = threading.Event()
        release = threading.Event()
        lock = threading.Lock()

        def complete(profile, messages, options):
            if not options['before_request_send']():
                raise RuntimeError('transport refused')
            with lock:
                inside['count'] += 1
                if inside['count'] >= 2:
                    both_in.set()
            release.wait(8)
            self.app.models.last_usage = {'input_tokens': 1, 'output_tokens': 1}
            return '回复'

        self.app.models.complete = complete
        self.send(cid, 'root-a', ['a'], '甲任务')
        self.send(cid, 'root-b', ['b'], '乙任务')
        self.assertTrue(both_in.wait(8), '两位成员应当同时在跑')
        self.assertEqual(set(self.runtime.ledger.summary(cid)['active_member_ids']), {'a', 'b'})
        self.app.crews.runtime.set_paused(cid, True, 'pause-all')
        release.set()
        lane = self.runtime.lane(cid)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            with lane.lock:
                if not lane.workers:
                    break
            time.sleep(.02)
        with lane.lock:
            self.assertEqual(lane.workers, {}, '暂停后不应还挂着 worker')
        summary = self.runtime.ledger.summary(cid)
        self.assertTrue(summary['paused'])
        self.assertEqual(summary['status'], 'paused')

    def test_a_placeholder_slot_never_blocks_a_different_runnable_task(self):
        """成员在一条还没轮到它的群发任务里占位排队，同时另一条任务直接指派给它、
        此刻就能跑——占位不能把这个成员的坑占住，否则新任务会被误判成"忙"而永久排队。

        复现的真实 bug：runnable_tasks() 曾对占位段也执行 claimed.add(mid)，导致同一个
        成员在本轮扫描更靠后的、真正可跑的另一条根任务段被这个占位误伤，永不被选中。
        """
        cid = self.create()
        gate_a = threading.Event()
        done_c = threading.Event()
        calls = []
        lock = threading.Lock()

        def complete(profile, messages, options):
            mid = self.member_of(messages)
            self.assertTrue(options['before_request_send']())
            with lock:
                calls.append(mid)
            if mid == 'a':
                gate_a.wait(5)  # 让 a 一直占着，c 在 root-a 里只是占位，还没真正轮到
            else:
                done_c.set()
            self.app.models.last_usage = {'input_tokens': 1, 'output_tokens': 1}
            return mid + ' 的回复'

        self.app.models.complete = complete
        self.send(cid, 'root-a', ['a', 'c'], '甲任务')  # a 先起步，c 占位排队
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and 'a' not in calls:
            time.sleep(.02)
        self.assertIn('a', calls, 'a 应当立即起步')
        self.send(cid, 'root-b', ['c'], '乙任务')  # 直接指派给 c，此刻应当立即可跑
        self.assertTrue(done_c.wait(5), '占位记录把 c 的新任务坑位占住了，c 从未被调度')
        gate_a.set()
        summary = self.run_until_idle(cid)
        self.assertEqual(summary['status'], 'idle')


class MigrationTests(unittest.TestCase):
    """v45：旧单行调度记录展开成 (root, member) 段，顺序与进度原样保留。"""

    serve = fixtures.CrewP1Tests.serve
    http = fixtures.CrewP1Tests.http
    create = fixtures.CrewP1Tests.create

    def setUp(self):
        _crew_harness(self, runtime=False)
        self.path = self.root / 'before.db'

    def legacy_db(self):
        with patch.object(storage_module, 'CURRENT_SCHEMA_VERSION', 44):
            self.app.storage = storage_module.ChatStorage(self.path)
        self.app.crews = CrewService(self.app)
        self.store = self.app.crews.store
        return self.create()

    def test_upgrade_expands_one_row_into_ordered_member_segments(self):
        cid = self.legacy_db()
        # 旧形态的一条 root：收件人 [a,c]，位置停在 index=1 的 c 上（a 已跑完）。
        root = self.store.append_message(cid, request_id='legacy-root', kind='user', sender_id='user',
                                         recipient_ids=['a', 'c'], content='旧的三段任务')
        position = {'stage': 'model', 'index': 1, 'mid': 'c', 'source': root['id'], 'remaining': 9,
                    'returned': [], 'failed': False, 'waiting_user': False}
        with self.app.storage._connect() as db:
            db.execute("INSERT INTO crew_dispatches(source_id,crew_id,status,member_id) VALUES(?,?,'running','c')",
                       (root['id'], cid))
            db.execute('INSERT INTO crew_checkpoints(root_id,position,inflight) VALUES(?,?,?)',
                       (root['id'], json.dumps(position), 'call-in-flight'))
            before = db.execute('PRAGMA user_version').fetchone()[0]
        self.assertEqual(before, 44, '夹具必须真的停在旧版本上')

        self.app.storage = storage_module.ChatStorage(self.path)
        with self.app.storage._connect() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],
                             storage_module.CURRENT_SCHEMA_VERSION)
            rows = {(r[0], r[1]): (r[2], json.loads(r[3])) for r in db.execute(
                'SELECT d.source_id,d.member_id,d.status,COALESCE(k.position,\'{}\') FROM crew_dispatches d '
                'LEFT JOIN crew_checkpoints k ON k.root_id=d.source_id AND k.member_id=d.member_id '
                'WHERE d.crew_id=?', (cid,))}
            status = db.execute('SELECT status FROM crew_root_status WHERE root_id=?', (root['id'],)).fetchone()[0]
            inflight = db.execute('SELECT inflight FROM crew_checkpoints WHERE root_id=? AND member_id=?',
                                  (root['id'], 'c')).fetchone()[0]
        self.assertEqual(rows[(root['id'], 'a')][0], 'completed', '跑过的收件人保留完成')
        self.assertEqual(rows[(root['id'], 'c')][0], 'running', '在跑的那一步原样续上')
        self.assertEqual(rows[(root['id'], 'c')][1]['mid'], 'c')
        self.assertEqual(inflight, 'call-in-flight', '在途调用必须留着，重启后不能重发')
        self.assertEqual(status, 'running', '根级状态按段聚合')

    def test_upgrade_queues_members_that_never_started(self):
        cid = self.legacy_db()
        root = self.store.append_message(cid, request_id='legacy-queued', kind='user', sender_id='user',
                                         recipient_ids=['a', 'b'], content='还没开始的任务')
        with self.app.storage._connect() as db:
            db.execute("INSERT INTO crew_dispatches(source_id,crew_id,status,member_id) VALUES(?,?,'queued','')",
                       (root['id'], cid))
            db.execute("INSERT INTO crew_checkpoints(root_id,position) VALUES(?,'{}')", (root['id'],))
        self.app.storage = storage_module.ChatStorage(self.path)
        with self.app.storage._connect() as db:
            rows = {(r[0], r[1]): r[2] for r in db.execute(
                'SELECT source_id,member_id,status FROM crew_dispatches WHERE crew_id=?', (cid,))}
        self.assertEqual(rows[(root['id'], 'a')], 'queued')
        self.assertEqual(rows[(root['id'], 'b')], 'queued', '还没轮到的收件人也要有独立占位段')

    def test_upgrade_is_idempotent(self):
        cid = self.legacy_db()
        root = self.store.append_message(cid, request_id='legacy-twice', kind='user', sender_id='user',
                                         recipient_ids=['a', 'b'], content='重复开库')
        with self.app.storage._connect() as db:
            db.execute("INSERT INTO crew_dispatches(source_id,crew_id,status,member_id) VALUES(?,?,'completed','a')",
                       (root['id'], cid))
            db.execute("INSERT INTO crew_checkpoints(root_id,position) VALUES(?,'{}')", (root['id'],))
        self.app.storage = storage_module.ChatStorage(self.path)
        with self.app.storage._connect() as db:
            first = sorted(tuple(r) for r in db.execute(
                'SELECT source_id,member_id,status FROM crew_dispatches WHERE crew_id=?', (cid,)))
        self.app.storage = storage_module.ChatStorage(self.path)
        with self.app.storage._connect() as db:
            second = sorted(tuple(r) for r in db.execute(
                'SELECT source_id,member_id,status FROM crew_dispatches WHERE crew_id=?', (cid,)))
        self.assertEqual(first, second, '重复开库不能重复展开')
