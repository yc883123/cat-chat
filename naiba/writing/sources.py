"""Read-only adaptation sources. Never hand a live manuscript to a generation."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from naiba.core.novel_split import split_chapters
from naiba.novel.prompts import estimate_input_tokens


def fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def text(value: Any, name: str, limit: int = 100_000, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{name}须为不超过 {limit} 字的文本")
    if required and not value.strip():
        raise ValueError(f"请填写{name}")
    return value


def number(value: Any, name: str, maximum: int = 9999) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"{name}需要是 1 到 {maximum} 之间的整数")
    return value


def pasted(raw: str) -> list[dict]:
    parts = split_chapters(text(raw, "原文", 8_000_000, required=True), max_len=max(6000, len(raw)))
    return [{"i": i, "title": row["title"], "content": row["body"], "version": "粘贴原文"}
            for i, row in enumerate(parts, 1)]


def snapshot(source: dict, writer, novel) -> dict:
    if not isinstance(source, dict):
        raise ValueError("请先选择原文")
    kind = source.get("module")
    book_id = str(source.get("book_id") or "")
    ids = source.get("ids")
    if not isinstance(ids, list) or not ids or any(type(n) is not int or not 1 <= n <= 9999 for n in ids):
        raise ValueError("请先选择要改编的章节")
    if ids != sorted(set(ids)):
        raise ValueError("原文章号需要按顺序选择，不能重复")
    refs = source.get("manuscripts") or {}
    if not isinstance(refs, dict):
        raise ValueError("请选择稿件版本")
    if kind == "writer":
        rows = []
        with writer._lock:
            manifest = writer._load_manifest(book_id)
            title = manifest["title"]
            for i in ids:
                chapter = writer.get_chapter(book_id, i, manifest=manifest)
                if not chapter["current_version_id"] or not chapter["content"].strip():
                    raise ValueError(f"第 {i} 章还没有保存正文")
                rows.append({"i": i, "title": chapter["title"], "content": chapter["content"],
                             "version": chapter["current_version_id"]})
    elif kind == "novel":
        material = novel.preflight_chapters(book_id, ids, refs)
        title = material["manifest"]["title"]
        rows = [{"i": row["i"], "title": row["title"], "content": row["content"],
                 "version": row["manuscript_id"], "label": row["manuscript_label"]}
                for row in material["chapters"]]
    elif kind == "paste":
        parts = pasted(source.get("text"))
        if ids[-1] > len(parts):
            raise ValueError("原文范围已变，请重新选章")
        rows = [parts[n - 1] for n in ids]
        title = "上传或粘贴的原文"
    else:
        raise ValueError("请指定原文来源")
    if not rows or any(not row["content"].strip() for row in rows):
        raise ValueError("所选章节有空正文")
    return {"module": kind, "book_id": book_id, "title": title, "ids": ids,
            "manuscripts": {str(n): str(refs[str(n)]) for n in ids if refs.get(str(n))},
            "rows": rows, "fingerprint": fingerprint(rows)}


def check_range(idea: str, ids: list[int]) -> None:
    match = re.search(r"(?:第\s*)?(\d+)\s*(?:章\s*)?[-－~～—–至到]\s*(?:第\s*)?(\d+)\s*章", idea)
    first = re.search(r"前\s*(\d+|[一二三四五六七八九十两]+)\s*章", idea)
    if match:
        start, end = map(int, match.groups())
    elif first:
        value = first.group(1).replace("两", "二")
        digits = "零一二三四五六七八九"
        if value.isdecimal():
            end = int(value)
        elif len(value) == 1 and value in digits:
            end = digits.index(value)
        elif re.fullmatch("[一二三四五六七八九]?十[一二三四五六七八九]?", value):
            a, b = value.split("十")
            end = digits.index(a or "一") * 10 + digits.index(b or "零")
        else:
            return
        start = 1
    else:
        return
    if start != ids[0] or end != ids[-1] or end - start + 1 != len(ids):
        raise ValueError(f"要求写的是第 {start}–{end} 章，与勾选的原文不同。请修改要求或重新选章。")


def batches(rows: list[dict], window: int, overhead: int) -> list[list[dict]]:
    # 未知窗口采用保守分批值，真实完整提示词仍由执行端核算。
    budget = min(24000, (window or 16000) - overhead - max(2048, (window or 16000) // 4))
    if budget < 512:
        raise ValueError("创作要求已占满可用上下文，请缩短要求或换长上下文模型")
    groups, group, used = [], [], 0
    for row in rows:
        content = row["content"]
        size = estimate_input_tokens(content)
        step = max(1, budget - 96) if size + 96 > budget else len(content)
        for offset in range(0, len(content), step):
            part = content[offset:offset + step]
            cost = estimate_input_tokens(part) + 96
            if group and used + cost > budget:
                groups.append(group)
                group, used = [], 0
            group.append({"i": row["i"], "offset": offset, "length": len(part)})
            used += cost
    return groups + ([group] if group else [])


def material(rows: list[dict], group: list[dict]) -> str:
    lookup = {row["i"]: row for row in rows}
    parts = []
    for ref in group:
        row = lookup[ref["i"]]
        start, end = ref["offset"], ref["offset"] + ref["length"]
        parts.append(f"第{row['i']}章 {row['title']}（第{start + 1}–{end}字）\n{row['content'][start:end]}")
    return "\n\n".join(parts)
