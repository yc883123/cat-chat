# -*- coding: utf-8 -*-
"""「更新产物」展示守门（设置 → 软件更新：文件夹在哪、占多大）。

背景（2026-10-23）：用户能看见下载进度，却无法确认更新包落在哪个目录、失败/取消/放弃后
还有没有残留文件。本文件钉住三条契约：

1. 目录与文件信息**只来自** `/api/update` 的 ``artifacts``，前端不得自己拼路径；
2. 四个状态各有用户视角文案，清理失败必须显示残留而不是「已清理」，且接口缺字段时
   保留上一次的有效信息（不能把已知信息清空成「没有保留」）；
3. 路径用 ``textContent`` 写入、可换行、可选中；本机设置页只打开后端提供的独立目录。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _function(source: str, header: str) -> str:
    start = source.index(header)
    body = source[start:]
    return body[: body.index("\n}\n") + 3]


class UpdateArtifactsUiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.index = _read("public/index.html")
        self.source = _read("public/js/07-models-agents.js")
        self.bind = _read("public/js/15-bind-events.js")
        self.css = _read("public/styles.css")

    def test_markup_exposes_directory_and_file_row(self) -> None:
        self.assertIn('id="updateArtifactsDir"', self.index)
        self.assertIn('id="updateArtifactsFile"', self.index)
        self.assertIn('id="copyUpdateArtifactsDir"', self.index)
        self.assertIn('aria-label="复制更新文件夹路径"', self.index, "图标按钮必须有可访问名称")
        self.assertIn("更新文件夹", self.index)
        self.assertIn('data-setting-folder="updates"', self.index)
        self.assertIn('aria-label="打开更新文件夹"', self.index)
        self.assertNotIn("explorer.exe", self.index)

    def test_render_status_feeds_artifacts_from_backend_only(self) -> None:
        render = _function(self.source, "export function renderUpdateStatus(status) {")
        self.assertIn("renderUpdateArtifacts(status.artifacts);", render)
        artifacts = _function(self.source, "function renderUpdateArtifacts(artifacts) {")
        self.assertIn("artifacts.directory", artifacts, "目录必须用后端字段")
        self.assertIn("bindSettingFolder($('#openUpdateArtifactsDir'), directory)", artifacts)
        self.assertIn("$('#copyUpdateArtifactsDir').hidden", artifacts)
        self.assertNotIn("data_dir", artifacts)
        self.assertNotIn("naiba-chat-", artifacts, "前端不得自己拼安装包文件名")
        self.assertIn("if (!artifacts || typeof artifacts !== 'object') return;", artifacts,
                      "缺字段时保留上一次有效信息，不误报已清理")
        self.assertIn("textContent", artifacts, "路径与文件名要用 textContent 写入")
        self.assertNotIn("innerHTML", artifacts)

    def test_states_have_user_facing_copy(self) -> None:
        artifacts = _function(self.source, "function renderUpdateArtifacts(artifacts) {")
        for state in ("downloading", "ready", "cleanup_failed"):
            self.assertIn(f"state === '{state}'", artifacts, f"缺少 {state} 状态分支")
        self.assertIn("正在下载", artifacts)
        self.assertIn("重启后生效", artifacts)
        self.assertIn("未能清理", artifacts, "清理失败必须如实显示残留")
        self.assertIn("当前没有保留的更新包", artifacts)
        self.assertIn("update-artifacts-warn", artifacts)

    def test_copy_button_copies_the_shown_path(self) -> None:
        self.assertIn("copyUpdateArtifactsDir", self.bind)
        self.assertIn("await copyText(path);", self.bind)
        self.assertIn("复制失败，请手动选择路径", self.bind, "剪贴板被拒时要给出普通文本路径")

    def test_setting_folders_use_individual_backend_paths(self) -> None:
        migration = _function(self.bind, "export function renderDataMigration(")
        for pair in ("'data', m.data_dir", "'configured_data', configured", "'backups', m.backup_location"):
            self.assertIn(f"settingFolderLine({pair}", migration)
        self.assertIn("skillsDirs.map((path) => settingFolderLine('skills', path", migration)
        self.assertNotIn("skillsDirs.join", migration)
        backup = _function(self.bind, "export async function backupData()")
        self.assertLess(backup.index('if (r.error'), backup.index("settingFolderLine('backup', r.backup_dir"))
        recycled = _function(self.bind, "export function renderRecycledSkills(")
        self.assertIn("appendSettingFolder(side, 'recycled', skill.path", recycled)
        runtime = _function(self.bind, "function refreshRuntimeStats()")
        self.assertIn("bindSettingFolder($('#openStorageDataDir'), state.bootstrap?.data_migration?.data_dir)", runtime)

    def test_picked_target_requires_unchanged_picker_result(self) -> None:
        self.assertIn('data-setting-folder="picked_data"', self.index)
        self.assertIn("$('#dataDir').addEventListener('input', syncPickedDataDir)", self.bind)
        pick = _function(self.bind, "export async function pickDataDir()")
        self.assertLess(pick.index('result.cancelled'), pick.index('pickedDataDir = result.path'))
        sync = _function(self.bind, "function syncPickedDataDir()")
        self.assertIn("if ($('#dataDir').value !== pickedDataDir) pickedDataDir = ''", sync)
        self.assertIn("duplicate ? '' : pickedDataDir", sync)
        action = _function(self.bind, "async function openSettingFolder(")
        self.assertIn("pickedDataDir !== path || $('#dataDir').value !== path", action)

    def test_setting_folder_actions_are_local_and_do_not_save(self) -> None:
        register = _function(self.source, "export function bindSettingFolder(")
        self.assertIn('location.hostname', register)
        self.assertIn(r'^[a-z]:[\\/]', register, '不接受相对路径和 UNC')
        self.assertIn('button.hidden = !local || !absolute', register)
        self.assertIn('settingFolderTargets.delete(button)', register)
        self.assertIn("event.target.closest('button[data-setting-folder]')", self.bind)
        button = _function(self.bind, "function appendSettingFolder(")
        self.assertIn("button.type = 'button'", button)
        self.assertIn("button.setAttribute('aria-label', label)", button)
        action = _function(self.bind, "async function openSettingFolder(")
        self.assertIn('settingFolderTarget(button)', action)
        self.assertIn('isPywebview()', action)
        self.assertIn("callDesktopFileAction({ method: 'naibaOpenFolder', args: [path]", action)
        self.assertIn("api('/api/settings/open-folder', { method: 'POST', body: { scope, path }", action)
        for unsafe in ('textContent', 'dataset.path', 'applyAndMigrateDataDir', 'saveRuntimeSettings'):
            self.assertNotIn(unsafe, action)
        self.assertIn('.settings-dialog [data-setting-folder] { display: none; }', self.css)
        self.assertIn('#recycledSkillList .skill-admin-path { white-space: normal; overflow-wrap: anywhere', self.css)

    def test_long_path_wraps_and_is_selectable(self) -> None:
        self.assertIn(".settings-dialog .update-status > div.update-artifacts { display: block;", self.css,
                      "flex 会让长路径没有换行空间")
        rule = self.css[self.css.index(".update-artifacts-row code {"):]
        rule = rule[: rule.index("}")]
        self.assertIn("overflow-wrap: anywhere", rule)
        self.assertIn("user-select: text", rule)


if __name__ == "__main__":
    unittest.main()
