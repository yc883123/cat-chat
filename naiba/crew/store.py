"""Revisioned crew conversations. All logical writes own one SQLite transaction."""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path

from naiba.core.contracts import CREW_MEMBER_POLICY_DEFAULTS, CREW_RULE_DEFAULTS, CrewMessage
from naiba.core.paths import resolved_path_key


class CrewConflict(ValueError):
    pass


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def request_key(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError("request_id 必须是 1–256 字符的字符串")
    return value


def _now():
    return time.time_ns() // 1_000_000


class CrewStore:
    def __init__(self, storage):
        self.storage = storage

    @staticmethod
    def _crew(db, crew_id, revision=None):
        row = db.execute('''SELECT c.id,c.created_at,c.updated_at,c.status,c.archived,
            r.revision,r.name,r.members,r.rules FROM crews c JOIN crew_revisions r
            ON r.crew_id=c.id AND r.revision=COALESCE(?,c.revision) WHERE c.id=?''',
                         (revision, crew_id)).fetchone()
        if row is None:
            raise LookupError("协作对话或成员版本不存在")
        return {**dict(row), "archived": bool(row['archived']), "rules": {**CREW_RULE_DEFAULTS, **json.loads(row['rules'])},
                "members": [{**CREW_MEMBER_POLICY_DEFAULTS, **m} for m in json.loads(row['members'])]}

    @classmethod
    def policy_edits_only(cls, db, crew_id, frozen_revision, current_revision):
        if frozen_revision == current_revision:
            return True
        if not 0 < frozen_revision < current_revision:
            return False
        previous = None
        for rev in range(frozen_revision, current_revision + 1):
            crew = cls._crew(db, crew_id, rev)
            structure = (crew['name'], {k:v for k,v in crew['rules'].items() if k != 'ask_before_execute'},
                         [{k:v for k,v in m.items() if k not in CREW_MEMBER_POLICY_DEFAULTS} for m in crew['members']],
                         list(map(tuple, db.execute('SELECT member_id,fingerprint FROM crew_profile_bindings '
                              'WHERE crew_id=? AND revision=? ORDER BY member_id', (crew_id, rev)))))
            if previous is not None and structure != previous:
                return False
            previous = structure
        return True

    def get_crew(self, crew_id, revision=None):
        with self.storage._connect() as db:
            return self._crew(db, crew_id, revision)

    def list_crews(self):
        with self.storage._connect() as db:
            db.execute('BEGIN')
            return [self._crew(db, row[0]) for row in db.execute(
                'SELECT id FROM crews ORDER BY updated_at DESC,id')]

    @staticmethod
    def _receipt(db, scope, key, fingerprint):
        row = db.execute('SELECT * FROM crew_receipts WHERE scope=? AND request_id=?',
                         (scope, request_key(key))).fetchone()
        if row and row['digest'] != fingerprint:
            raise CrewConflict("request_id 已用于其他内容")
        return row

    def _replayed_config(self, db, crew_id, body):
        old = self._receipt(db, 'config:'+crew_id, body.get('request_id'), digest(body))
        if old:
            return self._crew(db, old['crew_id'], old['revision'])

    def replayed_config(self, crew_id, body):
        # Network discovery can be unavailable after a successful creation.
        with self.storage._connect() as db:
            return self._replayed_config(db, crew_id, body)

    def save_config(self, crew_id, body, name, rules, members):
        with self.storage._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old = self._replayed_config(db, crew_id, body)
            if old:
                return old
            scope = 'config:'+crew_id
            now = _now()
            if crew_id:
                current = self._crew(db, crew_id)
                if body['expected_revision'] != current['revision']:
                    raise CrewConflict("成员版本已更新，请重新加载")
                revision = current['revision'] + 1
                db.execute('UPDATE crews SET updated_at=?,revision=? WHERE id=?', (now, revision, crew_id))
            else:
                crew_id, revision = uuid.uuid4().hex, 1
                db.execute('INSERT INTO crews(id,revision,status,created_at,updated_at) VALUES(?,?,?,?,?)',
                           (crew_id, revision, 'idle', now, now))
            db.execute('INSERT INTO crew_revisions VALUES(?,?,?,?,?)',
                       (crew_id, revision, name, encoded(members), encoded(rules)))
            db.execute('INSERT INTO crew_receipts VALUES(?,?,?,?,?,NULL)',
                       (scope, body['request_id'], digest(body), crew_id, revision))
            return self._crew(db, crew_id, revision)

    @staticmethod
    def _message(row) -> CrewMessage:
        if row is None:
            raise LookupError("消息不属于此协作对话")
        item = dict(row)
        for name in ('recipient_ids','member_snapshot','attachments','metadata'):
            item[name] = json.loads(item[name])
        item['source_message_id'] = item['source_message_id'] or ''
        return item

    def get_message(self, crew_id, message_id):
        with self.storage._connect() as db:
            return self._message(db.execute('SELECT * FROM crew_messages WHERE crew_id=? AND id=?',
                                            (crew_id, message_id)).fetchone())

    def messages(self, crew_id, after=0, limit=100):
        if not 1 <= limit <= 500 or after < 0:
            raise ValueError("消息游标或页长无效（limit 1–500）")
        with self.storage._connect() as db:
            self._crew(db, crew_id)
            rows = db.execute('SELECT * FROM crew_messages WHERE crew_id=? AND seq>? ORDER BY seq LIMIT ?',
                              (crew_id, after, limit+1)).fetchall()
        return {'messages':[self._message(row) for row in rows[:limit]], 'has_more':len(rows)>limit}

    def context_last_seq(self, crew_id):
        with self.storage._connect() as db:
            return db.execute('SELECT COALESCE(MAX(seq),0) FROM crew_messages WHERE crew_id=?',
                              (crew_id,)).fetchone()[0]

    def context_rows(self, crew_id, cutoff, after, *, newest=False, limit=None, query='', requirements=False):
        """Stream candidates using the (crew_id, seq) index. Never fetch the full transcript."""
        where = ['crew_id=?', 'seq>?', 'seq<=?']
        params = [crew_id, after, cutoff]
        if query:
            # This is only a prefilter. The caller checks the *public* projection before
            # returning a hit; matching a private upload path must not reveal its existence.
            where.append("(instr(content, ?) OR attachments != '[]')")
            params.append(query)
        if requirements:
            # Existing user/decision records have no separate pinned-requirements table.
            where.append("(kind IN ('requirement','decision') OR (sender_id='user' AND "
                         "(instr(content,'要求') OR instr(content,'必须') OR instr(content,'约束') "
                         "OR instr(content,'请始终') OR instr(content,'已确认'))))")
        sql = ('SELECT seq,kind,sender_id,content,attachments FROM crew_messages WHERE '
               + ' AND '.join(where) + (' ORDER BY seq DESC' if newest else ' ORDER BY seq'))
        if limit is not None:
            sql += ' LIMIT ?'
            params.append(limit)
        with self.storage._connect() as db:
            for row in db.execute(sql, params):
                yield {**dict(row), 'attachments': json.loads(row['attachments'])}

    def set_status(self, crew_id, status):
        with self.storage._connect() as db:
            if not db.execute('UPDATE crews SET status=?,updated_at=? WHERE id=?',
                              (status, _now(), crew_id)).rowcount:
                raise LookupError("协作对话不存在")
            return self._crew(db, crew_id)

    def record_upload(self, crew_id, info):
        attachment = {key: info[key] for key in ('name','path','thumb_path','size','mime','type') if key in info}
        attachment['id'] = uuid.uuid4().hex
        attachment['download_url'] = f"/api/crews/{crew_id}/uploads/{attachment['id']}"
        with self.storage._connect() as db:
            self._crew(db, crew_id)
            db.execute('''INSERT INTO crew_uploads(id,crew_id,attachment,path_key,thumb_key,created_at)
                          VALUES(?,?,?,?,?,?)''', (attachment['id'], crew_id, encoded(attachment),
                          resolved_path_key(attachment['path']), resolved_path_key(attachment.get('thumb_path')), _now()))
        return attachment

    def attachment_path(self, crew_id, attachment_id):
        with self.storage._connect() as db:
            row = db.execute('SELECT attachment,path_key FROM crew_uploads WHERE crew_id=? AND id=?',
                             (crew_id, attachment_id)).fetchone()
        if not row:
            raise LookupError('附件不属于本会话')
        path = Path(json.loads(row['attachment'])['path'])
        if not path.is_file() or resolved_path_key(path) != row['path_key']:
            raise LookupError('附件文件已失效')
        return path

    def referenced_upload_paths(self):
        # Previously posted attachments remain protected. An abandoned composer upload
        # gets a draft window, after which the ordinary cache limits may reclaim it.
        cutoff = _now() - 24 * 60 * 60 * 1000
        with self.storage._connect() as db:
            rows = db.execute('SELECT path_key, thumb_key FROM crew_uploads WHERE posted OR created_at>=?', (cutoff,))
            return {key for row in rows for key in row if key}

    def upload_in_use(self, target):
        key = resolved_path_key(target)
        cutoff = _now() - 24 * 60 * 60 * 1000
        with self.storage._connect() as db:
            return db.execute('''SELECT 1 FROM crew_uploads WHERE (path_key=? OR thumb_key=?)
                                 AND (posted OR created_at>=?) LIMIT 1''', (key, key, cutoff)).fetchone() is not None

    @staticmethod
    def _attachments(db, crew_id, ids):
        result = []
        for value in ids:
            if isinstance(value, dict) and set(value) == {'id'}:
                value = value['id']
            if not isinstance(value, str):
                raise ValueError("附件需要本会话上传凭据")
            row = db.execute('SELECT attachment FROM crew_uploads WHERE crew_id=? AND id=?',
                             (crew_id,value)).fetchone()
            if not row:
                raise ValueError("附件不属于本会话")
            attachment = json.loads(row[0])
            if not Path(attachment['path']).is_file():
                raise ValueError('附件文件已失效，请重新上传')
            db.execute('UPDATE crew_uploads SET posted=1 WHERE id=? AND crew_id=?', (value, crew_id))
            result.append(attachment)
        return result

    def bind_run(self, db, crew_id, revision, member_id, source_message_id, run_id):
        """Bind the newly inserted Run from its host-owned registration transaction."""
        self._crew(db, crew_id, revision)
        source = self._message(db.execute('SELECT * FROM crew_messages WHERE crew_id=? AND id=?',
                                          (crew_id, source_message_id)).fetchone())
        task = db.execute('SELECT agent_id FROM background_tasks WHERE id=?', (run_id,)).fetchone()
        if (not task or task[0] != member_id or source['revision'] != revision
                or member_id not in source['recipient_ids']):
            raise ValueError('运行、成员或来源消息不匹配')
        binding = (run_id, crew_id, revision, member_id, source_message_id)
        old = db.execute('SELECT * FROM crew_run_bindings WHERE run_id=?', (run_id,)).fetchone()
        if old and tuple(old) != binding:
            raise CrewConflict('运行已关联另一条记录')
        if not old:
            db.execute('INSERT INTO crew_run_bindings VALUES(?,?,?,?,?)', binding)

    def append_message(self, crew_id, *, request_id, kind, sender_id, recipient_ids, content,
                       revision=None, attachments=None, metadata=None, source_message_id='', run_id='', transaction_started=False):
        scope = ('user:' if sender_id == 'user' else 'internal:') + crew_id
        fingerprint = digest([kind,sender_id,recipient_ids,content,revision,attachments or [],metadata or {},
                              source_message_id,run_id])
        with self.storage._connect() as db:
            if not transaction_started:
                db.execute('BEGIN IMMEDIATE')
            old = self._receipt(db, scope, request_id, fingerprint)
            if old:
                return self._message(db.execute('SELECT * FROM crew_messages WHERE crew_id=? AND id=?',
                                                (crew_id,old['message_id'])).fetchone())
            crew = self._crew(db, crew_id, revision)
            members = {m['member_id']:m for m in crew['members']}
            if sender_id not in ('user','system') and sender_id not in members:
                raise ValueError("发件人不属于该成员版本")
            if not isinstance(recipient_ids,list) or not all(isinstance(i,str) for i in recipient_ids):
                raise ValueError("recipient_ids 需要成员 ID 数组")
            if sender_id == 'user' and not recipient_ids:
                recipient_ids = [mid for mid,m in members.items() if m['reports_to'] == 'user']
            if any(i not in members and not (sender_id != 'user' and i == 'user') for i in recipient_ids):
                raise ValueError("收件人不属于该成员版本")
            if source_message_id and not db.execute('SELECT 1 FROM crew_messages WHERE crew_id=? AND id=?',
                                                    (crew_id,source_message_id)).fetchone():
                raise ValueError("来源消息不属于本会话")
            if run_id:
                binding = db.execute('SELECT member_id FROM crew_run_bindings WHERE run_id=? AND crew_id=? AND revision=?',
                                     (run_id, crew_id, crew['revision'])).fetchone()
                if not binding or (sender_id != 'system' and sender_id != binding['member_id']):
                    raise ValueError('运行不属于此会话、成员或成员版本')
            if kind in ('handoff', 'review'):
                from naiba.crew.handoffs import validate_handoff, reviewer
                validate_handoff(kind, sender_id, recipient_ids, members, metadata or {}, source_message_id,
                                 rules=crew['rules'], owner=reviewer(db,crew_id,source_message_id))
            files = self._attachments(db, crew_id, attachments or [])
            mid, now = uuid.uuid4().hex, _now()
            seq = db.execute('SELECT COALESCE(MAX(seq),0)+1 FROM crew_messages WHERE crew_id=?',
                             (crew_id,)).fetchone()[0]
            member_snapshot = dict(members.get(sender_id, {}))
            if member_snapshot:
                manager = members.get(member_snapshot['reports_to'], {})
                member_snapshot['reports_to_name'] = manager.get('name', '')
                member_snapshot['recipient_names'] = {
                    target: members[target]['name'] for target in recipient_ids if target in members
                }
            db.execute('''INSERT INTO crew_messages(id,crew_id,seq,revision,kind,sender_id,recipient_ids,content,
                   attachments,metadata,member_snapshot,source_message_id,run_id,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                       (mid,crew_id,seq,crew['revision'],kind,sender_id,encoded(list(dict.fromkeys(recipient_ids))),
                        content,encoded(files),encoded(metadata or {}),encoded(member_snapshot),
                        source_message_id or None,run_id,now))
            db.execute('INSERT INTO crew_receipts VALUES(?,?,?,?,?,?)',
                       (scope,request_id,fingerprint,crew_id,crew['revision'],mid))
            db.execute('UPDATE crews SET updated_at=? WHERE id=?', (now,crew_id))
            return self._message(db.execute('SELECT * FROM crew_messages WHERE id=?',(mid,)).fetchone())
