"""Validate internal transcript events against the frozen reporting tree."""
from __future__ import annotations

from naiba.core.contracts import CREW_HANDOFF_ACTIONS, CREW_REVIEW_ACTIONS


def can_transfer(members, sender, target, rules):
    if sender not in members or target not in members or sender == target:
        return False
    a, b = (members[mid]['reports_to'] for mid in (sender,target))
    return 'user' not in (a,b) and (a == b or rules.get('cross_group') is True)


def reviewer(db, cid, source):
    # Follow persisted links only. A model cannot nominate its reviewer.
    seen = set()
    while source and source not in seen:
        seen.add(source)
        row = db.execute("""SELECT sender_id,source_message_id,json_extract(metadata,'$.action')
            FROM crew_messages WHERE id=? AND crew_id=?""",(source,cid)).fetchone()
        if not row:
            break
        if row[0] == 'user' or row[2] in ('assign','return'):
            return row[0]
        source = row[1]
    return None


def validate_handoff(kind, sender_id, recipient_ids, members, metadata, source_message_id, *, rules=None, owner=None):
    if not source_message_id:
        raise ValueError("交接和审核必须关联来源消息")
    if not recipient_ids or len(recipient_ids) != len(set(recipient_ids)):
        raise ValueError("请选择本次交接的收件人")
    if sender_id not in members or any(mid not in members for mid in recipient_ids):
        raise ValueError("交接双方必须属于该版本的组队成员")
    action = metadata.get('action') if isinstance(metadata, dict) else None
    actions = CREW_REVIEW_ACTIONS if kind == 'review' else CREW_HANDOFF_ACTIONS
    if not isinstance(action, str) or action not in actions:
        raise ValueError("未知的交接或审核操作")
    manager = members[sender_id]['reports_to']
    if action == 'transfer':
        if len(recipient_ids) != 1 or not can_transfer(members,sender_id,recipient_ids[0],rules or {}):
            raise ValueError('不允许向该成员传稿')
        return
    if owner and owner != 'user' and members.get(owner,{}).get('reports_to') == 'user':
        if action == 'deliver' and recipient_ids == [owner] and manager != 'user':
            return
        if action in ('accept','return') and sender_id == owner:
            return
    if action == 'deliver':
        if manager == 'user' or recipient_ids != [manager]:
            raise ValueError("组员只能向直属组长交付")
    elif manager != 'user' or any(members[mid]['reports_to'] != sender_id for mid in recipient_ids):
        raise ValueError("只有直属组长可以派活或审核")
