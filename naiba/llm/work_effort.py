"""Per-request reasoning for workbench model references, without editing provider settings."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from naiba.core.contracts import WORK_EFFORT_CHOICES, WORK_EFFORT_KEY
from naiba.llm.thinking import resolve_thinking


def selectable_efforts(preset: dict) -> list[str]:
    declared = preset.get("efforts") or {}
    return ["auto", "off", *(key for key in WORK_EFFORT_CHOICES[2:]
                            if key in declared and (key not in ("xhigh", "max") or declared[key] is not None))]


def checked_choice(raw: Any) -> str:
    if not isinstance(raw, str) or raw not in WORK_EFFORT_CHOICES:
        raise ValueError("请选择有效的思考强度")
    return raw


def for_profile(profile: dict, choice: str, *, follow: bool = False) -> str:
    effort = checked_choice(choice)
    if follow and effort == "auto":
        effort = checked_choice(profile.get(WORK_EFFORT_KEY) or "auto")
    if effort not in selectable_efforts(resolve_thinking(profile)):
        raise ValueError(f"当前模型不支持思考强度 {effort}，请重新选择")
    return effort


def freeze_effort(config: Any, ref: dict, model: dict | None = None) -> dict[str, str]:
    """Only new clients send a choice. Resolve auto once, before queuing any steps."""
    if WORK_EFFORT_KEY not in ref:
        return {}
    from naiba.config import apply_model_override
    source = model or ref
    profile = apply_model_override(config.profile(source.get("model_key", "")), source.get("model_name", ""))
    return {WORK_EFFORT_KEY: for_profile(profile, ref[WORK_EFFORT_KEY], follow=True)}


def apply_frozen(profile: dict, ref: dict) -> dict:
    if WORK_EFFORT_KEY not in ref:
        return profile
    return {**profile, WORK_EFFORT_KEY: for_profile(profile, ref[WORK_EFFORT_KEY])}


# A Skill, segmented draft or retry can issue several requests. Observe only
# the sent setting, never the request body, and never share state across workers.
_observer: ContextVar[list[str] | None] = ContextVar("work_efforts", default=None)


@contextmanager
def capture_efforts():
    levels: list[str] = []
    token = _observer.set(levels)
    try:
        yield levels
    finally:
        _observer.reset(token)


def record_request_effort(payload: dict, selected: str) -> None:
    levels = _observer.get()
    if levels is None:
        return
    reasoning = payload.get("reasoning")
    thinking = payload.get("thinking") or {}
    wire = payload.get(WORK_EFFORT_KEY)
    if isinstance(reasoning, dict):
        wire = reasoning.get("effort", wire)
    elif isinstance(reasoning, str):
        wire = reasoning
    if isinstance(payload.get("output_config"), dict):
        wire = payload["output_config"].get("effort", wire)
    if wire in WORK_EFFORT_CHOICES:
        level = wire
    elif wire == "none" or (isinstance(thinking, dict) and thinking.get("type") == "disabled"):
        level = "off"
    elif not any(k in payload for k in ("think", "thinking", "reasoning", WORK_EFFORT_KEY, "output_config")) and not (payload.get("generationConfig") or {}).get("thinkingConfig"):
        level = "auto"
    else:
        level = selected if selected in WORK_EFFORT_CHOICES else "auto"
    if level not in levels:
        levels.append(level)
