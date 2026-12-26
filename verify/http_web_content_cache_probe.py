"""Bounded real-provider cache comparison through an isolated Cat Chat HTTP API."""
from __future__ import annotations

import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import threading
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("NAIBA_PROBE_IMPORT_PATH") or str(ROOT))
EVIDENCE = ROOT / "verify" / "http_web_content_evidence"
PREFIX = "\n".join(f"Record {i:04d}: cedar river field observation remains unchanged, source checked and archived." for i in range(900))
HTML = ("<!doctype html><html><head><title>Cache fixture</title><script>" + "var padding=0;" * 300 + "</script></head><body><main><p>WEB_BODY_CEDAR_731</p><a href='/source'>Source record</a></main></body></html>").encode()


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--variant", choices=("base", "new"), required=True)
    parser.add_argument("--protocol", choices=("chat", "responses", "claude"), required=True)
    args = parser.parse_args()
    from naiba.app import NaibaChatApp
    from naiba.config import ConfigStore
    from naiba.http import AppHTTPServer, RequestHandler
    from naiba.paths import PathContext
    from naiba import net

    EVIDENCE.mkdir(exist_ok=True)
    output = EVIDENCE / f"{args.variant}_{args.protocol}.json"
    existing = list(EVIDENCE.glob("*_*.json"))
    previous = sum(len(json.loads(p.read_text(encoding="utf-8")).get("requests", [])) for p in existing)
    if previous >= 36:
        raise SystemExit("36-request budget exhausted")
    source = json.loads((Path(os.environ["LOCALAPPDATA"]) / "NaibaChat/config.json").read_text(encoding="utf-8"))
    name, fmt = {"chat": ("tedschat", "openai_chat"), "responses": ("TE CODEX", "codex_responses"), "claude": ("TEclaude", "claude")}[args.protocol]
    provider = next(dict(p) for p in source["providers"] if p.get("name") == name)
    if args.protocol in {"responses", "claude"}:
        with urllib.request.urlopen(urllib.request.Request(provider["base_url"].rstrip("/") + "/models", headers={"Authorization": "Bearer " + provider.get("api_key", "")}), timeout=30) as response:
            catalog = json.loads(response.read().decode("utf-8"))
        model_names = [str(row.get("id")) for row in catalog.get("data", []) if isinstance(row, dict)]
        if not model_names:
            raise SystemExit(f"{name} 的模型目录为空，协议基线未运行")
        provider["model"] = next((candidate for candidate in model_names if ("gpt" in candidate.lower() if args.protocol == "responses" else "claude" in candidate.lower())), model_names[0])
    provider["request_format"] = fmt
    records = []
    original_open = net.open

    class Capture:
        def __init__(self, response, row):
            self.response, self.row, self.parts = response, row, []
        def __getattr__(self, name):
            return getattr(self.response, name)
        def __enter__(self):
            self.response.__enter__()
            return self
        def __exit__(self, *exc):
            self.row["response"] = b"".join(self.parts).decode("utf-8", errors="replace")
            return self.response.__exit__(*exc)
        def read(self, *a):
            data = self.response.read(*a)
            self.parts.append(data)
            return data
        def readline(self, *a):
            data = self.response.readline(*a)
            self.parts.append(data)
            return data
        def __iter__(self):
            while True:
                line = self.readline()
                if not line:
                    break
                yield line

    stage = ""
    def capture(request, *a, **kw):
        data = getattr(request, "data", None)
        if data and any(s in request.full_url for s in ("/chat/completions", "/responses", "/messages")):
            if previous + len(records) >= 36 or len(records) >= 6:
                raise RuntimeError("Probe request budget exhausted")
            row = {"stage": stage, "sha256": hashlib.sha256(data).hexdigest(), "body": data.decode("utf-8", errors="replace")}
            records.append(row)
            try:
                return Capture(original_open(request, *a, **kw), row)
            except Exception as exc:
                row["transport_error"] = type(exc).__name__
                raise
        return original_open(request, *a, **kw)
    net.open = capture

    class Page(BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(HTML)))
            self.end_headers()
            self.wfile.write(HTML)
    page = ThreadingHTTPServer(("127.0.0.1", 18769), Page)
    threading.Thread(target=page.serve_forever, daemon=True).start()
    runtime = EVIDENCE / "runtime"
    runtime.mkdir(exist_ok=True)
    (runtime / "workspace").mkdir(exist_ok=True)
    paths = PathContext.local(runtime / f"{args.variant}_{args.protocol}", runtime / f"{args.variant}_{args.protocol}" / "config.json")
    paths.config_path.parent.mkdir(exist_ok=True)
    paths.public_dir = ROOT / "public"
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    config = ConfigStore(paths.config_path, paths=paths)
    config.data.update({"host": "127.0.0.1", "port": 0, "access_token": "", "data_dir": str(paths.data_dir), "workspace_dir": str(runtime / "workspace"), "providers": [provider], "proxy": source.get("proxy", {}), "skills_dirs": [], "mcp_servers": [], "agents": [{"id": "web-probe", "name": "Web probe", "system_prompt": "Follow the user's tool instructions exactly. Keep answers short.", "skill_ids": [], "tool_scope": ["http_request"]}], "default_agent_id": "web-probe", "default_model_key": "online:" + provider["id"], "auto_compaction": {"mode": "off"}})
    config.save()
    app = NaibaChatApp(paths=paths)
    app.super_agent_domain.runtime.shutdown()
    class Handler(RequestHandler):
        def log_message(self, *_a):
            pass
    server = AppHTTPServer(("127.0.0.1", 0), Handler, app)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    def api(path, payload=None):
        request = urllib.request.Request(base + path, data=json.dumps(payload).encode() if payload is not None else None, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=240) as response:
            raw = response.read().decode()
            return json.loads(raw) if response.headers.get_content_type() == "application/json" else raw
    results = []
    try:
        for scenario in ("A1", "A2", "B"):
            conv = api("/api/conversations", {"title": "HTTP cache fixture", "agent_id": "web-probe", "permission_mode": "auto", "model_key": "online:" + provider["id"], "model_name": provider["model"], "workspace_dir": str(runtime / "workspace")})
            cid = conv.get("id") or conv.get("conversation", {}).get("id")
            if not cid:
                raise RuntimeError("Conversation API did not return an id")
            app.storage.add_message(cid, "user", PREFIX)
            app.storage.add_message(cid, "assistant", "Recorded.")
            if scenario.startswith("A"):
                app.storage.add_message(cid, "user", "Archived web result follows.")
                app.storage.add_message(cid, "assistant", "HTTP 200\n" + HTML.decode())
            messages = ["Reply only RECORDED. Do not call tools."] if scenario.startswith("A") else ["Call http_request exactly once with url http://127.0.0.1:18769/page and max_bytes 100000. Return the exact body marker WEB_BODY_CEDAR_731. Do not call other tools.", "Repeat the body marker from the previous tool result. Do not call tools."]
            for index, message in enumerate(messages):
                stage = f"{scenario}.{index + 1}"
                api("/api/chat", {"conversation_id": cid, "message": message, "model_key": "online:" + provider["id"], "model_name": provider["model"], "attachments": []})
                detail = api("/api/conversations/" + cid)
                results.append({"stage": stage, "conversation": detail})
                print(stage, len(records), flush=True)
                if records and "response" not in records[-1]:
                    raise RuntimeError("Provider request failed before response capture")
    except Exception as exc:
        results.append({"error_type": type(exc).__name__, "error": "Probe interrupted. Inspect isolated application logs for transport details."})
    finally:
        output.write_text(json.dumps({"variant": args.variant, "protocol": fmt, "provider": name, "model": provider["model"], "requests": records, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
        server.shutdown()
        server.server_close()
        page.shutdown()
        page.server_close()
        app.stop()
    print(str(output), flush=True)


if __name__ == "__main__":
    main()
