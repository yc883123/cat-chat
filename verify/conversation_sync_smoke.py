"""Isolated conversation sync browser fixture with a loopback-only model."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from naiba.app import NaibaChatApp
from naiba.config import ConfigStore
from naiba.http import AppHTTPServer, RequestHandler
from naiba.paths import PathContext


def main():
    output = Path(tempfile.mkdtemp(prefix="conversation_sync_", dir=ROOT / "verify"))
    runtime = output / "runtime"
    runtime.mkdir()

    class ModelHandler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            raw = json.dumps({"data": [{"id": "fixture-sync"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            inputs = payload.get("input") or []
            text = json.dumps(inputs[-1:] if isinstance(inputs, list) else inputs, ensure_ascii=False)
            slow = "slow-sync" in text
            answer = "fixture sync answer complete"
            response = {"id": "fixture-response", "object": "response", "status": "completed",
                        "output": [{"id": "fixture-message", "type": "message", "role": "assistant",
                                    "content": [{"type": "output_text", "text": answer}]}],
                        "usage": {"input_tokens": 32, "output_tokens": 5, "total_tokens": 37}}
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            for part in ("fixture sync ", "answer complete"):
                event = {"type": "response.output_text.delta", "delta": part}
                self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())
                self.wfile.flush()
                if slow:
                    time.sleep(7)
            event = {"type": "response.completed", "response": response}
            self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())
            self.wfile.flush()

    model = ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler)
    model.daemon_threads = True
    threading.Thread(target=model.serve_forever, daemon=True).start()
    paths = PathContext.local(runtime, runtime / "config.json")
    paths.public_dir = ROOT / "public"
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    config = ConfigStore(paths.config_path, paths=paths)
    config.data.update({"host": "127.0.0.1", "port": 0, "access_token": "",
                        "data_dir": str(paths.data_dir), "workspace_dir": str(runtime / "workspace"),
                        "providers": [{"id": "fixture-sync", "kind": "online", "name": "Sync fixture",
                                       "base_url": f"http://127.0.0.1:{model.server_port}/v1",
                                       "api_key": "fixture-local-only", "request_format": "codex_responses",
                                       "model": "fixture-sync"}],
                        "skills_dirs": [], "mcp_servers": [], "default_model_key": "online:fixture-sync",
                        "auto_compaction": {"mode": "off"}})
    config.save()
    app = NaibaChatApp(paths=paths)
    app.super_agent_domain.runtime.shutdown()
    conversation = app.storage.create_conversation("Sync fixture", model_key="online:fixture-sync", model_name="fixture-sync")
    app.storage.add_message(conversation["id"], "user", "sync history question")
    app.storage.add_message(conversation["id"], "assistant", "sync history answer")

    class Handler(RequestHandler):
        def log_message(self, *_args):
            pass

    server = AppHTTPServer(("127.0.0.1", 0), Handler, app)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    fixture = {"base": f"http://127.0.0.1:{server.server_port}", "conversation_id": conversation["id"], "output": str(output)}
    fixture_path = output / "fixture.json"
    fixture_path.write_text(json.dumps(fixture), encoding="utf-8")
    print(json.dumps({"fixture": str(fixture_path), **fixture}), flush=True)
    env = {**os.environ, "NODE_PATH": str(Path.home() / "node_modules"),
           "NAIBA_SYNC_FIXTURE": str(fixture_path), "NAIBA_SMOKE_BASE": fixture["base"],
           "NAIBA_SMOKE_OUTPUT": str(output)}
    try:
        if "--serve" in sys.argv:
            threading.Event().wait()
        else:
            subprocess.run(["node", str(ROOT / "verify/conversation_sync_smoke.cjs")], cwd=ROOT, env=env, check=True, timeout=420)
            subprocess.run(["node", str(ROOT / "verify/browser_smoke.cjs")], cwd=ROOT, env=env, check=True, timeout=120)
    finally:
        server.shutdown()
        server.server_close()
        model.shutdown()
        model.server_close()
        app.stop()


if __name__ == "__main__":
    main()
