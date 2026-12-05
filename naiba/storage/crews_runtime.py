"""Private dispatch ledger. A transcript replay never creates work."""
from contextlib import nullcontext
from types import SimpleNamespace
import json
import uuid

from naiba.crew.store import CrewConflict, CrewStore, digest, encoded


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


class DispatchLedger:
    def __init__(self, store):
        self.store = store
        self.connect = store.storage._connect

    def interrupt(self):
        # An admitted transport may have reached the provider. Only known safe
        # positions survive a process boundary, and all of them require resume.
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('''UPDATE crew_dispatches SET status='interrupted',member_id=''
                WHERE status IN ('queued','running','waiting_approval') AND source_id NOT IN
                (SELECT root_id FROM crew_checkpoints WHERE inflight='')''')
            db.execute("""UPDATE crew_member_queue SET status='failed',error='群任务已中断' WHERE kind='group' AND status='queued'
                AND receipt IN (SELECT source_id FROM crew_dispatches WHERE status='interrupted')""")
            db.execute('''UPDATE crew_call_snapshots SET status='interrupted',error='运行已中断，模型结果未知'
                WHERE status='running' ''')
            from naiba.storage.crew_approvals import invalidate_approvals
            for row in db.execute("SELECT DISTINCT crew_id FROM crew_approvals WHERE status IN ('pending','approved')").fetchall():
                invalidate_approvals(db,row[0])
            db.execute('''INSERT OR REPLACE INTO crew_pauses SELECT DISTINCT crew_id,1 FROM crew_dispatches
                WHERE status IN ('queued','running','waiting_approval')''')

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
            row = db.execute('''SELECT d.source_id,d.status,c.position FROM crew_dispatches d
                JOIN crew_messages m ON m.id=d.source_id JOIN crew_checkpoints c ON c.root_id=d.source_id
                WHERE d.crew_id=? AND d.status IN ('queued','running','waiting_approval')
                ORDER BY m.seq LIMIT 1''', (crew_id,)).fetchone()
            return (row[0], row[1], json.loads(row[2])) if row else None

    def runnable_root(self, crew_id):
        # A later user instruction can pass an automatic handoff, including when
        # the two roots target the same member. Never pass an older human ticket.
        from naiba.crew.member_queue import head
        with self.connect() as db:
            rows = db.execute("""SELECT d.source_id,d.status,c.position,m.recipient_ids FROM crew_dispatches d
                JOIN crew_messages m ON m.id=d.source_id JOIN crew_checkpoints c ON c.root_id=d.source_id
                WHERE d.crew_id=? AND d.status IN ('queued','running','waiting_approval') ORDER BY m.seq""",(crew_id,)).fetchall()
            choices = []
            for root,status,raw,recipients in rows:
                pos = json.loads(raw)
                if pos.get('stage','model') != 'model':
                    choices.append((1 if pos['stage']!='approval' else 3, root,status,pos))
                    continue
                mid = pos.get('mid') or json.loads(recipients)[0]
                first = head(db,crew_id,mid)
                if first and (first['kind']!='group' or first['receipt']!=root):
                    continue
                binding = db.execute('SELECT conversation_id FROM crew_member_sessions WHERE crew_id=? AND member_id=?',(crew_id,mid)).fetchone()
                if binding and self.store.storage._active_top_level_run_id(db,binding[0]):
                    continue
                choices.append((0 if first else 2,root,status,pos))
            if choices:
                return min(choices,key=lambda item:item[0])[1:]
            return 'busy' if rows else None

    def is_paused(self, crew_id):
        with self.connect() as db:
            row = db.execute('SELECT paused FROM crew_pauses WHERE crew_id=?',(crew_id,)).fetchone()
            return bool(row and row[0])

    def save(self, root, position, status='running', *, inflight='', connection=None):
        with (nullcontext(connection) if connection is not None else self.connect()) as db:
            if not db.execute('''UPDATE crew_dispatches SET status=?,member_id=? WHERE source_id=?
                AND status IN ('running','queued','waiting_approval')''',
                (status, position.get('mid','') if status=='running' else '',root)).rowcount:
                raise CrewConflict('本轮已中断')
            if status in ('failed','interrupted','completed','waiting_user'):
                db.execute("UPDATE crew_member_queue SET status='failed',error='群任务已结束' WHERE kind='group' AND receipt=? AND status='queued'",(root,))
            db.execute('UPDATE crew_checkpoints SET position=?,inflight=? WHERE root_id=?',
                       (encoded(position),inflight,root))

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
                current = self.active_root(db,crew_id)
                if not current or current[0] != root:
                    raise CrewConflict('原任务已结束或已切换，插话未投递')
                inputs = self.inputs(root, connection=db)
                if len(inputs)>=16 or sum(len(text) for _,text in inputs)+len(msg['content'])>32000:
                    raise CrewConflict('待投递插话已达容量，请在成员处理后再发')
                from naiba.storage.crew_approvals import invalidate_approvals
                invalidate_approvals(db, crew_id)
                db.execute('INSERT INTO crew_inputs(message_id,root_id) VALUES(?,?)',(msg['id'],root))
            state = db.execute('''SELECT i.consumed_by,d.status FROM crew_inputs i JOIN crew_dispatches d
                ON d.source_id=i.root_id WHERE i.message_id=?''',(msg['id'],)).fetchone()
            if state[0]:
                return msg, 'interjection_delivered'
            return msg, 'interjection_pending' if state[1] in ('queued','running','waiting_approval') else 'interrupted'

    def admit(self, crew_id, args, queued, capacity, *, member_queue=False):
        with self.connect() as db:
            row = db.execute('''SELECT m.metadata FROM crew_receipts r JOIN crew_messages m ON r.message_id=m.id
                WHERE r.scope=? AND r.request_id=?''', ('user:'+crew_id, args['request_id'])).fetchone()
            metadata = json.loads(row[0]) if row else queued
            msg = in_transaction(db).append_message(crew_id, metadata=metadata, **args)
            fresh = bool(db.total_changes)
            if fresh:
                queued_count = db.execute("SELECT count(*) FROM crew_dispatches WHERE crew_id=? AND status='queued'", (crew_id,)).fetchone()[0]
                if queued_count >= capacity:
                    raise CrewConflict('协作队列已满或已关闭，请稍后发送')
                db.execute("INSERT INTO crew_dispatches(source_id,crew_id,status) VALUES(?,?,'queued')", (msg['id'],crew_id))
                db.execute('INSERT INTO crew_checkpoints(root_id) VALUES(?)', (msg['id'],))
                if member_queue:
                    from naiba.crew.member_queue import enqueue
                    for member in msg['recipient_ids']:
                        enqueue(db,self.store.storage,crew_id,member,msg['revision'],'group',msg['id'],{},msg['content'])
            state = db.execute('SELECT status FROM crew_dispatches WHERE source_id=?', (msg['id'],)).fetchone()
            return msg, fresh, state[0] if state else metadata.get('delivery_status','interrupted')

    def set_state(self, root, status, member=''):
        with self.connect() as db:
            return db.execute('''UPDATE crew_dispatches SET status=?,member_id=? WHERE source_id=?
                AND status IN ('queued','running')''', (status,member,root)).rowcount == 1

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
                ON d.crew_id=s.crew_id AND d.source_id=? JOIN crew_messages r ON r.id=d.source_id AND r.revision=s.revision
                WHERE s.id=? AND s.crew_id=? AND s.revision=?
                AND EXISTS (SELECT 1 FROM json_each(s.recipient_ids) WHERE value=?)''',
                (rid,member,root,source['id'],source['crew_id'],source['revision'],member)).rowcount:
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
            self.save(root,position,inflight=rid,connection=db)
            db.executemany("UPDATE crew_inputs SET consumed_by=? WHERE message_id=? AND root_id=? AND consumed_by=''",
                           [(rid,key,root) for key,_ in inputs])
            return True

    def finish_call(self, rid, output, usage, *, error=None, root=None, position=None):
        def tokens(key):
            value = usage.get(key)
            return value if type(value) is int and value > 0 else None  # adapter uses 0 for unknown
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('UPDATE crew_model_calls SET input_tokens=?,output_tokens=? WHERE run_id=?',
                       (tokens('input_tokens'),tokens('output_tokens'),rid))
            db.execute('''UPDATE crew_call_snapshots SET status=?,output=?,error=? WHERE run_id=? AND status='running' ''',
                       ('failed' if error else 'completed',output,error,rid))
            if position is not None:
                self.save(root,position,connection=db)

    def route_failure(self, rid, note):
        with self.connect() as db:
            db.execute("UPDATE crew_call_snapshots SET status='failed',error=? WHERE run_id=?", (note,rid))

    def save_history(self, rid, result, root, position):
        with self.connect() as db:
            db.execute('UPDATE crew_call_snapshots SET history_result=? WHERE run_id=?', (result,rid))
            self.save(root,position,connection=db)

    def page(self, crew_id, after, limit):
        # Read the cursor and runtime state from one WAL snapshot. Pollers can stop
        # when idle without missing the last reply written just after their SELECT.
        with self.connect() as db:
            db.execute('BEGIN')
            page = in_transaction(db).messages(crew_id, after, limit)
            ids = [m['id'] for m in page['messages'] if m['kind']=='user']
            if ids:
                slots = ','.join('?' for _ in ids)
                states = dict(db.execute(f'SELECT source_id,status FROM crew_dispatches WHERE source_id IN ({slots})', ids))
                states.update(db.execute(f'''SELECT i.message_id, CASE WHEN i.consumed_by!='' THEN 'interjection_delivered'
                    WHEN d.status IN ('queued','running','waiting_approval') THEN 'interjection_pending' ELSE 'interrupted' END
                    FROM crew_inputs i JOIN crew_dispatches d ON d.source_id=i.root_id WHERE i.message_id IN ({slots})''', ids))
                for message in page['messages']:
                    if message['id'] in states:
                        message['metadata']['delivery_status'] = states[message['id']]
            page['runtime'] = self.summary(crew_id, connection=db)
            return page

    @staticmethod
    def active_root(db, crew_id):
        # An older automatic handoff may be waiting behind a newer human task.
        # The correction target is the actual in-flight step, not the oldest root.
        return db.execute("""SELECT d.source_id,d.status FROM crew_dispatches d JOIN crew_messages m ON m.id=d.source_id
            JOIN crew_checkpoints c ON c.root_id=d.source_id WHERE d.crew_id=?
            AND d.status IN ('queued','running','waiting_approval') ORDER BY (c.inflight!='') DESC,m.seq LIMIT 1""",(crew_id,)).fetchone()

    def summary(self, crew_id, *, connection=None):
        with (nullcontext(connection) if connection is not None else self.connect()) as db:
            if connection is None:
                db.execute('BEGIN')
            active = db.execute("SELECT member_id FROM crew_dispatches WHERE crew_id=? AND status='running'", (crew_id,)).fetchall()
            queued = db.execute("SELECT count(*) FROM crew_dispatches WHERE crew_id=? AND status='queued'", (crew_id,)).fetchone()[0]
            last = db.execute('''SELECT d.status FROM crew_dispatches d JOIN crew_messages m ON d.source_id=m.id
                WHERE d.crew_id=? ORDER BY m.seq DESC LIMIT 1''', (crew_id,)).fetchone()
            usage = db.execute('''SELECT count(*) AS calls,
                CASE WHEN count(input_tokens)=count(*) THEN sum(input_tokens) END AS input_tokens,
                CASE WHEN count(output_tokens)=count(*) THEN sum(output_tokens) END AS output_tokens
                FROM crew_model_calls c JOIN crew_dispatches d ON d.source_id=c.root_id
                WHERE d.crew_id=? AND c.sent=1''', (crew_id,)).fetchone()
            paused_row = db.execute('SELECT paused FROM crew_pauses WHERE crew_id=?',(crew_id,)).fetchone()
            paused = bool(paused_row and paused_row[0])
            # 检查点的 inflight 指向正在等模型回包的那次调用：它比 activity 更准，也不额外扫表。
            steps = db.execute('''SELECT d.member_id,c.run_id FROM crew_dispatches d
                JOIN crew_checkpoints k ON k.root_id=d.source_id
                JOIN crew_model_calls c ON c.run_id=k.inflight AND c.sent=1
                WHERE d.crew_id=? AND d.status='running' AND k.inflight!='' ''',(crew_id,)).fetchall()
            from naiba.crew.member_queue import queued_view
            member_queue = queued_view(db,crew_id)
            first = self.active_root(db,crew_id)
            from naiba.crew.tasks import active_tasks, project
            projection = project(db, crew_id)
        status = 'paused' if paused else first[1] if first else last[0] if last else 'idle'
        active_steps = [{'member_id':row[0],'step':'model'} for row in steps if row[0]]
        return {'status':'idle' if status=='completed' else status, 'active_member_ids':[r[0] for r in active if r[0]],
                'paused':paused, 'active_root_id':first[0] if first else '', 'queued_count':queued, 'member_queue':member_queue,
                'active_steps':active_steps, 'usage':dict(usage),
                'active_tasks':active_tasks(projection['tasks']),
                'root_summaries':projection['root_summaries'],
                'runtime_cursor':projection['runtime_cursor']}
