# -*- coding: utf-8 -*-
"""媒体采集器：在**工具产出的那一刻**按工具声明提取媒体并托管缓存。

设计要点（与维护说明 §3.2 分层、§九.9/§九.17 教训一致）：

- **唯一生产点**：工具原始 result 只在 ``skills/agent.py`` 构造 run 时可见
  （``display_tool_run`` 已按工具脱敏——`vision_analyze` 装载形态的 path/thumb 会被剥掉）。
  因此采集必须在这里发生，而不是等轮末扫事件/扫文本；取消与失败路径也从事件里
  带回同一份记录，不再依赖"重新扫一遍原始结果"（那两条路径拿不到原始结果）。
- **声明驱动**：是否提取、怎么提取、是否显示由 ``ToolSpec.metadata["media"]``
  （``core/media_types.py`` 契约、``tools/registry.py::MEDIA_DECLARATIONS`` 表）决定；
  不再按工具名硬编码集合、不再无条件正则扫描。
- **先截断再落盘**：候选按类型分桶（图 20 / 视频 8 / 音频 8）预截断后才复制/下载
  并生成缩略图——否则"列一次目录"会把几百张图拷进 data 目录并生成几百张缩略图卡住
  （超限部分向前端标注"共 N 张，仅显示前 M 张"，不静默）。
- **只对成功结果提取**：失败/待确认（``NEED_CONFIRM:``）的结果里出现的路径不是产物
  （错误信息常含路径），旧实现会把它们渲染成指向不存在文件的破图卡片。
- 不捕获可变配置：data_dir/imaging 每次调用经 config 实时解析（不闭包捕获装配期值）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import urllib.error
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

from naiba import net as net_io
from naiba.core.contracts import MEDIA_ORIGINAL_PATH
from naiba.core.media_types import (
    MEDIA_BUCKET_LIMITS,
    media_kind_of,
    truncate_by_kind,
)
from naiba.core.paths import path_within
from naiba.storage.media import (
    _ensure_webp_thumb,
    existing_content_path,
    is_managed_cache_path,
    local_media_original,
)

logger = logging.getLogger("naiba.storage.media_collect")

# 结构化媒体记录里存放"真实路径/URL"的键（识别到即产出单个附件，并携带其
# thumb/name 元数据，随后停止递归，避免把 name/thumb_path 当成独立附件再扫一遍）。
_SOURCE_KEYS = ("path", "source", "url", "view_url", "file")
_THUMB_KEYS = ("thumb_path", "thumbnail", "thumb_url")
_NAME_KEYS = ("name", "filename")
# 纯文本结果里的路径兜底（盘符路径与 URL）；截断尾部标点。
# 盘符段同时认正斜杠与反斜杠（2026-10-06 出卡修复）：工具输出 `D:/out/a.mp4`
# 与 `D:\out\a.mp4` 同样合法，只认反斜杠会漏抓正斜杠路径。
_TEXT_PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/][^\r\n\"']+|https?://[^\s\"']+)")
# 路径在中文/全角散文里会黏上后缀（write_file 返回「已写入 C:\a.png（12 字符）」，
# 旧实现在这里判失败 → 写出的图片既无"修改文件"chip、也无媒体卡，产物彻底不可见）。
# 截断点取首个散文终止符；**不含** `:`（盘符/URL 用）与空格（路径可含空格）。
_PROSE_TERMINATORS = "（(，,。；;！!？?、）)】]}\"'“”‘’<>"
# CJK 字符在 URL 里必然被百分号编码，出现即说明 URL 结束（"见 https://x/a.png，谢谢"）。
_CJK_RE = re.compile(r"[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")

EMPTY_RESULT: dict[str, Any] = {"media": [], "truncated": None}


def _within_scope_dirs(source: str, scope_dirs: list[Path]) -> bool:
    """候选媒体是否落在 ``intent_gated`` 工具的本轮枚举范围内。

    只认范围内的本地路径；URL（http/https）不属于任何目录，一律不采集。
    路径解析失败按范围外处理（宁缺毋滥，不误报）。
    """
    text = str(source or "").strip()
    if not text:
        return False
    lowered = text.lower()
    if lowered.startswith("http://") or lowered.startswith("https://"):
        return False
    try:
        path = Path(text).expanduser().resolve()
    except OSError:
        return False
    return any(path_within(path, root) for root in scope_dirs)


class MediaCollector:
    """按声明提取工具产物媒体（宿主托管缓存），返回可内嵌进会话记录的小型记录。"""

    def __init__(self, config: Any, paths: Any = None, on_cached: Any = None) -> None:
        # config 只作为"取数入口"保存：data_dir / imaging 每次调用实时解析，
        # 避免闭包捕获装配期可变状态（教训 9/17）。
        self._config = config
        self._paths = paths
        # on_cached：**产物真正落进 data/generated 之后**调用（宿主据此触发 generated
        # 目录自己的后台清理）。generated 此前没有独立触发点，只能蹭"上传"便车——
        # 只生成不上传的场景（纯 Job / 工具出图）再大也永不清。回调由宿主注入，
        # 这里只负责"写盘成功就通知一次"，不关心它做什么；回调异常不得打断采集。
        self._on_cached = on_cached

    # ---- 对外唯一入口 ----
    def collect(
        self,
        run: dict[str, Any],
        declaration: dict[str, str],
        *,
        intent: bool = False,
        scope_dirs: list[Path] | None = None,
        crew_artifacts: Any = None,
    ) -> dict[str, Any]:
        """从一次工具调用的原始 run 提取媒体。

        返回 ``{"media": [record, ...], "truncated": {...} | None}``；
        record = ``{kind, name, source, thumb_path}``（仅路径/元数据，不含字节）。

        ``scope_dirs``：``intent_gated`` 工具的附图范围（本轮枚举的目标目录，
        解析后的绝对路径）。给出时只采集范围内的本地媒体——目录/文本里偶然
        出现的其他历史图片路径不是本轮产物，不得自动成为附图（真实事故
        2026-10：共享工作区里的旧图被目录枚举结果带出）。``None`` = 无范围
        信息，维持原行为（inline 类工具不走这条过滤）。
        """
        policy = str((declaration or {}).get("policy") or "inline")
        extract = str((declaration or {}).get("extract") or "scan")
        if extract == "none" or policy == "never":
            return dict(EMPTY_RESULT)
        if not bool((run or {}).get("success")):
            return dict(EMPTY_RESULT)
        text = str((run or {}).get("result") or "")
        if not text or text.startswith("NEED_CONFIRM:"):
            return dict(EMPTY_RESULT)
        if policy == "intent_gated" and not intent:
            return dict(EMPTY_RESULT)

        candidates = _candidates_from_result(text, extract, tool=str((run or {}).get("tool") or ""))
        if not candidates:
            return dict(EMPTY_RESULT)
        if policy == "intent_gated" and scope_dirs is not None:
            # root 也必须 resolve：CI 短路径环境（8.3 名，如 naiba~1）下调用方传来的
            # 目录与候选文本里的路径形态可能不同，relative_to 是纯词法比较会全判范围外。
            roots: list[Path] = []
            for root in scope_dirs:
                try:
                    roots.append(Path(root).expanduser().resolve())
                except OSError:
                    continue
            candidates = [
                candidate
                for candidate in candidates
                if _within_scope_dirs(str(candidate.get("source") or ""), roots)
            ]
            if not candidates:
                return dict(EMPTY_RESULT)
        deduped = _dedupe_candidates(candidates)
        kept, truncated = truncate_by_kind(deduped)
        data_dir = Path(self._config.resolve_data_dir()).resolve()
        imaging = dict((self._config.data or {}).get("imaging") or {})
        # Read/display tools may return input images. Only producer receipts can publish new files.
        tool = str(run.get('tool') or '')
        produced = tool in {'pwsh','run_skill_script','vision_image_ops','pdf_render_pages','pdf_zoom_region',
                            'extract_frames'} or tool.startswith('job:')
        records = [
            record
            for candidate in kept
            if (record := self._materialize(candidate, data_dir, imaging, crew_artifacts=crew_artifacts, produced=produced)) is not None
        ]
        return {"media": _dedupe_records(records), "truncated": truncated}

    # ---- 落盘：把候选变成"可服务、可展示"的记录 ----
    def _materialize(
        self, candidate: dict[str, str], data_dir: Path, imaging: dict[str, Any], *, crew_artifacts: Any = None, produced: bool = False
    ) -> dict[str, Any] | None:
        source = str(candidate.get("source") or "")
        kind = media_kind_of(source) or media_kind_of(candidate.get("name"))
        if not kind:
            return None
        parsed = urllib.parse.urlparse(source)
        query = urllib.parse.parse_qs(parsed.query)
        local_path = Path(source).expanduser()
        try:
            is_local_file = local_path.is_file()
        except OSError as exc:  # 路径非法（超长/权限）：当作非本地文件，保留 URL 形态
            logger.warning("媒体候选路径无法访问：source=%s error=%s", source, exc)
            is_local_file = False
        name = (
            str(candidate.get("name") or "")
            or (local_path.name if is_local_file else Path((query.get("filename") or [parsed.path])[0]).name)
            or "生成结果"
        )
        thumb_path = str(candidate.get("thumb_path") or "")
        original = None
        if crew_artifacts and is_local_file:
            path = local_path.resolve()
            if path.is_relative_to(crew_artifacts.directory):
                crew_artifacts.record(path,name)
                return {'kind':kind,'name':name,'source':str(path),'thumb_path':str(path)}
            from naiba.crew.artifacts import ROOT
            if path.is_relative_to(Path(crew_artifacts.workspace) / ROOT):
                return None  # A path to another task is not evidence of ownership.
            if produced and not path.is_relative_to(data_dir/'uploads') and (
                    path.is_relative_to(crew_artifacts.workspace) or path.is_relative_to(data_dir)):
                with path.open('rb') as stream:
                    source = crew_artifacts.store_stream(stream,name)
                return {'kind':kind,'name':name,'source':source,'thumb_path':source}
        is_local_comfy = (
            parsed.scheme in {"http", "https"}
            and parsed.hostname in {"127.0.0.1", "localhost"}
            and parsed.port == 8188
        )
        # 宿主（而非模型）负责把产物收进缓存：预览持久、且任意输出路径不必进入
        # /api/file 的允许根（工作区外路径仍不可读）。
        if is_local_comfy or is_local_file:
            uploads_dir = (data_dir / "uploads").resolve()
            try:
                already_cached = is_local_file and path_within(local_path.resolve(), uploads_dir)
            except OSError as exc:
                logger.warning("媒体候选路径解析失败：source=%s error=%s", source, exc)
                already_cached = False
            if not already_cached and is_managed_cache_path(data_dir, local_path):
                # 来源本身就落在宿主图片缓存树内（generated / uploads / backgrounds / avatars）：
                # 它已经被 /api/file 托管，再复制一份进 generated 只是**同一字节写第二遍**。
                # 直接原位复用；缩略图仍按需补齐（与缓存产物同一命名约定）。
                already_cached = True
                if not thumb_path:
                    thumb_path = _ensure_webp_thumb(local_path.resolve(), imaging) or source
            if not already_cached:
                # 预读窗口 + 一次内容命中查询：本地来源先读一小段，问一次"这份内容是否
                # 已在 generated 里"。命中则整份字节一个都不写（连临时文件都不建）——
                # 同一产物被多条消息反复引用是重复写入的主要来源。查询失败一律按
                # "未命中"处理（退化成旧行为），绝不让探测本身打断采集。
                generated_dir = (data_dir / "generated").resolve()
                head = _read_head(local_path) if is_local_file else b""
                try:
                    cached_before = (
                        existing_content_path(generated_dir, head) if head else None
                    )
                except OSError as exc:
                    logger.warning("产物缓存探测失败，按未命中处理：error=%s", exc)
                    cached_before = None
                try:
                    generated_dir.mkdir(parents=True, exist_ok=True)
                    destination = _cache_by_content(
                        source, local_path, is_local_comfy, generated_dir, name,
                        head=head, existing=cached_before,
                    )
                    # 缓存按内容复用，原件位置属于本次调用，不能由缓存名反推。
                    if is_local_file and not crew_artifacts:
                        original = local_media_original(local_path)
                    source = str(destination)
                    # 写盘成功才通知宿主（generated 目录自己的后台清理触发点）；
                    # 命中既有缓存时没有新写盘，不必触发（清理由上一次落盘的那轮负责）。
                    if destination != cached_before:
                        self._notify_cached()
                    if not thumb_path:
                        thumb_path = _ensure_webp_thumb(destination, imaging)
                        if not thumb_path:
                            # 缩略图不可得（GIF/视频/音频/损坏图片）时退化为主图，保证可显示。
                            thumb_path = source
                except (OSError, urllib.error.URLError, ValueError) as exc:
                    # 缓存失败不静默：记日志并保留原来源（ComfyUI /view 由 /api/file 代理显示）。
                    logger.warning("媒体缓存失败，保留原来源：source=%s error=%s", source, exc)
        # 落地校验：本地路径必须真实存在，否则**丢弃**该记录。
        # 否则会给消息挂上一张必然 403/404 的破图（真实事故：脚本 stdout 中文乱码 →
        # 路径不存在 → 前端渲染出破损图像）；URL 仍保留（ComfyUI /view 由 /api/file 代理）。
        if parsed.scheme not in {"http", "https"}:
            try:
                if not Path(source).expanduser().is_file():
                    logger.info("媒体候选落地失败（本地文件不存在），丢弃：source=%s", source)
                    return None
            except OSError as exc:
                logger.warning("媒体候选落地校验失败，丢弃：source=%s error=%s", source, exc)
                return None
        record = {"kind": kind, "name": name, "source": source, "thumb_path": thumb_path}
        if original is not None:
            record[MEDIA_ORIGINAL_PATH] = str(original)
        return record

    def _notify_cached(self) -> None:
        """通知宿主"刚往 generated 落了一份产物"；回调异常不得影响采集链路。"""
        callback = self._on_cached
        if callback is None:
            return
        try:
            callback()
        except Exception as exc:  # noqa: BLE001 - 采集的副作用绝不打断工具执行
            logger.warning("产物落盘回调失败：%s", exc)


# 预读窗口：判断「本地来源的内容是否已在 generated 缓存里」时只看这么多字节。
# 判定本身是**逐字节前缀比较**（全等才算命中），窗口大小只影响"要读多少"、不影响正确性；
# 1MiB 足以让同尺寸的不同图片在第一轮比较就被区分开。
_HEAD_PROBE_BYTES = 1024 * 1024


def _read_head(path: Path) -> bytes:
    """读取本地来源的前 ``_HEAD_PROBE_BYTES`` 字节；读不了（权限/竞态）返回空。"""
    try:
        with path.open("rb") as stream:
            return stream.read(_HEAD_PROBE_BYTES)
    except OSError as exc:
        logger.warning("产物预读失败（将退化为完整落盘）：path=%s error=%s", path, exc)
        return b""


def _cache_by_content(
    source: str,
    local_path: Path,
    is_local_comfy: bool,
    generated_dir: Path,
    name: str,
    *,
    head: bytes = b"",
    existing: Path | None = None,
) -> Path:
    """把产物按**内容哈希**收进 generated 缓存，返回落盘路径。

    缓存键必须是**内容**而不是来源：ComfyUI 每次生成都复用同一个文件名
    （`lumine_cute_00002_.png` 会被覆盖），若按 URL 命中旧缓存就会显示上一次的图
    （用户实测："Job 刚跑完，显示的却是旧图"）。这里流式读取来源、边算 sha256 边写
    临时文件，再原子改名为 `<内容哈希16>_<name>`；同内容已存在时复用（去重），
    内容变化则自然落到新文件——顺带让 `/api/file` 的浏览器缓存不会命中旧内容。

    **不再无条件整份重写**：``existing`` 是调用方已查到的同内容缓存文件（``head`` 是它
    用来判定的来源前缀）。命中时直接复用既有文件，临时文件与随后的 rename 全部省掉。
    旧实现在这条路径上「同内容也先写一份临时文件再删」，同一份内容被再次采集一次就白写
    一遍整份字节（实测真实缓存 138.8MB 里有 40.6MB 是这类重复）。

    失败（网络/磁盘/权限）由调用方兜底（保留原来源并记日志）。
    """
    if existing is None and head:
        existing = existing_content_path(generated_dir, head)
    if existing is not None:
        # 同内容已在缓存里：不写临时文件、不改名，直接复用既有文件。
        return existing
    temp = generated_dir / f".{uuid.uuid4().hex}.part"
    digest = hashlib.sha256()
    try:
        if is_local_comfy:
            # 网络流不可 seek：head 作废（本分支调用方不会传 head），整份流式读。
            reader = net_io.open(source, timeout=120)
        else:
            reader = local_path.open("rb")
        with reader as stream, temp.open("wb") as writer:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                writer.write(chunk)
    except Exception:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    destination = generated_dir / f"{digest.hexdigest()[:16]}_{name}"
    if destination.is_file() and destination.stat().st_size > 0:
        temp.unlink(missing_ok=True)
    else:
        temp.replace(destination)
    return destination


def _candidates_from_result(result: str, extract: str, *, tool: str = "") -> list[dict[str, str]]:
    """按提取策略从工具结果里取出媒体候选（保持出现顺序）。"""
    text = str(result or "")
    if extract == "structured":
        try:
            payload = json.loads(text)
        except (json.JSONDecodeError, TypeError, ValueError):
            # 声明为结构化却给出散文：合法情形（vision_analyze 的"分析形态"返回文字描述，
            # 同一工具另一形态才返回媒体记录），按"本次无媒体"处理并留 debug 痕迹；
            # 严格不回退文本扫描，避免把散文里提到的路径当成本轮产物。
            logger.debug("工具结果非 JSON，按无媒体处理：tool=%s head=%s", tool, text[:120])
            return []
        candidates: list[dict[str, str]] = []
        _visit(payload, candidates)
        return candidates
    # scan：结构化优先，失败回退文本路径扫描（与旧 extract_attachments 口径一致）。
    # JSON 解析成功时按 scan 口径递归（prose=True：字符串值里的散文内嵌路径也抓）。
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, TypeError, ValueError):
        return [
            {"source": source, "name": "", "thumb_path": ""}
            for source in _text_media_sources(text)
        ]
    candidates = []
    _visit(payload, candidates, prose=True)
    return candidates


# HTML 实体形式的引号/尖括号/&。网页源码里的属性值（Bing 图片结果的
# `m="{&quot;murl&quot;:&quot;https://…jpg&quot;,…}"`）里没有空白，URL 正则会把
# `&quot;,&quot;murl&quot;:&quot;` 连同后面整串字段吞成一条网址（2026-12-12 会话图片预览异常）。
# 只还原这几个带分号的实体，不用 html.unescape：它会把 `&sect=`、`&notify=` 这类
# 无分号的旧式实体误还原，破坏 ComfyUI /view?…&subfolder=&type=… 之类的查询串。
_MARKUP_ENTITY_RE = re.compile(r"&(?:quot|apos|lt|gt|amp|#0*34|#0*39|#x0*22|#x0*27);", re.IGNORECASE)
_MARKUP_ENTITY_CHARS = {
    "quot": '"', "apos": "'", "lt": "<", "gt": ">", "amp": "&",
    "#34": '"', "#39": "'", "#x22": '"', "#x27": "'",
}


def _unescape_markup_quotes(text: str) -> str:
    """把文本里的引号/尖括号/& 实体还原成字面字符，让 URL 在引号处正常终止。

    最多两轮，覆盖 `&amp;quot;` 这类双重转义。
    """
    if "&" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        key = match.group(0)[1:-1].lower()
        if key.startswith("#") and key[1:].isdigit():
            key = f"#{int(key[1:])}"
        elif key.startswith("#x"):
            key = f"#x{key[2:].lstrip('0')}"
        return _MARKUP_ENTITY_CHARS.get(key, match.group(0))

    for _ in range(2):
        replaced = _MARKUP_ENTITY_RE.sub(_replace, text)
        if replaced == text:
            break
        text = replaced
    return text


def _text_media_sources(text: str) -> list[str]:
    """纯文本里可识别的媒体路径/URL（按出现顺序，已去掉黏在路径后的散文后缀）。

    两类来源的边界处理**必须分开**（实测教训）：
    - URL（http/https）：只去掉**尾部**标点，**绝不按内部标点截断**——ComfyUI 产物 URL 形如
      `http://127.0.0.1:8188/view?filename=a.png&subfolder=&type=output`，按 `?` 截断会得到
      `.../view` 从而判定"不是媒体"（Job 完成后图片不显示的真实根因）；
    - Windows 路径：在散文终止符处截断（`已写入 C:\\a.png（12 字符）` 的中文后缀会黏住路径），
      终止符不含 `:`（盘符）与空格（路径可含空格）。
    """
    sources: list[str] = []
    for raw in _TEXT_PATH_RE.findall(_unescape_markup_quotes(str(text or ""))):
        if raw.lower().startswith(("http://", "https://")):
            cjk = _CJK_RE.search(raw)
            if cjk:
                raw = raw[: cjk.start()]
            candidate = raw.rstrip(" .,;:!?)]}>）】」，。；、！？")
        else:
            cut = len(raw)
            for marker in _PROSE_TERMINATORS:
                position = raw.find(marker)
                if 0 <= position < cut:
                    cut = position
            candidate = raw[:cut].rstrip(" .,;:、，。；：")
        if media_kind_of(candidate):
            sources.append(candidate)
    return sources


def _visit(value: Any, out: list[dict[str, str]], *, prose: bool = False) -> None:
    """递归扫描结果，收集媒体来源（结构化记录优先，命中即不再深入该节点）。

    ``prose=True``（仅 scan 模式传入）：字符串值整串不命中媒体扩展名时，回退
    ``_text_media_sources`` 扫内嵌路径——JSON 里的散文（如
    ``{"msg": "已保存到 D:\\a.mp4（完成）"}``）不再静默丢失。
    structured 模式必须保持 ``prose=False``：严格不回退文本扫描是既有契约
    （vision_analyze 分析形态返回散文是合法情形，散文里提到的路径不是本轮产物）。
    """
    if isinstance(value, str):
        if media_kind_of(value):
            out.append({"source": value, "name": "", "thumb_path": ""})
        elif prose:
            for source in _text_media_sources(value):
                out.append({"source": source, "name": "", "thumb_path": ""})
        return
    if isinstance(value, list):
        for item in value:
            _visit(item, out, prose=prose)
        return
    if not isinstance(value, dict):
        return
    media_source = next(
        (
            str(value[key])
            for key in _SOURCE_KEYS
            if isinstance(value.get(key), str) and media_kind_of(str(value[key]))
        ),
        "",
    )
    if media_source:
        thumb = next(
            (str(value[key]) for key in _THUMB_KEYS if isinstance(value.get(key), str)), ""
        )
        name = next((str(value[key]) for key in _NAME_KEYS if isinstance(value.get(key), str)), "")
        out.append({"source": media_source, "name": name, "thumb_path": thumb})
        return
    for item in value.values():
        _visit(item, out, prose=prose)


def _dedupe_candidates(candidates: list[dict[str, str]]) -> list[dict[str, str]]:
    """候选级去重：同来源只留一份；同名（不同来源）优先保留带缩略图的版本。

    同一张图常同时被工具路径（无缩略图）与 vision_analyze（缓存+缩略图）各记一次，
    按名去重可避免"同图双份、其中一份破图"，也避免重复占用分桶配额。
    """
    by_source: dict[str, dict[str, str]] = {}
    order: list[str] = []
    by_name: dict[str, str] = {}
    for candidate in candidates:
        source = str(candidate.get("source") or "")
        if not source or source in by_source:
            continue
        name_key = str(candidate.get("name") or "").strip().lower()
        if name_key:
            existing_source = by_name.get(name_key)
            if existing_source is not None:
                existing = by_source[existing_source]
                if candidate.get("thumb_path") and not existing.get("thumb_path"):
                    by_source[existing_source] = candidate
                continue
            by_name[name_key] = source
        by_source[source] = candidate
        order.append(source)
    return [by_source[source] for source in order]


def _dedupe_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """内容级去重：同字节的文件只保留第一份（ComfyUI URL 与本地副本常指向同一张图）。"""
    final: list[dict[str, Any]] = []
    seen: set[str] = set()
    for record in records:
        source = str(record.get("source") or "")
        try:
            path = Path(source).expanduser()
            if path.is_file() and path.stat().st_size > 0:
                digest = hashlib.sha256()
                with path.open("rb") as handle:
                    for chunk in iter(lambda: handle.read(65536), b""):
                        digest.update(chunk)
                key = "file:" + digest.hexdigest()
            else:
                key = "url:" + source
        except OSError as exc:
            logger.warning("媒体去重读取失败，按来源去重：source=%s error=%s", source, exc)
            key = "url:" + source
        if key in seen:
            continue
        seen.add(key)
        final.append(record)
    return final


def bucket_limits() -> dict[str, int]:
    """分桶上限（供测试与文档引用，唯一定义在 core/media_types.py）。"""
    return dict(MEDIA_BUCKET_LIMITS)
