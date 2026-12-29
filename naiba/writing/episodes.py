"""Episode order is separate from identity; body versions own their scene lists."""
from __future__ import annotations

import copy
import re
import time
import uuid

from naiba.writer.prompts import extract_json_payload
from .sources import number, text

_EP = re.compile(r"(?im)^[ \t　#]*(?:第\s*[\d一二三四五六七八九十百零两]+\s*集|EP(?:ISODE)?\.?\s*\d+)")
_SCENE = re.compile(r"(?im)^[ \t　#]*(?:第\s*[\d一二三四五六七八九十百零两]+\s*场|场(?:次|景)?\s*\d+|\d+[-－]\d+(?=\s|[：:、.])|(?:INT|EXT)\.)")
PLAN_FIELDS = {"opening": "开场", "conflict": "冲突", "turn": "转折", "ending": "结尾",
               "people": "人物", "places": "场景", "events": "保留", "cuts": "压缩与合并", "added": "新增或缺口"}
SERIES = ("微短剧", "漫剧", "电视剧")
FORMATS = (*SERIES, "电影剧本", "单篇故事", "自定义")


def uid() -> str:
    return uuid.uuid4().hex[:16]


def pieces(raw: str, marker: re.Pattern) -> list[str]:
    cuts = [m.start() for m in marker.finditer(raw)]
    # Keep headings, prologues, line endings and trailing whitespace byte-for-byte.
    return [raw[a:b] for a, b in zip([0, *cuts[1:]], [*cuts[1:], len(raw)])]


def scenes(raw: str, old: list[dict] | None = None) -> list[dict]:
    old = old or []
    parts = pieces(raw, _SCENE)
    return [{"id": old[i]["id"] if len(parts) == len(old) else uid(), "text": part}
            for i, part in enumerate(parts)]


def episode(title: str, plan: str = "", refs: list[int] | None = None, seconds: int = 0) -> dict:
    return {"id": uid(), "title": title, "plan": plan, "refs": refs or [], "seconds": seconds,
            "locked": False, "versions": [], "current": "", "plan_history": []}


def find(rows: list[dict], identity: str) -> dict:
    for row in rows:
        if row["id"] == identity:
            return row
    raise ValueError("找不到这份稿件，请回目录重新选择")


def current(ep: dict) -> list[dict]:
    return find(ep["versions"], ep["current"])["scenes"] if ep["current"] else []


def content(ep: dict) -> str:
    return "".join(scene["text"] for scene in current(ep))


def editable(ep: dict) -> None:
    if ep["locked"]:
        raise ValueError(f"《{ep['title']}》已锁定，请先解锁")


def save(ep: dict, rows: list[dict], task_id: str = "") -> None:
    editable(ep)
    if rows == current(ep):
        return
    if not rows or any(not s["text"].strip() for s in rows):
        raise ValueError("场次正文为空，请补上内容")
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("场次标识重复")
    ep["current"] = uid()
    ep["versions"].append({"id": ep["current"], "scenes": rows, "task_id": task_id,
                           "updated_at": int(time.time() * 1000), "plan": ep["plan"]})
    ep.pop("review", None)


def imported(raw: str, whole: bool, seconds: int) -> list[dict]:
    raw = text(raw, "剧本", 8_000_000, required=True)
    episodes = []
    for part in ([raw] if whole else pieces(raw, _EP)):
        title = part.strip().splitlines()[0][:60] if _EP.search(part) else "整稿"
        ep = episode(title, seconds=seconds)
        save(ep, [{"id": uid(), "text": part}] if whole else scenes(part))
        episodes.append(ep)
    return episodes


def parse_json(raw: str) -> dict:
    data = extract_json_payload(raw)
    if not isinstance(data, dict):
        raise ValueError("请返回一个完整的 JSON 对象")
    return data


def outline_rows(data: dict, work: dict, count: int, start: int = 1) -> list[dict]:
    rows = data.get("episodes")
    if not isinstance(rows, list) or len(rows) != count:
        raise ValueError(f"需要 {count} 条完整的分集大纲，请补齐后再采用")
    allowed = set(work.get("source", {}).get("ids", []))
    result = []
    for no, row in enumerate(rows, start):
        if not isinstance(row, dict) or type(row.get("no")) is not int or row["no"] != no:
            raise ValueError(f"请检查第 {no} 条的编号，不能缺集或重复")
        title = text(row.get("title"), f"第 {no} 条标题", 120, required=True)
        refs = row.get("refs", [])
        if (not isinstance(refs, list) or any(type(i) is not int or i not in allowed for i in refs)
                or len(refs) != len(set(refs)) or (allowed and not refs)):
            raise ValueError(f"第 {no} 条的原文章号为空、重复或超出选择范围")
        lines = []
        for field, label in PLAN_FIELDS.items():
            value = text(row.get(field), f"第 {no} 条{label}", 4000,
                         required=field in ("opening", "ending") or (bool(allowed) and field in ("events", "cuts", "added")))
            if value:
                lines.append(f"{label}：{value}")
        result.append(episode(title, "\n".join(lines), refs, work["seconds"]))
    return result


def change_plan(ep: dict, title: str, plan: str, refs: list[int]) -> None:
    editable(ep)
    ep["plan_history"].append({k: ep[k] for k in ("title", "plan", "refs")})
    ep.update(title=title, plan=plan, refs=refs, review=bool(ep["current"]))


def restructure(work: dict, body: dict) -> dict:
    """Run on the request's private copy, published only on explicit confirmation."""
    rows = work["episodes"]
    op = body.get("operation")
    ep = find(rows, body.get("target"))
    i = rows.index(ep)
    end = i
    removed = None
    if op == "move":
        dest = number(body.get("to"), "目标位置", len(rows)) - 1
        i, end = sorted((dest, i))
        for row in rows[i:end + 1]:
            editable(row)
        rows.remove(ep)
        rows.insert(dest, ep)
    elif op in ("insert", "merge", "split"):
        for row in rows[i + (op == 'insert'):]:
            editable(row)
        end = len(rows)
        if op == "merge":
            if i + 1 >= len(rows):
                raise ValueError("已经是最后一项")
            removed = rows.pop(i + 1)
            work.setdefault("merged", []).append(removed)
            change_plan(ep, ep["title"], "\n".join([ep["plan"], removed["plan"]]),
                        sorted(set(ep["refs"] + removed["refs"])))
            if removed["current"]:
                save(ep, current(ep) + current(removed))
            ep["seconds"] += removed["seconds"]
        else:
            new = episode(text(body.get("title"), "标题", 120) or "未命名", seconds=work["seconds"])
            if op == "split":
                parts = split_scene(ep, body)
                pos = next(j for j, s in enumerate(parts) if s["id"] == body["scene"]) + 1
                save(ep, parts[:pos])
                save(new, parts[pos:])
                new["refs"] = ep["refs"][:]
            rows.insert(i + 1, new)
    else:
        raise ValueError("未知的目录操作")
    work["count"] = len(rows)
    affected = rows[i:end + 1]
    for row in affected:
        if row["current"]:
            row["review"] = True
    return {"affected": [{"no": j, "title": row["title"], "versions": len(row["versions"]),
                          "plan": row["plan"] if op == "merge" and row is ep else ""}
                         for j, row in enumerate(affected, i + 1)],
            "merged": removed["title"] if removed else ""}


def split_scene(ep: dict, body: dict) -> list[dict]:
    editable(ep)
    parts = copy.deepcopy(current(ep))
    row = find(parts, body.get("scene"))
    at = number(body.get("offset"), "分段位置", len(row["text"]) - 1)
    left, right = row["text"][:at], row["text"][at:]
    if not left.strip() or not right.strip():
        raise ValueError("请把光标放在两段文字之间")
    parts.insert(parts.index(row) + 1, {"id": uid(), "text": right})
    row["text"] = left
    return parts


def inspect(work: dict, needle: str) -> list[dict]:
    issues, seen = [], set()
    for i, ep in enumerate(work["episodes"], 1):
        def add(reason, scene=""):
            issues.append({"target": ep["id"], "scene": scene, "no": i, "reason": reason})
        if ep["id"] in seen:
            add("目录中有重复的分集")
        seen.add(ep["id"])
        if ep.get("review"):
            add("目录、前文或原文有变化，建议复核")
        if set(ep["refs"]) - set(work.get("source", {}).get("ids", [])):
            add("原文引用失效")
        if not current(ep):
            add("还没有正文")
        if needle and needle in ep["title"] + ep["plan"]:
            add(f"大纲提到「{needle}」" + ("（已锁定）" if ep["locked"] else ""))
        for scene in current(ep):
            if not scene["text"].strip():
                add("场次为空", scene["id"])
            if needle and needle in scene["text"]:
                add(f"正文提到「{needle}」" + ("（已锁定）" if ep["locked"] else ""), scene["id"])
    return issues
