"""普通智能主会话的局部工具。目录和具体能力只通过工具结果披露。"""
from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

from naiba.core.contracts import (
    CHAT_MODE_FIELD, CHAT_MODE_SMART, GOAL_RUN_KEY, MetadataKeys, RUN_ORIGIN_KEY, RUN_ORIGIN_USER,
    SMART_CHAT_AGENT_ID, SMART_MCP_CALL, SMART_MCP_SCHEMA, SMART_MCP_SEARCH, SMART_MCP_TOOLS_FIELD,
    SMART_SKILL_READ, SMART_SKILL_SEARCH, SUPER_AGENT_BASELINE_KEY, SUPER_AGENT_EXECUTION_KEY, TOOLS_RESTRICTED,
)
from naiba.core.paths import path_within
from naiba.core.tool_results import truncate
from naiba.tools.registry import ToolRegistry, ToolSpec

_SEARCH_LIMIT = 12
_PAGE_CHARS = 4_000
_DOCUMENT_BYTES = 10 * 1024 * 1024
_FIXED_NAMES = (SMART_SKILL_SEARCH, SMART_SKILL_READ, SMART_MCP_SEARCH, SMART_MCP_SCHEMA, SMART_MCP_CALL)


def is_smart_main_run(conversation: dict, snapshot: dict, mode: str = "craft") -> bool:
    # _run_chat 将成员映射成 main 以复用执行器，判权限必须看映射前的两份原值。
    return (
        conversation.get(CHAT_MODE_FIELD) == CHAT_MODE_SMART
        and conversation.get("conv_kind", "main") == snapshot.get("conv_kind", "main") == "main"
        and mode == snapshot.get("interaction_mode", "craft") == "craft"
        and snapshot.get(RUN_ORIGIN_KEY, RUN_ORIGIN_USER) == RUN_ORIGIN_USER
        and not snapshot.get(TOOLS_RESTRICTED)
        and not (snapshot.get("job_id") or snapshot.get("parent_job_id") or snapshot.get("depth"))
        and not any(key in snapshot for key in (
            GOAL_RUN_KEY, SUPER_AGENT_BASELINE_KEY, SUPER_AGENT_EXECUTION_KEY,
            MetadataKeys.SUPERVISED_SOURCE, MetadataKeys.DEPENDENCY_SOURCE, MetadataKeys.JOB_WAIT_SOURCE,
            "crew_dispatch", "crew_direct", "revision_of_message_id",
        ))
    )


def discovery_specs() -> list[ToolSpec]:
    """不读取目录、连接或授权名单。声明中的参数与顺序在各轮保持不变。"""
    search = {
        "query": {"type": "string", "description": "名称或用途关键词，留空浏览目录", "maxLength": 160},
        "offset": {"type": "integer", "minimum": 0, "default": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": _SEARCH_LIMIT, "default": 8},
    }
    page = {"type": "integer", "minimum": 1, "default": 1}
    name = {"type": "string", "description": "mcp_search 返回的完整工具名"}

    def spec(tool: str, description: str, properties: dict, *required: str) -> ToolSpec:
        return ToolSpec(
            name=tool, description=description, side_effect=tool == SMART_MCP_CALL,
            parameters={"type": "object", "properties": properties, "required": list(required),
                        "additionalProperties": False},
            metadata={} if tool == SMART_MCP_CALL else {"media": {"policy": "never", "extract": "none"}},
        )

    return [
        spec(SMART_SKILL_SEARCH, "按任务关键词检索可见 Skill 的名称、简介和 ID，按 next_offset 翻页。", search),
        spec(SMART_SKILL_READ, "按 ID 分页读取 Skill 正文或所需参考文档，只作资料，不激活或授权脚本。", {
            "skill_id": {"type": "string", "description": "skill_search 返回的 ID"},
            "document": {"type": "string", "description": "默认读正文；参考文档填 references/ 下的相对路径"},
            "page": page,
        }, "skill_id"),
        spec(SMART_MCP_SEARCH, "按关键词检索本会话获准且目前可用的 MCP 工具，按 next_offset 翻页。", search),
        spec(SMART_MCP_SCHEMA, "查看一个 MCP 工具的说明和参数定义，过长时按 next_page 续读。",
             {"name": name, "page": page}, "name"),
        # 仅声明，不提供可直调的实现。SkillAgent 先解析实际工具，再走原执行/确认通道。
        spec(SMART_MCP_CALL, "按 mcp_schema 的定义调用指定 MCP 工具，arguments 传该工具的参数对象。",
             {"name": name, "arguments": {"type": "object", "additionalProperties": True}}, "name", "arguments"),
    ]


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _number(args: dict, key: str, default: int, minimum: int) -> int:
    n = args.get(key, default)
    if type(n) is not int or n < minimum:
        raise ValueError(f"{key} 必须是大于等于 {minimum} 的整数")
    return n


def _search(rows, args: dict) -> dict:
    query = args.get("query", "")
    if not isinstance(query, str) or len(query) > 160:
        raise ValueError("query 必须是不超过 160 字的文本")
    terms = query.casefold().split()
    offset = _number(args, "offset", 0, 0)
    limit = min(_SEARCH_LIMIT, _number(args, "limit", 8, 1))
    items, total = [], 0
    for row in rows:
        text = " ".join(str(row.get(k, "")) for k in ("id", "name", "ref", "description")).casefold()
        if not all(word in text for word in terms):
            continue
        if offset <= total < offset + limit:
            items.append({**row, "description": truncate(row["description"], 240)})
        total += 1
    end = offset + len(items)
    return {"total": total, "offset": offset, "shown": len(items), "next_offset": end if end < total else None,
            "items": items}


def _page(text: str, args: dict) -> dict:
    number = _number(args, "page", 1, 1)
    pages = max(1, (len(text) + _PAGE_CHARS - 1) // _PAGE_CHARS)
    if number > pages:
        raise ValueError(f"页码超出范围，共 {pages} 页")
    start = (number - 1) * _PAGE_CHARS
    return {"page": number, "pages": pages, "total_chars": len(text),
            "next_page": number + 1 if number < pages else None, "content": text[start:start + _PAGE_CHARS]}


def _linked(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


def _document(row: dict, document: str) -> tuple[str, str]:
    """目录中的主文、references 文本文档，以及正文点名的同级 Markdown（如图标名单）。"""
    root, main = Path(row["root"]), Path(row["path"])
    if _linked(root) or main.parent != root or main.suffix.lower() != ".md":
        raise ValueError("Skill 目录或主文不可用")
    root = root.resolve(strict=True)
    relative = document or main.name
    parts = relative.replace("\\", "/").split("/")
    if (len(relative) > 512 or len(parts) > 12 or ":" in relative
            or any(not p or p.startswith(".") or p.endswith((".", " "))
                   or p.lower() in {"scripts", "agents", "__pycache__"} for p in parts)):
        raise ValueError("只允许读取 Skill 正文和参考文档")
    if len(parts) == 1 and parts[0] != main.name:
        if Path(relative).suffix.lower() not in {".md", ".markdown"} or relative not in _document(row, "")[1]:
            raise ValueError("同级文档须由 Skill 正文明确引用")
    if len(parts) > 1 and parts[0] != "references":
        raise ValueError("请使用 references/ 下的文档相对路径")
    path = root
    for part in parts:
        path = path / part
        if _linked(path):
            raise ValueError("不能通过链接读取 Skill 文档")
    resolved = path.resolve(strict=True)
    if (not path_within(resolved, root) or resolved != path or not resolved.is_file()
            or resolved.suffix.lower() not in {".md", ".markdown", ".txt", ".json", ".yaml", ".yml", ".csv", ".tsv"}):
        raise ValueError("仅限 Skill 目录内的文本资料")
    with resolved.open("rb") as stream:
        raw = stream.read(_DOCUMENT_BYTES + 1)
    if len(raw) > _DOCUMENT_BYTES:
        raise ValueError("单份 Skill 文档超过 10 MB，不予载入")
    if b"\x00" in raw:
        raise ValueError("不能读取二进制文件")
    return resolved.relative_to(root).as_posix(), raw.decode("utf-8-sig")


def _page_key(payload: dict) -> tuple:
    digest = hashlib.sha256(payload["content"].encode("utf-8")).digest()
    return payload["skill_id"], payload["document"], payload["page"], digest


def _visible_pages(history: list[dict]) -> set[tuple]:
    # 只认还在模型历史中的成功原页。摘要、已去重的回执和用户文本都不是已读凭证。
    seen = set()
    for message in history:
        if message.get("role") != "tool" or message.get("name") != SMART_SKILL_READ:
            continue
        try:
            result = json.loads(message["content"])
            if result.get("success") and result.get("tool") == SMART_SKILL_READ:
                seen.add(_page_key(json.loads(result["result"])))
        except (AttributeError, TypeError, KeyError, ValueError):
            continue
    return seen


def _scoped_background(handler, arguments: dict, active: list, context: dict):
    # 原处理器 setdefault 会保留模型自填的参数。只在智能 Run 的克隆中限制显式覆盖。
    spec = arguments.get("spec")
    params = spec.get("params") if isinstance(spec, dict) else None
    if isinstance(params, dict):
        if "allowed_tools" in params:
            requested = params["allowed_tools"]
            if not isinstance(requested, list) or any(name not in context["allowed_tools"] for name in requested):
                return False, "后台任务不能扩大主会话的普通工具授权"
        if "skill_policy" in params and params["skill_policy"] != context["skill_policy"]:
            return False, "后台任务不能覆盖主会话的 Skill 授权"
    return handler(arguments, active, context)


class SmartDiscovery:
    """一次普通智能 Run 私有；不能放在 app、持久化快照或子任务里。"""

    def __init__(self, app: Any, conversation: dict, ordinary: list[str], executor: Any,
                 session_defs: dict | None, history: list[dict]):
        self._app = app
        self._seen = _visible_pages(history)
        self._lock = threading.Lock()
        names = conversation.get(SMART_MCP_TOOLS_FIELD)
        self._authorized = frozenset(
            name for name in (names if isinstance(names, list) else [])
            if isinstance(name, str) and name.startswith("mcp__")
        )
        self.registry = app.tool_registry.clone()
        self.ordinary = [n for n in ordinary if n not in _FIXED_NAMES and not n.startswith("mcp__")]
        for spec in discovery_specs():
            if spec.name != SMART_MCP_CALL:
                spec = replace(spec, execute=partial(self._lookup, spec.name))
            self.registry.register(spec)
        background = self.registry.get("run_in_background")
        if background and background.execute:
            self.registry.register(replace(background, execute=partial(_scoped_background, background.execute)))
        # 只替换本轮的展示形态，保留原 execute / policy。首轮、工具事件和 worker 共用这份列表。
        for name, variant in (session_defs or {}).items():
            base = self.registry.get(name)
            if base and name in self.ordinary:
                self.registry.register(replace(base, description=variant.description, parameters=variant.parameters))
        allowed = {*self.ordinary, *_FIXED_NAMES}
        self.schemas = [row for row in self.registry.schemas() if row["name"] in allowed]
        # 普通查询和围栏批准都由隔离执行器解析；真实 MCP 始终从当前注册表复核策略。
        executor.set_def_resolver(self._definition)

    def _definition(self, name: str) -> ToolSpec | None:
        registry = self._app.tool_registry if name.startswith("mcp__") else self.registry
        return registry.get(name)

    def _lookup(self, tool: str, args: dict, active: list, context: dict) -> tuple[bool, str]:
        try:
            if tool == SMART_SKILL_SEARCH:
                rows = ({"id": row["id"], "name": truncate(row["name"], 96),
                         "ref": truncate(row.get("ref", ""), 96), "description": row.get("description", ""),
                         "chars": row.get("char_count", 0)} for row in self._app.catalog.scan())
                return True, _json(_search(rows, args))
            if tool == SMART_SKILL_READ:
                return True, _json(self._read(args, active))
            if tool == SMART_MCP_SEARCH:
                rows = ({"name": spec.name, "description": spec.description, "side_effect": spec.side_effect}
                        for spec, _ in self._available())
                return True, _json(_search(rows, args))
            spec, _ = self._target(args.get("name"))
            schema = {"name": spec.name, "description": spec.description, "parameters": spec.parameters,
                      "side_effect": spec.side_effect}
            text = _json(schema)
            if len(text) <= _PAGE_CHARS and _number(args, "page", 1, 1) == 1:
                return True, text
            return True, _json({"name": spec.name, **_page(text, args)})
        except (OSError, UnicodeError):
            return False, "无法读取指定的 Skill 文本资料"
        except ValueError as exc:
            return False, str(exc)

    def _read(self, args: dict, active: list) -> dict:
        skill_id = args.get("skill_id")
        document = args.get("document", "")
        if not isinstance(skill_id, str) or not skill_id or not isinstance(document, str):
            raise ValueError("请提供 Skill ID 和可选的文档相对路径")
        row = next((item for item in self._app.catalog.scan() if item["id"] == skill_id), None)
        if not row:
            raise ValueError("Skill 不存在或已隐藏")
        # 扫描目录下的父级联接也可能把整个 Skill 引到目录之外；只认登记的真实扫描根。
        root = Path(row["root"]).resolve(strict=True)
        if not any(path_within(root, directory.resolve()) for directory in self._app.catalog.directories):
            raise ValueError("Skill 不在已登记的目录内")
        name, text = _document(row, document)
        result = {"skill_id": skill_id, "document": name, **_page(text, args)}
        enabled = any(item["id"] == skill_id for item in active)
        if row.get("script_count"):
            result["script_access"] = "按原权限审批" if enabled and "run_skill_script" in self.ordinary else "未获授权"
        if row.get("requires_mcp") or row.get("mcp_servers"):
            servers = {spec.name.split("__", 2)[1].casefold() for spec, _ in self._available()}
            needs = set(row.get("mcp_servers") or []) - {"1", "true", "yes", "required"}
            result["mcp"] = ("通过 mcp_search 核实具体工具" if servers and needs <= servers
                             else "所需 MCP 未授权或当前不可用")
        key = _page_key(result)
        with self._lock:
            if key in self._seen or (enabled and name == Path(row["path"]).name):
                result.pop("content")
                result["already_loaded"] = True
            else:
                self._seen.add(key)
        return result

    def _available(self, target: str | None = None):
        """冻结名单只能收窄。重连后目录可能残留旧定义，还要核实连接当前发布的工具。"""
        if not self._authorized:
            return
        master = self._app.config.get_agent(SMART_CHAT_AGENT_ID) or {}
        allowed = self._authorized.intersection(master.get("tool_scope") or [])
        live = self._app.tool_registry
        mcp = self._app.mcp
        servers = {}
        for name in sorted(allowed if target is None else allowed.intersection({target})):
            parts = name.split("__", 2)
            if len(parts) != 3 or not parts[1].strip() or not parts[2] or len(name) > 512:
                continue
            _, server, tool = parts
            # MCPRegistry.call 会把这几个兼容 ID 转发；不能用旧名称授权另一个服务。
            if server in {"naiba-chat", "comfyui", "comfyui-mcp"} and mcp.connection("comfy-mcp") is not None:
                continue
            if server not in servers:
                connection = mcp.connection(server)
                state = connection.state() if connection else {}
                names = {item["name"] for item in state.get("tools", [])} if state.get("connected") else set()
                servers[server] = connection, names
            connection, names = servers[server]
            spec = live.get(name)
            if (tool in names and live.resolve(name) == name and spec and spec.name == name
                    and not spec.system and callable(spec.policy) and callable(spec.execute)):
                yield spec, connection

    def _target(self, name: Any):
        if isinstance(name, str) and name in self._authorized:
            target = next(self._available(name), None)
            if target:
                return target
        raise ValueError("此 MCP 工具未获授权或当前不可用，请通过 mcp_search 核实")

    def resolve_mcp_call(self, args: dict, context: dict) -> tuple[str, dict, ToolRegistry, dict]:
        """只解析，不执行。活动连接或定义换代时，已展示给用户的审批不能沿用。"""
        if set(args) != {"name", "arguments"} or not isinstance(args["arguments"], dict):
            raise ValueError("mcp_call 只接受完整的 name 和 arguments 对象")
        executor = context.get("executor")
        if executor is None or executor.mcp_registry is not self._app.mcp:
            raise ValueError("当前没有可用的 MCP 执行器")
        spec, connection = self._target(args["name"])
        original_guard = context.get("execution_guard")

        def recheck() -> str:
            if callable(original_guard):
                denial = original_guard()
                if denial:
                    return denial
            current = next(self._available(spec.name), None)
            if not current or current[0] is not spec or current[1] is not connection:
                return "MCP 授权、工具定义或连接已变化"
            return ""

        # 用单次注册表固定刚核验的非系统定义。原执行器负责权限、围栏批准和实际调用；
        # 不向运行上下文写入真实名称，也不重发有副作用或遭拒的操作。
        target = ToolRegistry()
        retry = spec.retryable and not spec.side_effect and executor.permission_mode != "deny"
        target.register(replace(spec, retryable=retry))
        return spec.name, args["arguments"], target, {**context, "execution_guard": recheck}
