"""本轮"修改过的文件"汇总（原 server.py file_changes_from_runs 族）。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from naiba.core.attachments import _is_media_product_path

# 会实际改动磁盘文件的工具：只有这些成功调用会被记录到 assistant 消息的
# metadata.files（消息末尾"修改文件"总结 + 右侧文件面板的数据来源）。
FILE_MODIFY_TOOLS = frozenset({"write_file", "edit_file"})


def file_change_path(
    raw: str, workspace_dir: str | Path | None, *, historical: bool = False,
) -> str | None:
    """按 Run 冻结目录定位，不能确定时不借用进程目录或当前会话目录。"""
    if not isinstance(workspace_dir, (str, Path)) or not workspace_dir:
        return None
    root = Path(workspace_dir)
    if not root.is_absolute() or "\x00" in str(root) or "\x00" in raw:
        return None
    path = Path(raw)
    if historical:
        # 历史快照不含当时的用户主目录。展示时也不探测磁盘或跟随今天的链接。
        if raw.startswith(("http://", "https://")) or (path.parts and path.parts[0].startswith("~")):
            return None
        target = root / path
        return os.path.normpath(target) if target.is_absolute() else None
    # 与写入/编辑工具一致：先展开用户目录，再相对运行工作区解析真实地址。
    target = root / path.expanduser()
    return str(target.resolve()) if target.is_absolute() else None


def file_changes_from_runs(
    runs: list[dict[str, Any]], workspace_dir: str | Path | None = None,
) -> list[dict[str, str]]:
    """从一轮工具调用里汇总"本轮修改过的文件"。

    规则：
    - 只统计 FILE_MODIFY_TOOLS 且 success 的调用；
    - 只在汇总副本里把 path 固化到本轮的工作区，不改工具参数；
    - 同一路径多次写入只保留一条，操作类型以后一次为准（edit 覆盖 write）。

    返回 [{path, name, op}]，op ∈ {write, edit}；无改动返回 []。
    """
    result: list[dict[str, str]] = []
    index_by_key: dict[str, int] = {}
    for run in runs or []:
        if not isinstance(run, dict):
            continue
        tool = str(run.get("tool") or "")
        if tool not in FILE_MODIFY_TOOLS or not run.get("success"):
            continue
        arguments = run.get("arguments")
        if not isinstance(arguments, dict):
            continue
        raw = str(arguments.get("path") or "").strip()
        if not raw or raw.startswith(("http://", "https://")):
            continue
        # 图片/视频/音频这类多媒体产物由消息附件预览负责（原逻辑），
        # 不当作"修改过的文件"收进总结与右侧面板。
        if _is_media_product_path(raw):
            continue
        op = "edit" if tool == "edit_file" else "write"
        path = file_change_path(raw, workspace_dir) or raw
        # Windows 路径大小写不敏感：按同一落盘地址去重，展示名取自原始参数。
        key = path.replace("\\", "/").rstrip("/").lower()
        if key in index_by_key:
            result[index_by_key[key]]["op"] = op
            continue
        name = raw.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] or raw
        index_by_key[key] = len(result)
        result.append({"path": path, "name": name, "op": op})
    return result
