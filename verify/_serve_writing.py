"""Serve real workbench code with isolated data and deterministic writing responses."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from studio_result_fixture import complete_result_reply, write_result_reply
from naiba.app import NaibaChatApp
from naiba.config import ConfigStore
from naiba.http import AppHTTPServer, RequestHandler
from naiba.paths import PathContext


def respond(raw):
    if "任务：故事提案" in raw:
        return {"title": "昨日订单", "summary": "骑手必须赶在昨天之前送达。", "selling": "收件人是自己。",
                "dilemma": "签收即失去今天的记忆。", "direction": "沿着小票寻找最后一名顾客。"}
    if "任务：试写第一章" in raw:
        return "雨刷停在玻璃中央。\n\n小票还热着，送达时间却是昨天。"
    if "任务：故事大纲" in raw:
        return "订单把骑手引到停业的餐馆。骑手必须在记忆消失前找到收件人。"
    if "任务：章节目录" in raw:
        start, end = map(int, re.search(r"只规划第(\d+)至第(\d+)章", raw).groups())
        return {"chapters": [{"no": n, "title": f"订单{n}", "beat": f"第{n}间店里的线索"} for n in range(start, end + 1)]}
    if "任务：分集大纲" in raw or "任务：单集改纲" in raw:
        start, end = map(int, re.search(r"只写第(\d+)到第(\d+)项", raw).groups())
        ids = list(map(int, re.findall(r"第(\d+)章 .*?（第\d+–\d+字）", raw)))
        return {"episodes": [{"no": n, "title": f"门牌{n}", "opening": "门铃响起。", "ending": f"发现第{n}张收据。",
                              "conflict": "没人愿意开门。", "turn": "门被推开。", "people": "骑手", "places": "楼道",
                              "events": "送达", "cuts": "无", "added": "无", "refs": ids} for n in range(start, end + 1)]}
    if "任务：剧本正文" in raw:
        return "第1场 夜 外 街头\n骑手：你要的东西到了。\n第2场 夜 内 走廊\n门里的人：你来晚了。"
    if "任务：局部改稿" in raw:
        return "明天见"
    if "任务：审稿" in raw:
        return {"issues": [{"kind": "建议", "quote": raw.split("【指定范围开始】\n")[1][:2], "reason": "开头可压缩"}], "limits": "仅核对选区"}
    if "任务：整理原文" in raw:
        return "骑手找到新的线索。"
    raise AssertionError("未预期的写作任务")


def main():
    runtime = Path(tempfile.mkdtemp(prefix="writing_", dir=ROOT / "verify"))
    paths = PathContext.local(runtime, runtime / "config.json")
    paths.public_dir = ROOT / "public"
    config = ConfigStore(paths.config_path, paths=paths)
    config.data.update({"host": "127.0.0.1", "port": 0, "access_token": "", "data_dir": str(runtime / "data"),
                        "workspace_dir": str(runtime / "workspace"), "skills_dirs": [], "mcp_servers": [],
                        "providers": [{"id": "writing", "kind": "online", "name": "本地测试", "model": "离线样稿",
                                       "api_key": "fixture-only", "base_url": "http://127.0.0.1:1/v1",
                                       "request_format": "openai_chat", "context_window": 64000}]})
    legacy_novel = "novel_ui_smoke.cjs" in sys.argv[1:]
    if legacy_novel:
        config.data["providers"] = [{**config.data["providers"][0], "id": name, "name": name, "model": model}
                                    for name, model in (("probe-te", "probe-default"), ("probe-moda", "probe-qwen"))]
    config.save()
    config.set_default_model_key("online:probe-te" if legacy_novel else "online:writing")
    app = NaibaChatApp(paths=paths)
    app.models.list_online_models = lambda _profile: ["离线样稿"]
    calls = []

    def complete(profile, messages, options, status_provider=None):
        assert profile["model"] == "离线样稿"
        raw = "\n".join(str(m.get("content") or "") for m in messages)
        calls.append(raw)
        app.models.last_finish_reason = "stop"
        app.models.last_reasoning = ""
        app.models.last_tool_calls = []
        app.models.last_usage = {"input_tokens": 50, "output_tokens": 60}
        if "任务：" in raw and "你是创作助手" in raw:
            reply = respond(raw)
            return reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
        receipt = complete_result_reply(messages)
        if receipt:
            return receipt
        if "open_threads" in raw:
            return write_result_reply(json.dumps({"summary": "骑手继续送单。", "events": ["抵达餐馆"], "characters": [],
                                                  "relations": [], "knowledge": [], "open_threads": [], "next_hooks": []}, ensure_ascii=False))
        assert "小票还热着" in raw, "第二章没有引用已采用的开篇"
        return write_result_reply("餐馆的灯灭了。骑手拿出那张小票，对着月光读上面的地址。")

    app.models.complete = complete
    preview = len(sys.argv) > 2 and sys.argv[1] == "--preview"
    server = AppHTTPServer(("127.0.0.1", int(sys.argv[2]) if preview else 0), RequestHandler, app)
    server.daemon_threads = True
    base = f"http://127.0.0.1:{server.server_port}"
    print(base, runtime, flush=True)
    try:
        if preview:
            server.serve_forever()
        else:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                env = {**os.environ, "NAIBA_SMOKE_BASE": base, "NAIBA_SMOKE_OUTPUT": str(runtime)}
                for script in (sys.argv[1:] or ["writing_smoke.cjs", "browser_smoke.cjs"]):
                    subprocess.run(["node", str(ROOT / "verify" / script)], env=env, check=True, timeout=300)
                if not sys.argv[1:]:
                    assert sum("任务：故事提案" in call for call in calls) == 2, "每个视口只应生成一次提案"
            finally:
                server.shutdown()
                thread.join(timeout=5)
    finally:
        server.server_close()
        app.stop()


if __name__ == "__main__":
    main()
