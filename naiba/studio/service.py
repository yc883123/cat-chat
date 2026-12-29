"""Studio 业务编排（工作台的域门面；/api/studio/* 的业务方法从这里出）。

职责边界：
- 拥有 只读目录（catalog）、自定义库（custom）、任务管理（jobs=runner+store）、交接（handoff）。
- 生成输入在这里最终定稿：模板/自定义/自由输入 + 用户输入 + 变量字面替换，产出
  `content`（发给模型的 user 消息）；字面替换不做表达式/脚本求值。
- API 方法返回 (payload, HTTPStatus) 二元组，与 `app` 的 `api_*` 风格一致；HTTP 层只做转发。
"""

from __future__ import annotations

import re
from typing import Any

from naiba.core.contracts import (
    STUDIO_SYSTEM_PROMPT_KEY, STUDIO_PROMPT_SOURCE_KEY, STUDIO_SKILL_IDS_KEY,
    STUDIO_SKILL_SNAPSHOT_KEY, STUDIO_THREAD_ID_KEY, STUDIO_PARENT_TASK_ID_KEY,
    STUDIO_HISTORY_MESSAGES_KEY, STUDIO_TRACE_MESSAGES_KEY,
    STUDIO_RESULT_ARTIFACT_KEY, STUDIO_OUTPUT_CONTRACT_VERSION_KEY,
    STUDIO_LOGICAL_GENERATION_ID_KEY, STUDIO_RESUMED_FROM_KEY, STUDIO_RESUMED_INTO_KEY,
    NOVEL_OUTPUT_MODE_KEY, NOVEL_SCHEMA_VERSION_KEY,
    WORK_EFFORT_KEY, WORK_USED_EFFORTS_KEY, WORK_VISION_EFFORT_KEY,
)
from naiba.llm.work_effort import capture_efforts, freeze_effort, for_profile
from naiba.studio.content import ContentSnapshots, normalize_prompt_source
from naiba.studio.conversation import public_task
from naiba.studio.skill_adapter import check_context

from naiba.llm.profiles import resolve_profile_with_override
from naiba.studio.catalog import CatalogError, StudioCatalog
from naiba.studio.custom import CustomStore
from naiba.studio.handoff import HandoffAdapter, compose_handoff_message
from naiba.studio.images import StudioImageError, validate_image_refs
from naiba.studio.jobs import StudioJobManager
from naiba.studio.model_identity import configured_identity
from naiba.studio.runner import StudioRunner
from naiba.studio.store import StudioStore, StudioConflictError

VAR_PATTERN = re.compile(r"\{\{([^{}]*)\}\}")
VAR_PLACEHOLDER_DISPLAY = re.compile(r"\{\{([^{}]*)\}\}")


class StudioService:
    """组装根唯一装配点；`app.studio.*` 调用面。"""

    def __init__(self, app: Any, create_conversation_callback: Any, submit_chat_callback: Any):
        self.app = app
        self.catalog = StudioCatalog(app.paths.public_dir / "studio")
        self.custom = CustomStore(app.paths.data_dir)
        store = StudioStore(app.paths.data_dir)
        runner = StudioRunner(app, store)
        self.jobs = StudioJobManager(app, store, runner)
        self.handoff = HandoffAdapter(create_conversation_callback, submit_chat_callback)
        self._runner = runner
        self._store = store

    # ---- 生命周期 ----

    def recover(self) -> int:
        return self.jobs.recover_interrupted()

    def shutdown(self) -> None:
        self.jobs.shutdown()

    def referenced_upload_paths(self) -> set[str]:
        """缓存清理用的引用保护：工作台任务仍引用的上传图片（主图 + 缩略图）。"""
        return self._store.referenced_upload_paths()

    # ---- 目录 ----

    def api_catalog_summary(self) -> tuple[dict[str, Any], int]:
        try:
            return {"catalog": self.catalog.summary()}, 200
        except CatalogError as exc:
            return {"error": str(exc)}, 500

    def api_catalog_items(self, module: str = "", item_type: str = "", query: str = "",
                          has_vars: Any = None) -> tuple[dict[str, Any], int]:
        try:
            parsed_vars: bool | None
            if has_vars is None or str(has_vars) == "":
                parsed_vars = None
            else:
                parsed_vars = str(has_vars) in ("1", "true", "True")
            rows = self.catalog.items(module=module, item_type=item_type, query=query, has_vars=parsed_vars)
            return {"items": rows, "count": len(rows)}, 200
        except CatalogError as exc:
            return {"error": str(exc)}, 400

    def api_catalog_item(self, item_id: str) -> tuple[dict[str, Any], int]:
        try:
            row = self.catalog.get_body(item_id)
            meta = self.catalog.item(item_id)
        except LookupError:
            return {"error": "工作台条目不存在"}, 404
        except CatalogError as exc:
            return {"error": str(exc)}, 404
        return {"item": meta, "body": row}, 200

    # ---- 自定义库 ----

    def api_custom_list(self) -> tuple[dict[str, Any], int]:
        return self.custom.list(), 200

    def api_custom_create(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        if not isinstance(body, dict):
            return {"error": "请求体必须是对象"}, 400
        try:
            row = self.custom.create(
                str(body.get("body") or ""),
                title=str(body.get("title") or ""),
                module=str(body.get("module") or "global"),
                item_type=str(body.get("type") or "template"),
                tags=[str(t) for t in (body.get("tags") or []) if str(t).strip()],
                summary=str(body.get("summary") or ""),
                genre=str(body.get("genre") or ""),
            )
        except ValueError as exc:
            return {"error": str(exc)}, 400
        return {"item": row}, 201

    def api_custom_update(self, item_id: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        if not isinstance(body, dict):
            return {"error": "请求体必须是对象"}, 400
        try:
            row = self.custom.update(item_id, body)
        except LookupError:
            return {"error": "自定义条目不存在"}, 404
        except ValueError as exc:
            return {"error": str(exc)}, 400
        return {"item": row}, 200

    def api_custom_delete(self, item_id: str) -> tuple[dict[str, Any], int]:
        try:
            self.custom.delete(item_id)
        except LookupError:
            return {"error": "自定义条目不存在"}, 404
        except ValueError as exc:
            return {"error": str(exc)}, 400
        return {"ok": True}, 200

    def api_custom_import(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        filename = str((body or {}).get("filename") or "")
        content = body.get("content")
        if not isinstance(content, str):
            return {"error": "content 必须是文本"}, 400
        try:
            row = self.custom.import_body(filename, content)
        except ValueError as exc:
            return {"error": str(exc)}, 400
        return {"item": row}, 201

    # ---- 生成任务 ----

    def freeze_content_input(self, input_data: dict[str, Any]) -> dict[str, Any]:
        """Server-only normalization for Studio/Novel before budget and job submit.

        Existing internal ``system`` remains supported. A frozen Skill input can
        be passed again unchanged; it never reloads current Skill files.
        """
        data = ContentSnapshots(self.app.paths.data_dir).normalize_and_freeze(
            input_data, getattr(self.app, "catalog", None),
        )
        if (not input_data.get(STUDIO_SKILL_SNAPSHOT_KEY)
                and "model_snapshot" not in data and str(data.get("model_name") or "").strip()):
            # New internal callers (including Novel) share the same identity
            # freeze. Existing frozen Skills and legacy retries never acquire
            # a different profile merely by being read or submitted again.
            profile = dict(self.app.config.profile(str(data.get("model_key") or "")))
            data["model_snapshot"] = configured_identity(data, profile)
        return data

    @staticmethod
    def _request_key(body: dict[str, Any], *, required: bool = False) -> str:
        raw = body.get("request_key", "")
        if not isinstance(raw, str) or len(raw) > 200 or any(ord(c) < 32 for c in raw):
            raise ValueError("request_key 必须是长度不超过 200 的文本")
        key = raw.strip()
        if required and not key:
            raise ValueError("追问必须携带 request_key")
        return key

    def prepare_generation(self, body: dict[str, Any]) -> dict[str, Any]:
        body = body if isinstance(body, dict) else {}
        if any(key in body for key in (STUDIO_SKILL_SNAPSHOT_KEY, STUDIO_HISTORY_MESSAGES_KEY,
                                      STUDIO_TRACE_MESSAGES_KEY, STUDIO_THREAD_ID_KEY,
                                      STUDIO_PARENT_TASK_ID_KEY, "system", "system_prompt_override", "model_snapshot")):
            raise ValueError("不能提交服务端冻结字段")
        prompt_source, skill_ids = normalize_prompt_source(body)
        model_key = str(body.get("model_key") or "").strip()
        model_name = str(body.get("model_name") or "").strip()[:256]
        if not model_key:
            model_key = str(self.app.config.data.get("default_model_key") or "")
        user_request = str(body.get("user_request") or "").strip()
        item_id = str(body.get("item_id") or "").strip()
        custom_id = str(body.get("custom_id") or "").strip()
        vars_raw = body.get("vars") or {}
        if not isinstance(vars_raw, dict):
            raise ValueError("vars 必须是对象")
        try:
            # 图片引用是服务端权威校验：客户端只能给受管 uploads 里的真实图片。
            images = validate_image_refs(self.app.paths.data_dir, body.get("images"))
        except StudioImageError as exc:
            raise ValueError(str(exc))
        title = ""
        source_body = ""
        origin_label = ""
        if item_id:
            try:
                meta = self.catalog.item(item_id)
                source_body = self.catalog.get_body(item_id)
                title = str(meta.get("title") or "")
                module = str(meta.get("module") or "global")
                origin_label = "预设库"
            except LookupError:
                raise LookupError("工作台条目不存在")
            except CatalogError as exc:
                raise LookupError(str(exc))

        elif custom_id:
            try:
                meta = self.custom.get(custom_id)
            except LookupError:
                raise LookupError("自定义条目不存在")
            except ValueError as exc:
                raise ValueError(str(exc))
            title = str(meta.get("title") or "")
            module = str(meta.get("module") or "global")
            source_body = str(meta.get("body") or "")
            origin_label = "自定义"

        elif not user_request:
            raise ValueError("请选择条目或填写输入")
        else:
            # 自由输入：用户输入即全文（未选条目/自定义条目）。
            module = "global"
            title = (user_request[:40] + "…") if len(user_request) > 40 else user_request
            origin_label = ""
        if source_body:
            content, unresolved = fill_vars(source_body, user_request, vars_raw)
        else:
            content, unresolved = user_request, []
        if not content.strip():
            raise ValueError("生成内容为空：请填写输入或变量")
        input_data = {
            "content": content,
            "model_key": model_key,
            "model_name": model_name,
            "item_id": item_id,
            "custom_id": custom_id,
            "title": title,
            "module": module,
            "origin_label": origin_label,
            "user_request": user_request,
            "source_body": source_body,
            "custom_id": custom_id,
            "vars": {str(k): str(v) for k, v in (vars_raw or {}).items()},
            "unresolved_vars": unresolved,
            "images": images,
            STUDIO_SYSTEM_PROMPT_KEY: body.get(STUDIO_SYSTEM_PROMPT_KEY, ""),
            STUDIO_PROMPT_SOURCE_KEY: prompt_source,
            STUDIO_SKILL_IDS_KEY: skill_ids,
        }
        if not model_name:
            raise ValueError("请选择模型；可用模型来自设置页的模型检查结果")
        if WORK_EFFORT_KEY in body:
            input_data.update(freeze_effort(self.app.config, body, input_data))
        input_data = self.freeze_content_input(input_data)
        if prompt_source == "skill":
            input_data["origin_label"] = "Skill"
        if prompt_source == "skill":
            view = ContentSnapshots(self.app.paths.data_dir).view(input_data[STUDIO_SKILL_SNAPSHOT_KEY])
            profile = dict(self.app.config.profile(model_key))
            options = dict(self.app.config.runtime_guard_options() or {})
            options["tools"] = view.registry().schemas()
            check_context(profile, options, input_data.get("system", ""),
                          [{"role": "user", "content": content}])
        return input_data

    def api_generate(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        try:
            input_data = self.prepare_generation(body)
            task = self.jobs.submit(input_data, request_key=self._request_key(body))
        except LookupError as exc:
            return {"error": str(exc)}, 404
        except StudioConflictError as exc:
            return {"error": str(exc)}, 409
        except ValueError as exc:
            return {"error": str(exc)}, 400
        return {"task": public_task(task), "unresolved_vars": input_data["unresolved_vars"]}, 201

    def api_task_followup(self, task_id: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        if not isinstance(body, dict):
            return {"error": "请求体必须是对象"}, 400
        if set(body) - {"user_request", "images", "request_key", WORK_EFFORT_KEY}:
            return {"error": "追问只能提交内容、图片、思考强度和请求标识；新配置请新建生成"}, 400
        try:
            text = body.get("user_request", "")
            if not isinstance(text, str) or not text.strip():
                raise ValueError("请填写追问内容")
            key = self._request_key(body, required=True)
            images = validate_image_refs(self.app.paths.data_dir, body.get("images"))
            task = self.jobs.followup(task_id, text.strip(), images, request_key=key,
                                      reasoning_effort=body.get(WORK_EFFORT_KEY))
        except LookupError as exc:
            return {"error": str(exc)}, 404
        except StudioConflictError as exc:
            return {"error": str(exc)}, 409
        except ValueError as exc:
            return {"error": str(exc)}, 400
        return {"task": public_task(task)}, 201

    def api_vision(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """图片反推：优先用当前参数里选中的模型，识别不了再用视觉配置兜底。

        逐张调用（而不是一次性把多图塞给模型）是为了让「图N → 描述」的对应关系
        由我们保证，而不是靠模型自己在一段混合输出里划线。单张失败只影响该张，
        其余结果照常返回；全部失败按 502 如实上报，绝不伪造已识图。
        """
        body = body if isinstance(body, dict) else {}
        try:
            images = validate_image_refs(self.app.paths.data_dir, body.get("images"))
        except StudioImageError as exc:
            return {"error": str(exc)}, 400
        if not images:
            return {"error": "请先上传图片"}, 400
        question = str(body.get("question") or "").strip()[:2000]
        model_key = str(body.get("model_key") or "").strip()
        model_name = str(body.get("model_name") or "").strip()[:256]
        selected_profile: dict[str, Any] | None = None
        selected_note = ""
        if model_key and model_name:
            try:
                candidate = resolve_profile_with_override(self.app.config, model_key, model_name)
                if candidate.get("supports_images_explicit") is False:
                    # 设置里明确标了纯文本：不浪费一次必然失败的请求，直接走视觉配置。
                    selected_note = "当前模型在设置里标为不支持图片，已改用视觉 API"
                else:
                    selected_profile = candidate
            except (ValueError, KeyError) as exc:
                selected_note = f"当前模型配置不可用（{exc}），已改用视觉 API"
        if selected_profile is not None and WORK_EFFORT_KEY in body:
            try:
                selected_profile[WORK_VISION_EFFORT_KEY] = for_profile(
                    selected_profile, body[WORK_EFFORT_KEY], follow=True)
            except ValueError as exc:
                return {"error": str(exc)}, 400
        results: list[dict[str, Any]] = []
        failure_notes: list[str] = []
        fallback_used = 0
        for index, ref in enumerate(images, 1):
            prompt = (
                f"这是第 {index} 张图（图{index}）。请只描述这一张图片：主体、构图、风格、"
                "光线和画面中的文字（如有）。只提取实际可见的画面事实，不扩写创作提示词，"
                "不增加未出现的人物、物体、特效或光影；无法辨认的细节请如实说明。"
            )
            if question:
                prompt += f"\n补充要求：{question}"
            text = ""
            backend = ""
            direct_error = ""
            if selected_profile is not None:
                try:
                    with capture_efforts() as levels:
                        text = str(
                            self.app.vision.describe_files_with_profile(
                                selected_profile, [ref["path"]], prompt
                            ) or ""
                        ).strip()
                    if text:
                        backend = "selected"
                    else:
                        direct_error = "当前模型返回了空描述"
                except Exception as exc:  # noqa: BLE001 - 失败后仍可用视觉配置兜底
                    direct_error = str(exc) or "当前模型识别失败"
            if not text:
                # 当前参数模型没有识别成功（或明确不支持）→ 视觉配置兜底。
                try:
                    text = str(self.app.vision.describe_files([ref["path"]], prompt) or "").strip()
                    if not text:
                        raise RuntimeError("视觉模型返回了空描述")
                    backend = "vision"
                    fallback_used += 1
                except Exception as exc:  # noqa: BLE001 - 单图失败不拖累其他图
                    if direct_error:
                        message = f"{direct_error}；视觉兜底也失败：{exc}"
                    else:
                        message = str(exc) or "视觉识别失败"
                    results.append({
                        "index": index, "name": ref["name"], "path": ref["path"],
                        "text": "", "error": message, "backend": "",
                    })
                    failure_notes.append(f"图{index}：{message}")
                    continue
            results.append({
                "index": index, "name": ref["name"], "path": ref["path"],
                "text": text, "error": "", "backend": backend,
                **({WORK_USED_EFFORTS_KEY: levels} if backend == "selected" and levels else {}),
                "fallback_reason": direct_error[:300] if backend == "vision" and direct_error else "",
            })
        analyzed = sum(1 for row in results if not row["error"])
        text = "\n\n".join(
            f"【图{row['index']}】\n{row['text']}" for row in results if not row["error"]
        )
        payload = {
            "ok": analyzed == len(results),
            "images": results,
            "text": text,
            "analyzed": analyzed,
            "failed": len(results) - analyzed,
            "fallback_used": fallback_used,
            "selected_note": selected_note,
        }
        if not analyzed:
            payload["error"] = "视觉识别全部失败：" + "；".join(failure_notes)
            return payload, 502
        return payload, 200

    def api_tasks(self, active_only: str = "", module: str = "",
                  exclude_module: str = "", exclude_modules: str = "") -> tuple[dict[str, Any], int]:
        """任务列表（按模块分区）。

        `module` / `exclude_module` / `exclude_modules` 是分区参数：模块库传
        `exclude_modules=novel,writer`、拆书匠传 `module=novel`、织书台传
        `module=writer`，各看各的、各 60 条。不传参保持原有全量行为；
        单数 `exclude_module` 保留，老调用方不受影响。

        `module` / `origin_label` **从 `input` 提升到顶层**：这两个字段一直只写在任务
        input 里（`api_generate`），落库记录顶层从来没有；列表 slim 却按顶层取，于是
        历史列表「来源」恒为「来源未记录」。提升放这里而不是改存储结构，老任务
        （input 里已有值）也一并修好。
        """
        rows = self.jobs.tasks(
            active_only=active_only in ("1", "true"),
            module=module, exclude_module=exclude_module,
            exclude_modules=exclude_modules,
        )
        slim = []
        for row in rows:
            input_data = row.get("input") if isinstance(row.get("input"), dict) else {}
            item = {
                k: row.get(k)
                for k in ("id", "status", "detail", "title", "created_at", "updated_at",
                          "result", "result_partial", "error", "handoff", "usage")
            }
            if WORK_EFFORT_KEY in input_data:
                item[WORK_EFFORT_KEY] = input_data[WORK_EFFORT_KEY]
            if row.get(WORK_USED_EFFORTS_KEY):
                item[WORK_USED_EFFORTS_KEY] = row[WORK_USED_EFFORTS_KEY]
            item[STUDIO_PROMPT_SOURCE_KEY] = input_data.get(STUDIO_PROMPT_SOURCE_KEY, "template")
            item[STUDIO_SKILL_IDS_KEY] = list(input_data.get(STUDIO_SKILL_IDS_KEY) or [])
            item[STUDIO_THREAD_ID_KEY] = row.get(STUDIO_THREAD_ID_KEY) or row.get("id")
            item[STUDIO_PARENT_TASK_ID_KEY] = row.get(STUDIO_PARENT_TASK_ID_KEY) or ""
            for key in (STUDIO_RESULT_ARTIFACT_KEY, STUDIO_OUTPUT_CONTRACT_VERSION_KEY,
                        STUDIO_LOGICAL_GENERATION_ID_KEY, STUDIO_RESUMED_FROM_KEY, STUDIO_RESUMED_INTO_KEY):
                if key in row:
                    item[key] = row[key]
            # 失败分类与空结果自动重试用量随列表下发：结果卡不依赖详情页也能说明原因。
            if row.get("result_failure"):
                item["result_failure"] = row["result_failure"]
            if row.get("auto_retries_used"):
                item["auto_retries_used"] = int(row["auto_retries_used"])
            # 顶层有值就用顶层（将来真落库时不用再改这里），否则从 input 取。
            item["module"] = row.get("module") or input_data.get("module") or ""
            item["origin_label"] = row.get("origin_label") or input_data.get("origin_label") or ""
            # title 同理：落库时只写 input.title（如《书名》· 阶段名），顶层从没有；
            # 不提升的话列表里所有创作场任务都退化成前端兜底的「生成任务」。
            item["title"] = row.get("title") or input_data.get("title") or ""
            novel = input_data.get("novel") if isinstance(input_data.get("novel"), dict) else None
            if novel:
                try:
                    novel_schema_version = int(novel.get(NOVEL_SCHEMA_VERSION_KEY) or 0)
                except (TypeError, ValueError):
                    novel_schema_version = 0
                item["novel"] = {
                    "book_id": str(novel.get("book_id") or ""),
                    "stage": str(novel.get("stage") or ""),
                    "chapter_ids": list(novel.get("chapter_ids") or []),
                    # 输出模式随任务冻结；老任务没有该字段按自由文本展示。
                    NOVEL_OUTPUT_MODE_KEY: str(novel.get(NOVEL_OUTPUT_MODE_KEY) or "text"),
                    NOVEL_SCHEMA_VERSION_KEY: novel_schema_version,
                }
            writer = input_data.get("writer") if isinstance(input_data.get("writer"), dict) else None
            if writer:
                item["writer"] = {
                    "book_id": str(writer.get("book_id") or ""),
                    "pipeline_id": str(writer.get("pipeline_id") or ""),
                    "step": str(writer.get("step") or ""),
                    "chapter_no": int(writer.get("chapter_no") or 0),
                }
            slim.append(item)
        return {"tasks": slim}, 200

    def api_task(self, task_id: str) -> tuple[dict[str, Any], int]:
        task = self.jobs.task(task_id)
        if not task:
            return {"error": "任务不存在"}, 404
        return {"task": public_task(task)}, 200

    def api_task_artifact(self, task_id: str) -> tuple[dict[str, Any], int]:
        try:
            return self.jobs.result_artifact(task_id), 200
        except LookupError:
            return {"error": "任务不存在"}, 404
        except ValueError as exc:
            return {"error": str(exc), "code": "result_artifact_invalid"}, 409

    def api_task_resume(self, task_id: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        try:
            key = str((body or {}).get("request_key") or "")
            task = self.jobs.resume_result(task_id, request_key=key)
            return {"task": public_task(task)}, 201
        except LookupError:
            return {"error": "任务不存在"}, 404
        except ValueError as exc:
            return {"error": str(exc)}, 409

    def api_tasks_delete(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """批量删除历史产出（编辑模式多选删除）。

        只接受任务 ID 列表；不存在与进行中的任务分别以 `not_found` / `active`
        放进 `skipped`，调用方据此提示「跳过 N 条进行中的任务」。
        """
        raw = (body or {}).get("ids") if isinstance(body, dict) else None
        if not isinstance(raw, list) or not raw:
            return {"error": "ids 必须是非空数组"}, 400
        ids = [str(item).strip() for item in raw if str(item).strip()][:200]
        if not ids:
            return {"error": "ids 必须是非空数组"}, 400
        result = self.jobs.delete(ids)
        return {
            "ok": True,
            "deleted": len(result["deleted"]),
            "deleted_ids": result["deleted"],
            "skipped": result["skipped"],
        }, 200

    def api_task_events(self, task_id: str, after: Any) -> tuple[dict[str, Any], int]:
        task = self.jobs.task(task_id)
        if not task:
            return {"error": "任务不存在"}, 404
        try:
            parsed_after = max(0, int(str(after or "0")))
        except (TypeError, ValueError):
            return {"error": "after 必须是非负整数"}, 400
        rows = self.jobs.events(task_id, after=parsed_after)
        last_seq = int(rows[-1]["seq"]) if rows else parsed_after
        terminal = self._store.has_terminal_event(task_id)
        terminal_seq = self._store.terminal_event_seq(task_id)
        return {
            "events": rows,
            "count": len(rows),
            "after": parsed_after,
            "last_seq": max(last_seq, parsed_after),
            "terminal": terminal,
            "terminal_seq": terminal_seq,
            "status": task.get("status"),
        }, 200

    def api_task_cancel(self, task_id: str) -> tuple[dict[str, Any], int]:
        task = self.jobs.task(task_id)
        if not task:
            return {"error": "任务不存在"}, 404
        if task.get("status") in {"done", "failed"}:
            return {"error": "任务已结束，无需取消"}, 409
        if not self.jobs.cancel(task_id):
            return {"error": "任务无法取消（可能已结束）"}, 409
        return {"ok": True}, 200

    def api_task_retry(self, task_id: str) -> tuple[dict[str, Any], int]:
        try:
            task = self.jobs.retry(task_id)
        except LookupError:
            return {"error": "任务不存在"}, 404
        except StudioConflictError as exc:
            return {"error": str(exc)}, 409
        except ValueError as exc:
            return {"error": str(exc)}, 400
        return {"task": public_task(task)}, 201

    # ---- 交接 ----

    def api_handoff(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        body = body if isinstance(body, dict) else {}
        task_id = str(body.get("task_id") or "").strip()
        agent_id = str(body.get("agent_id") or "").strip()
        note = str(body.get("note") or "").strip()
        if not task_id:
            return {"error": "task_id 不能为空"}, 400
        if not agent_id:
            return {"error": "请选择 Agent（必选）"}, 400
        task = self.jobs.task(task_id)
        if not task:
            return {"error": "任务不存在"}, 404
        if task.get("status") != "done":
            return {"error": "生成任务未完成，无法交接"}, 409
        agent = self.app.config.get_agent(agent_id)
        if not agent:
            return {"error": "Agent 不存在或已被删除"}, 400
        input_data = task.get("input") or {}
        record = {
            "item_id": input_data.get("item_id") or "",
            "custom_id": input_data.get("custom_id") or "",
            "title": input_data.get("title") or "",
            "module": input_data.get("module") or "global",
            "origin_label": input_data.get("origin_label") or "",
            "vars": input_data.get("vars") or {},
            "user_request": input_data.get("user_request") or "",
            "source_body": input_data.get("source_body") or "",
            "result": str(task.get("result") or ""),
        }
        try:
            record["result"] = self.jobs.result_text(task_id)
        except ValueError as exc:
            return {"error": str(exc)}, 409
        model_key = str(input_data.get("model_key") or "")
        model_name = str(input_data.get("model_name") or "")
        try:
            result = self.handoff.handoff(record, agent_id=agent_id, note=note,
                                          model_key=model_key, model_name=model_name)
        except ValueError as exc:
            return {"error": str(exc)}, 400
        except (LookupError, RuntimeError) as exc:
            return {"error": f"交接失败：{exc}".strip()}, 502
        updated = self._store.update_task(task_id, handoff={
            "conversation_id": result["conversation_id"],
            "run_id": str((result.get("run") or {}).get("id") or ""),
            "agent_id": agent_id,
            "note": note,
            "message": result.get("message") or "",
        })
        handoff_conversation_id = str(result["conversation_id"])
        _ = updated
        return {
            "conversation_id": handoff_conversation_id,
            "run_id": str((result.get("run") or {}).get("id") or ""),
            "task": public_task(updated or {}),
        }, 201

    # ---- 结尾：组合根重启恢复调用 ----

    def preview_handoff_message(self, task_id: str, note: str = "") -> str:
        task = self.jobs.task(task_id)
        if not task:
            raise LookupError("任务不存在")
        input_data = task.get("input") or {}
        return compose_handoff_message({
            "item_id": input_data.get("item_id") or "",
            "title": input_data.get("title") or "",
            "module": input_data.get("module") or "global",
            "origin_label": input_data.get("origin_label") or "",
            "vars": input_data.get("vars") or {},
            "user_request": input_data.get("user_request") or "",
            "source_body": input_data.get("source_body") or "",
            "result": self.jobs.result_text(task_id, require_final=False),
        }, note=note)


def fill_vars(body_text: str, user_request: str, vars_map: dict[str, Any]) -> tuple[str, list[str]]:
    """字面文本替换：`{{key}}` → 变量值；未识别/未未提供占位符原样保留并提示。"""
    text = str(body_text or "")
    unresolved: list[str] = []
    key_upper_map = {str(k).strip(): str(v) for k, v in (vars_map or {}).items()}
    resolved: dict[str, str] = {}
    for token in VAR_PATTERN.findall(text):
        key = token.strip()
        if key not in key_upper_map:
            if key not in unresolved:
                unresolved.append(key)
            continue
        resolved[token.strip()] = key_upper_map[token.strip()]
    for key, value in resolved.items():
        text = text.replace("{{" + key + "}}", value)
    user_request = str(user_request or "").strip()
    if user_request:
        block = f"\n\n【我的输入】\n{user_request}"
        text = (text + block) if not (text.endswith("\n\n") or not text.strip()) else (text.strip() + block)
    return text, unresolved
