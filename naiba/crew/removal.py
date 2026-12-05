"""Crew rename, archive and deletion. All logical writes own one SQLite transaction.

The table list is never hand-copied: deletion enumerates ``sqlite_master`` and the
foreign-key graph, so a future ``crew_%`` table cannot silently leave rows behind
and children are always removed before the parents they reference.
"""
from __future__ import annotations

import logging

from naiba.crew.store import CrewConflict, CrewStore, digest, request_key
from naiba.crew.tasks import crew_busy

log = logging.getLogger('naiba.crew.removal')

ROOT_TABLE = 'crews'


def _require_text(value, label, maximum):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f'{label}需要 1–{maximum} 个字符')
    return value.strip()


def rename(store, crew_id, body):
    """Rename in place. Never bumps revision: member sessions and in-flight work stay valid."""
    if not isinstance(body, dict) or set(body) - {'name', 'expected_revision', 'request_id'}:
        raise ValueError('包含不支持的字段')
    name = _require_text(body.get('name'), '对话名称', 160)
    key = request_key(body.get('request_id'))
    expected = body.get('expected_revision')
    if type(expected) is not int or expected < 1:
        raise ValueError('改名需要有效的 expected_revision')
    fingerprint = digest({'name': name, 'expected_revision': expected})
    scope = 'rename:' + crew_id
    with store.storage._connect() as db:
        db.execute('BEGIN IMMEDIATE')
        crew = store._crew(db, crew_id)
        old = CrewStore._receipt(db, scope, key, fingerprint)
        if old:
            return store._crew(db, crew_id)
        if crew['revision'] != expected:
            raise CrewConflict('成员版本已更新，请重新加载')
        db.execute('UPDATE crew_revisions SET name=? WHERE crew_id=? AND revision=?',
                   (name, crew_id, crew['revision']))
        db.execute('INSERT INTO crew_receipts(scope,request_id,digest,crew_id,revision,message_id) '
                   'VALUES(?,?,?,?,?,NULL)', (scope, key, fingerprint, crew_id, crew['revision']))
        return store._crew(db, crew_id)


def archive(store, crew_id, body):
    """Only flips ``crews.archived``. Revision, members and rules are untouched."""
    if not isinstance(body, dict) or set(body) - {'archived', 'request_id'}:
        raise ValueError('包含不支持的字段')
    if type(body.get('archived')) is not bool:
        raise ValueError('archived 必须是布尔值')
    key = request_key(body.get('request_id'))
    archived = 1 if body['archived'] else 0
    scope = 'archive:' + crew_id
    fingerprint = digest({'archived': archived})
    with store.storage._connect() as db:
        db.execute('BEGIN IMMEDIATE')
        crew = store._crew(db, crew_id)
        old = CrewStore._receipt(db, scope, key, fingerprint)
        if old:
            return store._crew(db, crew_id)
        if archived:
            blocked = crew_busy(db, crew_id)
            if blocked:
                raise CrewConflict(blocked)
        db.execute('UPDATE crews SET archived=? WHERE id=?', (archived, crew_id))
        db.execute('INSERT INTO crew_receipts(scope,request_id,digest,crew_id,revision,message_id) '
                   'VALUES(?,?,?,?,?,NULL)', (scope, key, fingerprint, crew_id, crew['revision']))
        return store._crew(db, crew_id)


def _crew_tables(db):
    rows = db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                      "AND name LIKE 'crew\\_%' ESCAPE '\\'").fetchall()
    return {row[0] for row in rows} | {ROOT_TABLE}


def _schema(db):
    """``{table: (columns, [(from_col, parent_table, to_col)])}`` for every crew table."""
    schema = {}
    for table in _crew_tables(db):
        columns = {row[1] for row in db.execute(f'PRAGMA table_info({table})')}
        keys = [(row[3], row[2], row[4])
                for row in db.execute(f'PRAGMA foreign_key_list({table})')]
        schema[table] = (columns, keys)
    return schema


def _deletion_order(db):
    """Children first: a table is emitted only once nothing still references it."""
    schema = _schema(db)
    remaining = set(schema)
    order = []
    while remaining:
        ready = sorted(table for table in remaining
                       if not any(table in {key[1] for key in schema[other][1]}
                                  for other in remaining if other != table))
        if not ready:
            raise RuntimeError('协作表存在循环引用，无法安全删除')
        for table in ready:
            order.append(table)
            remaining.discard(table)
    return order


def _owned_values(db, table, column, crew_id, seen=None):
    """Concrete values of ``table.column`` that belong to this crew.

    Recursive through foreign keys so tables without ``crew_id`` are still owned
    correctly. Values are parameterized, never interpolated into SQL.
    """
    seen = set(seen or ()) | {table}
    columns, keys = _schema(db)[table]
    values = []
    if table == ROOT_TABLE:
        return [crew_id]
    if 'crew_id' in columns:
        return [row[0] for row in db.execute(
            f'SELECT DISTINCT {column} FROM {table} WHERE crew_id=?', (crew_id,))]
    for from_col, parent, to_col in keys:
        if parent == table or parent in seen:
            continue
        parents = _owned_values(db, parent, to_col, crew_id, seen)
        if not parents:
            continue
        marks = ','.join('?' for _ in parents)
        values.extend(row[0] for row in db.execute(
            f'SELECT DISTINCT {column} FROM {table} WHERE {from_col} IN ({marks})', parents))
    return list(dict.fromkeys(values))


def _delete_crew_rows(db, crew_id):
    """Delete every crew-owned row, children first. Returns the tables it touched."""
    order = _deletion_order(db)
    schema = _schema(db)
    touched = []
    for table in order:
        if table == ROOT_TABLE:
            continue
        columns, keys = schema[table]
        if 'crew_id' in columns:
            db.execute(f'DELETE FROM {table} WHERE crew_id=?', (crew_id,))
            touched.append(table)
            continue
        # No crew_id: derive ownership through the still-present parents.
        removed = False
        for from_col, parent, to_col in keys:
            if parent == table:
                continue
            parents = _owned_values(db, parent, to_col, crew_id)
            if not parents:
                continue
            marks = ','.join('?' for _ in parents)
            db.execute(f'DELETE FROM {table} WHERE {from_col} IN ({marks})', parents)
            removed = True
        if removed:
            touched.append(table)
    db.execute('DELETE FROM crews WHERE id=?', (crew_id,))
    return touched


def _delete_member_conversations(db, crew_id, conversations=None):
    """Member conversations are internal bindings; nothing may survive as an orphan.

    The ids are captured before the crew rows disappear, because
    ``crew_member_sessions`` is itself a crew-owned table.
    """
    from naiba.storage.store import _prune_orphan_message_traces
    if conversations is None:
        conversations = [row[0] for row in db.execute(
            'SELECT conversation_id FROM crew_member_sessions WHERE crew_id=?', (crew_id,))]
    for conversation_id in conversations:
        db.execute('DELETE FROM conversations WHERE id=?', (conversation_id,))
    if conversations:
        _prune_orphan_message_traces(db)
    return conversations


def member_conversation_ids(store, crew_id):
    with store.storage._connect() as db:
        return [row[0] for row in db.execute(
            'SELECT conversation_id FROM crew_member_sessions WHERE crew_id=?', (crew_id,))]


def leftover_tables(store, crew_id):
    """Post-condition used by tests and diagnostics: nothing may still name this crew."""
    leftovers = []
    with store.storage._connect() as db:
        schema = _schema(db)
        for table in _deletion_order(db):
            columns, keys = schema[table]
            if 'crew_id' in columns:
                if db.execute(f'SELECT 1 FROM {table} WHERE crew_id=? LIMIT 1', (crew_id,)).fetchone():
                    leftovers.append(table)
                continue
            for from_col, parent, to_col in keys:
                if parent == table:
                    continue
                parents = _owned_values(db, parent, to_col, crew_id)
                if not parents:
                    continue
                marks = ','.join('?' for _ in parents)
                if db.execute(f'SELECT 1 FROM {table} WHERE {from_col} IN ({marks}) LIMIT 1',
                              parents).fetchone():
                    leftovers.append(table)
                    break
    return leftovers


def delete(store, crew_id):
    """Delete one crew. Repeating the call succeeds without touching anything else."""
    with store.storage._connect() as db:
        if not db.execute('SELECT 1 FROM crews WHERE id=?', (crew_id,)).fetchone():
            return {'deleted': False}
        blocked = crew_busy(db, crew_id)
        if blocked:
            raise CrewConflict(blocked)
        db.execute('BEGIN IMMEDIATE')
        workspaces = [row[0] for row in db.execute(
            'SELECT DISTINCT workspace FROM crew_output_runs WHERE crew_id=?', (crew_id,))]
        upload_paths = [row[0] for row in db.execute(
            'SELECT path_key FROM crew_uploads WHERE crew_id=?', (crew_id,))]
        conversations = member_conversation_ids(store, crew_id)
        _delete_crew_rows(db, crew_id)
        _delete_member_conversations(db, crew_id, conversations)
    _purge_disk(store, crew_id, workspaces, upload_paths)
    return {'deleted': True}


def _purge_disk(store, crew_id, workspaces, upload_paths):
    from pathlib import Path
    for workspace in workspaces:
        try:
            directory = Path(workspace) / '协作产物' / crew_id
            if directory.is_dir():
                for child in sorted(directory.rglob('*'), key=lambda p: len(p.parts), reverse=True):
                    child.unlink() if child.is_file() else child.rmdir()
                directory.rmdir()
        except OSError:
            log.exception('协作产物目录清理失败：%s', crew_id)
    for raw in upload_paths:
        try:
            target = Path(raw)
            if not target.is_file():
                continue
            with store.storage._connect() as db:
                still = db.execute('SELECT 1 FROM crew_uploads WHERE path_key=? OR thumb_key=? LIMIT 1',
                                   (raw, raw)).fetchone()
            if still:
                continue
            target.unlink()
        except OSError:
            log.exception('协作上传文件清理失败：%s', raw)


def batch(store, body):
    """``{action, ids}`` -> ``{action, succeeded, failed}``, mirroring /api/conversations/batch."""
    if not isinstance(body, dict) or set(body) - {'action', 'ids'}:
        raise ValueError('包含不支持的字段')
    action = body.get('action')
    if action not in ('archive', 'unarchive', 'delete'):
        raise ValueError('批量动作无效')
    ids = body.get('ids')
    if not isinstance(ids, list) or not 1 <= len(ids) <= 200:
        raise ValueError('一次可处理 1–200 个协作对话')
    ordered = list(dict.fromkeys(str(item) for item in ids if isinstance(item, str) and item))
    succeeded, failed = [], []
    for crew_id in ordered:
        try:
            if action == 'delete':
                # Single DELETE stays idempotent; batch still reports which ids were already gone.
                if not store.get_crew(crew_id):
                    raise LookupError('协作对话不存在')
                delete(store, crew_id)
            else:
                archive(store, crew_id, {'archived': action == 'archive',
                                         'request_id': f'batch:{action}:{crew_id}'})
            succeeded.append(crew_id)
        except CrewConflict as exc:
            failed.append({'id': crew_id, 'code': 'busy', 'error': str(exc)})
        except LookupError as exc:
            failed.append({'id': crew_id, 'code': 'not_found', 'error': str(exc)})
        except (ValueError, RuntimeError) as exc:
            failed.append({'id': crew_id, 'code': 'invalid', 'error': str(exc)})
    return {'action': action, 'succeeded': succeeded, 'failed': failed}