# -*- coding: utf-8 -*-
"""织书台存储层：原创作品、设定/大纲/正文版本、导入暂存与原子持久化。

设计要点（实施计划 §5）：

1. **作品独立目录**：`data/studio/writer/<book-id>/`，与拆书匠（`studio/novel/`）
   互不混库；删除、导出、导入的作用范围都严格限定在本域根目录内。
2. **单章一文件**：`chapters/0001.json` 只存索引（标题、梗概、版本指针），
   正文在 `chapter-versions/0001/<id>.json`——改一章不重写整本，坏文件不拖累其它章。
3. **版本不可变**：AI 写回、人工保存、恢复旧版本都产生新版本文件并切换当前指针，
   原版本内容绝不原地改写；重写先跑任务，成功后才切换，禁止先清空旧正文。
4. **原子写**：同目录临时文件 + `os.replace`（照 `naiba/novel/service.py` 的范式）。
5. **revision 乐观并发**：作品级 `revision` 保护设定、大纲与章节顺序；每章另有
   `chapter.revision`，写某一章不因用户编辑别的章而产生假冲突。
6. **导入暂存**：启元 `作品存档.json` 先落 `_imports/<import-id>/`，预览确认后才
   创建正式作品目录；导入不修改原文件、不迁入旧任务历史。

目录布局::

    studio/writer/<book-id>/
      book.json                         作品索引、当前版本指针、章节顺序、活动流水线
      setup/<version-id>.json           设定版本
      outlines/<version-id>.json        大纲版本
      chapters/0001.json                章节索引与版本元数据，不存整本正文
      chapter-versions/0001/<id>.json   单章正文版本
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import threading
from contextlib import contextmanager
import time
import uuid
from pathlib import Path
from typing import Any

from naiba.core.fsutil import atomic_write_bytes, atomic_write_json
from naiba.core.contracts import (
    WRITING_KIND_KEY, WRITING_CREATE_KEY, WRITER_REPORT_AVAILABLE_KEY,
    WRITER_PIPELINE_NEEDS_USER, WRITER_PIPELINE_STOPPING,
    WriterChapterBaseline, WriterExportResult, WriterPreviousChapter,
    WORK_GLOBAL_SYSTEM_PROMPT_KEY, WORK_GLOBAL_SYSTEM_PROMPT_REVISION_KEY,
    WRITER_OUTPUT_MODE_KEY, WRITER_PENDING_USER_KEY, WRITER_PENDING_ACCEPTED_KEY,
    WRITER_DECISION_HISTORY_KEY, WRITER_DECISION_DIGEST_KEY,
)

# 作品清单版本：首版为 1。
SCHEMA_VERSION = 1
# 作品 / 导入 ID：前缀 + 日期 + 随机后缀，禁止用户输入参与路径（与拆书匠同构）。
BOOK_ID_PATTERN = re.compile(r"^wb-[0-9]{8}-[0-9a-f]{12}$")
IMPORT_ID_PATTERN = re.compile(r"^wi-[0-9]{8}-[0-9a-f]{12}$")
# 版本记录 ID：`su-` 设定 / `ol-` 大纲 / `cv-` 正文 / `pl-` 流水线，删除后不复用。
VERSION_ID_PATTERN = re.compile(r"^(su|ol|cv)-[0-9a-f]{12}$")
PIPELINE_ID_PATTERN = re.compile(r"^pl-[0-9a-f]{12}$")
CHAPTER_FILE_PATTERN = re.compile(r"^([0-9]{4})\.json$")

TITLE_MAX = 200
# 导入上传上限：存档是完整应用状态 JSON，正常远小于 20 MiB，超了如实拒绝。
MAX_IMPORT_BYTES = 20 * 1024 * 1024
# 作品目录总量上限：导入、编辑、AI 写回共用这一条，超了整项拒绝。
MAX_BOOK_BYTES = 256 * 1024 * 1024
# 导入暂存保留时长：确认入库前一直有效，失败导入不长期占盘。
IMPORT_TTL_SECONDS = 24 * 3600
# 单章正文字数上限（防御性）：模型单章产出远小于这个值，超过说明输入被污染。
CHAPTER_CONTENT_MAX_CHARS = 200_000
# 设定 / 大纲单版本文本槽上限（防御性，与 prompts 的槽位预算分层）。
SETUP_TEXT_MAX_CHARS = 60_000
# 批次三（设定细化）：标签 5→20、雷区 200→5000、参考作品、角色分主配。
TAGS_MAX = 20
AVOID_MAX = 5_000
VIBE_MAX = 500
REFS_MAX = 8
REF_DIMS = ("故事背景", "世界观", "叙事节奏", "人物关系", "语言风格")
LEAD_MAX = 9
SIDE_MAX = 99
CHAR_TEXT_MAX = 200
CHAR_LONG_MAX = 1_000

# Waiting for the user is durable but not runnable by the polling worker.
PIPELINE_STATUSES = ("running", WRITER_PIPELINE_STOPPING, WRITER_PIPELINE_NEEDS_USER,
                     "done", "failed", "cancelled", "interrupted", "conflict")

# ---- 章末状态（跨章连贯性修复计划 §三.B） ----
# 状态按「来源正文版本」关联：状态记录里固化 source_version_id + 内容指纹，
# 读侧用它对章节当前指针判活——重写/换版本后旧状态自动失效（effective=stale），
# 重建即对当前版本重新提取。状态文件是派生数据：写入不推进作品 revision，
# 提取失败落 failed 记录（state=None），绝不让空状态伪装成有效状态。
CHAPTER_STATE_SCHEMA = 1
CHAPTER_STATE_KEYS = ("characters", "relations", "knowledge", "events", "open_threads", "next_hooks")
CHAPTER_STATE_CHAR_MAX = 30
CHAPTER_STATE_ITEM_MAX = 200
CHAPTER_STATE_LIST_MAX = {"characters": 30, "relations": 20, "knowledge": 20,
                          "events": 12, "open_threads": 12, "next_hooks": 8}
CHAPTER_STATE_SUBITEM_MAX = 6
# 新章生成读取的前序状态窗口：最近 N 章的有效章末状态（再远的不进上下文）。
CHAPTER_STATE_WINDOW = 4
OUTPUT_MODES = ("json", "freeform")
DEFAULT_OUTPUT_MODE = "json"


def normalize_output_mode(value: Any) -> str:
    mode = str(value or "").strip().lower()
    return mode if mode in OUTPUT_MODES else DEFAULT_OUTPUT_MODE


def normalize_freeform_outputs(raw: Any) -> list[dict[str, Any]]:
    rows = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        step = str(item.get("step") or "").strip()[:40]
        text = str(item.get("text") or "").strip()
        if not step or not text:
            continue
        rows.append({
            "step": step,
            "label": str(item.get("label") or step).strip()[:80],
            "text": text[:SETUP_TEXT_MAX_CHARS],
            "task_id": str(item.get("task_id") or "").strip()[:120],
            "updated_at": int(item.get("updated_at") or 0),
        })
    return rows[-30:]


def normalize_chapter_state(raw: Any) -> dict[str, Any]:
    """把提取结果收敛成可落盘的章末状态：未知键丢弃、超长截断、空状态拒绝。

    只收结构化事实；「待确认」的推断由提取层决定是否写入，这里不做内容判断。
    """
    if not isinstance(raw, dict):
        raise WriterStoreError("章末状态必须是 JSON 对象")
    normalized: dict[str, Any] = {}
    total = 0
    characters: list[dict[str, Any]] = []
    for item in (raw.get("characters") if isinstance(raw.get("characters"), list) else [])[:CHAPTER_STATE_CHAR_MAX]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()[:60]
        if not name:
            continue
        characters.append({
            "name": name,
            "presence": str(item.get("presence") or "出场").strip()[:20],
            "location": str(item.get("location") or "").strip()[:100],
            "condition": str(item.get("condition") or "").strip()[:100],
        })
    if characters:
        normalized["characters"] = characters
        total += len(characters)
    relations: list[dict[str, Any]] = []
    for item in (raw.get("relations") if isinstance(raw.get("relations"), list) else [])[:CHAPTER_STATE_LIST_MAX["relations"]]:
        if not isinstance(item, dict):
            continue
        between_raw = item.get("between") if isinstance(item.get("between"), list) else []
        between = [str(b or "").strip()[:60] for b in between_raw if str(b or "").strip()]
        change = str(item.get("change") or "").strip()[:CHAPTER_STATE_ITEM_MAX]
        if not between or not change:
            continue
        relations.append({"between": between[:3], "change": change})
    if relations:
        normalized["relations"] = relations
        total += len(relations)
    knowledge: list[dict[str, Any]] = []
    for item in (raw.get("knowledge") if isinstance(raw.get("knowledge"), list) else [])[:CHAPTER_STATE_LIST_MAX["knowledge"]]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()[:60]
        if not name:
            continue

        def _str_list(key: str) -> list[str]:
            values = item.get(key) if isinstance(item.get(key), list) else []
            rows = [str(v or "").strip()[:100] for v in values if str(v or "").strip()]
            return rows[:CHAPTER_STATE_SUBITEM_MAX]

        known = _str_list("known")
        unknown = _str_list("unknown")
        if not known and not unknown:
            continue
        knowledge.append({"name": name, "known": known, "unknown": unknown})
    if knowledge:
        normalized["knowledge"] = knowledge
        total += len(knowledge)
    for key in ("events", "open_threads", "next_hooks"):
        values = raw.get(key) if isinstance(raw.get(key), list) else []
        rows = [str(v or "").strip()[:CHAPTER_STATE_ITEM_MAX]
                for v in values[:CHAPTER_STATE_LIST_MAX[key]] if str(v or "").strip()]
        if rows:
            normalized[key] = rows
            total += len(rows)
    if not total:
        raise WriterStoreError("章末状态为空；提取结果里没有任何可用事实")
    return {key: normalized[key] for key in CHAPTER_STATE_KEYS if key in normalized}


def _content_fingerprint(content: str) -> str:
    """正文内容指纹（诊断用）：版本不可变，主判定以 source_version_id 为准。"""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]



class WriterStoreError(ValueError):
    """织书台域的输入/状态错误（用户可读，由 API 边界转成 4xx）。"""


class WriterConflictError(WriterStoreError):
    """乐观并发冲突：revision 对不上，调用方应重新读取后再改（对应 409）。"""


def _now_ms() -> int:
    return int(time.time() * 1000)


def _hex12() -> str:
    return uuid.uuid4().hex[:12]


def new_version_id(prefix: str) -> str:
    return f"{prefix}-{_hex12()}"


def clean_title(name: str) -> str:
    """书名落文件名时清洗：只用于导出文件名等展示场景，不作路径主键。"""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t\x00-\x1f]', "_", str(name or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned[:80] or "未命名"


# 分部大纲（3.9.13）：大纲从「章节数组」变成「几万字的文字，可分部」。
PARTS_MAX = 20
PART_TEXT_MAX = 200_000
# 单章字数限制（0 = 不限）与结尾策略，跟着作品走（章节页设定，正文页使用）。
# 8000/9000 是第三次反馈补的档：阅读平台按章订阅，常见单章 4000–9000 字。
CHAPTER_CHARS_CHOICES = (0, 2000, 3000, 4000, 6000, 8000, 9000)
ENDING_CHOICES = ("suspense", "natural", "hook")


def normalize_outline_parts(raw: Any, *, min_parts: int = 1,
                            max_parts: int = PARTS_MAX) -> list[dict[str, Any]]:
    """把分部大纲收敛成 `{no,title,text}` 列表；部号必须唯一且连续。"""
    if not isinstance(raw, list):
        raise WriterStoreError("大纲分部必须是数组")
    parts: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise WriterStoreError("大纲分部必须是对象数组")
        no_raw = item.get("no", len(parts) + 1)
        if isinstance(no_raw, bool) or not isinstance(no_raw, int):
            raise WriterStoreError("部号必须是整数")
        text = str(item.get("text") or "")
        if len(text) > PART_TEXT_MAX:
            raise WriterStoreError(f"第 {no_raw} 部大纲超过 {PART_TEXT_MAX} 字符上限")
        title = str(item.get("title") or "").strip()[:80] or f"第 {no_raw} 部"
        parts.append({"no": no_raw, "title": title, "text": text})
    if not min_parts <= len(parts) <= max_parts:
        raise WriterStoreError(f"分部数需要在 {min_parts}–{max_parts} 之间（当前 {len(parts)}）")
    nos = [int(row["no"]) for row in parts]
    if len(set(nos)) != len(nos):
        raise WriterStoreError("部号不能重复")
    ordered = sorted(nos)
    if ordered != list(range(1, len(ordered) + 1)):
        raise WriterStoreError("部号必须从 1 开始连续")
    return sorted(parts, key=lambda row: int(row["no"]))


def normalize_chapter_plan(manifest: dict[str, Any]) -> dict[str, Any]:
    """章节计划（单章字数 / 结尾策略）的归一与默认值。"""
    plan = manifest.get("chapter_plan") if isinstance(manifest.get("chapter_plan"), dict) else {}
    try:
        chars = int(plan.get("chars") or 0)
    except (TypeError, ValueError):
        chars = 0
    ending = str(plan.get("ending") or "suspense")
    return {
        "chars": chars if chars in CHAPTER_CHARS_CHOICES else 0,
        "ending": ending if ending in ENDING_CHOICES else "suspense",
    }


def outline_parts_text(parts: list[dict[str, Any]]) -> str:
    """拼接成一整篇文字（单部作品直接就是这一篇）。"""
    if not parts:
        return ""
    if len(parts) == 1:
        return str(parts[0].get("text") or "")
    return "\n\n".join(
        f"【{row.get('title') or ('第 %d 部' % int(row.get('no') or 0))}】\n{row.get('text') or ''}"
        for row in parts
    )


def _clamp_text(value: Any, limit: int, *, what: str) -> str:
    text = str(value or "")
    if len(text) > limit:
        raise WriterStoreError(f"{what}超过 {limit} 字符上限")
    return text


def _norm_role(raw_role: Any, fallback_label: str, *, lead_used: int) -> tuple[str, str]:
    """角色分区：lead（主角，≤9）/ side（配角，≤99）。老数据没有角色分区时按顺序补。"""
    text = str(raw_role or "").strip()
    if text in ("lead", "side"):
        return text, str(fallback_label or "").strip()[:40]
    label = str(fallback_label or "").strip() or text
    if "主" in label:
        return "lead", label[:40]
    if label:
        return "side", label[:40]
    # 完全没写角色：先补满 9 个主角，其余当配角（老版本最多 10 人）。
    return ("lead" if lead_used < LEAD_MAX else "side"), ""


def _normalize_characters(raw: Any) -> list[dict[str, Any]]:
    """角色：主角 ≤9 / 配角 ≤99，字段扩到 12 个（旧字段 traits/speech/background 保留兼容）。"""
    characters: list[dict[str, Any]] = []
    lead_used = 0
    side_used = 0
    for item in (raw if isinstance(raw, list) else []):
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        role, role_label = _norm_role(item.get("role"), item.get("role_label") or "", lead_used=lead_used)
        if role == "lead":
            if lead_used >= LEAD_MAX:
                role = "side"
            else:
                lead_used += 1
        if role == "side":
            if side_used >= SIDE_MAX:
                continue
            side_used += 1

        def field(key: str, limit: int = CHAR_TEXT_MAX, *, alt: str = "") -> str:
            value = item.get(key)
            if (value is None or str(value) == "") and alt:
                value = item.get(alt)
            return str(value or "").strip()[:limit]

        characters.append({
            "name": name[:60],
            "alias": field("alias", 120),
            "role": role,
            "role_label": role_label,
            "age": field("age", 40),
            "origin": field("origin", 200),
            "identity": field("identity"),
            "costume": field("costume"),
            "intro": field("intro", CHAR_LONG_MAX, alt="background"),
            "personality": field("personality", CHAR_TEXT_MAX, alt="traits"),
            "relations": field("relations", CHAR_LONG_MAX),
            "voice": field("voice", CHAR_TEXT_MAX, alt="speech"),
            "goal": field("goal"),
            "arc": field("arc"),
            # 旧字段保留：老提示词与老页面还认这几个键。
            "traits": field("traits"),
            "speech": field("speech"),
            "background": field("background", CHAR_LONG_MAX, alt="intro"),
        })
    return characters


def _normalize_references(raw: Any) -> list[dict[str, Any]]:
    """参考作品：只学结构不抄内容。每本可选 5 个参考维度 + 一句话怎么参考。"""
    refs: list[dict[str, Any]] = []
    for item in (raw if isinstance(raw, list) else []):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:120]
        if not title:
            continue
        dims_raw = item.get("dims") if isinstance(item.get("dims"), list) else []
        dims = [str(dim).strip() for dim in dims_raw if str(dim).strip() in REF_DIMS]
        refs.append({
            "title": title,
            "dims": list(dict.fromkeys(dims))[: len(REF_DIMS)],
            "note": str(item.get("note") or "").strip()[:500],
            "same_fanfic": bool(item.get("same_fanfic")),
        })
        if len(refs) >= REFS_MAX:
            break
    return refs


def normalize_setup(payload: Any, *, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """把任意输入收敛成一份合法的设定内容（版本落盘前统一过这里）。

    未知字段丢弃、类型不对回落空值——**不猜、不编**；数量上限（角色 1–10、
    关键词 5）与提示词契约一致。
    """
    raw = dict(payload) if isinstance(payload, dict) else {}
    genre_raw = raw.get("genre") if isinstance(raw.get("genre"), dict) else {}
    tags_raw = raw.get("genre_tags") if isinstance(raw.get("genre_tags"), list) else []
    tags: list[str] = []
    for item in tags_raw:
        text = str(item or "").strip()
        if text and text not in tags:
            tags.append(text)
        if len(tags) >= TAGS_MAX:
            break
    characters = _normalize_characters(raw.get("characters"))
    references = _normalize_references(raw.get("references"))
    base = base if isinstance(base, dict) else {}
    merged = {
        "idea": _clamp_text(raw.get("idea") if raw.get("idea") is not None else base.get("idea"),
                            SETUP_TEXT_MAX_CHARS, what="创作创意"),
        "genre": {
            "channel": str(genre_raw.get("channel") or "").strip()[:20],
            "cat": str(genre_raw.get("cat") or "").strip()[:40],
            "sub_cat": str(genre_raw.get("sub_cat") or "").strip()[:40],
            "custom": str(genre_raw.get("custom") or "").strip()[:120],
            "tone": str(genre_raw.get("tone") or "").strip()[:40],
            "hook": str(genre_raw.get("hook") or "").strip()[:200],
        },
        "genre_tags": tags,
        "title": _clamp_text(raw.get("title") if raw.get("title") is not None else base.get("title"),
                             120, what="书名"),
        "title_candidates": [
            str(item or "").strip()[:120]
            for item in (raw.get("title_candidates") if isinstance(raw.get("title_candidates"), list) else [])
            if str(item or "").strip()
        ][:10],
        "blurb": _clamp_text(raw.get("blurb") if raw.get("blurb") is not None else base.get("blurb"),
                             2000, what="简介"),
        "blurb_candidates": [
            str(item or "").strip()[:2000]
            for item in (raw.get("blurb_candidates") if isinstance(raw.get("blurb_candidates"), list) else [])
            if str(item or "").strip()
        ][:6],
        "worldview": _clamp_text(
            raw.get("worldview") if raw.get("worldview") is not None else base.get("worldview"),
            SETUP_TEXT_MAX_CHARS, what="世界观"),
        "characters": characters,
        "references": references,
        "style": str(raw.get("style") if raw.get("style") is not None else base.get("style") or "").strip()[:20],
        "constraints": {
            "vibe": _clamp_text((raw.get("constraints") or {}).get("vibe")
                                if isinstance(raw.get("constraints"), dict) else "",
                                VIBE_MAX, what="参考气质"),
            "avoid": _clamp_text((raw.get("constraints") or {}).get("avoid")
                                 if isinstance(raw.get("constraints"), dict) else "",
                                 AVOID_MAX, what="雷区"),
        },
        "freeform_outputs": normalize_freeform_outputs(
            raw.get("freeform_outputs", base.get("freeform_outputs"))
        ),
    }
    continuation_summary = raw.get("continuation_summary", base.get("continuation_summary"))
    if continuation_summary is not None or "continuation_summary" in raw:
        from naiba.writer.novel_import import normalize_summary
        merged["continuation_summary"] = normalize_summary(continuation_summary)
    return merged


def normalize_outline_chapters(raw: Any, *, min_chapters: int = 1,
                               max_chapters: int = 9999) -> list[dict[str, Any]]:
    """把大纲章节数组收敛成 `{no,title,beat,hook}` 列表；章号必须唯一且连续。"""
    if not isinstance(raw, list):
        raise WriterStoreError("大纲章节必须是数组")
    rows: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise WriterStoreError("大纲章节必须是对象数组")
        no_raw = item.get("no", len(rows) + 1)
        if isinstance(no_raw, bool) or not isinstance(no_raw, int):
            raise WriterStoreError("章节号必须是整数")
        title = str(item.get("title") or "").strip()
        if not title:
            raise WriterStoreError("章节标题不能为空")
        rows.append({
            "no": no_raw,
            "title": title[:200],
            "beat": str(item.get("beat") or "").strip()[:2000],
            "hook": str(item.get("hook") or "").strip()[:500],
        })
    if not min_chapters <= len(rows) <= max_chapters:
        raise WriterStoreError(f"大纲章节数需要在 {min_chapters}–{max_chapters} 之间（当前 {len(rows)}）")
    nos = [row["no"] for row in rows]
    if len(set(nos)) != len(nos):
        raise WriterStoreError("大纲章节号有重复")
    if nos != list(range(1, len(rows) + 1)):
        raise WriterStoreError("大纲章节号必须从 1 开始连续")
    return rows


_WRITER_LOCKS: dict[str, Any] = {}
_WRITER_LOCKS_GUARD = threading.Lock()


class WriterStore:
    """作品、章节与版本的落盘（线程锁串行化写路径；读为单章独立小文件）。"""

    def __init__(self, data_dir: Path):
        self._root = Path(data_dir) / "studio" / "writer"
        self._imports = self._root / "_imports"
        with _WRITER_LOCKS_GUARD:
            key = os.path.normcase(str(self._root.resolve()))
            self._lock = _WRITER_LOCKS.setdefault(key, threading.RLock())
        self._transaction: tuple[Path, dict[Path, dict[str, Any]]] | None = None

    # ---- 路径与安全 ----

    def root(self) -> Path:
        return self._root

    def _book_dir(self, book_id: str) -> Path:
        bid = str(book_id or "").strip()
        if not BOOK_ID_PATTERN.match(bid):
            raise WriterStoreError("作品 ID 非法")
        path = (self._root / bid).resolve()
        root = self._root.resolve()
        if not path.is_relative_to(root) or path == root:
            raise WriterStoreError("作品路径越界")
        return path

    def _import_dir(self, import_id: str) -> Path:
        iid = str(import_id or "").strip()
        if not IMPORT_ID_PATTERN.match(iid):
            raise WriterStoreError("导入 ID 非法")
        path = (self._imports / iid).resolve()
        if not path.is_relative_to(self._imports.resolve()) or path == self._imports.resolve():
            raise WriterStoreError("导入路径越界")
        return path

    def _setup_path(self, book_dir: Path, version_id: str) -> Path:
        vid = str(version_id or "").strip()
        if not VERSION_ID_PATTERN.match(vid) or not vid.startswith("su-"):
            raise WriterStoreError("设定版本 ID 非法")
        folder = (book_dir / "setup").resolve()
        path = (folder / f"{vid}.json").resolve()
        if not path.is_relative_to(folder):
            raise WriterStoreError("设定版本路径越界")
        return path

    def _outline_path(self, book_dir: Path, version_id: str) -> Path:
        vid = str(version_id or "").strip()
        if not VERSION_ID_PATTERN.match(vid) or not vid.startswith("ol-"):
            raise WriterStoreError("大纲版本 ID 非法")
        folder = (book_dir / "outlines").resolve()
        path = (folder / f"{vid}.json").resolve()
        if not path.is_relative_to(folder):
            raise WriterStoreError("大纲版本路径越界")
        return path

    def _chapter_dir(self, book_dir: Path, chapter_no: int) -> Path:
        if isinstance(chapter_no, bool) or not isinstance(chapter_no, int):
            raise WriterStoreError("章节号必须是整数")
        if chapter_no < 1 or chapter_no > 9999:
            raise WriterStoreError("章节号必须在 1–9999 之间")
        root = (book_dir / "chapters").resolve()
        path = (root / f"{chapter_no:04d}.json").resolve()
        if not path.is_relative_to(root):
            raise WriterStoreError("章节路径越界")
        return path

    def _chapter_version_dir(self, book_dir: Path, chapter_no: int) -> Path:
        if isinstance(chapter_no, bool) or not isinstance(chapter_no, int):
            raise WriterStoreError("章节号必须是整数")
        if chapter_no < 1 or chapter_no > 9999:
            raise WriterStoreError("章节号必须在 1–9999 之间")
        root = (book_dir / "chapter-versions" / f"{chapter_no:04d}").resolve()
        versions_root = (book_dir / "chapter-versions").resolve()
        if not root.is_relative_to(versions_root):
            raise WriterStoreError("章节版本路径越界")
        return root

    def _chapter_version_path(self, book_dir: Path, chapter_no: int, version_id: str) -> Path:
        vid = str(version_id or "").strip()
        if not VERSION_ID_PATTERN.match(vid) or not vid.startswith("cv-"):
            raise WriterStoreError("正文版本 ID 非法")
        folder = self._chapter_version_dir(book_dir, chapter_no)
        path = (folder / f"{vid}.json").resolve()
        if not path.is_relative_to(folder):
            raise WriterStoreError("正文版本路径越界")
        return path

    def _chapter_state_path(self, book_dir: Path, chapter_no: int) -> Path:
        """章末状态文件：`chapter-states/0001.json`，与章节索引同构的一章一文件。"""
        if isinstance(chapter_no, bool) or not isinstance(chapter_no, int):
            raise WriterStoreError("章节号必须是整数")
        if chapter_no < 1 or chapter_no > 9999:
            raise WriterStoreError("章节号必须在 1–9999 之间")
        root = (book_dir / "chapter-states").resolve()
        path = (root / f"{chapter_no:04d}.json").resolve()
        if not path.is_relative_to(root):
            raise WriterStoreError("章末状态路径越界")
        return path

    def _new_book_id(self) -> str:
        return f"wb-{time.strftime('%Y%m%d')}-{_hex12()}"

    def _new_import_id(self) -> str:
        return f"wi-{time.strftime('%Y%m%d')}-{_hex12()}"

    # ---- 原子读写 ----

    def _write_json(self, path: Path, payload: dict[str, Any]) -> None:
        """同目录临时文件 + 原子替换（撞上被占用的目标短暂重试）；失败不覆盖已有内容。"""
        with self._lock:
            if self._transaction is not None:
                root, writes = self._transaction
                resolved = path.resolve()
                if not resolved.is_relative_to(root):
                    raise WriterStoreError("事务不能写入其他作品")
                writes[resolved] = copy.deepcopy(payload)
                return
            atomic_write_json(path, payload)

    def _read_json(self, path: Path, *, what: str) -> dict[str, Any]:
        # Readers outside the transaction owner must wait for commit/abort;
        # otherwise a shared store could expose a staged version that rolls back.
        with self._lock:
            if self._transaction is not None:
                pending = self._transaction[1].get(path.resolve())
                if pending is not None:
                    return copy.deepcopy(pending)
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError as exc:
                raise LookupError(f"{what}不存在") from exc
            except (UnicodeDecodeError, json.JSONDecodeError, OSError) as exc:
                raise WriterStoreError(f"{what}文件损坏：{path.name}") from exc
            if not isinstance(payload, dict):
                raise WriterStoreError(f"{what}文件损坏：{path.name}")
            return payload

    @staticmethod
    def _dir_bytes(path: Path) -> int:
        total = 0
        for item in path.rglob("*"):
            try:
                if item.is_file():
                    total += item.stat().st_size
            except OSError:
                continue
        return total

    def _check_book_capacity(self, book_dir: Path, extra_bytes: int = 0) -> None:
        if not book_dir.exists():
            return
        used = self._dir_bytes(book_dir)
        if used + extra_bytes > MAX_BOOK_BYTES:
            raise WriterStoreError(
                f"作品目录会超过 {MAX_BOOK_BYTES // 1024 // 1024} MB 上限"
                f"（当前 {used / 1024 / 1024:.1f} MB）。请删除多余章节或版本后再试。"
            )

    # ---- 清单 ----

    @contextmanager
    def writeback_transaction(self, book_id: str):
        """Stage version, revision and pipeline writes in one recoverable commit."""
        from naiba.writer import writeback
        with self._lock:
            root = self._book_dir(book_id)
            if self._transaction is not None:
                if self._transaction[0] != root:
                    raise WriterStoreError("事务不能跨作品")
                yield
                return
            try:
                writeback.recover(root)
            except (OSError, ValueError) as exc:
                raise WriterStoreError(f"写回恢复失败：{exc}") from exc
            writes: dict[Path, dict[str, Any]] = {}
            self._transaction = (root, writes)
            try:
                yield
            except BaseException:
                self._transaction = None
                raise
            else:
                self._transaction = None
                writeback.commit(root, writes)

    def _load_manifest(self, book_id: str) -> dict[str, Any]:
        from naiba.writer import writeback
        book_dir = self._book_dir(book_id)
        with self._lock:
            if self._transaction is None:
                try:
                    writeback.recover(book_dir)
                except (OSError, ValueError) as exc:
                    raise WriterStoreError(f"写回恢复失败：{exc}") from exc
            manifest = self._read_json(book_dir / "book.json", what="作品清单")
        version = manifest.get("schema_version")
        if version != SCHEMA_VERSION:
            raise WriterStoreError(f"作品数据版本不支持：{version}（当前支持 {SCHEMA_VERSION}）")
        if str(manifest.get("id") or "") != book_id:
            raise WriterStoreError("作品清单与目录不一致")
        if not isinstance(manifest.get("chapter_ids"), list):
            raise WriterStoreError("作品清单缺少章节列表")
        return manifest

    def _save_manifest(self, book_dir: Path, manifest: dict[str, Any], *,
                       save_system_prompt: bool = False, save_output_mode: bool = False) -> None:
        # Older content writers can carry an earlier manifest into the lock.
        # Independent settings must survive those writes.
        with self._lock:
            if (book_dir / "book.json").exists():
                current = self._read_json(book_dir / "book.json", what="作品清单")
                if not save_system_prompt:
                    for key, default in ((WORK_GLOBAL_SYSTEM_PROMPT_KEY, ""),
                                         (WORK_GLOBAL_SYSTEM_PROMPT_REVISION_KEY, 0)):
                        manifest[key] = current.get(key, default)
                if not save_output_mode:
                    manifest[WRITER_OUTPUT_MODE_KEY] = current.get(WRITER_OUTPUT_MODE_KEY, DEFAULT_OUTPUT_MODE)
            manifest["updated_at"] = _now_ms()
            self._write_json(book_dir / "book.json", manifest)

    def save_system_prompt(self, book_id: str, *, text: Any,
                           expected_revision: Any) -> dict[str, Any]:
        if not isinstance(text, str):
            raise WriterStoreError("作品系统提示词必须是文本")
        if len(text) > 100_000:
            raise WriterStoreError("作品系统提示词不能超过 100000 字符")
        if type(expected_revision) is not int or expected_revision < 0:
            raise WriterStoreError("global_system_prompt_revision 必须是非负整数")
        with self._lock:
            manifest = self._load_manifest(book_id)
            actual = int(manifest.get(WORK_GLOBAL_SYSTEM_PROMPT_REVISION_KEY) or 0)
            if expected_revision != actual:
                raise WriterConflictError("作品系统提示词已在另一窗口修改；草稿已保留，请重新打开后再保存")
            manifest[WORK_GLOBAL_SYSTEM_PROMPT_KEY] = text
            manifest[WORK_GLOBAL_SYSTEM_PROMPT_REVISION_KEY] = actual + 1
            self._save_manifest(self._book_dir(book_id), manifest, save_system_prompt=True)
            return self._public_manifest(manifest)

    def _bump_manifest(self, book_dir: Path, manifest: dict[str, Any]) -> None:
        manifest["revision"] = int(manifest.get("revision") or 0) + 1
        self._save_manifest(book_dir, manifest)

    def save_output_mode(self, book_id: str, *, mode: Any,
                         expected_revision: Any) -> dict[str, Any]:
        normalized = normalize_output_mode(mode)
        if type(expected_revision) is not int or expected_revision < 0:
            raise WriterStoreError("revision 必须是非负整数")
        with self._lock:
            manifest = self._load_manifest(book_id)
            actual = int(manifest.get("revision") or 0)
            if expected_revision != actual:
                raise WriterConflictError("作品已在另一窗口修改；请重新打开后再保存")
            if normalize_output_mode(manifest.get(WRITER_OUTPUT_MODE_KEY)) == normalized:
                return self._public_manifest(manifest)
            manifest[WRITER_OUTPUT_MODE_KEY] = normalized
            self._save_manifest(self._book_dir(book_id), manifest, save_output_mode=True)
            return self._public_manifest(manifest)


    @staticmethod
    def _check_revision(manifest: dict[str, Any], expected: Any, *, what: str = "作品") -> None:
        if expected is None or expected == "":
            return
        if isinstance(expected, bool):
            raise WriterStoreError("revision 必须是整数")
        try:
            expected_no = int(expected)
        except (TypeError, ValueError):
            raise WriterStoreError("revision 必须是整数") from None
        actual = int(manifest.get("revision") or 0)
        if expected_no != actual:
            raise WriterConflictError(
                f"{what}已被修改过（你看到的是第 {expected_no} 版，现在是第 {actual} 版），请重新读取后再操作"
            )

    @staticmethod
    def _assert_version_switch_allowed(manifest: dict[str, Any]) -> None:
        pipeline = manifest.get("active_pipeline") or {}
        if pipeline.get("status") in ("running", WRITER_PIPELINE_STOPPING, WRITER_PIPELINE_NEEDS_USER):
            raise WriterConflictError("当前生成尚未结束，请结束后再切换版本")

    # ---- 对外视图 ----

    @staticmethod
    def _public_manifest(manifest: dict[str, Any], *, include_versions: bool = True) -> dict[str, Any]:
        setup_versions = [row for row in (manifest.get("setup_versions") or []) if isinstance(row, dict)]
        outline_versions = [row for row in (manifest.get("outline_versions") or []) if isinstance(row, dict)]
        pipeline = manifest.get("active_pipeline")
        published_setup = [
            {"id": str(row.get("id") or ""), "version": int(row.get("version") or 0),
             "kind": str(row.get("kind") or ""), "updated_at": int(row.get("updated_at") or 0),
             "task_id": str(row.get("task_id") or ""), "len": int(row.get("len") or 0),
             "title": str(row.get("title") or "")}
            for row in setup_versions
        ]
        published_outline = [
            {"id": str(row.get("id") or ""), "version": int(row.get("version") or 0),
             "kind": str(row.get("kind") or ""), "updated_at": int(row.get("updated_at") or 0),
             "task_id": str(row.get("task_id") or ""), "len": int(row.get("len") or 0),
             "chapter_count": int(row.get("chapter_count") or 0),
             "parts_count": int(row.get("parts_count") or 0),
             "schema": int(row.get("schema") or 1),
             "source_setup_version_id": str(row.get("source_setup_version_id") or "")}
            for row in outline_versions
        ]
        payload = {
            "id": str(manifest.get("id") or ""),
            "title": str(manifest.get("title") or ""),
            "revision": int(manifest.get("revision") or 0),
            WORK_GLOBAL_SYSTEM_PROMPT_KEY: str(manifest.get(WORK_GLOBAL_SYSTEM_PROMPT_KEY) or ""),
            WORK_GLOBAL_SYSTEM_PROMPT_REVISION_KEY: int(manifest.get(WORK_GLOBAL_SYSTEM_PROMPT_REVISION_KEY) or 0),
            WRITER_OUTPUT_MODE_KEY: normalize_output_mode(manifest.get(WRITER_OUTPUT_MODE_KEY)),
            "schema_version": int(manifest.get("schema_version") or 0),
            "chapter_count": len([n for n in manifest.get("chapter_ids") or []]),
            "current_setup_version_id": str(manifest.get("current_setup_version_id") or ""),
            "current_outline_version_id": str(manifest.get("current_outline_version_id") or ""),
            "chapter_plan": normalize_chapter_plan(manifest),
            "setup_versions": published_setup if include_versions else [],
            "outline_versions": published_outline if include_versions else [],
            "active_pipeline": WriterStore.public_pipeline(pipeline, include_pending=include_versions),
            "created_at": int(manifest.get("created_at") or 0),
            "updated_at": int(manifest.get("updated_at") or 0),
        }
        if manifest.get(WRITING_KIND_KEY):
            payload[WRITING_KIND_KEY] = manifest[WRITING_KIND_KEY]
        if isinstance(manifest.get("continuation"), dict):
            payload["continuation"] = json.loads(json.dumps(manifest["continuation"]))
        return payload

    @staticmethod
    def public_decision(receipt: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in receipt.items() if key != WRITER_DECISION_DIGEST_KEY}

    @classmethod
    def public_pipeline(cls, pipeline: dict[str, Any] | None, *, include_pending: bool = True) -> dict[str, Any] | None:
        if not isinstance(pipeline, dict):
            return None
        payload = {key: value for key, value in pipeline.items() if key != WRITER_PENDING_ACCEPTED_KEY}
        if not include_pending:
            payload.pop(WRITER_PENDING_USER_KEY, None)
            payload.pop(WRITER_DECISION_HISTORY_KEY, None)
        elif WRITER_DECISION_HISTORY_KEY in payload:
            payload[WRITER_DECISION_HISTORY_KEY] = [cls.public_decision(row)
                for row in payload[WRITER_DECISION_HISTORY_KEY] if isinstance(row, dict)]
        return payload

    # ---- 作品 CRUD ----

    def create_book(self, *, title: str, setup: Any = None,
                    kind: str = "manual", writing: dict[str, Any] | None = None,
                    creation_key: str = "") -> dict[str, Any]:
        """新建原创作品：先写临时目录，全部成功后原子提交为正式目录。

        `setup` 给了就同时落一份设定版本（kind 形如 manual/imported/template）。
        """
        book_title = str(title or "").strip()
        if not book_title:
            book_title = "未命名作品"
        if len(book_title) > TITLE_MAX:
            raise WriterStoreError(f"书名不能超过 {TITLE_MAX} 字符")
        book_id = self._new_book_id()
        final_dir = self._root / book_id
        staging_dir = self._root / f".{uuid.uuid4().hex}.tmp"
        now = _now_ms()
        try:
            (staging_dir / "setup").mkdir(parents=True, exist_ok=False)
            (staging_dir / "outlines").mkdir(parents=True, exist_ok=True)
            (staging_dir / "chapters").mkdir(parents=True, exist_ok=True)
            (staging_dir / "chapter-versions").mkdir(parents=True, exist_ok=True)
            manifest = {
                "schema_version": SCHEMA_VERSION,
                "revision": 1,
                "id": book_id,
                "title": book_title,
                WORK_GLOBAL_SYSTEM_PROMPT_KEY: "",
                WORK_GLOBAL_SYSTEM_PROMPT_REVISION_KEY: 0,
                WRITER_OUTPUT_MODE_KEY: DEFAULT_OUTPUT_MODE,
                "current_setup_version_id": "",
                "current_outline_version_id": "",
                "setup_versions": [],
                "outline_versions": [],
                "chapter_ids": [],
                "active_pipeline": None,
                "created_at": now,
                "updated_at": now,
            }
            if writing is not None:
                manifest[WRITING_KIND_KEY] = "prose"
                manifest[WRITING_CREATE_KEY] = creation_key
                self._write_json(staging_dir / "writing.json", writing)
            setup_content = normalize_setup(setup) if setup else None
            if setup_content is not None:
                self._write_setup_locked(staging_dir, manifest, setup_content, kind=kind, task_id="")
            self._write_json(staging_dir / "book.json", manifest)
            with self._lock:
                os.replace(staging_dir, final_dir)
        except Exception:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise
        return self._public_manifest(manifest)

    def list_books(self) -> dict[str, Any]:
        """作品列表：只读清单，不读设定与正文。"""
        corrupt: list[str] = []
        rows: list[dict[str, Any]] = []
        if self._root.exists():
            for path in sorted(self._root.iterdir()):
                if not path.is_dir() or not BOOK_ID_PATTERN.match(path.name):
                    continue
                try:
                    manifest = self._load_manifest(path.name)
                except (LookupError, WriterStoreError):
                    corrupt.append(path.name)
                    continue
                rows.append(self._public_manifest(manifest, include_versions=False))
        rows.sort(key=lambda row: int(row.get("updated_at") or 0), reverse=True)
        return {"books": rows, "corrupt": corrupt}

    def get_book(self, book_id: str) -> dict[str, Any]:
        """作品详情：清单 + 设定当前版内容摘要 + 章节索引（不含正文）。"""
        manifest = self._load_manifest(book_id)
        book_dir = self._book_dir(book_id)
        chapters: list[dict[str, Any]] = []
        broken: list[int] = []
        for chapter_no in (int(n) for n in manifest.get("chapter_ids") or []):
            try:
                index = self._load_chapter_index(book_dir, chapter_no)
            except (LookupError, WriterStoreError):
                broken.append(chapter_no)
                continue
            current_id = str(index.get("current_version_id") or "")
            current_len = 0
            current_kind = ""
            for row in index.get("version_ids") or []:
                vid = str(row.get("id") or "") if isinstance(row, dict) else ""
                if vid == current_id:
                    current_len = int(row.get("len") or 0) if isinstance(row, dict) else 0
                    current_kind = str(row.get("kind") or "") if isinstance(row, dict) else ""
                    break
            chapters.append({
                "no": chapter_no,
                "title": str(index.get("title") or ""),
                "beat": str(index.get("beat") or ""),
                "hook": str(index.get("hook") or ""),
                "part_no": int(index.get("part_no") or 0),
                "revision": int(index.get("revision") or 0),
                "current_version_id": current_id,
                "current_kind": current_kind,
                "len": current_len,
                "version_count": len([r for r in index.get("version_ids") or [] if isinstance(r, dict)]),
                "read_only": bool(index.get("read_only")),
                "source": dict(index.get("source") or {}),
            })
        setup = self.load_setup(book_id, manifest=manifest)
        outline = self.load_outline(book_id, manifest=manifest)
        return {
            "book": {**self._public_manifest(manifest),
                     WRITER_REPORT_AVAILABLE_KEY: (book_dir / "continuity-report.json").is_file()},
            "setup": setup,
            "setup_current": {
                "id": str(manifest.get("current_setup_version_id") or ""),
            },
            "outline": outline,
            "outline_current": {
                "id": str(manifest.get("current_outline_version_id") or ""),
            },
            "chapters": chapters,
            "broken": broken,
            "location": str(book_dir),
        }

    def rename_book(self, book_id: str, *, title: str, expected_revision: Any = None) -> dict[str, Any]:
        with self._lock:
            manifest = self._load_manifest(book_id)
            self._check_revision(manifest, expected_revision)
            book_dir = self._book_dir(book_id)
            new_title = str(title or "").strip()
            if not new_title:
                raise WriterStoreError("书名不能为空")
            if len(new_title) > TITLE_MAX:
                raise WriterStoreError(f"书名不能超过 {TITLE_MAX} 字符")
            manifest["title"] = new_title
            self._bump_manifest(book_dir, manifest)
        return self._public_manifest(manifest)

    def delete_book(self, book_id: str) -> dict[str, Any]:
        """删作品：作用范围严格限定为该作品目录，不波及拆书匠。"""
        book_dir = self._book_dir(book_id)
        if not book_dir.exists():
            raise LookupError("作品不存在")
        with self._lock:
            shutil.rmtree(book_dir, ignore_errors=False)
        return {"ok": True}

    # ---- 设定版本 ----

    @staticmethod
    def _with_continuation_summary(manifest: dict[str, Any],
                                   content: dict[str, Any]) -> dict[str, Any]:
        """补回续写底稿；已有版本的摘要保持原样，供生成和重试冻结引用。"""
        continuation = manifest.get("continuation")
        if isinstance(continuation, dict) and "continuation_summary" not in content:
            from naiba.writer.novel_import import normalize_summary
            return {**content, "continuation_summary": normalize_summary(continuation.get("summary"))}
        return content

    def _write_setup_locked(self, book_dir: Path, manifest: dict[str, Any],
                            content: dict[str, Any], *, kind: str, task_id: str) -> str:
        content = self._with_continuation_summary(manifest, content)
        versions = manifest.get("setup_versions") if isinstance(manifest.get("setup_versions"), list) else []
        version_no = (max((int(row.get("version") or 0) for row in versions if isinstance(row, dict)),
                          default=0) + 1)
        vid = new_version_id("su")
        record = {"id": vid, "version": version_no, "kind": str(kind or "manual"),
                  "updated_at": _now_ms(), "task_id": str(task_id or ""), **content}
        self._write_json(self._setup_path(book_dir, vid), record)
        title = str(content.get("title") or "")
        versions.append({"id": vid, "version": version_no, "kind": str(kind or "manual"),
                         "updated_at": record["updated_at"], "task_id": str(task_id or ""),
                         "len": len(json.dumps(content, ensure_ascii=False)), "title": title})
        manifest["setup_versions"] = versions
        manifest["current_setup_version_id"] = vid
        return vid

    def save_setup(self, book_id: str, *, content: Any, kind: str = "manual",
                   task_id: str = "", expected_revision: Any = None,
                   base_setup: dict[str, Any] | None = None) -> dict[str, Any]:
        """写一份新设定版本并切换当前指针；原版本内容不改动。"""
        with self._lock:
            manifest = self._load_manifest(book_id)
            self._check_revision(manifest, expected_revision)
            book_dir = self._book_dir(book_id)
            merged_base = base_setup if isinstance(base_setup, dict) else None
            if isinstance(manifest.get("continuation"), dict):
                merged_base = {**(merged_base or {}),
                               "continuation_summary": manifest["continuation"].get("summary")}
            normalized = normalize_setup(content, base=merged_base)
            if isinstance(manifest.get("continuation"), dict):
                manifest["continuation"]["summary"] = normalized["continuation_summary"]
            vid = self._write_setup_locked(book_dir, manifest, normalized, kind=kind, task_id=task_id)
            self._bump_manifest(book_dir, manifest)
        return {"book": self._public_manifest(manifest), "setup": normalized,
                "setup_version_id": vid}

    def load_setup(self, book_id: str, *, manifest: dict[str, Any] | None = None,
                   version_id: str = "") -> dict[str, Any]:
        manifest = manifest or self._load_manifest(book_id)
        book_dir = self._book_dir(book_id)
        vid = str(version_id or "").strip() or str(manifest.get("current_setup_version_id") or "")
        if not vid:
            return self._with_continuation_summary(
                manifest, {"id": "", "version": 0, "kind": "", "updated_at": 0, "task_id": "",
                           **normalize_setup({})})
        record = self._read_json(self._setup_path(book_dir, vid), what="设定版本")
        return self._with_continuation_summary(manifest, record)

    # ---- 大纲版本 ----

    def _write_outline_locked(self, book_dir: Path, manifest: dict[str, Any],
                              chapters: list[dict[str, Any]] | None, *, kind: str, task_id: str,
                              source_setup_version_id: str,
                              parts: list[dict[str, Any]] | None = None) -> str:
        """写一版大纲。

        schema 2 = 分部文字大纲（`parts`，`chapters` 为空）；schema 1 = 老的逐章大纲，
        只为兼容既有作品与老 kind。两种都在同一个版本目录里，靠 `schema` 区分。
        """
        versions = manifest.get("outline_versions") if isinstance(manifest.get("outline_versions"), list) else []
        version_no = (max((int(row.get("version") or 0) for row in versions if isinstance(row, dict)),
                          default=0) + 1)
        vid = new_version_id("ol")
        is_parts = parts is not None
        chapter_rows = list(chapters or [])
        part_rows = list(parts or [])
        record = {
            "id": vid, "version": version_no, "kind": str(kind or "generated"),
            "updated_at": _now_ms(), "task_id": str(task_id or ""),
            "source_setup_version_id": str(source_setup_version_id or ""),
            "schema": 2 if is_parts else 1,
            "chapters": chapter_rows,
        }
        if is_parts:
            record["parts"] = part_rows
        self._write_json(self._outline_path(book_dir, vid), record)
        entry = {"id": vid, "version": version_no, "kind": str(kind or "generated"),
                 "updated_at": record["updated_at"], "task_id": str(task_id or ""),
                 "len": (sum(len(str(row.get("text") or "")) for row in part_rows) if is_parts
                         else sum(len(row["title"] + row["beat"]) for row in chapter_rows)),
                 "chapter_count": len(chapter_rows),
                 "parts_count": len(part_rows),
                 "schema": 2 if is_parts else 1,
                 "source_setup_version_id": str(source_setup_version_id or "")}
        versions.append(entry)
        manifest["outline_versions"] = versions
        manifest["current_outline_version_id"] = vid
        return vid

    def save_outline(self, book_id: str, *, chapters: Any = None, parts: Any = None,
                     kind: str = "generated", task_id: str = "",
                     source_setup_version_id: str = "", expected_revision: Any = None,
                     sync: bool = False, allow_drop: bool = False) -> dict[str, Any]:
        """写一份新大纲版本。

        `parts`（分部文字，schema 2）与 `chapters`（逐章，schema 1）**二选一**：
        - parts 模式不再同步章节——章节由拆章（split）单独产出，两者互不覆盖；
        - chapters 模式保留旧的 `sync=True` 行为（老 kind `outline` 走这条）。
        """
        if (parts is None) == (chapters is None):
            raise WriterStoreError("大纲要么给 parts（分部文字），要么给 chapters（逐章），不能都给或都不给")
        with self._lock:
            manifest = self._load_manifest(book_id)
            self._check_revision(manifest, expected_revision)
            book_dir = self._book_dir(book_id)
            parts_rows = normalize_outline_parts(parts) if parts is not None else None
            chapter_rows = normalize_outline_chapters(chapters) if chapters is not None else []
            if parts_rows is not None and sync:
                raise WriterStoreError("分部大纲不同步章节；请用拆章接口产出章节目录")
            if sync:
                for no in manifest.get("chapter_ids") or []:
                    self._assert_chapter_editable(self._load_chapter_index(book_dir, int(no)))
            vid = self._write_outline_locked(
                book_dir, manifest,
                chapter_rows if parts_rows is None else None,
                kind=kind, task_id=task_id,
                source_setup_version_id=source_setup_version_id, parts=parts_rows,
            )
            synced: list[int] = []
            if sync and parts_rows is None:
                synced = self._sync_chapters_locked(book_dir, manifest, chapter_rows, allow_drop=allow_drop)
            self._bump_manifest(book_dir, manifest)
        return {"book": self._public_manifest(manifest), "outline_version_id": vid,
                "synced_chapter_ids": synced,
                "parts_count": len(parts_rows or [])}

    def load_outline(self, book_id: str, *, manifest: dict[str, Any] | None = None,
                     version_id: str = "") -> dict[str, Any]:
        manifest = manifest or self._load_manifest(book_id)
        book_dir = self._book_dir(book_id)
        vid = str(version_id or "").strip() or str(manifest.get("current_outline_version_id") or "")
        if not vid:
            return {"id": "", "version": 0, "kind": "", "updated_at": 0, "task_id": "",
                    "source_setup_version_id": "", "chapters": []}
        return self._read_json(self._outline_path(book_dir, vid), what="大纲版本")

    # ---- 章节索引同步（大纲 → 章节） ----

    def _load_chapter_index(self, book_dir: Path, chapter_no: int) -> dict[str, Any]:
        payload = self._read_json(self._chapter_dir(book_dir, chapter_no), what=f"第 {chapter_no} 章")
        if int(payload.get("no") or 0) != chapter_no:
            raise WriterStoreError(f"第 {chapter_no} 章文件编号不一致")
        return payload

    def _write_chapter_index(self, book_dir: Path, index: dict[str, Any]) -> None:
        self._write_json(self._chapter_dir(book_dir, int(index["no"])), index)

    def _ensure_chapter_index_locked(self, book_dir: Path, manifest: dict[str, Any],
                                     chapter_no: int, *, title: str, beat: str,
                                     hook: str) -> dict[str, Any]:
        """取章节索引；不存在（如导入的正文在大纲之外）时先建一个空索引。"""
        try:
            return self._load_chapter_index(book_dir, chapter_no)
        except LookupError:
            now = _now_ms()
            index = {
                "no": chapter_no, "title": title or f"第 {chapter_no} 章", "beat": beat,
                "hook": hook, "revision": 1, "version_ids": [], "current_version_id": "",
                "created_at": now, "updated_at": now,
            }
            self._write_chapter_index(book_dir, index)
            ids = [int(n) for n in manifest.get("chapter_ids") or []]
            if chapter_no not in ids:
                ids = sorted({*ids, chapter_no})
                manifest["chapter_ids"] = ids
            return index

    def _sync_chapters_locked(self, book_dir: Path, manifest: dict[str, Any],
                              rows: list[dict[str, Any]], *, allow_drop: bool) -> list[int]:
        """按大纲重建章节索引：更新标题/梗概/顺序，保留已有正文版本。

        大纲删除了已有正文的章节时：`allow_drop=False` 报错（要求用户单独确认），
        `allow_drop=True` 连同版本目录一起移除。
        """
        existing = {int(n) for n in manifest.get("chapter_ids") or []}
        wanted_nos = [int(row["no"]) for row in rows]
        by_no = {int(row["no"]): row for row in rows}
        if any(self._load_chapter_index(book_dir, no).get("read_only") for no in existing):
            raise WriterStoreError("此作品含只读导入正文，不能覆盖同步章节；请使用追加章节")
        # 删除保护：只有梗概、没有正文的章可以直接按大纲重建。
        for no in sorted(existing - set(wanted_nos)):
            versions = self._chapter_version_dir(book_dir, no)
            has_content = versions.exists() and any(versions.iterdir())
            if has_content and not allow_drop:
                raise WriterStoreError(
                    f"第 {no} 章已有正文，大纲里却没有它；请单独确认后重试（或先导出备份）"
                )
            with self._lock:
                shutil.rmtree(self._chapter_version_dir(book_dir, no), ignore_errors=True)
                self._chapter_dir(book_dir, no).unlink(missing_ok=True)
                self._chapter_state_path(book_dir, no).unlink(missing_ok=True)
        ordered: list[int] = []
        now = _now_ms()
        for no in wanted_nos:
            row = by_no[no]
            if no in existing:
                index = self._load_chapter_index(book_dir, no)
                index["title"] = row["title"]
                index["beat"] = row["beat"]
                index["hook"] = row["hook"]
                self._write_chapter_index(book_dir, index)
            else:
                index = {
                    "no": no, "title": row["title"], "beat": row["beat"], "hook": row["hook"],
                    "revision": 1, "version_ids": [], "current_version_id": "",
                    "created_at": now, "updated_at": now,
                }
                self._write_chapter_index(book_dir, index)
            ordered.append(no)
        manifest["chapter_ids"] = ordered
        return ordered

    def sync_chapters(self, book_id: str, *, expected_revision: Any = None,
                      allow_drop: bool = False) -> dict[str, Any]:
        """用当前大纲重新同步章节索引（独立按钮入口，与生成时同步共用实现）。"""
        with self._lock:
            manifest = self._load_manifest(book_id)
            self._check_revision(manifest, expected_revision)
            outline = self.load_outline(book_id, manifest=manifest)
            rows = normalize_outline_chapters(outline.get("chapters") or [])
            if not rows:
                raise WriterStoreError("当前作品还没有大纲版本，无法同步章节")
            book_dir = self._book_dir(book_id)
            ordered = self._sync_chapters_locked(book_dir, manifest, rows, allow_drop=allow_drop)
            self._bump_manifest(book_dir, manifest)
        return {"book": self._public_manifest(manifest), "chapter_ids": ordered}

    # ---- 章节计划（单章字数 / 结尾策略） ----

    def chapter_plan(self, manifest: dict[str, Any]) -> dict[str, Any]:
        return normalize_chapter_plan(manifest)

    def set_chapter_plan(self, book_id: str, *, chars: Any = None, ending: Any = None,
                         expected_revision: Any = None) -> dict[str, Any]:
        """写章节计划（章节页设定，正文页按它生成）。"""
        with self._lock:
            manifest = self._load_manifest(book_id)
            self._check_revision(manifest, expected_revision)
            plan = self.chapter_plan(manifest)
            if chars is not None:
                try:
                    value = int(chars)
                except (TypeError, ValueError):
                    raise WriterStoreError("单章字数限制必须是整数") from None
                if value not in CHAPTER_CHARS_CHOICES:
                    raise WriterStoreError(f"单章字数限制只能是 {list(CHAPTER_CHARS_CHOICES)} 之一（0 = 不限）")
                plan["chars"] = value
            if ending is not None:
                value = str(ending or "").strip()
                if value not in ENDING_CHOICES:
                    raise WriterStoreError(f"章节结尾策略只能是 {list(ENDING_CHOICES)} 之一")
                plan["ending"] = value
            book_dir = self._book_dir(book_id)
            manifest["chapter_plan"] = plan
            self._bump_manifest(book_dir, manifest)
        return {"book": self._public_manifest(manifest), "chapter_plan": plan}

    # ---- 拆章：把大纲拆出来的章节追加进目录 ----

    def append_chapters(self, book_id: str, rows: Any, *, part_no: int = 0,
                        expected_revision: Any = None) -> dict[str, Any]:
        """把一批「拆章」结果追加成章节索引（已存在的章号一律跳过，绝不覆盖正文）。

        为什么是追加而不是重建：9999 章要按批拆，每批只知道自己那一段；
        重建会把前面几批的正文保护逻辑全部重跑一遍，代价大且容易误删。
        """
        if not isinstance(rows, list) or not rows:
            raise WriterStoreError("拆章结果不能为空")
        with self._lock:
            manifest = self._load_manifest(book_id)
            self._check_revision(manifest, expected_revision)
            book_dir = self._book_dir(book_id)
            appended, skipped = self._append_chapters_locked(book_dir, manifest, rows, part_no=part_no)
            self._bump_manifest(book_dir, manifest)
        return {"book": self._public_manifest(manifest), "appended": appended,
                "skipped": skipped,
                "chapter_count": len(manifest.get("chapter_ids") or [])}

    def _append_chapters_locked(self, book_dir: Path, manifest: dict[str, Any],
                                rows: list[Any], *, part_no: int = 0) -> tuple[list[int], list[int]]:
        """append_chapters 的锁内实现（设定集导入共用）：返回（新增章号, 跳过章号）。"""
        existing = {int(n) for n in manifest.get("chapter_ids") or []}
        appended: list[int] = []
        skipped: list[int] = []
        now = _now_ms()
        for item in rows:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            no_raw = item.get("no")
            no = int(no_raw) if isinstance(no_raw, int) and not isinstance(no_raw, bool) else (
                (max(existing) + 1) if existing else 1)
            if no < 1 or no > 9999:
                raise WriterStoreError(f"章节号越界：{no}（上限 9999）")
            if no in existing:
                skipped.append(no)
                continue
            index = {
                "no": no, "title": title[:200],
                "beat": str(item.get("beat") or "").strip()[:2000],
                "hook": str(item.get("hook") or "").strip()[:500],
                "part_no": int(part_no or 0),
                "revision": 1, "version_ids": [], "current_version_id": "",
                "created_at": now, "updated_at": now,
            }
            self._write_chapter_index(book_dir, index)
            existing.add(no)
            appended.append(no)
        manifest["chapter_ids"] = sorted(existing)
        return appended, skipped

    def clear_chapters(self, book_id: str, *, expected_revision: Any = None) -> dict[str, Any]:
        """清空全部章节目录（含全部正文版本）——「覆盖重拆」前的显式动作。

        与逐章删除不同：这里没有「至少留一章」的保护，因为覆盖重拆的前提就是
        把旧目录整个让位；调用方（前端弹窗）必须先让用户确认过。
        """
        book_dir = self._book_dir(book_id)
        removed = 0
        with self._lock:
            manifest = self._load_manifest(book_id)
            self._check_revision(manifest, expected_revision)
            pipeline = manifest.get("active_pipeline") or {}
            if pipeline.get("status") in ("running", WRITER_PIPELINE_STOPPING, WRITER_PIPELINE_NEEDS_USER):
                raise WriterConflictError("请先结束当前生成，再清空章节")
            nos = [int(n) for n in manifest.get("chapter_ids") or []]
            for no in nos:
                self._assert_chapter_editable(self._load_chapter_index(book_dir, no))
            removed = len(nos)
            for no in nos:
                shutil.rmtree(self._chapter_version_dir(book_dir, no), ignore_errors=True)
                try:
                    self._chapter_dir(book_dir, no).unlink(missing_ok=True)
                except OSError as exc:
                    raise WriterStoreError(f"清空章节目录失败：{exc}") from exc
                self._chapter_state_path(book_dir, no).unlink(missing_ok=True)
            manifest["chapter_ids"] = []
            self._bump_manifest(book_dir, manifest)
        return {"ok": True, "removed": removed}

    # ---- 版本删除（管理记录里勾选删除；删的是文件+清单条目，不可恢复） ----

    def delete_setup_versions(self, book_id: str, version_ids: Any, *,
                              expected_revision: Any = None) -> dict[str, Any]:
        return self._delete_book_versions(book_id, "setup", version_ids,
                                          expected_revision=expected_revision)

    def delete_outline_versions(self, book_id: str, version_ids: Any, *,
                                expected_revision: Any = None) -> dict[str, Any]:
        return self._delete_book_versions(book_id, "outline", version_ids,
                                          expected_revision=expected_revision)

    def _delete_book_versions(self, book_id: str, kind: str, version_ids: Any, *,
                              expected_revision: Any = None) -> dict[str, Any]:
        ids = [str(v or "").strip() for v in (version_ids if isinstance(version_ids, list) else [])]
        ids = list(dict.fromkeys(v for v in ids if v))
        if not ids:
            raise WriterStoreError("请先勾选要删除的版本")
        with self._lock:
            manifest = self._load_manifest(book_id)
            self._check_revision(manifest, expected_revision)
            book_dir = self._book_dir(book_id)
            list_key = "setup_versions" if kind == "setup" else "outline_versions"
            current_key = ("current_setup_version_id" if kind == "setup"
                           else "current_outline_version_id")
            versions = [row for row in (manifest.get(list_key) or []) if isinstance(row, dict)]
            known = {str(row.get("id") or "") for row in versions}
            unknown = [vid for vid in ids if vid not in known]
            if unknown:
                raise WriterStoreError(f"版本不存在：{unknown[0]}")
            for vid in ids:
                path = (self._setup_path(book_dir, vid) if kind == "setup"
                        else self._outline_path(book_dir, vid))
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    raise WriterStoreError(f"删除版本文件失败：{exc}") from exc
            removed = set(ids)
            remaining = [row for row in versions if str(row.get("id") or "") not in removed]
            manifest[list_key] = remaining
            if str(manifest.get(current_key) or "") in removed:
                # 当前指针被删：落到清单里最新的一版（列表按版本号递增追加）；全删光则清空。
                manifest[current_key] = str(remaining[-1]["id"]) if remaining else ""
            self._bump_manifest(book_dir, manifest)
        return {"book": self._public_manifest(manifest), "deleted": sorted(removed)}

    def delete_chapter_versions(self, book_id: str, chapter_no: int, version_ids: Any, *,
                                expected_revision: Any = None) -> dict[str, Any]:
        """删某一章的正文版本；当前版本被删时指针落到最新剩余版本或清空。"""
        ids = [str(v or "").strip() for v in (version_ids if isinstance(version_ids, list) else [])]
        ids = list(dict.fromkeys(v for v in ids if v))
        if not ids:
            raise WriterStoreError("请先勾选要删除的正文版本")
        with self._lock:
            manifest = self._load_manifest(book_id)
            if chapter_no not in {int(n) for n in manifest.get("chapter_ids") or []}:
                raise LookupError("章节不存在")
            book_dir = self._book_dir(book_id)
            index = self._load_chapter_index(book_dir, chapter_no)
            self._assert_chapter_editable(index)
            if expected_revision is not None and expected_revision != "":
                self._check_revision({"revision": index.get("revision")}, expected_revision,
                                     what=f"第 {chapter_no} 章")
            versions = [row for row in (index.get("version_ids") or []) if isinstance(row, dict)]
            known = {str(row.get("id") or "") for row in versions}
            unknown = [vid for vid in ids if vid not in known]
            if unknown:
                raise WriterStoreError(f"第 {chapter_no} 章没有这份正文版本：{unknown[0]}")
            removed = set(ids)
            for vid in ids:
                try:
                    self._chapter_version_path(book_dir, chapter_no, vid).unlink(missing_ok=True)
                except OSError as exc:
                    raise WriterStoreError(f"删除正文版本文件失败：{exc}") from exc
            remaining = [row for row in versions if str(row.get("id") or "") not in removed]
            index["version_ids"] = remaining
            old_current = str(index.get("current_version_id") or "")
            if old_current in removed:
                index["current_version_id"] = str(remaining[-1]["id"]) if remaining else ""
                self._invalidate_states_from_locked(
                    book_dir, manifest, chapter_no,
                    keep_source_id=str(index.get("current_version_id") or ""))
            index["revision"] = int(index.get("revision") or 0) + 1
            index["updated_at"] = _now_ms()
            self._write_chapter_index(book_dir, index)
            self._bump_manifest(book_dir, manifest)
        return {"book": self._public_manifest(manifest), "deleted": sorted(removed),
                "chapter_no": chapter_no}

    def update_chapter_meta(self, book_id: str, chapter_no: int, *, title: Any = None,
                            beat: Any = None, hook: Any = None,
                            expected_revision: Any = None) -> dict[str, Any]:
        """改章节标题/简述/钩子（章节页「章节简述」逐行可改）。不动正文版本。"""
        with self._lock:
            manifest = self._load_manifest(book_id)
            self._check_revision(manifest, expected_revision)
            book_dir = self._book_dir(book_id)
            if chapter_no not in {int(n) for n in manifest.get("chapter_ids") or []}:
                raise LookupError("章节不存在")
            index = self._load_chapter_index(book_dir, chapter_no)
            self._assert_chapter_editable(index)
            if title is not None:
                text = str(title).strip()
                if not text:
                    raise WriterStoreError("章节标题不能为空")
                index["title"] = text[:200]
            if beat is not None:
                index["beat"] = str(beat).strip()[:2000]
            if hook is not None:
                index["hook"] = str(hook).strip()[:500]
            index["updated_at"] = _now_ms()
            self._write_chapter_index(book_dir, index)
            self._bump_manifest(book_dir, manifest)
        return {"book": self._public_manifest(manifest),
                "chapter": {"no": chapter_no, "title": str(index.get("title") or ""),
                            "beat": str(index.get("beat") or ""),
                            "hook": str(index.get("hook") or "")}}

    # ---- 章节 ----

    @staticmethod
    def _assert_chapter_editable(index: dict[str, Any]) -> None:
        if index.get("read_only"):
            raise WriterStoreError(f"第 {index.get('no')} 章是只读导入正文，请在末章后新建章节续写")

    def get_chapter(self, book_id: str, chapter_no: int, *,
                    manifest: dict[str, Any] | None = None) -> dict[str, Any]:
        """单章当前正文与版本清单（两段式：正文只有这里给）。"""
        manifest = manifest or self._load_manifest(book_id)
        if chapter_no not in {int(n) for n in manifest.get("chapter_ids") or []}:
            raise LookupError("章节不存在")
        book_dir = self._book_dir(book_id)
        index = self._load_chapter_index(book_dir, chapter_no)
        versions: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        for row in index.get("version_ids") or []:
            if not isinstance(row, dict):
                continue
            versions.append(dict(row))
            if str(row.get("id") or "") == str(index.get("current_version_id") or ""):
                current = dict(row)
        content = ""
        if current:
            record = self._read_json(
                self._chapter_version_path(book_dir, chapter_no, current["id"]), what="正文版本",
            )
            content = str(record.get("content") or "")
        return {
            "no": chapter_no,
            "title": str(index.get("title") or ""),
            "beat": str(index.get("beat") or ""),
            "hook": str(index.get("hook") or ""),
            "revision": int(index.get("revision") or 0),
            "current_version_id": str(index.get("current_version_id") or ""),
            "content": content,
            "versions": versions,
            "read_only": bool(index.get("read_only")),
            "source": dict(index.get("source") or {}),
        }

    def chapter_writing_inputs(self, book_id: str, chapter_no: int) -> tuple[WriterChapterBaseline, WriterPreviousChapter]:
        """锁内读取当前章基线和紧邻前章的当前指针；不回退历史候选。"""
        from naiba.writer.prompts import chapter_head_summary

        with self._lock:
            manifest = self._load_manifest(book_id)
            current = self.get_chapter(book_id, chapter_no, manifest=manifest)
            baseline: WriterChapterBaseline = {
                "chapter_no": chapter_no, "title": current["title"],
                "beat": current["beat"], "hook": current["hook"],
                "content": current["content"],
                "current_version_id": current["current_version_id"],
                "revision": current["revision"],
            }
            if baseline["current_version_id"] and not any(
                row.get("id") == baseline["current_version_id"] for row in current["versions"]
            ):
                raise WriterStoreError("当前正文版本不可读取，请重新选择版本")
            previous: WriterPreviousChapter = {
                "chapter_no": chapter_no - 1, "title": "", "current_version_id": "",
                "revision": 0, "excerpt": "", "status": "first_chapter",
            }
            if chapter_no <= 1:
                return baseline, previous
            if chapter_no - 1 not in {int(n) for n in manifest.get("chapter_ids") or []}:
                previous["status"] = "missing_chapter"
                return baseline, previous
            try:
                prev = self.get_chapter(book_id, chapter_no - 1, manifest=manifest)
                previous.update(title=prev["title"], current_version_id=prev["current_version_id"],
                                revision=prev["revision"])
                if not prev["current_version_id"]:
                    previous["status"] = "no_current_version"
                elif not any(row.get("id") == prev["current_version_id"] for row in prev["versions"]):
                    previous["status"] = "unavailable"
                elif not prev["content"].strip():
                    previous["status"] = "empty_content"
                else:
                    previous["excerpt"] = chapter_head_summary(prev["content"])
                    previous["status"] = "included"
            except (LookupError, WriterStoreError, OSError):
                previous["status"] = "unavailable"
            return baseline, previous

    def save_chapter_version(self, book_id: str, chapter_no: int, *, content: Any,
                             kind: str = "manual", task_id: str = "",
                             source_setup_version_id: str = "",
                             source_outline_version_id: str = "",
                             finish_reason: str = "", note: str = "",
                             expected_revision: Any = None,
                             manifest: dict[str, Any] | None = None,
                             manual_draft: dict[str, Any] | None = None) -> dict[str, Any]:
        """新增一份正文版本并切换当前指针；与旧当前版本逐字相同则不重复建版本。

        幂等：同一 `task_id` 已写过版本时直接返回既有版本（重复写回/崩溃恢复安全）。
        """
        with self._lock:
            manifest = self._load_manifest(book_id)
            if chapter_no not in {int(n) for n in manifest.get("chapter_ids") or []}:
                raise LookupError("章节不存在")
            if not isinstance(content, str) or not content.strip():
                raise WriterStoreError("章节正文不能为空")
            if len(content) > CHAPTER_CONTENT_MAX_CHARS:
                raise WriterStoreError(f"单章正文超过 {CHAPTER_CONTENT_MAX_CHARS} 字上限，已拒绝")
            book_dir = self._book_dir(book_id)
            index = self._load_chapter_index(book_dir, chapter_no)
            self._assert_chapter_editable(index)
            if expected_revision is not None and expected_revision != "":
                if isinstance(expected_revision, bool):
                    raise WriterStoreError("revision 必须是整数")
                try:
                    expected = int(expected_revision)
                except (TypeError, ValueError):
                    raise WriterStoreError("revision 必须是整数") from None
                if expected != int(index.get("revision") or 0):
                    raise WriterConflictError(
                        f"第 {chapter_no} 章已被修改过（你看到的是第 {expected} 版，"
                        f"现在是第 {int(index.get('revision') or 0)} 版），请重新读取后再保存"
                    )
            if task_id:
                for row in index.get("version_ids") or []:
                    if isinstance(row, dict) and str(row.get("task_id") or "") == task_id:
                        existing = self._read_json(
                            self._chapter_version_path(book_dir, chapter_no, row["id"]),
                            what="正文版本",
                        )
                        return {"chapter_no": chapter_no, "version": existing,
                                "duplicate": True,
                                "chapter_revision": int(index.get("revision") or 0)}
            current_id = str(index.get("current_version_id") or "")
            if current_id:
                current_record = self._read_json(
                    self._chapter_version_path(book_dir, chapter_no, current_id), what="正文版本",
                )
                if str(current_record.get("content") or "") == content:
                    return {"chapter_no": chapter_no, "version": current_record,
                            "duplicate": True,
                            "chapter_revision": int(index.get("revision") or 0)}
            self._check_book_capacity(book_dir, extra_bytes=len(content.encode("utf-8")))
            versions = [row for row in (index.get("version_ids") or []) if isinstance(row, dict)]
            version_no = (max((int(row.get("version") or 0) for row in versions), default=0) + 1)
            vid = new_version_id("cv")
            record = {
                "id": vid, "version": version_no, "no": chapter_no,
                "kind": str(kind or "manual"), "updated_at": _now_ms(),
                "task_id": str(task_id or ""),
                "source_setup_version_id": str(source_setup_version_id or ""),
                "source_outline_version_id": str(source_outline_version_id or ""),
                "finish_reason": str(finish_reason or ""),
                "note": str(note or ""),
                "content": content, "len": len(content),
            }
            if manual_draft is not None:
                from naiba.core.contracts import WRITER_MANUAL_DRAFT_KEY
                record[WRITER_MANUAL_DRAFT_KEY] = {
                    key: manual_draft[key] for key in ("id", "revision", "chars", "sha256")
                }
            self._write_json(self._chapter_version_path(book_dir, chapter_no, vid), record)
            versions.append({"id": vid, "version": version_no, "kind": str(kind or "manual"),
                             "updated_at": record["updated_at"], "task_id": str(task_id or ""),
                             "len": len(content), "finish_reason": str(finish_reason or "")})
            index["version_ids"] = versions
            index["current_version_id"] = vid
            index["revision"] = int(index.get("revision") or 0) + 1
            index["updated_at"] = _now_ms()
            self._write_chapter_index(book_dir, index)
            # 正文变化：本章及之后各章的旧章末状态立即失效（可重建，不改正文）。
            self._invalidate_states_from_locked(book_dir, manifest, chapter_no)
            self._bump_manifest(book_dir, manifest)
        return {"chapter_no": chapter_no, "version": record, "duplicate": False,
                "chapter_revision": int(index["revision"])}

    def select_chapter_version(self, book_id: str, chapter_no: int, *,
                               version_id: str, expected_revision: Any = None) -> dict[str, Any]:
        """恢复旧版本：切换当前指针，不移动文件。"""
        with self._lock:
            manifest = self._load_manifest(book_id)
            if chapter_no not in {int(n) for n in manifest.get("chapter_ids") or []}:
                raise LookupError("章节不存在")
            book_dir = self._book_dir(book_id)
            index = self._load_chapter_index(book_dir, chapter_no)
            self._assert_chapter_editable(index)
            if expected_revision is not None and expected_revision != "":
                self._check_revision({"revision": index.get("revision")}, expected_revision,
                                     what=f"第 {chapter_no} 章")
            vid = str(version_id or "").strip()
            known = [str(row.get("id") or "") for row in (index.get("version_ids") or []) if isinstance(row, dict)]
            if vid not in known:
                raise WriterStoreError(f"第 {chapter_no} 章没有这份正文版本")
            if vid == str(index.get("current_version_id") or ""):
                return {"chapter_no": chapter_no, "current_version_id": vid,
                        "chapter_revision": int(index.get("revision") or 0)}
            self._assert_version_switch_allowed(manifest)
            index["current_version_id"] = vid
            index["revision"] = int(index.get("revision") or 0) + 1
            index["updated_at"] = _now_ms()
            self._write_chapter_index(book_dir, index)
            # 换版本同样让本章及之后的状态失效；来源恰为新当前版本的记录
            # （切回被提取的那一版）保持有效。
            self._invalidate_states_from_locked(book_dir, manifest, chapter_no,
                                                keep_source_id=vid)
            self._bump_manifest(book_dir, manifest)
        return {"chapter_no": chapter_no, "current_version_id": vid,
                "chapter_revision": int(index["revision"])}

    def select_setup_version(self, book_id: str, *, version_id: str,
                             expected_revision: Any = None) -> dict[str, Any]:
        with self._lock:
            manifest = self._load_manifest(book_id)
            self._check_revision(manifest, expected_revision)
            vid = str(version_id or "").strip()
            known = [str(row.get("id") or "") for row in (manifest.get("setup_versions") or [])
                     if isinstance(row, dict)]
            if vid not in known:
                raise WriterStoreError("设定版本不存在")
            if vid == str(manifest.get("current_setup_version_id") or ""):
                return {"book": self._public_manifest(manifest)}
            self._assert_version_switch_allowed(manifest)
            book_dir = self._book_dir(book_id)
            manifest["current_setup_version_id"] = vid
            self._bump_manifest(book_dir, manifest)
        return {"book": self._public_manifest(manifest)}

    def select_outline_version(self, book_id: str, *, version_id: str,
                               expected_revision: Any = None) -> dict[str, Any]:
        with self._lock:
            manifest = self._load_manifest(book_id)
            self._check_revision(manifest, expected_revision)
            vid = str(version_id or "").strip()
            known = [str(row.get("id") or "") for row in (manifest.get("outline_versions") or [])
                     if isinstance(row, dict)]
            if vid not in known:
                raise WriterStoreError("大纲版本不存在")
            if vid == str(manifest.get("current_outline_version_id") or ""):
                return {"book": self._public_manifest(manifest)}
            self._assert_version_switch_allowed(manifest)
            book_dir = self._book_dir(book_id)
            manifest["current_outline_version_id"] = vid
            self._bump_manifest(book_dir, manifest)
        return {"book": self._public_manifest(manifest)}

    def delete_chapter(self, book_id: str, chapter_no: int) -> dict[str, Any]:
        """删章节（含全部正文版本）；至少保留一章。"""
        with self._lock:
            manifest = self._load_manifest(book_id)
            ids = [int(n) for n in manifest.get("chapter_ids") or []]
            if chapter_no not in ids:
                raise LookupError("章节不存在")
            if len(ids) <= 1:
                raise WriterStoreError("作品至少要保留一章；要整本删除请删作品")
            book_dir = self._book_dir(book_id)
            self._assert_chapter_editable(self._load_chapter_index(book_dir, chapter_no))
            shutil.rmtree(self._chapter_version_dir(book_dir, chapter_no), ignore_errors=True)
            try:
                self._chapter_dir(book_dir, chapter_no).unlink(missing_ok=True)
            except OSError as exc:
                raise WriterStoreError(f"删除章节失败：{exc}") from exc
            self._chapter_state_path(book_dir, chapter_no).unlink(missing_ok=True)
            manifest["chapter_ids"] = [n for n in ids if n != chapter_no]
            self._bump_manifest(book_dir, manifest)
        return {"ok": True, "chapter_count": len(manifest["chapter_ids"])}

    # ---- 章末状态（跨章连贯性修复计划 §三.B） ----

    def save_chapter_state(self, book_id: str, chapter_no: int, *, state: Any,
                           status: str = "ready", error: str = "",
                           task_id: str = "", source_version_id: str = "") -> dict[str, Any]:
        """写一章的章末状态记录；来源版本默认取当前指针，可显式指定。

        状态是派生数据：不推进作品 revision、不改正文。`status="failed"` 时
        `state` 必须为空——失败的提取绝不落成可被后续章节误读的有效状态。
        `source_version_id` 由流水线在提交提取任务时固化：写入与读取之间
        章节若被改动，这条状态在读侧自动判为 stale，不会错挂到新版本上。
        """
        if status not in ("ready", "failed"):
            raise WriterStoreError("章末状态只能是 ready 或 failed")
        with self._lock:
            manifest = self._load_manifest(book_id)
            if chapter_no not in {int(n) for n in manifest.get("chapter_ids") or []}:
                raise LookupError("章节不存在")
            book_dir = self._book_dir(book_id)
            stamped_id = str(source_version_id or "").strip()
            if stamped_id:
                if not VERSION_ID_PATTERN.match(stamped_id) or not stamped_id.startswith("cv-"):
                    raise WriterStoreError("章末状态的来源版本 ID 非法")
            else:
                index = self._load_chapter_index(book_dir, chapter_no)
                stamped_id = str(index.get("current_version_id") or "")
            content = ""
            if stamped_id:
                record = self._read_json(
                    self._chapter_version_path(book_dir, chapter_no, stamped_id),
                    what="正文版本",
                )
                content = str(record.get("content") or "")
            normalized: dict[str, Any] | None = None
            if status == "ready":
                if not content.strip():
                    raise WriterStoreError("这一章还没有可提取的当前正文，不能生成章末状态")
                normalized = normalize_chapter_state(state)
            now = _now_ms()
            record = {
                "schema": CHAPTER_STATE_SCHEMA,
                "no": chapter_no,
                "status": status,
                "source_version_id": stamped_id,
                "content_fingerprint": _content_fingerprint(content) if content else "",
                "state": normalized,
                "error": str(error or "")[:300],
                "task_id": str(task_id or ""),
                "created_at": now,
                "updated_at": now,
            }
            self._write_json(self._chapter_state_path(book_dir, chapter_no), record)
            return record

    def load_chapter_state(self, book_id: str, chapter_no: int, *,
                           manifest: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """读一章的章末状态记录；带 `effective_status`（ready/failed/stale/missing）。"""
        manifest = manifest or self._load_manifest(book_id)
        book_dir = self._book_dir(book_id)
        try:
            record = self._read_json(self._chapter_state_path(book_dir, chapter_no),
                                     what="章末状态")
        except (LookupError, WriterStoreError):
            return None
        record["effective_status"] = self._state_effective_status(
            book_dir, chapter_no, record, manifest)
        return record

    def _state_effective_status(self, book_dir: Path, chapter_no: int,
                                record: dict[str, Any], manifest: dict[str, Any]) -> str:
        """有效性判定：来源版本 = 当前指针才算 ready；换版/重写后自动变 stale。"""
        status = str(record.get("status") or "")
        if status == "failed":
            return "failed"
        current_id = ""
        try:
            index = self._load_chapter_index(book_dir, chapter_no)
            current_id = str(index.get("current_version_id") or "")
        except (LookupError, WriterStoreError):
            return "stale"
        if not current_id or str(record.get("source_version_id") or "") != current_id:
            return "stale"
        return "ready" if status == "ready" else "stale"

    def chapter_context_states(self, book_id: str, chapter_no: int, *,
                               window: int = CHAPTER_STATE_WINDOW,
                               manifest: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """收集第 chapter_no 章之前最近的有效章末状态（旧→新，最多 window 章）。

        只取 effective=ready 的记录；stale/failed/缺失一律跳过——后续章节
        永远不会读到已经失效或失败的状态（验收 §五「不产生可误读的空白状态」）。
        """
        manifest = manifest or self._load_manifest(book_id)
        book_dir = self._book_dir(book_id)
        chapter_nos = sorted(int(n) for n in manifest.get("chapter_ids") or [] if int(n) < chapter_no)
        rows: list[dict[str, Any]] = []
        for no in reversed(chapter_nos):
            if len(rows) >= max(1, int(window or 1)):
                break
            record = self.load_chapter_state(book_id, no, manifest=manifest)
            if not record or record.get("effective_status") != "ready":
                continue
            rows.append({
                "no": no,
                "source_version_id": str(record.get("source_version_id") or ""),
                "state": dict(record.get("state") or {}),
            })
        rows.reverse()
        return rows

    def chapter_state_overview(self, book_id: str) -> dict[str, Any]:
        """全书章末状态概览（只读，供连贯性检查用）：章号 → 记录 + 有效性。"""
        manifest = self._load_manifest(book_id)
        book_dir = self._book_dir(book_id)
        rows: list[dict[str, Any]] = []
        for chapter_no in sorted(int(n) for n in manifest.get("chapter_ids") or []):
            record = self.load_chapter_state(book_id, chapter_no, manifest=manifest)
            current_version_id = ""
            try:
                index = self._load_chapter_index(book_dir, chapter_no)
                current_version_id = str(index.get("current_version_id") or "")
            except (LookupError, WriterStoreError):
                pass
            rows.append({
                "no": chapter_no,
                "current_version_id": current_version_id,
                "record": record,
            })
        return {"states": rows}

    def delete_chapter_state(self, book_id: str, chapter_no: int) -> bool:
        """删一章的章末状态记录（重建前清理用）；没有记录返回 False。"""
        book_dir = self._book_dir(book_id)
        path = self._chapter_state_path(book_dir, chapter_no)
        with self._lock:
            existed = path.exists()
            path.unlink(missing_ok=True)
        return existed

    def _invalidate_states_from_locked(self, book_dir: Path, manifest: dict[str, Any],
                                       from_no: int, *, keep_source_id: str = "") -> list[int]:
        """第 from_no 章的正文发生变化（新版本 / 换指针）后，把第 from_no 章及
        之后各章的旧章末状态标记失效（跨章连贯性修复计划 §三.B：重写第 N 章，
        N 及之后依赖旧正文的状态不得再被读取）。

        例外的「切回原版本」：切换指针时，来源版本恰等于新当前版本的记录
        （通常是切回被提取的那一版）保持有效；下游章节不受此豁免——它们的
        内容建立在上游旧正文之上。只改记录里的 status 字段，不动正文，
        也不清空已提取的事实（可对照、可审计）。返回被标记的章号。
        """
        marked: list[int] = []
        for no in sorted(int(n) for n in manifest.get("chapter_ids") or []):
            if no < from_no:
                continue
            path = self._chapter_state_path(book_dir, no)
            if not path.exists():
                continue
            try:
                record = self._read_json(path, what="章末状态")
            except (LookupError, WriterStoreError):
                continue
            if str(record.get("status") or "") != "ready":
                continue
            if keep_source_id and no == from_no \
                    and str(record.get("source_version_id") or "") == keep_source_id:
                continue
            record["status"] = "stale"
            record["updated_at"] = _now_ms()
            self._write_json(path, record)
            marked.append(no)
        return marked

    # ---- 连贯性检查报告（只读检查的落盘物；不改正文与版本） ----

    def save_continuity_report(self, book_id: str, report: dict[str, Any]) -> None:
        """保存最近一次连贯性检查报告（覆盖旧报告；检查可随时重跑）。"""
        if not isinstance(report, dict):
            raise WriterStoreError("连贯性报告必须是对象")
        self._load_manifest(book_id)
        book_dir = self._book_dir(book_id)
        with self._lock:
            self._write_json(book_dir / "continuity-report.json", report)

    def load_continuity_report(self, book_id: str) -> dict[str, Any] | None:
        """读最近一次连贯性检查报告；没有返回 None，坏文件按没有处理。"""
        self._load_manifest(book_id)
        book_dir = self._book_dir(book_id)
        path = book_dir / "continuity-report.json"
        if not path.exists():
            return None
        try:
            report = self._read_json(path, what="连贯性报告")
        except (LookupError, WriterStoreError):
            return None
        return report

    # ---- 流水线状态（book.json 内的活动记录） ----

    def get_active_pipeline(self, book_id: str, *, manifest: dict[str, Any] | None = None) -> dict[str, Any] | None:
        manifest = manifest or self._load_manifest(book_id)
        pipeline = manifest.get("active_pipeline")
        return dict(pipeline) if isinstance(pipeline, dict) else None

    def update_pipeline(self, book_id: str, pipeline_id: str,
                        mutate: Any, *, expected_attempt: Any = None) -> dict[str, Any] | None:
        """锁内读取-修改-写回活动流水线；返回更新后的记录。

        `mutate(pipeline) -> None` 就地修改；`expected_attempt` 给了就做 attempt
        一致性校验（旧 attempt 的迟到结果不能写回新 attempt 的流水线）。
        mutate 内部可能通过 save_setup / save_outline / save_chapter_version 再写盘
        （推进作品 revision）——因此写回前**重读**清单，把流水线记录合并进最新状态
        再落盘，避免用旧对象覆盖掉 mutate 的写入（丢失更新）。
        流水线已被清除 / ID 不符时返回 None（调用方据此停止推进）。
        """
        with self._lock:
            manifest = self._load_manifest(book_id)
            book_dir = self._book_dir(book_id)
            current = manifest.get("active_pipeline")
            if not isinstance(current, dict) or str(current.get("id") or "") != str(pipeline_id):
                return None
            if expected_attempt is not None and int(current.get("attempt") or 0) != int(expected_attempt):
                return None
            mutate(current)
            # mutate 可能已通过 store 方法写过 book.json（版本写回推进 revision）：
            # 重读磁盘上的最新清单，把流水线记录合并进去再保存。
            fresh = self._load_manifest(book_id)
            fresh["active_pipeline"] = current
            self._save_manifest(book_dir, fresh)
            return dict(current)

    def clear_pipeline(self, book_id: str, pipeline_id: str) -> bool:
        with self._lock:
            manifest = self._load_manifest(book_id)
            book_dir = self._book_dir(book_id)
            current = manifest.get("active_pipeline")
            if not isinstance(current, dict) or str(current.get("id") or "") != str(pipeline_id):
                return False
            manifest["active_pipeline"] = None
            self._save_manifest(book_dir, manifest)
            return True

    def iter_active_pipelines(self) -> list[dict[str, Any]]:
        """扫描全部作品，返回推进中或尚待确认停止的流水线（含 book_id）。"""
        rows: list[dict[str, Any]] = []
        if not self._root.exists():
            return rows
        for path in sorted(self._root.iterdir()):
            if not path.is_dir() or not BOOK_ID_PATTERN.match(path.name):
                continue
            try:
                manifest = self._load_manifest(path.name)
            except (LookupError, WriterStoreError):
                continue
            pipeline = manifest.get("active_pipeline")
            if isinstance(pipeline, dict) and str(pipeline.get("status") or "") in ("running", WRITER_PIPELINE_STOPPING):
                rows.append({"book_id": str(manifest.get("id") or ""), "pipeline": dict(pipeline)})
        return rows

    def recover_pipelines(self) -> int:
        """启动收敛：活动流水线标为 interrupted（保留任务号/已完成步骤，不自动续跑）。"""
        recovered = 0
        if not self._root.exists():
            return 0
        for path in sorted(self._root.iterdir()):
            if not path.is_dir() or not BOOK_ID_PATTERN.match(path.name):
                continue
            try:
                manifest = self._load_manifest(path.name)
            except (LookupError, WriterStoreError):
                continue
            pipeline = manifest.get("active_pipeline")
            if isinstance(pipeline, dict) and str(pipeline.get("status") or "") in ("running", WRITER_PIPELINE_STOPPING):
                was_stopping = pipeline.get("status") == WRITER_PIPELINE_STOPPING
                pipeline["status"] = "interrupted"
                pipeline["error"] = ("服务重启，流水线已中断；停止结果尚未确认" if was_stopping
                                     else pipeline.get("error") or "服务重启，流水线已中断")
                pipeline["updated_at"] = _now_ms()
                manifest["active_pipeline"] = pipeline
                with self._lock:
                    self._save_manifest(path, manifest)
                recovered += 1
        return recovered

    # ---- 导入暂存（启元 作品存档.json） ----

    def stage_import(self, *, filename: str, data: bytes) -> dict[str, Any]:
        """把上传的启元存档 JSON 落暂存并解析预览。只读上传内容，不碰启元目录。"""
        if not data:
            raise WriterStoreError("文件是空的")
        if len(data) > MAX_IMPORT_BYTES:
            raise WriterStoreError(
                f"文件太大（{len(data) / 1024 / 1024:.1f} MB），上限 {MAX_IMPORT_BYTES // 1024 // 1024} MB"
            )
        try:
            # utf-8-sig：Windows 应用另存的 JSON 常带 BOM，直接 utf-8 解会炸。
            payload = json.loads(data.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise WriterStoreError("不是有效的 JSON 文件，请选择启元的「作品存档.json」") from exc
        if not isinstance(payload, dict):
            raise WriterStoreError("存档结构无法识别：顶层必须是 JSON 对象")
        parsed = parse_qiyuan_archive(payload)
        import_id = self._new_import_id()
        import_dir = self._imports / import_id
        with self._lock:
            import_dir.mkdir(parents=True, exist_ok=False)
            atomic_write_bytes(import_dir / "archive.json", data)
            meta = {
                "schema_version": SCHEMA_VERSION,
                "import_id": import_id,
                "name": clean_title(Path(filename or "作品存档.json").name),
                "bytes": len(data),
                "created_at": _now_ms(),
                "preview": parsed["preview"],
            }
            self._write_json(import_dir / "meta.json", meta)
        return {"import_id": import_id, **parsed["preview"], "name": meta["name"]}

    def load_import(self, import_id: str) -> dict[str, Any]:
        """读导入暂存（meta + 解析后的作品内容）。确认入库与预览共用。"""
        import_dir = self._import_dir(import_id)
        meta = self._read_json(import_dir / "meta.json", what="导入暂存")
        archive_path = import_dir / "archive.json"
        if not archive_path.is_file():
            raise WriterStoreError("导入暂存的存档文件已丢失，请重新上传")
        payload = self._read_json(archive_path, what="导入存档")
        parsed = parse_qiyuan_archive(payload)
        return {"meta": meta, "parsed": parsed}

    def commit_import(self, import_id: str) -> dict[str, Any]:
        """确认入库：解析暂存存档并创建一个**新的**原创作品。"""
        staged = self.load_import(import_id)
        parsed = staged["parsed"]
        content = parsed["setup"]
        outline_chapters = parsed["outline_chapters"]
        chapters = parsed["chapters"]
        title = str(content.get("title") or "").strip() or "启元导入作品"
        book = self.create_book(title=title, setup=content, kind="imported")
        book_id = str(book["id"])
        manifest = self._load_manifest(book_id)
        book_dir = self._book_dir(book_id)
        with self._lock:
            setup_version_id = str(manifest.get("current_setup_version_id") or "")
            outline_version_id = ""
            if outline_chapters:
                outline_version_id = self._write_outline_locked(
                    book_dir, manifest, outline_chapters, kind="imported", task_id="",
                    source_setup_version_id=setup_version_id,
                )
                self._sync_chapters_locked(book_dir, manifest, outline_chapters, allow_drop=False)
            for row in chapters:
                self._ensure_chapter_index_locked(
                    book_dir, manifest, int(row["no"]),
                    title=str(row.get("title") or ""), beat="", hook="",
                )
                # 先发布锁内新建的章节索引；正文写入只信磁盘上的权威清单。
                self._save_manifest(book_dir, manifest)
                self.save_chapter_version(
                    book_id, int(row["no"]), content=str(row["content"]), kind="imported",
                    note="启元存档导入", manifest=manifest,
                    source_setup_version_id=setup_version_id,
                    source_outline_version_id=outline_version_id,
                )
                manifest = self._load_manifest(book_id)
            self._bump_manifest(book_dir, manifest)
        shutil.rmtree(self._import_dir(import_id), ignore_errors=True)
        return {"book": self._public_manifest(manifest), "imported": parsed["preview"]}

    def purge_imports(self, *, ttl_seconds: int = IMPORT_TTL_SECONDS) -> int:
        if not self._imports.exists():
            return 0
        deadline = time.time() - ttl_seconds
        removed = 0
        for path in self._imports.iterdir():
            if not path.is_dir() or not IMPORT_ID_PATTERN.match(path.name):
                continue
            try:
                if path.stat().st_mtime > deadline:
                    continue
            except OSError:
                continue
            shutil.rmtree(path, ignore_errors=True)
            removed += 1
        return removed

    # ---- 设定集文件夹导入（第二次反馈 §一/§六） ----

    def import_settings_folder(self, book_id: str, files: Any, *,
                               expected_revision: Any = None) -> dict[str, Any]:
        """把整个设定集文件夹（.md 文件）解析后并入当前作品。

        全部走「新增版本 / 追加章节」，不覆盖任何已有内容：设定与大纲各落一版
        imported 版本（旧版本保留），章节按章号追加（已有的章跳过并在结果里报告）。
        章节框架里带每章字数标注时，顺手把单章字数限制收敛到可选档位。
        """
        from naiba.writer.settings_import import parse_settings_folder

        parsed = parse_settings_folder(files)
        book_dir = self._book_dir(book_id)
        with self._lock:
            manifest = self._load_manifest(book_id)
            self._check_revision(manifest, expected_revision)
            setup_version_id = ""
            if parsed["has_setup"]:
                setup_version_id = self._write_setup_locked(
                    book_dir, manifest, normalize_setup(parsed["setup"]),
                    kind="imported", task_id="",
                )
            outline_version_id = ""
            if parsed["parts"]:
                outline_version_id = self._write_outline_locked(
                    book_dir, manifest, None, kind="imported", task_id="",
                    source_setup_version_id=setup_version_id, parts=parsed["parts"],
                )
            appended: list[int] = []
            skipped: list[int] = []
            if parsed["chapters"]:
                appended, skipped = self._append_chapters_locked(
                    book_dir, manifest, parsed["chapters"], part_no=0,
                )
            plan_chars = int(parsed.get("plan_chars") or 0)
            if plan_chars and plan_chars in CHAPTER_CHARS_CHOICES:
                manifest["chapter_plan"] = {
                    **normalize_chapter_plan(manifest), "chars": plan_chars,
                }
            self._bump_manifest(book_dir, manifest)
        preview = dict(parsed["preview"])
        preview["appended_chapters"] = appended
        preview["skipped_chapters"] = skipped
        if skipped:
            preview["warnings"] = [*preview.get("warnings", []),
                                   f"已有 {len(skipped)} 章同章号被跳过（不覆盖）；要重拆请用章节页的「覆盖重拆」"]
        return {
            "book": self._public_manifest(manifest),
            "setup_version_id": setup_version_id,
            "outline_version_id": outline_version_id,
            "preview": preview,
        }

    # ---- 导出 ----

    def export_book(self, book_id: str, *, fmt: str = "txt", with_extras: bool = False) -> WriterExportResult:
        """按当前版本导出全书；`with_extras=True` 附设定与大纲。"""
        manifest = self._load_manifest(book_id)
        book_dir = self._book_dir(book_id)
        title = str(manifest.get("title") or "未命名作品")
        parts: list[str] = []
        if fmt == "md":
            parts.append(f"# {title}\n")
        missing: list[int] = []
        # 标题不算有效导出内容；纯正文与附录导出分别按实际选中的内容判断。
        has_body = False
        for chapter_no in (int(n) for n in manifest.get("chapter_ids") or []):
            try:
                index = self._load_chapter_index(book_dir, chapter_no)
                current_id = str(index.get("current_version_id") or "")
                body = ""
                if current_id:
                    record = self._read_json(
                        self._chapter_version_path(book_dir, chapter_no, current_id), what="正文版本",
                    )
                    body = str(record.get("content") or "")
            except (LookupError, WriterStoreError):
                missing.append(chapter_no)
                continue
            if not body.strip():
                missing.append(chapter_no)
                continue
            has_body = True
            chapter_title = str(index.get("title") or f"第 {chapter_no} 章")
            if fmt == "md":
                parts.append(f"## {chapter_title}\n\n{body}\n")
            else:
                parts.append(f"{chapter_title}\n\n{body}\n\n")
        extras = self._extras_block(book_id, manifest, fmt) if with_extras else ""
        if extras:
            parts.append(extras)
        text = "".join(parts)
        return {"text": text, "missing_chapters": missing, "has_body": has_body,
                "has_content": has_body or bool(extras.strip()),
                "filename": f"{clean_title(title)}.{fmt}"}

    def export_to_file(self, book_id: str, *, fmt: str = "txt",
                       with_extras: bool = False) -> dict[str, Any]:
        """把整本导出成一个真实文件，返回路径与字节数（桌面端「另存为」要用）。

        为什么要先落盘：exe 里 WebView2 的 `<a download>` 被 pywebview 静默取消
        （ALLOW_DOWNLOADS 默认 False），而 `naibaSaveFileAs` 只认「已经存在的文件路径」。
        落在 `_exports/`（不进作品目录，不会被打包进作品）；文件名带时间戳，
        同秒重复导出再加序号，绝不覆盖上一次的结果——用户常常是在对比两份。
        """
        result = self.export_book(book_id, fmt=fmt, with_extras=with_extras)
        text = str(result.get("text") or "")
        filename = str(result.get("filename") or f"export.{fmt}")
        stem = filename[: -(len(fmt) + 1)] if filename.endswith(f".{fmt}") else "export"
        exports_dir = self._root / "_exports"
        exports_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = exports_dir / f"{stem}-{stamp}.{fmt}"
        seq = 1
        while target.exists():
            target = exports_dir / f"{stem}-{stamp}-{seq}.{fmt}"
            seq += 1
        target.write_text(text, encoding="utf-8")
        return {
            "path": str(target),
            "dir": str(exports_dir),
            "filename": target.name,
            # 另存为对话框里的默认名：不要时间戳，用户要的是「书名.txt」。
            "suggested_name": filename,
            "bytes": target.stat().st_size,
            "missing_chapters": result.get("missing_chapters") or [],
            "has_content": result["has_content"],
        }

    def _extras_block(self, book_id: str, manifest: dict[str, Any], fmt: str) -> str:
        setup = self.load_setup(book_id, manifest=manifest)
        outline = self.load_outline(book_id, manifest=manifest)
        parts: list[str] = []
        setup_lines: list[str] = []
        if str(setup.get("idea") or "").strip():
            setup_lines.append(f"创意：{setup['idea'].strip()}")
        genre = setup.get("genre") if isinstance(setup.get("genre"), dict) else {}
        genre_bits = [str(genre.get("cat") or ""), str(genre.get("sub_cat") or ""),
                      str(genre.get("tone") or "")]
        genre_bits = [bit for bit in genre_bits if bit]
        if genre_bits:
            setup_lines.append("题材：" + " · ".join(genre_bits))
        if str(setup.get("title") or "").strip():
            setup_lines.append(f"书名：{setup['title'].strip()}")
        if str(setup.get("blurb") or "").strip():
            setup_lines.append(f"简介：{setup['blurb'].strip()}")
        if str(setup.get("worldview") or "").strip():
            setup_lines.append(f"世界观：{setup['worldview'].strip()}")
        for row in setup.get("characters") or []:
            if isinstance(row, dict) and str(row.get("name") or "").strip():
                role = str(row.get("role") or "").strip()
                setup_lines.append(
                    f"角色：{row['name']}" + (f"（{role}）" if role else "")
                    + f" — {str(row.get('identity') or '').strip()}"
                )
        if setup_lines:
            if fmt == "md":
                parts.append("\n# 附录：设定\n\n" + "\n\n".join(setup_lines) + "\n")
            else:
                parts.append("\n==== 附录：设定 ====\n\n" + "\n\n".join(setup_lines) + "\n\n")
        outline_parts = outline.get("parts") if isinstance(outline.get("parts"), list) else []
        if outline_parts:
            lines = []
            for row in outline_parts:
                if not isinstance(row, dict) or not str(row.get("text") or "").strip():
                    continue
                heading = str(row.get("title") or f"第{row.get('no')}部")
                text = str(row["text"])
                lines.append(f"## {heading}\n\n{text}" if fmt == "md" else f"【{heading}】\n{text}")
            if lines:
                heading = "\n# 附录：大纲\n\n" if fmt == "md" else "\n==== 附录：大纲 ====\n\n"
                parts.append(heading + "\n\n".join(lines) + "\n")
        rows = outline.get("chapters") if isinstance(outline.get("chapters"), list) else []
        if rows:
            lines = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                line = f"第{row.get('no')}章 {row.get('title')}"
                if str(row.get("beat") or "").strip():
                    line += f" —— {row['beat'].strip()}"
                lines.append(line)
            if lines:
                if fmt == "md":
                    parts.append("\n# 附录：大纲\n\n" + "\n".join(lines) + "\n")
                else:
                    parts.append("\n==== 附录：大纲 ====\n\n" + "\n".join(lines) + "\n\n")
        return "".join(parts)


# ---- 启元存档解析（纯函数，便于单测） ----

_ZH_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9}
_ZH_UNITS = {"十": 10, "百": 100, "千": 1000}


def _zh_number(text: str) -> int:
    """中文数字转整数（'一'~'九千九百九十九'）；解不出返回 0。"""
    total = 0
    current = 0
    matched = False
    for ch in text:
        if ch in _ZH_DIGITS:
            current = _ZH_DIGITS[ch]
            matched = True
        elif ch in _ZH_UNITS:
            total += max(current, 1) * _ZH_UNITS[ch]
            current = 0
            matched = True
        else:
            return 0
    return total + current if matched else 0


def _outline_no(raw: Any, index: int) -> int:
    """大纲章号：真档里 `no` 可能是中文数字字符串（'一'），解不出就按数组位置。"""
    if isinstance(raw, bool):
        return index
    if isinstance(raw, int):
        return raw if raw >= 1 else index
    text = str(raw or "").strip()
    if text.isdigit():
        return int(text)
    zh = _zh_number(text)
    return zh if zh >= 1 else index


def parse_qiyuan_archive(payload: dict[str, Any]) -> dict[str, Any]:
    """解析启元 `作品存档.json`（完整应用 state）：取 `novel` 与 `chapters` 作品字段。

    只读这两类字段；`settings`、API Key、baseUrl、供应商信息等一律不读不迁。
    判定规则（实施计划 §10）：旧档章节正文与对应大纲梗概**逐字相同**的按
    「只有梗概、尚未写正文」处理；其余保存为 imported 正文版本。
    """
    novel = payload.get("novel") if isinstance(payload.get("novel"), dict) else {}
    if not novel and not isinstance(payload.get("chapters"), list):
        raise WriterStoreError("存档里没有识别到原创小说数据（缺少 novel / chapters 字段）")
    meta = novel.get("meta") if isinstance(novel.get("meta"), dict) else {}
    tags = [str(t or "").strip() for t in (meta.get("tags") or []) if str(t or "").strip()][:5]
    chars: list[dict[str, str]] = []
    for item in novel.get("chars") or []:
        if isinstance(item, dict) and str(item.get("name") or "").strip():
            chars.append({
                "name": str(item.get("name") or "").strip()[:60],
                "role": str(item.get("role") or "").strip()[:40],
                "identity": str(item.get("identity") or "").strip()[:200],
                "goal": str(item.get("goal") or "").strip()[:200],
                "traits": str(item.get("traits") or "").strip()[:200],
                "speech": str(item.get("speech") or "").strip()[:200],
                "arc": str(item.get("arc") or "").strip()[:200],
                "background": str(item.get("background") or "").strip()[:1000],
            })
    outline_rows: list[dict[str, Any]] = []
    for index, item in enumerate(novel.get("outlineMeta") or [], start=1):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        outline_rows.append({
            "no": _outline_no(item.get("no"), index),
            "title": title[:200],
            "beat": str(item.get("beat") or "").strip()[:2000],
            "hook": str(item.get("hook") or "").strip()[:500],
        })
    nos = [row["no"] for row in outline_rows]
    if len(set(nos)) != len(nos) or any(no < 1 for no in nos):
        outline_rows = [{**row, "no": pos} for pos, row in enumerate(outline_rows, start=1)]
    else:
        outline_rows.sort(key=lambda row: row["no"])
    setup = normalize_setup({
        "idea": str(novel.get("prompt") or ""),
        "genre": {
            "channel": str(meta.get("lane") or ""),
            "cat": str(meta.get("subLane") or ""),
            "sub_cat": "",
            "tone": "",
            "hook": "",
        },
        "genre_tags": tags,
        "title": str(meta.get("title") or payload.get("bookTitle") or ""),
        "blurb": str(meta.get("blurb") or ""),
        "worldview": str(novel.get("worldview") or ""),
        "characters": chars,
        "style": str(novel.get("style") or ""),
    })
    beats_by_no = {int(row["no"]): row["beat"] for row in outline_rows}
    chapter_rows: list[dict[str, Any]] = []
    sketch_only = 0
    for index, item in enumerate(payload.get("chapters") or [], start=1):
        if not isinstance(item, dict):
            continue
        content = str(item.get("content") or "")
        title = str(item.get("title") or "").strip()
        if not title and not content.strip():
            continue
        no = index
        beat = beats_by_no.get(no, "")
        if beat and content.strip() == beat.strip():
            sketch_only += 1
            continue
        if not content.strip():
            continue
        chapter_rows.append({"no": no, "title": title, "content": content})
    if chapter_rows and outline_rows:
        # 正文比大纲多出的章（大纲没登记的）：保留内容，编号顺延到大纲之后。
        known = set(beats_by_no)
        extra = [row for row in chapter_rows if row["no"] not in known]
        if extra:
            next_no = (max(beats_by_no) if beats_by_no else 0)
            for row in extra:
                next_no += 1
                row["no"] = next_no
    warnings: list[str] = []
    if not setup.get("idea") and not outline_rows and not chapter_rows:
        warnings.append("存档里没有识别到有效的创意、大纲或正文，导入的作品会是空架子")
    if chars and len(chars) >= 10:
        warnings.append("角色超过 10 个，只保留前 10 个")
    unknown_top = sorted(
        key for key in payload.keys()
        if key not in {"novel", "chapters", "characters", "scenes", "props", "elements",
                       "outline", "summaries", "bookTitle", "_t", "settings", "updatedAt"}
    )
    if unknown_top:
        warnings.append("以下字段与本功能无关，未迁移：" + "、".join(unknown_top[:8]))
    preview = {
        "title": str(setup.get("title") or "") or "未命名",
        "idea_len": len(str(setup.get("idea") or "")),
        "genre": str((setup.get("genre") or {}).get("cat") or ""),
        "character_count": len(chars),
        "outline_count": len(outline_rows),
        "chapter_count": len(chapter_rows),
        "sketch_only_count": sketch_only,
        "warnings": warnings,
    }
    return {"setup": setup, "outline_chapters": outline_rows,
            "chapters": chapter_rows, "preview": preview}
