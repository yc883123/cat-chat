"""智能主会话固定发现入口、授权隔离与真实执行通道（离线替身）。"""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from naiba.core.contracts import GOAL_RUN_KEY, SUPER_AGENT_BASELINE_KEY
from naiba.mcp import MCPRegistry
from naiba.plans import CraftToolExecutor
from naiba.skills.agent import SkillAgent
from naiba.skills.catalog import SkillCatalog
from naiba.skills.smart_discovery import SmartDiscovery, discovery_specs, is_smart_main_run
from naiba.tools.executor import ToolExecutor
from naiba.tools.registry import ToolSpec
from tests.tool_testkit import assembled_registry

READ = "mcp__demo__read"
WRITE = "mcp__demo__write"
HIDDEN = "mcp__demo__private"
FIXED = ["skill_search", "skill_read", "mcp_search", "mcp_schema", "mcp_call"]


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.skills = self.root / "skills"
        self.skills.mkdir()
        self.scope = [READ, WRITE]
        self.mcp = MCPRegistry([])
        self.tools = [
            {"name": "read", "description": "查询可见条目", "annotations": {"readOnlyHint": True},
             "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}}},
            {"name": "write", "description": "更新条目", "annotations": {"destructiveHint": True}},
            {"name": "private", "description": "非公开"},
        ]
        self.state = {"connected": True, "tools": list(self.tools)}
        self.remote = Mock(return_value=(True, "执行结果"))
        self.mcp.connections["demo"] = SimpleNamespace(state=lambda: self.state, call=self.remote)
        self.registry = assembled_registry(self.root, self.mcp)
        self.registry.register_mcp_tools("demo", self.tools)
        self.app = SimpleNamespace(
            config=SimpleNamespace(get_agent=lambda _: {"tool_scope": list(self.scope)}),
            catalog=SkillCatalog([self.skills]), mcp=self.mcp, tool_registry=self.registry,
        )
        self.conv = {"chat_mode": "smart", "conv_kind": "main", "smart_mcp_tools": list(self.scope)}
        self.events = []
        self.prepare()

    def prepare(self, mode="confirm", history=None, *, smart=True):
        self.engine = ToolExecutor(self.root, sys.executable, 60, self.mcp, permission_mode=mode)
        self.engine.set_alias_resolver(self.registry.resolve)
        ordinary = ["read_file", "run_skill_script", "run_in_background"]
        self.engine.set_def_resolver(self.registry.get)
        self.worker_registry = self.registry
        self.names = ordinary
        self.executor = CraftToolExecutor(self.engine)
        self.context = {
            "executor": self.executor, "workspace_dir": str(self.root), "confirmation_ui": True,
            "allowed_tools": ordinary, "skill_policy": {"mode": "exclusive", "skill_ids": []},
        }
        if smart:
            self.discovery = SmartDiscovery(self.app, self.conv, ordinary, self.engine, None, history or [])
            self.worker_registry = self.discovery.registry
            self.names = [s["name"] for s in self.discovery.schemas]
            self.context.update(tool_schemas=self.discovery.schemas, resolve_mcp_call=self.discovery.resolve_mcp_call)
        self.agent = SkillAgent(self.app.catalog, self.executor, None)

    def execute(self, tool, args, *, source="native", event=None):
        return self.agent._execute_with_retry(
            tool, args, [], set(self.names), self.worker_registry, None,
            event or self.events.append, self.context, source,
        )

    def lookup(self, tool, **args):
        ok, text = self.execute(tool, args)
        self.assertTrue(ok, text)
        return json.loads(text)

    def make_skill(self, name, body):
        directory = self.skills / name
        directory.mkdir()
        (directory / "SKILL.md").write_text(body, encoding="utf-8", newline="")
        return directory

    def loop(self, replies, history=None, event=None):
        self.requests = []
        replies = iter(replies)

        def complete(profile, messages, options, *args, **kwargs):
            self.requests.append((list(messages), options["tools"]))
            return next(replies)

        return SkillAgent(self.app.catalog, self.executor, complete).run(
            "查一下", history or [], {"context_window": 128000}, {"stream": False, "max_tokens": 256},
            self.context["skill_policy"], [], "", self.names, event or self.events.append,
            tool_registry=self.worker_registry, run_context=self.context,
        )

    def test_only_ordinary_smart_main_run_has_fixed_entries(self):
        self.assertTrue(is_smart_main_run(self.conv, {}))
        for row in ({}, {"chat_mode": "pro"}, {**self.conv, "conv_kind": "crew_member"},
                    {**self.conv, "conv_kind": "aux"}):
            self.assertFalse(is_smart_main_run(row, {}))
        for key in (GOAL_RUN_KEY, SUPER_AGENT_BASELINE_KEY, "crew_dispatch", "crew_direct", "job_wait_source"):
            self.assertFalse(is_smart_main_run(self.conv, {key: {}}))
        for origin in ("job_wait", "supervised", "goal", "dependency"):
            self.assertFalse(is_smart_main_run(self.conv, {"run_origin": origin}))
        for key in ("depth", "job_id", "parent_job_id"):
            self.assertFalse(is_smart_main_run(self.conv, {key: 1}))
        self.assertFalse(is_smart_main_run(self.conv, {}, "plan"))
        self.assertEqual([s.name for s in discovery_specs()], FIXED)
        self.assertFalse(set(FIXED) & set(self.registry.names()))
        self.assertEqual(self.names[-5:], FIXED)
        self.assertFalse(any(name.startswith("mcp__") for name in self.names))
        self.assertFalse(set(FIXED) & set(self.context["allowed_tools"]))

    def test_search_only_lists_frozen_live_names_and_no_schema(self):
        self.scope.append(HIDDEN)
        rows = self.lookup("mcp_search")
        self.assertEqual([row["name"] for row in rows["items"]], [READ, WRITE])
        self.assertNotIn("parameters", str(rows))
        self.assertNotIn("properties", str(rows))
        self.assertEqual(self.lookup("mcp_search", query="查询")["total"], 1)
        self.assertEqual(self.lookup("mcp_schema", name=READ)["parameters"], self.tools[0]["input_schema"])
        self.state["tools"].pop(0)
        self.assertFalse(self.execute("mcp_schema", {"name": READ})[0])
        self.assertFalse(self.execute("mcp_call", {"name": READ, "arguments": {}})[0])
        self.state["connected"] = False
        self.assertEqual(self.lookup("mcp_search")["total"], 0)
        self.remote.assert_not_called()

    def test_real_target_policy_and_single_call_approval(self):
        self.assertEqual(self.execute("mcp_call", {"name": READ, "arguments": {}}), (True, "执行结果"))
        self.remote.assert_called_once_with("read", {})
        self.remote.reset_mock()
        params = {"name": WRITE, "arguments": {"value": 1}}

        def confirm(event):
            if event["type"] == "tool_confirm":
                self.assertEqual(event["tool_name"], WRITE)
                self.assertEqual(event["arguments"], {"value": 1})
                self.assertEqual(event["action_source"], "native")
                self.assertTrue(self.engine.confirm_execute(event["confirm_id"])[0])
                self.events.append(event)

        self.assertTrue(self.execute("mcp_call", params, event=confirm)[0])
        self.assertEqual(len([ev for ev in self.events if ev["type"] == "tool_confirm"]), 1)
        self.remote.assert_called_once_with("write", {"value": 1})
        self.assertNotIn(WRITE, self.context["allowed_tools"])
        self.assertNotIn("execution_guard", self.context)

    def test_approvals_recheck_guard_registry_and_permission(self):
        for mutation in ("guard", "scope", "connection", "registry"):
            with self.subTest(mutation=mutation):
                self.scope[:] = [READ, WRITE]
                self.state["connected"] = True
                self.prepare()
                reason = []
                self.context["execution_guard"] = lambda: "暂停" if reason else ""

                def changed(ev):
                    if ev["type"] != "tool_confirm":
                        return
                    if mutation == "guard":
                        reason.append(True)
                    elif mutation == "scope":
                        self.scope.remove(WRITE)
                    elif mutation == "connection":
                        self.state["connected"] = False
                    else:
                        self.registry.deregister_mcp_tools("demo")
                    self.assertFalse(self.engine.confirm_execute(ev["confirm_id"])[0])

                ok, text = self.execute("mcp_call", {"name": WRITE, "arguments": {}}, event=changed)
                self.assertFalse(ok)
                self.assertIn("FENCED_EXPIRED:", text)
        self.remote.assert_not_called()

    def test_fenced_rejection_stops_loop_even_in_full_mode(self):
        self.prepare("full")
        action = {"type": "tools", "calls": [
            {"tool": "mcp_call", "arguments": {"name": READ, "arguments": {}}, "source": "native"},
            {"tool": "mcp_call", "arguments": {"name": WRITE, "arguments": {}}},
        ]}

        def reject(ev):
            if ev["type"] == "tool_confirm":
                self.assertEqual(ev["action_source"], "fenced")
                self.assertEqual(ev["tool_name"], READ)
                self.engine.reject_execute(ev["confirm_id"])

        _, runs, _, _ = self.loop(["```json\n" + json.dumps(action) + "\n```"], event=reject)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(runs), 1)
        self.assertFalse(runs[0]["success"])
        self.assertNotIn("FENCED_", runs[0]["result"])
        self.remote.assert_not_called()

    def test_confirmed_fence_then_normal_policy_and_deny(self):
        self.prepare("full")
        params = {"name": READ, "arguments": {}}
        self.context["confirmation_ui"] = False
        self.assertIn("FENCED_SKIPPED:", self.execute("mcp_call", params, source="fenced")[1])
        self.context["confirmation_ui"] = True
        approved = []

        def confirm(ev):
            if ev["type"] == "tool_confirm":
                approved.append(ev["tool_name"])
                self.engine.confirm_execute(ev["confirm_id"])

        for _ in range(2):
            self.assertTrue(self.execute("mcp_call", params, source="fenced", event=confirm)[0])
        self.assertEqual(approved, [READ])
        self.prepare("deny")
        self.assertFalse(self.execute("mcp_call", params, source="fenced")[0])
        self.assertFalse(self.execute("mcp_call", {"name": WRITE, "arguments": {}})[0])
        self.assertEqual(self.remote.call_count, 2)

    def test_skill_listing_is_bounded_and_does_not_read_references(self):
        for i in range(15):
            self.make_skill(f"item-{i:02}", "---\ndescription: 数据分析\n---\n私有正文")
        first = self.lookup("skill_search", query="分析", limit=10000)
        self.assertEqual((first["total"], first["shown"], first["next_offset"]), (15, 12, 12))
        self.assertNotIn("私有正文", str(first))
        self.assertNotIn("root", str(first))
        second = self.lookup("skill_search", query="分析", offset=first["next_offset"])
        self.assertEqual(second["shown"], 3)
        self.assertIsNone(second["next_offset"])
        self.assertFalse(self.execute("skill_search", {"offset": -1})[0])
        self.assertFalse(self.execute("skill_search", {"query": "a" * 161})[0])

    def test_paged_skill_and_reference_deduplicate_without_grants(self):
        self.prepare("full")
        body = "---\nrequires_mcp: absent\n---\n读取 references/r.md\n" + "甲" * 4020
        root = self.make_skill("a", body)
        (root / "scripts").mkdir()
        (root / "scripts" / "task.py").write_text("pass", encoding="utf8")
        (root / "references").mkdir()
        ref = root / "references" / "r.md"
        ref.write_text("乙" * 4050, encoding="utf8")
        sid = self.lookup("skill_search")["items"][0]["id"]
        page = self.lookup("skill_read", skill_id=sid)
        self.assertEqual(page["script_access"], "未获授权")
        self.assertIn("未授权", page["mcp"])
        self.assertEqual(page["content"] + self.lookup("skill_read", skill_id=sid, page=2)["content"], body)
        self.assertTrue(self.lookup("skill_read", skill_id=sid)["already_loaded"])
        args = {"skill_id": sid, "document": "references/r.md"}
        self.assertEqual(self.lookup("skill_read", **args)["next_page"], 2)
        self.assertNotIn("content", self.lookup("skill_read", **args))
        self.assertEqual(self.lookup("skill_read", **args, page=2)["content"], "乙" * 50)
        ref.write_text("已更新", encoding="utf8")
        self.assertEqual(self.lookup("skill_read", **args)["content"], "已更新")
        self.assertEqual(self.context["skill_policy"]["skill_ids"], [])
        self.assertIn("未激活", self.execute("run_skill_script", {"skill": sid, "script": "scripts/task.py"})[1])
        self.app.catalog.hidden_ids.add(sid)
        self.assertFalse(self.execute("skill_read", args)[0])
        self.remote.assert_not_called()

    def test_only_safe_reference_documents_are_readable(self):
        root = self.make_skill("one", "同级名单 NAMES.md")
        (root / "NAMES.md").write_text("名单", encoding="utf8")
        (root / "secrets.md").write_text("不要返回", encoding="utf8")
        (root / "references").mkdir()
        (root / "references" / "binary.md").write_bytes(b"a\x00b")
        sid = self.lookup("skill_search")["items"][0]["id"]
        for document in ("../secrets.md", "secrets.md", "references/../secrets.md", "scripts/a.py",
                         "references/binary.md", "references/.hidden", str(root / "NAMES.md"), "NAMES.md:ads"):
            ok, text = self.execute("skill_read", {"skill_id": sid, "document": document})
            self.assertFalse(ok, document)
            self.assertNotIn("不要返回", text)
        self.assertEqual(self.lookup("skill_read", skill_id=sid, document="NAMES.md")["content"], "名单")
        forged = {"id": sid, "root": str(self.root), "path": str(self.root / "SKILL.md")}
        (self.root / "SKILL.md").write_text("不在扫描范围", encoding="utf8")
        with patch.object(self.app.catalog, "scan", return_value=[forged]):
            self.assertFalse(self.execute("skill_read", {"skill_id": sid})[0])

    def test_only_smart_copy_clamps_background_overrides(self):
        start = Mock(return_value=(True, "ok"))
        self.registry.register(ToolSpec("run_in_background", "提交", {}, system=True, execute=start))
        self.prepare()
        for params in ({"allowed_tools": [READ]}, {"allowed_tools": ["mcp_call"]},
                       {"skill_policy": {"mode": "exclusive", "skill_ids": ["injected"]}}):
            self.assertFalse(self.execute("run_in_background", {"spec": {"params": params}})[0])
        start.assert_not_called()
        self.assertTrue(self.execute("run_in_background", {"spec": {"params": {"allowed_tools": ["read_file"]}}})[0])
        start.assert_called_once()
        self.assertIs(self.registry.get("run_in_background").execute, start)

    def test_discovery_only_appends_tool_results_and_preserves_explicit_reference(self):
        self.make_skill("one", "只属于本文的正文")
        sid = self.lookup("skill_search")["items"][0]["id"]
        read = json.dumps({"type": "tool", "tool": "skill_read", "arguments": {"skill_id": sid}})
        call = json.dumps({"type": "tool", "tool": "mcp_call", "arguments": {"name": READ, "arguments": {}}})
        self.loop([read, call, "完成"])
        first, tools = self.requests[0]
        self.assertNotIn("只属于本文的正文", first[0]["content"])
        self.assertNotIn(READ, str(first[0]) + str(tools))
        for messages, schemas in self.requests[1:]:
            self.assertEqual(messages[:len(first)], first)
            self.assertEqual(schemas, tools)
        history = list(self.requests[-1][0][1:])
        self.assertEqual([m["name"] for m in history if m["role"] == "tool"], ["skill_read", "mcp_call"])
        self.assertFalse(any(ev["type"] == "skills" for ev in self.events))
        self.state["connected"] = False
        self.make_skill("two", "另一份技能不会改变系统提示")
        self.prepare(history=history)
        self.assertTrue(self.lookup("skill_read", skill_id=sid)["already_loaded"])
        self.context["skill_policy"]["referenced_ids"] = [sid]
        self.loop(["答复"], history=history)
        messages, schemas = self.requests[0]
        self.assertEqual(schemas, tools)
        self.assertEqual(messages[0], first[0])
        self.assertIn("[技能指令]", messages[-1]["content"])
        self.assertIn("只属于本文的正文", messages[-1]["content"])
        self.assertEqual(self.context["skill_policy"]["skill_ids"], [])

    def _offline_app(self):
        from naiba.app import NaibaChatApp
        from naiba.paths import PathContext

        self.enterContext(patch("naiba.net.open", side_effect=AssertionError("测试禁止联网")))
        app = NaibaChatApp(paths=PathContext.local(self.root, self.root / "config.json"))
        self.addCleanup(app.stop)
        app.config.data["providers"] = [{
            "id": "demo", "kind": "online", "model": "fake", "name": "离线替身", "api_key": "",
            "base_url": "https://example.invalid/v1", "request_format": "openai_chat",
            "context_window": 128000, "max_output_tokens": 2048, "supports_images": True,
        }]
        app.config.data["agents"] = [{"id": "master", "name": "测试", "tool_scope": [READ]}]
        app.mcp.connections["demo"] = self.mcp.connections["demo"]
        self.addCleanup(app.mcp.connections.pop, "demo")
        app.tool_registry.register_mcp_tools("demo", self.tools)
        return app

    def test_api_default_smart_submission_exposes_five_entries_but_limited_run_does_not(self):
        app = self._offline_app()
        app.config.data["agents"] = []
        conversation, status = app.api_create_conversation({
            "chat_mode": "smart", "model_key": "online:demo", "model_name": "fake",
        })
        self.assertEqual(status, 201, conversation)
        self.assertEqual(conversation["smart_mcp_tools"], [])
        calls = []

        def complete(profile, messages, options, *_):
            calls.append([row["name"] for row in options["tools"]])
            if len(calls) == 1:
                return json.dumps({"type": "tool", "tool": "mcp_search", "arguments": {}})
            return "完成"

        app.models.complete = complete
        self.enterContext(patch.object(app.runs, "_start", lambda run, target: target(run["id"], threading.Event())))
        body = {"conversation_id": conversation["id"], "message": "查一下"}
        first = app.runs.submit_chat(body)
        self.assertEqual(app.storage.get_background_task(first["id"])["status"], "completed")
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(calls[0][-5:], FIXED)
        self.assertNotIn(READ, calls[0])
        messages = app.storage.get_conversation(conversation["id"])["messages"]
        search = messages[-1]["metadata"]["tool_runs"][0]
        self.assertTrue(search["success"])
        self.assertEqual(json.loads(search["result"])["total"], 0)
        limited = app.runs.submit_chat(body, allowed_tools_limit=["read_file"])
        self.assertEqual(app.storage.get_background_task(limited["id"])["status"], "completed")
        self.assertEqual(calls[-1], ["read_file"])
        self.remote.assert_not_called()

    def test_worker_first_turn_and_events_share_schemas_not_global(self):
        app = self._offline_app()
        ordinary = ["read_file", "vision_analyze"]
        requests = []

        def complete(profile, messages, options, *_):
            requests.append((messages[0], options["tools"]))
            if len(requests) == 1:
                return json.dumps({"type": "tool", "tool": "mcp_call", "arguments": {"name": READ, "arguments": {}}})
            return "完成"

        app.models.complete = complete
        agent = app.config.get_agent("master")
        for mode in ("smart", "pro"):
            cid = app.storage.create_conversation(
                model_key="online:demo", model_name="fake", chat_mode=mode,
                enabled_tool_ids=ordinary, smart_mcp_tools=[READ],
            )["id"]
            run_id = app.storage.create_chat_run(cid, "你好", [], agent, {
                "model_key": "online:demo", "model_name": "fake", "allowed_tools": ordinary,
                "agent": agent, "conv_kind": "main", "is_first_turn": True, "run_origin": "user",
                "workspace_dir": str(self.root), "chat_supports_images": True,
            }, "craft")["id"]
            app.runs._run_chat(run_id, threading.Event())
            task = app.storage.get_background_task(run_id)
            self.assertEqual(task["status"], "completed", task.get("error"))
            first = app.storage.conversation_first_turn(cid)
            meta = app.storage.get_conversation(cid)["messages"][-1]["metadata"]
            events = app.storage.list_run_events(run_id)
            menu = next(ev["tools"] for ev in events if ev["type"] == "tools_available")
            names = [s["name"] for s in requests[-1][1]]
            self.assertEqual(names, ordinary + (FIXED if mode == "smart" else []))
            self.assertEqual(meta["allowed_tools"], names)
            self.assertEqual([row["name"] for row in menu], names)
            if mode == "smart":
                self.assertEqual(first["tools"], requests[-1][1])
                self.assertEqual(requests[0], requests[1])
                self.assertEqual([e["tool"] for e in events if e["type"] == "tool_start"], ["mcp_call"])
            self.assertFalse(set(FIXED) & set(app.tool_registry.names()))
        self.remote.assert_called_once_with("read", {})

    def test_retry_is_limited_to_reads_and_large_schema_has_continuation(self):
        self.remote.side_effect = [(False, "暂时失败"), (True, "已查询"), (False, "写入结果未知")]
        self.prepare("full")
        with patch("naiba.skills.agent.time.sleep"):
            self.assertEqual(self.execute("mcp_call", {"name": READ, "arguments": {}}), (True, "已查询"))
            self.assertFalse(self.execute("mcp_call", {"name": WRITE, "arguments": {}})[0])
        self.assertEqual(self.remote.call_count, 3)
        self.tools[0]["input_schema"]["description"] = "参数" * 2400
        first = self.lookup("mcp_schema", name=READ)
        last = self.lookup("mcp_schema", name=READ, page=first["next_page"])
        self.assertIsNone(last["next_page"])
        self.assertEqual(json.loads(first["content"] + last["content"])["parameters"], self.tools[0]["input_schema"])

    def test_reference_junction_cannot_escape_skill_root(self):
        from tests.test_studio_content import _junction

        root = self.make_skill("one", "参考文档")
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "notes.md").write_text("不应读取", encoding="utf8")
        link = root / "references"
        if not _junction(link, outside):
            self.skipTest("本机不能创建目录联接")
        self.addCleanup(link.rmdir)
        sid = self.lookup("skill_search")["items"][0]["id"]
        ok, text = self.execute("skill_read", {"skill_id": sid, "document": "references/notes.md"})
        self.assertFalse(ok)
        self.assertNotIn("不应读取", text)

    def test_smart_replayed_explicit_skill_is_not_reinjected_after_discovery(self):
        self.check_replayed_skill(smart=True)

    def test_professional_replayed_explicit_skill_is_not_reinjected_after_read(self):
        self.check_replayed_skill(smart=False)

    def check_replayed_skill(self, *, smart):
        self.prepare(smart=smart)
        body = "---\nname: repeat\n---\n" + "用户显式引用的技能" * 30
        root = self.make_skill("repeat", body)
        sid = self.app.catalog.scan()[0]["id"]
        self.context["skill_policy"]["referenced_ids"] = [sid]
        self.loop(["答复"])
        history = list(self.requests[0][0][1:]) + [{"role": "assistant", "content": "答复"}]
        history.append({"role": "user", "content": "再查一次"})
        self.prepare(history=history, smart=smart)
        self.context["skill_policy"]["referenced_ids"] = [sid]
        self.events.clear()
        call = json.dumps({"type": "tool", "tool": "skill_search" if smart else "read_file",
                           "arguments": {} if smart else {"path": str(root / "SKILL.md")}})
        _, runs, _, _ = self.loop([call, "完成"], history=history)
        self.assertTrue(runs[0]["success"], runs)
        for messages, _ in self.requests:
            self.assertEqual(sum("[技能指令]" in m["content"] for m in messages), 1)
        self.assertEqual(len([ev for ev in self.events if ev["type"] == "skills"]), 1)
        # 同名且前 160 字相同，分别覆盖原文件换版和另外一份同名 Skill。
        (root / "SKILL.md").write_text(body + "新版本内容", encoding="utf8")
        self.make_skill("another", body + "同名另一份内容")
        self.prepare(history=history, smart=smart)
        ids = [row["id"] for row in self.app.catalog.scan()]
        self.assertEqual(len(ids), 2)
        self.context["skill_policy"]["referenced_ids"] = ids
        self.loop(["新答复"], history=history)
        appended = self.requests[0][0][-1]["content"]
        self.assertIn("新版本内容", appended)
        self.assertIn("同名另一份内容", appended)
        self.assertEqual(appended.count("<skill name="), 2)

    def test_no_indirect_or_unscoped_call(self):
        for name in ("read_file", "mcp_call", "demo.read", HIDDEN, "mcp__other__read", None, [READ]):
            self.assertFalse(self.execute("mcp_schema", {"name": name})[0])
            self.assertFalse(self.execute("mcp_call", {"name": name, "arguments": {}})[0])
        for args in ({"name": READ}, {"name": READ, "arguments": []},
                     {"name": READ, "arguments": {}, "source": "native"}):
            self.assertFalse(self.execute("mcp_call", args)[0])
        self.assertFalse(self.execute(READ, {})[0])
        self.registry.register(ToolSpec(READ, "非真实 MCP", {}, system=True, execute=self.remote))
        self.assertFalse(self.execute("mcp_call", {"name": READ, "arguments": {}})[0])
        self.remote.assert_not_called()
