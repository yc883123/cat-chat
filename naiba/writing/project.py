"""Persistence and explicit adoption. All mutations run under the destination store lock."""
from __future__ import annotations

import copy
import json
from contextlib import contextmanager
from typing import Any

from naiba.core.contracts import WRITING_PROJECT_KEY, WRITING_KIND_KEY
from naiba.writer.store import WriterConflictError, clean_title
from . import episodes, prompts
from .sources import number, text


def fresh(kind: str, body: dict) -> dict:
    fmt = text(body.get("format"), "剧本类型", 40) or "微短剧"
    if fmt not in episodes.FORMATS:
        raise ValueError("请选择剧本类型")
    series = fmt in episodes.SERIES and kind != "prose"
    return {"kind": kind, "idea": text(body.get("idea"), "创意", 60000),
            "genre": text(body.get("genre"), "题材", 120), "style": text(body.get("style"), "文风", 20),
            "details": text(body.get("details"), "其他要求", 2000), "format": fmt,
            "count": number(body.get("count", 6), "集数", 120) if series else 1,
            "seconds": number(body.get("seconds", 120), "每集秒数", 7200) if series else 0,
            "episodes": [], "candidates": [], "people": "", "proposal": None, "opening": None,
            "edit": 0, "job": None, "receipts": {}, "models": {}}


class Project:
    def __init__(self, service, book_id: str, prose: bool):
        self.store = service.store
        self.prose = prose
        self.id = book_id
        self.root = self.store._book_dir(book_id)
        self.path = self.root / ("writing.json" if prose else "book.json")
        self.manifest = self.store._load_manifest(book_id)
        if prose:
            if self.path.exists():
                self.work = self.store._read_json(self.path, what="构思与待选稿")
            elif self.manifest.get(WRITING_KIND_KEY):
                raise ValueError("作品的构思文件缺失，请检查作品目录")
            else:
                setup = self.store.load_setup(book_id, manifest=self.manifest)
                self.work = fresh("prose", {"idea": setup["idea"], "genre": setup["genre"].get("custom")
                                           or setup["genre"].get("cat"), "style": setup["style"]})
        else:
            if not self.manifest.get(WRITING_PROJECT_KEY):
                raise ValueError("这部作品使用原三幕改编，请打开原编辑页")
            self.work = self.manifest[WRITING_PROJECT_KEY]

    @property
    def revision(self):
        return [self.manifest["revision"], self.work["edit"]]

    def check(self, revision):
        if revision != self.revision:
            raise WriterConflictError("当前稿已变化，候选和本机草稿仍保留。请重新读取并对比，不会覆盖新稿。")

    def save(self, *, changed=False):
        if changed:
            self.work["edit"] += 1
        data = self.work if self.prose else self.manifest
        extra = len(json.dumps(data, ensure_ascii=False).encode()) - (self.path.stat().st_size if self.path.exists() else 0)
        if extra > 0:
            self.store._check_book_capacity(self.root, extra)
        if not self.prose and changed:
            self.store._bump_manifest(self.root, self.manifest)
        else:
            self.store._write_json(self.path, data)

    def view(self) -> dict:
        w = self.work
        data = {k: v for k, v in w.items() if k not in ("receipts", "source", "source_history", "job", "merged", "create_hash")}
        data.update(book_id=self.id, title=self.manifest["title"], revision=self.revision,
                    rules=prompts.rules(w), job=self.progress())
        if w.get("source"):
            data["source"] = {k: v for k, v in w["source"].items() if k != "rows"}
            data["source"]["rows"] = [{k: v for k, v in row.items() if k != "content"} for row in w["source"]["rows"]]
        if self.prose:
            book = self.store.get_book(self.id)
            if data["proposal"] and data["proposal"].get("setup_version") != book["setup"]["id"]:
                data["proposal"] = None
            data.update(chapters=book["chapters"], setup=book["setup"], outline=book["outline"],
                        setup_id=book["book"]["current_setup_version_id"], outline_id=book["book"]["current_outline_version_id"])
        return data

    def progress(self) -> dict | None:
        job = self.work.get("job")
        if not job:
            return None
        step = job["steps"][job["index"]]
        return {"key": job["key"], "action": job["action"], "label": prompts.LABELS[step["action"]],
                "status": job["status"], "task_id": job.get("task_id", ""), "error": job.get("error", ""),
                "done": job["index"], "total": len(job["steps"]), "plans": job["plans"],
                "covered": sorted({r["i"] for s in job["steps"][:job["index"]] for r in s.get("group", [])}),
                "partial": job.get("partial", "")}

    def target(self, target: str, scene: str, *, read_only=False) -> tuple[str, str]:
        if self.prose:
            if not target.isdecimal():
                raise ValueError("请选择一章")
            chapter = self.store.get_chapter(self.id, number(int(target), "章号"))
            if chapter.get("read_only") and not read_only:
                raise ValueError("导入的旧章只读")
            return chapter["content"], chapter["current_version_id"]
        ep = episodes.find(self.work["episodes"], target)
        if not read_only:
            episodes.editable(ep)
        raw = episodes.find(episodes.current(ep), scene)["text"] if scene else episodes.content(ep)
        return raw, ep["current"]

    def change_body(self, target: str, scene: str, value: str, task_id: str = "") -> None:
        text(value, "正文", 8_000_000, required=True)
        if self.prose:
            self.store.save_chapter_version(self.id, number(int(target), "章号"), content=value, task_id=task_id,
                                            kind="generated" if task_id else "manual",
                                            source_setup_version_id=self.manifest["current_setup_version_id"],
                                            source_outline_version_id=self.manifest["current_outline_version_id"])
            return
        ep = episodes.find(self.work["episodes"], target)
        rows = copy.deepcopy(episodes.current(ep))
        if scene:
            episodes.find(rows, scene)["text"] = value
        else:
            rows = episodes.scenes(value, rows)
        episodes.save(ep, rows, task_id)
        for later in self.work["episodes"][self.work["episodes"].index(ep) + 1:]:
            if later["current"]:
                later["review"] = True

    def adopt(self, body: dict, candidate: dict) -> None:
        self.check(candidate["revision"])
        action, raw = candidate["action"], body.get("raw", candidate["raw"])
        if candidate.get("adopted") or candidate.get("discarded") or action == "review":
            raise ValueError("这份稿件不在待采用列表")
        w, task_id = self.work, candidate["task_id"]
        result = prompts.validate(raw, action, w, candidate)
        target = candidate["target"]
        if action == "proposal":
            if self.prose:
                setup = self.store.load_setup(self.id)
                setup.update(title=result["title"], blurb=result["summary"])
                saved = self.store.save_setup(self.id, content=setup, kind="generated", task_id=task_id)
                candidate["setup_version"] = saved["setup_version_id"]
                if self.manifest["title"] == "未命名作品":
                    self.store.rename_book(self.id, title=result["title"])
            elif self.manifest["title"] == "未命名剧本":
                self.manifest["title"] = result["title"]
            w["proposal"] = {"id": candidate["id"], "value": result, "setup_version": candidate.get("setup_version")}
        elif action == "trial":
            if 1 in self.manifest["chapter_ids"]:
                raise ValueError("目录已有第一章，试稿只能另存为候选")
            w["opening"] = {"id": candidate["id"], "task_id": task_id, "text": raw}
        elif action == "outline":
            self.store.save_outline(self.id, parts=[{"no": 1, "title": "第一卷", "text": raw}], task_id=task_id,
                                    source_setup_version_id=self.manifest["current_setup_version_id"])
        elif action == "directory":
            if result[0]["no"] != max(self.manifest["chapter_ids"], default=0) + 1:
                raise WriterConflictError("目录已改变，请重新核对章号")
            self.store.append_chapters(self.id, result, part_no=1)
            if w["opening"] and not w["opening"].get("registered") and result[0]["no"] == 1:
                self.change_body("1", "", w["opening"]["text"], w["opening"]["task_id"])
                w["opening"]["registered"] = True
        elif action == "episodes":
            if w["episodes"]:
                raise ValueError("目录已有内容，请逐集修改")
            w["episodes"] = result
        elif action == "replan":
            ep = episodes.find(w["episodes"], target)
            row = result[0]
            episodes.change_plan(ep, row["title"], row["plan"], row["refs"])
        elif action in ("script", "rewrite"):
            scene = candidate["scene"]
            base, vid = self.target(target, scene)
            if vid != candidate["version"] or base != candidate["base"]:
                raise WriterConflictError("原文有变化，请重新对比")
            start, end = candidate["range"]
            self.change_body(target, scene, base[:start] + raw + base[end:], task_id)
        else:
            raise ValueError("不能采用此类型")
        candidate.update(adopted=True, raw=raw)

    def edit(self, body: dict) -> dict:
        op, w = body["op"], self.work
        target = str(body.get("target") or "")
        if op in ("discard", "draft", "adopt"):
            candidate = episodes.find(w["candidates"], body.get("candidate"))
            if candidate.get("adopted") or candidate.get("discarded"):
                raise ValueError("该候选已处理")
            if body.get("candidate_revision", 0) != candidate.get("draft_revision", 0):
                raise WriterConflictError("另一个窗口已修改这份候选，请刷新后重新对比")
            if op == "discard":
                candidate["discarded"] = True
            elif op == "draft":
                raw = text(body.get("raw"), "草稿", 500_000, required=True)
                if candidate["action"] in ("proposal", "episodes", "directory", "replan"):
                    prompts.validate(raw, candidate["action"], w, candidate)
                    raw = prompts.dump(episodes.parse_json(raw))
                elif candidate["action"] == "review":
                    raise ValueError("审稿意见不作为候选正文保存")
                candidate["raw"] = raw
                candidate["draft_revision"] = candidate.get("draft_revision", 0) + 1
            else:
                self.adopt(body, candidate)
        elif op == "settings":
            title = text(body.get("title"), "作品名", 120, required=True)
            if self.prose:
                if title != self.manifest["title"]:
                    self.store.rename_book(self.id, title=title)
            else:
                self.manifest["title"] = title
                w["people"] = text(body.get("people"), "人物与场景")
            w["rules"] = text(body.get("rules"), "题材建议", 4000)
            w["details"] = text(body.get("details"), "其他要求", 2000)
        elif not self.prose:
            ep = episodes.find(w["episodes"], target)
            if op == "lock":
                ep["locked"] = not ep["locked"]
            elif op == "body":
                self.change_body(target, body.get("scene", ""), body.get("raw"))
            elif op == "plan":
                refs = body.get("refs", ep["refs"])
                if not isinstance(refs, list) or any(type(i) is not int or i not in w.get("source", {}).get("ids", []) for i in refs):
                    raise ValueError("原文章号超出选定范围")
                if w.get("source") and not refs:
                    raise ValueError("请填写原文章号")
                episodes.change_plan(ep, text(body.get("title"), "标题", 120, required=True),
                                     text(body.get("plan"), "本集大纲", required=True), refs)
            elif op == "select":
                episodes.editable(ep)
                ep["current"] = episodes.find(ep["versions"], body.get("version"))["id"]
                ep["review"] = True
            elif op == "split_scene":
                episodes.save(ep, episodes.split_scene(ep, body))
            elif op == "restructure":
                impact = episodes.restructure(w, body)
                if body.get("confirm") is not True:
                    return {"impact": impact}
            else:
                raise ValueError("未知的编辑操作")
        else:
            raise ValueError("请在正文编辑器中修改章节")
        return {}

    def export(self, target: str, local_file: bool) -> dict:
        w = self.work
        rows = w["episodes"]
        title = self.manifest["title"]
        if target:
            title += "-" + episodes.find(rows, target)["title"]
        parts = []
        for n, ep in enumerate(rows, 1):
            if (target and ep["id"] != target) or not ep["current"]:
                continue
            value = episodes.content(ep)
            if w["kind"] != "imported":
                label = f"第 {n} 集" if w["seconds"] else f"第 {n} 幕"
                value = f"{label} · {ep['title']}\n{value}"
            parts.append(value)
        if not parts:
            raise ValueError("还没有可导出的正文")
        raw = ("" if w["kind"] == "imported" else "\n\n").join(parts)
        name = clean_title(title) + ".txt"
        if not local_file:
            return {"text": raw, "filename": name}
        folder = self.store.root() / "_exports"
        folder.mkdir(exist_ok=True)
        path = folder / f"{episodes.uid()}-{name}"
        with path.open("xb") as stream:
            stream.write(raw.encode("utf-8"))
        return {"path": str(path), "filename": name}

    def inspect(self, needle: str) -> list[dict]:
        if not self.prose:
            return episodes.inspect(self.work, needle)
        issues = []
        book = self.store.get_book(self.id)
        if needle and needle in prompts.dump(book["setup"]):
            issues.append({"reason": f"设定提到「{needle}」", "target": "setup"})
        if needle and needle in prompts.dump(book["outline"]):
            issues.append({"reason": f"大纲提到「{needle}」", "target": "outline"})
        seen = set()
        for row in book["chapters"]:
            n = row["no"]
            reasons = []
            if n in seen:
                reasons.append("章号重复")
            seen.add(n)
            if not row["len"]:
                reasons.append("未写正文")
            if needle and needle in (row["beat"] + row["title"] + self.store.get_chapter(self.id, n)["content"]):
                reasons.append(f"提到「{needle}」")
            if reasons:
                issues.append({"no": n, "target": str(n), "reason": "；".join(reasons)})
        for n in sorted(set(range(1, max(seen, default=0) + 1)) - seen | set(book["broken"])):
            issues.append({"no": n, "target": "outline", "reason": "章节缺失或无法读取"})
        return issues


@contextmanager
def locked(service, book_id: str, prose: bool):
    with service.store._lock:
        if prose:
            with service.store.writeback_transaction(book_id):
                yield Project(service, book_id, True)
        else:
            yield Project(service, book_id, False)
