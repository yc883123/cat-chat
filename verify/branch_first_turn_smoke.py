"""用独立源码实例和 Edge 验证分支首轮上下文、重选 Agent 后的首发权限。

用法：.venv\\Scripts\\python.exe verify\\branch_first_turn_smoke.py
配置、数据库、工作区和基础冒烟截图均在本次临时目录内，模型目录与回复只用进程内替身。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from naiba.app import NaibaChatApp
from naiba.config import ConfigStore
from naiba.http import AppHTTPServer, RequestHandler
from naiba.paths import PathContext

SYSTEM_TEXT = "【分支冒烟】这是首轮系统提示词原文\n保留 <分支>、& 和  两个空格。"
READER_ID = "branch-reader"
REPLY = "分支首发的离线回复。"


class Handler(RequestHandler):
    def log_message(self, *_args):
        pass


def seed(app: NaibaChatApp, base: str) -> str:
    # 只替换模型边界；分支、设置、发送和权限固化都走真实后端。
    app.models.list_online_models = lambda profile: [{"id": profile["model"], "name": profile["model"]}]
    app.models.complete = lambda *_args, **_kwargs: REPLY
    profile = app.config.upsert_model_profile({
        "id": "branch", "kind": "online", "name": "离线冒烟模型", "model": "branch-fixture",
        "base_url": f"{base}/v1", "request_format": "openai_chat", "api_key": "fixture-only",
        "supports_images": False,
    })
    app.config.upsert_agent({"id": READER_ID, "name": "分支限读", "tool_scope": ["read_file"]})
    source, status = app.api_create_conversation({
        "title": "分支冒烟会话", "chat_mode": "smart", "permission_mode": "auto",
        "model_key": profile["model_key"], "model_name": profile["model"],
    })
    if status != 201:
        raise AssertionError(source)
    cid = source["id"]
    storage = app.storage
    storage.add_message(cid, "user", "第一问：请介绍这个项目")
    storage.add_message(cid, "assistant", "第一答：这是冒烟用的历史消息。")
    storage.add_message(cid, "user", "第二问：继续")
    storage.add_message(cid, "assistant", "第二答：继续的回复。")
    storage.set_conversation_first_turn(cid, {
        "system": SYSTEM_TEXT,
        "tools": [{"name": "read_file", "description": "读取文本文件。"}],
        "options": {"temperature": 0.7},
        "model_key": profile["model_key"],
        "agent_name": "全能助手",
        "skills": [],
    })
    return cid


def verify_first_sends(app: NaibaChatApp, source_id: str) -> None:
    branches = [c for c in app.storage.list_conversations()
                if c["branched_from_id"] == source_id and c["chat_mode"] == "pro"]
    if not branches:
        raise AssertionError("未找到更换 Agent 的分支")
    for branch in branches:
        snapshot = app.storage.first_chat_run_snapshot(branch["id"]) or {}
        actual = (snapshot.get("agent", {}).get("id"), snapshot.get("permission_mode"), snapshot.get("allowed_tools"))
        if actual != (READER_ID, "confirm", ["read_file"]) or branch["enabled_tool_ids"] != ["read_file"]:
            raise AssertionError(f"首发快照或固化工具集错误：{actual}, {branch['enabled_tool_ids']}")
    print(f"PASS  {len(branches)} 个重选分支的首发快照均为分支限读、逐次确认、仅 read_file", flush=True)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="branch_first_turn_") as tmp:
        root = Path(tmp)
        paths = PathContext.local(root, root / "config.json")
        paths.public_dir = ROOT / "public"
        config = ConfigStore(paths.config_path, paths=paths)
        config.data.update({
            "host": "127.0.0.1", "port": 0, "access_token": "", "data_dir": str(paths.data_dir),
            "workspace_dir": str(root / "workspace"), "skills_dirs": [], "mcp_servers": [],
        })
        config.data["studio"]["view"] = "studio"  # 覆盖启动时先加载会话、再恢复工作台的场景。
        config.save()
        app = NaibaChatApp(paths=paths)
        try:
            with AppHTTPServer(("127.0.0.1", 0), Handler, app) as server:
                server.daemon_threads = False  # server_close 等待请求释放临时库。
                base = f"http://127.0.0.1:{server.server_port}"
                app.config.data["port"] = server.server_port
                source_id = seed(app, base)
                env = {
                    **os.environ, "NODE_PATH": str(Path.home() / "node_modules"),
                    "NAIBA_SMOKE_BASE": base, "NAIBA_SMOKE_OUTPUT": tmp, "NAIBA_SMOKE_BROWSER_CHANNEL": "msedge",
                    "NAIBA_SMOKE_SRC_ID": source_id, "NAIBA_FIRST_TURN_TEXT": SYSTEM_TEXT,
                    "NAIBA_SMOKE_READER_ID": READER_ID, "NAIBA_SMOKE_REPLY": REPLY,
                }
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                try:
                    for script in ("branch_first_turn_smoke.cjs", "browser_smoke.cjs"):
                        result = subprocess.run(["node", str(ROOT / "verify" / script)], cwd=ROOT, env=env, timeout=120)
                        if result.returncode:
                            return result.returncode
                        if script == "branch_first_turn_smoke.cjs":
                            verify_first_sends(app, source_id)
                finally:
                    server.shutdown()
                    thread.join()
        finally:
            app.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
