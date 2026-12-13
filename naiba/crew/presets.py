"""Reusable team references. Agent snapshots are resolved by configure on creation."""
import json
import uuid

from naiba.core.contracts import CREW_PRESET_FIELDS, CREW_RULE_DEFAULTS
from naiba.crew.store import encoded


def unpack(row):
    return dict(id=row['id'], name=row['name'], members=json.loads(row['members']),
                rules={**CREW_RULE_DEFAULTS, **json.loads(row['rules']), 'cross_group': False})


def handle(service, method, path, body):
    from naiba.crew.service import _fields, _text
    with service.store.storage._connect() as db:
        if method == 'GET' and not path:
            return {'presets': [unpack(row) for row in db.execute('SELECT * FROM collaboration_presets ORDER BY rowid')]}
        if method != 'POST' or len(path) > 2 or (len(path) == 2 and path[1] != 'delete'):
            raise LookupError('无此预设操作')
        db.execute('BEGIN IMMEDIATE')
        key = path[0] if path else uuid.uuid4().hex
        previous = {}
        if path:
            row = db.execute('SELECT * FROM collaboration_presets WHERE id=?', (key,)).fetchone()
            if not row:
                raise LookupError('预设已删除')
            previous = unpack(row)
        if len(path) == 2:
            db.execute('DELETE FROM collaboration_presets WHERE id=?', (key,))
            return {'deleted': key}
        _fields(body, CREW_PRESET_FIELDS)
        data = {**previous, **body}
        name = _text(data.get('name'), '预设名称', 160)
        members = service._member_selection(data)
        rules = data.get('rules', {})
        _fields(rules, CREW_RULE_DEFAULTS)
        if not all(type(v) is bool for v in rules.values()):
            raise ValueError('规则必须为布尔值')
        rules = {**CREW_RULE_DEFAULTS, **rules, 'cross_group': False}
        db.execute('''INSERT INTO collaboration_presets VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            name=excluded.name, members=excluded.members, rules=excluded.rules''',
            (key, name, encoded(members), encoded(rules)))
        return {'preset': dict(id=key, name=name, members=members, rules=rules)}
