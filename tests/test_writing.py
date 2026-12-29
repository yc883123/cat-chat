"""Writing desk acceptance: use real book stores, control only model completion."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from uuid import uuid4

from naiba.novel.service import NovelService
from naiba.writer.service import WriterService
from naiba.writing import episodes, sources
from naiba.writing.service import WritingService


class Jobs:
    def __init__(self):
        self.rows = {}

    def submit(self, data, request_key=""):
        row = {"id": f"st-{len(self.rows)}", "status": "running", "request_key": request_key, "input": data}
        self.rows[row["id"]] = row
        return row

    def task(self, task_id):
        return self.rows.get(task_id)

    def lookup_request(self, key):
        return next((r for r in self.rows.values() if r["request_key"] == key), None)

    def cancel(self, task_id):
        self.rows[task_id]["status"] = "cancelled"

    def result_text(self, task_id):
        return self.rows[task_id]["result"]


class WritingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.jobs = Jobs()
        self.window = 64000
        config = SimpleNamespace(model_profiles=lambda: [{"model_key": "online:w", "context_window": self.window}])
        app = SimpleNamespace(paths=SimpleNamespace(data_dir=Path(tmp.name)), config=config,
                              studio=SimpleNamespace(jobs=self.jobs))
        self.writer = WriterService(app)
        self.novel = NovelService(app)
        self.service = WritingService(self.writer, self.novel, self.jobs)
        self.module = "writer"
        self.book = ""

    def call(self, op, *, expected=200, **fields):
        data = {"module": self.module, "book_id": self.book, "op": op, "request_key": uuid4().hex, **fields}
        result, status = self.service.api(data)
        self.assertEqual(status, expected, result)
        return result

    def create(self, kind="prose", **fields):
        self.module = "writer" if kind == "prose" else "novel"
        result = self.call("create", kind=kind, idea="雨夜送单", genre="悬疑", **fields)
        self.book = result["book_id"]
        return self.call("get")

    def change(self, op, **fields):
        revision = self.call("get")["revision"]
        return self.call(op, revision=revision, **fields)

    def start(self, action, **fields):
        return self.change("generate", action=action, model_key="online:w", model_name="sample", **fields)

    def finish(self, raw, status="done"):
        row = self.jobs.rows[next(reversed(self.jobs.rows))]
        row.update(result=raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False), status=status)
        self.service.finished(row["id"])
        return self.call("get")

    def generate(self, action, result, **fields):
        self.start(action, **fields)
        view = self.finish(result)
        self.assertIsNone(view["job"])
        return view["candidates"][-1]

    def adopt(self, row, **fields):
        self.change("adopt", candidate=row["id"], **fields)
        return self.call("get")

    def test_creation_retry_one_request_and_explicit_adoption(self):
        req = dict(kind="prose", idea="想法", request_key="same")
        book = self.call("create", **req)
        self.assertEqual(self.call("create", **req), book)
        self.book = book["book_id"]
        revision = self.call("get")["revision"]
        payload = dict(action="proposal", model_key="online:w", model_name="sample", request_key="one", revision=revision)
        self.call("generate", **payload)
        self.call("generate", **payload)
        self.assertEqual(len(self.jobs.rows), 1)
        proposal = {"title": "昨日订单", "summary": "送错了时间", "selling": "一张收据", "dilemma": "不能签收", "direction": "回家"}
        view = self.finish(proposal)
        self.assertIsNone(view["proposal"])
        row = view["candidates"][0]
        self.call("adopt", candidate=row["id"], revision=revision, request_key="adopt")
        self.call("adopt", candidate=row["id"], revision=revision, request_key="adopt")
        view = self.call("get")
        self.assertEqual(view["idea"], "想法")
        self.assertEqual(view["title"], "昨日订单")
        self.assertEqual(view["setup"]["version"], 2)
        self.assertEqual(len(self.jobs.rows), 1)

    def test_preserve_trial_exactly_and_real_second_chapter_pipeline(self):
        self.create()
        first = " 雨停了🌧️\r\n\r\n小票还热着。\n"
        trial = self.generate("trial", first)
        self.assertFalse(self.call("get")["chapters"])
        self.assertFalse(self.adopt(trial)["chapters"])
        outline = self.generate("outline", "第一卷的冲突与结局")
        self.assertIn("小票还热着", self.jobs.rows["st-1"]["input"]["content"])
        self.adopt(outline)
        plan = self.generate("directory", {"chapters": [{"no": i, "title": f"章{i}", "beat": "线索"} for i in (1, 2)]}, count=2)
        view = self.adopt(plan)
        self.assertEqual([c["no"] for c in view["chapters"]], [1, 2])
        chapter = self.writer.store.get_chapter(self.book, 1)
        self.assertEqual(chapter["content"], first)
        self.assertEqual(len(chapter["versions"]), 1)
        self.assertEqual(len(self.jobs.rows), 3)
        another = self.generate("trial", "另一份开篇")
        self.change("adopt", candidate=another["id"], expected=400)
        self.assertEqual(self.writer.store.get_chapter(self.book, 1)["content"], first)
        self.writer.pipeline.start_pipeline(self.book, kind="chapter", chapter_no=2, model_key="online:w", model_name="sample")
        self.writer.pipeline.tick()
        self.assertIn("小票还热着", self.jobs.rows["st-4"]["input"]["content"])

    def test_writer_selection_rejects_changed_base_and_keeps_candidate(self):
        self.create()
        store = self.writer.store
        store.append_chapters(self.book, [{"no": 1, "title": "夜"}])
        store.save_chapter_version(self.book, 1, content="甲乙丙")
        self.start("rewrite", target="1", range=[1, 2], note="改对白")
        store.save_chapter_version(self.book, 1, content="甲新丙")
        row = self.finish("候选")["candidates"][-1]
        self.change("adopt", candidate=row["id"], expected=409)
        self.assertEqual(store.get_chapter(self.book, 1)["content"], "甲新丙")
        self.assertEqual(self.call("get")["candidates"][-1]["raw"], "候选")
        self.adopt(self.generate("rewrite", "乙", target="1", range=[1, 2], note="还原"))
        self.assertEqual(store.get_chapter(self.book, 1)["content"], "甲乙丙")

    def test_import_rewrite_history_and_scene_splitting(self):
        raw = "🚲前一句\r\n改这句。\r\n后一句  "
        view = self.create("imported", raw=raw)
        ep = view["episodes"][0]
        target, sid = ep["id"], episodes.current(ep)[0]["id"]
        before = ep["current"]
        a = raw.index("改")
        row = self.generate("rewrite", "再见", target=target, scene=sid, range=[a, a + 3], note="压缩")
        self.assertEqual(episodes.content(self.call("get")["episodes"][0]), raw)
        view = self.adopt(row)
        self.assertEqual(episodes.content(view["episodes"][0]), raw.replace("改这句", "再见"))
        self.change("select", target=target, version=before)
        self.assertEqual(episodes.content(self.call("get")["episodes"][0]), raw)
        self.change("split_scene", target=target, scene=sid, offset=a)
        ep = self.call("get")["episodes"][0]
        self.assertEqual(episodes.content(ep), raw)
        self.assertEqual(len(episodes.current(ep)), 2)
        self.assertEqual(len(ep["versions"]), 3)

    @staticmethod
    def plans(start, end, refs=None):
        return {"episodes": [{"no": i, "title": f"第{i}件证物", "opening": f"开头{i}", "ending": f"结局{i}",
                              "events": "送达", "cuts": "无", "added": "无", "refs": refs or []} for i in range(start, end + 1)]}

    def test_six_episode_rewrite_lock_reorder_merge(self):
        self.create("original", count=6)
        self.assertEqual(self.novel.store.get_book(self.book)["chapters"], [])
        view = self.adopt(self.generate("episodes", self.plans(1, 6)))
        before = copy.deepcopy(view["episodes"])
        target = before[2]["id"]
        data = self.plans(3, 3)
        data["episodes"][0]["ending"] = "证人缺席"
        view = self.adopt(self.generate("replan", data, target=target, note="换结尾"))
        self.assertIn("证人缺席", view["episodes"][2]["plan"])
        for i in [0, 1, 3, 4, 5]:
            self.assertEqual(view["episodes"][i], before[i])
        self.adopt(self.generate("script", "第1场 雨中\n第一句\n第2场 夜\n第二句", target=target))
        self.change("lock", target=target)
        self.start("script", target=target, expected=400)
        self.change("restructure", operation="move", target=before[0]["id"], to=4, confirm=True, expected=400)
        self.change("lock", target=target)
        preview = self.change("restructure", operation="move", target=target, to=2)
        self.assertTrue(preview["impact"])
        self.assertEqual(self.call("get")["episodes"][2]["id"], target)
        self.change("restructure", operation="move", target=target, to=2, confirm=True)
        self.assertIn("第二句", episodes.content(self.call("get")["episodes"][1]))
        self.change("restructure", operation="merge", target=before[0]["id"], confirm=True)
        self.assertIn("第二句", episodes.content(self.call("get")["episodes"][0]))

    def test_selected_writer_versions_are_frozen_and_never_write_back(self):
        self.create()
        novel = self.book
        store = self.writer.store
        store.append_chapters(novel, [{"no": i, "title": f"线索{i}"} for i in (1, 2, 3)])
        for n, raw in enumerate(["甲原文", "乙原文", "未选原文"], 1):
            store.save_chapter_version(novel, n, content=raw)
        source = {"module": "writer", "book_id": novel, "ids": [1, 2]}
        frozen = self.call("source", source=source)
        self.create("adaptation", source=source, fingerprint=frozen["fingerprint"], count=1)
        store.save_chapter_version(novel, 1, content="后来修改")
        self.assertTrue(self.call("check_source")["changed"])
        self.start("episodes")
        raw = self.jobs.rows["st-0"]["input"]["content"]
        self.assertIn("甲原文", raw)
        self.assertNotIn("未选原文", raw)
        self.assertNotIn("后来修改", raw)
        view = self.finish(self.plans(1, 1, [3]))
        self.assertEqual(view["job"]["status"], "failed")
        self.assertFalse(view["episodes"])
        self.change("correct", key=view["job"]["key"], raw=json.dumps(self.plans(1, 1, [1, 2])))
        self.adopt(self.call("get")["candidates"][-1])
        self.assertEqual(store.get_chapter(novel, 1)["content"], "后来修改")

    def test_twenty_chapters_batch_interruption_retry_and_late_cancel(self):
        self.window = 8192
        source = {"module": "paste", "text": "\n".join(f"第{i}章 证据\n" + "原文" * 410 for i in range(1, 22)),
                  "ids": list(range(1, 21))}
        info = self.call("source", source=source)
        self.create("adaptation", count=10, source=source, fingerprint=info["fingerprint"])
        self.start("episodes")
        self.assertIn("第1章", self.jobs.rows["st-0"]["input"]["content"])
        progress = self.finish("第一批")
        self.assertEqual(progress["job"]["done"], 1)
        progress = self.finish("", status="failed")
        self.change("retry", key=progress["job"]["key"])
        self.assertEqual(self.jobs.rows["st-2"]["input"]["content"], self.jobs.rows["st-1"]["input"]["content"])
        while self.call("get")["job"]["label"] == "整理原文":
            self.finish("原文出处")
        first = self.finish(self.plans(1, 6, [1]))
        self.assertEqual(len(first["job"]["plans"]), 6)
        failed = self.finish("", status="failed")
        self.change("retry", key=failed["job"]["key"])
        view = self.finish(self.plans(7, 10, [20]))
        self.assertEqual(len(self.adopt(view["candidates"][-1])["episodes"]), 10)
        self.start("proposal")
        job = self.call("get")["job"]
        self.change("cancel", key=job["key"])
        self.assertEqual(self.finish("迟到")["job"]["status"], "cancelled")
        self.assertEqual(len(self.call("get")["candidates"]), 1)

    def test_two_devices_cannot_adopt_over_new_candidate_or_scene(self):
        view = self.create("imported", raw="一段对白")
        ep = view["episodes"][0]
        row = self.generate("rewrite", "改稿", target=ep["id"], note="精简")
        self.change("draft", candidate=row["id"], raw="另一台设备修改的候选")
        self.change("adopt", candidate=row["id"], raw="过期草稿", expected=409)
        self.change("body", target=ep["id"], raw="另一台设备的正文")
        self.call("body", target=ep["id"], revision=view["revision"], raw="过期正文", expected=409)
        self.change("adopt", candidate=row["id"], candidate_revision=1, expected=409)
        current = self.call("get")
        self.assertEqual(episodes.content(current["episodes"][0]), "另一台设备的正文")
        self.assertEqual(current["candidates"][0]["raw"], "另一台设备修改的候选")

    def test_export_preserves_newlines_and_isolates_selected_episode(self):
        raw = "第1集 订单\r\n第1场\r\n甲\r\n第2集 小票\r\n第1场\r\n乙\r\n"
        view = self.create("imported", raw=raw)
        self.assertEqual(self.change("export")["text"], raw)
        chosen = view["episodes"][1]["id"]
        result = self.change("export", target=chosen, local_file=True)
        self.assertEqual(Path(result["path"]).read_bytes(), raw[raw.index("第2集"):].encode())
        self.assertNotEqual(self.change("export", target=chosen, local_file=True)["path"], result["path"])

    def test_fenced_proposal_is_editable_invalid_json_cannot_break_draft(self):
        self.create()
        proposal = {"title": "稿子", "summary": "简介", "selling": "看点", "dilemma": "难处", "direction": "走向"}
        row = self.generate("proposal", "```json\n" + json.dumps(proposal) + "\n```")
        self.assertEqual(json.loads(row["raw"]), proposal)
        self.change("draft", candidate=row["id"], raw="not json", expected=400)
        self.assertEqual(self.call("get")["candidates"][-1]["raw"], row["raw"])

    def test_review_needs_real_quote_and_source_range_conflict(self):
        with self.assertRaises(ValueError):
            sources.check_range("把前二十章改成十集", [1, 2])
        ep = self.create("imported", raw="原稿")["episodes"][0]
        self.start("review", target=ep["id"])
        view = self.finish({"issues": [{"quote": "编造", "reason": "理由"}]})
        self.assertEqual(view["job"]["status"], "failed")
        self.assertEqual(episodes.content(view["episodes"][0]), "原稿")
