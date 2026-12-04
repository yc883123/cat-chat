"""Read the current assistant DTO only for a published, source-bound crew reply."""


def migrate_native_updates(db):
    # One latest change per public reply. Downloads/metadata reads never append activity.
    db.execute('''CREATE TABLE IF NOT EXISTS crew_native_changes (
        cursor INTEGER PRIMARY KEY AUTOINCREMENT, crew_id TEXT NOT NULL,
        message_id TEXT NOT NULL UNIQUE REFERENCES crew_messages(id) ON DELETE CASCADE)''')
    db.execute('CREATE INDEX IF NOT EXISTS idx_native_changes ON crew_native_changes(crew_id,cursor)')
    db.execute('CREATE INDEX IF NOT EXISTS idx_crew_messages_run ON crew_messages(run_id) WHERE run_id != \'\'')
    db.execute('''CREATE TRIGGER IF NOT EXISTS crew_native_update AFTER UPDATE OF metadata ON messages
        WHEN NEW.role='assistant' AND json_extract(NEW.metadata,'$.run_id') IS NOT NULL
        AND (json_extract(OLD.metadata,'$.attachments') IS NOT json_extract(NEW.metadata,'$.attachments')
        OR json_extract(OLD.metadata,'$.job_wait') IS NOT json_extract(NEW.metadata,'$.job_wait')) BEGIN
        INSERT OR REPLACE INTO crew_native_changes(crew_id,message_id)
        SELECT g.crew_id,g.id FROM crew_messages g JOIN crew_member_sessions s ON s.crew_id=g.crew_id
        AND s.member_id=g.sender_id AND s.conversation_id=NEW.conversation_id
        WHERE g.run_id != '' AND g.run_id=json_extract(NEW.metadata,'$.run_id') AND (g.kind='assistant' OR
        (g.kind='handoff' AND json_extract(g.metadata,'$.action')='deliver')); END''')


def updates(store, cid, after):
    with store.storage._connect() as db:
        if after is None:
            cursor = db.execute('SELECT COALESCE(MAX(cursor),0) FROM crew_native_changes WHERE crew_id=?',(cid,)).fetchone()[0]
            rows = []
        else:
            cursor = int(after)
            if not 0 <= cursor < 2**63:
                raise ValueError('群媒体游标无效')
            rows = db.execute('SELECT cursor,message_id FROM crew_native_changes WHERE crew_id=? AND cursor>? ORDER BY cursor LIMIT 101',
                              (cid,cursor)).fetchall()
    batch = rows[:100]
    native = native_replies(store,cid,[row[1] for row in batch])
    return {'native_cursor':batch[-1][0] if batch else cursor, 'native_has_more':len(rows)>100,
            'native_updates':[{'message_id':key,'native_message':native[key]} for _,key in batch if key in native]}


def _public_metadata(metadata):
    import re
    result = {k:v for k,v in metadata.items() if k in (
        'attachments','attachments_truncated','choices','choice_groups','agent_id','agent_name','run_id',
        'background_task_id','partial','truncation','job_media','job_wait')}
    # The assistant message's published attachments are the authority, including Job writeback.
    allowed = {m['source']:m for m in result.get('attachments') or []
               if isinstance(m,dict) and isinstance(m.get('source'),str)}
    runs = []
    for run in metadata.get('tool_runs') or []:
        if not isinstance(run,dict) or type(run.get('success')) is not bool:
            continue
        name = run.get('tool')
        if not isinstance(name,str) or not re.fullmatch(r'[\w.:-]{1,160}',name):
            continue
        card = {'tool':name,'success':run['success']}
        media = [allowed[m['source']] for m in run.get('media') or [] if isinstance(m,dict)
                 and isinstance(m.get('source'),str) and m['source'] in allowed]
        if media:
            card['media'] = media
        runs.append(card)
    if runs:
        result['tool_runs'] = runs
        result['activity'] = [{'type':'tool','run':run} for run in runs]
    usage = metadata.get('usage')
    if isinstance(usage,dict):
        counts = {k:v for k,v in usage.items() if k in ('input_tokens','output_tokens','total_tokens','cached_tokens',
                  'uncached_tokens','requests') and type(v) is int and v >= 0}
        if counts:
            result['usage'] = counts
    return result


def native_replies(store, cid, ids):
    if not ids:
        return {}
    slots = ','.join('?' for _ in ids)
    with store.storage._connect() as db:
        rows = db.execute(f'''SELECT g.id AS crew_message_id,m.id,m.conversation_id,m.role,g.content,m.metadata,m.created_at
            FROM crew_messages g JOIN crew_run_bindings b ON b.run_id=g.run_id AND b.crew_id=g.crew_id
                AND b.revision=g.revision AND b.member_id=g.sender_id AND b.source_message_id=g.source_message_id
            JOIN crew_member_sessions s ON s.member_id=b.member_id AND s.crew_id=b.crew_id
            JOIN background_tasks t ON t.id=b.run_id AND t.conversation_id=s.conversation_id AND t.agent_id=b.member_id
            JOIN messages m ON m.id=json_extract(t.detail,'$.message_id') AND m.conversation_id=t.conversation_id
                AND m.role='assistant' AND json_extract(m.metadata,'$.run_id')=t.id
            WHERE g.crew_id=? AND g.id IN ({slots}) AND (g.kind='assistant' OR
                (g.kind='handoff' AND json_extract(g.metadata,'$.action')='deliver'))''',(cid,*ids))
        result = {}
        for row in rows:
            msg = store.storage._message_dict(db,row,include_trace=False)
            ref = msg.pop('crew_message_id')
            # Group UI gets the same media records (including late Job writeback),
            # not private tool arguments, model reasoning or replay diagnostics.
            msg['metadata'] = _public_metadata(msg['metadata'])
            result[ref] = msg
        return result
