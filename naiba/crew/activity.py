"""Public projections for the member activity page. Never serialize model diagnostics or profiles."""
import json
import re

from naiba.core.contracts import CrewActivityPage
from naiba.crew.context import _filename, _public_text


_PRIVATE = re.compile(r'(?i)^(?:reasoning(?:_content|_details)?|thinking|thought(?:_signature)?|signature|api[_-]?key|access[_-]?token|authorization|password|secret|base_url|endpoint|download_url|thumb_path|file_data|image_url|data)$')
_THINK = re.compile(r'<(think|thinking|reasoning)\b[^>]*>.*?(?:</\1\s*>|\Z)', re.I | re.S)
_MASK = '[已隐藏]'


def secrets(config, profile=None):
    with config.lock:
        values = [config.data.get('access_token')]
        for row in [profile or {}, *config.data.get('providers', [])]:
            values.extend(row.get(key) for key in ('api_key','base_url'))
    return sorted({v for v in values if isinstance(v,str) and v}, key=len, reverse=True)


def _text(value, private):
    value = visible_reply(value, private)
    return _public_text(value, allow_reference_urls=True)


def _tree(obj, private, depth=0):
    if depth > 64:
        return _MASK
    if isinstance(obj, list):
        return [_tree(v, private, depth+1) for v in obj]
    if isinstance(obj, dict):
        return {_text(k, private): _tree(v, private, depth+1) for k,v in obj.items() if not _PRIVATE.fullmatch(k)}
    return _text(obj, private) if isinstance(obj, str) else obj


def visible_reply(value, private):
    """Keep normal route arguments intact, stripping only confidential text."""
    if not isinstance(value, str):
        return value
    for literal in private:
        value = value.replace(literal, _MASK)
    return _THINK.sub('',value).rsplit('</think>',1)[-1]


def public_text(value, private):
    if not isinstance(value, str):
        return None
    if value.lstrip().startswith(('{','[')):
        try:
            parsed = json.loads(value)
        except RecursionError:
            return _MASK
        except ValueError:
            pass
        else:
            cleaned = _tree(parsed, private)
            if cleaned != parsed:
                return json.dumps(cleaned, ensure_ascii=False)
    return _text(value, private)


def public_history(result, private):
    return {**result, 'messages':[{**row,'content':public_text(row['content'],private)} for row in result['messages']]}


def request_snapshot(messages, attachments, private):
    rows = []
    for message in messages:
        content = message['content']
        if isinstance(content, list):
            content = '\n'.join(public_text(p['text'], private) for p in content if p.get('type')=='text')
        else:
            content = public_text(content, private)
        rows.append({'role':message['role'], 'content':content})
    return {'messages':rows, 'attachments':[{'name':_text(a['name'],private),'kind':a['kind']} for a in attachments]}


def _message(db, cid, ref, private):
    # 一个 root 有多条成员段记录：状态一律读聚合视图，直接 JOIN crew_dispatches 会翻倍。
    row = db.execute('''SELECT m.*,r.status AS dispatch, i.consumed_by, p.status AS parent_state
        FROM crew_messages m LEFT JOIN crew_root_status r ON r.root_id=m.id
        LEFT JOIN crew_inputs i ON i.message_id=m.id LEFT JOIN crew_root_status p ON p.root_id=i.root_id
        WHERE m.crew_id=? AND m.id=?''',(cid,ref)).fetchone()
    meta = json.loads(row['metadata'])
    card = meta.get('approval') or {}
    status = card.get('status') or row['dispatch'] or meta.get('delivery_status','')
    if row['consumed_by'] is not None:
        status = ('interjection_delivered' if row['consumed_by'] else 'interjection_pending'
                  if row['parent_state'] in ('queued','running','waiting_approval') else 'interrupted')
    files = json.loads(row['attachments'])
    # Legacy filenames and transcript rows can contain host locators. Omit every
    # managed locator even if it would look like an ordinary public URL.
    locators = [f[k] for f in files for k in ('path','thumb_path','download_url','url') if isinstance(f.get(k),str) and f[k]]
    recipients = json.loads(row['recipient_ids'])
    saved = json.loads(row['member_snapshot'])
    identity = {key:_text(saved[key],private) for key in ('name','avatar','reports_to','reports_to_name','provider_name','model_name')
                if isinstance(saved.get(key),str)}
    if isinstance(saved.get('recipient_names'),dict):
        identity['recipient_names'] = {mid:_text(name,private) for mid,name in saved['recipient_names'].items()
                                       if mid in recipients and isinstance(name,str)}
    return {'message_id':ref,'seq':row['seq'],'revision':row['revision'],'kind':row['kind'],
            'created_at':row['created_at'],'member_snapshot':identity,
            'sender_id':row['sender_id'],'recipient_ids':recipients,
            'source_message_id':row['source_message_id'] or '', 'run_id':row['run_id'],'status':status,
            'content':public_text(row['content'],[*locators,*private]),
            'attachments':[{'name':_text(_filename(f),private),'kind':_text(f.get('type') or 'file',private)} for f in files],
            'tool_detail':public_text(card.get('detail'),private)}


def _call(db, cid, mid, ref):
    row = db.execute('''SELECT b.source_message_id,b.revision,c.root_id,c.input_tokens,c.output_tokens,
        s.request,s.status,s.output,s.error,s.history_result FROM crew_run_bindings b
        JOIN crew_model_calls c USING(run_id) LEFT JOIN crew_call_snapshots s USING(run_id)
        WHERE b.crew_id=? AND b.member_id=? AND b.run_id=? AND c.sent=1''',(cid,mid,ref)).fetchone()
    request = json.loads(row['request']) if row['request'] else {}
    action = None
    if row['output'] and row['output'].lstrip().startswith('{'):
        try:
            obj = json.loads(row['output'])
            if isinstance(obj,dict) and isinstance(obj.get('crew_action'),str):
                action = obj
        except (ValueError,RecursionError):
            pass
    return {'source_message_id':row['source_message_id'],'revision':row['revision'],'run_id':ref,
            'root_message_id':row['root_id'],'status':row['status'] or 'unknown','snapshot_known':bool(request),
            'messages':request.get('messages'),'attachments':request.get('attachments'),'output':row['output'],
            'error':row['error'],'action':action,'usage':{k:row[k] for k in ('input_tokens','output_tokens')},
            'history_result':json.loads(row['history_result']) if row['history_result'] else None}


def _cursor(value):
    if not re.fullmatch(r'(?:p:[0-9]{1,19}:[0-9]{1,19}:)?[0-9]{1,19}', value):
        raise ValueError('成员明细游标无效')
    numbers = tuple(int(s) for s in value.removeprefix('p:').split(':'))
    if max(numbers) >= 2**63:
        raise ValueError('成员明细游标无效')
    return numbers


def activity_page(store, cid, mid, cursor, limit, private) -> CrewActivityPage:
    if not 1 <= limit <= 100:
        raise ValueError('成员明细页长需要 1–100')
    parsed = _cursor(cursor)
    with store.storage._connect() as db:
        db.execute('BEGIN')
        scope = (cid,mid)
        if not db.execute('''SELECT 1 FROM crew_revisions r,json_each(r.members) m WHERE r.crew_id=?
            AND json_extract(m.value,'$.member_id')=? LIMIT 1''',scope).fetchone():
            raise LookupError('成员不属于此协作对话')
        history = parsed == (0,) or len(parsed)==3
        if history:
            if len(parsed)==3:
                watermark, ceiling, after = parsed
            else:
                watermark, ceiling = db.execute('''SELECT
                    (SELECT COALESCE(MAX(changed),0) FROM crew_member_activity WHERE crew_id=? AND member_id=?),
                    (SELECT COALESCE(MAX(id),0) FROM crew_member_activity WHERE crew_id=? AND member_id=?)''',
                    (*scope,*scope)).fetchone()
                after = 0
            rows = db.execute('''SELECT * FROM crew_member_activity WHERE crew_id=? AND member_id=?
                AND id>? AND id<=? ORDER BY id LIMIT ?''',(*scope,after,ceiling,limit+1)).fetchall()
        else:
            rows = db.execute('''SELECT * FROM crew_member_activity WHERE crew_id=? AND member_id=?
                AND changed>? ORDER BY changed LIMIT ?''',(*scope,parsed[0],limit+1)).fetchall()
        more = len(rows)>limit
        items = []
        for row in rows[:limit]:
            kind, ref = row['kind'],row['ref']
            details = _message(db,cid,ref,private) if kind=='message' else _call(db,cid,mid,ref)
            items.append({'id':kind+':'+ref,'order':row['id'],'type':kind,**details})
        if history:
            next_cursor = f'p:{watermark}:{ceiling}:{items[-1]["order"]}' if more else str(watermark)
        else:
            next_cursor = str(rows[min(limit,len(rows))-1]['changed']) if rows else cursor
        return {'crew_id':cid,'member_id':mid,'items':items,'next_cursor':next_cursor,'has_more':more}
