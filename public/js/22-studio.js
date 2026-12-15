// ============================================================
// 22-studio.js —— 工作台（Studio，_studio_plan_v2.md）
// 独立生成域：目录检索（预设 559 条 + 自定义）→ 填变量/自由输入 → 生成（Studio 自有
// 异步任务，/api/studio/*）→ 结果留在工作台 → 原任务配置与历史连续追问。
// 「发送到对话」仍经必选 Agent 框调用 handoff API。
// 应用级视图：入口在侧栏「对话 / 工作台」模式切换，不再是顶栏会话按钮。
// ============================================================

import { $, api, applyModelSkinFor, copyText, localFileUrl, onProvidersChanged, randomUuid, setAppView, state, toast } from "./01-core.js";
import { loadModelCatalog, populateComposerModels } from "./07-models-agents.js";
import { beginConversationNavigation, isConversationOpenCurrent, loadConversations, openConversation, renderSidebar } from "./08-conversations.js";
import { applyFilePanelOpenClass, closeSidebar, filePanelState, openSidebar, setLeftSidebarCollapsed, sidebarDesktop } from "./14-file-panel.js";
import { statusLabel as workbenchStatusLabel, syncWorkbenchHeader, watchWorkbenchSize, bindWorkbenchDetails } from "./22a-workbench-ui.js";
import { createContentSkillPicker, renderContentThread, getContentFollowup, prepareContentFollowup, clearContentFollowup } from "./22c-content-skills.js";
import { createResourceMonitor } from "./22f-resource-monitor.js";

// ---- 模块清单（目录条目 module -> 显示名；顺序即分类顺序） ----
const MODULE_TABS = [
  { key: "", label: "全部" },
  { key: "fav", label: "收藏" },
  { key: "vs", label: "文生图" },
  { key: "h3", label: "视频" },
  { key: "vi", label: "反推" },
  { key: "ec", label: "电商" },
  { key: "global", label: "通用" },
  { key: "script", label: "剧本" },
  { key: "prose", label: "小说写作" },
  { key: "game", label: "游戏原画" },
  { key: "style", label: "风格" },
  { key: "custom", label: "我的" },
];

const TYPE_LABELS = { template: "模板", rule: "规则", lexicon: "词条", example: "示例" };

// 任务状态：界面只说中文，不直接露英文状态码。
const TASK_STATUS_LABELS = { running: "生成中" };

// 结果栏的两种模式：任务结果 / 历史产出列表。两者互斥显示。
const RESULT_MODES = ["result", "history"];
// 手机三档：模板 / 参数 / 结果。
const PANES = ["list", "form", "result"];
// 侧栏功能页允许值：与后端 config.STUDIO_PAGE_VIEWS 和 index.html 的 data-studio-page 对齐。
const STUDIO_PAGES = ["library", "labeler", "comfyui", "novel", "writer"];
// 任务分区：模块库看不到拆书匠（novel）与织书台（writer）的任务，各分区各 60 条、互不挤占。
// 拆书匠页自己请求 `?module=novel`、织书台页请求 `?module=writer`（见 25-novel.js / 27-writer.js），
// 三边不会串台。
const STUDIO_TASKS_URL = "/api/studio/tasks?exclude_modules=novel,writer";
// 标题区最近任务捷径固定最多 3 条；完整列表走侧栏「历史产出」。
const RECENT_TASK_LIMIT = 3;
// 列表接口自身最多返回 60 条；这是展示范围提示，不是分页参数。
const HISTORY_RANGE_HINT = "本页最近任务，最多显示 60 条";

// 参考图片：与聊天输入区的待发送附件完全独立（Studio 自己的附件状态）。
const STUDIO_IMAGE_MAX = 20;
const STUDIO_IMAGE_MAX_BYTES = 20 * 1024 * 1024;
const STUDIO_IMAGE_TOTAL_BYTES = 60 * 1024 * 1024;
const STUDIO_IMAGE_ACCEPT = new Set(["image/png", "image/jpeg", "image/webp", "image/gif"]);
const STUDIO_IMAGE_ACCEPT_ATTR = "image/png,image/jpeg,image/webp,image/gif";
const STUDIO_LOCATE_HIGHLIGHT_MS = 1800;

const studio = {
  open: false,
  // 功能页（侧栏分页导航）：library = 模块库，labeler = 打标器。
  // 与 pane（手机三档）是两套互不相干的维度，不能混用。
  page: "library",
  promptSource: "template",
  generationInitialized: false,
  sourceDrafts: {},
  skillIds: [],
  skillPicker: null,
  submitBusy: false,
  retryBusy: false,
  followupBusy: false,
  followupImages: [],
  imageTarget: "generation",
  imageOwner: null,
  imageGeneration: 0,
  sourceToken: 0,
  viewToken: 0,
  refreshToken: 0,
  tasksToken: 0,
  modelToken: 0,
  modelLoading: false,
  modelOptionsKey: "",
  detailLoading: false,
  summary: null,
  module: "",
  query: "",
  kind: "free", // free | builtin | custom
  itemId: "",
  customId: "",
  meta: null,
  body: "",
  varValues: {},
  providerKey: "",
  modelName: "",
  catalogLoaded: false,
  customLoaded: false,
  tasks: [],
  tasksLoaded: false,
  tasksError: "",
  resultMode: "result",
  historyState: "ready", // ready | loading | error
  // 历史产出编辑模式：进入后可多选删除（只删任务记录，不动已生成文件）。
  historyEditing: false,
  historySelected: [],
  historyBusy: false,
  pane: "form",
  activeTaskId: "",
  eventCursor: 0,
  pollBusy: false,
  pollTimer: null,
  pollGeneration: 0,
  agentPicked: "",
  handoffInFlight: false, // 交接请求进行中：挡掉忙碌期的重复触发（不是服务端幂等保证）
  streamText: "",
  reasoningText: "",
  // 工作台自己的筛选状态：分类栏的「收藏」是独立分类，不再另设前端筛选开关。
  // 参考图片：images = 输入区里已确认的图片（顺序即图号）；imageQueue = 弹窗里正在编辑的副本。
  images: [],
  imageQueue: [],
  imageUploading: false,
  visionBusy: false,
  visionSummary: null,
  // 迟到响应保护：列表 / 详情 / 任务各自一个令牌，响应回来时核对是否仍是当前请求。
  listToken: 0,
  detailToken: 0,
  taskToken: 0,
  historyToken: 0,
};

// ============================================================
// 工作台偏好（settings.studio）：上次选中的条目 + 收藏
// 与 Chat 的收藏/外观字段互不相干；只存「来源类型 + 稳定 ID」与定位用的分类。
// ============================================================

function studioPrefs() {
  const prefs = state.bootstrap?.settings?.studio;
  const selection = prefs?.last_selection;
  const page = String(prefs?.page || "");
  const view = String(prefs?.view || "").toLowerCase();
  return {
    last_selection: selection && typeof selection === "object" ? selection : null,
    favorites: Array.isArray(prefs?.favorites) ? prefs.favorites : [],
    // 自定义标题：只覆盖「列表卡片上的显示名」，模板原名与正文都不改。
    titles: Array.isArray(prefs?.titles) ? prefs.titles : [],
    // 上次所在功能页：冻结版 WebView2 不保证 localStorage 跨进程保留，只能落服务端。
    page: STUDIO_PAGES.includes(page) ? page : "library",
    // 上次停在对话还是工作台：退出再打开要回到原处（在工作台造梦机里关掉程序，
    // 重开却跳回对话会显得「没记住」）。
    view: view === "studio" ? "studio" : "chat",
    system_prompt: String(prefs?.system_prompt || ""),
    prompt_source: prefs?.prompt_source === "skill" ? "skill" : "template",
    skill_ids: Array.isArray(prefs?.skill_ids) ? prefs.skill_ids : [],
  };
}

function applyStudioPrefs(saved) {
  if (!state.bootstrap) return;
  if (!state.bootstrap.settings) state.bootstrap.settings = {};
  state.bootstrap.settings.studio = saved;
}

let studioPrefsQueue = Promise.resolve();
function saveStudioPrefs(patch) {
  const save = async () => {
    try {
      const result = await api("/api/settings", { method: "POST", body: { studio: patch } });
      const saved = result?.settings?.studio;
      applyStudioPrefs(saved || { ...studioPrefs(), ...patch });
      return true;
    } catch (error) {
      toast(`工作台偏好保存失败：${error.message}`);
      return false;
    }
  };
  studioPrefsQueue = studioPrefsQueue.then(save, save);
  return studioPrefsQueue;
}

function initGenerationSettings() {
  if (studio.generationInitialized) return;
  studio.generationInitialized = true;
  const prefs = studioPrefs();
  studio.promptSource = prefs.prompt_source;
  studio.skillIds = [...prefs.skill_ids];
  $("#studioSystemPrompt").value = prefs.system_prompt;
  studio.skillPicker = createContentSkillPicker($("#studioSkillPicker"), {
    selected: studio.skillIds,
    onChange(ids) { studio.skillIds = ids; void saveStudioPrefs({ skill_ids: ids }); },
  });
  applyPromptSourceUi();
}

function applyPromptSourceUi() {
  const skill = studio.promptSource === "skill";
  $("#studioPageLibrary").dataset.promptSource = studio.promptSource;
  document.querySelectorAll("[data-studio-source]").forEach((button) => {
    const active = button.dataset.studioSource === studio.promptSource;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  for (const selector of ["#studioCats", "#studioList", "#studioDetail .studio-detail-head", "#studioVarsForm", "#studioBodyPreviewWrap"]) {
    const element = $(selector);
    if (element) element.hidden = skill;
  }
  $("#studioSkillConfig").hidden = !skill;
  $("#studioSkillHistory").hidden = !skill;
  $(".studio-topbar-tools").hidden = skill;
  $("#studioPanes [data-studio-pane='list']").textContent = skill ? "记录" : "模板";
  if (skill) {
    for (const selector of ["#studioSendStoryboard", "#studioLocateEntry", "#studioCustomSave", "#studioCustomDelete", "#studioCustomExport"]) $(selector).hidden = true;
    $("#studioUserRequest").placeholder = "描述本次要生成的内容，所选 Skill 的规则会共同生效";
  }
  renderSkillHistory();
}

function rememberSourceDraft() {
  studio.sourceDrafts[studio.promptSource] = {
    request: $("#studioUserRequest")?.value || "", images: studio.images.map((image) => ({ ...image })),
    providerKey: studio.providerKey, modelName: studio.modelName,
    templateBody: studio.promptSource === "template" && studio.kind === "custom" ? studioBodyText() : studio.body,
    bodyEdited: Boolean(studio.bodyEdited),
    visionSummary: studio.visionSummary,
    activeTaskId: studio.activeTaskId, lastResult: studio.lastResult,
    streamText: studio.streamText, reasoningText: studio.reasoningText,
    eventCursor: studio.eventCursor, resultMode: studio.resultMode,
    followup: $("#studioFollowupText")?.value || "", followupImages: studio.followupImages,
  };
}

function setPromptSource(source, { persist = true, reconcile = true, restoreSelection = true } = {}) {
  const next = source === "skill" ? "skill" : "template";
  if (next === studio.promptSource) return;
  rememberSourceDraft();
  stopStudioPolling();
  discardStudioImageDialog();
  studio.sourceToken += 1;
  studio.refreshToken += 1;
  studio.taskToken += 1;
  studio.detailToken += 1;
  studio.listToken += 1;
  studio.modelToken += 1;
  studio.detailLoading = false;
  studio.promptSource = next;
  const draft = studio.sourceDrafts[next] || {};
  $("#studioUserRequest").value = draft.request || "";
  $("#studioFollowupText").value = draft.followup || "";
  studio.images = (draft.images || []).map((image) => ({ ...image }));
  studio.followupImages = (draft.followupImages || []).map((image) => ({ ...image }));
  studio.visionSummary = draft.visionSummary || null;
  if (next === "template" && typeof draft.templateBody === "string") studio.body = draft.templateBody;
  studio.providerKey = draft.providerKey || "";
  studio.modelName = draft.modelName || "";
  studio.activeTaskId = draft.activeTaskId || "";
  studio.streamText = draft.streamText || "";
  studio.reasoningText = draft.reasoningText || "";
  studio.eventCursor = draft.eventCursor || 0;
  renderStudioDetail();
  studio.bodyEdited = next === "template" && Boolean(draft.bodyEdited);
  applyPromptSourceUi();
  renderImagePreview();
  renderResultPanel(draft.lastResult || { status: "", input: {} });
  setResultMode(draft.resultMode || "result");
  // 最近任务 / 历史产出按分页来源过滤；同一模式在两页都成立时 setResultMode 不会重画历史列表。
  if (studio.resultMode === "history") renderHistoryList();
  // 换来源先收起追问面板：上一条结果属于另一个来源，别让「沿用本次规则」指向它。
  collapseStudioFollowup();
  if (persist) void saveStudioPrefs({ prompt_source: next });
  void syncStudioModel();
  if (restoreSelection && next === "template" && !studio.meta && (studio.itemId || studio.customId)) {
    void selectStudioEntry(studio.kind, studio.itemId || studio.customId);
  }
  if (reconcile) void reconcileActiveTask();
}

function renderSkillHistory() {
  const container = $("#studioSkillHistory");
  if (!container) return;
  container.replaceChildren();
  const heading = document.createElement("strong");
  heading.textContent = "最近生成";
  container.append(heading);
  const tasks = (studio.tasks || []).filter((task) => taskPromptSource(task) === "skill");
  for (const task of tasks) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "content-skill-history-row";
    button.dataset.studioTask = task.id;
    button.classList.toggle("active", task.id === studio.activeTaskId);
    const title = document.createElement("span");
    title.textContent = taskTitle(task);
    title.title = title.textContent;
    const status = document.createElement("small");
    status.textContent = `${taskStatusLabel(task.status)} · ${formatTaskRelative(task.created_at)}`;
    button.append(title, status);
    container.append(button);
  }
  if (!tasks.length) {
    const empty = document.createElement("p");
    empty.textContent = "还没有 Skill 生成记录";
    container.append(empty);
  }
}

async function saveGenerationDefaults() {
  const value = $("#studioSystemPrompt").value;
  const success = await saveStudioPrefs({ system_prompt: value });
  if ($("#studioSystemPrompt").value === value) $("#studioSystemStatus").textContent = success ? "已保存，新生成生效" : "保存失败，草稿已保留";
}

function isFavoriteRef(kind, id) {
  const target = String(id || "");
  return studioPrefs().favorites.some((row) => row.kind === kind && row.id === target);
}

// ---- 自定义标题（只覆盖列表显示名，模板原名保留在详情页）----

function customTitleOf(kind, id) {
  const targetKind = kind === "custom" ? "custom" : "builtin";
  const targetId = String(id || "");
  if (!targetId) return "";
  const row = studioPrefs().titles.find((item) => item.kind === targetKind && item.id === targetId);
  return row ? String(row.title || "") : "";
}

// 列表卡片显示名：有自定义就用自定义，否则用模板原名。
function displayTitleOf(kind, id, original) {
  return customTitleOf(kind, id) || String(original || "");
}

async function saveCustomTitle(kind, id, title) {
  const targetKind = kind === "custom" ? "custom" : "builtin";
  const targetId = String(id || "");
  if (!targetId) return;
  const value = String(title || "").trim().slice(0, 80);
  const titles = studioPrefs().titles
    .filter((row) => !(row.kind === targetKind && row.id === targetId));
  if (value) titles.push({ kind: targetKind, id: targetId, title: value });
  // 乐观更新：列表与详情立即生效；保存失败会提示并按服务端值校正（与收藏同口径）。
  applyStudioPrefs({ ...studioPrefs(), titles });
  renderStudioDetail();
  await renderStudioList();
  await saveStudioPrefs({ titles });
  toast(value ? "已保存自定义标题" : "已恢复原名");
}

async function toggleFavorite(kind, id) {
  const targetKind = kind === "custom" ? "custom" : "builtin";
  const targetId = String(id || "");
  if (!targetId) return;
  const favorites = studioPrefs().favorites.slice();
  const index = favorites.findIndex((row) => row.kind === targetKind && row.id === targetId);
  if (index >= 0) favorites.splice(index, 1);
  else favorites.push({ kind: targetKind, id: targetId });
  // 乐观更新：星标/列表/分类数字立即反馈，保存失败会提示并按服务端值校正。
  applyStudioPrefs({ ...studioPrefs(), favorites });
  // 分类栏的「收藏」数字直接读偏好里的收藏条数，必须在列表重绘之外单独刷新，
  // 否则在非「收藏」分类下点星标，数字要等下次切换分类或刷新才变。
  renderStudioCategories();
  await renderStudioList();
  // 重绘会重建行节点：把键盘焦点放回同一颗星标（取消收藏后被「收藏」分类筛掉则回到分类项）。
  const star = document.querySelector(
    `#studioList [data-studio-fav="${selectorEscape(targetId)}"][data-studio-fav-kind="${targetKind}"]`,
  );
  if (star) star.focus();
  else document.querySelector('#studioCats [data-studio-module="fav"]')?.focus();
  await saveStudioPrefs({ favorites });
}

function saveStudioSelection() {
  const current = studioPrefs().last_selection;
  if (!studio.meta) {
    if (current) void saveStudioPrefs({ last_selection: null });
    return;
  }
  const kind = studio.kind === "custom" ? "custom" : "builtin";
  const id = kind === "custom" ? studio.customId : studio.itemId;
  if (!id) return;
  const module = kind === "custom" ? "custom" : String(studio.meta.module || "");
  if (current && current.kind === kind && current.id === id && current.module === module && current.page === "library") {
    return;
  }
  void saveStudioPrefs({ last_selection: { kind, id, module, page: "library" } });
}

// 启动/重进工作台时恢复上次条目；失效就回安全空态并清掉偏好（不阻塞工作台打开）。
async function restoreStudioSelection() {
  const saved = studioPrefs().last_selection;
  if (!saved) return false;
  const kind = saved.kind === "custom" ? "custom" : "builtin";
  studio.module = kind === "custom" ? "custom" : String(saved.module || "");
  studio.kind = kind;
  studio.itemId = kind === "builtin" ? String(saved.id || "") : "";
  studio.customId = kind === "custom" ? String(saved.id || "") : "";
  renderStudioCategories();
  const token = ++studio.detailToken;
  studio.detailLoading = true;
  if (kind === "builtin") await loadCatalogEntry(token);
  else await loadCustomEntry(token);
  if (token !== studio.detailToken) return false;
  studio.detailLoading = false;
  if (!studio.meta) {
    studio.kind = studio.module === "custom" ? "custom" : "free";
    studio.itemId = "";
    studio.customId = "";
    studio.body = "";
    renderStudioCategories();
    renderStudioDetail();
    toast("上次选中的模板已不存在，已回到空状态");
    void saveStudioPrefs({ last_selection: null });
    return false;
  }
  renderStudioDetail();
  return true;
}

// ============================================================
// 视图开关（对话 / 工作台）
// ============================================================

export function isStudioOpen() {
  return studio.open;
}

function syncModeUi() {
  const open = studio.open;
  document.body.dataset.studio = open ? "on" : "off";
  const view = $("#studioView");
  if (view) view.hidden = !open;
  const studioBtn = $("#openStudio");
  if (studioBtn) {
    studioBtn.setAttribute("aria-pressed", String(open));
    studioBtn.classList.toggle("active", open);
  }
  const chatBtn = $("#openChatMode");
  if (chatBtn) {
    chatBtn.setAttribute("aria-pressed", String(!open));
    chatBtn.classList.toggle("active", !open);
  }
  // 左侧栏在工作台态承担「功能分页导航」（模块库 / 打标器）。
  const nav = $("#sidebarStudioNav");
  if (nav) nav.hidden = !open;
  applyStudioPageUi();
}

// ============================================================
// 功能页切换（模块库 / 打标器）
// 与 pane 状态分离：pane 只决定「同一页内的手机三档」，page 决定「显示哪一页」。
// 其它页的轮询必须暂停：打标器注册 onStudioPageChange 后自己停/起定时器。
// ============================================================

const studioPageListeners = [];

/** 注册功能页切换回调（打标器用它暂停/恢复轮询）。返回注销函数。 */
export function onStudioPageChange(listener) {
  if (typeof listener !== "function") return () => {};
  studioPageListeners.push(listener);
  return () => {
    const index = studioPageListeners.indexOf(listener);
    if (index >= 0) studioPageListeners.splice(index, 1);
  };
}

export function currentStudioPage() {
  return studio.page;
}

function applyStudioPageUi() {
  const page = STUDIO_PAGES.includes(studio.page) ? studio.page : "library";
  document.querySelectorAll("#studioPages [data-studio-page]").forEach((btn) => {
    const active = btn.dataset.studioPage === page;
    btn.setAttribute("aria-current", active ? "page" : "false");
    btn.classList.toggle("active", active);
  });
  document.querySelectorAll("#studioView .studio-page-view[data-studio-page-view]").forEach((view) => {
    view.hidden = view.dataset.studioPageView !== page;
  });
  // 顶栏工具（搜索 / 导入）属模块库专有：切到别的页必须一并退场，否则点了会搜不到东西。
  document.querySelectorAll("#studioView .studio-topbar-tools").forEach((tools) => {
    tools.hidden = page !== "library";
  });
  syncWorkbenchHeader(page);
}

/**
 * 切到指定功能页：更新界面 + 记住选择 + 通知订阅者。
 * `{ persist = true }` 时写服务端偏好（刷新/重启后仍停在这一页）。
 */
export function setStudioPage(page, { persist = true } = {}) {
  const next = STUDIO_PAGES.includes(page) ? page : "library";
  const changed = next !== studio.page;
  studio.page = next;
  applyStudioPageUi();
  if (changed) {
    studio.viewToken += 1;
    studio.refreshToken += 1;
    studio.taskToken += 1;
    studio.detailToken += 1;
    studio.detailLoading = false;
    studio.modelToken += 1;
    studio.modelLoading = false;
    stopStudioPolling();
    discardStudioImageDialog();
    emitStudioPage(next, { refresh: false });
  }
  if (persist) void saveStudioPrefs({ page: next });
  return next;
}

function emitStudioPage(page, detail) {
  for (const listener of [...studioPageListeners]) {
    try {
      listener(page, detail);
    } catch (error) {
      console.error("工作台功能页回调失败", error);
    }
  }
}

// 记住当前停在哪个视图（对话 / 工作台）。只在真的变了才写，避免每次切换都打一次接口。
function persistStudioView(view) {
  if (studioPrefs().view === view) return;
  void saveStudioPrefs({ view });
}

// 进入工作台：已在工作台时再点也不退出（退出由「对话」负责）。
export function openStudioView() {
  if (studio.open) return;
  studio.open = true;
  setAppView("studio");
  // 工作台是独立模块，不继承对话的右侧面板：开着「文件/辅助」进来会把中间栏
  // 挤窄，而它的重开按钮又只存在于对话顶栏（工作台态隐藏）。收起时保留标签，
  // 回到对话用顶栏按钮原样重开。
  if (filePanelState.open) {
    filePanelState.open = false;
    applyFilePanelOpenClass();
  }
  // 上次所在功能页由服务端偏好恢复（冻结版 WebView2 的 private mode 不保证 localStorage）。
  studio.page = studioPrefs().page;
  syncModeUi();
  setStudioPane(studio.pane);
  if (!sidebarDesktop()) closeSidebar();
  persistStudioView("studio");
  void refreshStudio();
  if (studio.page === "library" && studio.pane === "form") focusStudioInput();
  // 恢复的功能页没有经历「切换」，订阅者（各页的轮询与首屏刷新）不知道页面
  // 已可见——补发一次当前页事件，语义与其他切换一致（重复激活 = 重新校准）。
  emitStudioPage(studio.page, { refresh: true });
}

export function closeStudioView() {
  if (!studio.open) return;
  studio.open = false;
  studio.viewToken += 1;
  studio.refreshToken += 1;
  studio.taskToken += 1;
  studio.detailToken += 1;
  studio.detailLoading = false;
  studio.modelToken += 1;
  studio.modelLoading = false;
  discardStudioImageDialog();
  setAppView("chat");
  syncModeUi();
  stopStudioPolling();
  // 打标页的轮询也必须停：页面隐藏后继续轮询只是白耗请求。
  emitStudioPage(studio.page, { closed: true });
  persistStudioView("chat");
  // 会话树在隐藏期间尺寸为 0，恢复显示后必须按真实可用高度重算虚拟窗口。
  renderSidebar();
}

// bootstrap 完成后调用一次：上次停在哪个视图就回到哪个视图。
// 只在「上次是工作台」时动作；对话是默认态，什么都不用做。
export function restoreStudioViewFromPrefs() {
  if (studioPrefs().view !== "studio") return;
  openStudioView();
}

function focusStudioInput() {
  const input = $("#studioUserRequest");
  if (input && !input.closest("dialog") && !input.closest("[hidden]")) setTimeout(() => input.focus(), 60);
}

// 重进工作台时按服务端详情校准活动任务：离开期间可能已完成/失败/被取消，
// 不能凭上次渲染的快照决定是否继续轮询（否则会把已终结任务当运行中，或漏掉终态正文）。
async function reconcileActiveTask() {
  const taskId = studio.activeTaskId;
  if (!taskId) return;
  const token = ++studio.taskToken;
  try {
    const { task } = await api(`/api/studio/tasks/${encodeURIComponent(taskId)}`);
    if (token !== studio.taskToken || studio.activeTaskId !== taskId || !studio.open) return;
    renderResultPanel(task);
    if (task.status === "queued" || task.status === "running") {
      startStudioPolling();
    } else {
      stopStudioPolling();
    }
  } catch (error) {
    if (token !== studio.taskToken || studio.activeTaskId !== taskId || !studio.open) return;
    if (error.status === 404) {
      stopStudioPolling();
      // 任务记录已不存在：清掉活动任务，界面回到空结果态，不继续轮询。
      studio.activeTaskId = "";
      studio.lastResult = null;
      studio.streamText = "";
      updateResultStream("");
      return;
    }
    const hint = $("#studioTaskHint");
    if (hint) hint.textContent = "任务状态暂时读取失败，正在重试…";
    startStudioPolling();
  }
}

async function refreshStudio() {
  // 切到打标器时，模块库的重活（目录 / 自定义 / 列表）一概不跑：
  // 由 23-labeler.js 自己按服务端状态校准批次与队列。
  if (studio.page === "labeler") {
    emitStudioPage("labeler", { refresh: true });
    return;
  }
  initGenerationSettings();
  const refreshToken = ++studio.refreshToken;
  const current = () => refreshToken === studio.refreshToken;
  // 离开期间任务可能已经结束：重进时以服务端最新状态为准，不拿可能过期的快照决定订阅。
  await reconcileActiveTask();
  if (!current()) return;
  if (!studio.catalogLoaded) {
    try {
      const { catalog } = await api("/api/studio/catalog");
      studio.summary = catalog;
      studio.catalogLoaded = true;
    } catch (error) {
      toast(`工作台目录读取失败：${error.message}`);
    }
  }
  // 自定义条目计数要真实：先取一次（本地只读接口），不把未加载伪装成 0。
  await loadCustomItems();
  if (!current()) return;
  renderStudioCategories();
  // 上次选中的条目：只在还没有选中条目时恢复（重进工作台不覆盖当前选择）。
  // 条目已删除/不可读时 restoreStudioSelection 会回安全空态并清掉失效偏好。
  if (studio.promptSource === "template" && !studio.meta && !studio.detailLoading) await restoreStudioSelection();
  if (!current()) return;
  // 只在还没有选中条目时重画一次默认态（「自由输入」）；已有选择时不重写，避免
  // 把正在编辑的自定义正文/变量草稿冲掉。
  if (!studio.meta) renderStudioDetail();
  await Promise.all([renderStudioList(), refreshTasks()]);
  if (!current()) return;
  renderImagePreview();
  applyPromptSourceUi();
  syncStudioModel();
}

// ============================================================
// 手机三档
// ============================================================

/** 各功能页右上 ⋯ 的「刷新工作台」：按当前页自己的口径重读一遍数据。

每次进入页面本来就会重读（提词库 refreshStudio、贴签匠 activateLabeler、
造梦机 enterPage、拆书匠/织书台各自的 page 回调），所以统一走页面事件，
不在这个函数里再按页写一份分支——那样迟早有几页漏掉。
 */
export async function refreshWorkbench(source = null) {
  if (!studio.open) return;
  const button = source instanceof Element ? source : null;
  if (button) button.disabled = true;
  try {
    if (studio.page === "library") await refreshStudio();
    else emitStudioPage(studio.page, { refresh: true });
  } finally {
    if (button) button.disabled = false;
  }
  toast("已刷新工作台");
}

function setStudioPane(pane) {
  const next = PANES.includes(pane) ? pane : "form";
  studio.pane = next;
  const view = $("#studioView");
  if (view) view.dataset.pane = next;
  document.querySelectorAll("[data-studio-pane]").forEach((btn) => {
    const active = btn.dataset.studioPane === next;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
}

// ============================================================
// 顶栏 / 分类 / 列表 / 详情
// ============================================================

function renderStudioCategories() {
  const wrap = $("#studioCats");
  if (!wrap) return;
  const counts = (studio.summary && studio.summary.modules) || {};
  const total = studio.summary ? Number(studio.summary.count || 0) : null;
  wrap.replaceChildren(...MODULE_TABS.map((tab) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "studio-cat";
    button.setAttribute("aria-pressed", String(tab.key === studio.module));
    button.dataset.studioModule = tab.key;
    let count = "";
    if (tab.key === "custom") count = studio.customLoaded ? String(customCount()) : "";
    else if (tab.key === "fav") count = String(studioPrefs().favorites.length);
    else if (tab.key === "") count = total === null ? "" : String(total);
    else count = counts[tab.key] ?? "";
    const name = document.createElement("span");
    name.className = "studio-cat-name";
    name.textContent = tab.label;
    const num = document.createElement("em");
    num.className = "studio-cat-count";
    num.textContent = count;
    button.append(name, num);
    return button;
  }));
}

function customCount() {
  return studio.customItems?.length ?? "";
}

async function loadCustomItems() {
  if (studio.customLoaded) return;
  try {
    const { items, corrupt } = await api("/api/studio/custom");
    studio.customItems = items;
    studio.customCorrupt = corrupt || [];
    studio.customLoaded = true;
    if (corrupt?.length) {
      toast(`${corrupt.length} 个自定义条目文件损坏，已跳过（不影响其他条目）`);
    }
  } catch (error) {
    toast(`自定义条目读取失败：${error.message}`);
  }
}

async function selectStudioCategory(key) {
  studio.module = key;
  // 分类只切换左侧列表的浏览范围：当前选中的模板、详情、变量和「我的输入」全部保留。
  // 只有用户真的点了另一条模板（selectStudioEntry）才替换选择——切分类不该把已选内容弄丢。
  setResultMode("result");
  setStudioPane("list");
  renderStudioCategories();
  await renderStudioList();
}

async function renderStudioList() {
  const list = $("#studioList");
  if (!list) return;
  list.replaceChildren(buildIndicator());
  const token = ++studio.listToken;
  if (studio.module === "fav") {
    // 「收藏」是一级分类：跨内置/自定义，按收藏时间倒序展示，删除或失效的条目跳过。
    await loadCustomItems();
    if (token !== studio.listToken) return;
    renderStudioCategories();
    const favorites = [...studioPrefs().favorites].reverse();
    if (!favorites.length) {
      list.replaceChildren(emptyListPanel("还没有收藏的模板", "点模板行右上角的星标即可收藏，内置和自定义条目都能收。"));
      return;
    }
    let builtinItems = [];
    try {
      const params = new URLSearchParams();
      if (studio.query) params.set("q", studio.query);
      const response = await api(`/api/studio/catalog/items?${params}`);
      if (token !== studio.listToken) return;
      builtinItems = response.items || [];
    } catch (error) {
      if (token !== studio.listToken) return;
      list.replaceChildren(emptyListPanel("目录读取失败", String(error.message || error)));
      return;
    }
    const builtinById = new Map(builtinItems.map((row) => [row.id, row]));
    const customById = new Map((studio.customItems || []).map((row) => [row.id, row]));
    const rows = [];
    let missing = 0;
    for (const favorite of favorites) {
      if (favorite.kind === "custom") {
        const row = customById.get(favorite.id);
        if (!row) { if (!studio.query) missing += 1; continue; }
        if (!matchesQuery(row)) continue;
        rows.push(studioListRow({
          kind: "custom", id: row.id, title: row.title, summary: row.summary || row.body?.slice(0, 90) || "",
          tags: row.tags, extra: row.module === "style" ? "词条" : TYPE_LABELS[row.type] || "",
          genre: row.genre, chars: row.chars, active: studio.kind === "custom" && studio.customId === row.id,
          favorite: true,
        }));
        continue;
      }
      const row = builtinById.get(favorite.id);
      if (!row) { if (!studio.query) missing += 1; continue; }
      const moduleLabel = MODULE_TABS.find((tab) => tab.key === row.module)?.label || row.module;
      rows.push(studioListRow({
        kind: "builtin", id: row.id, title: row.title, summary: row.summary,
        tags: row.tags, extra: [moduleLabel, TYPE_LABELS[row.type]].filter(Boolean).join(" · "),
        genre: row.genre, chars: row.chars, hasVars: row.has_vars,
        active: studio.kind === "builtin" && studio.itemId === row.id,
        favorite: true,
      }));
    }
    if (!rows.length) {
      list.replaceChildren(studio.query
        ? emptyListPanel("没有匹配条目", "换个搜索词试试。")
        : emptyListPanel("收藏的条目已不存在", "可能已被删除；可以取消收藏，或重新收藏其他条目。"));
      return;
    }
    list.replaceChildren(...rows);
    if (missing && !studio.query) {
      list.append(emptyListPanel(`${missing} 条收藏已不存在`, "可能已被删除，已跳过。"));
    }
    return;
  }
  if (studio.module === "custom") {
    await loadCustomItems();
    if (token !== studio.listToken) return;
    renderStudioCategories();
    const rows = [...(studio.customItems || [])].filter((row) => matchesQuery(row));
    if (!rows.length && !studio.query) {
      list.replaceChildren(emptyListPanel("还没有自定义条目", '在上面"我的输入"里写下提示词，点"生成"后可以先入口；也可以把已存的自定义导出/导入。'));
      return;
    }
    list.replaceChildren(...rows.map((row) => studioListRow({
      kind: "custom", id: row.id, title: row.title, summary: row.summary || row.body?.slice(0, 90) || "",
      tags: row.tags, extra: row.module === "style" ? "词条" : TYPE_LABELS[row.type] || "",
      genre: row.genre, chars: row.chars, active: studio.kind === "custom" && studio.customId === row.id,
      favorite: isFavoriteRef("custom", row.id),
    })));
    if (!rows.length) list.replaceChildren(emptyListPanel("无匹配自定义条目", "换个搜索词试试。"));
    return;
  }
  try {
    const params = new URLSearchParams();
    if (studio.module) params.set("module", studio.module);
    if (studio.query) params.set("q", studio.query);
    const { items } = await api(`/api/studio/catalog/items?${params}`);
    if (token !== studio.listToken) return; // 分类/搜索已变，丢弃这次结果
    if (studio.module && items.length === 0 && studio.query) {
      toast("本模块没有匹配条目");
    }
    if (!items.length) {
      list.replaceChildren(emptyListPanel("没有匹配条目", "换一个分类或搜索词。"));
      return;
    }
    const shown = items.slice(0, 150);
    list.replaceChildren(...shown.map((row) => studioListRow({
      kind: "builtin", id: row.id, title: row.title, summary: row.summary,
      tags: row.tags, extra: TYPE_LABELS[row.type] || "", genre: row.genre,
      chars: row.chars, hasVars: row.has_vars,
      active: studio.kind === "builtin" && studio.itemId === row.id,
      favorite: isFavoriteRef("builtin", row.id),
    })));
    if (items.length > shown.length) {
      list.append(emptyListPanel(`已显示前 ${shown.length} 条（共 ${items.length}）`, "输入关键词缩小范围。"));
    }
  } catch (error) {
    if (token !== studio.listToken) return;
    list.replaceChildren(emptyListPanel("目录读取失败", String(error.message || error)));
  }
}

function buildIndicator() {
  const p = document.createElement("p");
  p.className = "studio-list-loading";
  p.textContent = "正在读取目录…";
  return p;
}

function emptyListPanel(title, hint) {
  const panel = document.createElement("div");
  panel.className = "studio-empty";
  const strong = document.createElement("strong");
  strong.textContent = title;
  const small = document.createElement("small");
  small.textContent = hint;
  panel.append(strong, document.createElement("br"), small);
  return panel;
}

function matchesQuery(row) {
  const needle = String(studio.query || "").trim().toLowerCase();
  if (!needle) return true;
  // 自定义标题也参与搜索：列表显示的既然是别名，按别名搜不到会很反直觉。
  const aliases = [customTitleOf("builtin", row.id), customTitleOf("custom", row.id)].filter(Boolean);
  const hay = [row.title, row.summary, row.genre, ...(row.tags || []), ...aliases].join(" ").toLowerCase();
  return hay.includes(needle);
}

function studioListRow({ kind, id, title, summary, tags, extra, genre, chars, hasVars, active, favorite }) {
  // 行本体仍是整块可点按钮；收藏星标/删除按钮是与它并列的独立按钮（不能嵌套 button），
  // 所以「点收藏/删除」不会被当成「打开条目」。
  const canDelete = kind === "custom";
  const wrap = document.createElement("div");
  wrap.className = `studio-row-wrap${canDelete ? " has-delete" : ""}`;
  const button = document.createElement("button");
  button.type = "button";
  button.className = `studio-row${active ? " active" : ""}`;
  button.dataset.studioPick = id;
  button.dataset.studioKind = kind;
  const head = document.createElement("div");
  head.className = "studio-row-head";
  const titleEl = document.createElement("span");
  titleEl.className = "studio-row-title";
  const displayTitle = displayTitleOf(kind, id, title);
  titleEl.textContent = displayTitle || "（未命名）";
  // 用了自定义标题时，悬停提示原名——列表只显示别名，但原名随时可查。
  if (customTitleOf(kind, id)) titleEl.title = `原名：${title || "（未命名）"}`;
  head.appendChild(titleEl);
  // 标签单独占第二行：和标题挤在同一行时标题只剩一半宽度（「1. 新古装…」），
  // 要点开才看得到全名。卡片整块只放「标题 → 标签」，不重复展示正文摘要。
  const chips = document.createElement("span");
  chips.className = "studio-row-chips";
  [extra, genre, hasVars ? "含变量" : ""].filter(Boolean).forEach((chip) => {
    const chipEl = document.createElement("em");
    chipEl.textContent = chip;
    chips.appendChild(chipEl);
  });
  (tags || []).slice(0, 3).forEach((tag) => {
    const chipEl = document.createElement("em");
    chipEl.textContent = tag;
    chips.appendChild(chipEl);
  });
  // 卡片只显示「标题 + 标签」：正文/摘要留在右侧详情里，列表靠标题就能认出来。
  button.append(head);
  if (chips.childElementCount) button.append(chips);
  const fav = document.createElement("button");
  fav.type = "button";
  fav.className = `studio-row-fav${favorite ? " active" : ""}`;
  fav.dataset.studioFav = id;
  fav.dataset.studioFavKind = kind;
  fav.setAttribute("aria-pressed", String(Boolean(favorite)));
  fav.title = favorite ? "取消收藏" : "收藏";
  fav.setAttribute("aria-label", `${favorite ? "取消收藏" : "收藏"}：${title || "（未命名）"}`);
  fav.textContent = favorite ? "★" : "☆";
  wrap.append(button, fav);
  if (canDelete) {
    // 自定义条目在列表里直接给删除入口：预设只读不能管，但导入的条目必须能删，
    // 不能要求用户先选中它、再滚到详情底部找删除。
    const del = document.createElement("button");
    del.type = "button";
    del.className = "studio-row-delete";
    del.dataset.studioDelete = id;
    del.title = "删除这条自定义条目";
    del.setAttribute("aria-label", `删除：${title || "（未命名）"}`);
    del.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16"></path><path d="M9 7V5h6v2"></path><path d="M6 7l1 13h10l1-13"></path><path d="M10 11v5M14 11v5"></path></svg>';
    wrap.append(del);
  }
  return wrap;
}

async function selectStudioEntry(kind, id) {
  if (studio.promptSource !== "template") setPromptSource("template", { reconcile: false, restoreSelection: false });
  studio.taskToken += 1;
  studio.refreshToken += 1;
  const token = ++studio.detailToken;
  const taskToken = studio.taskToken;
  studio.detailLoading = true;
  studio.kind = kind;
  studio.meta = null;
  studio.body = "";
  studio.varValues = {};
  setResultMode("result");
  if (kind === "builtin") {
    studio.itemId = id;
    studio.customId = "";
    await loadCatalogEntry(token);
  } else if (kind === "custom") {
    studio.customId = id;
    studio.itemId = "";
    await loadCustomEntry(token);
  }
  if (token !== studio.detailToken) return;
  studio.detailLoading = false;
  if (taskToken !== studio.taskToken) return;
  renderStudioDetail();
  applyPromptSourceUi();
  collapseStudioFollowup();
  setStudioPane("form");
  saveStudioSelection();
  await renderStudioList();
}

async function loadCatalogEntry(token) {
  try {
    const { item, body } = await api(`/api/studio/catalog/${encodeURIComponent(studio.itemId)}`);
    if (token !== studio.detailToken) return;
    studio.meta = item;
    studio.body = body;
  } catch (error) {
    if (token !== studio.detailToken) return;
    toast(`条目读取失败：${error.message}`);
    studio.itemId = "";
    studio.kind = "free";
  }
}

async function loadCustomEntry(token) {
  // 自定义列表接口自带 body（custom.list 直读每条 JSON），不需要第二个接口。
  // 捕获发起时的 id：await 期间用户可能已切到别的条目/内置条目。
  const wantedId = studio.customId;
  if (!studio.customLoaded) await loadCustomItems();
  if (token !== studio.detailToken || studio.customId !== wantedId) return;
  const found = (studio.customItems || []).find((r) => r.id === wantedId);
  studio.meta = found || null;
  studio.body = found?.body || "";
}

function renderStudioDetail() {
  const wrap = $("#studioDetail");
  const titleEl = $("#studioDetailTitle");
  const summaryEl = $("#studioDetailSummary");
  const chipsEl = $("#studioDetailChips");
  const bodyEl = $("#studioBodyPreview");
  const varsEl = $("#studioVarsForm");
  const requestField = $("#studioUserRequest");
  if (!wrap || !titleEl) return;
  const selected = Boolean(studio.meta);
  wrap.hidden = false;
  if (selected) {
    const moduleLabel = MODULE_TABS.find((m) => m.key === studio.meta.module)?.label || studio.meta.module;
    // 标题区：列表卡片用自定义标题，详情页同时给出「原名」——本来的标题不被覆盖。
    const entryKind = studio.kind === "custom" ? "custom" : "builtin";
    const entryId = String((entryKind === "custom" ? studio.customId : studio.itemId) || "");
    const originalTitle = String(studio.meta.title || "");
    const customTitle = customTitleOf(entryKind, entryId);
    titleEl.textContent = customTitle || originalTitle;
    const editTitleBtn = $("#studioTitleEdit");
    const originEl = $("#studioDetailOriginTitle");
    const titleEditor = $("#studioTitleEditor");
    const titleInput = $("#studioTitleInput");
    const clearTitleBtn = $("#studioTitleClear");
    if (editTitleBtn) editTitleBtn.hidden = !entryId;
    if (originEl) {
      originEl.hidden = !customTitle;
      originEl.textContent = customTitle ? `原名：${originalTitle}` : "";
    }
    if (titleEditor) titleEditor.hidden = true;
    if (titleInput) {
      titleInput.value = customTitle;
      titleInput.placeholder = `给这条模板起个名字（原名：${originalTitle}）`;
    }
    if (clearTitleBtn) clearTitleBtn.hidden = !customTitle;
    summaryEl.textContent = studio.meta.summary || "";
    chipsEl.replaceChildren();
    [moduleLabel, TYPE_LABELS[studio.meta.type] || studio.meta.type].filter(Boolean).forEach((chip) => {
      const el = document.createElement("span");
      el.className = "studio-chip";
      el.textContent = chip;
      chipsEl.append(el);
    });
    (studio.meta.tags || []).slice(0, 6).forEach((tag) => {
      const el = document.createElement("span");
      el.className = "studio-chip soft";
      el.textContent = tag;
      chipsEl.append(el);
    });
    if (studio.meta.source && studio.meta.origin === "builtin") {
      const src = document.createElement("span");
      src.className = "studio-chip soft";
      src.title = "原始来源文件";
      src.textContent = `来源 ${studio.meta.source}`;
      chipsEl.append(src);
    }
    bodyEl.textContent = studio.body;
    bodyEl.hidden = false;
    updateBodyCopyButton();
    const editor = $("#studioBodyEditor");
    const editorHint = $("#studioBodyEditableHint");
    const saveBtn = $("#studioCustomSave");
    const deleteBtn = $("#studioCustomDelete");
    const exportBtn = $("#studioCustomExport");
    const locateBtn = $("#studioLocateEntry");
    const sendStoryboardBtn = $("#studioSendStoryboard");
    const isCustom = studio.kind === "custom" && studio.customId;
    if (locateBtn) locateBtn.hidden = false;
    if (sendStoryboardBtn) sendStoryboardBtn.hidden = false;
    if (editor) {
      editor.hidden = !isCustom;
      if (isCustom) editor.value = studio.body;
      editor.addEventListener("input", () => { studio.bodyEdited = true; }, { once: true });
    }
    if (editorHint) editorHint.hidden = !isCustom;
    if (saveBtn) saveBtn.hidden = !isCustom;
    if (deleteBtn) deleteBtn.hidden = !isCustom;
    if (exportBtn) exportBtn.hidden = !isCustom;
    studio.bodyEdited = false;
    ["#studioBodyPreviewWrap"].forEach((sel) => { const el = $(sel); if (el && !isCustom) el.removeAttribute("open"); });
    varsEl.replaceChildren();
    (studio.meta.vars || []).forEach((v) => {
      const row = document.createElement("label");
      row.className = "studio-var-field";
      const input = document.createElement("input");
      input.type = "text";
      input.value = studio.varValues[v.key] ?? v.default ?? "";
      input.placeholder = `填 ${v.label}`;
      input.dataset.studioVar = v.key;
      input.addEventListener("input", () => { studio.varValues[v.key] = input.value; });
      const name = document.createElement("span");
      name.textContent = v.label;
      row.append(name, input);
      varsEl.append(row);
    });
    varsEl.style.display = (studio.meta.vars || []).length ? "" : "none";
    if ((studio.meta.vars || []).length) {
      requestField.placeholder = "附加要求（可空）：对这条模板想再说明什么";
    } else {
      requestField.placeholder = "把你的要求写在这里（这条模板没有变量位）";
    }
  } else {
    titleEl.textContent = "自由输入";
    summaryEl.textContent = "不选模板，直接把需求写进来生成。";
    chipsEl.replaceChildren();
    ["#studioTitleEdit", "#studioDetailOriginTitle", "#studioTitleEditor"].forEach((sel) => {
      const el = $(sel);
      if (el) el.hidden = true;
    });
    bodyEl.hidden = true;
    bodyEl.textContent = "";
    ["#studioCustomSave", "#studioCustomDelete", "#studioCustomExport", "#studioBodyEditableHint", "#studioBodyCopy"].forEach((sel) => { const el = $(sel); if (el) el.hidden = true; });
    const editorFree = $("#studioBodyEditor");
    if (editorFree) editorFree.hidden = true;
    const locateFree = $("#studioLocateEntry");
    if (locateFree) locateFree.hidden = true;
    const sendFree = $("#studioSendStoryboard");
    if (sendFree) sendFree.hidden = true;
    varsEl.replaceChildren();
    varsEl.style.display = "none";
    requestField.placeholder = "把你的要求写在这里";
  }
}

// ============================================================
// 模型选择（与聊天同口径：供应商目录 + 已检测模型名）
// ============================================================

async function syncStudioModel() {
  const token = ++studio.modelToken;
  const providerSelect = $("#studioProviderSelect");
  const modelSelect = $("#studioModelSelect");
  if (!providerSelect || !modelSelect) return;
  const profiles = state.bootstrap?.model_profiles || state.bootstrap?.providers || [];
  const key = [studio.providerKey, providerSelect.value, $("#modelSelect")?.value,
    state.bootstrap?.default_model_key, profiles[0]?.model_key]
    .find((value) => value && profiles.some((profile) => profile.model_key === value)) || "";
  providerSelect.replaceChildren(...profiles.map((profile) => {
    const option = document.createElement("option");
    option.value = profile.model_key;
    option.textContent = profile.name || profile.model_key;
    return option;
  }));
  providerSelect.value = key;
  if (studio.providerKey !== key) studio.modelName = "";
  studio.providerKey = key;
  if (!key) {
    studio.modelLoading = false;
    studio.modelOptionsKey = "";
    studio.modelName = "";
    modelSelect.disabled = false;
    modelSelect.replaceChildren();
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "请先在设置中添加模型";
    modelSelect.append(opt);
    return;
  }
  studio.modelLoading = true;
  modelSelect.disabled = true;
  modelSelect.replaceChildren();
  let models = [];
  try {
    models = await loadModelCatalog(key);
  } catch (error) {
    if (token !== studio.modelToken || providerSelect.value !== key) return;
    // Failed catalogs must remain retryable and must not expose old options.
    toast(`模型目录读取失败：${error.message}`);
  }
  if (token !== studio.modelToken || providerSelect.value !== key) return;
  studio.modelLoading = false;
  studio.modelOptionsKey = key;
  modelSelect.disabled = false;
  try {
    modelSelect.replaceChildren();
    (models || []).forEach((entry) => {
      const id = typeof entry === "object" ? (entry.id ?? entry.model ?? `${entry.name ?? ""}`) : String(entry);
      const clean = String(id || "").trim();
      if (!clean) return;
      const opt = document.createElement("option");
      opt.value = clean;
      opt.textContent = clean;
      modelSelect.append(opt);
    });
    if (studio.modelName && [...modelSelect.options].some((o) => o.value === studio.modelName)) {
      modelSelect.value = studio.modelName;
    } else if (modelSelect.options.length) {
      modelSelect.value = modelSelect.options[0].value;
    }
    studio.modelName = modelSelect.value || "";
  } catch (error) {
    modelSelect.replaceChildren();
    const opt = document.createElement("option");
    opt.value = studio.modelName || "";
    opt.textContent = studio.modelName ? `已保存：${studio.modelName}` : "模型目录读取失败";
    modelSelect.append(opt);
  }
}


// Shared rule editor: callers supply return callbacks; no cross-domain imports.
let ruleEditorReturn = null;
export function openStudioRuleEditor({ title = "我的提词规则", body = "", onSave = null, onCancel = null } = {}) {
  ruleEditorReturn = { onSave, onCancel };
  $("#studioRuleEditorName").value = title;
  $("#studioRuleEditorBody").value = body;
  $("#studioRuleEditorError").textContent = "";
  $("#studioRuleEditorDialog").showModal();
}
async function saveStudioRuleEditor() {
  const title = $("#studioRuleEditorName").value.trim();
  const body = $("#studioRuleEditorBody").value;
  if (!title || !body.trim()) { $("#studioRuleEditorError").textContent = "请填写规则名称和正文。"; return; }
  $("#studioRuleEditorSave").disabled = true;
  try {
    const result = await api("/api/studio/custom/import", { method: "POST", body: { filename: `${title}.txt`, content: body } });
    studio.customLoaded = false;
    const callback = ruleEditorReturn?.onSave;
    ruleEditorReturn = null; $("#studioRuleEditorDialog").close();
    await callback?.(result.item);
  } catch (error) { $("#studioRuleEditorError").textContent = `保存失败：${error.message}`; }
  finally { $("#studioRuleEditorSave").disabled = false; }
}

async function saveCustomEdit() {
  if (!studio.customId) return;
  const editor = $("#studioBodyEditor");
  const bodyText = String(editor?.value ?? "");
  if (!bodyText.trim()) { toast("正文不能为空"); return; }
  try {
    await api(`/api/studio/custom/${studio.customId}`, { method: "PATCH", body: { body: bodyText } });
    studio.customLoaded = false;
    const row = studio.customItems?.find((r) => r.id === studio.customId);
    if (row) row.body = bodyText;
    studio.body = bodyText;
    const preview = $("#studioBodyPreview");
    if (preview) preview.textContent = bodyText;
    toast("已保存修改");
    await loadCustomItems();
    renderStudioCategories();
  } catch (error) {
    toast(`保存失败：${error.message}`);
  }
}

async function deleteCustomEntry(itemId = studio.customId) {
  const id = String(itemId || "").trim();
  if (!id) return;
  const row = studio.customItems?.find((r) => r.id === id);
  const title = row?.title || "这条条目";
  if (!window.confirm(`删除「${title}」？这条操作不能撤回`)) return;
  const deletingSelected = studio.kind === "custom" && studio.customId === id;
  try {
    await api(`/api/studio/custom/${encodeURIComponent(id)}`, { method: "DELETE" });
    studio.customLoaded = false;
    if (deletingSelected) {
      studio.kind = "custom";
      studio.customId = "";
      studio.meta = null;
      studio.body = "";
    }
    await loadCustomItems();
    renderStudioCategories();
    if (deletingSelected) {
      renderStudioDetail();
      saveStudioSelection();
    }
    await renderStudioList();
    toast("已删除");
  } catch (error) {
    toast(`删除失败：${error.message}`);
  }
}

function exportCustomEntry() {
  if (!studio.customId) return;
  const row = studio.customItems?.find((r) => r.id === studio.customId);
  if (!row) return;
  const blob = new Blob([JSON.stringify(row, null, 1)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${row.id}.json`;
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function pickCustomImportFile() {
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".txt,.md,.json";
  input.style.display = "none";
  document.body.append(input);
  input.addEventListener("change", () => {
    void importCustomFile(input.files?.[0]);
    input.remove();
  });
  input.click();
}

async function importCustomFile(file) {
  if (!file) return;
  let text = "";
  try {
    text = await file.text();
  } catch (error) {
    toast(`读取文件失败：${error.message}`);
    return;
  }
  try {
    const { item } = await api("/api/studio/custom/import", {
      method: "POST",
      body: { filename: file.name, content: text },
    });
    studio.customLoaded = false;
    studio.kind = "custom";
    studio.customId = item.id;
    studio.meta = item;
    studio.body = item.body || "";
    await loadCustomItems();
    renderStudioCategories();
    renderStudioDetail();
    await renderStudioList();
    toast(`已导入「${item.title}」`);
  } catch (error) {
    toast(`导入失败：${error.message}`);
  }
}
// ============================================================
// 参考图片：Studio 自己的附件状态（上传 / 多图管理 / 视觉反推）
// 与聊天输入区 state.pendingFiles 完全隔离；文件先走 /api/uploads 落进受管目录，
// 任务里只保存结构化引用（path / thumb_path / name）与稳定顺序。
// ============================================================

function studioImageUrl(image) {
  const path = String(image?.thumb_path || image?.path || "");
  return path ? localFileUrl(path) : "";
}

function imageEntryFromRef(image, index) {
  return {
    key: `img-${Date.now()}-${index}-${Math.random().toString(36).slice(2, 7)}`,
    name: String(image?.name || `图片${index + 1}`),
    path: String(image?.path || ""),
    thumb_path: String(image?.thumb_path || ""),
    status: "done",
    progress: 100,
    error: "",
    file: null,
    previewUrl: studioImageUrl(image),
  };
}

function renderImagePreview() {
  const wrap = $("#studioImagePreview");
  if (!wrap) return;
  wrap.replaceChildren(...studio.images.map((image, index) => {
    const item = document.createElement("div");
    item.className = "studio-image-chip";
    const thumb = document.createElement("img");
    thumb.alt = `图${index + 1}`;
    thumb.src = studioImageUrl(image);
    thumb.loading = "lazy";
    const label = document.createElement("span");
    label.textContent = `图${index + 1}`;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "studio-image-remove";
    remove.dataset.studioImageRemove = String(index);
    remove.title = `移除图${index + 1}`;
    remove.setAttribute("aria-label", `移除图${index + 1}`);
    remove.textContent = "×";
    const preview = document.createElement("button");
    preview.type = "button";
    preview.className = "studio-ref-preview";
    preview.title = `预览并复制图${index + 1}`;
    preview.setAttribute("aria-label", preview.title);
    preview.dataset.largeUrl = image.path ? localFileUrl(image.path) : thumb.src;
    preview.append(thumb, label);
    item.append(preview, remove);
    return item;
  }));
  wrap.hidden = !studio.images.length;
  const visionBtn = $("#studioVisionAnalyze");
  if (visionBtn) {
    visionBtn.hidden = !studio.images.length;
    visionBtn.disabled = studio.visionBusy;
    visionBtn.textContent = studio.visionBusy ? "正在识别…" : "识别图片";
  }
  const status = $("#studioImageStatus");
  if (status) {
    if (studio.visionBusy) status.textContent = "正在逐图识别，请稍候；识别结果会写进「我的输入」，可继续编辑。";
    else if (studio.images.length) {
      status.textContent = `${studio.images.length} 张参考图片：生成时按图1…图${studio.images.length} 的顺序一起发送`;
      if (studio.visionSummary?.imageKey === studioImageKey(studio.images)) {
        status.textContent += `；${studio.visionSummary.text}`;
      }
    } else status.textContent = "";
  }
}

function removeStudioImage(index) {
  if (!Number.isInteger(index) || index < 0 || index >= studio.images.length) return;
  studio.images.splice(index, 1);
  renderImagePreview();
}

function discardStudioImageDialog() {
  studio.imageGeneration += 1;
  studio.imageOwner = null;
  studio.imageQueue = [];
  studio.imageUploading = false;
  const dialog = $("#studioImageDialog");
  if (dialog?.open) dialog.close();
}

function studioImageOwnerCurrent() {
  const owner = studio.imageOwner;
  return Boolean(owner && owner.sourceToken === studio.sourceToken && owner.viewToken === studio.viewToken
    && owner.source === studio.promptSource && (owner.target !== "followup" || owner.taskId === studio.activeTaskId));
}

function openStudioImageDialog(target = "generation") {
  discardStudioImageDialog();
  studio.imageTarget = target;
  studio.imageOwner = { source: studio.promptSource, sourceToken: studio.sourceToken,
    viewToken: studio.viewToken, target, taskId: studio.activeTaskId };
  studio.imageQueue = (target === "followup" ? studio.followupImages : studio.images).map((image, index) => imageEntryFromRef(image, index));
  renderImageQueue();
  const dialog = $("#studioImageDialog");
  if (dialog && typeof dialog.showModal === "function") dialog.showModal();
}

function updateStudioImageConfirm() {
  studio.imageUploading = studio.imageQueue.some((entry) => entry.status === "uploading");
  const button = $("#studioImageConfirm");
  if (!button) return;
  button.disabled = studio.imageUploading;
}

function renderImageQueue() {
  const wrap = $("#studioImageQueue");
  if (!wrap) return;
  wrap.replaceChildren(...studio.imageQueue.map((entry, index) => {
    const item = document.createElement("div");
    item.className = "studio-image-queue-row";
    item.dataset.studioImageKey = entry.key;
    const thumb = document.createElement("img");
    thumb.alt = `图${index + 1}`;
    thumb.loading = "lazy";
    if (entry.previewUrl) thumb.src = entry.previewUrl;
    const info = document.createElement("div");
    info.className = "studio-image-queue-info";
    const name = document.createElement("strong");
    name.textContent = `图${index + 1} · ${entry.name || "未命名图片"}`;
    const state = document.createElement("small");
    if (entry.status === "uploading") state.textContent = `上传中 ${entry.progress || 0}%`;
    else if (entry.status === "error") state.textContent = `上传失败：${entry.error || "原因未知"}`;
    else state.textContent = "已就绪";
    state.classList.toggle("error", entry.status === "error");
    info.append(name, state);
    item.append(thumb, info);
    if (entry.status === "error") {
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "control-button";
      retry.dataset.studioImageRetry = entry.key;
      retry.textContent = "重试";
      item.append(retry);
    }
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "studio-image-queue-remove";
    remove.dataset.studioImageQueueRemove = entry.key;
    remove.title = `移除图${index + 1}`;
    remove.setAttribute("aria-label", `移除图${index + 1}`);
    remove.textContent = "×";
    item.append(remove);
    return item;
  }));
  updateStudioImageConfirm();
}

async function addStudioImageFiles(files) {
  if (!studioImageOwnerCurrent()) return;
  const generation = studio.imageGeneration;
  const list = [...(files || [])];
  if (!list.length) return;
  const room = STUDIO_IMAGE_MAX - studio.imageQueue.length;
  if (room <= 0) {
    toast(`最多只能加 ${STUDIO_IMAGE_MAX} 张图片`);
    return;
  }
  const accepted = [];
  let totalBytes = studio.imageQueue.reduce((sum, entry) => sum + (entry.file?.size || 0), 0);
  for (const file of list) {
    const type = String(file.type || "").toLowerCase();
    if (!STUDIO_IMAGE_ACCEPT.has(type)) {
      toast(`「${file.name}」不是支持的图片格式，已跳过`);
      continue;
    }
    if (file.size > STUDIO_IMAGE_MAX_BYTES) {
      toast(`「${file.name}」超过 20MB，已跳过`);
      continue;
    }
    if (totalBytes + file.size > STUDIO_IMAGE_TOTAL_BYTES) {
      toast(`图片总大小超过 60MB，「${file.name}」已跳过`);
      continue;
    }
    totalBytes += file.size;
    accepted.push(file);
  }
  if (!accepted.length) return;
  const take = accepted.slice(0, room);
  if (accepted.length > room) toast(`最多 ${STUDIO_IMAGE_MAX} 张，已只加入前 ${room} 张`);
  const entries = take.map((file, index) => ({
    key: `img-${Date.now()}-${studio.imageQueue.length + index}-${Math.random().toString(36).slice(2, 7)}`,
    name: file.name,
    path: "",
    thumb_path: "",
    status: "uploading",
    progress: 0,
    error: "",
    file,
    previewUrl: "",
  }));
  studio.imageQueue.push(...entries);
  renderImageQueue();
  // 串行上传：逐张进度/失败状态更清楚，也不打满连接。
  for (const entry of entries) {
    if (generation !== studio.imageGeneration || !studioImageOwnerCurrent()) return;
    if (studio.imageQueue.includes(entry)) await uploadStudioImage(entry);
  }
}

function uploadStudioImage(entry) {
  if (!studioImageOwnerCurrent() || !studio.imageQueue.includes(entry)) return Promise.resolve();
  const generation = studio.imageGeneration;
  const attempt = entry.uploadAttempt = (entry.uploadAttempt || 0) + 1;
  const current = () => generation === studio.imageGeneration && entry.uploadAttempt === attempt
    && studioImageOwnerCurrent() && studio.imageQueue.includes(entry);
  if (!entry?.file) {
    toast("这张图片需要重新选择后才能上传");
    return Promise.resolve();
  }
  entry.status = "uploading";
  entry.progress = 0;
  entry.error = "";
  renderImageQueue();
  return new Promise((resolve) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/uploads");
    if (state.token) xhr.setRequestHeader("Authorization", `Bearer ${state.token}`);
    xhr.upload.onprogress = (event) => {
      if (!event.lengthComputable || !current()) return;
      entry.progress = Math.round((event.loaded / event.total) * 100);
      const row = document.querySelector(`[data-studio-image-key="${entry.key}"] small`);
      if (row && entry.status === "uploading") row.textContent = `上传中 ${entry.progress}%`;
    };
    xhr.onload = () => {
      if (!current()) { resolve(); return; }
      let payload = {};
      try { payload = JSON.parse(xhr.responseText || "{}"); } catch (_) { /* 非 JSON 错误体 */ }
      if (xhr.status >= 200 && xhr.status < 300 && payload.path) {
        entry.path = String(payload.path);
        entry.thumb_path = String(payload.thumb_path || "");
        entry.name = String(payload.name || entry.name);
        entry.status = "done";
        entry.progress = 100;
        entry.previewUrl = studioImageUrl(entry);
      } else {
        entry.status = "error";
        entry.error = String(payload.error || `HTTP ${xhr.status}`);
      }
      renderImageQueue();
      resolve();
    };
    xhr.onerror = () => {
      if (!current()) { resolve(); return; }
      entry.status = "error";
      entry.error = "网络错误";
      renderImageQueue();
      resolve();
    };
    xhr.onabort = () => {
      if (!current()) { resolve(); return; }
      entry.status = "error";
      entry.error = "上传已取消";
      renderImageQueue();
      resolve();
    };
    const form = new FormData();
    form.append("file", entry.file, entry.name);
    xhr.send(form);
  });
}

function confirmStudioImages() {
  if (!studioImageOwnerCurrent()) { discardStudioImageDialog(); return; }
  if (studio.imageQueue.some((entry) => entry.status === "uploading")) {
    toast("还有图片正在上传，请稍候");
    return;
  }
  const done = studio.imageQueue.filter((entry) => entry.status === "done" && entry.path);
  const images = done.map((entry) => ({
    path: entry.path,
    thumb_path: entry.thumb_path || "",
    name: entry.name || "",
  }));
  if (studio.imageTarget === "followup") {
    studio.followupImages = images;
    $("#studioFollowupImageCount").textContent = images.length ? `已选 ${images.length} 张` : "";
  } else {
    studio.images = images;
    renderImagePreview();
  }
  const target = studio.imageTarget;
  discardStudioImageDialog();
  setStudioPane(target === "followup" ? "result" : "form");
}

function visionFailureDetails(result) {
  const rows = Array.isArray(result?.images) ? result.images : [];
  return rows.filter((row) => row?.error).map((row) => `图${row.index}：${row.error}`).join("；");
}

function studioImageKey(images) {
  return JSON.stringify(images.map((image) => [image.path, image.name || ""]));
}

function studioVisionContext() {
  return {
    sourceToken: studio.sourceToken,
    viewToken: studio.viewToken,
    detailToken: studio.detailToken,
    templateKey: JSON.stringify([studio.kind, studio.itemId, studio.customId]),
    modelKey: $("#studioProviderSelect")?.value || "",
    modelName: $("#studioModelSelect")?.value || "",
    imageKey: studioImageKey(studio.images),
    page: studio.page,
    open: studio.open,
  };
}

async function analyzeStudioImages() {
  if (studio.visionBusy) return;
  if (!studio.images.length) {
    toast("先上传图片再识别");
    return;
  }
  const images = studio.images.map((image) => ({ ...image }));
  const requestContext = studioVisionContext();
  const imageKey = requestContext.imageKey;
  studio.visionBusy = true;
  studio.visionSummary = null;
  renderImagePreview();
  try {
    const result = await api("/api/studio/vision", {
      method: "POST",
      body: {
        images: images.map((image) => ({
          path: image.path,
          thumb_path: image.thumb_path || "",
          name: image.name || "",
        })),
        // 优先用参数里当前选中的模型识别；识别不了由后端回落到设置里的视觉 API。
        model_key: requestContext.modelKey,
        model_name: requestContext.modelName,
      },
    });
    const current = studioVisionContext();
    // 图片、模板及模型共同确定本次识别用途；旧响应不能写入新选择或抢回视图。
    if (requestContext.open !== current.open || requestContext.page !== current.page
        || requestContext.sourceToken !== current.sourceToken || requestContext.viewToken !== current.viewToken) return;
    if (imageKey !== current.imageKey) {
      toast("参考图片已更换，本次识别结果未写入；请重新识别当前图片");
      return;
    }
    if (requestContext.detailToken !== current.detailToken || requestContext.templateKey !== current.templateKey) {
      toast("模板已切换，本次识别结果未写入；请重新识别");
      return;
    }
    if (requestContext.modelKey !== current.modelKey || requestContext.modelName !== current.modelName) {
      toast("识别模型已更换，本次识别结果未写入；请重新识别");
      return;
    }
    const text = String(result?.text || "").trim();
    if (!text) throw new Error("视觉模型没有返回可用的描述");
    appendVisionResult(text);
    const analyzed = Number(result?.analyzed || 0);
    const failed = Number(result?.failed || 0);
    const fallback = Number(result?.fallback_used || 0);
    const note = String(result?.selected_note || "").trim();
    const requestedModel = requestContext.modelName || requestContext.modelKey;
    const sources = [];
    if (requestedModel) sources.push(`发起模型 ${requestedModel}${analyzed > fallback ? `：${analyzed - fallback} 张` : ""}`);
    if (fallback) sources.push(`视觉 API：${fallback} 张`);
    studio.visionSummary = {
      imageKey,
      text: `已识别 ${analyzed}/${images.length} 张${failed ? `，${failed} 张失败` : ""}（${sources.join("；")}），描述已写入「我的输入」`,
    };
    const parts = [];
    if (failed) parts.push(`${result.analyzed} 张识别成功，${failed} 张失败：${visionFailureDetails(result) || "原因未知"}`);
    else parts.push("图片识别完成，逐图描述已写进「我的输入」，可继续编辑");
    if (fallback) parts.push(`${fallback} 张改用设置里的视觉 API`);
    if (note) parts.push(note);
    toast(parts.join("；"));
  } catch (error) {
    const current = studioVisionContext();
    if (requestContext.open !== current.open || requestContext.page !== current.page
        || requestContext.sourceToken !== current.sourceToken || requestContext.viewToken !== current.viewToken) return;
    const details = visionFailureDetails(error?.payload);
    toast(`图片识别失败：${error.message}${details ? `（${details}）` : ""}`);
  } finally {
    studio.visionBusy = false;
    renderImagePreview();
  }
}

function appendVisionResult(text) {
  const input = $("#studioUserRequest");
  if (!input) return;
  const current = String(input.value || "").trimEnd();
  const block = `【参考图片识别结果】\n${text}`;
  input.value = current ? `${current}\n\n${block}` : block;
  input.dispatchEvent(new Event("input", { bubbles: true }));
  setStudioPane("form");
  input.focus();
}

// ============================================================
// 生成任务：提交 / 订阅 / 取消 / 重试
// ============================================================

async function submitGenerate() {
  if (studio.submitBusy) return;
  if (studio.detailLoading || studio.modelLoading || studio.imageUploading) { toast("来源、模型或素材还在加载，请稍候"); return; }
  const skillMode = studio.promptSource === "skill";
  if (skillMode && !studio.skillIds.length) { toast("请选择至少一个 Skill"); return; }
  const userRequest = String($("#studioUserRequest")?.value || "").trim();
  const vars = { ...studio.varValues };
  // P1：用户正看着历史产出时，提交后留在历史列表，只把新任务同步进去——
  // 不把正在浏览的视图抢走。其它情况照常切到结果档显示新任务。
  const stayInHistory = studio.resultMode === "history";
  if (studio.kind === "builtin" && !studio.itemId && !userRequest) { toast("请选择条目或先写你的需求"); return; }
  const payload = {
    user_request: userRequest,
    system_prompt: $("#studioSystemPrompt")?.value || "",
    prompt_source: studio.promptSource,
    request_key: randomUuid(),
    vars: skillMode ? {} : vars,
    model_key: $("#studioProviderSelect")?.value || "",
    model_name: $("#studioModelSelect")?.value || "",
  };
  if (studio.images.length) {
    // 结构化图片引用（有序）：服务端再校验一次路径/格式/大小，runner 按同一顺序发多模态消息。
    payload.images = studio.images.map((image) => ({
      path: image.path,
      thumb_path: image.thumb_path || "",
      name: image.name || "",
    }));
  }
  if (skillMode) payload.skill_ids = [...studio.skillIds];
  if (!skillMode && studio.kind === "builtin" && studio.itemId) payload.item_id = studio.itemId;
  if (!skillMode && studio.kind === "custom" && studio.customId) payload.custom_id = studio.customId;
  if (!userRequest && !((skillMode || studio.meta) && studio.images.length)) { toast("先写你的需求再生成"); focusStudioInput(); return; }
  if (!skillMode && studio.kind === "builtin") {
    const declared = (studio.meta?.vars || []).map((v) => v.key);
    const unfilled = declared.filter((k) => !String(vars[k] ?? "").trim());
    if (unfilled.length && !userRequest) {
      // 未填变量且没有附加要求：可生成（未识别占位符按后端口径原样保留），但先提醒一次。
      const okless = window.confirm(`模板里还有 ${unfilled.length} 个变量没填：${unfilled.join("、")}。\n留空继续生成吗？（占位符会原样保留并提示）`);
      if (!okless) return;
    }
  }
  studio.submitBusy = true;
  $("#studioGenerate").disabled = true;
  const source = studio.promptSource;
  const viewToken = studio.viewToken;
  studio.refreshToken += 1;
  stopStudioPolling();
  const token = ++studio.taskToken;
  try {
    const { task, unresolved_vars } = await api("/api/studio/generate", { method: "POST", body: payload });
    if (studio.promptSource !== source || token !== studio.taskToken || viewToken !== studio.viewToken) {
      void refreshTasks();
      return;
    }
    if (Array.isArray(unresolved_vars) && unresolved_vars.length) {
      toast(`有 ${unresolved_vars.length} 个占位符没法识别，已原样保留：${unresolved_vars.slice(0, 3).join("、")}`);
    }
    discardStudioImageDialog();
    studio.activeTaskId = task.id;
    studio.eventCursor = 0;
    studio.streamText = "";
    studio.reasoningText = "";
    renderResultPanel(task);
    if (!stayInHistory) {
      setResultMode("result");
      setStudioPane("result");
    }
    startStudioPolling();
    // P1：提交后如果用户正看着历史产出，同步重绘（不清空输入、不切换视图之外的状态）。
    await refreshTasks({ syncHistory: true });
  } catch (error) {
    if (studio.promptSource !== source || token !== studio.taskToken || viewToken !== studio.viewToken) return;
    toast(`创建生成任务失败：${error.message}`);
    setStudioPane("form");
  } finally {
    studio.submitBusy = false;
    $("#studioGenerate").disabled = false;
  }
}

async function submitFollowup() {
  const sourceTask = studio.lastResult;
  if (studio.followupBusy || sourceTask?.status !== "done") return;
  if (studio.imageUploading) { toast("素材还在加载，请稍候"); return; }
  const field = $("#studioFollowupText");
  const text = field.value.trim();
  if (!text) { toast("先写追问内容"); field.focus(); return; }
  const source = studio.promptSource;
  const viewToken = studio.viewToken;
  const images = studio.followupImages.map((image) => ({ ...image }));
  let request;
  try { request = prepareContentFollowup(sourceTask.id, text, images); }
  catch (error) { toast(`追问请求保存失败，尚未发送：${error.message}`); return; }
  studio.refreshToken += 1;
  stopStudioPolling();
  const token = ++studio.taskToken;
  studio.followupBusy = true;
  $("#studioFollowupSend").disabled = true;
  try {
    const { task } = await api(`/api/studio/tasks/${sourceTask.id}/followup`, { method: "POST", body: request });
    if (source !== studio.promptSource || token !== studio.taskToken || viewToken !== studio.viewToken) {
      // The current view did not consume this receipt. Keep its key so returning
      // to that parent and retrying retrieves this child instead of creating one.
      void refreshTasks();
      return;
    }
    try { clearContentFollowup(sourceTask.id, request.request_key); }
    catch (error) { toast(`追问已提交，请求记录清理失败：${error.message}`); }
    if (field.value.trim() === text) field.value = "";
    if (studioImageKey(studio.followupImages) === studioImageKey(images)) studio.followupImages = [];
    discardStudioImageDialog();
    studio.activeTaskId = task.id;
    studio.eventCursor = 0;
    studio.streamText = "";
    studio.reasoningText = "";
    renderResultPanel(task);
    setResultMode("result");
    startStudioPolling();
    await refreshTasks();
  } catch (error) {
    if (source === studio.promptSource && token === studio.taskToken && viewToken === studio.viewToken) toast(`追问失败：${error.message}；重试将沿用同一请求标识`);
  }
  finally { studio.followupBusy = false; $("#studioFollowupSend").disabled = false; }
}

async function cancelStudioTask() {
  if (!studio.activeTaskId) return;
  try {
    await api(`/api/studio/tasks/${studio.activeTaskId}/cancel`, { method: "POST", body: {} });
    toast("已请求取消");
  } catch (error) {
    toast(`取消失败：${error.message}`);
  }
}

async function retryStudioTask(taskId) {
  const target = taskId || studio.activeTaskId;
  if (!target || studio.retryBusy) return;
  studio.retryBusy = true;
  const source = studio.promptSource;
  const viewToken = studio.viewToken;
  const token = ++studio.taskToken;
  studio.refreshToken += 1;
  stopStudioPolling();
  try {
    const { task } = await api(`/api/studio/tasks/${target}/retry`, { method: "POST", body: {} });
    if (token !== studio.taskToken || source !== studio.promptSource || viewToken !== studio.viewToken) {
      void refreshTasks();
      return;
    }
    discardStudioImageDialog();
    studio.activeTaskId = task.id;
    studio.eventCursor = 0;
    studio.streamText = "";
    studio.reasoningText = "";
    setResultMode("result");
    renderResultPanel(task);
    setStudioPane("result");
    startStudioPolling();
    await refreshTasks({ syncHistory: true });
    if (token === studio.taskToken && source === studio.promptSource && viewToken === studio.viewToken) toast("已重新排队");
  } catch (error) {
    if (token === studio.taskToken && source === studio.promptSource && viewToken === studio.viewToken) toast(`重试失败：${error.message}`);
  } finally { studio.retryBusy = false; }
}

function stopStudioPolling() {
  // 作废在途请求，包括关闭后重进同一个任务的旧响应。
  studio.pollGeneration += 1;
  studio.pollBusy = false;
  if (studio.pollTimer) {
    clearInterval(studio.pollTimer);
    studio.pollTimer = null;
  }
}

function startStudioPolling() {
  stopStudioPolling();
  studio.pollTimer = setInterval(() => void pollStudioEvents(), 1200);
  void pollStudioEvents();
}

async function pollStudioEvents() {
  const taskId = studio.activeTaskId;
  if (!taskId || !studio.open || studio.pollBusy) return;
  const generation = studio.pollGeneration;
  const taskToken = studio.taskToken;
  const isCurrent = () => studio.open && studio.activeTaskId === taskId
    && studio.pollGeneration === generation && studio.taskToken === taskToken;
  let terminal = false;
  studio.pollBusy = true;
  try {
    const { status } = await syncTaskEvents(taskId, studio.eventCursor, isCurrent);
    if (!isCurrent()) return;
    terminal = ["done", "cancelled", "failed", "interrupted"].includes(status);
    if (terminal) {
      const snapshot = await api(`/api/studio/tasks/${taskId}`);
      if (!isCurrent()) return;
      // 终态事件已读不代表快照一定可用；失败/滞后的快照下一轮继续取。
      if (!["done", "cancelled", "failed", "interrupted"].includes(snapshot.task?.status)) {
        const hint = $("#studioTaskHint");
        if (hint) hint.textContent = "任务已结束，正在读取最终结果…";
        return;
      }
      renderResultPanel(snapshot.task);
      stopStudioPolling();
      // 终态刷新同样同步历史列表（用户此刻可能正停在历史产出上）。
      await refreshTasks({ syncHistory: true });
    }
  } catch (error) {
    if (!isCurrent()) return;
    const hint = $("#studioTaskHint");
    if (hint) hint.textContent = terminal
      ? "任务已结束，正在重试读取结果…"
      : "任务状态暂时读取失败，正在重试…";
  } finally {
    if (studio.pollGeneration === generation) studio.pollBusy = false;
  }
}

async function syncTaskEvents(taskId, after, isCurrent) {
  const payload = await api(`/api/studio/tasks/${taskId}/events?after=${after}`);
  if (!isCurrent()) return { status: "" }; // 旧任务/旧轮询的响应，丢弃
  const nextCursor = payload.last_seq ?? after;
  for (const event of payload.events) {
    consumeStudioEvent(event);
  }
  studio.eventCursor = nextCursor;
  return { status: payload.status };
}

function consumeStudioEvent(event) {
  const kind = String(event.type || "");
  if (kind === "delta") {
    const content = String(event.content || "");
    if (!content) return;
    studio.streamText += content;
    updateResultStream(studio.streamText);
    updateReasoningChip();
    return;
  }
  if (kind === "reasoning_delta") {
    const content = String(event.content || "");
    if (!content) return;
    studio.reasoningText += content;
    updateReasoningChip();
    return;
  }
  if (kind === "status") {
    const hint = $("#studioTaskHint");
    if (hint && String(event.message || "")) hint.textContent = String(event.message);
    return;
  }
  if (kind === "usage") {
    const meta = $("#studioResultMeta");
    if (meta) {
      const usage = event.usage || {};
      const tokens = [];
      if (usage.input_tokens) tokens.push(`输入 ${usage.input_tokens}`);
      if (usage.output_tokens) tokens.push(`输出 ${usage.output_tokens}`);
      if (usage.cost) tokens.push(`费用 ${usage.cost}`);
      meta.textContent = tokens.join(" · ");
    }
    return;
  }
  // 终态事件交给 renderResultPanel（任务详情快照）处理。
}

function updateResultStream(text) {
  const panel = $("#studioResultStream");
  if (!panel) return;
  panel.textContent = text;
  panel.scrollTop = panel.scrollHeight;
  updateCopyResultButton(text);
}

// 一键复制按钮只在真有正文时出现。
// 「已复制」反馈只在**正文真的换了**时复位：任务轮询会反复走 updateResultStream，
// 每次都复位会把刚点出来的反馈瞬间打回「复制」。
let lastCopySource = "";
function updateCopyResultButton(text) {
  const btn = $("#studioCopyResult");
  if (!btn) return;
  const value = String(text || "");
  btn.hidden = !value.trim();
  if (value === lastCopySource) return;
  lastCopySource = value;
  btn.classList.remove("is-copied");
  const label = btn.querySelector("span");
  if (label) label.textContent = "复制";
}

async function copyStudioResult() {
  const text = String($("#studioResultStream")?.textContent || "").trim();
  const btn = $("#studioCopyResult");
  if (!text) {
    toast("还没有可复制的结果");
    return;
  }
  try {
    await copyText(text);
  } catch (error) {
    toast(`复制失败：${error.message}`);
    return;
  }
  if (!btn) return;
  const label = btn.querySelector("span");
  if (label) label.textContent = "已复制";
  btn.classList.add("is-copied");
  window.setTimeout(() => {
    if (label) label.textContent = "复制";
    btn.classList.remove("is-copied");
  }, 1400);
}

// 正文预览的取文口径：自定义模板处于可编辑态时以编辑框现值为准（用户眼前这份），
// 只读态复制预览文本——与「发送到分镜生图」的规则一致，两种态复制的都是当前正文。
function studioBodyText() {
  const editor = $("#studioBodyEditor");
  if (editor && !editor.hidden) return String(editor.value || "");
  return String($("#studioBodyPreview")?.textContent || "");
}

// summary 行内的复制按钮只在真有正文时出现（与结果区按钮同规则：没正文就不显示）。
function updateBodyCopyButton() {
  const btn = $("#studioBodyCopy");
  if (!btn) return;
  btn.hidden = !studioBodyText().trim();
}

async function copyStudioBody() {
  const text = studioBodyText().trim();
  const btn = $("#studioBodyCopy");
  if (!text) {
    toast("还没有可复制的正文");
    return;
  }
  try {
    await copyText(text);
  } catch (error) {
    toast(`复制失败：${error.message}`);
    return;
  }
  if (!btn) return;
  const label = btn.querySelector("span");
  if (label) label.textContent = "已复制";
  btn.classList.add("is-copied");
  window.setTimeout(() => {
    if (label) label.textContent = "复制";
    btn.classList.remove("is-copied");
  }, 1400);
}

function updateReasoningChip() {
  const hint = $("#studioTaskHint");
  if (!hint) return;
  if (studio.streamText) hint.textContent = `正在生成…（${studio.streamText.length} 字）`;
  else if (studio.reasoningText) hint.textContent = `思考中…（${studio.reasoningText.length} 字）`;
}

// 追问面板跟着「当前这条结果」走：换模板或换来源时收起（用户明确要求的收口），
// 重新点开一条完成的结果再出现。面板里的规则本来就取自结果自己的快照，不取当前表单。
function collapseStudioFollowup() {
  const panel = $("#studioFollowup");
  if (panel) panel.hidden = true;
}

function syncFollowupVisibility() {
  const panel = $("#studioFollowup");
  if (!panel) return;
  const task = studio.lastResult;
  panel.hidden = studio.resultMode === "history" || task?.status !== "done";
}

function renderResultPanel(task) {
  studio.lastResult = task;
  renderContentThread($("#studioThreadContext"), task);
  const input = task.input || {};
  syncFollowupVisibility();
  $("#studioThreadSummary").textContent = `${input.prompt_source === "skill" ? `Skill ${(input.skill_ids || []).length} 个` : "模板生成"} · ${input.model_name || "原任务模型"} · 追问沿用本次规则`;
  $("#studioFollowupImageCount").textContent = studio.followupImages.length ? `已选 ${studio.followupImages.length} 张` : "";
  const panel = $("#studioResultStream");
  const hint = $("#studioTaskHint");
  if (!panel) return;
  const running = task.status === "running" || task.status === "queued";
  const text = task.result || task.result_partial || "";
  if (text) {
    // 终态任务也要显示 result_partial（取消/中断保留已产出部分），
    // 不能因为「不是 done」就把一个旧任务的正文继续留在面板里。
    updateResultStream(text);
    if (task.status === "done") studio.streamText = text;
  } else if (running) {
    updateResultStream(studio.streamText || "");
  } else if (task.status === "done") {
    updateResultStream("（本任务没有可显示的结果）");
    studio.streamText = "";
  } else {
    updateResultStream("");
    studio.streamText = "";
  }
  if (hint) {
    const map = {
      queued: "排队中…",
      running: "正在生成…",
      done: "生成完成",
      cancelled: "已取消（保留已生成的部分）",
      failed: `生成失败：${task.error || "原因未知"}`,
      interrupted: "已中断（服务重启前）",
    };
    hint.textContent = map[task.status] || "";
    hint.dataset.status = String(task.status || "");
  }
  const cancelBtn = $("#studioCancelTask");
  const retryBtn = $("#studioRetryTask");
  const handoffBtn = $("#studioHandoff");
  const locateBtn = $("#studioLocateResult");
  if (cancelBtn) cancelBtn.hidden = !running;
  if (retryBtn) retryBtn.hidden = !["failed", "cancelled", "interrupted"].includes(task.status);
  if (handoffBtn) handoffBtn.hidden = task.status !== "done" || !task.result;
  syncResultMenu();
  if (locateBtn) {
    const input = task.input || {};
    locateBtn.hidden = !(input.item_id || input.custom_id);
  }
  const meta = $("#studioResultMeta");
  if (meta) {
    const usage = task.usage || {};
    const tokens = [];
    if (usage.input_tokens) tokens.push(`输入 ${usage.input_tokens}`);
    if (usage.output_tokens) tokens.push(`输出 ${usage.output_tokens}`);
    if (usage.cost) tokens.push(`费用 ${usage.cost}`);
    meta.textContent = tokens.join(" · ");
  }
  if (task.handoff && task.handoff.conversation_id) {
    const chip = $("#studioHandoffChip");
    if (chip) chip.textContent = "已交接";
  }
}

// 「⋯」当前只有「发送到对话」一项：它在失败/取消/进行中都会被隐藏，菜单就只剩一个
// 空的白框，展开后正好盖住下面的失败原因（用户看到「点了什么都看不见」）。
// 没有可点项时把整枚菜单收掉并合上；将来加条目时这里按实际可见项判断，不用改调用方。
function syncResultMenu() {
  const menu = document.querySelector(".studio-result-menu");
  if (!menu) return;
  const items = Array.from(menu.querySelectorAll(".wb-media-menu-panel .control-button"));
  const hasItems = items.some((item) => !item.hidden);
  menu.hidden = !hasItems;
  if (!hasItems) menu.open = false;
}

// ============================================================
// 任务历史：最近 3 条 chips + 侧栏「历史产出」完整列表（同一批数据）
// ============================================================

async function refreshTasks({ syncHistory = false } = {}) {
  const token = ++studio.tasksToken;
  try {
    const { tasks } = await api(STUDIO_TASKS_URL);
    if (token !== studio.tasksToken) return;
    studio.tasks = Array.isArray(tasks) ? tasks : [];
    renderSkillHistory();
    studio.tasksLoaded = true;
    studio.tasksError = "";
    if (["error", "loading"].includes(studio.historyState)) studio.historyState = "ready";
  } catch (error) {
    if (token !== studio.tasksToken) return;
    studio.tasksError = String(error.message || error);
  }
  renderRecentTasks();
  // 后台轮询/任务完成只更新标题区捷径与缓存，不覆盖用户正在浏览的历史列表；
  // 只有显式刷新（进入工作台、提交、重试）才同步列表。
  if (syncHistory && studio.resultMode === "history") renderHistoryList();
}

// 任务来源：列表接口把 prompt_source 提升到顶层，单任务仍在 input 里；旧任务按模板处理。
function taskPromptSource(task) {
  const source = task?.prompt_source || task?.input?.prompt_source;
  return source === "skill" ? "skill" : "template";
}

// 结果栏（最近任务 / 历史产出）只列当前分页的来源：点条目不会再把人从模板页带到 Skill 页。
// 两页各自保留草稿、当前结果和追问，列表跟着分页走，「点哪条就在哪页看」才成立。
function currentSourceTasks() {
  return (studio.tasks || []).filter((task) => taskPromptSource(task) === studio.promptSource);
}

function taskTitle(task) {
  const title = String(task.title || "").trim();
  if (title) return title;
  const body = String(task.result || task.result_partial || "").trim();
  if (body) return body.slice(0, 30);
  return "未命名任务";
}

function taskStatusLabel(status) {
  return TASK_STATUS_LABELS[String(status || "")] || workbenchStatusLabel(status);
}

function taskOrigin(task) {
  const module = String(task.module || "").trim();
  // 功能页改名后由 module 决定显示名：novel→拆书匠、writer→织书台、labeler→贴签匠。
  // 历史任务 input 里的 origin_label 可能还是旧名（「创作场」「打标器」），
  // 展示层统一按 module 映射，记录本身不重写。
  if (module === "novel") return "拆书匠";
  if (module === "writer") return "织书台";
  if (module === "labeler") return "贴签匠";
  const label = String(task.origin_label || "").trim();
  if (label) return label;
  // 「全部」是分类导航的汇总项，不是任务的真实来源；module 缺失时不能回退到它。
  const hit = module ? MODULE_TABS.find((m) => m.key === module) : null;
  if (hit) return hit.label;
  return "来源未记录";
}

function formatTaskTime(value) {
  const ms = Number(value);
  if (!Number.isFinite(ms) || ms <= 0) return "时间未记录";
  const date = new Date(ms);
  if (Number.isNaN(date.getTime())) return "时间未记录";
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

// 最近任务芯片用相对时间：一眼看出哪条是刚生成的（精确时间仍挂在 title 上）。
function formatTaskRelative(value) {
  const ms = Number(value);
  if (!Number.isFinite(ms) || ms <= 0) return "时间未记录";
  const delta = Math.max(0, Date.now() - ms);
  if (delta < 60_000) return "刚刚";
  if (delta < 3_600_000) return `${Math.floor(delta / 60_000)} 分钟前`;
  if (delta < 86_400_000) return `${Math.floor(delta / 3_600_000)} 小时前`;
  if (delta < 172_800_000) return "昨天";
  const date = new Date(ms);
  if (Number.isNaN(date.getTime())) return "时间未记录";
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

const TASK_STATUS_ICON_PATHS = {
  queued: '<circle cx="12" cy="12" r="8"></circle><path d="M12 7v5l3 2"></path>',
  running: '<circle cx="12" cy="12" r="8" opacity=".25"></circle><path d="M12 4a8 8 0 0 1 8 8"></path>',
  done: '<path d="M20 6L9 17l-5-5"></path>',
  failed: '<path d="M12 3l9 16H3z"></path><path d="M12 9v4M12 16h.01"></path>',
  cancelled: '<circle cx="12" cy="12" r="8"></circle><path d="M7 7l10 10"></path>',
  interrupted: '<circle cx="12" cy="12" r="8"></circle><path d="M10 9v6M14 9v6"></path>',
};

// 状态图标是「能不能一眼区分运行中/已完成」的主入口，不能只靠一行小字。
function taskStatusIcon(status) {
  const key = TASK_STATUS_ICON_PATHS[String(status)] ? String(status) : "interrupted";
  const icon = document.createElement("span");
  icon.className = `studio-task-icon status-${key}`;
  icon.setAttribute("aria-hidden", "true");
  icon.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${TASK_STATUS_ICON_PATHS[key]}</svg>`;
  return icon;
}

// 结果栏标题区：最近任务捷径，固定最多 3 条；历史列表打开时隐藏，避免重复导航。
function renderRecentTasks() {
  const wrap = $("#studioTaskHistory");
  if (!wrap) return;
  if (studio.resultMode === "history") {
    wrap.replaceChildren();
    wrap.hidden = true;
    return;
  }
  const recent = [...currentSourceTasks()]
    .sort((a, b) => Number(b.created_at || 0) - Number(a.created_at || 0))
    .slice(0, RECENT_TASK_LIMIT);
  if (!recent.length) {
    wrap.replaceChildren();
    wrap.hidden = true;
    return;
  }
  wrap.hidden = false;
  const heading = document.createElement("div");
  heading.className = "studio-task-history-label";
  const headingText = document.createElement("span");
  headingText.textContent = "最近任务";
  const headingHint = document.createElement("small");
  headingHint.textContent = "点击查看";
  heading.append(headingText, headingHint);
  wrap.replaceChildren(heading, ...recent.map((task) => {
    const button = document.createElement("button");
    button.type = "button";
    const active = task.id === studio.activeTaskId;
    button.className = `studio-task-row${active ? " active" : ""}`;
    button.dataset.studioTask = task.id;
    button.title = `点击查看：${taskTitle(task)} · ${taskStatusLabel(task.status)} · ${formatTaskTime(task.created_at)}`;
    button.setAttribute("aria-label", button.title);
    const text = document.createElement("span");
    text.className = "studio-task-text";
    const name = document.createElement("b");
    name.textContent = taskTitle(task);
    const meta = document.createElement("small");
    const status = document.createElement("em");
    status.textContent = taskStatusLabel(task.status);
    const time = document.createElement("span");
    time.textContent = formatTaskRelative(task.created_at);
    meta.append(status, time);
    text.append(name, meta);
    const open = document.createElement("span");
    open.className = "studio-task-open";
    open.setAttribute("aria-hidden", "true");
    open.textContent = "›";
    button.append(taskStatusIcon(task.status), text, open);
    return button;
  }));
}

function setResultMode(mode) {
  const next = RESULT_MODES.includes(mode) ? mode : "result";
  const changed = studio.resultMode !== next;
  studio.resultMode = next;
  const history = next === "history";
  const historyList = $("#studioHistoryList");
  const stream = $("#studioResultStream");
  const body = document.querySelector(".studio-result-body");
  const copyBtn = $("#studioCopyResult");
  const actions = document.querySelector(".studio-result-actions");
  const title = $("#studioResultTitle");
  const range = $("#studioHistoryRange");
  const meta = $("#studioResultMeta");
  const backBtn = $("#studioBackToResult");
  if (historyList) historyList.hidden = !history;
  if (stream) stream.hidden = history;
  // 正文容器与复制按钮一起退场：历史产出态没有"当前结果"可复制，
  // 留着 flex:1 的容器还会把历史列表挤成半高。
  if (body) body.hidden = history;
  if (copyBtn) copyBtn.hidden = history || !String(stream?.textContent || "").trim();
  if (actions) actions.hidden = history;
  syncFollowupVisibility();
  $("#studioThreadContext").hidden = history || !$("#studioThreadContext").childElementCount;
  if (meta) meta.hidden = history;
  if (backBtn) backBtn.hidden = !history;
  if (range) {
    range.hidden = !history;
    range.textContent = HISTORY_RANGE_HINT;
  }
  if (title) title.textContent = history ? "历史产出" : "生成结果";
  // 离开历史态时退出编辑模式：多选状态不能带到「生成结果」里。
  if (!history) {
    studio.historyEditing = false;
    studio.historySelected = [];
  }
  syncHistoryEditUi();
  renderRecentTasks();
  if (history && changed) renderHistoryList();
}

function renderHistoryList() {
  const wrap = $("#studioHistoryList");
  if (!wrap) return;
  syncHistoryEditUi();
  if (studio.historyState === "loading") {
    wrap.replaceChildren(historyNotice("正在读取历史产出…"));
    return;
  }
  const tasks = currentSourceTasks();
  const nodes = [];
  if (studio.historyState === "error") {
    nodes.push(historyErrorPanel(tasks.length));
    if (!tasks.length) {
      wrap.replaceChildren(...nodes);
      return;
    }
  }
  if (!tasks.length) {
    nodes.push(emptyListPanel("本页还没有历史产出", "回到参数档写下你的需求，生成结果会留在这里。"));
    wrap.replaceChildren(...nodes);
    return;
  }
  nodes.push(...tasks.map(historyRow));
  wrap.replaceChildren(...nodes);
}

function historyNotice(text) {
  const p = document.createElement("p");
  p.className = "studio-history-notice";
  p.textContent = text;
  return p;
}

function historyErrorPanel(taskCount) {
  const panel = document.createElement("div");
  panel.className = "studio-history-error";
  const strong = document.createElement("strong");
  strong.textContent = "历史产出一时读取失败";
  const detail = document.createElement("small");
  detail.textContent = taskCount
    ? `${studio.tasksError || "请求失败"}。下面显示的是上次读取的结果，可能不是最新。`
    : (studio.tasksError || "请求失败。");
  const retry = document.createElement("button");
  retry.type = "button";
  retry.className = "control-button";
  retry.dataset.studioHistoryRetry = "1";
  retry.textContent = "重新读取";
  panel.append(strong, document.createElement("br"), detail, document.createElement("br"), retry);
  return panel;
}

function historyRow(task) {
  const editing = Boolean(studio.historyEditing);
  const selected = editing && studio.historySelected.includes(task.id);
  const active = ["queued", "running"].includes(String(task.status || ""));
  const row = document.createElement(editing ? "label" : "button");
  if (editing) {
    // 编辑态用 label + 真复选框：点整行即切换勾选，键盘与读屏也能用。
    row.className = `studio-history-row is-editing${selected ? " is-selected" : ""}${active ? " is-locked" : ""}`;
    row.dataset.studioSelectRow = task.id;
    const box = document.createElement("input");
    box.type = "checkbox";
    box.className = "studio-history-check";
    box.dataset.studioSelectBox = task.id;
    box.checked = selected;
    box.disabled = active;
    box.setAttribute("aria-label", `选择任务：${taskTitle(task)}`);
    const body = document.createElement("span");
    body.className = "studio-history-row-body";
    body.append(historyRowContent(task, active));
    row.append(box, body);
    return row;
  }
  row.type = "button";
  row.className = "studio-history-row";
  row.dataset.studioTask = task.id;
  row.append(historyRowContent(task, false));
  return row;
}

function historyRowContent(task, active) {
  const fragment = document.createDocumentFragment();
  const title = document.createElement("span");
  title.className = "studio-history-title";
  title.textContent = taskTitle(task);
  title.title = taskTitle(task);
  const metaLine = document.createElement("span");
  metaLine.className = "studio-history-meta";
  const parts = [taskStatusLabel(task.status), formatTaskTime(task.created_at), taskOrigin(task)];
  if (active) parts.push("进行中，取消后才能删除");
  parts.forEach((part) => {
    const item = document.createElement("em");
    item.textContent = part;
    metaLine.append(item);
  });
  fragment.append(title, metaLine);
  return fragment;
}

// ---- 历史产出编辑模式（多选删除）----

function selectableHistoryTasks() {
  // 只在本页列出的条目里全选/勾选：另一分页的任务不显示，也不能被这里的「全选」带走。
  return currentSourceTasks().filter(
    (task) => !["queued", "running"].includes(String(task.status || "")),
  );
}

function syncHistoryEditUi() {
  const editing = Boolean(studio.historyEditing) && studio.resultMode === "history";
  const editBtn = $("#studioHistoryEdit");
  if (editBtn) {
    editBtn.hidden = studio.resultMode !== "history";
    editBtn.textContent = studio.historyEditing ? "完成" : "编辑";
    editBtn.classList.toggle("is-active", Boolean(studio.historyEditing));
  }
  const bar = $("#studioHistoryEditBar");
  if (bar) bar.hidden = !editing;
  // 选中集合随列表收敛：被删/已结束状态变化后不留幽灵 id。
  const known = new Set(selectableHistoryTasks().map((task) => task.id));
  studio.historySelected = (studio.historySelected || []).filter((id) => known.has(id));
  const count = studio.historySelected.length;
  const counter = $("#studioHistorySelected");
  if (counter) counter.textContent = `已选 ${count} 项`;
  const delBtn = $("#studioHistoryDelete");
  if (delBtn) {
    delBtn.disabled = !count || studio.historyBusy;
    delBtn.textContent = studio.historyBusy ? "删除中…" : `删除选中${count ? `（${count}）` : ""}`;
  }
  const all = $("#studioHistorySelectAll");
  if (all) {
    const total = selectableHistoryTasks().length;
    all.checked = total > 0 && count === total;
    all.indeterminate = count > 0 && count < total;
    all.disabled = total === 0;
  }
}

function toggleHistoryEditing() {
  if (studio.resultMode !== "history") return;
  studio.historyEditing = !studio.historyEditing;
  studio.historySelected = [];
  renderHistoryList();
}

function setHistorySelection(taskId, checked) {
  const id = String(taskId || "");
  if (!id) return;
  const next = new Set(studio.historySelected);
  if (checked) next.add(id);
  else next.delete(id);
  studio.historySelected = [...next];
  // 只更新受影响的那一行，避免整列表重画打断勾选手感。
  const box = document.querySelector(`[data-studio-select-box="${selectorEscape(id)}"]`);
  const row = box ? box.closest(".studio-history-row") : null;
  if (row) row.classList.toggle("is-selected", checked);
  syncHistoryEditUi();
}

function setAllHistorySelected(checked) {
  studio.historySelected = checked ? selectableHistoryTasks().map((task) => task.id) : [];
  renderHistoryList();
}

async function deleteSelectedHistory() {
  const ids = [...(studio.historySelected || [])];
  if (!ids.length || studio.historyBusy) return;
  if (!confirm(`删除选中的 ${ids.length} 条历史产出？\n只删除任务记录，已生成的内容文件不受影响。`)) return;
  studio.historyBusy = true;
  syncHistoryEditUi();
  try {
    const result = await api("/api/studio/tasks", { method: "DELETE", body: { ids } });
    const deleted = Number(result.deleted || 0);
    const skipped = Array.isArray(result.skipped) ? result.skipped.length : 0;
    toast(skipped ? `已删除 ${deleted} 条，跳过 ${skipped} 条（不存在或仍在运行）` : `已删除 ${deleted} 条历史产出`);
    studio.historySelected = [];
    if (deleted) {
      // 正在看的结果被删掉时退回空态，避免右边还挂着一条已不存在的任务。
      if (studio.activeTaskId && ids.includes(studio.activeTaskId)) {
        studio.activeTaskId = "";
        studio.streamText = "";
        updateResultStream("");
      }
    }
    await refreshTasks({ syncHistory: true });
  } catch (error) {
    toast(`删除失败：${error.message}`);
  } finally {
    studio.historyBusy = false;
    renderHistoryList();
  }
}

async function openHistoryList() {
  openStudioView();
  setResultMode("history");
  setStudioPane("result");
  if (!sidebarDesktop()) closeSidebar();
  const token = ++studio.historyToken;
  const tasksToken = ++studio.tasksToken;
  studio.refreshToken += 1;
  studio.taskToken += 1;
  // 已有缓存时不先清空列表（避免闪空）；只有首次读取才显示「正在读取」。
  studio.historyState = studio.tasksLoaded ? "ready" : "loading";
  renderHistoryList();
  try {
    const { tasks } = await api(STUDIO_TASKS_URL);
    if (token !== studio.historyToken || tasksToken !== studio.tasksToken) return;
    studio.tasks = Array.isArray(tasks) ? tasks : [];
    renderSkillHistory();
    studio.tasksLoaded = true;
    studio.tasksError = "";
    studio.historyState = "ready";
  } catch (error) {
    if (token !== studio.historyToken || tasksToken !== studio.tasksToken) return;
    studio.tasksError = String(error.message || error);
    studio.historyState = "error";
  }
  renderRecentTasks();
  renderHistoryList();
}

async function pickStudioTask(taskId) {
  let token = ++studio.taskToken;
  const viewToken = studio.viewToken;
  studio.refreshToken += 1;
  stopStudioPolling();
  discardStudioImageDialog();
  try {
    const { task } = await api(`/api/studio/tasks/${taskId}`);
    if (token !== studio.taskToken || viewToken !== studio.viewToken) return;
    discardStudioImageDialog();
    const source = taskPromptSource(task);
    if (source !== studio.promptSource) {
      // Source changes are synchronous. No awaited work may acquire a fresh
      // token and impersonate a selection the user made later.
      setPromptSource(source, { reconcile: false, restoreSelection: false });
      token = studio.taskToken;
    }
    studio.followupImages = [];
    $("#studioFollowupText").value = "";
    try {
      const pending = getContentFollowup(taskId);
      if (pending) {
        $("#studioFollowupText").value = pending.user_request;
        studio.followupImages = pending.images.map((image) => ({ ...image }));
      }
    } catch (error) { toast(`追问草稿读取失败：${error.message}`); }
    studio.activeTaskId = taskId;
    studio.eventCursor = 0;
    studio.streamText = "";
    studio.reasoningText = "";
    setResultMode("result");
    renderResultPanel(task);
    setStudioPane("result");
    const running = task.status === "queued" || task.status === "running";
    if (running) {
      startStudioPolling();
    } else {
      stopStudioPolling();
    }
  } catch (error) {
    if (token !== studio.taskToken) return;
    toast(`任务读取失败：${error.message}`);
  }
}

// ============================================================
// 从当前条目 / 生成结果定位到模板库（切分类、清搜索、滚动 + 短暂高亮）
// ============================================================

function selectorEscape(value) {
  const text = String(value || "");
  if (typeof CSS !== "undefined" && typeof CSS.escape === "function") return CSS.escape(text);
  return text.replace(/["\\]/g, "\\$&");
}

async function locateStudioEntry(kind, id, module, { revealList = false } = {}) {
  if (studio.promptSource !== "template") setPromptSource("template", { reconcile: false, restoreSelection: false });
  const sourceToken = studio.sourceToken;
  const viewToken = studio.viewToken;
  let taskToken = ++studio.taskToken;
  const current = () => sourceToken === studio.sourceToken && viewToken === studio.viewToken && taskToken === studio.taskToken;
  const targetKind = kind === "custom" ? "custom" : "builtin";
  const targetId = String(id || "");
  if (!targetId) {
    toast("当前内容没有关联模板");
    return;
  }
  const targetModule = targetKind === "custom" ? "custom" : String(module || "");
  let filtersChanged = false;
  const sameSelection = studio.kind === targetKind
    && (targetKind === "custom" ? studio.customId === targetId : studio.itemId === targetId);
  if (studio.module !== targetModule) {
    studio.module = targetModule;
    if (!sameSelection) {
      studio.kind = targetModule === "custom" ? "custom" : "free";
      studio.itemId = "";
      studio.customId = "";
      studio.meta = null;
      studio.body = "";
      studio.detailToken += 1;
      renderStudioDetail();
    }
    filtersChanged = true;
  }
  if (studio.query) {
    studio.query = "";
    const search = $("#studioSearch");
    if (search) search.value = "";
    filtersChanged = true;
  }
  setResultMode("result");
  renderStudioCategories();
  if (targetKind === "custom") await loadCustomItems();
  if (!current()) return;
  await renderStudioList();
  if (!current()) return;
  const selector = `#studioList [data-studio-pick="${selectorEscape(targetId)}"][data-studio-kind="${targetKind}"]`;
  let row = document.querySelector(selector);
  if (!row) {
    toast(targetKind === "custom" ? "这条自定义条目已不存在，可能已被删除" : "这条模板已不存在，可能已被删除");
    return;
  }
  // 定位不是只闪一下坐标：真正选中目标，详情/参数随之加载，列表行保持 active。
  if (!sameSelection) {
    const selection = selectStudioEntry(targetKind, targetId);
    taskToken = studio.taskToken;
    await selection;
    if (!current()) return;
    row = document.querySelector(selector);
    if (!row) return;
  }
  // 参数区来（revealList）→ 回模板档看行；结果区来 → 切到参数档看选中的模板详情。
  setStudioPane(revealList ? "list" : "form");
  row.scrollIntoView({ block: "center", behavior: "smooth" });
  row.classList.add("studio-row-locating");
  window.setTimeout(() => row.classList.remove("studio-row-locating"), STUDIO_LOCATE_HIGHLIGHT_MS);
  const title = String(studio.meta?.title || "").trim();
  if (!sameSelection && title) toast(`已定位并选中「${title}」`);
  else if (revealList && title) toast(`已在模板库中定位到「${title}」`);
  else if (filtersChanged) toast("已调整分类/搜索/收藏筛选，定位到对应模板");
}

function locateCurrentStudioEntry() {
  if (!studio.meta) {
    toast("先选中一条模板");
    return;
  }
  const kind = studio.kind === "custom" ? "custom" : "builtin";
  const id = kind === "custom" ? studio.customId : studio.itemId;
  void locateStudioEntry(kind, id, studio.meta.module, { revealList: true });
}

/** 把当前模板正文发到拆书匠「分镜生图」，作为模板写法。
 * 跨模块不 import：走 document 自定义事件，25-novel.js 自己接（与造梦机分镜队列同套路）。
 * 自定义模板正在编辑时以编辑框里的现值为准——发过去的就是用户眼前这份。 */
function sendModuleToStoryboard() {
  if (!studio.meta && studio.kind !== "custom") {
    toast("先选中一条模板");
    return;
  }
  const editor = $("#studioBodyEditor");
  const text = studioBodyText().trim();
  if (!text) {
    toast("这条模板还没有正文；先选一条有内容的模板");
    return;
  }
  const title = String($("#studioDetailTitle")?.textContent || studio.meta?.title || "").trim();
  document.dispatchEvent(new CustomEvent("naiba:library-to-storyboard", {
    detail: { text, title },
  }));
  toast(`已把「${title || "模板"}」发送到拆书匠·分镜生图`);
}

function locateResultTemplate() {
  const input = studio.lastResult?.input || {};
  const id = String(input.custom_id || input.item_id || "");
  if (!id) {
    toast("这条结果来自自由输入，没有关联模板");
    return;
  }
  void locateStudioEntry(input.custom_id ? "custom" : "builtin", id, input.module);
}

// ============================================================
// 继续追问（必选 Agent 的交接框）
// ============================================================

async function openStudioAgentDialog() {
  if (!studio.activeTaskId) { toast("先生成一条结果再继续追问"); return; }
  const dialog = $("#studioAgentDialog");
  const list = $("#studioAgentList");
  const handoffNote = $("#studioHandoffNote");
  if (!dialog || !list) return;
  if (handoffNote) handoffNote.value = "";
  studio.agentPicked = "";
  const confirmBtn = $("#studioHandoffConfirm");
  if (confirmBtn) confirmBtn.disabled = true;
  list.replaceChildren();
  try {
    const { agents } = await api("/api/agents");
    (agents || []).forEach((agent) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "studio-agent-row";
      button.dataset.studioAgent = agent.id;
      const name = document.createElement("span");
      name.textContent = agent.name || agent.id;
      const hint = document.createElement("small");
      hint.textContent = agent.system_prompt ? String(agent.system_prompt).slice(0, 60) : "";
      button.append(name, hint);
      list.append(button);
    });
  } catch (error) {
    toast(`Agent 列表读取失败：${error.message}`);
  }
  if (typeof dialog.showModal === "function") dialog.showModal();
}

function pickStudioAgent(agentId, row) {
  studio.agentPicked = agentId;
  const list = $("#studioAgentList");
  if (list) list.querySelectorAll(".studio-agent-row").forEach((el) => el.classList.toggle("active", el === row));
  const confirmBtn = $("#studioHandoffConfirm");
  if (confirmBtn) confirmBtn.disabled = !agentId;
}

async function confirmStudioHandoff() {
  // 阶段口径：不把「请求成功」和「会话已打开」混为一谈。任何一步失败都留在可理解、
  // 可恢复的状态；交接请求已成功时绝不重发（重复 POST 会造出第二个会话）。
  if (studio.handoffInFlight) return; // 忙碌期的重复触发（双击/程序化点击/回车竞态）直接忽略
  const agentId = studio.agentPicked;
  if (!agentId) { toast("先在列表里选中一个 Agent"); return; }
  const handoffNote = String($("#studioHandoffNote")?.value || "").trim();
  const generation = beginConversationNavigation(state.conversationId);
  const confirmBtn = $("#studioHandoffConfirm");
  if (confirmBtn) { confirmBtn.disabled = true; confirmBtn.textContent = "正在创建会话…"; }
  studio.handoffInFlight = true;
  try {
    const result = await api("/api/studio/handoff", {
      method: "POST",
      body: { task_id: studio.activeTaskId, agent_id: agentId, note: handoffNote },
    });
    const conversationId = String(result?.conversation_id || "").trim();
    if (!conversationId) {
      // 响应里没有有效会话 id：不显示成功，也不拿空 id 去“打开”一个不存在的会话。
      toast("交接响应里没有会话标识，新会话可能没建好（生成结果仍保留在工作台）");
      return;
    }
    $("#studioAgentDialog")?.close();
    if (!isConversationOpenCurrent(generation)) {
      await loadConversations();
      toast("交接会话已创建，可从会话列表打开");
      return;
    }
    // 交接成功回对话：与「对话」按钮走同一条切换路径（恢复侧栏、停止前端轮询）。
    closeStudioView();
    void populateComposerModels();
    try {
      if (!await openConversation(conversationId, { expectedGeneration: generation })) {
        await loadConversations();
        toast("交接会话已创建，可从会话列表打开");
        return;
      }
    } catch (openError) {
      // 打开新会话失败 ≠ 交接失败：记录返回的会话 id 并提示手动打开，绝不再提交交接。
      console.warn("[naiba] 交接会话打开失败，已保留会话 id：", conversationId, openError);
      toast(`会话可能已创建，但暂时没能打开：${openError?.message || openError}。可稍后在对话列表里找到它重新打开。`);
      return;
    }
    toast("已创建普通会话，并交接完成");
  } catch (error) {
    // 请求失败：留在工作台（任务与结果原样保留），不退出、不谎报已创建、不自动重试。
    toast(`交接失败：${error.message}（生成结果仍保留在工作台）`);
  } finally {
    studio.handoffInFlight = false;
    if (confirmBtn) { confirmBtn.disabled = !studio.agentPicked; confirmBtn.textContent = "创建会话并继续"; }
  }
}

// ============================================================
// 事件接线（组合根 bind-events 调用一次）
// ============================================================

let resourceMonitor = null;
export function initStudio() {
  if (resourceMonitor) return;
  resourceMonitor = createResourceMonitor({ root: $("#studioView"), dialog: $("#resourceMonitorDialog"), request: api });
  // 提词库页头在分页容器之外，需单独覆盖其轻量 details 菜单。
  bindWorkbenchDetails($("#studioView > .studio-topbar"));
}

export function bindStudioEvents() {
  initStudio();
  onProvidersChanged(() => {
    if (!studio.generationInitialized) return;
    void syncStudioModel().catch((error) => toast(`工作台模型刷新失败：${error.message}`));
  });
  watchWorkbenchSize($("#studioPageLibrary"));
  bindWorkbenchDetails($("#studioPageLibrary"));
  // 五个功能页右上 ⋯ 里都有一颗「刷新工作台」：一处委托，不逐页绑。
  // 收起菜单的动作照抄资源监控那条：<details> 与 popover 两种菜单都要收。
  $("#studioView")?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-studio-refresh]");
    if (!button) return;
    event.preventDefault();
    button.closest("details")?.removeAttribute("open");
    const panel = button.closest("[popover]");
    if (panel) {
      if (typeof panel.hidePopover === "function") panel.hidePopover();
      panel.hidden = true;
    }
    void refreshWorkbench(button);
  });
  $("#studioSourceTabs")?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-studio-source]");
    if (button) { initGenerationSettings(); void setPromptSource(button.dataset.studioSource); }
  });
  $("#studioSystemSave")?.addEventListener("click", () => void saveGenerationDefaults());
  $("#studioSystemClear")?.addEventListener("click", () => { $("#studioSystemPrompt").value = ""; $("#studioSystemStatus").textContent = "已清空，保存后作为默认值"; });
  $("#studioSystemPrompt")?.addEventListener("input", () => { $("#studioSystemStatus").textContent = "未保存的默认值，本次生成会使用当前内容"; });
  $("#studioFollowupSend")?.addEventListener("click", () => void submitFollowup());
  $("#studioFollowupImages")?.addEventListener("click", () => openStudioImageDialog("followup"));
  $("#studioFollowupText")?.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); void submitFollowup(); }
  });
  $("#studioRuleEditorSave")?.addEventListener("click", () => void saveStudioRuleEditor());
  const cancelRule = () => { const callback = ruleEditorReturn?.onCancel; ruleEditorReturn = null; $("#studioRuleEditorDialog").close(); callback?.(); };
  $("#studioRuleEditorCancel")?.addEventListener("click", cancelRule);
  $("#studioRuleEditorDialog")?.addEventListener("cancel", (event) => { event.preventDefault(); cancelRule(); });
  // 工作台自己的手机导航入口（对话顶栏在工作台态整体退场，汉堡按钮由本模块提供）。
  $("#studioOpenSidebar")?.addEventListener("click", () => openSidebar());
  // 桌面端侧栏收起后，对话顶栏的 #expandSidebar 已随顶栏退场；用本模块顶栏的同款按钮恢复。
  $("#studioExpandSidebar")?.addEventListener("click", () => setLeftSidebarCollapsed(false));
  // 正文预览 summary 行内的复制按钮：折叠是 <summary> 上 click 的**默认动作**，
  // 必须 preventDefault 拦下（stopPropagation 只负责不冒泡到 #studioView 的委托）——
  // 点复制不能顺手把预览块收起来。
  $("#studioBodyCopy")?.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    void copyStudioBody();
  });
  $("#studioCats")?.addEventListener("click", (event) => {
    const cat = event.target.closest("[data-studio-module]");
    if (!cat) return;
    void selectStudioCategory(cat.dataset.studioModule);
  });
  $("#studioPanes")?.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-studio-pane]");
    if (!btn) return;
    setStudioPane(btn.dataset.studioPane);
  });
  // 侧栏功能页导航：事件委托（后续新功能页加一项即可，不必再绑一根线）。
  $("#studioPages")?.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-studio-page]");
    if (!btn) return;
    const page = setStudioPage(btn.dataset.studioPage);
    void refreshStudio();
    if (!sidebarDesktop() && page === "labeler") closeSidebar();
  });
  const studioSearch = $("#studioSearch");
  let searchComposing = false;
  const updateStudioSearch = () => {
    if (studio.query === studioSearch.value) return;
    studio.query = studioSearch.value;
    void renderStudioList();
  };
  studioSearch?.addEventListener("compositionstart", () => { searchComposing = true; });
  studioSearch?.addEventListener("compositionend", () => {
    searchComposing = false;
    updateStudioSearch();
  });
  studioSearch?.addEventListener("input", (event) => {
    if (!searchComposing && !event.isComposing) updateStudioSearch();
  });
  const studioEl = $("#studioView");
  studioEl?.addEventListener("click", (event) => {
    const historyRetry = event.target.closest("[data-studio-history-retry]");
    if (historyRetry) { void openHistoryList(); return; }
    const deleteEntry = event.target.closest("[data-studio-delete]");
    if (deleteEntry) { void deleteCustomEntry(deleteEntry.dataset.studioDelete); return; }
    // 收藏星标先于行选择判定：它是行旁边的独立按钮，点击绝不能顺带打开条目。
    const fav = event.target.closest("[data-studio-fav]");
    if (fav) { void toggleFavorite(fav.dataset.studioFavKind, fav.dataset.studioFav); return; }
    const imageRemove = event.target.closest("[data-studio-image-remove]");
    if (imageRemove) { removeStudioImage(Number(imageRemove.dataset.studioImageRemove)); return; }
    const pick = event.target.closest("[data-studio-pick]");
    if (pick && pick.dataset.studioKind) {
      void selectStudioEntry(pick.dataset.studioKind, pick.dataset.studioPick);
      return;
    }
    const taskPick = event.target.closest("[data-studio-task]");
    if (taskPick) {
      void pickStudioTask(taskPick.dataset.studioTask);
      return;
    }
    if (event.target.closest("#studioGenerate")) void submitGenerate();
    if (event.target.closest("#studioSendStoryboard")) { sendModuleToStoryboard(); return; }
    if (event.target.closest("#studioCopyResult")) { void copyStudioResult(); return; }
    if (event.target.closest("#studioCancelTask")) void cancelStudioTask();
    if (event.target.closest("#studioRetryTask")) void retryStudioTask("");
    if (event.target.closest("#studioLocateEntry")) { locateCurrentStudioEntry(); return; }
    if (event.target.closest("#studioLocateResult")) { locateResultTemplate(); return; }
    if (event.target.closest("#studioBackToResult")) {
      setResultMode("result");
      setStudioPane("result");
      return;
    }
    if (event.target.closest("#studioHistoryEdit")) { toggleHistoryEditing(); return; }
    if (event.target.closest("#studioHistoryDelete")) { void deleteSelectedHistory(); return; }
    if (event.target.closest("#studioOpenHistory")) { void openHistoryList(); return; }
    if (event.target.closest("#studioTitleEdit")) {
      const editor = $("#studioTitleEditor");
      if (editor) {
        editor.hidden = false;
        $("#studioTitleInput")?.focus();
      }
      return;
    }
    if (event.target.closest("#studioTitleCancel")) {
      const editor = $("#studioTitleEditor");
      if (editor) editor.hidden = true;
      return;
    }
    if (event.target.closest("#studioTitleSave") || event.target.closest("#studioTitleClear")) {
      const clear = Boolean(event.target.closest("#studioTitleClear"));
      const kind = studio.kind === "custom" ? "custom" : "builtin";
      const id = String((kind === "custom" ? studio.customId : studio.itemId) || "");
      void saveCustomTitle(kind, id, clear ? "" : String($("#studioTitleInput")?.value || ""));
      return;
    }
    if (event.target.closest("#studioImagePick")) { openStudioImageDialog(); return; }
    if (event.target.closest("#studioVisionAnalyze")) { void analyzeStudioImages(); return; }
    if (event.target.closest("#studioCustomSave")) void saveCustomEdit();
    if (event.target.closest("#studioCustomDelete")) void deleteCustomEntry();
    if (event.target.closest("#studioCustomExport")) exportCustomEntry();
    if (event.target.closest("#studioCustomImport")) void pickCustomImportFile();
    if (event.target.closest("#studioHandoff")) void openStudioAgentDialog();
    // 追问确认按钮不在 #studioView 内（独立 <dialog>），它的点击委托在 bindHandoffDialogEvents()。
  });
  // 追问框是 document 级 <dialog>（top layer），选择 Agent 的委托必须挂在它自己身上。
  $("#studioAgentList")?.addEventListener("click", (event) => {
    const agentRow = event.target.closest("[data-studio-agent]");
    if (agentRow) pickStudioAgent(agentRow.dataset.studioAgent, agentRow);
  });
  $("#studioProviderSelect")?.addEventListener("change", async () => {
    studio.providerKey = $("#studioProviderSelect")?.value || "";
    studio.modelName = "";
    $("#studioModelSelect") && ($("#studioModelSelect").value = "");
    await syncStudioModel();
  });
  $("#studioModelSelect")?.addEventListener("change", () => {
    studio.modelName = $("#studioModelSelect")?.value || "";
    // 工作台换模型同样跟随皮肤：皮层层就在工作台容器里，切换即时可见。
    void applyModelSkinFor(studio.modelName);
  });
  // 历史产出编辑模式：勾选（行内复选框）与「全选」都走 change 事件；
  // 用委托挂在 #studioView 上，列表重画后无需重新绑定。
  studioEl?.addEventListener("change", (event) => {
    const selectAll = event.target.closest("#studioHistorySelectAll");
    if (selectAll) { setAllHistorySelected(Boolean(selectAll.checked)); return; }
    const box = event.target.closest("[data-studio-select-box]");
    if (box) setHistorySelection(box.dataset.studioSelectBox, Boolean(box.checked));
  });
  // 自定义标题输入框：Enter 直接保存（Esc 收起），省一次点按钮。
  $("#studioTitleInput")?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      const kind = studio.kind === "custom" ? "custom" : "builtin";
      const id = String((kind === "custom" ? studio.customId : studio.itemId) || "");
      void saveCustomTitle(kind, id, String($("#studioTitleInput")?.value || ""));
    } else if (event.key === "Escape") {
      const editor = $("#studioTitleEditor");
      if (editor) editor.hidden = true;
    }
  });
  bindHandoffDialogEvents();
  bindStudioImageDialogEvents();
  window.addEventListener("beforeunload", stopStudioPolling);
}

function bindStudioImageDialogEvents() {
  // 多图弹窗与追问框一样是 document 级 <dialog>：点击不经过 #studioView，
  // 弹窗内部动作（选择/拖拽/移除/重试/确定）必须挂在它自己的边界里。
  const dialog = $("#studioImageDialog");
  if (!dialog) return;
  const input = $("#studioImageFileInput");
  $("#studioImageChoose")?.addEventListener("click", () => input?.click());
  input?.addEventListener("change", () => {
    void addStudioImageFiles(input.files);
    input.value = ""; // 允许连续选同一批文件再次加入
  });
  const drop = $("#studioImageDrop");
  if (drop) {
    drop.addEventListener("dragover", (event) => {
      event.preventDefault();
      drop.classList.add("dragging");
    });
    drop.addEventListener("dragleave", () => drop.classList.remove("dragging"));
    drop.addEventListener("drop", (event) => {
      event.preventDefault();
      drop.classList.remove("dragging");
      void addStudioImageFiles(event.dataTransfer?.files);
    });
  }
  $("#studioImageQueue")?.addEventListener("click", (event) => {
    const retry = event.target.closest("[data-studio-image-retry]");
    if (retry) {
      const entry = studio.imageQueue.find((row) => row.key === retry.dataset.studioImageRetry);
      if (entry) void uploadStudioImage(entry);
      return;
    }
    const remove = event.target.closest("[data-studio-image-queue-remove]");
    if (remove) {
      studio.imageQueue = studio.imageQueue.filter((row) => row.key !== remove.dataset.studioImageQueueRemove);
      renderImageQueue();
    }
  });
  $("#studioImageConfirm")?.addEventListener("click", confirmStudioImages);
  dialog.addEventListener("close", () => {
    // A close event from a previous dialog may arrive after another has opened.
    if (!dialog.open) discardStudioImageDialog();
  });
}

function bindHandoffDialogEvents() {
  // 追问框是 document 级 <dialog>（top layer）：点击只会沿 dialog→body→document 冒泡，
  // 到不了它的兄弟 #studioView——所以该框自身的动作（确认按钮、Agent 行选择）必须
  // 挂在它自己的边界里。3.6.1-beta「点了创建会话并继续什么都没发生」的根因就是
  // 确认按钮的委托错挂在 #studioView 上，点击永远到不了 confirmStudioHandoff。
  const dialog = $("#studioAgentDialog");
  if (!dialog) return;
  dialog.addEventListener("click", (event) => {
    // 先核对目标确实是确认按钮本身：事件只经 dialog 一处委托，同一点击不会被调两次。
    const button = event.target.closest("#studioHandoffConfirm");
    if (!button || button.disabled) return;
    void confirmStudioHandoff();
  });
  const handoffNote = $("#studioHandoffNote");
  handoffNote?.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      void confirmStudioHandoff();
    }
  });
  dialog.addEventListener("close", () => {
    // 取消/关闭只回工作台，不创建会话（Agent 选择确认才调 handoff API）。
    studio.agentPicked = "";
  });
}

// 页面重载后的恢复：工作台不持久化选择状态，只恢复"是否开着"由调用方决定。
