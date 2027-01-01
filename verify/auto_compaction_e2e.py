# -*- coding: utf-8 -*-
"""隔离真实服务 + 桩模型 + Playwright：自动整理结果与用量提醒互斥。

覆盖真实 HTTP 链路：
1. 上一轮 assistant 的落库 input_tokens 触发轮首自动整理；
2. 摘要成功、校验失败各请求一次，无可整理历史时不请求；
3. 成功时圆环先显示估算，随后替换为真实用量；
4. 各场景只提示一次，均继续正式回复，不再弹出交接窗口。

用法：项目根\\.venv\\Scripts\\python.exe verify\\auto_compaction_e2e.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

APP_PORT = int(os.environ.get("NAIBA_COMPACTION_E2E_PORT", "8831"))
MODEL_PORT = int(os.environ.get("NAIBA_COMPACTION_E2E_MODEL_PORT", "8832"))
BASE = f"http://127.0.0.1:{APP_PORT}"
MODEL_BASE = f"http://127.0.0.1:{MODEL_PORT}/v1"
PROVIDER_ID = "compaction-e2e"
MODEL_NAME = "compaction-e2e-model"
TITLE = "自动整理继续本轮冒烟"
PROMPT = "整理后继续本轮：请给出最终确认。"
FINAL_ANSWER = "正式回复：整理后继续成功。"
# 先保留原来的 75.6% 圆环回归，再覆盖同时跨过整理线和提醒线的三条分支。
SCENARIOS = {
    "below-warning": 24200,
    "success": 27200,
    "no-region": 27200,
    "invalid-summary": 27200,
}
SUMMARY = """## 当前目标
- 验证自动整理后本轮继续完成。

## 用户约束
- 必须保留历史事实并继续回答。

## 已确认事实
- 桩模型收到过整理前的历史消息。

## 已作决定
- 使用当前会话同一个模型生成交接总结。

## 完成进度
- 自动整理请求已完成。

## 待办事项
- 继续完成用户当前这一轮。

## 关键工具结果与文件路径
- verify/auto_compaction_e2e.py

## 尚不确定的事项
- 无。

## 下一步
- 返回正式答复。
"""


class _ModelState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: list[dict] = []
        self.case = ""
        self.answer_release = threading.Event()

    def begin(self, case: str) -> None:
        with self.lock:
            self.case = case
            self.answer_release.clear()

    def add(self, payload: dict, stream: bool) -> str:
        with self.lock:
            self.requests.append({"case": self.case, "payload": payload, "stream": stream})
            return self.case

    def snapshot(self) -> list[dict]:
        with self.lock:
            return list(self.requests)


MODEL_STATE = _ModelState()


class _StubModelHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _json(self, status: int, body: dict) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/").endswith("/models"):
            self._json(200, {"object": "list", "data": [{"id": MODEL_NAME, "object": "model"}]})
        else:
            self._json(200, {"object": "list", "data": []})

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except (TypeError, json.JSONDecodeError):
            payload = {}
        stream = bool(payload.get("stream"))
        case = MODEL_STATE.add(payload, stream)
        if not stream:
            if "只回复 OK" in json.dumps(payload.get("messages") or [], ensure_ascii=False):
                self._json(200, {
                    "id": "context-probe", "object": "chat.completion",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "OK"},
                                  "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 32, "completion_tokens": 1, "total_tokens": 33},
                })
                return
            summary = "过短" if case.startswith("invalid-summary-") else SUMMARY
            self._json(200, {
                "id": "compaction-summary",
                "object": "chat.completion",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": summary},
                              "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 7000, "completion_tokens": 180, "total_tokens": 7180},
            })
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        def chunk(body: dict) -> None:
            self.wfile.write(f"data: {json.dumps(body, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()

        try:
            chunk({"id": "compaction-answer", "object": "chat.completion.chunk",
                   "choices": [{"index": 0, "delta": {"role": "assistant"}}]})
            if not MODEL_STATE.answer_release.wait(timeout=30):
                raise RuntimeError("浏览器未释放正式回复；整理后圆环验收失败")
            chunk({"id": "compaction-answer", "object": "chat.completion.chunk",
                   "choices": [{"index": 0, "delta": {"content": FINAL_ANSWER}}]})
            chunk({"id": "compaction-answer", "object": "chat.completion.chunk",
                   "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                   "usage": {"prompt_tokens": 5600, "completion_tokens": 40, "total_tokens": 5640}})
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *args) -> None:  # noqa: D102
        return


def start_model() -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", MODEL_PORT), _StubModelHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
    return server


def isolated_root() -> Path:
    return Path(tempfile.mkdtemp(prefix="compaction_e2e_", dir=ROOT / "verify"))


def seed(root: Path, title: str = TITLE, *, turns: int = 5, context_tokens: int = 24200) -> str:
    from naiba.config import ConfigStore
    from naiba.paths import PathContext
    from naiba.storage.store import ChatStorage

    paths = PathContext.local(root, root / "config.json")
    paths.public_dir = ROOT / "public"
    config = ConfigStore(paths.config_path, paths=paths)
    config.data.update({
        "host": "127.0.0.1", "port": APP_PORT, "access_token": "",
        "data_dir": str(root / "data"), "workspace_dir": str(root / "workspace"),
        "skills_dirs": [str(ROOT / "skills")], "mcp_servers": [],
        "providers": [{
            "id": PROVIDER_ID, "kind": "online", "name": "整理 E2E 桩模型",
            "base_url": MODEL_BASE, "api_key": "", "request_format": "openai_chat",
            # 默认 Agent 工具定义本身会占掉一大块窗口；夹具要考的是
            # 「真实 usage 触发 → 总结 → 正式回复继续」，因此给正式回复留足工具预算。
            "model": MODEL_NAME, "context_window": 32000,
        }],
        "default_model_key": f"online:{PROVIDER_ID}",
        "provider_id": PROVIDER_ID,
        "auto_compaction": {"mode": "auto", "threshold_percent": 70,
                             "retain_turns": 1, "summary_max_tokens": 1024},
        "context_warning_percent": 99,
    })
    config.save()
    storage = ChatStorage(root / "data" / "chat.db")
    conversation = storage.create_conversation(
        title, model_key=f"online:{PROVIDER_ID}", model_name=MODEL_NAME,
        # 让隔离夹具使用窄工具集：master 的默认长会话工具 schema
        # 会吞掉 8k 桩模型窗口，整理成功后反而把正式请求挡成窗口已满；
        # 本冒烟验证的是「隐藏总结 → 重建历史 → 正式请求继续」，不是全工具
        # schema 的预算上限。tutor 的只读工具集仍会走真实会话固化/提示词链路。
        agent_id="tutor", permission_mode="full", workspace_dir=str(root / "workspace"),
    )
    conversation_id = str(conversation["id"])
    filler = "历史事实与讨论内容，用于确保整理区间足够长。" * 12
    for index in range(turns):
        storage.add_message(conversation_id, "user", f"历史问题 {index + 1}：{filler}")
        metadata = {}
        if index == turns - 1:
            metadata = {"usage": {
                "input_tokens": context_tokens - 200, "output_tokens": 200, "total_tokens": context_tokens,
                "context_tokens": context_tokens, "context_limit": 32000,
                "context_limit_source": "local_config", "requests": 1,
            }}
        storage.add_message(conversation_id, "assistant", f"历史回答 {index + 1}：{filler}", metadata)
    storage.update_conversation_settings(conversation_id, title=title)
    return conversation_id


def wait_health(deadline: float = 30.0) -> bool:
    end = time.time() + deadline
    while time.time() < end:
        try:
            with urllib.request.urlopen(BASE + "/api/health", timeout=2) as response:
                if response.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            time.sleep(0.2)
    return False


def run() -> int:
    from naiba.app import NaibaChatApp
    from naiba.config import ConfigStore
    from naiba.http import AppHTTPServer, RequestHandler
    from naiba.paths import PathContext

    root = isolated_root()
    model = start_model()
    app = None
    server = None
    try:
        conversation_ids = {
            f"{scenario}-{width}": seed(root, f"{TITLE} {scenario} {width}",
                                         turns=1 if scenario == "no-region" else 8,
                                         context_tokens=context_tokens)
            for width in (1280, 375) for scenario, context_tokens in SCENARIOS.items()
        }
        paths = PathContext.local(root, root / "config.json")
        paths.public_dir = ROOT / "public"
        # seed 也供 compaction_faults_e2e 复用，这里的阈值只属于本次隔离测试。
        config = ConfigStore(paths.config_path, paths=paths)
        config.data["context_warning_percent"] = 80
        config.data["auto_compaction"]["retain_turns"] = 3
        config.save()
        app = NaibaChatApp(paths=paths)
        class Handler(RequestHandler):
            def do_POST(self):
                if self.path in {"/_fixture/hold-answer", "/_fixture/release-answer"}:
                    body = self._read_json()
                    if self.path.endswith("hold-answer"):
                        case = body.get("case")
                        if case not in conversation_ids:
                            self._json({"error": "未知场景"}, 400)
                            return
                        MODEL_STATE.begin(case)
                    else:
                        MODEL_STATE.answer_release.set()
                    self._json({"ok": True})
                    return
                return super().do_POST()

        server = AppHTTPServer(("127.0.0.1", APP_PORT), Handler, app)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        if not wait_health():
            print("FAIL  隔离服务未就绪")
            return 1
        env = dict(os.environ)
        env.update({"NAIBA_SMOKE_BASE": BASE, "NAIBA_COMPACTION_CONVERSATIONS": json.dumps(conversation_ids),
                    "NAIBA_SMOKE_OUTPUT": str(root), "NAIBA_COMPACTION_TITLE": TITLE,
                    "NODE_PATH": os.environ.get("NODE_PATH") or str(Path.home() / "node_modules")})
        import subprocess
        proc = subprocess.run(["node", str(ROOT / "verify" / "auto_compaction_e2e.cjs")],
                              cwd=str(ROOT), env=env, check=False)
        if proc.returncode:
            print("MODEL_REQUESTS", json.dumps(MODEL_STATE.snapshot(), ensure_ascii=False)[:4000])
            try:
                print("CONVERSATIONS", json.dumps([app.storage.get_conversation(cid) for cid in conversation_ids.values()], ensure_ascii=False)[:12000])
            except Exception as exc:  # noqa: BLE001
                print("CONVERSATION_READ_FAIL", repr(exc))
            return proc.returncode
        requests = MODEL_STATE.snapshot()
        # provider 启动时还会有一次非流式上下文探测（「只回复 OK」），
        # 不把它误算成隐藏整理请求。
        summary_requests = [
            item for item in requests
            if not item["stream"]
            and "只回复 OK" not in json.dumps(item["payload"].get("messages") or "", ensure_ascii=False)
        ]
        answer_requests = [item for item in requests if item["stream"]]
        for case in conversation_ids:
            summaries = [item for item in summary_requests if item["case"] == case]
            answers = [item for item in answer_requests if item["case"] == case]
            expected = 0 if case.startswith("no-region-") else 1
            if len(summaries) != expected or len(answers) != 1:
                print(f"FAIL  {case} 请求数不符：summary={len(summaries)} answer={len(answers)}")
                return 1
            if PROMPT not in json.dumps(answers[0]["payload"], ensure_ascii=False):
                print(f"FAIL  {case} 正式请求未包含本轮用户输入")
                return 1
            print(f"PASS  {case} 收到 {expected} 次隐藏总结 + 1 次正式回复")
        print("ALL PASS")
        return 0
    finally:
        MODEL_STATE.answer_release.set()
        if server is not None:
            server.shutdown()
            server.server_close()
        if app is not None:
            app.stop()
        model.shutdown()
        model.server_close()
        print(f"Compaction artifacts: {root}")


if __name__ == "__main__":
    raise SystemExit(run())
