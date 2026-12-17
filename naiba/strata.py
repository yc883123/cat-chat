"""Strata 本机推理服务的托管层。

Strata 终端版自带管理命令：``strata launch --no-tui`` 会在后台拉起推理服务后返回，
``strata launch --stop`` 停掉它，``strata launch --status --output json`` 列出正在服务的实例。
所以这里不持有推理进程本身，只负责以参数数组调用这几条命令，并用 /v1/models 探测是否就绪。

边界：
- 命令行从不经过 shell；附加参数按空白拆成数组，并拒绝会改变安全边界的开关。
- 推理口只监听 127.0.0.1 且不设 API Key（--access local --no-api-key），密钥不落盘。
- 只停止 Strata 自己登记在册的实例：本程序启动过它，或 ``--status`` 报告有在跑的实例；
  端口上是别的程序时只读状态，不接管、不终止。
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_PORT = 8080
DEFAULT_MAX_CONTEXT = 32768
DEFAULT_KV = "int8"
KV_CHOICES = ("int8", "q4_0", "k8v4", "fp16")
# on：由 Strata 按显存选读图方式；cpu / gpu：指定读图位置；off：不读图。
VISION_MODES = ("off", "on", "cpu", "gpu")
PROBE_TIMEOUT = 1.5
COMMAND_TIMEOUT = 60.0
# 启动命令退出后服务还可能在加载模型，这段时间内没探测到就仍按「加载中」处理。
LOAD_GRACE_SECONDS = 600.0
STRATA_CMD = Path("bin/strata.cmd")
# 这些开关会改变监听范围/鉴权/模型来源/运行方式，不允许经「附加参数」夹带。
# --family / --model 只告诉 Strata 这份文件按哪个模型识别（自己的量化文件需要），放行给「附加参数」。
_FORBIDDEN_FLAGS = {
    "--model-path", "--custom-label", "--port", "--context", "--kv", "--vision",
    "--access", "--listen", "--api-key", "--api-key-env", "--new-key", "--no-api-key", "--show-key",
    "--open", "--preset", "--save-preset", "--delete-preset", "--list-presets", "--stop", "--status",
    "--restart", "--yes", "--no-tui", "--plan", "--feed", "--data-dir", "--move-data", "--output",
    "--engine-path", "--pack-path", "--dfly-model",
}
_STATUS_LABEL = {"stopped": "未启动", "starting": "加载中", "ready": "运行中", "failed": "启动失败"}


class StrataError(RuntimeError):
    """用户可见、已脱敏的 Strata 错误。"""


def _text(value: Any, limit: int = 240) -> str:
    return str(value or "").strip()[:limit]


def normalize_config(raw: Any) -> dict[str, Any]:
    """校验并规整一份 Strata 启动配置；只做结构/类型/边界检查，不碰磁盘。"""
    if not isinstance(raw, dict):
        raise ValueError("Strata 配置必须是对象")
    install_dir = _text(raw.get("install_dir"), 500)
    if install_dir and not Path(install_dir).is_absolute():
        raise ValueError("Strata 安装目录必须是绝对路径（例如 D:\\strata\\data\\terminal\\current）")
    model = _text(raw.get("model"), 500)
    if model and not Path(model).is_absolute():
        raise ValueError("Strata 模型必须是绝对路径（模型文件，或存放全部分片的文件夹）")
    try:
        port = int(raw.get("port") or DEFAULT_PORT)
        max_context = int(raw.get("max_context") or DEFAULT_MAX_CONTEXT)
    except (TypeError, ValueError):
        raise ValueError("端口和最大上下文必须是整数") from None
    if not 1024 <= port <= 65535:
        raise ValueError("服务端口必须在 1024–65535 之间")
    if not 512 <= max_context <= 4_194_304:
        raise ValueError("最大上下文必须在 512–4194304 之间")
    kv = _text(raw.get("kv") or DEFAULT_KV, 20).lower()
    if kv not in KV_CHOICES:
        raise ValueError(f"KV 精度只能是：{'、'.join(KV_CHOICES)}")
    vision = _text(raw.get("vision") or "off", 20).lower()
    if vision not in VISION_MODES:
        raise ValueError("识图只能是 关闭 / 自动 / 内存 / 显卡")
    extra = _text(raw.get("extra_args"), 600)
    _split_extra(extra)  # 提前校验，保存时就报错而不是启动时
    return {
        "install_dir": install_dir, "model": model, "port": port, "max_context": max_context,
        "kv": kv, "vision": vision, "extra_args": extra,
        "stop_comfyui": bool(raw.get("stop_comfyui", False)),
    }


def _split_extra(extra: str) -> list[str]:
    if not extra:
        return []
    try:
        parts = shlex.split(extra, posix=False)
    except ValueError:
        raise ValueError("附加启动参数引号不匹配") from None
    for part in parts:
        flag = part.split("=", 1)[0].lower()
        if flag in _FORBIDDEN_FLAGS:
            raise ValueError(f"附加启动参数不能包含 {flag}：请使用上方对应的设置项")
        if any(ch in part for ch in "&|;<>`\n\r"):
            raise ValueError("附加启动参数包含不允许的字符")
    return [part.strip('"') for part in parts]


def inference_url(port: int) -> str:
    return f"http://127.0.0.1:{int(port)}/v1"


def validate_install(install_dir: str) -> Path:
    install = Path(install_dir).expanduser()
    if not install_dir or not install.is_dir():
        raise StrataError(f"Strata 安装目录不存在：{_text(install_dir, 200) or '（未填写）'}")
    if not (install / STRATA_CMD).is_file():
        raise StrataError("安装目录缺少 bin\\strata.cmd，请确认填写的是 Strata 终端版的根目录（里面有 bin、python、strata.py）")
    return install


def _command(install: Path, *args: str) -> list[str]:
    return [str(install / STRATA_CMD), *args]


def build_argv(config: dict[str, Any]) -> list[str]:
    cfg = normalize_config(config)
    install = validate_install(cfg["install_dir"])
    model = Path(cfg["model"])
    if not cfg["model"] or not model.exists():
        raise StrataError(f"Strata 模型不存在：{_text(cfg['model'], 200) or '（未填写）'}")
    argv = _command(
        install, "launch", "--model-path", str(model), "--context", str(cfg["max_context"]),
        "--kv", cfg["kv"], "--vision", cfg["vision"], "--access", "local", "--port", str(cfg["port"]),
        "--no-api-key", "--yes", "--no-tui")
    return argv + _split_extra(cfg["extra_args"])


def probe(port: int, timeout: float = PROBE_TIMEOUT) -> dict[str, Any]:
    """探测 /v1/models：能答 = 就绪；连不上 = 没服务；其它 = 端口被别的程序占用。"""
    request = urllib.request.Request(f"{inference_url(port)}/models", headers={"Accept": "application/json"})
    # 回环地址不走代理，避免系统代理把本机请求发出去。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace") or "{}")
    except urllib.error.HTTPError as exc:
        return {"kind": "foreign", "error": f"端口返回 HTTP {exc.code}"}
    except (urllib.error.URLError, TimeoutError, OSError):
        return {"kind": "unreachable"}
    except ValueError:
        return {"kind": "foreign", "error": "端口返回了无效响应"}
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        return {"kind": "foreign", "error": "未返回模型列表"}
    models = [item["id"].strip() for item in payload["data"]
              if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip()]
    return {"kind": "ok" if models else "empty", "models": models}


def parse_running(output: str) -> list[Any]:
    """读 ``strata launch --status --output json`` 的输出，返回在跑的实例；读不懂就当没有。"""
    text = str(output or "").strip()
    start = text.find("{")
    if start < 0:
        return []
    try:
        payload = json.loads(text[start:])
    except ValueError:
        return []
    running = payload.get("running") if isinstance(payload, dict) else None
    return list(running) if isinstance(running, list) else []


def _log_tail(path: Path | None, limit: int = 400) -> str:
    if not path:
        return ""
    try:
        data = Path(path).read_bytes()[-4096:].decode("utf-8", errors="replace")
    except OSError:
        return ""
    lines = [line.strip() for line in data.replace("\r", "").split("\n") if line.strip()]
    return " | ".join(lines[-3:])[-limit:]


def _mark(path: Path) -> tuple[int, int, int, bytes]:
    try:
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            stream.seek(max(0, stat.st_size - 128))
            return stat.st_ino, stat.st_size, stat.st_mtime_ns, stream.read(128)
    except OSError:
        return 0, 0, 0, b""


def _launch_error(handle: dict[str, Any]) -> str:
    # 服务可能在 launch 返回后才退出；只检查本轮追加或重写的内容。
    for path, (inode, offset, modified, anchor) in handle.get("logs", {}).items():
        try:
            with path.open("rb") as stream:
                stat = os.fstat(stream.fileno())
                if stat.st_ino != inode or stat.st_size < offset:
                    offset = 0
                elif offset:
                    stream.seek(offset - len(anchor))
                    if stream.read(len(anchor)) != anchor or (stat.st_size == offset and stat.st_mtime_ns != modified):
                        offset = 0
                stream.seek(max(offset, stat.st_size - 16384))
                lines = stream.read(16384).decode("utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            text = line.strip().lower()
            if any(word in text for word in ("warning", "fallback", "falling back", "continuing")):
                continue
            if text.startswith(("fatal:", "panic:")) or (text.startswith("strata serve:") and any(
                    word in text for word in ("out of memory", "failed", "error", "cannot", "unable"))):
                return line.strip()[:400]
    return ""


def _run(argv: list[str], cwd: str, timeout: float = COMMAND_TIMEOUT) -> subprocess.CompletedProcess:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    return subprocess.run(  # noqa: S603 - 参数数组，不经 shell
        argv, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
        creationflags=flags, check=False)


class StrataManager:
    """记录本程序拉起过的 Strata 启动命令。线程安全。"""

    def __init__(self) -> None:
        self._handles: dict[int, dict[str, Any]] = {}
        self._lock = threading.RLock()

    def owned_running(self, port: int) -> bool:
        with self._lock:
            handle = self._handles.get(int(port))
            return bool(handle and handle["process"].poll() is None)

    def _managed_by_strata(self, cfg: dict[str, Any]) -> bool:
        try:
            install = validate_install(cfg["install_dir"])
            done = _run(_command(install, "launch", "--status", "--output", "json"), str(install), 5.0)
        except (StrataError, OSError, subprocess.SubprocessError):
            return False
        rows = parse_running(done.stdout.decode("utf-8", errors="replace"))
        return (done.returncode == 0 and len(rows) == 1
                and ((isinstance(rows[0], dict) and str(rows[0].get("port")) == str(cfg["port"]))
                     or (isinstance(rows[0], int) and not isinstance(rows[0], bool)
                         and rows[0] == cfg["port"])))

    def status(self, config: dict[str, Any]) -> dict[str, Any]:
        cfg = normalize_config(config)
        port = cfg["port"]
        with self._lock:
            handle = self._handles.get(port)
        process = handle["process"] if handle else None
        if process:
            process.poll()
        found = probe(port)
        payload: dict[str, Any] = {"ok": True, "port": port, "inference_url": inference_url(port),
                                   "model": Path(cfg["model"]).name if cfg["model"] else "",
                                   "managed": bool(handle)}
        failure = _launch_error(handle) if handle else ""
        if handle and not failure and handle.get("failure"):
            if found["kind"] == "ok" and ((process and process.returncode is None)
                    or (cfg["install_dir"] and self._managed_by_strata(cfg))):
                handle["last_failure"] = handle.pop("failure")
            else:
                failure = handle["failure"]
        if failure:
            handle["failure"] = failure
            reason = "内存或显存不足" if "out of memory" in failure.lower() else "服务启动失败"
            payload.update(status="failed", error=f"Strata {reason}：{failure}")
        elif found["kind"] == "empty" and not handle:
            external = not (cfg["install_dir"] and self._managed_by_strata(cfg))
            payload.update(status="failed", external=external, error=f"端口 {port} 模型列表为空，模型未就绪"
                           + ("；无法确认归属，请在原处停止服务" if external else ""))
        elif found["kind"] == "ok":
            if handle:
                handle["ready"] = True
            # 本程序没启动过它时，再问 Strata 自己是否登记了这个实例，决定能不能在这里停止。
            external = not handle and not (cfg["install_dir"] and self._managed_by_strata(cfg))
            payload.update(status="ready", external=external, models=found.get("models", []))
        elif found["kind"] == "foreign":
            payload.update(status="failed", error=f"端口 {port} 被其他程序占用：{found.get('error', '')}")
        elif handle and handle.get("ready"):
            payload.update(status="failed", error="Strata 服务失去响应，请刷新或停止后重试")
        elif handle and process.returncode not in (0, None):
            tail = _log_tail(handle.get("log_path"))
            payload.update(status="failed", error=f"Strata 启动命令已退出（退出码 {process.returncode}）"
                           + (f"：{tail}" if tail else ""))
        elif handle and time.time() - handle["started"] >= LOAD_GRACE_SECONDS:
            payload.update(status="failed", error="Strata 启动超时，模型未就绪，请检查 bin/stderr.log")
        elif handle:
            payload.update(status="starting", hint="模型列表为空，等待加载" if found["kind"] == "empty" else "")
        else:
            payload.update(status="stopped")
        payload["label"] = _STATUS_LABEL.get(payload["status"], payload["status"])
        return payload

    def start(self, config: dict[str, Any], *, log_path: Path) -> dict[str, Any]:
        cfg = normalize_config(config)
        port = cfg["port"]
        with self._lock:
            if self.owned_running(port):
                return {"ok": True, "accepted": False, "message": "Strata 正在启动中"}
            found = probe(port)
            if found["kind"] != "unreachable":
                raise StrataError(f"端口 {port} 已有服务在响应，不会重复启动；如需重启请先在原处停止它")
            argv = build_argv(cfg)
            log_path = Path(log_path)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            try:
                stderr = Path(cfg["install_dir"]) / "bin" / "stderr.log"
                logs = {path: _mark(path) for path in (stderr, log_path)}
                log = log_path.open("ab")
            except OSError as exc:
                raise StrataError(f"无法写 Strata 日志（{log_path.parent}）：{exc}") from None
            try:
                process = subprocess.Popen(  # noqa: S603 - 参数数组，不经 shell
                    argv, cwd=cfg["install_dir"], stdin=subprocess.DEVNULL,
                    stdout=log, stderr=subprocess.STDOUT, creationflags=flags, close_fds=True)
            except OSError as exc:
                raise StrataError(f"无法启动 Strata：{exc}") from None
            finally:
                log.close()
            self._handles[port] = {"process": process, "log_path": log_path, "logs": logs,
                                   "install_dir": cfg["install_dir"], "started": time.time()}
        return {"ok": True, "accepted": True, "message": "已请求启动 Strata，等待模型加载"}

    def stop(self, config: dict[str, Any]) -> dict[str, Any]:
        cfg = normalize_config(config)
        port = cfg["port"]
        with self._lock:
            handle = self._handles.get(port)
            if handle and handle.get("install_dir") != cfg["install_dir"]:
                raise StrataError("安装目录已改变，请使用启动时的目录停止 Strata")
            serving = probe(port)["kind"] in ("ok", "empty")
            if serving and (not handle or handle.get("failure")) and not self._managed_by_strata(cfg):
                raise StrataError("该 Strata 不是由 Cat Chat 或 Strata 启动命令登记的，为避免误杀不会停止它；请在启动它的地方关闭")
            if not handle and not serving:
                return {"ok": True, "accepted": False, "message": "Strata 已经停止"}
            if handle:
                if handle["process"].poll() is None:  # 启动命令还没返回就先结束它
                    handle["process"].kill()
            install = validate_install(cfg["install_dir"])
            try:
                done = _run(_command(install, "launch", "--stop"), str(install))
            except (OSError, subprocess.SubprocessError) as exc:
                raise StrataError(f"停止 Strata 失败：{exc}") from None
            if done.returncode != 0 and probe(port)["kind"] in ("ok", "empty"):
                detail = (done.stdout + done.stderr).decode("utf-8", errors="replace").strip()[-200:]
                raise StrataError(f"Strata 未能停止（退出码 {done.returncode}）" + (f"：{detail}" if detail else ""))
            self._handles.pop(port, None)
        return {"ok": True, "accepted": True, "message": "已停止 Strata 并释放显存"}
