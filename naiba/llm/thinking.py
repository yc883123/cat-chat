"""思考强度与输出上限的声明式预设层（把 if/else 与子串嗅探变成数据）。

背景
----
改造前「思考强度怎么落到 wire 字段」由 ``protocols._reasoning_params`` 的 6 条 if 分支 +
``_is_kimi_k3_profile`` 的模型名子串嗅探决定：中继改个名字就失效，网关用自有词汇
（``ultra`` / ``xhigh``）无从配置。更糟的是那条 if 链里藏着一个真 bug——``openai_chat``
分支只给 K3 开了特判，K2.x 落到最后一行「原样发 ``reasoning_effort``」，而同文件注释
自己写着「K2.x 收到 ``reasoning_effort`` 会 400」⇒ 对 Kimi K2 会话，把思考强度从默认
``auto`` 主动调到任意一档，首请求必然先 400 一次（能否自愈取决于 400 文案命中既有的
剥字段 fallback）。本模块把承载方式换成数据，那条 bug 随之消失。

三个面
------
- ``format``：这个协议族的思考字段在 wire 上**怎么拼**（挂 provider，因为同一网关方言固定）。
- ``efforts``：**界面档 → 真正发给 API 的值**，``None`` = 该档什么都不发。网关用自有
  词汇也能配，不必改代码发版。
- ``max_output_ceiling``：该端点**最多接受多长**输出（A0 拿它 clamp）。与模型卡已有的
  ``max_output_tokens``（=「用户想要多长」）**不是一回事**，别混。

三条纪律
--------
1. **声明 ≠ 选择**：预设只声明「这个端点允许选哪些档、线上怎么拼」，不替你选默认档。
2. **未声明的档位在发请求前就失败**（不是发出去等 400）。
3. **不跨适配器家族搬字段**。

命中规则与资格约束
------------------
**卡片手填 ``thinking`` > 模型名匹配的预设 > ``request_format`` 默认预设。**
模型名预设仅当其命中条件里的 ``request_format`` **同时满足**时才有资格——例如
``kimi-k3`` 模型走 ``codex_responses`` 中继时**不得**命中 ``kimi_k3``，须落到
``openai_codex``（保住「codex 不做 K3 特判、由中继按 OpenAI 方言翻译」的既有契约）。

与 A0 的关系
------------
预设表里的 ``max_output_ceiling`` 是 A0 取 ``ceiling`` 的**唯一来源**；而「auto 档能不能
填默认输出上限」需要**模型级证据**（本表的 ``match`` 含 ``deepseek`` / ``model_contains``
即为模型级），协议族预设命中**不构成**依据——否则 gpt-4o 这类不思考的模型每请求都会
「填 32768 → 400 → 剥字段重试」，而自愈只在单次请求内生效，是永久的白打一次 400 往返。
"""
from __future__ import annotations

import copy
from typing import Any

# 思考字段的 wire 方言（决定怎么拼，不决定值）。
THINKING_FORMAT_OPENAI = "openai"            # {"reasoning_effort": <值>}
THINKING_FORMAT_RESPONSES = "responses"      # {"reasoning": {"effort": <值>}}
THINKING_FORMAT_OLLAMA = "ollama"            # {"think": <值>}
THINKING_FORMAT_LM_STUDIO = "lm_studio"      # {"reasoning": <值>}
THINKING_FORMAT_DEEPSEEK = "deepseek"        # {"thinking": {"type": ...}, "reasoning_effort": ...}
THINKING_FORMAT_NONE = "none"                # 不发任何字段
THINKING_FORMATS = frozenset({
    THINKING_FORMAT_OPENAI,
    THINKING_FORMAT_RESPONSES,
    THINKING_FORMAT_OLLAMA,
    THINKING_FORMAT_LM_STUDIO,
    THINKING_FORMAT_DEEPSEEK,
    THINKING_FORMAT_NONE,
})

# 界面强度档（``auto`` 不是档位：它表示「不发字段、由模型自决」）。
THINKING_EFFORT_KEYS: tuple[str, ...] = ("off", "low", "medium", "high", "xhigh", "max")
EXPANDED_THINKING_EFFORT_KEYS: tuple[str, ...] = ("xhigh", "max")

# 所有可能出现在请求体里的思考字段名（降档时统一先剥再补）。
THINKING_WIRE_KEYS: tuple[str, ...] = ("reasoning_effort", "reasoning", "think", "thinking")

# llama.cpp / Unsloth 暴露的是 OpenAI Chat API，只是本地推理后端：wire 层统一成 openai_chat。
_OPENAI_CHAT_ALIASES = frozenset({"llama_cpp", "unsloth"})

_ALL_NULL_EFFORTS = {key: None for key in THINKING_EFFORT_KEYS}


class ThinkingConfigError(ValueError):
    """卡片 ``thinking`` 字段或档位声明不合法（发请求前就失败，不等上游 400）。"""


def normalize_request_format(value: Any) -> str:
    """把 provider 的 ``request_format`` 归一化成 wire 协议名。"""
    raw = str(value or "openai_chat").strip().lower()
    return "openai_chat" if raw in _OPENAI_CHAT_ALIASES else raw


def normalize_effort(value: Any) -> str:
    return str(value or "auto").strip().lower()


def is_deepseek_profile(profile: dict[str, Any]) -> bool:
    """是否 DeepSeek 方言画像（模型名或官方域名）。

    DeepSeek 的思考模式要求每一条重放的 assistant 消息带 ``reasoning_content``。
    思考开关/强度参数是否发送由预设行决定：``deepseek`` 行只覆盖已核实的
    ``deepseek-v4`` / ``deepseek-flash`` 模型族，历史模型落到 ``deepseek_legacy``
    全 null 行（仍不发任何字段）。
    """
    base_url = str(profile.get("base_url") or "").lower()
    model = str(profile.get("model") or "").lower()
    return "deepseek" in model or "deepseek.com" in base_url


def model_matches(patterns: Any, model: Any) -> bool:
    """模型名（小写子串）是否命中给定模式集合。"""
    value = str(model or "").lower()
    if not value:
        return False
    return any(str(pattern).lower() in value for pattern in (patterns or ()))


# ---------------------------------------------------------------------------
# 内置预设表（跟随代码既有事实，不凭空猜；「待实测」的项一律填 0 = 不注入）
# ---------------------------------------------------------------------------
THINKING_PRESETS: tuple[dict[str, Any], ...] = (
    {
        # DeepSeek Responses API 的 effort 取值：none/low/high/max。
        "id": "deepseek_codex",
        "format": THINKING_FORMAT_RESPONSES,
        "efforts": {"off": "none", "low": "low", "medium": "high", "high": "max"},
        "max_output_ceiling": 32768,
        "match": {"request_format": "codex_responses", "deepseek": True},
    },
    {
        # DeepSeek 思考模式（官方 Chat Completions 契约，2026-12 核对）：
        # thinking.type = enabled / disabled，reasoning_effort = low / high / max（默认 high）。
        # 只对已核实支持的模型族启用：4.x 与官方示例 deepseek-flash；历史模型/未经核实
        # 的名字继续落到下面全 null 的 legacy 行，避免「名字带 DeepSeek 就统一套参数」。
        # 界面 medium 与 high 同发 high 是本轮明确接受的合并；不把 high 升级为 max。
        "id": "deepseek",
        "format": THINKING_FORMAT_DEEPSEEK,
        "efforts": {
            "off": {"thinking": {"type": "disabled"}},
            "low": {"thinking": {"type": "enabled"}, "reasoning_effort": "low"},
            "medium": {"thinking": {"type": "enabled"}, "reasoning_effort": "high"},
            "high": {"thinking": {"type": "enabled"}, "reasoning_effort": "high"},
        },
        # ceiling 沿用既有 clamp（>393216 会被 DeepSeek 拒）。
        "max_output_ceiling": 393216,
        "match": {
            "request_format": "openai_chat",
            "deepseek": True,
            "model_contains": ("deepseek-v4", "deepseek-flash"),
        },
    },
    {
        # 未核实能力的历史 DeepSeek 模型/端点：不发任何思考字段（原有行为）。
        "id": "deepseek_legacy",
        "format": THINKING_FORMAT_NONE,
        "efforts": dict(_ALL_NULL_EFFORTS),
        "max_output_ceiling": 393216,
        "match": {"request_format": "openai_chat", "deepseek": True},
    },
    {
        # Kimi K3 官方方言：reasoning_effort 只认 low/high/max（默认 max），且思考永远开启、
        # 无法关闭——off 落到最低档 low 是最贴近的语义。
        "id": "kimi_k3",
        "format": THINKING_FORMAT_OPENAI,
        "efforts": {"off": "low", "low": "low", "medium": "high", "high": "max"},
        # 官方规格 max_completion_tokens 上限 1048576（1M 上下文模型）；
        # teynex 中继实测 1M 接受、10M 撞计费墙（按 max_tokens 预扣费）、int32 上限 500
        # 「max_tokens is invalid」。上限定协议口径 1048576，计费预扣属中继行为、非协议拒绝。
        "max_output_ceiling": 1048576,
        "match": {"request_format": "openai_chat", "model_contains": ("kimi-k3",)},
    },
    {
        # K2.x 用 thinking 参数、收到 reasoning_effort 会 400：并发任何字段（根因 6 的真 bug）。
        "id": "kimi_k2",
        "format": THINKING_FORMAT_NONE,
        "efforts": dict(_ALL_NULL_EFFORTS),
        "max_output_ceiling": 0,
        "match": {"request_format": "openai_chat", "model_contains": ("kimi-k2",)},
    },
    {
        # Ollama 支持布尔值以及 low/medium/high；保留用户选择的强度。
        "id": "ollama",
        "format": THINKING_FORMAT_OLLAMA,
        "efforts": {"off": False, "low": "low", "medium": "medium", "high": "high"},
        # 本地后端的上限由后端自己决定，不注入（0 = 不注入）。
        "max_output_ceiling": 0,
        "match": {"request_format": "ollama"},
    },
    {
        # LM Studio 原生 API 的 reasoning 支持 off/low/medium/high/on。
        "id": "lm_studio",
        "format": THINKING_FORMAT_LM_STUDIO,
        "efforts": {"off": "off", "low": "low", "medium": "medium", "high": "high"},
        "max_output_ceiling": 0,
        "match": {"request_format": "lm_studio"},
    },
    {
        # OpenAI Codex Responses：低/中/高三档。
        # （Kimi K3 无 Responses API；经中继走此格式时按 OpenAI 方言透传，由中继自行翻译，
        #  不做 K3 特判——资格约束保证 kimi-k3 + codex_responses 落到这一行。）
        "id": "openai_codex",
        "format": THINKING_FORMAT_RESPONSES,
        "efforts": {"off": None, "low": "low", "medium": "medium", "high": "high"},
        "max_output_ceiling": 32768,
        "match": {"request_format": "codex_responses"},
    },
    {
        # OpenAI 仅支持 low/medium/high；off 视为不启用（不发送字段）。
        # 位置放在模型级预设之后：否则 kimi_k3 / kimi_k2 / deepseek 会被它先命中。
        "id": "openai",
        "format": THINKING_FORMAT_OPENAI,
        "efforts": {"off": None, "low": "low", "medium": "medium", "high": "high"},
        "max_output_ceiling": 32768,
        "match": {"request_format": "openai_chat"},
    },
    {
        # Anthropic 的 max_tokens 是协议必填（4096 是兼容兜底），首期不发思考强度字段。
        "id": "claude",
        "format": THINKING_FORMAT_NONE,
        "efforts": dict(_ALL_NULL_EFFORTS),
        "max_output_ceiling": 8192,
        "match": {"request_format": "claude"},
    },
    {
        "id": "gemini",
        "format": THINKING_FORMAT_NONE,
        "efforts": dict(_ALL_NULL_EFFORTS),
        "max_output_ceiling": 8192,
        "match": {"request_format": "gemini"},
    },
)

_UNKNOWN_PRESET: dict[str, Any] = {
    "id": "unknown",
    "format": THINKING_FORMAT_NONE,
    "efforts": dict(_ALL_NULL_EFFORTS),
    "max_output_ceiling": 0,
    "source": "none",
    "match": {},
}


def _match_kind(match: dict[str, Any]) -> str:
    """命中条件是「模型级证据」还是「协议族预设」。"""
    if "deepseek" in match or "model_contains" in match:
        return "model"
    return "format"


def _matches(
    match: dict[str, Any],
    request_format: str,
    model: str,
    deepseek: bool,
) -> bool:
    wanted = str(match.get("request_format") or "")
    if wanted and wanted != request_format:
        return False
    if match.get("deepseek") and not deepseek:
        return False
    patterns = match.get("model_contains")
    if patterns and not model_matches(patterns, model):
        return False
    return True


def find_preset(
    request_format: str,
    *,
    model: Any = "",
    deepseek: bool = False,
    kimi_k3: bool = False,
    kimi_k2: bool = False,
) -> dict[str, Any]:
    """按「模型级优先、协议族兜底」命中预设（不含卡片覆盖）。

    ``kimi_k3`` / ``kimi_k2`` 是给旧调用点（``protocols._reasoning_params`` 的历史签名）
    用的显式模型级信号；新代码直接传 ``model`` 即可。
    """
    fmt = normalize_request_format(request_format)
    value = str(model or "").lower()
    if kimi_k3 and "kimi-k3" not in value:
        value = f"{value} kimi-k3".strip()
    if kimi_k2 and "kimi-k2" not in value:
        value = f"{value} kimi-k2".strip()
    for preset in THINKING_PRESETS:
        match = preset.get("match") or {}
        if _matches(match, fmt, value, deepseek):
            resolved = dict(preset)
            resolved["source"] = _match_kind(match)
            return resolved
    return dict(_UNKNOWN_PRESET)


def preset_model_patterns(preset_id: str) -> tuple[str, ...]:
    """某个预设的模型名模式（模型级证据的唯一来源，供协议层转发判定）。"""
    for preset in THINKING_PRESETS:
        if str(preset.get("id") or "") == preset_id:
            return tuple((preset.get("match") or {}).get("model_contains") or ())
    return ()


def _validate_efforts(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ThinkingConfigError("thinking.efforts 必须是「界面档 → 线上值」的对象")
    unknown = [key for key in raw if key not in THINKING_EFFORT_KEYS]
    if unknown:
        raise ThinkingConfigError(
            f"thinking.efforts 含未知档位 {'/'.join(sorted(unknown))}；"
            f"可用档位：{'/'.join(THINKING_EFFORT_KEYS)}"
        )
    efforts: dict[str, Any] = {}
    for key, value in raw.items():
        if value is not None and not isinstance(value, (str, bool, int, dict)):
            raise ThinkingConfigError(f"thinking.efforts.{key} 必须是字符串、整数、对象或 null")
        efforts[key] = copy.deepcopy(value) if isinstance(value, dict) else value
    return efforts


def _apply_card(preset: dict[str, Any], card: Any) -> dict[str, Any]:
    """把卡片 ``thinking`` 字段覆盖到预设上（三项全可选，不填就走内置预设）。"""
    if card is None or card == "":
        return preset
    if not isinstance(card, dict):
        raise ThinkingConfigError("provider 卡片的 thinking 必须是对象")
    resolved = dict(preset)
    declared_format = card.get("format")
    if declared_format not in (None, ""):
        fmt = str(declared_format).strip().lower()
        if fmt not in THINKING_FORMATS:
            raise ThinkingConfigError(
                f"thinking.format「{declared_format}」不是已知方言；"
                f"可用：{'/'.join(sorted(THINKING_FORMATS))}"
            )
        if card.get("efforts") in (None, ""):
            # 声明了方言却没给词表 ⇒ 直接判非法（这一项是「声明了就必须自洽」的硬要求）。
            raise ThinkingConfigError("thinking 声明了 format 就必须同时给出 efforts")
        resolved["format"] = fmt
    if card.get("efforts") not in (None, ""):
        resolved["efforts"] = _validate_efforts(card.get("efforts"))
    ceiling = card.get("max_output_ceiling")
    if ceiling not in (None, ""):
        try:
            value = int(ceiling)
        except (TypeError, ValueError):
            raise ThinkingConfigError("thinking.max_output_ceiling 必须是整数") from None
        if value < 0:
            raise ThinkingConfigError("thinking.max_output_ceiling 不能为负数（0 = 不注入）")
        resolved["max_output_ceiling"] = value
    resolved["source"] = "card"
    return resolved


def resolve_thinking(
    profile: dict[str, Any] | None,
    request_format: str | None = None,
) -> dict[str, Any]:
    """解析 provider 画像的思考预设（卡片手填 > 模型名 > request_format 默认）。"""
    data = profile if isinstance(profile, dict) else {}
    fmt = normalize_request_format(
        request_format if request_format is not None else data.get("request_format")
    )
    base = find_preset(
        fmt,
        model=data.get("model"),
        deepseek=is_deepseek_profile(data),
    )
    resolved = _apply_card(base, data.get("thinking"))
    extra = data.get("reasoning_efforts")
    declared = set(extra) if isinstance(extra, (list, tuple, set)) else set()
    efforts = dict(resolved.get("efforts") or {})
    for key in EXPANDED_THINKING_EFFORT_KEYS:
        if key not in declared:
            if efforts.get(key) is not None:
                efforts.pop(key, None)
            continue
        patch = expanded_effort_value(data, resolved, key)
        if patch is not None:
            efforts[key] = patch
            if resolved.get("source") != "card":
                resolved["source"] = "model"
        elif efforts.get(key) is not None:
            efforts.pop(key, None)
    resolved["efforts"] = efforts
    return resolved


def expanded_effort_value(profile: dict[str, Any], preset: dict[str, Any], key: str) -> Any:
    """用户确认模型能力后，按后端支持范围生成扩展档位的值。"""
    fmt = normalize_request_format(profile.get("request_format"))
    if _card_declares_dialect(profile):
        if fmt in {"gemini", "claude"}:
            return None
        return (preset.get("efforts") or {}).get(key)
    if fmt == "claude":
        rule = _claude_rule(profile.get("model"))
        return key if rule and rule.get("mode") in {"effort", "adaptive_effort"} else None
    if fmt == "gemini":
        rule = _gemini_rule(profile.get("model"))
        return key if rule and key in rule.get("levels", ()) else None
    if fmt in {"ollama", "lm_studio"}:
        return key
    if fmt not in {"openai_chat", "codex_responses"}:
        return None
    identity = preset.get("id")
    if identity in {"kimi_k2", "deepseek_legacy"}:
        return None
    if identity == "kimi_k3":
        return "max" if key == "max" else None
    if identity in {"deepseek", "deepseek_codex"}:
        value = "high" if key == "xhigh" else "max"
        return {"thinking": {"type": "enabled"}, "reasoning_effort": value} if identity == "deepseek" else value
    return key if preset.get("format") in {THINKING_FORMAT_OPENAI, THINKING_FORMAT_RESPONSES} else None


def supports_expanded_effort(profile: dict[str, Any], effort: Any) -> bool:
    key = normalize_effort(effort)
    return key in EXPANDED_THINKING_EFFORT_KEYS and (resolve_thinking(profile).get("efforts") or {}).get(key) is not None


def conversation_reasoning_effort(settings: dict, profile: dict) -> str:
    effort = str(settings.get('reasoning_effort') or '').strip().lower()
    if effort == 'auto':
        provider = str(profile.get('reasoning_effort') or '').strip().lower()
        return provider if provider in THINKING_EFFORT_KEYS else 'auto'
    if effort in THINKING_EFFORT_KEYS:
        return effort
    return 'medium' if settings.get('deep_reasoning_enabled') else 'off'


def thinking_payload(preset: dict[str, Any], effort: Any, *, strict: bool = True) -> dict[str, Any]:
    """把界面档映射成 wire 补丁（``auto`` / 未声明档位返回空对象）。

    ``strict=True`` 时，**界面上有这一档、预设却没声明**直接抛错（发请求前失败）；
    旧入口 ``protocols._reasoning_params`` 用 ``strict=False`` 保持既有容错语义。
    """
    key = normalize_effort(effort)
    if key not in THINKING_EFFORT_KEYS:
        # auto：不发任何强度字段，交由模型/网关自决。
        return {}
    efforts = preset.get("efforts") or {}
    if key not in efforts:
        if strict:
            raise ThinkingConfigError(
                f"该 API 的思考预设（{preset.get('id') or 'unknown'}）未声明「{key}」档，"
                "请改选其它档位或在卡片 thinking.efforts 里补上"
            )
        return {}
    value = efforts[key]
    if value is None:
        return {}
    fmt = str(preset.get("format") or THINKING_FORMAT_NONE)
    if fmt == THINKING_FORMAT_DEEPSEEK:
        # DeepSeek 的开关与强度是同一份补丁（dict 值），不能拆成两处拼。
        return copy.deepcopy(value) if isinstance(value, dict) else {}
    if not isinstance(value, (str, bool, int)):
        return {}
    if fmt == THINKING_FORMAT_OPENAI:
        return {"reasoning_effort": value}
    if fmt == THINKING_FORMAT_RESPONSES:
        return {"reasoning": {"effort": value}}
    if fmt == THINKING_FORMAT_OLLAMA:
        # bool 是有意义的值（off = False），不能按「假值即不发」处理。
        return {"think": value}
    if fmt == THINKING_FORMAT_LM_STUDIO:
        return {"reasoning": value}
    return {}


def strip_thinking_fields(payload: dict[str, Any]) -> dict[str, Any]:
    """剥掉请求体里已有的思考字段（降档重建负载时先剥再补，避免两种方言残留）。

    只清思考相关键：``generationConfig`` 的温度/输出上限、``output_config`` 的
    其他配置等同级字段原样保留。
    """
    cleaned = dict(payload)
    for key in THINKING_WIRE_KEYS:
        cleaned.pop(key, None)
    generation = cleaned.get("generationConfig")
    if isinstance(generation, dict):
        generation = dict(generation)
        generation.pop("thinkingConfig", None)
        if generation:
            cleaned["generationConfig"] = generation
        else:
            cleaned.pop("generationConfig", None)
    output_config = cleaned.get("output_config")
    if isinstance(output_config, dict):
        output_config = dict(output_config)
        output_config.pop("effort", None)
        if output_config:
            cleaned["output_config"] = output_config
        else:
            cleaned.pop("output_config", None)
    return cleaned


def lower_effort(preset: dict[str, Any], effort: Any) -> str:
    """**按词表声明顺序**下探一档；不可降（off/auto/单档/未知）时返回空串。

    「应用四档减一」的写死映射对只声明 low/high/max 的词表会降到不存在的档
    （例如 K3 的线上档位里没有 medium）。按 ``efforts`` 的**声明顺序**退就没有这个问题，
    同时保住既有语义：退到 ``off``（= 不发字段）不算「降档」，返回空串。

    线上值**实际相同**的相邻档位要跳过：DeepSeek Chat 的 medium 与 high 都发
    ``reasoning_effort=high``，把 high → medium 报成「已降低思考强度」是假的。
    """
    key = normalize_effort(effort)
    efforts = preset.get("efforts") or {}
    declared = [item for item in THINKING_EFFORT_KEYS if item in efforts]
    if key not in declared:
        return ""
    index = declared.index(key)
    if index == 0:
        return ""
    current_wire = thinking_payload(preset, key, strict=False)
    while index > 0:
        previous = declared[index - 1]
        if previous == "off":
            return ""
        previous_wire = thinking_payload(preset, previous, strict=False)
        if not previous_wire:
            # 该档不发任何字段（等同关闭思考/未声明）：按原语义到此为止。
            return ""
        if previous_wire != current_wire:
            return previous
        index -= 1
    return ""


def max_output_ceiling(preset: dict[str, Any]) -> int:
    try:
        return max(0, int(preset.get("max_output_ceiling") or 0))
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------------------
# 原生协议（Gemini / Claude）的思考参数
# ---------------------------------------------------------------------------
# 这两家的思考字段是**嵌套且有模型能力分支**的，不能像 OpenAI 方言那样只给一个
# 顶层键值。能力表按「官方文档 + 模型名族」声明；未核实的模型一律不发送任何
# 原生字段（保持修复前的行为），发前也不报错——旧会话的显式档位在支持的模型上
# 生效，在不支持的模型上维持原样。

# Gemini 经典 generateContent 的 generationConfig.thinkingConfig：
# 2.5 用 thinkingBudget（Flash/Lite 可 0 关闭，Pro 不能关闭），3 代起用 thinkingLevel。
_GEMINI_LEVEL_PREFERENCE: dict[str, tuple[str, ...]] = {
    "off": ("minimal", "low", "medium", "high"),
    "low": ("low", "minimal", "medium", "high"),
    "medium": ("medium", "high", "low", "minimal"),
    "high": ("high", "medium", "low", "minimal"),
    "xhigh": ("xhigh",),
}

# thinkingBudget 与 maxOutputTokens 共用同一份输出额度（官方：max_output_tokens
# 含思考 token，命中即 incomplete/截断）。显式档位请求若带输出上限，预算最多占
# 25%/50%/75%，给正文留余额；未带上限时按能力表原值发送。
_GEMINI_BUDGET_RATIOS = {"low": 0.25, "medium": 0.5, "high": 0.75}

_GEMINI_THINKING_RULES: tuple[dict[str, Any], ...] = (
    # Nano Banana Pro 固定高思考、不能调低，也不接受 thinkingConfig。
    {"patterns": ("gemini-3-pro-image", "nano-banana-pro"), "mode": "fixed"},
    # 2.5 Pro：128..32768，不能关闭；预算值取官方区间与默认动态上限（8192）。
    {
        "patterns": ("gemini-2.5-pro",),
        "mode": "budget",
        "budgets": {"off": 128, "low": 1024, "medium": 8192, "high": 32768},
    },
    # 2.5 Flash-Lite：0 可关闭，512..24576。
    {
        "patterns": ("gemini-2.5-flash-lite",),
        "mode": "budget",
        "budgets": {"off": 0, "low": 1024, "medium": 8192, "high": 24576},
    },
    # 2.5 Flash：0 可关闭，1..24576。
    {
        "patterns": ("gemini-2.5-flash",),
        "mode": "budget",
        "budgets": {"off": 0, "low": 1024, "medium": 8192, "high": 24576},
    },
    # 3 代只认 low/high 的版本（官方档位表）。
    {"patterns": ("gemini-3-pro-preview",), "mode": "levels", "levels": ("low", "high")},
    # 只认 minimal/high 的图像版。
    {
        "patterns": ("gemini-3.1-flash-lite-image",),
        "mode": "levels",
        "levels": ("minimal", "high"),
    },
    # 官方档位表里明确支持 minimal 的 3.x 系列（3.8-flash 只支持 low/medium/high，
    # 不能放进这一行，否则 off 会发出非法的 minimal）。
    {
        "patterns": (
            "gemini-3.6-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemini-3-flash-preview",
        ),
        "mode": "levels",
        "levels": ("minimal", "low", "medium", "high"),
    },
    # Gemini 4 的 xhigh 仍需具体模型勾选；3 系保留原有三档。
    {"patterns": ("gemini-4",), "mode": "levels", "levels": ("low", "medium", "high", "xhigh")},
    {"patterns": ("gemini-3",), "mode": "levels", "levels": ("low", "medium", "high")},
)

# Claude Messages API：
# - 5.x / Fable / Mythos：默认自适应思考，output_config.effort 是主控制；
# - 4.6~4.8：默认关闭，显式 thinking.type=adaptive 才开启，再配 effort；
# - 旧模型：只支持 thinking.type=enabled + budget_tokens（预算必须小于 max_tokens）。
# off 的处理按模型能力区分：能关的发 disabled/between_tools；不能关的退到最低 effort，
# 不发送非法值、也不声称已关闭。
_CLAUDE_MIN_THINKING_BUDGET = 1024

_CLAUDE_THINKING_RULES: tuple[dict[str, Any], ...] = (
    {
        "patterns": ("opus-5-5",),
        "mode": "effort",
        "off": {"output_config": {"effort": "low"}},
    },
    {
        "patterns": ("sonnet-5-5",),
        "mode": "effort",
        "off": {"thinking": {"type": "between_tools"}},
    },
    {
        "patterns": ("haiku-5-5",),
        "mode": "effort",
        "off": {"thinking": {"type": "disabled"}},
    },
    {
        "patterns": ("opus-5", "sonnet-5"),
        "mode": "effort",
        "off": {"thinking": {"type": "disabled"}},
    },
    {
        "patterns": ("fable", "mythos"),
        "mode": "effort",
        "off": {"output_config": {"effort": "low"}},
    },
    {
        "patterns": ("opus-4-8", "opus-4-7", "opus-4-6", "sonnet-4-6"),
        "mode": "adaptive_effort",
        "off": None,
    },
    {
        "patterns": (
            "opus-4-5",
            "sonnet-4-5",
            "haiku-4-5",
            "opus-4-1",
            "opus-4",
            "sonnet-4",
            "3-7-sonnet",
        ),
        "mode": "budget",
        "off": None,
    },
)


def _gemini_rule(model: Any) -> dict[str, Any] | None:
    for rule in _GEMINI_THINKING_RULES:
        if model_matches(rule.get("patterns"), model):
            return rule
    return None


def _claude_rule(model: Any) -> dict[str, Any] | None:
    for rule in _CLAUDE_THINKING_RULES:
        if model_matches(rule.get("patterns"), model):
            return rule
    return None


def _card_declares_dialect(profile: dict[str, Any]) -> bool:
    """卡片是否显式声明了思考方言/词表（只改上限不算）。"""
    card = profile.get("thinking")
    if not isinstance(card, dict):
        return False
    return card.get("format") not in (None, "") or card.get("efforts") not in (None, "")


def gemini_thinking_config(
    model: Any, effort: Any, *, max_tokens: int | None = None
) -> dict[str, Any]:
    """Gemini ``thinkingConfig``；不支持/auto/未核实模型返回空对象。"""
    key = normalize_effort(effort)
    if key not in THINKING_EFFORT_KEYS:
        return {}
    rule = _gemini_rule(model)
    if not rule:
        return {}
    mode = str(rule.get("mode") or "")
    if mode == "fixed":
        return {}
    if mode == "budget":
        value = (rule.get("budgets") or {}).get(key)
        if value is None:
            return {}
        budget = int(value)
        limit = int(max_tokens or 0)
        if limit > 0 and budget > 0:
            ratio = _GEMINI_BUDGET_RATIOS.get(key, 0.75)
            budget = min(budget, max(1, int(limit * ratio)))
        return {"thinkingBudget": budget}
    if mode == "levels":
        levels = tuple(rule.get("levels") or ())
        for candidate in _GEMINI_LEVEL_PREFERENCE.get(key, ()):
            if candidate in levels:
                return {"thinkingLevel": candidate}
    return {}


def claude_thinking_fields(
    model: Any,
    effort: Any,
    *,
    max_tokens: int | None = None,
    tool_continuation: bool = False,
) -> dict[str, Any]:
    """Claude 顶层思考字段（``thinking`` / ``output_config``）。

    ``tool_continuation``：当前请求正在续接一个带 tool_calls 的 assistant 轮。
    手动预算思考要求把带 signature 的 thinking 块原样回传，而本项目只保存正文；
    这类请求保持关闭，避免服务端拒绝或静默降级。自适应思考没有该限制。
    """
    key = normalize_effort(effort)
    if key not in THINKING_EFFORT_KEYS:
        return {}
    rule = _claude_rule(model)
    if not rule:
        return {}
    mode = str(rule.get("mode") or "")
    if mode in {"effort", "adaptive_effort"}:
        if key == "off":
            off = rule.get("off")
            return copy.deepcopy(off) if isinstance(off, dict) else {}
        patch: dict[str, Any] = {"output_config": {"effort": key}}
        if mode == "adaptive_effort":
            # 4.6~4.8 默认不思考：不显式 adaptive 就只是「不发强度」，档位不会生效。
            patch["thinking"] = {"type": "adaptive"}
        return patch
    if mode == "budget":
        if key == "off" or tool_continuation:
            return {}
        limit = int(max_tokens or 0)
        if limit <= _CLAUDE_MIN_THINKING_BUDGET:
            return {}
        ratios = {"low": 0.25, "medium": 0.5, "high": 0.75}
        if key not in ratios:
            return {}
        budget = int(limit * ratios[key])
        budget = min(max(_CLAUDE_MIN_THINKING_BUDGET, budget), limit - 1)
        return {"thinking": {"type": "enabled", "budget_tokens": budget}}
    return {}


def native_thinking_patch(
    profile: dict[str, Any] | None,
    effort: Any,
    *,
    max_tokens: int | None = None,
    tool_continuation: bool = False,
) -> dict[str, Any]:
    """Gemini / Claude 原生思考补丁（未支持/auto/卡片显式方言时为空对象）。"""
    data = profile if isinstance(profile, dict) else {}
    fmt = normalize_request_format(data.get("request_format"))
    if fmt not in {"gemini", "claude"}:
        return {}
    if _card_declares_dialect(data):
        return {}
    if fmt == "gemini":
        config = gemini_thinking_config(data.get("model"), effort, max_tokens=max_tokens)
        return {"thinkingConfig": config} if config else {}
    return claude_thinking_fields(
        data.get("model"), effort, max_tokens=max_tokens, tool_continuation=tool_continuation
    )


def apply_thinking(
    payload: dict[str, Any],
    profile: dict[str, Any] | None,
    effort: Any,
    *,
    max_tokens: int | None = None,
    tool_continuation: bool = False,
) -> dict[str, Any]:
    """把当前档位的思考配置合并进已构造的请求体（返回新 dict）。

    - OpenAI 方言 / DeepSeek：顶层字段补丁；
    - Gemini：只增/换 ``generationConfig.thinkingConfig``，温度、输出上限、工具保留；
    - Claude：增 ``thinking`` / ``output_config``；新思考配置与采样冲突时只移除
      ``temperature``（旧模型开启思考时 temperature 必须为 1，新模型拒绝非默认采样）。
    """
    data = profile if isinstance(profile, dict) else {}
    fmt = normalize_request_format(data.get("request_format"))
    merged = dict(payload)
    key = normalize_effort(effort)
    if key in EXPANDED_THINKING_EFFORT_KEYS and not supports_expanded_effort(data, key):
        raise ThinkingConfigError("当前模型未声明支持该思考强度，或接口尚不支持该档位")
    if fmt in {"gemini", "claude"}:
        native = native_thinking_patch(
            data, effort, max_tokens=max_tokens, tool_continuation=tool_continuation
        )
        if not native:
            return merged
        if fmt == "gemini":
            config = native.get("thinkingConfig")
            if not config:
                return merged
            generation = dict(merged.get("generationConfig") or {})
            generation["thinkingConfig"] = dict(config)
            merged["generationConfig"] = generation
            return merged
        merged.update(native)
        merged.pop("temperature", None)
        return merged
    merged.update(thinking_payload(resolve_thinking(data), effort, strict=True))
    return merged


def lower_effort_for_profile(
    profile: dict[str, Any] | None,
    effort: Any,
    *,
    max_tokens: int | None = None,
    tool_continuation: bool = False,
) -> str:
    """按画像下探一档（Gemini/Claude 原生走能力表，其余走预设词表）。"""
    data = profile if isinstance(profile, dict) else {}
    fmt = normalize_request_format(data.get("request_format"))
    key = normalize_effort(effort)
    if fmt not in {"gemini", "claude"}:
        return lower_effort(resolve_thinking(data), key)
    if key not in THINKING_EFFORT_KEYS:
        return ""
    if _card_declares_dialect(data):
        # 卡片显式方言不走原生能力表：没有可与之比较的原生线上值。
        return ""

    def wire(candidate: str) -> dict[str, Any]:
        if fmt == "gemini":
            return gemini_thinking_config(data.get("model"), candidate, max_tokens=max_tokens)
        return claude_thinking_fields(
            data.get("model"), candidate,
            max_tokens=max_tokens, tool_continuation=tool_continuation,
        )

    current = wire(key)
    if not current:
        return ""
    index = THINKING_EFFORT_KEYS.index(key)
    while index > 0:
        previous = THINKING_EFFORT_KEYS[index - 1]
        if previous == "off":
            return ""
        if previous in EXPANDED_THINKING_EFFORT_KEYS and not supports_expanded_effort(data, previous):
            index -= 1
            continue
        previous_wire = wire(previous)
        if not previous_wire:
            return ""
        if previous_wire != current:
            return previous
        index -= 1
    return ""


def thinking_active(
    profile: dict[str, Any] | None,
    effort: Any,
    *,
    preset: dict[str, Any] | None = None,
) -> bool:
    """现在这一次请求**是否确认会思考**（A0 只在这时填默认输出上限）。

    判据必须是**模型级**，不能是协议族级：
    - ``low`` / ``medium`` / ``high``：用户已明示要思考 ⇒ 填（端点不支持由既有 fallback 处理）；
    - ``off``：永不填；
    - ``auto``：**仅当模型级证据成立**才填——卡片显式配置了 ``thinking``，或命中的预设本身
      是模型级（``kimi-k3`` / DeepSeek 画像等已知思考模型）。协议族预设（``openai`` /
      ``openai_codex`` 默认命中）**不构成**依据：否则 gpt-4o / claude 系这类不思考的模型
      每请求都会完整重演「填 32768 → 400 → 剥字段 → 重试」，白打一次 400 往返、永久如此。
      模型级证据缺失 ⇒ 不填（宁可不兜底，也不换来每请求 400）。
    """
    data = profile if isinstance(profile, dict) else {}
    key = normalize_effort(effort)
    if key in {"low", "medium", "high"} or supports_expanded_effort(data, key):
        return True
    if key != "auto":
        return False
    if isinstance(data.get("thinking"), dict) and data.get("thinking"):
        return True
    resolved = preset if preset is not None else resolve_thinking(data)
    return str(resolved.get("source") or "") == "model"
