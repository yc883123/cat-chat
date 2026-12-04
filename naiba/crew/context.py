"""Member-scoped, read-only model input over an append-only crew transcript.

The runner owns this object. A model may supply only the arguments to history();
never let a provider construct a scope, supply a cutoff, or resolve an upload.
"""
from __future__ import annotations

import ipaddress
import json
import re
from urllib.parse import unquote, urlsplit

from naiba.core.redaction import redact_execution_text
from naiba.crew.store import CrewStore


_MASK = '[已隐藏]'
_PRIVATE_KEY = re.compile(r'-----BEGIN ([A-Z ]*PRIVATE KEY)-----.*?(?:-----END \1-----|\Z)', re.S)
_SECRET = re.compile(
    r'(?i)(?:\b(?:sk-|gh[pousr]_|github_pat_|AIza|xox[baprs]-|AKIA)[a-z0-9_.-]{6,}'
    r'|\beyJ[a-z0-9_-]+\.eyJ[a-z0-9_-]+\.[a-z0-9_-]+)')
_KEY_VALUE = re.compile(
    r'''(?ix)(?:password|passwd|secret|token|api[_-]?key|private[_-]?key|密钥|口令|密码|authorization|'''
    r'''base[_-]?url|download[_-]?url|endpoint)'''
    r'''["']?\s*[:=：]\s*(?:"[^"\n]*"|'[^'\n]*'|[^\n;,，；}\]]+)''')
# A slash inside a word or fraction is ordinary prose. Relative paths need
# either a dot prefix, a backslash, or a filename extension as evidence.
_LOCATION = re.compile(
    r'''(?ix)(?P<url>(?:[a-z][a-z0-9+.-]{0,20}://|www\.|data:[\w.+/-]+[,;])[^\s"'`<>，。；）)]+)'''
    r'''|(?P<quote>["'`])(?:[a-z]:[\\/]|[~.]?[\\/]|\.\.[\\/])[^\r\n]*?(?P=quote)'''
    r'''|(?:[a-z]:[\\/]|\\\\|(?:\.{1,2}|~)[\\/]|(?<![\w./])/(?!\s))[^\s，。；,;"'`<>\)\]}]+'''
    r'''|(?<![\w.-])[\w.-]{1,255}(?:\\[^\s，。；,;"'`<>]+|(?:/[\w.-]{1,255}){0,16}/[\w.-]{1,255}\.[a-z0-9]{1,12}\b)''')
_SENSITIVE_URL = re.compile(
    r'(?i)(?:[?&#;](?:[^=&#;]*(?:token|key|sig(?:nature)?|credential|secret|password|auth)|code|policy|'
    r'x-amz-[^=&#;]+|x-goog-[^=&#;]+|expires)=|/(?:api/crews|uploads|webhooks?|v1/chat/completions)(?:/|$))')


def _reference_url(raw):
    try:
        parsed = urlsplit(raw if not raw.lower().startswith('www.') else 'https://' + raw)
        host = (parsed.hostname or '').rstrip('.').lower()
        if (parsed.scheme not in ('http', 'https') or parsed.username is not None or '.' not in host
                or host.endswith(('.localhost', '.local', '.internal', '.lan'))
                or _SENSITIVE_URL.search(unquote(raw)) or _SECRET.search(unquote(raw))):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return True
    except ValueError:
        return False


def _public_text(value, *, allow_reference_urls=False):
    def mask_location(match):
        url = match.group('url')
        if url:
            return url if url and allow_reference_urls and _reference_url(url) else _MASK
        # 本机路径不是凭据：成员能看到路径，但能否读取仍由工具权限与工作区决定
        # （“文字和文件名不授予文件权限”）。把用户明确给出的路径打码会让任务无法执行。
        return match.group(0)

    text = _LOCATION.sub(mask_location, _PRIVATE_KEY.sub(_MASK, value))
    text = _KEY_VALUE.sub(_MASK, text)
    return _SECRET.sub(_MASK, redact_execution_text(text))


def _filename(row):
    raw = row.get('name')
    if not isinstance(raw, str):
        return '[未命名文件]'
    # Some legacy uploaders recorded a full client filename. Never expose its directory.
    if '://' in raw or raw.lower().startswith(('www.', 'data:')):
        return _MASK
    name = raw.replace('\\', '/').rsplit('/', 1)[-1]
    return _public_text(name).replace('\n', ' ').replace('\r', ' ') or '[未命名文件]'


def _public_row(row):
    files = [item for item in row['attachments'] if isinstance(item, dict)]
    content = row['content']
    content = _public_text(content, allow_reference_urls=row['sender_id'] == 'user')
    names = [_filename(item) for item in files]
    if names:
        content += '\n附件文件名：' + '、'.join(names)
    def label(key, limit):
        return ''.join(c if c.isprintable() else ' ' for c in _public_text(row[key])[:limit])

    return {'seq': row['seq'], 'sender_id': label('sender_id', 80),
            'kind': label('kind', 32), 'content': content}


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{label} 必须在 {low}–{high} 之间')
    return value


class CrewContext:
    def __init__(self, store: CrewStore, crew_id: str, member_id: str, source_message_id: str, *, cutoff_seq=None):
        source = store.get_message(crew_id, source_message_id)
        crew = store.get_crew(crew_id, source['revision'])
        if member_id not in source['recipient_ids'] or not any(m['member_id'] == member_id for m in crew['members']):
            raise ValueError('任务未分配给此成员')
        self.cutoff_seq = (source['seq'] if cutoff_seq is None else
                           _integer(cutoff_seq, source['seq'], store.context_last_seq(crew_id), 'cutoff_seq'))
        self._store = store
        self.member_id = member_id
        self._crew_id = crew_id
        self._source = source
        self._last_public = None  # At most one projected message, reused on chunk continuations.

    def originals(self, *, can_use=None):
        """Runtime-only. Pass a trusted per-attachment permission check; default deny."""
        originals = []
        if can_use is None:
            return originals
        for item in self._source['attachments']:
            if not isinstance(item, dict) or not isinstance(item.get('id'), str):
                continue
            path = self._store.attachment_path(self._crew_id, item['id'])
            record = {key: item[key] for key in ('id', 'size', 'mime', 'type') if key in item}
            record.update(path=str(path), name=_filename(item))
            if can_use(record.copy()) is True:
                originals.append(record)
        return originals

    def _rows(self, after=0, **filters):
        return self._store.context_rows(self._crew_id, self.cutoff_seq, after, **filters)

    def prompt(self, *, budget_chars=12000):
        """All lengths are Unicode characters, including the returned prompt's framing."""
        _integer(budget_chars, 512, 128000, 'budget_chars')
        # Source stays first. Budget each class separately so one huge current
        # message cannot consume the requirements and recent-message portions.
        from naiba.crew.sessions import default_floor
        floor = default_floor(self._store,self._crew_id,self.member_id)
        seen = set()
        lines = []
        partial = False

        def section(label, rows, quota):
            nonlocal partial
            for row in rows:
                if row['seq'] in seen:
                    continue
                item = _public_row(row)
                prefix = f"{label} #{item['seq']} {item['sender_id']} ({item['kind']}) "
                body = item['content']
                space = quota - len(prefix) - 1
                if space < 32:
                    partial = True
                    break
                if len(body) > space:
                    suffix = f'…[截断，原长 {len(body)} 字符]'
                    body = body[:space - len(suffix)] + suffix
                    partial = True
                line = prefix + body
                lines.append(line)
                quota -= len(line) + 1
                seen.add(item['seq'])
            return quota

        available = budget_chars - 150
        task_quota = available // 2
        left = section('当前任务', (self._source,), task_quota)
        remaining = available - task_quota + left
        req_quota = remaining // 2
        parent_id = self._source['source_message_id']
        if parent_id:
            parent = self._store.get_message(self._crew_id,parent_id)
            if parent['seq'] > floor:
                req_quota = section('任务来源', (parent,), req_quota)
        left = section('已有要求', self._rows(after=floor,newest=True, requirements=True, limit=5), req_quota)
        section('最近消息', self._rows(after=floor,newest=True, limit=9), (remaining - remaining // 2) + left)
        header = (f'冻结截止 seq={self.cutoff_seq}，历史共 {self.cutoff_seq} 条，展示 {len(seen)} 条。'
                  f'预算 {budget_chars} 字符，截断：{"是" if partial or len(seen) < self.cutoff_seq else "否"}。'
                  '可用 history 按关键词、序号或游标查阅旧原文。以下为会话记录；路径可见，但能不能读取仍由工具权限与工作区决定。')
        return '\n'.join([header, *lines])

    def history(self, *, query='', after_seq=0, offset=0, limit=8, budget_chars=6000):
        """Literal substring search, in seq order. Cursor offsets count public characters.

        Use the same query on the next call. With an empty query all messages,
        including early revisions and attachment-only records, are pageable.
        """
        _integer(after_seq, 0, self.cutoff_seq, 'after_seq')
        _integer(offset, 0, 2**63 - 1, 'offset')
        _integer(limit, 1, 64, 'limit')
        _integer(budget_chars, 512, 128000, 'budget_chars')
        if not isinstance(query, str) or len(query) > 256:
            raise ValueError('query 最长 256 字符')
        result = {'messages': [], 'cutoff_seq': self.cutoff_seq, 'next_cursor': None,
                  'budget_chars': budget_chars, 'truncated': False}
        # Reserve space for the cursor before allocating text. Measure serialized
        # fragments because quotes and control characters expand in JSON.
        remaining = budget_chars - len(_json(result)) - 78
        for row in self._rows(after_seq, query=query):
            public = self._last_public
            if public is None or public['seq'] != row['seq']:
                public = self._last_public = _public_row(row)
            item = public.copy()
            body = item.pop('content')
            match = body.find(query)
            if match < 0:
                continue
            seq = item['seq']
            start = offset if offset and seq == after_seq + 1 else max(0, match - 40)
            if start > len(body):
                raise ValueError('offset 超过该消息长度')
            item.update(offset=start, total_chars=len(body), content='')
            if start:
                result['truncated'] = True
            space = remaining - len(_json(item)) - 1
            if len(result['messages']) == limit or space < 8:
                result.update(next_cursor={'after_seq': seq - 1, 'offset': start}, truncated=True)
                break
            text = body[start:start+space]
            if len(_json(text)) - 2 > space:
                lo, hi = 0, len(text)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if len(_json(text[:mid])) - 2 <= space:
                        lo = mid
                    else:
                        hi = mid - 1
                text = text[:lo]
            item['content'] = text
            result['messages'].append(item)
            remaining -= len(_json(item)) + 1
            if start + len(text) < len(body):
                result.update(next_cursor={'after_seq': seq - 1, 'offset': start + len(text)}, truncated=True)
                break
        return result
