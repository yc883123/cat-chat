# -*- coding: utf-8 -*-
"""守门：长思考熔断阈值（reasoning_stream_break_chars）可调参数。

覆盖：默认值与 llm.runtime 常量一致、0 保留 / 留空回落默认、越界拒绝、
注入 generation_options，以及设置页入口（HTML / JS 回填 / JS 保存）三处接线。
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from naiba import config as config_module  # noqa: E402
from naiba.llm import runtime as runtime_module  # noqa: E402

KEY = "reasoning_stream_break_chars"


class ReasoningBreakConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        from server import ConfigStore

        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "config.json"
        self.path.write_text(json.dumps({"providers": []}), encoding="utf-8")
        self.store = ConfigStore(self.path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_default_matches_runtime_constant(self) -> None:
        self.assertEqual(
            config_module.REASONING_STREAM_BREAK_CHARS_DEFAULT,
            runtime_module.REASONING_STREAM_BREAK_CHARS,
            "config 与 llm.runtime 的默认值必须一致（漂移会让默认值失效）",
        )
        self.assertEqual(self.store.data[KEY], 48000)
        self.assertEqual(self.store.public()[KEY], 48000)

    def test_zero_is_kept_and_blank_falls_back(self) -> None:
        self.store.update_settings({KEY: 0})
        self.assertEqual(self.store.data[KEY], 0)
        self.store.update_settings({KEY: ""})
        self.assertEqual(self.store.data[KEY], 48000)

    def test_valid_value_is_saved(self) -> None:
        self.store.update_settings({KEY: "12000"})
        self.assertEqual(self.store.data[KEY], 12000)

    def test_out_of_range_is_rejected(self) -> None:
        for bad in (-1, 999, 10000001, "abc", 1.5e9):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.store.update_settings({KEY: bad})
        self.assertEqual(self.store.data[KEY], 48000)

    def test_injected_into_generation_options(self) -> None:
        self.assertEqual(self.store.generation_options()[KEY], 48000)
        self.store.update_settings({KEY: 0})
        self.assertEqual(self.store.generation_options()[KEY], 0)
        self.store.update_settings({KEY: 20000})
        self.assertEqual(self.store.generation_options()[KEY], 20000)


class ReasoningBreakUiWiringTests(unittest.TestCase):
    def test_settings_entry_is_wired(self) -> None:
        html = (ROOT / "public" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "public" / "js" / "09-settings.js").read_text(encoding="utf-8")
        self.assertIn('id="reasoningStreamBreakChars"', html)
        self.assertIn('data-rt-default="48000"', html)
        self.assertIn("#reasoningStreamBreakChars", js)
        self.assertIn(f"settings.{KEY} ?? 48000", js)
        self.assertIn(f"{KEY}: streamBreakRaw", js)


if __name__ == "__main__":
    unittest.main()
