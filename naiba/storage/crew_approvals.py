"""Durable, source-bound crew approvals. A decision is never a dispatch."""
import json
import time

from naiba.crew.store import CrewConflict, CrewStore, encoded


def now_ms():
    return time.time_ns() // 1_000_000


def migrate_approvals(db):
    db.execute('''CREATE TABLE IF NOT EXISTS crew_approvals (
        id TEXT PRIMARY KEY, crew_id TEXT NOT NULL, card_message_id TEXT NOT NULL UNIQUE,
        source_message_id TEXT NOT NULL, member_id TEXT NOT NULL, revision INTEGER NOT NULL,
        run_id TEXT NOT NULL UNIQUE REFERENCES crew_run_bindings(run_id), root_id TEXT NOT NULL,
        proposal_digest TEXT NOT NULL, frozen TEXT NOT NULL, trial TEXT, baseline TEXT NOT NULL,
        status TEXT NOT NULL, choice TEXT NOT NULL DEFAULT '', request_id TEXT,
        expires_at INTEGER NOT NULL, public TEXT NOT NULL,
        UNIQUE(crew_id,request_id),
        FOREIGN KEY(crew_id,card_message_id) REFERENCES crew_messages(crew_id,id),
        FOREIGN KEY(crew_id,source_message_id) REFERENCES crew_messages(crew_id,id),
        FOREIGN KEY(crew_id,root_id) REFERENCES crew_messages(crew_id,id))''')
    db.execute('CREATE INDEX IF NOT EXISTS idx_crew_approval_state ON crew_approvals(crew_id,status,expires_at)')


def lookup(db, crew_id, approval_id):
    row = db.execute('SELECT * FROM crew_approvals WHERE crew_id=? AND id=?', (crew_id, approval_id)).fetchone()
    if row is None:
        raise LookupError('工具确认卡不属于本会话')
    return row


def reply(db, row):
    msg = db.execute('SELECT * FROM crew_messages WHERE crew_id=? AND id=?',
                     (row['crew_id'], row['card_message_id'])).fetchone()
    return {'approval': json.loads(row['public']), 'message': CrewStore._message(msg)}


def publish(db, row, status, *, choice=None, request_id=None, **fields):
    card = json.loads(row['public'])
    card.update(fields, status=status)
    if status != 'pending':
        card['choices'] = []
    if choice:
        card.update(choice=choice, decided_by='user', decided_at=now_ms())
    data = encoded(card)
    db.execute('''UPDATE crew_approvals SET status=?,public=?,choice=COALESCE(?,choice),
                  request_id=COALESCE(?,request_id) WHERE id=?''',
               (status, data, choice, request_id, row['id']))
    db.execute("UPDATE crew_messages SET metadata=json_set(metadata,'$.approval',json(?)) WHERE id=?",
               (data, row['card_message_id']))


def expire_approvals(db, crew_id):
    current = db.execute('SELECT revision FROM crews WHERE id=?', (crew_id,)).fetchone()
    if not current:
        return
    now = now_ms()
    rows = db.execute('''SELECT * FROM crew_approvals WHERE crew_id=? AND status IN ('pending','approved')
        AND (expires_at<=? OR revision!=?)''', (crew_id, now, current[0])).fetchall()
    for row in rows:
        if row['expires_at'] <= now or not CrewStore.policy_edits_only(db, crew_id, row['revision'], current[0]):
            publish(db, row, 'expired', detail='确认已超时或成员版本已变更，请重新提案。')


def invalidate_approvals(db, crew_id):
    """Call inside the pause/interjection write transaction, before releasing the crew guard."""
    rows = db.execute("SELECT * FROM crew_approvals WHERE crew_id=? AND status IN ('pending','approved')",
                      (crew_id,)).fetchall()
    for row in rows:
        publish(db, row, 'invalidated', detail='原授权已失效，请按新的要求重新提案。')


def check_binding(db, crew_id, revision, source_id, member_id, run_id, *, proposing):
    row = db.execute('''SELECT c.root_id,d.status,g.revision FROM crew_run_bindings b
        JOIN crew_model_calls c ON c.run_id=b.run_id
        JOIN crew_dispatches d ON d.source_id=c.root_id AND d.member_id=b.member_id
        JOIN crews g ON g.id=b.crew_id JOIN crew_messages s ON s.crew_id=b.crew_id AND s.id=b.source_message_id
        WHERE b.crew_id=? AND b.revision=? AND b.source_message_id=? AND b.member_id=? AND b.run_id=?
        AND NOT g.archived AND g.status!='paused' AND d.crew_id=b.crew_id
        AND s.revision=b.revision AND c.sent=1 AND d.status IN ('running','waiting_approval')
        AND NOT EXISTS(SELECT 1 FROM crew_pauses p WHERE p.crew_id=b.crew_id AND p.paused=1)
        AND NOT EXISTS(SELECT 1 FROM crew_decision_holds h WHERE h.crew_id=b.crew_id
            AND h.root_id=c.root_id AND h.member_id=b.member_id)
        AND NOT EXISTS(SELECT 1 FROM crew_inputs i WHERE i.root_id=c.root_id AND i.consumed_by='')''',
                     (crew_id, revision, source_id, member_id, run_id)).fetchone()
    if not row or (proposing and row['status'] != 'running') or not CrewStore.policy_edits_only(db, crew_id, revision, row['revision']):
        raise CrewConflict('成员运行、来源消息或当前授权已失效')
    return row['root_id']


def job_owner(crew_id):
    return 'crew-job:' + crew_id


def ensure_job_owner(db, crew_id):
    # JobRegistry requires a conversations FK. A private, non-main/non-aux anchor
    # neither appears in chat history nor gets collected with old aux tabs.
    owner = job_owner(crew_id)
    now = now_ms()
    db.execute('''INSERT INTO conversations(id,title,conv_kind,created_at,updated_at)
        VALUES(?, '协作后台任务','crew_job',?,?) ON CONFLICT(id) DO NOTHING''', (owner, now, now))
    if db.execute('SELECT conv_kind FROM conversations WHERE id=?', (owner,)).fetchone()[0] != 'crew_job':
        raise CrewConflict('后台任务归属不匹配')
