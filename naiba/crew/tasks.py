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
               'delivered', 'accepted', 'returned', 'failed', 'cancelled')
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
    dispatches = {row['source_id']: dict(row) for row in db.execute(
        'SELECT source_id,status,member_id FROM crew_dispatches WHERE crew_id=?', (crew_id,))}
    checkpoints = {row['root_id']: json.loads(row['position'])
                   for row in db.execute(
                       'SELECT k.root_id,k.position FROM crew_checkpoints k '
                       'JOIN crew_dispatches d ON d.source_id=k.root_id WHERE d.crew_id=?', (crew_id,))}
    roots = {}
    for row in db.execute('''SELECT id,seq,revision,content,recipient_ids FROM crew_messages
            WHERE crew_id=? AND kind='user' AND sender_id='user' ORDER BY seq''', (crew_id,)):
        if row['id'] in dispatches:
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
            actions.append({'seq': row['seq'], 'sender_id': row['sender_id'],
                            'recipient_ids': json.loads(row['recipient_ids'] or '[]'),
                            'metadata': meta})
    return revision, members, dispatches, checkpoints, roots, actions


def _participants(root, actions):
    """Members that own a task under this root: addressed ones plus handoff parties."""
    order = list(dict.fromkeys(root['recipient_ids']))
    for item in actions:
        if item['metadata'].get('root_message_id') != root['id']:
            continue
        if item['metadata'].get('action') not in ('assign', 'return', 'deliver', 'accept'):
            continue
        for mid in (item['sender_id'], *item['recipient_ids']):
            if mid and mid not in ('user', 'system') and mid not in order:
                order.append(mid)
    return order


def _facts(actions, root_id, member_id):
    """Derive the highest confirmed fact for one member under one root."""
    assigned = delivered = accepted = returned = failed = False
    for item in actions:
        meta = item['metadata']
        if meta.get('root_message_id') != root_id:
            continue
        action = meta.get('action')
        if action == 'assign' and member_id in item['recipient_ids']:
            assigned = True
        elif action == 'deliver' and item['sender_id'] == member_id:
            delivered = True
        elif action == 'accept' and member_id in item['recipient_ids']:
            accepted = True
        elif action == 'return' and member_id in item['recipient_ids']:
            returned = True
        elif meta.get('delivery_status') == 'failed' and meta.get('member_id') == member_id:
            failed = True
    if returned:
        return 'returned', '已退回，需重做'
    if accepted:
        return 'accepted', ''
    if delivered:
        return 'delivered', '等组长验收'
    if failed:
        return 'failed', ''
    if assigned:
        return 'assigned', ''
    return None, ''


def _current_member(position, recipients):
    """Root position 指向的「此刻真正在跑」的那位成员。

    收件人是**顺序**处理的（``_Turn.advance`` 逐个推进 ``index``），所以同一时刻
    只有一个成员占着这条 root。``mid`` 缺失时退回 ``recipients[index]``。
    """
    mid = str((position or {}).get('mid') or '')
    if mid:
        return mid
    index = (position or {}).get('index', 0)
    return recipients[index] if 0 <= index < len(recipients) else ''


def _status(dispatch, position, member_id, fact, recipients):
    """Resolve one task's state from the root position, which walks the recipient list in order.

    只有 ``position`` 指向的那位成员真正在跑。同一 root 里排在后面的收件人还没轮到，
    必须报 ``pending``（等前面成员交付），不能报 ``running``——否则任务投影会声称
    多名成员并发在跑，与真实执行（同一 root 只有一回 dispatch、一个 ``member_id``）
    以及 ``CrewRuntimeStatus.active_member_ids`` 对不上。
    """
    status, waiting = fact
    if status:
        return status, waiting
    if dispatch is None:
        return 'pending', '等前置交付'
    name = _ROOT_STATUS.get(dispatch['status'], dispatch['status'])
    index = (position or {}).get('index', 0)
    done_here = member_id in recipients and recipients.index(member_id) < index
    if done_here and name in ('running', 'waiting_approval', 'completed', 'waiting_user'):
        # 这位成员自己那一轮已经跑完（回复或派活），根任务还在推进别的成员。
        return 'delivered', ''
    if name == 'queued':
        return 'queued', '排队中'
    if name in ('running', 'waiting_approval'):
        current = _current_member(position, recipients)
        # 轮到本人才是真在跑；排在后面的还没接手，等前面交完才轮到。
        if current and member_id == current:
            return (name, '等你确认工具操作' if name == 'waiting_approval' else '成员正在处理')
        if current and member_id in recipients and recipients.index(member_id) > index:
            return 'pending', '等前面成员交付'
        if not current:
            return (name, '等你确认工具操作' if name == 'waiting_approval' else '成员正在处理')
    if member_id in recipients:
        return 'pending', '等成员接手'
    return 'pending', '等前置交付'


def project(db, crew_id):
    """Return ``{'root_summaries', 'tasks', 'runtime_cursor'}`` for one crew."""
    revision, members, dispatches, checkpoints, roots, actions = _load(db, crew_id)
    names = {m.get('member_id'): m.get('name') or m.get('member_id') for m in members}
    tasks, summaries = [], []
    for root_id, root in roots.items():
        dispatch = dispatches.get(root_id)
        position = checkpoints.get(root_id)
        run_id = (position or {}).get('rid') or ''
        rows = []
        for member_id in _participants(root, actions):
            fact = _facts(actions, root_id, member_id)
            status, waiting = _status(dispatch, position, member_id, fact, root['recipient_ids'])
            item = {'task_key': task_key(root_id, member_id), 'root_id': root_id,
                    'member_id': member_id, 'name': names.get(member_id, member_id),
                    'status': status, 'waiting_on': waiting}
            if status in ('running', 'waiting_approval') and run_id:
                item['run_id'] = run_id
            rows.append(item)
        tasks.extend(rows)
        counts = {key: sum(1 for r in rows if r['status'] == key) for key in TASK_STATES}
        summaries.append({'root_id': root_id, 'seq': root['seq'], 'revision': root['revision'],
                          'total': len(rows), 'status': _ROOT_STATUS.get((dispatch or {}).get('status'), 'pending'),
                          # 契约 CrewRootSummary 声明了 tasks（逐项任务），前端汇总卡展开就用它：
                          # 不补这一项，展开后只能是空列表（曾经就是靠读不存在的字段静默空转）。
                          'counts': counts, 'tasks': rows})
    summaries.sort(key=lambda s: s['seq'])
    cursor = digest([[s['root_id'], s['status'], s['revision'],
                      [[t['member_id'], t['status'], t['waiting_on']] for t in tasks
                       if t['root_id'] == s['root_id']]] for s in summaries])
    return {'root_summaries': summaries, 'tasks': tasks, 'runtime_cursor': cursor}


def active_tasks(tasks):
    return [t for t in tasks if t['status'] in ACTIVE_TASK_STATES]


def page(storage, crew_id, root_id=None, bucket=None, cursor=None, limit=20):
    """Server-side paging over the projection. Counts are per status bucket, not per page."""
    limit = max(1, min(int(limit or 20), 100))
    with storage._connect() as db:
        data = project(db, crew_id)
    tasks = data['tasks']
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
    _, _, _, _, roots, actions = _load(db, crew_id)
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
    active = db.execute("SELECT 1 FROM crew_dispatches WHERE crew_id=? AND status IN ('queued','running','waiting_approval') LIMIT 1",
                        (crew_id,)).fetchone()
    if active:
        return '仍有任务在运行或排队，完成或取消后再试'
    if db.execute("SELECT 1 FROM crew_checkpoints k JOIN crew_dispatches d ON d.source_id=k.root_id "
                  "WHERE d.crew_id=? AND k.inflight!='' LIMIT 1", (crew_id,)).fetchone():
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
            'active_runs': db.execute("SELECT count(*) FROM crew_dispatches WHERE crew_id=? AND status IN ('queued','running','waiting_approval')", (crew_id,)).fetchone()[0],
            'pending_approvals': db.execute("SELECT count(*) FROM crew_approvals WHERE crew_id=? AND status='pending'", (crew_id,)).fetchone()[0],
        }
        store_rows = {'blocked': crew_busy(db, crew_id)}
    return {'summary': {**counts, **store_rows}}
