"""One image per call; browser-owned drafts are not labeler annotations."""
from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

from naiba.core.contracts import (LABELER_APPROVED_TXT_KEY, LABELER_REVERSE_IMAGE_KEY,
                                  LABELER_REVERSE_SINGLE_SEND, WORK_EFFORT_KEY, WORK_USED_EFFORTS_KEY)
from naiba.labeler.engines.provider import build_messages
from naiba.labeler.export import write_export
from naiba.labeler.images import MAX_BATCH_IMAGES, validate_image_refs
from naiba.llm.profiles import resolve_profile_with_override
from naiba.llm.work_effort import capture_efforts, for_profile


def reverse_image(app: Any, body: dict) -> tuple[dict, int]:
    try:
        if not isinstance(body, dict) or set(body) - {
            LABELER_REVERSE_IMAGE_KEY, WORK_EFFORT_KEY, "model_key", "model_name", "system_prompt", "user_request",
        }:
            raise ValueError("请只提交当前图片、模型和反推要求")
        provider = str(body.get("model_key") or "").strip()
        model = str(body.get("model_name") or "").strip()
        if not provider or not model:
            raise ValueError("请先选择供应商和模型")
        system, note = body.get("system_prompt", ""), body.get("user_request", "")
        if any(not isinstance(v, str) or len(v) > 100000 for v in (system, note)):
            raise ValueError("每段提示词最多 100000 字")
        image, = validate_image_refs(Path(app.paths.data_dir), [body.get(LABELER_REVERSE_IMAGE_KEY)])
        profile = resolve_profile_with_override(app.config, provider, model)
        if profile.get("supports_images_explicit") is False:
            raise ValueError("所选模型已标为不支持图片，请选择视觉模型")
        effort = for_profile(profile, body.get(WORK_EFFORT_KEY, "auto"), follow=True)
        messages, error = build_messages(image["path"], note.strip() or "请反推这张图片，只返回可直接使用的正文。")
        if error:
            raise ValueError(error)
        if system.strip():
            messages.insert(0, {"role": "system", "content": system.strip()})
    except (LookupError, ValueError, TypeError) as exc:
        return {"error": str(exc)}, 400
    options = {**(app.config.runtime_guard_options() or {}), "stream": True, "lock_label": "图片反推",
               "request_attempts": 1, LABELER_REVERSE_SINGLE_SEND: True}
    try:
        with capture_efforts() as used:
            text = app.models.complete({**profile, WORK_EFFORT_KEY: effort}, messages, options, None)
        if not isinstance(text, str) or not text.strip():
            return {"error": "模型没有返回正文，请调整要求后重试"}, 502
        if getattr(app.models, "last_finish_reason", "") in {"length", "max_tokens", "max_output_tokens"}:
            return {"error": "达到输出上限，正文不完整，原稿已保留"}, 502
        return {"text": text, WORK_EFFORT_KEY: effort, WORK_USED_EFFORTS_KEY: used,
                "usage": getattr(app.models, "last_usage", {}) or {}}, 200
    except Exception as exc:
        # A failed read does not prove that the provider did not bill this image.
        return {"error": str(exc), "uncertain": not bool(re.search(r"HTTP 4\d\d\b", str(exc)))}, 502


def export_drafts(folder: Path, body: dict) -> dict:
    fmt, rows = body.get("format"), body.get("items")
    if fmt not in ("txt", "zip") or not isinstance(rows, list) or not 1 <= len(rows) <= MAX_BATCH_IMAGES:
        raise ValueError("请先选择要导出的正文")
    if fmt == "txt" and len(rows) != 1:
        raise ValueError("另存 TXT 只能选择一张图片")
    records = []
    used = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("text"), str) or not row["text"].strip():
            raise ValueError("没有可导出的正文")
        name = row.get("name")
        if not isinstance(name, str) or not name.lower().endswith(".txt") or len(name) > 1024:
            raise ValueError("请提供相对 TXT 文件名")
        for part in name.split("/"):
            if (not part or part != part.strip() or part.endswith(".")
                    or re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[1-9]", part.split('.')[0].rstrip(), re.I)
                    or re.search(r'[\\:*?"<>|\x00-\x1f]', part)):
                raise ValueError("文件名不安全，请检查子目录和名称")
        stem = name[:-4]
        if not stem.rsplit("/", 1)[-1]:
            raise ValueError("TXT 文件名不能为空")
        i = 1
        while name.casefold() in used:
            i += 1
            name = f"{stem}-{i}.txt"
        used.add(name.casefold())
        records.append({"relative_path": name, LABELER_APPROVED_TXT_KEY: row["text"]})
    uid = uuid.uuid4().hex[:12]
    if fmt == "zip":
        artifact = write_export(folder, records, "captions", custom_name=f"reverse-{uid}")
        return {**artifact, "suggested_name": "图片反推.zip"}
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"reverse-{uid}.txt"
    with path.open("xb") as output:
        output.write(rows[0]["text"].encode("utf-8"))
    return {"path": str(path), "suggested_name": Path(records[0]["relative_path"]).name, "count": 1}
