"""Read-only task projection and management-side summaries for crew conversations."""
from __future__ import annotations

import json

from naiba.crew.store import digest


_ROOT_STATUS = {
    'queued': 'queued', 'running': 'running', 'waiting_approval': 'waiting_approval',
    'completed': 'completed', 'failed': 'failed', 'interrupted': 'interrupted',
    'waiting_user': 'waiting_user',
}

TASK_STATES = ('pending', 'queued', 'assigned', 'running', 'waiting_approval',
               'completed', 'waiting_user', 'delivered', 'accepted', 'returned', 'failed', 'cancelled')
ACTIVE_TASK_STATES = ('queued', 'running', 'waiting_approval')
ACTIVE_RUN_STATES = ('queued', 'running', 'waiting_approval')


def task_key(root_id: str, member_id: str) -> str:
    return f'{root_id}:{member_id}'


def _load(db, crew_id):
    crew = db.execute('SELECT revision FROM crews WHERE id=?', (crew_id,)).fetchone()
    if crew is None:
        raise LookupError('协作对话不存在')
    revision = crew[0]
    member_row = db.execute('SELECT members FROM crew_revisions WHERE crew_id=? AND revision=?',
                            (crew_id, revision)).fetchone()
    members = json.loads(member_row[0]) if member_row else []
    # 一个 root 现在有多个成员段：按 (root, member) 存，不能再用 source_id 当键。
    dispatches = {(row['source_id'], row['member_id']): dict(row) for row in db.execute(
        'SELECT source_id,member_id,status FROM crew_dispatches WHERE crew_id=?', (crew_id,))}
    checkpoints = {(row['root_id'], row['member_id']): json.loads(row['position'])
                   for row in db.execute(
                       'SELECT k.root_id,k.member_id,k.position FROM crew_checkpoints k '
                       'JOIN crew_dispatches d ON d.source_id=k.root_id AND d.member_id=k.member_id '
                       'WHERE d.crew_id=?', (crew_id,))}
    root_status = {row[0]: row[1] for row in db.execute(
        'SELECT root_id,status FROM crew_root_status WHERE crew_id=?', (crew_id,))}
    roots = {}
    dispatched_roots = {key[0] for key in dispatches}
    for row in db.execute('''SELECT id,seq,revision,content,
            coalesce(json_extract(metadata,'$.effective_recipients'),recipient_ids) AS recipient_ids FROM crew_messages
            WHERE crew_id=? AND ((kind='user' AND sender_id='user') OR
            (kind='handoff' AND json_extract(metadata,'$.work.item') IS NOT NULL)) ORDER BY seq''', (crew_id,)):
        if row['id'] in dispatched_roots:
            roots[row['id']] = {'id': row['id'], 'seq': row['seq'], 'revision': row['revision'],
                                'content': row['content'],
                                'recipient_ids': json.loads(row['recipient_ids'])}
    actions = []
    for row in db.execute('''SELECT id,seq,sender_id,recipient_ids,metadata,source_message_id,kind
            FROM crew_messages WHERE crew_id=? AND (kind IN ('handoff','review','system')
            OR metadata LIKE '%"action"%' OR metadata LIKE '%"delivery_status"%') ORDER BY seq''',
            (crew_id,)):
        meta = json.loads(row['metadata'] or '{}')
        if meta.get('root_message_id') or meta.get('action') or meta.get('delivery_status') == 'failed':
            actions.append({'id': row['id'], 'source_message_id': row['source_message_id'], 'seq': row['seq'], 'sender_id': row['sender_id'],
                            'recipient_ids': json.loads(row['recipient_ids'] or '[]'),
                            'metadata': meta})
    return revision, members, dispatches, checkpoints, root_status, roots, actions


def _participants(root, actions):
    """Members that own a task under this root: addressed ones plus handoff parties."""
    order = list(dict.fromkeys(root['recipient_ids']))
    for item in actions:
        if item['metadata'].get('root_message_id') != root['id']:
            continue
        if item['metadata'].get('action') not in ('assign', 'return', 'deliver', 'accept', 'transfer'):
            continue
        for mid in (item['sender_id'], *item['recipient_ids']):
            if mid and mid not in ('user', 'system') and mid not in order:
                order.append(mid)
    return order


def _facts(actions, root_id, member_id):
    """Derive the highest confirmed fact for one member under one root."""
    delivery = None
    state = None
    for item in actions:
        meta = item['metadata']
        if meta.get('root_message_id') != root_id:
            continue
        action = meta.get('action')
        if action == 'assign' and member_id in item['recipient_ids']:
            delivery, state = None, 'assigned'
        elif action == 'deliver' and item['sender_id'] == member_id:
            delivery, state = item['id'], 'delivered'
        elif (action in ('accept','return') and delivery and item['source_message_id'] == delivery
              and member_id in item['recipient_ids']):
            state = 'accepted' if action == 'accept' else 'returned'
        elif meta.get('delivery_status') == 'failed' and meta.get('member_id') == member_id:
            state = 'failed'
    if state:
        return state, {'returned':'已退回，需重做','delivered':'等组长验收'}.get(state,'')
    return None, ''


# 每个成员段自己的状态就是「这位成员此刻在干什么」，不再从 root 的位置推断。
_SEGMENT_STATUS = {
    'running': ('running', '成员正在处理'),
    'waiting_approval': ('waiting_approval', '等你确认工具操作'),
    'completed': ('completed', ''),
    'waiting_user': ('waiting_user', '等你回复'),
    'failed': ('failed', ''),
    'interrupted': ('cancelled', ''),
}


def _status(segment, position, fact, root_status='running'):
    """Resolve one (root, member) task's state from its own segment.

    每个收件人都有独立的段：正在跑的段报 ``running``，已经跑完的段报
    ``completed``（明确交付才报 ``delivered``），还没接手的占位段报 ``pending``（等前面成员交付）或
    ``queued``（整条根任务还在排队）。同一 root 里不会出现两位成员同时 running。
    """
    state, waiting = fact
    if state:
        return state, waiting
    if segment is None:
        return 'pending', '等前置交付'
    name = (segment or {}).get('status', '')
    if name == 'queued':
        # 占位段：还没接过这一棒。根任务自己在排队时就是「排队中」，
        # 根任务已经在跑时说明它在等前面那位交付。
        return ('queued', '排队中') if root_status == 'queued' else ('pending', '等前面成员交付')
    return _SEGMENT_STATUS.get(name, ('pending', '等成员接手'))


def project(db, crew_id):
    """Return ``{'root_summaries', 'tasks', 'runtime_cursor'}`` for one crew."""
    revision, members, dispatches, checkpoints, root_status, roots, actions = _load(db, crew_id)
    names = {m.get('member_id'): m.get('name') or m.get('member_id') for m in members}
    by_root = {}
    for action in actions:
        by_root.setdefault(action['metadata'].get('root_message_id'), []).append(action)
    tasks, summaries = [], []
    for root_id, root in roots.items():
        root_actions = by_root.get(root_id, ())
        dispatch_status = root_status.get(root_id, 'pending')
        rows = []
        for member_id in _participants(root, root_actions):
            segment = dispatches.get((root_id, member_id))
            position = checkpoints.get((root_id, member_id))
            fact = _facts(root_actions, root_id, member_id)
            status, waiting = _status(segment, position, fact, dispatch_status)
            item = {'task_key': task_key(root_id, member_id), 'root_id': root_id,
                    'member_id': member_id, 'name': names.get(member_id, member_id),
                    'status': status, 'waiting_on': waiting}
            run_id = (position or {}).get('rid') or ''
            if status in ('running', 'waiting_approval') and run_id:
                item['run_id'] = run_id
            rows.append(item)
        tasks.extend(rows)
        counts = {key: sum(1 for r in rows if r['status'] == key) for key in TASK_STATES}
        summaries.append({'root_id': root_id, 'seq': root['seq'], 'revision': root['revision'],
                          'total': len(rows), 'status': _ROOT_STATUS.get(dispatch_status, 'pending'),
                          # 契约 CrewRootSummary 声明了 tasks（逐项任务），前端汇总卡展开就用它：
                          # 不补这一项，展开后只能是空列表（曾经就是靠读不存在的字段静默空转）。
                          'counts': counts, 'tasks': rows})
    # A revision replaces only its predecessor, never another item in the batch.
    replaced = {row[0] for row in db.execute("""SELECT old.id FROM crew_messages new
        JOIN crew_messages old ON old.id=json_extract(new.metadata,'$.work.predecessor')
        WHERE new.crew_id=? AND old.crew_id=new.crew_id AND old.revision=new.revision
        AND old.seq < new.seq AND old.sender_id=new.sender_id
        AND new.kind='handoff' AND old.kind='handoff'
        AND json_extract(new.metadata,'$.action')='assign' AND json_extract(old.metadata,'$.action')='assign'
        AND json_extract(new.metadata,'$.work.batch')=json_extract(old.metadata,'$.work.batch')
        AND json_extract(new.metadata,'$.work.item')=json_extract(old.metadata,'$.work.item')""", (crew_id,))}
    for task in tasks:
        if task['root_id'] in replaced:
            task['superseded'] = True
    summaries = [summary for summary in summaries if summary['root_id'] not in replaced]
    summaries.sort(key=lambda s: s['seq'])
    cursor = digest([[s['root_id'], s['status'], s['revision'],
                      [[t['member_id'], t['status'], t['waiting_on']] for t in s['tasks']]] for s in summaries])
    return {'root_summaries': summaries, 'tasks': tasks, 'runtime_cursor': cursor}


def active_tasks(tasks):
    return [t for t in tasks if not t.get('superseded') and t['status'] in ACTIVE_TASK_STATES]


def page(storage, crew_id, root_id=None, bucket=None, cursor=None, limit=20):
    """Server-side paging over the projection. Counts are per status bucket, not per page."""
    limit = max(1, min(int(limit or 20), 100))
    with storage._connect() as db:
        data = project(db, crew_id)
    tasks = [t for t in data['tasks'] if root_id or not t.get('superseded')]
    if root_id:
        tasks = [t for t in tasks if t['root_id'] == root_id]
    buckets = {key: sum(1 for t in tasks if t['status'] == key) for key in TASK_STATES}
    if bucket:
        tasks = [t for t in tasks if t['status'] == bucket]
    order = {s['root_id']: i for i, s in enumerate(data['root_summaries'])}
    tasks.sort(key=lambda t: (order.get(t['root_id'], 0), t['task_key']))
    start = 0
    if cursor:
        ids = [t['task_key'] for t in tasks]
        if cursor in ids:
            start = ids.index(cursor) + 1
    window = tasks[start:start + limit]
    has_more = start + limit < len(tasks)
    return {'tasks': window, 'buckets': buckets, 'total': len(tasks),
            'next_cursor': window[-1]['task_key'] if window and has_more else '',
            'runtime_cursor': data['runtime_cursor']}


def detail(db, crew_id, key):
    """One task plus the handoff facts that produced its state, and its artifacts."""
    if ':' not in key:
        raise ValueError('任务标识无效')
    root_id, member_id = key.split(':', 1)
    data = project(db, crew_id)
    task = next((t for t in data['tasks'] if t['task_key'] == key), None)
    if task is None:
        raise LookupError('任务不属于此协作对话')
    _, _, _, _, _, roots, actions = _load(db, crew_id)
    facts = []
    for item in actions:
        meta = item['metadata']
        if meta.get('root_message_id') != root_id:
            continue
        if member_id not in item['recipient_ids'] and item['sender_id'] != member_id:
            continue
        facts.append({'action': meta.get('action') or ('failed' if meta.get('delivery_status') == 'failed' else ''),
                      'sender_id': item['sender_id'], 'recipient_ids': item['recipient_ids'],
                      'note': meta.get('delivery_note') or '', 'seq': item['seq']})
    artifacts = [dict(row) for row in db.execute('''SELECT a.id,a.name,a.kind
        FROM crew_artifacts a JOIN crew_output_runs r ON r.run_id=a.run_id AND r.conversation_id=a.conversation_id
        JOIN crew_run_bindings b ON b.run_id=r.run_id
        WHERE a.crew_id=? AND b.member_id=? AND r.task_id=? ORDER BY a.id DESC LIMIT 40''',
        (crew_id, member_id, root_id))]
    return {'task': task, 'facts': facts,
            'root_excerpt': (roots.get(root_id) or {}).get('content', '')[:400],
            'artifacts': artifacts}


def crew_busy(db, crew_id):
    """Any in-flight run for this crew, regardless of which root it belongs to."""
    active = db.execute("""SELECT 1 FROM crew_root_status WHERE crew_id=?
        AND status IN ('queued','running','waiting_approval') LIMIT 1""", (crew_id,)).fetchone()
    if active:
        return '仍有任务在运行或排队，完成或取消后再试'
    if db.execute("SELECT 1 FROM crew_checkpoints k JOIN crew_dispatches d ON d.source_id=k.root_id "
                  "AND d.member_id=k.member_id WHERE d.crew_id=? AND k.inflight!='' LIMIT 1", (crew_id,)).fetchone():
        return '有成员正在收尾当前步骤，稍后再试'
    pending = db.execute("SELECT count(*) FROM crew_approvals WHERE crew_id=? AND status='pending'",
                         (crew_id,)).fetchone()[0]
    if pending:
        return '还有工具操作等你确认，先处理完再试'
    running = db.execute("SELECT 1 FROM crew_member_queue WHERE crew_id=? AND status='queued' LIMIT 1",
                         (crew_id,)).fetchone()
    if running:
        return '成员队列里还有排队指令，先处理完再试'
    return ''


def summary(storage, crew_id):
    """What a delete/archive dialog must disclose before the user confirms."""
    store_rows = {}
    with storage._connect() as db:
        if not db.execute('SELECT 1 FROM crews WHERE id=?', (crew_id,)).fetchone():
            raise LookupError('协作对话不存在')
        counts = {
            'messages': db.execute('SELECT count(*) FROM crew_messages WHERE crew_id=?', (crew_id,)).fetchone()[0],
            'member_sessions': db.execute('SELECT count(*) FROM crew_member_sessions WHERE crew_id=?', (crew_id,)).fetchone()[0],
            'artifacts': db.execute('SELECT count(*) FROM crew_artifacts WHERE crew_id=?', (crew_id,)).fetchone()[0],
            'uploads': db.execute('SELECT count(*) FROM crew_uploads WHERE crew_id=?', (crew_id,)).fetchone()[0],
            'active_runs': db.execute("SELECT count(*) FROM crew_root_status WHERE crew_id=? AND status IN ('queued','running','waiting_approval')", (crew_id,)).fetchone()[0],
            'pending_approvals': db.execute("SELECT count(*) FROM crew_approvals WHERE crew_id=? AND status='pending'", (crew_id,)).fetchone()[0],
        }
        store_rows = {'blocked': crew_busy(db, crew_id)}
    return {'summary': {**counts, **store_rows}}
