"""Deterministic, bounded extraction of newly fetched HTML tool responses."""
from __future__ import annotations

import codecs
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit

MAX_OUTPUT_CHARS = 24000
MAX_LINKS = 30
_SKIP = {"script", "style", "template", "noscript", "svg", "canvas", "head", "nav", "footer"}
_BLOCK = {"p", "div", "section", "article", "main", "br", "li", "tr", "h1", "h2", "h3", "h4", "blockquote", "header", "table"}
_RESOURCE = re.compile(r"\.(?:css|js|ico|png|jpe?g|gif|webp|svg|avif|woff2?)(?:$|[?#])", re.I)


def is_html(data: bytes, content_type: str) -> bool:
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime in {"text/html", "application/xhtml+xml"}:
        return True
    if mime.endswith("json"):
        return False
    start = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return bool(re.match(br"(?:<\?xml[^>]*>\s*)?(?:<!doctype\s+html\b|<html\b)", start))


def _decode(data: bytes, content_type: str) -> tuple[str, bool]:
    candidates = []
    if data.startswith(codecs.BOM_UTF8):
        candidates.append("utf-8-sig")
    elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        candidates.append("utf-16")
    declared = re.search(r"charset\s*=\s*['\"]?([\w.-]+)", content_type, re.I)
    meta = re.search(br"<meta\b[^>]*charset\s*=\s*['\"]?([\w.-]+)", data[:4096], re.I)
    if declared:
        candidates.append(declared[1])
    if meta:
        candidates.append(meta[1].decode("ascii"))
    candidates.extend(("utf-8", "gb18030"))
    for encoding in candidates:
        try:
            return data.decode(encoding), False
        except (LookupError, UnicodeError):
            continue
    return data.decode("utf-8", errors="replace"), True


class _Page(HTMLParser):
    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.stack = []
        self.parts = []
        self.main_parts = []
        self.links = []
        self.main_links = []
        self.title = []
        self.body_seen = False
        self.challenge = False
        self.login = False
        self.scripts = False
        self.anchor = None
        self.current_anchor = None

    def _hidden(self):
        return any(hidden for _, hidden in self.stack)

    def _main(self):
        return any(tag in {"main", "article"} for tag, _ in self.stack)

    def _text(self, text):
        self.parts.append(text)
        if self._main():
            self.main_parts.append(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "body":
            self.body_seen = True
        if tag == "script":
            self.scripts = True
        if tag in {"form", "iframe", "input", "div", "script"}:
            marker = " ".join(str(attrs.get(k, "")) for k in ("id", "class", "name", "src", "action")).lower()
            self.challenge |= any(x in marker for x in ("captcha", "challenge-platform", "cf-chl", "turnstile", "recaptcha"))
        self.login |= tag == "input" and attrs.get("type", "").lower() == "password"
        hidden = tag in _SKIP or "hidden" in attrs or attrs.get("aria-hidden") == "true" or bool(re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", attrs.get("style", ""), re.I))
        if tag not in {"br", "hr", "img", "input", "meta", "link", "source", "wbr", "area", "base", "embed"}:
            self.stack.append((tag, hidden))
        if not self._hidden():
            if tag in _BLOCK:
                self._text("\n")
            if tag == "td" or tag == "th":
                self._text(" | ")
            if tag == "a":
                url = urljoin(self.base, attrs.get("href", ""))
                if attrs.get("href") and urlsplit(url).scheme in {"http", "https"} and not _RESOURCE.search(url):
                    self.anchor = (url, [], self._main())
                    self.current_anchor = self.anchor

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor:
            url, label, main = self.anchor
            item = (url, " ".join("".join(label).split())[:200])
            self.links.append(item)
            if main:
                self.main_links.append(item)
            self.anchor = None
            self.current_anchor = None
        if tag in _BLOCK and not self._hidden():
            self._text("\n")
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if any(tag == "title" for tag, _ in self.stack):
            self.title.append(data)
        if not self._hidden():
            self._text(data)
            if self.current_anchor:
                self.current_anchor[1].append(data)


def extract_html(data: bytes, *, content_type: str, status: int, request_url: str,
                 final_url: str, max_bytes: int, truncated: bool, content_encoding: str = "") -> str:
    """Return a fixed-format result within the model-visible character budget."""
    if content_encoding.strip().lower() not in {"", "identity"}:
        return f"HTTP {status}\n内容状态：无法提取压缩响应（{content_encoding[:40]}），未取得正文。\n读取上限：{max_bytes} 字节"
    text, decode_error = _decode(data, content_type)
    page = _Page(final_url)
    parse_error = False
    try:
        page.feed(text)
        page.close()
    except Exception:
        parse_error = True
    title = " ".join("".join(page.title).split())[:500]
    parts = page.main_parts if "".join(page.main_parts).strip() else page.parts
    body = "\n".join(line for part in "".join(parts).splitlines() if (line := " ".join(part.split())))
    challenge_title = bool(re.search(r"验证码|人机验证|安全验证|访问验证|just a moment|verify.*human|captcha|security check", title, re.I))
    if page.challenge or challenge_title:
        state = "需要验证，未取得正文"
        body = body[:600]
    elif status in {401, 403}:
        state = "访问受限" + ("，需要登录" if page.login else "")
    elif status == 429:
        state = "请求受限"
    elif page.login and len(body) < 1000:
        state = "需要登录，未取得正文"
    elif not body:
        state = "未获得可读正文" + ("，可能需要 JavaScript" if page.scripts else "")
    else:
        state = "已提取可读内容"
    if parse_error:
        state += "；页面解析异常，仅保留已提取片段"
    if decode_error:
        state += "；部分字节无法解码，已用替代字符显示"
    completeness = f"读取截断，已达到读取上限 {max_bytes} 字节，总长度未知" if truncated else "响应已读完"
    if truncated and not body:
        completeness += "，尚未读取到正文"
    links = []
    seen = set()
    for url, label in page.main_links + page.links:
        if url not in seen:
            seen.add(url)
            links.append((url, label))
    header = f"HTTP {status}\n请求地址：{request_url[:1500]}\n最终地址：{final_url[:1500]}\n页面标题：{title or '（无）'}\n内容状态：{state}\n完整性：{completeness}\n"
    link_budget = 4000
    displayed = []
    for url, label in links[:MAX_LINKS]:
        line = f"- {label or '链接'} {url}"
        if sum(len(item) + 1 for item in displayed) + len(line) > link_budget:
            break
        displayed.append(line)
    tail = f"\n来源链接（共 {len(links)} 条，已展示 {len(displayed)} 条）：\n" + "\n".join(displayed)
    budget = max(0, MAX_OUTPUT_CHARS - len(header) - len(tail) - 100)
    shown = body[:budget]
    note = f"可读文字（共 {len(body)} 字符，已展示 {len(shown)} 字符" + ("，文字截断" if len(shown) < len(body) else "") + "）：\n"
    return header + note + shown + tail
