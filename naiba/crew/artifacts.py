"""Crew output routing. Bind once from the host ledger; never infer ownership from a path."""
from dataclasses import dataclass
import hashlib
import os
import ntpath
from pathlib import Path, PureWindowsPath
import re
import tempfile
from urllib.parse import parse_qs, urlsplit

from naiba import net
from naiba.core.media_types import media_kind_of


ROOT = '协作产物'


def migrate(db):
    db.execute('''CREATE TABLE IF NOT EXISTS crew_output_runs (
        run_id TEXT NOT NULL REFERENCES crew_run_bindings(run_id), conversation_id TEXT NOT NULL,
        crew_id TEXT NOT NULL REFERENCES crews(id), task_id TEXT NOT NULL, workspace TEXT NOT NULL, PRIMARY KEY(run_id,conversation_id))''')
    db.execute('''CREATE TABLE IF NOT EXISTS crew_artifacts (
        id INTEGER PRIMARY KEY, crew_id TEXT NOT NULL REFERENCES crews(id), run_id TEXT NOT NULL REFERENCES crew_run_bindings(run_id), conversation_id TEXT NOT NULL,
        path TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL, UNIQUE(crew_id,path))''')
    db.execute('CREATE INDEX IF NOT EXISTS crew_artifacts_page ON crew_artifacts(crew_id,id)')


def bind(storage, run_id, conversation_id, workspace):
    with storage._connect() as db:
        row = db.execute('''SELECT b.crew_id, coalesce(c.root_id,b.source_message_id) AS task_id
            FROM crew_run_bindings b LEFT JOIN crew_model_calls c USING(run_id)
            WHERE b.run_id=?''', (run_id,)).fetchone()
        if not row or not workspace:
            raise ValueError('协作产物缺少任务绑定或工作区')
        db.execute('''INSERT INTO crew_output_runs VALUES(?,?,?,?,?) ON CONFLICT(run_id,conversation_id) DO NOTHING''',
                   (run_id,conversation_id,*row,str(Path(workspace).resolve())))
    scope = lookup(storage, run_id, conversation_id)
    if not scope:
        raise ValueError('协作产物来源不匹配')
    return scope


def lookup(storage, run_id, conversation_id):
    if not run_id or not hasattr(storage, '_connect'):
        return None
    with storage._connect() as db:
        row = db.execute('SELECT * FROM crew_output_runs WHERE run_id=? AND conversation_id=?',
                         (run_id,conversation_id)).fetchone()
    return Scope(storage, **dict(row)) if row else None


def page(storage, cid, before=None, limit=40):
    before = int(before) if before is not None else 2**63-1
    if not 0 < before < 2**63:
        raise ValueError('产物游标无效')
    with storage._connect() as db:
        rows = db.execute('''SELECT a.id,a.name,a.kind,a.path,r.task_id,b.member_id FROM crew_artifacts a
            JOIN crew_output_runs r ON r.run_id=a.run_id AND r.conversation_id=a.conversation_id JOIN crew_run_bindings b ON b.run_id=r.run_id
            WHERE a.crew_id=? AND a.id<? ORDER BY a.id DESC LIMIT ?''', (cid,before,limit+1)).fetchall()
    return {'items':[dict(r) for r in rows[:limit]], 'more':len(rows)>limit}


def download_path(storage, crew_id, artifact_id):
    with storage._connect() as db:
        row = db.execute('SELECT run_id,conversation_id,path FROM crew_artifacts WHERE crew_id=? AND id=?',
                         (crew_id,artifact_id)).fetchone()
    if row:
        scope = lookup(storage,row[0],row[1])
        path = Path(row[2])
        if path.is_relative_to(scope.directory) and scope.target(str(path)) == path and path.is_file():
            return path
    raise LookupError('本组产物不存在或已移动')


@dataclass(frozen=True)
class Scope:
    storage: object
    run_id: str
    conversation_id: str
    crew_id: str
    task_id: str
    workspace: str

    @property
    def directory(self):
        if not all(re.fullmatch('[0-9a-f]{32}', key) for key in (self.crew_id,self.task_id)):
            raise ValueError('协作产物目录标识无效')
        root = Path(self.workspace) / ROOT / self.crew_id / self.task_id
        if root.resolve() != root:
            raise ValueError('协作产物目录含重定向')
        return root

    def target(self, raw):
        if not isinstance(raw,str) or not raw.strip():
            raise ValueError('需要产物文件名')
        path = Path(raw)
        if path.is_absolute():
            if path.is_relative_to(self.directory):
                path = path.relative_to(self.directory)
            elif path.is_relative_to(self.workspace):
                path = path.relative_to(self.workspace)
        win = PureWindowsPath(path)
        if (not win.parts or win.anchor or win.parts[0].casefold() == ROOT.casefold() or
                any(p=='..' or p.endswith((' ','.')) or re.search(r'[<>:"|?*\x00-\x1f]',p)
                    or (ntpath.isreserved(p) if hasattr(ntpath,"isreserved") else PureWindowsPath(p).is_reserved()) for p in win.parts)):
            raise ValueError('协作文件须位于当前任务目录内')
        target = self.directory.joinpath(*win.parts)
        if target.resolve() != target or target.is_dir():
            raise ValueError('产物目标无效或含重定向')
        return target

    def record(self, path, name=None):
        path = Path(path)
        if not path.is_relative_to(self.directory) or self.target(str(path)) != path or not path.is_file():
            raise ValueError('协作产物未写入当前任务目录')
        with self.storage._connect() as db:
            db.execute('''INSERT INTO crew_artifacts(crew_id,run_id,conversation_id,path,name,kind) VALUES(?,?,?,?,?,?)
                ON CONFLICT(crew_id,path) DO UPDATE SET run_id=excluded.run_id,conversation_id=excluded.conversation_id''',
                       (self.crew_id,self.run_id,self.conversation_id,str(path),name or path.name,media_kind_of(str(path)) or 'file'))
        return str(path)

    def store_stream(self, stream, name):
        name = PureWindowsPath(name).name
        # Validate the leaf before deriving a content-addressed name. Never overwrite an old file.
        self.target(name)
        self.directory.mkdir(parents=True,exist_ok=True)
        digest = hashlib.sha256()
        with tempfile.NamedTemporaryFile(dir=self.directory, suffix='.part',delete=False) as out:
            tmp = Path(out.name)
            try:
                for chunk in iter(lambda:stream.read(1024*1024),b''):
                    digest.update(chunk)
                    out.write(chunk)
                out.close()
                destination = self.target(f'{digest.hexdigest()[:20]}_{name}')
                if not destination.exists():
                    os.replace(tmp,destination)
                return self.record(destination,name)
            finally:
                out.close()
                tmp.unlink(missing_ok=True)

    def fetch_comfy(self, base, url):
        # Only URLs built from this job's /history outputs arrive here, never free-form tool text.
        parts = urlsplit(url)
        if parts.scheme not in ('http','https') or url.split('?',1)[0] != base.rstrip('/')+'/view':
            raise ValueError('ComfyUI 产物地址与提交目标不匹配')
        name = parse_qs(parts.query)['filename'][0]
        with net.open(url,timeout=120) as stream:
            return self.store_stream(stream,name)
