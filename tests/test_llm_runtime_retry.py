"""守门：在线模型 HTTP 5xx 必须退避重试 + 失败请求体落盘（2026-09-09 实测教训）。

背景：一次 HTTP 500（响应体只有 ``Internal Server Error``，没有结构化错误信息）直接终止
了整轮对话；18 秒后重发同样的请求即成功（供应商侧瞬时故障）。原实现只对 429/502/503/504
重试、且只在「思考回传类 400」时落盘请求体，于是 5xx 既不自愈、也无任何取证。
"""
from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
from unittest import mock

from naiba import net as net_io
from naiba.core.contracts import MODEL_SESSION_SCOPE_OPTION
from naiba.llm.runtime import (
    BEFORE_REQUEST_SEND_OPTION, NETWORK_SEND_COUNT_KEY, OBSERVE_NETWORK_SENDS_OPTION,
    ERROR_DUMP_FILENAME, EmptyModelStreamError, ModelRuntime, RequestSendRejected, _cockpit_session_key,
)

PROFILE = {
    "kind": "online",
    "name": "deepseek",
    "base_url": "https://api.deepseek.com",
    "model": "deepseek-v4-flash",
    "request_format": "codex_responses",
    "api_key": "sk-should-never-be-dumped",
}
MESSAGES = [{"role": "user", "content": "ping"}]
PROFILE_OPENAI = {**PROFILE, "request_format": "openai_chat"}
# 非 DeepSeek 画像（GPT）：openai_chat 下 reasoning_effort 在线可控档。
PROFILE_GPT = {
    **PROFILE,
    "name": "gpt",
    "base_url": "https://api.openai.com",
    "model": "gpt-5",
    "request_format": "openai_chat",
}
# Kimi K3 画像（月之暗面官方 openai_chat）：reasoning_effort 只认 low/high/max。
PROFILE_KIMI = {
    **PROFILE,
    "name": "kimi",
    "base_url": "https://api.moonshot.cn",
    "model": "kimi-k3",
    "request_format": "openai_chat",
}


def sse(chunk: dict) -> bytes:
    """把单个 SSE 事件序列化成一行 bytes。"""
    return ("data: " + json.dumps(chunk, ensure_ascii=False)).encode("utf-8")


# 空流：completed 事件但 output 为空 → 正文/思考/action 皆空。
EMPTY_CODEX_STREAM = [sse({"type": "response.completed", "response": {"output": []}})]
# 有正文的「正常流」必须以收尾事件结束（completed / [DONE]）：2026-10-31 起
# 三无流（无终止原因/无用量/无收尾事件）按被掐断处理，会自动重发一次——
# 夹具还原真实流的形态，别让正常流被误判。
DELTA_CODEX_STREAM = [
    sse({"type": "response.output_text.delta", "delta": "答复"}),
    sse({"type": "response.completed", "response": {}}),
]
EMPTY_OPENAI_STREAM = [sse({"choices": [{"delta": {}}]})]
DELTA_OPENAI_STREAM = [
    sse({"choices": [{"delta": {"content": "答复"}}]}),
    b"data: [DONE]",
]
# 只有思考、没有正文：mimo-v2.5 这类推理模型长思考后可能整轮只回 reasoning_content，
# 正文为空的流对用户等于「气泡里什么都没有」，必须当空流重试而不是直接判失败。
REASONING_ONLY_OPENAI_STREAM = [
    sse({"choices": [{"delta": {"reasoning_content": "先核对一遍参数…"}}]}),
    sse({"choices": [{"delta": {}}]}),
]
# codex_responses 版「有推理零正文」：deepseek-v4.1-flash 高档思考陷入推理循环、
# 正文/工具全空、上游以零计费截断的真实事故形态（2026-09-19 实测，单次约 10 万字符
# 推理、三次重试全部重演）。重试必须沿 high→medium→low 降档打破循环，不能原样重发。
REASONING_ONLY_CODEX_STREAM = [
    sse({"type": "response.reasoning_summary_text.delta", "delta": "再想想……"}),
    sse({"type": "response.completed", "response": {"output": []}}),
]


def http_error(code: int, body: str = "", reason: str = "Internal Server Error") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "https://api.deepseek.com/responses",
        code,
        reason,
        {"Content-Type": "application/json"},
        io.BytesIO(body.encode("utf-8")),
    )


class FakeResponse:
    """够用的 urllib 响应替身：非流式路径只用到 read()/headers。"""

    def __init__(self, payload: dict) -> None:
        self._data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.headers = {"Content-Type": "application/json"}

    def read(self) -> bytes:
        return self._data

    def close(self) -> None:
        return None

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class FakeStreamResponse:
    """可迭代 SSE 响应替身：流式路径按行迭代 bytes（不再用 read()）。"""

    def __init__(self, lines: list[bytes]) -> None:
        self._lines = lines
        self.headers = {"Content-Type": "text/event-stream"}

    def __iter__(self):
        return iter(self._lines)

    def read(self) -> bytes:
        return b""

    def close(self) -> None:
        return None

    def __enter__(self) -> "FakeStreamResponse":
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class NetworkSendObservationTests(unittest.TestCase):
    """Intercept NetIO, not _urlopen_cancelable: exercise the actual dispatch hook."""

    def setUp(self):
        self.runtime = ModelRuntime()
        self.options = {"stream": False, "max_tokens": 64, OBSERVE_NETWORK_SENDS_OPTION: True}
        self.payload = {"choices": [{"message": {"content": "pong"}, "finish_reason": "stop"}]}
        tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="naiba-send-test-"))
        self.enterContext(mock.patch.dict(os.environ, {"NAIBA_ERROR_DUMP_DIR": tmp}))
        self.sleep = self.enterContext(mock.patch("naiba.llm.runtime.time.sleep"))

    def complete(self, **overrides):
        return self.runtime.complete(PROFILE_GPT, MESSAGES, {**self.options, **overrides})

    def test_cache_debug_observes_exact_dispatches_after_rebuild_and_no_text(self):
        import hashlib
        from naiba.core.diagnostics import wire_prefix_fingerprint

        messages = [{"role": "system", "content": "private-system"}]
        messages.extend({"role": "user", "content": f"private-message-{n}"} for n in range(60))
        options = {**self.options, "stream": True, "cancel_event": threading.Event(),
                   "tools": [{"name": "private-tool", "description": "private-description"}]}
        events = []
        with mock.patch("naiba.core.diagnostics.CACHE_DEBUG_ON", True), mock.patch.object(
            net_io, "open", side_effect=[http_error(400, "stream_options"), FakeStreamResponse(DELTA_OPENAI_STREAM)]
        ) as opened:
            self.assertEqual(self.runtime.complete(PROFILE_GPT, messages, options, events.append), "答复")
            with self.assertRaises(RequestSendRejected):
                self.runtime.complete(PROFILE_GPT, messages, {**options, BEFORE_REQUEST_SEND_OPTION: lambda: False}, events.append)
        self.assertEqual(opened.call_count, 2)
        wire = [json.loads(e["lines"][0]) for e in events if e.get("label") == "wire"]
        self.assertEqual([r["send"] for r in wire], [1, 2])
        self.assertEqual([r["first_difference"] for r in wire], [None, "options"])
        self.assertEqual(len(wire[0]["history"]), 60)
        for row, call in zip(wire, opened.call_args_list):
            data = call.args[0].data
            self.assertEqual(row["wire"], hashlib.sha256(data).hexdigest()[:24])
            for key, digest in wire_prefix_fingerprint(json.loads(data)).items():
                self.assertEqual(row[key], digest)
        self.assertNotIn("private-", json.dumps(events))
        self.assertNotIn(PROFILE_GPT["api_key"], json.dumps(events))

    def test_billed_empty_retry_separates_last_usage_and_missing_cache_from_zero(self):
        from naiba.core.usage_stats import UsageMeter

        bill = sse({"usage": {"prompt_tokens": 11, "completion_tokens": 5,
                              "completion_tokens_details": {"reasoning_tokens": 3}}})
        final = sse({"usage": {"prompt_tokens": 13, "completion_tokens": 7,
                               "prompt_tokens_details": {"cached_tokens": 0}}})
        with mock.patch.object(net_io, "open", side_effect=[
            FakeStreamResponse([*REASONING_ONLY_OPENAI_STREAM, bill]),
            FakeStreamResponse([DELTA_OPENAI_STREAM[0], final, b"data: [DONE]"]),
        ]):
            self.assertEqual(self.complete(stream=True), "答复")
        last = self.runtime.last_usage
        self.assertEqual(last["input_tokens"], 13)
        self.assertIs(last["cache_reported"], True)
        diagnostics = self.runtime.last_diagnostics
        previous, = diagnostics["retry_usage"]
        self.assertIs(previous["cache_reported"], False)
        billing = UsageMeter().add(last, diagnostics, failed=False)
        self.assertEqual((billing["requests"], billing["input_tokens"], billing["output_tokens"]), (1, 24, 12))
        self.assertEqual(billing["detail"]["usage_reported"], 2)
        self.assertEqual(billing["detail"]["reasoning_tokens"], 3)
        self.assertEqual(billing["total_tokens"], 36, "思考明细不得重复计费")
        self.assertEqual(billing["detail"]["network_retries"], 1)
        self.assertEqual(billing["detail"]["cache_unreported"], 1)
        with mock.patch.object(net_io, "open", side_effect=http_error(400, "bad request")):
            with self.assertRaises(RuntimeError):
                self.complete()
        self.assertEqual(self.runtime.last_usage, {})
        self.assertNotIn("retry_usage", self.runtime.last_diagnostics)

    def test_nonstream_invalid_reply_retains_only_this_attempt_usage(self):
        with mock.patch.object(net_io, "open", return_value=FakeResponse({
            "choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": 2},
        })):
            with self.assertRaises(RuntimeError):
                self.complete()
        self.assertEqual(self.runtime.last_usage["total_tokens"], 13)
        self.assertFalse(self.runtime.last_usage["cache_reported"])

    def test_counts_each_dispatch_including_failed_transport(self):
        with mock.patch.object(net_io, "open", side_effect=[
            urllib.error.URLError("synthetic disconnect"), http_error(503), FakeResponse(self.payload),
        ]) as opened:
            self.assertEqual(self.complete(), "pong")
        self.assertEqual(opened.call_count, 3)
        self.assertEqual(self.runtime.last_diagnostics[NETWORK_SEND_COUNT_KEY], 3)

    def test_terminal_http_failure_still_counts_dispatch(self):
        with mock.patch.object(net_io, "open", side_effect=http_error(400, "bad request")) as opened:
            with self.assertRaisesRegex(RuntimeError, "HTTP 400"):
                self.complete()
        self.assertEqual(opened.call_count, 1)
        self.assertEqual(self.runtime.last_diagnostics[NETWORK_SEND_COUNT_KEY], 1)

    def test_rejection_never_dispatches_or_retries(self):
        for cancel in (None, threading.Event()):
            for refusal in (False, OSError("synthetic gate failure")):
                with self.subTest(worker=cancel is not None, refusal=type(refusal).__name__):
                    gate = mock.Mock(side_effect=refusal) if isinstance(refusal, Exception) else mock.Mock(return_value=False)
                    events = []
                    with mock.patch.object(net_io, "open") as opened:
                        with self.assertRaises(RequestSendRejected):
                            self.runtime.complete(PROFILE_GPT, MESSAGES, {
                                **self.options, BEFORE_REQUEST_SEND_OPTION: gate, "cancel_event": cancel,
                            }, events.append)
                    opened.assert_not_called()
                    gate.assert_called_once_with()
                    self.assertEqual(self.runtime.last_diagnostics[NETWORK_SEND_COUNT_KEY], 0)
                    self.assertFalse(any("重试" in e.get("message", "") for e in events))
        self.sleep.assert_not_called()

    def test_retry_rechecks_gate_and_preserves_already_sent_count(self):
        gate = mock.Mock(side_effect=[None, False])
        with mock.patch.object(net_io, "open", side_effect=http_error(503)) as opened:
            with self.assertRaises(RequestSendRejected):
                self.complete(**{BEFORE_REQUEST_SEND_OPTION: gate})
        self.assertEqual(opened.call_count, 1)
        self.assertEqual(gate.call_count, 2)
        self.assertEqual(self.runtime.last_diagnostics[NETWORK_SEND_COUNT_KEY], 1)
        self.assertEqual(self.sleep.call_count, 1)

    def test_worker_dispatch_publishes_count_to_calling_thread(self):
        gate = mock.Mock(return_value=None)
        with mock.patch.object(net_io, "open", return_value=FakeResponse(self.payload)) as opened:
            self.assertEqual(self.complete(cancel_event=threading.Event(),
                                           **{BEFORE_REQUEST_SEND_OPTION: gate}), "pong")
        opened.assert_called_once()
        gate.assert_called_once_with()
        self.assertEqual(self.runtime.last_diagnostics[NETWORK_SEND_COUNT_KEY], 1)

    def test_observation_does_not_change_normal_request_bytes(self):
        with mock.patch.object(net_io, "open", side_effect=lambda *a, **kw: FakeResponse(self.payload)) as opened:
            self.complete()
            observed_request = opened.call_args.args[0]
            self.assertEqual(self.runtime.last_diagnostics[NETWORK_SEND_COUNT_KEY], 1)
            self.runtime.complete(PROFILE_GPT, MESSAGES, {"stream": False, "max_tokens": 64})
            normal_request = opened.call_args.args[0]
        self.assertEqual(opened.call_count, 2)
        self.assertEqual(observed_request.data, normal_request.data)
        self.assertEqual(observed_request.header_items(), normal_request.header_items())
        self.assertNotIn(NETWORK_SEND_COUNT_KEY, self.runtime.last_diagnostics)
        wire = json.loads(normal_request.data)
        for key in (BEFORE_REQUEST_SEND_OPTION, OBSERVE_NETWORK_SENDS_OPTION, NETWORK_SEND_COUNT_KEY):
            self.assertNotIn(key, wire)

    def test_pre_dispatch_failure_clears_stale_count_without_faking_zero(self):
        self.runtime.last_diagnostics = {NETWORK_SEND_COUNT_KEY: 77, "existing": "retained"}
        with mock.patch.object(net_io, "open") as opened:
            with self.assertRaises(ValueError):
                self.runtime.complete({**PROFILE_GPT, "kind": "invalid"}, MESSAGES, self.options)
        opened.assert_not_called()
        self.assertEqual(self.runtime.last_diagnostics, {"existing": "retained"})

    def test_cancelled_before_worker_dispatch_does_not_call_gate(self):
        cancel = threading.Event()
        cancel.set()
        gate = mock.Mock(return_value=True)
        with mock.patch.object(net_io, "open") as opened:
            with self.assertRaisesRegex(RuntimeError, "任务已取消"):
                self.complete(cancel_event=cancel, **{BEFORE_REQUEST_SEND_OPTION: gate})
        opened.assert_not_called()
        gate.assert_not_called()
        self.assertNotIn(NETWORK_SEND_COUNT_KEY, self.runtime.last_diagnostics)

    def test_ollama_inline_retry_is_observed_and_gated(self):
        profile = {"kind": "local", "model": "fixture", "request_format": "ollama",
                   "base_url": "http://127.0.0.1:1", "reasoning_effort": "high"}
        first = [json.dumps({"message": {"thinking": "thinking"}, "done": True}).encode()]
        second = [json.dumps({"message": {"content": "pong"}, "done": True}).encode()]
        for allow_retry in (True, False):
            with self.subTest(allow_retry=allow_retry):
                gate = mock.Mock(side_effect=[True, allow_retry])
                with mock.patch.object(net_io, "open", side_effect=[
                    FakeStreamResponse(first), FakeStreamResponse(second),
                ]) as opened:
                    options = {"stream": True, BEFORE_REQUEST_SEND_OPTION: gate}
                    if allow_retry:
                        self.assertEqual(self.runtime.complete(profile, MESSAGES, options), "pong")
                    else:
                        with self.assertRaises(RequestSendRejected):
                            self.runtime.complete(profile, MESSAGES, options)
                expected = 2 if allow_retry else 1
                self.assertEqual(opened.call_count, expected)
                self.assertEqual(gate.call_count, 2)
                self.assertEqual(self.runtime.last_diagnostics[NETWORK_SEND_COUNT_KEY], expected)


class OnlineRetryTests(unittest.TestCase):
    def _run(
        self,
        outcomes: list,
        status=None,
        messages: list | None = None,
        dump_dir: str | None = None,
        options: dict | None = None,
        profile: dict | None = None,
    ) -> tuple[list, str, BaseException | None]:
        """outcomes：按调用顺序生效，异常实例→抛出，dict→非流式响应，list[bytes]→流式响应（末项重复）。

        dump_dir 缺省用独立临时目录，避免把取证文件写进仓库工作区。
        options 缺省非流式（{"stream": False}）；profile 缺省 codex_responses。
        """
        calls: list = []
        if dump_dir is None:
            dump_dir = tempfile.mkdtemp(prefix="naiba-retry-test-")
            self.addCleanup(shutil.rmtree, dump_dir, ignore_errors=True)

        def fake_open(request, timeout, cancel_event=None, opener=None):
            calls.append(request)
            outcome = outcomes[min(len(calls) - 1, len(outcomes) - 1)]
            if isinstance(outcome, BaseException):
                raise outcome
            if isinstance(outcome, list):
                return FakeStreamResponse(outcome)
            return FakeResponse(outcome)

        with mock.patch.object(ModelRuntime, "_urlopen_cancelable", fake_open), \
                mock.patch("naiba.llm.runtime.time.sleep"), \
                mock.patch.dict(os.environ, {"NAIBA_ERROR_DUMP_DIR": dump_dir}, clear=False):
            try:
                content = ModelRuntime().complete(
                    profile or PROFILE,
                    messages or MESSAGES,
                    options if options is not None else {"stream": False},
                    status,
                )
                error = None
            except RuntimeError as exc:
                content, error = "", exc
        return calls, content, error

    def test_cockpit_session_survives_rebuild_and_is_scoped_to_conversation_and_job(self):
        def capture(origin, scope, stream=False, api_key="test"):
            calls, _, error = self._run(
                [REASONING_ONLY_CODEX_STREAM, DELTA_CODEX_STREAM] if stream else [{"output_text": "pong"}],
                profile={**PROFILE, "base_url": origin, "api_key": api_key, "reasoning_effort": "high"},
                options={"stream": stream, MODEL_SESSION_SCOPE_OPTION: scope},
            )
            self.assertIsNone(error)
            self.assertEqual(len(calls), 2 if stream else 1)
            key = calls[0].get_header("Session-id")
            self.assertTrue(key)
            for request in calls:
                self.assertEqual(request.get_header("Session-id"), key)
                self.assertNotIn("Session-id", request.headers)  # must not follow redirects
                body = json.loads(request.data)
                self.assertEqual(body["prompt_cache_key"], key)
                self.assertNotIn(MODEL_SESSION_SCOPE_OPTION, body)
                self.assertNotIn(scope[0], key)
            return key

        local = "http://127.0.0.1:49687/v1"
        main = ("chat-main", "")
        key = capture(local, main, stream=True)
        self.assertEqual(key, capture("http://localhost:49687", main, api_key="changed"))
        self.assertEqual(key, capture("http://[::1]:49687/v1/responses", main))
        other = [("chat-branch", ""), ("chat-main", "job-1"), ("chat-main", "job-2")]
        self.assertEqual(len({key, *(capture(local, scope) for scope in other)}), 4)

    def test_cockpit_session_is_absent_outside_local_responses_or_without_id(self):
        local = "http://127.0.0.1:49687"
        options = {MODEL_SESSION_SCOPE_OPTION: ("chat-main", "")}
        cases = [(url, "codex_responses", options) for url in (
            "https://127.0.0.1:49687", "http://localhost:49688", "http://localhost.example:49687",
            "http://127.0.0.1:49687@example.invalid", "http://user@localhost:49687",
        )]
        cases.extend([(local, "openai_chat", options), (local, "codex_responses", {}),
                      (local, "codex_responses", {MODEL_SESSION_SCOPE_OPTION: ("", "job")})])
        for url, fmt, opts in cases:
            with self.subTest(url=url, fmt=fmt, options=opts):
                response = {"output_text": "pong", "choices": [{"message": {"content": "pong"}}]}
                calls, _, error = self._run([response], profile={**PROFILE, "base_url": url, "request_format": fmt},
                                            options=opts)
                self.assertIsNone(error)
                self.assertIsNone(calls[0].get_header("Session-id"))
                self.assertNotIn("prompt_cache_key", json.loads(calls[0].data))

    def test_cockpit_does_not_mix_generated_and_explicit_identities(self):
        for headers, body in (({"Session-Id": "custom"}, {}), ({"session_id": "custom"}, {}),
                              ({}, {"prompt_cache_key": "custom"})):
            self.assertFalse(_cockpit_session_key("http://localhost:49687/v1/responses",
                                                 ("chat-main", ""), headers, body))

    def test_http_500_is_retried_then_raises(self) -> None:
        events: list[dict] = []
        calls, _content, error = self._run([http_error(500)] * 4, status=events.append)
        # attempts = 4：A0 注入型兜底启用时下限 +1（见 runtime 里 attempts 计算处注释）。
        self.assertEqual(len(calls), 4, "HTTP 500 必须重试到次数上限")
        self.assertIsNotNone(error)
        self.assertIn("HTTP 500", str(error))
        retry_notes = [
            str(event.get("message") or "")
            for event in events
            if event.get("type") == "status" and "重试" in str(event.get("message") or "")
        ]
        self.assertTrue(
            any("HTTP 500" in note for note in retry_notes),
            f"重试状态提示必须带状态码，实际：{retry_notes}",
        )

    def test_http_500_then_success_returns_content(self) -> None:
        calls, content, error = self._run([
            http_error(500),
            {"output_text": "pong", "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}},
        ])
        self.assertIsNone(error)
        self.assertEqual(content, "pong", "重试成功后应当正常返回内容")
        self.assertEqual(len(calls), 2)

    def test_http_400_is_not_retried(self) -> None:
        calls, _content, error = self._run([http_error(400, "bad request", "Bad Request")])
        self.assertEqual(len(calls), 1, "普通 400 不得重试")
        self.assertIsNotNone(error)

    # ---- 三无流（无终止原因/无用量/无收尾事件）按被掐断处理（2026-10-31） ----

    def test_stream_cut_once_is_retried_and_returns_content(self) -> None:
        """被掐断的半截稿（三无流）不当正常完成：自动重发一次，重发成功就返回。"""
        events: list[dict] = []
        cut = [sse({"choices": [{"delta": {"content": "半截"}}]})]  # 无 [DONE]/usage/finish_reason
        good = [sse({"choices": [{"delta": {"content": "完整"}}]}), b"data: [DONE]"]
        calls, content, error = self._run(
            [cut, good], status=events.append,
            options={"stream": True}, profile=PROFILE_GPT)
        self.assertIsNone(error)
        self.assertEqual(content, "完整", "半截稿不能当结果，重发的完整稿才是结果")
        self.assertEqual(len(calls), 2)
        notes = [str(e.get("message") or "") for e in events if e.get("type") == "status"]
        self.assertTrue(any("掐断" in note for note in notes), f"必须告知用户掐断重发，实际：{notes}")

    def test_stream_cut_twice_fails_with_clear_message(self) -> None:
        """重发仍被掐断：如实失败，不无限重发；文案要点名「疑似线路抖动」。"""
        cut = [sse({"choices": [{"delta": {"content": "半截"}}]})]
        calls, _content, error = self._run([cut], options={"stream": True}, profile=PROFILE_GPT)
        self.assertIsNotNone(error)
        self.assertIn("掐断", str(error))
        self.assertIn("重发", str(error))
        self.assertEqual(len(calls), 2, "只自动重发一次")

    def test_stream_without_done_but_with_finish_reason_is_normal(self) -> None:
        """有终止原因/有用量任一即正常完成：对不回 [DONE] 的网关不误伤。"""
        stream = [sse({"choices": [{"delta": {"content": "答复"}, "finish_reason": "stop"}]})]
        calls, content, error = self._run([stream], options={"stream": True}, profile=PROFILE_GPT)
        self.assertIsNone(error)
        self.assertEqual(content, "答复")
        self.assertEqual(len(calls), 1)

    def test_5xx_dumps_sanitized_payload(self) -> None:
        long_image = "A" * 200_000
        messages = [{
            "role": "user",
            "content": [
                {"type": "text", "text": "看图"},
                {"type": "image", "data": long_image, "media_type": "image/jpeg"},
            ],
        }]
        with tempfile.TemporaryDirectory() as tmp:
            _calls, _content, error = self._run([http_error(500, "private-response-body")], messages=messages, dump_dir=tmp)
            self.assertIsNotNone(error)
            path = os.path.join(tmp, ERROR_DUMP_FILENAME)
            self.assertTrue(os.path.exists(path), "5xx 必须落盘请求体")
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            parsed = json.loads(text)
            self.assertEqual(parsed["status"], 500)
            self.assertEqual(parsed["reason"], "server-error")
            self.assertIn("payload", parsed)
            self.assertNotIn(long_image[:200], text, "base64 图片必须被截断，不能原样落盘")
            self.assertIn("<str:2000", text, "超长字段应带自述长度的占位符")
            self.assertNotIn(PROFILE["api_key"], text, "API Key 绝不能落盘")
            for secret in ("看图", "private-response-body", "api.deepseek.com", "data:image", long_image[:24]):
                self.assertNotIn(secret, text)

    def test_plain_400_does_not_dump(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._run([http_error(400, "bad request", "Bad Request")], dump_dir=tmp)
            self.assertFalse(os.path.exists(os.path.join(tmp, ERROR_DUMP_FILENAME)))

    def test_reasoning_400_still_dumps(self) -> None:
        body = json.dumps({
            "error": {"message": "The `reasoning_text` in the thinking mode must be passed back to the API."},
        })
        with tempfile.TemporaryDirectory() as tmp:
            _calls, _content, error = self._run([http_error(400, body, "Bad Request")], dump_dir=tmp)
            self.assertIsNotNone(error)
            path = os.path.join(tmp, ERROR_DUMP_FILENAME)
            self.assertTrue(os.path.exists(path), "思考回传类 400 仍要落盘（既有取证能力不得回退）")
            with open(path, encoding="utf-8") as handle:
                parsed = json.loads(handle.read())
            self.assertEqual(parsed["reason"], "reasoning-passback")

    def test_codex_empty_stream_is_retried_then_raises(self) -> None:
        events: list[dict] = []
        calls, _content, error = self._run(
            [EMPTY_CODEX_STREAM], status=events.append, options={"stream": True})
        self.assertEqual(len(calls), 4, "codex 空流必须重试到次数上限")
        self.assertIsInstance(error, EmptyModelStreamError)
        self.assertIn("没有文本内容", str(error))
        retry_notes = [
            str(event.get("message") or "")
            for event in events
            if event.get("type") == "status" and "空响应" in str(event.get("message") or "")
        ]
        self.assertTrue(retry_notes, f"空流重试必须带状态提示，实际：{retry_notes}")

    def test_codex_empty_then_delta_returns_content(self) -> None:
        calls, content, error = self._run(
            [EMPTY_CODEX_STREAM, DELTA_CODEX_STREAM], options={"stream": True})
        self.assertIsNone(error)
        self.assertEqual(content, "答复", "空流重试成功后应返回正文")
        self.assertEqual(len(calls), 2)

    def test_openai_chat_empty_stream_is_not_retried(self) -> None:
        calls, _content, error = self._run(
            [EMPTY_OPENAI_STREAM], options={"stream": True}, profile=PROFILE_OPENAI)
        self.assertEqual(len(calls), 1, "其它在线格式的空流不得纳入重试")
        self.assertIsNotNone(error)
        self.assertNotIsInstance(error, EmptyModelStreamError)

    def test_reasoning_only_stream_is_retried_then_raises(self) -> None:
        """有思考无正文：整轮按空流退避重试，不能把"空白回答"交给上层。"""
        events: list[dict] = []
        calls, _content, error = self._run(
            [REASONING_ONLY_OPENAI_STREAM], status=events.append,
            options={"stream": True}, profile=PROFILE_OPENAI)
        self.assertEqual(len(calls), 4, "有思考无正文的流必须重试到次数上限")
        self.assertIsInstance(error, EmptyModelStreamError)
        self.assertIn("没有文本内容", str(error))
        retry_notes = [
            str(event.get("message") or "")
            for event in events
            if event.get("type") == "status" and "空响应" in str(event.get("message") or "")
        ]
        self.assertTrue(retry_notes, f"空流重试必须带状态提示，实际：{retry_notes}")

    def test_reasoning_only_then_delta_returns_content(self) -> None:
        """重试后正文正常返回：思考不能把这一轮的结果提前吃成空回答。"""
        calls, content, error = self._run(
            [REASONING_ONLY_OPENAI_STREAM, DELTA_OPENAI_STREAM],
            options={"stream": True}, profile=PROFILE_OPENAI)
        self.assertIsNone(error)
        self.assertEqual(content, "答复", "思考轮重试成功后应返回正文")
        self.assertEqual(len(calls), 2)

    def test_reasoning_only_codex_retry_lowers_effort(self) -> None:
        """高档思考空流：重试必须降低思考强度，而不是原样重发同一负载。"""
        events: list[dict] = []
        calls, content, error = self._run(
            [REASONING_ONLY_CODEX_STREAM, DELTA_CODEX_STREAM],
            status=events.append, options={"stream": True},
            profile={**PROFILE, "reasoning_effort": "high"})
        self.assertIsNone(error)
        self.assertEqual(content, "答复")
        self.assertEqual(len(calls), 2)
        # PROFILE 模型名含 deepseek → codex 映射 high→max、medium→high。
        first = json.loads(calls[0].data.decode("utf-8"))
        second = json.loads(calls[1].data.decode("utf-8"))
        self.assertEqual(first["reasoning"]["effort"], "max", "首发必须按会话设置")
        self.assertEqual(second["reasoning"]["effort"], "high", "重试必须降一档")
        notes = [
            str(event.get("message") or "")
            for event in events
            if event.get("type") == "status"
        ]
        self.assertTrue(
            any("降低思考强度" in note for note in notes),
            f"降档重试必须在状态提示里告知用户，实际：{notes}",
        )

    def test_reasoning_only_codex_exhausted_reports_diagnosis(self) -> None:
        """三档全部烧完：报错必须带诊断与可操作建议，不能只有「没有文本内容」。"""
        events: list[dict] = []
        calls, _content, error = self._run(
            [REASONING_ONLY_CODEX_STREAM], status=events.append,
            options={"stream": True}, profile={**PROFILE, "reasoning_effort": "high"})
        self.assertEqual(len(calls), 4)
        self.assertIsNotNone(error)
        self.assertIn("没有文本内容", str(error))
        self.assertIn("降低思考强度", str(error))
        efforts = [
            json.loads(call.data.decode("utf-8"))["reasoning"]["effort"]
            for call in calls
        ]
        self.assertEqual(efforts[:3], ["max", "high", "low"], "重试必须逐级降档")
        self.assertEqual(set(efforts[3:]), {"low"}, "降到最低档后不得再改负载")

    def test_reasoning_only_codex_low_effort_retries_as_is(self) -> None:
        """已是最低档：无档可降，保持原样退避重试（应对上游瞬时抖动）。"""
        calls, _content, error = self._run(
            [REASONING_ONLY_CODEX_STREAM], options={"stream": True},
            profile={**PROFILE, "reasoning_effort": "low"})
        self.assertEqual(len(calls), 4)
        self.assertIsInstance(error, EmptyModelStreamError)
        efforts = [
            json.loads(call.data.decode("utf-8"))["reasoning"]["effort"]
            for call in calls
        ]
        self.assertEqual(set(efforts), {"low"}, "无档可降时不得改负载")

    def test_reasoning_only_codex_auto_effort_retries_as_is(self) -> None:
        """auto 未发任何思考参数：无档可降，重试负载不得新增 reasoning 字段。"""
        calls, _content, error = self._run(
            [REASONING_ONLY_CODEX_STREAM], options={"stream": True}, profile=PROFILE)
        self.assertEqual(len(calls), 4)
        self.assertIsInstance(error, EmptyModelStreamError)
        for call in calls:
            self.assertNotIn("reasoning", json.loads(call.data.decode("utf-8")))

    def test_reasoning_only_openai_deepseek_lowers_skipping_equal_wire(self) -> None:
        """DeepSeek 4.x Chat：high 与 medium 线上值相同，降档必须直接退到 low。"""
        calls, _content, error = self._run(
            [REASONING_ONLY_OPENAI_STREAM], options={"stream": True},
            profile={**PROFILE_OPENAI, "reasoning_effort": "high"})
        self.assertEqual(len(calls), 4)
        # 发生过真实降档时，最终错误是带诊断的 RuntimeError（既有语义）。
        self.assertIn("降低思考强度", str(error))
        payloads = [json.loads(call.data.decode("utf-8")) for call in calls]
        self.assertEqual(
            payloads[0].get("thinking"), {"type": "enabled"},
            "DeepSeek 4.x 的 high 必须带思考开关",
        )
        self.assertEqual(payloads[0].get("reasoning_effort"), "high")
        self.assertEqual(payloads[1].get("reasoning_effort"), "low",
                         "medium 与 high 等值：重试必须跳过 medium 直接降 low")

    def test_reasoning_only_openai_gpt_lowers_effort(self) -> None:
        """openai_chat + GPT：reasoning_effort 在线可控，重试降档 high→medium。"""
        calls, content, error = self._run(
            [REASONING_ONLY_OPENAI_STREAM, DELTA_OPENAI_STREAM],
            options={"stream": True}, profile={**PROFILE_GPT, "reasoning_effort": "high"})
        self.assertIsNone(error)
        self.assertEqual(content, "答复")
        efforts = [
            json.loads(call.data.decode("utf-8")).get("reasoning_effort")
            for call in calls
        ]
        self.assertEqual(efforts, ["high", "medium"])

    def test_reasoning_only_kimi_k3_lowers_with_dialect(self) -> None:
        """Kimi K3 降档走自家方言：首发 high→max，重试 medium→high。"""
        calls, content, error = self._run(
            [REASONING_ONLY_OPENAI_STREAM, DELTA_OPENAI_STREAM],
            options={"stream": True}, profile={**PROFILE_KIMI, "reasoning_effort": "high"})
        self.assertIsNone(error)
        self.assertEqual(content, "答复")
        efforts = [
            json.loads(call.data.decode("utf-8")).get("reasoning_effort")
            for call in calls
        ]
        self.assertEqual(efforts, ["max", "high"], "K3 方言映射必须在降档链上生效")

    def test_kimi_k3_off_maps_to_low_on_wire(self) -> None:
        """K3 思考关不掉：off 必须发最低档 low（不发字段 = 默认 max，与「关」相反）。"""
        calls, content, error = self._run(
            [{"choices": [{"message": {"content": "pong"}}],
              "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}],
            profile={**PROFILE_KIMI, "reasoning_effort": "off"})
        self.assertIsNone(error)
        self.assertEqual(content, "pong")
        payload = json.loads(calls[0].data.decode("utf-8"))
        self.assertEqual(payload.get("reasoning_effort"), "low")


# 不支持思考的模型（auto 档必须**不发** max_tokens，否则每请求白打一次 400 往返）。
PROFILE_GPT4O = {
    **PROFILE,
    "name": "openai-official",
    "base_url": "https://api.openai.com",
    "model": "gpt-4o",
    "request_format": "openai_chat",
}
# Anthropic：max_tokens 是协议必填（默认值是 4096 兜底，不是「不发」）。
PROFILE_CLAUDE = {
    **PROFILE,
    "name": "anthropic",
    "base_url": "https://api.anthropic.com",
    "model": "claude-sonnet-4",
    "request_format": "claude",
}
# Gemini：输出上限落在 generationConfig.maxOutputTokens，键名与其它三种协议都不同。
PROFILE_GEMINI = {
    **PROFILE,
    "name": "gemini",
    "base_url": "https://generativelanguage.googleapis.com",
    "model": "gemini-2.5-pro",
    "request_format": "gemini",
}
PLAIN_OPENAI_DONE = {
    "choices": [{"message": {"content": "pong"}}],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}


class ThinkingOutputBudgetTests(unittest.TestCase):
    """A0：思考时的默认输出上限（max_tokens 是「思考+正文」的总量闸门）。

    事故缺口不是「填得太大」，而是「不填 = 不发字段 = 上游默认值近乎无限」（只有 Claude
    有 4096 硬兜底）。MiMo 会话单条 43 万字符思考就是这么烧出来的。
    """

    def _run(
        self,
        outcomes: list,
        options: dict | None = None,
        profile: dict | None = None,
        messages: list | None = None,
        status=None,
    ) -> tuple[list, str, BaseException | None]:
        calls: list = []
        dump_dir = tempfile.mkdtemp(prefix="naiba-a0-test-")
        self.addCleanup(shutil.rmtree, dump_dir, ignore_errors=True)

        def fake_open(request, timeout, cancel_event=None, opener=None):
            calls.append(request)
            outcome = outcomes[min(len(calls) - 1, len(outcomes) - 1)]
            if isinstance(outcome, BaseException):
                raise outcome
            return FakeResponse(outcome)

        with mock.patch.object(ModelRuntime, "_urlopen_cancelable", fake_open), \
                mock.patch("naiba.llm.runtime.time.sleep"), \
                mock.patch.dict(os.environ, {"NAIBA_ERROR_DUMP_DIR": dump_dir}, clear=False):
            try:
                content = ModelRuntime().complete(
                    profile or PROFILE,
                    messages or MESSAGES,
                    options if options is not None else {"stream": False},
                    status,
                )
                error = None
            except RuntimeError as exc:
                content, error = "", exc
        return calls, content, error

    @staticmethod
    def _payload(call) -> dict:
        return json.loads(call.data.decode("utf-8"))

    def test_explicit_effort_fills_default_cap(self) -> None:
        calls, content, error = self._run(
            [PLAIN_OPENAI_DONE], profile={**PROFILE_GPT, "reasoning_effort": "high"})
        self.assertIsNone(error)
        self.assertEqual(content, "pong")
        self.assertEqual(self._payload(calls[0])["max_tokens"], 32768)

    def test_cap_is_clamped_by_preset_ceiling(self) -> None:
        """claude 预设的 ceiling 是 8192：注入值必须是 min(32768, ceiling)。"""
        calls, _content, _error = self._run(
            [{"content": [{"type": "text", "text": "pong"}]}],
            profile={**PROFILE_CLAUDE, "reasoning_effort": "high"})
        self.assertEqual(self._payload(calls[0])["max_tokens"], 8192)

    def test_user_value_wins_over_cap(self) -> None:
        calls, _content, _error = self._run(
            [PLAIN_OPENAI_DONE], options={"stream": False, "max_tokens": 65536},
            profile={**PROFILE_GPT, "reasoning_effort": "high"})
        self.assertEqual(self._payload(calls[0])["max_tokens"], 65536,
                         "用户显式设的值（含故意设很大）永远优先")

    def test_off_never_fills(self) -> None:
        calls, _content, _error = self._run(
            [PLAIN_OPENAI_DONE], profile={**PROFILE_GPT, "reasoning_effort": "off"})
        self.assertNotIn("max_tokens", self._payload(calls[0]))

    def test_auto_without_model_level_evidence_never_fills(self) -> None:
        """粒度洞回归：协议族预设命中**不构成** auto 档的填充依据。

        gpt-4o 不思考，若按协议族预设（openai）填 32768，端点会 400；而剥字段自愈只在
        **单次请求内**重试、不是学习，于是每个请求都完整重演「填 → 400 → 剥 → 重试」。
        """
        calls, _content, _error = self._run([PLAIN_OPENAI_DONE], profile=PROFILE_GPT4O)
        self.assertNotIn("max_tokens", self._payload(calls[0]),
                         "auto 档 + 仅协议族预设命中 ⇒ 不得发字段（与现状一致）")

    def test_auto_with_model_level_evidence_fills(self) -> None:
        """模型级证据成立（DeepSeek 画像命中预设表里的思考模型）⇒ auto 也填。"""
        calls, _content, _error = self._run([PLAIN_OPENAI_DONE], profile=PROFILE_OPENAI)
        self.assertEqual(self._payload(calls[0])["max_tokens"], 32768)

    def test_auto_with_card_declared_thinking_fills(self) -> None:
        """卡片显式配置 thinking ⇒ 视为模型级证据（用户自己声明这台端点会思考）。"""
        calls, _content, _error = self._run(
            [PLAIN_OPENAI_DONE],
            profile={**PROFILE_GPT4O, "thinking": {"max_output_ceiling": 65536}})
        self.assertEqual(self._payload(calls[0])["max_tokens"], 32768,
                         "auto + 卡片声明 ⇒ 填 min(32768, ceiling)")

    def test_claude_fills_even_at_auto(self) -> None:
        """claude 的 max_tokens 是协议必填：A0.b 的「off/auto 不填」对它不适用。"""
        calls, _content, _error = self._run(
            [{"content": [{"type": "text", "text": "pong"}]}],
            profile={**PROFILE_CLAUDE, "reasoning_effort": "off"})
        self.assertEqual(self._payload(calls[0])["max_tokens"], 8192)

    def test_cap_lands_on_each_protocols_own_key(self) -> None:
        """四种协议的**落点键名各不相同**——写错键名会静默不生效（真实请求体复检踩过）。

        真实复测（verify/_probe_a0_wire.py）用记录型上游收下请求体才发现：
        codex_responses 是 `max_output_tokens`、gemini 是 `generationConfig.maxOutputTokens`，
        按 `max_tokens` 去断言只会看到 None，误判成「没注入」。
        """
        cases = [
            ("openai_chat", {**PROFILE_GPT, "reasoning_effort": "high"}, PLAIN_OPENAI_DONE,
             ["max_tokens"], 32768),
            ("codex_responses", {**PROFILE, "reasoning_effort": "high"}, {"output": []},
             ["max_output_tokens"], 32768),
            ("claude", {**PROFILE_CLAUDE, "reasoning_effort": "high"},
             {"content": [{"type": "text", "text": "pong"}]}, ["max_tokens"], 8192),
            ("gemini", {**PROFILE_GEMINI, "reasoning_effort": "high"}, {"candidates": []},
             ["generationConfig", "maxOutputTokens"], 8192),
        ]
        for label, profile, outcome, path, expect in cases:
            with self.subTest(protocol=label):
                calls, _content, _error = self._run([outcome], profile=profile)
                payload = self._payload(calls[0])
                for key in path:
                    self.assertIn(key, payload, f"{label} 的落点键名不得改变")
                    payload = payload[key]
                self.assertEqual(payload, expect, f"{label} 的注入值")

    def test_injected_value_400_drops_field_once(self) -> None:
        """注入值被端点拒 ⇒ 去字段重试一次（用户没要求这个值，不能让兜底打死一轮）。"""
        body = json.dumps({"error": {"message": "max_output_tokens is too large for this model"}})
        events: list[dict] = []
        calls, content, error = self._run(
            [http_error(400, body, "Bad Request"), {"output_text": "pong"}],
            status=events.append)
        self.assertIsNone(error)
        self.assertEqual(content, "pong")
        self.assertEqual(len(calls), 2, "只重试一次，禁循环")
        self.assertIn("max_output_tokens", self._payload(calls[0]))
        self.assertNotIn("max_output_tokens", self._payload(calls[1]),
                         "重试必须去掉我们注入的字段")
        notes = [str(e.get("message") or "") for e in events if e.get("type") == "status"]
        self.assertTrue(any("输出上限" in note for note in notes), f"必须告知用户，实际：{notes}")

    def test_user_value_400_is_not_swallowed(self) -> None:
        """用户显式设的值触发的 400 **不吞错**（照常抛出，暴露真实问题）。"""
        body = json.dumps({"error": {"message": "max_output_tokens is too large"}})
        calls, _content, error = self._run(
            [http_error(400, body, "Bad Request")], options={"stream": False, "max_tokens": 999999})
        self.assertIsNotNone(error)
        self.assertIn("HTTP 400", str(error))
        self.assertEqual(len(calls), 1, "用户显式值不得触发去字段自愈")

    def test_chained_stripping_has_budget(self) -> None:
        """effort=high 打在不支持思考的端点：连锁剥 reasoning_effort + 注入的 max_tokens。

        两次剥字段各消耗一次 attempt，默认 3 会很紧 ⇒ 注入启用时 attempts 下限 +1。
        同时断言：第一次剥掉的字段不能在下一次重建负载时被贴回来（否则永远剥不干净）。
        """
        reasoning_body = json.dumps({"error": {"message": "unknown field: reasoning_effort"}})
        cap_body = json.dumps({"error": {"message": "max_tokens is too large"}})
        calls, content, error = self._run(
            [
                http_error(400, reasoning_body, "Bad Request"),
                http_error(400, cap_body, "Bad Request"),
                PLAIN_OPENAI_DONE,
            ],
            profile={**PROFILE_GPT, "reasoning_effort": "high"},
        )
        self.assertIsNone(error, f"剥两类字段后必须仍有余量成功，实际错误：{error}")
        self.assertEqual(content, "pong")
        self.assertEqual(len(calls), 3)
        self.assertEqual(self._payload(calls[0]).get("reasoning_effort"), "high")
        self.assertEqual(self._payload(calls[1]).get("max_tokens"), 32768,
                         "第二次只剩「去 max_tokens」一件事要做")
        self.assertNotIn("reasoning_effort", self._payload(calls[1]),
                         "已剥掉的思考字段不得在重建负载时被贴回来")
        self.assertNotIn("max_tokens", self._payload(calls[2]))
        self.assertNotIn("reasoning_effort", self._payload(calls[2]))

    def test_attempts_budget_bumped_only_when_injected(self) -> None:
        """注入启用 ⇒ attempts 下限 +1（3 → 4）；未启用（gpt-4o auto）保持 3。"""
        calls_bad, _content, error_bad = self._run(
            [http_error(500)], profile={**PROFILE_GPT, "reasoning_effort": "high"})
        self.assertIsNotNone(error_bad)
        self.assertEqual(len(calls_bad), 4, "注入启用时 attempts = 3 + 1")
        calls_plain, _content, error_plain = self._run([http_error(500)], profile=PROFILE_GPT4O)
        self.assertIsNotNone(error_plain)
        self.assertEqual(len(calls_plain), 3, "未注入时 attempts 保持 3")


# Kimi K2.x：用 thinking 参数，**收到 reasoning_effort 会 400**（根因 6 的真 bug）。
PROFILE_KIMI_K2 = {
    **PROFILE,
    "name": "kimi-k2",
    "base_url": "https://api.moonshot.cn",
    "model": "kimi-k2.6",
    "request_format": "openai_chat",
}


class ThinkingDialectWireTests(unittest.TestCase):
    """思考方言落到请求体的位置与取值（预设数据驱动的端到端证据）。"""

    def _payload_for(self, profile: dict, effort: str) -> dict:
        calls: list = []
        done = (
            {"output_text": "pong", "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}
            if str(profile.get("request_format")) == "codex_responses"
            else PLAIN_OPENAI_DONE
        )

        def fake_open(request, timeout, cancel_event=None, opener=None):
            calls.append(request)
            return FakeResponse(done)

        with mock.patch.object(ModelRuntime, "_urlopen_cancelable", fake_open):
            ModelRuntime().complete(
                {**profile, "reasoning_effort": effort}, MESSAGES, {"stream": False}, None
            )
        return json.loads(calls[0].data.decode("utf-8"))

    def test_kimi_k2_never_receives_reasoning_effort(self) -> None:
        """根因 6：K2.x 收到 reasoning_effort 会 400（改档位必先白打一次）。

        改成数据驱动后，K2 落到 format=none 的预设，**任何档位都不发字段**。
        """
        for effort in ("off", "low", "medium", "high"):
            payload = self._payload_for(PROFILE_KIMI_K2, effort)
            self.assertNotIn("reasoning_effort", payload, f"K2 在 {effort} 档不得发字段")
            self.assertNotIn("reasoning", payload, f"K2 在 {effort} 档不得发任何思考字段")

    def test_kimi_k3_mapping_unchanged(self) -> None:
        """§九.102 三家分治的 K3 映射不变：off→low / low→low / medium→high / high→max。"""
        self.assertEqual(self._payload_for(PROFILE_KIMI, "off").get("reasoning_effort"), "low")
        self.assertEqual(self._payload_for(PROFILE_KIMI, "low").get("reasoning_effort"), "low")
        self.assertEqual(self._payload_for(PROFILE_KIMI, "medium").get("reasoning_effort"), "high")
        self.assertEqual(self._payload_for(PROFILE_KIMI, "high").get("reasoning_effort"), "max")

    def test_auto_sends_no_effort_field(self) -> None:
        payload = self._payload_for(PROFILE_KIMI, "auto")
        self.assertNotIn("reasoning_effort", payload)

    def test_kimi_k3_via_codex_relay_is_not_special_cased(self) -> None:
        """资格约束：kimi-k3 + codex_responses 不得命中 K3 预设（由中继按 OpenAI 方言翻译）。"""
        profile = {**PROFILE_KIMI, "request_format": "codex_responses",
                   "base_url": "https://relay.example.com"}
        payload = self._payload_for(profile, "medium")
        self.assertEqual(payload.get("reasoning"), {"effort": "medium"},
                         "K3 走 codex 中继时必须按 OpenAI Codex 方言发")

    def test_deepseek_codex_mapping_unchanged(self) -> None:
        self.assertEqual(self._payload_for(PROFILE, "off").get("reasoning"), {"effort": "none"})
        self.assertEqual(self._payload_for(PROFILE, "high").get("reasoning"), {"effort": "max"})


class NativeThinkingWireTests(unittest.TestCase):
    """DeepSeek Chat / Gemini / Claude 原生思考字段的**实际请求体**证据。

    只测 thinking_payload 的返回值不够：参数生成后仍可能在分支里被清空、
    或拼错嵌套位置（Gemini 的落点是 generationConfig.thinkingConfig）。
    """

    DEEPSEEK_V4 = {
        "kind": "online", "name": "ds", "base_url": "https://api.deepseek.com",
        "model": "deepseek-v4.1-flash", "request_format": "openai_chat", "api_key": "sk-test",
    }
    GEMINI_25_FLASH = {
        "kind": "online", "name": "g", "base_url": "https://generativelanguage.googleapis.com",
        "model": "gemini-2.5-flash", "request_format": "gemini", "api_key": "test",
        "temperature": 0.4,
    }
    GEMINI_38_FLASH = {**GEMINI_25_FLASH, "model": "gemini-3.8-flash"}
    GEMINI_3_PRO_PREVIEW = {**GEMINI_25_FLASH, "model": "gemini-3-pro-preview"}
    CLAUDE_45 = {
        "kind": "online", "name": "c", "base_url": "https://api.anthropic.com",
        "model": "claude-sonnet-4-5", "request_format": "claude", "api_key": "sk-ant-test",
        "temperature": 0.3,
    }
    GEMINI_DONE = {
        "candidates": [{"content": {"parts": [{"text": "pong"}]}}],
        "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2},
    }
    CLAUDE_DONE = {"content": [{"type": "text", "text": "pong"}]}

    def _calls(
        self,
        profile: dict,
        effort: str,
        *,
        body: dict,
        messages: list | None = None,
        options: dict | None = None,
        outcomes: list | None = None,
    ) -> tuple[list, str, BaseException | None]:
        calls: list = []
        sequence = outcomes or [body]
        dump_dir = tempfile.mkdtemp(prefix="naiba-native-thinking-")
        self.addCleanup(shutil.rmtree, dump_dir, ignore_errors=True)

        def fake_open(request, timeout, cancel_event=None, opener=None):
            calls.append(request)
            outcome = sequence[min(len(calls) - 1, len(sequence) - 1)]
            if isinstance(outcome, BaseException):
                raise outcome
            return FakeStreamResponse(outcome) if isinstance(outcome, list) else FakeResponse(outcome)

        with mock.patch.object(ModelRuntime, "_urlopen_cancelable", fake_open), \
                mock.patch("naiba.llm.runtime.time.sleep"), \
                mock.patch.dict(os.environ, {"NAIBA_ERROR_DUMP_DIR": dump_dir}, clear=False):
            try:
                content = ModelRuntime().complete(
                    {**profile, "reasoning_effort": effort},
                    messages or MESSAGES,
                    options if options is not None else {"stream": False},
                    None,
                )
                error = None
            except RuntimeError as exc:
                content, error = "", exc
        return calls, content, error

    @staticmethod
    def _payload(call) -> dict:
        return json.loads(call.data.decode("utf-8"))

    def test_deepseek_chat_five_efforts_on_wire(self) -> None:
        expectations = {
            "auto": (None, None),
            "off": ({"type": "disabled"}, None),
            "low": ({"type": "enabled"}, "low"),
            "medium": ({"type": "enabled"}, "high"),
            "high": ({"type": "enabled"}, "high"),
        }
        for effort, (thinking, reasoning_effort) in expectations.items():
            with self.subTest(effort=effort):
                calls, _content, error = self._calls(
                    self.DEEPSEEK_V4, effort, body=PLAIN_OPENAI_DONE)
                self.assertIsNone(error)
                payload = self._payload(calls[0])
                self.assertEqual(payload.get("thinking"), thinking)
                self.assertEqual(payload.get("reasoning_effort"), reasoning_effort)

    def test_legacy_deepseek_chat_still_sends_nothing(self) -> None:
        calls, _content, _error = self._calls(
            {**self.DEEPSEEK_V4, "model": "deepseek-chat"}, "high", body=PLAIN_OPENAI_DONE)
        payload = self._payload(calls[0])
        self.assertNotIn("thinking", payload)
        self.assertNotIn("reasoning_effort", payload)

    def test_gemini_25_budget_lands_under_generation_config(self) -> None:
        calls, _content, _error = self._calls(
            self.GEMINI_25_FLASH, "high", body=self.GEMINI_DONE)
        generation = self._payload(calls[0])["generationConfig"]
        self.assertEqual(generation["thinkingConfig"], {"thinkingBudget": 6144})
        self.assertEqual(generation["temperature"], 0.4, "既有温度必须保留")
        self.assertEqual(generation["maxOutputTokens"], 8192, "既有输出上限必须保留")

        calls, _content, _error = self._calls(
            self.GEMINI_25_FLASH, "off", body=self.GEMINI_DONE)
        self.assertEqual(
            self._payload(calls[0])["generationConfig"]["thinkingConfig"],
            {"thinkingBudget": 0},
            "Flash 的 off 必须是真正的关闭参数",
        )

    def test_gemini_tools_survive_thinking_merge(self) -> None:
        tools = [{"name": "read_file", "description": "read",
                  "parameters": {"type": "object", "properties": {}}}]
        calls, _content, _error = self._calls(
            self.GEMINI_25_FLASH, "medium", body=self.GEMINI_DONE,
            options={"stream": False, "tools": tools})
        payload = self._payload(calls[0])
        self.assertEqual(payload["tools"][0]["functionDeclarations"][0]["name"], "read_file")
        self.assertEqual(
            payload["generationConfig"]["thinkingConfig"], {"thinkingBudget": 4096})

    def test_gemini_3_levels_and_capability_merge(self) -> None:
        calls, _content, _error = self._calls(
            self.GEMINI_3_PRO_PREVIEW, "medium", body=self.GEMINI_DONE)
        self.assertEqual(
            self._payload(calls[0])["generationConfig"]["thinkingConfig"],
            {"thinkingLevel": "high"},
            "只支持 low/high 的模型：medium 合并到 high",
        )
        calls, _content, _error = self._calls(
            self.GEMINI_38_FLASH, "off", body=self.GEMINI_DONE)
        self.assertEqual(
            self._payload(calls[0])["generationConfig"]["thinkingConfig"],
            {"thinkingLevel": "low"},
        )

    def test_unverified_gemini_model_gets_no_native_fields(self) -> None:
        calls, _content, _error = self._calls(
            {**self.GEMINI_25_FLASH, "model": "gemini-1.5-pro"}, "high",
            body=self.GEMINI_DONE)
        payload = self._payload(calls[0])
        self.assertNotIn("thinkingConfig", payload.get("generationConfig") or {})

    def test_claude_extended_thinking_budget_and_temperature(self) -> None:
        calls, _content, _error = self._calls(
            self.CLAUDE_45, "high", body=self.CLAUDE_DONE)
        payload = self._payload(calls[0])
        self.assertEqual(payload["thinking"], {"type": "enabled", "budget_tokens": 6144})
        self.assertLess(payload["thinking"]["budget_tokens"], payload["max_tokens"])
        self.assertNotIn("temperature", payload, "开启思考时旧模型拒绝 temperature")
        self.assertEqual(payload["max_tokens"], 8192, "输出上限策略不变")

    def test_claude_extended_off_and_tool_continuation_keep_temperature(self) -> None:
        calls, _content, _error = self._calls(self.CLAUDE_45, "off", body=self.CLAUDE_DONE)
        payload = self._payload(calls[0])
        self.assertNotIn("thinking", payload, "旧模型 off = 不传字段（默认不思考）")
        self.assertEqual(payload["temperature"], 0.3)

        tool_messages = [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "",
             "tool_calls": [{"id": "t1", "name": "read_file", "arguments": {}}]},
            {"role": "tool", "tool_call_id": "t1", "content": "ok"},
        ]
        calls, _content, _error = self._calls(
            self.CLAUDE_45, "high", body=self.CLAUDE_DONE, messages=tool_messages)
        payload = self._payload(calls[0])
        self.assertNotIn("thinking", payload, "工具续轮无法回传 signature：保持关闭")
        self.assertEqual(payload["temperature"], 0.3)

    def test_claude_adaptive_models(self) -> None:
        opus5 = {**self.CLAUDE_45, "model": "claude-opus-5"}
        calls, _content, _error = self._calls(opus5, "high", body=self.CLAUDE_DONE)
        payload = self._payload(calls[0])
        self.assertEqual(payload["output_config"], {"effort": "high"})
        self.assertNotIn("temperature", payload)

        calls, _content, _error = self._calls(opus5, "off", body=self.CLAUDE_DONE)
        self.assertEqual(self._payload(calls[0])["thinking"], {"type": "disabled"})

        opus46 = {**self.CLAUDE_45, "model": "claude-opus-4-6"}
        calls, _content, _error = self._calls(opus46, "high", body=self.CLAUDE_DONE)
        payload = self._payload(calls[0])
        self.assertEqual(payload["thinking"], {"type": "adaptive"})
        self.assertEqual(payload["output_config"], {"effort": "high"})

        sonnet55 = {**self.CLAUDE_45, "model": "claude-sonnet-5-5"}
        calls, _content, _error = self._calls(sonnet55, "off", body=self.CLAUDE_DONE)
        self.assertEqual(self._payload(calls[0])["thinking"], {"type": "between_tools"})

    def test_claude_unknown_model_untouched(self) -> None:
        calls, _content, _error = self._calls(
            {**self.CLAUDE_45, "model": "claude-3-5-sonnet"}, "high", body=self.CLAUDE_DONE)
        payload = self._payload(calls[0])
        self.assertNotIn("thinking", payload)
        self.assertNotIn("output_config", payload)
        self.assertEqual(payload["temperature"], 0.3)

    def test_rejected_thinking_field_retry_strips_only_thinking(self) -> None:
        """网关拒绝 thinking 字段时，兼容重试只剥思考键，保留同级其他配置。"""
        rejection = http_error(
            400,
            json.dumps({"error": {"message": "thinking is an unknown field"}}),
            "Bad Request",
        )
        calls, content, error = self._calls(
            {**self.DEEPSEEK_V4, "temperature": 0.5},
            "high",
            body=PLAIN_OPENAI_DONE,
            outcomes=[rejection, PLAIN_OPENAI_DONE],
        )
        self.assertIsNone(error)
        self.assertEqual(content, "pong")
        self.assertEqual(len(calls), 2, "只做一次协议兼容重试")
        first = self._payload(calls[0])
        second = self._payload(calls[1])
        self.assertEqual(first.get("thinking"), {"type": "enabled"})
        self.assertNotIn("thinking", second)
        self.assertNotIn("reasoning_effort", second)
        self.assertEqual(second.get("temperature"), 0.5, "同级配置必须保留")

    def test_claude_retry_lowers_budget_and_keeps_other_fields(self) -> None:
        thinking_only = [
            b'data: {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"long"}}\n',
            b'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":1}}\n',
        ]
        done = [
            b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"\xe7\xad\x94\xe5\xa4\x8d"}}\n',
            b'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":1}}\n',
            b'data: {"type":"message_stop"}\n',
        ]
        calls, content, error = self._calls(
            self.CLAUDE_45, "high", body=self.CLAUDE_DONE,
            options={"stream": True}, outcomes=[thinking_only, done])
        self.assertIsNone(error)
        self.assertEqual(content, "答复")
        payloads = [self._payload(call) for call in calls]
        self.assertEqual(payloads[0]["thinking"]["budget_tokens"], 6144)
        self.assertEqual(payloads[1]["thinking"]["budget_tokens"], 4096,
                         "空流重试必须真实降低预算")
        self.assertNotIn("temperature", payloads[1], "重建不得把冲突参数带回来")
        self.assertEqual(payloads[1]["max_tokens"], 8192)

    def test_gemini_lowering_skips_equal_wire_values(self) -> None:
        """能力表里线上值相同的相邻档位不报「已降低」。"""
        self.assertEqual(
            ModelRuntime._lower_reasoning_effort("medium", self.GEMINI_3_PRO_PREVIEW), "low"
        )
        self.assertEqual(
            ModelRuntime._lower_reasoning_effort("high", self.GEMINI_3_PRO_PREVIEW), "low",
            "pro-preview 的 high 与 medium 都是 high：跳过等价值直接降 low",
        )
        self.assertEqual(
            ModelRuntime._lower_reasoning_effort("low", self.GEMINI_3_PRO_PREVIEW), ""
        )


if __name__ == "__main__":
    unittest.main()
