"""Responses 原生压缩只走现有模型请求链；所有传输在 NetIO 边界替换。"""
from __future__ import annotations

import io
import json
import unittest
import urllib.error
from unittest import mock

from naiba import net
from naiba.config import ConfigStore, apply_model_override
from naiba.core.contracts import (
    MODEL_SESSION_SCOPE_OPTION, NATIVE_COMPACTION_FIELD, NATIVE_COMPACTION_ITEM, NATIVE_COMPACTION_OPTION,
    NETWORK_SEND_COUNT_KEY, OBSERVE_NETWORK_SENDS_OPTION,
)
from naiba.llm.profiles import resolve_profile_with_override
from naiba.llm.protocols import ProtocolMixins, native_compaction_scope
from naiba.llm.runtime import ModelRuntime
from naiba.llm.stream import NativeCompactionError


PROFILE = {
    "kind": "online", "id": "test-relay", "name": "Relay", "api_key": "fixture-only",
    "base_url": "http://127.0.0.1:49687/v1", "model": "test-model", "request_format": "codex_responses",
    NATIVE_COMPACTION_FIELD: True,
}
ITEM = {"type": "compaction", "id": "cmp_01", "encrypted_content": "opaque+/fixture=="}
USAGE = {"input_tokens": 321, "output_tokens": 12, "input_tokens_details": {"cached_tokens": 128}}
MESSAGES = [{"role": "system", "content": "保留系统指令"}, {"role": "user", "content": "继续"}]
OPTIONS = {
    "stream": True, "tools": [{"name": "read_file", "description": "读取文件"}],
    MODEL_SESSION_SCOPE_OPTION: ("conversation-1", ""), OBSERVE_NETWORK_SENDS_OPTION: True,
}
FALLBACK = {"role": "user", "content": "安全的本地回退文本"}


def history(**extra):
    replay = {"item": dict(ITEM), "scope": native_compaction_scope(PROFILE), **extra}
    return {**FALLBACK, NATIVE_COMPACTION_ITEM: replay}


def done(item):
    return {"type": "response.output_item.done", "item": item}


def completed(*items, **fields):
    return {"type": "response.completed", "response": {
        "status": "completed", "output": list(items), "usage": USAGE, **fields,
    }}


def sse(*chunks):
    return io.BytesIO(b"\n".join(
        chunk if isinstance(chunk, bytes) else b"data: " + json.dumps(chunk).encode()
        for chunk in chunks
    ))


def http_error(code):
    return urllib.error.HTTPError(PROFILE["base_url"], code, "fixture", {}, io.BytesIO(json.dumps(ITEM).encode()))


class NativeCompactionTests(unittest.TestCase):
    def setUp(self):
        self.runtime = ModelRuntime()
        self.open = self.enterContext(mock.patch.object(net, "open"))
        self.enterContext(mock.patch.object(net, "proxy_state", return_value={}))
        self.sleep = self.enterContext(mock.patch("naiba.llm.runtime.time.sleep"))
        self.dump = self.enterContext(mock.patch("naiba.llm.runtime._dump_failed_payload"))
        self.events = []
        self.result = {}

    def compact(self, messages=MESSAGES, **extra):
        return self.runtime.complete(PROFILE, messages, {
            **OPTIONS, NATIVE_COMPACTION_OPTION: self.result, **extra,
        }, self.events.append)

    def test_model_declaration_is_strict_explicit_and_does_not_follow_a_model_switch(self):
        overrides = ConfigStore._normalize_model_overrides({
            "enabled": {NATIVE_COMPACTION_FIELD: True}, "disabled": {NATIVE_COMPACTION_FIELD: False},
        })
        config = mock.Mock()
        config.profile.return_value = {**PROFILE, "model_overrides": overrides}
        enabled = resolve_profile_with_override(config, "online:test-relay", "enabled")
        self.assertIs(enabled[NATIVE_COMPACTION_FIELD], True)
        self.assertIs(apply_model_override(enabled, "disabled")[NATIVE_COMPACTION_FIELD], False)
        self.assertNotIn(NATIVE_COMPACTION_FIELD, apply_model_override(enabled, "other"))
        for bad in (1, 0, "true", "false", None, []):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ConfigStore._normalize_single_model_override({NATIVE_COMPACTION_FIELD: bad})

    def test_scope_uses_effective_endpoint_account_provider_and_model(self):
        scope = native_compaction_scope(PROFILE)
        self.assertRegex(scope, r"^[0-9a-f]{64}$")
        self.assertEqual(scope, native_compaction_scope({
            **PROFILE, "name": "Renamed", "base_url": PROFILE["base_url"] + "/responses/", "temperature": 0.2,
        }))
        for field, value in (("id", "other"), ("model", "other"), ("api_key", "rotated"),
                             ("base_url", "https://relay.invalid/v1")):
            self.assertNotEqual(scope, native_compaction_scope({**PROFILE, field: value}))
        for invalid in ({NATIVE_COMPACTION_FIELD: 1}, {NATIVE_COMPACTION_FIELD: False},
                        {"request_format": "openai_chat"}, {"kind": "local"}, {"model": ""}, {"base_url": ""}):
            self.assertEqual(native_compaction_scope({**PROFILE, **invalid}), "")
        self.assertEqual(native_compaction_scope({k: v for k, v in PROFILE.items() if k != NATIVE_COMPACTION_FIELD}), "")

    def test_trigger_requires_stream_declared_responses_and_new_result_container(self):
        for profile, options in (
            ({NATIVE_COMPACTION_FIELD: False}, {}), ({NATIVE_COMPACTION_FIELD: "true"}, {}),
            ({"request_format": "openai_chat"}, {}), ({}, {"stream": False}), ({}, {"stream": 1}),
            ({}, {NATIVE_COMPACTION_OPTION: []}), ({}, {NATIVE_COMPACTION_OPTION: {"item": ITEM}}),
        ):
            with self.subTest(profile=profile, options=options), self.assertRaises(ValueError):
                self.runtime.complete({**PROFILE, **profile}, MESSAGES, {
                    **OPTIONS, NATIVE_COMPACTION_OPTION: {}, **options,
                })
        self.open.assert_not_called()

    def test_only_extra_input_is_trigger_and_compaction_is_never_assistant_output(self):
        self.open.side_effect = [
            sse({"type": "response.output_text.delta", "delta": "正常正文"}, completed()),
            sse(b": keepalive", {"type": "response.output_text.delta", "delta": "不应显示"},
                {"type": "response.reasoning_summary_text.delta", "delta": "不应显示"},
                {"type": "response.output_item.added", "item": {"type": "function_call", "name": "read_file"}},
                done({**ITEM, "status": "completed", "extra": "不回传"}),
                completed({"type": "function_call", "name": "read_file", "arguments": "{}"}, ITEM)),
        ]
        self.assertEqual(self.runtime.complete(PROFILE, MESSAGES, OPTIONS), "正常正文")
        raw_sink = mock.Mock()
        with mock.patch("naiba.llm.runtime._cache_debug_enabled", return_value=True), \
                mock.patch("naiba.llm.runtime._debug_wire_digest") as debug, \
                mock.patch("naiba.llm.stream._debug_empty_stream_evidence") as empty:
            self.assertEqual(self.compact(raw_content_sink=raw_sink), "")
        debug.assert_not_called()
        empty.assert_not_called()
        raw_sink.assert_not_called()
        self.assertEqual(self.events, [])
        self.assertEqual(self.result, {"item": ITEM})
        self.assertEqual(self.runtime.last_usage["total_tokens"], 333)
        self.assertEqual(self.runtime.last_usage["cached_tokens"], 128)
        self.assertEqual(self.runtime.last_finish_reason, "completed")
        self.assertEqual((self.runtime.last_reasoning, self.runtime.last_reasoning_id), ("", ""))
        self.assertNotIn(ITEM["encrypted_content"], str(self.runtime.last_diagnostics))
        self.sleep.assert_not_called()
        normal, native = [call.args[0] for call in self.open.call_args_list]
        self.assertEqual(normal.full_url, native.full_url)
        self.assertEqual(normal.header_items(), native.header_items())
        body = json.loads(native.data)
        self.assertEqual(body["input"].pop(), {"type": "compaction_trigger"})
        self.assertEqual(body, json.loads(normal.data))
        self.assertEqual(body["instructions"], MESSAGES[0]["content"])
        self.assertEqual(body["tools"][0]["name"], "read_file")
        self.assertEqual(body["prompt_cache_key"], native.get_header("Session-id"))

    def test_done_then_completion_without_output_and_aggregate_only_without_id(self):
        anonymous = {"type": "compaction", "encrypted_content": "  opaque  "}
        self.open.side_effect = [
            sse(done(ITEM), {"type": "response.completed", "response": {"usage": USAGE}}),
            sse(b"event: response.completed", {"response": {"output": [anonymous]}}),
        ]
        self.compact()
        self.assertEqual(self.result, {"item": ITEM})
        self.result = {}
        self.compact()
        self.assertEqual(self.result, {"item": anonymous})
        self.assertEqual(self.runtime.last_usage, {})

    def test_identical_anonymous_done_and_completed_are_one_item(self):
        anonymous = {"type": "compaction", "encrypted_content": "x" * 1300}
        self.open.return_value = sse(done(anonymous), completed(dict(anonymous)))
        self.assertEqual(self.compact(), "")
        self.assertEqual(self.result, {"item": anonymous})
        self.assertEqual(self.runtime.last_diagnostics[NETWORK_SEND_COUNT_KEY], 1)
        self.open.assert_called_once()

    def test_missing_conflicting_empty_failed_or_truncated_never_publish_or_retry(self):
        other = {**ITEM, "id": "cmp_02"}
        anonymous = {"type": "compaction", "encrypted_content": "one"}
        for chunks in (
            (), (done(ITEM),), (done(ITEM), b"data: [DONE]"), (done(ITEM), b"data: {"),
            (completed(),), (completed({"type": "message", "content": []}),),
            (done(ITEM), completed(other)), (completed(ITEM, other),), (completed(anonymous, anonymous),),
            (done(ITEM), done(ITEM), completed(ITEM)), (completed(ITEM, ITEM),),
            (done(anonymous), done(anonymous), completed(anonymous)),
            (done(anonymous), completed({**anonymous, "encrypted_content": "two"})),
            (done(anonymous), completed({**anonymous, "extra": "not identical"})),
            (done(ITEM), completed({**ITEM, "encrypted_content": "conflict"})),
            (completed({**ITEM, "encrypted_content": " \t"}),), (completed({**ITEM, "encrypted_content": 1}),),
            (completed({**ITEM, "id": []}),), (completed({**ITEM, "status": "incomplete"}),),
            (completed(ITEM, status="failed"),), (completed(ITEM, status="incomplete"),),
            (completed(ITEM, incomplete_details={"reason": "max_output_tokens"}),),
            (completed(ITEM, finish_reason="length"),),
            ({**completed(ITEM), "finish_reason": "max_output_tokens"},),
            (done(ITEM), {"type": "response.failed", "response": {"error": ITEM}}, completed(ITEM)),
            (done(ITEM), {"type": "error", "message": ITEM["encrypted_content"]}, completed(ITEM)),
            (done(ITEM), {"type": "response.incomplete", "response": {"usage": USAGE}}, completed(ITEM)),
        ):
            with self.subTest(chunks=chunks):
                self.result = {}
                self.open.reset_mock()
                self.open.return_value = sse(*chunks)
                with self.assertRaises(NativeCompactionError) as caught:
                    self.compact()
                self.assertEqual(self.result, {})
                self.assertNotIn(ITEM["encrypted_content"], str(caught.exception))
                self.open.assert_called_once()
        self.assertEqual(self.runtime.last_usage["input_tokens"], 321)
        self.assertEqual(self.runtime.last_finish_reason, "length")
        self.assertEqual(self.events, [])
        self.sleep.assert_not_called()

    def test_replay_only_same_scope_and_never_send_internal_budget_or_fallback(self):
        for extra in ({}, {"tokens": 0}, {"tokens": 844}):
            replay = history(**extra)
            self.assertEqual(ProtocolMixins._responses_input([replay]), [FALLBACK])
            self.open.return_value = sse({"type": "response.output_text.delta", "delta": "继续回答"}, completed())
            with mock.patch("naiba.llm.runtime._cache_debug_enabled", return_value=True), \
                    mock.patch("naiba.llm.runtime._debug_wire_digest") as debug:
                self.assertEqual(self.runtime.complete(PROFILE, [replay, *MESSAGES], OPTIONS, self.events.append), "继续回答")
            debug.assert_not_called()
            body = json.loads(self.open.call_args.args[0].data)
            self.assertEqual(body["input"], [ITEM, MESSAGES[1]])
            self.assertEqual(replay, history(**extra))
        self.assertNotIn(ITEM["encrypted_content"], str(self.events))
        self.assertNotIn(ITEM["encrypted_content"], str(self.runtime.last_diagnostics))

    def test_other_targets_receive_fallback_text_only(self):
        for override in ({"request_format": "openai_chat"}, {"model": "other"}, {"api_key": "other"},
                         {"base_url": "https://other.invalid"}, {"id": "other"}, {NATIVE_COMPACTION_FIELD: False}):
            with self.subTest(override=override):
                self.open.return_value = io.BytesIO(b'{"output_text":"ok","choices":[{"message":{"content":"ok"}}]}')
                self.assertEqual(self.runtime.complete({**PROFILE, **override}, [history(tokens=42)], {}), "ok")
                wire = json.loads(self.open.call_args.args[0].data)
                self.assertEqual(wire.get("input") or wire.get("messages"), [FALLBACK])
                self.assertNotIn(ITEM["encrypted_content"], str(wire))

    def test_arbitrary_user_controls_and_bad_envelopes_are_not_forwarded(self):
        messages = [
            {**FALLBACK, "type": "compaction_trigger"}, {**FALLBACK, **ITEM},
            {**FALLBACK, NATIVE_COMPACTION_ITEM: ITEM}, history(scope=""), history(extra="field"),
            history(item={**ITEM, "type": "compaction_trigger"}), history(item={**ITEM, "additional": 1}),
            {**history(), "type": "compaction_trigger"}, history(item={**ITEM, "encrypted_content": ""}),
            *(history(tokens=bad) for bad in (True, -1, 2.5, "0", None)),
        ]
        self.open.return_value = sse({"type": "response.output_text.delta", "delta": "ok"}, completed())
        self.runtime.complete(PROFILE, messages, OPTIONS)
        self.assertEqual(json.loads(self.open.call_args.args[0].data)["input"], [FALLBACK] * len(messages))

    def test_unsolicited_compaction_never_becomes_text_raw_output_or_diagnostic(self):
        extra = {**ITEM, "content": [{"type": "output_text", "text": "不可见"}]}
        message = {"type": "message", "content": [{"type": "output_text", "text": "可见"}]}
        self.open.side_effect = [
            io.BytesIO(json.dumps({"output": [extra, message]}).encode()),
            sse(done(extra), completed(extra, message)), sse(done(extra), completed(extra)),
        ]
        for stream in (False, True):
            raw = []
            result = self.runtime.complete(PROFILE, MESSAGES, {"stream": stream, "raw_content_sink": raw.append})
            self.assertEqual(result, "可见")
            self.assertEqual(raw[-1], {"type": "done", "content": "可见"})
        with mock.patch("naiba.llm.stream._debug_empty_stream_evidence") as debug, self.assertRaises(RuntimeError):
            self.runtime.complete(PROFILE, MESSAGES, {"stream": True, "request_attempts": 1})
        self.assertNotIn(ITEM["encrypted_content"], str(debug.call_args_list))

    def test_http_retry_keeps_one_trigger_and_opaque_input_out_of_failure_dump(self):
        self.open.side_effect = [http_error(503), sse(completed(ITEM))]
        self.compact([history(tokens=9), *MESSAGES])
        self.assertEqual(self.result, {"item": ITEM})
        self.assertEqual(self.open.call_count, 2)
        for call in self.open.call_args_list:
            self.assertEqual(json.loads(call.args[0].data)["input"], [ITEM, MESSAGES[1], {"type": "compaction_trigger"}])
        self.dump.assert_not_called()
        self.assertNotIn(ITEM["encrypted_content"], str(self.events))

    def test_replay_failure_does_not_echo_provider_details(self):
        self.open.side_effect = [http_error(500), sse({"error": ITEM}), io.BytesIO(json.dumps({"output": [ITEM]}).encode())]
        for stream in (True, True, False):
            with self.assertRaises(RuntimeError) as caught:
                self.runtime.complete(PROFILE, [history()], {"stream": stream, "request_attempts": 1})
            self.assertNotIn(ITEM["encrypted_content"], str(caught.exception))
        self.dump.assert_not_called()
