"""Stable, host-owned ordinary Chat sessions for crew members."""
import json
import time
import uuid

from naiba.crew.runtime_member import MemberError, resolve_member
from naiba.crew.store import CrewConflict
from naiba.storage.crews_runtime import DispatchLedger


KIND = 'crew_member'


def migrate(db):
    db.execute('''CREATE TABLE IF NOT EXISTS crew_member_sessions (
        crew_id TEXT NOT NULL REFERENCES crews(id), member_id TEXT NOT NULL,
        conversation_id TEXT NOT NULL UNIQUE REFERENCES conversations(id), revision INTEGER NOT NULL,
        PRIMARY KEY(crew_id,member_id))''')


def current_member(crew, mid):
    member = next((m for m in crew['members'] if m['member_id'] == mid), None)
    if member is None:
        raise LookupError('该成员不属于当前协作对话')
    return member


def bind(service, cid, mid, expected_revision=None):
    store = service.store
    # Bind membership, conversation creation and registration in one write transaction.
    with service.app.config.lock, store.storage._connect() as db:
        db.execute('BEGIN IMMEDIATE')
        crew = store._crew(db, cid)
        member = current_member(crew, mid)
        if expected_revision is not None and not store.policy_edits_only(db, cid, expected_revision, crew['revision']):
            raise CrewConflict('成员版本已更新，请重新派活')
        row = db.execute('SELECT conversation_id,revision FROM crew_member_sessions WHERE crew_id=? AND member_id=?',
                         (cid, mid)).fetchone()
        conversation_id = row[0] if row else uuid.uuid4().hex
        if not row or row[1] != crew['revision']:
            agent = service.app.config.get_agent(mid)
            if not agent or agent.get('id') != mid:
                raise ValueError('成员 Agent 已不存在')
            skills = json.dumps({'mode':'exclusive','skill_ids':agent.get('skill_ids') or []})
            cap = member['model_capabilities'].get('supports_images')
            capability = int(cap) if isinstance(cap, bool) else -1
            if row:
                if store.storage._active_top_level_run_id(db, conversation_id):
                    raise CrewConflict('成员仍有在途 Run，稍后重新绑定')
                # Re-bake from the new agent scope, never the legacy all-tools fallback.
                from naiba.run.session import new_session_tool_ids
                tools = new_session_tool_ids(service.app, agent)
                db.execute('''UPDATE conversations SET provider_id=?,model_key=?,model_name=?,enabled_tool_ids=?,
                    chat_supports_images=?,skill_policy=?,permission_mode=?,reasoning_effort=? WHERE id=?''',
                    (member['provider_id'],member['model_key'],member['model_name'],json.dumps(tools),capability,skills,
                     member['permission_mode'],member['reasoning_effort'],conversation_id))
                db.execute('UPDATE crew_member_sessions SET revision=? WHERE conversation_id=?',(crew['revision'],conversation_id))
            else:
                now = time.time_ns()//1_000_000
                db.execute('''INSERT INTO conversations(id,title,conv_kind,title_customized,agent_id,provider_id,model_key,
                    model_name,permission_mode,reasoning_effort,chat_supports_images,skill_policy,created_at,updated_at)
                    VALUES(?,?,?,1,?,?,?,?,?,?,?,?,?,?)''', (conversation_id, member['name'], KIND, mid, member['provider_id'],
                    member['model_key'], member['model_name'], member['permission_mode'], member['reasoning_effort'],capability,skills,now,now))
                db.execute('INSERT INTO crew_member_sessions VALUES(?,?,?,?)',(cid,mid,conversation_id,crew['revision']))
    return {'crew_id':cid,'member_id':mid,'conversation_id':conversation_id}


def validate_submit(app, conversation, body, goal_spec, dispatch=None):
    service = app.crews
    with service.store.storage._connect() as db:
        owner = db.execute('SELECT * FROM crew_member_sessions WHERE conversation_id=?',(conversation['id'],)).fetchone()
        if not owner:
            raise ValueError('缺少成员会话归属')
        owner = dict(owner)
        crew = service.store._crew(db,owner['crew_id'])
        if dispatch and service.store.policy_edits_only(db, owner['crew_id'], dispatch['revision'], crew['revision']):
            crew = service.store._crew(db, owner['crew_id'], dispatch['revision'])
            owner['revision'] = dispatch['revision']
    member = current_member(crew,owner['member_id'])
    if goal_spec is not None or owner['revision'] != crew['revision']:
        raise ValueError('成员会话不支持 GOAL 或需要重新绑定')
    if any(conversation[k] != member[k] or (body.get(k) and body[k] != member[k])
           for k in ('agent_id','provider_id','model_key','model_name')):
        raise ValueError('成员身份和模型由当前组队配置绑定')
    try:
        resolve_member(app, DispatchLedger(service.store), crew, member)
    except MemberError as exc:
        raise ValueError(str(exc)) from exc
    return {**owner, 'permission_mode':member['permission_mode'], 'reasoning_effort':member['reasoning_effort'],
            'ask_before_execute':crew['rules']['ask_before_execute']}


def is_member(db, conversation_id):
    return bool(db.execute('SELECT 1 FROM crew_member_sessions WHERE conversation_id=?', (conversation_id,)).fetchone())


def check_revision(db, owner, dispatch):
    row = db.execute('''SELECT c.revision, s.revision FROM crew_member_sessions s JOIN crews c ON c.id=s.crew_id
        WHERE s.conversation_id=? AND s.crew_id=? AND s.member_id=?''',
        (owner['conversation_id'],owner['crew_id'],owner['member_id'])).fetchone()
    from naiba.crew.store import CrewStore
    if not row or not (dispatch and CrewStore.policy_edits_only(db, owner['crew_id'], owner['revision'], row[0])
                       or tuple(row) == (owner['revision'], owner['revision'])):
        raise ValueError('成员版本已更新，请重新打开成员会话')
    if dispatch:
        admitted = db.execute('''SELECT 1 FROM crew_run_bindings b JOIN crew_model_calls m USING(run_id)
            JOIN crew_dispatches d ON d.source_id=m.root_id AND d.member_id=b.member_id
            JOIN crew_checkpoints p ON p.root_id=m.root_id AND p.member_id=b.member_id
            LEFT JOIN crew_pauses cp ON cp.crew_id=b.crew_id
            WHERE b.run_id=? AND b.crew_id=? AND b.revision=? AND b.member_id=? AND b.source_message_id=?
            AND m.sent=1 AND p.inflight=b.run_id AND COALESCE(cp.paused,0)=0''',
            (dispatch['run_id'],owner['crew_id'],owner['revision'],owner['member_id'],dispatch['source_message_id'])).fetchone()
        if not admitted:
            raise ValueError('群任务未获准执行或已暂停')


def dispatch_denial(app, dispatch, cancel):
    if cancel.is_set():
        return '群任务已停止'
    try:
        with app.storage._connect() as db:
            check_revision(db, dispatch, dispatch)
            if db.execute("SELECT 1 FROM crew_inputs WHERE root_id=? AND consumed_by=''", (dispatch['root_id'],)).fetchone():
                return '群任务已有新插话'
    except ValueError as exc:
        return str(exc)
    return ''


def mirror_input(db, owner, rid, content, attachments):
    from naiba.crew.context import _public_row
    from naiba.storage.crews_runtime import in_transaction
    store = in_transaction(db)
    text = _public_row(dict(sender_id='user',seq=0,kind='user',content=content,attachments=attachments))['content']
    decision = db.execute("""SELECT d.message_id FROM crew_member_queue q JOIN crew_decisions d
        ON d.crew_id=q.crew_id AND d.request_id=q.receipt WHERE q.run_id=? AND q.kind='direct'""", (rid,)).fetchone()
    if decision:
        store.bind_run(db,owner['crew_id'],owner['revision'],owner['member_id'],decision[0],rid)
        return
    source = store.append_message(owner['crew_id'],request_id='member-input:'+rid,kind='user',sender_id='user',
        recipient_ids=[owner['member_id']],content=text,revision=owner['revision'],transaction_started=True,
        metadata={'delivery_status':'member_chat','conversation_id':owner['conversation_id']})
    store.bind_run(db,owner['crew_id'],owner['revision'],owner['member_id'],source['id'],rid)


def mirror_reply(db, owner, rid, content, route_content=None):
    from naiba.storage.crews_runtime import in_transaction
    row = db.execute('SELECT source_message_id FROM crew_run_bindings WHERE run_id=? AND crew_id=? AND member_id=?',
                     (rid,owner['crew_id'],owner['member_id'])).fetchone()
    if row:
        from naiba.crew.runtime_member import control, MemberError
        from naiba.crew.store import encoded
        try:
            action = control(route_content if route_content is not None else content)
        except MemberError:
            action = None
        if action and action['crew_action'] in ('assign','return','transfer'):
            root = row[0]
            db.execute("INSERT OR IGNORE INTO crew_dispatches(source_id,member_id,crew_id,status) VALUES(?,?,?,'running')",
                       (root,owner['member_id'],owner['crew_id']))
            position = {'stage':'route','index':0,'mid':owner['member_id'],'source':root,'remaining':12,
                        'returned':[],'failed':False,'waiting_user':False,'reply':json.dumps(action,ensure_ascii=False),'rid':rid}
            db.execute('INSERT OR IGNORE INTO crew_checkpoints(root_id,member_id,position) VALUES(?,?,?)',
                       (root,owner['member_id'],encoded(position)))
            db.execute('INSERT OR IGNORE INTO crew_model_calls(run_id,root_id,sent) VALUES(?,?,1)',(rid,root))
            return
        in_transaction(db).append_message(owner['crew_id'],request_id='member-reply:'+rid,kind='assistant',
            sender_id=owner['member_id'],recipient_ids=['user'],content=content,revision=owner['revision'],
            source_message_id=row[0],run_id=rid,metadata={'delivery_status':'completed'},transaction_started=True)


def default_floor(store, cid, mid):
    # Default context starts after the member's latest native session boundary.
    with store.storage._connect() as db:
        row = db.execute("""SELECT m.created_at FROM messages m JOIN crew_member_sessions s ON s.conversation_id=m.conversation_id
            WHERE s.crew_id=? AND s.member_id=? AND json_extract(m.metadata,'$.session_start') IS NOT NULL
            ORDER BY m.created_at DESC,m.rowid DESC LIMIT 1""",(cid,mid)).fetchone()
        return db.execute('SELECT COALESCE(MAX(seq),0) FROM crew_messages WHERE crew_id=? AND created_at<=?',
                          (cid,row[0])).fetchone()[0] if row else 0


def history_tool(storage, name, args, ctx):
    """Keep history tools on the public text projection when a crew member invokes them."""
    from naiba.crew.context import CrewContext
    from naiba.crew.store import CrewStore
    current = str((ctx or {}).get('conversation_id') or '')
    target = str(args.get('conversation_id') or '')
    with storage._connect() as db:
        owner = db.execute('SELECT crew_id, member_id FROM crew_member_sessions WHERE conversation_id=?',(current,)).fetchone()
        if not owner:
            if target and is_member(db,target):
                return False, '成员历史仅在所属协作对话内读取'
            return None
        if target and target != current:
            return False, '成员只能读取本组公开历史'
        if name == 'find_conversations':
            return True, '本组公开历史可用 recall_history 查词、read_conversation 按序号读。当前会话 id='+current
        source = db.execute('''SELECT source_message_id FROM crew_run_bindings WHERE crew_id=? AND member_id=?
            AND run_id=?''',(*owner,(ctx or {}).get('run_id',''))).fetchone()
    if not source:
        return False, '此调用没有可核对的群任务来源'
    query = str(args.get('query') or '').strip() if name=='recall_history' else ''
    if name == 'recall_history' and not query:
        return False, 'query 不能为空'
    context = CrewContext(CrewStore(storage),owner[0],owner[1],source[0])
    try:
        start = max(0,int(args.get('start') or 1)-1) if name=='read_conversation' else 0
        count = max(1,min(50,int(args.get('count') or args.get('max_results') or 10)))
        return True, json.dumps(context.history(query=query,after_seq=start,limit=count),ensure_ascii=False)
    except (ValueError, TypeError) as exc:
        return False, str(exc)


def recent_public(store, owner):
    from naiba.crew.context import _public_row
    cid = owner['crew_id']
    floor = default_floor(store,cid,owner['member_id'])
    rows = store.context_rows(cid,store.context_last_seq(cid),floor,newest=True,limit=8)
    lines = []
    for row in rows:
        view = _public_row(row)
        lines.append(f"#{view['seq']} {view['sender_id']}: {view['content'][:1200]}")
    return '\n'.join(reversed(lines))
