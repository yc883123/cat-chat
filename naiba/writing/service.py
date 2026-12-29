"""Shared workbench API. The Studio queue runs outside both book locks."""
from __future__ import annotations

import threading
import uuid
from typing import Any

from naiba.core.contracts import (WORK_EFFORT_KEY, WORK_USED_EFFORTS_KEY,
                                  WORK_GLOBAL_SYSTEM_PROMPT_KEY, WRITING_CREATE_KEY, WRITING_KINDS,
                                  WRITING_KIND_KEY, WRITING_TASK_KEY, WritingTask)
from naiba.llm.work_effort import freeze_effort
from naiba.writer.store import WriterConflictError
from . import episodes, prompts, sources
from .project import Project, fresh, locked
from .sources import fingerprint, number, text


class WritingService:
    def __init__(self, writer, novel, jobs):
        self.writer = writer
        self.novel = novel
        self.jobs = jobs
        self._dispatching = set()
        self._instance = uuid.uuid4().hex
        self._gate = threading.RLock()

    def api(self, body: dict[str, Any]) -> tuple[dict, int]:
        try:
            return self.request(body), 200
        except WriterConflictError as exc:
            return {"error": str(exc)}, 409
        except LookupError as exc:
            return {"error": str(exc)}, 404
        except (TypeError, ValueError) as exc:
            return {"error": str(exc)}, 400

    def _service(self, module):
        if module not in ("writer", "novel"):
            raise ValueError("请选择织书台或拆书匠")
        return self.writer if module == "writer" else self.novel

    def _source(self, source):
        return sources.snapshot(source, self.writer.store, self.novel.store)

    def _create(self, service, body: dict, key: str) -> dict:
        kind = body.get("kind")
        if kind not in WRITING_KINDS or (kind == "prose") != (service is self.writer):
            raise ValueError("作品类型不正确")
        title = text(body.get("title"), "作品名", 120).strip()
        w = fresh(kind, body)
        if kind == "adaptation":
            w["source"] = self._source(body.get("source"))
            if body.get("fingerprint") != w["source"]["fingerprint"]:
                raise WriterConflictError("原文有改动，请重新核对所选版本")
            sources.check_range(w["idea"], w["source"]["ids"])
        elif kind == "imported":
            w["episodes"] = episodes.imported(body.get("raw"), body.get("whole") is True, w["seconds"])
            w["count"] = len(w["episodes"])
        elif not w["idea"].strip() and not (kind == "prose" and body.get("manual") is True):
            raise ValueError("请先写下故事创意")
        w["create_hash"] = fingerprint(body)
        store = service.store
        with store._lock:
            for row in store.list_books()["books"]:
                if not row.get(WRITING_KIND_KEY):
                    continue
                existing = store._load_manifest(row["id"])
                if existing.get(WRITING_CREATE_KEY) == key:
                    project = Project(service, row["id"], kind == "prose")
                    if project.work["create_hash"] != w["create_hash"]:
                        raise WriterConflictError("这次保存已建作品，请从我的作品继续")
                    return {"book_id": row["id"]}
            if kind == "prose":
                setup = {"idea": w["idea"], "title": title, "genre": {"custom": w["genre"]},
                         "style": w["style"], "constraints": {"vibe": w["details"]}}
                book = store.create_book(title=title, setup=setup, writing=w, creation_key=key)
            else:
                book = store.create_script_book(title, w, key)
        return {"book_id": book["id"]}

    def request(self, body: dict) -> dict:
        if not isinstance(body, dict):
            raise ValueError("请求格式不正确")
        op, module = body.get("op"), body.get("module")
        service = self._service(module)
        prose = module == "writer"
        if op == "preview_script":
            rows = episodes.imported(body.get("raw"), body.get("whole") is True, 0)
            return {"parts": [{"title": e["title"], "scenes": len(episodes.current(e))} for e in rows]}
        if op == "split":
            return {"rows": [{"i": r["i"], "title": r["title"]} for r in sources.pasted(body.get("raw"))]}
        if op == "source":
            return self._source(body.get("source"))
        key = text(body.get("request_key"), "请求标识", 100, required=op not in (
            "get", "progress", "inspect", "preview", "original", "history", "check_source"))
        if op == "create":
            return self._create(service, body, key)
        book_id = text(body.get("book_id"), "作品编号", 80, required=True)
        if op in ("get", "progress"):
            self._reconcile(module, book_id)
            with locked(service, book_id, prose) as p:
                return p.view() if op == "get" else {"job": p.progress()}
        if op in ("check_source", "refresh_source"):
            with locked(service, book_id, prose) as p:
                source = p.work.get("source")
                if not source or source["module"] == "paste":
                    raise ValueError("没有可重新读取的来源作品")
            updated = self._source(source)
            if op == "check_source":
                return {"changed": updated["fingerprint"] != source["fingerprint"], "fingerprint": updated["fingerprint"]}
        task_id = ""
        with locked(service, book_id, prose) as p:
            w = p.work
            if op == "original":
                return {"source": w.get("source")}
            if op == "export" and not prose:
                p.check(body.get("revision"))
                return p.export(str(body.get("target") or ""), body.get("local_file") is True)
            if op == "inspect":
                return {"issues": p.inspect(text(body.get("needle"), "检索词", 200))}
            if op == "history" and prose:
                n = number(body.get("no"), "章号")
                chapter = p.store.get_chapter(book_id, n)
                return {"versions": [p.store._read_json(p.store._chapter_version_path(p.root, n, v["id"]), what="章稿")
                                     for v in chapter["versions"]]}
            digest = fingerprint(body)
            if key and key in w["receipts"]:
                if digest != w["receipts"][key]:
                    raise WriterConflictError("这次操作已经处理过，请刷新作品")
                return {"ok": True, "duplicate": True}
            job = w.get("job")
            if op == "cancel":
                if not job or job["key"] != body.get("key") or job["status"] != "running":
                    raise WriterConflictError("该任务已结束，请重新查看")
                job.update(status="cancelled", error="已取消，当前稿没有改变")
                task_id = job.get("task_id")
            else:
                p.check(body.get("revision"))
                if job and job["status"] == "running":
                    raise WriterConflictError("正在生成，请等它结束或先取消")
                if prose:
                    p.store._assert_version_switch_allowed(p.manifest)
                if op in ("generate", "preview"):
                    job = self._prepare(p, body, key)
                    if op == "preview":
                        return {"total": len(job["steps"]), "batches": sum(s["action"] == "digest" for s in job["steps"]),
                                "source_ids": w.get("source", {}).get("ids", []), "rules": job["context"]["rules"]}
                    w["job"] = job
                    w["models"][job["action"]] = job["model"]
                elif op in ("retry", "correct"):
                    if not job or job["key"] != body.get("key") or job["status"] not in ("failed", "cancelled"):
                        raise WriterConflictError("请重新查看中断的任务")
                    p.check(job["revision"])
                    if op == "correct":
                        if not job.get("partial"):
                            raise ValueError("没有可修正的稿件")
                        self._collect(p, job, text(body.get("raw"), "修正稿", 500_000, required=True))
                    if w["job"]:
                        job.update(key=key, status="running", task_id="", partial="", error="")
                elif op == "refresh_source":
                    if updated["fingerprint"] != body.get("fingerprint"):
                        raise WriterConflictError("原文又有修改，请重新检查")
                    w.setdefault("source_history", []).append(w["source"])
                    w["source"] = updated
                    for ep in w["episodes"]:
                        ep["review"] = True
                else:
                    result = p.edit(body)
                    if result:
                        return result
            if w.get("job") and w["job"]["status"] == "running":
                w["job"]["instance"] = self._instance
            w["receipts"][key] = digest
            p.save(changed=op not in ("generate", "cancel", "retry", "correct", "draft", "discard"))
        if task_id:
            self.jobs.cancel(task_id)
        if op in ("generate", "retry", "correct") and w["job"]:
            self._dispatch(module, book_id, key)
        return {"ok": True}

    def _prepare(self, p: Project, body: dict, key: str) -> dict:
        action, w = body.get("action"), p.work
        common = ("proposal", "review", "rewrite")
        if action not in common + (("trial", "outline", "directory") if p.prose else ("episodes", "script", "replan")):
            raise ValueError("该作品不支持此操作")
        target, scene = str(body.get("target") or ""), str(body.get("scene") or "")
        model = {k: text(body.get(k), label, 512, required=True) for k, label in
                 (("model_key", "供应商"), ("model_name", "模型"))}
        if WORK_EFFORT_KEY in body:
            service = self.writer if p.prose else self.novel
            model.update(freeze_effort(service.app.config, body, model))
        basis = {"创意": w["idea"], "题材": w["genre"], "要求": w["details"]}
        ctx = {"basis": basis, "rules": prompts.rules(w), "style": w["style"], "people": w["people"],
               "proposal": (w["proposal"] or {}).get("value")}
        if p.prose:
            book = p.store.get_book(p.id)
            setup = book["setup"]
            if action in ("trial", "proposal", "outline") and not (basis["创意"] or setup["idea"]).strip():
                raise ValueError("请先保存作品创意")
            ctx["setup"] = {k: setup.get(k) for k in ("title", "genre", "genre_tags", "idea", "worldview", "characters", "constraints", "blurb")}
            if w["proposal"] and w["proposal"].get("setup_version") != setup["id"]:
                ctx["proposal"] = None
            ctx["style"] = setup["style"]
            if action in ("outline", "directory") and w["opening"] and not w["opening"].get("registered"):
                ctx["opening"] = w["opening"]["text"]
            if action == "directory":
                if not book["outline"].get("id"):
                    raise ValueError("请先采用故事大纲")
                ctx["outline"] = book["outline"].get("parts") or book["outline"]["chapters"]
                ctx["start"] = max(p.manifest["chapter_ids"], default=0) + 1
                if book["chapters"]:
                    ctx["outline"] = {"大纲": ctx["outline"], "已规划": [(c["no"], c["title"], c["beat"]) for c in book["chapters"]]}
        else:
            basis.update(类型=w["format"], 总集数=w["count"] if w["seconds"] else "按幕或场组织", 每集秒数=w["seconds"])
            if action == "episodes" and w["episodes"]:
                raise ValueError("请在已有目录中选择要修改的一集")
            if action in ("script", "replan", "rewrite", "review"):
                ep = episodes.find(w["episodes"], target)
                if action != "review":
                    episodes.editable(ep)
                pos = w["episodes"].index(ep)
                ctx["no"] = pos + 1
                ctx["refs"] = ep["refs"]
                ctx["episode"] = {"序号": pos + 1, "标题": ep["title"], "大纲": ep["plan"], "秒数": ep["seconds"]}
                if pos:
                    previous = w["episodes"][pos - 1]
                    ctx["previous"] = (episodes.content(previous) or previous["plan"])[-1200:]
        base, version = "", ""
        if action in ("rewrite", "review", "script"):
            base, version = p.target(target, scene, read_only=action == "review")
            if action != "script" and not base.strip():
                raise ValueError("请先保存要修改的正文")
        bounds = body.get("range") if action in ("rewrite", "review") else None
        if bounds is None:
            bounds = [0, len(base)]
        if (not isinstance(bounds, list) or len(bounds) != 2 or any(type(n) is not int for n in bounds)
                or not 0 <= bounds[0] <= bounds[1] <= len(base) or (base and bounds[0] == bounds[1])):
            raise ValueError("请重新选择要修改的文字")
        previous_candidate = ""
        if body.get("candidate"):
            prev = episodes.find(w["candidates"], body["candidate"])
            p.check(prev["revision"])
            if body.get("candidate_revision", 0) != prev.get("draft_revision", 0):
                raise WriterConflictError("这份候选已经修改，请刷新后重新对比")
            if (prev["action"], prev["target"], prev["scene"], prev["range"]) != (action, target, scene, bounds):
                raise ValueError("改稿目标已经变化，请重新选择")
            previous_candidate = text(body.get("raw", prev["raw"]), "候选", 500_000, required=True)
        note = text(body.get("note"), "修改要求", 4000, required=action in ("rewrite", "replan"))
        system = str(p.manifest.get(WORK_GLOBAL_SYSTEM_PROMPT_KEY) or "")
        system += "\n你是创作助手。明确要求、已采用设定和锁定稿优先于题材建议。两条硬要求矛盾时，只返回‘需要确认：’和具体问题。"
        window = (self.writer if p.prose else self.novel)._context_window(model["model_key"])
        steps = prompts.steps(w, action, window, prompts.budget(ctx, system + note + previous_candidate), target)
        return {"key": key, "action": action, "model": model, "status": "running", "index": 0,
                "steps": steps, "base": base, "version": version, "range": bounds, "revision": p.revision,
                "target": target, "scene": scene, "context": ctx, "system": system, "note": note,
                "previous_candidate": previous_candidate, "count": number(body.get("count", 6), "章数", 50),
                "plans": [], "notes": [], "task_id": "", "tasks": []}

    def _dispatch(self, module, book_id, key):
        service = self._service(module)
        with self._gate, locked(service, book_id, module == "writer") as p:
            job = p.work.get("job")
            if not job or job["key"] != key or job["status"] != "running" or job["task_id"]:
                return
            request_key = f"writing:{book_id}:{key}:{job['index']}"
            if request_key in self._dispatching:
                return
            action = job["steps"][job["index"]]["action"]
            meta = WritingTask(book_id=book_id, action=action, target=job["target"], request_key=key,
                               base_revision=job["revision"][0], batch=job["index"])
            data = {"module": module, "origin_label": "织书台" if p.prose else "拆书匠",
                    "title": f"{p.manifest['title']} · {prompts.LABELS[action]}", "system": job["system"],
                    "content": prompts.prompt(p.work, job), **job["model"], WRITING_TASK_KEY: meta,
                    module: {"book_id": book_id, "writing_action": action}}
            self._dispatching.add(request_key)
        task, error = None, ""
        try:
            task = self.jobs.submit(data, request_key=request_key)
        except (ValueError, LookupError, OSError, RuntimeError) as exc:
            error = str(exc)
            task = self.jobs.lookup_request(request_key)
        finally:
            with self._gate:
                self._dispatching.discard(request_key)
                with locked(service, book_id, module == "writer") as p:
                    current = p.work.get("job")
                    if current and current["key"] == key and current["index"] == meta["batch"]:
                        if current["status"] == "running":
                            if task:
                                current["task_id"] = task["id"]
                            else:
                                current.update(status="failed", error=error or "提交中断，请重新核对")
                            p.save()
                        elif task and current["status"] == "cancelled":
                            self.jobs.cancel(task["id"])

    def _reconcile(self, module, book_id):
        service = self._service(module)
        with self._gate, locked(service, book_id, module == "writer") as p:
            job = p.work.get("job")
            if not job or job["status"] != "running":
                return
            request_key = f"writing:{book_id}:{job['key']}:{job['index']}"
            if request_key in self._dispatching or (not job["task_id"] and job.get("instance") == self._instance):
                return
            task = self.jobs.task(job["task_id"]) if job["task_id"] else self.jobs.lookup_request(request_key)
            if not task:
                job.update(status="failed", error="没有找到这次执行的记录，请核对后重试")
                p.save()
                return
        if task["status"] not in ("queued", "running"):
            self.finished(task["id"])

    def finished(self, task_id: str):
        task = self.jobs.task(task_id)
        if not task or task["status"] in ("queued", "running"):
            return
        meta = task["input"][WRITING_TASK_KEY]
        module, book_id = task["input"]["module"], meta["book_id"]
        service = self._service(module)
        with self._gate, locked(service, book_id, module == "writer") as p:
            j = p.work.get("job")
            if (not j or j["status"] != "running" or j["key"] != meta["request_key"] or j["index"] != meta["batch"]
                    or j["task_id"] not in ("", task_id) or task.get("request_key") != f"writing:{book_id}:{j['key']}:{j['index']}"):
                return
            j["task_id"] = task_id
            if task["status"] != "done":
                j.update(status="cancelled" if task["status"] == "cancelled" else "failed",
                         error=task.get("error") or "生成已中断，请重试")
            else:
                raw = ""
                try:
                    raw = self.jobs.result_text(task_id)
                    if task.get(WORK_USED_EFFORTS_KEY):
                        levels = j.setdefault(WORK_USED_EFFORTS_KEY, [])
                        levels.extend(v for v in task[WORK_USED_EFFORTS_KEY] if v not in levels)
                    if raw.lstrip().startswith("需要确认："):
                        raise ValueError(raw)
                    self._collect(p, j, raw)
                except (ValueError, LookupError) as exc:
                    j.update(status="failed", error=str(exc), partial=raw if not raw.lstrip().startswith("需要确认：") else "")
            p.save()
            more = p.work.get("job") and j["status"] == "running"
        if more:
            self._dispatch(module, book_id, j["key"])

    @staticmethod
    def _collect(p: Project, job: dict, raw: str):
        step = job["steps"][job["index"]]
        action = step["action"]
        result = prompts.validate(raw, action, p.work, job, step=step)
        if action == "digest":
            job["notes"].append("本批章号：" + str(sorted({r["i"] for r in step["group"]})) + "\n" + raw)
        if action == "episodes":
            job["plans"].extend(result)
        job["tasks"].append(job["task_id"])
        if job["index"] + 1 < len(job["steps"]):
            job.update(index=job["index"] + 1, task_id="", status="running", error="", partial="")
            return
        if action == "episodes":
            raw = prompts.dump({"episodes": job["plans"]})
        if action in ("proposal", "review"):
            raw = prompts.dump(result)
        elif action == "directory":
            raw = prompts.dump({"chapters": result})
        elif action == "replan":
            raw = prompts.dump(episodes.parse_json(raw))
        row = {k: job[k] for k in ("action", "task_id", "tasks", "revision", "target", "scene", "base", "version", "range", "count", "model", "note")}
        row.update(id=episodes.uid(), raw=raw, context={k: job["context"][k] for k in ("no", "start", "refs") if k in job["context"]})
        if WORK_USED_EFFORTS_KEY in job:
            row[WORK_USED_EFFORTS_KEY] = job[WORK_USED_EFFORTS_KEY]
        p.work["candidates"].append(row)
        p.work["job"] = None
