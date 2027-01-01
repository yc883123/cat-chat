"""Basalt 本机推理服务的托管层。

和 KVMem 不同，Basalt 没有常驻的控制程序：``bin/basalt.exe serve`` 本身就是推理服务。
所以这里直接由 Cat Chat 以参数数组拉起它、探测它、停止它。

边界：
- 只停止本程序启动的进程。重开时核对启动记录、进程身份和端口归属，不能凭端口接管。
- 命令行从不经过 shell；附加参数按空白拆成数组，并拒绝会改变安全边界的开关。
- 密钥不落盘：Basalt 的 ``--api-key`` 只在命令行上有效，这里不传，推理口只监听 127.0.0.1。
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
from typing import Any, NamedTuple

from naiba import basalt_windows as windows
from naiba.core.fsutil import atomic_write_json

DEFAULT_PORT = 8080
DEFAULT_MAX_CONTEXT = 32768
DEFAULT_KV = "int8"
KV_CHOICES = ("fp16", "int8", "q4_0", "k8v4", "nvfp4", "fp8")
# vision：off / dynamic / 具体显卡号；Basalt 的 cpu 档对本项目没有意义，不提供。
VISION_MODES = ("off", "dynamic")
PROBE_TIMEOUT = 1.5
STOP_WAIT_SECONDS = 15.0
BASALT_EXE = Path("bin/basalt.exe")
# 这些开关会改变监听范围/鉴权/模型来源，不允许经「附加参数」夹带。
_FORBIDDEN_FLAGS = {"--host", "--port", "--model", "--config", "--api-key", "--api-key-file",
                    "--allowed-host", "--cors-origin", "--max-context", "--kv", "--vision", "--open"}
_STATUS_LABEL = {"stopped": "未启动", "starting": "加载中", "ready": "运行中", "failed": "启动失败"}


class BasaltError(RuntimeError):
    """用户可见、已脱敏的 Basalt 错误。"""


def _text(value: Any, limit: int = 240) -> str:
    return str(value or "").strip()[:limit]


def normalize_config(raw: Any) -> dict[str, Any]:
    """校验并规整一份 Basalt 启动配置；只做结构/类型/边界检查，不碰磁盘。"""
    if not isinstance(raw, dict):
        raise ValueError("Basalt 配置必须是对象")
    install_dir = _text(raw.get("install_dir"), 500)
    if install_dir and not Path(install_dir).is_absolute():
        raise ValueError("Basalt 安装目录必须是绝对路径（例如 D:\\basalt\\app\\basalt-v0.7.0-windows-x64）")
    model = _text(raw.get("model"), 500)
    if model and not Path(model).is_absolute():
        raise ValueError("Basalt 模型文件必须是绝对路径")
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
    if vision not in VISION_MODES and not vision.isdigit():
        raise ValueError("识图只能是 关闭 / 动态 / 指定显卡编号")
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
        raise BasaltError(f"Basalt 安装目录不存在：{_text(install_dir, 200) or '（未填写）'}")
    if not (install / BASALT_EXE).is_file():
        raise BasaltError("安装目录缺少 bin/basalt.exe，请确认填写的是 Basalt 解压根目录")
    return install


def build_argv(config: dict[str, Any]) -> list[str]:
    cfg = normalize_config(config)
    install = validate_install(cfg["install_dir"])
    model = Path(cfg["model"])
    if not cfg["model"] or not model.is_file():
        raise BasaltError(f"Basalt 模型文件不存在：{_text(cfg['model'], 200) or '（未填写）'}")
    argv = [str(install / BASALT_EXE), "serve", "--model", str(model),
            "--host", "127.0.0.1", "--port", str(cfg["port"]),
            "--max-context", str(cfg["max_context"]), "--kv", cfg["kv"]]
    if cfg["vision"] != "off":
        argv += ["--vision", cfg["vision"]]
    return argv + _split_extra(cfg["extra_args"])


def probe(port: int, timeout: float = PROBE_TIMEOUT) -> dict[str, Any]:
    """探测 /v1/models：能答 = 就绪；连不上 = 没服务；其它 = 端口被别的程序占用。"""
    url = f"{inference_url(port)}/models"
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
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
    models = [str(item.get("id") or "") for item in (payload.get("data") or []) if isinstance(item, dict)] \
        if isinstance(payload, dict) else []
    return {"kind": "ok", "models": [m for m in models if m]}


def _log_tail(path: Path | None, limit: int = 400) -> str:
    if not path:
        return ""
    try:
        data = Path(path).read_bytes()[-4096:].decode("utf-8", errors="replace")
    except OSError:
        return ""
    lines = [line.strip() for line in data.replace("\r", "").split("\n") if line.strip()]
    return " | ".join(lines[-3:])[-limit:]


class _Owner(NamedTuple):
    pid: int
    exe: str
    created: str
    port: int


_READ_ONLY = "无法确认这个端口上的服务由 Cat Chat 启动，只显示状态，不会停止它。"


class BasaltManager:
    """保留本次启动句柄；重开后的归属由本机进程和端口共同确认。"""

    def __init__(self, state_dir: Path | None = None) -> None:
        self._state_dir = state_dir
        self._handles: dict[int, dict[str, Any]] = {}
        self._lock = threading.RLock()

    def _owner_path(self, port: int) -> Path | None:
        if self._state_dir is None:
            return None
        return self._state_dir / f"owner-{port}.json"

    def _read_owner(self, port: int) -> _Owner | None:
        path = self._owner_path(port)
        if path is None:
            return None
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(record, dict) or record.get("port") != port:
            return None
        pid, exe, created = (record.get(key) for key in ("pid", "exe", "created"))
        if (type(pid) is not int or not 0 < pid <= 0xFFFFFFFF
                or not isinstance(exe, str) or not Path(exe).is_absolute()
                or Path(exe).name.lower() != BASALT_EXE.name or "\x00" in exe
                or not isinstance(created, str) or not created.isdecimal()):
            return None
        return _Owner(pid, exe, created, port)

    def _forget(self, owner: _Owner) -> None:
        path = self._owner_path(owner.port)
        if path is not None and self._read_owner(owner.port) == owner:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                # 进程已经退出；残留记录仍须通过创建时间校验，不能据此停止新进程。
                pass

    def _owned(self, port: int) -> dict[str, Any] | None:
        handle = self._handles.get(int(port))
        return handle if handle and handle["process"].poll() is None else None

    def _ownership(self, port: int, config: dict[str, Any] | None = None) -> tuple[str, _Owner | None]:
        live = self._owned(port)
        owner = live.get("owner") if live else self._read_owner(port)
        if owner is None:
            return ("live" if live else "none"), None
        state = windows.check_owner(*owner)
        if state == "gone":
            self._forget(owner)
            return "none", None
        if config is not None:
            install = config["install_dir"]
            if not install or (Path(install) / BASALT_EXE).resolve() != Path(owner.exe):
                return "foreign", None
        return state, owner

    def owned_running(self, port: int) -> bool:
        with self._lock:
            state, _ = self._ownership(int(port))
            return state in {"live", "loading", "match"}

    def status(self, config: dict[str, Any]) -> dict[str, Any]:
        cfg = normalize_config(config)
        port = cfg["port"]
        found = probe(port)
        with self._lock:
            state, _ = self._ownership(port, cfg)
            dead = self._handles.get(port) if state == "none" else None
        managed = state in {"match", "loading", "live"}
        payload: dict[str, Any] = {"ok": True, "port": port, "inference_url": inference_url(port),
                                   "model": Path(cfg["model"]).name if cfg["model"] else "",
                                   "managed": managed}
        if found["kind"] == "ok":
            payload.update(status="ready", external=not managed, models=found.get("models", []))
            if not managed:
                payload["hint"] = _READ_ONLY
        elif state in {"foreign", "unknown"}:
            payload.update(status="unknown", external=True, error=_READ_ONLY)
        elif managed:
            payload.update(status="starting")
        elif found["kind"] == "foreign":
            payload.update(status="failed", external=True, error=f"端口 {port} 被其他程序占用：{found.get('error', '')}")
        elif dead and dead.get("stopping"):
            payload.update(status="stopped")
        elif dead:
            code = dead["process"].returncode
            tail = _log_tail(dead.get("log_path"))
            payload.update(status="failed", error=f"Basalt 进程已退出（退出码 {code}）" + (f"：{tail}" if tail else ""))
        else:
            payload.update(status="stopped")
        payload["label"] = _STATUS_LABEL.get(payload["status"], payload["status"])
        return payload

    def start(self, config: dict[str, Any], *, log_path: Path) -> dict[str, Any]:
        cfg = normalize_config(config)
        port = cfg["port"]
        with self._lock:
            state, _ = self._ownership(port, cfg)
            if state in {"live", "match", "loading"}:
                return {"ok": True, "accepted": False, "message": "Basalt 正在运行或加载中"}
            if state != "none":
                raise BasaltError(_READ_ONLY)
            found = probe(port)
            if found["kind"] != "unreachable":
                raise BasaltError(f"端口 {port} 已有服务在响应，不会重复启动；如需重启请先在原处停止它")
            argv = build_argv(cfg)
            log_path = Path(log_path)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            try:
                log = log_path.open("ab")
            except OSError as exc:
                raise BasaltError(f"无法写 Basalt 日志（{log_path.parent}）：{exc}") from None
            try:
                process = subprocess.Popen(  # noqa: S603 - 参数数组，不经 shell
                    argv, cwd=cfg["install_dir"], stdin=subprocess.DEVNULL,
                    stdout=log, stderr=subprocess.STDOUT, creationflags=flags, close_fds=True)
            except OSError as exc:
                raise BasaltError(f"无法启动 Basalt：{exc}") from None
            finally:
                log.close()
            handle = {"process": process, "log_path": log_path, "started": time.time()}
            self._handles[port] = handle
            result = {"ok": True, "accepted": True, "message": "已请求启动 Basalt，等待模型加载"}
            path = self._owner_path(port)
            if path is not None and os.name == "nt":
                # 仅记录本次 Popen 返回且仍存活的进程，不从已占用的端口推断启动者。
                try:
                    identity = windows.identity(process.pid)
                    if not identity or Path(identity[0]) != Path(argv[0]).resolve() or process.poll() is not None:
                        raise OSError("无法核实启动进程")
                    owner = _Owner(process.pid, identity[0], identity[1], port)
                    handle["owner"] = owner
                    atomic_write_json(path, owner._asdict())
                except OSError:
                    result["warning"] = "已发出启动请求，但未能记录进程身份。重开 Cat Chat 后可能只能查看状态。"
            return result

    def stop(self, config: dict[str, Any]) -> dict[str, Any]:
        cfg = normalize_config(config)
        port = cfg["port"]
        with self._lock:
            state, owner = self._ownership(port, cfg)
            if state == "none":
                if probe(port)["kind"] != "unreachable":
                    raise BasaltError(_READ_ONLY)
                return {"ok": True, "accepted": False, "message": "Basalt 已经停止"}
            if state == "live":
                # 无持久化身份时只允许使用当前实例实际持有的进程对象。
                self._terminate(self._handles[port]["process"])
            elif owner is not None and state in {"match", "loading"}:
                if not windows.stop_owner(*owner):
                    raise BasaltError("无法确认 Basalt 的进程归属或退出状态，请刷新后重试")
                self._forget(owner)
            else:
                raise BasaltError(_READ_ONLY)
            if port in self._handles:
                # 只在确认退出后标记，刷新时才不会把主动停止当作进程崩溃。
                self._handles[port]["stopping"] = True
        return {"ok": True, "accepted": True, "message": "已停止 Basalt 并释放显存"}

    @staticmethod
    def _terminate(process: subprocess.Popen) -> None:
        # Basalt 会派生引擎子进程；Windows 上要连同进程树一起结束，显存才会真正释放。
        if os.name == "nt":
            try:
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True,
                               timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
            except (OSError, subprocess.SubprocessError):
                process.kill()
        else:
            process.terminate()
        try:
            process.wait(timeout=STOP_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                raise BasaltError("Basalt 未在预期时间内退出，请稍后刷新状态确认") from None
