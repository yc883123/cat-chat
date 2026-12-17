"""Private dispatch ledger. A transcript replay never creates work.

One crew task ("root") is a chain of *member segments*: each (root, member) pair
owns its own status and checkpoint, so two idle members can work on two different
roots at the same time. Within one root the baton still moves one member at a
time — only the segment that carries the position may run; every other segment
is a ``queued`` placeholder (未接手) or a finished one.
"""
import time
from contextlib import nullcontext
from types import SimpleNamespace
import json
import uuid

from naiba.crew.store import CrewConflict, CrewStore, digest, encoded

# 派生视图：一个 root 的聚合状态。所有原来按单行读 `crew_dispatches.status` 的地方
# 都改读它，避免「一个 root 多行」被当成多个任务。
ROOT_STATUS_VIEW = '''CREATE VIEW IF NOT EXISTS crew_root_status AS
    SELECT d.source_id AS root_id, MAX(d.crew_id) AS crew_id,
        CASE
            WHEN SUM(d.status='running')>0 THEN 'running'
            WHEN SUM(d.status='waiting_approval')>0 THEN 'waiting_approval'
            WHEN SUM(d.status='interrupted')>0 THEN 'interrupted'
            WHEN SUM(d.status='queued')>0 THEN 'queued'
            WHEN SUM(d.status='failed')>0 THEN 'failed'
            WHEN SUM(d.status='waiting_user')>0 THEN 'waiting_user'
            ELSE 'completed'
        END AS status,
        MIN(CASE WHEN d.status IN ('running','waiting_approval') THEN d.member_id END) AS active_member_id,
        MAX(CASE WHEN COALESCE(k.inflight,'')!='' THEN 1 ELSE 0 END) AS inflight
    FROM crew_dispatches d
    LEFT JOIN crew_checkpoints k ON k.root_id=d.source_id AND k.member_id=d.member_id
    GROUP BY d.source_id'''


def migrate_projection_versions(db):
    db.execute('CREATE TABLE IF NOT EXISTS crew_projection_versions (crew_id TEXT PRIMARY KEY, version INTEGER NOT NULL)')
    for table in ('crew_messages','crew_dispatches','crew_checkpoints','crew_pauses','crew_revisions','crew_decisions'):
        for op in ('INSERT','UPDATE','DELETE'):
            row = 'OLD' if op == 'DELETE' else 'NEW'
            owner = (f'(SELECT crew_id FROM crew_messages WHERE id={row}.root_id)' if table == 'crew_checkpoints'
                     else f'{row}.crew_id')
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS bump_{table}_{op} AFTER {op} ON {table}
                WHEN {owner} IS NOT NULL BEGIN
                INSERT INTO crew_projection_versions VALUES({owner},1)
                ON CONFLICT(crew_id) DO UPDATE SET version=version+1;
                END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS drop_projection_version AFTER DELETE ON crews BEGIN
        DELETE FROM crew_projection_versions WHERE crew_id=OLD.id; END""")


def migrate_presets(db):
    db.execute("""CREATE TABLE IF NOT EXISTS collaboration_presets (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, members TEXT NOT NULL, rules TEXT NOT NULL)""")


def migrate_decisions(db):
    db.execute("""CREATE TABLE IF NOT EXISTS crew_decisions (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, crew_id TEXT NOT NULL, request_id TEXT NOT NULL,
        fingerprint TEXT NOT NULL, message_id TEXT NOT NULL, body TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', answers TEXT NOT NULL DEFAULT '{}',
        UNIQUE(crew_id,request_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS crew_decision_holds (
        crew_id TEXT NOT NULL, decision_id INTEGER NOT NULL REFERENCES crew_decisions(seq) ON DELETE CASCADE,
        run_id TEXT NOT NULL, member_id TEXT NOT NULL, root_id TEXT NOT NULL,
        PRIMARY KEY(run_id,decision_id))""")


def migrate_runtime(db):
    db.execute('''CREATE TABLE IF NOT EXISTS crew_profile_bindings (
        crew_id TEXT NOT NULL, revision INTEGER NOT NULL, member_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
        PRIMARY KEY(crew_id,revision,member_id),
        FOREIGN KEY(crew_id,revision) REFERENCES crew_revisions(crew_id,revision))''')
    db.execute('''CREATE TABLE IF NOT EXISTS crew_dispatches (
        source_id TEXT PRIMARY KEY, crew_id TEXT NOT NULL, status TEXT NOT NULL, member_id TEXT NOT NULL DEFAULT '',
        FOREIGN KEY(crew_id,source_id) REFERENCES crew_messages(crew_id,id))''')
    db.execute('CREATE INDEX IF NOT EXISTS idx_crew_dispatches ON crew_dispatches(crew_id,status)')
    db.execute('''CREATE TABLE IF NOT EXISTS crew_model_calls (
        run_id TEXT PRIMARY KEY REFERENCES crew_run_bindings(run_id), root_id TEXT NOT NULL REFERENCES crew_dispatches(source_id),
        sent INTEGER NOT NULL DEFAULT 0, input_tokens INTEGER, output_tokens INTEGER)''')
    db.execute('CREATE INDEX IF NOT EXISTS idx_crew_model_calls ON crew_model_calls(root_id)')


def migrate_control(db):
    db.execute('''CREATE TABLE IF NOT EXISTS crew_pauses (
        crew_id TEXT PRIMARY KEY REFERENCES crews(id), paused INTEGER NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS crew_checkpoints (
        root_id TEXT PRIMARY KEY REFERENCES crew_dispatches(source_id),
        position TEXT NOT NULL DEFAULT '{}', inflight TEXT NOT NULL DEFAULT '')''')
    db.execute('''CREATE TABLE IF NOT EXISTS crew_inputs (
        message_id TEXT PRIMARY KEY REFERENCES crew_messages(id), root_id TEXT NOT NULL REFERENCES crew_dispatches(source_id),
        consumed_by TEXT NOT NULL DEFAULT '')''')
    db.execute('CREATE INDEX IF NOT EXISTS idx_crew_inputs ON crew_inputs(root_id,consumed_by)')
    db.execute('''CREATE TABLE IF NOT EXISTS crew_control_receipts (
        crew_id TEXT NOT NULL REFERENCES crews(id), request_id TEXT NOT NULL, paused INTEGER NOT NULL,
        PRIMARY KEY(crew_id,request_id))''')
    from naiba.storage.crew_approvals import migrate_approvals
    migrate_approvals(db)


def _primary_key(db, table):
    return [row[1] for row in db.execute(f'PRAGMA table_info({table})') if row[5]]


def _table_exists(db, table):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


def _segments(row):
    """Expand one legacy root row into ``(member_id, status, position, inflight)``.

    The order and meaning of the old single-row record are preserved exactly:
    members before ``position.index`` already had their turn, the member holding
    the baton keeps its live status/position, and members that never ran stay
    ``queued`` placeholders so the scheduler can reach them later in order.
    """
    try:
        recipients = json.loads(row['recipient_ids'] or '[]')
    except ValueError:
        recipients = []
    try:
        position = json.loads(row['position'] or '{}')
    except ValueError:
        position = {}
    if not isinstance(position, dict):
        position = {}
    status = row['status']
    index = position.get('index')
    index = index if type(index) is int and index >= 0 else 0
    active = str(row['member_id'] or position.get('mid') or '')
    if not active and index < len(recipients):
        active = str(recipients[index] or '')
    live = status in ('queued', 'running', 'waiting_approval')
    segments = {}
    for slot, member in enumerate(recipients):
        if not isinstance(member, str) or not member or member in segments:
            continue
        if member == active:
            segments[member] = (status, position, row['inflight'])
        elif slot < index:
            segments[member] = ('completed', {}, '')
        elif live:
            # 还没轮到的收件人：登记占位行，等前面的成员交付后才被激活。
            segments[member] = ('queued', {}, '')
    if active and active not in segments:
        segments[active] = (status, position, row['inflight'])
    return [(member, *state) for member, state in segments.items()]


def migrate_member_segments(db):
    """v45: root 单值主键 → (root, member) 段，并把旧数据按收件人展开。

    ``crew_dispatches``/``crew_checkpoints`` 改复合主键后，另外三张表对
    ``crew_dispatches(source_id)`` 的单列外键不再指向唯一键（SQLite 会报
    foreign key mismatch），因此它们一并重建、改为引用 ``crew_messages(id)``。
    重建会丢掉 v40 的触发器，末尾重新创建。
    """
    db.execute(ROOT_STATUS_VIEW)
    if not _table_exists(db, 'crew_dispatches') or 'member_id' in _primary_key(db, 'crew_dispatches'):
        return
    # 旧数据先落到无约束影子表：拆表顺序就不会被外键卡住。
    db.execute('CREATE TABLE _v45_dispatches AS SELECT source_id,crew_id,status,member_id FROM crew_dispatches')
    db.execute('CREATE TABLE _v45_checkpoints AS SELECT root_id,position,inflight FROM crew_checkpoints')
    db.execute('CREATE TABLE _v45_inputs AS SELECT message_id,root_id,consumed_by FROM crew_inputs')
    db.execute('CREATE TABLE _v45_calls AS SELECT run_id,root_id,sent,input_tokens,output_tokens FROM crew_model_calls')
    snapshots = ('SELECT run_id,request,status,output,error,history_result FROM crew_call_snapshots'
                 if _table_exists(db, 'crew_call_snapshots') else None)
    if snapshots:
        db.execute('CREATE TABLE _v45_snapshots AS ' + snapshots)
    rows = db.execute('''SELECT d.source_id,d.crew_id,d.status,d.member_id,m.recipient_ids,
            COALESCE(k.position,'{}') AS position,COALESCE(k.inflight,'') AS inflight
        FROM _v45_dispatches d JOIN crew_messages m ON m.id=d.source_id
        LEFT JOIN _v45_checkpoints k ON k.root_id=d.source_id''').fetchall()
    dispatches, checkpoints = [], []
    for row in rows:
        for member, status, position, inflight in _segments(dict(row)):
            dispatches.append((row['source_id'], member, row['crew_id'], status))
            checkpoints.append((row['source_id'], member, encoded(position), inflight))
    # 先丢子表再丢父表；影子表没有外键，所以这个顺序不会触发约束检查。
    for table in ('crew_call_snapshots', 'crew_inputs', 'crew_checkpoints', 'crew_model_calls', 'crew_dispatches'):
        db.execute(f'DROP TABLE IF EXISTS {table}')
    db.execute('''CREATE TABLE crew_dispatches (
        source_id TEXT NOT NULL, member_id TEXT NOT NULL, crew_id TEXT NOT NULL, status TEXT NOT NULL,
        PRIMARY KEY(source_id,member_id),
        FOREIGN KEY(crew_id,source_id) REFERENCES crew_messages(crew_id,id))''')
    db.execute('CREATE INDEX crew_dispatches_crew ON crew_dispatches(crew_id,status)')
    db.execute('''CREATE TABLE crew_checkpoints (
        root_id TEXT NOT NULL, member_id TEXT NOT NULL,
        position TEXT NOT NULL DEFAULT '{}', inflight TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(root_id,member_id),
        FOREIGN KEY(root_id) REFERENCES crew_messages(id))''')
    db.execute('''CREATE TABLE crew_inputs (
        message_id TEXT PRIMARY KEY REFERENCES crew_messages(id),
        root_id TEXT NOT NULL REFERENCES crew_messages(id),
        consumed_by TEXT NOT NULL DEFAULT '')''')
    db.execute('CREATE INDEX crew_inputs_root ON crew_inputs(root_id,consumed_by)')
    db.execute('''CREATE TABLE crew_model_calls (
        run_id TEXT PRIMARY KEY REFERENCES crew_run_bindings(run_id),
        root_id TEXT NOT NULL REFERENCES crew_messages(id),
        sent INTEGER NOT NULL DEFAULT 0, input_tokens INTEGER, output_tokens INTEGER)''')
    db.execute('CREATE INDEX crew_model_calls_root ON crew_model_calls(root_id)')
    db.execute('''CREATE TABLE crew_call_snapshots (
        run_id TEXT PRIMARY KEY REFERENCES crew_model_calls(run_id),
        request TEXT NOT NULL, status TEXT NOT NULL, output TEXT, error TEXT, history_result TEXT)''')
    db.executemany('INSERT INTO crew_dispatches(source_id,member_id,crew_id,status) VALUES(?,?,?,?)', dispatches)
    db.executemany('INSERT INTO crew_checkpoints(root_id,member_id,position,inflight) VALUES(?,?,?,?)', checkpoints)
    db.execute('INSERT INTO crew_inputs(message_id,root_id,consumed_by) SELECT message_id,root_id,consumed_by FROM _v45_inputs')
    db.execute('INSERT INTO crew_model_calls(run_id,root_id,sent,input_tokens,output_tokens) '
               'SELECT run_id,root_id,sent,input_tokens,output_tokens FROM _v45_calls')
    if snapshots:
        db.execute('INSERT INTO crew_call_snapshots(run_id,request,status,output,error,history_result) '
                   'SELECT run_id,request,status,output,error,history_result FROM _v45_snapshots')
        db.execute('DROP TABLE IF EXISTS _v45_snapshots')
    for table in ('_v45_dispatches', '_v45_checkpoints', '_v45_inputs', '_v45_calls'):
        db.execute(f'DROP TABLE IF EXISTS {table}')
    from naiba.storage.crew_activity import create_triggers
    create_triggers(db)


def in_transaction(db):
    # Let the existing ledger writer BEGIN its normal transaction. The host owns commit,
    # so the companion dispatch/frozen binding and the receipt appear together.
    return CrewStore(SimpleNamespace(_connect=lambda: nullcontext(db)))


def save_bound_config(store, crew_id, body, name, rules, members, profiles):
    with store.storage._connect() as db:
        crew = in_transaction(db).save_config(crew_id, body, name, rules, members)
        if db.total_changes:
            db.executemany('INSERT INTO crew_profile_bindings VALUES(?,?,?,?)', [
                (crew['id'], crew['revision'], m['member_id'], digest(profiles[m['model_key']])) for m in members])
            rev = crew['revision']
            if rev > 1 and store.policy_edits_only(db, crew_id, rev - 1, rev):
                # Keep already-open composers usable. Active Runs have their own snapshots.
                for member in members:
                    db.execute('''UPDATE conversations SET permission_mode=?,reasoning_effort=? WHERE id IN
                        (SELECT conversation_id FROM crew_member_sessions WHERE crew_id=? AND revision=? AND member_id=?)''',
                        (member['permission_mode'],member['reasoning_effort'],crew_id,rev-1,member['member_id']))
                db.execute('UPDATE crew_member_sessions SET revision=? WHERE crew_id=? AND revision=?',(rev,crew_id,rev-1))
        return crew


def initial_position(root, member_id):
    """New position for one member's segment of ``root``."""
    recipients = root.get('metadata', {}).get('effective_recipients', root['recipient_ids'])
    index = recipients.index(member_id) if member_id in recipients else 0
    return {'stage':'model','index':index,'mid':member_id,'source':root['id'],
            'remaining':len(recipients)+12,'returned':[],'failed':False,'waiting_user':False}


class DispatchLedger:
    def __init__(self, store):
        self.store = store
        self.connect = store.storage._connect
        self._projection_cache = {}

    def interrupt(self):
        # An admitted transport may have reached the provider. Only known safe
        # positions survive a process boundary, and all of them require resume:
        # an empty checkpoint in-flight marks a position that was never sent.
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('''UPDATE crew_dispatches SET status='interrupted'
                WHERE status IN ('queued','running','waiting_approval') AND NOT EXISTS
                (SELECT 1 FROM crew_checkpoints k WHERE k.root_id=crew_dispatches.source_id
                 AND k.member_id=crew_dispatches.member_id AND k.inflight='')''')
            db.execute("""UPDATE crew_member_queue SET status='failed',error='群任务已中断' WHERE kind='group' AND status='queued'
                AND receipt IN (SELECT source_id FROM crew_dispatches WHERE status='interrupted')""")
            db.execute('''UPDATE crew_call_snapshots SET status='interrupted',error='运行已中断，模型结果未知'
                WHERE status='running' ''')
            from naiba.storage.crew_approvals import invalidate_approvals
            for row in db.execute("SELECT DISTINCT crew_id FROM crew_approvals WHERE status IN ('pending','approved')").fetchall():
                invalidate_approvals(db,row[0])
            db.execute('''INSERT OR REPLACE INTO crew_pauses SELECT DISTINCT crew_id,1 FROM crew_dispatches
                WHERE status IN ('queued','running','waiting_approval')''')

    def stop_current(self, crew_id, key):
        from naiba.storage.crew_approvals import invalidate_approvals
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self.store._crew(db, crew_id)
            if not db.execute('INSERT OR IGNORE INTO crew_control_receipts VALUES(?,?,0)',
                              (crew_id,'stop:'+key)).rowcount:
                return None
            runs = {self.store.storage._active_top_level_run_id(db, row[0]) for row in db.execute(
                'SELECT conversation_id FROM crew_member_sessions WHERE crew_id=?', (crew_id,))}
            # 先封住旧回包和队列，再取消运行；之后收到的消息不受影响。
            db.execute("""UPDATE crew_checkpoints SET inflight='',position=json_set(position,'$.stopped',1)
                WHERE (root_id,member_id) IN (SELECT source_id,member_id FROM crew_dispatches
                WHERE crew_id=? AND (status IN ('queued','running','waiting_approval') OR
                (status='waiting_user' AND EXISTS (SELECT 1 FROM crew_checkpoints k
                    WHERE k.root_id=crew_dispatches.source_id AND k.member_id=crew_dispatches.member_id
                    AND json_extract(k.position,'$.gate')='first'))))""", (crew_id,))
            db.execute("""UPDATE crew_dispatches SET status='interrupted' WHERE crew_id=?
                AND (status IN ('queued','running','waiting_approval') OR
                (status='waiting_user' AND EXISTS (SELECT 1 FROM crew_checkpoints k
                    WHERE k.root_id=crew_dispatches.source_id AND k.member_id=crew_dispatches.member_id
                    AND json_extract(k.position,'$.gate')='first')))""", (crew_id,))
            db.execute("UPDATE crew_member_queue SET status='cancelled' WHERE crew_id=? AND status='queued'", (crew_id,))
            db.execute("UPDATE crew_decisions SET status='stopped' WHERE crew_id=? AND status='pending'", (crew_id,))
            db.execute('UPDATE crew_pauses SET paused=0 WHERE crew_id=?', (crew_id,))
            invalidate_approvals(db,crew_id)
            db.execute("UPDATE crew_decisions SET status='stopped' WHERE crew_id=? AND status IN ('paused','failed')", (crew_id,))
            db.execute('DELETE FROM crew_decision_holds WHERE crew_id=?', (crew_id,))
            for (wait,) in db.execute("""SELECT w.id FROM job_waits w JOIN crew_member_sessions s
                USING(conversation_id) WHERE s.crew_id=? AND w.status IN ('registered','waiting','ready')""",
                (crew_id,)).fetchall():
                db.execute("UPDATE job_waits SET status='cancelled',reason='用户停止全群当前工作',updated_at=? WHERE id=?",
                           (int(time.time()*1000),wait))
                self.store.storage._sync_job_wait_message(db,wait)
            return runs

    def pause(self, crew_id, paused, key):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self.store._crew(db, crew_id)
            old = db.execute('SELECT paused FROM crew_control_receipts WHERE crew_id=? AND request_id=?',
                             (crew_id,key)).fetchone()
            if old and old[0] != paused:
                raise CrewConflict('该控制请求编号已用于其他操作')
            if not old:
                db.execute('INSERT INTO crew_control_receipts VALUES(?,?,?)', (crew_id,key,paused))
                db.execute('INSERT OR REPLACE INTO crew_pauses VALUES(?,?)', (crew_id,paused))
                if paused:
                    from naiba.storage.crew_approvals import invalidate_approvals
                    invalidate_approvals(db,crew_id)

    def next_root(self, crew_id):
        with self.connect() as db:
            row = db.execute('''SELECT d.source_id,d.member_id,d.status,
                    COALESCE(k.position,'{}') FROM crew_dispatches d
                JOIN crew_messages m ON m.id=d.source_id
                LEFT JOIN crew_checkpoints k ON k.root_id=d.source_id AND k.member_id=d.member_id
                WHERE d.crew_id=? AND d.status IN ('queued','running','waiting_approval')
                AND (d.status!='queued' OR d.member_id=json_extract(coalesce(json_extract(m.metadata,'$.effective_recipients'),m.recipient_ids),'$[0]'))
                ORDER BY m.seq LIMIT 1''', (crew_id,)).fetchone()
            return (row[0], row[1], row[2], json.loads(row[3] or '{}')) if row else None

    def runnable_tasks(self, crew_id):
        """Every (root, member) whose next step this crew may run right now.

        A member is claimed by the first root that can use it in this pass, so two
        roots never hand work to the same member at the same time. A later user
        instruction can pass an automatic handoff, including when two roots target
        the same member; never pass an older human ticket.
        """
        from naiba.crew.member_queue import head
        with self.connect() as db:
            rows = db.execute("""SELECT d.source_id,d.member_id,d.status,k.position,coalesce(json_extract(m.metadata,'$.effective_recipients'),m.recipient_ids) AS recipient_ids,r.status AS root_status,
                json_extract(m.metadata,'$.work')
                FROM crew_dispatches d JOIN crew_messages m ON m.id=d.source_id
                LEFT JOIN crew_checkpoints k ON k.root_id=d.source_id AND k.member_id=d.member_id
                LEFT JOIN crew_root_status r ON r.root_id=d.source_id
                WHERE d.crew_id=? AND d.status IN ('queued','running','waiting_approval')
                AND NOT EXISTS (SELECT 1 FROM crew_decision_holds h WHERE h.root_id=d.source_id
                    AND h.member_id=d.member_id) ORDER BY m.seq""",
                (crew_id,)).fetchall()
            claimed, choices = set(), []
            barriers = {}
            for root, mid, status, raw, recipients, root_status, work_json in rows:
                if work_json:
                    work = json.loads(work_json)
                    mode = work.get('mode')
                    if mode in ('batch','serial') and work['version'] == 1:
                        group = (crew_id,work['batch'],work['initiator'])
                        if group not in barriers:
                            barriers[group] = db.execute("""SELECT json_extract(m.metadata,'$.work.item'),d.member_id,d.status
                                FROM crew_messages m JOIN crew_dispatches d ON d.source_id=m.id
                                WHERE m.crew_id=? AND json_extract(m.metadata,'$.work.batch')=? AND m.sender_id=?
                                AND json_extract(m.metadata,'$.action')='assign'
                                AND json_extract(m.metadata,'$.work.version')=1""",group).fetchall()
                        chain = work['stages']+[work['reviewer']]
                        step = chain.index(mid)
                        if mode == 'serial' and any(n<work['item'] and s!='completed' for n,_,s in barriers[group]):
                            continue
                        if mode == 'batch' and step and any(chain.index(owner)<step and s!='completed'
                                                          for _,owner,s in barriers[group]):
                            continue
                if mid in claimed:
                    continue
                pos = json.loads(raw or '{}')
                if status == 'queued' and pos.get('mid') != mid:
                    # 占位段：还没接过这一棒。只有整条根还在排队时，第一个收件人才起步；
                    # 否则后面的人要等前面的人交付（接棒会把它的段改成 running）。这一刻跑不动，
                    # 但成员并没有被这一段占用——不能 claimed，否则这个成员在本轮扫描里排在
                    # 更靠后、真正能跑的另一条根的段会被这个占位段误伤，永远排不上。
                    first = (json.loads(recipients or '[]') or [''])[0]
                    if root_status != 'queued' or mid != first:
                        continue
                if status != 'queued' and pos.get('stage','model') != 'model':
                    choices.append((1 if pos['stage']!='approval' else 3, root, mid, status, pos))
                    claimed.add(mid)
                    continue
                first = head(db,crew_id,mid)
                if first and (first['kind']!='group' or first['receipt']!=root):
                    # 这位成员的队头是别的票（人工直聊或另一条群任务）：本段现在发不出去，
                    # 但成员并没有被本段占用——队头属于哪条根，那条根就能接手这一棒。
                    continue
                binding = db.execute('SELECT conversation_id FROM crew_member_sessions WHERE crew_id=? AND member_id=?',
                                     (crew_id,mid)).fetchone()
                if binding and self.store.storage._active_top_level_run_id(db,binding[0]):
                    claimed.add(mid)
                    continue
                choices.append((0 if first else 2, root, mid, status, pos))
                claimed.add(mid)
            if choices:
                # 低分优先只是同一次唤醒里的顺序；每个成员只出现一次。
                return [item[1:] for item in sorted(choices,key=lambda item:item[0])]
            return 'busy' if rows else None

    def is_paused(self, crew_id):
        with self.connect() as db:
            row = db.execute('SELECT paused FROM crew_pauses WHERE crew_id=?',(crew_id,)).fetchone()
            return bool(row and row[0])

    @staticmethod
    def _stop_dependents(db, root, member):
        row = db.execute("SELECT crew_id,json_extract(metadata,'$.work') FROM crew_messages WHERE id=?",(root,)).fetchone()
        if not row or not row[1]:
            return
        work = json.loads(row[1])
        mode = work.get('mode')
        if mode not in ('serial','batch') or work['version'] != 1:
            return
        stages = work['stages']+[work['reviewer']]
        for other, owner, number in db.execute("""SELECT d.source_id,d.member_id,json_extract(m.metadata,'$.work.item')
                FROM crew_dispatches d JOIN crew_messages m ON m.id=d.source_id
                WHERE d.crew_id=? AND d.status='running' AND m.sender_id=? AND d.source_id!=?
                AND json_extract(m.metadata,'$.work.batch')=? AND json_extract(m.metadata,'$.work.version')=1""",
                (row[0],work['initiator'],root,work['batch'])).fetchall():
            blocked = number > work['item'] if mode == 'serial' else stages.index(owner)>stages.index(member)
            if blocked:
                db.execute("UPDATE crew_dispatches SET status='failed' WHERE source_id=? AND member_id=?",(other,owner))

    def save(self, root, member, position, status='running', *, inflight='', connection=None):
        with (nullcontext(connection) if connection is not None else self.connect()) as db:
            if not db.execute('''UPDATE crew_dispatches SET status=? WHERE source_id=? AND member_id=?
                AND status IN ('running','queued','waiting_approval')''',
                (status,root,member)).rowcount:
                raise CrewConflict('本轮已中断')
            if status == 'failed':
                self._stop_dependents(db,root,member)
            if status in ('failed','interrupted','completed','waiting_user'):
                db.execute("UPDATE crew_member_queue SET status='failed',error='群任务已结束' WHERE kind='group' AND receipt=? AND status='queued'",(root,))
            db.execute('UPDATE crew_checkpoints SET position=?,inflight=? WHERE root_id=? AND member_id=?',
                       (encoded(position),inflight,root,member))

    def activate(self, root, member, position, *, connection=None):
        """Give the baton to ``member``: its segment becomes running with a fresh position."""
        with (nullcontext(connection) if connection is not None else self.connect()) as db:
            db.execute('''INSERT OR IGNORE INTO crew_dispatches(source_id,member_id,crew_id,status)
                SELECT id,?,crew_id,'running' FROM crew_messages WHERE id=?''',(member,root))
            db.execute("UPDATE crew_dispatches SET status='running' WHERE source_id=? AND member_id=?",(root,member))
            db.execute('INSERT OR IGNORE INTO crew_checkpoints(root_id,member_id) VALUES(?,?)',(root,member))
            db.execute("UPDATE crew_checkpoints SET position=?,inflight='' WHERE root_id=? AND member_id=?",
                       (encoded(position),root,member))

    def close_segment(self, root, member, status, *, connection=None):
        """End one member's turn without touching the root's other segments."""
        if status not in ('completed','failed','waiting_user','interrupted'):
            raise ValueError('段状态无效')
        with (nullcontext(connection) if connection is not None else self.connect()) as db:
            db.execute('UPDATE crew_dispatches SET status=? WHERE source_id=? AND member_id=?',(status,root,member))
            db.execute("UPDATE crew_checkpoints SET inflight='' WHERE root_id=? AND member_id=?",(root,member))

    @staticmethod
    def _blocked_by_failed_stage(db, root, member):
        row = db.execute("SELECT crew_id,json_extract(metadata,'$.work') FROM crew_messages WHERE id=?",(root,)).fetchone()
        if not row or not row[1]:
            return False
        work = json.loads(row[1])
        if work.get('mode') != 'batch' or work['version'] != 1:
            return False
        stages = work['stages']+[work['reviewer']]
        return any(owner in stages[:stages.index(member)] for owner, in db.execute("""SELECT d.member_id
            FROM crew_dispatches d JOIN crew_messages m ON m.id=d.source_id WHERE d.crew_id=? AND d.status='failed'
            AND m.sender_id=? AND json_extract(m.metadata,'$.work.batch')=? AND json_extract(m.metadata,'$.work.version')=1""",
            (row[0],work['initiator'],work['batch'])))

    def hand_over(self, root, source_member, target, position, *, status='completed'):
        """End one segment and start the next one in the same transaction.

        A crash between the two writes would leave the root with no active
        segment, which is exactly the state the next ``activate`` repairs; the
        single transaction keeps the ordinary path free of that window.
        """
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self.close_segment(root, source_member, status, connection=db)
            self.activate(root, target, position, connection=db)
            if self._blocked_by_failed_stage(db,root,target):
                self.close_segment(root,target,'failed',connection=db)

    def inputs(self, root, *, connection=None):
        with (nullcontext(connection) if connection is not None else self.connect()) as db:
            return [(r[0],r[1]) for r in db.execute('''SELECT m.id,m.content FROM crew_inputs i
                JOIN crew_messages m ON m.id=i.message_id WHERE root_id=? AND consumed_by='' ORDER BY m.seq''', (root,))]

    def input_context(self, root):
        # Pending input is bounded at admission (16 messages / 32k characters),
        # so all pending corrections always fit. Keep the newest prior messages
        # that fit into the same budget for subsequent calls of this root.
        with self.connect() as db:
            db.execute('BEGIN')
            total = db.execute('SELECT count(*) FROM crew_inputs WHERE root_id=?',(root,)).fetchone()[0]
            rows = db.execute('''SELECT m.seq,m.kind,m.sender_id,m.content FROM crew_inputs i JOIN crew_messages m
                ON m.id=i.message_id WHERE i.root_id=? ORDER BY m.seq DESC LIMIT 16''',(root,))
            used, latest = 0, []
            for row in rows:
                used += len(row['content'])
                if used > 32000:
                    break
                latest.append({**dict(row),'attachments':[]})
        return total, latest[::-1]

    def interject(self, crew_id, root, args):
        # Caller holds the crew gate through acceptance and invalidation. The
        # transcript, approval invalidation and inbox entry share one commit.
        with self.connect() as db:
            prior = db.execute('SELECT revision FROM crew_receipts WHERE scope=? AND request_id=?',
                               ('user:'+crew_id,args['request_id'])).fetchone()
            revision = prior[0] if prior else self.store.get_message(crew_id,root)['revision']
            msg = in_transaction(db).append_message(crew_id, **args, revision=revision, source_message_id=root,
                metadata={'delivery_status':'interjection_pending','root_message_id':root})
            if db.total_changes:
                if not self.root_status(db,crew_id,root):
                    raise CrewConflict('原任务已结束或已切换，插话未投递')
                inputs = self.inputs(root, connection=db)
                if len(inputs)>=16 or sum(len(text) for _,text in inputs)+len(msg['content'])>32000:
                    raise CrewConflict('待投递插话已达容量，请在成员处理后再发')
                from naiba.storage.crew_approvals import invalidate_approvals
                invalidate_approvals(db, crew_id)
                db.execute('INSERT INTO crew_inputs(message_id,root_id) VALUES(?,?)',(msg['id'],root))
            state = db.execute('''SELECT i.consumed_by,COALESCE(s.status,'interrupted') FROM crew_inputs i
                LEFT JOIN crew_root_status s ON s.root_id=i.root_id WHERE i.message_id=?''',(msg['id'],)).fetchone()
            if state[0]:
                return msg, 'interjection_delivered'
            return msg, 'interjection_pending' if state[1] in ('queued','running','waiting_approval') else 'interrupted'

    def root_status(self, db, crew_id, root):
        row = db.execute('SELECT status FROM crew_root_status WHERE root_id=? AND crew_id=?',(root,crew_id)).fetchone()
        return row[0] if row and row[0] in ('queued','running','waiting_approval') else ''

    def admit(self, crew_id, args, queued, capacity, *, member_queue=False):
        with self.connect() as db:
            row = db.execute('''SELECT m.metadata FROM crew_receipts r JOIN crew_messages m ON r.message_id=m.id
                WHERE r.scope=? AND r.request_id=?''', ('user:'+crew_id, args['request_id'])).fetchone()
            metadata = json.loads(row[0]) if row else queued
            msg = in_transaction(db).append_message(crew_id, metadata=metadata, **args)
            fresh = bool(db.total_changes)
            if fresh:
                queued_count = db.execute("SELECT count(*) FROM crew_root_status WHERE crew_id=? AND status='queued'",
                                          (crew_id,)).fetchone()[0]
                if queued_count >= capacity:
                    raise CrewConflict('协作队列已满或已关闭，请稍后发送')
                # 每个收件人一条段：第一个接棒，其余先占位，按顺序等到自己的回合。
                for member in dict.fromkeys(msg['recipient_ids']):
                    db.execute("INSERT INTO crew_dispatches(source_id,member_id,crew_id,status) VALUES(?,?,?,'queued')",
                               (msg['id'],member,crew_id))
                    db.execute('INSERT INTO crew_checkpoints(root_id,member_id) VALUES(?,?)', (msg['id'],member))
                if member_queue:
                    from naiba.crew.member_queue import enqueue
                    for member in msg['recipient_ids']:
                        enqueue(db,self.store.storage,crew_id,member,msg['revision'],'group',msg['id'],{},msg['content'])
            state = db.execute('SELECT status FROM crew_root_status WHERE root_id=?', (msg['id'],)).fetchone()
            return msg, fresh, state[0] if state else metadata.get('delivery_status','interrupted')

    def set_state(self, root, status, member=''):
        with self.connect() as db:
            if member:
                return db.execute('''UPDATE crew_dispatches SET status=? WHERE source_id=? AND member_id=?
                    AND status IN ('queued','running')''', (status,root,member)).rowcount == 1
            return db.execute('''UPDATE crew_dispatches SET status=? WHERE source_id=?
                AND status IN ('queued','running')''', (status,root)).rowcount > 0

    def binding_matches(self, crew, member, profile):
        with self.connect() as db:
            return bool(db.execute('''SELECT 1 FROM crew_profile_bindings
                WHERE crew_id=? AND revision=? AND member_id=? AND fingerprint=?''',
                (crew['id'],crew['revision'],member['member_id'],digest(profile))).fetchone())

    def begin_call(self, root, source, member):
        rid = uuid.uuid4().hex
        if member not in source['recipient_ids']:
            raise ValueError('来源消息与成员不匹配')
        with self.connect() as db:
            if not db.execute('''INSERT INTO crew_run_bindings(run_id,crew_id,revision,member_id,source_message_id)
                SELECT ?,s.crew_id,s.revision,?,s.id FROM crew_messages s JOIN crew_dispatches d
                ON d.crew_id=s.crew_id AND d.source_id=? AND d.member_id=? JOIN crew_messages r ON r.id=d.source_id AND r.revision=s.revision
                WHERE s.id=? AND s.crew_id=? AND s.revision=?
                AND EXISTS (SELECT 1 FROM json_each(s.recipient_ids) WHERE value=?)''',
                (rid,member,root,member,source['id'],source['crew_id'],source['revision'],member)).rowcount:
                raise ValueError('运行、会话或来源消息不匹配')
            db.execute('INSERT INTO crew_model_calls(run_id,root_id) VALUES(?,?)', (rid,root))
        return rid

    def mark_send(self, rid, root, position, inputs, *, snapshot=None):
        # Transport admission, call budget and the consumed inbox cursor commit
        # together. A fallback transport cannot reuse this call ID.
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('''UPDATE crew_model_calls SET sent=1 WHERE run_id=? AND sent=0 AND root_id=? AND root_id IN
                (SELECT source_id FROM crew_dispatches WHERE status='running')''', (rid,root)).rowcount:
                return False
            if snapshot is not None:
                db.execute("INSERT INTO crew_call_snapshots(run_id,request,status) VALUES(?,?,'running')",
                           (rid,encoded(snapshot)))
            self.save(root,position.get('mid',''),position,inflight=rid,connection=db)
            db.executemany("UPDATE crew_inputs SET consumed_by=? WHERE message_id=? AND root_id=? AND consumed_by=''",
                           [(rid,key,root) for key,_ in inputs])
            return True

    def finish_call(self, rid, output, usage, *, error=None, root=None, position=None):
        def tokens(key):
            value = usage.get(key)
            return value if type(value) is int and value > 0 else None  # adapter uses 0 for unknown
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            # A yielded member run may have saved its usage before returning control to the crew.
            if not usage:
                saved = db.execute("""SELECT json_extract(payload,'$.usage') FROM run_events
                    WHERE run_id=? AND event_type='usage' ORDER BY sequence DESC LIMIT 1""", (rid,)).fetchone()
                if saved and saved[0]:
                    usage = json.loads(saved[0]) or {}
            db.execute('UPDATE crew_model_calls SET input_tokens=?,output_tokens=? WHERE run_id=?',
                       (tokens('input_tokens'),tokens('output_tokens'),rid))
            db.execute('''UPDATE crew_call_snapshots SET status=?,output=?,error=? WHERE run_id=? AND status='running' ''',
                       ('failed' if error else 'completed',output,error,rid))
            if position is not None:
                self.save(root,position.get('mid',''),position,connection=db)

    def route_failure(self, rid, note):
        with self.connect() as db:
            db.execute("UPDATE crew_call_snapshots SET status='failed',error=? WHERE run_id=?", (note,rid))

    def save_history(self, rid, result, root, position):
        with self.connect() as db:
            db.execute('UPDATE crew_call_snapshots SET history_result=? WHERE run_id=?', (result,rid))
            self.save(root,position.get('mid',''),position,connection=db)

    def page(self, crew_id, after, limit, runtime_cursor=None):
        # Read the cursor and runtime state from one WAL snapshot. Pollers can stop
        # when idle without missing the last reply written just after their SELECT.
        with self.connect() as db:
            db.execute('BEGIN')
            page = in_transaction(db).messages(crew_id, after, limit)
            ids = [m['id'] for m in page['messages'] if m['kind']=='user']
            if ids:
                slots = ','.join('?' for _ in ids)
                states = dict(db.execute(f'''SELECT r.root_id,r.status FROM crew_root_status r
                    WHERE r.root_id IN ({slots})''', ids))
                states.update(db.execute(f'''SELECT i.message_id, CASE WHEN i.consumed_by!='' THEN 'interjection_delivered'
                    WHEN COALESCE(s.status,'interrupted') IN ('queued','running','waiting_approval') THEN 'interjection_pending'
                    ELSE 'interrupted' END
                    FROM crew_inputs i LEFT JOIN crew_root_status s ON s.root_id=i.root_id
                    WHERE i.message_id IN ({slots})''', ids))
                for message in page['messages']:
                    if message['id'] in states:
                        message['metadata']['delivery_status'] = states[message['id']]
            page['runtime'] = self.summary(crew_id, connection=db, runtime_cursor=runtime_cursor)
            return page

    @staticmethod
    def active_roots(db, crew_id):
        # An older automatic handoff may be waiting behind a newer human task.
        # The correction target is the actual in-flight step, not the oldest root.
        return [(row[0], row[1]) for row in db.execute('''SELECT r.root_id,r.status FROM crew_root_status r
            JOIN crew_messages m ON m.id=r.root_id WHERE r.crew_id=?
            AND r.status IN ('queued','running','waiting_approval')
            ORDER BY r.inflight DESC,m.seq''', (crew_id,))]

    @staticmethod
    def active_root(db, crew_id):
        rows = DispatchLedger.active_roots(db, crew_id)
        return rows[0] if rows else None

    def summary(self, crew_id, *, connection=None, runtime_cursor=None):
        with (nullcontext(connection) if connection is not None else self.connect()) as db:
            if connection is None:
                db.execute('BEGIN')
            active = db.execute('''SELECT active_member_id FROM crew_root_status
                WHERE crew_id=? AND status='running' AND active_member_id IS NOT NULL''', (crew_id,)).fetchall()
            queued = db.execute("SELECT count(*) FROM crew_root_status WHERE crew_id=? AND status='queued'",
                                (crew_id,)).fetchone()[0]
            last = db.execute('''SELECT r.status FROM crew_root_status r JOIN crew_messages m ON m.id=r.root_id
                WHERE r.crew_id=? ORDER BY m.seq DESC LIMIT 1''', (crew_id,)).fetchone()
            usage = db.execute("""WITH calls_by_kind AS (
                SELECT 'execution' AS kind,c.input_tokens,c.output_tokens FROM crew_model_calls c
                WHERE c.sent=1 AND c.root_id IN (SELECT root_id FROM crew_root_status WHERE crew_id=?)
                UNION ALL
                SELECT json_extract(j.value,'$.kind'),json_extract(j.value,'$.input_tokens'),
                       json_extract(j.value,'$.output_tokens')
                FROM crew_decisions d,json_each(d.body,'$.usage_calls') j WHERE d.crew_id=?)
                SELECT count(*) AS calls, count(CASE WHEN kind='judge' THEN 1 END) AS judge_calls,
                count(CASE WHEN kind='summary' THEN 1 END) AS summary_calls,
                CASE WHEN count(input_tokens)=count(*) THEN sum(input_tokens) END AS input_tokens,
                CASE WHEN count(output_tokens)=count(*) THEN sum(output_tokens) END AS output_tokens
                FROM calls_by_kind""", (crew_id, crew_id)).fetchone()
            paused_row = db.execute('SELECT paused FROM crew_pauses WHERE crew_id=?',(crew_id,)).fetchone()
            paused = bool(paused_row and paused_row[0])
            can_stop = bool(active or queued or db.execute("""SELECT 1 FROM crew_dispatches d
                JOIN crew_checkpoints k ON k.root_id=d.source_id AND k.member_id=d.member_id
                WHERE d.crew_id=? AND d.status='waiting_user' AND json_extract(k.position,'$.gate')='first'
                LIMIT 1""", (crew_id,)).fetchone() or db.execute("""SELECT 1 FROM crew_decisions
                WHERE crew_id=? AND status='pending' LIMIT 1""", (crew_id,)).fetchone() or db.execute(
                """SELECT 1 FROM job_waits w JOIN crew_member_sessions s USING(conversation_id)
                WHERE s.crew_id=? AND w.status IN ('registered','waiting','ready') LIMIT 1""",
                (crew_id,)).fetchone() or any(
                self.store.storage._active_top_level_run_id(db, r[0]) for r in db.execute(
                    'SELECT conversation_id FROM crew_member_sessions WHERE crew_id=?', (crew_id,))))
            # 检查点的 inflight 指向正在等模型回包的那次调用：它比 activity 更准，也不额外扫表。
            steps = db.execute('''SELECT d.member_id,c.run_id FROM crew_dispatches d
                JOIN crew_checkpoints k ON k.root_id=d.source_id AND k.member_id=d.member_id
                JOIN crew_model_calls c ON c.run_id=k.inflight AND c.sent=1
                WHERE d.crew_id=? AND d.status='running' AND k.inflight!='' ''',(crew_id,)).fetchall()
            from naiba.crew.member_queue import queued_view
            member_queue = queued_view(db,crew_id)
            roots = self.active_roots(db, crew_id)
            from naiba.crew.tasks import active_tasks, project
            version = db.execute('SELECT version FROM crew_projection_versions WHERE crew_id=?',(crew_id,)).fetchone()
            cached = self._projection_cache.get(crew_id)
            if version and cached and cached[:2] == (version[0], runtime_cursor):
                delta = {'runtime_cursor':runtime_cursor, 'active_tasks':cached[2]}
            else:
                projection = project(db, crew_id)
                cursor = digest([crew_id,version[0] if version else None,projection['runtime_cursor']])
                active_rows = active_tasks(projection['tasks'])
                if version:
                    self._projection_cache[crew_id] = (version[0],cursor,active_rows)
                delta = {'runtime_cursor':cursor,'active_tasks':active_rows,'root_summaries':projection['root_summaries']}
        first = roots[0] if roots else None
        status = 'paused' if paused else first[1] if first else last[0] if last else 'idle'
        active_steps = [{'member_id':row[0],'step':'model'} for row in steps if row[0]]
        return {'status':'idle' if status=='completed' else status, 'active_member_ids':[r[0] for r in active if r[0]],
                'paused':paused, 'active_root_id':first[0] if first else '',
                'can_stop':can_stop or bool(roots),
                'active_root_ids':[r[0] for r in roots], 'queued_count':queued, 'member_queue':member_queue,
                'active_steps':active_steps, 'usage':dict(usage),
                **delta}
