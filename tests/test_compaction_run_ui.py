"""压缩轮首/循环共用一次尝试，成功圆环采用新估算且不改计费。"""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from naiba.app import NaibaChatApp
from naiba.core.history import build_model_history
from naiba.run.chat import ConversationRunMixin
from naiba.skills.agent import SkillAgent
from naiba.storage.store import ChatStorage

ROOT = Path(__file__).resolve().parents[1]


class CompactionRunAttemptTests(unittest.TestCase):
    def setUp(self):
        self.rows = [{"id": "input", "role": "user", "content": "当前问题", "metadata": {}}]
        self.mixin = ConversationRunMixin()
        self.config = SimpleNamespace(data={"auto_compaction": {"mode": "auto", "threshold_percent": 30}},
                                      reasoning_replay_options=lambda: {}, image_encode_cache_options=lambda: {})
        self.mixin.app = SimpleNamespace(config=self.config,
            tool_registry=SimpleNamespace(schemas=lambda: []),
            storage=SimpleNamespace(get_conversation=lambda _: {"messages": self.rows}))
        self.run = {"conversation_messages": self.rows, "input_message_id": "input"}
        self.events = []
        self.profile = {"kind": "online", "context_window": 10000, "context_window_source": "configured"}
        fit = mock.patch.object(SkillAgent, "_context_fits", return_value=(True, 10000, 6000, 9000))
        self.addCleanup(fit.stop)
        self.fit = fit.start()
        compact = mock.patch("naiba.core.compaction.compact_conversation",
                             return_value={"compacted": False, "reason": "bad_summary"})
        self.addCleanup(compact.stop)
        self.compact = compact.start()
        def requested(*args, **kwargs):
            kwargs["on_started"]()
            return self.compact.return_value
        self.compact.side_effect = requested

    def start(self, **overrides):
        kwargs = dict(run=self.run, snapshot={"allowed_tools": []}, conversation_id="c1", conv_kind="main",
            frozen_conversation={}, history=[{"role": "user", "content": "当前问题"}], profile=self.profile,
            effective="当前问题", model_key="online:fixture", model_name="fixture", event=self.events.append,
            cancel_event=threading.Event())
        kwargs.update(overrides)
        return self.mixin._maybe_compact_context(**kwargs)

    def loop(self, **overrides):
        kwargs = dict(run=self.run, snapshot={"allowed_tools": []}, conversation_id="c1", conv_kind="main",
            frozen_conversation={}, messages=[{"role": "system", "content": "rules"},
                {"role": "user", "content": "当前问题"}, {"role": "tool", "content": "tool result"}],
            trace_start=2, profile=self.profile, model_key="online:fixture", model_name="fixture",
            pdf_tools=True, video_tools=True, limit=10000, budget=9000, used=6000,
            event=self.events.append, cancel_event=threading.Event())
        kwargs.update(overrides)
        return self.mixin._compact_agent_context(**kwargs)

    def test_one_hint_for_turn_start_and_repeated_tool_steps(self):
        self.config.data["auto_compaction"]["mode"] = "remind"
        self.start()
        self.loop()
        self.loop()
        self.assertEqual([e["action"] for e in self.events], ["hint"])
        self.start(run={"conversation_messages": self.rows})
        self.assertEqual([e["action"] for e in self.events], ["hint", "hint"])
        self.compact.assert_not_called()

    def test_skipped_notice_does_not_consume_later_attempt(self):
        attempt = self.compact.side_effect
        self.compact.side_effect = None
        self.compact.return_value = {"compacted": False, "reason": "region_empty"}
        self.start()
        self.loop()
        self.loop()
        self.assertEqual([e["action"] for e in self.events], ["skipped"])
        self.assertNotIn("_compaction_attempted", self.run)
        self.compact.side_effect = attempt
        self.compact.return_value = {"compacted": True, "freed_est": 400, "region_messages": 5}
        self.assertIn("history", self.loop())
        self.assertEqual([e["action"] for e in self.events], ["skipped", "started", "compacted"])

    def test_failed_turn_start_is_not_retried_by_tool_loop(self):
        self.assertEqual(self.start(), {})
        self.assertTrue(self.run["_compaction_attempted"])
        self.assertEqual(self.loop(), {})
        self.assertEqual(self.start(), {})
        self.compact.assert_called_once()
        self.assertEqual([e["action"] for e in self.events], ["started", "failed"])

    def test_exception_attempt_remains_consumed_for_this_run(self):
        def failed(*args, **kwargs):
            kwargs["on_started"]()
            raise RuntimeError("failed")
        self.compact.side_effect = failed
        with self.assertRaisesRegex(RuntimeError, "failed"):
            self.start()
        self.assertEqual(self.loop(), {})
        self.compact.assert_called_once()

    def test_skipped_checks_leave_attempt_available_and_new_run_gets_its_own_attempt(self):
        self.fit.return_value = (True, 10000, 1, 9000)
        self.assertEqual(self.start(), {})
        self.assertNotIn("_compaction_attempted", self.run)
        self.fit.return_value = (True, 10000, 6000, 9000)
        self.start()
        self.start(run={"conversation_messages": self.rows})
        self.assertEqual(self.compact.call_count, 2)

    def test_success_waits_for_complete_request_before_reporting_context(self):
        self.compact.return_value = {"compacted": True, "context_tokens_after": 1200,
                                    "freed_est": 5, "region_messages": 8}
        self.assertTrue(self.start()["rebuilt"])
        payload = self.events[-1]
        self.assertNotIn("context_tokens", payload, "纯历史估算不代表完整请求占用")
        self.assertEqual(payload["model_key"], "online:fixture")
        self.assertEqual(payload["context_limit_source"], "configured")
        self.assertEqual(payload["used"], 6000)
        self.assertEqual(self.loop(), {})
        self.compact.assert_called_once()

    def test_loop_defers_estimate_until_actual_request_is_rebuilt(self):
        self.compact.return_value = {"compacted": True, "context_tokens_after": 1200}
        result = self.loop()
        self.assertIn("history", result)
        self.assertNotIn("context_tokens", self.events[-1])

    def test_unexpected_loop_failure_redacts_profile_and_header_credentials(self):
        self.profile["api_key"] = "configured-credential-value"
        with mock.patch.object(self.mixin, "_maybe_compact_context", side_effect=RuntimeError(
            "HTTP 401 invalid key configured-credential-value; Bearer header-credential-value",
        )):
            self.assertEqual(self.loop(), {})
        payload = self.events[-1]
        self.assertEqual(payload["reason"], "RuntimeError")
        self.assertIn("HTTP 401 invalid key", payload["error"])
        self.assertNotIn("credential-value", payload["error"])
        self.assertNotIn("credential-value", payload["message"])

    def test_failure_event_keeps_diagnostic_error_and_preserves_context(self):
        self.compact.return_value = {"compacted": False, "reason": "model_error", "error": "unsupported max_tokens"}
        self.start()
        payload = self.events[-1]
        self.assertEqual(payload["error"], "unsupported max_tokens")
        self.assertIn("unsupported max_tokens", payload["message"])
        self.assertNotIn("context_tokens", payload)


class CompactionRequestEstimateTests(unittest.TestCase):
    def run_agent(self, *, pending=False, compact=None, replies=None, output_limit=1024):
        events, requests = [], []
        context = {"context_estimate_pending": pending, "model_key": "online:estimate",
                   "context_limit_source": "configured", "compact_context": compact}
        schemas = [{"name": "echo", "description": "Echo a supplied value",
                    "parameters": {"type": "object", "properties": {
                        "text": {"type": "string", "description": "Detailed parameter guidance. " * 80}}}}]
        registry = SimpleNamespace(
            schemas=lambda: schemas, side_effect=lambda _: False,
            media_declaration=lambda _: {"extract": "none", "policy": "never"},
            execute=lambda *_: (True, "tool result for current question"),
        )
        responses = list(replies or ["done"])

        def complete(profile, messages, options, event):
            requests.append({"messages": copy.deepcopy(messages), "options": copy.deepcopy(options),
                             "estimates": len([e for e in events if e.get("action") == "estimated"])})
            return responses.pop(0)

        agent = SkillAgent(SimpleNamespace(scan=lambda: []), None, complete, None)
        agent.run(
            "current question", [{"role": "user", "content": "current question"}],
            {"kind": "online", "model": "probe", "context_window": 128000},
            {"stream": False, "max_tokens": output_limit}, {"mode": "auto", "skill_ids": []},
            [], "User system requirements. " * 30, ["echo"], events.append,
            tool_registry=registry, run_context=context,
        )
        return events, requests, context

    def assert_complete_estimate(self, estimate, request):
        messages, options = request["messages"], request["options"]
        history = sum(SkillAgent._replay_footprint_tokens(item) for item in messages[1:])
        system = SkillAgent._estimate_content_tokens(messages[0]["content"])
        tools = SkillAgent._estimate_serialized_tokens(options["tools"])
        self.assertGreater(system, 0)
        self.assertGreater(tools, 0)
        self.assertEqual(estimate["context_tokens"], history + system + tools + 512)
        self.assertEqual(estimate["model_key"], "online:estimate")
        self.assertEqual(estimate["context_limit_source"], "configured")
        self.assertEqual(estimate["limit"], 128000)
        self.assertEqual([m["content"] for m in messages if m.get("content") == "current question"],
                         ["current question"], "当前输入不重复计算")

    def test_turn_start_estimate_includes_system_schema_and_framing_before_request(self):
        events, requests, context = self.run_agent(pending=True)
        estimates = [event for event in events if event.get("action") == "estimated"]
        self.assertEqual(len(estimates), 1)
        self.assertEqual(requests[0]["estimates"], 1, "估算应在模型请求前可见")
        self.assertFalse(context["context_estimate_pending"])
        self.assert_complete_estimate(estimates[0], requests[0])

    def test_output_reserve_is_not_reported_as_existing_context(self):
        first, _, _ = self.run_agent(pending=True, output_limit=1024)
        second, _, _ = self.run_agent(pending=True, output_limit=20000)
        first_estimate = next(e["context_tokens"] for e in first if e.get("action") == "estimated")
        second_estimate = next(e["context_tokens"] for e in second if e.get("action") == "estimated")
        self.assertEqual(first_estimate, second_estimate)

    def test_normal_request_has_no_compaction_estimate(self):
        events, _, _ = self.run_agent()
        self.assertFalse(any(e.get("action") == "estimated" for e in events))

    def test_consumed_pending_flag_does_not_emit_again_for_next_tool_request(self):
        action = json.dumps({"type": "tool", "tool": "echo", "arguments": {"text": "value"}})
        events, requests, _ = self.run_agent(pending=True, replies=[action, "done"])
        self.assertEqual(len(requests), 2)
        self.assertEqual([request["estimates"] for request in requests], [1, 1])
        self.assertEqual(len([e for e in events if e.get("action") == "estimated"]), 1)

    def test_loop_compaction_estimates_rebuilt_history_and_pending_tool_trace(self):
        action = json.dumps({"type": "tool", "tool": "echo", "arguments": {"text": "value"}})
        def compact(messages, trace_start, limit, budget, used):
            return {"history": [{"role": "user", "content": "summary"},
                                {"role": "user", "content": "current question"}],
                    "limit": limit, "budget": budget}

        events, requests, context = self.run_agent(compact=compact, replies=[action, "done"])
        estimates = [e for e in events if e.get("action") == "estimated"]
        self.assertEqual([request["estimates"] for request in requests], [0, 1])
        self.assertEqual(len(estimates), 1)
        self.assertFalse(context["context_estimate_pending"])
        self.assert_complete_estimate(estimates[0], requests[1])
        self.assertEqual(len([item for item in requests[1]["messages"] if item["role"] == "tool"]), 1)


@unittest.skipUnless(shutil.which("node"), "需要 Node.js 执行真实圆环渲染函数")
class LocalCompactionApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = ChatStorage(Path(tmp.name) / "chat.db")
        self.cid = self.storage.create_conversation()["id"]
        self.storage.add_message(self.cid, "user", "请保留目标，下一步验证登录页面")
        self.tail = self.storage.add_message(self.cid, "assistant", "记录" * 6000 + "已完成页面", {
            "usage": {"context_tokens": 32000, "context_limit": 32000, "input_tokens": 31000},
        })["id"]

    def request(self, **body):
        # 没有模型、工具或供应商也必须可以完成整个流程。
        return NaibaChatApp.api_local_compaction(SimpleNamespace(storage=self.storage), self.cid, body)

    def test_apply_replays_exact_preview_and_undo_recovers_originals(self):
        pending = self.storage.add_message(self.cid, "user", "待确认插话", {"interjection": True})
        before = self.storage.get_conversation(self.cid)
        preview, status = self.request(preview=True)
        self.assertEqual(status, 200)
        self.assertEqual(self.storage.get_conversation(self.cid), before)
        self.assertIn("下一步验证登录页面", preview["summary"])
        self.assertNotIn("待确认插话", preview["summary"])
        self.assertNotEqual(pending["id"], preview["marker_row_id"])
        self.assertEqual(self.request(preview=False, preview_id="stale")[1], 409)
        result, status = self.request(preview=False, preview_id=preview["preview_id"], summary="伪造的摘录")
        self.assertEqual(status, 201)
        self.assertEqual(result["marker_message_id"], self.tail)
        self.assertEqual(result["summary"], preview["summary"])
        after = self.storage.get_conversation(self.cid)
        history = build_model_history(after["messages"])
        self.assertEqual(len(history), 1)
        self.assertIn(preview["summary"], history[0]["content"])
        self.assertEqual(self.request(preview=False, preview_id=preview["preview_id"])[1], 409)
        self.assertTrue(self.storage.clear_compaction_marker(self.tail))
        self.assertEqual(self.storage.get_conversation(self.cid)["messages"], before["messages"])

    def test_no_preview_or_new_messages_cannot_be_applied(self):
        self.assertEqual(self.request(preview=False)[1], 400)
        self.assertEqual(self.request(preview=1)[1], 400)
        preview, _ = self.request(preview=True)
        self.storage.add_message(self.cid, "user", "新消息")
        self.assertEqual(self.request(preview=False, preview_id=preview["preview_id"])[1], 409)
        self.assertEqual(len(build_model_history(self.storage.get_conversation(self.cid)["messages"])), 3)


class CompactionRingUITests(unittest.TestCase):
    def test_compaction_updates_ring_preserves_cost_and_real_usage_replaces_estimate(self):
        script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const nodes=new Map(),toasts=[],activities=[],timers=new Set();
function node(){const classes=new Set();return {textContent:'',title:'',open:false,showModal(){this.open=true;},
 close(){this.open=false;},style:{setProperty(k,v){this[k]=v;}},
 classList:{add:v=>classes.add(v),remove:(...v)=>v.forEach(x=>classes.delete(x)),
 toggle(v,on){if(on)classes.add(v);else classes.delete(v);},contains:v=>classes.has(v)}};}
const $=s=>{if(!nodes.has(s))nodes.set(s,node());return nodes.get(s);};
const state={conversationId:'c1',chatBusy:true,contextUsage:null,bootstrap:{model_profiles:[]}};
const context=vm.createContext({state,$,toast:s=>toasts.push(s),selectedProvider:()=>({}),
 effectiveModelContextWindow:(profile,model)=>Number(profile?.model_overrides?.[model]?.context_window||profile?.context_window||0),
 goalIsActive:()=>false,goalDraftEnabled:()=>false,updateContextComposerLock(){},
 window:{setInterval(update){timers.add(update);return update;},clearInterval(update){timers.delete(update);}}});
const media=fs.readFileSync('public/js/03-media.js','utf8');
const ring=media.slice(media.indexOf('export function setContextUsage('),media.indexOf('export function updateContextComposerLock('))
 .replace(/^export /gm,'');
const chat=fs.readFileSync('public/js/12-chat-input.js','utf8');
const handlers=chat.slice(chat.indexOf('function clearCompactionIndicator('),chat.indexOf('function handleContextFullEvent('));
const stream=fs.readFileSync('public/js/11-run-stream.js','utf8');
const timing=stream.slice(stream.indexOf('export function showElapsedStatus('),stream.indexOf('export function settleReconnectStatus('))
 .replace(/^export /gm,'');
vm.runInContext(ring+'\n'+timing+'\n'+handlers,context);
const old={input_tokens:6000,output_tokens:100,total_tokens:6100,context_tokens:9500,context_limit:10000,
 context_limit_source:'configured',model_key:'online:fixture',cost:{total:1.5}};
context.setContextUsage(old);
assert.equal(state.contextPercent,95);
const dialog=$('#contextWarningDialog');
assert.equal(dialog.open,false,'已过自动整理线，等待整理结果');
dialog.showModal();
const eventContext={row:node(),setActivity(value){activities.push(value);}};
context.showElapsedStatus('正在思考');
const previousTimer=state.elapsedTimer;
context.handleCompactionEvent({action:'started'},eventContext);
assert.equal(dialog.open,false,'开始整理撤掉旧用量提醒');
assert.equal(timers.has(previousTimer),false,'开始整理时取消上一条状态计时');
assert.equal(timers.size,1);
for(const update of timers) update();
assert.match($('#runtimeStatus').textContent,/^正在整理上下文/);
context.handleCompactionEvent({action:'failed',message:'failure'},eventContext);
assert.equal(timers.size,0,'整理失败后停止计时');
assert.equal($('#runtimeStatus').textContent,'正在处理');
assert.equal(state.contextUsage,old,'失败不能假装降低上下文');
assert.equal(state.contextPercent,95);
context.handleCompactionEvent({action:'compacted',limit:10000,
 context_limit_source:'configured',model_key:'online:fixture',region_messages:8},eventContext);
assert.equal(state.contextUsage.context_pending,true);
assert.equal(state.contextUsage.context_tokens,null);
assert.equal($('#contextPercentLabel').textContent,'上下文 --');
assert.equal(state.contextUsage.cost,old.cost);
const toastCount=toasts.length,activityCount=activities.length;
context.handleCompactionEvent({action:'estimated',context_tokens:2000,limit:10000,
 context_limit_source:'configured',model_key:'online:fixture'},eventContext);
assert.equal(toasts.length,toastCount,'占用估算不重复弹整理完成提示');
assert.equal(activities.length,activityCount,'占用估算不改当前工作状态');
assert.equal(state.contextUsage.context_pending,false);
assert.equal(state.contextPercent,20);
assert.equal($('#contextUsageRing').style['--context-percent'],'20.0');
assert.equal(state.contextUsage.input_tokens,6000);
assert.equal(state.contextUsage.output_tokens,100);
assert.equal(state.contextUsage.total_tokens,6100);
assert.equal(state.contextUsage.cost,old.cost);
assert.ok($('#contextUsageSummary').textContent.includes('估算'));
assert.ok($('#contextPercentLabel').textContent.includes('估算'));
assert.equal($('#contextUsageRing').classList.contains('danger'),false);
context.setContextUsage({...old,context_tokens:2400});
assert.equal(state.contextPercent,24);
assert.equal($('#contextUsageSummary').textContent.includes('估算'),false);
context.handleCompactionEvent({action:'compacted'},eventContext);
assert.equal(state.contextUsage.context_tokens,null,'旧事件没有新估算，不能继续显示旧占用');
assert.equal(state.contextUsage.context_pending,true);
assert.equal(state.contextUsage.cost,old.cost,'等待完整估算也保留真实计费');
assert.equal($('#contextPercentLabel').textContent,'上下文 --');
state.chatRunId='r2';
const beforeHints=toasts.length;
state.bootstrap.settings={auto_compaction:{mode:'remind',threshold_percent:70}};
context.noteContextCompaction({action:'hint'},node(),'r2');
context.noteContextCompaction({action:'hint'},node(),'r2');
context.setContextUsage(old);
assert.equal(toasts.length,beforeHints+1,'重连后只提醒一次');
assert.equal(dialog.open,false,'收到整理提醒后不再弹窗');
state.chatRunId='r3';
context.noteContextCompaction({action:'hint'},node(),'r3');
assert.equal(toasts.length,beforeHints+2,'下一轮可重新提醒');
state.chatRunId='r4';
state.bootstrap.settings={context_warning_percent:60,auto_compaction:{mode:'auto',threshold_percent:70}};
context.setContextUsage({...old,context_tokens:6500});
assert.equal(dialog.open,true,'主动配置的较早提醒仍有效');
context.setContextUsage({...old,context_estimated:true,context_tokens:10000});
assert.equal(dialog.open,false);
assert.equal(state.contextAtCeiling,false,'估算满量不锁输入');
context.setContextUsage({...old,context_tokens:10000});
assert.equal(state.contextAtCeiling,true,'真实满量锁输入');
"""
        result = subprocess.run([shutil.which("node"), "-"], input=script, text=True, encoding="utf-8",
                                cwd=ROOT, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
