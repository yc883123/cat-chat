"""「设置 → 本地模型」页的源码浏览器验收：隔离实例，不碰真实 KVMem / Basalt / Strata，也不启动任何模型。"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from naiba.app import NaibaChatApp
from naiba.config import ConfigStore
from naiba.http import AppHTTPServer, RequestHandler
from naiba.paths import PathContext


def main():
    runtime_root = Path(os.environ.get("NAIBA_SMOKE_RUNTIME_DIR") or ROOT / "verify")
    runtime = Path(tempfile.mkdtemp(prefix="local_models_", dir=runtime_root))
    paths = PathContext.local(runtime, runtime / "config.json")
    paths.public_dir = ROOT / "public"
    config = ConfigStore(paths.config_path, paths=paths)
    # 假的 Basalt 安装目录和模型文件：只为通过路径校验，状态查询不会启动任何进程。
    install = runtime / "fake-basalt"
    (install / "bin").mkdir(parents=True)
    (install / "bin" / "basalt.exe").write_bytes(b"")
    model = runtime / "fake.basalt"
    model.write_bytes(b"")
    # 假的 Strata 安装目录和模型文件夹：同样只为通过路径校验，状态查询不会调用任何命令。
    strata_install = runtime / "fake-strata"
    (strata_install / "bin").mkdir(parents=True)
    (strata_install / "bin" / "strata.cmd").write_bytes(b"")
    strata_model = runtime / "fake-strata-model"
    strata_model.mkdir()
    config.data.update({
        "host": "127.0.0.1", "port": 0, "access_token": "", "data_dir": str(runtime / "data"),
        "workspace_dir": str(runtime / "workspace"), "providers": [], "skills_dirs": [], "mcp_servers": [],
        "local_deploy": {"basalt": {"install_dir": str(install), "model": str(model), "port": 18877,
                                    "max_context": 32768, "kv": "int8", "vision": "dynamic"},
                         "strata": {"install_dir": str(strata_install), "model": str(strata_model), "port": 18876,
                                    "max_context": 32768, "kv": "q4_0", "vision": "on"}},
    })
    config.save()
    app = NaibaChatApp(paths=paths)
    app.super_agent_domain.runtime.shutdown()
    server = AppHTTPServer(("127.0.0.1", 0), RequestHandler, app)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    env = {**os.environ, "NAIBA_SMOKE_BASE": f"http://127.0.0.1:{server.server_port}", "NAIBA_SMOKE_OUTPUT": str(runtime),
           "NAIBA_SMOKE_INSTALL": str(install),
           "NAIBA_SMOKE_STRATA_INSTALL": str(strata_install), "NAIBA_SMOKE_STRATA_MODEL": str(strata_model)}
    print(f"隔离本地模型页：{env['NAIBA_SMOKE_BASE']}，产物：{runtime}", flush=True)
    try:
        subprocess.run(["node", str(ROOT / "verify" / "local_models_smoke.cjs")], cwd=ROOT, env=env, check=True, timeout=180)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        app.stop()


if __name__ == "__main__":
    main()
