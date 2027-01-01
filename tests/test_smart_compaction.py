"""智能整理：原话、不断链的工具组、前缀以及失败后的本地恢复。"""
import copy
import json
import threading
import unittest
from unittest.mock import Mock

from naiba.core.contracts import (
    EMERGENCY_COMPACTION_GENERATOR, NATIVE_COMPACTION_ITEM, NATIVE_COMPACTION_OPTION,
)
from naiba.core.exceptions import TaskCancelled
from naiba.core.history import build_model_history
from naiba.core.messages import strip_message_traces
from naiba.core.smart_compaction import AdaptiveCompactor, adaptive_settings, _retained_users
from naiba.core.trace_view import TraceMessages
from naiba.llm.protocols import ProtocolMixins, native_compaction_scope
from naiba.run.chat import ConversationRunMixin
from naiba.skills.agent import SkillAgent
from tests.test_compaction import _FakeApp, GOOD_SUMMARY


def row(role, text, key, **meta):
    return {"role": role, "content": text, "id": key, "metadata": meta}


class SmartCompactionTests(unittest.TestCase):
    def setUp(self):
        self.app = _FakeApp(reply=GOOD_SUMMARY)
        self.system = {"role": "system", "content": "固定指令"}
        self.options = {"tools": [{"name": "read_file"}], "stream": True}
        self.profile = {"id": "fixture", "model": "model", "context_window": 20000,
                        "base_url": "http://127.0.0.1:1", "request_format": "openai_chat"}
        self.rows = [row("user", "请核实，禁止改写文件。", "first"),
                     row("assistant", "旧" * 12800, "old"),
                     row("user", "只检查 A。", "amend"), row("assistant", "明白。", "ack"),
                     row("user", "继续", "current")]
        self.stop = threading.Event()
        self.events = []
        self.run = {"conversation_messages": self.rows, "conversation_id": "example", "input_message_id": "current"}
        self.mixin = ConversationRunMixin()
        self.mixin.app = self.app

    def prepare(self):
        offsets = {}
        history = build_model_history(self.rows, user_offsets=offsets)
        manager = AdaptiveCompactor(self.app, self.run, self.profile, adaptive_settings({"chat_mode": "smart"}, {}),
                                    offsets, self.events.append, self.stop, estimate=SkillAgent._replay_footprint_tokens,
                                    fixed_cost=SkillAgent._request_fixed_tokens, compact_trace=self.mixin._compact_current_trace)
        return manager, TraceMessages([self.system, *history], len(history) + 1)

    def compact(self, used=16500, budget=18000):
        manager, messages = self.prepare()
        return manager(messages, len(messages), 20000, budget, used, options=self.options)

    def install_marker(self):
        _, mid, meta = self.app.storage.calls[-1]
        target = next(r for r in self.rows if r["id"] == mid)
        target["metadata"].update(meta)
        return meta["compaction"]

    def test_modes_respect_legacy_and_explicit_professional_choice(self):
        self.assertIsNone(adaptive_settings({}, {}))
        self.assertIsNone(adaptive_settings({}, {"adaptive": True, "mode": "off"}))
        self.assertIsNone(adaptive_settings({"chat_mode": "pro"}, {"adaptive": True, "mode": "remind"}))
        self.assertEqual(adaptive_settings({}, {"adaptive": True, "threshold_percent": 61})["threshold_percent"], 61)
        self.assertEqual(adaptive_settings({"chat_mode": "smart"}, {"mode": "off"})["mode"], "auto")

    def test_low_pressure_costs_nothing_and_history_is_unchanged(self):
        before = copy.deepcopy(self.rows)
        self.assertEqual(self.compact(1200), {})
        self.assertFalse(self.app.models.calls)
        self.assertEqual(self.rows, before)

    def test_three_checkpoints_retain_user_words_and_continue_from_same_bytes(self):
        for cycle in range(3):
            original = build_model_history(self.rows)
            result = self.compact()
            sent = self.app.models.calls[-1]
            self.assertEqual(sent["options"]["tools"], self.options["tools"])
            self.assertEqual(sent["messages"][:-1], [self.system, *original[:len(sent["messages"]) - 2]])
            marker = self.install_marker()
            self.assertEqual(build_model_history(self.rows), result["history"])
            self.assertIn(self.rows[0]["content"], marker["retained_users"])
            for r in self.rows:
                if r["role"] == "user":
                    self.assertEqual([m["content"] for m in result["history"]].count(r["content"]), 1)
            self.assertNotIn("旧" * 500, str(result["history"]))
            self.assertEqual(self.rows[1]["content"], "旧" * 12800)
            self.run["input_message_id"] = f"u{cycle}"
            self.rows.extend([row("assistant", "新" * 12400, f"a{cycle}"),
                              row("user", f"补充 {cycle}", f"u{cycle}")])

    def test_native_result_scoped_to_model_and_private_to_host(self):
        self.profile.update(native_compaction=True, request_format="codex_responses")
        checkpoint = {"type": "compaction", "encrypted_content": "opaque-fixture"}
        def complete(profile, messages, options):
            options[NATIVE_COMPACTION_OPTION]["item"] = checkpoint
            self.app.models.last_usage = {"output_tokens": 600, "cached_tokens": 10}
            return ""
        self.app.models.complete = complete
        self.compact()
        marker = self.install_marker()
        replay = build_model_history(self.rows)
        self.assertIn("native_checkpoint", marker)
        self.assertTrue(any(NATIVE_COMPACTION_ITEM in m for m in replay))
        wire = ProtocolMixins._responses_input(replay, compaction_scope=native_compaction_scope(self.profile))
        self.assertIn(checkpoint, wire)
        for changed in ({"model": "another"}, {"id": "other"}, {"native_compaction": False}):
            scope = native_compaction_scope({**self.profile, **changed})
            self.assertNotIn("opaque-fixture", str(ProtocolMixins._responses_input(replay, compaction_scope=scope)))
        public = copy.deepcopy(self.rows)
        strip_message_traces(public)
        self.assertNotIn("opaque-fixture", str(public))
        self.assertNotIn("retained_users", str(public))
        self.assertIn("opaque-fixture", str(self.rows))

    def test_invalid_native_falls_back_without_installing_provider_actions(self):
        self.profile.update(native_compaction=True, request_format="codex_responses")
        self.app.models.script = ['{"tool":"write_file"}', GOOD_SUMMARY]
        history = self.compact()["history"]
        self.assertNotIn("write_file", str(history))
        self.assertNotIn("native_checkpoint", self.install_marker())
        self.assertEqual(len(self.app.models.calls), 2)

    def test_local_recovery_after_failed_requests_and_concurrent_cancellation(self):
        self.app.models.raises = RuntimeError("offline")
        self.compact(used=20000)
        marker = self.install_marker()
        self.assertEqual(marker["generator"], EMERGENCY_COMPACTION_GENERATOR)
        self.assertIn(self.rows[0]["content"], marker["retained_users"])
        self.assertLessEqual(len(self.app.models.calls), 3)
        self.stop.set()
        with self.assertRaises(TaskCancelled):
            self.compact()
        self.assertEqual(len(self.app.storage.calls), 1)

    def test_no_loss_on_early_failure_then_emergency_keeps_long_request_and_denial(self):
        long_request = "首要要求，未经我同意不能提交。" * 160
        self.rows[0]["content"] = long_request
        self.rows[1]["content"] += "\n该动作未执行：你在确认卡上选择了「拒绝」。"
        self.app.models.raises = RuntimeError("offline")
        manager, messages = self.prepare()
        self.assertEqual(manager(messages, len(messages), 20000, 18000, 16500, options=self.options), {})
        self.assertFalse(self.app.storage.calls)
        sent = len(self.app.models.calls)
        result = manager(messages, len(messages), 20000, 18000, 20000, options=self.options)
        self.assertEqual(len(self.app.models.calls), sent)
        self.assertIn(long_request, [item["content"] for item in result["history"]])
        self.assertIn("未获批准", self.install_marker()["summary"])

    def test_cancelled_dispatch_is_accounted_without_committing(self):
        self.app.record_compaction_usage = Mock()
        def cancelled(*args):
            self.app.models.last_diagnostics = {"network_send_count": 1}
            raise TaskCancelled("任务已取消")
        self.app.models.complete = cancelled
        with self.assertRaises(TaskCancelled):
            self.compact()
        self.assertFalse(self.app.storage.calls)
        attempt, = self.app.record_compaction_usage.call_args.kwargs["attempts"]
        self.assertEqual((attempt["reason"], attempt["network_send_count"]), ("cancelled", 1))

    def test_if_user_input_alone_is_over_budget_do_not_install_a_lossy_local_marker(self):
        self.app.models.raises = RuntimeError("offline")
        self.rows[0]["content"] = "仅允许读取。" * 5000
        self.assertEqual(self.compact(used=20000), {})
        self.assertFalse(self.app.storage.calls)

    def test_does_not_recover_hidden_or_reset_user_rows(self):
        self.rows.insert(1, row("session", "", "reset", session_start=True))
        self.rows.insert(2, row("user", "隐藏", "hidden", hidden=True))
        self.rows.insert(3, row("user", "勿插入", "pending", interjection=True))
        self.rows.insert(4, row("user", "程序结果", "internal", job_wait_source={"id": "job"}))
        self.assertEqual(_retained_users(self.rows, 2000), ["只检查 A。", "继续"])

    def test_dont_commit_if_no_gain_or_storage_rejected(self):
        self.app.storage.ok = False
        self.assertEqual(self.compact(), {})
        self.assertEqual(self.events[-1]["reason"], "marker_write_failed")
        self.rows[1]["content"] = "很短"
        self.assertEqual(self.compact(), {})
        self.assertEqual(len(self.app.models.calls), 1)

    def test_persisted_smart_run_compacts_before_first_request_and_after_restart(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from naiba.app import NaibaChatApp
        from naiba.paths import PathContext
        from naiba.storage.store import ChatStorage
        from naiba.core.compaction import SUMMARIZE_INSTRUCTION

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        paths = PathContext.local(root, root / "config.json")
        self.enterContext(patch("naiba.net.open", side_effect=AssertionError("禁止联网")))
        app = NaibaChatApp(paths=paths)
        self.addCleanup(app.stop)
        app.config.data["providers"] = [{**self.profile, "kind": "online", "name": "测试模型",
                                         "context_window": 64000, "max_output_tokens": 2048, "supports_images": False}]
        conv, status = app.api_create_conversation({"chat_mode": "smart", "model_key": "online:fixture",
                                                    "model_name": "model"})
        self.assertEqual(status, 201, conv)
        cid = conv["id"]
        app.storage.set_conversation_chat_supports_images(cid, False)
        sent = []

        def complete(profile, messages, options, *_):
            sent.append((list(messages), options["tools"]))
            app.models.last_usage = {"input_tokens": 11000, "output_tokens": 140, "cached_tokens": 9856}
            return GOOD_SUMMARY if messages[-1]["content"].startswith(SUMMARIZE_INSTRUCTION) else "本轮已核对。"

        app.models.complete = complete
        requirements = []
        for cycle in range(3):
            text = f"第 {cycle} 次修正：只读，不发送。"
            requirements.append(text)
            app.storage.add_message(cid, "user", text)
            app.storage.add_message(cid, "assistant", "较早的执行信息" * 3200, {
                "usage": {"input_tokens": 54500, "output_tokens": 1000, "context_limit": 64000},
            })
            run_id = app.runs.submit_chat({"conversation_id": cid, "message": f"继续 {cycle}"})["id"]
            with app.runs._lock:
                worker = app.runs._threads.get(run_id)
            if worker:
                worker.join(20)
                self.assertFalse(worker.is_alive())
            task = app.storage.get_background_task(run_id)
            self.assertEqual(task["status"], "completed", task.get("error"))
            self.assertEqual(len(sent), 2 * (cycle + 1))
            summary, normal = sent[-2:]
            self.assertEqual(summary[0][0], normal[0][0])
            self.assertEqual(summary[1], normal[1])
            self.assertEqual(normal[1], sent[0][1])
            self.assertEqual(normal[0][-1]["content"], f"继续 {cycle}")
            self.assertIn("skill_search", {s["name"] for s in normal[1]})
            reopened = ChatStorage(paths.data_dir / "chat.db").get_conversation(cid)
            replay = build_model_history(reopened["messages"])
            self.assertEqual(replay[:len(normal[0]) - 1], normal[0][1:])
            for requirement in requirements:
                self.assertEqual([msg["content"] for msg in replay].count(requirement), 1)
        markers = [r for r in reopened["messages"] if r["metadata"].get("compaction")]
        self.assertEqual(len(markers), 3)
        self.assertTrue(app.storage.clear_compaction_marker(markers[-1]["id"]))
        restored = build_model_history(app.storage.get_conversation(cid)["messages"])
        self.assertIn("较早的执行信息" * 100, str(restored))

    def test_inflight_compaction_keeps_recent_pairs_and_job_identity(self):
        self.app.models.raises = RuntimeError("offline")
        self.app.storage.save_context_checkpoint = Mock()
        self.rows[:] = self.rows[-1:]
        manager, messages = self.prepare()
        for i in range(5):
            messages.append({"role": "assistant", "tool_calls": [{"name": "job_status", "id": str(i)}]})
            messages.append({"role": "tool", "tool_call_id": str(i), "content": json.dumps(
                {"job_id": f"job-{i}", "status": "running", "text": "x" * 5000})})
        result = manager(messages, messages.trace_start, 20000, 18000, 20000, options=self.options)
        self.assertEqual(result["trace"][-4:], messages[-4:])
        self.assertIn("job-0", result["trace"][0]["content"])
        self.assertEqual(len(messages.trace), 10)
        self.assertEqual(result["trace_info"]["generator"], EMERGENCY_COMPACTION_GENERATOR)
