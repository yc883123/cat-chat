"""「设置 → 本地模型」页的后端：部署配置存取、旧配置迁移、页面配置直接启停、按推理地址判断占用。"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from naiba.app import NaibaChatApp
from naiba.config import ConfigStore
from naiba.llm.provider_presets import PROVIDER_PRESETS


def _store(directory):
    return ConfigStore(Path(directory) / "config.json")


def _legacy(store, **extra):
    base = {"kind": "local", "name": "旧", "model": "m", "request_format": "llama_cpp", "local_backend": "llama_cpp"}
    return store.upsert_model_profile({**base, **extra})


class LocalDeployStoreTests(unittest.TestCase):
    def test_empty_by_default_and_not_exposed_in_public_config(self):
        with tempfile.TemporaryDirectory() as directory:
            store = _store(directory)
            self.assertEqual(store.get_local_deploy(), {})
            store.update_local_deploy({"basalt": {"port": 8123}})
            self.assertNotIn("local_deploy", store.public())

    def test_roundtrip_normalizes_both_services(self):
        with tempfile.TemporaryDirectory() as directory:
            store = _store(directory)
            saved = store.update_local_deploy({
                "basalt": {"port": 8123, "vision": "dynamic"},
                "kvmem": {"install_dir": str(Path(directory)), "base_url": "http://127.0.0.1:18200/v1/",
                          "launch_config": {"schema_version": 1, "parameters": {"Model": "m.gguf", "ApiKey": "secret"}}},
            })
            self.assertEqual(saved["basalt"]["port"], 8123)
            self.assertEqual(saved["kvmem"]["manager_url"], "http://127.0.0.1:18199")  # 缺省值
            self.assertEqual(saved["kvmem"]["base_url"], "http://127.0.0.1:18200/v1")
            self.assertNotIn("ApiKey", saved["kvmem"]["launch_config"]["parameters"])  # 密钥不落盘
            self.assertEqual(_store(directory).get_local_deploy(), saved)  # 重新读盘一致

    def test_only_the_given_part_is_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            store = _store(directory)
            store.update_local_deploy({"basalt": {"port": 8123}})
            store.update_local_deploy({"kvmem": {}})
            both = store.get_local_deploy()
            self.assertEqual(both["basalt"]["port"], 8123)
            self.assertIn("kvmem", both)

    def test_bad_input_is_rejected_like_saving_a_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            store = _store(directory)
            for bad in ({"basalt": {"extra_args": "--host 0.0.0.0"}}, {"basalt": {"install_dir": "relative"}},
                        {"kvmem": {"install_dir": "relative"}}, {"kvmem": {"base_url": "ftp://x"}},
                        {"kvmem": {"launch_config": {"schema_version": 2, "parameters": {}}}}):
                with self.assertRaises(ValueError):
                    store.update_local_deploy(bad)
            with self.assertRaises(ValueError):
                store.update_local_deploy([])


class LocalDeployMigrationTests(unittest.TestCase):
    def test_existing_managed_providers_are_copied_not_moved(self):
        with tempfile.TemporaryDirectory() as directory:
            store = _store(directory)
            _legacy(store, id="kv", base_url="http://127.0.0.1:18200/v1", service_manager="kvmem",
                    service_manager_url="http://127.0.0.1:18199", kvmem_install_dir=directory,
                    kvmem_launch_config={"schema_version": 1, "parameters": {"Model": "x.gguf"}})
            _legacy(store, id="ba", base_url="http://127.0.0.1:8080/v1", service_manager="basalt",
                    basalt_config={"port": 8123, "vision": "dynamic"})
            deploy = store.get_local_deploy()
            self.assertEqual(deploy["kvmem"]["install_dir"], str(Path(directory)))
            self.assertEqual(deploy["kvmem"]["launch_config"]["parameters"]["Model"], "x.gguf")
            self.assertEqual(deploy["basalt"]["port"], 8123)
            # 供应商本身原样保留
            kinds = {item["id"]: item.get("service_manager") for item in store.model_profiles("local")}
            self.assertEqual(kinds, {"kv": "kvmem", "ba": "basalt"})
            # 迁移结果已落盘，之后不再随旧供应商变化
            _legacy(store, id="kv", base_url="http://127.0.0.1:18200/v1", service_manager="kvmem",
                    service_manager_url="http://127.0.0.1:18199", kvmem_install_dir=directory,
                    kvmem_launch_config={"schema_version": 1, "parameters": {"Model": "changed.gguf"}})
            self.assertEqual(store.get_local_deploy()["kvmem"]["launch_config"]["parameters"]["Model"], "x.gguf")

    def test_user_saved_value_wins_over_legacy(self):
        with tempfile.TemporaryDirectory() as directory:
            store = _store(directory)
            store.update_local_deploy({"basalt": {"port": 8200}})
            _legacy(store, id="ba", base_url="http://127.0.0.1:8080/v1", service_manager="basalt", basalt_config={"port": 8123})
            self.assertEqual(store.get_local_deploy()["basalt"]["port"], 8200)

    def test_plain_local_providers_do_not_migrate(self):
        with tempfile.TemporaryDirectory() as directory:
            store = _store(directory)
            _legacy(store, id="plain", base_url="http://127.0.0.1:8080/v1")
            self.assertEqual(store.get_local_deploy(), {})


class PageConfigDrivesTheServiceTests(unittest.TestCase):
    """页面里填的配置（不必先保存）就是启停用的配置。"""

    def _app(self, store):
        return SimpleNamespace(config=store)

    def test_kvmem_page_config_becomes_an_in_memory_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            app = self._app(_store(directory))
            profile, manager = NaibaChatApp._kvmem_provider(app, "", {"kvmem_deploy": {
                "install_dir": directory, "launch_config": {"schema_version": 1, "parameters": {"Model": "m.gguf"}}}})
            self.assertEqual(manager, "http://127.0.0.1:18199")
            self.assertEqual(profile["service_manager_url"], manager)
            self.assertEqual(profile["base_url"], "http://127.0.0.1:18200/v1")
            self.assertEqual(profile["kvmem_install_dir"], str(Path(directory)))
            self.assertEqual(profile["kvmem_launch_config"]["parameters"]["Model"], "m.gguf")
            self.assertEqual(profile["api_key"], "")

    def test_bad_page_config_is_rejected_and_nothing_defaults_to_a_saved_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            app = self._app(_store(directory))
            with self.assertRaises(ValueError):
                NaibaChatApp._kvmem_provider(app, "", {"kvmem_deploy": {"install_dir": "relative"}})
            with self.assertRaises(ValueError):
                NaibaChatApp._kvmem_provider(app, "", {})

    def test_in_use_is_decided_by_inference_address_not_provider_id(self):
        profiles = [{"model_key": "local:a", "base_url": "http://127.0.0.1:8080/v1/"},
                    {"model_key": "local:b", "base_url": "http://127.0.0.1:9999/v1"}]
        conversations = {"c1": {"model_key": "local:a"}, "c2": {"model_key": "local:b"}}
        tasks = [{"id": "t1", "conversation_id": "c1"}, {"id": "t2", "conversation_id": "c2"}, {"id": "t3", "conversation_id": ""}]
        app = SimpleNamespace(
            config=SimpleNamespace(model_profiles=lambda kind=None: profiles),
            storage=SimpleNamespace(list_background_tasks=lambda **kw: tasks,
                                    get_conversation=lambda cid, **kw: conversations.get(cid)))
        self.assertEqual(NaibaChatApp._local_service_active_usage(app, "http://127.0.0.1:8080/v1"), ["t1"])
        self.assertEqual(NaibaChatApp._local_service_active_usage(app, "http://127.0.0.1:7/v1"), [])
        self.assertEqual(NaibaChatApp._local_service_active_usage(app, ""), [])
        for address in ("http://localhost:8080/v1", "http://[::1]:8080/v1/", "http://127.0.0.1:8080"):
            self.assertEqual(NaibaChatApp._local_service_active_usage(app, address, loopback=True), ["t1"])
        self.assertEqual(NaibaChatApp._local_service_active_usage(app, "http://localhost:8081/v1", loopback=True), [])
        self.assertEqual(NaibaChatApp._local_service_active_usage(app, "http://localhost.invalid:8080/v1", loopback=True), [])


class LocalPresetsAreOrdinaryTests(unittest.TestCase):
    def test_kvmem_basalt_and_strata_presets_behave_like_llama_cpp(self):
        presets = {item["id"]: item for item in PROVIDER_PRESETS}
        for name in ("kvmem", "basalt", "strata"):
            self.assertEqual(presets[name]["kind"], "local")
            self.assertNotIn("service_manager", presets[name])
            self.assertNotIn("service_manager_url", presets[name])
            self.assertIn("设置 → 本地模型", presets[name]["hint"])
        for name in ("kvmem", "basalt", "strata"):  # 字段集合与 llama.cpp 一致：没有任何额外的托管字段
            self.assertEqual(set(presets[name]), set(presets["llama_cpp"]))


if __name__ == "__main__":
    unittest.main()
