"""Validate internal transcript events against the frozen reporting tree."""
from __future__ import annotations

from naiba.core.contracts import CREW_HANDOFF_ACTIONS, CREW_REVIEW_ACTIONS


def validate_handoff(kind, sender_id, recipient_ids, members, metadata, source_message_id):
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
    if action == 'deliver':
        if manager == 'user' or recipient_ids != [manager]:
            raise ValueError("组员只能向直属组长交付")
    elif manager != 'user' or any(members[mid]['reports_to'] != sender_id for mid in recipient_ids):
        raise ValueError("只有直属组长可以派活或审核")
