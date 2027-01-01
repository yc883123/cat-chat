# -*- coding: utf-8 -*-
"""用量汇总契约：逐次请求明细（requests_detail）生成与兼容。

保护对象：naiba/skills/agent.py `SkillAgent._summarize_usage`——
1. 每次请求 token/耗时进 records（带 request_ms）后，汇总携带逐次明细；
2. 旧数据 record 无 request_ms 时明细不报错（display 端显示 —）；
3. 明细与汇总口径独立：汇总仍为最后一次请求口径（命中率不被多轮稀释）。
"""

import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from naiba.skills.agent import SkillAgent  # noqa: E402


class UsageSummaryTests(unittest.TestCase):
    def test_requests_detail_includes_each_request(self):
        records = [
            {"input_tokens": 1000, "output_tokens": 50, "cached_tokens": 950, "request_ms": 2100},
            {"input_tokens": 2000, "output_tokens": 60, "cached_tokens": 1800, "request_ms": 3100},
            {"input_tokens": 3000, "output_tokens": 70, "cached_tokens": 2700, "request_ms": 4100},
        ]
        summary = SkillAgent._summarize_usage(records)
        detail = summary["requests_detail"]
        self.assertEqual(len(detail), 3)
        self.assertEqual(detail[0]["index"], 1)
        self.assertEqual(detail[0]["input_tokens"], 1000)
        self.assertEqual(detail[0]["request_ms"], 2100)
        self.assertEqual(detail[2]["request_ms"], 4100)
        # 汇总口径不变：最后一次请求（不求和）。
        self.assertEqual(summary["input_tokens"], 3000)
        self.assertEqual(summary["requests"], 3)

    def test_legacy_records_without_request_ms_tolerated(self):
        records = [{"input_tokens": 100, "output_tokens": 10, "cached_tokens": 50}]
        summary = SkillAgent._summarize_usage(records)
        self.assertEqual(summary["requests_detail"][0]["request_ms"], 0)
        self.assertEqual(summary["requests_detail"][0]["total_tokens"], 110)

    def test_missing_cache_is_not_an_observed_zero(self):
        for raw, known, rate in (({}, False, None), ({"cached_tokens": 0}, True, 0.0),
                                 ({"cached_tokens": 0, "cache_reported": False}, False, None),
                                 ({"cached_tokens": 50}, True, 50.0)):
            usage = SkillAgent._summarize_usage([{"input_tokens": 100, "output_tokens": 4,
                                                  "network_send_count": 2, **raw}])
            self.assertIs(usage["cache_reported"], known)
            self.assertEqual(usage["cache_hit_rate"], rate)
            self.assertIs(usage["requests_detail"][0]["cache_reported"], known)
            self.assertEqual(usage["requests_detail"][0]["network_send_count"], 2)
            self.assertEqual(usage["context_tokens"], 104)

    @unittest.skipUnless(shutil.which("node"), "需要 Node 验证用量展示")
    def test_real_usage_markup_distinguishes_unknown_zero_and_partial(self):
        script = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const media = fs.readFileSync('public/js/03-media.js','utf8');
const settings = fs.readFileSync('public/js/09-settings.js','utf8');
const code = media.slice(media.indexOf('export function formatDateTime('), media.indexOf('// 「新会话」分割线'))
  + settings.slice(settings.indexOf('function usageCacheStatus('), settings.indexOf('function usageRenderCache('));
const {usageMarkup, usageCacheStatus} = vm.runInNewContext(code.replace(/^export /gm,'') + '\n({usageMarkup, usageCacheStatus})');
const base = {input_tokens: 50, output_tokens: 2, cached_tokens: 0};
const unknown = {...base, cache_reported: false, cache_hit_rate: null, network_send_count: 2};
const html = usageMarkup({...unknown, requests_detail: [unknown]});
assert.equal((html.match(/未上报/g) || []).length, 2);
assert.doesNotMatch(html, /0\.0%|重算|NaN/);
assert.match(html, /含重试 1 次/);
assert.match(usageMarkup({...base, cache_reported: true}), /0\.0%/);
assert.match(usageMarkup({...base, cached_tokens: 5}), /10\.0%/);
assert.equal(usageCacheStatus({...base, cache_unreported: 1, usage_reported: 2}), '部分未上报');
assert.equal(usageCacheStatus({...base, cache_unreported: 1, usage_reported: 1}), '未上报');
assert.equal(usageCacheStatus({...base, cache_unreported: 0}), '');
"""
        proc = subprocess.run(["node", "-e", script], cwd=Path(__file__).resolve().parents[1],
                              capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_empty_records_no_detail(self):
        self.assertEqual(SkillAgent._summarize_usage([]), {})


if __name__ == "__main__":
    unittest.main()
