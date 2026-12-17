# -*- coding: utf-8 -*-
"""Strata 托管层与本地模型配置测试：参数拼装、边界校验、状态探测、停止边界、配置持久化。"""
from __future__ import annotations

import http.server
import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from naiba import strata
from naiba.config import ConfigStore


def _fake_install(root: Path) -> tuple[Path, Path]:
    install = root / "strata"
    (install / "bin").mkdir(parents=True)
    (install / "bin" / "strata.cmd").write_bytes(b"")
    model = root / "models" / "Qwen4-UD-Q6_K"
    model.mkdir(parents=True)
    return install, model


class _ModelsHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = json.dumps({"data": [{"id": "demo-model"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _done(returncode=0, out=b"", err=b""):
    return subprocess.CompletedProcess([], returncode, out, err)


class StrataConfigTests(unittest.TestCase):
    def test_defaults_and_argv_never_expose_the_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, model = _fake_install(Path(tmp))
            cfg = strata.normalize_config({"install_dir": str(install), "model": str(model)})
            self.assertEqual((cfg["port"], cfg["max_context"], cfg["kv"], cfg["vision"]), (8080, 32768, "int8", "off"))
            self.assertFalse(cfg["stop_comfyui"])
            argv = strata.build_argv(cfg)
            self.assertTrue(argv[0].endswith("strata.cmd"))
            self.assertEqual(argv[1], "launch")
            self.assertEqual(argv[argv.index("--model-path") + 1], str(model))
            self.assertEqual(argv[argv.index("--context") + 1], "32768")
            self.assertEqual(argv[argv.index("--access") + 1], "local")  # 只监听本机
            for flag in ("--no-api-key", "--yes", "--no-tui"):
                self.assertIn(flag, argv)
            self.assertNotIn("--open", argv)

    def test_vision_and_kv_choices(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, model = _fake_install(Path(tmp))
            base = {"install_dir": str(install), "model": str(model)}
            argv = strata.build_argv({**base, "vision": "cpu", "kv": "q4_0"})
            self.assertEqual(argv[argv.index("--vision") + 1], "cpu")
            self.assertEqual(argv[argv.index("--kv") + 1], "q4_0")
            for bad in ({"vision": "dynamic"}, {"kv": "nvfp4"}):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    strata.normalize_config({**base, **bad})

    def test_extra_args_cannot_change_security_boundary(self):
        for bad in ("--access lan", "--port=9", "--api-key x", "--model-path other", "--stop", "--x & calc",
                    "--listen 0.0.0.0", "--restart", "--data-dir D:\\x"):
            with self.subTest(extra=bad), self.assertRaises(ValueError):
                strata.normalize_config({"extra_args": bad})
        self.assertEqual(strata._split_extra("--parallel 2"), ["--parallel", "2"])
        # 自己的量化文件要靠 --family / --model 告诉 Strata 按哪个模型识别
        self.assertEqual(strata._split_extra("--family qwen4-35b-a3b --model UD-Q6_K_XL"),
                         ["--family", "qwen4-35b-a3b", "--model", "UD-Q6_K_XL"])

    def test_bounds_and_relative_paths_rejected(self):
        for bad in ({"port": 80}, {"port": 70000}, {"max_context": 10}, {"install_dir": "relative/dir"},
                    {"model": "relative/model"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                strata.normalize_config(bad)

    def test_missing_files_give_readable_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, model = _fake_install(Path(tmp))
            with self.assertRaises(strata.StrataError):
                strata.build_argv({"install_dir": str(install), "model": str(Path(tmp) / "nope")})
            with self.assertRaises(strata.StrataError):
                strata.build_argv({"install_dir": str(Path(tmp) / "missing"), "model": str(model)})
            (install / "bin" / "strata.cmd").unlink()
            with self.assertRaises(strata.StrataError):
                strata.build_argv({"install_dir": str(install), "model": str(model)})

    def test_single_gguf_file_is_accepted_as_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, _model = _fake_install(Path(tmp))
            gguf = Path(tmp) / "m.gguf"
            gguf.write_bytes(b"x")
            argv = strata.build_argv({"install_dir": str(install), "model": str(gguf)})
            self.assertEqual(argv[argv.index("--model-path") + 1], str(gguf))


class StrataStatusTests(unittest.TestCase):
    def test_recovered_managed_probe(self):
        from unittest.mock import Mock, patch
        from naiba.strata import StrataManager
        with tempfile.TemporaryDirectory() as tmp, patch('naiba.strata.probe') as probe:
            log = Path(tmp) / 'stderr.log'
            log.touch()
            stat = log.stat()
            process = Mock(returncode=None)
            process.poll.return_value = None
            manager = StrataManager()
            cfg = {'port': 18997}
            manager._handles[18997] = {'process': process, 'started': 0,
                                       'logs': {log: (stat.st_ino, 0, stat.st_mtime_ns, b'')}}
            probe.return_value = {'kind': 'ok', 'models': ['local-model']}
            self.assertEqual(manager.status(cfg)['status'], 'ready')
            log.write_text('fatal: out of memory', encoding='utf-8')
            self.assertEqual(manager.status(cfg)['status'], 'failed')
            log.write_text('', encoding='utf-8')
            self.assertEqual(manager.status(cfg)['status'], 'ready')
            probe.return_value = {'kind': 'foreign', 'error': 'foreign-service'}
            result = manager.status(cfg)
            self.assertEqual(result['status'], 'failed')
            self.assertIn('foreign-service', result['error'])


    @mock.patch.object(strata, "probe", return_value={"kind": "unreachable"})
    @mock.patch.object(subprocess, "Popen")
    def test_background_oom_retry_timeout_and_cancel(self, popen, probe):
        with tempfile.TemporaryDirectory() as tmp:
            install, model = _fake_install(Path(tmp))
            cfg = {"install_dir": str(install), "model": str(model)}
            stderr = install / "bin" / "stderr.log"
            oom = b"strata serve: prefill: the token id buffer (out of memory)" + bytes([10])
            stderr.write_bytes(oom)
            proc = popen.return_value
            proc.poll.return_value = proc.returncode = 0
            manager = strata.StrataManager()
            log = Path(tmp) / "launch.log"
            manager.start(cfg, log_path=log)
            with stderr.open("ab") as out:
                out.write(b"strata serve: swap failed, falling back" + bytes([10]))
            self.assertEqual(manager.status(cfg)["status"], "starting")
            with stderr.open("ab") as out:
                out.write(oom)
            self.assertIn("out of memory", manager.status(cfg)["error"])
            stderr.unlink()
            self.assertEqual(manager.status(cfg)["status"], "failed")
            manager.start(cfg, log_path=log)
            self.assertEqual(manager.status(cfg)["status"], "starting")
            with mock.patch.object(strata, "LOAD_GRACE_SECONDS", 0):
                self.assertIn("超时", manager.status(cfg)["error"])
            proc.poll.return_value = proc.returncode = None
            with mock.patch.object(strata, "_run", return_value=_done(out=b"")):
                manager.stop(cfg)
            proc.kill.assert_called_once()
            self.assertEqual(manager.status(cfg)["status"], "stopped")

    def test_empty_models_do_not_report_ready(self):
        with mock.patch.object(strata.urllib.request, "build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value = b'{"data":[]}'
            result = strata.StrataManager().status({"port": 8080})
            self.assertEqual(result["status"], "failed")
            self.assertTrue(result["external"])

    def test_parse_running_reads_only_the_running_list(self):
        self.assertEqual(strata.parse_running('{"schema_version": 1, "ok": true, "running": []}\r\n'), [])
        self.assertEqual(len(strata.parse_running('noise {"running": [{"port": 8080}]}')), 1)
        for bad in ("", "not json", "[]", '{"running": "x"}'):
            self.assertEqual(strata.parse_running(bad), [])

    def test_stopped_when_nothing_listens(self):
        status = strata.StrataManager().status({"port": 18998})
        self.assertEqual(status["status"], "stopped")
        self.assertNotIn("error", status)

    def test_foreign_service_is_ready_and_cannot_be_stopped_or_restarted(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ModelsHandler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            manager = strata.StrataManager()
            with tempfile.TemporaryDirectory() as tmp:
                install, model = _fake_install(Path(tmp))
                cfg = {"port": port, "install_dir": str(install), "model": str(model)}
                with mock.patch.object(strata, "_run", return_value=_done(out=b'{"running": []}')) as run:
                    status = strata.StrataManager.status(manager, cfg)
                    self.assertEqual(status["status"], "ready")
                    self.assertTrue(status["external"])
                    self.assertEqual(status["models"], ["demo-model"])
                    with self.assertRaises(strata.StrataError):
                        manager.stop(cfg)  # Strata 没登记它，不能停
                    self.assertFalse(any("--stop" in call.args[0] for call in run.call_args_list))
                with self.assertRaises(strata.StrataError):  # 端口已被占用，不重复启动
                    manager.start(cfg, log_path=Path(tmp) / "log.txt")
        finally:
            server.shutdown()
            server.server_close()

    def test_service_registered_by_strata_can_be_stopped(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ModelsHandler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            manager = strata.StrataManager()
            with tempfile.TemporaryDirectory() as tmp:
                install, model = _fake_install(Path(tmp))
                cfg = {"port": port, "install_dir": str(install), "model": str(model)}
                calls = []

                def fake_run(argv, cwd, timeout=60.0):
                    calls.append(argv[1:])
                    # The local 5070 Ti wrapper reports running ports as integers.
                    return _done(out=json.dumps({"running": [port]}).encode() if "--status" in argv else b"")

                with mock.patch.object(strata, "_run", side_effect=fake_run):
                    self.assertFalse(manager.status(cfg)["external"])
                    result = manager.stop(cfg)
                self.assertTrue(result["accepted"])
                self.assertIn(["launch", "--stop"], calls)
        finally:
            server.shutdown()
            server.server_close()

    def test_failed_launch_command_reports_log_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, model = _fake_install(Path(tmp))
            log = Path(tmp) / "strata.log"
            log.write_text("loading\nout of memory\n", encoding="utf-8")
            process = mock.Mock()
            process.poll.return_value = 1
            process.returncode = 1
            manager = strata.StrataManager()
            manager._handles[18997] = {"process": process, "log_path": log, "started": 0}
            status = manager.status({"port": 18997, "install_dir": str(install), "model": str(model)})
            self.assertEqual(status["status"], "failed")
            self.assertIn("out of memory", status["error"])


class StrataProviderStoreTests(unittest.TestCase):
    def test_local_deploy_roundtrip_keeps_other_services(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ConfigStore(Path(directory) / "config.json")
            store.update_local_deploy({"basalt": {"port": 8123}})
            saved = store.update_local_deploy({"strata": {"port": 8222, "vision": "on", "kv": "q4_0"}})
            self.assertEqual(saved["strata"]["port"], 8222)
            self.assertEqual(saved["basalt"]["port"], 8123)
            again = ConfigStore(Path(directory) / "config.json").get_local_deploy()
            self.assertEqual(again, saved)
            self.assertNotIn("local_deploy", store.public())

    def test_bad_strata_config_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ConfigStore(Path(directory) / "config.json")
            for bad in ({"extra_args": "--access lan"}, {"install_dir": "relative"}, {"vision": "dynamic"}):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    store.update_local_deploy({"strata": bad})


class StrataVisionCapabilityTests(unittest.TestCase):
    """Strata 的模型列表用 architecture.input_modalities 报输入类型；检测模型要能据此标出「支持图片」。"""

    @staticmethod
    def _serve(payload):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                body = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def _list(self, payload):
        from naiba.llm.runtime import ModelRuntime

        server = self._serve(payload)
        try:
            profile = {"base_url": f"http://127.0.0.1:{server.server_port}/v1", "request_format": "llama_cpp"}
            return ModelRuntime.list_online_models(profile)
        finally:
            server.shutdown()
            server.server_close()

    def test_image_input_modality_marks_model_as_vision(self):
        models = self._list({"data": [
            {"id": "with-image", "architecture": {"input_modalities": ["text", "image"]}},
            {"id": "text-only", "architecture": {"input_modalities": ["text"]}},
            {"id": "unknown"},
        ]})
        by_id = {item["id"]: item for item in models}
        self.assertIs(by_id["with-image"].get("supports_images"), True)
        self.assertIs(by_id["text-only"].get("supports_images"), False)
        self.assertNotIn("supports_images", by_id["unknown"])


if __name__ == "__main__":
    unittest.main()
