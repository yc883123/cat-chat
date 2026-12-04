"""Check whether rewriting a member turn would detach existing work."""

import json


def protected_member_messages(db, conversation_id, targets):
    """Caller owns the same write transaction that would remove these messages."""
    if not db.execute('SELECT 1 FROM crew_member_sessions WHERE conversation_id=?', (conversation_id,)).fetchone():
        return False
    for row in targets:
        message_id = row['id']
        meta = json.loads(row['metadata'] or '{}')
        # Group turns can be handed off or reviewed independently of their native chat.
        if meta.get('crew_run_id') or meta.get('crew_source_message_id'):
            return True
        if row['role'] == 'assistant' and (meta.get('attachments') or meta.get('tool_runs')):
            return True
        if db.execute('''SELECT 1 FROM background_tasks r WHERE r.conversation_id=?
            AND (r.input_message_id=? OR r.id=? OR json_extract(r.detail,'$.message_id')=?)
            AND (json_extract(r.snapshot,'$.crew_dispatch') IS NOT NULL OR EXISTS (
                SELECT 1 FROM background_tasks j WHERE j.parent_job_id=r.id OR j.origin_run_id=r.id)) LIMIT 1''',
            (conversation_id, message_id, meta.get('run_id', ''), message_id)).fetchone():
            return True
    return False
