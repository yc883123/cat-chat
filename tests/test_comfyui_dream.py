# -*- coding: utf-8 -*-
"""移除造梦机助手后仍需兼容的原生任务、批次、历史通知和总管适配。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from naiba.comfyui import client  # noqa: E402
from naiba.comfyui.batches import ComfyUIBatchError, ComfyUIBatchManager  # noqa: E402
from naiba.comfyui.jobs import ComfyUIJobManager  # noqa: E402
from naiba.comfyui.runner import ComfyUIRunner  # noqa: E402
from naiba.comfyui.store import ComfyUIStore  # noqa: E402
from naiba.run import job_waits  # noqa: E402

WORKFLOW_ID = "cw-native0001"


class NativeTaskHarness(unittest.TestCase):
    """公共桩：临时数据目录 + 工作流库 + 断网探活。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.app = SimpleNamespace(
            paths=SimpleNamespace(data_dir=self.root, public_dir=self.root),
            config=SimpleNamespace(data={"comfyui_url": "http://127.0.0.1:8188"}),
            storage=None,
        )
        self.store = ComfyUIStore(self.root)
        self.runner = ComfyUIRunner(self.app, self.store)
        self.jobs = ComfyUIJobManager(self.app, self.store, self.runner)
        self.batches = ComfyUIBatchManager(self.app, self.store, self.jobs)
        self.params = [
            {"node_id": "5", "field_name": "text", "field_type": "text",
             "control": "multiline", "role": "positive_prompt", "label": "正文"},
            {"node_id": "5", "field_name": "seed", "field_type": "seed", "label": "种子"},
            {"node_id": "6", "field_name": "width", "field_type": "number",
             "default": 832, "role": "resolution", "label": "宽"},
            {"node_id": "6", "field_name": "height", "field_type": "number",
             "default": 1216, "role": "resolution", "label": "高"},
        ]
        self.prompt = {
            "5": {"class_type": "FakePrompt", "inputs": {"text": "hello", "seed": -1}},
            "6": {"class_type": "EmptyLatentImage", "inputs": {"width": 832, "height": 1216}},
        }
        self.store.save_workflow({"id": WORKFLOW_ID, "name": "对话测试流", "prompt": self.prompt,
                                  "params": self.params})
        self.app.comfyui = SimpleNamespace(store=self.store, jobs=self.jobs, batches=self.batches)
        # 任何意外联网立即失败；reachable 返回 None = ComfyUI 离线（limits 未核）。
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(client._DIRECT_OPENER, "open",
                          side_effect=AssertionError("network forbidden")).start()
        self.reachable = mock.patch.object(client, "reachable", return_value=None).start()
        self.enqueue = mock.patch.object(self.runner, "submit", return_value=None).start()


class BatchOuterIdempotencyTests(NativeTaskHarness):
    def setUp(self):
        super().setUp()
        # 批次创建要求 ComfyUI 可达（整单拒绝语义）；桩返回真值表示探活通过。
        self.reachable.return_value = {}

    def _body(self):
        return {
            "title": "对话批量", "unload_after": False,
            "schemes": [{
                "workflow_id": WORKFLOW_ID,
                "mapping": {"prompt_slot": {"node_id": "5", "field_name": "text"}},
                "overrides": [],
                "items": [{"name": "甲", "prompt": "场景一", "extras": {}, "shots": 1,
                           "media_inputs": [], "media_skip": []}],
            }],
        }

    def test_same_key_same_body_returns_existing(self):
        first = self.batches.create(self._body(), request_key="native-x", owner_id="conv-1")
        second = self.batches.create(self._body(), request_key="native-x", owner_id="conv-1")
        self.assertEqual(second["id"], first["id"])

    def test_same_key_different_body_rejected(self):
        self.batches.create(self._body(), request_key="native-y", owner_id="conv-1")
        other = self._body()
        other["title"] = "不一样的批量"
        with self.assertRaises(ComfyUIBatchError):
            self.batches.create(other, request_key="native-y", owner_id="conv-1")

    def test_owner_scoped_lookup(self):
        self.batches.create(self._body(), request_key="native-z", owner_id="conv-1")
        row = self.batches.lookup_request("native-z", owner_id="conv-2")
        self.assertIsNone(row, "owner 不同不算同一请求")


class WaitTargetTests(unittest.TestCase):
    def test_parse_legacy_targets(self):
        self.assertEqual(job_waits.parse_wait_target("j-1"), ("job", "j-1"))
        self.assertEqual(job_waits.parse_wait_target("comfy-task:cf-1"), ("comfy-task", "cf-1"))
        self.assertEqual(job_waits.parse_wait_target("comfy-batch:cfb-1"), ("comfy-batch", "cfb-1"))

    def test_resolve_wait_target_jobs(self):
        jobs = SimpleNamespace(
            get=lambda job_id: ({"id": job_id, "kind": "shell", "status": "completed"} if job_id == "j1" else None),
        )
        app = SimpleNamespace(jobs=jobs, comfyui=None)
        self.assertEqual(job_waits.resolve_wait_target(app, "j1")["status"], "completed")
        self.assertIsNone(job_waits.resolve_wait_target(app, "j-missing"))
        self.assertIsNone(job_waits.resolve_wait_target(app, "comfy-task:cf-1"))

    def test_resolve_wait_target_comfy(self):
        comfy = SimpleNamespace(
            jobs=SimpleNamespace(task=lambda task_id: ({"id": task_id, "status": "running", "progress": {"done": 1, "total": 2, "failed": 0}} if task_id == "cf-1" else None)),
            batches=SimpleNamespace(get=lambda batch_id: ({"id": batch_id, "items": [{"status": "completed"}, {"status": "failed"}]} if batch_id == "cfb-1" else None)),
        )
        app = SimpleNamespace(jobs={"get": lambda _id: None}, comfyui=comfy)
        task = job_waits.resolve_wait_target(app, "comfy-task:cf-1")
        self.assertEqual(task["kind"], "comfy-task")
        self.assertEqual(task["status"], "running")
        self.assertEqual(task["id"], "comfy-task:cf-1")
        batch = job_waits.resolve_wait_target(app, "comfy-batch:cfb-1")
        self.assertEqual(batch["status"], "failed", "批次聚合：有失败条目不报完成")
        self.assertIsNone(job_waits.resolve_wait_target(app, "comfy-batch:cfb-404"))

    def test_comfy_batch_status_aggregation(self):
        pick = lambda statuses: job_waits.comfy_batch_status({"items": [{"status": s} for s in statuses]})
        self.assertEqual(pick(["queued", "completed"]), "running")
        self.assertEqual(pick(["completed", "completed"]), "completed")
        self.assertEqual(pick(["completed", "failed"]), "failed")
        self.assertEqual(pick(["cancelled", "completed"]), "cancelled")
        self.assertEqual(pick(["interrupted"]), "interrupted")
        self.assertEqual(job_waits.comfy_batch_status({"items": []}), "running")

    def test_resume_message_covers_comfy_targets(self):
        wait = {"id": "w1", "target_job_ids": ["comfy-task:cf-1", "comfy-batch:cfb-1"]}
        targets = [
            {"id": "comfy-task:cf-1", "kind": "comfy-task", "status": "completed",
             "workflow_name": "测试流", "label": "对话生成 · 测试流",
             "progress": {"done": 2, "total": 2, "failed": 0},
             "result": {"outputs": ["a.png", "b.png"], "completed": []}},
            {"id": "comfy-batch:cfb-1", "kind": "comfy-batch", "status": "failed",
             "title": "对话批量", "items": [{"name": "甲", "status": "failed"}, {"name": "乙", "status": "completed"}]},
        ]
        text = job_waits.build_resume_message(wait, targets, [])
        self.assertIn("造梦机任务 comfy-task:cf-1", text)
        self.assertIn("产物 2 个文件", text)
        self.assertIn("甲: failed", text)
        self.assertIn("失败 1", text)
        self.assertIn("不要重新执行", text)

    def test_resume_message_normal_jobs_unchanged(self):
        wait = {"id": "w1", "target_job_ids": ["j1"]}
        targets = [{"id": "j1", "kind": "shell", "status": "completed", "progress": 100, "result": {"ok": 1}}]
        text = job_waits.build_resume_message(wait, targets, [])
        self.assertIn("Job j1（shell）", text)


class ComfyNativeAdapterTests(NativeTaskHarness):
    """总管原生薄适配：确定性提交 / 状态映射 / 取消（计划 §7.2/§7.7）。"""

    def _adapter(self):
        from naiba.super_agent.adapters import ComfyNativeAdapter

        service = SimpleNamespace(
            get_thread=lambda *a, **k: None,
            get_node=self._get_node,
            store=SimpleNamespace(update_node=self._update_node),
            emit_event=lambda *a, **k: None,
            artifacts=lambda *a, **k: [],
        )
        self._nodes = {}
        return ComfyNativeAdapter(service, self.app)

    def _mknode(self, node_id="n1"):
        from naiba.super_agent.models import TaskNode

        node = TaskNode(
            node_id=node_id, thread_id="t1", kind="generate", owner_id="conv-1",
            status="ready", attempt=1, executor_type="comfy_native",
        )
        self._nodes = {node_id: node}
        return node

    def _get_node(self, _owner, node_id):
        return self._nodes[node_id]

    def _update_node(self, node_id, *, owner_id, expected_attempt=None, **updates):
        node = self._nodes[node_id]
        for key, value in updates.items():
            setattr(node, key, value)
        return node

    def test_start_maps_single_task(self):
        adapter = self._adapter()
        self._mknode()
        result = adapter.start(
            "conv-1", "t1", "n1",
            submit_body={"kind": "single", "single": {"workflow_id": WORKFLOW_ID, "shots": 1}},
            request_key="native-adapter-1",
        )
        self.assertEqual(result.status, "running", "queued 映射为节点 running")
        task_id = result.executor_id
        self.assertTrue(task_id.startswith("cf-"))
        stored = self.store.get_task(task_id)
        self.assertEqual(stored.get("owner_id"), "conv-1")
        self.assertEqual(stored.get("request_key"), "native-adapter-1")

    def test_start_requires_body_and_ready(self):
        adapter = self._adapter()
        self._mknode()
        with self.assertRaises(Exception):
            adapter.start("conv-1", "t1", "n1")
        result_probe = adapter.start(
            "conv-1", "t1", "n1",
            submit_body={"kind": "single", "single": {"workflow_id": WORKFLOW_ID}},
        )
        # 已绑定 executor：重复 start 返回原执行状态，不重复提交。
        again = adapter.start(
            "conv-1", "t1", "n1",
            submit_body={"kind": "single", "single": {"workflow_id": WORKFLOW_ID}},
            request_key="native-adapter-2",
        )
        self.assertEqual(again.executor_id, result_probe.executor_id)

    def test_retry_resume_refused(self):
        adapter = self._adapter()
        self._mknode()
        with self.assertRaises(Exception):
            adapter.retry("conv-1", "t1", "n1")
        with self.assertRaises(Exception):
            adapter.resume("conv-1", "t1", "n1")

    def test_adapter_registered_in_domain(self):
        from naiba.super_agent.adapters import ComfyNativeAdapter
        from naiba.super_agent.router import AdapterRegistry

        # 注册表只按 executor_type 收录（路由不回退到模型）；coordinator 装配在
        # app 组装测试与总管回归里覆盖，这里直接验类型可注册。
        registry = AdapterRegistry()
        registry.register(ComfyNativeAdapter(SimpleNamespace(), self.app))
        self.assertEqual(registry.get("comfy_native").executor_type, "comfy_native")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
