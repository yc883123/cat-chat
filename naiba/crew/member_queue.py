"""Durable admissions to a member's ordinary conversation. SQLite orders both human inboxes."""
import json
import threading
import time
import uuid

from naiba.core.exceptions import ActiveRunError


class MemberSlotBusy(Exception):
    pass


class MemberInputYielded(MemberSlotBusy):
    pass


def migrate(db):
    db.execute('''CREATE TABLE IF NOT EXISTS crew_member_queue (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, crew_id TEXT NOT NULL REFERENCES crews(id),
        member_id TEXT NOT NULL, revision INTEGER NOT NULL, kind TEXT NOT NULL,
        receipt TEXT NOT NULL, body TEXT NOT NULL, preview TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued', run_id TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
        UNIQUE(crew_id,member_id,kind,receipt))''')
    db.execute('CREATE INDEX IF NOT EXISTS idx_member_queue_head ON crew_member_queue(crew_id,member_id,status,seq)')


def head(db, crew, member):
    # A later recipient holds a place, not the member slot, until hand_over.
    return db.execute("""SELECT q.* FROM crew_member_queue q
        LEFT JOIN crew_dispatches d ON d.source_id=q.receipt AND d.member_id=q.member_id AND d.crew_id=q.crew_id
        LEFT JOIN crew_messages m ON m.id=d.source_id
        WHERE q.crew_id=? AND q.member_id=? AND q.status='queued'
        AND NOT EXISTS (SELECT 1 FROM crew_decision_holds h WHERE h.crew_id=q.crew_id
            AND h.root_id=q.receipt AND h.member_id=q.member_id)
        AND (q.kind='direct' OR d.status='running' OR
            (d.status='queued' AND json_extract(coalesce(json_extract(m.metadata,'$.effective_recipients'),m.recipient_ids),'$[0]')=q.member_id))
        ORDER BY q.seq LIMIT 1""", (crew, member)).fetchone()


def epoch(db, cid):
    owner = db.execute('SELECT crew_id,member_id FROM crew_member_sessions WHERE conversation_id=?', (cid,)).fetchone()
    if owner:
        return db.execute('SELECT COALESCE(MAX(seq),0) FROM crew_member_queue WHERE crew_id=? AND member_id=?', tuple(owner)).fetchone()[0]
    return db.execute("SELECT COUNT(*) FROM messages WHERE conversation_id=? AND role='user'", (cid,)).fetchone()[0]


def enqueue(db, storage, crew, member, revision, kind, receipt, body, preview):
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True)
    row = db.execute('SELECT * FROM crew_member_queue WHERE crew_id=? AND member_id=? AND kind=? AND receipt=?',
                     (crew,member,kind,receipt)).fetchone()
    if row:
        if row['body'] and row['body'] != raw:
            raise ValueError('该排队请求编号已用于其他内容')
        return row
    if db.execute("SELECT COUNT(*) FROM crew_member_queue WHERE crew_id=? AND member_id=? AND status='queued'",
                  (crew,member)).fetchone()[0] >= 64:
        raise ValueError('成员队列已满，请稍后发送')
    seq = db.execute('''INSERT INTO crew_member_queue(crew_id,member_id,revision,kind,receipt,body,preview)
        VALUES(?,?,?,?,?,?,?)''',(crew,member,revision,kind,receipt,raw,preview[:160])).lastrowid
    # The takeover and its receipt commit together. A running step may finish.
    for wait in db.execute('''SELECT w.id FROM job_waits w JOIN crew_member_sessions s USING(conversation_id)
            WHERE s.crew_id=? AND s.member_id=? AND w.status IN ('registered','waiting','ready')''',(crew,member)).fetchall():
        db.execute("UPDATE job_waits SET status='cancelled',reason='成员收到新的人工指令',updated_at=? WHERE id=?",
                   (int(time.time()*1000),wait[0]))
        storage._sync_job_wait_message(db,wait[0])
    return db.execute('SELECT * FROM crew_member_queue WHERE seq=?',(seq,)).fetchone()


def queued_view(db, crew, member=None, *, include_content=False):
    columns = 'seq,member_id,kind,receipt,preview,status,error' + (',body' if include_content else '')
    rows = db.execute(f'''SELECT {columns} FROM crew_member_queue WHERE crew_id=?
        AND (? IS NULL OR member_id=?) AND status IN ('queued','failed') ORDER BY seq''',(crew,member,member)).fetchall()
    result = []
    for row in rows:
        item = {key:row[key] for key in ('seq','member_id','kind','receipt','preview','status','error')}
        if include_content:
            if row['kind'] == 'direct':
                body = json.loads(row['body'])
                item.update(content=body.get('display_message') or body.get('message') or '', attachments=body.get('attachments') or [])
            else:
                source = db.execute('SELECT content,attachments FROM crew_messages WHERE crew_id=? AND id=?',
                                    (crew,row['receipt'])).fetchone()
                if source:
                    item.update(content=source['content'], attachments=json.loads(source['attachments']))
        result.append(item)
    return result


def direct_receipt(storage, owner, body):
    key = body.get('request_id') or uuid.uuid4().hex
    if not isinstance(key,str) or len(key)>160:
        raise ValueError('请求编号无效')
    with storage._connect() as db:
        db.execute('BEGIN IMMEDIATE')
        from naiba.crew.sessions import check_revision
        check_revision(db, owner, None)
        row = enqueue(db, storage, owner['crew_id'], owner['member_id'], owner['revision'], 'direct',key,body,
                      str(body.get('display_message') or body.get('message') or '附件'))
        return dict(row)


class DirectDrain:
    """One short-lived worker; a claimed ticket and its Run commit in the same transaction."""
    def __init__(self, app):
        self.app = app
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.worker = None

    def kick(self):
        with self.lock:
            if self.worker or self.stop.is_set():
                return
            self.worker = threading.Thread(target=self.work, name='member-direct-queue', daemon=True)
            self.worker.start()

    def shutdown(self):
        self.stop.set()
        with self.lock:
            worker = self.worker
        if worker:
            worker.join(3)

    def work(self):
        try:
            while not self.stop.is_set():
                with self.lock, self.app.storage._connect() as db:
                    rows = db.execute("SELECT * FROM crew_member_queue WHERE kind='direct' AND status='queued' ORDER BY seq").fetchall()
                    if not rows:
                        self.worker = None
                        return
                for row in rows:
                    if self.stop.is_set():
                        return
                    with self.app.storage._connect() as db:
                        first = head(db,row['crew_id'],row['member_id'])
                        if not first or first['seq'] != row['seq']:
                            continue
                    body = json.loads(row['body'])
                    if self.app.storage.active_run(body['conversation_id']):
                        continue
                    try:
                        self.app.runs.submit_chat(body, member_ticket=row['seq'])
                    except ActiveRunError:
                        continue
                    except (ValueError, LookupError, RuntimeError) as exc:
                        with self.app.storage._connect() as db:
                            db.execute("UPDATE crew_member_queue SET status='failed',error=? WHERE seq=? AND status='queued'",
                                       (str(exc)[:240],row['seq']))
                self.stop.wait(.15)
        finally:
            with self.lock:
                if self.worker is threading.current_thread():
                    self.worker = None
