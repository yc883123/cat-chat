# -*- coding: utf-8 -*-
"""拆书匠结构化输出、空结果自动重试与业务校验待处理链的守门测试。

覆盖计划 `docs/plans/2026-12-02-拆书匠结构化输出与空结果续接修复计划.md`：

- JSON 模式只在要素/大纲/剧本可用，任务开始时冻结，旧任务按自由文本；
- 严格 schema 校验（重复键、坏 JSON、字段缺失、来源章节约束）；
- 校验通过后转成既有标准文本，版本记录带 output_mode/schema_version；
- TXT 完整但业务结构不合格时不写版本，修正稿仍需服务端校验；
- 自由文本模式忽略浏览器上传正文，原有语义不变；
- 零确认空结果有限自动重试并持久化已用次数；partial 不走自动重试。

边界：不连真实供应商；模型用本地替身。
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from naiba.novel import prompts, schema  # noqa: E402
from naiba.novel.service import (  # noqa: E402
    NovelConflictError, NovelService, NovelServiceError,
)
from naiba.studio.model_identity import configured_identity  # noqa: E402
from naiba.studio.runner import NOVEL_EMPTY_AUTO_RETRIES, StudioRunner  # noqa: E402
from naiba.studio.store import StudioStore  # noqa: E402

from tests.studio_result_fixture import (  # noqa: E402
    complete_result_reply, write_result_reply,
)

ELEMENTS_JSON = json.dumps({
    "characters": [{"name": "沈砚", "identity": "书生", "traits": ["谨慎"],
                    "actions": "夜探老宅"}],
    "scenes": [{"name": "老宅书房", "chapters": "第1章", "function": "揭示线索"}],
    "props": [{"name": "无名信", "chapters": "第1章", "function": "推动调查"}],
}, ensure_ascii=False)

OUTLINE_JSON = json.dumps({
    "acts": [
        {"act": 1, "title": "建置", "points": ["a", "b", "c"]},
        {"act": 2, "title": "对抗", "points": [], "uncovered": True},
        {"act": 3, "title": "结局", "points": ["d", "e", "f"]},
    ],
}, ensure_ascii=False)

SCRIPT_JSON = json.dumps({
    "scenes": [{"head": "INT. 老宅书房 - 夜", "lines": [
        {"type": "action", "text": "沈砚推门而入。"},
        {"type": "dialogue", "speaker": "沈砚", "text": "谁来过这里？"},
    ]}],
}, ensure_ascii=False)


class SchemaValidationTests(unittest.TestCase):
    def test_elements_valid_converts_to_existing_text_shape(self):
        parsed = schema.validate_stage_json("elements", ELEMENTS_JSON, allowed_chapters={1, 2})
        canonical = parsed["canonical_text"]
        self.assertIn("## 人物", canonical)
        self.assertIn("· 沈砚｜身份：书生", canonical)
        self.assertEqual(parsed["counts"], {"characters": 1, "scenes": 1, "props": 1})
        # 既有要素拆分器仍能识别标准文本，不需要第二套数据模型。
        from naiba.novel.service import _split_elements
        buckets = _split_elements(canonical)
        self.assertEqual(buckets["characters"], ["沈砚｜身份：书生｜性格：谨慎｜本批行为：夜探老宅"])

    def test_code_fence_is_tolerated_but_inner_json_is_strict(self):
        fenced = f"```json\n{ELEMENTS_JSON}\n```"
        self.assertTrue(schema.validate_stage_json("elements", fenced)["canonical_text"])
        with self.assertRaises(schema.NovelContentInvalid) as ctx:
            schema.validate_stage_json("elements", "```json\n{\"characters\":[")
        self.assertEqual(ctx.exception.issues[0]["code"], "format")

    def test_duplicate_keys_are_rejected(self):
        text = '{"characters":[{"name":"甲","name":"乙","identity":"","traits":[],"actions":""}],' \
               '"scenes":[],"props":[]}'
        with self.assertRaises(schema.NovelContentInvalid) as ctx:
            schema.validate_stage_json("elements", text)
        self.assertEqual(ctx.exception.issues[0]["code"], "duplicate_key")

    def test_missing_and_unknown_fields_are_reported_with_paths(self):
        text = '{"characters":[{"name":"甲","actions":"x"}],"scenes":[],"props":[],"extra":1}'
        with self.assertRaises(schema.NovelContentInvalid) as ctx:
            schema.validate_stage_json("elements", text)
        paths = {issue["path"] for issue in ctx.exception.issues}
        self.assertIn("$.extra", paths)
        self.assertIn("characters[0].traits", paths)

    def test_bullet_items_containing_section_words_are_not_headings(self):
        """「· 人物：沈砚」是条目，不是分类标题（否则人物分类会被整段吞掉）。"""
        from naiba.novel.service import _split_elements
        buckets = _split_elements(
            "## 人物\n· 人物：沈砚\n· 场景：老周\n## 场景\n· 老宅书房\n## 道具\n· 信"
        )
        self.assertEqual(buckets["characters"], ["人物：沈砚", "场景：老周"])
        self.assertEqual(buckets["scenes"], ["老宅书房"])
        self.assertEqual(buckets["props"], ["信"])

    def test_source_chapter_outside_material_is_rejected(self):
        text = json.dumps({
            "characters": [],
            "scenes": [{"name": "别处", "chapters": "第9章", "function": "x"}],
            "props": [],
        }, ensure_ascii=False)
        with self.assertRaises(schema.NovelContentInvalid) as ctx:
            schema.validate_stage_json("elements", text, allowed_chapters={1, 2})
        self.assertTrue(any(issue["code"] == "source" for issue in ctx.exception.issues))

    def test_outline_requires_three_ordered_acts(self):
        bad = json.dumps({"acts": [
            {"act": 2, "title": "对抗", "points": ["a"]},
            {"act": 1, "title": "建置", "points": ["b"]},
            {"act": 3, "title": "结局", "points": ["c"]},
        ]}, ensure_ascii=False)
        with self.assertRaises(schema.NovelContentInvalid) as ctx:
            schema.validate_stage_json("outline", bad)
        self.assertTrue(any(issue["code"] == "order" for issue in ctx.exception.issues))

    def test_outline_uncovered_act_and_canonical_text(self):
        parsed = schema.validate_stage_json("outline", OUTLINE_JSON)
        self.assertIn("## 第二幕 对抗", parsed["canonical_text"])
        self.assertIn(schema.UNCOVERED_TEXT, parsed["canonical_text"])
        self.assertEqual(parsed["counts"], {"acts": 3, "points": 6})

    def test_outline_contest_requires_uncovered_flag(self):
        text = json.dumps({"acts": [
            {"act": 1, "title": "建置", "points": []},
            {"act": 2, "title": "对抗", "points": ["a", "b", "c"]},
            {"act": 3, "title": "结局", "points": ["d", "e", "f"]},
        ]}, ensure_ascii=False)
        with self.assertRaises(schema.NovelContentInvalid) as ctx:
            schema.validate_stage_json("outline", text)
        self.assertTrue(any(issue["code"] == "too_few" for issue in ctx.exception.issues))

    def test_script_scene_head_and_dialogue_shape(self):
        parsed = schema.validate_stage_json("script", SCRIPT_JSON)
        self.assertEqual(parsed["canonical_text"],
                         "INT. 老宅书房 - 夜\n沈砚推门而入。\n沈砚\n谁来过这里？")
        self.assertEqual(parsed["counts"], {"scenes": 1, "lines": 2})
        bad = json.dumps({"scenes": [{"head": "第一场 老宅", "lines": [
            {"type": "dialogue", "text": "没有人物名"},
        ]}]}, ensure_ascii=False)
        with self.assertRaises(schema.NovelContentInvalid) as ctx:
            schema.validate_stage_json("script", bad)
        paths = {issue["path"] for issue in ctx.exception.issues}
        self.assertIn("scenes[0].head", paths)
        self.assertIn("scenes[0].lines[0].speaker", paths)

    def test_json_stage_allowlist(self):
        self.assertEqual(schema.resolve_output_mode("elements", "json"), "json")
        self.assertEqual(schema.resolve_output_mode("elements", ""), "text")
        for stage in ("adapt", "storyboard"):
            with self.assertRaises(schema.OutputModeError):
                schema.resolve_output_mode(stage, "json")
        with self.assertRaises(schema.OutputModeError):
            schema.resolve_output_mode("elements", "yaml")


class PromptModeTests(unittest.TestCase):
    def _chapters(self):
        return [{"i": 1, "title": "第一章", "content": "正文" * 100}]

    def test_json_instruction_only_in_json_mode(self):
        text = prompts.build_stage_content(
            stage="elements", book_title="书", chapters=self._chapters(),
            chapter_ids=[1], summaries={},
        )["content"]
        self.assertNotIn("结构化字段输出", text)
        json_text = prompts.build_stage_content(
            stage="elements", book_title="书", chapters=self._chapters(),
            chapter_ids=[1], summaries={}, output_mode="json",
        )["content"]
        self.assertIn("结构化字段输出", json_text)
        self.assertIn("\"characters\"", json_text)

    def test_continue_outline_relaxes_point_count_hint(self):
        text = prompts.build_stage_content(
            stage="outline", book_title="书", chapters=self._chapters(),
            chapter_ids=[1], summaries={}, output_mode="json",
            continue_outline="## 第一幕 建置\n- 旧要点",
        )["content"]
        self.assertIn("已写好的幕原样保留", text)


# ---------------------------------------------------------------- service


class _Jobs:
    def __init__(self):
        self.submitted: list[dict] = []
        self.tasks: dict[str, dict] = {}
        self.texts: dict[str, str] = {}

    def submit(self, input_data):
        task = {
            "id": f"st-novel-{len(self.submitted) + 1:04d}",
            "status": "queued",
            "input": dict(input_data),
        }
        self.submitted.append(input_data)
        self.tasks[task["id"]] = task
        return task

    def task(self, task_id):
        return self.tasks.get(task_id)

    def result_text(self, task_id, require_final=True):
        return self.texts.get(task_id, "")

    def seed(self, task_id, *, text, stage="elements", output_mode="json",
             book_id="", chapter_ids=(1, 2), done=True):
        payload = {
            "book_id": book_id, "stage": stage, "chapter_ids": list(chapter_ids),
            "manuscripts": {str(n): "" for n in chapter_ids},
            "output_mode": output_mode,
            "schema_version": schema.SCHEMA_VERSION if output_mode == "json" else 0,
            "sources": {},
        }
        self.tasks[task_id] = {
            "id": task_id, "status": "done" if done else "running",
            "input": {"novel": payload, "user_request": ""},
            "result_artifact": {"schema_version": 1, "status": "final", "chars": len(text)},
            "logical_generation_id": task_id,
        }
        self.texts[task_id] = text
        return task_id


class _Config:
    def model_profiles(self):
        return [{"model_key": "online:probe", "model": "probe-default", "context_window": 0}]

    def profile(self, key):
        return {"kind": "online", "provider_id": "probe", "model": "probe-default",
                "base_url": "https://fixture.invalid/v1", "request_format": "openai_chat"}


class _Studio:
    def __init__(self):
        self.jobs = _Jobs()


class _App:
    def __init__(self, data_dir):
        self.paths = type("Paths", (), {"data_dir": data_dir})()
        self.config = _Config()
        self.studio = _Studio()


def _book_text(chapters=3, body="原文正文内容。" * 50):
    return "".join(f"第{i}章 标题{i}\n{body}\n" for i in range(1, chapters + 1))


class ServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.app = _App(self.root)
        self.service = NovelService(self.app)
        staged = self.service.store.stage_import(
            filename="书.txt", data=_book_text(3).encode("utf-8"), max_len=6000,
        )
        self.book = self.service.store.create_book(
            import_id=staged["import_id"], picked=[1, 2, 3], title="长夜灯",
        )
        self.book_id = self.book["id"]

    def _submit(self, **overrides):
        body = {
            "book_id": self.book_id, "stage": "elements", "chapter_ids": [1, 2],
            "model_key": "online:probe", "model_name": "probe-default",
        }
        body.update(overrides)
        return self.service.api_stage(body)


class StageModeFreezeTests(ServiceTestCase):
    def test_json_mode_is_frozen_in_task_snapshot(self):
        payload, status = self._submit(output_mode="json")
        self.assertEqual(status, 201)
        novel = payload["task"]["input"]["novel"]
        self.assertEqual(novel["output_mode"], "json")
        self.assertEqual(novel["schema_version"], schema.SCHEMA_VERSION)
        self.assertIn("结构化字段输出", payload["task"]["input"]["content"])
        self.assertEqual(payload["output_mode"], "json")

    def test_old_clients_default_to_text(self):
        payload, status = self._submit()
        self.assertEqual(status, 201)
        novel = payload["task"]["input"]["novel"]
        self.assertEqual(novel["output_mode"], "text")
        self.assertEqual(novel["schema_version"], 0)
        self.assertNotIn("结构化字段输出", payload["task"]["input"]["content"])

    def test_json_rejected_for_adapt_and_storyboard(self):
        payload, status = self._submit(stage="adapt", output_mode="json")
        self.assertEqual(status, 400)
        self.assertIn("只支持自由文本", payload["error"])
        payload, status = self._submit(stage="storyboard", output_mode="json")
        self.assertEqual(status, 400)

    def test_preview_reports_mode_without_writing(self):
        payload, status = self.service.api_stage_preview({
            "book_id": self.book_id, "stage": "outline", "chapter_ids": [1],
            "model_key": "online:probe", "output_mode": "json",
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["output_mode"], "json")
        self.assertEqual(payload["schema_version"], schema.SCHEMA_VERSION)
        self.assertEqual(self.app.studio.jobs.submitted, [])


class ApplyValidationTests(ServiceTestCase):
    def test_invalid_json_does_not_create_version(self):
        self.app.studio.jobs.seed(
            "st-bad", text='{"characters":[{"name":"甲"}],"scenes":[],"props":[]}',
            book_id=self.book_id,
        )
        payload, status = self.service.api_apply(self.book_id, {
            "stage": "elements", "task_id": "st-bad", "text": "ignored",
        })
        self.assertEqual(status, 422)
        self.assertTrue(payload["issues"])
        book = self.service.store.get_book(self.book_id)["book"]
        self.assertEqual(book["elements_versions"], [])

    def test_valid_json_saves_canonical_text_and_mode_metadata(self):
        self.app.studio.jobs.seed("st-ok", text=ELEMENTS_JSON, book_id=self.book_id)
        payload, status = self.service.api_apply(self.book_id, {
            "stage": "elements", "task_id": "st-ok", "text": ELEMENTS_JSON,
        })
        self.assertEqual(status, 200)
        book = payload["book"]
        self.assertIn("沈砚", book["elements"]["characters"][0])
        version = book["elements_versions"][-1]
        self.assertEqual(version["output_mode"], "json")
        self.assertEqual(version["schema_version"], schema.SCHEMA_VERSION)
        self.assertIn("## 人物", version["raw"])
        self.assertNotIn('"characters"', version["raw"])

    def test_corrected_draft_is_revalidated_and_saved(self):
        self.app.studio.jobs.seed("st-fix", text="{bad json", book_id=self.book_id)
        payload, status = self.service.api_apply(self.book_id, {
            "stage": "elements", "task_id": "st-fix", "text": ELEMENTS_JSON,
        })
        self.assertEqual(status, 200)
        self.assertTrue(payload["corrected"])
        self.assertIn("沈砚", payload["book"]["elements"]["characters"][0])

    def test_invalid_corrected_draft_keeps_original_and_no_version(self):
        self.app.studio.jobs.seed("st-fix2", text=ELEMENTS_JSON, book_id=self.book_id)
        payload, status = self.service.api_apply(self.book_id, {
            "stage": "elements", "task_id": "st-fix2", "text": '{"characters":[]}',
        })
        self.assertEqual(status, 422)
        book = self.service.store.get_book(self.book_id)["book"]
        self.assertEqual(book["elements_versions"], [])

    def test_text_mode_ignores_browser_supplied_text(self):
        self.app.studio.jobs.seed(
            "st-text", text="## 人物\n· 原文人物\n## 场景\n· 长桥\n## 道具\n· 信",
            output_mode="text", book_id=self.book_id,
        )
        payload, status = self.service.api_apply(self.book_id, {
            "stage": "elements", "task_id": "st-text",
            "text": "## 人物\n· 注入人物",
        })
        self.assertEqual(status, 200)
        book = payload["book"]
        self.assertEqual(book["elements"]["characters"], ["原文人物"])
        self.assertEqual(book["elements_versions"][-1]["output_mode"], "text")

    def test_outline_and_script_json_apply(self):
        self.app.studio.jobs.seed("st-outline", text=OUTLINE_JSON, stage="outline",
                                  book_id=self.book_id)
        payload, status = self.service.api_apply(self.book_id, {
            "stage": "outline", "task_id": "st-outline", "text": OUTLINE_JSON,
        })
        self.assertEqual(status, 200)
        self.assertIn("第二幕 对抗", payload["book"]["outline"])
        self.assertEqual(payload["book"]["outline_versions"][-1]["output_mode"], "json")

        self.app.studio.jobs.seed("st-script", text=SCRIPT_JSON, stage="script",
                                  book_id=self.book_id)
        payload, status = self.service.api_apply(self.book_id, {
            "stage": "script", "task_id": "st-script", "text": SCRIPT_JSON,
        })
        self.assertEqual(status, 200)
        self.assertTrue(payload["book"]["script_parsed"])
        scenes = payload["book"]["script"]
        self.assertEqual(scenes[0]["scene"], "INT. 老宅书房 - 夜")
        self.assertIn("谁来过这里？", scenes[0]["content"])

    def test_duplicate_task_still_rejected_after_canonicalization(self):
        self.app.studio.jobs.seed("st-dup", text=ELEMENTS_JSON, book_id=self.book_id)
        self.service.api_apply(self.book_id, {
            "stage": "elements", "task_id": "st-dup", "text": ELEMENTS_JSON,
        })
        payload, status = self.service.api_apply(self.book_id, {
            "stage": "elements", "task_id": "st-dup", "text": ELEMENTS_JSON,
        })
        self.assertEqual(status, 409)
        self.assertIn("已经保存过", payload["error"])


class ValidateContentTests(ServiceTestCase):
    def test_invalid_and_valid_reports(self):
        self.app.studio.jobs.seed("st-v1", text='{"characters":[]}', book_id=self.book_id)
        payload, status = self.service.api_validate_content(self.book_id, {
            "stage": "elements", "task_id": "st-v1",
        })
        self.assertEqual(status, 200)
        self.assertFalse(payload["valid"])
        self.assertTrue(payload["issues"])

        payload, status = self.service.api_validate_content(self.book_id, {
            "stage": "elements", "task_id": "st-v1", "draft": ELEMENTS_JSON,
        })
        self.assertEqual(status, 200)
        self.assertTrue(payload["valid"])
        self.assertEqual(payload["counts"]["characters"], 1)
        self.assertTrue(payload["corrected"])

    def test_text_mode_script_reports_unparsed_without_blocking(self):
        self.app.studio.jobs.seed("st-plain", text="只有正文，没有场景行。",
                                  stage="script", output_mode="text", book_id=self.book_id)
        payload, status = self.service.api_validate_content(self.book_id, {
            "stage": "script", "task_id": "st-plain",
        })
        self.assertEqual(status, 200)
        self.assertTrue(payload["valid"])
        self.assertFalse(payload["counts"]["scene_parsed"])
        self.assertTrue(payload["notes"])

    def test_foreign_task_is_rejected(self):
        self.app.studio.jobs.seed("st-other", text=ELEMENTS_JSON, book_id="book-elsewhere")
        payload, status = self.service.api_validate_content(self.book_id, {
            "stage": "elements", "task_id": "st-other",
        })
        self.assertEqual(status, 409)


# ---------------------------------------------------------------- runner


class _RunnerModels:
    """本地假模型：按调用序号决定「只回复」还是真正写 TXT。"""

    def __init__(self, script):
        self.script = list(script)
        self.calls: list[list[dict]] = []
        self.last_usage = {"input_tokens": 10, "output_tokens": 2}
        self.last_finish_reason = "stop"
        self.last_reasoning = ""

    def complete(self, profile, messages, options, event):
        self.calls.append(messages)
        index = len(self.calls)
        action = self.script[index - 1] if index - 1 < len(self.script) else "only_text"
        if callable(action):
            return action(messages, options, event)
        if action == "write":
            return write_result_reply(ELEMENTS_JSON)
        if action == "complete":
            reply = complete_result_reply(messages)
            if reply:
                return reply
            return write_result_reply(ELEMENTS_JSON)
        return "我想好了，但先不写文件。"


class _RunnerConfig:
    def profile(self, _key):
        return {"kind": "online", "model": "fixture", "context_window": 64000}

    def runtime_guard_options(self):
        return {}


def _runner_task(store, models, tmp_dir):
    app = SimpleNamespace(
        paths=SimpleNamespace(data_dir=Path(tmp_dir)),
        config=_RunnerConfig(), models=models,
    )
    runner = StudioRunner(app, store)
    return app, runner


def _novel_input(**extra):
    data = {
        "module": "novel", "content": "生成正文",
        "model_key": "online:test", "model_name": "fixture",
        "novel": {"book_id": "book-20261202-000000000001", "stage": "elements",
                  "chapter_ids": [1], "output_mode": "json", "schema_version": 1},
        **extra,
    }
    data["model_snapshot"] = configured_identity(data, _RunnerConfig().profile("online:test"))
    return data


class EmptyAutoRetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = StudioStore(Path(self.tmp.name))

    def _run(self, models):
        app, runner = _runner_task(self.store, models, self.tmp.name)
        self.addCleanup(runner.shutdown)
        task = self.store.create_task(_novel_input())
        runner._run_task(task["id"])
        return self.store.get_task(task["id"])

    def test_zero_body_retries_within_budget_then_fails_with_category(self):
        models = _RunnerModels([])  # 每次都只回复，不写 TXT
        result = self._run(models)
        # 每次尝试 = 初次请求 + 2 次协议纠正；共 3 次尝试。
        self.assertEqual(len(models.calls), 3 * (1 + 2))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["result_issue"], "incomplete")
        self.assertEqual(result["auto_retries_used"], NOVEL_EMPTY_AUTO_RETRIES)
        failure = result["result_failure"]
        self.assertEqual(failure["category"], "empty")
        self.assertEqual(failure["confirmed_chars"], 0)
        self.assertEqual(failure["auto_retries_used"], NOVEL_EMPTY_AUTO_RETRIES)
        self.assertEqual(failure["auto_retries_budget"], NOVEL_EMPTY_AUTO_RETRIES)
        self.assertGreaterEqual(failure["requests"], 3)

    def test_second_attempt_succeeds_and_keeps_single_task(self):
        models = _RunnerModels(["only_text", "only_text", "only_text", "write", "complete"])
        result = self._run(models)
        self.assertEqual(result["status"], "done", result["error"])
        self.assertEqual(len(models.calls), 5)
        self.assertEqual(result["auto_retries_used"], 1)
        self.assertEqual(result["result_failure"], {})
        self.assertEqual(self.store.artifacts.read(result, require_final=True)[0], ELEMENTS_JSON)

    def test_confirmed_partial_is_not_auto_retried(self):
        def write_then_stall(messages, options, event):
            if complete_result_reply(messages):
                return "我先说明一下思路。"
            return write_result_reply("已确认半篇")

        models = _RunnerModels([write_then_stall])
        result = self._run(models)
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result.get("auto_retries_used"))
        failure = result["result_failure"]
        self.assertEqual(failure["category"], "incomplete")
        self.assertGreater(failure["confirmed_chars"], 0)
        self.assertEqual(result["result_issue"], "incomplete")

    def test_generic_studio_task_keeps_original_retry_budget(self):
        models = _RunnerModels([])
        app, runner = _runner_task(self.store, models, self.tmp.name)
        self.addCleanup(runner.shutdown)
        # module=writer 有 TXT 契约但没有 input.novel：只走共享协议纠正。
        data = {"module": "writer", "content": "生成正文",
                "model_key": "online:test", "model_name": "fixture"}
        data["model_snapshot"] = configured_identity(data, _RunnerConfig().profile("online:test"))
        task = self.store.create_task(data)
        runner._run_task(task["id"])
        self.assertEqual(len(models.calls), 3)
        self.assertNotIn("auto_retries_used", self.store.get_task(task["id"]))


if __name__ == "__main__":
    unittest.main()
