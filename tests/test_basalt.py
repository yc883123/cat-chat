# -*- coding: utf-8 -*-
"""Basalt 托管层与供应商配置测试：参数拼装、边界校验、状态探测、配置持久化。"""
from __future__ import annotations

import http.server
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from naiba import basalt
from naiba.config import ConfigStore


def _fake_install(root: Path) -> tuple[Path, Path]:
    install = root / "basalt"
    (install / "bin").mkdir(parents=True)
    (install / "bin" / "basalt.exe").write_bytes(b"")
    model = root / "m.basalt"
    model.write_bytes(b"x")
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


class BasaltConfigTests(unittest.TestCase):
    def test_defaults_and_argv(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, model = _fake_install(Path(tmp))
            cfg = basalt.normalize_config({"install_dir": str(install), "model": str(model), "vision": "dynamic"})
            self.assertEqual((cfg["port"], cfg["max_context"], cfg["kv"]), (8080, 32768, "int8"))
            self.assertFalse(cfg["stop_comfyui"])
            argv = basalt.build_argv(cfg)
            self.assertEqual(argv[1], "serve")
            self.assertEqual(argv[argv.index("--host") + 1], "127.0.0.1")
            self.assertEqual(argv[argv.index("--vision") + 1], "dynamic")
            self.assertEqual(argv[argv.index("--max-context") + 1], "32768")

    def test_vision_off_adds_no_flag_and_gpu_number_is_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, model = _fake_install(Path(tmp))
            base = {"install_dir": str(install), "model": str(model)}
            self.assertNotIn("--vision", basalt.build_argv({**base, "vision": "off"}))
            argv = basalt.build_argv({**base, "vision": "1"})
            self.assertEqual(argv[argv.index("--vision") + 1], "1")
            with self.assertRaises(ValueError):
                basalt.normalize_config({**base, "vision": "cpu"})

    def test_extra_args_cannot_change_security_boundary(self):
        for bad in ("--host 0.0.0.0", "--port=9", "--api-key x", "--model other", "--x & calc", "--allowed-host a"):
            with self.subTest(extra=bad), self.assertRaises(ValueError):
                basalt.normalize_config({"extra_args": bad})
        self.assertEqual(basalt._split_extra("--max-running 2"), ["--max-running", "2"])

    def test_bounds_and_relative_paths_rejected(self):
        for bad in ({"port": 80}, {"port": 70000}, {"max_context": 10}, {"kv": "zzz"},
                    {"install_dir": "relative/dir"}, {"model": "m.basalt"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                basalt.normalize_config(bad)

    def test_missing_files_give_readable_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, _model = _fake_install(Path(tmp))
            with self.assertRaises(basalt.BasaltError):
                basalt.build_argv({"install_dir": str(install), "model": str(Path(tmp) / "nope.basalt")})
            with self.assertRaises(basalt.BasaltError):
                basalt.build_argv({"install_dir": str(Path(tmp) / "missing"), "model": str(install)})


class BasaltStatusTests(unittest.TestCase):
    def test_stopped_when_nothing_listens(self):
        # 没有服务时是「未启动」，不是错误——这是修复「无连接」弹窗的前提。
        manager = basalt.BasaltManager()
        status = manager.status({"port": 18999})
        self.assertEqual(status["status"], "stopped")
        self.assertNotIn("error", status)

    def test_ready_when_external_service_answers_and_cannot_be_stopped(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ModelsHandler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            manager = basalt.BasaltManager()
            status = manager.status({"port": port})
            self.assertEqual(status["status"], "ready")
            self.assertTrue(status["external"])
            self.assertEqual(status["models"], ["demo-model"])
            with self.assertRaises(basalt.BasaltError):
                manager.stop({"port": port})  # 不是我们启动的，不允许终止
            with tempfile.TemporaryDirectory() as tmp:
                install, model = _fake_install(Path(tmp))
                with self.assertRaises(basalt.BasaltError):  # 端口已被占用，不重复启动
                    manager.start({"port": port, "install_dir": str(install), "model": str(model)},
                                  log_path=Path(tmp) / "log.txt")
        finally:
            server.shutdown()
            server.server_close()


class BasaltRestartTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        install, model = _fake_install(self.root)
        self.cfg = {"port": 18997, "install_dir": str(install), "model": str(model)}
        self.log = self.root / "basalt.log"
        self.owner = (43210, str(install / basalt.BASALT_EXE), "134123456789012345", self.cfg["port"])
        self.popen = self.enterContext(mock.patch("naiba.basalt.subprocess.Popen"))
        self.popen.return_value.pid = self.owner[0]
        self.popen.return_value.poll.return_value = self.popen.return_value.returncode = None
        self.probe = self.enterContext(mock.patch("naiba.basalt.probe"))
        self.windows = self.enterContext(mock.patch("naiba.basalt.windows", autospec=True))
        self.windows.identity.return_value = self.owner[1:3]
        self.windows.stop_owner.return_value = False
        # 只模拟托管层看到的 Windows，不能绕过 stop_owner 按裸 PID 终止进程。
        system = self.enterContext(mock.patch("naiba.basalt.os", wraps=basalt.os))
        system.name = "nt"
        system.kill.side_effect = AssertionError("不允许直接 kill")
        self.enterContext(mock.patch("naiba.basalt.subprocess.run", side_effect=AssertionError("不允许直接 taskkill")))

    def _start(self):
        state = Path(self.enterContext(tempfile.TemporaryDirectory(dir=self.root)))
        self.windows.check_owner.return_value = "match"
        self.probe.return_value = {"kind": "unreachable"}
        first = basalt.BasaltManager(state_dir=state)
        self.assertTrue(first.start(self.cfg, log_path=self.log)["accepted"])
        self.probe.return_value = {"kind": "ok", "models": ["demo-model"]}
        return state

    def _assert_external(self, manager, cfg):
        status = manager.status(cfg)
        self.assertEqual(status["status"], "ready")
        self.assertFalse(status["managed"])
        self.assertTrue(status["external"])
        with self.assertRaises(basalt.BasaltError):
            manager.stop(cfg)
        self.windows.stop_owner.assert_not_called()

    def test_restart_recovers_only_the_recorded_port_and_stops_once(self):
        state = self._start()
        self.windows.identity.assert_called_with(self.owner[0])
        marker, = state.rglob("*.json")
        json.loads(marker.read_text(encoding="utf-8"))
        manager = basalt.BasaltManager(state_dir=state)
        self._assert_external(manager, {**self.cfg, "port": self.cfg["port"] + 1})
        status = manager.status(self.cfg)
        self.assertEqual(status["status"], "ready")
        self.assertTrue(status["managed"])
        self.assertFalse(status["external"])
        self.windows.check_owner.assert_any_call(*self.owner)
        self.assertFalse(manager.start(self.cfg, log_path=self.log)["accepted"])
        self.popen.assert_called_once()

        def stop(*_):
            self.windows.check_owner.return_value = "gone"
            self.probe.return_value = {"kind": "unreachable"}
            return True

        self.windows.stop_owner.side_effect = stop
        self.assertTrue(manager.stop(self.cfg)["accepted"])
        self.assertEqual(manager.status(self.cfg)["status"], "stopped")
        self.assertFalse(manager.stop(self.cfg)["accepted"])
        self.windows.stop_owner.assert_called_once_with(*self.owner)

    def test_same_port_with_stale_or_unverified_owner_is_read_only(self):
        for verdict in ("gone", "foreign", "unknown"):
            with self.subTest(verdict=verdict):
                state = self._start()
                self.windows.check_owner.return_value = verdict
                self._assert_external(basalt.BasaltManager(state_dir=state), self.cfg)

    def test_missing_or_mismatched_launch_identity_cannot_grant_ownership(self):
        other, _ = _fake_install(self.root / "other")
        for identity in (None, (str(other / basalt.BASALT_EXE), self.owner[2])):
            with self.subTest(identity=identity):
                self.windows.identity.return_value = identity
                state = self._start()
                self.assertFalse(list(state.rglob("*.json")))
                self._assert_external(basalt.BasaltManager(state_dir=state), self.cfg)

    def test_unreachable_with_unknown_owner_is_not_stopped(self):
        state = self._start()
        self.windows.check_owner.return_value = "unknown"
        self.probe.return_value = {"kind": "unreachable"}
        manager = basalt.BasaltManager(state_dir=state)
        self.assertNotEqual(manager.status(self.cfg)["status"], "stopped")
        with self.assertRaises(basalt.BasaltError):
            manager.stop(self.cfg)
        self.windows.stop_owner.assert_not_called()

    def test_stop_rechecks_if_another_process_took_over_after_ready(self):
        manager = basalt.BasaltManager(state_dir=self._start())
        self.assertTrue(manager.status(self.cfg)["managed"])
        self.windows.check_owner.return_value = "foreign"
        with self.assertRaises(basalt.BasaltError):
            manager.stop(self.cfg)
        self.windows.stop_owner.assert_not_called()

    def test_final_verification_refusal_never_reports_a_successful_stop(self):
        for verdict, status in (("loading", "starting"), ("match", "ready")):
            with self.subTest(verdict=verdict):
                state = self._start()
                self.windows.check_owner.return_value = verdict
                if verdict == "loading":
                    self.probe.return_value = {"kind": "unreachable"}
                manager = basalt.BasaltManager(state_dir=state)
                self.assertEqual(manager.status(self.cfg)["status"], status)
                self.assertFalse(manager.start(self.cfg, log_path=self.log)["accepted"])
                # 检测通过后，stop_owner 持句柄复核时发现进程已经切换。
                with self.assertRaises(basalt.BasaltError):
                    manager.stop(self.cfg)
                self.windows.stop_owner.assert_called_once_with(*self.owner)
                self.windows.stop_owner.reset_mock()

    def test_different_install_cannot_claim_the_same_port(self):
        manager = basalt.BasaltManager(state_dir=self._start())
        other, _ = _fake_install(self.root / "other")
        self._assert_external(manager, {**self.cfg, "install_dir": str(other)})

    def test_corrupt_marker_does_not_authorize_stop(self):
        state = self._start()
        marker, = state.rglob("*.json")
        marker.write_text("{", encoding="utf-8")
        self._assert_external(basalt.BasaltManager(state_dir=state), self.cfg)


class BasaltProviderStoreTests(unittest.TestCase):
    def _store(self, directory):
        return ConfigStore(Path(directory) / "config.json")

    def _save(self, store, **extra):
        return store.upsert_model_profile({
            "id": "ba", "kind": "local", "name": "Basalt", "base_url": "http://127.0.0.1:1/v1",
            "model": "m", "request_format": "llama_cpp", "local_backend": "llama_cpp", **extra})

    def test_roundtrip_and_base_url_follows_port(self):
        with tempfile.TemporaryDirectory() as directory:
            store = self._store(directory)
            saved = self._save(store, service_manager="basalt", basalt_config={"port": 8123, "vision": "dynamic"})
            self.assertEqual(saved["service_manager"], "basalt")
            self.assertEqual(saved["basalt_config"]["port"], 8123)
            self.assertEqual(saved["base_url"], "http://127.0.0.1:8123/v1")

    def test_editing_without_manager_fields_keeps_the_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            store = self._store(directory)
            self._save(store, service_manager="basalt", basalt_config={"port": 8123})
            again = self._save(store)  # 旧前端不带管理字段
            self.assertEqual(again["service_manager"], "basalt")
            self.assertEqual(again["basalt_config"]["port"], 8123)

    def test_explicit_empty_manager_unbinds_basalt_and_clears_config(self):
        with tempfile.TemporaryDirectory() as directory:
            store = self._store(directory)
            self._save(store, service_manager="basalt", basalt_config={"port": 8123})
            again = self._save(store, service_manager="")
            self.assertNotIn("service_manager", again)
            self.assertNotIn("basalt_config", again)
            self.assertNotIn("basalt_config", store.model_profiles("local")[0])

    def test_first_save_does_not_need_a_running_service_for_the_model_name(self):
        with tempfile.TemporaryDirectory() as directory:
            store = self._store(directory)
            model = str(Path(directory) / "Qwen-test.basalt")
            saved = self._save(store, service_manager="basalt", model="", basalt_config={"model": model})
            self.assertEqual(saved["model"], "Qwen-test.basalt")  # 用模型文件名占位，启动后可再检查
            nameless = self._save(store, id="ba2", service_manager="basalt", model="", basalt_config={})
            self.assertEqual(nameless["model"], "basalt")
            kept = self._save(store, id="ba3", service_manager="basalt", model="mine", basalt_config={"model": model})
            self.assertEqual(kept["model"], "mine")  # 用户自己填的不被覆盖
            with self.assertRaises(ValueError):  # 不是 Basalt 的空模型名照旧拒绝
                self._save(store, id="plain", model="")

    def test_kvmem_still_works_and_basalt_rejects_online(self):
        with tempfile.TemporaryDirectory() as directory:
            store = self._store(directory)
            kv = self._save(store, id="kv", service_manager="kvmem", service_manager_url="http://127.0.0.1:18199")
            self.assertEqual(kv["service_manager"], "kvmem")
            self.assertNotIn("basalt_config", kv)
            with self.assertRaises(ValueError):
                store.upsert_model_profile({"id": "on", "kind": "online", "name": "x", "base_url": "https://a.b/v1",
                                            "model": "m", "request_format": "openai_chat", "service_manager": "basalt"})


if __name__ == "__main__":
    unittest.main()
