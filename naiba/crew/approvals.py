"""One immutable tool proposal per member call; only the crew worker may dispatch it."""
import json
from pathlib import Path

from naiba.comfyui.client import normalize_base_url
from naiba.crew.approvals_tools import available, prepare, tool_hint, write_path
from naiba.crew.runtime_member import MemberError, resolve_member
from naiba.crew.store import CrewConflict, digest, encoded, request_key
from naiba.storage import crew_approvals as journal
from naiba.storage.crews_runtime import DispatchLedger, in_transaction


TTL_MS = 15 * 60 * 1000


class CrewApprovals:
    def __init__(self, app, store):
        self.app = app
        self.store = store
        self.connect = store.storage._connect
        self.ledger = DispatchLedger(store)

    def _baseline(self, crew_id, revision, member_id, tool):
        crew = self.store.get_crew(crew_id, revision)
        member = next((m for m in crew['members'] if m['member_id'] == member_id), None)
        if not member:
            raise CrewConflict('成员不属于此版本')
        app = self.app
        with app.config.lock:
            agent, _, _ = resolve_member(app, self.ledger, crew, member)
            tools = available(app, agent, member)
            mode = member['permission_mode']
            if app.config.data.get('permission_mode') == 'deny' or mode not in ('confirm','auto','full') or tool not in tools:
                raise MemberError('当前权限未开放该受管工具')
            return {'tool':tool, 'tools':tools, 'mode':mode, 'workspace':str(Path(app.config.resolve_workspace_dir()).resolve()),
                    'member_digest':digest(member), 'ask':crew['rules']['ask_before_execute'],
                    'endpoint':normalize_base_url(app.config.data.get('comfyui_url')) if tool=='comfyui_batch' else ''}

    def _executor(self, base, crew_id, run_id):
        executor = self.app.executor.clone_for_permission(base['mode'])
        executor.workspace = Path(base['workspace'])
        ctx = {'workspace_dir':base['workspace'], 'permission_mode':base['mode'],
               'conversation_id':journal.job_owner(crew_id), 'owner_session_id':journal.job_owner(crew_id), 'run_id':run_id}
        return executor, ctx

    def propose(self, crew_id, source_message_id, member_id, run_id, proposal):
        if isinstance(proposal,dict) and proposal.get('crew_action') == 'tool_proposal':
            proposal = {key:value for key,value in proposal.items() if key != 'crew_action'}
        if not isinstance(proposal,dict) or set(proposal) != {'tool_name','arguments'} or not isinstance(proposal['tool_name'],str):
            raise ValueError('成员工具提案字段无效')
        proposal_key = digest(proposal)
        aid = digest(['approval',crew_id,source_message_id,member_id,run_id])
        with self.connect() as db:
            old = db.execute('SELECT * FROM crew_approvals WHERE run_id=?', (run_id,)).fetchone()
            if old:
                if old['id'] != aid or old['proposal_digest'] != proposal_key:
                    raise CrewConflict('成员调用已绑定其他工具提案')
                return journal.reply(db, old)
        source = self.store.get_message(crew_id, source_message_id)
        rev, tool = source['revision'], proposal['tool_name']
        base = self._baseline(crew_id, rev, member_id, tool)
        with self.connect() as db:
            journal.check_binding(db,crew_id,rev,source_message_id,member_id,run_id,proposing=True)
        from naiba.crew.artifacts import bind
        scope = bind(self.store.storage,run_id,journal.job_owner(crew_id),base['workspace'])
        arguments = proposal['arguments']
        if tool == 'write_file' and isinstance(arguments,dict):
            arguments = dict(arguments,path=str(scope.target(arguments.get('path'))))
        full, trial, summary, detail = prepare(tool, arguments, base['workspace'], base['endpoint'])
        executor, ctx = self._executor(base, crew_id, run_id)
        reason = executor._confirmation_reason(tool, full, [], ctx)
        status = 'pending' if (base['ask'] and base['mode'] != 'full') or reason else 'approved'
        with self.connect() as db:
            # append_message owns BEGIN IMMEDIATE. Do not commit the visible card
            # until the run/source binding and private payload are durable too.
            msg = in_transaction(db).append_message(crew_id, request_id=aid, kind='tool_proposal',
                sender_id=member_id, recipient_ids=['user'], revision=rev, source_message_id=source_message_id,
                run_id=run_id, metadata={'proposal_digest':proposal_key}, content=summary)
            old = db.execute('SELECT * FROM crew_approvals WHERE id=?', (aid,)).fetchone()
            if old:
                return journal.reply(db, old)
            root = journal.check_binding(db, crew_id, rev, source_message_id, member_id, run_id, proposing=True)
            deadline = journal.now_ms() + TTL_MS
            card = {'id':aid, 'source_message_id':source_message_id, 'card_message_id':msg['id'], 'root_message_id':root,
                    'member_id':member_id, 'tool_name':tool, 'status':status,'summary':summary,'detail':detail,
                    'expires_at':deadline, 'choices':(['allow','trial','reject'] if trial else ['allow','reject']) if status=='pending' else []}
            if status == 'approved':
                card.update(choice='auto', decided_by='policy', decided_at=deadline-TTL_MS)
            db.execute('''INSERT INTO crew_approvals (id,crew_id,card_message_id,source_message_id,member_id,revision,run_id,
                root_id,proposal_digest,frozen,trial,baseline,status,choice,expires_at,public) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (aid,crew_id,msg['id'],source_message_id,member_id,rev,run_id,root,proposal_key,encoded(full),
                 encoded(trial) if trial else None,encoded(base),status,'auto' if status=='approved' else '',deadline,encoded(card)))
            db.execute("UPDATE crew_messages SET metadata=json_set(metadata,'$.root_message_id',?,'$.approval',json(?)) WHERE id=?",
                       (root, encoded(card),msg['id']))
            return journal.reply(db,journal.lookup(db,crew_id,aid))

    def expire(self, crew_id):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            journal.expire_approvals(db,crew_id)

    def cards(self, crew_id):
        self.expire(crew_id)
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute('SELECT public FROM crew_approvals WHERE crew_id=? ORDER BY rowid', (crew_id,))]

    def recover(self):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            for row in db.execute("SELECT * FROM crew_approvals WHERE status IN ('executing','approved')").fetchall():
                if row['status']=='executing':
                    journal.publish(db,row,'unknown',detail='进程中断，执行结果待核对，不会自动重试。')
                else:
                    journal.publish(db,row,'invalidated',detail='进程中断，未执行的授权已失效。')

    def decide(self, crew_id, approval_id, body):
        if not isinstance(body, dict) or set(body) != {'source_message_id','request_id','choice'}:
            raise ValueError('审批需要来源消息、决定和请求编号')
        key, choice = request_key(body['request_id']), body['choice']
        if choice not in ('allow','trial','reject'):
            raise ValueError('审批选择无效')
        self.expire(crew_id)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = journal.lookup(db,crew_id,approval_id)
            if row['source_message_id'] != body['source_message_id']:
                raise CrewConflict('审批来源消息不匹配')
            prior = db.execute('SELECT id,choice FROM crew_approvals WHERE crew_id=? AND request_id=?',(crew_id,key)).fetchone()
            if prior:
                if tuple(prior) != (approval_id,choice):
                    raise CrewConflict('审批请求编号已用于其他决定')
                return journal.reply(db,row)
            if row['status'] != 'pending' or row['expires_at'] <= journal.now_ms():
                raise CrewConflict('工具确认卡已处理或失效')
            if choice=='trial' and row['trial'] is None:
                raise ValueError('该工具没有独立首段试跑参数')
            journal.check_binding(db,crew_id,row['revision'],row['source_message_id'],row['member_id'],row['run_id'],proposing=False)
            journal.publish(db,row,'rejected' if choice=='reject' else 'approved',choice=choice,request_id=key)
            return journal.reply(db,journal.lookup(db,crew_id,approval_id))

    def execute(self, crew_id, approval_id):
        """At most one irreversible invocation. Caller serializes with this crew's controls."""
        self.expire(crew_id)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = journal.lookup(db,crew_id,approval_id)
            if row['status']!='approved':
                return journal.reply(db,row)
            if db.execute('SELECT 1 FROM crew_decision_holds WHERE crew_id=? AND run_id=?',(crew_id,'approval:'+approval_id)).fetchone():
                return journal.reply(db,row)
            journal.publish(db,row,'executing')
        base = json.loads(row['baseline'])
        args = json.loads(row['trial'] if row['choice']=='trial' else row['frozen'])
        tool = base['tool']

        def guard():
            if self._baseline(crew_id, row['revision'], row['member_id'], tool) != base:
                return '权限、成员、工作区或工具目标已变化'
            if tool=='write_file' and write_path(args['path'],base['workspace']) != args['path']:
                return '写入路径已变化'
            with self.connect() as db:
                active = journal.lookup(db,crew_id,approval_id)
                if active['status'] != 'executing' or active['expires_at'] <= journal.now_ms():
                    return '授权已失效'
                journal.check_binding(db,crew_id,row['revision'],row['source_message_id'],row['member_id'],row['run_id'],proposing=False)
            return ''

        status, fields = 'failed', {'detail':'执行前复核失败，请检查权限、成员和工作区。'}
        try:
            executor, ctx = self._executor(base,crew_id,row['run_id'])
            from naiba.crew.artifacts import lookup
            scope = lookup(self.store.storage,row['run_id'],journal.job_owner(crew_id))
            if not scope:
                raise ValueError('旧审批需要重新提案以核对产物目录')
            ctx['crew_artifacts'] = scope
            ctx['execution_guard'] = guard
            if not guard():
                if tool=='comfyui_batch':
                    with self.connect() as db:
                        journal.ensure_job_owner(db,crew_id)
                ok, result = executor.execute(tool,args,[],ctx)
                if not ok and result.startswith('NEED_CONFIRM:') and row['choice'] in ('allow','trial'):
                    ok, result = executor.confirm_execute(result.split(':',2)[1])
                if ok and tool=='comfyui_batch':
                    receipt = json.loads(result)
                    if not isinstance(receipt,dict) or not receipt.get('job_id') or not isinstance(receipt['job_id'],str) or receipt.get('total') != len(args['workflows']):
                        raise RuntimeError('invalid submission receipt')
                    fields = {'job_id':receipt['job_id'],'submitted_count':receipt['total'],
                              'detail':f"已提交 {receipt['total']} 段，生成进度以后台任务为准。"}
                    if row['choice']=='trial':
                        rest = len(json.loads(row['frozen'])['workflows'])-1
                        fields['detail'] += f'其余 {rest} 段未提交。'
                    status = 'submitted'
                elif ok:
                    scope.record(args['path'])
                    status, fields = 'completed', {'detail':str(result)[:2000]}
                else:
                    if result.startswith(('NEED_CONFIRM:', '权限被拒绝', '授权配置已变化')):
                        fields = {'detail':'执行前权限复核未通过。'}
                    else:
                        status, fields = 'unknown', {'detail':'工具未返回成功凭证，请核对记录，不会自动重试。'}
        except (MemberError,CrewConflict,ValueError,LookupError):
            pass
        except Exception:
            status, fields = 'unknown', {'detail':'执行结果不确定，请核对记录，不会自动重试。'}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = journal.lookup(db,crew_id,approval_id)
            if current['status']=='executing':
                journal.publish(db,current,status,**fields)
            return journal.reply(db,journal.lookup(db,crew_id,approval_id))
