"""会话收尾清理：只保留「维护说明 §六」点名的可复用验证资产，其余一次性脚本/产物/临时目录删除。

用法：
    .venv\\Scripts\\python.exe verify\\cleanup_verify.py            # dry-run，只打印计划
    .venv\\Scripts\\python.exe verify\\cleanup_verify.py --apply    # 先打包备份，再删除

配套规则见维护说明 §8.7（用户表示结束会话时先问、再按此清理）。安全边界：
- 删除前把「所有将被删除的脚本」压进 verify/_archive/verify_scripts_<日期>.zip；
- 同时写 _archive/deleted_manifest.txt 记录被删文件与体积；
- **凡受版本控制的文件一律不删**（`git ls-files verify` 兜底，见下面 TRACKED）——
  只动 verify 下的未跟踪产物，不碰仓库任何已跟踪文件；_archive/ 永不清。
"""
from __future__ import annotations

import datetime
import pathlib
import shutil
import subprocess
import sys
import zipfile

TMP = pathlib.Path("verify")
ARCHIVE = TMP / "_archive"
APPLY = "--apply" in sys.argv

# ---- 保留清单：维护说明 §六 点名的验证资产 + 本脚本自身 ----
KEEP = {
    # 静态检查器 / 无浏览器校验
    "scan_undef_all.py", "scan_unused_pkg.py", "esm_cross_assign.py",
    "esm_unused_imports.py", "esm_graph_check.py", "tdz_check.py", "js_module_analysis.cjs",
    "dup_ids.py", "sitecustomize.py", "media_markup_check.mjs",
    "media_pipeline_audit.py",
    "skill_prompt_check.mjs", "verify_doc_encoding.py",
    # CI 环境差异自检（短路径 TEMP）：§六 第 ③ 条承诺「推之前跑一次」的闸门，
    # 2026-09-17 归档批把文件删了却留着文档 ⇒ 闸门静默消失，2.8.2 首次推 master 因此红了流水线。
    "ci_short_path_check.py",
    # 任务总管：真实源码隔离服务与阶段链/控制面门禁。
    "_serve_super_agent_stage_chain.py", "super_agent_stage_chain_smoke.cjs", "super_agent_controls_smoke.cjs",
    "_serve_super_agent_v1_ui.py", "super_agent_v1_ui_smoke.cjs", "super_agent_feedback_smoke.cjs",
    "super_agent_runtime_smoke.cjs",
    # 浏览器冒烟
    "_serve_workbench_content.py",
    "crew_native_media_fixture.py",
    "browser_smoke.cjs", "topbar_smoke.cjs", "pending_files_smoke.cjs",
    "_serve_labeler_retry.py", "labeler_retry_smoke.cjs",
    "chat_composer_layout_smoke.cjs",
    "release_ui_smoke.py", "comfyui_draft_smoke.cjs",
    "comfyui_navigation_smoke.cjs",
    "comfyui_history_smoke.cjs", "_serve_comfyui_history.py",
    "comfyui_image_container_smoke.cjs", "_serve_comfyui_image_container.py",
    "novel_outline_continue_smoke.cjs", "_serve_novel_outline_continue.py",
    "novel_storyboard_versions_smoke.cjs", "_serve_novel_storyboard_versions.py",
    "comfyui_preview_delete_smoke.cjs",
    "onebot_settings_smoke.cjs",
    "_serve_concurrency_guards.py", "concurrency_guards_smoke.cjs",
    "studio_prompt_feedback_smoke.cjs",
    "send_button_smoke.cjs", "send_state_smoke.cjs", "file_ref_smoke.cjs",
    "lightbox_smoke.cjs", "usage_rate_smoke.cjs", "media_inline_smoke.cjs",
    "usage_stats_smoke.cjs",
    "p4_display_smoke.cjs", "p5_writeback_smoke.cjs", "p6_comfy_render_smoke.cjs",
    "provider_cards_smoke.cjs", "agent_cards_smoke.cjs", "agent_avatar_smoke.cjs",
    "context_menu_smoke.cjs", "_check_turn_rail.cjs", "_check_tool_cards_compact.cjs",
    "sidebar_favorites_smoke.cjs", "sidebar_run_status_smoke.cjs", "agent_prompt_smoke.cjs", "quick_msg_smoke.cjs",
    "_serve_sidebar_batch.py", "sidebar_batch_smoke.cjs",
    "starter_reasoning_smoke.cjs", "mobile_shell_smoke.cjs", "mobile_ui_regression.cjs",
    # @ / 弹层 × 软键盘（visualViewport）冒烟：自带隔离实例（spawn _serve_tmp.py）
    "popup_keyboard_mobile_smoke.cjs",
    # Skills UI 改版冒烟（覆盖层 PATCH/scan 合并、管理页详情卡、桌面模态、手机抽屉）
    "skills_ui_smoke.cjs",
    # MCP 连接器分页冒烟（设置独立分页、行高恒定回归锁、搜索与窄屏）
    "mcp_connectors_smoke.cjs",
    # 织书台（原创写作）前端冒烟：第五页接入、三阶段、模板/导入导出、手机三档（隔离实例）
    "_serve_goal_smoke.py",
    "writer_ui_smoke.cjs", "_serve_writer_draft_ui.py", "writer_draft_offline_test.cjs", "writer_decision_smoke.cjs",
    "writer_freeform_smoke.cjs",
    "writer_novel_import_smoke.cjs", "novel_writer_mobile_smoke.cjs",
    "_serve_writing.py", "writing_smoke.cjs",
    "_serve_workbench_generation.py", "workbench_generation_smoke.cjs",
    "body_draft_offline_test.cjs", "body_draft_workbench_test.cjs", "body_draft_smoke.cjs",
    "conversation_race_offline_test.cjs", "conversation_navigation_inflight_test.cjs",
    "model_selection_race_offline_test.cjs", "conversation_model_smoke.cjs",
    "conversation_latency_vision_smoke.py", "conversation_latency_vision_smoke.cjs",
    "novel_integrity_smoke.cjs", "_serve_novel_integrity.py",
    # Agent 说明弹层 + 工作区路径/未注册分组提示冒烟（§六 已登记；Python 自编排 + Node 检查）
    "agent_help_popover.py", "agent_help_popover.cjs",
    # 应用内更换图标冒烟（§六 已登记；Python 自编排 + Node 检查 + 进程级重启解析）
    "app_icon_smoke.py", "app_icon_smoke.cjs",
    # 冻结版：应用图标新模块真的进了 PYZ + `_MEIPASS\icon.ico` 在（§六 已登记）
    "frozen_appicon_check.py",
    # 真机剪贴板往返（右键粘贴图片/文件的原生桥，§九.149）：独占真实剪贴板，自带备份/恢复
    "clipboard_paste_smoke.py", "clipboard_paste_smoke.cjs",
    # 以下 6 个写在 .gitignore 白名单、也登记在 §六，却一直没进本名单（2026-09-17 补）：
    # 靠 TRACKED 兜底才没被删，但「名单漂移」本身就该修——见 §九.91 与 tests/test_verify_assets.py。
    "frozen_interrupt_check.py", "frozen_q1_check.py",
    "q1_context_smoke.py", "q1_context_smoke.cjs",
    "stream_rerender_smoke.py", "stream_rerender_smoke.cjs",
    # 冻结版前端资源自检（§六 已登记）
    "frozen_mobile_ui_check.py",
    # 冻结版：工具调用前的进度播报不再堆积（§六 已登记；运行期真调用 + 打包资源双查）
    "frozen_tool_prose_check.py",
    # 播种器
    "seed_usage_message.py", "seed_media_message.py", "seed_favorites.py",
    "seed_turn_rail_chat.py", "seed_agent_avatar_chat.py",
    "seed_legacy_builtin_agent.py", "make_test_card.py",
    # HTTP / 传输校验
    "p3_data_check.py", "p4_transport_check.py", "p6_comfy_extract_check.py",
    "p5_writeback_apply.py",
    # 数据维护 / 独立冒烟
    "backfill_media.py", "record_golden.py", "upload_smoke.py",
    "attachment_only_smoke.py",
    # 存量数据工具：按迁移的全库口径收缩终态事件的重复消息副本（dry-run 默认，--apply 才改写）
    "slim_terminal_events.py",
    # 上下文圆环/提醒冒烟（§六 已登记）
    "ring_usage_smoke.py", "ring_usage_smoke.cjs",
    # 上下文自动压缩 E2E（§六 已登记；Python 自编排起实例 + Node 检查）
    "auto_compaction_e2e.py", "auto_compaction_e2e.cjs",
    "smart_chat_smoke.py", "smart_chat_smoke.cjs",
    "compaction_faults_e2e.py", "compaction_faults_e2e.cjs",
    "_serve_workbench_txt.py", "workbench_txt_smoke.cjs",
    "_serve_clear_kvmem.py", "clear_kvmem_smoke.cjs", "_serve_local_models.py", "local_models_smoke.cjs",
    # 工具分类改版冒烟（§六 已登记；Python 自编排 + Node 检查）
    "tool_groups_smoke.py", "tool_groups_smoke.cjs",
    # 工具集「已配好再打开要看清用了哪些工具」冒烟（§六 已登记；Python 自编排起隔离实例 +
    # Node 检查，见 §九.133）
    "tool_peek_smoke.py", "tool_peek_smoke.cjs",
    # 工具调用前的进度播报不得累积进助手消息（§六 已登记；Python 自编排，无浏览器）
    "tool_prefix_prose_smoke.py",
    # 分支对话继承首轮上下文冒烟（§六 已登记；Python 自编排 + Node 检查）
    "branch_first_turn_smoke.py", "branch_first_turn_smoke.cjs",
    # 分支时可选「更换 Agent」冒烟（§六 已登记；Python 自编排 + 无头 Edge）
    "branch_agent_smoke.py", "branch_agent_smoke.cjs",
    # 新会话边界 / 种子消息冒烟（§六 已登记；Python 自编排 + Node 检查）
    "session_start_smoke.py", "session_start_smoke.cjs",
    # 插话（运行中第二输入通道）+ 流式状态「重连中…」滞留冒烟（§六 已登记）
    "interjection_smoke.py", "interjection_smoke.cjs",
    # 冻结版自检：插话状态机 + 面板资源 + 重连横幅（§六 已登记）
    "frozen_interjection_check.py",
    # 「重置上下文后前端锁不解除」回归（§六 已登记；Python 自编排 + Node 检查）
    "context_reset_lock.py", "context_reset_lock.cjs",
    # 消息列表懒加载冒烟（§六 已登记；Python 自编排 + Node 检查）
    "lazy_messages_smoke.py", "lazy_messages_smoke.cjs",
    # 会话模型下拉冒烟（§六 已登记；Python 自编排 + Node 检查）
    "composer_model_smoke.py", "composer_model_smoke.cjs",
    # 输入框高度（占位符不得算进内容高）冒烟（§六 已登记；自带静态 public/ 服务 + 无头 Edge，
    # 页面内真 import 前端模块，不需要后端也不需要隔离数据目录，见 §九.128）
    "composer_height_smoke.cjs",
    # 输入框「展开/折叠」修复（S1–S5，2026-10-05）冒烟：展开态真实下限 / visualViewport 参照 /
    # 粗指针不抢焦点 / 按钮排水沟不遮挡（静态 public/ 服务 + 无头 Edge，桌面 + 手机双视口）
    "composer_expand_smoke.cjs",
    # 手机端四项体验修复（§九.135，§六 已登记；都是"静态 public/ 服务 + 页面内真 import"的轻量形态）：
    # ① 手机回车=换行 ② 运行中拆两行+插话键 ③ 下载（文件面板/灯箱） ④ 附件两入口 ⑤ 文件动作条 ⑥ 编辑区存活
    "composer_enter_mobile_smoke.cjs", "composer_running_layout.cjs",
    "file_download_smoke.cjs", "attach_picker_smoke.cjs",
    "file_actions_smoke.cjs", "file_edit_keepalive_smoke.cjs",
    # 发布清单同步自检（只读）
    "_release_check.py",
    # 图片缓存重复写入审计（只读）：按 sha256 量出 generated/uploads 的冗余字节，
    # 并验证 existing_content_path 不漏命中、不误判
    "_dedup_write_audit.py",
    # 原生工具轮「吞正文」修复的缓存字节探针（2026-10-05，只读）：真 Agent 循环 + 假 SSE，
    # 比对修复前后外发请求体逐字节一致（前缀缓存契约），并证明正文只在界面外发、不进请求体
    "_probe_toolcall_prose_bytes.py",
    # 媒体附卡改动（计划 2026-10-21）的真实供应商预热对照探针（只读）：隔离实例 + 固定语料，
    # 用正式版供应商自身用量台账结算 base（HEAD 归档）vs new 的命中率中位数
    "probe_media_cache.py",
    "http_web_content_cache_probe.py",
    # 可转发的 Windows 缓存诊断包（独立目录，含离线假服务验收）。
    "claude-cache-diagnostic",
    # 「运行中并发改会话」冒烟：真实服务 + 可暂停假后端，钉住 run 的"冻结快照自足"契约
    # （改 `create_chat_run` 不再固化整段会话之前必须先跑通它）
    "run_freeze_smoke.py",
    # 「重新生成 / 编辑」冒烟（§六 已登记；Python 自编排 + Node 检查）
    "regenerate_smoke.py", "regenerate_smoke.cjs",
    "conversation_sync_offline_test.cjs", "conversation_sync_smoke.py", "conversation_sync_smoke.cjs",
    # 第一批三项（全文搜索 / 分支导航 / 删除单条消息）联动冒烟（§六 已登记）
    "batch1_smoke.py", "batch1_smoke.cjs",
    # 第一批三项的冻结版实跑自检（§六 已登记）
    "frozen_batch1_check.py",
    # 软件更新「目标版本」下拉冒烟（§六 已登记；Python 自编排 + Node 检查）
    "update_version_smoke.py", "update_version_smoke.cjs",
    "update_panel_smoke.cjs",
    # 发版跟踪与 Release 资产核对（本机无 gh：走匿名 GitHub API）
    "release_watch.py",
    # 任务面板重做冒烟（§六 已登记；Python 自编排 + Node 检查 + 无浏览器渲染兜底）
    "tasks_panel_smoke.py", "tasks_panel_smoke.cjs", "tasks_panel_render_check.mjs",
    # 会话区字体冒烟（§六 已登记；Python 自编排 + Node 检查）
    "chat_font_smoke.py", "chat_font_smoke.cjs", "frozen_chat_font_check.py",
    # 供应商预设（「只填 API Key」）+ 首启引导向导冒烟（§六 已登记；Python 自编排 + Node 检查）
    "provider_presets_smoke.py", "provider_presets_smoke.cjs",
    # 「保存设置」防重入 + 后端幂等冒烟（§六 已登记；Python 自编排 + Node 检查）
    "provider_save_reentry_smoke.py", "provider_save_reentry_smoke.cjs",
    # 端口冲突弹窗冻结版自检（§六 已登记；打包后必跑，验 tkinter/tcl-tk 资源真的进包）
    "frozen_port_dialog_check.py",
    # 拖文件夹进输入区（路径索引 + 工作区外确认）冒烟（§六 已登记；Python 自编排 + 无头 Edge）
    "folder_drop_smoke.py", "folder_drop_smoke.cjs",
    # 围栏（``` / ~~~）来源动作的来源标记与确认流程验收（§六 已登记；假 SSE 模型 + 隔离实例 + 无头 Edge）
    "fence_action_smoke.py", "fence_action_smoke.cjs",
    # 隔离实例的公共 harness：维护说明「归档说明」点名要求留在 verify/（被 tasks_panel_smoke.py 依赖）
    "_serve_tmp.py",
    # 工作台（Studio，_studio_plan_v2.md）三件套（2026-10-22 入库；.gitignore 对应位置有说明）：
    # 转换器生成 public/studio/ 只读预设（可复现）；UI 冒烟与真连模型生成实测发版前各跑一遍
    "studio_catalog_build.py", "studio_ui_smoke.cjs", "studio_live_ui_check.cjs",
    # 创作资料提词库导入的只读校验器（2026-11-17 入库；.gitignore 对应位置有说明）：
    # 核对 presets/creative-prompt-kit 正文指纹与 public/studio 增补结果一致。
    "studio_creative_presets.py",
    # 创作场（小说改编阶段一、二，2026-10-25/26 入库；.gitignore 对应位置有说明）：
    # 导入 → 拆章 → 勾选 → 保存 → 单章编辑 → 导出 + 要素/大纲生成与写回的前端冒烟。
    "novel_ui_smoke.cjs",
    # 拆书匠结构化输出（2026-12-02 入库）：JSON 开关、任务冻结、业务校验与修正面板；
    # 只连隔离实例，novel/studio 接口全部路由注入。
    "novel_structured_output_smoke.cjs",
    # 创作场整改（2026-10-26 入库）：6 视口 × 浅深色截图 + 阶段面板截图 + 冻结版资源自检。
    # 前者只报告横向溢出，排版靠人看；冻结自检用 `exe --run-skill-script <本文件>` 跑。
    "novel_visual_check.cjs", "novel_stage_shots.cjs", "frozen_novel_rework_check.py",
    # 教程截图流水线三件套（§六 已登记；冻结版 exe + 隔离根 + 脱敏播种 + Playwright 驱动）：
    # `_tut_run.sh` 一键跑一篇，`_tutorial_serve.py` 是隔离实例与播种器（被前者调用），
    # `_tutorial_shots.cjs` 是各篇的拍摄脚本。删掉任何一个这条流水线就断。
    "_tut_run.sh", "_tutorial_serve.py", "_tutorial_shots.cjs",
    # QQ 渠道（NapCatQQ / OneBot v11）真实传输冒烟：自带隔离实例 + 假 NapCat 客户端
    # （反向 WS 连入、发事件、回动作响应），不访问真实 QQ 或模型供应商。
    "onebot_fake_napcat_smoke.py",
    # 本脚本自身
    "cleanup_verify.py",
}


def _tracked_names() -> set[str]:
    """仓库里已跟踪的 verify/ 文件名——它们正是 .gitignore 里 `!verify/*` 白名单放行的复用资产。"""
    try:
        out = subprocess.run(
            ["git", "ls-files", "verify"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
    except OSError:
        return set()
    if out.returncode != 0:
        return set()
    return {pathlib.PurePath(line.strip()).name for line in out.stdout.splitlines() if line.strip()}


# KEEP 名单靠人手维护，漏登记一个就会被 --apply 删掉：2026-09-17 实测漏了 7 个受控脚本
# （`_serve_tmp.py`、`q1_context_smoke.py`/`.cjs`、`stream_rerender_smoke.py`/`.cjs`、
# `frozen_q1_check.py`、`frozen_interrupt_check.py`），而它们全都写在 §六 里、还在被别的脚本依赖。
# 所以：**受版本控制即保留**——.gitignore 的 !verify/* 白名单本来就是「§六 已登记的复用资产」的唯一口径，
# 两边自动对齐，不必再各记一份名单（新增脚本只需照 §六 补 .gitignore 白名单，这里同步生效）。
TRACKED = _tracked_names()
EXTRA_KEEP = sorted(n for n in TRACKED if n not in KEEP)
KEEP |= TRACKED

SCRIPT_EXT = {".py", ".cjs", ".mjs", ".js", ".ps1"}

if not TMP.is_dir():
    print(f"没有 {TMP}，无需清理")
    sys.exit(0)

files = [p for p in TMP.iterdir() if p.is_file()]
dirs = [p for p in TMP.iterdir() if p.is_dir() and p.name != "_archive" and p.name not in KEEP]
del_files = [p for p in files if p.name not in KEEP]
del_scripts = [p for p in del_files if p.suffix.lower() in SCRIPT_EXT]
del_other = [p for p in del_files if p.suffix.lower() not in SCRIPT_EXT]
keep_count = len(files) - len(del_files)

dir_bytes = sum(f.stat().st_size for d in dirs for f in d.rglob("*") if f.is_file())
total_kb = sum(p.stat().st_size for p in del_files) / 1024

print(f"保留 {keep_count} 个（§六 资产 + 本脚本）")
if not TRACKED:
    print("  ⚠ 未取到版本控制清单（不在仓库根跑？）——仅按 KEEP 名单保留，请勿在此状态下 --apply")
elif EXTRA_KEEP:
    print(f"  其中 {len(EXTRA_KEEP)} 个靠版本控制兜底保留（KEEP 名单漏登记）：{', '.join(EXTRA_KEEP)}")
print(f"将删脚本 {len(del_scripts)} 个 / 产物 {len(del_other)} 个（合计 {total_kb:.0f} KB）"
      f" / 临时目录 {len(dirs)} 个（{dir_bytes/1048576:.1f} MB）")
if del_files:
    print("  示例：", ", ".join(sorted(p.name for p in del_files)[:10]),
          "…" if len(del_files) > 10 else "")

if not APPLY:
    print("\n-- dry-run；确认后加 --apply 执行 --")
    sys.exit(0)

# ---- 1. 打包备份待删脚本 ----
ARCHIVE.mkdir(exist_ok=True)
# 用「日期-时刻」命名：同一天多次清理不会互相覆盖上一次的备份（本轮踩到过）。
stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
zip_path = ARCHIVE / f"verify_scripts_{stamp}.zip"
if del_scripts:
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(del_scripts):
            zf.write(path, arcname=path.name)
    print(f"已备份 {len(del_scripts)} 个脚本 -> {zip_path}（{zip_path.stat().st_size/1024:.0f} KB）")

manifest = ARCHIVE / f"deleted_manifest_{stamp}.txt"
lines = [f"# {stamp} 清理 verify 记录", f"保留 {keep_count} 个；备份 {zip_path.name}", ""]
for path in sorted(del_scripts):
    lines.append(f"script  {path.stat().st_size:>8}  {path.name}")
for path in sorted(del_other):
    lines.append(f"artifact{path.stat().st_size:>8}  {path.name}")
for d in sorted(dirs):
    lines.append(f"dir             -  {d.name}/")
manifest.write_text("\n".join(lines), encoding="utf-8")
print(f"已写清单 -> {manifest}")


def _force_rmtree(target: pathlib.Path) -> None:
    """先常规删除；失败则清掉只读属性重试（浏览器临时 profile 有只读文件）。"""
    shutil.rmtree(target, ignore_errors=True)
    if target.exists():
        for child in target.rglob("*"):
            try:
                child.chmod(0o700)
            except OSError:
                pass
        shutil.rmtree(target, ignore_errors=True)
    if target.exists():
        raise RuntimeError(f"目录未能删除：{target}")


for path in del_files:
    path.unlink()
for d in dirs:
    _force_rmtree(d)

print(f"已删除 {len(del_files)} 个文件、{len(dirs)} 个目录")
print("verify 剩余：", ", ".join(sorted(p.name for p in TMP.iterdir())))
