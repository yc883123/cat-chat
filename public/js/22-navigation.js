// 工作台共用导航与偏好始终可用。提词库加载成功后才接入其页面逻辑。
import { $, api, setAppView, state, toast } from "./01-core.js";
import { renderSidebar } from "./08-conversations.js";
import { applyFilePanelOpenClass, closeSidebar, filePanelState, openSidebar, setLeftSidebarCollapsed, sidebarDesktop } from "./14-file-panel.js";
import { syncWorkbenchHeader } from "./22a-workbench-ui.js";

const navigation = { open: false, page: "library" };
let library = null;
export function attachLibrary(handlers) {
  library = handlers;
  if (navigation.open) library.open();
}

// 侧栏功能页允许值：与后端 config.STUDIO_PAGE_VIEWS 和 index.html 的 data-studio-page 对齐。
const STUDIO_PAGES = ["library", "labeler", "comfyui", "novel", "writer"];

// ============================================================
// 工作台偏好（settings.studio）：上次选中的条目 + 收藏
// 与 Chat 的收藏/外观字段互不相干；只存「来源类型 + 稳定 ID」与定位用的分类。
// ============================================================

export function studioPrefs() {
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

export function applyStudioPrefs(saved) {
  if (!state.bootstrap) return;
  if (!state.bootstrap.settings) state.bootstrap.settings = {};
  state.bootstrap.settings.studio = saved;
}

let studioPrefsQueue = Promise.resolve();
export function saveStudioPrefs(patch) {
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

// ============================================================
// 视图开关（对话 / 工作台）
// ============================================================

export function isStudioOpen() {
  return navigation.open;
}

function syncModeUi() {
  const open = navigation.open;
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
  return navigation.page;
}

function applyStudioPageUi() {
  const page = STUDIO_PAGES.includes(navigation.page) ? navigation.page : "library";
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
  const changed = next !== navigation.page;
  navigation.page = next;
  applyStudioPageUi();
  if (changed) {
    library?.leave();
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
export function openStudioView({ page = studioPrefs().page, localOnly = false } = {}) {
  if (navigation.open) return;
  navigation.open = true;
  setAppView("studio");
  // 工作台是独立模块，不继承对话的右侧面板：开着「文件/辅助」进来会把中间栏
  // 挤窄，而它的重开按钮又只存在于对话顶栏（工作台态隐藏）。收起时保留标签，
  // 回到对话用顶栏按钮原样重开。
  if (filePanelState.open) {
    filePanelState.open = false;
    applyFilePanelOpenClass();
  }
  // 对话交接直接打开目标页，避免先唤醒上次的功能页。
  navigation.page = page;
  syncModeUi();
  if (!sidebarDesktop()) closeSidebar();
  if (!localOnly) persistStudioView("studio");
  library?.open();
  // 恢复的功能页没有经历「切换」，订阅者（各页的轮询与首屏刷新）不知道页面
  // 已可见——补发一次当前页事件，语义与其他切换一致（重复激活 = 重新校准）。
  emitStudioPage(navigation.page, { refresh: !localOnly, localOnly });
}

export function closeStudioView() {
  if (!navigation.open) return;
  navigation.open = false;
  library?.leave();
  setAppView("chat");
  syncModeUi();
  // 打标页的轮询也必须停：页面隐藏后继续轮询只是白耗请求。
  emitStudioPage(navigation.page, { closed: true });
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

export async function refreshWorkbench(source = null) {
  if (!navigation.open) return;
  const button = source instanceof Element ? source : null;
  if (button) button.disabled = true;
  try {
    if (navigation.page === "library") await library?.refresh();
    else emitStudioPage(navigation.page, { refresh: true });
  } finally {
    if (button) button.disabled = false;
  }
  toast("已刷新工作台");
}


export function bindWorkbenchNavigation() {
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
  // 工作台自己的手机导航入口（对话顶栏在工作台态整体退场，汉堡按钮由本模块提供）。
  $("#studioOpenSidebar")?.addEventListener("click", () => openSidebar());
  // 桌面端侧栏收起后，对话顶栏的 #expandSidebar 已随顶栏退场；用本模块顶栏的同款按钮恢复。
  $("#studioExpandSidebar")?.addEventListener("click", () => setLeftSidebarCollapsed(false));
  // 侧栏功能页导航：事件委托（后续新功能页加一项即可，不必再绑一根线）。
  $("#studioPages")?.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-studio-page]");
    if (!btn) return;
    const page = setStudioPage(btn.dataset.studioPage);
    if (page === "library") void library?.refresh();
    if (!sidebarDesktop() && page === "labeler") closeSidebar();
  });
}
