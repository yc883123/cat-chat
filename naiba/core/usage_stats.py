"""API 用量、费用计算和整理结算旁路。记录由 app 回调完成。

两条口径，**统计与圆环 deliberately 分家**：

- 上下文圆环继续用消息 ``metadata.usage`` 的「最后一次请求」口径
  （``SkillAgent._summarize_usage``，契约不动）——它回答的是「这一轮上下文有多大」；
- 用量统计（``usage_records`` 台账 + ``/api/usage/stats``）用本模块的
  ``tokens_from_summary``——它回答的是「这一轮一共烧了多少 token」，按
  ``requests_detail`` 逐次求和（Σ 全部模型请求）。长 agent 轮次里每次请求都会
  重新发送全部历史，逐次求和才是真实计费量；Σcached/Σinput 的命中率与
  「最后一次请求口径」不可比，所以这里不产出命中率（展示层自行按需计算）。

费用恒按**当前单价**计算、不落价格快照：用户事后补单价，历史用量也能追溯出
费用；改价后历史金额随新价重算（个人工具语义，维护说明 §五.6 已登记）。
"""

from __future__ import annotations

import logging
from typing import Any

from naiba.core.contracts import NETWORK_SEND_COUNT_KEY, RETRY_USAGE_KEY, UsageObservation

logger = logging.getLogger("naiba.usage")

# 单价语义：每百万 tokens 的价格。三个档位键与 provider.pricing 字段一一对应。
PRICING_KEYS = ("input_per_million", "cached_input_per_million", "output_per_million")
# 未显式设置币种时的默认符号（与前端默认值一致）。
DEFAULT_CURRENCY = "¥"

_TOKENS_SUM_KEYS = (
    "input_tokens",
    "cached_tokens",
    "output_tokens",
    "total_tokens",
    "requests",
)


def _non_negative_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _token_total(row: dict[str, Any]) -> int:
    return (_non_negative_int(row.get("total_tokens"))
            or _non_negative_int(row.get("input_tokens")) + _non_negative_int(row.get("output_tokens")))


def _count(value: Any) -> bool:
    return type(value) is int and value >= 0


def usage_model_key(profile: dict[str, Any]) -> str:
    provider_id = profile.get("id") or profile.get("provider_id")
    return str(profile.get("model_key") or (f"{profile.get('kind') or 'online'}:{provider_id}" if provider_id else ""))


def reported_usage(usage: Any) -> bool:
    return isinstance(usage, dict) and any(
        _count(usage.get(key)) for key in ("input_tokens", "output_tokens", "total_tokens", "cached_tokens", "reasoning_tokens")
    )


def cache_reported(usage: dict[str, Any]) -> bool:
    return usage.get("cache_reported") is not False and _count(usage.get("cached_tokens"))


def event_billing(event: Any) -> dict[str, Any] | None:
    """同一事件的新累计账本优先；旧事件只接受可结算的累计明细或顶层值。"""
    if not isinstance(event, dict) or event.get("type") not in ("usage", "usage_observation"):
        return None
    billing = event.get("billing")
    if (reported_usage(billing) and _count(billing.get("requests")) and billing["requests"] > 0
            and isinstance(billing.get("detail"), dict)):
        return billing
    usage = event.get("usage")
    if event["type"] != "usage" or not isinstance(usage, dict) or usage.get("context_estimated"):
        return None
    details = usage.get("requests_detail")
    if details:
        return usage if isinstance(details, list) and all(reported_usage(item) for item in details) else None
    if reported_usage(usage) and any(_non_negative_int(usage.get(key)) for key in _TOKENS_SUM_KEYS):
        return usage
    return None


class UsageMeter:
    """一个 run 或整理操作的常量大小累计快照；不保存逐次正文、端点或错误。"""

    def __init__(self) -> None:
        self.tokens = dict.fromkeys(_TOKENS_SUM_KEYS, 0)
        self.detail = dict.fromkeys(("usage_reported", "usage_unreported", "cache_unreported",
                                     "failed_requests", "network_unobserved"), 0)

    def add(self, usage: Any, diagnostics: Any, *, failed: bool) -> dict[str, Any] | None:
        diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
        sends = diagnostics.get(NETWORK_SEND_COUNT_KEY)
        retries = diagnostics.get(RETRY_USAGE_KEY)
        reports = [row for row in retries if reported_usage(row)] if isinstance(retries, list) else []
        if reported_usage(usage):
            reports.append(usage)
        if (_count(sends) and not sends) or (not reports and not _count(sends)):
            return None  # 门禁拒发、发送前失败或根本没有观测来源。
        self.tokens["requests"] += 1
        detail = self.detail
        detail["failed_requests"] += int(failed)
        if _count(sends):
            detail[NETWORK_SEND_COUNT_KEY] = detail.get(NETWORK_SEND_COUNT_KEY, 0) + sends
            detail["network_retries"] = detail.get("network_retries", 0) + max(0, sends - 1)
            detail["usage_unreported"] += max(0, sends - len(reports))
        else:
            detail["network_unobserved"] += 1
        for row in reports:
            detail["usage_reported"] += 1
            detail["cache_unreported"] += int(not cache_reported(row))
            if _count(row.get("reasoning_tokens")):
                detail["reasoning_tokens"] = detail.get("reasoning_tokens", 0) + row["reasoning_tokens"]
            for key in ("input_tokens", "output_tokens"):
                self.tokens[key] += _non_negative_int(row.get(key))
            if cache_reported(row):
                self.tokens["cached_tokens"] += row["cached_tokens"]
            self.tokens["total_tokens"] += _token_total(row)
        return {**self.tokens, "detail": dict(detail)}


def compaction_billing(attempts: list[UsageObservation]) -> dict[str, Any] | None:
    meter = UsageMeter()
    result = None
    for attempt in attempts:
        # 此处的 input_tokens 是发送前的估算，只有 actual_input_tokens 来自供应商。
        usage = {**attempt, "input_tokens": attempt.get("actual_input_tokens")}
        failed = attempt.get("reason") not in ("accepted", "completed", "success", "ok", None, "")
        result = meter.add(usage, attempt, failed=failed) or result
    return result


def record_compaction_usage(app: Any, *, conversation_id: str, profile: dict[str, Any],
                            attempts: list[UsageObservation], run_id: str = "", operation_id: str = "",
                            generator: str = "summary") -> None:
    """同一操作以同一 operation_id 传累计 attempts 重记。旁路失败不能中断摘要。"""
    recorder = getattr(app, "record_compaction_usage", None)
    if callable(recorder):
        try:
            recorder(conversation_id=conversation_id, profile=profile, attempts=attempts,
                     run_id=run_id, operation_id=operation_id, generator=generator)
        except Exception as exc:
            logger.warning("整理用量未记录（%s）", type(exc).__name__)


def tokens_from_summary(summary: Any) -> dict[str, int]:
    """从一轮的 usage 汇总算「Σ 全部请求」口径的 token 数。

    优先用 ``requests_detail`` 逐次求和（每次请求一条记录）；旧数据没有明细时
    退化为把顶层值当单次请求——顶层是**最后一次请求**口径（见模块 docstring），
    只作兼容降级，不等于真实累计。``requests`` 优先取顶层（它本来就是计数）
    明细存在时取明细条数。
    """
    result = {key: 0 for key in _TOKENS_SUM_KEYS}
    result["uncached_tokens"] = 0
    if not isinstance(summary, dict):
        return result
    details = summary.get("requests_detail")
    if isinstance(details, list) and details:
        for key in _TOKENS_SUM_KEYS:
            if key == "requests":
                result[key] = len(details)
                continue
            if key == "total_tokens":
                result[key] = sum(_token_total(item) for item in details if isinstance(item, dict))
                continue
            result[key] = sum(
                _non_negative_int(item.get(key)) for item in details if isinstance(item, dict)
            )
    else:
        for key in _TOKENS_SUM_KEYS:
            result[key] = _non_negative_int(summary.get(key))
        result["total_tokens"] = result["total_tokens"] or result["input_tokens"] + result["output_tokens"]
    result["uncached_tokens"] = max(0, result["input_tokens"] - result["cached_tokens"])
    return result


def _pricing_value(pricing: dict[str, Any], key: str) -> float:
    try:
        value = float(pricing.get(key) or 0)
    except (TypeError, ValueError):
        return 0.0
    return value if value > 0 else 0.0


def cost_for(tokens: dict[str, Any], pricing: Any) -> dict[str, Any] | None:
    """按三档单价算费用；``pricing`` 缺失/三档全空返回 None（未定价，不计入费用）。

    计费口径：``未命中输入/1e6×输入单价 + 缓存命中/1e6×命中单价 + 输出/1e6×输出单价``。
    输入 ``tokens`` 至少要有 ``input_tokens`` / ``cached_tokens`` / ``output_tokens``
    （``tokens_from_summary`` 的输出即满足）。金额保留 6 位小数，避免百万级 token
    的小单价被 2 位小数抹平；展示层自行决定四舍五入位数。
    """
    if not isinstance(pricing, dict):
        return None
    prices = {key: _pricing_value(pricing, key) for key in PRICING_KEYS}
    if not any(prices.values()):
        return None
    input_tokens = _non_negative_int(tokens.get("input_tokens"))
    cached_tokens = min(_non_negative_int(tokens.get("cached_tokens")), input_tokens)
    uncached_tokens = max(0, input_tokens - cached_tokens)
    output_tokens = _non_negative_int(tokens.get("output_tokens"))
    amount = (
        uncached_tokens / 1_000_000 * prices["input_per_million"]
        + cached_tokens / 1_000_000 * prices["cached_input_per_million"]
        + output_tokens / 1_000_000 * prices["output_per_million"]
    )
    currency = str(pricing.get("currency") or DEFAULT_CURRENCY).strip() or DEFAULT_CURRENCY
    return {"amount": round(amount, 6), "currency": currency}
