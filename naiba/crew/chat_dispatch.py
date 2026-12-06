"""Bridge one admitted group task to the member's ordinary chat Run."""
import json

from naiba.crew.context import _public_row
from naiba.crew.runtime_member import MemberError
from naiba.crew.sessions import bind


def execute(turn, rid, messages, attachments, cancel, admit):
    app = turn.runtime.app
    from naiba.crew.member_queue import head, MemberSlotBusy
    binding = bind(app.crews, turn.cid, turn.mid, turn.crew['revision'])
    with turn.lane.lock, app.runs.conversation_submit_lock(binding['conversation_id']):
        with app.storage._connect() as db:
            first = head(db,turn.cid,turn.mid)
            if (app.storage._active_top_level_run_id(db,binding['conversation_id']) or
                    first and (first['kind'] != 'group' or first['receipt'] != turn.root['id'])):
                raise MemberSlotBusy()
        if not admit():
            raise MemberError('群任务已暂停或发生变更')
        # Only this source supplies media intent. Group history, assignments and
        # model-generated handoffs do not constitute explicit user permission.
        source = turn.source
        intent = _public_row(source)['content'] if source['sender_id'] == 'user' else ''
        dispatch = {**binding, 'revision':turn.crew['revision'], 'run_id':rid, 'root_id':turn.root['id'],
                    'source_message_id':source['id'], 'user_intent':intent,
                    'ask_before_execute':turn.crew['rules']['ask_before_execute'],
                    'policy':messages[0]['content'], 'history':turn.p.get('history',[])}
        if first:
            dispatch['member_queue_id'] = first['seq']
        lines = []
        for msg in [messages[1], *messages[2+len(dispatch['history']):]]:
            content = msg['content']
            if isinstance(content, list):
                content = '\n'.join(part['text'] for part in content if part['type']=='text')
            lines.append(content)
        run = app.runs.submit_chat({'conversation_id':binding['conversation_id'], 'message':'\n\n'.join(lines),
                                    # 人看的用户气泡用群里原文；模型输入仍是上面已脱敏的 message。
                                    'display_message':str(source.get('content') or ''), 'attachments':attachments},
                                   crew_dispatch=dispatch)
        turn.lane.run_ids[turn.mid] = run['id']
    try:
        while not (cancel.is_set() or turn.runtime.closed):
            row = app.runs.get(rid)
            if not row or row['status'] in app.runs.TERMINAL:
                break
            cancel.wait(.1)
        else:
            app.runs.cancel(rid)
            raise MemberError('成员 Run 已停止或超时，请核对已执行的工具')
        if not row or row['status'] != 'completed':
            raise MemberError('成员 Run 已停止或失败，请在成员会话查看详情')
        with app.storage._connect() as db:
            reply = db.execute('''SELECT content,json_extract(metadata,'$.usage') AS usage,
                json_extract(metadata,'$.partial') AS partial,json_extract(metadata,'$.truncation') AS truncated,
                json_extract(metadata,'$.member_input_yielded') AS yielded
                FROM messages WHERE conversation_id=? AND id=? AND role='assistant' AND json_extract(metadata,'$.run_id')=?''',
                (binding['conversation_id'], row['detail'].get('message_id'),rid)).fetchone()
        if reply and reply['yielded']:
            from naiba.crew.member_queue import MemberInputYielded
            raise MemberInputYielded()
        if not reply or reply['partial'] or reply['truncated']:
            raise MemberError('成员 Run 未产生完整的公开回复')
        return reply['content'], json.loads(reply['usage'] or '{}')
    finally:
        with turn.lane.lock:
            if turn.lane.run_ids.get(turn.mid) == rid:
                turn.lane.run_ids.pop(turn.mid, None)


def observe_model(app, dispatch, complete):
    """Record the public view of the actual request, excluding credentials and binary data."""
    from naiba.crew.activity import request_snapshot, secrets
    from naiba.llm.runtime import ModelRuntime
    first = True
    def observed(profile, messages, options, *args):
        nonlocal first
        wire = list(messages)
        if first:
            wire.extend(dispatch.get('history') or [])
        with app.storage._connect() as db:
            current = db.execute('SELECT request FROM crew_call_snapshots WHERE run_id=?',(dispatch['run_id'],)).fetchone()
            if current:
                attachments = json.loads(current[0]).get('attachments',[])
                view = request_snapshot(wire,attachments,secrets(app.config,profile))
                db.execute('UPDATE crew_call_snapshots SET request=? WHERE run_id=?',
                           (json.dumps(view,ensure_ascii=False),dispatch['run_id']))
        first = False
        public = {}
        def capture(event):
            if event['type']=='done':
                public['text'] = event['content']
        result = complete(profile,wire,{**options,'raw_content_sink':capture},*args)
        # Reasoning-only model text must never become a group command.
        if 'text' in public and not public['text'].strip():
            try:
                action = json.loads(result)
            except (TypeError,ValueError):
                action = None
            if not (isinstance(action,dict) and action.get('source') == 'native'
                    and action.get('type') in ('tool','tools')):
                raise MemberError('模型未返回公开正文')
        return result
    observed.__self__ = app.models
    return observed
