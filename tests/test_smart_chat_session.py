"""智能主对话的身份、常规工具与 MCP 名单在创建时独立冻结。"""
from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from naiba.app import NaibaChatApp
from naiba.config import OPT_IN_TOOLS, built_in_agents
from naiba.core.contracts import (
    CHAT_MODE_FIELD, CHAT_MODE_PRO, CHAT_MODE_SMART, SMART_CHAT_AGENT_ID, SMART_MCP_TOOLS_FIELD, TOOLS_RESTRICTED,
)
from naiba.paths import PathContext
from naiba.run.session import resolve_session_tool_ids


class SmartChatSessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.app = NaibaChatApp(paths=PathContext.local(root, root / "config.json"))
        self.addCleanup(self.app.stop)
        self.storage = self.app.storage
        self.app.config.upsert_model_profile({
            "id": "session", "kind": "online", "name": "提交夹具",
            "base_url": "http://127.0.0.1:9/v1", "model": "test-model",
        })
        self.app.config.data["default_agent_id"] = "tutor"
        self.binding = {"model_key": "online:session", "model_name": "test-model"}
        self.registry = self.app.tool_registry
        self.registry.register_mcp_tools("demo", [{"name": "read"}, {"name": "private"}])
        self.configure_master(["read_file", "subagent_spawn", "reset_context", "register_mcp", *OPT_IN_TOOLS,
                               "mcp__demo__read", "mcp__offline__get", "mcp__demo__read", "mcp__*",
                               "mcp__demo__*", "mcp__*__private", "mcp__demo__", "mcp__demo"])
        self.enterContext(patch.object(self.app.web_search, "is_available", return_value=True))
        self.enterContext(patch.object(self.app.catalog, "scan", return_value=[
            {"id": "manual"}, {"id": "other"}, {"id": "master-only"},
        ]))

    def configure_master(self, tools):
        self.app.config.upsert_agent({
            "id": "master", "name": "个人名称", "system_prompt": "个人提示",
            "tool_scope": tools, "tool_opt_ins": list(OPT_IN_TOOLS), "skill_ids": ["master-only"],
        })

    def create(self, **fields):
        row, status = self.app.api_create_conversation({**self.binding, **fields})
        self.assertEqual(status, 201, row)
        return row

    def submit(self, conversation, *, extra=None, **options):
        # 真正登记 Run、冻结快照和写入输入消息；不启动执行器、不请求模型。
        body = {"conversation_id": conversation["id"], "message": "测试", **(extra or {})}
        with patch.object(self.app.runs, "_start"):
            run = self.app.runs.submit_chat(body, **options)
        snapshot = self.storage.get_run_snapshot(run["id"])
        self.storage.update_background_task(run["id"], status="completed", finished=True)
        return snapshot

    def test_smart_freezes_native_and_explicit_mcp_separately_at_creation(self):
        row = self.create(chat_mode="smart", agent_id="tutor", enabled_tool_ids=["reset_context"],
                          smart_mcp_tools=["mcp__demo__private"], tool_opt_ins=list(OPT_IN_TOOLS))
        self.assertEqual((row[CHAT_MODE_FIELD], row["mode"], row["interaction_mode"]), ("smart", "online", "craft"))
        self.assertEqual((row["agent_id"], row["permission_mode"]), ("master", "auto"))
        self.assertEqual(row[SMART_MCP_TOOLS_FIELD], ["mcp__demo__read", "mcp__offline__get"])
        excluded = {*OPT_IN_TOOLS, "reset_context", "register_mcp", "subagent_spawn"}
        expected = [s["name"] for s in self.registry.schemas()
                    if s["name"] not in excluded and not s["name"].startswith("mcp__")]
        self.assertEqual(row["enabled_tool_ids"], expected)
        self.assertIn("subagent", expected)
        self.assertIn("install_skill", expected)
        self.assertFalse(set(expected) & {"skill_search", "skill_read", "mcp_search", "mcp_schema", "mcp_call"})
        self.configure_master([])
        self.assertEqual(self.create(chat_mode="smart")[SMART_MCP_TOOLS_FIELD], [])
        for stored in (self.storage.get_conversation(row["id"]), self.storage.get_conversation(row["id"], include_messages=False),
                       next(item for item in self.storage.list_conversations(limit=5) if item["id"] == row["id"])):
            for key in (CHAT_MODE_FIELD, SMART_MCP_TOOLS_FIELD, "enabled_tool_ids"):
                self.assertEqual(stored[key], row[key])

    def test_smart_identity_ignores_personalization_and_keeps_explicit_skill(self):
        row = self.create(chat_mode=CHAT_MODE_SMART, permission_mode="confirm")
        self.configure_master(["mcp__demo__private", "reset_context"])
        self.registry.register(replace(self.registry.get("read_file"), name="later_tool"))
        snapshot = self.submit(row, extra={
            "chat_mode": "pro", "agent_id": "director", "permission_mode": "full", "system_prompt": "请求覆盖",
            "smart_mcp_tools": ["mcp__demo__private"], "allowed_tools": ["reset_context"],
            "skill_policy": {"skill_ids": ["master-only"], "referenced_ids": ["manual", "manual"]},
        })
        agent = snapshot["agent"]
        default = next(a for a in built_in_agents() if a["id"] == SMART_CHAT_AGENT_ID)
        self.assertEqual((agent["id"], agent["name"]), ("master", default["name"]))
        self.assertEqual((agent["skill_ids"], agent["tool_opt_ins"]), ([], []))
        self.assertEqual(agent["tool_scope"], row["enabled_tool_ids"])
        self.assertEqual(snapshot["allowed_tools"], row["enabled_tool_ids"])
        self.assertEqual(snapshot["permission_mode"], "confirm")
        self.assertEqual(snapshot["skill_policy"], {"mode": "exclusive", "skill_ids": ["manual"], "referenced_ids": ["manual"]})
        for text in ("技能", "MCP", "发现", "重复加载"):
            self.assertIn(text, agent["system_prompt"])
        for text in ("个人提示", "请求覆盖", "mcp__", "skill_search", "skill_read", "mcp_search", "mcp_schema", "mcp_call"):
            self.assertNotIn(text, agent["system_prompt"])
        self.assertNotIn(SMART_MCP_TOOLS_FIELD, snapshot)
        follow = self.submit(row, extra={"skill_policy": {"referenced_ids": ["other"]}})
        self.assertEqual(follow["agent"], agent)
        self.assertEqual(follow["allowed_tools"], snapshot["allowed_tools"])
        self.assertEqual(follow["skill_policy"]["skill_ids"], ["manual"])
        self.assertEqual(follow["skill_policy"]["referenced_ids"], ["other"])
        self.assertEqual(self.storage.get_conversation(row["id"])[SMART_MCP_TOOLS_FIELD], row[SMART_MCP_TOOLS_FIELD])

    def test_smart_declarations_are_immutable_even_before_first_message(self):
        row = self.create(chat_mode="smart")
        cid = row["id"]
        for fields in ({"chat_mode": "pro"}, {"agent_id": "coder"}, {"enabled_tool_ids": ["pwsh"]},
                       {"smart_mcp_tools": ["mcp__demo__private"]}):
            with self.subTest(fields=fields):
                self.assertEqual(self.app.api_update_conversation_settings(cid, fields)[1], 409)
        extra = ["register_mcp", "reset_context", "mcp__demo__private", "subagent_spawn", *OPT_IN_TOOLS]
        self.assertEqual(self.app.runs.enable_conversation_tools(cid, extra),
                         {"enabled_tool_ids": row["enabled_tool_ids"], "added": []})
        self.storage.set_enabled_tool_ids(cid, extra)
        self.storage.update_conversation_settings(cid, agent_id="coder")
        self.assertEqual(self.storage.get_conversation(cid, include_messages=False), row)
        updated, status = self.app.api_update_conversation_settings(cid, {"title": "可改标题", "permission_mode": "confirm"})
        self.assertEqual((status, updated[CHAT_MODE_FIELD], updated["permission_mode"]), (200, "smart", "confirm"))

    def test_only_server_tool_limits_mark_restricted_runs_including_empty_list(self):
        row = self.create(chat_mode="smart")
        for limit, expected in (([], []), (["read_file", "reset_context", "mcp__demo__read"], ["read_file"])):
            limited = self.submit(row, extra={TOOLS_RESTRICTED: False}, allowed_tools_limit=limit)
            self.assertEqual(limited["allowed_tools"], expected)
            self.assertIs(limited[TOOLS_RESTRICTED], True)
        ordinary = self.submit(row, extra={TOOLS_RESTRICTED: True, "allowed_tools_limit": []})
        self.assertNotIn(TOOLS_RESTRICTED, ordinary)
        self.assertEqual(ordinary["allowed_tools"], row["enabled_tool_ids"])
        self.assertNotIn(TOOLS_RESTRICTED, self.submit(self.create(chat_mode="pro")))

    def test_inherited_branch_and_clear_keep_both_frozen_sets(self):
        source = self.create(chat_mode="smart")
        self.submit(source, extra={"skill_policy": {"referenced_ids": ["manual"]}})
        first = self.storage.get_conversation(source["id"])["messages"][0]
        anchor = self.storage.add_message(source["id"], "user", "分支点")
        self.configure_master(["mcp__demo__private"])
        for point in (first, anchor):
            branch = self.storage.branch_conversation(source["id"], point["id"])["conversation"]
            self.assertEqual(branch["skill_policy"].get("skill_ids", []), [] if point is first else ["manual"])
            self.storage.clear_conversation_messages(branch["id"])
            cleared = self.storage.get_conversation(branch["id"])
            self.assertEqual(cleared["messages"], [])
            for key in (CHAT_MODE_FIELD, "agent_id", "enabled_tool_ids", SMART_MCP_TOOLS_FIELD):
                self.assertEqual((branch[key], cleared[key]), (source[key], source[key]))
            self.assertEqual(self.submit(cleared)["allowed_tools"], source["enabled_tool_ids"])

    def test_reset_agent_branch_uses_new_scope_despite_copied_history(self):
        self.app.config.upsert_agent({"id": "limited", "name": "限读", "tool_scope": ["read_file"]})
        for mode in (CHAT_MODE_SMART, CHAT_MODE_PRO):
            source = self.create(chat_mode=mode, agent_id="master")
            self.storage.add_message(source["id"], "user", "源历史")
            anchor = self.storage.add_message(source["id"], "user", "分支点")
            branch = self.storage.branch_conversation(source["id"], anchor["id"], reset_agent=True)["conversation"]
            self.assertEqual(branch[CHAT_MODE_FIELD], "pro")
            self.assertEqual((branch["enabled_tool_ids"], branch[SMART_MCP_TOOLS_FIELD]), ([], []))
            self.assertEqual(len(branch["messages"]), 1)
            self.assertEqual(self.app.api_update_conversation_settings(branch["id"], {"agent_id": "limited"})[1], 200)
            self.assertEqual(self.submit(branch)["allowed_tools"], ["read_file"])
            self.assertEqual(self.storage.get_conversation(branch["id"])["enabled_tool_ids"], ["read_file"])
            self.assertEqual(self.storage.get_conversation(source["id"])[CHAT_MODE_FIELD], mode)

    def test_omitted_mode_and_legacy_unbaked_conversation_remain_professional(self):
        row = self.create(agent_id="master", smart_mcp_tools=["mcp__demo__private"])
        self.assertEqual((row[CHAT_MODE_FIELD], row[SMART_MCP_TOOLS_FIELD], row["enabled_tool_ids"]), ("pro", [], []))
        self.assertEqual(self.app.api_update_conversation_settings(row["id"], {"chat_mode": "smart"})[1], 409)
        submitted = self.submit(row, extra={"chat_mode": "smart"})
        self.assertEqual(submitted["agent"]["system_prompt"], "个人提示")
        for name in ("register_mcp", "reset_context", "subagent_spawn", "mcp__demo__read", *OPT_IN_TOOLS):
            self.assertIn(name, submitted["allowed_tools"])
        legacy = self.create()
        self.storage.add_message(legacy["id"], "user", "旧版未固化会话")
        tools = resolve_session_tool_ids(self.app, legacy, {"tool_scope": ["read_file"]})
        self.assertIn("write_file", tools)
        self.assertFalse(set(tools) & set(OPT_IN_TOOLS))

    def test_invalid_mode_and_auxiliary_isolation(self):
        for value in (None, [], "", "automatic"):
            self.assertEqual(self.app.api_create_conversation({"chat_mode": value})[1], 400)
        self.assertEqual(self.storage.list_conversations(), [])
        main = self.create(chat_mode="smart")
        aux, status = self.app.api_create_aux_chat({**self.binding, "parent_id": main["id"], "chat_mode": "smart",
                                                   "permission_mode": "full", "smart_mcp_tools": ["mcp__demo__read"]})
        self.assertEqual(status, 201)
        self.assertEqual((aux[CHAT_MODE_FIELD], aux[SMART_MCP_TOOLS_FIELD]), ("pro", []))
        self.assertEqual(self.storage.list_aux_conversations()[0][CHAT_MODE_FIELD], "pro")
        snapshot = self.submit(aux)
        self.assertEqual((snapshot["agent"]["id"], snapshot["permission_mode"]), ("tutor", "confirm"))
        self.assertNotIn("write_file", snapshot["allowed_tools"])

    def test_goal_rebaseline_does_not_import_personal_master_or_expand_tools(self):
        row = self.create(chat_mode="smart")
        with patch.object(self.app.goals, "start"):
            goal = self.app.goals.submit({"conversation_id": row["id"], "message": "核对交付物", "request_id": "goal"})
            before = self.storage.get_run_snapshot(goal["run_id"])
            self.configure_master(["register_mcp", "mcp__demo__private", "reset_context", *OPT_IN_TOOLS])
            self.app.goals._rebaseline_snapshot(goal)
            after = self.storage.get_run_snapshot(goal["run_id"])
        self.assertEqual(after["agent"], before["agent"])
        self.assertEqual(after["allowed_tools"], before["allowed_tools"])
        self.assertEqual(after["permission_mode"], "auto")
