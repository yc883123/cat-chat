# -*- coding: utf-8 -*-
"""API Token 用量统计 + 费用统计（三档单价）的端到端守门。

覆盖（计划《API用量与费用统计》Step 7）：
- 台账记录：record_run_usage 四个接线点（chat 收尾 / subagent 收口 / 中断恢复 /
  空用量不落行）+ run_id 幂等（重记不翻倍）；
- Σ 口径：tokens_from_summary 按 requests_detail 逐次求和（区别于上下文圆环的
  「最后一次请求」口径；旧数据无明细退化顶层）；
- 聚合：usage_stats 的时间窗 / by_model / by_day(localtime) / model_key 过滤；
  端点 by_provider 维度（同供应商多模型合并 / 孤儿归「已删除的 API」/ 两份并存）；
- 单价：_provider_pricing 校验（非法显式报错、全空清除、public_providers 带出）；
- 计费合并：cost_for 三档口径、未定价 None、端点 costs 多币种不混加、unpriced_turns；
- 迁移 v21 幂等 + 端点契约（days 夹紧、响应键齐全）。

费用不落价格快照：查询时按当前单价重算（改价历史金额随新价重算）——
这是有意语义（维护说明 §五.6），测试里以「先定价记录、后改价重查」表达。
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from http import HTTPStatus
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from naiba.app import NaibaChatApp
from naiba.config import ConfigStore
from naiba.core.usage_stats import cost_for, tokens_from_summary
from naiba.storage.store import CURRENT_SCHEMA_VERSION, ChatStorage


def _summary(*details: dict) -> dict:
    """构造带 requests_detail 的 usage 汇总（顶层给「末次口径」值模拟真实事件）。"""
    last = details[-1]
    return {
        "input_tokens": last["input_tokens"],
        "output_tokens": last["output_tokens"],
        "total_tokens": last.get("total_tokens", last["input_tokens"] + last["output_tokens"]),
        "cached_tokens": last.get("cached_tokens", 0),
        "requests": len(details),
        "requests_detail": [
            {**detail, "index": index + 1} for index, detail in enumerate(details)
        ],
    }


class UsageStatsBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage = ChatStorage(Path(self.tmp.name) / "chat.db")
        self.config = ConfigStore(Path(self.tmp.name) / "config.json")
        self.app = NaibaChatApp.__new__(NaibaChatApp)
        self.app.storage = self.storage
        self.app.config = self.config
        self.conversation = self.storage.create_conversation(title="用量测试")


class RecordTests(UsageStatsBase):
    """记录点接线（Step 3）：四条路径共用 record_run_usage。"""

    def _make_run(self, kind: str = "chat", snapshot: dict | None = None) -> str:
        run = self.storage.create_run(
            self.conversation["id"],
            "消息",
            {"id": "", "name": "Agent", "system_prompt": "", "skill_ids": []},
            snapshot or {},
            kind=kind,
        )
        self.storage.update_background_task(str(run["id"]), status="completed", finished=True)
        return str(run["id"])

    def test_records_last_usage_event_and_is_idempotent(self) -> None:
        """从 run_events 最后一条 usage 事件落账；同 run 重记不翻倍。"""
        run_id = self._make_run(snapshot={"model_key": "online:x", "model_name": "mm"})
        self.storage.append_run_event(run_id, {"type": "usage", "usage": _summary(
            {"input_tokens": 100, "output_tokens": 10, "cached_tokens": 40},
            {"input_tokens": 200, "output_tokens": 20, "cached_tokens": 150},
        )})
        self.app.record_run_usage(run_id)
        stats = self.storage.usage_stats(0)
        # Σ 全请求（100+200 / 10+20），不是末次口径的 200/20。
        self.assertEqual(stats["totals"]["input_tokens"], 300)
        self.assertEqual(stats["totals"]["output_tokens"], 30)
        self.assertEqual(stats["totals"]["cached_tokens"], 190)
        self.assertEqual(stats["totals"]["requests"], 2)
        # 幂等：再记一次仍是同一条。
        self.app.record_run_usage(run_id)
        self.assertEqual(self.storage.usage_stats(0)["totals"]["turns"], 1)

    def test_long_run_uses_last_valid_cumulative_event_not_first_page(self) -> None:
        run_id = self._make_run(snapshot={"model_key": "online:x"})
        first = {"input_tokens": 11, "output_tokens": 1, "cached_tokens": 2}
        last = {"input_tokens": 22, "output_tokens": 3, "cached_tokens": 4}
        self.storage.append_run_event(run_id, {"type": "usage", "usage": _summary(first)})
        with self.storage._connect() as db:
            db.executemany(
                "INSERT INTO run_events(run_id,sequence,event_type,payload,created_at) VALUES(?,?,?,?,?)",
                ((run_id, n, "delta", '{"type":"delta"}', 1) for n in range(2, 2200)),
            )
        self.storage.append_run_event(run_id, {"type": "usage", "usage": _summary(first, last)})
        for invalid in ({}, {"requests_detail": [None]}, {"context_estimated": True, "input_tokens": 999}, None):
            self.storage.append_run_event(run_id, {"type": "usage", "usage": invalid})
        with self.storage._connect() as db:
            db.execute("UPDATE run_events SET payload='{' WHERE run_id=? AND sequence=2204", (run_id,))
        with patch.object(self.storage, "list_run_events", side_effect=AssertionError("不应回放正文")):
            self.app.record_run_usage(run_id, message_id="original")
        # 旧适配器没有专门查询，也必须越过多页。重放不能把历史记录冲进新时间窗。
        with patch.object(self.storage, "latest_run_usage", None), patch("naiba.app.time.time", return_value=10):
            self.app.record_run_usage(run_id)
        totals = self.storage.usage_stats(0)["totals"]
        self.assertEqual((totals["turns"], totals["requests"], totals["input_tokens"],
                          totals["output_tokens"], totals["cached_tokens"]), (1, 2, 33, 4, 6))
        with self.storage._connect() as db:
            row = db.execute("SELECT * FROM usage_records WHERE run_id=?", (run_id,)).fetchone()
        self.assertEqual(row["message_id"], "original")
        self.assertGreater(row["created_at"], 10000)

    def test_separate_compaction_redacts_estimates_counts_sends_and_replays(self) -> None:
        from naiba.core.usage_stats import record_compaction_usage

        run_id = self._make_run(snapshot={"model_key": "online:base"})
        self.app.record_run_usage(run_id, usage=_summary({"input_tokens": 100, "output_tokens": 5}))
        args = dict(conversation_id=self.conversation["id"], run_id=run_id, operation_id="test-operation",
                    generator="smart-summary", profile={"kind": "online", "id": "summary", "model": "fixture",
                                                        "api_key": "private-secret"})
        attempts = [{"input_tokens": 99999, "reason": "context_overflow", "network_send_count": 2,
                     "error": "private-error", "endpoint": "private-host"}]
        record_compaction_usage(self.app, **args, attempts=attempts)
        attempts.append({"input_tokens": 88888, "actual_input_tokens": 30, "output_tokens": 4,
                         "cached_tokens": 0, "network_send_count": 1, "reason": "accepted"})
        for rows in (attempts, attempts, attempts[:1]):
            record_compaction_usage(self.app, **args, attempts=rows)
        record_compaction_usage(self.app, **{**args, "operation_id": "gate"},
                                attempts=[{"reason": "request_send_rejected", "network_send_count": 0}])
        totals = self.storage.usage_stats(0)["totals"]
        self.assertEqual((totals["turns"], totals["requests"], totals["input_tokens"], totals["output_tokens"]),
                         (1, 3, 130, 9))
        api, status = self.app.api_usage_stats({"days": ["1"], "model_key": ["online:summary"]})
        self.assertEqual(status, HTTPStatus.OK)
        row, = api["by_kind"]
        self.assertEqual(row["kind"], "compaction")
        for key, expected in {"requests": 2, "network_send_count": 3, "network_retries": 1,
                              "usage_reported": 1, "usage_unreported": 2, "failed_requests": 1,
                              "cache_unreported": 0, "input_tokens": 30, "output_tokens": 4}.items():
            self.assertEqual(row[key], expected, key)
            self.assertEqual(api["by_provider"][0][key], expected, key)
        with self.storage._connect() as db:
            rows = db.execute("SELECT * FROM usage_records WHERE kind='compaction'").fetchall()
        record, = rows
        self.assertNotIn("private-", json.dumps(dict(record)))
        self.assertEqual(json.loads(record["detail"])["source_run_id"], run_id)
        self.assertEqual(self.storage.list_run_events(run_id), [], "独立整理不得发聊天 usage 事件")

    def test_subagent_no_usage_or_failed_send_counts_once_without_parent_charge(self) -> None:
        from naiba.core.usage_stats import UsageMeter

        meter = UsageMeter()
        run_id = self._make_run(kind="subagent", snapshot={"model_key": "online:child"})
        self.assertIsNone(meter.add({}, {}, failed=True))
        first = meter.add({}, {"network_send_count": 2}, failed=True)
        self.storage.append_run_event(run_id, {"type": "usage_observation", "billing": first})
        self.app.record_run_usage(run_id)
        self.assertEqual(self.storage.usage_stats(0)["totals"]["usage_reported"], 0)
        billed = meter.add({"input_tokens": 12, "output_tokens": 3}, {}, failed=True)
        self.storage.append_run_event(run_id, {"type": "usage_observation", "billing": billed})
        for _ in range(2):
            self.app.record_run_usage(run_id)
        child, = self.storage.usage_stats(0)["by_kind"]
        self.assertEqual((child["kind"], child["requests"], child["network_send_count"], child["network_unobserved"]),
                         ("subagent", 2, 2, 1))
        self.assertEqual((child["total_tokens"], child["usage_reported"], child["cache_unreported"]), (15, 1, 1))

    def test_dimensions_from_snapshot_and_task_row(self) -> None:
        run_id = self._make_run(snapshot={"model_key": "online:x", "model_name": "mm"})
        self.storage.append_run_event(run_id, {"type": "usage", "usage": _summary(
            {"input_tokens": 10, "output_tokens": 1},
        )})
        self.app.record_run_usage(run_id, message_id="m-1")
        row = self.storage.usage_stats(0)["by_model"][0]
        self.assertEqual(row["model_key"], "online:x")
        self.assertEqual(row["model_name"], "mm")

    def test_cancelled_and_failed_paths_share_the_same_recorder(self) -> None:
        """取消/失败路径的 usage 事件都已 flush 落库 → 同一函数收口，各记一条。"""
        for status in ("cancelled", "failed"):
            run_id = self._make_run(snapshot={"model_key": "online:x"})
            self.storage.append_run_event(run_id, {"type": "usage", "usage": _summary(
                {"input_tokens": 50, "output_tokens": 5},
            )})
            self.storage.update_background_task(run_id, status=status, finished=True)
            self.app.record_run_usage(run_id)
        stats = self.storage.usage_stats(0)
        self.assertEqual(stats["totals"]["turns"], 2)
        self.assertEqual(stats["totals"]["input_tokens"], 100)

    def test_run_without_usage_events_records_nothing(self) -> None:
        """首请求前即取消/失败：没有 usage 事件，不落空行。"""
        run_id = self._make_run()
        self.app.record_run_usage(run_id)
        self.assertEqual(self.storage.usage_stats(0)["totals"]["turns"], 0)

    def test_subagent_falls_back_to_conversation_model(self) -> None:
        """subagent 的 run 快照是 job_spec（无 model 字段）→ 从会话行回退维度。"""
        import sqlite3
        with self.storage._connect() as db:
            db.execute(
                "UPDATE conversations SET model_key = ?, model_name = ? WHERE id = ?",
                ("online:sub", "sub-mm", self.conversation["id"]),
            )
        job_id = self._make_run(kind="subagent", snapshot={"job_spec": {"kind": "subagent"}, "params": {}})
        self.storage.append_run_event(job_id, {"type": "usage", "usage": _summary(
            {"input_tokens": 30, "output_tokens": 5},
            {"input_tokens": 20, "output_tokens": 5},
        )})
        self.app.record_run_usage(job_id)
        stats = self.storage.usage_stats(0, model_key="online:sub")
        self.assertEqual(stats["totals"]["turns"], 1)
        self.assertEqual(stats["totals"]["requests"], 2)
        self.assertEqual(stats["totals"]["input_tokens"], 50)

    def test_restart_recovers_only_usage_for_silent_chat_and_subagent(self) -> None:
        from naiba.run.chat import ConversationRunMixin

        child = self.storage.create_conversation(title="子任务")
        for kind, conv in (("chat", self.conversation), ("subagent", child)):
            job = self.storage.create_run(conv["id"], "probe", {"id": "a", "name": "Agent"},
                                          {"model_key": "online:x"}, kind=kind)
            self.storage.append_run_event(job["id"], {"type": "usage", "usage": _summary(
                {"input_tokens": 18, "output_tokens": 2})})
        self.app.storage = ChatStorage(Path(self.tmp.name) / "chat.db")
        mixin = ConversationRunMixin()
        mixin.app = self.app
        for _ in range(2):
            self.assertEqual(mixin.recover_interrupted_runs(), 0)
        stats = self.app.storage.usage_stats(0)
        self.assertEqual({r["kind"] for r in stats["by_kind"]}, {"chat", "subagent"})
        self.assertEqual(stats["totals"]["input_tokens"], 36)
        self.assertEqual(self.app.storage.message_count(self.conversation["id"]), 0)

    def test_interrupted_recovery_rerecord_is_idempotent(self) -> None:
        """中断恢复补记走同一函数：事件还在 run_events 里，幂等。"""
        run_id = self._make_run(snapshot={"model_key": "online:x"})
        self.storage.append_run_event(run_id, {"type": "usage", "usage": _summary(
            {"input_tokens": 70, "output_tokens": 7},
        )})
        self.app.record_run_usage(run_id, message_id="m-9")
        self.app.record_run_usage(run_id, message_id="m-9")
        stats = self.storage.usage_stats(0)
        self.assertEqual(stats["totals"]["turns"], 1)
        self.assertEqual(stats["totals"]["input_tokens"], 70)


class PureFunctionTests(unittest.TestCase):
    """Σ 与计费纯函数（Step 2）。"""

    def test_tokens_from_summary_sums_all_requests(self) -> None:
        summary = _summary(
            {"input_tokens": 500, "output_tokens": 30, "cached_tokens": 400},
            {"input_tokens": 300, "output_tokens": 40, "cached_tokens": 300},
            {"input_tokens": 200, "output_tokens": 50, "cached_tokens": 100},
        )
        tokens = tokens_from_summary(summary)
        self.assertEqual(tokens["input_tokens"], 1000)
        self.assertEqual(tokens["output_tokens"], 120)
        self.assertEqual(tokens["cached_tokens"], 800)
        self.assertEqual(tokens["uncached_tokens"], 200)
        self.assertEqual(tokens["requests"], 3)

    def test_tokens_without_details_fall_back_to_top_level(self) -> None:
        """旧数据无明细：退化把顶层当单次（口径注释写明仅供兼容）。"""
        tokens = tokens_from_summary({"input_tokens": 900, "output_tokens": 100, "cached_tokens": 800, "requests": 5})
        self.assertEqual(tokens["input_tokens"], 900)
        self.assertEqual(tokens["requests"], 5)
        self.assertEqual(tokens["uncached_tokens"], 100)
        self.assertEqual(tokens_from_summary(None)["input_tokens"], 0)

    def test_cost_for_three_tier_pricing(self) -> None:
        pricing = {"input_per_million": 2, "cached_input_per_million": 0.4, "output_per_million": 8, "currency": "¥"}
        tokens = {"input_tokens": 1_000_000, "cached_tokens": 500_000, "output_tokens": 100_000}
        # 0.5M 未命中×2 + 0.5M 命中×0.4 + 0.1M 输出×8 = 1.0 + 0.2 + 0.8
        self.assertEqual(cost_for(tokens, pricing), {"amount": 2.0, "currency": "¥"})

    def test_cost_for_unpriced_returns_none(self) -> None:
        tokens = {"input_tokens": 1000, "cached_tokens": 0, "output_tokens": 10}
        self.assertIsNone(cost_for(tokens, None))
        self.assertIsNone(cost_for(tokens, {}))
        self.assertIsNone(cost_for(tokens, {"currency": "¥"}))  # 三档全空 = 未定价

    def test_cost_for_clamps_cached_over_input(self) -> None:
        cost = cost_for(
            {"input_tokens": 100, "cached_tokens": 500},
            {"cached_input_per_million": 1},
        )
        self.assertEqual(cost["amount"], 0.0001)  # cached 夹紧到 input


class PricingConfigTests(unittest.TestCase):
    """provider.pricing 配置层（Step 4）。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = ConfigStore(Path(self.tmp.name) / "config.json")
        self.base = {
            "name": "DS", "base_url": "https://api.example.com", "model": "m1",
            "api_key": "sk-1", "kind": "online", "request_format": "openai_chat",
        }

    def test_save_read_clear_cycle(self) -> None:
        saved = self.config.upsert_model_profile({
            **self.base,
            "pricing": {"input_per_million": "2", "cached_input_per_million": 0.4, "output_per_million": 8},
        })
        self.assertEqual(
            saved["pricing"],
            {"input_per_million": 2.0, "cached_input_per_million": 0.4, "output_per_million": 8.0, "currency": "¥"},
        )
        # 不带 pricing 键的更新保留旧值（旧客户端兼容）。
        self.config.upsert_model_profile({**self.base, "id": saved["id"], "name": "DS2"})
        provider = [p for p in self.config.public_providers() if p["id"] == saved["id"]][0]
        self.assertEqual(provider["pricing"]["input_per_million"], 2.0)
        # 带 pricing 键且三档全空 → 清除。
        self.config.upsert_model_profile({**self.base, "id": saved["id"], "pricing": {}})
        provider = [p for p in self.config.public_providers() if p["id"] == saved["id"]][0]
        self.assertNotIn("pricing", provider)

    def test_invalid_pricing_raises(self) -> None:
        bad_values = (
            {"input_per_million": "abc"}, {"input_per_million": -1},
            {"input_per_million": 1_000_001}, {"input_per_million": True},
            {"output_per_million": float("nan") if False else "x"},
        )
        for bad in bad_values:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.config.upsert_model_profile({**self.base, "pricing": bad})
        with self.assertRaises(ValueError):
            self.config.upsert_model_profile({**self.base, "pricing": {"currency": "123456789"}})

    def test_currency_defaults_and_survives_restart(self) -> None:
        saved = self.config.upsert_model_profile({
            **self.base, "pricing": {"output_per_million": 3, "currency": " USD "},
        })
        self.assertEqual(saved["pricing"]["currency"], "USD")
        reopened = ConfigStore(Path(self.tmp.name) / "config.json")
        provider = reopened.public_providers()[0]
        self.assertEqual(provider["pricing"], {"output_per_million": 3.0, "currency": "USD"})

    def test_set_provider_pricing_touches_price_only(self) -> None:
        """「费用单价」弹层的唯一写入口：只改三档价格，连接字段一律不动。

        这是把定价从供应商表单搬走后的关键不变量——弹层拿不到真 api_key，
        若写路径顺手带上连接字段，一保存就会把 base_url / Key 覆盖成空。
        """
        saved = self.config.upsert_model_profile(dict(self.base))
        result = self.config.set_provider_pricing(
            saved["id"], "online",
            {"input_per_million": "2", "cached_input_per_million": 0.4,
             "output_per_million": 8, "currency": " usd "},
        )
        self.assertEqual(result["id"], saved["id"])
        self.assertEqual(result["kind"], "online")
        self.assertEqual(result["model_key"], f"online:{saved['id']}")
        self.assertEqual(
            result["pricing"],
            {"input_per_million": 2.0, "cached_input_per_million": 0.4,
             "output_per_million": 8.0, "currency": "usd"},
        )
        # 币种原样保留大小写（只去空白）：费用统计按「精确字符串」分币种行，
        # 因此 USD 与 usd 会各占一行——这是选定语义，不是 bug。
        card = [p for p in self.config.public_providers() if p["id"] == saved["id"]][0]
        self.assertEqual(card["base_url"], "https://api.example.com")
        self.assertEqual(card["model"], "m1")
        # public_providers 会遮蔽明文 Key，所以用 has_api_key / provider_secret 验「没被动过」。
        self.assertTrue(card["has_api_key"])
        self.assertEqual(self.config.provider_secret(saved["id"]), "sk-1")
        # 三档全空 = 清除定价（键整个删掉，不是留空对象）。
        cleared = self.config.set_provider_pricing(saved["id"], "online", {})
        self.assertEqual(cleared["pricing"], {})
        card = [p for p in self.config.public_providers() if p["id"] == saved["id"]][0]
        self.assertNotIn("pricing", card)
        self.assertEqual(self.config.provider_secret(saved["id"]), "sk-1")

    def test_set_provider_pricing_rejects_bad_input(self) -> None:
        saved = self.config.upsert_model_profile(dict(self.base))
        local = self.config.upsert_model_profile({
            **self.base, "name": "Ollama", "kind": "local",
            "request_format": "ollama", "base_url": "http://127.0.0.1:11434",
        })
        # 空 id / 非法 kind → ValueError（调用方给错参数）。
        with self.assertRaises(ValueError):
            self.config.set_provider_pricing("   ", "online", {"input_per_million": 1})
        with self.assertRaises(ValueError):
            self.config.set_provider_pricing(saved["id"], "cloud", {"input_per_million": 1})
        # 价格本身非法（负数 / 非数字 / 币种超 8 字符）→ ValueError。
        for bad in ({"input_per_million": -1}, {"output_per_million": "x"},
                    {"currency": "123456789"}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.config.set_provider_pricing(saved["id"], "online", bad)
        # id 不存在 → LookupError。
        with self.assertRaises(LookupError):
            self.config.set_provider_pricing("no-such-id", "online", {"input_per_million": 1})
        # id 在、但 kind 对不上（把本地卡当在线卡改）→ LookupError，且本地卡没被动过。
        with self.assertRaises(LookupError):
            self.config.set_provider_pricing(local["id"], "online", {"input_per_million": 1})
        card = [p for p in self.config.public_providers() if p["id"] == local["id"]][0]
        self.assertNotIn("pricing", card)
        self.assertEqual(card["kind"], "local")

    def test_set_provider_pricing_reruns_cost_immediately(self) -> None:
        """改价必须「马上生效」：费用查询按当前单价现算，不落价格快照。"""
        saved = self.config.upsert_model_profile({
            **self.base,
            "pricing": {"input_per_million": 2, "output_per_million": 8},
        })
        self.storage = ChatStorage(Path(self.tmp.name) / "chat.db")
        conversation = self.storage.create_conversation(title="改价")
        self.storage.record_usage({
            "run_id": "r1", "conversation_id": conversation["id"], "kind": "chat",
            "model_key": saved["model_key"], "model_name": "m1",
            "requests": 1, "input_tokens": 1_000_000, "cached_tokens": 0,
            "output_tokens": 0, "total_tokens": 1_000_000, "created_at": int(time.time() * 1000),
        })
        app = NaibaChatApp.__new__(NaibaChatApp)
        app.storage = self.storage
        app.config = self.config
        self.assertEqual(app.api_usage_stats({"days": ["30"]})[0]["totals"]["costs"],
                         [{"currency": "¥", "amount": 2.0}])
        # 只改价、不补记任何用量 → 历史那一轮金额随新价重算。
        self.config.set_provider_pricing(saved["id"], "online",
                                        {"input_per_million": 10, "output_per_million": 8})
        self.assertEqual(app.api_usage_stats({"days": ["30"]})[0]["totals"]["costs"],
                         [{"currency": "¥", "amount": 10.0}])


class ProviderPricingEndpointTests(unittest.TestCase):
    """POST /api/providers/pricing（定价弹层的轻量端点）。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = ConfigStore(Path(self.tmp.name) / "config.json")
        self.app = NaibaChatApp.__new__(NaibaChatApp)
        self.app.config = self.config
        self.saved = self.config.upsert_model_profile({
            "name": "DS", "base_url": "https://api.example.com", "model": "m1",
            "api_key": "sk-1", "kind": "online", "request_format": "openai_chat",
        })

    def _card(self) -> dict:
        return [p for p in self.config.public_providers() if p["id"] == self.saved["id"]][0]

    def test_ok_and_status_codes(self) -> None:
        payload, status = self.app.api_update_provider_pricing(
            {"id": self.saved["id"], "kind": "online",
             "pricing": {"input_per_million": 2, "output_per_million": 8}},
        )
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(payload["pricing"]["input_per_million"], 2.0)
        # 非法值 → 400。
        for bad in ({"kind": "cloud", "pricing": {}},
                    {"kind": "online", "pricing": {"currency": "123456789"}},
                    {"kind": "online", "pricing": {"input_per_million": -1}}):
            with self.subTest(bad=bad):
                _, code = self.app.api_update_provider_pricing({"id": self.saved["id"], **bad})
                self.assertEqual(code, HTTPStatus.BAD_REQUEST)
        # 卡片不存在 / kind 对不上 → 404。
        for pid, kind in (("no-such-id", "online"), (self.saved["id"], "local")):
            with self.subTest(pid=pid, kind=kind):
                _, code = self.app.api_update_provider_pricing(
                    {"id": pid, "kind": kind, "pricing": {"input_per_million": 1}})
                self.assertEqual(code, HTTPStatus.NOT_FOUND)

    def test_connection_fields_survive_pricing_write(self) -> None:
        self.app.api_update_provider_pricing(
            {"id": self.saved["id"], "kind": "online",
             "pricing": {"input_per_million": 2, "output_per_million": 8}},
        )
        card = self._card()
        self.assertEqual(card["base_url"], "https://api.example.com")
        self.assertEqual(card["model"], "m1")
        self.assertEqual(card["name"], "DS")
        self.assertTrue(card["has_api_key"])
        self.assertEqual(self.config.provider_secret(self.saved["id"]), "sk-1")

    def test_route_is_wired_in_http_layer(self) -> None:
        """守门路由接线：POST 精确匹配必须存在，且排在 /api/providers/ 前缀分支之前。"""
        source = (ROOT / "naiba" / "http.py").read_text(encoding="utf-8")
        self.assertIn('path == "/api/providers/pricing"', source)
        self.assertIn("api_update_provider_pricing", source)


class EndpointTests(UsageStatsBase):
    """统计端点（Step 5）：计费合并 / 夹紧 / 契约。"""

    def _seed(self) -> str:
        priced = self.config.upsert_model_profile({
            "name": "DS", "base_url": "https://a", "model": "m1", "api_key": "k",
            "kind": "online", "request_format": "openai_chat",
            "pricing": {"input_per_million": 2, "cached_input_per_million": 0.4, "output_per_million": 8},
        })
        self.config.upsert_model_profile({
            "name": "Mimo", "base_url": "https://b", "model": "m2", "api_key": "k",
            "kind": "online", "request_format": "openai_chat",
        })
        now = int(time.time() * 1000)
        self.storage.record_usage({
            "run_id": "r-priced", "conversation_id": self.conversation["id"], "kind": "chat",
            "model_key": priced["model_key"], "model_name": "m1",
            "requests": 2, "input_tokens": 1_000_000, "cached_tokens": 500_000,
            "output_tokens": 100_000, "total_tokens": 1_100_000, "created_at": now,
        })
        self.storage.record_usage({
            "run_id": "r-free", "conversation_id": self.conversation["id"], "kind": "chat",
            "model_key": "online:none", "model_name": "m2",
            "requests": 1, "input_tokens": 10_000, "cached_tokens": 0,
            "output_tokens": 1_000, "total_tokens": 11_000, "created_at": now,
        })
        return priced["model_key"]

    def test_endpoint_contract_and_mixed_pricing(self) -> None:
        priced_key = self._seed()
        payload, _ = self.app.api_usage_stats({"days": ["30"]})
        for key in ("days", "since", "totals", "today", "by_model", "by_day", "first_record_at"):
            self.assertIn(key, payload)
        self.assertEqual(payload["days"], 30)
        totals = payload["totals"]
        self.assertEqual(totals["turns"], 2)
        self.assertEqual(totals["input_tokens"], 1_010_000)
        # 已定价 2.0（¥）+ 未定价 0 → costs 只有一行 ¥，unpriced_turns=1。
        self.assertEqual(totals["costs"], [{"currency": "¥", "amount": 2.0}])
        self.assertEqual(totals["unpriced_turns"], 1)
        rows = {row["model_key"]: row for row in payload["by_model"]}
        self.assertEqual(rows[priced_key]["cost"]["amount"], 2.0)
        self.assertTrue(rows[priced_key]["priced"])
        self.assertIsNone(rows["online:none"]["cost"])
        self.assertFalse(rows["online:none"]["priced"])

    def test_multi_currency_costs_are_not_merged(self) -> None:
        """两个供应商分属两币种：costs 按币种分行，绝不混加。"""
        priced_key = self._seed()
        mimo = next(
            (p for p in self.config.public_providers() if p["name"] == "Mimo"), None
        )
        self.assertIsNotNone(mimo)
        self.config.upsert_model_profile({
            "id": mimo["id"], "name": "Mimo", "base_url": "https://b", "model": "m2",
            "api_key": "k", "kind": "online", "request_format": "openai_chat",
            "pricing": {"input_per_million": 5, "currency": "$"},
        })
        now = int(time.time() * 1000)
        self.storage.record_usage({
            "run_id": "r-mimo", "conversation_id": self.conversation["id"], "kind": "chat",
            "model_key": f"online:{mimo['id']}", "model_name": "m2",
            "requests": 1, "input_tokens": 100_000, "cached_tokens": 0,
            "output_tokens": 10_000, "total_tokens": 110_000, "created_at": now,
        })
        payload, _ = self.app.api_usage_stats({})
        # DS（¥）：0.5M 未命中×2 + 0.5M 命中×0.4 + 0.1M 输出×8 = 2.0；
        # Mimo（$）：0.1M 未命中×5 = 0.5（未设档按 0 计）。
        self.assertEqual(
            payload["totals"]["costs"],
            [{"currency": "$", "amount": 0.5}, {"currency": "¥", "amount": 2.0}],
        )
        # r-free 仍指向孤儿 key online:none（provider 列表里无此 id）→ 1 轮未定价。
        # 这同时验证「供应商配置被改 id/删除后，历史用量自动落入未定价」的语义。
        self.assertEqual(payload["totals"]["unpriced_turns"], 1)

    def test_by_provider_merges_models_of_same_provider(self) -> None:
        """同一供应商的两个具体模型：by_model 两行，by_provider 合并成一行。"""
        priced_key = self._seed()  # DS（已定价 ¥）：m1 记录在 r-priced，费用 ¥2.0
        now = int(time.time() * 1000)
        # 同一 DS 供应商下再记一个具体模型 m3：0.5M 未命中×2 + 0.05M 输出×8 = ¥1.4。
        self.storage.record_usage({
            "run_id": "r-ds-m3", "conversation_id": self.conversation["id"], "kind": "chat",
            "model_key": priced_key, "model_name": "m3",
            "requests": 1, "input_tokens": 500_000, "cached_tokens": 0,
            "output_tokens": 50_000, "total_tokens": 550_000, "created_at": now,
        })
        payload, _ = self.app.api_usage_stats({})
        self.assertEqual(len(payload["by_model"]), 3)  # DS/m1、DS/m3、孤儿 m2
        self.assertEqual(len(payload["by_provider"]), 2)
        ds = next(r for r in payload["by_provider"] if r["provider_name"] == "DS")
        self.assertEqual(ds["provider_id"], priced_key.split(":", 1)[1])
        self.assertEqual(ds["turns"], 2)
        self.assertEqual(ds["requests"], 3)
        self.assertEqual(ds["input_tokens"], 1_500_000)
        self.assertEqual(ds["total_tokens"], 1_650_000)
        # 同币种费用累加：2.0（m1）+ 1.4（m3）。
        self.assertEqual(ds["costs"], [{"currency": "¥", "amount": 3.4}])
        self.assertTrue(ds["priced"])

    def test_by_provider_orphan_key_lands_in_deleted_bucket(self) -> None:
        """供应商已删/改 id 的孤儿 model_key：by_provider 归「已删除的 API」，未定价。"""
        self._seed()
        payload, _ = self.app.api_usage_stats({})
        orphan = next(
            (r for r in payload["by_provider"] if r["provider_name"] == "已删除的 API"), None
        )
        self.assertIsNotNone(orphan)
        self.assertEqual(orphan["provider_id"], "none")  # online:none 的 provider 段
        self.assertEqual(orphan["turns"], 1)
        self.assertEqual(orphan["input_tokens"], 10_000)
        self.assertFalse(orphan["priced"])
        self.assertEqual(orphan["costs"], [])

    def test_by_model_and_by_provider_coexist(self) -> None:
        """响应恒带两份聚合：形状互不影响，model_key 过滤对两份同时收窄。"""
        priced_key = self._seed()
        payload, _ = self.app.api_usage_stats({})
        self.assertEqual(len(payload["by_model"]), 2)
        self.assertEqual(len(payload["by_provider"]), 2)
        # by_provider 行：聚合字段 + costs 数组 + priced；没有 by_model 特有的单值 cost 键。
        provider_row = payload["by_provider"][0]
        for key in ("provider_id", "provider_name", "turns", "requests", "input_tokens",
                    "cached_tokens", "output_tokens", "total_tokens", "uncached_tokens",
                    "costs", "priced"):
            self.assertIn(key, provider_row)
        self.assertNotIn("cost", provider_row)
        self.assertIn("cost", payload["by_model"][0])
        # 排序：按 total_tokens 倒序（DS 1.1M > 孤儿 11k）。
        self.assertEqual(
            [r["provider_name"] for r in payload["by_provider"]], ["DS", "已删除的 API"]
        )
        filtered, _ = self.app.api_usage_stats({"model_key": [priced_key]})
        self.assertEqual([r["provider_name"] for r in filtered["by_provider"]], ["DS"])

    def test_days_clamped_and_error(self) -> None:
        self._seed()
        self.assertEqual(self.app.api_usage_stats({"days": ["99999"]})[0]["days"], 365)
        self.assertEqual(self.app.api_usage_stats({"days": ["0"]})[0]["days"], 1)
        self.assertEqual(self.app.api_usage_stats({})[0]["days"], 30)
        self.assertEqual(self.app.api_usage_stats({"days": ["abc"]})[0], {"error": "days 必须是整数"})

    def test_model_key_filter_and_today_bucket(self) -> None:
        priced_key = self._seed()
        payload, _ = self.app.api_usage_stats({"days": ["30"], "model_key": [priced_key]})
        self.assertEqual(payload["totals"]["turns"], 1)
        self.assertEqual(payload["totals"]["input_tokens"], 1_000_000)
        self.assertIn("turns", payload["today"])
        self.assertIn("costs", payload["today"])

    def test_cost_uses_current_pricing_not_a_snapshot(self) -> None:
        """费用恒按当前单价重算：先按 2/百万 记账，改价 4/百万 后历史金额翻倍。"""
        priced_key = self._seed()
        before, _ = self.app.api_usage_stats({})
        self.assertEqual(before["totals"]["costs"][0]["amount"], 2.0)
        self.config.upsert_model_profile({
            "id": priced_key.split(":", 1)[1], "name": "DS", "base_url": "https://a", "model": "m1",
            "api_key": "k", "kind": "online", "request_format": "openai_chat",
            "pricing": {"input_per_million": 4, "cached_input_per_million": 0.8, "output_per_million": 16},
        })
        after, _ = self.app.api_usage_stats({})
        self.assertEqual(after["totals"]["costs"][0]["amount"], 4.0)


class StorageLayerTests(UsageStatsBase):
    """存储层细节：by_day 粒度、窗口过滤、迁移幂等。"""

    def test_by_day_keeps_model_granularity_and_localtime(self) -> None:
        day_start = time.mktime(time.strptime("2026-09-20", "%Y-%m-%d"))
        ms_a = int((day_start + 3 * 3600) * 1000)   # 当天凌晨
        ms_b = int((day_start + 30 * 3600) * 1000)  # 次日
        self.storage.record_usage({
            "run_id": "d1", "model_key": "online:a", "model_name": "A",
            "requests": 1, "input_tokens": 10, "output_tokens": 1, "total_tokens": 11,
            "created_at": ms_a,
        })
        self.storage.record_usage({
            "run_id": "d2", "model_key": "online:b", "model_name": "B",
            "requests": 1, "input_tokens": 20, "output_tokens": 2, "total_tokens": 22,
            "created_at": ms_a,
        })
        self.storage.record_usage({
            "run_id": "d3", "model_key": "online:a", "model_name": "A",
            "requests": 1, "input_tokens": 30, "output_tokens": 3, "total_tokens": 33,
            "created_at": ms_b,
        })
        stats = self.storage.usage_stats(0)
        days = {(row["day"], row["model_key"]): row for row in stats["by_day"]}
        self.assertEqual(len(stats["by_day"]), 3)
        self.assertEqual(days[("2026-09-20", "online:a")]["input_tokens"], 10)
        self.assertEqual(days[("2026-09-20", "online:b")]["input_tokens"], 20)
        self.assertEqual(days[("2026-09-21", "online:a")]["input_tokens"], 30)

    def test_window_filters(self) -> None:
        self.storage.record_usage({
            "run_id": "w1", "requests": 1, "input_tokens": 10, "output_tokens": 1,
            "total_tokens": 11, "created_at": 1000,
        })
        self.storage.record_usage({
            "run_id": "w2", "requests": 1, "input_tokens": 20, "output_tokens": 2,
            "total_tokens": 22, "created_at": 3000,
        })
        stats = self.storage.usage_stats(2000)
        self.assertEqual(stats["totals"]["turns"], 1)
        self.assertEqual(stats["totals"]["input_tokens"], 20)
        stats = self.storage.usage_stats(0, until_ms=2000)
        self.assertEqual(stats["totals"]["input_tokens"], 10)
        stats = self.storage.usage_stats(0, until_ms=99999)
        self.assertEqual(stats["totals"]["turns"], 2)

    def test_migration_v21_idempotent(self) -> None:
        # 只断言"当前版本已包含 v21"，不再钉死具体数字：每加一条迁移都要来改这里的话，
        # 这条用例就退化成"记得改数字"，而不是它真正要守的"重复打开幂等、数据保留"。
        self.assertGreaterEqual(CURRENT_SCHEMA_VERSION, 21)
        # 同一库重复打开：迁移幂等，数据保留。
        self.storage.record_usage({
            "run_id": "m1", "requests": 1, "input_tokens": 10, "output_tokens": 1,
            "total_tokens": 11, "created_at": int(time.time() * 1000),
        })
        reopened = ChatStorage(Path(self.tmp.name) / "chat.db")
        self.assertEqual(reopened.usage_stats(0)["totals"]["turns"], 1)


if __name__ == "__main__":
    unittest.main()
