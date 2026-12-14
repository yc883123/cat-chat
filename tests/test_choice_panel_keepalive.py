# -*- coding: utf-8 -*-
"""护栏：AI 选项面板「该弹没弹」的两条修复口径（识别词表 + 面板保活）。

背景（2026-09-16）：
- 识别层旧 CUE 词表只认「请选择 / 选哪个 / pick one…」，AI 写「以下是当前的选项：」这类
  高频措辞时整组漏判；
- 前端 `pendingChoiceMessage()` 从末尾向前扫描时，遇到「无选项的 assistant」立即 return null，
  于是选项消息之后只要再追加一条 assistant 消息（followup 轮次 / 后台任务回执 / 错误重试），
  未回答的面板就被整块撤掉，且刷新也回不来；
- 后端会话详情接口原先只给最后一条 assistant 消息补齐 choices，保活后的较早消息没有数据源。

不变量：
- 点过「完成」的消息不再弹（showChoiceButtons 的 known.done 短路）；
- 用户已回复过的旧选项不得重新弹出（前端遇 user 停止、后端遇 user 停止）。
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from naiba.core.choices import backfill_turn_choice_groups, detect_choice_groups  # noqa: E402

MESSAGES_JS = (ROOT / "public/js/04-messages.js").read_text(encoding="utf-8")
HTTP_PY = (ROOT / "naiba/http.py").read_text(encoding="utf-8")
CHAT_JS = (ROOT / "public/js/12-chat-input.js").read_text(encoding="utf-8")
CSS = (ROOT / "public/styles.css").read_text(encoding="utf-8")


class PendingChoiceMessageKeepaliveTests(unittest.TestCase):
    """前端：跳过无选项 assistant 继续向前找，遇 user 才停止。"""

    def test_scans_past_assistant_without_choices(self):
        self.assertIn("if (message?.role !== 'assistant') continue;", MESSAGES_JS)
        self.assertNotIn("if (message?.role === 'assistant') return null;", MESSAGES_JS)

    def test_still_stops_at_user_message(self):
        self.assertIn("if (message?.role === 'user') return null;", MESSAGES_JS)


class HistoryBackfillTests(unittest.TestCase):
    """后端：给「最后一条 user 之后」的全部 assistant 消息补齐选项数据（幂等）。"""

    def test_http_uses_shared_backfill(self):
        self.assertIn('backfill_turn_choice_groups(conversation["messages"])', HTTP_PY)

    def test_backfill_fills_every_assistant_after_last_user(self):
        messages = [
            {"role": "assistant", "metadata": {}, "content": "上一轮：请选择：\n1. 旧甲\n2. 旧乙"},
            {"role": "user", "content": "旧甲"},
            {"role": "assistant", "metadata": {}, "content": "好的！以下是当前的选项：\n1. 甲\n2. 乙"},
            {"role": "assistant", "metadata": {}, "content": "补充说明，本段没有选项。"},
        ]
        backfill_turn_choice_groups(messages)
        self.assertEqual(messages[2]["metadata"]["choices"], ["甲", "乙"])
        self.assertEqual(messages[2]["metadata"]["choice_groups"][0]["prompt"], "好的！以下是当前的选项：")
        self.assertEqual(messages[3]["metadata"]["choices"], [])
        # 最后一条 user 之前的历史保持原样，不回溯改写
        self.assertEqual(messages[0]["metadata"], {})

    def test_backfill_keeps_stored_metadata(self):
        stored = [{"prompt": "视觉", "choices": ["写实", "动漫"], "mode": "single", "source": "explicit"}]
        messages = [{
            "role": "assistant",
            "metadata": {"choice_groups": stored, "choices": ["写实", "动漫"]},
            "content": "正文里其实没有可识别的选项文本。",
        }]
        backfill_turn_choice_groups(messages)
        self.assertEqual(messages[0]["metadata"]["choice_groups"], stored)

    def test_backfill_stops_at_user(self):
        messages = [
            {"role": "assistant", "metadata": {}, "content": "请选择：\n1. A\n2. B"},
            {"role": "user", "content": "A"},
        ]
        backfill_turn_choice_groups(messages)
        self.assertEqual(messages[0]["metadata"], {})

    def test_backfill_tolerates_broken_metadata(self):
        messages = [{"role": "assistant", "metadata": None, "content": "选项如下：\n1. A\n2. B"}]
        backfill_turn_choice_groups(messages)
        self.assertEqual(messages[0]["metadata"]["choices"], ["A", "B"])


class CustomReplyWiringTests(unittest.TestCase):
    """「自定义回复」：选项面板里与预设选项**一律并存**的一项（就地输入框）。

    行为级校验见归档的 verify/choice_custom_reply_check.mjs（抽取同一批函数真执行；该脚本 2026-09-16 归档）；
    这里只守源码接口，防止后续重构把并存口径改回互斥。
    """

    def test_label_value_choice_wiring_preserves_value_and_label(self):
        self.assertIn("choice_values", CHAT_JS)
        self.assertIn("（值：${value}）", CHAT_JS)
        self.assertIn("has-long-choices", CHAT_JS)
        self.assertIn(".choice-options.has-long-choices", CSS)

    def test_choice_selection_identity_is_index_not_value(self):
        self.assertIn("btn.dataset.choiceIndex = String(index);", CHAT_JS)
        self.assertIn("picked.includes(Number(button.dataset.choiceIndex))", CHAT_JS)
        self.assertIn("choicePicked(entry, index);", CHAT_JS)
        self.assertIn("group.choices[choiceIndex]", CHAT_JS)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required")
    def test_duplicate_values_keep_distinct_selection_and_answer_labels(self):
        def extract(start_marker, end_marker):
            start = CHAT_JS.index(start_marker)
            end = CHAT_JS.index(end_marker, start)
            return CHAT_JS[start:end]

        click_handler = extract("function onChoiceOptionClick(entry, choice) {", "\n/** 收尾：")
        answer_builder = extract("function choiceAnswerBlock(entry) {", "\n/**\n * 选项面板是否可作答")
        harness = (
            "const vm = require('node:vm'); const assert = require('node:assert/strict');\n"
            "const choicePicked = (entry, index) => entry.answers[index] || [];\n"
            "const choiceCustom = () => ''; const syncChoiceSelectionUi = () => {};\n"
            "const renderChoicePanel = () => {}; const scrollToBottom = () => {};\n"
            "const state = { abortController: null };\n"
            "const choiceCanInteract = () => true;\n"
            + click_handler + "\n" + answer_builder
            + "\nconst entry = { index: 0, groups: [{ prompt: 'P', mode: 'multi', choices: ['Alpha', 'Beta'], choice_values: ['same', 'same'] }], answers: [] };\n"
            + "onChoiceOptionClick(entry, 0); onChoiceOptionClick(entry, 1);\n"
            + "assert.deepEqual(Array.from(entry.answers[0]), [0, 1]);\n"
            + "assert.equal(choiceAnswerBlock(entry), 'P：Alpha（值：same）、Beta（值：same）');\n"
        )
        result = subprocess.run([shutil.which("node"), "-e", harness], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_malformed_choice_recovery_is_scoped_and_keeps_draft(self):
        events = (ROOT / "public/js/15-bind-events.js").read_text(encoding="utf-8")
        messages = (ROOT / "public/js/04-messages.js").read_text(encoding="utf-8")
        self.assertIn("row.dataset.conversationId = crewAuthor ? '' : String(auxConversationId || state.conversationId || '')", messages)
        self.assertIn("conversationId !== String(state.conversationId || '')", events)
        self.assertIn("conversationId !== String(state.messagesConversationId || '')", events)
        self.assertIn("state.abortController || state.editingMessageId", events)
        self.assertIn("input.value.trimEnd(), request", events)
        self.assertIn("input.dispatchEvent(new Event('input', { bubbles: true }))", events)
        self.assertIn("查看原始内容", (ROOT / "public/js/17-choice-groups.js").read_text(encoding="utf-8"))

    def test_custom_state_and_helpers_present(self):
        for fragment in (
            "entry.customs",
            "function choiceCustom(entry, index)",
            "function choiceHasAnswer(entry, index)",
            "function choiceAnswerItems(entry, index)",
        ):
            self.assertIn(fragment, CHAT_JS, fragment)

    def test_custom_coexists_with_options(self):
        # 一律并存：自定义作为额外一项追加，单选也不互斥
        self.assertIn("if (custom) items.push(custom);", CHAT_JS)

    def test_custom_counts_as_answer_for_validation(self):
        # 「完成」校验与主按钮禁用都按「答了（选项/自定义）或显式跳过」判定
        self.assertIn("choiceResolved(entry, entry.index)", CHAT_JS)
        self.assertIn("!choiceResolved(entry, entry.index)", CHAT_JS)

    def test_custom_reply_ui_and_styles(self):
        for fragment in ("choice-custom-toggle", "choice-custom-input", "choice-custom-clear", "pendingChoiceCustomFocus"):
            self.assertIn(fragment, CHAT_JS, fragment)
        for fragment in (".choice-custom-input", ".choice-custom-toggle"):
            self.assertIn(fragment, CSS, fragment)

    def test_selected_summary_block_removed(self):
        # 「已选：…」摘要与选项按钮高亮重复（用户反馈"多余"）：渲染与样式一并移除
        self.assertNotIn("choice-selection-summary", CHAT_JS)
        self.assertNotIn(".choice-summary-item", CSS)

    def test_single_choice_can_be_unpicked(self):
        # 再点一次已选中的单选选项 = 取消（修复"选中了，再选一次不能取消"）
        self.assertIn("if (picked.length === 1 && picked[0] === choiceIndex) {", CHAT_JS)
        self.assertIn("entry.answers[entry.index] = [];", CHAT_JS)

    def test_complete_sends_directly_without_composer(self):
        # 2026-09-16：点「完成」= 直接发送，不再把答案填进输入框（长答案平铺太占地方）
        self.assertIn("Promise.resolve(sendMessage(text, { choiceSource })).finally", CHAT_JS)
        self.assertIn("go.textContent = last ? '完成' : '下一题';", CHAT_JS)
        self.assertNotIn("fillComposerAnswer", CHAT_JS)
        self.assertNotIn("选择已填入输入框", CHAT_JS)

    def test_answer_block_avoids_double_colon(self):
        # 题目自带冒号结尾（"请选择下一步："）时答案块不出现「：：」
        self.assertIn("const separator = /[：:]$/.test(group.prompt) ? '' : '：';", CHAT_JS)

    def test_custom_survives_reevent_sync(self):
        # 重复事件同步时按题号对齐，不越界、不串题
        self.assertIn("known.customs = groups.map", CHAT_JS)
        self.assertIn("known.customOpen = groups.map", CHAT_JS)


class ChoiceSkipTests(unittest.TestCase):
    """每题可跳过；全部跳过也能发送（发送内容为明确的跳过说明）。"""

    def test_skip_helpers_present(self):
        for fragment in (
            "function choiceSkipped(entry, index)",
            "function choiceResolved(entry, index)",
            "function toggleChoiceSkip(entry, index)",
        ):
            self.assertIn(fragment, CHAT_JS, fragment)

    def test_skip_counts_as_resolved(self):
        self.assertIn("return choiceHasAnswer(entry, index) || choiceSkipped(entry, index);", CHAT_JS)
        # 「下一题 / 完成」的门槛改为「答了或跳过了」
        self.assertIn("!choiceResolved(entry, index)", CHAT_JS)
        self.assertIn("!choiceResolved(entry, entry.index)", CHAT_JS)

    def test_all_skipped_sends_placeholder(self):
        self.assertIn("const text = block || '（已跳过全部选择题）';", CHAT_JS)

    def test_skip_button_and_badge(self):
        self.assertIn("skip.dataset.choiceNav = 'skip';", CHAT_JS)
        self.assertIn("'取消跳过'", CHAT_JS)
        self.assertIn(".choice-mode-badge.is-skip", CSS)
        self.assertIn("已跳过本题", CHAT_JS)


class ChoicePreviewCollapseTests(unittest.TestCase):
    """正文「选择题」静态块：折叠成一行（点开看选项），并标记已答/未答。"""

    PREVIEW_JS = (ROOT / "public/js/17-choice-groups.js").read_text(encoding="utf-8")
    EVENTS_JS = (ROOT / "public/js/15-bind-events.js").read_text(encoding="utf-8")

    def test_preview_renders_collapsed_toggle(self):
        for fragment in (
            'class="choice-preview is-collapsed"',
            "data-choice-preview-toggle",
            'aria-expanded="false"',
            'class="choice-preview-body"',
            "choice-preview-subject",
            "choice-preview-meta",
        ):
            self.assertIn(fragment, self.PREVIEW_JS, fragment)

    def test_toggle_wired_in_events(self):
        self.assertIn("data-choice-preview-toggle", self.EVENTS_JS)
        self.assertIn("is-collapsed", self.EVENTS_JS)

    def test_answered_state_marking(self):
        self.assertIn("markChoicePreviewAnsweredState", MESSAGES_JS)
        self.assertIn("is-answered", CSS)

    def test_collapse_styles(self):
        self.assertIn(".choice-preview.is-collapsed .choice-preview-body", CSS)
        self.assertIn(".choice-preview.is-answered .choice-preview-meta::after", CSS)

    def test_old_always_open_bar_removed(self):
        # 旧的「固定展开」条已退役：不再存在无折叠态的静态块
        self.assertNotIn("choice-preview-bar", self.PREVIEW_JS)
        self.assertNotIn(".choice-preview-bar", CSS)


class CueRelaxationWiringTests(unittest.TestCase):
    """识别层：新措辞必须已在 CUE_RE 中，且不引入裸 select 触发。"""

    def test_new_cues_present_in_source(self):
        source = (ROOT / "naiba/core/choices.py").read_text(encoding="utf-8")
        for fragment in ("以下是", "(?:如下", "你可以", "请从", "here (?:are|is)"):
            self.assertIn(fragment, source, fragment)

    def test_bare_select_still_rejected(self):
        # 旧口径保留：SQL 的裸 SELECT 不得被当成选项意图
        self.assertEqual(detect_choice_groups("SELECT * FROM users\n1. a\n2. b"), [])


class ChoicePanelLockAndIsolationTests(unittest.TestCase):
    """目标活跃不再锁死选项；提交事务按「会话 + 原 key + 导航代次」隔离。"""

    def test_single_interaction_predicate_used_everywhere(self):
        self.assertIn("export function choiceCanInteract()", CHAT_JS)
        for fragment in (
            "if (!choiceCanInteract()) return;",                 # 选项点击 / 跳过
            "go.disabled = !choiceCanInteract()",                # 主按钮
            "const busy = !choiceCanInteract();",                # 首次渲染
            "const can = choiceCanInteract();",                  # 总锁刷新
            "syncChoicePanelLock();\n\n  // 刚点开",             # 重建末尾统一补锁
        ):
            self.assertIn(fragment, CHAT_JS, fragment)
        # 旧的「只按 abortController + GOAL 全锁」判定退役
        self.assertNotIn("syncChoicePanelLock(busy)", CHAT_JS)
        self.assertNotIn("busy ||= goalBlocksChat();", CHAT_JS)

    @unittest.skipUnless(shutil.which('node'), 'requires Node.js')
    def test_next_choices_unlock_after_send_settles(self):
        locks = CHAT_JS[CHAT_JS.index('export function choiceCanInteract()'):CHAT_JS.index('function syncChoiceSelectionUi(')]
        submit = CHAT_JS[CHAT_JS.index('  Promise.resolve(sendMessage(text, { choiceSource })'):].split('\n}', 1)[0]
        script = locks.replace('export function', 'function') + '''
const assert = require('node:assert/strict');
const state = {}, text = 'A', choiceSource = {}, activeChoiceKey = 'next';
const option = {dataset: {}}, done = {dataset: {choiceNav: 'done'}}, input = {};
const host = {dataset: {choiceKey: activeChoiceKey}, classList: {toggle() {}},
  querySelector: s => s === '.choice-custom-input' ? input : null};
const $ = () => host, $$ = () => [option, done];
const choiceSelections = new Map(), currentChoiceEntry = () => ({index: 0});
const choiceKeyIsCurrent = () => true, choiceResolved = () => false, goalInputLocked = () => false;
let choiceSubmitting = true;
async function sendMessage() {
  syncChoicePanelLock();
  assert.equal(option.disabled, true);
}
''' + submit + '''
setImmediate(() => {
  assert.equal(option.disabled, false);
  assert.equal(input.disabled, false);
  assert.equal(done.disabled, true);
  state.abortController = {};
  refreshChoicePanelLock();
  assert.equal(option.disabled, true);
  assert.equal(input.disabled, true);
});
'''
        result = subprocess.run(['node', '-'], input=script, capture_output=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_choice_and_composer_locks_do_not_use_goal_blocks_chat_for_input(self):
        media = (ROOT / "public/js/03-media.js").read_text(encoding="utf-8")
        self.assertIn("const goalAccepts = Boolean(goalInputGoal()) && !goalInputLocked();", media)
        self.assertIn("const stop = busy && !memberSend && !goalActive && !goalDraft && !goalHold && !goalUnknown;", media)
        self.assertIn("input.disabled = atCeiling;", media)
        self.assertNotIn("input.disabled = atCeiling || goalLocked;", media)

    def test_submit_transaction_bound_to_source_conversation_and_generation(self):
        self.assertIn("choicePendingSubmit = {\n    key,\n    conversationId,\n    messageId: choiceKeyMessage(key),\n    generation,", CHAT_JS)
        self.assertIn("if (String(state.conversationId || '') !== pending.conversationId", CHAT_JS)
        self.assertIn("|| conversationOpenGeneration() !== pending.generation) return;", CHAT_JS)
        self.assertIn("const conversationId = pending?.conversationId || '';", CHAT_JS)
        # 迟到的跨会话事件不得挂面板 / 改当前绑定
        self.assertIn("if (conversationId !== String(state.conversationId || '')) return;", CHAT_JS)
        self.assertIn("if (!keepActive && !choicePendingSubmit) activeChoiceKey = '';", CHAT_JS)

    def test_goal_state_changes_refresh_choice_lock(self):
        events = (ROOT / "public/js/15-bind-events.js").read_text(encoding="utf-8")
        self.assertIn("refreshChoicePanelLock();", events)
        self.assertIn("import {", events)
        self.assertIn("refreshChoicePanelLock", events)

    def test_disabled_choices_do_not_show_wait_cursor(self):
        self.assertIn("cursor: not-allowed;", CSS)
        self.assertIn(".choice-buttons.is-submitting button:disabled { cursor: progress; }", CSS)
        self.assertNotIn(".choice-btn:disabled, .choice-collapse:disabled, .choice-nav:disabled { opacity: .5; cursor: wait; }", CSS)


class GoalStatusPopoverActionsTests(unittest.TestCase):
    """暂停/继续/取消固定在 GOAL 状态浮层标题行，身体滚动不影响按钮。"""

    def test_header_container_sits_outside_scrollable_body(self):
        index = (ROOT / "public/index.html").read_text(encoding="utf-8")
        head = index[index.index('class="chat-status-popover-head"'):]
        head = head[: head.index("chat-status-popover-body")]
        self.assertIn('id="chatStatusPopoverActions"', head)
        self.assertIn('id="chatStatusPopoverClose"', head)
        css = (ROOT / "public/styles.css").read_text(encoding="utf-8")
        self.assertIn(".chat-status-popover-actions {", css)
        self.assertIn(".chat-status-goal-action.is-danger", css)

    def test_status_module_renders_and_dispatches_goal_actions(self):
        source = (ROOT / "public/js/32-chat-status.js").read_text(encoding="utf-8")
        self.assertIn("renderGoalHeaderActions(goalInfo);", source)
        for fragment in ("data-status-goal-action", "'resume'", "'pause'", "'cancel'", "'rebaseline'", "changeGoal(action)"):
            self.assertIn(fragment, source, fragment)
        # 卡内不再重复渲染暂停/继续/取消，避免同一动作两套入口
        goals = (ROOT / "public/js/31-goals.js").read_text(encoding="utf-8")
        self.assertIn("filter(action => action === 'accept' || action === 'dismiss')", goals)


if __name__ == "__main__":
    unittest.main()
