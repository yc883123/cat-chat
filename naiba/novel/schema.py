# -*- coding: utf-8 -*-
"""拆书匠结构化字段输出（JSON）的 schema、严格校验与标准文本转换。

业务 JSON 与 Studio TXT 写入协议是两件事：

- TXT 协议保证结果**可靠落盘**（`naiba/studio/result_tools.py`）；
- 本模块只负责判断落盘的正文**是不是这个阶段要求的业务结构**。

校验通过后转成与自由文本模式相同的标准文本，写回、版本、场次解析和导出
继续走原有链路——不为 JSON 模式另建一套作品数据模型。校验失败绝不静默保存：
调用方保留原始 TXT，把逐字段问题交给用户修正或重新生成。

阈值集中在本文件，前端只展示服务端返回的问题，不自行推断。
"""

from __future__ import annotations

import json
import re
from typing import Any

# 支持结构化输出的阶段：单章改编是自然文本，分镜已有稳定的分块头协议，
# 两者在 schema 完成前继续只支持自由文本（不能为了复用开关破坏既有格式）。
JSON_STAGES = ("elements", "outline", "script")
OUTPUT_MODE_TEXT = "text"
OUTPUT_MODE_JSON = "json"
OUTPUT_MODES = (OUTPUT_MODE_TEXT, OUTPUT_MODE_JSON)
# 任务里冻结的 schema 版本；老任务没有该字段按自由文本处理。
SCHEMA_VERSION = 1

MAX_ITEMS = 200
MAX_POINT_CHARS = 400
MAX_FIELD_CHARS = 2000
MAX_NAME_CHARS = 120
MAX_TRAITS = 8
MAX_TRAIT_CHARS = 40
MAX_SCRIPT_SCENES = 500
MAX_SCENE_LINES = 200
MAX_LINE_CHARS = 600
MAX_SPEAKER_CHARS = 40
MAX_JSON_REVIEW_BYTES = 16 * 1024 * 1024

ACT_LABELS = {1: "建置", 2: "对抗", 3: "结局"}
ACT_TITLES_CN = {1: "第一幕", 2: "第二幕", 3: "第三幕"}
UNCOVERED_TEXT = "（本批素材未覆盖，需补后续章节）"
EMPTY_CATEGORY_TEXT = "（本批素材未出现）"

# 场景行：与 prompts.SCENE_LINE_RE 同源口径，但 JSON 模式要求时间只写四档。
_SCENE_HEAD_RE = re.compile(
    r"^\s*(INT|EXT)[.．]?\s*(.+?)\s*[-–—]\s*(日|夜|黄昏|清晨)\s*$", re.IGNORECASE,
)
_CHAPTER_NUM_RE = re.compile(r"\d{1,4}")


class OutputModeError(ValueError):
    """输出模式非法或该阶段不支持结构化输出。"""


class NovelContentInvalid(ValueError):
    """业务正文结构/字段校验失败；`issues` 逐条可展示，原始文本由调用方保留。"""

    def __init__(self, issues: list[dict[str, str]], raw: str = ""):
        self.issues = [dict(issue) for issue in issues]
        self.raw = str(raw or "")
        head = self.issues[0]["message"] if self.issues else "结构化字段校验未通过"
        extra = f"（共 {len(self.issues)} 处问题）" if len(self.issues) > 1 else ""
        super().__init__(f"{head}{extra}")


class _DuplicateKey(ValueError):
    def __init__(self, key: str):
        self.key = key
        super().__init__(key)


def _object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    seen: dict[str, Any] = {}
    for key, value in pairs:
        if key in seen:
            raise _DuplicateKey(str(key))
        seen[key] = value
    return seen


def resolve_output_mode(stage: str, value: Any) -> str:
    """把请求里的模式收敛成 text/json；显式 json 但阶段不支持时明确拒绝。"""
    raw = str(value or "").strip().lower()
    if raw in ("", OUTPUT_MODE_TEXT, "freeform"):
        return OUTPUT_MODE_TEXT
    if raw != OUTPUT_MODE_JSON:
        raise OutputModeError("输出模式必须是 text 或 json")
    if stage not in JSON_STAGES:
        raise OutputModeError("单章改编和分镜生图当前只支持自由文本输出")
    return OUTPUT_MODE_JSON


def _issue(issues: list[dict[str, str]], path: str, message: str,
           code: str = "invalid") -> None:
    issues.append({"path": path, "code": code, "message": message})


def _text_field(issues: list[dict[str, str]], obj: dict[str, Any], key: str,
                path: str, *, required: bool = True, max_chars: int = MAX_FIELD_CHARS) -> str:
    value = obj.get(key)
    if value is None:
        if required:
            _issue(issues, f"{path}.{key}", "缺少必填字段", "missing")
        return ""
    if not isinstance(value, str):
        _issue(issues, f"{path}.{key}", "必须是字符串", "type")
        return ""
    text = value.strip()
    if required and not text:
        _issue(issues, f"{path}.{key}", "不能为空", "empty")
    if len(text) > max_chars:
        _issue(issues, f"{path}.{key}", f"超过 {max_chars} 字符上限", "too_long")
    return text


def _object_list(issues: list[dict[str, str]], data: dict[str, Any], key: str,
                 path: str, *, min_items: int = 0) -> list[Any]:
    value = data.get(key)
    if value is None:
        _issue(issues, f"{path}.{key}", "缺少必填数组", "missing")
        return []
    if not isinstance(value, list):
        _issue(issues, f"{path}.{key}", "必须是数组", "type")
        return []
    if len(value) > MAX_ITEMS:
        _issue(issues, f"{path}.{key}", f"条目超过 {MAX_ITEMS} 个上限", "too_many")
        return value[:MAX_ITEMS]
    if len(value) < min_items:
        _issue(issues, f"{path}.{key}", f"至少要 {min_items} 项", "too_few")
    return value


def _load_json(text: str, issues: list[dict[str, str]]) -> Any:
    raw = str(text or "").strip().lstrip("\ufeff")
    if not raw:
        _issue(issues, "$", "没有可校验的正文", "empty")
        return None
    # 容忍模型给整段 JSON 套一层代码围栏；围栏内的内容仍按严格 JSON 校验。
    fenced = re.match(r"^```[A-Za-z0-9_-]*\s*\n(.*?)\n?```\s*$", raw, re.DOTALL)
    if fenced:
        raw = fenced.group(1).strip()
    elif raw.startswith("```"):
        _issue(issues, "$", "JSON 被代码围栏包住但不完整；请只输出 JSON 对象", "format")
        return None
    try:
        return json.loads(raw, object_pairs_hook=_object_pairs)
    except _DuplicateKey as exc:
        _issue(issues, "$", f"JSON 出现重复键：{exc.key}", "duplicate_key")
    except json.JSONDecodeError as exc:
        _issue(issues, "$", f"JSON 不完整或语法错误（第 {exc.lineno} 行第 {exc.colno} 列）：{exc.msg}",
               "parse")
    return None


def _expect_object(value: Any, issues: list[dict[str, str]]) -> dict[str, Any]:
    if not isinstance(value, dict):
        _issue(issues, "$", "顶层必须是 JSON 对象", "type")
        return {}
    return value


def _reject_unknown(issues: list[dict[str, str]], obj: dict[str, Any], allowed: set[str],
                    path: str) -> None:
    for key in obj:
        if key not in allowed:
            _issue(issues, f"{path}.{key}", "schema 之外的字段", "unknown_key")


# ---------------------------------------------------------------- elements

_ELEMENT_ITEM_KEYS = {
    "characters": {"name", "identity", "traits", "actions"},
    "scenes": {"name", "chapters", "function"},
    "props": {"name", "chapters", "function"},
}


def _validate_elements(data: dict[str, Any], issues: list[dict[str, str]],
                       allowed_chapters: set[int] | None) -> dict[str, Any]:
    _reject_unknown(issues, data, set(_ELEMENT_ITEM_KEYS), "$")
    rows: dict[str, list[dict[str, Any]]] = {}
    total = 0
    for category, keys in _ELEMENT_ITEM_KEYS.items():
        items = _object_list(issues, data, category, "$", min_items=0)
        rows[category] = []
        for index, item in enumerate(items):
            path = f"{category}[{index}]"
            if not isinstance(item, dict):
                _issue(issues, path, "必须是对象", "type")
                continue
            _reject_unknown(issues, item, keys, path)
            name = _text_field(issues, item, "name", path, max_chars=MAX_NAME_CHARS)
            if category == "characters":
                identity = _text_field(issues, item, "identity", path, required=False)
                actions = _text_field(issues, item, "actions", path, required=False)
                traits_raw = item.get("traits")
                traits: list[str] = []
                if traits_raw is None:
                    _issue(issues, f"{path}.traits", "缺少必填数组", "missing")
                elif not isinstance(traits_raw, list):
                    _issue(issues, f"{path}.traits", "必须是字符串数组", "type")
                else:
                    if len(traits_raw) > MAX_TRAITS:
                        _issue(issues, f"{path}.traits", f"最多 {MAX_TRAITS} 个关键词", "too_many")
                    for trait_index, trait in enumerate(traits_raw[:MAX_TRAITS]):
                        if not isinstance(trait, str):
                            _issue(issues, f"{path}.traits[{trait_index}]", "必须是字符串", "type")
                        elif trait.strip():
                            traits.append(trait.strip()[:MAX_TRAIT_CHARS])
                rows[category].append({
                    "name": name, "identity": identity,
                    "traits": traits, "actions": actions,
                })
            else:
                chapters = _text_field(issues, item, "chapters", path, required=False)
                function = _text_field(issues, item, "function", path, required=False)
                if allowed_chapters:
                    for match in _CHAPTER_NUM_RE.findall(chapters):
                        number = int(match)
                        if number not in allowed_chapters:
                            _issue(issues, f"{path}.chapters",
                                   f"来源章节 {number} 不在本次素材范围内", "source")
                rows[category].append({
                    "name": name, "chapters": chapters, "function": function,
                })
            if name:
                total += 1
    if total == 0:
        _issue(issues, "$", "要素至少要有一个人物、场景或道具", "too_few")
    return rows


def _canonical_elements(rows: dict[str, list[dict[str, Any]]]) -> str:
    labels = (("characters", "人物"), ("scenes", "场景"), ("props", "道具"))
    parts: list[str] = []
    for category, label in labels:
        lines = [f"## {label}"]
        items = rows.get(category) or []
        if not items:
            lines.append(EMPTY_CATEGORY_TEXT)
        for item in items:
            if category == "characters":
                traits = "、".join(item.get("traits") or []) or "未注明"
                lines.append(
                    f"· {item['name']}｜身份：{item.get('identity') or '未注明'}"
                    f"｜性格：{traits}｜本批行为：{item.get('actions') or '未注明'}"
                )
            elif category == "scenes":
                lines.append(
                    f"· {item['name']}｜出现章节：{item.get('chapters') or '未注明'}"
                    f"｜戏剧功能：{item.get('function') or '未注明'}"
                )
            else:
                lines.append(
                    f"· {item['name']}｜出现章节：{item.get('chapters') or '未注明'}"
                    f"｜作用：{item.get('function') or '未注明'}"
                )
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


# ---------------------------------------------------------------- outline

def _validate_outline(data: dict[str, Any], issues: list[dict[str, str]],
                      *, relaxed: bool) -> list[dict[str, Any]]:
    _reject_unknown(issues, data, {"acts"}, "$")
    acts = _object_list(issues, data, "acts", "$", min_items=0)
    if len(acts) != 3:
        _issue(issues, "$.acts", "必须正好三幕", "count")
    rows: list[dict[str, Any]] = []
    total_points = 0
    for index, act in enumerate(acts[:3]):
        path = f"acts[{index}]"
        if not isinstance(act, dict):
            _issue(issues, path, "必须是对象", "type")
            continue
        _reject_unknown(issues, act, {"act", "title", "points", "uncovered"}, path)
        number = act.get("act")
        if isinstance(number, bool) or not isinstance(number, int):
            _issue(issues, f"{path}.act", "必须是 1/2/3 的整数", "type")
            number = 0
        elif number != index + 1:
            _issue(issues, f"{path}.act", f"第 {index + 1} 幕的 act 必须是 {index + 1}", "order")
        title = _text_field(issues, act, "title", path, max_chars=MAX_NAME_CHARS)
        uncovered = act.get("uncovered", False)
        if not isinstance(uncovered, bool):
            _issue(issues, f"{path}.uncovered", "必须是布尔值", "type")
            uncovered = False
        points_raw = act.get("points")
        points: list[str] = []
        if points_raw is None:
            _issue(issues, f"{path}.points", "缺少必填数组", "missing")
        elif not isinstance(points_raw, list):
            _issue(issues, f"{path}.points", "必须是字符串数组", "type")
        else:
            for point_index, point in enumerate(points_raw):
                point_path = f"{path}.points[{point_index}]"
                if not isinstance(point, str):
                    _issue(issues, point_path, "必须是字符串", "type")
                    continue
                text = point.strip()
                if not text:
                    _issue(issues, point_path, "不能为空", "empty")
                    continue
                if len(text) > MAX_POINT_CHARS:
                    _issue(issues, point_path, f"超过 {MAX_POINT_CHARS} 字符上限", "too_long")
                points.append(text)
            if not points and not uncovered:
                _issue(issues, f"{path}.points",
                       "这一幕没有要点时，必须写 uncovered=true", "too_few")
            low, high = ((1, 12) if relaxed else (3, 7))
            if points and not low <= len(points) <= high:
                _issue(issues, f"{path}.points",
                       f"要点数应在 {low}–{high} 条之间（当前 {len(points)} 条）", "count")
        total_points += len(points)
        rows.append({"act": index + 1, "title": title or ACT_LABELS[index + 1],
                     "points": points, "uncovered": uncovered})
    if rows and total_points == 0:
        _issue(issues, "$.acts", "整份大纲没有任何要点", "too_few")
    return rows


def _canonical_outline(rows: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for row in rows:
        number = int(row["act"])
        blocks = [f"## {ACT_TITLES_CN.get(number, f'第{number}幕')} {row['title']}"]
        if row.get("uncovered") and not row.get("points"):
            blocks.append(UNCOVERED_TEXT)
        else:
            blocks.extend(f"- {point}" for point in row.get("points") or [])
        parts.append("\n".join(blocks))
    return "\n\n".join(parts)


# ---------------------------------------------------------------- script

def _validate_script(data: dict[str, Any], issues: list[dict[str, str]]) -> list[dict[str, Any]]:
    _reject_unknown(issues, data, {"scenes"}, "$")
    scenes = _object_list(issues, data, "scenes", "$", min_items=1)
    if len(scenes) > MAX_SCRIPT_SCENES:
        _issue(issues, "$.scenes", f"场次超过 {MAX_SCRIPT_SCENES} 场上限", "too_many")
        scenes = scenes[:MAX_SCRIPT_SCENES]
    rows: list[dict[str, Any]] = []
    for index, scene in enumerate(scenes):
        path = f"scenes[{index}]"
        if not isinstance(scene, dict):
            _issue(issues, path, "必须是对象", "type")
            continue
        _reject_unknown(issues, scene, {"head", "lines"}, path)
        head = _text_field(issues, scene, "head", path, max_chars=MAX_NAME_CHARS)
        if head and not _SCENE_HEAD_RE.match(head):
            _issue(issues, f"{path}.head",
                   "场景行必须形如「INT. 地点 - 夜」或「EXT. 地点 - 黄昏」，时间只用日/夜/黄昏/清晨",
                   "format")
        raw_lines = scene.get("lines")
        lines: list[dict[str, str]] = []
        if raw_lines is None:
            _issue(issues, f"{path}.lines", "缺少必填数组", "missing")
        elif not isinstance(raw_lines, list):
            _issue(issues, f"{path}.lines", "必须是对象数组", "type")
        else:
            if not raw_lines:
                _issue(issues, f"{path}.lines", "每一场至少要有一行动作或台词", "too_few")
            if len(raw_lines) > MAX_SCENE_LINES:
                _issue(issues, f"{path}.lines", f"每场最多 {MAX_SCENE_LINES} 行", "too_many")
            for line_index, line in enumerate(raw_lines[:MAX_SCENE_LINES]):
                line_path = f"{path}.lines[{line_index}]"
                if not isinstance(line, dict):
                    _issue(issues, line_path, "必须是对象", "type")
                    continue
                kind = line.get("type")
                if kind not in ("action", "dialogue"):
                    _issue(issues, f"{line_path}.type", "type 必须是 action 或 dialogue", "enum")
                    continue
                text = _text_field(issues, line, "text", line_path, max_chars=MAX_LINE_CHARS)
                if kind == "action":
                    _reject_unknown(issues, line, {"type", "text"}, line_path)
                    if text:
                        lines.append({"type": "action", "text": text})
                else:
                    _reject_unknown(issues, line, {"type", "speaker", "text"}, line_path)
                    speaker = _text_field(issues, line, "speaker", line_path,
                                          max_chars=MAX_SPEAKER_CHARS)
                    if text and speaker:
                        lines.append({"type": "dialogue", "speaker": speaker, "text": text})
        rows.append({"head": head, "lines": lines})
    return rows


def _canonical_script(rows: list[dict[str, Any]]) -> str:
    scenes: list[str] = []
    for row in rows:
        lines = [row["head"]]
        for line in row.get("lines") or []:
            if line["type"] == "dialogue":
                lines.extend([line["speaker"], line["text"]])
            else:
                lines.append(line["text"])
        scenes.append("\n".join(lines))
    return "\n\n".join(scenes)


# ---------------------------------------------------------------- public

def validate_stage_json(stage: str, text: str, *,
                        allowed_chapters: set[int] | None = None,
                        relaxed_outline: bool = False) -> dict[str, Any]:
    """严格校验并转成标准文本；失败抛 `NovelContentInvalid`（原始文本不动）。

    返回 `{canonical_text, counts}`。canonical_text 与自由文本模式同构，
    写回、版本、场次解析和导出都不需要第二套数据模型。
    """
    issues: list[dict[str, str]] = []
    data = _load_json(text, issues)
    if data is None:
        raise NovelContentInvalid(issues, text)
    obj = _expect_object(data, issues)
    counts: dict[str, Any] = {}
    if stage == "elements":
        rows = _validate_elements(obj, issues, allowed_chapters)
        canonical = _canonical_elements(rows)
        counts = {key: len(value) for key, value in rows.items()}
    elif stage == "outline":
        rows = _validate_outline(obj, issues, relaxed=relaxed_outline)
        canonical = _canonical_outline(rows)
        counts = {"acts": len(rows), "points": sum(len(row.get("points") or []) for row in rows)}
    elif stage == "script":
        rows = _validate_script(obj, issues)
        canonical = _canonical_script(rows)
        counts = {"scenes": len(rows),
                  "lines": sum(len(row.get("lines") or []) for row in rows)}
    else:
        raise OutputModeError(f"阶段不支持结构化输出：{stage}")
    if issues:
        raise NovelContentInvalid(issues, text)
    return {"canonical_text": canonical, "counts": counts}


def json_schema_instruction(stage: str, *, continue_outline: bool = False) -> str:
    """随提示词发送的「本次只输出 JSON」要求；字段说明必须与实际校验一致。"""
    if stage == "elements":
        body = (
            '{"characters":[{"name":"姓名/称呼","identity":"身份","traits":["性格关键词"],'
            '"actions":"在本批素材里的关键行为"}],'
            '"scenes":[{"name":"地点名","chapters":"出现的章，如 第1、3章","function":"戏剧功能"}],'
            '"props":[{"name":"道具名","chapters":"出现的章","function":"推动情节的作用"}]}'
        )
        rules = (
            "三个数组都必须出现；本批素材没有的类别写空数组 []，不要用常识补。"
            "characters 的 traits 是字符串数组（0–8 个）；其余字段都是字符串，"
            "没有信息时写空字符串。只写素材里出现的内容，不要编造。"
        )
    elif stage == "outline":
        body = (
            '{"acts":[{"act":1,"title":"建置","points":["要点"]},'
            '{"act":2,"title":"对抗","points":["要点"]},'
            '{"act":3,"title":"结局","points":["要点"]}]}'
        )
        rules = (
            "acts 必须正好三项，act 依次为 1、2、3，title 用建置/对抗/结局。"
            + ("接续时已写好的幕原样保留，允许要点数与常规不同；"
               if continue_outline else "每幕 3–7 条要点；")
            + "某一幕没有素材时写 points: [] 并加 \"uncovered\": true。"
        )
    elif stage == "script":
        body = (
            '{"scenes":[{"head":"INT. 地点 - 夜","lines":['
            '{"type":"action","text":"镜头里看得见的动作"},'
            '{"type":"dialogue","speaker":"人物名","text":"台词"}]}]}'
        )
        rules = (
            "head 必须以 INT 或 EXT 开头，地点与时间之间用「 - 」分隔，时间只用 日/夜/黄昏/清晨。"
            "lines 里动作写 action，台词写 dialogue（speaker 单独给，不要把人物名塞进 text）。"
            "场次顺序与素材一致，不要写镜头号、时长或说明。"
        )
    else:
        raise OutputModeError(f"阶段不支持结构化输出：{stage}")
    return (
        "\n\n【结构化字段输出（本次必须只输出 JSON）】\n"
        f"只输出一个 JSON 对象，不要 Markdown 代码围栏、不要前言或解释。结构：\n{body}\n"
        f"字段要求：{rules}"
        "所有字符串使用纯文本，不要嵌套多余字段；不合格会被拒绝保存。"
    )


def canonical_text(stage: str, text: str, *, allowed_chapters: set[int] | None = None,
                   relaxed_outline: bool = False) -> str:
    return validate_stage_json(
        stage, text, allowed_chapters=allowed_chapters, relaxed_outline=relaxed_outline,
    )["canonical_text"]
