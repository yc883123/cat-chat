# -*- coding: utf-8 -*-
"""守门：思考强度预设数据层（`naiba/llm/thinking.py`）。

来源：用户提出「每个 API 一套预设」。方向成立——它把 Naiba 原本用 if/else 硬扛的
「方言 × 档位词表」两层拆开，也是 A0 取 `ceiling` 的唯一来源。

三条纪律（抄骨架，不抄字面）：
1. **声明 ≠ 选择**；2. **未声明的档位在发请求前就失败**；3. **不跨适配器家族搬字段**。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from naiba.llm import thinking as T  # noqa: E402
from naiba.llm.protocols import ProtocolMixins as P  # noqa: E402

KIMI_K3 = {"model": "kimi-k3", "request_format": "openai_chat", "base_url": "https://api.moonshot.cn"}
KIMI_K2 = {"model": "kimi-k2.6", "request_format": "openai_chat", "base_url": "https://api.moonshot.cn"}
DEEPSEEK_CHAT = {
    "model": "deepseek-v4-flash", "request_format": "openai_chat",
    "base_url": "https://api.deepseek.com",
}
DEEPSEEK_CODEX = {**DEEPSEEK_CHAT, "request_format": "codex_responses"}
GPT = {"model": "gpt-4o", "request_format": "openai_chat", "base_url": "https://api.openai.com"}


class PresetResolutionTests(unittest.TestCase):
    """命中规则：卡片手填 > 模型名匹配的预设 > request_format 默认预设。"""

    def test_model_level_beats_protocol_family(self) -> None:
        self.assertEqual(T.resolve_thinking(KIMI_K3)["id"], "kimi_k3")
        self.assertEqual(T.resolve_thinking(KIMI_K2)["id"], "kimi_k2")
        self.assertEqual(T.resolve_thinking(DEEPSEEK_CHAT)["id"], "deepseek")
        self.assertEqual(T.resolve_thinking(DEEPSEEK_CODEX)["id"], "deepseek_codex")
        self.assertEqual(T.resolve_thinking(GPT)["id"], "openai")

    def test_source_marks_model_level_vs_format_level(self) -> None:
        """auto 档能不能填输出上限，全靠这个来源标记（A0 的粒度洞）。"""
        self.assertEqual(T.resolve_thinking(KIMI_K3)["source"], "model")
        self.assertEqual(T.resolve_thinking(DEEPSEEK_CHAT)["source"], "model")
        self.assertEqual(T.resolve_thinking(GPT)["source"], "format")
        self.assertEqual(
            T.resolve_thinking({"request_format": "codex_responses"})["source"], "format"
        )

    def test_qualification_constraint_requires_request_format(self) -> None:
        """kimi-k3 走 codex_responses 中继时不得命中 K3 预设，须落到 openai_codex。"""
        relay = {**KIMI_K3, "request_format": "codex_responses", "base_url": "https://relay.example.com"}
        resolved = T.resolve_thinking(relay)
        self.assertEqual(resolved["id"], "openai_codex")
        self.assertEqual(resolved["format"], T.THINKING_FORMAT_RESPONSES)

    def test_card_overrides_preset(self) -> None:
        card = {
            **GPT,
            "thinking": {
                "format": "openai",
                "efforts": {"off": None, "low": "xlow", "medium": "mid", "high": "ultra"},
                "max_output_ceiling": 65536,
            },
        }
        resolved = T.resolve_thinking(card)
        self.assertEqual(resolved["source"], "card")
        self.assertEqual(resolved["efforts"]["high"], "ultra", "网关自有词汇必须能直接配")
        self.assertEqual(resolved["max_output_ceiling"], 65536)

    def test_legacy_profile_without_card_zero_migration(self) -> None:
        """老 config 零迁移：没有 thinking 字段 ⇒ 完全走内置预设。"""
        self.assertNotIn("thinking", GPT)
        resolved = T.resolve_thinking(GPT)
        self.assertEqual(resolved["id"], "openai")
        self.assertEqual(resolved["efforts"]["high"], "high")
        self.assertEqual(resolved["max_output_ceiling"], 32768)

    def test_unknown_format_falls_back_to_empty(self) -> None:
        resolved = T.resolve_thinking({"request_format": "newfangled"})
        self.assertEqual(resolved["max_output_ceiling"], 0, "未知协议不得凭空填上限")
        self.assertEqual(T.thinking_payload(resolved, "high"), {})

    def test_local_backends_are_never_capped(self) -> None:
        """本地后端的上限由后端自己决定：预设 ceiling 必须是 0（不注入）。"""
        for fmt in ("ollama", "lm_studio"):
            self.assertEqual(T.max_output_ceiling(T.resolve_thinking({"request_format": fmt})), 0)

    def test_kimi_k3_ceiling_pinned_to_measured_value(self) -> None:
        """K3 上限钉死实测值 1048576（2026-09-19 teynex 中继实测 + 官方文档口径一致；

        实测：4096~1048576 全阶梯 200，10M 撞的是计费预扣墙而非协议拒绝，
        int32 上限被端点判 invalid）。不准静默改回 0（= 放弃 A0 兜底）。
        """
        resolved = T.resolve_thinking(KIMI_K3)
        self.assertEqual(resolved["id"], "kimi_k3")
        self.assertEqual(resolved["max_output_ceiling"], 1048576)


class UndeclaredEffortTests(unittest.TestCase):
    """纪律 2：未声明的档位在发请求前就失败（不是发出去等 400）。"""

    def test_undeclared_effort_raises_before_request(self) -> None:
        preset = {
            "id": "narrow",
            "format": T.THINKING_FORMAT_OPENAI,
            "efforts": {"off": None, "low": "low", "high": "high"},
        }
        self.assertEqual(T.thinking_payload(preset, "low"), {"reasoning_effort": "low"})
        with self.assertRaises(T.ThinkingConfigError):
            T.thinking_payload(preset, "medium")
        # 旧入口保持容错语义（不错杀既有调用点）
        self.assertEqual(T.thinking_payload(preset, "medium", strict=False), {})

    def test_card_without_efforts_is_rejected(self) -> None:
        with self.assertRaises(T.ThinkingConfigError):
            T.resolve_thinking({**GPT, "thinking": {"format": "openai"}})

    def test_unknown_card_format_is_rejected(self) -> None:
        with self.assertRaises(T.ThinkingConfigError):
            T.resolve_thinking({**GPT, "thinking": {"format": "made-up", "efforts": {}}})

    def test_unknown_card_effort_key_is_rejected(self) -> None:
        with self.assertRaises(T.ThinkingConfigError):
            T.resolve_thinking({**GPT, "thinking": {"efforts": {"ultra": "ultra"}}})

    def test_negative_ceiling_is_rejected(self) -> None:
        with self.assertRaises(T.ThinkingConfigError):
            T.resolve_thinking({**GPT, "thinking": {"max_output_ceiling": -1}})

    def test_builtin_presets_keep_base_efforts_complete_and_expansions_explicit(self) -> None:
        """基础预设保持旧档位完整，xhigh/max 只能由精确模型声明加入。"""
        base = {"off", "low", "medium", "high"}
        for preset in T.THINKING_PRESETS:
            self.assertTrue(base.issubset(set(preset["efforts"])), f"预设 {preset['id']} 的基础档位不全")
            for extra in ("xhigh", "max"):
                if extra in preset["efforts"]:
                    self.assertIsNone(preset["efforts"][extra], f"预设 {preset['id']} 不应默认启用 {extra}")

    def test_codex_responses_expansion_requires_exact_model_declaration(self) -> None:
        profile = {**GPT, "request_format": "codex_responses", "reasoning_efforts": ["xhigh", "max"]}
        preset = T.resolve_thinking(profile)
        self.assertEqual(T.thinking_payload(preset, "xhigh"), {"reasoning": {"effort": "xhigh"}})
        self.assertEqual(T.thinking_payload(preset, "max"), {"reasoning": {"effort": "max"}})
        undeclared = T.resolve_thinking({**GPT, "request_format": "codex_responses"})
        with self.assertRaises(T.ThinkingConfigError):
            T.thinking_payload(undeclared, "xhigh")
        other_format = T.resolve_thinking({**profile, "request_format": "openai_chat"})
        self.assertEqual(T.thinking_payload(other_format, "xhigh"), {"reasoning_effort": "xhigh"})

    def test_model_capability_query_returns_legacy_or_declared_options(self) -> None:
        from http import HTTPStatus
        from naiba.app import NaibaChatApp

        class Config:
            def profile(self, key):
                return {"model_key": key, "request_format": "codex_responses", "model": "codex-preview",
                        "model_overrides": {"codex-preview": {"reasoning_efforts": ["xhigh", "max"]}}}

        app = object.__new__(NaibaChatApp)
        app.config = Config()
        payload, status = app.api_reasoning_efforts("online:codex", "codex-preview")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(payload["options"], ["auto", "off", "low", "medium", "high", "xhigh", "max"])
        payload, status = app.api_reasoning_efforts("", "")
        self.assertEqual(payload["options"], ["auto", "off", "low", "medium", "high"])


class EffortMappingTests(unittest.TestCase):
    """§九.102 三家分治的语义不变（只把承载方式从 if/else 换成预设数据）。"""

    def test_kimi_k3_four_step_mapping(self) -> None:
        preset = T.resolve_thinking(KIMI_K3)
        self.assertEqual(T.thinking_payload(preset, "off"), {"reasoning_effort": "low"})
        self.assertEqual(T.thinking_payload(preset, "low"), {"reasoning_effort": "low"})
        self.assertEqual(T.thinking_payload(preset, "medium"), {"reasoning_effort": "high"})
        self.assertEqual(T.thinking_payload(preset, "high"), {"reasoning_effort": "max"})
        self.assertEqual(T.thinking_payload(preset, "auto"), {})

    def test_deepseek_codex_mapping(self) -> None:
        preset = T.resolve_thinking(DEEPSEEK_CODEX)
        self.assertEqual(T.thinking_payload(preset, "off"), {"reasoning": {"effort": "none"}})
        self.assertEqual(T.thinking_payload(preset, "high"), {"reasoning": {"effort": "max"}})

    def test_kimi_k2_sends_nothing(self) -> None:
        """根因 6 的真 bug：K2 收到 reasoning_effort 会 400，改成数据后一个字段都不发。"""
        preset = T.resolve_thinking(KIMI_K2)
        for effort in T.THINKING_EFFORT_KEYS:
            self.assertEqual(T.thinking_payload(preset, effort), {})

    def test_deepseek_chat_mapping(self) -> None:
        """DeepSeek 4.x Chat：thinking.type 与 reasoning_effort 同时生效。

        官方契约（2026-12 核对）：thinking.type = enabled/disabled，
        reasoning_effort = low/high/max；medium 与 high 都落 high，不升 max。
        """
        preset = T.resolve_thinking(DEEPSEEK_CHAT)
        self.assertEqual(preset["id"], "deepseek")
        self.assertEqual(T.thinking_payload(preset, "auto"), {})
        self.assertEqual(T.thinking_payload(preset, "off"), {"thinking": {"type": "disabled"}})
        self.assertEqual(
            T.thinking_payload(preset, "low"),
            {"thinking": {"type": "enabled"}, "reasoning_effort": "low"},
        )
        for effort in ("medium", "high"):
            self.assertEqual(
                T.thinking_payload(preset, effort),
                {"thinking": {"type": "enabled"}, "reasoning_effort": "high"},
            )

    def test_legacy_deepseek_chat_still_sends_nothing(self) -> None:
        """未核实能力的历史 DeepSeek 模型名：保持修复前行为（不发任何字段）。"""
        legacy = {**DEEPSEEK_CHAT, "model": "deepseek-chat"}
        preset = T.resolve_thinking(legacy)
        self.assertEqual(preset["id"], "deepseek_legacy")
        for effort in T.THINKING_EFFORT_KEYS:
            self.assertEqual(T.thinking_payload(preset, effort), {})
        self.assertEqual(T.thinking_payload(preset, "auto"), {})

    def test_ollama_off_is_false_not_absent(self) -> None:
        """ollama 的 off 是布尔 False（有意义的值），不能按「假值即不发」处理。"""
        preset = T.resolve_thinking({"request_format": "ollama"})
        self.assertEqual(T.thinking_payload(preset, "off"), {"think": False})
        self.assertEqual(T.thinking_payload(preset, "high"), {"think": "high"})

    def test_lm_studio_dialect(self) -> None:
        preset = T.resolve_thinking({"request_format": "lm_studio"})
        self.assertEqual(T.thinking_payload(preset, "off"), {"reasoning": "off"})
        self.assertEqual(T.thinking_payload(preset, "medium"), {"reasoning": "medium"})

    def test_protocol_mixin_delegates_to_presets(self) -> None:
        self.assertEqual(P._reasoning_params("openai_chat", "high"), {"reasoning_effort": "high"})
        self.assertEqual(
            P._reasoning_params("openai_chat", "high", kimi_k3=True),
            {"reasoning_effort": "max"},
        )
        self.assertEqual(P._reasoning_params("openai_chat", "high", deepseek=True), {})
        self.assertEqual(P._is_kimi_k3_profile({"model": "Kimi-K3-0905"}), True)
        self.assertEqual(P._is_kimi_k3_profile({"model": "kimi-k2.6"}), False)


class LowerEffortChainTests(unittest.TestCase):
    """降档链必须**按词表声明顺序**下探，而不是「应用四档减一」。"""

    def test_k3_lowers_by_declared_order(self) -> None:
        preset = T.resolve_thinking(KIMI_K3)
        chain = ["high"]
        while True:
            nxt = T.lower_effort(preset, chain[-1])
            if not nxt:
                break
            chain.append(nxt)
        self.assertEqual(chain, ["high", "medium", "low"])
        # 线上值：max → high → low（medium 档的线上值就是 high）
        self.assertEqual(
            [T.thinking_payload(preset, item)["reasoning_effort"] for item in chain],
            ["max", "high", "low"],
        )

    def test_step_skips_undeclared_middle(self) -> None:
        """只声明 low/high 的词表：从 high 直接退到 low，不退到不存在的中档。"""
        preset = {
            "id": "two-step",
            "format": T.THINKING_FORMAT_OPENAI,
            "efforts": {"off": None, "low": "low", "high": "high"},
        }
        self.assertEqual(T.lower_effort(preset, "high"), "low")
        self.assertEqual(T.lower_effort(preset, "low"), "")

    def test_low_and_off_and_auto_cannot_lower(self) -> None:
        preset = T.resolve_thinking(GPT)
        self.assertEqual(T.lower_effort(preset, "low"), "", "退到 off（不发字段）不算降档")
        self.assertEqual(T.lower_effort(preset, "off"), "")
        self.assertEqual(T.lower_effort(preset, "auto"), "")

    def test_single_declared_effort_cannot_lower(self) -> None:
        preset = {"id": "one", "format": T.THINKING_FORMAT_OPENAI, "efforts": {"high": "high"}}
        self.assertEqual(T.lower_effort(preset, "high"), "")

    def test_protocol_mixin_lowering_uses_profile_preset(self) -> None:
        self.assertEqual(P._lower_reasoning_effort("high", KIMI_K3), "medium")
        self.assertEqual(P._lower_reasoning_effort("medium", KIMI_K3), "low")
        self.assertEqual(P._lower_reasoning_effort("low", KIMI_K3), "")
        # DeepSeek 4.x 的 medium/high 线上值相同：high 必须直接退到 low。
        self.assertEqual(P._lower_reasoning_effort("high", DEEPSEEK_CHAT), "low")
        self.assertEqual(P._lower_reasoning_effort("medium", DEEPSEEK_CHAT), "low")
        self.assertEqual(P._lower_reasoning_effort("low", DEEPSEEK_CHAT), "")

    def test_lowering_skips_equivalent_wire_values(self) -> None:
        """自动降档以**实际发送值**判断：等价值不算已降低。"""
        preset = T.resolve_thinking(DEEPSEEK_CHAT)
        self.assertEqual(T.lower_effort(preset, "high"), "low")
        self.assertEqual(T.lower_effort(preset, "medium"), "low")

    def test_lowering_still_stops_at_off(self) -> None:
        """跳过等价值不能把降档扩成「关闭思考」。"""
        preset = T.resolve_thinking(DEEPSEEK_CHAT)
        self.assertEqual(T.lower_effort(preset, "low"), "")


class ThinkingActiveTests(unittest.TestCase):
    """A0 的填充判据：必须是**模型级**证据，协议族预设命中不构成依据。"""

    def test_explicit_efforts_always_active(self) -> None:
        for effort in ("low", "medium", "high"):
            self.assertTrue(T.thinking_active(GPT, effort))

    def test_off_never_active(self) -> None:
        self.assertFalse(T.thinking_active(GPT, "off"))
        self.assertFalse(T.thinking_active(DEEPSEEK_CHAT, "off"))

    def test_auto_requires_model_level_evidence(self) -> None:
        self.assertFalse(T.thinking_active(GPT, "auto"), "gpt-4o 不思考：协议族预设不算证据")
        self.assertFalse(
            T.thinking_active({"request_format": "codex_responses"}, "auto"),
            "openai_codex 是协议族预设，不能证明这台模型会思考",
        )
        self.assertTrue(T.thinking_active(DEEPSEEK_CHAT, "auto"))
        self.assertTrue(T.thinking_active(KIMI_K3, "auto"))

    def test_card_declaration_counts_as_evidence(self) -> None:
        self.assertTrue(T.thinking_active({**GPT, "thinking": {"max_output_ceiling": 8192}}, "auto"))

    def test_strip_thinking_fields_removes_every_dialect(self) -> None:
        payload = {"model": "m", "reasoning_effort": "max", "reasoning": {"effort": "max"},
                   "think": True, "thinking": {"x": 1}, "max_tokens": 5}
        stripped = T.strip_thinking_fields(payload)
        self.assertEqual(stripped, {"model": "m", "max_tokens": 5})
        self.assertIn("reasoning_effort", payload, "strip 必须返回副本，不改原负载")

    def test_strip_keeps_sibling_config(self) -> None:
        """原生嵌套只清思考部分：温度、输出上限、output_config 其他键保留。"""
        payload = {
            "generationConfig": {"temperature": 0.4, "maxOutputTokens": 8192,
                                 "thinkingConfig": {"thinkingBudget": 4096}},
            "output_config": {"effort": "high", "other": True},
            "thinking": {"type": "adaptive"},
        }
        stripped = T.strip_thinking_fields(payload)
        self.assertEqual(stripped["generationConfig"],
                         {"temperature": 0.4, "maxOutputTokens": 8192})
        self.assertEqual(stripped["output_config"], {"other": True})
        self.assertNotIn("thinking", stripped)


GEMINI_25_FLASH = {"model": "gemini-2.5-flash", "request_format": "gemini"}
GEMINI_25_PRO = {"model": "gemini-2.5-pro", "request_format": "gemini"}
GEMINI_3_PRO_PREVIEW = {"model": "gemini-3-pro-preview", "request_format": "gemini"}
GEMINI_38_FLASH = {"model": "gemini-3.8-flash", "request_format": "gemini"}
CLAUDE_45 = {"model": "claude-sonnet-4-5", "request_format": "claude"}
CLAUDE_46 = {"model": "claude-opus-4-6", "request_format": "claude"}
CLAUDE_5 = {"model": "claude-opus-5", "request_format": "claude"}
CLAUDE_55 = {"model": "claude-sonnet-5-5", "request_format": "claude"}


class NativeGeminiTests(unittest.TestCase):
    """Gemini 原生 thinkingConfig：2.5 用 thinkingBudget，3 代起用 thinkingLevel。"""

    def test_auto_sends_nothing(self) -> None:
        self.assertEqual(T.gemini_thinking_config(GEMINI_25_FLASH["model"], "auto"), {})
        self.assertEqual(T.gemini_thinking_config(GEMINI_38_FLASH["model"], "auto"), {})

    def test_25_flash_off_disables_with_zero(self) -> None:
        self.assertEqual(
            T.gemini_thinking_config(GEMINI_25_FLASH["model"], "off"), {"thinkingBudget": 0}
        )

    def test_25_pro_cannot_disable_uses_minimum(self) -> None:
        self.assertEqual(
            T.gemini_thinking_config(GEMINI_25_PRO["model"], "off"), {"thinkingBudget": 128}
        )

    def test_budget_is_clamped_inside_output_limit(self) -> None:
        """思考预算与 maxOutputTokens 共用额度：显式档位最多占 25/50/75%。"""
        self.assertEqual(
            T.gemini_thinking_config(GEMINI_25_FLASH["model"], "low", max_tokens=8192),
            {"thinkingBudget": 1024},
        )
        self.assertEqual(
            T.gemini_thinking_config(GEMINI_25_FLASH["model"], "medium", max_tokens=8192),
            {"thinkingBudget": 4096},
        )
        self.assertEqual(
            T.gemini_thinking_config(GEMINI_25_FLASH["model"], "high", max_tokens=8192),
            {"thinkingBudget": 6144},
        )
        self.assertEqual(
            T.gemini_thinking_config(GEMINI_25_FLASH["model"], "high", max_tokens=65536),
            {"thinkingBudget": 24576},
        )

    def test_levels_per_model_family(self) -> None:
        self.assertEqual(
            T.gemini_thinking_config(GEMINI_3_PRO_PREVIEW["model"], "medium"),
            {"thinkingLevel": "high"},
            "只支持 low/high 的模型：medium 按能力合并到 high",
        )
        self.assertEqual(
            T.gemini_thinking_config(GEMINI_3_PRO_PREVIEW["model"], "off"),
            {"thinkingLevel": "low"},
            "Gemini 3 不能关闭：off 退到最低合法档，不发非法值",
        )
        self.assertEqual(
            T.gemini_thinking_config(GEMINI_38_FLASH["model"], "off"),
            {"thinkingLevel": "low"},
        )
        self.assertEqual(
            T.gemini_thinking_config(GEMINI_38_FLASH["model"], "medium"),
            {"thinkingLevel": "medium"},
        )

    def test_unverified_models_send_nothing(self) -> None:
        for model in ("gemini-1.5-pro", "gemini-2.0-flash", "some-gemini-relay"):
            self.assertEqual(T.gemini_thinking_config(model, "high"), {}, model)

    def test_apply_keeps_generation_config_siblings(self) -> None:
        payload = {"generationConfig": {"temperature": 0.2, "maxOutputTokens": 8192}}
        merged = T.apply_thinking(payload, {**GEMINI_25_FLASH}, "high", max_tokens=8192)
        self.assertEqual(
            merged["generationConfig"],
            {
                "temperature": 0.2,
                "maxOutputTokens": 8192,
                "thinkingConfig": {"thinkingBudget": 6144},
            },
        )
        self.assertEqual(payload["generationConfig"], {"temperature": 0.2, "maxOutputTokens": 8192},
                         "apply 必须返回副本，不改原请求体")


class NativeClaudeTests(unittest.TestCase):
    """Claude 原生思考：effort 系模型发 output_config，旧模型发 budget_tokens。"""

    def test_auto_sends_nothing(self) -> None:
        for profile in (CLAUDE_45, CLAUDE_46, CLAUDE_5):
            self.assertEqual(T.native_thinking_patch(profile, "auto"), {}, profile["model"])

    def test_extended_only_model_uses_budget_below_max_tokens(self) -> None:
        high = T.claude_thinking_fields(CLAUDE_45["model"], "high", max_tokens=8192)
        self.assertEqual(high, {"thinking": {"type": "enabled", "budget_tokens": 6144}})
        self.assertLess(high["thinking"]["budget_tokens"], 8192, "预算必须小于 max_tokens")
        self.assertEqual(
            T.claude_thinking_fields(CLAUDE_45["model"], "low", max_tokens=4096),
            {"thinking": {"type": "enabled", "budget_tokens": 1024}},
        )

    def test_extended_only_off_sends_nothing(self) -> None:
        """旧模型默认不思考：不传 thinking 就是真正关闭。"""
        self.assertEqual(T.claude_thinking_fields(CLAUDE_45["model"], "off", max_tokens=8192), {})

    def test_extended_only_skips_tool_continuation(self) -> None:
        """手动预算思考要求回传带 signature 的 thinking 块；续轮保持关闭。"""
        self.assertEqual(
            T.claude_thinking_fields(
                CLAUDE_45["model"], "high", max_tokens=8192, tool_continuation=True
            ),
            {},
        )

    def test_adaptive_opt_in_model_sends_adaptive_and_effort(self) -> None:
        self.assertEqual(
            T.claude_thinking_fields(CLAUDE_46["model"], "high", max_tokens=8192),
            {"thinking": {"type": "adaptive"}, "output_config": {"effort": "high"}},
        )
        self.assertEqual(
            T.claude_thinking_fields(CLAUDE_46["model"], "off", max_tokens=8192),
            {},
            "4.6~4.8 默认不思考，off 不发送字段即为关闭",
        )

    def test_always_on_models_use_effort_and_real_disable_where_supported(self) -> None:
        self.assertEqual(
            T.claude_thinking_fields(CLAUDE_5["model"], "high"),
            {"output_config": {"effort": "high"}},
        )
        self.assertEqual(
            T.claude_thinking_fields(CLAUDE_5["model"], "off"),
            {"thinking": {"type": "disabled"}},
        )
        self.assertEqual(
            T.claude_thinking_fields(CLAUDE_55["model"], "off"),
            {"thinking": {"type": "between_tools"}},
            "Sonnet 5.5 拒绝 disabled，最低设置是 between_tools",
        )

    def test_models_that_cannot_disable_do_not_claim_off(self) -> None:
        fields = T.claude_thinking_fields("claude-opus-5-5", "off")
        self.assertEqual(fields, {"output_config": {"effort": "low"}},
                         "不能关闭的模型退到最低 effort，不发 disabled")

    def test_unverified_models_send_nothing(self) -> None:
        for model in ("claude-3-5-sonnet", "claude-3-opus", "claude-2.1"):
            self.assertEqual(T.claude_thinking_fields(model, "high", max_tokens=8192), {}, model)

    def test_temperature_dropped_only_when_thinking_applied(self) -> None:
        payload = {"temperature": 0.3, "max_tokens": 8192}
        merged = T.apply_thinking(payload, CLAUDE_45, "high", max_tokens=8192)
        self.assertNotIn("temperature", merged, "开启思考时旧模型拒绝 temperature")
        auto = T.apply_thinking(payload, CLAUDE_45, "auto", max_tokens=8192)
        self.assertEqual(auto["temperature"], 0.3, "auto 不改采样参数")
        unknown = T.apply_thinking(payload, {"model": "claude-3-5-sonnet",
                                            "request_format": "claude"}, "high", max_tokens=8192)
        self.assertEqual(unknown["temperature"], 0.3, "未核实模型不得新增冲突处理")

    def test_card_dialect_opts_out_of_native_defaults(self) -> None:
        profile = {**CLAUDE_45, "thinking": {"format": "none",
                                             "efforts": {key: None for key in T.THINKING_EFFORT_KEYS}}}
        self.assertEqual(T.native_thinking_patch(profile, "high"), {})


class NativeLoweringTests(unittest.TestCase):
    """原生降档同样按实际发送值比较，并停在各模型的最低合法档。"""

    def test_gemini_level_lowers_one_step(self) -> None:
        self.assertEqual(
            T.lower_effort_for_profile(GEMINI_38_FLASH, "high"), "medium"
        )
        self.assertEqual(
            T.lower_effort_for_profile(GEMINI_38_FLASH, "medium"), "low"
        )
        self.assertEqual(
            T.lower_effort_for_profile(GEMINI_38_FLASH, "low"), ""
        )

    def test_claude_budget_lowers_one_step(self) -> None:
        self.assertEqual(
            T.lower_effort_for_profile(CLAUDE_45, "high", max_tokens=8192), "medium"
        )
        self.assertEqual(
            T.lower_effort_for_profile(CLAUDE_45, "medium", max_tokens=8192), "low"
        )
        self.assertEqual(
            T.lower_effort_for_profile(CLAUDE_45, "low", max_tokens=8192), ""
        )

    def test_tool_continuation_never_lowers(self) -> None:
        self.assertEqual(
            T.lower_effort_for_profile(
                CLAUDE_45, "high", max_tokens=8192, tool_continuation=True
            ),
            "",
        )


class ExpandedOnlineEffortTests(unittest.TestCase):
    def test_double_gate_and_payload(self):
        cases = [
            ({"request_format": "openai_chat", "model": "custom-model"}, "xhigh", {"reasoning_effort": "xhigh"}),
            ({"request_format": "codex_responses", "model": "custom-model"}, "max", {"reasoning": {"effort": "max"}}),
            (DEEPSEEK_CHAT, "max", {"thinking": {"type": "enabled"}, "reasoning_effort": "max"}),
            (DEEPSEEK_CHAT, "xhigh", {"thinking": {"type": "enabled"}, "reasoning_effort": "high"}),
            (DEEPSEEK_CODEX, "xhigh", {"reasoning": {"effort": "high"}}),
            (KIMI_K3, "max", {"reasoning_effort": "max"}),
            ({"request_format": "claude", "model": "claude-opus-5-5"}, "max", {"output_config": {"effort": "max"}}),
            ({"request_format": "gemini", "model": "gemini-4-pro"}, "xhigh", {"generationConfig": {"thinkingConfig": {"thinkingLevel": "xhigh"}}}),
        ]
        for profile, key, expected in cases:
            with self.subTest(profile=profile, key=key):
                self.assertFalse(T.supports_expanded_effort(profile, key))
                with self.assertRaises(T.ThinkingConfigError):
                    T.apply_thinking({}, profile, key)
                declared = {**profile, "reasoning_efforts": [key]}
                self.assertTrue(T.supports_expanded_effort(declared, key))
                self.assertEqual(T.apply_thinking({}, declared, key), expected)
                self.assertTrue(T.thinking_active(declared, key))

    def test_backend_rejections(self):
        profiles = [KIMI_K2, {**DEEPSEEK_CHAT, "model": "deepseek-chat"},
                    {"request_format": "claude", "model": "claude-sonnet-4-5"},
                    {"request_format": "gemini", "model": "gemini-2.5-pro"}]
        for profile in profiles:
            for key in ("xhigh", "max"):
                declared = {**profile, "reasoning_efforts": [key]}
                self.assertFalse(T.supports_expanded_effort(declared, key))
                with self.assertRaises(T.ThinkingConfigError):
                    T.apply_thinking({}, declared, key)
        self.assertFalse(T.supports_expanded_effort({"request_format": "gemini", "model": "gemini-4-pro", "reasoning_efforts": ["max"]}, "max"))

    def test_native_lowering_skips_unselected_expansion(self):
        profile = {"request_format": "claude", "model": "claude-opus-5-5", "reasoning_efforts": ["max"]}
        self.assertEqual(T.lower_effort_for_profile(profile, "max"), "high")


class ExpandedCapabilityApiTests(unittest.TestCase):
    def test_query_matches_runtime_gate_for_each_protocol(self):
        from naiba.app import NaibaChatApp
        profiles = [
            ({"request_format": "openai_chat", "model": "custom"}, ["xhigh", "max"]),
            ({"request_format": "codex_responses", "model": "custom"}, ["xhigh", "max"]),
            ({"request_format": "claude", "model": "claude-opus-5-5"}, ["xhigh", "max"]),
            ({"request_format": "gemini", "model": "gemini-4-pro"}, ["xhigh"]),
            ({"request_format": "gemini", "model": "gemini-2.5-pro"}, []),
            ({"request_format": "openai_chat", "kind": "local", "model": "custom"}, ["xhigh", "max"]),
        ]
        for profile, supported in profiles:
            for declared in ([], ["xhigh"], ["max"], ["xhigh", "max"]):
                with self.subTest(profile=profile, declared=declared):
                    class Config:
                        def profile(self, key):
                            return {**profile, "model_overrides": {profile["model"]: {"reasoning_efforts": declared}}}
                    app = object.__new__(NaibaChatApp)
                    app.config = Config()
                    result, status = app.api_reasoning_efforts("online:test", profile["model"])
                    self.assertEqual(status, 200)
                    self.assertEqual([x for x in result["options"] if x in ("xhigh", "max")], [x for x in declared if x in supported])


class ExpandedLocalEffortTests(unittest.TestCase):
    def test_local_formats_require_explicit_model_declaration(self):
        for fmt, field in (("ollama", "think"), ("lm_studio", "reasoning"),
                           ("llama_cpp", "reasoning_effort"), ("unsloth", "reasoning_effort"),
                           ("openai_chat", "reasoning_effort")):
            for key in ("xhigh", "max"):
                with self.subTest(fmt=fmt, key=key):
                    profile = {"request_format": fmt, "kind": "local", "model": "custom-local", "model_key": "local:test"}
                    self.assertFalse(T.supports_expanded_effort(profile, key))
                    with self.assertRaises(T.ThinkingConfigError):
                        T.apply_thinking({}, profile, key)
                    profile["reasoning_efforts"] = [key]
                    self.assertTrue(T.supports_expanded_effort(profile, key))
                    self.assertEqual(T.apply_thinking({}, profile, key), {field: key})
                    self.assertEqual(T.lower_effort_for_profile(profile, key), "high")

    def test_local_custom_mapping_preserved(self):
        profile = {"request_format": "ollama", "kind": "local", "reasoning_efforts": ["max"],
                   "thinking": {"format": "ollama", "efforts": {"high": "high", "max": True}}}
        self.assertEqual(T.apply_thinking({}, profile, "max"), {"think": True})


if __name__ == "__main__":
    unittest.main()
