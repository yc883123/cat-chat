// ============================================================
// 01-core.js —— 拆分自 public/app.js 第 1-397 行（阶段 5.1 按域拆分，跨文件引用零改动）
// ============================================================

import { resizeTextarea } from "./13-skill-refs.js";
import { resolveModelSkin } from "./26-model-skin.js";
export const urlToken = new URLSearchParams(location.search).get('token') || '';
if (urlToken) {
  try {
    localStorage.setItem('naibaChatToken', urlToken);
    history.replaceState(null, '', location.pathname);
  } catch (_) { /* 禁用存储时仍用本次访问地址里的凭据。 */ }
}

export function readStoredValue(key) {
  try { return localStorage.getItem(key); }
  catch (_) { console.warn('无法读取本地设置：', key); return null; }
}

export function readStoredJson(key, fallback) {
  const text = readStoredValue(key);
  if (text === null) return fallback;
  try {
    const value = JSON.parse(text);
    if (value && typeof value === 'object' && Array.isArray(value) === Array.isArray(fallback)) return value;
  } catch (_) { /* 只记录键名，避免日志带出配置内容。 */ }
  console.warn('本地设置格式错误，使用默认值：', key);
  return fallback;
}

const skillKey = readStoredValue('naibaChatSkillIds') === null ? 'lanSkillIds' : 'naibaChatSkillIds';
export const storedSkillIds = readStoredJson(skillKey, []).filter(id => typeof id === 'string');
export const storedSkillMode = readStoredValue('naibaChatSkillMode');
export const legacyAutoSkills = readStoredValue('naibaChatAutoSkills') ?? readStoredValue('lanAutoSkills');
export const initialSkillMode = ['auto', 'pinned', 'exclusive'].includes(storedSkillMode)
  ? storedSkillMode
  : (legacyAutoSkills === 'false' && storedSkillIds.length ? 'pinned' : 'auto');

export const state = {
  token: urlToken || readStoredValue('naibaChatToken') || readStoredValue('lanSkillToken') || '',
  bootstrap: null,
  memberConversationId: window.frameElement?.dataset?.memberConversation || '',
  // 顶层应用视图：任务总管是独立只读入口，不混入旧 Chat/Job 任务状态。
  appView: 'chat',
  appearance: {
    theme: 'system',
    skin: 'violet',
    composer_expand_style: 'frosted',
    message_card_opacity: 50,
    chat_font_size: 15,
    chat_font_family: 'system',
    chat_font_family_custom: '',
  },
  // 聊天背景图（只铺对话区）：服务端 settings.chat_background 是唯一事实来源，
  // 这里保存当前生效值（含编辑器调出的取景），供设置面板/编辑器回填与失效兜底使用。
  chatBackground: { image: '', opacity: 0.35, crop: null, position_x: 50, position_y: 50, zoom: 1 },
  // 当前背景图文件是否不可用（探针结果，运行时状态：不落库、不进设置契约）。
  // 只标记不清空——背景图文件暂缺时设置必须原样保留，用户重新选一张即可。
  chatBackgroundImageMissing: false,
  // 内置背景图清单（/api/backgrounds，首次打开设置时拉一次并缓存）。
  chatBackgroundPresets: [],
  conversations: [],
  conversationId: '',
  // 界面偏好只在创建主对话时提交；已有会话以服务端固化值为准，缺省沿用专业模式。
  chatModePreference: 'smart',
  get smartConversation() {
    return Boolean(this.conversationId && !this.memberConversationId
      && this.conversations.find(item => item.id === this.conversationId)?.chat_mode === 'smart');
  },
  // 会话级 todo_write 任务清单快照（conversationId -> [{id, content, status}]）
  conversationTodos: {},
  selectedSkills: storedSkillIds,
  // 本会话已引用的 skill id（skills 事件权威累计，切会话清空）：弹窗头部
  // 「本会话已引用 M 个」与行内「已引用」标签共用的同一份运行时状态。
  quotedSkillIds: [],
  // 快速引用弹窗里「查看说明」展开态的 skill id（单选；''=全部收起。运行时状态，不落库）。
  skillQuickExpandedId: '',
  skillMode: initialSkillMode,
  pendingFiles: [],
  // 「编辑消息」态：同一套输入区移动到被编辑的消息处，文字与附件仍使用输入区的当前值。
  // 同一时刻最多编辑一条消息；底部草稿由编辑入口暂存，退出后恢复。
  editingMessageId: '',
  editComposerStash: null,
  // 截断历史并准备编辑重发中的会话；等待时允许继续写草稿，发送入口按会话互斥。
  messageEditPendingIds: new Set(),
  abortController: null,
  chatRunId: '',
  runConversationId: '',
  activeConversationRunIds: new Set(),
  runSequence: 0,
  runEvents: {},
  runRow: null,
  runReconnectTimers: new Set(),
  cancelRequested: false,
  cancelConversationId: '',
  cancelledRunIds: new Set(),
  // Run 过程看护/重连状态
  runGeneration: 0,        // 每次重建流自增，旧代回调一律丢弃，防竞态覆盖
  runAttempt: 0,           // 本次连接生命周期内的重连次数（指数退避用）
  runReconnectAt: 0,       // 重连冷却截止时间戳；0 表示无需冷却
  runLastActivityAt: 0,    // 事件流最近一次活跃时间戳（含 heartbeat，用于看门狗判死）
  runContentActivityAt: 0, // 最近一次真实内容事件时间戳（不含 heartbeat，用于“等待中”计时）
  runWatchdogTimer: null,  // 看门狗定时器句柄
  runWaitTimer: null,      // “无进展等待”轻量计时器句柄（每 1s）
  runWaitShown: false,     // 当前是否正在显示“等待中 · 已等待 X 秒”
  runWaitPrevText: '',     // 显示等待前的 #runtimeStatus 原文，用于恢复
  runProbeMisses: 0,       // 看门狗连续判定空闲计数
  runRecovering: false,    // 防止 看门狗/轮询 双触发重连的互斥锁
  connectionState: 'connected', // 'connected' | 'reconnecting'（去重角标依据）
  checkRunEligible: false, // 是否处于"等待轮询兜底恢复"的状态
  elapsedTimer: null,      // “已等待 X 秒”计时器句柄
  elapsedBase: '',
  elapsedSince: 0,
  // 状态栏当前是否归「重连中…」所有。**必须与 elapsedTimer 分开存**：`clearElapsedStatus()`
  // 会把计时器和它的来源标记一起抹掉，而 `resumeRun` 开头的 detachRunConnection() 正好在
  // 重连建立前调它——若判据存在被一起抹掉的那个字段上，「重连成功该收摊」的判断就永远
  // 不成立，状态栏会原地冻结成「重连中… · 已等待 0 秒」（2026-09-19 实测复现）。
  // 由 showElapsedStatus 单一写入（每次换条幅都重置），settleReconnectStatus 消费。
  elapsedReconnectShown: false,
  taskSubmitting: false,
  renameConversationId: '',
  newWorkspaceDir: '',
  providerEditing: false,
  providerKindTab: 'online',
  // /api/provider-presets 的一次性缓存：设置弹层「供应商模板」与首启引导共用同一份名单。
  providerPresetList: [],
  // 当前弹层里选中的模板 id（保存时随卡片落库，用于下次反显）。
  providerPresetId: '',
  syncTimer: null,
  syncInFlight: false,
  syncPolling: false,
  updatePollTimer: null,
  conversationSnapshot: '',
  // 懒加载：当前会话的完整消息数组（渲染窗口只取其中一段）+ 窗口起点（消息下标，恒为轮起点）
  // + 这份数据属于哪个会话（切换会话要重置窗口，同会话刷新要保留窗口与滚动位置）。
  messages: [],
  renderStart: 0,
  messagesConversationId: '',
  // 首轮上下文（系统提示词 + 工具集）折叠卡数据；切换会话时由 openConversation 拉取
  firstTurnInfo: null,
  agentFormSkillIds: [],
  agentFormToolScope: [],
  // 「单独授权」（opt-in）工具：与 tool_scope 完全独立的一条通道。
  // 普通勾选/预设/全选都不碰它；只有 Agent 编辑页那块独立复选框会写入。
  agentFormToolOptIns: [],
  agentFormIsNew: false,
  // 旧配置兼容用：当前工具目录里已不存在的工具名（如已移除的 activate_skill、
  // 临时掉线的 MCP 工具）。原样保留、单独展示，不参与勾选/计数/预设匹配，
  // 保存时随已知工具一起写回，避免用户重配。
  agentFormUnknownTools: [],
  // 旧 Agent 的 tool_scope 为空 = 不限制（运行时全放行，且新工具自动纳入）。
  // 界面上按“全选”展示，但只要用户没动过就仍以空数组保存，避免被固化成死列表。
  agentFormUnrestricted: false,
  agentFormScopeTouched: false,
  // 工具集搜索框关键词（Agent 表单打开时复位）：非空时工具列表切成平铺搜索结果视图。
  agentToolFilter: '',
  // 编辑态「只看已选」开关：按分类摊开当前勾选的工具（核对已配好的 Agent 开了什么）。
  agentToolOnlySelected: false,
  // 「我的工具集」：后端 config.json 的 tool_sets（bootstrap 带回、保存/删除后刷新），
  // 不再走 localStorage——冻结版 pywebview private_mode 会清空 localStorage。
  toolTemplates: [],
  toolCatalog: null,
  // 工具目录拉取时间戳（短时效缓存：MCP 按需连接，启动时的目录可能还没有 mcp__* 工具）。
  toolCatalogAt: 0,
  tasks: [],
  // 任务面板的数据新鲜度：轮询失败时面板要如实显示原因与「最后成功更新」时间，
  // 否则用户看到的是上一次的旧状态却以为是最新的。
  taskSyncedAt: 0,
  taskSyncFailed: '',
  taskTimer: null,
  taskPollInFlight: false,
  taskPolling: false,
  mcpPollInFlight: false,
  mcpPolling: false,
  mcpPollTimer: null,
  visionTimer: null,
  visionStartedAt: 0,
  webSearchEnabled: false,
  deepReasoningEnabled: false,
  reasoningEffort: 'auto',
  contextUsage: null,
  // 最近一次渲染出的上下文占用百分比（0 = 未知/无上限）：发送前提醒判定用。
  contextPercent: 0,
  // 实时圆环所属会话：运行中历史重渲染不得覆盖实时值（见 updateContextUsage）。
  contextUsageConversationId: '',
  // 上下文提醒：上次提醒时的占用百分比（0 = 本会话尚未提醒）。再涨 5% 会再次提醒。
  contextWarningAtPercent: 0,
  contextWarningConversationId: '',
  contextWarningBeforeSend: '',
  providerModelCapabilities: {},
  // 已按 API profile 缓存的可用模型目录；会话模型下拉只允许使用这里的结果。
  providerModelCatalogs: {},
  workspaces: [],
  workspaceSort: 'updated',
  // 侧栏「分组与排序」三项偏好（服务端 settings.sidebar 是唯一事实来源，
  // 与 appearance 同一套「服务端为准、同一实例多端共享」策略）：
  // sidebarGroup: 'workspace'（按工作区）/ 'flat'（单列表）；
  // workspaceSort: 'updated' / 'name' / 'manual'（手动排序仅单列表可拖拽）；
  // sidebarFilter: 'hide'（隐藏已归档）/ 'all' / 'only'。
  sidebarGroup: 'workspace',
  sidebarFilter: 'hide',
  workspaceSearch: '',
  // 侧栏搜索模式：'title' = 本地标题过滤（默认，行为与升级前一致）；'full' = 正文全文检索。
  workspaceSearchMode: 'title',
  // 全文检索的结果快照（{ query, total_hits, truncated, hits }）；null = 尚未检索/已退回标题模式。
  searchResults: null,
  // 已发出请求的关键词（用于丢弃过期响应，避免快速输入时结果错位）。
  searchQuery: '',
  searchLoading: false,
  expandedGroups: new Set(),
  customPrompts: [],
  editingStarterPrompt: -1,
  // 编辑弹窗的目标列表：'starter'（开始页自定义指令）/ 'quick'（会话内快捷消息）
  editingPromptTarget: 'starter',
  conversationPromptPresets: [],
  // 「存为/编辑快捷提示词」弹窗正在编辑的预设 id（空=另存为新条目）。
  agentPromptPresetEditingId: '',
  // 工具集编辑态：正在编辑的「我的工具集」id（空=新建）。
  agentToolEditingId: '',
  // A fresh update check should immediately surface a newer release in the
  // closed select; user choices made afterwards must still be preserved.
  updateAutoSelectLatest: false,
};
// API 配置更新后通知已挂载的模型选择器；不触碰各工作台草稿。
const providersChangedHooks = new Set();
export function onProvidersChanged(hook) {
  providersChangedHooks.add(hook);
  return () => providersChangedHooks.delete(hook);
}

export function notifyProvidersChanged(providerKeys) {
  const keys = [...new Set(providerKeys.filter(Boolean))];
  for (const hook of providersChangedHooks) {
    try {
      Promise.resolve(hook(keys)).catch(error => console.warn('API 列表刷新失败：', error));
    } catch (error) {
      console.warn('API 列表刷新失败：', error);
    }
  }
}

export const draggedFileCache = new Map();

// ---- 外观主题 ----
// 主题偏好同时保存在服务端 settings.appearance 与本地缓存：本地缓存用于首屏无闪烁，
// 服务端值在 bootstrap 返回后覆盖它，从而在同一实例的桌面/手机端保持一致。
const APPEARANCE_KEY = 'naibaChatAppearance';
const UI_STYLE_KEY = 'naibaChatUiStyle';
export const UI_STYLES = new Set(['graphite', 'paper', 'sage', 'nordic', 'contrast']);
export const UI_STYLE_DEFAULT = 'graphite';
export function readUiStyle() {
  try {
    const saved = localStorage.getItem(UI_STYLE_KEY) || '';
    return UI_STYLES.has(saved) ? saved : UI_STYLE_DEFAULT;
  } catch (_) {
    return UI_STYLE_DEFAULT;
  }
}
export function applyUiStyle(style, { cache = true } = {}) {
  const next = UI_STYLES.has(style) ? style : UI_STYLE_DEFAULT;
  const root = document.documentElement;
  root.dataset.uiStyle = next;
  if (cache) {
    try { localStorage.setItem(UI_STYLE_KEY, next); } catch (_) { /* storage disabled */ }
  }
  const actualTheme = root.dataset.theme === 'dark' ? 'dark' : 'light';
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) {
    const lightMeta = { graphite: '#F3F4F6', paper: '#F2F0EA', sage: '#EEF2EE', nordic: '#EEF2F7', contrast: '#F5F5F5' };
    const darkMeta = { graphite: '#0F1115', paper: '#191816', sage: '#111614', nordic: '#0F141B', contrast: '#0A0A0B' };
    meta.content = actualTheme === 'dark' ? darkMeta[next] : lightMeta[next];
  }
  return next;
}
const THEMES = new Set(['system', 'light', 'dark']);
// 配色皮肤（只换 CSS 色相，无图片）与模型皮肤（整张角色插画）共用 appearance.skin。
// 模型皮肤的键与文件名映射必须与后端 naiba/config.py 的 APPEARANCE_MODEL_SKIN_FILES 一致
// （守门：tests/test_appearance_skin.py）。
const COLOR_SKINS = ['violet', 'ocean', 'rose', 'forest'];
// 模型皮肤的键 → 图片文件名与界面标签。键名与文件名映射必须与后端
// naiba/config.py 的 APPEARANCE_MODEL_SKIN_FILES 一致（守门：tests/test_appearance_skin.py）。
// 标签用用户视角的模型名，不写皮肤键或文件名。
export const MODEL_SKINS = {
  '01_deepseek': { file: '01_DeepSeek', label: 'DeepSeek' },
  '02_deepseek_mini': { file: '02_DeepSeek_Mini', label: 'DeepSeek 轻量' },
  '03_gemini_pro': { file: '03_Gemini_Pro', label: 'Gemini Pro' },
  '04_gemini_flash': { file: '04_Gemini_Flash', label: 'Gemini Flash' },
  '05_claude_opus_fable_mythos': { file: '05_Claude_Opus_Fable_Mythos', label: 'Claude 高阶' },
  '06_claude_haiku_sonnet': { file: '06_Claude_Haiku_Sonnet', label: 'Claude 轻量' },
  '07_gpt_sol_astra': { file: '07_GPT_Sol_Astra', label: 'GPT 高阶' },
  '08_gpt_luna_terra': { file: '08_GPT_Luna_Terra', label: 'GPT 轻量' },
  '09_grok_heavy': { file: '09_Grok_Heavy', label: 'Grok 高阶' },
  '10_grok_mini_fast': { file: '10_Grok_Mini_Fast', label: 'Grok 轻量' },
  '11_glm': { file: '11_GLM', label: 'GLM' },
  '12_glm_flash': { file: '12_GLM_Flash', label: 'GLM 轻量' },
  '13_kimi_pro': { file: '13_Kimi_Pro', label: 'Kimi 高阶' },
  '14_kimi': { file: '14_Kimi', label: 'Kimi' },
  '15_minimax_m': { file: '15_Minimax_M', label: 'MiniMax' },
  '16_minimax_m_flash': { file: '16_Minimax_M_Flash', label: 'MiniMax 轻量' },
  '17_qwen': { file: '17_Qwen', label: 'Qwen' },
  '18_qwen_flash': { file: '18_Qwen_Flash', label: 'Qwen 轻量' },
};
const SKINS = new Set([...COLOR_SKINS, ...Object.keys(MODEL_SKINS)]);
const SKIN_MODES = new Set(['auto', 'manual']);
export const SKIN_MODE_DEFAULT = 'auto';
const COMPOSER_EXPAND_STYLES = new Set(['frosted', 'fade_top']);
export const COMPOSER_EXPAND_STYLE_DEFAULT = 'frosted';
// 上一次用过的配色皮肤：模型皮肤会盖住聊天背景，用户一旦去设背景就说明他想用背景，
// 这时自动退回这个配色皮肤（而不是硬切紫藤，免得把用户挑的色相也一起改掉）。
const LAST_COLOR_SKIN_KEY = 'naibaChatLastColorSkin';
let lastColorSkin = (() => {
  try {
    const saved = localStorage.getItem(LAST_COLOR_SKIN_KEY) || '';
    return COLOR_SKINS.includes(saved) ? saved : 'violet';
  } catch (_) {
    return 'violet';
  }
})();

/** 当前应退回的配色皮肤（模型皮肤让位给聊天背景时用）。 */
export function lastColorSkinOrDefault() {
  return COLOR_SKINS.includes(lastColorSkin) ? lastColorSkin : 'violet';
}

/** 该皮肤键是否用整张图片渲染（true = 模型皮肤，false = CSS 配色皮肤）。 */
export function isModelSkin(skin) {
  return Object.prototype.hasOwnProperty.call(MODEL_SKINS, String(skin || ''));
}

/** 皮肤键 → 图片地址；配色皮肤返回空串。 */
export function modelSkinImageUrl(skin) {
  const entry = MODEL_SKINS[String(skin || '')];
  return entry ? `skins/${entry.file}.webp` : '';
}

/** 皮肤键 → 界面显示名（配色皮肤走各自的固定中文名）。 */
export function skinLabel(skin) {
  const key = String(skin || '');
  if (MODEL_SKINS[key]) return MODEL_SKINS[key].label;
  return { violet: '紫藤', ocean: '海洋', rose: '玫瑰', forest: '森林' }[key] || '紫藤';
}
// 会话区字体族：后端只存枚举键，真正的 font-family 栈在这里（唯一真相）。
// serif 优先思源宋体/Noto Serif，Windows 落到 SimSun；rounded 取各平台默认的
// 现代无衬线（PingFang / 雅黑 UI / HarmonyOS），三者都自带 --font-sans 兜底。
// 预置字体（「指定字体」列表点选用）：**每一条都以 var(--font-sans) 收尾**——
// 用户点了一款本机没装的字体时，视觉上回落到界面字体而不是变成浏览器默认的衬线
// （SimSun 那条是例外：generic serif 才是它该有的样子）。
const MSG_FONT_FAMILIES = {
  system: 'var(--font-sans)',
  serif: '"Source Han Serif SC","Noto Serif SC","Songti SC",SimSun,serif',
  rounded: '"PingFang SC","Microsoft YaHei UI","HarmonyOS Sans SC",system-ui,sans-serif',
  yahei: '"Microsoft YaHei UI","Microsoft YaHei",var(--font-sans)',
  pingfang: '"PingFang SC",var(--font-sans)',
  simsun: 'SimSun,"Songti SC",serif',
  kaiti: 'KaiTi,"Kaiti SC","STKaiti",var(--font-sans)',
  simhei: 'SimHei,"Heiti SC",var(--font-sans)',
  fangsong: 'FangSong,"STFangsong","FangSong_GB2312",var(--font-sans)',
  noto_sans: '"Source Han Sans SC","Noto Sans CJK SC","Noto Sans SC",var(--font-sans)',
  noto_serif: '"Source Han Serif SC","Noto Serif CJK SC","Noto Serif SC",var(--font-sans)',
  lxgw: '"LXGW WenKai","LXGW WenKai Screen",var(--font-sans)',
  smiley: '"Smiley Sans",var(--font-sans)',
  harmonyos: '"HarmonyOS Sans SC","HarmonyOS Sans",var(--font-sans)',
};
const MSG_FONT_FAMILY_KEYS = new Set([...Object.keys(MSG_FONT_FAMILIES), 'custom']);

// 「指定字体」下拉的清单：**标签与探测名不进 HTML、也不进后端**（后端只认键）。
// probe = 该栈里首选的那个字体名，只用于 canvas 安装探测（缺失时选项后缀「（未安装）」）。
// 顺序 = 面板里看到的顺序（常用中文系统字体在前，需要自行安装的在后）。
export const CHAT_FONT_PICKS = [
  { key: 'yahei', label: '微软雅黑', probe: 'Microsoft YaHei UI' },
  { key: 'pingfang', label: '苹方', probe: 'PingFang SC' },
  { key: 'simsun', label: '宋体', probe: 'SimSun' },
  { key: 'kaiti', label: '楷体', probe: 'KaiTi' },
  { key: 'simhei', label: '黑体', probe: 'SimHei' },
  { key: 'fangsong', label: '仿宋', probe: 'FangSong' },
  { key: 'noto_sans', label: '思源黑体', probe: 'Source Han Sans SC' },
  { key: 'noto_serif', label: '思源宋体', probe: 'Source Han Serif SC' },
  { key: 'lxgw', label: '霞鹜文楷', probe: 'LXGW WenKai' },
  { key: 'smiley', label: '得意黑', probe: 'Smiley Sans' },
  { key: 'harmonyos', label: '鸿蒙黑体', probe: 'HarmonyOS Sans SC' },
  // 兜底：手敲 CSS 字体名（高级用户 / 特殊字体）。
  { key: 'custom', label: '手动填写…', probe: '' },
];

// ---- 字体安装探测（canvas 双基线度量）----
// 为什么不用 window.queryLocalFonts()：它要权限弹窗、且**只在安全上下文可用**——
// 手机走 http://192.168.5.x 是非安全上下文，直接不可用；canvas 度量无权限、全平台可用。
const FONT_PROBE_TEXT = 'mmmmmmmmmmlli 永字八法';
const FONT_PROBE_SIZE = 72;   // 放大量级，让"有/无"的宽度差远大于噪声
const FONT_PROBE_BASELINES = ['monospace', 'sans-serif', 'serif'];
const fontInstalledCache = new Map();

export function isFontInstalled(probe) {
  const name = String(probe || '').trim();
  // 没给探测名（custom 行）→ 一律当"已安装"，不标注。
  if (!name) return true;
  if (fontInstalledCache.has(name)) return fontInstalledCache.get(name);
  let installed = true;
  try {
    const ctx = document.createElement('canvas').getContext('2d');
    const widthOf = (family) => {
      ctx.font = `${FONT_PROBE_SIZE}px ${family}`;
      return ctx.measureText(FONT_PROBE_TEXT).width;
    };
    // 任一基线下的宽度不同 ⇒ 该字体真的参与了排版 ⇒ 已安装。
    // （三条基线是因为单一基线可能恰好就是探测字体本身，那样"没装"会被误判成"装了"。）
    installed = FONT_PROBE_BASELINES.some(
      (baseline) => Math.abs(widthOf(`"${name}", ${baseline}`) - widthOf(baseline)) > 0.5,
    );
  } catch (_error) {
    installed = true;   // 探测是标注增强，不是门禁：异常就当已安装
  }
  fontInstalledCache.set(name, installed);
  return installed;
}

const MSG_FONT_SIZE_MIN = 13;
const MSG_FONT_SIZE_MAX = 18;
const MSG_FONT_SIZE_DEFAULT = 15;

function clampMsgFontSize(value) {
  const size = Math.round(Number(value));
  if (!Number.isFinite(size)) return MSG_FONT_SIZE_DEFAULT;
  return Math.min(MSG_FONT_SIZE_MAX, Math.max(MSG_FONT_SIZE_MIN, size));
}

// 提示音音量 0-100（与后端 clamp_sound_volume 同口径；手改配置越界静默夹回）。
function clampSoundVolume(value) {
  const volume = Math.round(Number(value));
  if (!Number.isFinite(volume)) return 60;
  return Math.min(100, Math.max(0, volume));
}

const MSG_CARD_OPACITY_MIN = 20;
const MSG_CARD_OPACITY_MAX = 100;
const MSG_CARD_OPACITY_DEFAULT = 50;

// 消息卡片不透明度 20-100（与后端 clamp_message_card_opacity 同口径；手改配置越界静默夹回）。
function clampMessageCardOpacity(value) {
  if (value === undefined || value === null || value === '' || typeof value === 'boolean') {
    return MSG_CARD_OPACITY_DEFAULT;
  }
  const opacity = Math.trunc(Number(value));
  if (!Number.isFinite(opacity)) return MSG_CARD_OPACITY_DEFAULT;
  return Math.min(MSG_CARD_OPACITY_MAX, Math.max(MSG_CARD_OPACITY_MIN, opacity));
}

// 「有值且是数字」才算候选值：null / undefined / '' / 非数字一律视为"这次没传"，
// 交给调用方回落到旧值或默认值（?? 只在 null/undefined 时回落，所以要先归一成 null）。
function numericOrNull(value) {
  if (value === undefined || value === null || value === '') return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

// 自定义串只作为 font-family 栈片段：去掉会破坏 CSS 语法的字符（`;` `{` `}` 与
// 反斜杠转义），而不是整串拒收——用户粘一段带引号的字体名是最常见的用法。
function resolveMsgFontFamily(appearance) {
  const family = appearance?.chat_font_family;
  if (family === 'custom') {
    const custom = String(appearance?.chat_font_family_custom || '')
      .replace(/[;{}\\]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 100);
    if (custom) return `${custom}, var(--font-sans)`;
    return 'var(--font-sans)';
  }
  return MSG_FONT_FAMILIES[family] || MSG_FONT_FAMILIES.system;
}

function readStoredAppearance() {
  try {
    const raw = readStoredJson(APPEARANCE_KEY, {});
    return {
      theme: THEMES.has(raw.theme) ? raw.theme : 'system',
      skin: SKINS.has(raw.skin) ? raw.skin : 'violet',
      skin_mode: SKIN_MODES.has(raw.skin_mode) ? raw.skin_mode : SKIN_MODE_DEFAULT,
      composer_expand_style: COMPOSER_EXPAND_STYLES.has(raw.composer_expand_style)
        ? raw.composer_expand_style
        : COMPOSER_EXPAND_STYLE_DEFAULT,
      message_card_opacity: clampMessageCardOpacity(raw.message_card_opacity),
      chat_font_size: clampMsgFontSize(raw.chat_font_size),
      chat_font_family: MSG_FONT_FAMILY_KEYS.has(raw.chat_font_family) ? raw.chat_font_family : 'system',
      chat_font_family_custom: typeof raw.chat_font_family_custom === 'string'
        ? raw.chat_font_family_custom.slice(0, 100)
        : '',
    };
  } catch (_) {
    return {
      theme: 'system',
      skin: 'violet',
      skin_mode: SKIN_MODE_DEFAULT,
      composer_expand_style: COMPOSER_EXPAND_STYLE_DEFAULT,
      message_card_opacity: MSG_CARD_OPACITY_DEFAULT,
      chat_font_size: MSG_FONT_SIZE_DEFAULT,
      chat_font_family: 'system',
      chat_font_family_custom: '',
    };
  }
}

function resolvedTheme(theme) {
  return theme === 'system'
    ? (window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
    : theme;
}

function cacheAppearance(appearance) {
  // 只记已经确认的配色皮肤；保存失败或取消预览不会改变背景让位时的回退值。
  if (COLOR_SKINS.includes(appearance.skin)) {
    lastColorSkin = appearance.skin;
    try { localStorage.setItem(LAST_COLOR_SKIN_KEY, appearance.skin); } catch (_) { /* storage disabled */ }
  }
  try { localStorage.setItem(APPEARANCE_KEY, JSON.stringify(appearance)); } catch (_) { /* storage disabled */ }
}

export function applyAppearance(appearance = {}, { cache = true } = {}) {
  const previous = state.appearance || {};
  const next = {
    theme: THEMES.has(appearance.theme) ? appearance.theme : (THEMES.has(previous.theme) ? previous.theme : 'system'),
    skin: SKINS.has(appearance.skin) ? appearance.skin : (SKINS.has(previous.skin) ? previous.skin : 'violet'),
    // 皮肤是否跟随模型：非法值沿用旧值，再否则默认 auto（与后端归一化同口径）。
    skin_mode: SKIN_MODES.has(appearance.skin_mode)
      ? appearance.skin_mode
      : (SKIN_MODES.has(previous.skin_mode) ? previous.skin_mode : SKIN_MODE_DEFAULT),
    composer_expand_style: COMPOSER_EXPAND_STYLES.has(appearance.composer_expand_style)
      ? appearance.composer_expand_style
      : (COMPOSER_EXPAND_STYLES.has(previous.composer_expand_style)
        ? previous.composer_expand_style
        : COMPOSER_EXPAND_STYLE_DEFAULT),
    message_card_opacity: clampMessageCardOpacity(
      numericOrNull(appearance.message_card_opacity)
      ?? numericOrNull(previous.message_card_opacity)
      ?? MSG_CARD_OPACITY_DEFAULT,
    ),
    // 会话字体同样遵循「新值合法用新值 → 否则沿用旧值 → 再否则默认」，
    // 这样只传 theme/skin 的老调用点（设置面板、恢复默认）不会把字体悄悄重置。
    chat_font_size: clampMsgFontSize(
      numericOrNull(appearance.chat_font_size)
      ?? numericOrNull(previous.chat_font_size)
      ?? MSG_FONT_SIZE_DEFAULT,
    ),
    chat_font_family: MSG_FONT_FAMILY_KEYS.has(appearance.chat_font_family)
      ? appearance.chat_font_family
      : (MSG_FONT_FAMILY_KEYS.has(previous.chat_font_family) ? previous.chat_font_family : 'system'),
    chat_font_family_custom: typeof appearance.chat_font_family_custom === 'string'
      ? appearance.chat_font_family_custom.slice(0, 100)
      : (typeof previous.chat_font_family_custom === 'string' ? previous.chat_font_family_custom.slice(0, 100) : ''),
    // 完成提示音 / 托盘完成卡片：布尔键「新值合法用新值 → 否则沿用旧值 → 再否则默认开」，
    // 与上面字体键同一套回落约定（只传 theme/skin 的老调用点不会把这些开关悄悄重置）。
    done_sound: typeof appearance.done_sound === 'boolean'
      ? appearance.done_sound
      : (typeof previous.done_sound === 'boolean' ? previous.done_sound : true),
    done_sound_volume: clampSoundVolume(
      numericOrNull(appearance.done_sound_volume) ?? numericOrNull(previous.done_sound_volume) ?? 60,
    ),
    tray_done_toast: typeof appearance.tray_done_toast === 'boolean'
      ? appearance.tray_done_toast
      : (typeof previous.tray_done_toast === 'boolean' ? previous.tray_done_toast : true),
  };
  state.appearance = next;
  const root = document.documentElement;
  const actualTheme = resolvedTheme(next.theme);
  root.dataset.theme = actualTheme;
  root.dataset.themeMode = next.theme;
  root.dataset.skin = next.skin;
  root.dataset.composerExpandStyle = next.composer_expand_style;
  document.body?.toggleAttribute?.('data-ds-dark-theme', actualTheme === 'dark');
  // 模型皮肤：在 html 上挂 --model-skin-image，由 styles.css 那一条规则统一铺到对话区。
  // 配色皮肤把变量清空（= none），所以两类皮肤互斥、不会叠在一起。
  // 用相对 URL（不带前导斜杠）而不是绝对路径：静态资源与页面同源，手机端经局域网访问时
  // 也能正确解析，不必拼接 token。
  const skinImage = modelSkinImageUrl(next.skin);
  if (skinImage) {
    root.style.setProperty('--model-skin-image', `url("${skinImage}")`);
    root.dataset.modelSkin = 'on';
  } else {
    root.style.removeProperty('--model-skin-image');
    delete root.dataset.modelSkin;
  }
  root.style.colorScheme = actualTheme;
  // 会话区字体：挂 :root 变量（不是 body 字号），只被 .message-body 消费，
  // 侧栏/按钮/设置弹窗与代码块的 --font-mono 都不受影响。
  root.style.setProperty('--msg-font-size', `${next.chat_font_size}px`);
  root.style.setProperty('--msg-font-family', resolveMsgFontFamily(next));
  root.style.setProperty('--msg-card-opacity', `${next.message_card_opacity}%`);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = actualTheme === 'dark' ? '#111522' : (next.skin === 'ocean' ? '#f0f7ff' : '#f4f5f2');
  applyUiStyle(root.dataset.uiStyle || readUiStyle(), { cache: false });
  if (cache) cacheAppearance(next);
  return next;
}

export function initializeAppearance() {
  applyUiStyle(readUiStyle(), { cache: false });
  const initial = readStoredAppearance();
  confirmedAppearance = applyAppearance(initial);
  // 背景图先用本地缓存画出来（含上次的取景与图片比例，否则每次刷新都要等 bootstrap 才出现，
  // 而且几何未知时会先画 cover 再跳一下）；首屏可能还没有 token（未登录），此时 URL 取不到图
  // 也无妨——bootstrap 后 syncAppearanceFromBootstrap 会用服务端值重画一次。
  const stored = readStoredChatBackground();
  if (stored.aspect) setChatBackgroundImageAspect(stored.aspect);
  applyChatBackground(stored);
  refreshChatBackgroundGeometry();
  watchChatBackgroundGeometry();
  const media = window.matchMedia?.('(prefers-color-scheme: dark)');
  media?.addEventListener?.('change', () => {
    if (state.appearance?.theme === 'system') applyAppearance(state.appearance, { cache: false });
  });
  return initial;
}

// 全屏背景跟随窗口尺寸。旧页面仍使用对话区背景层，其几何也会随侧栏开合变化。
// 编辑器打开期间保持取景读数，关闭后按最新窗口尺寸重算。
let chatBackgroundGeometryWatched = false;

function watchChatBackgroundGeometry() {
  if (chatBackgroundGeometryWatched) return;
  chatBackgroundGeometryWatched = true;
  const editorOpen = () => Boolean(document.getElementById('chatBackgroundDialog')?.open);
  const refresh = () => { if (!editorOpen()) refreshChatBackgroundGeometry(); };
  window.addEventListener('resize', refresh);
  const target = chatBackgroundLayer();
  if (target && typeof ResizeObserver === 'function') {
    new ResizeObserver(refresh).observe(target);
  }
}

// 在 bootstrap 完成后调用，服务端配置优先；旧版本无 appearance 时保留本地偏好。
export function syncAppearanceFromBootstrap(bootstrap) {
  const configured = bootstrap?.settings?.appearance || bootstrap?.appearance;
  const local = readStoredAppearance();
  const next = applyAppearance({
    theme: configured?.theme ?? local.theme,
    skin: configured?.skin ?? local.skin,
    // 旧版服务端没有 skin_mode → undefined → applyAppearance 退回本地缓存值，
    // 不会出现「连上旧版实例就重置成自动」。
    skin_mode: configured?.skin_mode ?? local.skin_mode,
    composer_expand_style: configured?.composer_expand_style ?? local.composer_expand_style,
    message_card_opacity: configured?.message_card_opacity ?? local.message_card_opacity,
    // 旧版服务端没有这三个键 → undefined → applyAppearance 退回本地缓存值，
    // 不会出现"连上旧版实例就重置字体"。
    chat_font_size: configured?.chat_font_size ?? local.chat_font_size,
    chat_font_family: configured?.chat_font_family ?? local.chat_font_family,
    chat_font_family_custom: configured?.chat_font_family_custom ?? local.chat_font_family_custom,
    // 完成提示音 / 托盘卡片：同款旧版兼容回落（本地缓存 → 再否则 applyAppearance 默认开）。
    done_sound: configured?.done_sound ?? local.done_sound,
    done_sound_volume: configured?.done_sound_volume ?? local.done_sound_volume,
    tray_done_toast: configured?.tray_done_toast ?? local.tray_done_toast,
  });
  confirmedAppearance = next;
  // 背景图与外观同一时机同步（同一个 settings 载荷，不必再等第二处调用）。
  // 内部自己做失效兜底，是 fire-and-forget，不阻塞首屏。
  void syncChatBackgroundFromBootstrap(bootstrap);
  return next;
}

// ---- 皮肤跟随模型（自动模式）----
// 用户**主动**选择具体模型后调用（在面板外，所以即时落库）。
// 初始化、模型目录刷新、切换会话、恢复会话模型都不走这里——那些是「恢复既有选择」，
// 不是「用户换了模型」。
export async function applyModelSkinFor(modelId) {
  const appearance = state.appearance || {};
  if (appearance.skin_mode !== 'auto') return { applied: false, reason: 'manual' };
  const skin = resolveModelSkin(modelId);
  // 识别不出家族/档位（或属于画图/语音模型）→ 保持当前皮肤，不猜测。
  if (!skin) return { applied: false, reason: 'unmapped' };
  if (skin === appearance.skin) return { applied: false, reason: 'unchanged' };
  // 只改 skin：主题、字体、提示音等其它外观字段原样带过去。
  await saveAppearance({ skin });
  return { applied: true, reason: 'applied', skin };
}

// 用户在皮肤选择器里主动挑皮肤 → 同步切到手动模式，避免选择结果立刻被模型规则覆盖。
// 注意：面板内的手挑走预览 + 「保存外观」，这个函数留给面板外的直接调用（如快捷键）。
export async function selectSkinManually(skin) {
  return saveAppearance({ skin, skin_mode: 'manual' });
}

let confirmedAppearance = null;
let appearanceSaveTail = Promise.resolve();
const pendingAppearancePatches = [];
const appearancePreview = {};

function renderAppearanceDraft() {
  return applyAppearance(
    Object.assign({}, confirmedAppearance, ...pendingAppearancePatches, appearancePreview),
    { cache: false },
  );
}

export function previewAppearancePatch(patch) {
  confirmedAppearance ??= state.appearance;
  Object.assign(appearancePreview, patch);
  return renderAppearanceDraft();
}

export function saveAppearance(patch = {}) {
  confirmedAppearance ??= state.appearance;
  const next = applyAppearance(patch, { cache: false });
  const payload = {};
  for (const [key, value] of Object.entries(patch)) {
    if (value === undefined || !Object.hasOwn(next, key)) continue;
    payload[key] = next[key];
    delete appearancePreview[key];
  }
  pendingAppearancePatches.push(payload);
  // 后端按字段合并。串行写保证最后一次操作最后落库；界面继续展示较新的排队值或预览。
  const write = appearanceSaveTail.then(async () => {
    try {
      const result = await api('/api/settings', { method: 'POST', body: { appearance: payload } });
      const saved = result?.settings?.appearance || result?.appearance;
      confirmedAppearance = { ...confirmedAppearance, ...payload, ...saved };
      cacheAppearance(confirmedAppearance);
      if (state.bootstrap?.settings) state.bootstrap.settings.appearance = confirmedAppearance;
    } finally {
      pendingAppearancePatches.shift();
      // 请求失败时只移除这一笔，保留其他待保存改动和正在拖动的值。
      renderAppearanceDraft();
    }
    return state.appearance;
  });
  appearanceSaveTail = write.catch(() => {});
  return write;
}

// ---- 侧栏「分组与排序」偏好 ----
// 与 appearance 同一套策略：服务端 settings.sidebar 是唯一事实来源（同实例多端共享，
// 重启不丢）；没有 localStorage 首屏层——三项偏好不涉及闪烁问题，直接等服务端值。
const SIDEBAR_PREF_KEYS = { group: ['workspace', 'flat'], sort: ['manual', 'updated', 'name'], filter: ['hide', 'all', 'only'] };

function normalizeSidebarPrefs(raw = {}) {
  const source = raw && typeof raw === 'object' ? raw : {};
  return {
    group: SIDEBAR_PREF_KEYS.group.includes(source.group) ? source.group : 'workspace',
    sort: SIDEBAR_PREF_KEYS.sort.includes(source.sort) ? source.sort : 'updated',
    filter: SIDEBAR_PREF_KEYS.filter.includes(source.filter) ? source.filter : 'hide',
  };
}

// bootstrap 完成后调用：服务端值覆盖 state（旧版服务端没有 sidebar 键 → 保留默认）。
export function syncSidebarPrefsFromBootstrap(bootstrap) {
  const configured = bootstrap?.settings?.sidebar;
  const prefs = normalizeSidebarPrefs(configured);
  state.sidebarGroup = prefs.group;
  state.workspaceSort = prefs.sort;
  state.sidebarFilter = prefs.filter;
  return prefs;
}

// 乐观更新一项偏好并持久化到服务端（fire-and-forget 由调用方决定；失败抛出）。
export function sidebarPrefsSnapshot() {
  return { group: state.sidebarGroup, sort: state.workspaceSort, filter: state.sidebarFilter };
}

export async function saveSidebarPrefs(patch = {}) {
  const next = { ...sidebarPrefsSnapshot(), ...patch };
  state.sidebarGroup = next.group;
  state.workspaceSort = next.sort;
  state.sidebarFilter = next.filter;
  const result = await api('/api/settings', { method: 'POST', body: { sidebar: next } });
  const saved = result?.settings?.sidebar;
  if (saved) syncSidebarPrefsFromBootstrap({ settings: { sidebar: saved } });
  if (state.bootstrap?.settings) state.bootstrap.settings.sidebar = saved || next;
  return next;
}

// ---- 聊天背景图（只铺对话区） ----
// 与外观同一套策略：服务端 settings.chat_background 是唯一事实来源（同实例多端共享），
// localStorage 只用来"首屏先画出来"，随后由 bootstrap 的服务端值校正。
const CHAT_BACKGROUND_KEY = 'naibaChatBackground';
const CHAT_BACKGROUND_MIN_OPACITY = 0.05;
const CHAT_BACKGROUND_DEFAULT_OPACITY = 0.35;
// 能当背景的格式（与后端 config.CHAT_BACKGROUND_IMAGE_FORMATS 同口径）：必须在
// WebView2/Chromium 里能解码，否则就是"选图成功、背景一片空白"的静默失败
// （TIFF / HEIC 是实测踩过的坑）。这里只做选择前的前置过滤，**判定以后端为准**——
// 后端按图片内容识别，改名骗不过去。
export const CHAT_BACKGROUND_FORMATS = new Set(['png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp', 'avif']);
// 取景 = 自由裁剪区域 crop（图片内的相对矩形，见下方 chatBackgroundCrop）。
// position_* / zoom 是**旧模型的遗留输入**：旧模型把取景框比例锁死成对话区比例，只有
// "缩放 + 位置"两个自由度，于是「填满」「完整显示」两个预置态必然有一个方向自由度恰好
// 为 0（用户报障："取景框只能横向切割，不能竖向切割"）。crop 缺失时才用它们换算等价区域。
const CHAT_BACKGROUND_DEFAULT_POSITION = 50;
const CHAT_BACKGROUND_DEFAULT_ZOOM = 1;
// 与后端 CHAT_BACKGROUND_MIN/MAX_ZOOM 同口径（后端是权威，这里只做前端收敛）。
const CHAT_BACKGROUND_MIN_ZOOM = 0.05;
const CHAT_BACKGROUND_MAX_ZOOM = 4;
// 与后端 CHAT_BACKGROUND_MIN_CROP 同口径：取景区域的最小边长（图片比例）。
export const CHAT_BACKGROUND_MIN_CROP = 0.02;

// /api/file 的 URL 形状唯一定义点（03-media.js 的 fileUrl 复用它）。
// 放在 01-core 而不是 03-media：01-core 是底层模块，反向 import 03-media 会形成循环依赖。
export function localFileUrl(source) {
  return `/api/file?token=${encodeURIComponent(state.token)}&path=${encodeURIComponent(String(source || ''))}`;
}

// Agent 头像取值：`avatar` 字段要么是后端生成的头像**文件名**（`<id>_<hash>.webp`，
// 见 naiba/storage/avatars.py::is_avatar_filename），要么是内置 Agent 的 **emoji 字形**。
// 两者必须分清：emoji 当文件名拼进 `/api/agents/avatar/` 只会得到一张破图。
// 放在 01-core 是因为 04-messages.js 与 09-settings.js 都要用（底层模块，无循环依赖）。
const AVATAR_FILE_RE = /^[A-Za-z0-9_-]+\.webp$/;
// 只把「短字形」当 emoji：历史遗留的长字符串（老文件名等）继续走 <img> 去 404，
// 不要把它当文本画到头像位上。
const AVATAR_EMOJI_MAX_LENGTH = 8;

export function agentAvatarFile(agent) {
  const value = String(agent?.avatar || '').trim();
  return AVATAR_FILE_RE.test(value) && value.includes('_') ? value : '';
}

export function agentAvatarEmoji(agent) {
  const value = String(agent?.avatar || '').trim();
  if (!value || agentAvatarFile(agent)) return '';
  return value.length <= AVATAR_EMOJI_MAX_LENGTH ? value : '';
}

export function agentAvatarSrc(agent) {
  const value = String(agent?.avatar || '').trim();
  if (!value || agentAvatarEmoji(agent)) return '';
  // `<img src>` 带不了 Authorization 头：手机/局域网靠查询串口令（同 localFileUrl 口径），
  // 否则头像请求一律 401，头像位上只剩破图。
  const url = `/api/agents/avatar/${encodeURIComponent(value)}`;
  return state.token ? `${url}?token=${encodeURIComponent(state.token)}` : url;
}

// 几何量缓存：取景要按「图片原始比例 q」与「对话区盒子比例 r」算百分比尺寸。
// 两个值都不便宜（q 要探针、r 要量布局），所以只在打开/尺寸变化时算一次，拖拽时复用
// ——applyChatBackground 每次拖拽都会调用，绝不能在里面 measure（会逐帧强制布局）。
const chatBackgroundGeometry = { imageAspect: 0, boxAspect: 0 };

function readStoredChatBackground() {
  try {
    const raw = readStoredJson(CHAT_BACKGROUND_KEY, {});
    return {
      image: typeof raw.image === 'string' ? raw.image : '',
      opacity: clampChatBackgroundOpacity(raw.opacity),
      crop: normalizeChatBackgroundCrop(raw.crop),
      position_x: clampChatBackgroundPosition(raw.position_x),
      position_y: clampChatBackgroundPosition(raw.position_y),
      zoom: clampChatBackgroundZoom(raw.zoom),
      // 上次探到的图片比例：首屏要靠它算取景，否则要先渲染一帧 cover 再跳（闪跳）。
      aspect: Number(raw.aspect) > 0 ? Number(raw.aspect) : 0,
    };
  } catch (_) {
    return { image: '', opacity: CHAT_BACKGROUND_DEFAULT_OPACITY, aspect: 0 };
  }
}

export function clampChatBackgroundOpacity(value) {
  const opacity = Number(value);
  if (!Number.isFinite(opacity)) return CHAT_BACKGROUND_DEFAULT_OPACITY;
  return Math.min(1, Math.max(CHAT_BACKGROUND_MIN_OPACITY, opacity));
}

export function clampChatBackgroundPosition(value) {
  const position = Number(value);
  if (!Number.isFinite(position)) return CHAT_BACKGROUND_DEFAULT_POSITION;
  return Math.min(100, Math.max(0, position));
}

export function clampChatBackgroundZoom(value) {
  const zoom = Number(value);
  if (!Number.isFinite(zoom)) return CHAT_BACKGROUND_DEFAULT_ZOOM;
  return Math.min(CHAT_BACKGROUND_MAX_ZOOM, Math.max(CHAT_BACKGROUND_MIN_ZOOM, zoom));
}

// 图片原始比例 q（宽/高）：探针拿到后写入；0 = 未知（此时回落 cover）。
export function setChatBackgroundImageAspect(aspect) {
  const value = Number(aspect);
  chatBackgroundGeometry.imageAspect = Number.isFinite(value) && value > 0 ? value : 0;
  return chatBackgroundGeometry.imageAspect;
}

export function chatBackgroundImageAspect() {
  return chatBackgroundGeometry.imageAspect;
}

function chatBackgroundLayer() {
  return $('#appBackdrop') || $('.chat-backdrop') || $('#messages');
}

// 背景层、裁剪白板和设置缩略图共用实际铺图区域的比例。
// 全屏层未显示时按视口预先计算，首次选图无需等待 ResizeObserver。
export function refreshChatBackgroundGeometry() {
  const layer = chatBackgroundLayer();
  const rect = layer?.getBoundingClientRect?.();
  const width = rect?.width || (layer?.id === 'appBackdrop' ? window.innerWidth : 0);
  const height = rect?.height || (layer?.id === 'appBackdrop' ? window.innerHeight : 0);
  const aspect = width > 0 && height > 0 ? width / height : 0;
  const changed = Math.abs(aspect - chatBackgroundGeometry.boxAspect) > 0.001;
  chatBackgroundGeometry.boxAspect = aspect;
  if (changed) applyChatBackground({});
  return aspect;
}

export function chatBackgroundBoxAspect() {
  return chatBackgroundGeometry.boxAspect;
}

// 「填满」区域：图片内最大的、比例等于背景层比例（r）的居中矩形。
// 取景框可自由改形状后，"填满"从"唯一的框形状"降级成一键预置，语义没变。
export function chatBackgroundFillCrop() {
  const q = chatBackgroundGeometry.imageAspect;
  const r = chatBackgroundGeometry.boxAspect;
  if (!(q > 0) || !(r > 0)) return { x: 0, y: 0, w: 1, h: 1 };
  const width = Math.min(1, r / q);
  const height = Math.min(1, q / r);
  return { x: (1 - width) / 2, y: (1 - height) / 2, w: width, h: height };
}

// 取景区域收敛：边长至少 CHAT_BACKGROUND_MIN_CROP，整体不许越出图片（越界按图片边界推回）。
// 编辑器每次拖拽/缩放都过它 → "框跑到图片外"这种状态在数据层就不可能存在（也就不会出现
// 用户拖了半天却什么都没发生：现在的框永远在图片里，两个方向都永远有可动空间）。
export function clampChatBackgroundCrop(crop) {
  const raw = crop && typeof crop === 'object' ? crop : {};
  const width = Math.min(1, Math.max(CHAT_BACKGROUND_MIN_CROP, Number(raw.w) || 0));
  const height = Math.min(1, Math.max(CHAT_BACKGROUND_MIN_CROP, Number(raw.h) || 0));
  const x = Math.min(1 - width, Math.max(0, Number(raw.x) || 0));
  const y = Math.min(1 - height, Math.max(0, Number(raw.y) || 0));
  return { x, y, w: width, h: height };
}

// 本地归一化（与后端 normalize_chat_background_crop 同口径）：结构不可用 → null（= 自动）。
function normalizeChatBackgroundCrop(value) {
  if (!value || typeof value !== 'object') return null;
  const numbers = {};
  for (const key of ['x', 'y', 'w', 'h']) {
    const number = Number(value[key]);
    if (!Number.isFinite(number)) return null;
    numbers[key] = number;
  }
  // 宽高非正 = "没有取景" → 回落自动（与后端同口径，别把它收敛成一条缝）。
  if (!(numbers.w > 0) || !(numbers.h > 0)) return null;
  return clampChatBackgroundCrop(numbers);
}

// 当前生效的取景区域：crop 优先；缺失时按旧模型（zoom + 位置）换算等价区域，再收敛进图片。
// 换算对"填满 / 完整显示"这两个预置态是**逐像素等价**的（旧模型的框比例恒等于对话区比例，
// 新模型算出来是同一个矩形），只有"缩到比对话区还小、四周全靠留白"的特例会被收敛成
// "整张图等比铺"——后者的观感更好，且留白照旧由模糊底补上。
export function chatBackgroundCrop(background = state.chatBackground || {}) {
  const explicit = background?.crop;
  if (explicit && Number(explicit.w) > 0 && Number(explicit.h) > 0) {
    return clampChatBackgroundCrop(explicit);
  }
  const zoom = clampChatBackgroundZoom(background?.zoom);
  if (Math.abs(zoom - 1) < 1e-6) return chatBackgroundFillCrop();
  const q = chatBackgroundGeometry.imageAspect;
  const r = chatBackgroundGeometry.boxAspect;
  if (!(q > 0) || !(r > 0)) return { x: 0, y: 0, w: 1, h: 1 };
  // 旧模型：可见区宽 = 1/zoom（图片单位）、高 = 宽 × q/r；左上角 = (1 - 宽) × 位置% / 100。
  const width = 1 / zoom;
  const height = width * q / r;
  return clampChatBackgroundCrop({
    x: (1 - width) * clampChatBackgroundPosition(background?.position_x) / 100,
    y: (1 - height) * clampChatBackgroundPosition(background?.position_y) / 100,
    w: width,
    h: height,
  });
}

// 「缩放」读数：相对「填满」的线性倍率（= sqrt(填满面积 / 取景面积)）。
// 对比例等于对话区的取景，它与旧模型的 zoom 数值**完全一致**（迁移不改读数）；
// 自由形状的取景则是一个同样单调的近似读数（滑杆/滚轮只做等比缩放，不会改形状）。
export function chatBackgroundCropScale(crop = chatBackgroundCrop()) {
  const fill = chatBackgroundFillCrop();
  const area = Math.max(1e-9, Math.abs(crop.w * crop.h));
  return Math.sqrt((fill.w * fill.h) / area);
}

// 缩放滑杆范围：下限 = 整张图（取景最大），上限 = 最小取景（封顶 CHAT_BACKGROUND_MAX_ZOOM）。
export function chatBackgroundCropScaleLimits() {
  const fill = chatBackgroundFillCrop();
  const fillArea = Math.max(1e-9, fill.w * fill.h);
  return {
    min: Math.min(1, Math.sqrt(fillArea)),
    max: Math.min(CHAT_BACKGROUND_MAX_ZOOM, Math.sqrt(fillArea) / CHAT_BACKGROUND_MIN_CROP),
  };
}

// 把取景区域映射成 CSS：图片按"取景块等比铺满对话区（contain-fit，不拉伸）"来画，
// 再解出让取景块居中的 background-position 百分比。留白（未被取景层覆盖的地方）由
// .chat-bg-blur 的模糊底补上——所以这里只负责"铺得对不对"，不负责盖满。
// 百分比相对元素自身盒子解析，因此真实对话区（大盒子）与白板/缩略图（小盒子、同比例）
// 渲染出的取景完全一致：编辑器里调的就是关掉后看到的。
// 未知 q/r 时返回 null → CSS 回落 `cover`/居中（无几何信息时的默认观感）。
function chatBackgroundFit(crop) {
  const q = chatBackgroundGeometry.imageAspect;
  const r = chatBackgroundGeometry.boxAspect;
  if (!(q > 0) || !(r > 0)) return null;
  const regionAspect = q * crop.w / crop.h;
  const fitWidth = regionAspect >= r;
  let sizeX;   // 图片的绘制宽度（相对对话区宽度的百分比）
  let sizeY;   // 图片的绘制高度（相对对话区高度的百分比）
  if (fitWidth) {
    // 取景块比对话区"更宽" → 按宽度顶满（高度自然不满，露出模糊底）。
    sizeX = 100 / crop.w;
    sizeY = sizeX * r / q;
  } else {
    sizeY = 100 / crop.h;
    sizeX = sizeY * q / r;
  }
  const denominatorX = 1 - sizeX / 100;
  const denominatorY = 1 - sizeY / 100;
  const positionX = Math.abs(denominatorX) > 1e-6
    ? 100 * (0.5 - (crop.x + crop.w / 2) * sizeX / 100) / denominatorX : 50;
  const positionY = Math.abs(denominatorY) > 1e-6
    ? 100 * (0.5 - (crop.y + crop.h / 2) * sizeY / 100) / denominatorY : 50;
  return {
    // 另一轴用原图比例换算，编辑器定格期间即使窗口变化也不会拉伸图片。
    size: fitWidth ? `${sizeX.toFixed(2)}% auto` : `auto ${sizeY.toFixed(2)}%`,
    position: `${positionX.toFixed(2)}% ${positionY.toFixed(2)}%`,
    // 取景块形状正好等于对话区形状 → 铺满，不需要模糊底。
    covered: Math.abs(regionAspect - r) < 0.002,
  };
}

// 背景层 / 白板 / 缩略图的**唯一写入点**：写 :root 上的 CSS 变量，三处共用同一组变量，
// 所以强度、位置、缩放不可能出现"某个视图没跟上"。
export function applyChatBackground(background = {}) {
  const previous = state.chatBackground || {};
  const next = {
    image: String(background.image ?? previous.image ?? ''),
    opacity: clampChatBackgroundOpacity(background.opacity ?? previous.opacity),
    // crop 的显式 null = 恢复"自动"（按对话区比例取最大区域），所以必须看键在不在，
    // 用 ?? 会把 null 当"没给"吞掉，结果就是"清不掉取景"。
    crop: 'crop' in background ? normalizeChatBackgroundCrop(background.crop) : (previous.crop ?? null),
    // 旧字段只维护不写回：crop 缺失时它们是换算输入（旧客户端/旧配置的升级路径）。
    position_x: clampChatBackgroundPosition(background.position_x ?? previous.position_x),
    position_y: clampChatBackgroundPosition(background.position_y ?? previous.position_y),
    zoom: clampChatBackgroundZoom(background.zoom ?? previous.zoom),
  };
  state.chatBackground = next;
  const root = document.documentElement;
  root.style.setProperty('--chat-bg-opacity', String(next.opacity));
  // 有没有背景图是「另一层背景要不要显示」的总开关：工作台也铺聊天背景，
  // 容器底色需要据此让位（见 styles.css 的 data-chat-bg 规则）。
  root.dataset.chatBg = next.image ? 'on' : 'off';
  const fit = next.image ? chatBackgroundFit(chatBackgroundCrop(next)) : null;
  // 取景块形状 ≠ 对话区形状时铺不满，留白交给同图的模糊底（"完整显示"等状态本来就这样）。
  root.dataset.chatBgCover = !next.image || !fit || fit.covered ? '1' : '0';
  if (next.image) {
    root.style.setProperty('--chat-bg-image', `url("${localFileUrl(next.image)}")`);
    if (fit) {
      root.style.setProperty('--chat-bg-size', fit.size);
      root.style.setProperty('--chat-bg-position', fit.position);
    } else {
      // 几何未知：让 CSS 用默认的 cover/居中（无取景信息时的默认观感），别拿旧尺寸硬套新图。
      root.style.removeProperty('--chat-bg-size');
      root.style.removeProperty('--chat-bg-position');
    }
    if (chatBackgroundGeometry.boxAspect > 0) {
      root.style.setProperty('--chat-bg-ratio', String(chatBackgroundGeometry.boxAspect));
    }
  } else {
    root.style.removeProperty('--chat-bg-image');
    root.style.removeProperty('--chat-bg-size');
    root.style.removeProperty('--chat-bg-position');
  }
  const preview = $('#chatBackgroundPreview');
  if (preview) preview.hidden = !next.image;
  try {
    // aspect 一起缓存：首屏预渲染要用它算取景，否则会"先 cover 再跳一下"。
    localStorage.setItem(CHAT_BACKGROUND_KEY, JSON.stringify({
      ...next,
      aspect: chatBackgroundGeometry.imageAspect || undefined,
    }));
  } catch (_) { /* storage disabled */ }
  return next;
}

// bootstrap 完成后调用：服务端值优先，并顺手处理"图片已不存在"的死链设置。
export async function syncChatBackgroundFromBootstrap(bootstrap) {
  const configured = bootstrap?.settings?.chat_background;
  const local = readStoredChatBackground();
  // 先用本地缓存（含上次探到的图片比例）画一帧：首屏不会因为几何未知而闪一下。
  if (!chatBackgroundImageAspect() && local.aspect) setChatBackgroundImageAspect(local.aspect);
  applyChatBackground({
    image: configured?.image ?? local.image,
    opacity: configured?.opacity ?? local.opacity,
    // 服务端给了 chat_background 就以它的 crop 为准（含显式 null = 自动）；老服务端没有该
    // 字段时用本地缓存，再靠下面的 position/zoom（旧模型字段）兜底换算。
    crop: configured ? normalizeChatBackgroundCrop(configured.crop) : (local.crop ?? null),
    position_x: configured?.position_x ?? local.position_x,
    position_y: configured?.position_y ?? local.position_y,
    zoom: configured?.zoom ?? local.zoom,
  });
  const configuredImage = String(configured?.image || '');
  if (!configuredImage) {
    setChatBackgroundImageMissing(false);
    return state.chatBackground;
  }
  refreshChatBackgroundGeometry();
  // 图片可能已被缓存清理 / 换机器后 data_dir 迁移失效：探一次拿回图片原始比例 q
  // （取景要靠 q 才算得出来）。探针失败**只标记「暂不可用」，绝不动态清空设置**——
  // 旧实现就地 clearChatBackgroundSetting()，一次探针失败（网络抖动、启动顺序、
  // 文件被清理）就永久丢掉用户背景，还找不到回来（用户报障：更新后背景图消失）。
  const probe = await probeChatBackgroundImage(localFileUrl(configuredImage));
  if (!probe) {
    setChatBackgroundImageMissing(true);
    toast('背景图文件暂不可用，设置已保留；可在「设置 → 外观 → 聊天背景」重新选择');
    return state.chatBackground;
  }
  setChatBackgroundImageMissing(false);
  const aspect = probe.naturalWidth / probe.naturalHeight;
  if (Number.isFinite(aspect) && aspect > 0 && Math.abs(aspect - chatBackgroundImageAspect()) > 0.0001) {
    setChatBackgroundImageAspect(aspect);
    // q 到位后重画一次：首次（本地缓存没有 aspect 时）这一笔会把取景补正到精确值。
    applyChatBackground({});
  }
  return state.chatBackground;
}

// 探针：成功返回已解码的 Image（naturalWidth/Height 可用于算比例），失败返回 null。
function probeChatBackgroundImage(url) {
  return new Promise((resolve) => {
    const probe = new Image();
    probe.onload = () => resolve(probe);
    probe.onerror = () => resolve(null);
    probe.src = url;
  });
}

// 背景图"文件是否可用"状态的 UI 回调（15-bind-events 启动时注册一次）：
// 01-core 是低层模块，不能反向 import 设置面板；探针是异步的，状态回来后要让卡片重画。
let chatBackgroundMissingHook = null;

export function onChatBackgroundMissingChange(hook) {
  chatBackgroundMissingHook = typeof hook === 'function' ? hook : null;
}

// 状态唯一写入点：只改标记 + 通知 UI，**不碰设置**（设置只有用户主动操作才会被改写）。
function setChatBackgroundImageMissing(missing) {
  const next = Boolean(missing);
  if (state.chatBackgroundImageMissing === next) return next;
  state.chatBackgroundImageMissing = next;
  try {
    chatBackgroundMissingHook?.();
  } catch (error) {
    console.warn('背景图可用性回调失败：', error);
  }
  return next;
}

// 重探当前背景图（换图成功后调用）：返回"这张图是否可用"。
export async function refreshChatBackgroundImageStatus() {
  const image = String(state.chatBackground?.image || '');
  if (!image) {
    setChatBackgroundImageMissing(false);
    return false;
  }
  const probe = await probeChatBackgroundImage(localFileUrl(image));
  // 探针期间又换了图：这次结果作废（卡片显示的是另一张图的状态）。
  if (String(state.chatBackground?.image || '') !== image) return !state.chatBackgroundImageMissing;
  const wasMissing = state.chatBackgroundImageMissing;
  const missing = !probe;
  setChatBackgroundImageMissing(missing);
  if (wasMissing && !missing) {
    // 图又回来了（用户补回文件 / 恢复被清理的缓存）：同值写回不会触发浏览器重新加载，
    // 先摘掉变量再挂回去，背景才会真的重新出现（不必重启）。
    const root = document.documentElement;
    root.style.removeProperty('--chat-bg-image');
    applyChatBackground({});
  }
  return !missing;
}

// 编辑器/设置面板打开前也可以主动探一次（换图后要立刻拿到新 q）。
export async function probeChatBackgroundImageAspect(path) {
  const target = String(path || '');
  const probe = await probeChatBackgroundImage(localFileUrl(target));
  // 探的正好是当前背景图（编辑器打开、启动同步都走这里）：顺手刷新可用性标记。
  if (target && target === String(state.chatBackground?.image || '')) {
    setChatBackgroundImageMissing(!probe);
  }
  if (!probe) return 0;
  const aspect = probe.naturalWidth / probe.naturalHeight;
  setChatBackgroundImageAspect(aspect);
  return chatBackgroundImageAspect();
}

// 允许写进 config.json 的字段（服务端对未知字段整份拒绝）；`state.chatBackground` 之外的
// 运行时标记（image_missing 之类）永远不许混进请求体。
const CHAT_BACKGROUND_WRITABLE_KEYS = ['image', 'opacity', 'crop', 'position_x', 'position_y', 'zoom'];

// 保存背景设置（唯一写入通道）。失败时抛出，由调用方决定怎么提示。
// **只提交本次增量**：服务端本就是"当前值 + 增量"的合并语义；整份提交会让"只改透明度"
// 顺带把 image 重新校验一遍——背景图文件失效时用户连强度滑杆都调不了（只能看到
// 「保存失败：背景图文件不存在」）。
export async function saveChatBackground(patch = {}) {
  const next = applyChatBackground({ ...state.chatBackground, ...patch });
  const payload = {};
  for (const key of CHAT_BACKGROUND_WRITABLE_KEYS) {
    if (key in patch) payload[key] = next[key];
  }
  const result = await api('/api/settings', { method: 'POST', body: { chat_background: payload } });
  const saved = result?.settings?.chat_background || result?.chat_background;
  if (saved) applyChatBackground(saved);
  if (state.bootstrap?.settings) state.bootstrap.settings.chat_background = saved || next;
  // 图片路径被写入（换图 / 撤销旋转）→ 重探可用性：新图刚上传过，旧图却未必还在磁盘上。
  if ('image' in payload) void refreshChatBackgroundImageStatus();
  // 用户一旦设了聊天背景，就说明他想用背景——模型皮肤会让位（两者都铺对话区整块，
  // 叠在一起会互相糊住）。
  // 两件事必须一起做，缺一个都会出问题：
  // 1) 当前是模型皮肤 → 换成最近用过的配色皮肤，不硬切紫藤（别把用户挑的色相也改掉）；
  // 2) **切到手动模式**。只换皮肤不够：模式若还是 auto，用户下次一换模型，自动换肤
  //    又会把皮肤切回模型皮肤、把他刚设好的背景重新盖住——这一步是「设背景」这个
  //    动作在语义上就属于手动选择。
  // 只在**确实有背景图**时才动：清空背景、单改取景/强度都不触发。
  if (String(state.chatBackground?.image || '').trim()) {
    const appearance = state.appearance || {};
    const patch = {};
    if (isModelSkin(appearance.skin)) patch.skin = lastColorSkinOrDefault();
    if (appearance.skin_mode !== 'manual') patch.skin_mode = 'manual';
    if (Object.keys(patch).length) await saveAppearance(patch);
  }
  return state.chatBackground;
}

// 「清除背景」（用户主动）与"图片失效兜底"共用：先清设置（清完才不再算"在用"），
// 再尽力回收旧文件。**只有这里、只有用户点「清除背景」才会把 image 写回空串。**
export async function clearChatBackgroundSetting({ reclaim = '' } = {}) {
  const previous = String(state.chatBackground?.image || '');
  setChatBackgroundImageMissing(false);
  applyChatBackground({ image: '' });
  try {
    await saveChatBackground({ image: '' });
  } catch (_) {
    // 服务端不可达时本地已清空，下次启动同步会再试一次；不把这里变成未捕获的拒绝。
  }
  const target = String(reclaim || previous || '');
  if (target) {
    // 回收失败不影响"已清除"（文件有引用或已被清理时服务端会拒绝）。
    api('/api/uploads/delete', { method: 'POST', body: { path: target } }).catch(() => { /* 交给清理机制 */ });
  }
  return state.chatBackground;
}

export const $ = (selector) => document.querySelector(selector);
export const $$ = (selector) => [...document.querySelectorAll(selector)];

export const emptyStateElement = $('#emptyState');

// 顶层应用视图的唯一状态写入口。模块只负责各自业务生命周期，不能再各自
// 改按钮、hidden 和 data-studio，避免 chat/studio/super-agent 三套状态漂移。
export function setMemberRevisionDraft(messageId) {
  state.memberRevisionOf = messageId;
  const chip = $('#memberRevisionChip');
  if (chip) chip.hidden = !messageId;
}

export function setAppView(view) {
  const next = !state.memberConversationId && ['chat', 'studio', 'super-agent'].includes(view) ? view : 'chat';
  // 离开对话视图先收口对话侧栏的临时状态（批量管理的勾选）。
  if (next !== 'chat') appViewLeaveChat?.();
  const previousView = state.appView;
  state.appView = next;
  if (previousView !== next) document.dispatchEvent(new CustomEvent('naiba:app-view', { detail: { previousView, next } }));
  document.body.dataset.appView = next;
  document.body.dataset.studio = next === 'studio' ? 'on' : 'off';
  $('#studioView')?.toggleAttribute('hidden', next !== 'studio');
  $('#superAgentView')?.toggleAttribute('hidden', next !== 'super-agent');
  $('#messages')?.toggleAttribute('hidden', next !== 'chat');
  $('#chatBackdrop')?.toggleAttribute('hidden', next !== 'chat');
  if (next !== 'chat') $('#chatStatusBar')?.setAttribute('hidden', '');
  $('#turnRail')?.toggleAttribute('hidden', next !== 'chat');
  $('.composer-wrap:not(.edit-placeholder)')?.toggleAttribute('hidden', next !== 'chat');
  $('.topbar')?.toggleAttribute('hidden', next !== 'chat');
  $('#sidebarWorkspaceHeader')?.toggleAttribute('hidden', next !== 'chat');
  $('#sidebarWorkspaceTree')?.toggleAttribute('hidden', next !== 'chat');
  document.dispatchEvent(new CustomEvent('naiba:close-chat-status'));
  document.dispatchEvent(new CustomEvent('naiba:tasks-changed'));
  $('#sidebarStudioNav')?.toggleAttribute('hidden', next !== 'studio');
  for (const [id, active] of [['openChatMode', next === 'chat'], ['openStudio', next === 'studio'], ['openSuperAgent', next === 'super-agent']]) {
    const button = $(`#${id}`);
    if (!button) continue;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
  }
  return next;
}

// 侧栏底部唯一的状态指示灯（#serverDot）：绿=服务已建立，红=连不上服务端。
// 只在网络层失败（服务端没开/端口不通）时亮红；HTTP 4xx/5xx 说明服务在线，仍是绿。
export function setServerStatus(ok) {
  const dot = $('#serverDot');
  if (!dot) return;
  const connected = Boolean(ok);
  dot.classList.toggle('connected', connected);
  dot.classList.toggle('error', !connected);
  const label = connected ? '服务已连接' : '无法连接服务端';
  dot.title = label;
  dot.setAttribute('aria-label', label);
}

export async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  if (options.body && typeof options.body !== 'string' && !(options.body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(options.body);
  }
  let response;
  try {
    response = await fetch(path, { ...options, headers });
  } catch (error) {
    if (!path.startsWith('/api/bootstrap/')) setServerStatus(false);
    throw error;
  }
  setServerStatus(true);
  const payload = await response.json().catch(error => {
    if (response.ok && (path === '/api/bootstrap' || options.headers?.['X-Cat-Startup'] || options.signal?.aborted)) throw error;
    return {};
  });
  if (!response.ok) {
    const error = new Error(payload.error || `HTTP ${response.status}`);
    error.status = response.status;
    // 保留响应体：有些接口的错误体带可操作信息（如 403 + needs_confirm，前端据此弹确认框），
    // 只留 status 就只能靠猜。
    error.payload = payload;
    throw error;
  }
  return payload;
}

export function toast(message) {
  const element = $('#toast');
  // 模态 <dialog> 在浏览器 top layer：body 上的 fixed 浮层（哪怕 z-index 再高）都会被整块盖住，
  // 表现为"在设置/Agent 弹层里点按钮，底部提示看不见"。与右键菜单同一解法（§九.50）：
  // 有模态弹层时把 toast 挂进该弹层内部（fixed 定位不受祖先 overflow 裁剪），没有则回到 body。
  const container = topLayerContainer();
  if (element.parentElement !== container) container.append(element);
  element.textContent = message;
  if (typeof element.show === 'function' && !element.open) {
    element.show();
  }
  element.classList.remove('show');
  // 强制一次重排再显示，确保每次都能播放淡入动画
  void element.offsetWidth;
  element.classList.add('show');
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => {
    element.classList.remove('show');
    if (typeof element.close === 'function' && element.open) {
      element.close();
    }
  }, 2200);
}

export async function copyText(text) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch (_) {
      // WebView and LAN HTTP pages may not grant the Clipboard API permission.
    }
  }

  const textarea = document.createElement('textarea');
  textarea.value = text;
  textarea.setAttribute('readonly', '');
  textarea.style.position = 'fixed';
  textarea.style.left = '-9999px';
  document.body.append(textarea);
  textarea.select();
  const copied = document.execCommand('copy');
  textarea.remove();
  if (!copied) throw new Error('浏览器未允许访问剪贴板');
}

export let contextMenuSelection = '';
export let contextMenuPreviousFocus = null;
export let contextMenuMode = 'selection'; // 'selection' | 'edit'
export let contextMenuTarget = null;
export let contextMenuRangeStart = 0;
export let contextMenuRangeEnd = 0;

/**
 * 触发浏览器「保存到本地」：给同一个 URL 加 `download=1`（后端据此发 `Content-Disposition:
 * attachment`，见 §九.135 第 3 项），文件名从 URL 的 `path` 参数里解出来，交给 `<a download>` 兜底。
 *
 * 为什么是同源才加参数：外链（ComfyUI 之外的图床等）加了也没意义，反而可能被对方当成未知参数；
 * 而跨源 URL 的 `<a download>` 本来就被浏览器忽略（安全模型），只能靠对方自己的响应头。
 *
 * 桌面 exe 的「另存为」不走这里——WebView2 里 `<a download>` 行为不可靠，走 pywebview 的
 * 保存对话框（见 03-media 的 chip 动作条与 launcher 的 JsApi）。
 */
export function triggerDownload(rawUrl) {
  const text = String(rawUrl || '');
  if (!text) return false;
  let href = text;
  let name = '';
  try {
    const parsed = new URL(text, location.origin);
    const source = String(parsed.searchParams.get('path') || parsed.pathname || '');
    name = decodeURIComponent(source.split(/[\\/]/).filter(Boolean).pop() || '');
    if (parsed.origin === location.origin) {
      parsed.searchParams.set('download', '1');
      href = parsed.toString();
    }
  } catch (_error) {
    // 不是可解析的 URL：原样交给浏览器（极少见，但别因此吞掉用户的点击）。
  }
  const link = document.createElement('a');
  link.href = href;
  if (name) link.download = name;
  link.rel = 'noopener';
  document.body.append(link);
  link.click();
  link.remove();
  return true;
}

// 粗指针设备（手机 / 平板触屏）判定。**判据只用媒体查询，不用宽度**：把窗口拖窄的桌面浏览器
// 仍然有物理 Shift 键，行为不该跟着窗口宽度变；外接键盘的平板则应当保留桌面语义。
// 用途是「Enter 到底算发送还是算换行」——虚拟键盘上敲不出 Shift，若沿用桌面语义，
// 手机用户永远敲不出换行（这正是 §九.135 第 1 项要修的东西）。
export function isCoarsePointer() {
  return Boolean(window.matchMedia?.('(pointer: coarse)')?.matches);
}

export function editableElement(target) {
  if (!(target instanceof Element)) return null;
  const editable = target.closest('textarea, input, [contenteditable="true"]');
  if (!editable) return null;
  if (editable instanceof HTMLInputElement
      && ['button', 'checkbox', 'color', 'file', 'hidden', 'image', 'radio', 'range', 'reset', 'submit'].includes(editable.type)) {
    return null;
  }
  return editable;
}

export function ensureContextMenu() {
  let menu = $('#textContextMenu');
  if (menu) return menu;
  menu = document.createElement('div');
  menu.id = 'textContextMenu';
  menu.className = 'text-context-menu';
  menu.setAttribute('role', 'menu');
  menu.setAttribute('aria-label', '文本操作');
  menu.hidden = true;
  document.body.append(menu);
  return menu;
}

export function setContextMenuItems() {
  const menu = ensureContextMenu();
  if (contextMenuMode === 'edit') {
    menu.setAttribute('aria-label', '文本框操作');
    menu.innerHTML = `
      <button type="button" role="menuitem" data-context-action="undo">撤销</button>
      <button type="button" role="menuitem" data-context-action="redo">重做</button>
      <button type="button" role="menuitem" data-context-action="cut">剪切</button>
      <button type="button" role="menuitem" data-context-action="copy">复制</button>
      <button type="button" role="menuitem" data-context-action="paste">粘贴</button>
      <button type="button" role="menuitem" data-context-action="delete">删除</button>
      <button type="button" role="menuitem" data-context-action="select-all">全选</button>`;
  } else {
    menu.setAttribute('aria-label', '选中文本操作');
    menu.innerHTML = `
      <button type="button" role="menuitem" data-context-action="copy">复制选中</button>
      <button type="button" role="menuitem" data-context-action="quote">快速发送</button>`;
  }
}

export function hideTextContextMenu() {
  const menu = $('#textContextMenu');
  if (menu) menu.hidden = true;
}

// 最上层的模态 <dialog>（浏览器 top layer）；没有则返回 body。
// 用途：模态弹层永远盖住 body 上的 fixed 元素（z-index 无效），浮层要么挂进它、要么用 popover。
// `:modal` 只匹配 showModal() 打开的对话框，可排除 toast（它是 <dialog> 但用 show()，非模态）。
export function topLayerContainer() {
  const open = [...document.querySelectorAll('dialog[open]')];
  const modals = open.filter((dialog) => {
    try {
      return dialog.matches(':modal');
    } catch (_) {
      return !dialog.classList.contains('toast');
    }
  });
  return modals.length ? modals[modals.length - 1] : document.body;
}

export function showTextContextMenu(event, selection = '', mode = 'selection', target = null) {
  const menu = ensureContextMenu();
  contextMenuSelection = selection;
  contextMenuMode = mode;
  contextMenuTarget = target;
  contextMenuPreviousFocus = document.activeElement;
  if (target && typeof target.selectionStart === 'number') {
    contextMenuRangeStart = target.selectionStart;
    contextMenuRangeEnd = target.selectionEnd;
  } else {
    contextMenuRangeStart = 0;
    contextMenuRangeEnd = 0;
  }
  setContextMenuItems();
  // 模态弹层在 top layer：body 上的 fixed 菜单会被弹层盖住（z-index 无效），
  // 必须把菜单挂进最上层那个弹层内部；没有弹层时挂回 body。
  const container = topLayerContainer();
  if (menu.parentElement !== container) container.append(menu);
  menu.hidden = false;
  const width = menu.offsetWidth;
  const height = menu.offsetHeight;
  menu.style.left = `${Math.max(6, Math.min(event.clientX, window.innerWidth - width - 6))}px`;
  menu.style.top = `${Math.max(6, Math.min(event.clientY, window.innerHeight - height - 6))}px`;
  // 不要自动聚焦菜单按钮，否则文本框会失焦，选中高亮会消失。
  // 文本框菜单的「粘贴」文案要看剪贴板里到底是什么（图片/文件/文本），异步问一次后回填。
  if (mode === 'edit') void refreshContextMenuPasteLabel();
}

// 「粘贴」的原生驱动由组合根注入（01-core 是底层模块，反向 import 12-chat-input 会成环）：
// { probe(): Promise<payload|null>, labelFor(payload): string, apply(): Promise<{handled,message}> }
let clipboardPasteDriver = null;

export function setClipboardPasteDriver(driver) {
  clipboardPasteDriver = driver || null;
}

// 离开对话视图时的收口回调由组合根注入（同一个防成环口径）：批量管理属于对话侧栏，
// 切到工作台 / 任务总管时必须退出，不能让勾选状态挂在一个看不见的列表上。
let appViewLeaveChat = null;

export function setAppViewLeaveChat(handler) {
  appViewLeaveChat = typeof handler === 'function' ? handler : null;
}

/** 回填「粘贴」文案。等待期间菜单可能已经关了/换成别的模式，每一处都要重新确认。 */
export async function refreshContextMenuPasteLabel() {
  const driver = clipboardPasteDriver;
  if (!driver || contextMenuMode !== 'edit') return;
  const menu = $('#textContextMenu');
  if (!menu || menu.hidden) return;
  const button = menu.querySelector('button[data-context-action="paste"]');
  if (!button) return;
  try {
    const payload = await driver.probe();
    if (contextMenuMode !== 'edit' || menu.hidden) return;
    const label = driver.labelFor(payload);
    if (label) button.textContent = label;   // 拿不到（文本/空/无桥）就保留默认的「粘贴」
  } catch (_) {
    /* 文案只是增强：探测失败不能影响菜单本身可用 */
  }
}

export function focusContextTarget() {
  const el = contextMenuTarget;
  if (!el) return;
  el.focus({ preventScroll: true });
  if (typeof el.setSelectionRange === 'function') {
    try {
      el.setSelectionRange(contextMenuRangeStart, contextMenuRangeEnd);
    } catch (_) { /* 忽略 */ }
  }
}

export function editableSelectedText() {
  const el = contextMenuTarget;
  if (!el) return '';
  if (typeof el.value === 'string') {
    if (typeof el.selectionStart === 'number' && typeof el.selectionEnd === 'number') {
      return el.value.substring(el.selectionStart, el.selectionEnd);
    }
    // number/email 等类型不暴露 selectionStart（恒为 null）：退化为整值复制，
    // 否则这些输入框右键「复制」永远提示"没有可复制的内容"。
    return el.value;
  }
  const sel = window.getSelection();
  return sel ? sel.toString() : '';
}

export function insertTextIntoEditable(text) {
  const el = contextMenuTarget;
  if (!el) return false;
  if (typeof el.value === 'string' && typeof el.selectionStart === 'number') {
    const start = el.selectionStart;
    const end = el.selectionEnd;
    el.value = el.value.slice(0, start) + text + el.value.slice(end);
    el.setSelectionRange(start + text.length, start + text.length);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  }
  if (el.isContentEditable) {
    el.focus();
    return document.execCommand('insertText', false, text);
  }
  return false;
}

// 「粘贴」按钮在两条程序化通道都不可用时的**唯一**提示。
// 不可用是常态而不是异常：`document.execCommand('paste')` 被所有现代浏览器禁用，
// `navigator.clipboard.readText()` 又要求安全上下文 + 用户授权，而手机经局域网
// `http://192.168.x.x:8765` 访问时连 `navigator.clipboard` 对象都没有。
// 提示必须给出**可行动作**（桌面 Ctrl+V / 手机长按系统菜单）——旧实现只说「浏览器未授权」，
// 用户照着这四个字没有任何下一步可走（§九.85）。
const PASTE_UNAVAILABLE_HINT = '浏览器不允许网页读剪贴板：请按 Ctrl+V，手机可长按输入框用系统菜单';

export async function runTextContextAction(action) {
  try {
    if (contextMenuMode === 'edit') {
      if (['undo', 'redo', 'cut', 'copy', 'paste', 'delete', 'select-all'].includes(action)) {
        focusContextTarget();
      }
      if (action === 'undo') {
        document.execCommand('undo');
        toast('已撤销');
      } else if (action === 'redo') {
        document.execCommand('redo');
        toast('已重做');
      } else if (action === 'cut') {
        if (document.execCommand('cut')) toast('已剪切');
        else toast('剪切失败：浏览器未授权');
      } else if (action === 'copy') {
        const text = editableSelectedText();
        if (text) {
          await copyText(text);
          toast('已复制');
        } else {
          toast('没有可复制的内容');
        }
      } else if (action === 'paste') {
        let ok = false;
        let handled = false;
        let message = '';
        // ① 桌面壳：先问原生剪贴板——图片/文件走这条路（系统右键菜单在 WebView2 里是关的，
        //    用户弹不出来，所以只能由自绘菜单承担"右键粘贴图片"）。
        if (clipboardPasteDriver) {
          try {
            const result = await clipboardPasteDriver.apply();
            handled = Boolean(result && result.handled);
            ok = handled;
            message = (result && result.message) || '';
          } catch (error) {
            handled = true;   // 桥出错也算处理过：别再去试注定失败的 execCommand
            message = `粘贴失败：${error.message}`;
          }
        }
        // ② 文本通道（原有行为）：execCommand → readText。
        if (!handled) {
          try { ok = document.execCommand('paste'); } catch (_) { /* 现代浏览器一律禁用，必然失败 */ }
          if (!ok && navigator.clipboard?.readText) {
            // 只有**安全上下文**（https / localhost / 桌面内嵌壳）才有这个对象；
            // 手机经局域网 http://192.168.x.x:8765 打开时它根本不存在，
            // 存在时也可能被权限拒绝（NotAllowedError）——两条都要落到同一句提示上。
            try {
              const text = await navigator.clipboard.readText();
              // **空串必须挡在这里**：剪贴板里是图片/文件时 Chromium 的 readText 会给出空串，
              // 而 insertTextIntoEditable('') 对 textarea 就是"把选中内容替换成空串"
              // （＝删掉用户选中的文字）并返回 true，还会误报"已粘贴"。
              if (typeof text === 'string' && text !== '') ok = insertTextIntoEditable(text);
            } catch (_) { /* 权限被拒：走下面的可行动提示 */ }
          }
          message = ok ? '已粘贴' : PASTE_UNAVAILABLE_HINT;
        }
        toast(message);
      } else if (action === 'delete') {
        const el = contextMenuTarget;
        if (el && typeof el.value === 'string' && typeof el.selectionStart === 'number') {
          if (el.selectionStart === el.selectionEnd) {
            toast('请先选择要删除的内容');
          } else {
            insertTextIntoEditable('');
            toast('已删除');
          }
        } else if (document.execCommand('delete')) {
          toast('已删除');
        } else {
          toast('删除失败');
        }
      } else if (action === 'select-all') {
        const el = contextMenuTarget;
        if (el && typeof el.select === 'function') el.select();
        else if (el && typeof el.setSelectionRange === 'function') el.setSelectionRange(0, el.value.length);
        else document.execCommand('selectAll');
      }
      return;
    }

    if (action === 'copy') {
      await copyText(contextMenuSelection);
      toast('已复制选中内容');
    } else if (action === 'quote') {
      const input = $('#messageInput');
      const quoted = `"${contextMenuSelection.trim()}"`;
      input.value = String(input.value || '').replace(/\s+$/, '') + quoted;
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
      input.dispatchEvent(new Event('input', { bubbles: true }));
      resizeTextarea();
      toast('已追加到输入框');
    }
  } catch (error) {
    toast(`操作失败：${error.message}`);
  } finally {
    hideTextContextMenu();
  }
}

// 程序化改输入框（快捷消息 / 技能引用 / @ 引用 / 选择按钮 / 编辑回填…）不会触发 input 事件，
// 因此发送按钮可用性等"单点写入"不会刷新。凡是以代码写 `#messageInput.value` 的地方，
// 改完必须调它一次：派发合成 input 事件，让 15-bind-events 的输入管线统一处理
// （resizeTextarea / renderInputMirror / updateSkillPopup / updateFilePopup /
// updateSendButtonState——发送按钮唯一写入点，见维护说明 §九.25）。
export function notifyComposerChanged(input = null) {
  const target = input || document.querySelector('#messageInput');
  if (target && typeof target.dispatchEvent === 'function') {
    target.dispatchEvent(new Event('input', { bubbles: true }));
  }
  return target;
}

export function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

// 请求标识（提词库生成/追问的 request_key 等）需要唯一，但不要求密码学强度。
// 局域网用 http 打开时不在安全上下文，`crypto.randomUUID` 直接不存在（手机实测
// 「一点生成就报 crypto.randomUUID is not a function」）；`getRandomValues` 在
// 非安全上下文仍可用，再退到时间戳 + 随机串。
export function randomUuid() {
  const cryptoApi = globalThis.crypto;
  if (typeof cryptoApi?.randomUUID === 'function') return cryptoApi.randomUUID();
  if (typeof cryptoApi?.getRandomValues === 'function') {
    const bytes = cryptoApi.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`;
}
export function restoreSafeHtml(escaped) {
  if (!String(escaped || '').includes('&lt;')) return String(escaped || '');
  const colors = new Set(['black','silver','gray','white','maroon','red','purple','fuchsia','green','lime','olive','yellow','navy','blue','teal','aqua','orange','aliceblue','transparent']);
  const decode = (s) => String(s).replace(/&quot;/g, '"').replace(/&#039;/g, "'").replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>');
  return String(escaped || '').replace(/&lt;!--[\s\S]*?--&gt;/gi, '').replace(/&lt;(\/?)(font|span|b|i|u|s)([\s\S]*?)&gt;/gi, (full, slash, name, raw) => {
    const tag = name.toLowerCase(); if (slash) return `</${tag}>`; const attrs = decode(raw).trim(); if (!attrs) return `<${tag}>`; if (!['font','span'].includes(tag)) return full;
    const m = attrs.match(/^color\s*=\s*["']([^"']+)["']$/i); if (!m) return full; const value = m[1].trim();
    if (!(/^#[0-9a-f]{3,8}$/i.test(value) || colors.has(value.toLowerCase()))) return full; return `<${tag} color="${escapeHtml(value)}">`;
  });
}

// 语言别名归一化：把常见标识归到同一套规则。
export function normalizeLanguage(language) {
  const lang = String(language || '').toLowerCase().trim();
  if (/^(js|javascript|jsx|mjs|cjs)$/.test(lang)) return 'js';
  if (/^(ts|typescript|tsx)$/.test(lang)) return 'ts';
  if (/^(py|python|python3)$/.test(lang)) return 'py';
  if (/^(json|json5|jsonc)$/.test(lang)) return 'json';
  if (/^(sh|bash|shell|zsh|powershell|ps1|cmd|bat)$/.test(lang)) return 'bash';
  if (/^(html|htm|xml|svg)$/.test(lang)) return 'html';
  if (/^(css|scss|less)$/.test(lang)) return 'css';
  if (/^(ya?ml)$/.test(lang)) return 'yaml';
  if (/^(java|c|cpp|csharp|cs|go|rust|rs|php|rb|ruby|swift|kt|kotlin|scala|sql)$/.test(lang)) return 'js';
  return '';
}

// ---- 手机端顶栏折叠：收起操作区，把被顶栏吃掉的高度还给会话区 ----
// 形态定义全在 CSS 的 ≤760px 块里（桌面上按钮根本不渲染、规则也不命中），JS 只负责切类与记忆选择：
// 收起 = 只留下拉箭头一条（API / Agent / 操作区 / 侧栏按钮全部隐藏，形态定义在 CSS
// `.topbar.compact > *:not(.topbar-collapse-toggle)`），点细条全部恢复。
// 与 setLeftSidebarCollapsed 同一套路（localStorage 记状态）。
const TOPBAR_COMPACT_KEY = 'naibaChatTopbarCompact';

export function setTopbarCompact(compact) {
  const topbar = $('.topbar');
  if (!topbar) return;
  const collapsed = Boolean(compact);
  topbar.classList.toggle('compact', collapsed);
  try {
    if (collapsed) localStorage.setItem(TOPBAR_COMPACT_KEY, '1');
    else localStorage.removeItem(TOPBAR_COMPACT_KEY);
  } catch (_error) {
    // 隐私模式 / 存储被禁：折叠本身仍要生效，只是不跨刷新保留。
  }
  const toggle = $('#toggleTopbarCompact');
  if (toggle) {
    const label = collapsed ? '展开顶栏' : '收起顶栏';
    toggle.title = label;
    toggle.setAttribute('aria-label', label);
    toggle.setAttribute('aria-expanded', String(!collapsed));
  }
}

export function restoreTopbarCompact() {
  let collapsed = false;
  try {
    collapsed = localStorage.getItem(TOPBAR_COMPACT_KEY) === '1';
  } catch (_error) {
    collapsed = false;
  }
  setTopbarCompact(collapsed);
}

// ---- 桌面顶栏容器降级（3.3.2）---------------------------------------------
// 顶栏的降级**不能按视口宽度判**：右侧文件 / 辅助面板一开，视口没变、主区却被吃掉
// 280-420px，媒体查询一条都不命中，于是在 1200 宽的窗口里就挤成一团（用户报障的截图）。
// 这里观察 .chat-main 的**实际宽度**，分两档挂 data-tb，样式全在 styles.css 的
// `@media (min-width: 761px)` 块里（手机端是 grid 多行布局，不需要也禁止收按钮文字）。
// 阈值 800 / 700 的来历（真实源码实例实测，面板开 + 轮次下拉可见）：
//   容器 ≥800 → 不降级：736 时操作区放得下（按钮全展开也只要 ~460px）；
//   700-800   → tight：收图标按钮文字 + 轮次 96px + 模型下拉 120px；
//   <700      → tightest：轮次 64px（还能认出「第 N 轮」）+ MCP 只留点 + 模型下拉 104px。
export const TOPBAR_TIGHT_MAX = 800;
export const TOPBAR_TIGHTEST_MAX = 700;

export function applyTopbarWidth(width) {
  const topbar = $('.topbar');
  if (!topbar) return;
  const px = Number(width);
  const tier = !Number.isFinite(px) || px <= 0
    ? ''
    : (px < TOPBAR_TIGHTEST_MAX ? 'tightest' : (px < TOPBAR_TIGHT_MAX ? 'tight' : ''));
  if (tier) topbar.setAttribute('data-tb', tier);
  else topbar.removeAttribute('data-tb');
}

export function watchTopbarWidth() {
  const main = $('.chat-main');
  const topbar = $('.topbar');
  if (!main || !topbar) return;
  // 判档口径 = 主区那一格的宽度（.chat-main 没有内边距，contentRect 与
  // getBoundingClientRect 等价；首帧那次用后者是因为拿不到 entry）。
  // 首帧先算一次：刷新页面时面板可能本来就是开的（file-panel-open 已在 DOM 里），
  // 不能等 ResizeObserver 的第一次回调——那会在首屏闪一下「未降级」的形态。
  applyTopbarWidth(main.getBoundingClientRect().width);
  if (typeof ResizeObserver !== 'function') {
    window.addEventListener('resize', () => applyTopbarWidth(main.getBoundingClientRect().width));
    return;
  }
  // 侧栏拖宽 / 文件面板开合 / 面板拖宽都只改 .chat-main 的宽度，不触发 window.resize。
  new ResizeObserver((entries) => {
    const entry = entries[entries.length - 1];
    const box = entry?.contentRect;
    applyTopbarWidth(box ? Math.round(box.width) : main.getBoundingClientRect().width);
  }).observe(main);
}

// 单条组合正则 + 线性扫描：token 先 escape 再包 span，输出安全的 HTML。
