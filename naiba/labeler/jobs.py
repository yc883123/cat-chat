"""打标任务管理：提交 / 查询 / 取消 / 继续未完成 / 启动恢复。

提交契约（服务端权威）：
- ``image_refs`` 只接受受管 uploads 里经校验的真实图片（见 ``labeler/images.py``）；
- ``config`` 走白名单，未知字段直接 400；不接受客户端 ``provider_info`` / API Key /
  任意 ``base_url``；
- 提交时校验模型配置可解析（供应商存在、模型名非空），把非秘密配置快照写进任务 JSON；
  云端与本地 provider 都允许（本地后端由 runtime 的全局执行锁串行化）；
  重试沿用同一快照，profile 被删/凭证失效时明确失败，不静默换模型。

恢复契约：
- 启动时活跃任务 → ``interrupted``；DB 里 ``running`` 的逐图项 → ``uncertain``
  （请求已发出但结果没落库，可能已计费）。
- 「继续未完成」总是**新建任务**并记录 ``source_task_id``；成功项不重复调用。
- 「重试失败」在原任务中只重置失败项，保留整批结果与导出范围。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from naiba.core.contracts import LABELER_SUPERVISION_RULES_KEY, WORK_EFFORT_KEY, WORK_USED_EFFORTS_KEY
from naiba.llm.work_effort import for_profile
from naiba.llm.profiles import resolve_profile_with_override
from naiba.labeler import LABELER_ACTIVE_STATUSES, LABELER_RESUMABLE_STATUSES
from naiba.labeler.engines import DEFAULT_ENGINE, ENGINE_IDS
from naiba.labeler.gate import MAX_WORKERS
from naiba.labeler.images import stable_item_id, validate_image_refs
from naiba.labeler.presets import DEFAULT_PRESET, PRESET_IDS, canonical_preset_id
from naiba.labeler.runner import DEFAULT_CONCURRENCY, VALIDATED_CONCURRENCY
from naiba.labeler.supervisor import SUPERVISION_PROMPT_VERSION, freeze_supervision_rules

VALID_OUTPUT_MODES = ("keywords", "phrases", "description", "both")
# 输出语言：mixed = 标签英文 + 描述中文（历史默认）；zh / en = 标签与描述统一语言。
VALID_LANGUAGES = ("mixed", "zh", "en")
ALLOWED_CONFIG_KEYS = frozenset({
    "engine", "output_mode", "language", "preset", "model_key", "model_name", WORK_EFFORT_KEY,
    "confidence_threshold", "max_tags", "custom_prompt", "subject_filter",
    "concurrency", "retry_limit", "timeout_seconds", "prompt_version",
    "trigger_word", "system_prompt", "skill_id", "write_txt",
    # 自定义打标并发监督档：开关 + 有序打标员槽位 + 监督员。
    # supervisor_version 只随快照回读（继续任务），提交时服务端会覆盖成当前版本。
    "concurrency_enabled", "workers", "supervisor", "supervisor_version",
})
# 只进指纹的「影响结果」字段：换并发/重试次数/超时不该改变结果身份。
# trigger_word 进指纹，但「关闭」时按缺省处理（config_fingerprint 里归一化），
# 这样默认关闭的配置与旧任务指纹一致，已有标注照常复用、不重复计费。
# system_prompt（自定义打标档）同理：缺省/空串按缺省处理，预设档指纹不变。
# skill_id/skill_revision（chat 引擎档）同理：skill_revision 由服务端对 Skill 目录
# 内容算摘要（防客户端谎报），Skill 内容变更后指纹变、旧标注不再复用。
FINGERPRINT_KEYS = (
    "engine", "output_mode", "language", "preset", "model_key", "model_name", WORK_EFFORT_KEY,
    "confidence_threshold", "max_tags", "custom_prompt", "subject_filter", "prompt_version",
    "trigger_word", "system_prompt", "skill_id", "skill_revision",
    # 并发监督档的结果身份：打标员集合、监督模型与版本化监督策略都会改变正式
    # 输出，必须进指纹；关闭并发时这些字段一律弹出，旧指纹逐字节不变。
    "workers", "supervisor", "supervisor_version", LABELER_SUPERVISION_RULES_KEY, "write_txt",
)
VALID_STRENGTHS = ("low", "medium", "high")
MAX_CUSTOM_PROMPT = 2000
MAX_TRIGGER_WORD = 200


class LabelerTaskError(ValueError):
    """任务操作非法（参数/状态）。"""


def _skill_revision(app: Any, skill_id: str) -> str:
    """Hash complete labeler-relevant Skill content for reuse identity.

    Paths come only from the selected catalog entry. Files are constrained to its
    root and follow skill_bundle's visible-file policy, but are hashed in full.
    """
    try:
        payload = app.catalog.skill_bundle(skill_id)
        row = next(
            item for item in app.catalog.scan()
            if str(item.get("id") or "") == str(skill_id or "").strip()
        )
        root = Path(row["root"]).expanduser().resolve()
    except (ValueError, OSError, AttributeError, StopIteration, KeyError) as exc:
        raise LabelerTaskError(f"Skill 读取失败：{exc}") from exc

    digest = hashlib.sha256()
    for entry in payload.get("files") or []:
        relative = str(entry.get("path") or "")
        if not relative:
            continue
        path = root / relative
        try:
            cursor = root
            has_symlink = False
            for part in Path(relative).parts:
                cursor /= part
                if cursor.is_symlink():
                    has_symlink = True
                    break
            if has_symlink:
                continue
            resolved = path.resolve(strict=True)
            rel = resolved.relative_to(root)
            if any(part.startswith(".") for part in rel.parts):
                continue
            with resolved.open("rb") as handle:
                content = handle.read()
        except (OSError, ValueError):
            continue
        if b"\x00" in content[:8192]:
            continue
        digest.update(rel.as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(content)
        digest.update(b"\0")
    for name in payload.get("script_names") or []:
        digest.update(f"script:{name}".encode("utf-8"))
    return digest.hexdigest()[:16]


def _normalize_subject_filter(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {"enabled": False, "keywords": [], "strength": "medium"}
    if not isinstance(raw, dict):
        raise LabelerTaskError("subject_filter 必须是对象")
    unknown = set(raw) - {"enabled", "keywords", "strength"}
    if unknown:
        names = ", ".join(sorted(map(str, unknown)))
        raise LabelerTaskError(f"subject_filter 包含不支持的字段：{names}")
    enabled = bool(raw.get("enabled"))
    keywords_raw = raw.get("keywords") or []
    if not isinstance(keywords_raw, list):
        raise LabelerTaskError("subject_filter.keywords 必须是数组")
    keywords = [str(word).strip()[:80] for word in keywords_raw if str(word).strip()][:200]
    strength = str(raw.get("strength") or "medium").strip()
    if strength not in VALID_STRENGTHS:
        raise LabelerTaskError(f"subject_filter.strength 非法：{strength}")
    return {"enabled": enabled, "keywords": keywords, "strength": strength}


def _normalize_trigger_word(raw: Any) -> dict[str, Any]:
    """触发词前缀：用户明确指定的字符串，不进模型提示词、只加在结果最前。

    空白折叠成单空格、换行全部抹掉：逐图 caption 是一行文本，触发词带换行会
    破坏「图片同名 txt 一图一文件」的约定。启用但没填内容直接拒（前端同样拦截）。
    """
    if raw is None:
        return {"enabled": False, "value": ""}
    if not isinstance(raw, dict):
        raise LabelerTaskError("trigger_word 必须是对象")
    unknown = set(raw) - {"enabled", "value"}
    if unknown:
        names = ", ".join(sorted(map(str, unknown)))
        raise LabelerTaskError(f"trigger_word 包含不支持的字段：{names}")
    enabled = bool(raw.get("enabled"))
    value = re.sub(r"\s+", " ", str(raw.get("value") or "")).strip()[:MAX_TRIGGER_WORD]
    if enabled and not value:
        raise LabelerTaskError("启用触发词后需要填写触发词内容")
    return {"enabled": enabled, "value": value}


def _model_ref(app: Any, raw: Any, *, label: str, frozen: bool = False) -> dict[str, str]:
    """校验一个「供应商 + 模型」引用：字段白名单、profile 有效、必须在线。

    客户端只能给非秘密标识；API Key / base_url / profile 内容一律不收。
    本地 profile 明确拒绝（并发档不能挤占全局本地执行锁）。
    """
    if not isinstance(raw, dict):
        raise LabelerTaskError(f"{label}必须是包含 model_key 与 model_name 的对象")
    unknown = set(raw) - {"model_key", "model_name", WORK_EFFORT_KEY}
    if unknown:
        names = ", ".join(sorted(map(str, unknown)))
        raise LabelerTaskError(f"{label}包含不支持的字段：{names}")
    model_key = str(raw.get("model_key") or "").strip()[:256]
    model_name = str(raw.get("model_name") or "").strip()[:256]
    if not model_key or not model_name:
        raise LabelerTaskError(f"{label}要先选择模型配置与模型")
    try:
        base = app.config.profile(model_key)
    except (ValueError, KeyError) as exc:
        raise LabelerTaskError(f"{label}的模型配置不可用：{exc}") from exc
    if str(base.get("kind") or "").strip().lower() == "local":
        raise LabelerTaskError(
            f"{label}选的是本地模型：并发打标只支持在线 API 供应商，"
            "请换在线模型或关闭并发打标"
        )
    result = {"model_key": model_key, "model_name": model_name}
    try:
        profile = resolve_profile_with_override(app.config, model_key, model_name)
        if WORK_EFFORT_KEY in raw:
            result[WORK_EFFORT_KEY] = for_profile(profile, raw[WORK_EFFORT_KEY], follow=not frozen)
    except (ValueError, KeyError) as exc:
        raise LabelerTaskError(f"{label}的模型配置不可用：{exc}") from exc
    return result


def _normalize_worker_slots(app: Any, raw: Any, *, frozen: bool = False) -> list[dict[str, str]]:
    """有序打标员槽位：1–9 个，允许重复选同一供应商/模型。"""
    if not isinstance(raw, list):
        raise LabelerTaskError("workers 必须是数组")
    if not raw:
        raise LabelerTaskError("开启并发打标后至少要配置 1 个打标员槽位")
    if len(raw) > MAX_WORKERS:
        raise LabelerTaskError(f"打标员槽位最多 {MAX_WORKERS} 个")
    return [
        _model_ref(app, row, label=f"第 {index + 1} 个打标员槽位", frozen=frozen)
        for index, row in enumerate(raw)
    ]


def normalize_config(app: Any, raw: Any, *, allow_legacy_language: bool = False, frozen: bool = False) -> dict[str, Any]:
    """白名单校验并归一化 config；顺带校验模型 profile（不落任何密钥）。

    ``allow_legacy_language``：继续/恢复旧任务时放行「英文标签 + 中文描述（mixed）+
    非标签加自然语言」的历史组合——新任务不允许提交这种组合，但老配置必须原样执行。
    """
    if not isinstance(raw, dict):
        raise LabelerTaskError("config 必须是对象")
    unknown = set(raw) - ALLOWED_CONFIG_KEYS
    if unknown:
        names = ", ".join(sorted(map(str, unknown)))
        raise LabelerTaskError(f"config 包含不支持的字段：{names}")
    engine = str(raw.get("engine") or DEFAULT_ENGINE).strip() or DEFAULT_ENGINE
    if engine not in ENGINE_IDS:
        raise LabelerTaskError(f"未知的打标引擎：{engine}")
    # chat 引擎：Skill 即规则。skill_revision 由服务端对 Skill 目录内容算摘要，
    # 客户端只报 skill_id；手输提示词/输出形式/输出语言在对话档不生效（Skill 决定）。
    skill_id = str(raw.get("skill_id") or "").strip()[:160]
    skill_revision = ""
    if engine == "chat":
        if not skill_id:
            raise LabelerTaskError("对话引擎（Skill 打标）要先选择 Skill")
        skill_revision = _skill_revision(app, skill_id)
    # chat 引擎可同时携带手写 Agent system prompt 与完整 Skill。
    system_prompt = ""
    if raw.get("system_prompt") is not None:
        system_prompt = str(raw.get("system_prompt")).strip()
        if not system_prompt and engine != "chat":
            raise LabelerTaskError("自定义打标必须填写系统提示词")
    output_mode = str(raw.get("output_mode") or "keywords").strip()
    if output_mode == "auto" and not system_prompt and engine != "chat":
        raise LabelerTaskError("output_mode=auto（以提示词为准）只在自定义打标下可用")
    if output_mode not in VALID_OUTPUT_MODES and output_mode != "auto":
        raise LabelerTaskError("output_mode 必须是 keywords / phrases / description / both")
    language = str(raw.get("language") or "mixed").strip().lower()
    if language == "auto" and not system_prompt and engine != "chat":
        raise LabelerTaskError("language=auto（以提示词为准）只在自定义打标下可用")
    if language not in VALID_LANGUAGES and language != "auto":
        raise LabelerTaskError("language 必须是 mixed / zh / en")
    if language == "mixed" and output_mode not in ("both", "auto") and not allow_legacy_language \
            and engine != "chat":
        raise LabelerTaskError(
            "输出语言与输出形式不匹配：「英文标签 + 中文描述」只在「标签 + 自然语言」下可选"
        )
    # 旧任务里的 concept_lora 先映射成 action_lora 再校验，续跑不会因改名被挡。
    preset = canonical_preset_id(raw.get("preset")) or DEFAULT_PRESET
    if preset not in PRESET_IDS:
        raise LabelerTaskError(f"未知的打标侧重：{preset}")
    model_key = str(raw.get("model_key") or "").strip()[:256]
    model_name = str(raw.get("model_name") or "").strip()[:256]
    # 并发监督档只对自定义打标开放（预设档与旧任务不传这些键，行为不变）。
    is_custom = engine == "chat" or bool(system_prompt)
    concurrency_enabled = bool(raw.get("concurrency_enabled"))
    if not concurrency_enabled and (raw.get("workers") is not None
                                    or raw.get("supervisor") is not None):
        raise LabelerTaskError("未开启并发打标时不要提交打标员或监督员配置")
    workers: list[dict[str, str]] = []
    supervisor: dict[str, str] = {}
    effort = {}
    if concurrency_enabled:
        if not is_custom:
            raise LabelerTaskError("并发打标只在自定义打标下可用")
        workers = _normalize_worker_slots(app, raw.get("workers"), frozen=frozen)
        if raw.get("supervisor") is None:
            raise LabelerTaskError("开启并发打标后要选择监督员模型")
        supervisor = _model_ref(app, raw.get("supervisor"), label="监督员", frozen=frozen)
        # 顶层 model_key/model_name 是历史展示字段：并发档固定取第一个槽位，
        # 不让客户端构造「顶层模型」与「槽位模型」不一致的快照。
        model_key = workers[0]["model_key"]
        model_name = workers[0]["model_name"]
    else:
        if not model_key or not model_name:
            raise LabelerTaskError("请先选择模型配置与模型")
        try:
            # 只校验配置能解析（供应商存在、模型名非空）；云端与本地后端都允许，
            # 本地后端由 runtime 自己的全局执行锁串行化。
            profile = resolve_profile_with_override(app.config, model_key, model_name)
            if WORK_EFFORT_KEY in raw:
                effort[WORK_EFFORT_KEY] = for_profile(profile, raw[WORK_EFFORT_KEY], follow=not frozen)
        except (ValueError, KeyError) as exc:
            raise LabelerTaskError(f"模型配置不可用：{exc}") from exc
    try:
        confidence = float(raw.get("confidence_threshold", 0.35))
    except (TypeError, ValueError):
        raise LabelerTaskError("confidence_threshold 必须是数字") from None
    if not 0.0 <= confidence <= 1.0:
        raise LabelerTaskError("confidence_threshold 必须在 0 到 1 之间")
    try:
        max_tags = int(raw.get("max_tags", 24))
        retry_limit = int(raw.get("retry_limit", 2))
        timeout_seconds = int(raw.get("timeout_seconds", 90))
        concurrency = int(raw.get("concurrency", DEFAULT_CONCURRENCY))
        prompt_version = int(raw.get("prompt_version", 2))
    except (TypeError, ValueError):
        raise LabelerTaskError("max_tags / retry_limit / timeout_seconds / concurrency 必须是整数") from None
    if not 1 <= max_tags <= 64:
        raise LabelerTaskError("max_tags 必须在 1 到 64 之间")
    if not 0 <= retry_limit <= 5:
        raise LabelerTaskError("retry_limit 必须在 0 到 5 之间")
    if not 15 <= timeout_seconds <= 600:
        raise LabelerTaskError("timeout_seconds 必须在 15 到 600 之间")
    if concurrency_enabled:
        # 槽位数就是打标最大同时处理图片数（1–9），由服务端按 workers 长度定，
        # 不采信客户端另填的 concurrency。
        concurrency = len(workers)
    elif concurrency not in VALIDATED_CONCURRENCY:
        raise LabelerTaskError(
            "当前只开放同时处理 1 张图片；要多张并发请在自定义打标里开启「并发打标」"
        )
    custom_prompt = str(raw.get("custom_prompt") or "").strip()[:MAX_CUSTOM_PROMPT]
    config = {
        "engine": engine,
        "output_mode": output_mode,
        "language": language,
        "preset": preset,
        "model_key": model_key,
        "model_name": model_name,
        **effort,
        "confidence_threshold": round(confidence, 3),
        "max_tags": max_tags,
        "custom_prompt": custom_prompt,
        "subject_filter": _normalize_subject_filter(raw.get("subject_filter")),
        "trigger_word": _normalize_trigger_word(raw.get("trigger_word")),
        # 串行 TXT 开关保持原复用口径；并发档还要审核最终 TXT，须进入结果身份。
        "write_txt": bool(raw.get("write_txt")),
        "concurrency": concurrency,
        "retry_limit": retry_limit,
        "timeout_seconds": timeout_seconds,
        "prompt_version": prompt_version,
    }
    if concurrency_enabled:
        config["concurrency_enabled"] = True
        config["workers"] = workers
        config["supervisor"] = supervisor
        # 监督策略版本由服务端定：客户端既不能伪造也不能在继续任务时悄悄换策略。
        config["supervisor_version"] = SUPERVISION_PROMPT_VERSION
    # 预设档空提示词省键；chat 可同时保存手写 system prompt 与 Skill 快照。
    if system_prompt:
        config["system_prompt"] = system_prompt
    if engine == "chat":
        config["skill_id"] = skill_id
        config["skill_revision"] = skill_revision
    if concurrency_enabled:
        try:
            config[LABELER_SUPERVISION_RULES_KEY] = freeze_supervision_rules(app, config)
        except ValueError as exc:
            raise LabelerTaskError(str(exc)) from exc
        # 规则正文与 Skill 摘要必须来自同一版本，读取期间改动不能伪装成旧快照。
        if engine == "chat" and _skill_revision(app, skill_id) != skill_revision:
            raise LabelerTaskError("Skill 在读取期间已变化，请确认规则后重新提交")
    config["config_fingerprint"] = config_fingerprint(config)
    return config


def config_fingerprint(config: dict[str, Any]) -> str:
    """结果身份：只含影响标注内容的字段，不含并发/重试/超时/密钥。

    触发词「关闭」时按缺省处理（不含触发词键）：默认关闭的新配置与
    旧任务指纹一致，已有标注照常复用；启用或关闭都会在开启时区分。
    """
    payload = {key: config.get(key) for key in FINGERPRINT_KEYS}
    if payload.get(WORK_EFFORT_KEY) in (None, "auto"):
        payload.pop(WORK_EFFORT_KEY, None)
    if config.get("concurrency_enabled"):
        def fingerprint_ref(ref):
            return {k: v for k, v in ref.items() if k != WORK_EFFORT_KEY or v != "auto"}
        payload["workers"] = [fingerprint_ref(w) for w in payload.get("workers") or []]
        payload["supervisor"] = fingerprint_ref(payload.get("supervisor") or {})
    trigger = payload.get("trigger_word")
    if not (isinstance(trigger, dict) and trigger.get("enabled")
            and str(trigger.get("value") or "").strip()):
        payload.pop("trigger_word", None)
    # system_prompt 缺省（预设档）不进指纹：预设任务的指纹与旧版本逐字节一致，
    # 已有标注照常复用；自定义任务因 system_prompt 进指纹天然区分。
    if not str(payload.get("system_prompt") or ""):
        payload.pop("system_prompt", None)
    # skill 键缺省（provider 档）同理不进指纹：加字段不能让老任务的复用失效。
    if not str(payload.get("skill_id") or ""):
        payload.pop("skill_id", None)
        payload.pop("skill_revision", None)
    # 并发监督档的键缺省（关闭并发/预设/旧任务）不进指纹：旧任务指纹逐字节不变。
    if not (config.get("concurrency_enabled") and payload.get("workers")):
        payload.pop("workers", None)
        payload.pop("supervisor", None)
        payload.pop("supervisor_version", None)
        payload.pop(LABELER_SUPERVISION_RULES_KEY, None)
        payload.pop("write_txt", None)
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "cfg-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def _resume_identity(row: dict[str, Any]) -> tuple[str, str]:
    """续跑匹配身份：相对路径 + 原图哈希（老数据没哈希时退回大小）。

    重新拖同一个文件夹时缓存路径和 mtime 都会变，但相对路径与原图字节不变；
    用路径 + 哈希才认得出「还是上次那批图」。路径也进身份，避免两个不同
    文件夹里碰巧有同内容的图被误续上。
    """
    relative = str(row.get("relative_path") or "").replace("\\", "/").strip()
    if not relative:
        relative = str(row.get("name") or "").strip()
    digest = str(row.get("original_sha256") or "").strip().lower()
    if digest:
        return relative, f"sha256:{digest}"
    return relative, f"size:{int(row.get('size') or 0)}"


class LabelerJobManager:
    def __init__(self, app: Any, store: Any, db: Any, runner: Any):
        self.app = app
        self.store = store
        self.db = db
        self.runner = runner

    # ---- 启动恢复 ----

    def recover_interrupted(self) -> int:
        recovered = 0
        for task in self.store.list_tasks(active_only=True, limit=5000):
            task_id = str(task.get("id") or "")
            if not task_id:
                continue
            self.runner.cancel(task_id, reason="服务重启前任务中断")
            # running 的逐图项：请求已发出、结果未落库 → uncertain（可能已计费）。
            self.db.mark_running_as_uncertain(task_id)
            self.db.cancel_pending(task_id)
            counts = self.db.counts(task_id)
            self.store.update_task(
                task_id,
                status="interrupted",
                detail="服务重启前任务中断。继续时只会处理未完成项；"
                       "「结果不确定」的图片可能已经计费，需要你确认后才会重试。",
                progress=self._progress(counts),
                result={"annotation_ids": self.db.annotation_ids_for_task(task_id)},
            )
            try:
                self.store.append_event(task_id, {"type": "error", "message": "服务重启前任务中断"})
            except Exception:  # noqa: BLE001 - 事件日志失败不影响恢复
                pass
            recovered += 1
        # 没有任务记录的僵尸逐图行（极端情况）：一并收敛，避免永远停在 running。
        self.db.mark_running_as_uncertain()
        return recovered

    # ---- 提交 ----

    def submit(self, body: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise LabelerTaskError("请求体必须是对象")
        refs = validate_image_refs(self.app.paths.data_dir, body.get("image_refs"))
        config = normalize_config(self.app, body.get("config"))
        input_data = {"image_refs": refs, "config": config}
        return self._create_task(input_data, source_task_id="")

    def _create_task(self, input_data: dict[str, Any], *, source_task_id: str) -> dict[str, Any]:
        config = input_data.get("config") or {}
        refs = input_data.get("image_refs") or []
        if not refs:
            raise LabelerTaskError("没有可打标的图片")
        task = self.store.create_task(input_data, source_task_id=source_task_id)
        if bool(config.get("write_txt")):
            # 任务输出目录在提交时就建好：模型第一次工具调用无需再赌目录存在。
            try:
                self.store.outputs_dir(task["id"]).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                self.store.delete_task(task["id"])
                raise LabelerTaskError(f"无法创建 TXT 输出目录：{exc}") from exc
        fingerprint = str(config.get("config_fingerprint") or "")
        items = []
        for ref in refs:
            items.append({
                **ref,
                "item_id": stable_item_id(task["id"], ref["path_key"], ref["content_version"]),
                "state": "queued",
            })
        self.db.add_items(task["id"], items, fingerprint)
        self.runner.submit(task["id"])
        return task

    # ---- 查询 ----

    def tasks(self, active_only: bool = False, limit: int = 60) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for task in self.store.list_tasks(active_only=active_only, limit=limit):
            slim = self._slim(task)
            counts = self.db.counts(str(task.get("id") or ""))
            slim["progress"] = self._progress(counts)
            slim["counts"] = counts
            slim["can_continue"] = self._can_continue(task, counts)
            slim["uncertain_count"] = int(counts.get("uncertain") or 0)
            rows.append(slim)
        return rows

    def task(self, task_id: str) -> dict[str, Any] | None:
        task = self.store.get_task(task_id)
        if task is None:
            return None
        # 进度/计数以数据库为准（事件流只是通知）。
        counts = self.db.counts(task_id)
        task["progress"] = self._progress(counts)
        task["counts"] = counts
        task["items"] = self._public_items(task_id, limit=500) if str(task.get("status") or "") in LABELER_ACTIVE_STATUSES else []
        task["items_total"] = counts.get("total", 0)
        task["can_continue"] = self._can_continue(task, counts)
        task["can_retry_failed"] = bool(int(counts.get("failed") or 0)) and str(task.get("status") or "") not in LABELER_ACTIVE_STATUSES
        task["uncertain_count"] = int(counts.get("uncertain") or 0)
        return task

    def task_items(self, task_id: str, *, offset: int = 0, limit: int = 500) -> dict[str, Any] | None:
        task = self.store.get_task(task_id)
        if task is None:
            return None
        rows = self.db.list_items(task_id, limit=max(1, min(int(limit), 1000)), offset=max(0, int(offset)))
        return {"items": self._public_items_from_rows(rows),
                "offset": max(0, int(offset)), "count": len(rows),
                "total": self.db.counts(task_id).get("total", 0)}

    def events(self, task_id: str, after: int = 0) -> list[dict[str, Any]]:
        return self.store.read_events(task_id, after=after)

    def recent(self, limit: int = 5) -> list[dict[str, Any]]:
        """恢复候选：中断 / 部分失败 / 结果不确定 / 近期活动。"""
        rows: list[dict[str, Any]] = []
        for task in self.store.list_tasks(limit=60):
            counts = self.db.counts(str(task.get("id") or ""))
            interesting = (
                str(task.get("status") or "") in LABELER_RESUMABLE_STATUSES
                or int(counts.get("failed") or 0) > 0
                or int(counts.get("uncertain") or 0) > 0
            )
            if not interesting:
                continue
            slim = self._slim(task)
            slim["progress"] = self._progress(counts)
            slim["counts"] = counts
            slim["can_continue"] = self._can_continue(task, counts)
            slim["uncertain_count"] = int(counts.get("uncertain") or 0)
            rows.append(slim)
            if len(rows) >= max(1, min(int(limit), 20)):
                break
        return rows

    # ---- 取消 / 继续 ----

    def cancel(self, task_id: str) -> bool:
        task = self.store.get_task(task_id)
        if task is None:
            return False
        if str(task.get("status") or "") in {"done", "failed", "cancelled", "interrupted"}:
            return False
        return self.runner.cancel(task_id, reason="用户取消")

    # ---- 删除 / 清理（2026-10-26 计划）----

    def delete_tasks(self, task_ids: list[str] | None) -> dict[str, Any]:
        """删除已结束任务的记录、事件与逐图行。

        - 指定 id：只删已结束的；排队/执行中的跳过并回报（打标按图计费，
          取消必须显式，不做「删除时自动取消」）；
        - 不指定 id：清理全部已结束任务（「清理已完成」语义）；
        - 标注库（annotations）不动：标注按内容 + 配置指纹全局复用，删除任务后
          仍可查询、导出；原图留存保护由剩余标注行承担。
        """
        if task_ids is not None:
            targets = [str(item).strip() for item in task_ids[:200] if str(item).strip()]
        else:
            targets = [str(task.get("id") or "") for task in self.store.list_tasks(limit=5000)]
        deleted = 0
        skipped: list[str] = []
        for task_id in targets:
            task = self.store.get_task(task_id)
            if task is None:
                continue
            if str(task.get("status") or "") in LABELER_ACTIVE_STATUSES:
                skipped.append(task_id)
                continue
            if self.store.delete_task(task_id):
                self.db.delete_items(task_id)
                # TXT 输出目录跟着任务记录一起清：它是本批次的过程产物，
                # 标注库/导出包不受影响。
                self.store.remove_outputs(task_id)
                deleted += 1
        return {"deleted": deleted, "skipped": skipped}

    def continue_task(self, task_id: str, *, mode: str = "unfinished",
                      confirm_uncertain: bool = False) -> dict[str, Any]:
        """继续未完成创建关联任务；重试失败沿用原批次与成功结果。"""
        # 与同批次续跑串行认领，两个请求不能同时把原任务重新入队。
        with self.store._lock:
            return self._continue_task(task_id, mode=mode, confirm_uncertain=confirm_uncertain)

    def _continue_task(self, task_id: str, *, mode: str,
                       confirm_uncertain: bool) -> dict[str, Any]:
        source = self.store.get_task(task_id)
        if source is None:
            raise LookupError("任务不存在")
        if mode not in {"unfinished", "failed_only"}:
            raise LabelerTaskError("mode 必须是 unfinished 或 failed_only")
        if str(source.get("status") or "") in LABELER_ACTIVE_STATUSES:
            raise LabelerTaskError("任务还在执行，请先取消或等待结束")
        source_input = source.get("input") or {}
        refs = [ref for ref in (source_input.get("image_refs") or []) if isinstance(ref, dict)]
        if not refs:
            raise LabelerTaskError("源任务没有可继续的图片")
        if len(refs) > 10000:
            raise LabelerTaskError("源任务图片清单超过处理上限，未继续任何图片")
        items = self.db.list_items(task_id, limit=10000)
        if mode == "failed_only" and any(item.get("state") == "queued" for item in items):
            raise LabelerTaskError("这个批次还有排队未完成项，请使用「继续未完成」")
        by_identity = {
            (str(item.get("path_key") or ""), str(item.get("content_version") or "")): item
            for item in items
        }
        wanted: list[dict[str, Any]] = []
        skipped_succeeded = 0
        skipped_uncertain = 0
        for ref in refs:
            item = by_identity.get((ref.get("path_key"), ref.get("content_version")))
            if item is None:
                continue
            state = str(item.get("state") or "")
            if state == "succeeded":
                skipped_succeeded += 1
                continue
            if mode == "failed_only":
                if state not in {"failed", "human_check"}:
                    if state in {"uncertain", "running"}:
                        skipped_uncertain += 1
                    continue
            elif state == "uncertain" and not confirm_uncertain:
                skipped_uncertain += 1
                continue
            if state == "running":
                # 理论上恢复后不会残留；保守当作不确定，需要确认。
                if not confirm_uncertain:
                    skipped_uncertain += 1
                    continue
            wanted.append(ref)
        if not wanted:
            reason = "没有需要继续的图片"
            if skipped_uncertain:
                reason = (f"只剩 {skipped_uncertain} 张「结果不确定」的图片；"
                          "它们可能已经计费，需要明确确认后才会重试")
            raise LabelerTaskError(reason)
        # 重新校验受管引用：原图可能已被缓存清理（引用保护失效的极端情况）。
        config = dict(source_input.get("config") or {})
        skill_revision = str(config.get("skill_revision") or "")
        supervision_rules = str(config.get(LABELER_SUPERVISION_RULES_KEY) or "")
        if str(config.get("engine") or "") == "chat" and skill_revision:
            current_revision = _skill_revision(self.app, str(config.get("skill_id") or ""))
            if current_revision != skill_revision:
                raise LabelerTaskError("源任务使用的 Skill 已变化；为避免换规则重试，请按当前 Skill 新建批次")
        if config.get("concurrency_enabled"):
            stored_version = str(config.get("supervisor_version") or "")
            if stored_version != SUPERVISION_PROMPT_VERSION or not supervision_rules:
                raise LabelerTaskError(
                    "源任务的监督策略版本已过期；为避免换标准重审，请按当前设置新建批次"
                )
        # 重试沿用原快照；模型配置若已失效，提交时解析会明确报错。
        # 历史快照可能带「mixed + 非标签加自然语言」的旧默认组合：继续时原样放行。
        config.pop("config_fingerprint", None)
        # 内部摘要不是客户端参数；先核对源快照，再交规范化重新计算。
        config.pop("skill_revision", None)
        config.pop(LABELER_SUPERVISION_RULES_KEY, None)
        config = normalize_config(self.app, config, allow_legacy_language=True, frozen=True)
        if skill_revision and str(config.get("skill_revision") or "") != skill_revision:
            raise LabelerTaskError("源任务使用的 Skill 已变化；为避免换规则重试，请按当前 Skill 新建批次")
        if config.get("concurrency_enabled") and config[LABELER_SUPERVISION_RULES_KEY] != supervision_rules:
            raise LabelerTaskError("源任务的监督规则已变化；为避免换标准重试，请按当前设置新建批次")
        refs = validate_image_refs(self.app.paths.data_dir, wanted)
        if mode == "failed_only":
            if any((ref["path_key"], ref["content_version"]) !=
                   (old.get("path_key"), old.get("content_version"))
                   for ref, old in zip(refs, wanted)):
                raise LabelerTaskError("失败图片的缓存内容已变化，请重新拖入图片后新建批次")
            if config["config_fingerprint"] != (source_input.get("config") or {}).get("config_fingerprint"):
                raise LabelerTaskError("源任务的打标规则已变化，请按当前设置新建批次")
            if not self.db.reset_items_for_resume(task_id, failed_only=True):
                raise LabelerTaskError("这个批次没有需要重试的失败图片")
            counts = self.db.counts(task_id)
            self.store.update_task(
                task_id, status="queued", detail="", error="", finished_at=None,
                progress=self._progress(counts),
                result={"annotation_ids": self.db.annotation_ids_for_task(task_id)},
            )
            try:
                self.store.append_event(task_id, {"type": "status", "message": "在原批次重试失败图片"})
            except Exception:  # noqa: BLE001 - 事件日志失败不影响重试
                pass
            self.runner.submit(task_id)
            task = self.task(task_id) or source
            task["skipped_succeeded"] = skipped_succeeded
            task["skipped_uncertain"] = skipped_uncertain
            return task
        task = self._create_task(
            {"image_refs": refs, "config": config}, source_task_id=task_id,
        )
        task["skipped_succeeded"] = skipped_succeeded
        task["skipped_uncertain"] = skipped_uncertain
        return task

    # ---- 接着上次批次（2026-11-14）----

    def resume_candidate(self, refs: list[dict[str, Any]]) -> dict[str, Any]:
        """「开始打标」前找上次没跑完的同一批图片。

        只认逐图项完全一致（相对路径 + 原图哈希）且还有未完成项的批次。
        重新拖同一个文件夹后缓存路径会变，标注库按路径找不到旧结果；这里
        按原图身份认出同一批，让前端先确认是否接着上次跑。
        """
        wanted = Counter(_resume_identity(ref) for ref in refs)
        if not wanted:
            return {"task": None}
        for task in self.store.list_tasks(limit=60):
            task_id = str(task.get("id") or "")
            if not task_id or str(task.get("status") or "") in LABELER_ACTIVE_STATUSES:
                continue
            input_data = task.get("input") if isinstance(task.get("input"), dict) else {}
            stored_refs = input_data.get("image_refs") or []
            if len(stored_refs) != len(refs):
                continue
            counts = self.db.counts(task_id)
            total = int(counts.get("total") or 0)
            done = int(counts.get("done") or 0)
            if total != len(refs) or done >= total:
                continue
            items = self.db.list_items(task_id, limit=10000)
            if Counter(_resume_identity(item) for item in items) != wanted:
                continue
            # 只在确认是同一批后修复旧任务项，候选查询不应改动其他批次。
            self.db.restore_completed_items_from_annotations(task_id)
            counts = self.db.counts(task_id)
            total = int(counts.get("total") or 0)
            done = int(counts.get("done") or 0)
            if total != len(refs) or done >= total:
                continue
            config = input_data.get("config") if isinstance(input_data.get("config"), dict) else {}
            blocked = self._resume_block_reason(config)
            if blocked:
                # 命中的就是用户刚才那批，规则变了要明确说清，不能悄悄新建。
                return {"task": None, "blocked_reason": blocked}
            slim = self._slim(task)
            slim["progress"] = self._progress(counts)
            slim["counts"] = counts
            slim["uncertain_count"] = int(counts.get("uncertain") or 0)
            return {
                "task": slim,
                "skipped_succeeded": done,
                "pending": total - done,
                "uncertain_count": int(counts.get("uncertain") or 0)
                                  + int(counts.get("running") or 0),
            }
        return {"task": None}

    def resume_task(self, task_id: str, *, confirm_uncertain: bool = False) -> dict[str, Any]:
        """「接着上次批次」：不新建任务，把未成功项重置后在原批次里继续。

        已成功的图片不重复调用；沿用任务里保存的模型与参数快照。
        """
        with self.store._lock:
            return self._resume_task(task_id, confirm_uncertain=confirm_uncertain)

    def _resume_task(self, task_id: str, *, confirm_uncertain: bool) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if task is None:
            raise LookupError("任务不存在")
        if str(task.get("status") or "") in LABELER_ACTIVE_STATUSES:
            raise LabelerTaskError("任务还在执行，请先取消或等待结束")
        input_data = task.get("input") if isinstance(task.get("input"), dict) else {}
        config = dict(input_data.get("config") or {})
        blocked = self._resume_block_reason(config)
        if blocked:
            raise LabelerTaskError(blocked)
        counts = self.db.counts(task_id)
        was_incomplete = int(counts.get("done") or 0) < int(counts.get("total") or 0)
        self.db.restore_completed_items_from_annotations(task_id)
        counts = self.db.counts(task_id)
        total = int(counts.get("total") or 0)
        done = int(counts.get("done") or 0)
        if total <= 0:
            raise LabelerTaskError("这个批次没有图片，无法继续")
        if done >= total:
            if not was_incomplete:
                raise LabelerTaskError("这个批次已经全部完成，没有要接着打的图片")
            self.store.update_task(
                task_id,
                status="done",
                detail="已完成图片无需重复打标",
                error="",
                finished_at=task.get("finished_at") or None,
                progress=self._progress(counts),
                result={"annotation_ids": self.db.annotation_ids_for_task(task_id)},
            )
            detail = self.task(task_id) or task
            detail["resumed"] = True
            detail["skipped_succeeded"] = done
            detail["skipped_uncertain"] = 0
            return detail
        uncertain = int(counts.get("uncertain") or 0) + int(counts.get("running") or 0)
        if uncertain and not confirm_uncertain:
            raise LabelerTaskError(
                f"有 {uncertain} 张图片的结果不确定：请求可能已经发出并被计费，"
                "但结果没来得及落库。继续会重新打标这些图片，可能产生第二次费用。"
            )
        pending = [item for item in self.db.list_items(task_id, limit=10000)
                   if str(item.get("state") or "") != "succeeded"]
        missing = [str(item.get("name") or item.get("relative_path") or "未命名图片")
                   for item in pending
                   if not Path(str(item.get("path") or "")).is_file()]
        if missing:
            raise LabelerTaskError(
                f"有 {len(missing)} 张图的缓存已不在（{missing[0]}），无法接着跑；"
                "请重新拖入文件夹后新建批次"
            )
        reset = self.db.reset_items_for_resume(task_id)
        if reset <= 0:
            raise LabelerTaskError("这个批次没有可继续的图片")
        self.store.update_task(task_id, status="queued", detail="", error="", finished_at=None)
        try:
            self.store.append_event(task_id, {"type": "status", "message": "接着上次的批次继续"})
        except Exception:  # noqa: BLE001 - 事件日志失败不影响续跑
            pass
        self.runner.submit(task_id)
        detail = self.task(task_id) or task
        detail["resumed"] = True
        detail["skipped_succeeded"] = done
        detail["skipped_uncertain"] = 0
        return detail

    def _resume_block_reason(self, config: dict[str, Any]) -> str:
        """同批次续跑沿用旧快照：规则或模型配置变了就说清原因，不悄悄换标准。"""
        skill_revision = str(config.get("skill_revision") or "")
        if str(config.get("engine") or "") == "chat" and skill_revision:
            if _skill_revision(self.app, str(config.get("skill_id") or "")) != skill_revision:
                return "这批用的 Skill 已经改过；沿用旧规则会得到不同结果，请按当前设置新建批次"
        if config.get("concurrency_enabled"):
            rules = str(config.get(LABELER_SUPERVISION_RULES_KEY) or "")
            if str(config.get("supervisor_version") or "") != SUPERVISION_PROMPT_VERSION or not rules:
                return "这批的监督策略版本已过期；请按当前设置新建批次"
            refs = list(config.get("workers") or []) + [config.get("supervisor") or {}]
        else:
            refs = [config]
        for row in refs:
            if not isinstance(row, dict):
                return "这批的模型配置不完整；请按当前设置新建批次"
            try:
                profile = resolve_profile_with_override(
                    self.app.config, str(row.get("model_key") or ""),
                    str(row.get("model_name") or ""),
                )
                if WORK_EFFORT_KEY in row:
                    for_profile(profile, row[WORK_EFFORT_KEY])
            except (ValueError, KeyError) as exc:
                return f"上次用的模型配置不可用：{exc}；请按当前设置新建批次"
        return ""

    # ---- 内部 ----

    @staticmethod
    def _progress(counts: dict[str, int]) -> dict[str, int]:
        return {
            "done": int(counts.get("done") or 0),
            "total": int(counts.get("total") or 0),
            "failed": int(counts.get("failed") or 0),
            "uncertain": int(counts.get("uncertain") or 0),
            "cancelled": int(counts.get("cancelled") or 0),
        }

    @staticmethod
    def _can_continue(task: dict[str, Any], counts: dict[str, int]) -> bool:
        if str(task.get("status") or "") in LABELER_ACTIVE_STATUSES:
            return False
        return bool(
            int(counts.get("failed") or 0)
            or int(counts.get("uncertain") or 0)
            or int(counts.get("queued") or 0)
            or int(counts.get("running") or 0)
            or str(task.get("status") or "") in LABELER_RESUMABLE_STATUSES
        )

    @staticmethod
    def _slim(task: dict[str, Any]) -> dict[str, Any]:
        """列表用精简记录：不带整批 image_refs（500 张的清单不该出现在列表接口里）。"""
        input_data = task.get("input") if isinstance(task.get("input"), dict) else {}
        config = input_data.get("config") if isinstance(input_data.get("config"), dict) else {}
        refs = input_data.get("image_refs") or []
        concurrency_enabled = bool(config.get("concurrency_enabled"))
        supervisor = config.get("supervisor") if isinstance(config.get("supervisor"), dict) else {}
        return {
            "id": task.get("id"),
            "status": task.get("status"),
            "module": task.get("module"),
            "origin_label": task.get("origin_label"),
            "detail": task.get("detail") or "",
            "created_at": task.get("created_at"),
            "updated_at": task.get("updated_at"),
            "started_at": task.get("started_at"),
            "finished_at": task.get("finished_at"),
            "progress": task.get("progress") or {},
            "result": task.get("result") or {"annotation_ids": []},
            "error": task.get("error") or "",
            "usage": task.get("usage") or {},
            "source_task_id": task.get("source_task_id") or "",
            "image_count": len(refs),
            "label": LabelerJobManager._label_for(task, refs),
            # 批次历史按现行档位显示（旧任务存的 concept_lora 也要显示成「动作」）；
            # 自定义打标任务没有生成模式，前端把 custom 显示成「自定义」。
            "preset": "custom" if str(config.get("system_prompt") or "").strip()
                      else canonical_preset_id(config.get("preset")),
            "model_name": config.get("model_name") or "",
            WORK_USED_EFFORTS_KEY: task.get(WORK_USED_EFFORTS_KEY) or {},
            **({WORK_EFFORT_KEY: config[WORK_EFFORT_KEY]} if WORK_EFFORT_KEY in config else {}),
            "output_mode": config.get("output_mode") or "",
            "concurrency_enabled": concurrency_enabled,
            "worker_count": len(config.get("workers") or []) if concurrency_enabled else 0,
            "supervisor_model_name": str(supervisor.get("model_name") or "")
                                      if concurrency_enabled else "",
        }

    @staticmethod
    def _label_for(task: dict[str, Any], refs: list[Any]) -> str:
        """批次标题：优先用共同的顶层文件夹名，其次第一张图的文件名 + 张数。

        回退名与导出同一口径（relative_path 的最后一段优先于 name）：旧批次
        的 name 可能是服务端缓存名（naiba_chat_…），不能拿来当标题。
        """
        roots: set[str] = set()
        for ref in refs:
            if not isinstance(ref, dict):
                continue
            relative = str(ref.get("relative_path") or "").replace("\\", "/")
            head = relative.split("/", 1)[0] if "/" in relative else ""
            if head:
                roots.add(head)
        count = len(refs)
        if len(roots) == 1:
            return f"{next(iter(roots))} · {count} 张"
        first = ""
        for ref in refs:
            if not isinstance(ref, dict):
                continue
            relative = str(ref.get("relative_path") or "").replace("\\", "/")
            candidate = relative.rsplit("/", 1)[-1].strip() if relative else ""
            if not candidate:
                candidate = str(ref.get("name") or "").strip()
            if candidate:
                first = candidate
                break
        if first:
            return f"{first} 等 {count} 张"
        return f"{count} 张图片"

    def _public_items(self, task_id: str, *, limit: int = 10000) -> list[dict[str, Any]]:
        return self._public_items_from_rows(self.db.list_items(task_id, limit=limit))

    @staticmethod
    def _public_items_from_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for row in rows:
            candidate = row.get("candidate") if isinstance(row.get("candidate"), dict) else {}
            has_candidate = bool(candidate.get("tags") or candidate.get("description"))
            out.append({
                "item_id": row["item_id"],
                "name": row.get("name") or "",
                "relative_path": row.get("relative_path") or "",
                "state": row.get("state") or "",
                "error": row.get("error") or "",
                "error_category": row.get("error_category") or "",
                "attempt_count": row.get("attempt_count") or 0,
                "annotation_id": row.get("annotation_id"),
                "usage": row.get("usage") or {},
                "txt_path": row.get("txt_path") or "",
                "txt_state": row.get("txt_state") or "",
                "txt_chars": int(row.get("txt_chars") or 0),
                # 并发监督档：结果归属与审核结论（串行档为空值）。
                "worker_slot": int(row.get("worker_slot") or 0),
                "worker_model_key": row.get("worker_model_key") or "",
                "worker_model_name": row.get("worker_model_name") or "",
                "phase": row.get("phase") or "",
                "supervisor_decision": row.get("supervisor_decision") or "",
                "supervisor_attempts": int(row.get("supervisor_attempts") or 0),
                "supervisor_reason": row.get("supervisor_reason") or "",
                "supervisor_usage": row.get("supervisor_usage") or {},
                "candidate": candidate if has_candidate else None,
            })
        return out
