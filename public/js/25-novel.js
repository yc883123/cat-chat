// ============================================================
// 25-novel.js —— 工作台「拆书匠」功能页（小说改编，内部标识 module="novel"）
// 导入 TXT → 自动拆章（零 AI）→ 勾选章节 → 保存为作品 → 原文/改编稿管理 → 生成要素/大纲/剧本 → 导出。
//
// 边界（《小说改编工作台总计划》§5.1、§5.6）：
// - 两段式：列表与详情只拿索引；单章正文与单份稿件正文都按需请求。
// - 阶段一是文件处理，不创建 Studio 任务；要素/大纲/剧本与单章 AI 改编走 Studio 队列。
// - 与聊天域零耦合：只调 /api/novel/*。
// - 从 01-core / 07-models-agents / 22-studio 取公共能力，22 不反向 import 本文件，无循环依赖。
//
// 原文与改编稿（《创作场原文改编与记录管理整改计划》§3）：
// - 保存编辑结果时**新增一份改编稿**，原文与其它稿件逐字保留。
// - 四类点击状态彼此独立：选中用于生成 / 批量管理勾选 / 展开阅读 / 进入编辑。
// - 卡片展开状态按稿件 ID 记录，轮询或切阶段返回都不会把它强行撑开。
// ============================================================

import { $, api, applyModelSkinFor, onProvidersChanged, state, toast } from "./01-core.js";
import { bindWorkEffort, workEffort, effortText } from "./22i-work-effort.js";
import { loadModelCatalog } from "./07-models-agents.js";
import { onStudioPageChange, setStudioPage } from "./22-navigation.js";
import { createContentSkillPicker } from "./22c-content-skills.js";
import { bindWorkSystemPrompt } from "./22d-work-prompt.js";
import { bindWriting, readPosition } from "./22g-writing.js";
import { hasResultArtifact, resultArtifactReady, resultArtifactText, renderResultArtifact } from "./22e-result-artifact.js";
import { bindWorkbenchDialogReturn, bindWorkbenchMenu, watchWorkbenchSize, workbenchWidth } from "./22a-workbench-ui.js";
import { bindBodyDraftLifecycle, bodyDraftMatches, chooseBodyDraft, createBodyDraftPanel, createBodyDraftSession } from "./22b-body-drafts.js";

const novelBodyPanel = createBodyDraftPanel({ module: "novel", host: "#studioPageNovel", statusHost: "#novelManuscriptEdit", open: openNovelBodyDraft });
const novelBodyDrafts = createBodyDraftSession({ onStatus: (status) => novelBodyPanel.status(status) });
let writingDesk;
let novelBodyContext = null;
let novelBodyDirty = false;

function novelDraftContext(source) {
  return { module: "novel", bookId: novel.bookId, chapterNo: novel.chapterNo,
    sourceId: String(source?.id || ""), sourceLabel: source ? manuscriptLabel(source) : "来源已删除",
    baseRevision: novel.chapter?.revision, baseContent: source ? manuscriptBody(source) : undefined,
    sourceExists: Boolean(source && source.kind !== "broken") };
}

function captureNovelBody() {
  if (!novel.editingManuscriptId || !novelBodyContext || !novelBodyDirty) return null;
  return novelBodyDrafts.capture(novelBodyContext, novel.editDraft);
}

async function preserveNovelBody() {
  captureNovelBody();
  if (await novelBodyDrafts.flush()) return true;
  toast("正文尚未暂存，请先保存或复制；当前编辑已保留。");
  return false;
}

async function openNovelBodyDraft(row) {
  if (row.bookId !== novel.bookId) return;
  if (!novel.chapters.some((chapter) => Number(chapter.i) === Number(row.chapterNo))) {
    if (await chooseBodyDraft(row, { canContinue: false, reason: "来源章节已删除，仍可复制或保留草稿。" }) === "discard") {
      await novelBodyDrafts.remove(row);
      await novelBodyPanel.refresh(novelBodyDrafts, novel.bookId);
    }
    return;
  }
  setStage("split");
  setPane("editor");
  await openChapter(row.chapterNo, { bodyDraft: row });
}

// 与服务端一致的上限（前端只做提前提示，服务端仍逐项校验）。
const MAX_FILE_BYTES = 60 * 1024 * 1024;

// 书名常自带《》（多半来自用户文件名，后面还可能跟「作者：…」等后缀），再包一层会变成
// 《《…》…》（2026-11-04 实测「《恐怖副本…》作者：姜乐你」被包成双书名号）。
// 只要原文以《开头就视为已带书名号，原样展示；仅裸书名才补包。
function bookTitleLabel(title) {
  const raw = String(title ?? "").trim();
  return raw.startsWith("《") ? raw : `《${raw}》`;
}

const LEVEL_LABELS = {
  heading: "按章节标题识别",
  sep: "按符号分节（没有识别到章节标题）",
  single: "只识别到 1 个标题，仍按它切分",
  len: "没有识别到任何标题，按字数等分",
};

// 稿件类型的中文名（服务端也下发 kind_label，这里只用于前端兜底）。
const MANUSCRIPT_KIND_LABELS = {
  original: "原文",
  legacy: "升级前保存的正文",
  manual: "人工改编稿",
  ai: "AI 改编稿",
  broken: "稿件损坏",
};

const novel = {
  initialized: false,
  // 作品态：bookId 为空表示还没打开作品。
  bookId: "",
  book: null,
  chapters: [],
  broken: [],
  // 数据位置（保存目录 / 可复制路径 / 能否打开文件夹），来自 /api/novel/location。
  location: null,
  // 当前打开的章节：索引 + 稿件清单；正文字段只放基础稿件，其它稿件按需取。
  chapterNo: 0,
  chapter: null,
  // 稿件正文缓存：`<稿件ID>` → 正文（点开卡片或编辑时才拉）。
  manuscriptBodies: new Map(),
  // 各章稿件清单缓存：`<章号>` → 稿件清单（逐章选稿下拉要看到全部稿件）。
  chapterRosters: new Map(),
  chapterRostersInflight: new Set(),
  // 展开状态按稿件 ID 记录；收起的卡片不会被轮询重新撑开。
  expanded: new Set(),
  // 用户亲手收过展开状态的章节号：这些章不再自动展开基础稿件。
  expandedTouched: new Set(),
  // 编辑态：`0` 未编辑；否则是「基于哪份稿件」的稿件 ID。
  editingManuscriptId: "",
  editDraft: "",
  editToken: 0,
  aiTargetId: "",
  // 导入态：暂存里等勾选的章节。
  staged: null,
  picked: new Set(),
  filter: "",
  pane: "editor",
  busy: false,
  // 阶段（拆章 / 要素 / 大纲 / 剧本）。
  stage: "split",
  // 结果区折叠态：键是 `<阶段>:task|saved`。轮询只重画内容，不能把收起的区块撑开。
  collapsed: new Set(),
  // 生成态：任务只取创作场分区（module=novel），与模块库互不串台。
  tasks: [],
  // 最近任务只显示 3 条紧凑行（提词库同口径）；完整历史在「管理记录」。
  recentTaskLimit: 3,
  taskPollTimer: null,
  taskPollBusy: false,
  // 每个阶段各自保存当前任务和流式结果。
  // viewTaskId：结果盒当前「展示」谁。查看历史任务只改它，不动 activeTaskId——
  // 否则查看动作会把运行中任务的进度盒顶掉（2026-11-04 用户反馈③）。
  stageStates: {
    elements: { activeTaskId: "", viewTaskId: "", taskCursor: 0, streamText: "", warnings: [], busy: false, submittedAt: 0, firstDeltaAt: 0, recentDeltas: [], validation: null, validationLoading: false, review: null },
    outline: { activeTaskId: "", viewTaskId: "", taskCursor: 0, streamText: "", warnings: [], busy: false, submittedAt: 0, firstDeltaAt: 0, recentDeltas: [], validation: null, validationLoading: false, review: null },
    script: { activeTaskId: "", viewTaskId: "", taskCursor: 0, streamText: "", warnings: [], busy: false, submittedAt: 0, firstDeltaAt: 0, recentDeltas: [], validation: null, validationLoading: false, review: null },
    // 分镜生图（阶段四）：多存逐场解析结果与勾选集（解析一次，轮询不重算）。
    storyboard: { activeTaskId: "", viewTaskId: "", taskCursor: 0, streamText: "", warnings: [], busy: false, submittedAt: 0, firstDeltaAt: 0, recentDeltas: [], progressNote: "", rows: [], parsed: false, checked: new Set() },
  },
  // 单章 AI 改编写在拆章阶段，但有自己的一条任务槽。
  adaptTask: { activeTaskId: "", taskCursor: 0, streamText: "", warnings: [], busy: false, submittedAt: 0, progressNote: "" },
  // 模型选择（与提词库同口径）：先选供应商，再按供应商拉完整模型目录。
  stageProviderKey: "",
  stageModelName: "",
  aiProviderKey: "",
  aiModelName: "",
  // 生成参数（用户可调，按用户保存）。
  bodyChars: 3000,
  maxChapters: 6,
  // 结构化字段输出：只作用于要素/大纲/剧本，只影响之后的**新**生成；
  // 任务里已冻结的模式不会因为这里切换而改变。
  outputMode: "text",
  limits: { min: 3000, max: 15000, step: 500, chaptersMin: 1, chaptersMax: 20, chaptersDefault: 6 },
  // 模板和 Skill 选择按作品隔离；未启用一侧的草稿也保留。
  storyboardSystem: "",
  storyboardSource: "template",
  storyboardSkillIds: [],
  storyboardRevision: 0,
  storyboardDirty: false,
  storyboardGeneration: 0,
  storyboardSaving: false,
  storyboardStatus: "",
  // 逐章稿件选择：`<章号>` → 稿件 ID；空值表示该章用基础稿件（原文）。
  manuscriptChoice: new Map(),
  // 剧本阶段：当前正在编辑的场次号（0 = 未在编辑）。
  sceneEditing: 0,
  sceneBusy: false,
  // 迟到响应保护：每次切换作品/章节都换令牌，旧响应回来直接丢掉。
  bookToken: 0,
  chapterToken: 0,
  booksToken: 0,
  taskToken: 0,
  selectedVersions: { elements: 0, outline: 0, script: 0 },
  scriptSelectionNotice: "",
  // 大纲接续：0 = 不接续（按本批素材重写）。接续时把该版大纲正文作为参考槽带进提示词，
  // 只补旧版标着「未覆盖」的幕；与剧本阶段选的大纲版本各自独立。
  continueOutlineVersion: 0,
  // 预览数据（服务端预检结果），右栏说明直接用它，不在前端重算。
  budget: null,
  // 预检的引用详情（人物/大纲版本、接续版本等）。它在响应顶层，不在 budget 里。
  previewSources: null,
  budgetToken: 0,
  // 管理记录面板状态。
  manage: {
    open: false,
    tab: "manuscript",
    filter: "",
    records: null,
    selected: new Set(),
    loading: false,
    token: 0,
    deleting: false,
    deleteFailures: new Map(),
  },
};

const STAGE_TASKS_URL = "/api/studio/tasks?module=novel";
const LAST_BOOK_KEY = "naibaNovelLastBookId";
const LIMITS_KEY = "naibaNovelLimits";
const OUTPUT_MODE_KEY = "naibaNovelOutputMode";
// 只有这三个阶段有结构化 schema；单章改编与分镜生图保持自由文本。
const JSON_OUTPUT_STAGES = new Set(["elements", "outline", "script"]);
// 分镜生图的自定义写法（系统提示词）：大多数情况用户会挂提词库模板，跨会话保留。
const STORYBOARD_SYSTEM_KEY = "naibaNovelStoryboardSystem";
const TASK_STATUS_LABELS = {
  queued: "排队中",
  running: "生成中",
  done: "已完成",
  failed: "失败",
  cancelled: "已取消",
  interrupted: "已中断",
};
const TERMINAL_TASK_STATUSES = new Set(["done", "failed", "cancelled", "interrupted"]);
const STAGE_COPY = {
  elements: {
    title: "要素",
    hint: "从选定章节稿件整理人物、场景和道具",
    savedLabel: "作品里已保存的要素",
    empty: "还没有生成要素。勾选章节后点「生成」。",
  },
  outline: {
    title: "改编大纲",
    hint: "把选定章节稿件整理成三幕结构",
    savedLabel: "作品里已保存的大纲",
    empty: "还没有生成大纲。勾选章节后点「生成」。",
  },
  script: {
    title: "剧本",
    hint: "把选定章节稿件改编成可编辑的剧本场次",
    savedLabel: "已保存的场次",
    empty: "还没有生成剧本。勾选章节后点「生成」。",
  },
  storyboard: {
    title: "分镜生图",
    hint: "把已保存的剧本场次逐场转成出图提示词，发给造梦机出图",
    savedLabel: "",
    empty: "还没有生成分镜提示词。点「生成分镜提示词」。",
  },
};

// 各阶段的右栏说明：随阶段、选章、选稿与保存状态变化（计划 §7.2）。
const STAGE_PLAN_COPY = {
  split: "原文只读。手动编辑与 AI 润色都会新增一份改编稿，原文逐字保留；原文与改编稿都可以分别作为后续素材。",
  elements: "根据本次选择的章节稿件整理人物、场景和道具，不要求事先有大纲。",
  outline: "可以直接根据章节稿件生成三幕大纲，不强制先生成要素。",
  script: "没有保存要素或大纲也能直接生成剧本；有保存内容时按这里明确选择的版本加入人物设定和改编大纲。",
  storyboard: "把所选剧本版本的场次逐场转成出图提示词，每场一条；生成后勾选需要的场次，发送到造梦机逐条出图。分镜提示词不写回作品。",
};

// ============================================================
// 小工具
// ============================================================

function fmtChars(count) {
  const value = Number(count) || 0;
  if (value >= 10000) return `${(value / 10000).toFixed(1)} 万`;
  return String(value);
}

function pad2(value) {
  return String(value).padStart(2, "0");
}

function fmtTime(ms) {
  const value = Number(ms) || 0;
  if (!value) return "时间未记录";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "时间未记录";
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
}

function setSaveState(text, note = "") {
  const stateEl = $("#novelSaveState");
  if (stateEl) stateEl.textContent = text;
  const noteEl = $("#novelSaveNote");
  if (noteEl && note) noteEl.textContent = note;
}

function closeExportMenu() {
  const menu = $("#novelExportMenu");
  if (menu) {
    if (typeof menu.hidePopover === "function") menu.hidePopover();
    menu.hidden = true;
  }
  $("#novelExportBtn")?.setAttribute("aria-expanded", "false");
}

function setBusy(busy) {
  novel.busy = busy;
  const btn = $("#novelSaveBook");
  if (btn) btn.disabled = busy || !novel.staged;
}

/** 统一错误提示：错误来自服务端的用户可读中文，直接展示，不吞不猜。 */
function fail(prefix, error) {
  const message = String(error?.message || error || "未知错误");
  toast(`${prefix}：${message}`);
  return message;
}

function stageState(stage = novel.stage) {
  return novel.stageStates[stage] || novel.stageStates.elements;
}

function currentStageTask(stage, data = stageState(stage)) {
  if (!data) return null;
  return novel.tasks.find((row) => row.id === data.viewTaskId)
    || novel.tasks.find((row) => row.id === data.activeTaskId) || null;
}

/** 阶段中文名（拆章与单章改编不在 STAGE_COPY 里，取值必须兜底）。 */
function stageLabel(stage = novel.stage) {
  if (stage === "split") return "拆章";
  return String(STAGE_COPY[stage]?.title || "生成");
}

function activeTaskSlot() {
  return novel.stage === "split" ? novel.adaptTask : stageState();
}

function outputModeForStage(stage = novel.stage) {
  return JSON_OUTPUT_STAGES.has(stage) && novel.outputMode === "json" ? "json" : "text";
}

/** 任务模式来自冻结快照；老任务没有该字段按自由文本展示。 */
function taskOutputMode(task) {
  const mode = String(task?.input?.novel?.output_mode || task?.novel?.output_mode || "");
  return mode === "json" ? "json" : "text";
}

function restoreOutputMode() {
  try {
    novel.outputMode = localStorage.getItem(OUTPUT_MODE_KEY) === "json" ? "json" : "text";
  } catch (_error) { /* storage may be unavailable */ }
}

function setOutputMode(mode) {
  novel.outputMode = mode === "json" ? "json" : "text";
  try { localStorage.setItem(OUTPUT_MODE_KEY, novel.outputMode); } catch (_error) { /* optional */ }
  renderStagePanel();
  // JSON 提示词更长：模式切换后重新预检，界面上的 token 估算不能停在旧口径。
  void refreshPreviewBudget();
}

const STAGE_PANEL_CONTROL_IDS = [
  "novelStageMeta", "novelStageNote", "novelStageProvider", "novelStageModel",
  "novelStageGenerate", "novelStageWarning", "novelStageTask", "novelStageTaskState",
  "novelStageBackToActive", "novelStageCancel", "novelStageRetry", "novelStageApply", "novelStageTaskNote", "novelStageTaskSources",
  "novelStageResult", "novelStageSaved", "novelStageSavedAt", "novelStageSavedBody", "novelStageVersion",
  "novelOutputModeRow", "novelJsonOutput",
  "novelStageReview", "novelStageReviewHead", "novelStageReviewNote",
  "novelStageReviewIssues", "novelStageReviewText", "novelStageReviewEdit",
  "novelStageReviewSave", "novelStageReviewCancel", "novelStageReviewRegenerate",
  "novelTaskHistory", "novelPickManuscripts", "novelBodyChars", "novelBodyCharsValue",
  "novelMaxChapters", "novelMaxChaptersValue",
  "novelSceneBlock", "novelSceneCount", "novelSceneNote", "novelSceneList", "novelSceneEdit",
  "novelSceneHead", "novelSceneBody", "novelSceneSave", "novelSceneCancel", "novelScriptVersion",
  "novelStoryboardNote", "novelStoryboardList", "novelStoryboardAll", "novelStoryboardSend",
  "novelStoryboardSystem", "novelStoryboardReset", "novelStoryboardScriptVersion",
  "novelStoryboardTemplatePanel", "novelStoryboardSkillPanel", "novelStoryboardSkillPicker",
  "novelStoryboardConfigSave", "novelStoryboardConfigStatus",
];

function activateStagePanel(stage) {
  const host = document.querySelector("#novelEditorBody");
  if (!host) return;
  const panels = [...host.querySelectorAll("[data-stage-panel]")];
  const active = panels.find((panel) => panel.dataset.stagePanel === stage) || panels[0];
  for (const panel of panels) {
    panel.hidden = panel !== active;
    panel.removeAttribute("id");
    for (const id of STAGE_PANEL_CONTROL_IDS) {
      panel.querySelectorAll(`[data-novel-control="${id}"]`).forEach((el) => el.removeAttribute("id"));
    }
  }
  if (!active) return;
  active.id = "novelStagePanel";
  for (const id of STAGE_PANEL_CONTROL_IDS) {
    const el = active.querySelector(`[data-novel-control="${id}"]`);
    if (el) el.id = id;
  }
}

function prepareStagePanels() {
  const first = $("#novelStagePanel");
  if (!first || first.dataset.stagePanelsReady) return;
  const host = first.parentElement;
  const ids = ["novelStagePanel", ...STAGE_PANEL_CONTROL_IDS];
  const markControls = (panel) => {
    for (const id of ids) {
      const el = id === "novelStagePanel" ? panel : panel.querySelector(`#${id}`);
      if (el) el.dataset.novelControl = id;
    }
  };
  first.dataset.stagePanel = "elements";
  markControls(first);
  for (const stage of ["outline", "script", "storyboard"]) {
    const clone = first.cloneNode(true);
    clone.removeAttribute("id");
    clone.dataset.stagePanel = stage;
    markControls(clone);
    clone.querySelectorAll("[id]").forEach((el) => el.removeAttribute("id"));
    host.append(clone);
  }
  first.dataset.stagePanelsReady = "true";
  for (const panel of host.querySelectorAll("[data-stage-panel]")) {
    const actions = panel.querySelector(".novel-stage-actions");
    if (!actions) continue;
    const body = document.createElement("div");
    body.className = "wb-book-stage-body";
    for (const child of [...panel.children]) if (child !== actions) body.append(child);
    const hint = document.createElement("span");
    hint.className = "wb-book-action-hint";
    hint.textContent = "按当前素材与模型生成，结果确认后保存";
    actions.prepend(hint);
    actions.classList.add("wb-book-action-dock");
    panel.prepend(body);
    panel.append(actions);
  }
}

// ============================================================
// 渲染：章节列表
// ============================================================

function visibleChapters() {
  const keyword = novel.filter.trim().toLowerCase();
  if (!keyword) return novel.chapters;
  return novel.chapters.filter((row) => String(row.title || "").toLowerCase().includes(keyword));
}

function renderChapters() {
  const list = $("#novelChapterList");
  if (!list) return;
  const empty = $("#novelChapterEmpty");
  // 导入暂存态：列表显示待勾选的章节（复选框可点）；作品态：显示已保存章节。
  if (novel.staged) {
    const rows = novel.staged.chapters || [];
    const keyword = novel.filter.trim().toLowerCase();
    const shown = keyword
      ? rows.filter((row) => String(row.title || "").toLowerCase().includes(keyword))
      : rows;
    list.replaceChildren(...shown.map(stagedRow));
    if (empty) {
      empty.hidden = shown.length > 0;
      empty.textContent = rows.length
        ? "没有匹配的章节。换个关键词试试。"
        : "这本书里没有拆出章节。";
    }
    updatePickedCount();
    return;
  }
  const rows = visibleChapters();
  list.replaceChildren(...rows.map(chapterRow));
  if (empty) {
    empty.hidden = rows.length > 0;
    empty.textContent = novel.chapters.length
      ? "没有匹配的章节。换个关键词试试。"
      : "还没有章节。点击右上角「⋯」，选择「导入 TXT 新建作品」。";
  }
  renderChapterSourceNote();
  updatePickedCount();
}

function renderChapterSourceNote() {
  const note = $("#novelChapterNote");
  if (!note) return;
  note.hidden = novel.stage !== "storyboard";
  if (note.hidden) {
    note.textContent = "";
    return;
  }
  const source = selectedScriptSource();
  note.textContent = source.version
    ? `分镜生图按所选剧本第 ${source.version} 版的 ${source.scenes.length} 场生成，章节不参与勾选；要改场次请到「剧本」阶段。`
    : "分镜生图需要先保存剧本，章节不参与勾选；先到「剧本」阶段生成并保存场次。";
}

function stagedRow(row) {
  const label = document.createElement("label");
  label.className = "novel-chapter-row";
  const checked = novel.picked.has(row.i);
  label.classList.toggle("picked", checked);
  const box = document.createElement("input");
  box.type = "checkbox";
  box.checked = checked;
  box.dataset.novelPick = String(row.i);
  box.setAttribute("aria-label", `选择 ${row.title}`);
  const copy = document.createElement("span");
  copy.className = "novel-chapter-copy";
  const title = document.createElement("strong");
  title.textContent = row.title;
  const meta = document.createElement("small");
  meta.textContent = `${fmtChars(row.len)} 字`;
  copy.append(title, meta);
  const no = document.createElement("span");
  no.className = "novel-chapter-no";
  no.textContent = String(row.i).padStart(2, "0");
  label.append(box, copy, no);
  return label;
}

/** 分镜阶段只读行：分镜按剧本场次生成，章节勾选不参与，别给可点的假象。 */
function storyboardChapterRow(row) {
  const item = document.createElement("div");
  item.className = "novel-chapter-row readonly";
  const copy = document.createElement("span");
  copy.className = "novel-chapter-copy";
  const title = document.createElement("strong");
  title.textContent = row.title;
  const meta = document.createElement("small");
  meta.textContent = `${fmtChars(row.len)} 字`;
  copy.append(title, meta);
  const no = document.createElement("span");
  no.className = "novel-chapter-no";
  no.textContent = String(row.i).padStart(2, "0");
  item.append(copy, no);
  return item;
}

function chapterRow(row) {
  // 拆章阶段：点一行 = 打开这一章（看原文与改编稿）。
  // 要素/大纲/剧本阶段：同一行要能勾选当素材，所以换成带复选框的 label。
  // 分镜阶段：场次来自剧本，章节列表只供翻看，不做勾选。
  if (novel.stage === "storyboard") return storyboardChapterRow(row);
  if (novel.stage !== "split") {
    const label = stagedRow(row);
    label.dataset.novelChapter = String(row.i);
    label.classList.toggle("active", row.i === novel.chapterNo);
    const adapted = Number(row.adapted_count) || 0;
    if (adapted > 0) {
      const tail = label.querySelector(".novel-chapter-copy small");
      if (tail) tail.textContent = `${fmtChars(row.len)} 字 · 另有 ${adapted} 份改编稿`;
    }
    return label;
  }
  const button = document.createElement("button");
  button.type = "button";
  button.className = "novel-chapter-row";
  button.dataset.novelChapter = String(row.i);
  button.classList.toggle("active", row.i === novel.chapterNo);
  const copy = document.createElement("span");
  copy.className = "novel-chapter-copy";
  const title = document.createElement("strong");
  title.textContent = row.title;
  const meta = document.createElement("small");
  const bits = [`${fmtChars(row.len)} 字`];
  const count = Number(row.manuscript_count) || 1;
  if (count > 1) bits.push(`${count} 份稿件`);
  if (row.base_kind === "legacy") bits.push("原文缺失");
  meta.textContent = bits.join(" · ");
  copy.append(title, meta);
  const no = document.createElement("span");
  no.className = "novel-chapter-no";
  no.textContent = String(row.i).padStart(2, "0");
  button.append(copy, no);
  return button;
}

function updatePickedCount() {
  const el = $("#novelSelectedCount");
  if (!el) return;
  el.textContent = novel.staged
    ? `已选 ${novel.picked.size} / ${novel.staged.chapters.length} 章`
    : `共 ${novel.chapters.length} 章`;
}

function renderBookSummary() {
  const book = novel.book;
  const staged = novel.staged;
  const titleEl = $("#novelBookTitle");
  const metaEl = $("#novelBookMeta");
  const cover = $("#novelBookCover");
  if (staged) {
    // 书名去掉扩展名：文件叫「长夜灯.txt」，作品名应该是「长夜灯」。
    const bookName = String(staged.name || "").replace(/\.[^.]+$/, "") || staged.name;
    if (titleEl) titleEl.textContent = `《${bookName}》`;
    if (metaEl) {
      metaEl.textContent =
        `${staged.total} 章 · 编码 ${staged.encoding} · ${LEVEL_LABELS[staged.split_level] || staged.split_level}`;
    }
    if (cover) cover.textContent = "待";
    const stats = [$("#novelStatChapters"), $("#novelStatChars"), $("#novelStatState")];
    if (stats[0]) stats[0].textContent = String(staged.total);
    if (stats[1]) stats[1].textContent = fmtChars(staged.total_len);
    if (stats[2]) stats[2].textContent = "待保存";
    return;
  }
  if (book) {
    if (titleEl) titleEl.textContent = bookTitleLabel(book.title);
    if (metaEl) {
      const source = book.source || {};
      const parts = [source.encoding ? `编码 ${source.encoding}` : ""];
      if (source.split_level) parts.push(LEVEL_LABELS[source.split_level] || source.split_level);
      metaEl.textContent = parts.filter(Boolean).join(" · ") || "已保存作品";
    }
    if (cover) cover.textContent = "创";
    const stats = [$("#novelStatChapters"), $("#novelStatChars"), $("#novelStatState")];
    if (stats[0]) stats[0].textContent = String(book.chapter_count);
    if (stats[1]) stats[1].textContent = fmtChars(book.source?.total_len || 0);
    if (stats[2]) stats[2].textContent = novel.broken.length ? "数据异常" : "已保存";
    return;
  }
  if (titleEl) titleEl.textContent = "还没有打开作品";
  if (metaEl) metaEl.textContent = "导入一本 TXT 即可开始";
  if (cover) cover.textContent = "创";
  const stats = [$("#novelStatChapters"), $("#novelStatChars"), $("#novelStatState")];
  if (stats[0]) stats[0].textContent = "0";
  if (stats[1]) stats[1].textContent = "0";
  if (stats[2]) stats[2].textContent = "未导入";
}

function renderImportBlock() {
  const block = $("#novelImportBlock");
  if (!block) return;
  block.hidden = !novel.staged;
  const save = $("#novelSaveBook");
  if (save) save.disabled = !novel.staged || novel.busy;
  if (!novel.staged) return;
  const staged = novel.staged;
  const stateEl = $("#novelImportState");
  if (stateEl) stateEl.textContent = "待保存";
  const note = $("#novelImportNote");
  if (note) {
    note.textContent =
      `共 ${staged.total} 章、约 ${fmtChars(staged.total_len)} 字。` +
      `拆分层级：${LEVEL_LABELS[staged.split_level] || staged.split_level}。` +
      `编码 ${staged.encoding} 是实际选中的解码方式，不代表源文件就是这个编码。` +
      "勾选要保留的章节，再点「保存为作品」。";
  }
}

// ============================================================
// 渲染：原文与改编稿卡片
// ============================================================

function manuscriptRows() {
  return Array.isArray(novel.chapter?.manuscripts) ? novel.chapter.manuscripts : [];
}

function manuscriptLabel(row) {
  return String(row?.label || MANUSCRIPT_KIND_LABELS[row?.kind] || "稿件");
}

function manuscriptKindLabel(row) {
  return String(row?.kind_label || MANUSCRIPT_KIND_LABELS[row?.kind] || "");
}

/** 稿件正文：优先用缓存，基础稿件的正文随单章接口一起回来。 */
function manuscriptBody(row) {
  if (!row) return "";
  const cached = novel.manuscriptBodies.get(row.id);
  if (typeof cached === "string") return cached;
  if (row.id === novel.chapter?.base_manuscript_id) return String(novel.chapter?.content || "");
  return "";
}

async function ensureManuscriptBody(row) {
  if (!row || !novel.bookId) return "";
  const cached = novel.manuscriptBodies.get(row.id);
  if (typeof cached === "string") return cached;
  if (row.id === novel.chapter?.base_manuscript_id && novel.chapter?.content) return novel.chapter.content;
  try {
    const payload = await api(
      `/api/novel/books/${encodeURIComponent(novel.bookId)}/chapters/${row.chapter_no || novel.chapterNo}/manuscripts/${encodeURIComponent(row.id)}`
    );
    const body = String(payload?.content ?? "");
    novel.manuscriptBodies.set(row.id, body);
    return body;
  } catch (error) {
    fail("读取稿件失败", error);
    return "";
  }
}

function isExpanded(manuscriptId) {
  return novel.expanded.has(String(manuscriptId));
}

function toggleExpanded(manuscriptId) {
  const id = String(manuscriptId);
  if (novel.expanded.has(id)) novel.expanded.delete(id);
  else novel.expanded.add(id);
  // 记住「这一章用户亲手收过」，之后重新渲染 / 轮询都不再自动撑开。
  if (novel.chapterNo) novel.expandedTouched.add(novel.chapterNo);
}

function manuscriptCard(row) {
  const card = document.createElement("article");
  card.className = "novel-manuscript-card";
  card.dataset.novelManuscriptCard = row.id;
  card.classList.toggle("base", row.id === novel.chapter?.base_manuscript_id);
  card.classList.toggle("adapted", row.kind === "manual" || row.kind === "ai");
  card.classList.toggle("legacy", row.kind === "legacy");
  card.classList.toggle("broken", Boolean(row.broken));
  const open = isExpanded(row.id);

  const head = document.createElement("div");
  head.className = "novel-manuscript-head";
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "novel-manuscript-toggle";
  toggle.dataset.novelManuscriptToggle = row.id;
  toggle.setAttribute("aria-expanded", String(open));
  toggle.title = open ? "收起正文" : "展开正文";
  const caret = document.createElement("span");
  caret.className = "novel-manuscript-caret";
  caret.setAttribute("aria-hidden", "true");
  caret.textContent = open ? "▾" : "▸";
  const label = document.createElement("strong");
  label.textContent = manuscriptLabel(row);
  toggle.append(caret, label);

  const meta = document.createElement("small");
  meta.className = "novel-manuscript-meta";
  const bits = [manuscriptKindLabel(row), `${fmtChars(row.len)} 字`];
  if (row.kind === "manual" || row.kind === "ai") bits.push(fmtTime(row.created_at));
  if (row.source_manuscript_id) {
    const source = manuscriptRows().find((item) => item.id === row.source_manuscript_id);
    bits.push(source ? `来源：${manuscriptLabel(source)}` : "来源稿件已删除");
  }
  if (row.broken) bits.push("文件损坏，需要重新导入或删除");
  meta.replaceChildren(...bits.filter(Boolean).map((text) => {
    const line = document.createElement("span");
    line.textContent = text;
    return line;
  }));

  head.append(toggle, meta);
  card.append(head);

  if (row.broken) return card;

  const actions = document.createElement("div");
  actions.className = "novel-manuscript-actions";
  const mk = (text, action, title, extra = "") => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `control-button tiny${extra}`;
    btn.dataset.novelManuscriptAction = action;
    btn.dataset.novelManuscriptId = row.id;
    btn.title = title;
    btn.textContent = text;
    return btn;
  };
  actions.append(
    mk("编辑", "edit", "基于这份稿件编辑；保存时新增一份改编稿，原文与这份稿件都会保留"),
    mk("AI 润色", "ai", "按你的要求让 AI 改写这一份稿件，结果保存后新增一张卡片"),
  );
  const used = novel.manuscriptChoice.get(novel.chapterNo) === row.id;
  const isBase = row.id === novel.chapter?.base_manuscript_id;
  if (!used) actions.append(mk("用于后续生成", "use", "让后续阶段的这一章默认使用这份稿件"));
  const inUse = document.createElement("span");
  inUse.className = "novel-manuscript-inuse";
  inUse.textContent = used ? "本次生成使用中" : (isBase ? "默认素材" : "");
  if (inUse.textContent) actions.append(inUse);
  card.append(actions);

  if (novel.editingManuscriptId === row.id) {
    const editing = document.createElement("p");
    editing.className = "novel-note";
    editing.textContent = "正在编辑这份稿件；保存会新增一份改编稿。";
    card.append(editing);
  }
  if (open) {
    const body = document.createElement("pre");
    body.className = "novel-manuscript-body";
    body.textContent = manuscriptBody(row) || "正在读取正文…";
    card.append(body);
    // 正文还没取到（非基础稿件）：这一轮先占位，取回后重画。
    if (!novel.manuscriptBodies.has(row.id) && row.id !== novel.chapter?.base_manuscript_id) {
      void ensureManuscriptBody(row).then((text) => {
        if (novel.manuscriptBodies.has(row.id) && text) {
          body.textContent = text;
        }
      });
    }
  }
  return card;
}

function renderManuscripts() {
  const host = $("#novelManuscripts");
  if (!host) return;
  const rows = manuscriptRows();
  if (!rows.length) {
    host.replaceChildren();
    return;
  }
  host.replaceChildren(...rows.map(manuscriptCard));
  const originMissing = rows.every((row) => row.kind !== "original")
    && rows.some((row) => row.kind === "legacy");
  if (originMissing) {
    const note = document.createElement("p");
    note.className = "novel-note novel-origin-missing";
    const reason = String(novel.book?.origin_recovery?.reason || "");
    note.textContent = "这一章的原文在升级前就没有单独保存过，现有正文是升级前保存的内容"
      + (reason ? `（${reason}）` : "") + "。后续生成可以直接使用这份稿件。";
    host.append(note);
  }
}

function renderManuscriptEditor() {
  const box = $("#novelManuscriptEdit");
  if (!box) return;
  const editing = Boolean(novel.editingManuscriptId) && novel.stage === "split";
  box.hidden = !editing;
  const aiBox = $("#novelAiEdit");
  if (aiBox) aiBox.hidden = !(novel.aiTargetId && novel.stage === "split");
  if (!editing) return;
  const source = manuscriptRows().find((row) => row.id === novel.editingManuscriptId);
  const head = $("#novelManuscriptEditHead");
  if (head) {
    head.textContent = `编辑${source ? manuscriptLabel(source) : "稿件"}`;
  }
  const note = $("#novelManuscriptEditNote");
  if (note) note.textContent = source ? `基于「${manuscriptLabel(source)}」` : "";
  const body = $("#novelChapterBody");
  if (body && document.activeElement !== body) body.value = novel.editDraft;
  const hint = $("#novelManuscriptEditNoteBody");
  if (hint) {
    hint.textContent = source
      ? `保存后会新增一张改编稿卡片，「${manuscriptLabel(source)}」逐字保留。内容没改动时不会重复建卡。`
      : "保存后会新增一张改编稿卡片。";
  }
  const save = $("#novelSaveChapter");
  if (save) save.disabled = novel.busy || !String(novel.editDraft || "").trim();
  const del = $("#novelDeleteChapter");
  if (del) del.disabled = novel.busy || novel.chapters.length <= 1;
}

function renderAiEditor() {
  const box = $("#novelAiEdit");
  if (!box || box.hidden) return;
  const source = manuscriptRows().find((row) => row.id === novel.aiTargetId);
  const head = $("#novelAiEditHead");
  if (head) head.textContent = source ? `AI 润色「${manuscriptLabel(source)}」` : "AI 润色 / 改编";
  const note = $("#novelAiNote");
  const result = $("#novelAiResult");
  const warning = $("#novelAiWarning");
  const slot = novel.adaptTask;
  const task = novel.tasks.find((row) => row.id === slot.activeTaskId);
  const status = String(task?.status || "");
  // 生成过程与终稿都就地显示：先看到稿子，再决定是否「保存改编稿」进作品。
  if (hasResultArtifact(task) && !task._novelArtifactLoaded && !task._novelDetailError) void loadStageTaskDetail(task.id);
  const draft = hasResultArtifact(task) ? resultArtifactText(task, slot.streamText) : String(slot.streamText || task?.result || "");
  if (result) {
    result.textContent = draft;
    result.hidden = !draft.trim();
    renderNovelResultArtifact(result, task, "adapt");
  }
  const bits = [];
  if (source) bits.push("AI 会根据这份稿件和你的要求生成新稿，原文会保留。");
  if (slot.progressNote) bits.push(slot.progressNote);
  if (task) {
    bits.push(`任务${TASK_STATUS_LABELS[status] || "状态未知"}。`);
    if (effortText(task)) bits.push(effortText(task));
    if (status === "done" && draft.trim()) bits.push("结果还没保存；保存后才会新增稿件卡片。");
  }
  if (warning) {
    const lines = [...bits];
    for (const noteRow of slot.warnings || []) lines.push(noteRow);
    warning.textContent = lines.join(" ");
  }
  if (note) {
    note.textContent = draft.trim()
      ? "上面是生成结果，还没进作品；点「保存改编稿」才会新增一张稿件卡片。"
      : (status === "queued" || status === "running"
        ? "正在生成，结果会实时显示在这里。"
        : "生成中、失败或取消只产生任务记录；成功的结果会先显示在这里，点「保存改编稿」才进作品。");
  }
  const submit = $("#novelAiSubmit");
  if (submit) {
    const ready = status === "done" && resultArtifactReady(task) && draft.trim();
    submit.textContent = ready ? "保存改编稿" : "开始改编";
    submit.disabled = novel.busy || (!ready && (!novel.aiModelName || !String($("#novelAiRequest")?.value || "").trim()));
  }
}

function renderEditor() {
  const placeholder = $("#novelEditorPlaceholder");
  const fields = $("#novelEditorFields");
  const stagePanel = $("#novelStagePanel");
  const head = $("#novelEditorHead");
  const hint = $("#novelEditorHint");
  const chapter = novel.chapter;
  const stageMode = novel.stage !== "split";
  // 阶段二：编辑区换成生成面板，章节稿件卡片整体让位。
  if (stagePanel) stagePanel.hidden = !stageMode;
  if (fields) fields.hidden = stageMode || !chapter;
  if (placeholder) placeholder.hidden = stageMode || Boolean(chapter);
  // 拆章也要同步滑条：润色面板里的那份用的是同一份状态。
  renderLimits();
  if (stageMode) {
    activateStagePanel(novel.stage);
    const copy = STAGE_COPY[novel.stage];
    if (head) head.textContent = copy?.title || stageLabel(novel.stage);
    if (hint) hint.textContent = copy?.hint || "";
    renderStagePanel();
    return;
  }
  if (!chapter) {
    if (head) head.textContent = "章节与稿件";
    if (hint) hint.textContent = novel.staged ? "勾选章节后保存为作品，再打开单章" : "选一章开始";
    return;
  }
  if (head) head.textContent = "章节与稿件";
  const rows = manuscriptRows();
  if (hint) {
    hint.textContent = `第 ${chapter.i} 章 · ${rows.length} 份稿件`
      + (chapter.base_kind === "legacy" ? " · 原文缺失" : "");
  }
  const titleInput = $("#novelChapterTitle");
  if (titleInput && document.activeElement !== titleInput) titleInput.value = chapter.title;
  const meta = $("#novelEditorMeta");
  if (meta) {
    meta.replaceChildren(
      metaItem("字数", String(chapter.len)),
      metaItem("稿件", String(rows.length)),
      metaItem("版本", `第 ${chapter.revision} 版`),
      metaItem("状态", novel.editingManuscriptId ? "正在编辑稿件" : "已保存"),
    );
  }
  renderManuscripts();
  renderManuscriptEditor();
  renderAiEditor();
}

function metaItem(label, value) {
  const wrap = document.createElement("div");
  wrap.className = "novel-meta-item";
  const span = document.createElement("span");
  span.textContent = label;
  const b = document.createElement("b");
  b.textContent = value;
  wrap.append(span, b);
  return wrap;
}

// ============================================================
// 阶段二：要素 / 大纲 / 剧本生成
// ============================================================

function versionStamp(row) {
  const ms = Number(row?.updated_at || 0);
  return fmtTime(ms);
}

function versionLabel(row) {
  const chapters = Array.isArray(row?.chapter_ids) ? row.chapter_ids : [];
  return `第 ${row.version} 版 · ${versionStamp(row)}${chapters.length ? ` · 第 ${chapters.join("、")} 章` : " · 来源未记录"}`;
}

function contextVersionRows(stage) {
  const rows = novel.book?.[`${stage}_versions`] || [];
  if (stage === "script") {
    const versions = (Array.isArray(rows) ? rows : [])
      .filter((row) => Number.isInteger(Number(row?.version)) && Number(row.version) > 0)
      .slice().sort((a, b) => Number(a.version) - Number(b.version));
    if (versions.length) return versions;
    // 公共 DTO 的有效版号区分旧版单稿与显式清空的版本列表。
    const version = Number(novel.book?.script_version || 0);
    return version > 0 && Array.isArray(novel.book?.script) && novel.book.script.length
      ? [{ version, script: novel.book.script, updated_at: novel.book.script_updated_at }]
      : [];
  }
  if (rows.length) return rows;
  if (stage === "elements" && novel.book?.elements?.raw) {
    return [{ ...novel.book.elements, version: novel.book.elements.version || 1 }];
  }
  if (stage === "outline" && novel.book?.outline) {
    return [{ version: novel.book.outline_version || 1, updated_at: novel.book.outline_updated_at }];
  }
  return [];
}

function selectedScriptSource() {
  const rows = contextVersionRows("script");
  const current = Number(novel.book?.script_version || 0);
  const latest = rows.find((row) => Number(row.version) === current) || rows.at(-1) || null;
  const row = rows.find((item) => Number(item.version) === Number(novel.selectedVersions.script)) || latest;
  const version = Number(row?.version || 0);
  // 场次编辑直接更新当前剧本；最新版本不能读尚未刷新的版本行副本。
  const scenes = row && row === latest && Array.isArray(novel.book?.script)
    ? novel.book.script : (Array.isArray(row?.script) ? row.script : []);
  return { rows, row, version, latestVersion: Number(latest?.version || 0), scenes };
}

function storyboardTaskSourceText(task) {
  if (!task) return "";
  const input = task.input?.novel;
  const sources = input?.sources || task.novel?.sources || {};
  const version = Number(sources.script_version || input?.script_version || task.novel?.script_version || 0);
  const count = sources.scene_count != null ? Number(sources.scene_count)
    : (Array.isArray(input?.scene_snapshot) ? input.scene_snapshot.length : null);
  if (!version && !task.input && !task._novelDetailLoaded) {
    return task._novelDetailError ? "剧本来源读取失败，请重新打开该任务。" : "正在读取任务的剧本来源。";
  }
  return `${version > 0 ? `剧本第 ${version} 版` : "未记录剧本版号"}${Number.isInteger(count) && count >= 0 ? ` · ${count} 场` : ""}。`;
}

function selectedContextVersion(stage) {
  const rows = contextVersionRows(stage);
  return rows.find((row) => Number(row.version) === novel.selectedVersions[stage]) || rows.at(-1) || null;
}

function stageTaskSaved(stage, taskId) {
  if (!taskId) return false;
  return (novel.book?.[`${stage}_versions`] || []).some((row) => row.task_id === taskId)
    || (stage === "elements" ? novel.book?.elements?.task_id : novel.book?.[`${stage}_task_id`]) === taskId;
}

function renderNovelResultArtifact(anchor, task, stage) {
  const bookId = novel.bookId;
  const bookToken = novel.bookToken;
  const chapterNo = novel.chapterNo;
  const isCurrent = () => novel.bookId === bookId && novel.bookToken === bookToken
    && (stage === "adapt" ? novel.chapterNo === chapterNo && novel.adaptTask.activeTaskId === task?.id
      : novel.stage === stage && storyboardDisplayTask(stageState(stage))?.id === task?.id);
  renderResultArtifact(anchor, task, { scope: `${bookId}:${chapterNo}:${stage}`, isCurrent,
    onResume: async (taskId, requestKey, current) => {
      const { task: resumed } = await api(`/api/studio/tasks/${encodeURIComponent(taskId)}/resume-result`, {
        method: "POST", body: { request_key: requestKey },
      });
      if (!current() || !resumed?.id) return;
      const source = resumed.input?.novel || resumed.novel;
      if (source?.book_id !== bookId || source.stage !== stage) throw new Error("接续任务来源不符");
      const slot = stage === "adapt" ? novel.adaptTask : stageState(stage);
      slot.activeTaskId = resumed.id;
      slot.viewTaskId = "";
      slot.streamText = "";
      slot.taskCursor = 0;
      slot.rowsForTaskId = "";
      slot.validation = null;
      slot.review = null;
      slot.validationSeq = (slot.validationSeq || 0) + 1;
      novel.tasks = [resumed, ...novel.tasks.filter(row => row.id !== resumed.id)];
      if (stage === "adapt") renderAiEditor();
      else renderStagePanel();
      scheduleTaskPolling();
      toast("已按原冻结来源继续，已落盘片段保留");
    } });
}

function stageTaskText(stageData, task) {
  if (hasResultArtifact(task)) return resultArtifactText(task,
    task?.id === stageData.activeTaskId ? stageData.streamText : "");
  // 终态以完整落盘结果为准，最后一页流事件可能尚未取完。
  if (TERMINAL_TASK_STATUSES.has(String(task?.status || ""))) {
    return String(task?.result || task?.result_partial || "");
  }
  return String((task?.id === stageData.activeTaskId ? stageData.streamText : "")
    || task?.result || task?.result_partial || "");
}

function selectedStageVersion(stage) {
  const versions = stage === "elements" ? novel.book?.elements_versions : novel.book?.outline_versions;
  const selectedNumber = novel.selectedVersions[stage];
  return versions?.find((row) => Number(row.version) === selectedNumber) || versions?.at(-1) || null;
}

function reconcileSelectedVersions() {
  for (const stage of ["elements", "outline", "script"]) {
    const selected = Number(novel.selectedVersions[stage] || 0);
    const rows = stage === "script" ? contextVersionRows(stage) : (novel.book?.[`${stage}_versions`] || []);
    if (selected && !rows.some((row) => Number(row.version) === selected)) {
      novel.selectedVersions[stage] = 0;
      if (stage === "script") {
        const fallback = selectedScriptSource().version;
        novel.scriptSelectionNotice = `所选剧本第 ${selected} 版已删除，${fallback ? `已切换到第 ${fallback} 版，请确认后再生成。` : "已无可用剧本，请先保存剧本。"}`;
        novel.budgetToken += 1;
        novel.budget = null;
        novel.previewSources = null;
        novel.stageWarnings = [];
      }
    }
  }
}

function stageSavedText(stage) {
  if (!novel.book) return "";
  if (stage === "elements") {
    const version = selectedStageVersion(stage);
    if (version?.raw) return String(version.raw);
    const elements = novel.book.elements || {};
    if (elements.raw) return String(elements.raw);
    const lines = [];
    const push = (label, rows) => {
      if (!rows || !rows.length) return;
      lines.push(`## ${label}`);
      for (const row of rows) lines.push(`· ${row}`);
    };
    push("人物", elements.characters);
    push("场景", elements.scenes);
    push("道具", elements.props);
    return lines.join("\n");
  }
  const version = selectedStageVersion(stage);
  if (version?.text) return String(version.text);
  return String(novel.book.outline || "");
}

function stageSavedAt(stage) {
  const selected = selectedStageVersion(stage);
  return selected ? versionLabel(selected) : "";
}

/** 逐章稿件选择：每章一个下拉，默认原文。 */
/** 逐章稿件选择：每章一个下拉，默认原文。
 *
 * 每章的稿件清单要单独取（单章接口才带清单）；这里按需拉一次并缓存，
 * 否则其它章节的下拉只能显示「原文」，用户看不到该章的改编稿。
 */
function renderPickManuscripts() {
  const host = $("#novelPickManuscripts");
  if (!host) return;
  const picked = [...novel.picked].sort((a, b) => a - b);
  // 拆章与分镜生图不按章节选稿：分镜吃的是已保存剧本场次，没有逐章素材。
  // 导入暂存态（还没保存为作品）也不画：清单要按章接口取，bookId 为空时
  // loadChapterRoster 直接短路，下拉会永远停在「正在读取稿件…」。
  if (novel.stage === "split" || novel.stage === "storyboard"
    || novel.staged || !novel.bookId || !picked.length) {
    host.replaceChildren();
    host.hidden = true;
    return;
  }
  host.hidden = false;
  const rows = picked.map((chapterNo) => {
    const wrap = document.createElement("label");
    wrap.className = "novel-pick-manuscript";
    const title = document.createElement("span");
    const chapter = novel.chapters.find((row) => row.i === chapterNo);
    title.textContent = `第 ${chapterNo} 章${chapter?.title ? `《${chapter.title}》` : ""}`;
    const select = document.createElement("select");
    select.dataset.novelPickManuscript = String(chapterNo);
    select.setAttribute("aria-label", `第 ${chapterNo} 章使用哪份稿件`);
    const known = chapterNo === novel.chapterNo ? manuscriptRows() : novel.chapterRosters.get(chapterNo);
    if (!known) {
      // 还没取到这一章的稿件清单：先占位，取回后重画（不假装只有原文）。
      const pending = document.createElement("option");
      pending.value = "";
      pending.textContent = "正在读取稿件…";
      select.append(pending);
      select.disabled = true;
      void loadChapterRoster(chapterNo);
    } else {
      const options = known.length ? known : [{ id: "", label: "原文", kind: "original", len: chapter?.len || 0 }];
      for (const row of options) {
        const option = document.createElement("option");
        // 基础稿件（原文 / 升级前正文）用空值表示「默认稿件」：服务端把空值解析成
        // 该章的基础稿件，两边口径一致；用稿件 ID 当值会让默认选项选不中而显示空白。
        const isBase = row.id === (chapterNo === novel.chapterNo
          ? novel.chapter?.base_manuscript_id
          : novel.chapters.find((item) => item.i === chapterNo)?.base_manuscript_id);
        option.value = (isBase || !row.id) ? "" : row.id;
        const suffix = row.kind === "original" ? "" : `（${fmtChars(row.len)} 字）`;
        option.textContent = `${manuscriptLabel(row)}${suffix}`;
        select.append(option);
      }
      const choice = novel.manuscriptChoice.get(chapterNo) || "";
      if (choice && !options.some((row) => row.id === choice)) {
        const option = document.createElement("option");
        option.value = choice;
        option.textContent = "已选稿件（已不在这一章）";
        select.append(option);
      }
      select.value = choice;
    }
    wrap.append(title, select);
    return wrap;
  });
  host.replaceChildren(...rows);
}

/** 取某一章的稿件清单（只缓存清单，不带正文）。 */
async function loadChapterRoster(chapterNo) {
  if (!novel.bookId || novel.chapterRosters.has(chapterNo) || novel.chapterRostersInflight.has(chapterNo)) return;
  novel.chapterRostersInflight.add(chapterNo);
  try {
    const payload = await api(
      `/api/novel/books/${encodeURIComponent(novel.bookId)}/chapters/${chapterNo}`
    );
    novel.chapterRosters.set(chapterNo, Array.isArray(payload?.manuscripts) ? payload.manuscripts : []);
    if (payload?.content_manuscript_id) {
      novel.manuscriptBodies.set(payload.content_manuscript_id, String(payload.content || ""));
    }
  } catch (_error) {
    // 读不到就保持占位；用户仍可用当前打开的这一章，不因此挡住生成。
  } finally {
    novel.chapterRostersInflight.delete(chapterNo);
    renderPickManuscripts();
  }
}

function renderLimits() {
  const limits = novel.limits;
  const body = $("#novelBodyChars");
  const bodyValue = $("#novelBodyCharsValue");
  const maxChapters = $("#novelMaxChapters");
  const maxValue = $("#novelMaxChaptersValue");
  // 拆章阶段用润色面板里的那份滑条（阶段面板整块隐藏）；两份滑条共享 novel.bodyChars，
  // 这里同时同步它们的取值与范围，避免一处改了另一处显示旧值。
  const aiBody = $("#novelAiBodyChars");
  const aiValue = $("#novelAiBodyCharsValue");
  if (body) {
    body.min = String(limits.min);
    body.max = String(limits.max);
    body.step = String(limits.step);
    if (document.activeElement !== body) body.value = String(novel.bodyChars);
  }
  if (bodyValue) bodyValue.textContent = String(novel.bodyChars);
  if (maxChapters) {
    maxChapters.min = String(limits.chaptersMin);
    maxChapters.max = String(limits.chaptersMax);
    if (document.activeElement !== maxChapters) maxChapters.value = String(novel.maxChapters);
  }
  if (maxValue) maxValue.textContent = String(novel.maxChapters);
  if (aiBody) {
    aiBody.min = String(limits.min);
    aiBody.max = String(limits.max);
    aiBody.step = String(limits.step);
    if (document.activeElement !== aiBody) aiBody.value = String(novel.bodyChars);
  }
  if (aiValue) aiValue.textContent = String(novel.bodyChars);
}

function renderStagePanel() {
  const stage = novel.stage;
  const stageData = stageState(stage);
  const isStoryboard = stage === "storyboard";
  renderChapterSourceNote();
  renderLimits();
  renderPickManuscripts();
  // 分镜生图不吃章节素材：正文上限滑条对它没有意义，整块让位。
  document.querySelector("#novelStagePanel .novel-limits")?.toggleAttribute("hidden", isStoryboard);
  // 结构化字段输出：只在有 schema 的阶段出现；开关只影响之后的新任务。
  const modeRow = $("#novelOutputModeRow");
  if (modeRow) modeRow.hidden = !JSON_OUTPUT_STAGES.has(stage) || !novel.bookId;
  const modeButton = $("#novelJsonOutput");
  if (modeButton) {
    modeButton.setAttribute("aria-checked", String(outputModeForStage(stage) === "json"));
  }

  // 素材勾选状态：用左栏已勾的章节；导入暂存态不允许生成。
  // 分镜生图看的是剧本场次数，不是勾选章节。
  const picked = [...novel.picked].sort((a, b) => a - b);
  const scriptSource = selectedScriptSource();
  const sceneCount = scriptSource.scenes.length;
  const overLimit = picked.length > novel.maxChapters;
  const ready = isStoryboard
    ? Boolean(novel.bookId) && sceneCount > 0 && !novel.staged
    : Boolean(novel.bookId) && picked.length > 0 && !novel.staged && !overLimit;
  const meta = $("#novelStageMeta");
  if (meta) {
    meta.replaceChildren(
      metaItem("作品", novel.book ? bookTitleLabel(novel.book.title) : "未打开"),
      ...(isStoryboard
        ? [metaItem("剧本版本", scriptSource.version ? `第 ${scriptSource.version} 版` : "尚未保存"),
           metaItem("剧本场次", sceneCount ? `${sceneCount} 场` : "还没有场次")]
        : [metaItem("素材章节", picked.length ? `${picked.length} 章` : "未选择"),
           metaItem("上限", `最多 ${novel.maxChapters} 章`)]),
    );
  }
  document.querySelectorAll("#novelStagePanel [data-novel-context]").forEach((section) => {
    section.hidden = section.dataset.novelContext !== stage || !novel.book;
    const elementRows = contextVersionRows("elements");
    const outlineRows = contextVersionRows("outline");
    const elementSelect = section.querySelector("[data-context-elements]");
    const outlineSelect = section.querySelector("[data-context-outline]");
    const scriptSelect = section.querySelector("[data-context-script]");
    if (scriptSelect) {
      scriptSelect.replaceChildren(...scriptSource.rows.map((row) => {
        const scenes = Number(row.version) === scriptSource.latestVersion && Array.isArray(novel.book?.script)
          ? novel.book.script : (Array.isArray(row.script) ? row.script : []);
        return new Option(`${versionLabel(row)} · ${scenes.length} 场`, String(row.version));
      }));
      if (!scriptSource.rows.length) scriptSelect.append(new Option("尚无已保存剧本", ""));
      scriptSelect.disabled = !scriptSource.rows.length;
      scriptSelect.value = scriptSource.version ? String(scriptSource.version) : "";
    }
    const scriptNotice = section.querySelector("[data-context-script-notice]");
    if (scriptNotice) {
      scriptNotice.textContent = novel.scriptSelectionNotice;
      scriptNotice.hidden = !novel.scriptSelectionNotice;
    }
    if (elementSelect) {
      elementSelect.replaceChildren(...elementRows.map((row) => new Option(versionLabel(row), String(row.version))));
      if (!elementRows.length) elementSelect.append(new Option("尚无已保存要素", ""));
      elementSelect.disabled = !elementRows.length;
      elementSelect.value = String(novel.selectedVersions.elements || elementRows.at(-1)?.version || "");
    }
    if (outlineSelect) {
      outlineSelect.replaceChildren(...outlineRows.map((row) => new Option(versionLabel(row), String(row.version))));
      if (!outlineRows.length) outlineSelect.append(new Option("尚无已保存大纲", ""));
      outlineSelect.disabled = !outlineRows.length;
      outlineSelect.value = String(novel.selectedVersions.outline || outlineRows.at(-1)?.version || "");
    }
    const continueSelect = section.querySelector("[data-outline-continue]");
    if (continueSelect) {
      // 「不接续」永远是第一项且默认选中：不选旧版就是原来的整段重写。
      continueSelect.replaceChildren(
        new Option("不接续（按本批素材重写）", ""),
        ...outlineRows.map((row) => new Option(versionLabel(row), String(row.version))),
      );
      const known = outlineRows.some((row) => Number(row.version) === Number(novel.continueOutlineVersion));
      if (!known) novel.continueOutlineVersion = 0;
      continueSelect.value = novel.continueOutlineVersion ? String(novel.continueOutlineVersion) : "";
      continueSelect.disabled = !outlineRows.length;
    }
  });
  const generate = $("#novelStageGenerate");
  // 本阶段已有排队/运行中的任务时禁止再点：tooltip 原口径「每次点击都会新建一条任务」
  // 在长任务（剧本 1 分钟+）下会堆出好几条重复任务（2026-11-04 用户反馈②）。
  const liveStageTask = novel.tasks.find((row) => row.module === "novel"
    && row.novel?.book_id === novel.bookId && row.novel?.stage === stage
    && ["queued", "running"].includes(String(row.status || ""))) || null;
  if (generate) {
    generate.disabled = !ready || stageData.busy || Boolean(liveStageTask);
    generate.textContent = stage === "script" ? "生成剧本"
      : (isStoryboard ? "生成分镜提示词" : `生成${stageLabel(stage)}`);
    generate.title = liveStageTask
      ? "本阶段已有任务在跑，等它完成或取消后再生成。"
      : "每次点击都会新建一条任务；可以在结果确认后再次生成，不会锁死本阶段。";
  }
  const warning = $("#novelStageWarning");
  if (warning) {
    const lines = [];
    if (liveStageTask) lines.push("本阶段已有生成任务在跑（见下方任务盒），等它完成或取消后再点生成。");
    if (novel.staged) lines.push("先把导入的章节保存为作品，再生成。");
    else if (!novel.bookId) lines.push("先打开或保存一个作品。");
    else if (isStoryboard && !sceneCount) lines.push(scriptSource.version
      ? `所选剧本第 ${scriptSource.version} 版没有场次，请选择其他版本或先保存剧本。`
      : "这个作品还没有已保存剧本；先到「剧本」阶段生成并保存场次。");
    else if (!isStoryboard && !picked.length) lines.push("在左侧勾选至少一章作为素材。");
    else if (!novel.stageModelName) lines.push("还没有可用模型，请到设置里检查模型。");
    else if (!isStoryboard && overLimit) {
      lines.push(`一次最多带 ${novel.maxChapters} 章（已选 ${picked.length} 章，多了 ${picked.length - novel.maxChapters} 章），请分批生成或调高上限。`);
    }
    for (const note of stageData.warnings) lines.push(note);
    warning.textContent = lines.join(" ");
  }

  // 任务区：进行中显示进度与取消；完成显示结果与写回；失败显示原因与重试。
  // 轮询/取消始终认 activeTaskId；保存只认当前展示的已完成任务。
  const taskBox = $("#novelStageTask");
  const savedBox = $("#novelStageSaved");
  const activeTask = novel.tasks.find((row) => row.id === stageData.activeTaskId) || null;
  const viewTask = stageData.viewTaskId
    ? (novel.tasks.find((row) => row.id === stageData.viewTaskId) || null)
    : null;
  const viewingHistory = Boolean(viewTask && activeTask && viewTask.id !== activeTask.id);
  const task = viewTask || activeTask;
  const viewingOtherTask = Boolean(task && task.id !== activeTask?.id);
  const jsonTask = Boolean(task && JSON_OUTPUT_STAGES.has(stage) && taskOutputMode(task) === "json");
  const taskStatus = String(task?.status || "");
  if (stageData.validation && stageData.validation.taskId !== task?.id) {
    stageData.validation = null;
    stageData.review = null;
  }
  if (jsonTask && taskStatus === "done"
      && stageData.validation?.taskId !== task.id && !stageData.validationLoading) {
    void loadStageValidation(stageData, task);
  }
  if (taskBox) taskBox.hidden = !task;
  const sourceNote = $("#novelStageTaskSources");
  if (sourceNote) {
    sourceNote.hidden = !isStoryboard || !task;
    sourceNote.textContent = isStoryboard && task ? `任务来源：${storyboardTaskSourceText(task)}` : "";
  }
  if (isStoryboard || hasResultArtifact(task)) {
    for (const sourceTask of new Set([task, activeTask])) {
      if (sourceTask && !sourceTask._novelDetailError
          && ((!sourceTask.input && !sourceTask._novelDetailLoaded)
            || (hasResultArtifact(sourceTask) && !sourceTask._novelArtifactLoaded))) {
        void loadStageTaskDetail(sourceTask.id);
      }
    }
  }
  if (task) {
    const stateEl = $("#novelStageTaskState");
    const status = String(task.status || "");
    if (stateEl) {
      stateEl.textContent = (viewingHistory ? "历史 · " : "") + (TASK_STATUS_LABELS[status] || "状态未知");
    }
    const note = $("#novelStageTaskNote");
    if (note) {
      const bits = [];
      if (effortText(task)) bits.push(effortText(task));
      if (viewingHistory) {
        bits.push(activeTask && !TERMINAL_TASK_STATUSES.has(String(activeTask.status || ""))
          ? "正在查看历史任务；当前任务仍在后台运行，可点「返回当前任务」。"
          : "正在查看历史任务。");
      }
      const elapsed = !viewingHistory && stageData.submittedAt ? Math.max(0, Math.floor((Date.now() - stageData.submittedAt) / 1000)) : 0;
      if (status === "queued") bits.push(`生成任务在后台排队${elapsed >= 5 ? `，已等待 ${elapsed} 秒` : ""}。作品页面不会被锁住。`);
      if (status === "running") {
        if (viewingHistory || !bodyHasText(stageData, task)) {
          if (!viewingHistory) {
            bits.push(elapsed >= 8
              ? `模型仍在处理，已等待 ${elapsed} 秒，尚未返回正文；中转较慢时页面会继续等待，你可以取消任务。`
              : "正在连接模型并等待首段回复，可以切到别的阶段继续操作。");
          }
        } else {
          const samples = stageData.recentDeltas;
          const span = samples.length > 1 ? (samples[samples.length - 1].at - samples[0].at) / 1000 : 0;
          const chars = samples.reduce((sum, row) => sum + row.chars, 0);
          const speed = span > 0 ? Math.max(1, Math.round(chars / span)) : 0;
          bits.push(`已生成 ${stageData.streamText.length || String(task.result || task.result_partial || "").length} 字${speed ? `，最近约 ${speed} 字/秒` : ""}。`);
        }
      }
      if (status === "failed" && task.error) bits.push(String(task.error));
      if (status === "failed") {
        const failure = task.result_failure && typeof task.result_failure === "object" ? task.result_failure : {};
        const retried = Number(failure.auto_retries_used) || 0;
        const budget = Number(failure.auto_retries_budget) || 0;
        const confirmed = Number(failure.confirmed_chars) || 0;
        if (failure.category === "empty") {
          bits.push(`模型没有返回可用正文${retried ? `（已自动重试 ${retried}/${budget || retried} 次）` : ""}。`);
        } else if (failure.category === "incomplete") {
          bits.push(`TXT 写入协议未完成，已保留 ${confirmed} 字确认片段；可点下方「继续未完成内容」，不会清空已确认内容。`);
        } else if (failure.category === "storage") {
          bits.push("结果写入本机失败；已确认片段仍保留，请检查磁盘后重试。");
        }
      }
      if (jsonTask) bits.push("本任务按开始时的结构化输出（JSON）模式执行。");
      if (status === "cancelled") bits.push("任务已取消。");
      if (status === "interrupted") bits.push("服务重启让任务中断了，可以重试。");
      note.textContent = bits.join(" ");
    }
    const body = stageTaskText(stageData, task);
    const result = $("#novelStageResult");
    if (result) {
      result.textContent = body;
      renderNovelResultArtifact(result, task, stage);
    }
    const back = $("#novelStageBackToActive");
    if (back) back.hidden = !viewingHistory || !activeTask;
    const cancel = $("#novelStageCancel");
    if (cancel) cancel.hidden = viewingOtherTask || TERMINAL_TASK_STATUSES.has(status);
    const retry = $("#novelStageRetry");
    if (retry) retry.hidden = viewingOtherTask || !["failed", "cancelled", "interrupted"].includes(status);
    const apply = $("#novelStageApply");
    // 当前与历史的完整结果都可以另存版本，保存历史不能改变正在执行的任务。
    // 分镜提示词不写回作品（结果直接发给造梦机），所以这一阶段不出现写回按钮。
    if (apply) {
      const saved = stageTaskSaved(stage, task.id);
      const invalidJson = jsonTask && stageData.validation?.taskId === task.id
        && stageData.validation.valid === false;
      apply.hidden = isStoryboard || invalidJson
        || !(status === "done" && resultArtifactReady(task) && body.trim());
      apply.disabled = Boolean(stageData.applyingTaskId) || saved;
      apply.textContent = saved ? "已保存到作品"
        : (jsonTask ? "校验并保存为新版本"
          : (stage === "script" ? "保存为新剧本版本" : `保存为新${stageLabel(stage)}版本`));
      apply.title = jsonTask
        ? "先按结构化 schema 校验，通过后转换为标准文本保存；不会把校验失败的 JSON 悄悄存成版本。"
        : "保存会新增一个版本并保留旧版；后续阶段可选择使用哪个版本。";
    }
  } else {
    const back = $("#novelStageBackToActive");
    if (back) back.hidden = true;
  }
  renderStageReview(stage, stageData, task);
  renderStageTaskHistory(stage, stageData.activeTaskId);

  // 「作品里已保存的结果」只给要素/大纲用；剧本阶段由场次列表承担；
  // 分镜生图不写回作品，没有已保存版本。
  const saved = stage === "script" || isStoryboard ? "" : stageSavedText(stage);
  if (savedBox) savedBox.hidden = !saved;
  if (saved) {
    const versionSelect = $("#novelStageVersion");
    const versions = stage === "elements" ? (novel.book?.elements_versions || []) : (novel.book?.outline_versions || []);
    // 下拉的选项本身就是完整版本标签，右侧小字只在「下拉藏起来（只有一个版本）」时补位，
    // 否则同一串「第 X 版 · 时间 · 章节」会在标题行出现两遍（2026-11-13 反馈）。
    let showSavedAt = true;
    if (versionSelect) {
      const currentNumber = stage === "elements" ? novel.book?.elements?.version : novel.book?.outline_version;
      const rows = versions.length ? versions : [{ version: currentNumber || 1 }];
      versionSelect.replaceChildren(...rows.map((row) => new Option(versionLabel(row), String(row.version))));
      versionSelect.value = String(novel.selectedVersions[stage] || rows.at(-1).version);
      showSavedAt = rows.length < 2;
      versionSelect.hidden = showSavedAt;
    }
    const savedBody = $("#novelStageSavedBody");
    if (savedBody) savedBody.textContent = saved;
    const savedAt = $("#novelStageSavedAt");
    if (savedAt) {
      const atText = showSavedAt ? stageSavedAt(stage) : "";
      savedAt.textContent = atText;
      savedAt.hidden = !atText;
    }
  }
  renderSceneBlock(stage === "script");
  renderStoryboard(stageData, storyboardDisplayTask(stageData));
  // 写法（系统提示词）：有自定义就显示在编辑框里并提供「恢复默认写法」。
  const systemBox = $("#novelStoryboardSystem");
  if (systemBox && document.activeElement !== systemBox) systemBox.value = novel.storyboardSystem;
  const resetBtn = $("#novelStoryboardReset");
  if (resetBtn) resetBtn.hidden = !novel.storyboardSystem;
  renderStoryboardPromptConfig();
  applyStageCollapse();
}

// 结构化校验：TXT 完整只代表写入协议完成；业务 schema 是否可用由服务端判定。
// 校验通过才允许直接保存；不通过时保留原始 TXT，给逐字段问题与修正/重新生成入口。
function renderStageReview(stage, stageData, task) {
  const block = $("#novelStageReview");
  if (!block) return;
  const head = $("#novelStageReviewHead");
  const note = $("#novelStageReviewNote");
  const issuesList = $("#novelStageReviewIssues");
  const textarea = $("#novelStageReviewText");
  const editBtn = $("#novelStageReviewEdit");
  const saveBtn = $("#novelStageReviewSave");
  const cancelBtn = $("#novelStageReviewCancel");
  const regenBtn = $("#novelStageReviewRegenerate");
  const jsonTask = Boolean(task && JSON_OUTPUT_STAGES.has(stage) && taskOutputMode(task) === "json");
  const status = String(task?.status || "");
  const validation = stageData.validation;
  const ready = jsonTask && status === "done" && validation?.taskId === task?.id;
  const editing = Boolean(stageData.review?.editing && stageData.review?.taskId === task?.id);
  block.hidden = !ready;
  if (!ready) {
    if (textarea) textarea.hidden = true;
    if (issuesList) issuesList.hidden = true;
    return;
  }
  const valid = validation.valid === true;
  const issues = Array.isArray(validation.issues) ? validation.issues : [];
  if (head) head.textContent = validation.requestFailed ? "结构化校验暂不可用"
    : (valid ? "结构化校验通过" : "结构化校验未通过");
  if (note) {
    if (validation.requestFailed) {
      note.textContent = `读取校验结果失败：${validation.error || "网络错误"}。仍可保存，服务端会再按 schema 校验；不合格不会写版本。`;
    } else if (valid) {
      const counts = validation.counts && typeof validation.counts === "object" ? validation.counts : {};
      const bits = [];
      if (counts.lines != null) bits.push(`${counts.scenes ?? 0} 场 · ${counts.lines} 行`);
      else if (counts.acts != null) bits.push(`三幕 · ${counts.points ?? 0} 条要点`);
      else if (counts.characters != null) {
        bits.push(`人物 ${counts.characters} · 场景 ${counts.scenes ?? 0} · 道具 ${counts.props ?? 0}`);
      }
      note.textContent = `${bits.length ? `${bits.join("；")}；` : ""}保存时转换为标准文本，原始 JSON 保留在任务记录里。`;
    } else {
      const auto = Number(validation.auto_retries_used) || 0;
      note.textContent = `${issues.length} 处问题；原始 TXT 与已确认片段都保留，未写入作品版本${auto ? `（已自动重试 ${auto} 次）` : ""}。`;
    }
  }
  if (issuesList) {
    issuesList.hidden = valid || !issues.length;
    issuesList.replaceChildren(...issues.map((issue) => {
      const item = document.createElement("li");
      const path = document.createElement("b");
      path.textContent = `${issue?.path || "$"}：`;
      item.append(path, document.createTextNode(String(issue?.message || "格式不符合 schema")));
      return item;
    }));
  }
  if (textarea) {
    textarea.hidden = !editing;
    if (editing) {
      if (stageData.review?.draft == null || stageData.review?.rendered !== true) {
        const draft = String(stageData.review?.draft ?? stageTaskText(stageData, task));
        textarea.value = draft;
        stageData.review.draft = draft;
        stageData.review.rendered = true;
      }
      textarea.disabled = Boolean(stageData.review?.saving);
    }
  }
  if (editBtn) editBtn.hidden = valid || editing;
  if (saveBtn) {
    saveBtn.hidden = valid || !editing;
    saveBtn.disabled = Boolean(stageData.review?.saving || stageData.applyingTaskId);
  }
  if (cancelBtn) cancelBtn.hidden = valid || !editing;
  if (regenBtn) regenBtn.hidden = valid || editing;
}

async function loadStageValidation(stageData, task) {
  const bookId = novel.bookId;
  const bookToken = novel.bookToken;
  const taskId = task.id;
  const stage = task?.input?.novel?.stage || task?.novel?.stage || novel.stage;
  const seq = (stageData.validationSeq || 0) + 1;
  stageData.validationSeq = seq;
  stageData.validationLoading = true;
  try {
    const payload = await api(`/api/novel/books/${encodeURIComponent(bookId)}/validate-content`, {
      method: "POST", body: { stage, task_id: taskId },
    });
    if (novel.bookId !== bookId || novel.bookToken !== bookToken || stageData.validationSeq !== seq) return;
    stageData.validation = { ...payload, taskId };
    stageData.review = null;
  } catch (error) {
    if (novel.bookId !== bookId || novel.bookToken !== bookToken || stageData.validationSeq !== seq) return;
    // 读不到校验结果不冒充「结构不合格」：保存时服务端仍会再校验。
    stageData.validation = {
      taskId, valid: true, requestFailed: true, issues: [],
      error: String(error?.message || error),
    };
  } finally {
    if (stageData.validationSeq === seq) {
      stageData.validationLoading = false;
      if (novel.bookId === bookId && novel.bookToken === bookToken) renderStagePanel();
    }
  }
}

function startCorrection(stageData, task) {
  stageData.review = {
    editing: true,
    taskId: task.id,
    draft: stageTaskText(stageData, task),
    rendered: false,
  };
  renderStagePanel();
}

function cancelCorrection(stageData) {
  stageData.review = null;
  renderStagePanel();
}

async function regenerateInvalidStage(stageData, task) {
  if (!window.confirm("重新生成会新建一条任务；当前结果与原始 TXT 都会保留。继续吗？")) return;
  stageData.review = null;
  await generateStage();
}

async function saveCorrectedStage(stageData, task) {
  const text = String($("#novelStageReviewText")?.value || "");
  if (!text.trim()) {
    toast("修正内容不能为空");
    return;
  }
  stageData.review = { editing: true, taskId: task.id, draft: text, rendered: true, saving: true };
  renderStagePanel();
  try {
    await applyStageResult({ text });
  } finally {
    if (stageData.review?.taskId === task.id) stageData.review.saving = false;
    renderStagePanel();
  }
}


// 只隐藏正文（结果 pre / 说明 / 已保存正文），标题与操作按钮始终在。
function applyStageCollapse() {
  const kinds = { task: "#novelStageTask", saved: "#novelStageSaved" };
  for (const [kind, panelSelector] of Object.entries(kinds)) {
    const collapsed = novel.collapsed.has(`${novel.stage}:${kind}`);
    const toggle = document.querySelector(`#novelStagePanel [data-novel-collapse="${kind}"]`);
    if (toggle) toggle.setAttribute("aria-expanded", String(!collapsed));
    const panel = $(panelSelector);
    if (panel) panel.classList.toggle("is-collapsed", collapsed);
    if (kind === "task") {
      const body = $("#novelStageResult");
      if (body) body.hidden = collapsed;
      const note = $("#novelStageTaskNote");
      if (note) note.hidden = collapsed;
    } else {
      const body = $("#novelStageSavedBody");
      if (body) body.hidden = collapsed;
    }
  }
}

/** 最近任务：紧凑行，最多 3 条；完整历史在「管理记录」的生成记录页签。 */
function renderStageTaskHistory(stage, activeTaskId) {
  const list = $("#novelTaskHistory");
  if (!list) return;
  const rows = novel.tasks
    .filter((row) => row.module === "novel"
      && row.novel?.book_id === novel.bookId
      && row.novel?.stage === stage)
    .sort((a, b) => Number(b.created_at || 0) - Number(a.created_at || 0));
  if (!rows.length) {
    list.replaceChildren();
    list.hidden = true;
    return;
  }
  list.hidden = false;
  const head = document.createElement("div");
  head.className = "novel-task-history-head";
  const label = document.createElement("span");
  label.textContent = "最近任务";
  const all = document.createElement("button");
  all.type = "button";
  all.className = "novel-link-button";
  all.dataset.novelManageTab = "task";
  all.textContent = "全部记录";
  all.title = "在「管理记录」里查看全部生成记录";
  head.append(label, all);
  const shown = rows.slice(0, novel.recentTaskLimit).map((task) => {
    const line = document.createElement("div");
    line.className = "novel-task-line";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "novel-task-row";
    button.dataset.novelTask = task.id;
    button.classList.toggle("active", task.id === activeTaskId);
    const title = document.createElement("b");
    title.textContent = `${task.title || stageLabel(stage)}`;
    const meta = document.createElement("small");
    const status = document.createElement("em");
    status.textContent = TASK_STATUS_LABELS[task.status] || "状态未知";
    const time = document.createElement("span");
    time.textContent = fmtTime(task.updated_at || task.created_at);
    meta.append(status, time);
    const open = document.createElement("span");
    open.className = "novel-task-open";
    open.textContent = "查看";
    button.append(title, meta, open);
    line.append(button);
    // 终态任务给行内删除（2026-11-04 用户反馈①）：不用再进「管理记录」翻批量删除。
    if (TERMINAL_TASK_STATUSES.has(String(task.status || ""))) {
      const del = document.createElement("button");
      del.type = "button";
      del.className = "novel-task-del";
      del.textContent = "删";
      del.dataset.novelTaskDel = task.id;
      del.title = "删除这条任务记录；已保存的结果不受影响";
      del.setAttribute("aria-label", `删除任务 ${task.title || stageLabel(stage)}`);
      line.append(del);
    }
    return line;
  });
  list.replaceChildren(head, ...shown);
}

function bodyHasText(stageData, task) {
  return Boolean(String(stageData.streamText || task.result || task.result_partial || "").trim());
}

// ============================================================
// 右栏：本次会做什么（随阶段、选章、选稿与保存状态变化）
// ============================================================

function renderPlan() {
  const host = $("#novelPlanBody");
  if (!host) return;
  const stageEl = $("#novelPreviewStage");
  if (stageEl) {
    stageEl.textContent = stageLabel(novel.stage);
  }
  const stateEl = $("#novelPlanState");
  if (stateEl) {
    stateEl.textContent = novel.staged ? "待保存作品" : (novel.bookId ? "已保存为作品" : "未打开作品");
  }
  // 页面头的状态文字：作品状态 + 当前阶段，给不看右栏的人一个当前坐标。
  const pageState = $("#novelPageState");
  if (pageState) {
    const book = novel.staged
      ? "待保存作品"
      : (novel.bookId ? `${bookTitleLabel(novel.book?.title || "已打开作品")}已保存` : "未打开作品");
    pageState.textContent = `${book} · ${stageLabel(novel.stage)}`;
    pageState.title = pageState.textContent;
  }
  const blocks = [];
  const push = (title, lines) => {
    const rows = (lines || []).filter((line) => String(line || "").trim());
    if (!rows.length) return;
    blocks.push({ title, lines: rows.map(String) });
  };

  push("这一步做什么", [STAGE_PLAN_COPY[novel.stage] || ""]);

  if (!novel.bookId) {
    push("还差什么", ["先导入一本 TXT 并保存为作品。"]);
  } else {
    const picked = [...novel.picked].sort((a, b) => a - b);
    const model = novel.stage === "split"
      ? { name: novel.aiModelName, key: novel.aiProviderKey }
      : { name: novel.stageModelName, key: novel.stageProviderKey };
    push("作品与模型", [
      `作品《${novel.book?.title || ""}》已保存。`,
      model.name ? `使用的模型：${model.name}` : "还没有选择模型。",
    ]);
    if (novel.stage === "split") {
      const chapter = novel.chapter;
      const row = chapter ? manuscriptRows().find((item) => item.id === (novel.aiTargetId || novel.editingManuscriptId)) : null;
      push("这一章怎么用", [
        chapter ? `当前第 ${chapter.i} 章，共 ${manuscriptRows().length} 份稿件。` : "还没有打开章节。",
        row ? `AI 润色基于「${manuscriptLabel(row)}」（${fmtChars(row.len)} 字）。` : "",
        "AI 润色固定只改这一份稿件，不会转成整本改编。",
      ]);
    } else if (novel.stage === "storyboard") {
      const source = selectedScriptSource();
      push("本次素材", source.version
        ? [`分镜生图不读章节勾选，使用已选剧本第 ${source.version} 版，共 ${source.scenes.length} 场。`]
        : ["还没有已保存剧本；先到「剧本」阶段生成并保存。"]);
      const data = stageState("storyboard");
      const task = storyboardDisplayTask(data);
      if (task) push("当前查看的任务来源", [storyboardTaskSourceText(task)]);
      const running = novel.tasks.find((row) => row.id === data.activeTaskId);
      if (running && running.id !== task?.id && !TERMINAL_TASK_STATUSES.has(String(running.status || ""))) {
        push("运行中的任务来源", [storyboardTaskSourceText(running)]);
      }
    } else if (picked.length) {
      push("本次素材（逐章）", picked.map((chapterNo) => {
        const chapter = novel.chapters.find((item) => item.i === chapterNo);
        const choiceId = novel.manuscriptChoice.get(chapterNo);
        const known = novel.chapterNo === chapterNo ? manuscriptRows().find((row) => row.id === choiceId) : null;
        const label = known ? manuscriptLabel(known) : (choiceId ? "已选稿件" : "原文");
        const length = known ? known.len : (chapter?.len || 0);
        return `第 ${chapterNo} 章《${chapter?.title || ""}》用「${label}」，${fmtChars(length)} 字`;
      }));
    } else {
      push("本次素材", ["还没有勾选章节。"]);
    }
    if (novel.stage === "script") {
      const sources = novel.previewSources;
      const elements = selectedContextVersion("elements");
      const outline = selectedContextVersion("outline");
      push("引用详情", [
        !sources && elements ? `人物设定：已选择「${versionLabel(elements)}」，待预检。`
          : (sources?.uses_characters ? `人物设定：${sources.elements_label || "已保存的版本"}` : "人物设定：未使用。"),
        !sources && outline ? `改编大纲：已选择「${versionLabel(outline)}」，待预检。`
          : (sources?.uses_outline ? `改编大纲：${sources.outline_label || "已保存的版本"}` : "改编大纲：未使用，直接根据章节改编。"),
        !sources ? "前文摘要与实际引用内容待预检确认。"
          : (sources.has_summaries ? "会引用已保存的前文摘要（只在本批之前的章节）。" : "没有可用的前文摘要。"),
      ]);
    } else if (novel.stage === "outline") {
      const sources = novel.previewSources;
      const selected = contextVersionRows("outline").find((row) => Number(row.version) === novel.continueOutlineVersion);
      const label = sources?.continue_outline_label || (selected ? versionLabel(selected) : "");
      const continues = sources ? sources.continues_outline : Boolean(selected);
      push("接续", [continues
        ? `接续「${label}」：那一版已经写到具体内容的幕原样保留，只补它标着「未覆盖」的幕。`
        : "不接续：按本批素材整段重写三幕。"]);
    }
  }

  // 预算与实际输入：数值全部来自服务端预检，不在前端重算。
  const budget = novel.budget;
  if (novel.stage === "storyboard") {
    // 分镜生图没有「每章上限」概念，说明按场次口径来写。
    const source = selectedScriptSource();
    const kgCount = Number(budget?.kg_entities || 0);
    const lines = [
      source.version ? `按所选剧本第 ${source.version} 版的 ${source.scenes.length} 场生成，每场一条出图提示词。` : "先保存剧本再生成分镜提示词。",
      novel.storyboardSource === "skill"
        ? `使用已选的 ${novel.storyboardSkillIds.length} 个 Skill，作品系统提示词共同生效。`
        : (novel.storyboardSystem
          ? `使用自定义写法（约 ${fmtChars(novel.storyboardSystem.length)} 字），作为本次输入发送。`
          : "使用内置分镜写法；要换模板，到提词库选中后点「发送到分镜生图」，或直接在分镜面板里编辑。"),
      budget ? `这次发送的场次正文与说明约 ${fmtChars(budget.chars)} 字。` : "",
      kgCount
        ? `已加入已保存要素里的 ${kgCount} 条设定参考，帮助人物与场景在这组图里保持一致。`
        : "还没有已保存要素；提示词只按场次内容来写。",
      budget?.context_known
        ? `估算输入约 ${budget.estimated_tokens} tokens，模型可用约 ${budget.available_tokens} tokens。`
        : (budget ? "模型上下文容量未知：无法确认能否容纳本次输入。" : ""),
    ].filter(Boolean);
    push("实际输入与限制", lines.length ? lines : ["勾选章节后这里会显示实际输入。"]);
  } else if (budget) {
    const lines = [
      `每章上限 ${budget.body_limit} 字，一次最多 ${budget.max_chapters} 章。`,
      `这次发送正文约 ${fmtChars(budget.used_chars)} 字（原文共 ${fmtChars(budget.total_source_chars)} 字）。`,
    ];
    if (budget.dropped_chars > 0) {
      lines.push(`有 ${fmtChars(budget.dropped_chars)} 字因每章上限被省略；生成前就已经知道，不会等排队后才说。`);
    }
    if (Number(budget.kg_entities) > 0) {
      lines.push(`已加入已保存要素里的 ${budget.kg_entities} 条设定参考，帮助人物与设定保持一致。`);
    }
    lines.push(budget.context_known
      ? `估算输入约 ${budget.estimated_tokens} tokens，模型可用约 ${budget.available_tokens} tokens。`
      : "模型上下文容量未知：无法确认能否容纳本次素材。");
    if (budget.fits === false) lines.push("按估算已经超出模型可用空间，提交会被拦下。");
    for (const suggestion of budget.suggestions || []) lines.push(suggestion);
    push("实际输入与限制", lines);
  } else if (novel.stage !== "split" && novel.bookId) {
    push("实际输入与限制", [
      `每章上限 ${novel.bodyChars} 字，一次最多 ${novel.maxChapters} 章。`,
      "勾选章节后这里会按真实稿件算出实际引用字数与估算 token。",
    ]);
  }
  for (const note of novel.stageWarnings || []) {
    push("提示", [note]);
  }

  push("保存后会怎样", [
    novel.stage === "split"
      ? "手动编辑与 AI 润色的结果都要点「保存」才会成为新的改编稿卡片。"
      : "仅生成、尚未保存到作品的内容，不会自动被后续步骤引用。",
    "保存状态只是状态信息，不是按钮。",
  ]);

  host.replaceChildren(...blocks.map((block) => {
    const section = document.createElement("div");
    section.className = "novel-plan-block";
    const title = document.createElement("strong");
    title.textContent = block.title;
    const list = document.createElement("ul");
    for (const line of block.lines) {
      const item = document.createElement("li");
      item.textContent = line;
      list.append(item);
    }
    section.append(title, list);
    return section;
  }));
}

function renderLocation() {
  const note = $("#novelLocationNote");
  const pathEl = $("#novelLocationPath");
  const copyBtn = $("#novelCopyPath");
  const openBtn = $("#novelOpenFolder");
  const location = novel.location;
  const available = Boolean(location?.novel_root);
  if (copyBtn) copyBtn.hidden = !available;
  if (openBtn) {
    // 手机网页不能打开这台电脑的文件夹：只有桌面版（pywebview 桥）才给按钮。
    const desktop = Boolean(window.pywebview?.api);
    openBtn.hidden = !available || !location?.can_open_folder || !desktop;
  }
  if (pathEl) {
    pathEl.hidden = !available;
    pathEl.textContent = available ? String(location.novel_root) : "";
  }
  if (note) {
    note.textContent = available
      ? `作品保存在这台电脑的数据目录下（studio/novel/<作品ID>）。导出由浏览器发起下载，通常进入浏览器默认下载目录；如果系统弹出保存位置选择，会按你选的位置保存。`
      : "打开作品后，这里显示这台电脑上的实际保存目录。";
  }
}

function refreshPreview() {
  renderPlan();
  renderLocation();
}

// ============================================================
// 剧本场次（阶段三）
// ============================================================

function renderSceneBlock(visible) {
  const block = $("#novelSceneBlock");
  if (!block) return;
  block.hidden = !visible;
  if (!visible) return;
  const source = selectedScriptSource();
  const versions = source.rows;
  const latestVersion = source.latestVersion;
  const selectedVersion = source.version;
  const historical = selectedVersion !== latestVersion;
  const versionRow = source.row;
  const rows = source.scenes;
  const versionSelect = $("#novelScriptVersion");
  if (versionSelect) {
    const options = versions;
    versionSelect.replaceChildren(...options.map((row) => new Option(versionLabel(row), String(row.version))));
    versionSelect.hidden = options.length < 2;
    if (options.length) versionSelect.value = String(selectedVersion || options.at(-1).version);
  }
  if (novel.sceneEditing && historical) novel.sceneEditing = 0;
  const list = $("#novelSceneList");
  const count = $("#novelSceneCount");
  if (count) count.textContent = versionRow ? versionLabel(versionRow) : (rows.length ? `共 ${rows.length} 场` : "");
  const note = $("#novelSceneNote");
  if (note) {
    if (!rows.length) {
      note.textContent = STAGE_COPY.script.empty;
    } else {
      note.textContent = historical
        ? `正在查看第 ${selectedVersion} 版（只读）；切回最新版本后可编辑。`
        : (novel.book?.script_parsed === false
          ? "上次生成的剧本没能识别出场次结构，已按整段保存；可以手动编辑成 INT./EXT. 场景行。"
          : "点一场可以编辑；↑↓ 调整顺序，改动会立刻保存。");
    }
  }
  if (!list) return;
  list.replaceChildren(...rows.map(sceneRow));
  list.querySelectorAll("[data-novel-scene-action], [data-novel-scene-open]").forEach((button) => { button.disabled = historical; });
  renderSceneEdit();
}

function sceneRow(row) {
  const no = Number(row.i) || 0;
  const item = document.createElement("div");
  item.className = "novel-scene-row";
  item.classList.toggle("active", no === novel.sceneEditing);
  item.dataset.novelScene = String(no);
  const head = document.createElement("button");
  head.type = "button";
  head.className = "novel-scene-open";
  head.dataset.novelSceneOpen = String(no);
  head.setAttribute("aria-expanded", String(no === novel.sceneEditing));
  const strong = document.createElement("strong");
  strong.textContent = String(row.scene || "（没有场景行）");
  const small = document.createElement("small");
  const chapter = Number(row.from_chapter) || 0;
  const bodyLen = String(row.content || "").length;
  small.textContent = `${chapter ? `第 ${chapter} 章` : "来源未记录"} · ${bodyLen} 字`;
  head.append(strong, small);
  const actions = document.createElement("span");
  actions.className = "novel-scene-actions";
  const mk = (label, action, title) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "control-button tiny";
    btn.dataset.novelSceneAction = action;
    btn.dataset.novelSceneNo = String(no);
    btn.title = title;
    btn.textContent = label;
    return btn;
  };
  actions.append(
    mk("↑", "up", "与上一场交换位置"),
    mk("↓", "down", "与下一场交换位置"),
    mk("删除", "delete", "删除这一场"),
  );
  item.append(head, actions);
  return item;
}

function renderSceneEdit() {
  const box = $("#novelSceneEdit");
  if (!box) return;
  const source = selectedScriptSource();
  const historical = source.version !== source.latestVersion;
  const rows = source.scenes;
  const row = rows.find((item) => Number(item.i) === novel.sceneEditing);
  box.hidden = historical || !row;
  if (!row) return;
  const headInput = $("#novelSceneHead");
  if (headInput && document.activeElement !== headInput) headInput.value = String(row.scene || "");
  const bodyInput = $("#novelSceneBody");
  if (bodyInput && document.activeElement !== bodyInput) bodyInput.value = String(row.content || "");
}

async function saveScene() {
  const latestVersion = Number(novel.book?.script_version || novel.book?.script_versions?.at(-1)?.version || 0);
  if (!novel.bookId || !novel.sceneEditing || Number(novel.selectedVersions.script || latestVersion) !== latestVersion) return;
  const scene = String($("#novelSceneHead")?.value || "").trim();
  const content = String($("#novelSceneBody")?.value ?? "");
  novel.sceneBusy = true;
  try {
    const payload = await api(
      `/api/novel/books/${encodeURIComponent(novel.bookId)}/script/${novel.sceneEditing}`,
      { method: "PATCH", body: { scene, content, revision: novel.book?.revision } }
    );
    const rows = Array.isArray(novel.book?.script) ? [...novel.book.script] : [];
    const index = rows.findIndex((item) => Number(item.i) === novel.sceneEditing);
    if (index >= 0) rows[index] = { ...rows[index], ...payload.scene };
    novel.book = { ...novel.book, script: rows, revision: payload.revision };
    setSaveState("已保存", `第 ${novel.sceneEditing} 场已保存。`);
    renderAll();
    toast("场次已保存");
  } catch (error) {
    fail("保存场次失败", error);
  } finally {
    novel.sceneBusy = false;
  }
}

async function deleteScene(sceneNo) {
  if (!novel.bookId) return;
  if (!window.confirm(`要删除第 ${sceneNo} 场吗？删除后不能撤销。`)) return;
  try {
    await api(
      `/api/novel/books/${encodeURIComponent(novel.bookId)}/script/${sceneNo}`,
      { method: "DELETE" }
    );
    if (novel.sceneEditing === sceneNo) novel.sceneEditing = 0;
    // 编号会重排，必须从服务端重新读一次，不能只在前端删一条。
    const payload = await api(`/api/novel/books/${encodeURIComponent(novel.bookId)}/script`);
    novel.book = { ...novel.book, script: payload.script, revision: payload.revision };
    renderAll();
    toast(`已删除第 ${sceneNo} 场`);
  } catch (error) {
    fail("删除场次失败", error);
  }
}

async function moveScene(sceneNo, direction) {
  if (!novel.bookId) return;
  const rows = Array.isArray(novel.book?.script) ? novel.book.script : [];
  const index = rows.findIndex((item) => Number(item.i) === sceneNo);
  const target = direction === "up" ? index - 1 : index + 1;
  if (index < 0 || target < 0 || target >= rows.length) return;
  const order = rows.map((item) => Number(item.i));
  [order[index], order[target]] = [order[target], order[index]];
  try {
    const payload = await api(
      `/api/novel/books/${encodeURIComponent(novel.bookId)}/script/reorder`,
      { method: "POST", body: { order } }
    );
    novel.book = { ...novel.book, script: payload.script, revision: payload.revision };
    novel.sceneEditing = target + 1;
    renderAll();
  } catch (error) {
    fail("调整场次顺序失败", error);
  }
}

// ============================================================
// 分镜生图（阶段四）：逐场解析与发送到造梦机
// ============================================================

/** 逐场行在勾选集里的键：场次号 + 序号，模型漏号/重号也不会互相顶掉。 */
function storyboardRowKey(row, index) {
  return `${Number(row?.scene_no) || 0}:${index}`;
}

/** 与后端 parse_storyboard 同口径的逐场拆分；识别不到结构就 parsed=false 整段显示。 */
function parseStoryboardClient(text) {
  const raw = String(text || "");
  if (!raw.trim()) return { rows: [], parsed: false };
  const rows = [];
  let current = null;
  let buffer = [];
  const flush = () => {
    if (!current) return;
    rows.push({ scene_no: current.scene_no, scene_head: current.scene_head, prompt: buffer.join("\n").trim() });
    current = null;
    buffer = [];
  };
  for (const line of raw.split(/\r?\n/)) {
    const match = line.match(/^[ \t　]*【\s*第\s*(\d+)\s*场\s*】\s*(.*)$/);
    if (match) {
      flush();
      current = { scene_no: Number(match[1]), scene_head: match[2].trim() };
      continue;
    }
    if (current) buffer.push(line);
  }
  flush();
  if (!rows.some((row) => row.scene_no)) return { rows: [], parsed: false };
  return { rows, parsed: true };
}

/** 分镜块跟结果盒展示同一条任务：历史任务也能解析、勾选和发送。 */
function storyboardDisplayTask(stageData) {
  return novel.tasks.find((row) => row.id === stageData.viewTaskId)
    || novel.tasks.find((row) => row.id === stageData.activeTaskId) || null;
}

/** 任务完成后把结果解析成逐场行（每个任务只解析一次，轮询重画不重算）。 */
function syncStoryboardRows(stageData, task) {
  if (!task || String(task.status || "") !== "done") return;
  if (!resultArtifactReady(task)) return;
  if (stageData.rowsForTaskId === task.id) return;
  // 查看历史任务时 streamText 可能还是当前任务在流的正文；终态任务优先读它自己的结果。
  const live = stageData.activeTaskId === task.id ? String(stageData.streamText || "") : "";
  const text = hasResultArtifact(task) ? resultArtifactText(task) : String(task.result || task.result_partial || live || "");
  if (!text.trim()) return;
  const { rows, parsed } = parseStoryboardClient(text);
  stageData.rows = rows;
  stageData.parsed = parsed;
  stageData.checked = new Set(rows.map((row, index) => storyboardRowKey(row, index)));
  stageData.rowsForTaskId = task.id;
}

function storyboardRow(row, index, stageData) {
  const key = storyboardRowKey(row, index);
  const wrap = document.createElement("label");
  wrap.className = "novel-storyboard-row";
  const box = document.createElement("input");
  box.type = "checkbox";
  box.dataset.novelStoryboardRow = key;
  box.checked = stageData.checked.has(key);
  box.setAttribute("aria-label", `发送第 ${row.scene_no} 场提示词`);
  const copy = document.createElement("span");
  copy.className = "novel-storyboard-copy";
  const head = document.createElement("strong");
  head.textContent = row.scene_head || `第 ${row.scene_no} 场`;
  const body = document.createElement("small");
  body.textContent = row.prompt;
  copy.append(head, body);
  wrap.append(box, copy);
  return wrap;
}

function renderStoryboard(stageData, task) {
  const note = $("#novelStoryboardNote");
  const list = $("#novelStoryboardList");
  const send = $("#novelStoryboardSend");
  const all = $("#novelStoryboardAll");
  if (!note || !list || !send || !all) return;
  const source = selectedScriptSource();
  const scenes = source.scenes;
  const status = String(task?.status || "");
  const setNoteOnly = (text) => {
    note.textContent = text;
    list.replaceChildren();
    send.hidden = true;
    all.hidden = true;
  };
  // 已完成任务优先：提示词就在任务结果里，作品场次列表缺失也不能挡住发送。
  if (task && status === "done" && resultArtifactReady(task)) {
    syncStoryboardRows(stageData, task);
    if (!stageData.parsed) {
      setNoteOnly("没能识别出「【第 N 场】」的场次结构，上面是模型原文，没有强行拆分。可以点「重试」再生成一次。");
      return;
    }
    const rows = stageData.rows;
    list.replaceChildren(...rows.map((row, index) => storyboardRow(row, index, stageData)));
    const checkedCount = stageData.checked.size;
    send.hidden = false;
    send.textContent = checkedCount ? `发送到造梦机（${checkedCount} 条）` : "发送到造梦机";
    send.disabled = !checkedCount;
    all.hidden = rows.length < 2;
    all.textContent = checkedCount === rows.length ? "清空勾选" : "全选";
    note.textContent = `共 ${rows.length} 场提示词。勾选后发送到造梦机，在批量生成页点「从拆书匠导入」逐条出图；提示词不写回作品。`;
    return;
  }
  if (!scenes.length) {
    setNoteOnly(source.version ? `所选剧本第 ${source.version} 版没有场次，请切换版本。`
      : "这个作品还没有已保存剧本。先到「剧本」阶段生成并保存场次，再回来生成分镜。");
    return;
  }
  setNoteOnly(!task
    ? `剧本第 ${source.version} 版，共 ${scenes.length} 场。点「生成分镜提示词」，模型会把每一场转成一条出图提示词。`
    : "生成完成后，这里会按场列出提示词。");
}

/** 把勾选的分镜提示词批量带到造梦机（跨页交接，不做剪贴板中转）。 */
function sendStoryboardToComfyui() {
  const stageData = stageState();
  // 历史任务也能发：结果盒显示的是哪条任务，就发哪条任务的提示词。
  const task = storyboardDisplayTask(stageData);
  syncStoryboardRows(stageData, task);
  if (!stageData.parsed || !stageData.rows.length) {
    toast("还没有可发送的分镜提示词");
    return;
  }
  const items = stageData.rows
    .map((row, index) => ({ row, key: storyboardRowKey(row, index) }))
    .filter((item) => stageData.checked.has(item.key))
    .map((item) => ({ no: item.row.scene_no, head: item.row.scene_head || "", prompt: item.row.prompt }));
  if (!items.length) {
    toast("先勾选要发送的场次");
    return;
  }
  document.dispatchEvent(new CustomEvent("naiba:batch-items-handoff", { detail: { source: "novel", items } }));
}

function toggleStoryboardAll() {
  const stageData = stageState();
  if (stageData.checked.size >= stageData.rows.length) stageData.checked.clear();
  else {
    stageData.rows.forEach((row, index) => stageData.checked.add(storyboardRowKey(row, index)));
  }
  const task = storyboardDisplayTask(stageData);
  renderStoryboard(stageData, task);
}

// ============================================================
// 模型选择（与提词库同口径）
// ============================================================

function providerRows() {
  const profiles = Array.isArray(state.bootstrap?.model_profiles)
    ? state.bootstrap.model_profiles
    : (Array.isArray(state.bootstrap?.providers) ? state.bootstrap.providers : []);
  return profiles
    .map((row) => ({
      key: String(row?.model_key || `online:${row?.id || ""}`),
      label: String(row?.name || row?.model_key || row?.id || ""),
    }))
    .filter((row) => row.key && row.label);
}

function fillProviderSelect(select, previousKey) {
  if (!select) return "";
  const rows = providerRows();
  const deleted = previousKey && !rows.some((row) => row.key === previousKey);
  if (deleted) select.dataset.providerDeleted = "true";
  select.replaceChildren(...rows.map((row) => new Option(row.label, row.key)));
  if (!rows.length || select.dataset.providerDeleted === "true") {
    select.prepend(new Option(deleted || select.dataset.providerDeleted === "true"
      ? "供应商已删除，请重新选择" : "请先在设置中添加模型", ""));
    select.value = "";
    return "";
  }
  const preferred = [previousKey, $("#modelSelect")?.value || "", state.bootstrap?.default_model_key || ""]
    .find((key) => key && rows.some((row) => row.key === key));
  select.value = preferred || rows[0].key;
  return select.value;
}

// 每个选择槽独立换代；刷新不排队，也不让旧请求覆盖新选择。
const modelSelectionGenerations = new Map();
const clearedModelSelections = new Set();
const pendingModelNames = new Map();
function stageModelSelects() {
  return [...document.querySelectorAll('[data-novel-control="novelStageModel"]')];
}

async function fillModelSelect(selects, providerKey, providerField, modelField) {
  const generation = (modelSelectionGenerations.get(modelField) || 0) + 1;
  modelSelectionGenerations.set(modelField, generation);
  const previous = novel[modelField] || pendingModelNames.get(modelField) || "";
  pendingModelNames.set(modelField, previous);
  novel[modelField] = "";
  const show = (label) => {
    for (const select of selects) {
      select.replaceChildren(new Option(label, ""));
      select.disabled = true;
    }
  };
  if (!providerKey) {
    pendingModelNames.delete(modelField);
    show(providerRows().length ? "请先选择供应商" : "请先在设置中添加模型");
    return false;
  }
  show("正在读取模型目录…");
  let models = [], failed = false;
  try {
    models = await loadModelCatalog(providerKey);
  } catch (_error) {
    failed = true;
  }
  if (modelSelectionGenerations.get(modelField) !== generation || novel[providerField] !== providerKey) return false;
  if (!providerRows().some((row) => row.key === providerKey)) return false;
  const names = [...new Set((Array.isArray(models) ? models : []).map((entry) =>
    String(typeof entry === "object" ? entry?.id ?? entry?.model ?? entry?.name ?? "" : entry ?? "").trim()).filter(Boolean))];
  if (failed && !names.length) {
    const configured = String((state.bootstrap?.model_profiles || state.bootstrap?.providers || [])
      .find((row) => row.model_key === providerKey)?.model || "").trim();
    if (configured) names.push(configured);
  }
  if (previous && !names.includes(previous)) clearedModelSelections.add(modelField);
  const choice = names.includes(previous) ? previous : clearedModelSelections.has(modelField) ? "" : names[0] || "";
  for (const select of selects) {
    select.replaceChildren(...names.map((name) => new Option(name, name)));
    if (!choice) select.prepend(new Option(names.length ? "原模型已不可用，请重新选择"
      : failed ? "模型目录读取失败，请到设置里检查" : "供应商暂无可用模型", ""));
    select.value = choice;
    select.disabled = !names.length;
  }
  novel[modelField] = choice;
  pendingModelNames.delete(modelField);
  return true;
}

function fillStageModels(providerKeys = null) {
  const previousStage = novel.stageProviderKey, previousAi = novel.aiProviderKey;
  const stageProviders = [...document.querySelectorAll('[data-novel-control="novelStageProvider"]')];
  for (const select of stageProviders) fillProviderSelect(select, novel.stageProviderKey);
  novel.stageProviderKey = stageProviders[0]?.value || "";
  novel.aiProviderKey = fillProviderSelect($("#novelAiProvider"), novel.aiProviderKey || novel.stageProviderKey);
  const changed = (key, previous) => !Array.isArray(providerKeys) || key !== previous || providerKeys.includes(key);
  return Promise.all([
    changed(novel.stageProviderKey, previousStage)
      ? fillModelSelect(stageModelSelects(), novel.stageProviderKey, "stageProviderKey", "stageModelName") : null,
    changed(novel.aiProviderKey, previousAi)
      ? fillModelSelect([$("#novelAiModel")].filter(Boolean), novel.aiProviderKey, "aiProviderKey", "aiModelName") : null,
  ]).catch((error) => fail("刷新拆书匠模型失败", error));
}

function readStageModel() {
  return {
    model_key: novel.stageProviderKey || String($("#novelStageProvider")?.value || ""),
    model_name: novel.stageModelName || String($("#novelStageModel")?.value || ""),
  };
}

function readAiModel() {
  return {
    model_key: novel.aiProviderKey || String($("#novelAiProvider")?.value || ""),
    model_name: novel.aiModelName || String($("#novelAiModel")?.value || ""),
  };
}

// ============================================================
// 任务轮询
// ============================================================

function stopTaskPolling() {
  if (novel.taskPollTimer) {
    clearTimeout(novel.taskPollTimer);
    novel.taskPollTimer = null;
  }
}

const stageTaskDetailRequests = new Map();

async function loadStageTaskDetail(taskId) {
  const token = novel.taskToken;
  const bookId = novel.bookId;
  const key = `${token}:${taskId}`;
  if (stageTaskDetailRequests.has(key)) return stageTaskDetailRequests.get(key);
  const request = (async () => {
    try {
      const { task } = await api(`/api/studio/tasks/${encodeURIComponent(taskId)}`);
      if (token !== novel.taskToken || bookId !== novel.bookId) return;
      const index = novel.tasks.findIndex((row) => row.id === taskId);
      if (index < 0) return;
      const detailSource = task?.input?.novel || task?.novel;
      const current = novel.tasks[index];
      const currentSource = current.input?.novel || current.novel;
      if (task?.id !== taskId || detailSource?.book_id !== bookId
          || (currentSource?.stage && detailSource.stage !== currentSource.stage)) {
        throw new Error("任务来源与当前作品不一致");
      }
      // 来源补读只补冻结输入，迟到详情不能覆盖轮询已经读到的终态与结果。
      if (hasResultArtifact(task) && Number(task.updated_at || 0) < Number(current.updated_at || 0)) return;
      novel.tasks[index] = { ...current, ...(task.input ? { input: task.input } : {}),
        novel: { ...current.novel, ...task.novel, ...detailSource },
        ...(task.result_failure !== undefined ? { result_failure: task.result_failure } : {}),
        ...(task.auto_retries_used !== undefined ? { auto_retries_used: task.auto_retries_used } : {}),
        ...(hasResultArtifact(task) ? { result: task.result, result_partial: task.result_partial,
          result_artifact: task.result_artifact, _novelArtifactLoaded: true } : {}),
        _novelDetailLoaded: true, _novelDetailError: false };
    } catch (_error) {
      if (token !== novel.taskToken || bookId !== novel.bookId) return;
      const row = novel.tasks.find((item) => item.id === taskId);
      if (row) row._novelDetailError = true;
    } finally {
      stageTaskDetailRequests.delete(key);
    }
    if (token !== novel.taskToken || bookId !== novel.bookId) return;
    if (novel.stage === "split") renderAiEditor();
    else renderStagePanel();
    refreshPreview();
  })();
  stageTaskDetailRequests.set(key, request);
  return request;
}

async function refreshStageTasks() {
  const token = novel.taskToken;
  const bookId = novel.bookId;
  try {
    const { tasks } = await api(STAGE_TASKS_URL);
    if (token !== novel.taskToken || bookId !== novel.bookId) return;
    // 摘要列表没有冻结输入；刷新列表时保留已读到的详情。
    const previous = new Map(novel.tasks.map((task) => [task.id, task]));
    novel.tasks = (Array.isArray(tasks) ? tasks : []).map((task) => {
      const before = previous.get(task.id);
      const merged = { ...before, ...task };
      if (hasResultArtifact(task)) {
        const same = before?._novelArtifactLoaded && before.updated_at === task.updated_at
          && before.result_artifact?.sha256 === task.result_artifact?.sha256
          && before.result_artifact?.status === task.result_artifact?.status;
        merged.result = same ? before.result : "";
        merged.result_partial = same ? before.result_partial : "";
        merged._novelArtifactLoaded = Boolean(same);
        merged._novelDetailError = false;
      }
      return merged;
    });
  } catch (error) {
    if (token !== novel.taskToken || bookId !== novel.bookId) return;
    // 读不到任务列表不该挡住生成面板的其它操作，只如实提示。
    fail("读取拆书匠任务失败", error);
    return;
  }
  reattachLiveTasks();
  renderStagePanel();
  refreshPreview();
  scheduleTaskPolling();
}

// 打开作品/刷新页面会把阶段槽指针清空（openBook 重置口径）；若就此不管，
// 仍在排队/运行的任务会「隐身」：进度盒不出现、轮询停摆、生成按钮复活，
// 用户以为没在跑而重复提交（2026-11-04 用户反馈②的根因之一）。
// 这里把每个阶段最新的 queued/running 任务挂回空槽；已在跑的指针不动。
function reattachLiveTasks() {
  if (!novel.bookId) return;
  for (const [stage, data] of Object.entries(novel.stageStates)) {
    if (data.activeTaskId) continue;
    const live = novel.tasks
      .filter((row) => row.module === "novel" && row.novel?.book_id === novel.bookId
        && row.novel?.stage === stage
        && ["queued", "running"].includes(String(row.status || "")))
      .sort((a, b) => Number(b.created_at || 0) - Number(a.created_at || 0))[0];
    if (live) {
      data.activeTaskId = live.id;
      data.streamText = String(live.result_partial || "");
      data.taskCursor = 0;
      data.submittedAt = Number(live.created_at || 0) || Date.now();
      data.busy = false;
      novel.collapsed.delete(`${stage}:task`);
    }
  }
}

function scheduleTaskPolling() {
  stopTaskPolling();
  const slot = activeTaskSlot();
  const task = novel.tasks.find((row) => row.id === slot.activeTaskId);
  if (!task || TERMINAL_TASK_STATUSES.has(String(task.status || ""))) return;
  novel.taskPollTimer = setTimeout(() => void pollActiveTask(), 1200);
}

async function pollActiveTask() {
  const slot = activeTaskSlot();
  if (novel.taskPollBusy || !slot.activeTaskId) return;
  novel.taskPollBusy = true;
  const token = novel.taskToken;
  try {
    const { task } = await api(`/api/studio/tasks/${encodeURIComponent(slot.activeTaskId)}`);
    if (token !== novel.taskToken) return;
    const index = novel.tasks.findIndex((row) => row.id === task.id);
    if (index >= 0) novel.tasks[index] = { ...novel.tasks[index], ...task, _novelDetailLoaded: true, _novelDetailError: false };
    else novel.tasks.unshift({ ...task, _novelDetailLoaded: true });
    // 增量事件只取正文片段，不重复拉全量结果。
    try {
      const events = await api(
        `/api/studio/tasks/${encodeURIComponent(slot.activeTaskId)}/events?after=${slot.taskCursor}`
      );
      if (token !== novel.taskToken) return;
      for (const row of events.events || []) {
        if (row.type === "delta" && row.content) {
          const chunk = String(row.content);
          slot.streamText += chunk;
          if (!slot.firstDeltaAt) slot.firstDeltaAt = Date.now();
          if (Array.isArray(slot.recentDeltas)) {
            slot.recentDeltas.push({ at: Date.now(), chars: chunk.length });
            slot.recentDeltas = slot.recentDeltas.filter((sample) => Date.now() - sample.at <= 10000);
          }
        }
        // 分块续写（4A）的进度事件：「正在生成第 i/N 块」。
        if (row.type === "status" && row.message) slot.progressNote = String(row.message);
        if (typeof row.seq === "number") slot.taskCursor = Math.max(slot.taskCursor, row.seq);
      }
    } catch (_error) {
      // 事件流读不到时退回用任务记录里的 result_partial，不影响终态判断。
    }
    if (token !== novel.taskToken) return;
    if (novel.stage === "split") renderAiEditor();
    else renderStagePanel();
    refreshPreview();
  } catch (error) {
    if (token === novel.taskToken) fail("读取任务状态失败", error);
  } finally {
    novel.taskPollBusy = false;
    scheduleTaskPolling();
  }
}

// ============================================================
// 生成动作
// ============================================================

/** 提交前预检：把右栏说明刷新成真实输入（不建任务、不计费）。 */
async function refreshPreviewBudget() {
  const token = ++novel.budgetToken;
  const stage = novel.stage;
  const bookId = novel.bookId;
  // 输入一变就撤下旧预检；没有选章或新请求尚未返回都不能沿用旧提示。
  novel.budget = null;
  novel.previewSources = null;
  novel.stageWarnings = [];
  refreshPreview();
  if (!novel.bookId || stage === "split") {
    return;
  }
  // 分镜生图吃剧本场次，不要求勾选章节。
  const picked = [...novel.picked].sort((a, b) => a - b);
  if (stage !== "storyboard" && !picked.length) {
    return;
  }
  if (stage === "storyboard" && !selectedScriptSource().scenes.length) return;
  const model = readStageModel();
  try {
    const payload = await api("/api/novel/stage/preview", {
      method: "POST",
      body: {
        book_id: novel.bookId,
        stage,
        ...(stage === "storyboard"
          ? { scene_ids: [], ...storyboardRequest() }
          : {
              chapter_ids: picked,
              manuscripts: manuscriptsPayload(),
              body_chars: novel.bodyChars,
              max_chapters: novel.maxChapters,
              output_mode: outputModeForStage(stage),
              elements_version: novel.selectedVersions.elements || undefined,
              outline_version: novel.selectedVersions.outline || undefined,
              ...(stage === "outline" && novel.continueOutlineVersion
                ? { continue_outline_version: novel.continueOutlineVersion } : {}),
            }),
        extra_note: String($("#novelStageNote")?.value || ""),
        model_key: model.model_key,
      },
    });
    if (token !== novel.budgetToken || bookId !== novel.bookId || stage !== novel.stage) return;
    novel.budget = payload.budget || null;
    novel.previewSources = payload.sources || null;
    novel.stageWarnings = Array.isArray(payload.warnings) ? payload.warnings : [];
  } catch (error) {
    if (token !== novel.budgetToken || bookId !== novel.bookId || stage !== novel.stage) return;
    novel.budget = null;
    novel.previewSources = null;
    novel.stageWarnings = [String(error?.message || error)];
  }
  refreshPreview();
}

/** 逐章稿件选择：只提交有明确选择的章，未选的章由服务端用基础稿件。 */
function manuscriptsPayload() {
  const out = {};
  for (const [chapterNo, manuscriptId] of novel.manuscriptChoice.entries()) {
    if (manuscriptId) out[String(chapterNo)] = manuscriptId;
  }
  return out;
}

async function generateStage({ confirmLarge = false } = {}) {
  if (!novel.bookId) return;
  const stage = novel.stage;
  const stageData = stageState(stage);
  if (stageData.busy || novel.storyboardSaving) return;
  const isStoryboard = stage === "storyboard";
  if (isStoryboard && !selectedScriptSource().scenes.length) {
    toast("先选择有场次的剧本版本");
    return;
  }
  if (isStoryboard && novel.storyboardSource === "skill" && !novel.storyboardSkillIds.length) {
    toast("至少选择一个 Skill");
    return;
  }
  const bookId = novel.bookId;
  const bookToken = novel.bookToken;
  const budgetToken = novel.budgetToken;
  // 分镜生图的素材是已保存剧本场次，不勾选章节。
  const picked = [...novel.picked].sort((a, b) => a - b);
  if (!isStoryboard) {
    if (!picked.length) {
      toast("先勾选至少一章作为素材");
      return;
    }
    if (picked.length > novel.maxChapters) {
      toast(`一次最多带 ${novel.maxChapters} 章，请分批生成或调高上限`);
      return;
    }
  }
  const model = readStageModel();
  if (!model.model_name) {
    toast("先在设置里检查模型，再回来选择");
    return;
  }
  const requestBody = {
    book_id: bookId, stage,
    ...(isStoryboard ? { scene_ids: [], ...storyboardRequest() } : {
      chapter_ids: picked, manuscripts: manuscriptsPayload(), body_chars: novel.bodyChars,
      max_chapters: novel.maxChapters,
      output_mode: outputModeForStage(stage),
      elements_version: novel.selectedVersions.elements || undefined,
      outline_version: novel.selectedVersions.outline || undefined,
      ...(stage === "outline" && novel.continueOutlineVersion
        ? { continue_outline_version: novel.continueOutlineVersion } : {}),
    }),
    extra_note: String($("#novelStageNote")?.value || ""),
    model_key: model.model_key, model_name: model.model_name,
    reasoning_effort: workEffort("novel", model.model_key, model.model_name),
    confirm_large: confirmLarge ? 1 : undefined,
  };
  stageData.busy = true;
  stageData.warnings = [];
  renderStagePanel();
  try {
    if (isStoryboard && !await saveStoryboardConfig()) return;
    if (bookId !== novel.bookId || bookToken !== novel.bookToken) return;
    const payload = await api("/api/novel/stage", {
      method: "POST",
      body: requestBody,
    });
    if (bookId !== novel.bookId || bookToken !== novel.bookToken) return;
    stageData.activeTaskId = payload.task?.id || "";
    stageData.viewTaskId = "";
    stageData.streamText = "";
    stageData.taskCursor = 0;
    stageData.validation = null;
    stageData.review = null;
    stageData.validationSeq = (stageData.validationSeq || 0) + 1;
    stageData.warnings = Array.isArray(payload.warnings) ? payload.warnings : [];
    stageData.submittedAt = Date.now();
    stageData.firstDeltaAt = 0;
    stageData.recentDeltas = [];
    stageData.progressNote = "";
    stageData.rows = [];
    stageData.parsed = false;
    stageData.checked = new Set();
    stageData.rowsForTaskId = "";
    // 新任务提交后展开结果区：上一轮用户收起来过，也不该挡住这次的新结果。
    novel.collapsed.delete(`${stage}:task`);
    if (stage === novel.stage && budgetToken === novel.budgetToken) {
      novel.budget = payload.budget || novel.budget;
      if (payload.sources) novel.previewSources = payload.sources;
    }
    if (novel.book && Number.isInteger(Number(payload.book_revision))) {
      novel.book.revision = Number(payload.book_revision);
    }
    if (payload.task) novel.tasks.unshift(payload.task);
    renderStagePanel();
    refreshPreview();
    scheduleTaskPolling();
  } catch (error) {
    // 容量未知且输入很大：服务端要求确认，问过用户再提交。
    if (bookId !== novel.bookId || bookToken !== novel.bookToken) return;
    const message = String(error?.message || error || "");
    if (String(error?.code || "") === "needs_confirm" || message.includes("请确认后再提交")) {
      if (window.confirm(`${message}\n\n确认继续提交吗？`)) {
        stageData.busy = false;
        await generateStage({ confirmLarge: true });
        return;
      }
    }
    fail("提交生成失败", error);
  } finally {
    if (bookId === novel.bookId && bookToken === novel.bookToken) {
      stageData.busy = false;
      renderStagePanel();
    }
  }
}

async function cancelStageTask() {
  const slot = activeTaskSlot();
  if (!slot.activeTaskId) return;
  try {
    await api(`/api/studio/tasks/${encodeURIComponent(slot.activeTaskId)}/cancel`, {
      method: "POST", body: {},
    });
    toast("已取消");
    await refreshStageTasks();
  } catch (error) {
    fail("取消失败", error);
  }
}

async function retryStageTask() {
  const slot = activeTaskSlot();
  if (!slot.activeTaskId) return;
  try {
    // 重发的是当时素材快照：改了章节再重试不会带新素材（与工作台其它任务同口径）。
    const { task } = await api(`/api/studio/tasks/${encodeURIComponent(slot.activeTaskId)}/retry`, {
      method: "POST", body: {},
    });
    slot.activeTaskId = task?.id || "";
    slot.viewTaskId = "";
    slot.streamText = "";
    slot.taskCursor = 0;
    slot.progressNote = "";
    slot.validation = null;
    slot.review = null;
    slot.validationSeq = (slot.validationSeq || 0) + 1;
    if (slot.rows) {
      slot.rows = [];
      slot.parsed = false;
      slot.checked = new Set();
      slot.rowsForTaskId = "";
    }
    novel.collapsed.delete(`${novel.stage}:task`);
    await refreshStageTasks();
    toast("已重新排队");
  } catch (error) {
    fail("重试失败", error);
  }
}

async function applyStageResult(override = null) {
  const stage = novel.stage;
  if (stage === "storyboard") {
    toast("分镜提示词不写回作品；勾选后发送到造梦机出图");
    return;
  }
  const stageData = stageState(stage);
  const bookId = novel.bookId;
  const bookToken = novel.bookToken;
  if (!bookId || stageData.applyingTaskId) return;
  const task = novel.tasks.find((row) => row.id === stageData.viewTaskId)
    || novel.tasks.find((row) => row.id === stageData.activeTaskId);
  // 清单将来源提升到顶层；提交/详情仍把它放在冻结的 input 内。
  const taskSource = task?.novel || task?.input?.novel;
  if (!task || task.status !== "done" || !resultArtifactReady(task) || taskSource?.book_id !== bookId || taskSource?.stage !== stage) return;
  const taskId = task.id;
  if (stageTaskSaved(stage, taskId)) {
    toast("这个任务的结果已保存到作品");
    return;
  }
  const text = typeof override?.text === "string" ? override.text : stageTaskText(stageData, task);
  if (!text.trim()) {
    toast("这个任务没有结果可写回");
    return;
  }
  const jsonMode = JSON_OUTPUT_STAGES.has(stage) && taskOutputMode(task) === "json";
  // 校验未通过时不直接保存：先让用户修正 JSON 或重新生成（原始 TXT 不动）。
  if (jsonMode && !override?.text && stageData.validation?.taskId === taskId
      && stageData.validation.valid === false) {
    startCorrection(stageData, task);
    toast("结构化字段校验未通过：请修正 JSON 后采用，或重新生成");
    return;
  }
  const label = stageLabel(stage);
  const destination = stage === "script" ? "场次列表" : "作品资料";
  if (!override?.text && !window.confirm(jsonMode
    ? `先按结构化 schema 校验，通过后把这次的${label}保存为${destination}的新版本。已有版本会保留。`
    : `把这次的${label}保存为${destination}的新版本吗？已有版本会保留。`)) return;
  stageData.applyingTaskId = taskId;
  renderStagePanel();
  try {
    const payload = await api(`/api/novel/books/${encodeURIComponent(bookId)}/apply`, {
      method: "POST",
      body: {
        stage,
        task_id: taskId,
        text,
        revision: novel.book?.revision,
      },
    });
    if (bookId !== novel.bookId || bookToken !== novel.bookToken) return;
    novel.book = payload.book;
    if (stageData.activeTaskId === taskId) {
      stageData.activeTaskId = "";
      stageData.streamText = "";
      stageData.taskCursor = 0;
    }
    if (stageData.viewTaskId === taskId) stageData.viewTaskId = "";
    stageData.validation = null;
    stageData.review = null;
    // 新保存的结果立即成为本阶段展示及后续阶段默认引用的版本。
    novel.selectedVersions[stage] = 0;
    novel.sceneEditing = 0;
    // 刚保存的新版本要让用户看见：如果之前收起了「已保存版本」，这里重新展开。
    novel.collapsed.delete(`${stage}:saved`);
    setSaveState("已保存", `${label}已写回作品。`);
    renderAll();
    void refreshPreviewBudget();
    toast(`${label}已保存到作品${payload.corrected ? "（已采用修正内容）" : ""}`);
  } catch (error) {
    if (bookId !== novel.bookId || bookToken !== novel.bookToken) return;
    const response = error?.payload && typeof error.payload === "object" ? error.payload : {};
    const issues = Array.isArray(response.issues) ? response.issues : [];
    if (issues.length) {
      // 保存失败保留编辑草稿；服务端问题逐条展示，不吞成一句「失败」。
      stageData.validation = { taskId, valid: false, issues, raw_chars: text.length };
      stageData.review = {
        editing: jsonMode, taskId, draft: text, rendered: false,
      };
      renderStagePanel();
    }
    // 409 = 任务/阶段不符或作品已被改过；如实提示，不覆盖。
    fail(`写回${label}失败`, error);
  } finally {
    if (bookId === novel.bookId && bookToken === novel.bookToken) {
      stageData.applyingTaskId = "";
      renderStagePanel();
    }
  }
}

// ---- 单章 AI 改编 ----

async function openAiEditor(manuscriptId) {
  if (!await preserveNovelBody()) return;
  novel.aiTargetId = String(manuscriptId || "");
  novel.editingManuscriptId = "";
  renderEditor();
}

async function submitAiAdapt() {
  if (!novel.bookId || !novel.chapter || !novel.aiTargetId) return;
  const slot = novel.adaptTask;
  const task = novel.tasks.find((row) => row.id === slot.activeTaskId);
  const ready = String(task?.status || "") === "done"
    && resultArtifactReady(task)
    && (hasResultArtifact(task) ? resultArtifactText(task) : String(slot.streamText || task?.result || "")).trim();
  const model = readAiModel();
  if (ready) {
    await saveAiResult();
    return;
  }
  const request = String($("#novelAiRequest")?.value || "").trim();
  if (!model.model_name) {
    toast("先在设置里检查模型，再回来选择");
    return;
  }
  slot.busy = true;
  slot.warnings = [];
  renderAiEditor();
  try {
    const payload = await api("/api/novel/stage", {
      method: "POST",
      body: {
        book_id: novel.bookId,
        stage: "adapt",
        chapter_ids: [novel.chapter.i],
        manuscripts: manuscriptsPayload(),
        body_chars: novel.bodyChars,
        max_chapters: novel.maxChapters,
        extra_note: request,
        model_key: model.model_key,
        model_name: model.model_name,
        reasoning_effort: workEffort("novel", model.model_key, model.model_name),
      },
    });
    slot.activeTaskId = payload.task?.id || "";
    slot.streamText = "";
    slot.taskCursor = 0;
    slot.warnings = Array.isArray(payload.warnings) ? payload.warnings : [];
    const kgCount = Number(payload.sources?.kg_entities || 0);
    if (kgCount > 0) {
      slot.warnings.push(`已加入已保存要素里的 ${kgCount} 条设定参考，帮助人物与设定保持一致。`);
    }
    slot.submittedAt = Date.now();
    slot.progressNote = "";
    if (novel.book && Number.isInteger(Number(payload.book_revision))) {
      novel.book.revision = Number(payload.book_revision);
    }
    if (payload.task) novel.tasks.unshift(payload.task);
    renderAiEditor();
    scheduleTaskPolling();
    toast("已提交改编任务，结果会显示在下方");
  } catch (error) {
    fail("提交改编失败", error);
  } finally {
    slot.busy = false;
    renderAiEditor();
  }
}

async function saveAiResult() {
  const slot = novel.adaptTask;
  if (!slot.activeTaskId || !novel.bookId || !novel.chapter) return;
  const task = novel.tasks.find((row) => row.id === slot.activeTaskId);
  const bookId = novel.bookId;
  const bookToken = novel.bookToken;
  const chapterNo = novel.chapterNo;
  if (!task || task.status !== "done" || !resultArtifactReady(task)) return;
  const text = hasResultArtifact(task) ? resultArtifactText(task) : String(slot.streamText || task?.result || task?.result_partial || "");
  if (!text.trim()) {
    toast("这个任务没有结果可保存");
    return;
  }
  try {
    const payload = await api(
      `/api/novel/books/${encodeURIComponent(novel.bookId)}/chapters/${novel.chapter.i}/manuscripts`,
      {
        method: "POST",
        body: {
          kind: "ai",
          content: text,
          source_manuscript_id: novel.aiTargetId,
          task_id: slot.activeTaskId,
          user_request: String($("#novelAiRequest")?.value || ""),
          revision: novel.chapter.revision,
        },
      }
    );
    if (novel.bookId !== bookId || novel.bookToken !== bookToken || novel.chapterNo !== chapterNo
        || slot.activeTaskId !== task.id) return;
    const manuscript = payload.manuscript;
    novel.manuscriptBodies.set(manuscript.id, String(manuscript.content || ""));
    slot.activeTaskId = "";
    slot.streamText = "";
    novel.aiTargetId = "";
    setSaveState("已保存", `${manuscript.label} 已保存到作品。`);
    await openChapter(novel.chapterNo);
    toast(payload.duplicate ? "这份内容已经保存过，没有重复建卡" : `${manuscript.label} 已保存`);
  } catch (error) {
    fail("保存改编稿失败", error);
  }
}

// ============================================================
// 管理记录
// ============================================================

function manageTabRows() {
  const records = novel.manage.records;
  if (!records) return [];
  if (novel.manage.tab === "manuscript") return records.manuscripts || [];
  if (novel.manage.tab === "elements") return records.elements || [];
  if (novel.manage.tab === "outline") return records.outlines || [];
  if (novel.manage.tab === "script") return records.scripts || [];
  // 生成记录：创作场这一本作品的任务。
  return novel.tasks
    .filter((row) => row.module === "novel" && row.novel?.book_id === novel.bookId)
    .sort((a, b) => Number(b.created_at || 0) - Number(a.created_at || 0));
}

function manageRowLabel(row) {
  if (row.type === "task") return String(row.title || "生成任务");
  if (row.kind === "manual" || row.kind === "ai" || row.kind === "original" || row.kind === "legacy") {
    return manuscriptLabel(row);
  }
  if (row.kind === "elements") return `要素 第 ${row.version} 版`;
  if (row.kind === "outline") return `大纲 第 ${row.version} 版`;
  if (row.kind === "script") return `剧本 第 ${row.version} 版`;
  return "记录";
}

// 生成记录的任务来源阶段（row.novel.stage）；老任务没有 novel 字段时回空串。
function taskStageLabel(row) {
  const stage = String(row.novel?.stage || "");
  if (stage === "adapt") return "单章改编";
  if (stage === "split") return "拆章";
  return String(STAGE_COPY[stage]?.title || "");
}

function manageRowMeta(row) {
  if (row.type === "task") {
    const bits = [TASK_STATUS_LABELS[row.status] || "状态未知", fmtTime(row.updated_at || row.created_at)];
    // 素材章节让同阶段任务也能互相区分（如「第 3、4 章」）。
    const chapters = Array.isArray(row.novel?.chapter_ids) ? row.novel.chapter_ids : [];
    if (chapters.length) bits.push(`第 ${chapters.join("、")} 章`);
    const stage = taskStageLabel(row);
    if (stage) bits.push(stage);
    const saved = (novel.manage.records?.elements || []).some((item) => item.task_id === row.id)
      || (novel.manage.records?.outlines || []).some((item) => item.task_id === row.id)
      || (novel.manage.records?.scripts || []).some((item) => item.task_id === row.id)
      || (novel.manage.records?.manuscripts || []).some((item) => item.task_id === row.id);
    bits.push(saved ? "已保存为作品内容" : "未保存到作品");
    return bits.join(" · ");
  }
  const bits = [];
  if (row.chapter_no) bits.push(`第 ${row.chapter_no} 章`);
  if (row.kind) bits.push(MANUSCRIPT_KIND_LABELS[row.kind] || row.kind);
  if (row.len) bits.push(`${fmtChars(row.len)} 字`);
  if (row.scene_count !== undefined) bits.push(`${row.scene_count} 场`);
  if (row.updated_at) bits.push(fmtTime(row.updated_at));
  else if (row.created_at) bits.push(fmtTime(row.created_at));
  if (row.manuscripts?.length) {
    bits.push(`来源：第 ${row.manuscripts.map((item) => item.chapter_no).join("、")} 章选定稿件`);
  } else if (row.chapter_ids?.length) {
    bits.push(`来源：第 ${row.chapter_ids.join("、")} 章`);
  }
  return bits.filter(Boolean).join(" · ");
}

function manageRowKey(row) {
  if (row.type === "task") return `task:${row.id}`;
  if (row.chapter_no) return `manuscript:${row.chapter_no}:${row.id}`;
  return `${row.kind}:${row.id}`;
}

// 生成记录的内容预览：结果开头一小段，让「这条任务是出了什么」一眼可辨。
// 长结果只截开头（完整内容在对应阶段的「查看」里）；没结果的任务不显示这行。
function taskPreviewText(row) {
  const text = String(row.result || row.result_partial || "").trim();
  if (!text) return "";
  const line = text.split("\n").find((part) => part.trim()) || "";
  return line.length > 80 ? `${line.slice(0, 80)}…` : line;
}

// 章节只剩最后一份稿件的记录：批量删除不让选——删掉它会把整章连根移除，
// 「全选 + 删除」一下就能把整本书删空；移除章节只能走章节上的显式删除（后端同样整批拒绝）。
function chapterRemovingManuscriptIds() {
  const rows = novel.manage.records?.manuscripts || [];
  const counts = new Map();
  for (const row of rows) {
    if (!row.chapter_no) continue;
    counts.set(row.chapter_no, (counts.get(row.chapter_no) || 0) + 1);
  }
  return new Set(rows
    .filter((row) => row.chapter_no && counts.get(row.chapter_no) === 1)
    .map((row) => row.id));
}

function manageRowSelectable(row) {
  if (row.type === "task") {
    return !["queued", "running"].includes(String(row.status || ""));
  }
  if (row.chapter_no && chapterRemovingManuscriptIds().has(row.id)) return false;
  return Boolean(row.id);
}

function filteredManageRows() {
  const keyword = novel.manage.filter.trim().toLowerCase();
  const rows = manageTabRows().map((row) => (novel.manage.tab === "task"
    ? { ...row, type: "task" }
    : { ...row, type: row.type || novel.manage.tab }));
  if (!keyword) return rows;
  return rows.filter((row) => {
    const haystack = [
      manageRowLabel(row), manageRowMeta(row), row.chapter_title, row.title,
    ].map((value) => String(value || "").toLowerCase()).join(" ");
    return haystack.includes(keyword);
  });
}

function renderManage() {
  const list = $("#novelManageList");
  if (!list) return;
  const scope = $("#novelManageScope");
  if (scope) {
    scope.textContent = novel.bookId ? bookTitleLabel(novel.book?.title || "作品") : "先打开作品";
  }
  const note = $("#novelManageNote");
  if (note) {
    note.textContent = novel.bookId
      ? "只管理当前作品。点一行可以就地查看内容；勾选框用于批量删除。删除改编稿不会删除原文；删除生成记录不会删除已保存的内容。全选只作用于当前筛选范围。章节只剩最后一份稿件时不进批量删除；要移除章节请在章节上单独删除。"
      : "还没有打开作品。先关闭这里，在左上角打开或保存一个作品。";
  }
  document.querySelectorAll("#novelManageTabs [data-novel-manage-tab]").forEach((btn) => {
    const active = btn.dataset.novelManageTab === novel.manage.tab;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  const rows = filteredManageRows();
  if (!novel.bookId) {
    list.replaceChildren(Object.assign(document.createElement("p"), {
      className: "novel-empty", textContent: "还没有打开作品。",
    }));
  } else if (novel.manage.loading) {
    list.replaceChildren(Object.assign(document.createElement("p"), {
      className: "novel-empty", textContent: "正在读取记录…",
    }));
  } else if (!rows.length) {
    list.replaceChildren(Object.assign(document.createElement("p"), {
      className: "novel-empty", textContent: "这个分类下还没有记录。",
    }));
  } else {
    list.replaceChildren(...rows.map((row) => {
      const wrap = document.createElement("div");
      wrap.className = "novel-manage-row";
      const key = manageRowKey(row);
      const selectable = manageRowSelectable(row);
      const box = document.createElement("input");
      box.type = "checkbox";
      box.dataset.novelManageRow = key;
      box.checked = selectable && novel.manage.selected.has(key);
      box.disabled = !selectable || novel.manage.deleting;
      box.setAttribute("aria-label", `选择 ${manageRowLabel(row)}`);
      // 勾选框只管批量删除；点这一行本身就地查看内容。
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "novel-manage-open";
      copy.dataset.novelManageOpen = key;
      copy.title = "查看这条记录的内容";
      const strong = document.createElement("strong");
      strong.textContent = manageRowLabel(row);
      const small = document.createElement("small");
      small.textContent = manageRowMeta(row);
      copy.append(strong, small);
      const deletionError = novel.manage.deleteFailures.get(key);
      if (deletionError) {
        const failure = document.createElement("small");
        failure.className = "novel-delete-failure";
        failure.textContent = `删除失败：${deletionError}`;
        copy.append(failure);
      }
      // 生成记录带结果开头一行做预览；作品内容版本行 small 里已经有来源，不重复。
      if (row.type === "task") {
        const preview = taskPreviewText(row);
        if (preview) {
          const snippet = document.createElement("small");
          snippet.className = "novel-manage-preview";
          snippet.textContent = preview;
          copy.append(snippet);
        }
      }
      if (!selectable) {
        const tag = document.createElement("em");
        tag.className = "novel-manage-locked";
        // 「执行中」只属于还在排队/运行的任务；记录行不可选只可能是缺 ID，
        // 不能再笼统写成「执行中」（大纲/要素只剩一版时会被误读成删不掉）。
        const running = row.type === "task";
        tag.textContent = running ? "执行中" : (row.chapter_no ? "章节仅此一份" : "缺少记录 ID");
        tag.title = running
          ? "任务还在排队或运行，结束后才能删除"
          : (row.chapter_no
            ? "这一章只剩最后一份稿件，批量删除不能移除章节；要移除章节请在章节上单独删除"
            : "这条记录缺少 ID，无法删除；请刷新记录后再试");
        copy.append(tag);
      }
      wrap.append(box, copy);
      return wrap;
    }));
  }
  const selection = $("#novelManageSelection");
  const count = novel.manage.selected.size;
  if (selection) {
    const total = rows.filter((row) => manageRowSelectable(row)).length;
    selection.textContent = count
      ? `已选 ${count} 条（当前筛选范围内共 ${total} 条可删除）`
      : `当前筛选范围内 ${total} 条可删除。`;
  }
  const del = $("#novelManageDelete");
  if (del) del.disabled = count === 0 || !novel.bookId || novel.manage.deleting;
}

// ---- 管理记录：点一行就地看内容 ----
// 记录清单按设计不带正文（`list_records` 只给索引），所以按类型各走各的读法：
// 稿件读单稿正文、要素/大纲/剧本读作品里对应版本、生成记录读任务结果。
function manageVersionText(row) {
  const versions = row.kind === "elements" ? novel.book?.elements_versions
    : row.kind === "outline" ? novel.book?.outline_versions
      : row.kind === "script" ? novel.book?.script_versions
        : null;
  const rows = Array.isArray(versions) ? versions : [];
  const hit = rows.find((item) => String(item.id || "") === String(row.id || ""))
    || rows.find((item) => Number(item.version) === Number(row.version));
  if (!hit) return "";
  if (row.kind === "elements") return String(hit.raw || "");
  if (row.kind === "outline") return String(hit.text || "");
  const scenes = Array.isArray(hit.script) ? hit.script : [];
  return scenes
    .map((scene, index) => `${index + 1}. ${String(scene.scene || "（没有场景行）")}\n${String(scene.content || "")}`)
    .join("\n\n");
}

let novelRecordPreviewGeneration = 0;
async function openManageRecord(row) {
  const box = $("#novelManagePreview");
  const body = $("#novelManagePreviewBody");
  if (!box || !body || !row) return;
  const generation = ++novelRecordPreviewGeneration;
  const bookId = novel.bookId;
  const bookToken = novel.bookToken;
  const current = () => novelRecordPreviewGeneration === generation
    && novel.bookId === bookId && novel.bookToken === bookToken;
  const head = $("#novelManagePreviewHead");
  const meta = $("#novelManagePreviewMeta");
  if (head) head.textContent = manageRowLabel(row);
  if (meta) meta.textContent = manageRowMeta(row);
  box.hidden = false;
  body.textContent = "正在读取…";
  let text = "";
  if (row.type === "task") {
    let task = row;
    try {
      if (hasResultArtifact(row)) task = (await api(`/api/studio/tasks/${encodeURIComponent(row.id)}`)).task;
    } catch (error) {
      if (current()) body.textContent = `读取 TXT 结果失败：${error.message}`;
      return;
    }
    if (!current()) return;
    text = resultArtifactText(task);
    renderResultArtifact(body, task, { scope: `${bookId}:manage:${row.id}`,
      isCurrent: () => current() && !box.hidden });
    if (!text) {
      const status = String(row.status || "");
      text = status === "queued" || status === "running"
        ? "任务还在执行，完成后这里会显示结果。"
        : "这条任务没有留下结果正文。";
    }
  } else if (row.chapter_no) {
    renderResultArtifact(body, null);
    text = await ensureManuscriptBody(row);
  } else {
    renderResultArtifact(body, null);
    text = manageVersionText(row);
  }
  if (current()) body.textContent = String(text || "").trim() || "这条记录没有可显示的内容。";
}

async function loadManageRecords(rethrow = false) {
  if (!novel.bookId) {
    novel.manage.records = null;
    renderManage();
    return;
  }
  const token = ++novel.manage.token;
  novel.manage.loading = true;
  renderManage();
  try {
    const payload = await api(`/api/novel/books/${encodeURIComponent(novel.bookId)}/records`);
    if (token !== novel.manage.token) return;
    novel.manage.records = payload;
  } catch (error) {
    if (token !== novel.manage.token) return;
    novel.manage.records = null;
    const errorEl = $("#novelManageError");
    if (errorEl) errorEl.textContent = String(error?.message || error);
    if (rethrow) throw error;
  } finally {
    if (token === novel.manage.token) {
      novel.manage.loading = false;
      renderManage();
    }
  }
}

function openManage(tab = "") {
  if (tab) novel.manage.tab = tab;
  novel.manage.selected.clear();
  novel.manage.deleteFailures.clear();
  const dialog = $("#novelManageDialog");
  if (!dialog) return;
  novel.manage.open = true;
  const errorEl = $("#novelManageError");
  if (errorEl) errorEl.textContent = "";
  const preview = $("#novelManagePreview");
  if (preview) preview.hidden = true;
  renderManage();
  // 记录清单与任务列表各拉各的：任一方失败都不该把另一方拖成空面板。
  void loadManageRecords();
  void refreshStageTasks().then(() => renderManage());
  if (typeof dialog.showModal === "function") dialog.showModal();
  else dialog.setAttribute("open", "");
}

function closeManage() {
  const dialog = $("#novelManageDialog");
  novel.manage.open = false;
  if (!dialog) return;
  if (typeof dialog.close === "function") dialog.close();
  else dialog.removeAttribute("open");
}

async function deleteManageSelection() {
  const keys = [...novel.manage.selected];
  if (!keys.length || !novel.bookId || novel.manage.deleting) return;
  const bookId = novel.bookId;
  const items = [];
  const taskIds = [];
  for (const key of keys) {
    const [type, ...rest] = key.split(":");
    if (type === "task") {
      taskIds.push(rest.join(":"));
    } else if (type === "manuscript") {
      const [chapterNo, manuscriptId] = rest;
      items.push({ type: "manuscript", chapter_no: Number(chapterNo), id: manuscriptId });
    } else {
      items.push({ type, id: rest.join(":") });
    }
  }
  const parts = [];
  if (items.length) parts.push(`${items.length} 条作品内容`);
  if (taskIds.length) parts.push(`${taskIds.length} 条生成记录`);
  const confirmText = [
    `要删除${parts.join("和")}吗？这个操作不能撤销。`,
    items.length ? "删除改编稿不会删除原文或已保存的要素、大纲、剧本。" : "",
    taskIds.length ? "删除生成记录只清任务记录，不删除从它保存的内容。" : "",
    items.length && items.some((row) => row.type === "manuscript")
      ? "批量删除不会移除章节；要移除章节请在章节上单独删除。" : "",
  ].filter(Boolean).join("\n");
  if (!window.confirm(confirmText)) return;
  const errorEl = $("#novelManageError");
  if (errorEl) errorEl.textContent = "";
  novel.manage.deleting = true;
  novel.manage.deleteFailures = new Map();
  renderManage();
  const succeeded = new Set();
  const failed = new Map();
  const warnings = [];
  const recordKey = (item) => item.type === "manuscript"
    ? `manuscript:${item.chapter_no}:${item.id}` : `${item.type}:${item.id}`;
  const acceptResult = (payload, requested, keyOf) => {
    const successes = Array.isArray(payload?.succeeded) ? payload.succeeded
      : (Array.isArray(payload?.removed) ? payload.removed
        : (Array.isArray(payload?.deleted) ? payload.deleted : []));
    const wanted = new Set(requested);
    for (const item of successes) {
      const key = keyOf(item);
      if (wanted.has(key)) {
        succeeded.add(key);
        if (item?.warning) warnings.push(String(item.warning));
      }
    }
    const failures = Array.isArray(payload?.failed) ? payload.failed : [];
    for (const item of failures) {
      const key = keyOf(item);
      if (wanted.has(key)) failed.set(key, String(item.error || item.reason || "删除失败"));
    }
    for (const key of requested) {
      if (!succeeded.has(key) && !failed.has(key)) failed.set(key, "未收到删除成功明细，请刷新核对后重试");
    }
  };
  try {
    if (items.length) {
      const requested = items.map(recordKey);
      try {
        const payload = await api("/api/novel/records/delete", {
          method: "POST",
          body: { book_id: bookId, items, revision: novel.book?.revision },
        });
        acceptResult(payload, requested, recordKey);
        if (novel.bookId === bookId && payload.book) {
          novel.book = payload.book;
          reconcileSelectedVersions();
        }
      } catch (error) {
        for (const key of requested) failed.set(key, String(error?.message || error));
      }
    }
    if (taskIds.length) {
      const requested = taskIds.map((id) => `task:${id}`);
      try {
        const payload = await api("/api/novel/tasks/delete", {
          method: "POST", body: { book_id: bookId, task_ids: taskIds },
        });
        // 旧接口只返回完整删除数量；只有数量与本次范围完全一致才可确认成功。
        if (!Array.isArray(payload?.succeeded) && !Array.isArray(payload?.removed)
            && Number(payload?.removed) === taskIds.length && payload?.ok !== false
            && !(payload?.failed || []).length) {
          requested.forEach((key) => succeeded.add(key));
        } else {
          acceptResult(payload, requested, (item) => `task:${typeof item === "string" ? item : item.id}`);
        }
      } catch (error) {
        for (const key of requested) failed.set(key, String(error?.message || error));
      }
    }
    if (novel.bookId !== bookId) return;
    for (const key of succeeded) novel.manage.selected.delete(key);
    novel.manage.deleteFailures = failed;
    await loadManageRecords(true);
    if (novel.bookId !== bookId) return;
    await refreshStageTasks();
    if (novel.bookId !== bookId) return;
    // 记录删了，当前章与选择器都要跟着更新，不能留着指向已删稿件的选择。
    for (const [chapterNo, manuscriptId] of [...novel.manuscriptChoice.entries()]) {
      if (manuscriptId && !(novel.manage.records?.manuscripts || []).some((row) => row.id === manuscriptId)) {
        novel.manuscriptChoice.delete(chapterNo);
        toast(`第 ${chapterNo} 章选用的稿件已被删除，已改回原文；请确认后再生成`);
      }
    }
    novel.expanded.clear();
    novel.expandedTouched.clear();
    novel.manuscriptBodies.clear();
    if (novel.chapterNo) await openChapter(novel.chapterNo);
    else renderAll();
    if (novel.bookId !== bookId) return;
    if (novel.stage === "storyboard") void refreshPreviewBudget();
    if (failed.size) {
      const summary = `删除${succeeded.size ? "部分成功" : "失败"} ${succeeded.size} / ${keys.length}，${failed.size} 条失败；失败项保留勾选，可核对原因后重试。`;
      if (errorEl) errorEl.textContent = [summary, ...warnings].join("\n");
      toast(summary);
    } else {
      if (errorEl && warnings.length) errorEl.textContent = `记录已删除，清理提醒：\n${warnings.join("\n")}`;
      toast(`已删除 ${succeeded.size} 条选中记录`);
    }
  } catch (error) {
    if (novel.bookId !== bookId) return;
    const message = `已确认删除 ${succeeded.size} / ${keys.length}，刷新记录失败：${String(error?.message || error)}。请刷新核对。`;
    if (errorEl) errorEl.textContent = message;
    toast(message);
  } finally {
    novel.manage.deleting = false;
    if (novel.bookId === bookId) renderManage();
  }
}

// ============================================================
// 数据操作
// ============================================================

function setStage(stage) {
  const next = ["split", "elements", "outline", "script", "storyboard"].includes(stage) ? stage : "split";
  novel.stage = next;
  writingDesk?.record(next, novel.chapterNo, { split: "拆章", elements: "要素", outline: "大纲", script: "剧本", storyboard: "分镜" }[next]);
  stageState(next).warnings = [];
  novel.stageWarnings = [];
  novel.budget = null;
  novel.previewSources = null;
  document.querySelectorAll("#novelStages [data-novel-stage]").forEach((btn) => {
    const active = btn.dataset.novelStage === next;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  if (next !== "split") {
    // 进阶段页：接上这个作品当前阶段的任务，避免「切回来什么也看不到」。
    void refreshStageTasks().then(() => refreshPreviewBudget());
    void fillStageModels();
  } else {
    stopTaskPolling();
  }
  renderAll();
}

function renderAll() {
  reconcileSelectedVersions();
  renderBookSummary();
  renderChapters();
  renderImportBlock();
  renderEditor();
  refreshPreview();
  const exportBtn = $("#novelExportBtn");
  if (exportBtn) exportBtn.disabled = !novel.bookId || novel.busy;
  const importBtn = $("#novelImportBtn");
  if (importBtn) importBtn.disabled = novel.busy;
  const manageBtn = $("#novelManageBtn");
  if (manageBtn) manageBtn.disabled = false;
}

async function loadBooks() {
  try {
    const payload = await api("/api/novel/books");
    return payload?.books || [];
  } catch (error) {
    fail("读取作品列表失败", error);
    return [];
  }
}

async function loadLocation() {
  try {
    novel.location = await api("/api/novel/location");
  } catch (_error) {
    novel.location = null;
  }
  renderLocation();
}

/** 只重读章节目录（标题、稿数），不动当前打开章节与稿件缓存。 */
async function refreshChapterIndex() {
  if (!novel.bookId) return;
  try {
    const payload = await api(`/api/novel/books/${encodeURIComponent(novel.bookId)}`);
    novel.chapters = payload.chapters || [];
    novel.broken = payload.broken || [];
    if (payload.book) novel.book = payload.book;
  } catch (error) {
    fail("刷新章节目录失败", error);
    return;
  }
  renderChapters();
  renderBookSummary();
}

async function openBook(bookId) {
  if (!await preserveNovelBody()) return false;
  const token = ++novel.bookToken;
  const editToken = novel.editToken;
  novel.chapterToken += 1;
  novel.taskToken += 1;
  novel.budgetToken += 1;
  novel.budget = null;
  novel.previewSources = null;
  novel.stageWarnings = [];
  stopTaskPolling();
  try {
    const payload = await api(`/api/novel/books/${encodeURIComponent(bookId)}`);
    if (token !== novel.bookToken || novel.editToken !== editToken) return;
    novel.bookId = bookId;
    novel.selectedVersions = { elements: 0, outline: 0, script: 0 };
    novel.scriptSelectionNotice = "";
    novel.sceneEditing = 0;
    novel.continueOutlineVersion = 0;
    try { localStorage.setItem(LAST_BOOK_KEY, bookId); } catch (_error) { /* storage may be unavailable */ }
    novel.book = payload.book;
    restoreStoryboardConfig(payload.book);
    novel.chapters = payload.chapters || [];
    novel.broken = payload.broken || [];
    novel.staged = null;
    novel.picked.clear();
    novel.chapter = null;
    novel.chapterNo = 0;
    novel.manuscriptBodies.clear();
    novel.expanded.clear();
    novel.expandedTouched.clear();
    novel.manuscriptChoice.clear();
    novel.chapterRosters.clear();
    novel.chapterRostersInflight.clear();
    novel.editingManuscriptId = "";
    novelBodyContext = null;
    novel.aiTargetId = "";
    for (const data of Object.values(novel.stageStates)) {
      data.activeTaskId = "";
      data.viewTaskId = "";
      data.applyingTaskId = "";
      data.streamText = "";
      data.taskCursor = 0;
      data.warnings = [];
      data.busy = false;
      data.submittedAt = 0;
      data.firstDeltaAt = 0;
      data.recentDeltas = [];
      data.progressNote = "";
      if (data.rows) {
        data.rows = [];
        data.parsed = false;
        data.checked = new Set();
        data.rowsForTaskId = "";
      }
    }
    novel.adaptTask = {
      activeTaskId: "", taskCursor: 0, streamText: "", warnings: [],
      busy: false, submittedAt: 0, progressNote: "",
    };
    const recovery = novel.book?.origin_recovery || {};
    const legacy = Array.isArray(recovery.legacy) ? recovery.legacy : [];
    setSaveState("已读取", `作品${bookTitleLabel(novel.book.title)}共 ${novel.chapters.length} 章。` +
      (novel.broken.length ? `有 ${novel.broken.length} 章读取失败（数据异常），需要重新导入或删除。` : "") +
      (legacy.length ? `其中 ${legacy.length} 章的原文在升级前没有单独保存，已标为「升级前保存的正文」。` : ""));
    renderAll();
    void novelBodyPanel.refresh(novelBodyDrafts, bookId);
    const position = readPosition("novel", bookId);
    await writingDesk.opened(novel.book);
    if (token !== novel.bookToken || novel.book.writing_kind) return;
    if (position.stage && position.stage !== novel.stage) setStage(position.stage);
    if (position.no && !novel.chapters.some(r => r.i === position.no)) {
      setPane("chapters");
      toast("找不到上次的章节，请从目录选择");
    } else if (novel.chapters.length) await openChapter(position.no || novel.chapters[0].i);
    if (novel.stage !== "split") void refreshStageTasks().then(() => refreshPreviewBudget());
  } catch (error) {
    if (token !== novel.bookToken) return;
    fail("打开作品失败", error);
    setSaveState("读取失败", String(error?.message || error));
  }
}

async function openChapter(chapterNo, { bodyDraft = null } = {}) {
  if (!novel.bookId) return;
  if (!await preserveNovelBody()) return false;
  const token = ++novel.chapterToken;
  const editToken = novel.editToken;
  const bookId = novel.bookId;
  try {
    const payload = await api(
      `/api/novel/books/${encodeURIComponent(novel.bookId)}/chapters/${chapterNo}`
    );
    let recovered = bodyDraft;
    try {
      if (!recovered) recovered = (await novelBodyDrafts.list("novel", bookId, chapterNo))[0] || null;
    } catch (_error) { novelBodyPanel.status("error"); }
    if (token !== novel.chapterToken || novel.bookId !== bookId || novel.editToken !== editToken) return;
    novel.chapterNo = chapterNo;
    novel.chapter = payload;
    // 基础稿件的正文随单章接口回来，直接写进缓存。
    if (payload.content_manuscript_id) {
      novel.manuscriptBodies.set(payload.content_manuscript_id, String(payload.content || ""));
    }
    // 打开过的章顺手记下稿件清单：切到要素阶段时逐章下拉能直接列出该章的改编稿。
    novel.chapterRosters.set(chapterNo, Array.isArray(payload.manuscripts) ? payload.manuscripts : []);
    // 首次打开一章：默认展开基础稿件（原文），让正文一眼可见。
    // 用户手动收过一次之后就不再自动撑开，避免「关不回去」。
    const baseId = String(payload.base_manuscript_id || payload.content_manuscript_id || "");
    if (baseId && !novel.expandedTouched.has(chapterNo)) {
      novel.expanded.add(baseId);
    }
    novel.editingManuscriptId = "";
    novel.editDraft = "";
    novelBodyContext = null;
    novel.aiTargetId = "";
    setSaveState("已读取", `已打开第 ${chapterNo} 章（${payload.len} 字，${(payload.manuscripts || []).length} 份稿件）。`);
    renderAll();
    if (recovered) {
      const source = manuscriptRows().find((row) => row.id === recovered.sourceId)
        || manuscriptRows().find((row) => row.id === baseId);
      if (source) await beginEdit(source.id, { bodyDraft: recovered });
      else if (await chooseBodyDraft(recovered, { canContinue: false, reason: "来源稿件已不可读取，仍可复制或保留草稿。" }) === "discard") await novelBodyDrafts.remove(recovered);
    }
    const position = readPosition("novel", bookId);
    if (position.no === chapterNo && position.bodyTop) $("#novelChapterBody").scrollTop = position.bodyTop;
    writingDesk?.record(novel.stage, chapterNo, `第 ${chapterNo} 章 · ${payload.title}`);
    void novelBodyPanel.refresh(novelBodyDrafts, bookId);
    if (novel.pane === "chapters") setPane("editor");
    if (novel.stage !== "split") void refreshPreviewBudget();
  } catch (error) {
    if (token !== novel.chapterToken) return;
    fail("读取章节失败", error);
  }
}

async function importFile(file) {
  if (!file) return;
  if (!await preserveNovelBody()) return;
  if (file.size > MAX_FILE_BYTES) {
    toast(`文件太大（${(file.size / 1024 / 1024).toFixed(1)} MB），上限 60 MB`);
    return;
  }
  setBusy(true);
  setSaveState("正在导入", `正在拆分《${file.name}》，请稍候。`);
  try {
    const form = new FormData();
    form.append("file", file);
    // 文件名单独给一份：multipart 头里的 filename 在服务端要按 latin-1 还原，
    // 这里显式传 UTF-8 字段更稳（中文书名不会变成问号）。
    form.append("filename", file.name);
    const payload = await api("/api/novel/import", { method: "POST", body: form });
    novel.staged = payload;
    writingDesk.legacy();
    novel.picked = new Set((payload.chapters || []).map((row) => row.i));
    novel.bookId = "";
    novel.book = null;
    novel.chapters = [];
    novel.broken = [];
    novel.chapter = null;
    novel.chapterNo = 0;
    novel.manuscriptChoice.clear();
    novel.chapterRosters.clear();
    novel.chapterRostersInflight.clear();
    setSaveState("待保存", `拆出 ${payload.total} 章。勾选要保留的章节，再点「保存为作品」。`);
    renderAll();
  } catch (error) {
    fail("导入失败", error);
    setSaveState("导入失败", String(error?.message || error));
  } finally {
    setBusy(false);
    renderAll();
  }
}

async function saveBook() {
  if (!novel.staged) return;
  const picked = [...novel.picked].sort((a, b) => a - b);
  if (!picked.length) {
    toast("至少选择一章");
    return;
  }
  setBusy(true);
  setSaveState("正在保存", `正在保存 ${picked.length} 章…`);
  try {
    const payload = await api("/api/novel/books", {
      method: "POST",
      body: { import_id: novel.staged.import_id, picked, title: novel.staged.name.replace(/\.[^.]+$/, "") },
    });
    novel.staged = null;
    novel.picked.clear();
    await openBook(payload.book.id);
    toast(`已保存作品${bookTitleLabel(payload.book.title)}，共 ${payload.book.chapter_count} 章`);
  } catch (error) {
    fail("保存作品失败", error);
    setSaveState("保存失败", String(error?.message || error));
  } finally {
    setBusy(false);
    renderAll();
  }
}

/** 保存编辑结果：新增一份改编稿，原文与来源稿件逐字保留。 */
async function saveManuscriptEdit() {
  if (!novel.bookId || !novel.chapter || !novel.editingManuscriptId) return;
  const content = String($("#novelChapterBody")?.value ?? novel.editDraft ?? "");
  if (!content.trim()) {
    toast("正文不能为空");
    return;
  }
  const titleInput = $("#novelChapterTitle");
  const title = String(titleInput?.value || "").trim();
  const snapshot = { bookId: novel.bookId, chapterNo: novel.chapterNo,
    bookToken: novel.bookToken, chapterToken: novel.chapterToken,
    sourceId: novel.editingManuscriptId, editToken: novel.editToken, content };
  const savedBodyDraft = captureNovelBody();
  setBusy(true);
  setSaveState("正在保存", `正在保存第 ${novel.chapter.i} 章的改编稿…`);
  try {
    const payload = await api(
      `/api/novel/books/${encodeURIComponent(snapshot.bookId)}/chapters/${snapshot.chapterNo}`,
      {
        method: "PATCH",
        body: {
          title,
          content,
          revision: novel.chapter.revision,
          base_manuscript_id: snapshot.sourceId,
        },
      }
    );
    if (novel.bookId !== snapshot.bookId || novel.bookToken !== snapshot.bookToken
      || novel.chapterToken !== snapshot.chapterToken || novel.chapterNo !== snapshot.chapterNo) {
      void novelBodyDrafts.remove(savedBodyDraft).catch(() => novelBodyPanel.status("error"));
      return;
    }
    const chapter = payload.chapter;
    const chapterNo = snapshot.chapterNo;
    // 索引里的标题/字数要跟着更新，否则左侧列表还是旧值。
    const row = novel.chapters.find((item) => item.i === chapterNo);
    if (row) {
      row.title = chapter.title;
      row.len = chapter.len;
      row.manuscript_count = (chapter.manuscripts || []).length;
      row.adapted_count = (chapter.manuscripts || []).filter((item) => item.kind === "manual" || item.kind === "ai").length;
    }
    if (novel.book) novel.book.revision = (novel.book.revision || 0) + 1;
    const created = chapter.created_manuscript;
    const savedNote = created
      ? `${created.label} 已保存到作品（${created.len} 字）。原文与其它稿件都没有改动。`
      : "内容没有改动，没有新增稿件卡片。";
    if (novel.editToken !== snapshot.editToken || novel.editDraft !== snapshot.content) {
      novel.chapter = chapter;
      captureNovelBody();
      setSaveState("有未保存修改", "提交的正文已保存；保存期间的新输入仍在编辑区和本地草稿中。");
      void novelBodyPanel.refresh(novelBodyDrafts, novel.bookId);
      return;
    }
    novel.editingManuscriptId = "";
    novel.editDraft = "";
    novelBodyContext = null;
    renderEditor();
    await novelBodyDrafts.remove(savedBodyDraft);
    // 重新读一次章节（稿件清单与正文以服务端为准），再把「已保存」写回去：
    // openChapter 会把状态改成「已读取」，不能让它盖掉保存结果。
    await openChapter(chapterNo);
    // 左栏的章节索引单独来自作品详情：标题改了要重读一次，否则列表还显示旧标题。
    await refreshChapterIndex();
    void novelBodyPanel.refresh(novelBodyDrafts, novel.bookId);
    setSaveState("已保存", savedNote);
    toast(created ? `${created.label} 已保存` : "内容没有改动，没有新增稿件");
  } catch (error) {
    // 409 = 别处已经改过（乐观并发），提示重新读取，不覆盖别人的写回。
    fail("保存改编稿失败", error);
    setSaveState("保存失败", String(error?.message || error));
  } finally {
    setBusy(false);
    renderAll();
  }
}

async function deleteChapter() {
  if (!novel.bookId || !novel.chapter) return;
  const no = novel.chapter.i;
  const count = manuscriptRows().length;
  if (!window.confirm(
    `要从作品里移除第 ${no} 章吗？这一章的 ${count} 份稿件会一起删除，不能撤销。`
  )) return;
  setBusy(true);
  try {
    await api(`/api/novel/books/${encodeURIComponent(novel.bookId)}/chapters/${no}`, { method: "DELETE" });
    novel.chapter = null;
    novel.chapterNo = 0;
    novel.manuscriptChoice.delete(no);
    await openBook(novel.bookId);
    toast(`已移除第 ${no} 章`);
  } catch (error) {
    fail("删除章节失败", error);
  } finally {
    setBusy(false);
    renderAll();
  }
}

async function deleteBook(bookId, title) {
  if (!window.confirm(`要删除作品《${title}》吗？整本作品的章节与稿件都会删除，不能撤销。`)) return;
  try {
    await api(`/api/novel/books/${encodeURIComponent(bookId)}`, { method: "DELETE" });
    if (novel.bookId === bookId) {
      novel.bookId = "";
      try { localStorage.removeItem(LAST_BOOK_KEY); } catch (_error) { /* storage may be unavailable */ }
      novel.book = null;
      novel.chapters = [];
      novel.broken = [];
      novel.chapter = null;
      novel.chapterNo = 0;
      novel.manuscriptBodies.clear();
      novel.expanded.clear();
      novel.expandedTouched.clear();
      novel.manuscriptChoice.clear();
      novel.chapterRosters.clear();
      novel.chapterRostersInflight.clear();
      setSaveState("—", "作品已删除。");
      renderAll();
      await writingDesk.home();
    }
    toast("作品已删除");
    void renderBookDialog();
  } catch (error) {
    fail("删除作品失败", error);
  }
}

/**
 * 导出全书。
 * `fmt` = txt | md；`withExtras` 为真时附要素与大纲附录（阶段三）。
 * 导出前显示格式与文件名；整本拼装在服务端完成，前端只落 Blob。
 */
/**
 * 导出全书。
 * `fmt` = txt | md；`withExtras` 为真时附要素与大纲附录（阶段三）。
 *
 * 导出前要显示格式、文件名与包含范围：这些在导出菜单里就先写清楚
 * （`renderExportNote`），点菜单项即按显示的范围下载，不再弹第二次确认。
 */
async function exportBook(fmt = "txt", withExtras = false) {
  if (!novel.bookId) return;
  const name = `${(novel.book?.title || "作品").replace(/[\\/:*?"<>|]/g, "_")}.${fmt}`;
  try {
    const query = new URLSearchParams({ format: fmt });
    if (withExtras) query.set("with_extras", "1");
    // 逐章稿件选择沿用当前选择，导出范围与界面显示一致。
    const wanted = manuscriptsPayload();
    if (Object.keys(wanted).length) query.set("manuscripts", JSON.stringify(wanted));
    const payload = await api(
      `/api/novel/books/${encodeURIComponent(novel.bookId)}/export?${query.toString()}`
    );
    const filename = String(payload?.filename || name);
    const mime = fmt === "md" ? "text/markdown;charset=utf-8" : "text/plain;charset=utf-8";
    // triggerDownload 只接受 URL；这里要落的是内存里的文本，直接造一个临时 blob 链接。
    const url = URL.createObjectURL(new Blob([payload.text || ""], { type: mime }));
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.rel = "noopener";
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    setSaveState("已导出",
      `已交给浏览器下载「${filename}」（${fmt.toUpperCase()}${withExtras ? "，含要素与大纲" : "，全书"}）。`
      + "可以在浏览器的下载列表里查看；若系统弹出保存位置，按你选的位置保存。");
  } catch (error) {
    const issues = Array.isArray(error?.payload?.issues) ? error.payload.issues : [];
    const detail = issues.length
      ? issues.map((item) => `第 ${item.chapter_no} 章：${item.reason || "正文不可读"}`).join("\n")
      : String(error?.message || error);
    setSaveState("导出已停止", detail);
    fail("导出失败", error);
  }
}

/** 导出菜单里的范围说明：格式、文件名、包含哪些章。 */
function renderExportNote() {
  const note = $("#novelExportNote");
  if (!note) return;
  const title = (novel.book?.title || "作品").replace(/[\\/:*?"<>|]/g, "_");
  const count = novel.chapters.length;
  note.textContent = count
    ? `全书 ${count} 章。文件名「${title}.txt」或「${title}.md」；`
      + "下载交给浏览器处理，通常保存到浏览器默认下载目录。"
    : "导出由浏览器发起下载，通常保存到浏览器默认下载目的地。";
}

// ============================================================
// 作品列表弹窗
// ============================================================

async function renderBookDialog() {
  const list = $("#novelBookList");
  const errorEl = $("#novelBooksError");
  if (!list) return;
  if (errorEl) errorEl.textContent = "";
  list.replaceChildren(...[Object.assign(document.createElement("p"), {
    className: "novel-empty",
    textContent: "正在读取…",
  })]);
  const token = ++novel.booksToken;
  try {
    const books = await loadBooks();
    if (token !== novel.booksToken) return;
    if (!books.length) {
      list.replaceChildren(Object.assign(document.createElement("p"), {
        className: "novel-empty",
        textContent: "还没有保存过作品。可以直接写剧本，也可以从小说改编。",
      }));
      return;
    }
    list.replaceChildren(...books.map((book) => {
      const row = document.createElement("div");
      row.className = "novel-book-row";
      row.classList.toggle("active", book.id === novel.bookId);
      const open = document.createElement("button");
      open.type = "button";
      open.className = "novel-book-open";
      open.dataset.novelOpen = book.id;
      const strong = document.createElement("strong");
      strong.textContent = bookTitleLabel(book.title);
      const small = document.createElement("small");
      small.textContent = book.writing_kind ? `${({ original: "原创剧本", adaptation: "小说改编", imported: "导入剧本" })[book.writing_kind]} · ${book.episode_count || 0} 项` : `${book.chapter_count} 章 · ${fmtChars(book.source?.total_len || 0)} 字`;
      open.append(strong, small);
      const del = document.createElement("button");
      del.type = "button";
      del.className = "control-button tiny danger";
      del.dataset.novelDeleteBook = book.id;
      del.dataset.novelDeleteTitle = book.title;
      del.textContent = "删除";
      row.append(open, del);
      return row;
    }));
  } catch (error) {
    if (token !== novel.booksToken) return;
    if (errorEl) errorEl.textContent = String(error?.message || error);
    list.replaceChildren();
  }
}

// 按页面实际可用宽度分档：侧栏展开或拖宽时也要同步可达性。
function paneLayoutSize() {
  const root = $("#studioPageNovel");
  const width = workbenchWidth(root);
  return width > 0 ? (width <= 760 ? "narrow" : width < 1000 ? "medium" : "wide")
    : root?.dataset.wbSize || "wide";
}

function isPaneLayout() {
  return paneLayoutSize() === "narrow";
}

function setPane(pane) {
  const next = ["chapters", "editor", "preview"].includes(pane) ? pane : "editor";
  novel.pane = next;
  const columns = $("#novelColumns");
  if (columns) columns.dataset.novelPane = next;
  document.querySelectorAll("#studioPageNovel [data-novel-pane]").forEach((btn) => {
    if (!btn.classList.contains("novel-pane-btn")) return;
    const active = btn.dataset.novelPane === next;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  applyPaneAccessibility();
}

/**
 * 隐藏的面板不可被键盘或辅助技术访问。
 * 只在竖屏分档布局下生效——桌面/横屏三栏全部可见，给其中一栏设 inert 会让它彻底点不动。
 */
function applyPaneAccessibility() {
  const size = paneLayoutSize();
  const map = { chapters: ".novel-chapters", editor: ".novel-editor", preview: ".novel-preview" };
  for (const [key, selector] of Object.entries(map)) {
    const el = document.querySelector(`#studioPageNovel ${selector}`);
    if (!el) continue;
    const hidden = size === "narrow" ? key !== novel.pane
      : size === "medium" && key === "preview" && novel.pane !== "preview";
    el.setAttribute("aria-hidden", String(hidden));
    el.inert = hidden;
  }
  const aside = $("#novelAsideBtn");
  if (aside) {
    aside.setAttribute("aria-expanded", String(novel.pane === "preview"));
    aside.textContent = novel.pane === "preview" ? "收起说明" : "查看说明";
  }
}

// ---- 编辑态与草稿保护 ----

function markDirty(event) {
  if (!novel.editingManuscriptId) return;
  // 草稿保留在内存里，收起阅读区或切稿都不会丢；保存时以草稿为准。
  novel.editDraft = String(event?.target?.value ?? novel.editDraft ?? "");
  novel.editToken += 1;
  novelBodyDirty = true;
  captureNovelBody();
  renderManuscriptEditor();
}

async function beginEdit(manuscriptId, { bodyDraft = null } = {}) {
  if (!await preserveNovelBody()) return false;
  const source = manuscriptRows().find((row) => row.id === manuscriptId);
  if (!source) return;
  const bookId = novel.bookId;
  const token = novel.chapterToken;
  const editToken = novel.editToken;
  await ensureManuscriptBody(source);
  let recovered = bodyDraft;
  try {
    if (!recovered) recovered = (await novelBodyDrafts.list("novel", bookId, novel.chapterNo))
      .find((row) => row.sourceId === String(source.id)) || null;
  } catch (_error) { novelBodyPanel.status("error"); }
  if (novel.bookId !== bookId || novel.chapterToken !== token || novel.editToken !== editToken) return false;
  const base = novelDraftContext(source);
  if (recovered && !bodyDraftMatches(recovered, base)) {
    const choice = await chooseBodyDraft(recovered, { canContinue: base.sourceExists });
    if (novel.bookId !== bookId || novel.chapterToken !== token || novel.editToken !== editToken) return false;
    if (choice === "discard") await novelBodyDrafts.remove(recovered);
    if (choice !== "continue") recovered = null;
  }
  novel.editingManuscriptId = String(manuscriptId);
  novel.aiTargetId = "";
  novelBodyContext = base;
  novelBodyDirty = Boolean(recovered);
  novel.editDraft = recovered ? recovered.content : manuscriptBody(source);
  novel.editToken += 1;
  if (recovered) {
    const next = captureNovelBody();
    if (next?.key !== recovered.key) await novelBodyDrafts.remove(recovered);
    novelBodyPanel.status("restored");
  }
  novel.expanded.add(String(manuscriptId));
  renderEditor();
  const body = $("#novelChapterBody");
  if (body) {
    body.value = novel.editDraft;
    body.focus();
  }
}

async function cancelEdit() {
  if (!novel.editingManuscriptId) return;
  const changed = novel.editDraft !== manuscriptBody(
    manuscriptRows().find((row) => row.id === novel.editingManuscriptId)
  );
  if (changed && !window.confirm("这次修改还没保存，取消后不会创建新稿件。要继续吗？")) return;
  const editToken = novel.editToken;
  const discarded = captureNovelBody();
  if (discarded && !await novelBodyDrafts.remove(discarded)) return;
  if (novel.editToken !== editToken) return;
  novel.editingManuscriptId = "";
  novel.editDraft = "";
  novelBodyContext = null;
  renderEditor();
}

async function useForGeneration(manuscriptId) {
  if (!novel.chapterNo) return;
  novel.manuscriptChoice.set(novel.chapterNo, String(manuscriptId));
  renderEditor();
  const row = manuscriptRows().find((item) => item.id === manuscriptId);
  toast(`第 ${novel.chapterNo} 章的后续生成会使用「${row ? manuscriptLabel(row) : "这份稿件"}」`);
  if (novel.stage !== "split") void refreshPreviewBudget();
}

// ============================================================
// 接线
// ============================================================

function saveLimits() {
  try {
    localStorage.setItem(LIMITS_KEY, JSON.stringify({
      bodyChars: novel.bodyChars, maxChapters: novel.maxChapters,
    }));
  } catch (_error) { /* storage may be unavailable */ }
}

let storyboardPicker = null;
let storyboardPickerHost = null;
const storyboardDrafts = new Map();

function storyboardConfig() {
  return { prompt_source: novel.storyboardSource, template_draft: novel.storyboardSystem,
    skill_ids: [...novel.storyboardSkillIds], revision: novel.storyboardRevision };
}

function storyboardRequest() {
  const prompt = novel.storyboardSource === "skill"
    ? { prompt_source: "skill", skill_ids: [...novel.storyboardSkillIds] }
    : { prompt_source: "template", system_prompt: novel.storyboardSystem };
  return { ...prompt, script_version: selectedScriptSource().version };
}

function saveStoryboardSystem() {
  novel.storyboardDirty = true;
  novel.storyboardGeneration += 1;
  novel.storyboardStatus = "未保存";
  const config = storyboardConfig();
  storyboardDrafts.set(novel.bookId, config);
  if (novel.bookId) {
    try { localStorage.setItem(`${STORYBOARD_SYSTEM_KEY}:${novel.bookId}`, JSON.stringify(config)); }
    catch (_error) { novel.storyboardStatus = "本地暂存失败，请保存分镜设置"; }
  }
  renderStoryboardPromptConfig();
}

function restoreStoryboardConfig(book) {
  const saved = book?.storyboard_prompt_config;
  let draft = storyboardDrafts.get(book?.id || "");
  if (!draft && book?.id) {
    try { draft = JSON.parse(localStorage.getItem(`${STORYBOARD_SYSTEM_KEY}:${book.id}`) || "null"); }
    catch (_error) { /* an invalid local draft never replaces the server config */ }
  }
  let legacy = "";
  if (!saved && !draft) {
    try { legacy = String(localStorage.getItem(STORYBOARD_SYSTEM_KEY) || ""); } catch (_error) { /* optional legacy draft */ }
  }
  const config = draft || saved || { prompt_source: "template", template_draft: legacy, skill_ids: [], revision: 0 };
  novel.storyboardSource = config.prompt_source === "skill" ? "skill" : "template";
  novel.storyboardSystem = String(config.template_draft || "");
  novel.storyboardSkillIds = Array.isArray(config.skill_ids) ? [...config.skill_ids] : [];
  novel.storyboardRevision = Number(saved?.revision ?? config.revision ?? 0);
  novel.storyboardDirty = Boolean(draft || (!saved && legacy));
  novel.storyboardStatus = draft ? "已恢复未保存草稿，请核对后保存" : (saved ? "已保存" : (legacy ? "旧模板草稿，尚未保存到此作品" : "尚未保存"));
  novel.storyboardGeneration += 1;
  novel.storyboardSaving = false;
}

function renderStoryboardPromptConfig() {
  const host = $("#novelStoryboardSkillPicker");
  if (novel.stage === "storyboard" && host && storyboardPickerHost !== host) {
    storyboardPicker?.destroy();
    storyboardPickerHost = host;
    storyboardPicker = createContentSkillPicker(host, {
      selected: novel.storyboardSkillIds,
      onChange(ids) {
        novel.storyboardSkillIds = [...ids];
        saveStoryboardSystem();
        void refreshPreviewBudget();
      },
    });
  }
  if (storyboardPicker && JSON.stringify(storyboardPicker.getSelected()) !== JSON.stringify(novel.storyboardSkillIds)) {
    storyboardPicker.setSelected(novel.storyboardSkillIds);
  }
  document.querySelectorAll("#novelStagePanel [data-novel-prompt-source]").forEach((button) => {
    const active = button.dataset.novelPromptSource === novel.storyboardSource;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  const template = $("#novelStoryboardTemplatePanel");
  const skill = $("#novelStoryboardSkillPanel");
  if (template) template.hidden = novel.storyboardSource !== "template";
  if (skill) skill.hidden = novel.storyboardSource !== "skill";
  const status = $("#novelStoryboardConfigStatus");
  if (status) status.textContent = novel.storyboardStatus;
  const save = $("#novelStoryboardConfigSave");
  if (save) save.disabled = !novel.bookId || novel.storyboardSaving;
}

async function saveStoryboardConfig() {
  if (!novel.bookId || novel.storyboardSaving) return false;
  const bookId = novel.bookId;
  const bookToken = novel.bookToken;
  const generation = novel.storyboardGeneration;
  const config = storyboardConfig();
  if (!novel.storyboardDirty && novel.book?.storyboard_prompt_config) return true;
  novel.storyboardSaving = true;
  novel.storyboardStatus = "正在保存…";
  renderStoryboardPromptConfig();
  try {
    const payload = await api(`/api/novel/books/${encodeURIComponent(bookId)}/storyboard-prompt`, {
      method: "PATCH", body: config,
    });
    if (novel.bookId !== bookId || novel.bookToken !== bookToken) return false;
    const saved = payload.book?.storyboard_prompt_config;
    novel.book.storyboard_prompt_config = saved;
    novel.storyboardRevision = Number(saved?.revision || 0);
    if (generation === novel.storyboardGeneration) {
      novel.storyboardDirty = false;
      novel.storyboardStatus = "已保存";
      storyboardDrafts.delete(bookId);
      try { localStorage.removeItem(`${STORYBOARD_SYSTEM_KEY}:${bookId}`); } catch (_error) { /* server save succeeded */ }
      return true;
    }
    saveStoryboardSystem();
    novel.storyboardStatus = "已保存提交时的设置，新增修改尚未保存";
    return false;
  } catch (error) {
    if (novel.bookId === bookId && novel.bookToken === bookToken) {
      novel.storyboardStatus = `${String(error?.message || error)}（草稿保留）`;
      toast(novel.storyboardStatus);
    }
    return false;
  } finally {
    if (novel.bookId === bookId && novel.bookToken === bookToken) {
      novel.storyboardSaving = false;
      renderStoryboardPromptConfig();
    }
  }
}

function restoreLimits() {
  try {
    const raw = localStorage.getItem(LIMITS_KEY);
    if (!raw) return;
    const parsed = JSON.parse(raw);
    const bodyChars = Number(parsed?.bodyChars);
    const maxChapters = Number(parsed?.maxChapters);
    if (Number.isFinite(bodyChars)) {
      novel.bodyChars = Math.max(novel.limits.min,
        Math.min(novel.limits.max, Math.round(bodyChars / novel.limits.step) * novel.limits.step));
    }
    if (Number.isFinite(maxChapters)) {
      novel.maxChapters = Math.max(novel.limits.chaptersMin,
        Math.min(novel.limits.chaptersMax, Math.round(maxChapters)));
    }
  } catch (_error) { /* storage may be unavailable */ }
}

export function bindNovelEvents() {
  if (novel.initialized) return;
  writingDesk = bindWriting("novel", {
    open: openBook, book: () => novel.book,
    preserve: preserveNovelBody, blocked: () => novel.busy,
  });
  $("#novelChapterBody")?.addEventListener("scroll", event => {
    if (novel.chapterNo) writingDesk.record(novel.stage, novel.chapterNo, `第 ${novel.chapterNo} 章`, { bodyTop: event.target.scrollTop });
  });
  bindBodyDraftLifecycle(novelBodyDrafts, captureNovelBody);
  prepareStagePanels();
  bindWorkEffort("novel", $("#novelAiProvider"), $("#novelAiModel"));
  for (const panel of document.querySelectorAll("#novelEditorBody [data-stage-panel]")) {
    bindWorkEffort("novel", panel.querySelector('[data-novel-control="novelStageProvider"]'),
      panel.querySelector('[data-novel-control="novelStageModel"]'));
  }
  restoreLimits();
  restoreOutputMode();
  restoreStoryboardConfig(null);
  novel.initialized = true;
  onProvidersChanged((providerKeys) => {
    if (novel.initialized) void fillStageModels(providerKeys);
  });

  window.addEventListener("naiba-open-domain", (event) => {
    if (event.detail?.domain !== "novel") return;
    setStudioPage("novel");
    if (event.detail.bookId) void openBook(String(event.detail.bookId));
  });
  $("#novelImportBtn")?.addEventListener("click", () => $("#novelFileInput")?.click());
  $("#novelFileInput")?.addEventListener("change", (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) void importFile(file);
  });
  $("#novelSaveBook")?.addEventListener("click", () => void saveBook());
  $("#novelCancelImport")?.addEventListener("click", () => {
    novel.staged = null;
    novel.picked.clear();
    setSaveState("—", "已放弃这次导入，没有保存任何内容。");
    renderAll();
    void writingDesk.home();
  });
  $("#novelSaveChapter")?.addEventListener("click", () => void saveManuscriptEdit());
  $("#novelRevertChapter")?.addEventListener("click", () => void cancelEdit());
  $("#novelDeleteChapter")?.addEventListener("click", () => void deleteChapter());
  $("#novelAiCancel")?.addEventListener("click", () => {
    novel.aiTargetId = "";
    renderEditor();
  });
  $("#novelAiSubmit")?.addEventListener("click", () => void submitAiAdapt());
  $("#novelAiProvider")?.addEventListener("change", (event) => {
    delete event.target.dataset.providerDeleted;
    novel.aiProviderKey = String(event.target.value || "");
    novel.aiModelName = "";
    clearedModelSelections.delete("aiModelName");
    pendingModelNames.delete("aiModelName");
    void fillModelSelect([$("#novelAiModel")].filter(Boolean), novel.aiProviderKey, "aiProviderKey", "aiModelName")
      .then((current) => { if (current) renderAiEditor(); })
      .catch((error) => fail("读取拆书匠模型失败", error));
  });
  $("#novelAiModel")?.addEventListener("change", (event) => {
    novel.aiModelName = String(event.target.value || "");
    modelSelectionGenerations.set("aiModelName", (modelSelectionGenerations.get("aiModelName") || 0) + 1);
    pendingModelNames.delete("aiModelName");
    clearedModelSelections.delete("aiModelName");
    // 创作场换模型也跟随皮肤（与主对话同一条规则：只在自动模式下生效，
    // 识别不出家族时保持当前皮肤）。下同。
    void applyModelSkinFor(novel.aiModelName);
    renderAiEditor();
  });
  $("#novelAiRequest")?.addEventListener("input", () => renderAiEditor());

  // 稿件卡片：展开/收起、编辑、AI 润色、用于后续生成。
  $("#novelManuscripts")?.addEventListener("click", (event) => {
    const toggle = event.target.closest("[data-novel-manuscript-toggle]");
    if (toggle) {
      toggleExpanded(toggle.dataset.novelManuscriptToggle);
      renderManuscripts();
      return;
    }
    const action = event.target.closest("[data-novel-manuscript-action]");
    if (!action) return;
    const id = action.dataset.novelManuscriptId;
    const kind = action.dataset.novelManuscriptAction;
    if (kind === "edit") beginEdit(id);
    else if (kind === "ai") openAiEditor(id);
    else if (kind === "use") void useForGeneration(id);
  });

  // 导出：点按钮开菜单，菜单项决定格式与是否附要素/大纲。
  $("#novelExportBtn")?.addEventListener("click", renderExportNote);
  bindWorkbenchMenu($("#novelExportBtn"), $("#novelExportMenu"), { anchor: $("#novelMoreBtn") });
  $("#novelExportMenu")?.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-novel-export]");
    if (!btn) return;
    closeExportMenu();
    const kind = btn.dataset.novelExport;
    if (kind === "md-extras") void exportBook("md", true);
    else void exportBook(kind === "md" ? "md" : "txt", false);
  });
  document.addEventListener("click", (event) => {
    const menu = $("#novelExportMenu");
    if (!menu || menu.hidden) return;
    if (event.target.closest("#novelExportMenu, #novelExportBtn")) return;
    closeExportMenu();
  });
  // fixed 菜单会随页面滚动漂离锚点：滚动（含菜单外容器）或改窗直接关掉。
  const closeNovelExportOnMove = () => {
    const menu = $("#novelExportMenu");
    if (menu && !menu.hidden) closeExportMenu();
  };
  document.addEventListener("scroll", closeNovelExportOnMove, { capture: true, passive: true });
  window.addEventListener("resize", closeNovelExportOnMove);
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    const menu = $("#novelExportMenu");
    if (menu && !menu.hidden) {
      closeExportMenu();
      $("#novelExportBtn")?.focus();
    }
  });
  $("#novelBooksBtn")?.addEventListener("click", () => {
    const dialog = $("#novelBooksDialog");
    if (!dialog) return;
    void renderBookDialog();
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
  });
  bindWorkbenchDialogReturn($("#novelBooksDialog"), $("#novelMoreBtn"));
  bindWorkbenchDialogReturn($("#novelManageDialog"), $("#novelMoreBtn"));
  $("#novelBooksClose")?.addEventListener("click", () => {
    const dialog = $("#novelBooksDialog");
    if (!dialog) return;
    if (typeof dialog.close === "function") dialog.close();
    else dialog.removeAttribute("open");
  });

  // ---- 保存位置 ----
  $("#novelCopyPath")?.addEventListener("click", async () => {
    const path = String(novel.location?.novel_root || "");
    if (!path) return;
    try {
      await navigator.clipboard.writeText(path);
      toast("保存目录已复制");
    } catch (_error) {
      // 手机或非 HTTPS 环境没有剪贴板权限：提示手动选中复制，不谎称成功。
      toast("无法自动复制，请长按上面的路径手动复制");
    }
  });
  $("#novelOpenFolder")?.addEventListener("click", async () => {
    try {
      await api("/api/novel/reveal", { method: "POST", body: {} });
    } catch (error) {
      fail("打开保存位置失败", error);
    }
  });

  $("#novelChapterFilter")?.addEventListener("input", (event) => {
    novel.filter = String(event.target.value || "");
    renderChapters();
  });

  $("#novelChapterList")?.addEventListener("change", (event) => {
    const box = event.target.closest("[data-novel-pick]");
    if (!box) return;
    // 分镜阶段没有章节勾选这回事：场次来自剧本，避免误改后续阶段的素材勾选。
    if (novel.stage === "storyboard") return;
    const no = Number(box.dataset.novelPick);
    if (box.checked) novel.picked.add(no);
    else {
      novel.picked.delete(no);
      novel.manuscriptChoice.delete(no);
    }
    box.closest(".novel-chapter-row")?.classList.toggle("picked", box.checked);
    updatePickedCount();
    // 阶段二的素材就绪状态跟着勾选变，必须重渲染生成按钮。
    if (novel.stage !== "split") {
      renderStagePanel();
      void refreshPreviewBudget();
    }
  });

  $("#novelChapterList")?.addEventListener("click", (event) => {
    // 阶段二下章节行是 label（点行=勾选），不再切章节；拆章阶段才是打开单章。
    if (novel.stage !== "split") return;
    const btn = event.target.closest("[data-novel-chapter]");
    if (!btn) return;
    // 再次点同一章就收起编辑区（不重新打开覆盖状态）。
    if (novel.editingManuscriptId && Number(btn.dataset.novelChapter) === novel.chapterNo) {
      void cancelEdit();
      return;
    }
    void openChapter(Number(btn.dataset.novelChapter));
  });

  $("#novelEditorBody")?.addEventListener("click", (event) => {
    // 分镜生图：发送到造梦机 / 全选 / 恢复默认写法（按钮跟着活动面板搬 id，必须用容器委托）。
    if (event.target.closest("#novelStoryboardSend")) {
      sendStoryboardToComfyui();
      return;
    }
    if (event.target.closest("#novelStoryboardAll")) {
      toggleStoryboardAll();
      return;
    }
    if (event.target.closest("#novelStoryboardConfigSave")) {
      void saveStoryboardConfig();
      return;
    }
    const promptSource = event.target.closest("[data-novel-prompt-source]");
    if (promptSource) {
      novel.storyboardSource = promptSource.dataset.novelPromptSource === "skill" ? "skill" : "template";
      saveStoryboardSystem();
      renderStagePanel();
      void refreshPreviewBudget();
      return;
    }
    if (event.target.closest("#novelStoryboardReset")) {
      novel.storyboardSystem = "";
      saveStoryboardSystem();
      renderStagePanel();
      toast("已恢复内置分镜写法");
      return;
    }
    // 行内删除（仅终态任务有此按钮）：确认后删任务记录，已保存结果不受影响。
    const delBtn = event.target.closest("[data-novel-task-del]");
    if (delBtn) {
      void deleteStageTask(delBtn.dataset.novelTaskDel);
      return;
    }
    const card = event.target.closest("[data-novel-task]");
    if (!card) return;
    const task = novel.tasks.find((row) => row.id === card.dataset.novelTask);
    if (!task || task.novel?.stage !== novel.stage) return;
    const data = stageState();
    // 查看 = 只换「展示对象」（viewTaskId），绝不挪 activeTaskId：
    // 运行中任务的进度盒、轮询、取消/写回都不能被查看动作顶掉（2026-11-04 反馈③）。
    data.viewTaskId = task.id === data.activeTaskId ? "" : task.id;
    if (task._novelDetailError) task._novelDetailError = false;
    // 点「查看」就是想看这条任务的结果：之前收起过的状态不能挡住它，
    // 否则面板以收起态出现、只剩标题条，看起来像打不开（实测复现）。
    novel.collapsed.delete(`${novel.stage}:task`);
    renderStagePanel();
    refreshPreview();
  });

  async function deleteStageTask(taskId) {
    const data = stageState();
    if (!taskId || !novel.bookId) return;
    const task = novel.tasks.find((row) => row.id === taskId);
    if (!task) return;
    if (!TERMINAL_TASK_STATUSES.has(String(task.status || ""))) {
      toast("任务还在跑，先取消再删除");
      return;
    }
    if (!window.confirm(`删除任务「${task.title || stageLabel(task.novel?.stage || "")}」的记录吗？\n已保存到作品的结果不受影响。`)) return;
    try {
      await api("/api/novel/tasks/delete", {
        method: "POST",
        body: { book_id: novel.bookId, task_ids: [taskId] },
      });
      if (data.viewTaskId === taskId) data.viewTaskId = "";
      if (data.activeTaskId === taskId) {
        data.activeTaskId = "";
        data.streamText = "";
        data.taskCursor = 0;
      }
      await refreshStageTasks();
      toast("已删除任务记录");
    } catch (error) {
      fail("删除任务记录失败", error);
    }
  }
  $("#novelEditorBody")?.addEventListener("change", (event) => {
    const target = event.target;
    if (target.matches("[data-context-elements]")) novel.selectedVersions.elements = Number(target.value) || 0;
    else if (target.matches("[data-context-outline]")) novel.selectedVersions.outline = Number(target.value) || 0;
    else if (target.matches("[data-outline-continue]")) novel.continueOutlineVersion = Number(target.value) || 0;
    else if (target.id === "novelStageVersion") novel.selectedVersions[novel.stage] = Number(target.value) || 0;
    else if (target.id === "novelScriptVersion" || target.matches("[data-context-script]")) {
      novel.selectedVersions.script = Number(target.value) || 0;
      novel.scriptSelectionNotice = "";
      novel.sceneEditing = 0;
    } else if (target.matches("[data-novel-pick-manuscript]")) {
      const chapterNo = Number(target.dataset.novelPickManuscript);
      const value = String(target.value || "");
      if (value) novel.manuscriptChoice.set(chapterNo, value);
      else novel.manuscriptChoice.delete(chapterNo);
      void refreshPreviewBudget();
      return;
    } else if (target.matches("[data-novel-storyboard-row]")) {
      // 分镜逐场勾选：只改发送范围，不触发预检。
      const stageData = stageState();
      const key = String(target.dataset.novelStoryboardRow || "");
      if (target.checked) stageData.checked.add(key);
      else stageData.checked.delete(key);
      renderStoryboard(stageData, storyboardDisplayTask(stageData));
      return;
    } else return;
    renderStagePanel();
    void refreshPreviewBudget();
  });

  // ---- 双滑条：值变化立即反馈，并保存为后续默认值 ----
  const onLimits = (event) => {
    // 拆章阶段的润色面板和阶段面板各有一份「正文上限」滑条，两份都写同一个状态。
    const source = event?.target?.id === "novelAiBodyChars" ? $("#novelAiBodyChars") : $("#novelBodyChars");
    novel.bodyChars = Number(source?.value || novel.bodyChars);
    novel.maxChapters = Number($("#novelMaxChapters")?.value || novel.maxChapters);
    saveLimits();
    renderLimits();
    // 拆章阶段滑条挂在 AI 润色面板上，阶段面板是隐藏的，不必（也不该）重画它。
    if (novel.stage !== "split") renderStagePanel();
    void refreshPreviewBudget();
  };
  $("#novelBodyChars")?.addEventListener("input", onLimits);
  $("#novelAiBodyChars")?.addEventListener("input", onLimits);
  $("#novelMaxChapters")?.addEventListener("input", onLimits);

  // ---- 阶段切换与生成 ----
  $("#novelStages")?.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-novel-stage]");
    if (!btn || btn.disabled) return;
    setStage(btn.dataset.novelStage);
  });
  $("#novelManageBtn")?.addEventListener("click", () => openManage());
  $("#novelManageClose")?.addEventListener("click", () => closeManage());
  $("#novelManageDialog")?.addEventListener("close", () => { novel.manage.open = false; });
  $("#novelManageTabs")?.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-novel-manage-tab]");
    if (!btn) return;
    novel.manage.tab = btn.dataset.novelManageTab;
    novel.manage.selected.clear();
    const preview = $("#novelManagePreview");
    if (preview) preview.hidden = true;
    renderManage();
  });
  $("#novelManageFilter")?.addEventListener("input", (event) => {
    novel.manage.filter = String(event.target.value || "");
    renderManage();
  });
  $("#novelManageList")?.addEventListener("click", (event) => {
    const open = event.target.closest("[data-novel-manage-open]");
    if (!open) return;
    const key = open.dataset.novelManageOpen || "";
    const row = filteredManageRows().find((item) => manageRowKey(item) === key);
    if (row) void openManageRecord(row);
  });
  $("#novelManageList")?.addEventListener("change", (event) => {
    const box = event.target.closest("[data-novel-manage-row]");
    if (!box) return;
    if (box.checked) novel.manage.selected.add(box.dataset.novelManageRow);
    else novel.manage.selected.delete(box.dataset.novelManageRow);
    renderManage();
  });
  $("#novelManageSelectAll")?.addEventListener("click", () => {
    for (const row of filteredManageRows()) {
      if (manageRowSelectable(row)) novel.manage.selected.add(manageRowKey(row));
    }
    renderManage();
  });
  $("#novelManageClear")?.addEventListener("click", () => {
    novel.manage.selected.clear();
    renderManage();
  });
  $("#novelManageDelete")?.addEventListener("click", () => void deleteManageSelection());
  document.querySelector("#novelTaskHistory")?.addEventListener("click", (event) => {
    const all = event.target.closest("[data-novel-manage-tab]");
    if (all) {
      openManage(all.dataset.novelManageTab || "task");
      return;
    }
  });

  // 结果/已保存区块的折叠开关。面板是按阶段克隆的，所以委托在稳定的编辑区容器上，
  // 而不是绑某个阶段的 DOM 节点。
  $("#novelEditorBody")?.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-novel-collapse]");
    if (!btn || novel.stage === "split") return;
    const key = `${novel.stage}:${btn.dataset.novelCollapse}`;
    if (novel.collapsed.has(key)) novel.collapsed.delete(key);
    else novel.collapsed.add(key);
    renderStagePanel();
  });

  document.querySelectorAll("#novelEditorBody [data-stage-panel]").forEach((panel) => {
    panel.querySelector('[data-novel-control="novelStageGenerate"]')?.addEventListener("click", () => void generateStage());
    panel.querySelector('[data-novel-control="novelStageBackToActive"]')?.addEventListener("click", () => {
      const data = stageState();
      data.viewTaskId = "";
      novel.collapsed.delete(`${novel.stage}:task`);
      renderStagePanel();
      refreshPreview();
    });
    panel.querySelector('[data-novel-control="novelStageCancel"]')?.addEventListener("click", () => void cancelStageTask());
    panel.querySelector('[data-novel-control="novelStageRetry"]')?.addEventListener("click", () => void retryStageTask());
    panel.querySelector('[data-novel-control="novelStageApply"]')?.addEventListener("click", () => void applyStageResult());
    panel.querySelector('[data-novel-control="novelJsonOutput"]')?.addEventListener("click", () => {
      setOutputMode(outputModeForStage(panel.dataset.stagePanel) === "json" ? "text" : "json");
    });
    const reviewData = () => stageState(panel.dataset.stagePanel);
    panel.querySelector('[data-novel-control="novelStageReviewEdit"]')?.addEventListener("click", () => {
      const data = reviewData();
      const task = currentStageTask(panel.dataset.stagePanel, data);
      if (task) startCorrection(data, task);
    });
    panel.querySelector('[data-novel-control="novelStageReviewSave"]')?.addEventListener("click", () => {
      const data = reviewData();
      const task = currentStageTask(panel.dataset.stagePanel, data);
      if (task) void saveCorrectedStage(data, task);
    });
    panel.querySelector('[data-novel-control="novelStageReviewCancel"]')?.addEventListener("click", () => cancelCorrection(reviewData()));
    panel.querySelector('[data-novel-control="novelStageReviewRegenerate"]')?.addEventListener("click", () => {
      const data = reviewData();
      const task = currentStageTask(panel.dataset.stagePanel, data);
      if (task) void regenerateInvalidStage(data, task);
    });
    panel.querySelector('[data-novel-control="novelStageReviewText"]')?.addEventListener("input", (event) => {
      const data = reviewData();
      if (data.review) {
        data.review.draft = String(event.target.value || "");
        data.review.rendered = true;
      }
    });
    panel.querySelector('[data-novel-control="novelStageProvider"]')?.addEventListener("change", (event) => {
      novel.stageProviderKey = String(event.target.value || "");
      novel.stageModelName = "";
      clearedModelSelections.delete("stageModelName");
      pendingModelNames.delete("stageModelName");
      for (const select of document.querySelectorAll('[data-novel-control="novelStageProvider"]')) {
        delete select.dataset.providerDeleted;
        select.value = novel.stageProviderKey;
      }
      void fillModelSelect(stageModelSelects(), novel.stageProviderKey, "stageProviderKey", "stageModelName")
        .then((current) => {
          if (!current) return;
          renderStagePanel();
          void refreshPreviewBudget();
        }).catch((error) => fail("读取拆书匠模型失败", error));
    });
    panel.querySelector('[data-novel-control="novelStageModel"]')?.addEventListener("change", (event) => {
      novel.stageModelName = String(event.target.value || "");
      modelSelectionGenerations.set("stageModelName", (modelSelectionGenerations.get("stageModelName") || 0) + 1);
      pendingModelNames.delete("stageModelName");
      clearedModelSelections.delete("stageModelName");
      for (const select of stageModelSelects()) select.value = novel.stageModelName;
      void applyModelSkinFor(novel.stageModelName);
      renderStagePanel();
      void refreshPreviewBudget();
    });
    panel.querySelector('[data-novel-control="novelStageNote"]')?.addEventListener("change", () => void refreshPreviewBudget());
    panel.querySelector('[data-novel-control="novelSceneList"]')?.addEventListener("click", (event) => {
      const action = event.target.closest("[data-novel-scene-action]");
      if (action) {
        if (novel.selectedVersions.script && novel.selectedVersions.script !== Number(novel.book?.script_version || 0)) return;
        const no = Number(action.dataset.novelSceneNo);
        const kind = action.dataset.novelSceneAction;
        if (kind === "delete") void deleteScene(no);
        else void moveScene(no, kind);
        return;
      }
      const open = event.target.closest("[data-novel-scene-open]");
      if (!open) return;
      if (novel.selectedVersions.script && novel.selectedVersions.script !== Number(novel.book?.script_version || 0)) return;
      const no = Number(open.dataset.novelSceneOpen);
      // 再点同一场就收起编辑区（不重复展开）。
      novel.sceneEditing = novel.sceneEditing === no ? 0 : no;
      renderSceneBlock(true);
    });
    panel.querySelector('[data-novel-control="novelSceneSave"]')?.addEventListener("click", () => void saveScene());
    panel.querySelector('[data-novel-control="novelSceneCancel"]')?.addEventListener("click", () => {
      novel.sceneEditing = 0;
      renderSceneBlock(true);
    });
  });

  $("#novelBookList")?.addEventListener("click", (event) => {
    const del = event.target.closest("[data-novel-delete-book]");
    if (del) {
      void deleteBook(del.dataset.novelDeleteBook, del.dataset.novelDeleteTitle || "");
      return;
    }
    const open = event.target.closest("[data-novel-open]");
    if (!open) return;
    $("#novelBooksDialog")?.close?.();
    void openBook(open.dataset.novelOpen);
  });

  $("#novelPanes")?.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-novel-pane]");
    if (!btn) return;
    setPane(btn.dataset.novelPane);
  });

  $("#novelChapterBody")?.addEventListener("input", markDirty);

  // 分镜模板输入先暂存当前作品草稿；保存按钮或生成时才写入作品。
  // 预检跟着刷新，右栏按实际活动来源计算输入。
  $("#novelEditorBody")?.addEventListener("input", (event) => {
    if (event.target.id !== "novelStoryboardSystem") return;
    novel.storyboardSystem = String(event.target.value || "");
    saveStoryboardSystem();
    const resetBtn = $("#novelStoryboardReset");
    if (resetBtn) resetBtn.hidden = !novel.storyboardSystem;
    void refreshPreviewBudget();
  });

  // 提词库「发送到分镜生图」：把模板正文落到写法编辑框并切到分镜阶段。
  // 22-studio 不能反向 import 本文件（会循环），所以走 document 自定义事件。
  document.addEventListener("naiba:library-to-storyboard", (event) => {
    const text = String(event.detail?.text || "").trim();
    if (!text) return;
    novel.storyboardSystem = text;
    novel.storyboardSource = "template";
    saveStoryboardSystem();
    setStudioPage("novel");
    setStage("storyboard");
    renderStagePanel();
    const label = String(event.detail?.title || "").trim();
    toast(label ? `已导入模板「${label}」作为分镜写法，可再手动修改` : "已导入模板作为分镜写法，可再手动修改");
  });

  watchWorkbenchSize($("#studioPageNovel"), applyPaneAccessibility);
  bindWorkbenchMenu($("#novelMoreBtn"), $("#novelMoreMenu"));
  bindWorkSystemPrompt({ module: "novel", getBook: () => novel.book,
    onSaved: (book) => {
      if (!novel.book || novel.bookId !== book?.id) return;
      novel.book.global_system_prompt = book.global_system_prompt;
      novel.book.global_system_prompt_revision = book.global_system_prompt_revision;
      void refreshPreviewBudget();
    } });
  $("#novelAsideBtn")?.addEventListener("click", () => setPane(novel.pane === "preview" ? "editor" : "preview"));
  $("#novelAsideClose")?.addEventListener("click", () => {
    setPane("editor");
    $("#novelAsideBtn")?.focus();
  });

  // 功能页切换：进入本页时按服务端校准一次（页面刷新后也能恢复上次作品）。
  onStudioPageChange((next, detail) => {
    if (detail?.closed || next !== "novel") {
      writingDesk.leave();
      captureNovelBody();
      void novelBodyDrafts.flush();
      // 切走就停轮询：页面隐藏后继续轮询只是白耗请求。
      stopTaskPolling();
      return;
    }
    // 模型下拉依赖 bootstrap 的供应商配置：首屏时它可能还没到，进页面时重算一次。
    fillStageModels();
    void loadLocation();
    let remembered = novel.bookId;
    try { remembered ||= localStorage.getItem(LAST_BOOK_KEY) || ""; } catch (_error) { /* storage may be unavailable */ }
    if (writingDesk.enter(Boolean(remembered || novel.staged), Boolean(novel.staged))) return;
    if (remembered && !novel.staged) void openBook(remembered).then(() => {
      if (!novel.bookId && !novel.staged) void writingDesk.home();
    });
    else if (novel.stage !== "split") void refreshStageTasks();
  });

  setPane(novel.pane);
  fillStageModels();
  void loadLocation();
  renderAll();
}
