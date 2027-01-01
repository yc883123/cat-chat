// ============================================================
// 15-bind-events.js —— 拆分自 public/app.js 第 6658-7653 行（阶段 5.1 按域拆分，跨文件引用零改动）
// ============================================================

import { $, $$, api, setMemberRevisionDraft, applyModelSkinFor, applyChatBackground, applyUiStyle, CHAT_BACKGROUND_FORMATS, CHAT_BACKGROUND_MIN_CROP, chatBackgroundCrop, chatBackgroundCropScale, chatBackgroundCropScaleLimits, chatBackgroundFillCrop, clampChatBackgroundCrop, clampChatBackgroundOpacity, clearChatBackgroundSetting, contextMenuPreviousFocus, copyText, draggedFileCache, editableElement, ensureContextMenu, escapeHtml, hideTextContextMenu, isCoarsePointer, onChatBackgroundMissingChange, setAppView, triggerDownload, previewAppearancePatch, probeChatBackgroundImageAspect, refreshChatBackgroundGeometry, restoreTopbarCompact, runTextContextAction, saveAppearance, saveChatBackground, setClipboardPasteDriver, setAppViewLeaveChat, setTopbarCompact, showTextContextMenu, state, toast, topLayerContainer, watchTopbarWidth } from "./01-core.js";
import { closeContextUsagePopover, closeImageLightbox, continueAfterContextWarning, ensureImageContextMenu, fileUrl, handleImageLightboxKey, hideFileActionMenu, hideImageContextMenu, initImageLightboxInteractions, isPywebview, openImageLightbox, positionContextUsagePopover, renderContextUsage, resetContextWarningResume, runImageContextAction, saveLocalFile, showFileActionMenu, showImageContextMenu, stepImageLightbox, toggleContextUsagePopover, updateContextComposerLock, updateSendButtonState } from "./03-media.js";
import { branchMessage, cancelActiveEdit, cancelCompaction, cancelSessionStart, confirmActiveEdit, deleteMessageFlow, fillContextResetSeed, initTurnRail, isNearBottom, jobWaitAction, openLocalCompaction, regenerateMessage, sendMessageToComfyui, setStickToBottom, startEditMessage, startNewSession, undoLastDelete } from "./04-messages.js";
import { authenticate, enableLanAccess, initialize } from "./05-bootstrap.js";
import { switchPermissionMode } from "./06-tasks-plans.js";
import { bindSettingFolder, settingFolderTarget, checkUpdate, closeAgentAbilityPopover, closeAgentHelpPopover, closeComposerModelPicker, composerModelChoice, composerPickerState, filterComposerModelPicker, handleComposerModelPickerClick, handleComposerModelPickerKey, installUpdate, applyUpdate, cancelUpdate, discardUpdate, dismissUpdateReady, saveUpdateProxy, syncUpdateFloat, syncUpdateProxyControls, renderUpdateProxyState, positionAgentAbilityPopover, positionAgentHelpPopover, positionComposerModelPicker, renderUpdateStatus, saveAgentSelection, saveComposerModelSelection, saveModelSelection, syncComposerModelPicker, toggleAgentAbilityPopover, toggleAgentHelpPopover, toggleComposerModelPicker, unloadConfiguredProviderModel, unloadProviderModel } from "./07-models-agents.js";
import { applySidebarViewPref, bindSidebarDragDrop, cancelTask, clearTerminalTasks, closeAgentPromptPresetPanel, closeBranchChainPanel, closeConversationMenu, closeSidebarViewMenu, conversationMenuTargetId, createWorkspace, deleteConversation, exitSidebarBatchMode, handleAgentPromptPresetPanelClick, importAgentCharacterCard, onComposerWorkspaceChange, onSidebarTreeClick, openAgentPromptPresetSaveDialog, openConversation, openRenameConversation, openSidebarViewMenu, positionAgentPromptPresetPanel, renderSidebar, renderSidebarWindow, runFullTextSearch, runSidebarBatchArchive, runSidebarBatchDelete, saveAgentPromptPreset, saveNewWorkspace, saveRenameConversation, setSidebarScrollRaf, sidebarBatchActive, sidebarBatchRunning, sidebarRowCache, sidebarScrollRaf, toggleAgentPromptPresetPanel, toggleConversationArchive, toggleSidebarBatchMode, toggleSidebarBatchSelectAll, setTaskLogOpen, setTaskLogStick, setWorkspaceSearchMode, syncSearchModeUi, SEARCH_DEBOUNCE_MS } from "./08-conversations.js";
import { addProvider, addSearchProfile, appearanceFormValues, applyProviderCapability, applyProviderModelCapabilities, applyProviderPreset, bindModelOverrideDialog, bindModelPickerDialog, cancelProviderEdit, hideLocalPickers, cleanImageCache, compactDatabase, copyProvider, deleteAgent, deleteProvider, deleteSearchProfile, hideAgentForm, handleMcpListClick, closeMcpForm, openMcpForm, setMcpFormMode, submitMcpForm, handleAgentAvatarFile, handleAgentToolPresetCardsClick, handleAgentToolPresetSelectChange, loadMcpServers, loadProviderModels, loadStorageStats, loadUsageStats, loadWorkspaceTree, openAgentCard, duplicateAgent, openProviderCard, openProviderModelOverrideEditor, openProviderModelPicker, openProviderPresetKeyUrl, persistSearchProfiles, loadChatBackgroundPresets, pickAgentAvatar, pickWorkspace, populateChatBackgroundEditor, refreshImageCacheSize, renderAgentManager, renderAgentSkillPicker, renderImageCompressRow, renderMcp, renderProviders, renderProxyRows, renderSearchProfileFields, renderSkills, renderToolScopeList, restoreAgentPrompt, restoreAgentSkills, restoreAgentTools, saveAccessToken, saveAgentForm, saveAgentToolSet, previewDoneSound, saveDoneSound, saveDoneSoundVolume, saveInterjectDirectSend, saveTrayDoneToast, syncRangeFill, saveProvider, saveRuntimeSettings, syncRuntimeUi, resetRuntimeField, resetRuntimeDefaults, saveSkillMaxSize, saveSearchSettings, saveVisionSettings, saveWorkspaceSettings, searchProfiles, setChatBackgroundEditorEnabled, setChatBackgroundEditorError, setChatBackgroundStatus, setUsageChart, setUsageDim, setUsageGran, setUsageMetric, setUsageRange, showAgentForm, skillDisplayName, skillMatchesQuery, switchAgentTab, syncAppearanceControls, syncProviderKindOptions, testProvider, testSearchConnection, testVisionConnection, toggleAgentToolPeek, toggleAllToolGroups, toggleCustomModel, toggleProviderKey, toggleToolOnlySelected, updateAgentSkillTabCount, updateChatBackgroundControls, updateChatBackgroundEditorControls, updateProviderContextField, updateProviderFormatGuide, updateProviderVisionHint, applyUsageFilter, openUsagePrefsDialog, resetUsageFilter, saveUsagePrefs, selectUsageFilterRange, usageUnbindDialogViewport, refreshUsagePricingBadge, openUsagePricingDialog, pricingGoBackToList, pricingTogglePool, pricingConfirmCustomCurrency, pricingCloseCustomCurrency, pricingOpenCustomCurrency, pricingApplyGroupCurrency, pricingDropCurrency, pricingAddFromPool, pricingMarkRowDirty, pricingCycleRowCurrency, pricingSaveRow, pricingRemoveRow, pricingOpenGroup, populateVisionModels } from "./09-settings.js";
import { addFolderChip, isFolderChip, readAsDataUrl, renderPendingFiles, uploadFiles } from "./10-upload.js";
import { cancelCurrentRun, closeQuickMessagePanel, closeReasoningMenu, handleQuickMessagePanelClick, handleReasoningMenuKey, handlePasteImage, clipboardPasteDriver, openStarterPromptDialog, positionQuickMessagePanel, positionReasoningMenu, quickPanelState, refreshChoicePanelLock, reloadPage, restoreStarterPresets, saveStarterPrompt, sendMessage, setReasoningEffort, startSkillEdit, startSkillInstall, toggleDeepReasoning, toggleQuickMessagePanel, togglePermissionModeMenu, positionPermissionModeMenu, closePermissionModeMenu, permissionMenuState, updateDeepReasoningButton, refreshCurrentReasoningOptions } from "./12-chat-input.js";
import { commitSkillSelection, hideSkillPopup, insertSkillRefAtCursor, moveSkillPopupSelection, popupState, positionSkillPopup, renderInputMirror, resizeTextarea, setSkillPopupSelection, skillList, syncComposerMirrorScroll, toggleComposerExpanded, updateSkillPopup } from "./13-skill-refs.js";
import { activateFileTab, activeFileTab, applyFilePanelOpenClass, cancelFileEdit, closeFilePanel, closeSidebar, convFileRawUrl, filePanelState, filePanelUsable, fileVersionToken, loadFileTab, openFilePanel, openSidebar, removeFileTab, reopenFilePanel, restoreLeftSidebarCollapse, saveFileTab, setLeftSidebarCollapsed, sidebarDesktop, startFileEdit, updateFileTabsButton } from "./14-file-panel.js";
import { handleFilePopupClick, handleFilePopupKey, hideFilePopup, positionFilePopup, updateFilePopup } from "./16-file-refs.js";
import { guideAllInterjections, sendRunInterjection } from "./18-interjections.js";
import { changeGoal, clearGoalPlan, goalBlocksChat, goalDraftEnabled, goalInputGoal, goalIsActive, loadGoalRounds, previewGoalPlan, refreshGoal, setGoalDraftMode, submitGoalExtend, syncGoalConversation } from "./31-goals.js";
import { changeOnboardingModel, dismissOnboarding, loadOnboardingModels, openOnboardingModelPicker, resetOnboarding, saveOnboardingProvider, scheduleOnboardingModelCheck, selectOnboardingPreset, testOnboardingConnection } from "./19-onboarding.js";
// 辅助对话 import 追加在 import 块末尾：守门测试（test_turn_rail / test_context_menu）
// 按 import 区的**行号**断言 01-core / 04-messages 的位置，插在前面会把它们推后而报红。
import { bindAuxChatEvents, restoreAuxChats, restoreDockGroup } from "./21-aux-chat.js";
// 工作台（Studio）import 同样追加在末尾（_studio_plan_v2.md P4.1）。
import { bindWorkbenchNavigation, openStudioView, closeStudioView } from "./22-navigation.js";
// 工作台（Studio）import 同样追加在末尾（_studio_plan_v2.md P4.1）。
// 打标器（工作台第二个功能页）import 同样追加在末尾：
// 23 只从 22 取 onStudioPageChange，22 不反向 import 23，不存在循环依赖。
import { bindLabelerEvents } from "./23-labeler.js";
// 造梦机（工作台第三个功能页）：24 只从 01/03/22 取公共函数，无循环依赖。
import { bindComfyuiEvents, openComfyuiWorkflowImport } from "./24-comfyui.js";
// 拆书匠（工作台第四个功能页，小说改编；显示名从「创作场」改来，内部标识 novel 不变）：
// 25 只从 01/22 取公共函数，无循环依赖。
import { bindNovelEvents } from "./25-novel.js";
// 织书台（工作台第五个功能页，原创写作）：27 只从 01/22 取公共函数，无循环依赖。
import { bindWriterEvents } from "./27-writer.js";
import { bindSuperAgentEvents, closeSuperAgentView, openSuperAgentView } from "./28-super-agent.js";
import { bindOnebotSettingsEvents, openOnebotSettings, closeOnebotSettings } from "./30-onebot-settings.js";
import { bindChatStatusEvents, closeChatStatusPopover } from "./32-chat-status.js";
import { bindGenuiObserver } from "./33-genui.js";
import { bindChatMode } from "./08a-chat-mode.js";
// 工作台（Studio）import 同样追加在末尾（_studio_plan_v2.md P4.1）。
// ---- 聊天背景图（外观页） ----
// 上传走同一个 /api/uploads（落盘 data/uploads/<日期>/，返回绝对路径），但**不进入
// state.pendingFiles**——那是"随消息发送的附件"，背景图不该出现在输入框上方。
function uploadChatBackgroundFile(file) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/uploads');
    if (state.token) xhr.setRequestHeader('Authorization', `Bearer ${state.token}`);
    xhr.onload = () => {
      let payload = {};
      try { payload = JSON.parse(xhr.responseText || '{}'); } catch (_) { /* 非 JSON 错误体 */ }
      if (xhr.status >= 200 && xhr.status < 300 && payload.path) resolve(payload);
      else reject(new Error(payload.error || `HTTP ${xhr.status}`));
    };
    xhr.onerror = () => reject(new Error('网络错误'));
    const form = new FormData();
    form.append('file', file, file.name);
    xhr.send(form);
  });
}

function resetChatBackgroundFileInput() {
  const input = $('#chatBackgroundFile');
  if (input) input.value = '';
}

// 选图 → 上传 → 保存设置。前置只做轻量过滤（扩展名），**格式判定以后端为准**：
// 后端按图片内容识别，TIFF/HEIC 改名成 .png 也照样被拦下。
async function handleChatBackgroundFile(file) {
  if (!file) return;
  const name = String(file.name || '');
  const ext = name.includes('.') ? name.split('.').pop().toLowerCase() : '';
  if (!CHAT_BACKGROUND_FORMATS.has(ext)) {
    setChatBackgroundStatus('背景图仅支持 PNG / JPG / WebP / GIF / BMP / AVIF', true);
    resetChatBackgroundFileInput();
    return;
  }
  // 整份快照（不只是 image）：失败回滚要连取景一起还回去——换图时取景被复位成居中/填满，
  // 只回滚图片会留下"图回去了、位置却变了"的半截状态。
  const snapshot = { ...(state.chatBackground || {}) };
  const previous = String(snapshot.image || '');
  setChatBackgroundStatus(`正在上传「${name}」…`);
  let uploaded;
  try {
    uploaded = await uploadChatBackgroundFile(file);
  } catch (error) {
    setChatBackgroundStatus(`上传失败：${error.message}`, true);
    resetChatBackgroundFileInput();
    return;
  }
  try {
    // 先探新图比例：q 到手后保存那一帧就是正确取景（否则会先按上一张图的几何画一下）。
    await probeChatBackgroundImageAspect(uploaded.path);
    // 换图 = 取景复位（crop: null = 自动按对话区比例取最大区域居中）：新图的构图与上一张
    // 无关，沿用旧取景只会莫名其妙。旧字段一起归零，免得 crop 缺失时又按旧值算出偏移。
    await saveChatBackground({ image: uploaded.path, crop: null, position_x: 50, position_y: 50, zoom: 1 });
  } catch (error) {
    // saveChatBackground 是"乐观应用 + 落库"：服务端拒绝时必须把图层回滚到上一张，
    // 否则界面留着"设置失败、背景却已变空白"的假象（被拒的图浏览器多半也解不出来）。
    applyChatBackground(snapshot);
    updateChatBackgroundControls();
    setChatBackgroundStatus(`保存失败：${error.message}`, true);
    // 存不进设置的上传文件立即回收，别在缓存目录里留垃圾；但与当前背景同路径时不能删。
    if (uploaded.path !== previous) {
      api('/api/uploads/delete', { method: 'POST', body: { path: uploaded.path } }).catch(() => { /* 交给清理机制 */ });
    }
    resetChatBackgroundFileInput();
    return;
  }
  // 换图成功后再回收上一张：新图已写进设置，旧图才不再算"在用"（否则会被判为引用中拒绝删除）。
  // 上一张是内置背景时跳过（它在 data/backgrounds，删不掉也不该删）。
  if (previous && previous !== uploaded.path && !isBuiltInBackground(previous)) {
    reclaimBackgroundFile(previous);
  }
  updateChatBackgroundControls();
  // 设背景会让模型皮肤让位（退回配色皮肤），皮肤选中态要跟着刷新，否则面板里
  // 卡片还高亮着模型皮肤、对话区却已经是配色皮肤。
  syncAppearanceControls();
  setChatBackgroundStatus('背景图已更新');
  resetChatBackgroundFileInput();
}

// 点内置背景：与"选图"走**同一条**保存通道（先探比例 → 取景复位 → 落库），只是来源是内置目录。
// 内置图在 data/backgrounds 下、不在 uploads 里，所以不参与缓存回收（清除背景时的回收请求
// 会被服务端按"非 uploads 路径"拒绝，属预期，不影响清除本身）。
async function applyChatBackgroundPreset(path) {
  const target = String(path || '');
  if (!target || target === String(state.chatBackground?.image || '')) return;
  const row = $('#chatBackgroundPresetsRow');
  const buttons = row ? [...row.querySelectorAll('button')] : [];
  buttons.forEach((button) => { button.disabled = true; });
  setChatBackgroundStatus('正在应用内置背景…');
  const snapshot = { ...(state.chatBackground || {}) };
  try {
    await probeChatBackgroundImageAspect(target);
    await saveChatBackground({ image: target, crop: null, position_x: 50, position_y: 50, zoom: 1 });
    setChatBackgroundStatus('已应用内置背景，可用「调整背景图」继续微调');
  } catch (error) {
    // 乐观应用失败要回滚（与选图同一条铁律），否则界面上留着"应用失败但背景已变"的假象。
    applyChatBackground(snapshot);
    setChatBackgroundStatus(`应用失败：${error.message}`, true);
  } finally {
    buttons.forEach((button) => { button.disabled = false; });
    updateChatBackgroundControls();
    // 同「选图」：应用内置背景也可能让模型皮肤让位，皮肤选中态要同步。
    syncAppearanceControls();
  }
}

function bindChatBackgroundControls() {
  const pick = $('#pickChatBackground');
  const file = $('#chatBackgroundFile');
  const clear = $('#clearChatBackground');
  const slider = $('#chatBackgroundOpacity');
  // 启动探针（bootstrap 同步）是异步的：结果回来后重画设置卡——「背景图文件暂不可用」
  // 提示的唯一渲染点是 updateChatBackgroundControls（01-core 不能反向 import 设置面板）。
  onChatBackgroundMissingChange(() => updateChatBackgroundControls());
  if (!pick || !file) return;
  pick.addEventListener('click', () => file.click());
  file.addEventListener('change', () => { void handleChatBackgroundFile(file.files?.[0]); });
  // 内置背景用事件委托：那一排是 renderChatBackgroundPresets() 整排重绘的。
  $('#chatBackgroundPresetsRow')?.addEventListener('click', (event) => {
    const button = event.target.closest('[data-chat-bg-preset]');
    if (button) void applyChatBackgroundPreset(button.dataset.chatBgPreset);
  });
  clear?.addEventListener('click', async () => {
    if (!state.chatBackground?.image) return;
    clear.disabled = true;
    setChatBackgroundStatus('正在清除…');
    await clearChatBackgroundSetting();
    updateChatBackgroundControls();
    setChatBackgroundStatus('背景已清除');
  });
  if (!slider) return;
  // 拖动时本地实时预览（不落库），松手（change）才保存——滑杆不该每动一格发一次请求。
  slider.addEventListener('input', () => {
    applyChatBackground({ opacity: clampChatBackgroundOpacity(slider.value) });
    updateChatBackgroundControls();
  });
  slider.addEventListener('change', async () => {
    try {
      await saveChatBackground({ opacity: clampChatBackgroundOpacity(slider.value) });
      updateChatBackgroundControls();
      setChatBackgroundStatus('背景强度已保存');
    } catch (error) {
      setChatBackgroundStatus(`保存失败：${error.message}`, true);
    }
  });
}

// ---- 背景图编辑器（概览 + 取景框；交互数学与 CSS 那套百分比同源） ----
// 交互期间**只改本地显示**（applyChatBackground 写 CSS 变量），不发任何请求；
// 点「完成」才落库。原因：落库与"取消回滚"不能并存——中途落一次库，用户按取消
// 就只回滚了本地，下次刷新又变回中途那个值（前后端不一致）。
// 唯一例外是「旋转 90°」：它要在服务端把图真的转成新文件，属于"换图"而不是"取景"，
// 所以由它自己负责回滚与派生文件回收（见 rotateChatBackgroundImage）。
// 关闭路径（Esc / × / 取消 / 完成）全部收敛到 closeChatBackgroundEditor()：非 commit
// 一律回滚到打开时的快照（乐观应用铁律，见维护说明 §九.69）。
let chatBgEditorSnapshot = null;
const chatBgEditorDerived = new Set();   // 本次编辑中旋转出来的派生图（取消时要回收）
let chatBgDrag = null;                   // { pointerId, x, y }
let chatBgResize = null;                 // { pointerId, x, y }
let chatBgPinch = null;                  // { distance, wf }
const chatBgPointers = new Map();

// 派生图回收：服务端在"文件有引用/不在 uploads"时会拒，属预期，不影响其它流程。
function reclaimBackgroundFile(path) {
  const target = String(path || '');
  if (!target) return;
  api('/api/uploads/delete', { method: 'POST', body: { path: target } }).catch(() => { /* 交给清理机制 */ });
}

// 是不是内置背景图：它们在 data/backgrounds（不在 uploads）里，既不该删、也删不掉
// （回收请求会被服务端 403 拒掉，只在控制台留一条没意义的 4xx）。所以先按清单排除。
function isBuiltInBackground(path) {
  const target = String(path || '');
  if (!target) return false;
  return (state.chatBackgroundPresets || []).some((item) => String(item.path || '') === target);
}

// 概览里"整张图"的显示尺寸（px）：拖动位移要换算成图片比例位移，就靠它。
function chatBgOverviewMetrics() {
  const rect = $('#chatBgOverviewImage')?.getBoundingClientRect?.();
  if (!rect || !rect.width || !rect.height) return null;
  return { width: rect.width, height: rect.height };
}

// 拖取景框 = 平移取景区域：Δpx → Δ图片比例 → 写回 crop。
// 两个方向都自由，唯一的约束是"框不许出图"（clampChatBackgroundCrop）——旧模型那种
// "某个方向自由度恰好为 0、拖了没反应"的状态在数据层已经不可能出现。
function moveChatBackgroundFrameBy(dxPx, dyPx) {
  const metrics = chatBgOverviewMetrics();
  if (!metrics) return;
  const crop = chatBackgroundCrop(state.chatBackground || {});
  applyChatBackground({
    crop: clampChatBackgroundCrop({
      ...crop,
      x: crop.x + dxPx / metrics.width,
      y: crop.y + dyPx / metrics.height,
    }),
  });
  updateChatBackgroundEditorControls();
}

// 拖手柄改大小：handle = n / s / e / w 的任意组合（角 = 两个方向一起改）。
// **这才是"自由裁剪"**：横向能切、竖向也能切，框形状不受对话区比例约束（旧模型锁死比例，
// 于是"填满/完整显示"必然有一个方向切不动）。手柄拖到图片边界或最小边长就停住。
function resizeChatBackgroundFrameBy(handle, dxPx, dyPx) {
  const metrics = chatBgOverviewMetrics();
  if (!metrics) return;
  const crop = chatBackgroundCrop(state.chatBackground || {});
  const dx = dxPx / metrics.width;
  const dy = dyPx / metrics.height;
  let { x, y, w, h } = crop;
  const right = x + w;
  const bottom = y + h;
  if (handle.includes('w')) {
    const nextX = Math.min(right - CHAT_BACKGROUND_MIN_CROP, Math.max(0, x + dx));
    w = right - nextX;
    x = nextX;
  }
  if (handle.includes('e')) {
    w = Math.min(1 - x, Math.max(CHAT_BACKGROUND_MIN_CROP, w + dx));
  }
  if (handle.includes('n')) {
    const nextY = Math.min(bottom - CHAT_BACKGROUND_MIN_CROP, Math.max(0, y + dy));
    h = bottom - nextY;
    y = nextY;
  }
  if (handle.includes('s')) {
    h = Math.min(1 - y, Math.max(CHAT_BACKGROUND_MIN_CROP, h + dy));
  }
  applyChatBackground({ crop: { x, y, w, h } });
  updateChatBackgroundEditorControls();
}

// 等比缩放取景框（滚轮 / 滑杆 / 双指捏合）：绕框心缩放，**不改形状**——改形状靠拖手柄。
// 上下限由"最小边长 + 不许出图"同时给出，到了边界就停住（不做隐式位移，免得手感发飘）。
function scaleChatBackgroundFrameTo(targetScale) {
  const current = chatBackgroundCrop(state.chatBackground || {});
  const limits = chatBackgroundCropScaleLimits();
  const from = chatBackgroundCropScale(current);
  if (!(from > 0)) return;
  const target = Math.min(limits.max, Math.max(limits.min, Number(targetScale) || from));
  const factor = from / target;
  const width = current.w * factor;
  const height = current.h * factor;
  const centerX = current.x + current.w / 2;
  const centerY = current.y + current.h / 2;
  applyChatBackground({
    crop: clampChatBackgroundCrop({
      x: centerX - width / 2,
      y: centerY - height / 2,
      w: width,
      h: height,
    }),
  });
  updateChatBackgroundEditorControls();
}

// 「填满 / 完整显示 / 复位」：一键换取景区域（复位 = 回到打开编辑器时的取景，不是出厂值）。
function applyChatBackgroundCropPreset(crop) {
  applyChatBackground({ crop: clampChatBackgroundCrop(crop) });
  updateChatBackgroundEditorControls();
}

// 「旋转 90°」：在服务端把（背景）图顺时针转 90° 另存为新文件，再把它设为背景。
// 属于"换图"而不是"取景"：立刻落库（与选图/预设同一通道），失败整份回滚；
// 取消编辑器时把它们回收掉——原图全程不动。
async function rotateChatBackgroundImage() {
  const current = String(state.chatBackground?.image || '');
  if (!current) return;
  const button = $('#chatBgRotate');
  if (button) button.disabled = true;
  const before = { ...(state.chatBackground || {}) };
  setChatBackgroundEditorError('');
  setChatBackgroundStatus('正在旋转…');
  try {
    const result = await api('/api/uploads/rotate', { method: 'POST', body: { path: current, turns: 1 } });
    if (!result?.path) throw new Error('旋转接口没有返回新文件');
    // 取景跟着图一起转：顺时针 90° 把 (x, y, w, h) 映射成 (1-y-h, x, h, w)。
    // 必须**在探新比例之前**读出来——旧模型（crop 缺失）的换算要用旧几何。
    const cropBefore = chatBackgroundCrop(state.chatBackground || {});
    chatBgEditorDerived.add(String(result.path));
    await probeChatBackgroundImageAspect(result.path);
    await saveChatBackground({
      image: result.path,
      crop: clampChatBackgroundCrop({
        x: 1 - cropBefore.y - cropBefore.h,
        y: cropBefore.x,
        w: cropBefore.h,
        h: cropBefore.w,
      }),
      position_x: 50,
      position_y: 50,
      zoom: 1,
    });
    // 图片比例变了 → 概览与取景框要按新比例重画（滑杆上下限也跟着变）。
    populateChatBackgroundEditor();
    setChatBackgroundStatus('已顺时针旋转 90°（取景跟着转过去了，可继续调）');
  } catch (error) {
    applyChatBackground(before);
    updateChatBackgroundEditorControls();
    setChatBackgroundEditorError(`旋转失败：${error.message}`);
  } finally {
    if (button) button.disabled = false;
  }
}

async function openChatBackgroundEditor() {
  const dialog = $('#chatBackgroundDialog');
  const frame = $('#chatBgCropFrame');
  if (!dialog || !frame) return;
  const image = String(state.chatBackground?.image || '');
  if (!image) {
    setChatBackgroundStatus('先选择一张背景图，再调整取景', true);
    return;
  }
  // 打开前刷新几何量：编辑器打开期间不再跟踪窗口变化（背景层比例与滑杆上下限定格，
  // 免得调图中窗口一动取景就跳；关掉重开即精确）。
  refreshChatBackgroundGeometry();
  const aspect = await probeChatBackgroundImageAspect(image);
  chatBgEditorDerived.clear();
  chatBgEditorSnapshot = { ...(state.chatBackground || {}) };
  if (!dialog.open) dialog.showModal();
  // 躯干是可滚动的：重开时必须回到顶部，否则停在上次滚到的位置（实测：概览被滚出可视区，
  // 拖框 / 拖动都抓不到它）。
  const body = $('#chatBackgroundDialog .chat-bg-body');
  if (body) body.scrollTop = 0;
  populateChatBackgroundEditor();
  if (!aspect) {
    // 图片文件没了（缓存清理 / 换机器）：弹层里说清楚并锁住控件，不显示一块空白概览。
    setChatBackgroundEditorEnabled(false);
    setChatBackgroundEditorError('背景图文件已失效，请重新选择图片');
  }
  frame.focus({ preventScroll: true });
}

// 非 commit 的关闭：回滚到打开时的取景，并回收本次编辑中旋转出来的派生图。
// 注意"回滚"必须**同时落库**：旋转是立刻落库的换图，只回滚本地的话刷新又变回旋转后的图
// （实测被校验脚本抓到：取消后服务端仍是 _rot90 那张）。回收要等落库之后再做，
// 否则那一刻文件仍被设置引用，服务端会以 409 拒绝（还会在控制台留一条 4xx）。
async function revertChatBackgroundEditor() {
  const snapshot = chatBgEditorSnapshot;
  chatBgEditorSnapshot = null;
  const derived = [...chatBgEditorDerived];
  chatBgEditorDerived.clear();
  if (!snapshot) return;
  const imageChanged = derived.length > 0
    || String(snapshot.image || '') !== String(state.chatBackground?.image || '');
  applyChatBackground(snapshot);
  if (imageChanged) {
    try {
      await saveChatBackground(snapshot);
    } catch (error) {
      toast(`撤销旋转失败：${error.message}`);
      return;   // 落库失败就别回收派生图：它可能还被服务端引用着
    }
  }
  derived.filter((path) => path && path !== snapshot.image).forEach(reclaimBackgroundFile);
}

function closeChatBackgroundEditor({ commit = false } = {}) {
  const dialog = $('#chatBackgroundDialog');
  if (commit) chatBgEditorSnapshot = null;
  else revertChatBackgroundEditor();
  if (dialog?.open) dialog.close();
  else updateChatBackgroundControls();
}

async function commitChatBackgroundEditor() {
  const background = state.chatBackground || {};
  const original = String(chatBgEditorSnapshot?.image || '');
  try {
    // 落库的是取景区域本身（crop；null = 自动）。旧字段不再回写——它们是升级换算的输入，
    // 由服务端保留原值即可。
    await saveChatBackground({ crop: background.crop ?? null });
  } catch (error) {
    // 保存失败就留在弹层里，快照不丢（之后按取消仍能回滚），也不假装已保存。
    setChatBackgroundEditorError(`保存失败：${error.message}`);
    return;
  }
  chatBgEditorDerived.clear();
  // 编辑期间换过图（旋转）：旧图不再被引用 → 回收（与"选图/换图"同一条规则；
  // 内置背景图不在 uploads 里，跳过）。
  if (original && original !== String(background.image || '') && !isBuiltInBackground(original)) {
    reclaimBackgroundFile(original);
  }
  closeChatBackgroundEditor({ commit: true });
  setChatBackgroundStatus('背景取景已保存');
}

function bindChatBackgroundEditor() {
  const dialog = $('#chatBackgroundDialog');
  const frame = $('#chatBgCropFrame');
  const overview = $('#chatBgOverview');
  const preview = $('#chatBackgroundPreview');
  $('#editChatBackground')?.addEventListener('click', () => { void openChatBackgroundEditor(); });
  // 缩略图本身就是入口：它已经与真实背景同源，点它进编辑器是最自然的心智。
  preview?.addEventListener('click', () => { void openChatBackgroundEditor(); });
  preview?.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    void openChatBackgroundEditor();
  });
  if (!dialog || !frame || !overview) return;

  // close 事件是**唯一兜底**：Esc、× 、取消、以及任何 dialog.close() 都会走到这里。
  dialog.addEventListener('close', () => {
    if (chatBgEditorSnapshot) void revertChatBackgroundEditor();
    refreshChatBackgroundGeometry();
    chatBgPointers.clear();
    chatBgDrag = null;
    chatBgResize = null;
    chatBgPinch = null;
    frame.classList.remove('is-dragging');
    updateChatBackgroundControls();
  });

  $('#chatBgSave')?.addEventListener('click', () => { void commitChatBackgroundEditor(); });
  // 「填满」= 图片内最大的、比例等于背景层比例的居中矩形。
  $('#chatBgFitCover')?.addEventListener('click', () => applyChatBackgroundCropPreset(chatBackgroundFillCrop()));
  // 「完整显示」= 整张图（形状与对话区不同就留白，由模糊底补）。
  $('#chatBgFitContain')?.addEventListener('click', () => applyChatBackgroundCropPreset({ x: 0, y: 0, w: 1, h: 1 }));
  // 「复位」= 回到打开编辑器时的取景（"我刚调乱了，退回去"），不是出厂值。
  $('#chatBgReset')?.addEventListener('click', () => {
    applyChatBackgroundCropPreset(chatBgEditorSnapshot?.crop || chatBackgroundFillCrop());
  });
  $('#chatBgRotate')?.addEventListener('click', () => { void rotateChatBackgroundImage(); });
  $('#chatBgZoom')?.addEventListener('input', (event) => scaleChatBackgroundFrameTo(event.target.value));

  // 双指捏合只在**真·多指**（触屏/笔）时成立：鼠标 + 表里残留的指针曾被误判成捏合，
  // 表现就是"只能缩放、拖不动"（见下面 pointerdown 里的自愈注释）。
  const startPinch = () => {
    const touchPointers = [...chatBgPointers.values()].filter((pointer) => pointer.type !== 'mouse');
    if (touchPointers.length < 2) return false;
    const [first, second] = touchPointers;
    chatBgPinch = {
      distance: Math.hypot(first.x - second.x, first.y - second.y),
      scale: chatBackgroundCropScale(chatBackgroundCrop(state.chatBackground || {})),
    };
    return true;
  };
  const endPointer = (event) => {
    chatBgPointers.delete(event.pointerId);
    if (chatBgPointers.size < 2) chatBgPinch = null;
    if (chatBgDrag?.pointerId === event.pointerId) {
      chatBgDrag = null;
      frame.classList.remove('is-dragging');
    }
    if (chatBgResize?.pointerId === event.pointerId) chatBgResize = null;
  };

  // 手势统一挂在**概览**上：手柄、框内、框外的压暗区都能起手。
  // 为什么不在框上监听：命中区越大越不容易"拖不动"（用户曾因"只能缩放、动不了"报障）；
  // 现在两个方向的自由度由 crop 模型保证——框永远在图片内，横向/竖向都**永远**有空间。
  overview.addEventListener('pointerdown', (event) => {
    if (event.button) return;
    // 新手势开始：主指针按下先清残留。丢了 pointerup（捕获失败、在窗口外松手、切窗口回来）
    // 会在表里留一个"幽灵指针"，下一次按下就会被当成双指捏合——这正是"取景框锁死、
    // 只能缩放、不能上下左右移动"的根因。自愈比祈祷事件齐全可靠。
    if (event.isPrimary) {
      chatBgPointers.clear();
      chatBgDrag = null;
      chatBgResize = null;
      chatBgPinch = null;
    }
    // 捕获失败不能中断手势（合成指针 / 指针已释放时会抛 NotFoundError）：拿不到捕获只是
    // 少了"指针移出元素也收得到事件"的保障，底下还有 window 兜底，不该让整个拖拽起不来。
    try {
      overview.setPointerCapture?.(event.pointerId);
    } catch (_) { /* 自愈与兜底已覆盖 */ }
    chatBgPointers.set(event.pointerId, {
      x: event.clientX,
      y: event.clientY,
      type: event.pointerType || 'mouse',
    });
    const handle = event.target?.dataset?.chatBgHandle || '';
    if (startPinch()) {
      chatBgDrag = null;
      chatBgResize = null;
    } else if (handle) {
      chatBgResize = { pointerId: event.pointerId, handle, x: event.clientX, y: event.clientY };
    } else {
      chatBgDrag = { pointerId: event.pointerId, x: event.clientX, y: event.clientY };
      frame.classList.add('is-dragging');
      frame.focus({ preventScroll: true });
    }
    event.preventDefault();
  });
  overview.addEventListener('pointermove', (event) => {
    if (!chatBgPointers.has(event.pointerId)) return;
    chatBgPointers.set(event.pointerId, {
      x: event.clientX,
      y: event.clientY,
      type: event.pointerType || 'mouse',
    });
    if (chatBgPinch) {
      const touchPointers = [...chatBgPointers.values()].filter((pointer) => pointer.type !== 'mouse');
      if (touchPointers.length < 2 || !(chatBgPinch.distance > 0)) return;
      const [first, second] = touchPointers;
      const distance = Math.hypot(first.x - second.x, first.y - second.y);
      // 双指：按距离比缩放（与滑杆同一条路径）。
      scaleChatBackgroundFrameTo(chatBgPinch.scale * (distance / chatBgPinch.distance));
      return;
    }
    if (chatBgDrag && chatBgDrag.pointerId === event.pointerId) {
      moveChatBackgroundFrameBy(event.clientX - chatBgDrag.x, event.clientY - chatBgDrag.y);
      chatBgDrag.x = event.clientX;
      chatBgDrag.y = event.clientY;
      return;
    }
    if (!chatBgResize || chatBgResize.pointerId !== event.pointerId) return;
    resizeChatBackgroundFrameBy(
      chatBgResize.handle,
      event.clientX - chatBgResize.x,
      event.clientY - chatBgResize.y,
    );
    chatBgResize.x = event.clientX;
    chatBgResize.y = event.clientY;
  });
  overview.addEventListener('pointerup', endPointer);
  overview.addEventListener('pointercancel', endPointer);
  overview.addEventListener('lostpointercapture', endPointer);
  // 兜底：指针在窗口外抬起 / 系统取消时，pointerup 可能到不了概览。上面那次自愈能兜住，
  // 但直接收干净更省心（endPointer 幂等，重复触发无害）。
  window.addEventListener('pointerup', endPointer);
  window.addEventListener('pointercancel', endPointer);

  // 滚轮缩放框（绕框心）；指数手感：向上滚（deltaY < 0）放大。
  overview.addEventListener('wheel', (event) => {
    event.preventDefault();
    const scale = chatBackgroundCropScale(chatBackgroundCrop(state.chatBackground || {}));
    scaleChatBackgroundFrameTo(scale * Math.exp(-event.deltaY * 0.0015));
  }, { passive: false });

  // 方向键微调取景框：1px 步进，Shift 10px。
  frame.addEventListener('keydown', (event) => {
    const step = event.shiftKey ? 10 : 1;
    const moves = {
      ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step],
    };
    const move = moves[event.key];
    if (!move) return;
    event.preventDefault();
    moveChatBackgroundFrameBy(move[0], move[1]);
  });
}

// ---- 应用图标（侧栏底部齿轮右侧入口）----
// 图标只影响桌面端外观（窗口标题栏/任务栏 + 系统托盘）：pywebview 不支持运行时换窗口图标，
// 因此与「启用手机访问」「数据目录迁移」同一种生效语义——**上传后完全退出并重新启动**才生效，
// 不做运行中即时换（只换托盘不换窗口就成了半截状态）。
// 预览图必须挂 token：`<img src>` 带不了 Authorization 头，手机/局域网访问靠查询串鉴权，
// 与 01-core 的 localFileUrl 同一口径。
function appIconImageUrl() {
  const token = state.token ? `token=${encodeURIComponent(state.token)}&` : '';
  return `/api/app-icon/image?${token}t=${Date.now()}`;
}

function setAppIconError(message) {
  const node = $('#appIconError');
  if (!node) return;
  node.textContent = message || '';
  node.hidden = !message;
}

function renderAppIconStatus(custom) {
  const status = $('#appIconStatus');
  if (status) status.textContent = custom ? '正在使用自定义图标' : '正在使用默认图标';
  const reset = $('#appIconReset');
  if (reset) reset.hidden = !custom;
  const preview = $('#appIconPreview');
  if (preview) preview.src = appIconImageUrl();
}

async function refreshAppIconDialog() {
  try {
    const payload = await api('/api/app-icon');
    renderAppIconStatus(Boolean(payload.custom));
  } catch (error) {
    setAppIconError(`读取图标状态失败：${error.message}`);
  }
}

async function uploadAppIcon(file) {
  if (!file) return;
  setAppIconError('');
  const form = new FormData();
  form.append('file', file, file.name || 'icon.png');
  try {
    const payload = await api('/api/app-icon', { method: 'POST', body: form });
    renderAppIconStatus(Boolean(payload.custom));
    toast('图标已更换，请完全退出并重新启动 Cat Chat 生效');
  } catch (error) {
    setAppIconError(`更换图标失败：${error.message}`);
  }
}

async function resetAppIcon() {
  setAppIconError('');
  try {
    const payload = await api('/api/app-icon', { method: 'DELETE' });
    renderAppIconStatus(Boolean(payload.custom));
    toast('已恢复默认图标，请完全退出并重新启动 Cat Chat 生效');
  } catch (error) {
    setAppIconError(`恢复默认失败：${error.message}`);
  }
}

function bindAppIconControls() {
  const entry = $('#openAppIcon');
  if (!entry) return; // 旧 index.html 没有该入口时整块跳过（与外观控件同款的可选增强约定）
  entry.addEventListener('click', () => {
    setAppIconError('');
    // 先给 <img> 一个 src 再开弹层：否则会先闪一下空框（alt 文本）才被接口回图盖上。
    const preview = $('#appIconPreview');
    if (preview) preview.src = appIconImageUrl();
    $('#appIconDialog').showModal();
    void refreshAppIconDialog();
  });
  $('#appIconPick').addEventListener('click', () => $('#appIconFile').click());
  $('#appIconFile').addEventListener('change', () => {
    const input = $('#appIconFile');
    const file = input.files && input.files[0];
    input.value = ''; // 选同一张图两次也要触发 change
    void uploadAppIcon(file);
  });
  $('#appIconReset').addEventListener('click', () => { void resetAppIcon(); });
}

// 最近一次 pointerdown 的指针类型：`contextmenu` 事件本身不带 pointerType，只能这样记下来。
// 用途：**触摸/手写笔长按必须让给系统菜单**（编辑分支与消息正文选区分支都要放行，见
// contextmenu 处理器）。手机经局域网 http:// 打开时是**非安全上下文**，
// 网页既没有 `navigator.clipboard`、`execCommand('paste')` 也被浏览器禁用，系统长按菜单
// （复制 / 粘贴 / 全选）是手机上唯一可行的粘贴路径。旧实现在 contextmenu 上无条件
// `preventDefault()`，等于把这条路一起关掉——用户实测就是「粘贴失败：浏览器未授权」（§九.85）。
let lastPointerType = 'mouse';

function isLongPressPointer() {
  return lastPointerType === 'touch' || lastPointerType === 'pen';
}

// ---- 拖文件夹进输入区（桌面壳专属能力，见计划 B 部分）-----------------------------
// 为什么不能只看 `dataTransfer.files`：浏览器把"拖进来的目录"也塞进 files（一个 type 空、
// size 0 的假 File），照原样上传只会得到一个 0 字节附件。真实类型只能从 `webkitGetAsEntry()`
// 读——它必须在 drop 事件同步阶段取，事件对象出了处理器就失效。
const DESKTOP_FOLDER_WAIT_MS = 800;

let desktopFolderWaiter = null;   // 单次等待者：launcher 把路径送回来时兑现

// 同一批路径可能从两条通道回来（见 handleFolderDrop），按路径 + 时间做个去重，
// 免得一次拖拽长出两个一模一样的索引 chip。
const FOLDER_DROP_DEDUPE_MS = 5000;
const recentFolderPaths = new Map();

function isFreshFolderPath(path) {
  const now = Date.now();
  const last = recentFolderPaths.get(path) || 0;
  recentFolderPaths.set(path, now);
  if (recentFolderPaths.size > 64) {
    for (const [key, ts] of recentFolderPaths) {
      if (now - ts > FOLDER_DROP_DEDUPE_MS) recentFolderPaths.delete(key);
    }
  }
  return now - last > FOLDER_DROP_DEDUPE_MS;
}

/** 这次 drop 里有没有目录（按条目而非 files 判断）。 */
function hasDroppedDirectory(event) {
  const items = event.dataTransfer?.items || [];
  for (const item of items) {
    try {
      if (item.kind === 'file' && item.webkitGetAsEntry?.()?.isDirectory) return true;
    } catch (_) {
      // 老浏览器没有 webkitGetAsEntry：当作没有目录，走原有上传链路。
    }
  }
  return false;
}

/** 等 launcher 从旧通道（pywebview 的 drop 事件回调）把路径送回来；超时返回 null。 */
function waitDesktopFolderPaths() {
  if (!isPywebview()) return Promise.resolve(null);
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      desktopFolderWaiter = null;
      resolve(value);
    };
    desktopFolderWaiter = finish;
    setTimeout(() => finish(null), DESKTOP_FOLDER_WAIT_MS);
  });
}

// 把"拖进来的文件对象"直接交给 WebView2 原生：**这是拿到硬盘真实路径的唯一入口**。
// 必须在这里同步调用（dataTransfer 出了事件就失效）。返回原生这一步的异常文本，
// 空字符串表示没抛异常。
//
// 为什么要自己调：pywebview 注入的 drop 监听也走这一步，但 WebView2 只要收到不受支持的
// 对象就抛异常、**整条消息作废**（官方文档），而它抛在页面里、Python 侧完全看不到——
// 于是"事件回调"这条路会静默死掉。自己调就能把异常抓在手里，并且配合
// `naibaFolderDrop`（直接读 pywebview 收到的路径）绕开那条死路。
function handFilesToNative(files) {
  try {
    const wv = window.chrome?.webview;
    if (!wv || typeof wv.postMessageWithAdditionalObjects !== 'function') {
      return 'no-postMessageWithAdditionalObjects';
    }
    if (!files || !files.length) return 'empty-filelist';
    wv.postMessageWithAdditionalObjects('FilesDropped', files);
    return '';
  } catch (error) {
    return `native-throw: ${(error && (error.message || error.name)) || error}`;
  }
}

/** 主动向桌面端要"这次拖进来的目录的真实路径"（不依赖 pywebview 的事件回调）。 */
async function requestDesktopFolderPaths(nativeError) {
  if (!isPywebview()) return { dirs: [], reason: 'browser' };
  try {
    const res = await window.pywebview.api.naibaFolderDrop(nativeError || '');
    const dirs = Array.isArray(res?.dirs) ? res.dirs.filter(Boolean) : [];
    return { dirs, reason: (res && res.reason) || 'noresult' };
  } catch (error) {
    return { dirs: [], reason: `api-failed: ${(error && error.message) || error}` };
  }
}

/** 建 chip（同一路径短时间内只建一次）。 */
async function addFolderPathsOnce(paths) {
  let added = 0;
  for (const path of paths) {
    if (!isFreshFolderPath(path)) continue;
    await addFolderChip(path, { quiet: true });
    added += 1;
  }
  return added;
}

async function handleFolderDrop(event, nativeError) {
  // 混合拖入（文件 + 文件夹）：普通文件仍走原链路，目录另行处理。
  const plainFiles = [...(event.dataTransfer?.files || [])].filter((file) => {
    try {
      return !(file.size === 0 && !file.type && !String(file.name || '').includes('.'));
    } catch (_) {
      return true;
    }
  });
  if (plainFiles.length) uploadFiles(plainFiles);
  // 两条通道一起等：① 主动追问（新，主通道）② 旧通道回交（launcher 直接回推，见
  // naibaHandleDroppedFolders）。旧的留着是因为它便宜，且"没有等待者时会自己建 chip"。
  const [waited, asked] = await Promise.all([
    waitDesktopFolderPaths(),
    requestDesktopFolderPaths(nativeError),
  ]);
  const added = await addFolderPathsOnce([...(waited || []), ...asked.dirs]);
  if (added > 0) return;
  // 拿不到路径：宁可明确说清，也不能把目录当文件传上去（只会得到一个 0 字节附件）。
  toast(
    isPywebview()
      ? '没能读到这个文件夹的位置，请用输入框的「@」选择文件夹'
      : '浏览器里拖文件夹拿不到完整路径：请在桌面客户端里拖入，或用输入框的「@」选择文件夹'
  );
}

// launcher 的 drop 事件回调（pywebview DOM 事件）把目录绝对路径从这里交回来。
// 浏览器端永远不会被调用——Chromium 不给绝对路径（安全模型），那里只走上面的降级提示。
window.naibaHandleDroppedFolders = (paths) => {
  const list = (Array.isArray(paths) ? paths : []).map((item) => String(item || '')).filter(Boolean);
  const waiter = desktopFolderWaiter;
  if (waiter) {
    waiter(list);
    return;
  }
  // 没有等待者（前端没识别出目录、或事件顺序反了）：直接建 chip，别丢用户的操作。
  void addFolderPathsOnce(list);
};

// ---- 附件按钮的两种入口（§九.135 第 4 项）----
// 不新建第二个 <input type=file>：上传链路（change → uploadFiles → 待发送 chip → XHR）
// 只能有一条，多一个 input 就是多一条会慢慢漂移的路。改的只是**点开之前**的 accept。
// 「文件」入口的 accept：**MIME 在前、扩展名兜底**（§九.135 补，用户实测反馈后改）。
// 第一版只给了扩展名清单（`.pdf,.doc,…`），在部分 Android ROM/浏览器上会被当成"没给约束"
// 而回落 `*/*`，弹出来的第一个建议仍然是相册——用户原话「点了文件后还是跳相册」。
// 关键点：这串里**不含 `image/*` 与 `video/*`**，系统把相册/相机过滤掉之后才会给出文件管理器。
// 扩展名并列在后面是给「不认 MIME 只认后缀」的浏览器兜底（两边都不能省）。
const FILE_ACCEPT_MIMES = [
  'application/pdf',
  'application/msword',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'application/vnd.ms-excel',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'application/vnd.ms-powerpoint',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  'application/json',
  'application/xml',
  'application/x-yaml',
  'application/zip',
  'application/x-7z-compressed',
  'application/vnd.rar',
  'application/x-tar',
  'application/gzip',
  'text/plain',
  'text/markdown',
  'text/csv',
  'text/html',
  'text/css',
  'text/javascript',
  'application/javascript',
  'application/sql',
  'application/x-sh',
];
const FILE_ACCEPT_EXTS = [
  '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx',
  '.txt', '.md', '.markdown', '.csv', '.json', '.log',
  '.py', '.js', '.mjs', '.ts', '.tsx', '.jsx', '.html', '.htm', '.css', '.xml',
  '.yaml', '.yml', '.sql', '.sh', '.bat', '.cmd', '.ps1',
  '.zip', '.7z', '.rar', '.tar', '.gz',
];
const ATTACH_ACCEPT = {
  media: 'image/*,video/*',
  file: FILE_ACCEPT_MIMES.concat(FILE_ACCEPT_EXTS).join(','),
};

function openFilePicker(kind = '') {
  const input = $('#fileInput');
  if (!input) return;
  input.accept = ATTACH_ACCEPT[kind] || '';
  input.click();
}

function ensureAttachMenu() {
  let menu = $('#attachMenu');
  if (menu) return menu;
  menu = document.createElement('div');
  menu.id = 'attachMenu';
  menu.className = 'file-action-menu attach-menu';
  menu.setAttribute('role', 'menu');
  menu.setAttribute('aria-label', '添加');
  menu.hidden = true;
  document.body.append(menu);
  return menu;
}

function hideAttachMenu() {
  const menu = $('#attachMenu');
  if (menu) menu.hidden = true;
  $('#attachButton')?.setAttribute('aria-expanded', 'false');
}

// 动作条贴着附件键**向上**展开：附件键在屏幕最下方，向下弹一定被键盘/屏幕边切掉。
function showAttachMenu(trigger) {
  document.dispatchEvent(new CustomEvent('naiba:close-chat-status'));
  const menu = ensureAttachMenu();
  menu.innerHTML = (isCoarsePointer()
    ? '<button type="button" role="menuitem" data-attach-kind="media">照片 / 视频</button><button type="button" role="menuitem" data-attach-kind="file">文件（PDF / Word / 文本…）</button>'
    : '<button type="button" role="menuitem" data-attach-kind="">附件</button>')
    + (state.memberConversationId ? '' : `<button type="button" role="menuitem" data-attach-kind="goal" ${goalBlocksChat() || state.chatBusy || state.chatRunId || state.abortController || state.editingMessageId ? 'disabled' : ''}>GOAL</button>`);
  menu.hidden = false;
  trigger.setAttribute('aria-expanded', 'true');
  const box = trigger.getBoundingClientRect();
  const { offsetWidth: width, offsetHeight: height } = menu;
  const left = Math.max(6, Math.min(box.left, window.innerWidth - width - 6));
  const above = box.top - height - 6;
  const top = above > 6 ? above : Math.max(6, Math.min(box.bottom + 6, window.innerHeight - height - 6));
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;
}

// ---- 消息里文件 chip 的动作（打开 / 打开文件夹 / 另存为）——§九.135 第 5 项 ----
// 桌面端三个动作都走 pywebview 桥（JsApi 侧统一 `{ok, error}` 返回，见 launcher.py）；
// 浏览器/手机端只剩「打开（预览）」与「另存为（下载）」，两条都复用既有链路，
// 不新增第二条 URL 生成器（`fileUrl` 与第 3 项的 `triggerDownload` 各自只有一处定义）。
async function callDesktopFileAction({ method, args, failure, success = '' }) {
  const bridge = window.pywebview?.api;
  if (typeof bridge?.[method] !== 'function') {
    toast('当前环境不支持该操作');
    return;
  }
  try {
    const result = await bridge[method](...args);
    if (result && result.ok === false) {
      // 用户点了「取消」不是失败：弹一句"保存失败"会让人以为文件出事了。
      if (!result.cancelled) toast(result.error || failure);
      return;
    }
    if (success) toast(success);
  } catch (error) {
    toast(`${failure}：${error.message}`);
  }
}

async function runFileAction(button) {
  const copyPath = button.getAttribute('data-file-copy-path');
  if (copyPath) {
    try {
      await copyText(copyPath);
      toast('已复制文件路径');
    } catch {
      toast('复制失败，请检查剪贴板权限');
    }
    return;
  }
  const path = button.getAttribute('data-file-open')
    || button.getAttribute('data-file-reveal')
    || button.getAttribute('data-file-save-as')
    || '';
  if (!path) return;
  const name = button.getAttribute('data-file-name')
    || button.closest('[data-file-actions]')?.getAttribute('data-file-name')
    || '';
  if (button.hasAttribute('data-file-open')) {
    if (isPywebview()) {
      await callDesktopFileAction({ method: 'naibaOpenFile', args: [path], failure: '无法打开文件' });
    } else {
      // 浏览器/手机：维持现状的 /api/file 预览（能力边界如实呈现，不假装能唤起本机程序）。
      window.open(fileUrl(path), '_blank', 'noopener');
    }
    return;
  }
  if (button.hasAttribute('data-file-reveal')) {
    await callDesktopFileAction({ method: 'naibaRevealInFolder', args: [path], failure: '无法打开文件夹' });
    return;
  }
  if (button.hasAttribute('data-file-save-as')) {
    if (isPywebview()) {
      await callDesktopFileAction({
        method: 'naibaSaveFileAs', args: [path, name], failure: '另存为失败', success: '已另存为',
      });
    } else {
      triggerDownload(fileUrl(path));
    }
  }
}

function runStep(name, fn, onFailure) {
  function failed(error) {
    window.naibaStartup.record(name, error);
    if (onFailure) onFailure(error);
    else window.naibaStartup.show(`${name}加载失败`);
  }
  try {
    const result = fn();
    return result?.then ? result.catch(failed) : result;
  } catch (error) { failed(error); }
}

function startHome() {
  return runStep('首页数据', async () => {
    if (await initialize() !== false) window.naibaStartup.complete();
  }, error => {
    if (state.memberConversationId) {
      window.frameElement?.dispatchEvent(new CustomEvent('member-chat-error', {detail:error.message}));
    } else window.naibaStartup.show('首页加载失败', startHome);
  });
}

let localModels;
function featureFailure(selector) {
  return () => {
    const panel = $(selector);
    if (!panel) return;
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'control-button';
    retry.textContent = '该功能暂不可用，点击重试';
    // 初始化可能已绑定部分监听，重载避免同一操作被执行两次。
    retry.onclick = window.naibaStartup.reload;
    panel.replaceChildren(retry);
  };
}

export function bindEvents() {
  runStep('导航', bindNavigation);
  runStep('对话状态', bindChatState);
  runStep('右键菜单', bindContextMenus);
  runStep('模型与访问设置', bindModelSettings);
  runStep('外观', bindAppearance);
  runStep('对话与消息', bindConversationEvents);
  runStep('侧栏和文件', bindSidebarEvents);
  runStep('工作区和设置', bindSettingsEvents);
  runStep('OneBot', bindOnebotSettingsEvents);
}

function bindNavigation() {
  // 顶层应用入口唯一绑定点：Chat / Studio / 任务总管。
  $('#openChatMode')?.addEventListener('click', () => {
    if (state.appView === 'studio') closeStudioView();
    else if (state.appView === 'super-agent') closeSuperAgentView();
    else setAppView('chat');
  });
  $('#openStudio')?.addEventListener('click', () => {
    if (state.appView !== 'studio') openStudioView();
  });
  $('#openSuperAgent')?.addEventListener('click', () => void openSuperAgentView());
  $('#openSettings').addEventListener('click', () => {
    $('#settingsDialog').showModal();
    if ($('.settings-nav button.active')?.dataset.settingsTab === 'runtime') refreshRuntimeStats();
    // 内置背景清单：懒加载一次（后端首次访问时幂等生成到 data/backgrounds/）。
    void loadChatBackgroundPresets();
  });
  $$('[data-close]').forEach((button) => button.addEventListener('click', () => $(`#${button.dataset.close}`).close()));
}

function bindChatState() {
  document.addEventListener('naiba:conversation-changed', (event) => {
    hideAttachMenu();
    if (syncGoalConversation({ created: Boolean(event.detail?.created) })) {
      renderPendingFiles();
      renderInputMirror();
      resizeTextarea();
    }
  });
  document.addEventListener('naiba:goal-changed', () => {
    updateContextComposerLock(state.chatBusy);
    // 目标状态变化必须同步选择面板的可用性：只在「输入区锁刷新」里改 composer，
    // 会让已经挂着的选项永远保持旧 disabled（打开会话时的 GOAL 读取竞态就是这样）。
    refreshChoicePanelLock();
    if (goalBlocksChat()) { hideAttachMenu(); hideSkillPopup(); hideFilePopup(); }
  });
  document.addEventListener('visibilitychange', () => { void refreshGoal(); });
  $('#exitMemberRevision')?.addEventListener('click', () => setMemberRevisionDraft(''));
  $('#exitGoalDraft')?.addEventListener('click', () => {
    if (setGoalDraftMode(false)) $('#messageInput')?.focus();
  });
  $('#goalCard')?.addEventListener('click', (event) => {
    const button = event.target.closest('[data-goal-action]');
    if (!button || button.disabled) return;
    if (button.dataset.goalAction === 'refresh') void refreshGoal();
    else if (button.dataset.goalAction === 'rounds-more') void loadGoalRounds();
    else if (button.dataset.goalAction === 'extend-submit') void submitGoalExtend();
    else void changeGoal(button.dataset.goalAction);
  });
  $('#goalPlanButton')?.addEventListener('click', () => { void previewGoalPlan(); });
  $('#goalPlanSummary')?.addEventListener('click', (event) => {
    if (event.target.closest?.('[data-plan-action="clear"]')) clearGoalPlan();
  });
  bindChatStatusEvents({
    onOpenTask: (taskId) => {
      const dialog = $('#tasksDialog');
      if (dialog && !dialog.open) dialog.showModal();
      if (taskId) {
        const reveal = () => {
          const item = $(`#taskList [data-task-id="${CSS.escape(String(taskId))}"]`);
          if (item) {
            const panel = item.querySelector('.task-detail');
            const log = item.querySelector('.task-log');
            const btn = item.querySelector('[data-task-detail]');
            if (panel) panel.hidden = false;
            if (log) log.hidden = false;
            if (btn) {
              btn.setAttribute('aria-expanded', 'true');
              btn.textContent = '收起';
            }
            item.scrollIntoView?.({ block: 'nearest' });
          }
          setTaskLogOpen(taskId, true);
        };
        reveal();
        window.requestAnimationFrame(reveal);
      }
    },
    onCancelTask: (taskId) => cancelTask(taskId),
    onCloseOtherMenus: () => {
      hideAttachMenu();
      closeComposerModelPicker();
      closePermissionModeMenu();
      closeReasoningMenu();
      closeQuickMessagePanel();
      hideSkillPopup();
      hideFilePopup();
    },
  });
}

function bindContextMenus() {
  document.addEventListener('contextmenu', (event) => {
    hideTextContextMenu();
    const editable = editableElement(event.target);
    if (editable) {
      // 长按（触摸 / 手写笔）不拦截：交给系统自己的文本菜单，见 lastPointerType 的注释。
      if (isLongPressPointer()) return;
      event.preventDefault();
      showTextContextMenu(event, '', 'edit', editable);
      return;
    }
    // 触摸 / 手写笔长按（含长按选中消息正文）同样让给系统菜单，理由同上：手机系统选区
    // 菜单自带「复制 / 全选 / 分享」且不依赖安全上下文，而「复制选中 / 快速发送」是照
    // 桌面鼠标右键设计的。不放行的话，长按会先弹桌面菜单、把系统选区菜单压掉，之后
    // 拖选择手柄系统菜单才冒出来——两套菜单先后打架（用户实测）。
    if (isLongPressPointer()) return;
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || !selection.toString().trim()) return;
    const range = selection.getRangeAt(0);
    const startNode = range.startContainer.nodeType === Node.ELEMENT_NODE
      ? range.startContainer : range.startContainer.parentElement;
    const endNode = range.endContainer.nodeType === Node.ELEMENT_NODE
      ? range.endContainer : range.endContainer.parentElement;
    const messageBody = startNode?.closest('.message-body');
    if (!messageBody || endNode?.closest('.message-body') !== messageBody) return;
    // 模态弹层不清除 window.getSelection()：设置页里右键会拿着底层会话的残留选区，
    // 弹出"复制选中/快速发送"（会话页菜单）。这里把选区菜单限制在同一弹层内。
    const dialog = event.target.closest?.('dialog[open]');
    if (dialog && !dialog.contains(messageBody)) return;
    if (!dialog && topLayerContainer() !== document.body) return;
    event.preventDefault();
    showTextContextMenu(event, selection.toString(), 'selection', null);
  });
  // 记录指针类型（捕获阶段：即使后续 handler 停掉传播也要先记到）。只记不拦，行为零影响。
  document.addEventListener('pointerdown', (event) => {
    lastPointerType = event.pointerType || 'mouse';
  }, true);
  document.addEventListener('pointerdown', (event) => {
    if (!event.target.closest?.('#textContextMenu')) hideTextContextMenu();
  });
  const textContextMenu = ensureContextMenu();
  textContextMenu.addEventListener('mousedown', (event) => {
    // 阻止菜单按钮抢走文本框焦点，保持选中状态可见。
    if (event.target.closest?.('[data-context-action]')) event.preventDefault();
  });
  textContextMenu.addEventListener('click', (event) => {
    const button = event.target.closest('[data-context-action]');
    if (button) runTextContextAction(button.dataset.contextAction);
  });
  textContextMenu.addEventListener('keydown', (event) => {
    const buttons = [...textContextMenu.querySelectorAll('button:not(:disabled)')];
    const index = buttons.indexOf(document.activeElement);
    if (event.key === 'Escape') {
      event.preventDefault();
      hideTextContextMenu();
      contextMenuPreviousFocus?.focus?.({ preventScroll: true });
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const offset = event.key === 'ArrowDown' ? 1 : -1;
      buttons[(index + offset + buttons.length) % buttons.length]?.focus();
    } else if (event.key === 'Home' || event.key === 'End') {
      event.preventDefault();
      buttons[event.key === 'Home' ? 0 : buttons.length - 1]?.focus();
    }
  });
  window.addEventListener('blur', hideTextContextMenu);
  window.addEventListener('resize', hideTextContextMenu);
  window.addEventListener('scroll', hideTextContextMenu, true);
  // 主对话添加菜单：菜单挂在 body 上，文件选择保持同步点击。
  document.addEventListener('click', (event) => {
    const item = event.target.closest?.('#attachMenu [data-attach-kind]');
    if (!item) return;
    event.preventDefault();
    hideAttachMenu();
    if (goalBlocksChat()) return;
    const kind = item.getAttribute('data-attach-kind');
    if (kind === 'goal') {
      if (setGoalDraftMode(true)) $('#messageInput')?.focus();
      return;
    }
    // 必须在用户点击栈中直接打开，手机浏览器不允许 await 后弹出文件选择。
    openFilePicker(kind);
  });
  document.addEventListener('pointerdown', (event) => {
    if (event.target.closest?.('#attachMenu') || event.target.closest?.('#attachButton')) return;
    hideAttachMenu();
  });
  document.addEventListener('keydown', (event) => {
    const menu = $('#attachMenu');
    if (!menu || menu.hidden || !event.target.closest?.('#attachMenu, #attachButton')) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      hideAttachMenu();
      $('#attachButton')?.focus();
    } else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault();
      const buttons = [...menu.querySelectorAll('button:not(:disabled)')];
      const index = buttons.indexOf(document.activeElement);
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1
        : (index + (event.key === 'ArrowUp' ? -1 : 1) + buttons.length) % buttons.length;
      buttons[next]?.focus();
    }
  });
  window.addEventListener('resize', hideAttachMenu);
  window.addEventListener('scroll', hideAttachMenu, true);
  // 文件动作条在手机上的「⋯」菜单：菜单挂在 body 上（挂进 #messages 迟早被消息重渲染连根拔掉），
  // 所以它的点击必须在 document 这一层接，再交给同一个 runFileAction。
  document.addEventListener('click', (event) => {
    const item = event.target.closest?.('#fileActionMenu [data-file-open], #fileActionMenu [data-file-reveal], #fileActionMenu [data-file-save-as], #fileActionMenu [data-file-copy-path]');
    if (!item) return;
    event.preventDefault();
    hideFileActionMenu();
    void runFileAction(item);
  });
  document.addEventListener('pointerdown', (event) => {
    if (event.target.closest?.('#fileActionMenu') || event.target.closest?.('[data-file-more]')) return;
    hideFileActionMenu();
  });
  window.addEventListener('resize', hideFileActionMenu);
  window.addEventListener('scroll', hideFileActionMenu, true);
  // 大图右键 → 复制图片剪贴板（仅 pywebview 窗口自绘菜单；真实浏览器保留原生“复制图片”菜单）。
  document.addEventListener('contextmenu', (event) => {
    if (!isPywebview()) return;
    if (!event.target.closest?.('#imageLightboxImg')) return;
    event.preventDefault();
    showImageContextMenu(event);
  });
  document.addEventListener('pointerdown', (event) => {
    if (!event.target.closest?.('#imageContextMenu')) hideImageContextMenu();
  });
  const imageMenu = ensureImageContextMenu();
  imageMenu.addEventListener('contextmenu', (event) => event.preventDefault());
  imageMenu.addEventListener('click', (event) => {
    const button = event.target.closest('[data-image-context-action]');
    if (button) runImageContextAction(button.dataset.imageContextAction);
  });
  imageMenu.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') { event.preventDefault(); hideImageContextMenu(); }
  });
  window.addEventListener('blur', hideImageContextMenu);
  window.addEventListener('resize', hideImageContextMenu);
  window.addEventListener('scroll', hideImageContextMenu, true);
}

function bindModelSettings() {
  $('#authForm').addEventListener('submit', async (event) => {
    event.preventDefault();
    try {
      await authenticate($('#tokenInput').value.trim());
      $('#authDialog').close();
      await startHome();
    } catch (error) {
      $('#authError').textContent = error.message;
    }
  });
  $('#modelSelect').addEventListener('change', saveModelSelection);
  $('#modelSelect').addEventListener('change', () => {
    updateDeepReasoningButton();
    if (state.contextUsage) renderContextUsage();
  });
  $('#composerModelSelect').addEventListener('change', saveComposerModelSelection);
  // 自动化脚本 / 程序化改值（page.selectOption）不经过浮层：change 后把触发按钮文案对齐一次。
  $('#composerModelSelect').addEventListener('change', () => {
    syncComposerModelPicker();
    updateDeepReasoningButton();
    if (state.contextUsage) renderContextUsage();
  });
  document.addEventListener('cat-chat:model-overrides-updated', () => {
    updateDeepReasoningButton();
    if (state.contextUsage) renderContextUsage();
  });
  $('#agentSelect').addEventListener('change', saveAgentSelection);
  $('#openSkills').addEventListener('click', () => {
    // 打开即重渲染：清掉上一会话可能残留的「已引用」标签与计数（quotedSkillIds
    // 在 openConversation 里已重置，但列表内容是打开前渲染的）；「查看说明」展开态同样回收。
    state.skillQuickExpandedId = '';
    renderSkills($('#skillSearch')?.value || '');
    // 桌面才显示「/ 唤起」与「Enter 插入 · Esc 关闭」提示（手机抽屉没有物理键盘）。
    const coarse = isCoarsePointer();
    if ($('#skillSlashHint')) $('#skillSlashHint').hidden = coarse;
    if ($('#skillQuickKeys')) $('#skillQuickKeys').hidden = coarse;
    $('#skillsDialog').classList.toggle('is-drawer', coarse);
    $('#skillsDialog').showModal();
  });
  $('#openTasks').addEventListener('click', () => $('#tasksDialog').showModal());
  // 显式刷新按钮：适配 EXE 内嵌 pywebview 无法使用 F5 的场景，EXE 与浏览器通用。
  $('#reloadPage')?.addEventListener('click', () => reloadPage());
  // 手机端顶栏折叠条（桌面不渲染）：按当前状态取反，收起/展开操作区。
  $('#toggleTopbarCompact')?.addEventListener('click', () => {
    const topbar = $('.topbar');
    setTopbarCompact(!(topbar && topbar.classList.contains('compact')));
  });
  $('#clearTerminalTasks').addEventListener('click', clearTerminalTasks);
  $('#activeTaskBar').addEventListener('click', (event) => {
    if (event.target.closest('[data-open-tasks]')) $('#tasksDialog').showModal();
  });
  // 审批模式上拉框：触发按钮负责开合，选项按钮才是选择（点选后由 switchPermissionMode 收起）。
  $('#permissionModeButton').addEventListener('click', (event) => {
    event.stopPropagation();
    togglePermissionModeMenu();
  });
  $('#permissionModeMenu').addEventListener('click', (event) => {
    const option = event.target.closest('[data-permission-mode]');
    if (option && !option.disabled) switchPermissionMode(option.dataset.permissionMode);
  });
  window.addEventListener('resize', positionPermissionModeMenu);
  window.addEventListener('scroll', positionPermissionModeMenu, true);
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || !permissionMenuState.open) return;
    closePermissionModeMenu();
    $('#permissionModeButton').focus();
  });
  // 输入区模型「可搜索下拉」：触发按钮开合 + 面板内点击委托 + 搜索过滤 + 键盘选择。
  // 浮层打开时会挂到 body（fixed 定位），所以查找一律按 id，不用后代选择器。
  $('#composerModelTrigger')?.addEventListener('click', (event) => {
    event.stopPropagation();
    toggleComposerModelPicker();
  });
  $('#composerModelPanel')?.addEventListener('click', handleComposerModelPickerClick);
  $('#composerModelSearch')?.addEventListener('input', (event) => filterComposerModelPicker(event.target.value));
  $('#composerModelSearch')?.addEventListener('keydown', handleComposerModelPickerKey);
  window.addEventListener('resize', positionComposerModelPicker);
  window.addEventListener('scroll', positionComposerModelPicker, true);
  document.addEventListener('keydown', (event) => {
    // 搜索框内的 Esc 由 handleComposerModelPickerKey 消费（已 stopPropagation）；
    // 这里兜住「焦点不在搜索框」时的关闭（如点过列表项之后）。
    if (event.key !== 'Escape' || !composerPickerState.open) return;
    closeComposerModelPicker();
    $('#composerModelTrigger')?.focus();
  });
  // 任务卡片上只有三个显式动作（停止 / 详情 / 跳转），按「破坏性优先」判定；
  // 卡片本体不是动作区——点任务名、说明、空白一律无副作用（此前整卡可点，读日志或
  // 选中文本时一次误触就切走会话并顺手关掉面板）。所以这里不需要兜底跳转分支。
  $('#taskList').addEventListener('click', (event) => {
    const cancelButton = event.target.closest('[data-task-cancel]');
    if (cancelButton) {
      event.stopPropagation();
      cancelTask(cancelButton.dataset.taskCancel);
      return;
    }
    const detailButton = event.target.closest('[data-task-detail]');
    if (detailButton) {
      event.stopPropagation();
      const item = detailButton.closest('[data-task-id]');
      const panel = item?.querySelector('.task-detail');
      const log = item?.querySelector('.task-log');
      // 展开态以日志框为准：详情行可能为空（无结构化字段），日志容器则常驻。
      const open = log ? log.hidden : Boolean(panel?.hidden);
      if (panel) panel.hidden = !open;
      // 详情面板与任务日志同开同关（日志是这个折叠块的正文，不该再多一个按钮）。
      if (log) log.hidden = !open;
      detailButton.setAttribute('aria-expanded', String(open));
      detailButton.textContent = open ? '收起' : '详情';
      // 展开即拉一次日志；任务还在跑时由任务列表轮询持续续拉（cursor 只取新增行）。
      setTaskLogOpen(detailButton.dataset.taskDetail, open);
      return;
    }
    const openButton = event.target.closest('[data-task-open]');
    if (!openButton) return;
    event.stopPropagation();
    const task = state.tasks.find((value) => value.id === openButton.dataset.taskOpen);
    const conversationId = String(task?.conversation_id || '');
    if (!conversationId) {
      toast('这个任务没有关联的对话');
      return;
    }
    $('#tasksDialog').close();
    // 与侧栏打开会话同口径：失败要出声（此前是未捕获的 Promise 拒绝）。
    openConversation(conversationId).catch((error) => toast(`打开会话失败：${error.message}`));
  });
  // 日志滚动位置影响「新行到来/整表重绘时贴不贴底」：用户上翻读历史时不能被拽回底部。
  // scroll 不冒泡，但捕获阶段会经过祖先容器，所以委托在 #taskList 上监听（第三个参数 true）。
  $('#taskList').addEventListener('scroll', (event) => {
    const lines = event.target?.closest?.('.task-log-lines');
    const item = lines?.closest?.('[data-task-id]');
    if (!lines || !item) return;
    setTaskLogStick(item.dataset.taskId, lines.scrollHeight - lines.scrollTop - lines.clientHeight < 12);
  }, true);
  $('#mcpStatus').addEventListener('click', () => {
    $('#settingsDialog').showModal();
    switchSettingsTab('mcp');
  });
  // 顶栏「刷新」与「卸载模型」已回到操作区常驻（不再藏进「⋯」溢出菜单）。
  document.addEventListener('click', (event) => {
    // 会话「⋯」菜单：点击菜单与触发按钮之外的位置即关闭。
    const conversationMenu = $('#conversationItemMenu');
    if (conversationMenu && !conversationMenu.hidden
      && !conversationMenu.contains(event.target)
      && !event.target.closest?.('[data-action="open-conversation-menu"]')) {
      closeConversationMenu();
    }
  });
  // MCP 连接器（设置 → MCP 连接器）：列表用事件委托（行会随轮询重绘，逐个绑会漏），
  // 表单按钮各自直连；搜索框输入即过滤（不另存状态，输入框就是唯一来源）。
  $('#mcpList')?.addEventListener('click', handleMcpListClick);
  $('#mcpSearchInput')?.addEventListener('input', () => renderMcp());
  $('#mcpAddNew')?.addEventListener('click', () => openMcpForm());
  $('#mcpFormMode')?.addEventListener('click', (event) => {
    const button = event.target.closest?.('[data-mcp-mode]');
    if (button) setMcpFormMode(button.dataset.mcpMode);
  });
  for (const id of ['#mcpFormSave', '#mcpFormJsonSave']) {
    $(id)?.addEventListener('click', submitMcpForm);
  }
  for (const id of ['#mcpFormCancel', '#mcpFormJsonCancel', '#mcpFormBack']) {
    $(id)?.addEventListener('click', closeMcpForm);
  }
}

function bindAppearance() {
  // 外观面板控件为可选增强：旧版 index.html 没有这些节点时不影响其它事件。
  const appearanceReset = $('#resetAppearance');
  const setAppearanceStatus = (text) => {
    const status = $('#appearanceStatus'); if (status) status.textContent = text;
  };
  const setFontStatus = (text) => {
    const status = $('#chatFontStatus'); if (status) status.textContent = text;
  };
  let appearanceStatusTimer = 0;
  let appearanceCommitGeneration = 0;
  const appearanceFields = (...keys) => {
    const form = appearanceFormValues();
    return Object.fromEntries(keys.map((key) => [key, form[key]]));
  };
  // 只应用不落库：字号滑块拖动、自定义字体逐字符输入这类高频事件走这里，
  // 逐像素打接口既无意义也拖慢输入。
  const previewAppearance = (key) => {
    previewAppearancePatch(appearanceFields(key));
    syncAppearanceControls();
  };
  // 即时落库：外观面板的每一次「确定」改动都立刻保存。
  // 为什么不再有「保存外观」按钮：聊天背景、提示音本来就是即时的，皮肤选中也立刻生效，
  // 只留主题/字体需要点按钮时，用户根本不知道自己漏存了什么（而且按钮还夹在卡片中间）。
  // 现在整页统一为「改了就是改了」，底部只留「恢复默认外观」。
  const commitAppearance = async (values, successMessage = '已保存') => {
    const generation = ++appearanceCommitGeneration;
    clearTimeout(appearanceStatusTimer);
    setAppearanceStatus('正在保存…');
    try {
      const write = saveAppearance(values);
      syncAppearanceControls();
      await write;
      if (generation === appearanceCommitGeneration) {
        setAppearanceStatus(successMessage);
        appearanceStatusTimer = setTimeout(() => setAppearanceStatus(''), 1800);
      }
      return true;
    } catch (error) {
      const message = `保存外观失败：${error.message}`;
      if (generation === appearanceCommitGeneration) setAppearanceStatus(message);
      toast(message);
      return false;
    } finally {
      syncAppearanceControls();
    }
  };
  $$('input[name="appearanceUiStyle"]').forEach((input) =>
    input.addEventListener('change', () => {
      if (!input.checked) return;
      applyUiStyle(input.value);
    }));
  $$('input[name="appearanceTheme"]').forEach((input) =>
    input.addEventListener('change', () => { void commitAppearance(appearanceFields('theme')); }));
  $$('input[name="appearanceChatFont"]').forEach((input) =>
    input.addEventListener('change', () => { void commitAppearance(appearanceFields('chat_font_family', 'chat_font_family_custom')); }));
  $$('input[name="appearanceComposerExpandStyle"]').forEach((input) =>
    input.addEventListener('change', () => { void commitAppearance(appearanceFields('composer_expand_style')); }));
  // 皮肤跟随方式：先落库模式，再（切回自动时）按当前模型同步一次皮肤。
  $$('input[name="appearanceSkinMode"]').forEach((input) => input.addEventListener('change', async () => {
    if (!input.checked) return;
    if (await commitAppearance(appearanceFields('skin_mode')) && input.value === 'auto') {
      try {
        await applyModelSkinFor(composerModelChoice());
      } catch (error) {
        toast(`自动换肤失败：${error.message}`);
      } finally {
        syncAppearanceControls();
      }
    }
  }));
  // 模型皮肤卡片：点一下 = 选中该皮肤，并**同时切到手动模式**（用户手挑的结果不能被
  // 模型规则立刻覆盖）。同时清掉配色皮肤的 radio，保证面板里只有一个选中项。
  $('#appearanceModelSkinGrid')?.addEventListener('click', (event) => {
    const card = event.target.closest('.appearance-model-skin-card');
    if (!card?.dataset.skin) return;
    $$('input[name="appearanceSkin"]').forEach((input) => { input.checked = false; });
    $$('#appearanceModelSkinGrid .appearance-model-skin-card').forEach((item) => {
      const active = item === card;
      item.classList.toggle('is-active', active);
      item.setAttribute('aria-checked', active ? 'true' : 'false');
    });
    const mode = $('input[name="appearanceSkinMode"][value="manual"]');
    if (mode) mode.checked = true;
    void commitAppearance(appearanceFields('skin', 'skin_mode'));
  });
  // 点配色皮肤 radio = 也在手挑，同样切到手动模式（否则保存后又被模型规则覆盖）。
  $$('input[name="appearanceSkin"]').forEach((input) => input.addEventListener('change', () => {
    if (!input.checked) return;
    $$('#appearanceModelSkinGrid .appearance-model-skin-card').forEach((item) => {
      item.classList.remove('is-active');
      item.setAttribute('aria-checked', 'false');
    });
    const mode = $('input[name="appearanceSkinMode"][value="manual"]');
    if (mode) mode.checked = true;
    void commitAppearance(appearanceFields('skin', 'skin_mode'));
  }));
  // 字号滑块：拖动时只预览，松手（change）才落库。
  $('#chatFontSize')?.addEventListener('input', () => previewAppearance('chat_font_size'));
  $('#chatFontSize')?.addEventListener('change', () => { void commitAppearance(appearanceFields('chat_font_size')); });
  // 消息卡片不透明度滑块：拖动时只预览，松手（change）才落库。
  $('#messageCardOpacity')?.addEventListener('input', () => previewAppearance('message_card_opacity'));
  $('#messageCardOpacity')?.addEventListener('change', () => { void commitAppearance(appearanceFields('message_card_opacity')); });
  // 点选字体（原生 select：手机上弹系统选择器，不必打字）。
  $('#chatFontPick')?.addEventListener('change', () => { void commitAppearance(appearanceFields('chat_font_family', 'chat_font_family_custom')); });
  // 自定义字体名：边打边预览，失焦/回车（change）才落库。
  $('#chatFontFamilyCustom')?.addEventListener('input', () => previewAppearance('chat_font_family_custom'));
  $('#chatFontFamilyCustom')?.addEventListener('change', () => { void commitAppearance(appearanceFields('chat_font_family_custom')); });
  // 完成提示音 / 托盘完成卡片：即时保存（与「插话直达」同款，不走「保存外观」统一落库——
  // 功能开关要的是"点了就生效"，跟主题预览那种"攒一批再存"是两种交互）。
  // 音量滑条用 change（松手才存）而不是 input（拖动过程每格打一次 API）。
  $('#doneSoundToggle')?.addEventListener('change', (event) => { void saveDoneSound(event.target.checked); });
  $('#trayDoneToastToggle')?.addEventListener('change', (event) => { void saveTrayDoneToast(event.target.checked); });
  $('#doneSoundVolume')?.addEventListener('change', (event) => { void saveDoneSoundVolume(event.target.value); });
  $('#doneSoundVolume')?.addEventListener('input', (event) => {
    syncRangeFill(event.target);
    const output = $('#doneSoundVolumeValue');
    if (output) output.textContent = `${event.target.value}%`;
  });
  $('#previewDoneSound')?.addEventListener('click', previewDoneSound);
  // 托盘「任务完成」卡片点开后的回跳：launcher.evaluate_js 派发该事件（见 open_main_window）。
  window.addEventListener('naiba:open-conversation', (event) => {
    const id = String(event.detail?.conversationId || '');
    if (id) void openConversation(id).catch(error => toast(`打开会话失败：${error.message}`));
  });
  appearanceReset?.addEventListener('click', async () => {
    const changed = await commitAppearance(
      { theme: 'system', skin: 'violet', skin_mode: 'auto', composer_expand_style: 'frosted', message_card_opacity: 50, chat_font_size: 15, chat_font_family: 'system', chat_font_family_custom: '' },
      '已恢复默认外观（保留聊天背景）',
    );
    if (changed) setFontStatus('');
  });
  // 聊天背景：选图（走 /api/uploads，不进待发送附件列表）、强度滑杆、清除。
  // 控件在旧 index.html 里不存在时整块跳过（与上面外观控件同款的可选增强约定）。
  bindChatBackgroundControls();
  // 背景图编辑器（白板取景）：入口、拖动/滚轮/双指、适配按钮、收口关闭。
  bindChatBackgroundEditor();
  // 应用图标（侧栏底部齿轮右侧）：弹窗预览 + 选择图片 / 恢复默认，重启生效。
  bindAppIconControls();
}

function bindConversationEvents() {
  // 删除后的撤销条：只有一个动作（撤销）。10 秒窗口与进度条时长由 04-messages 负责，
  // 这里只保证点得到——条本身是 body 上的常驻节点，不能每次删除都重新绑监听。
  $('#undoBarAction')?.addEventListener('click', () => { void undoLastDelete(); });
  // 会话条目「⋯」菜单：菜单项点击 → 重命名/删除；点击外部、Esc、侧栏滚动均关闭。
  $('#conversationItemMenu')?.addEventListener('click', (event) => {
    const button = event.target.closest('[data-conversation-action]');
    if (!button) return;
    const id = conversationMenuTargetId();
    closeConversationMenu();
    if (!id) return;
    if (button.dataset.conversationAction === 'rename') openRenameConversation(id);
    else if (button.dataset.conversationAction === 'copy-id') {
      // 复制的是用户点开的那一行自己的编号（不是当前正在查看的会话），也不切换视图。
      copyText(id)
        .then(() => toast('已复制会话 ID'))
        .catch((error) => toast(`复制会话 ID 失败：${error.message}`));
    }
    else if (button.dataset.conversationAction === 'archive') {
      toggleConversationArchive(id).catch((error) => toast(`归档失败：${error.message}`));
    } else if (button.dataset.conversationAction === 'delete') {
      deleteConversation(id).catch((error) => toast(`删除失败：${error.message}`));
    }
  });
  $('#renameConversationForm')?.addEventListener('submit', saveRenameConversation);
  $('#newWorkspaceForm')?.addEventListener('submit', saveNewWorkspace);
  // Esc 关闭 ⋯ 菜单：菜单本身不一定持有焦点（点击 ⋯ 后焦点在按钮上），
  // 因此挂在 document 上而不是菜单元素上。
  // 分支链面板（点会话行 ⑂ 徽标 / ⑂N 计数弹出）：点条目切会话；点外部 / Esc / 侧栏滚动收起。
  $('#branchChainList')?.addEventListener('click', (event) => {
    const button = event.target.closest('[data-branch-goto]');
    if (!button) return;
    const target = button.dataset.branchGoto || '';
    closeBranchChainPanel();
    if (target && target !== state.conversationId) {
      openConversation(target).catch((error) => toast(`打开会话失败：${error.message}`));
    }
  });
  $('#branchChainClose')?.addEventListener('click', closeBranchChainPanel);
  // 点面板与徽标之外收起。徽标自己负责开/关切换，这里必须放行——否则一次点击会
  // 先被 toggle 打开、再被这里立刻关掉（表现为「点了没反应」）。
  document.addEventListener('click', (event) => {
    const panel = $('#branchChainPanel');
    if (!panel || panel.hidden) return;
    if (panel.contains(event.target)) return;
    if (event.target.closest?.('[data-action="open-branch-chain"]')) return;
    closeBranchChainPanel();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    const menu = $('#conversationItemMenu');
    if (menu && !menu.hidden) closeConversationMenu();
    const viewMenu = $('#sidebarViewMenu');
    if (viewMenu && !viewMenu.hidden) closeSidebarViewMenu();
    const chain = $('#branchChainPanel');
    if (chain && !chain.hidden) closeBranchChainPanel();
  });
  // Agent 编辑表单：快捷提示词面板（套用 / × 删除）+ 另存 + 角色卡追加导入。
  $('#agentPromptPresetButton')?.addEventListener('click', (event) => {
    event.stopPropagation();
    void toggleAgentPromptPresetPanel();
  });
  $('#agentPromptPresetClose')?.addEventListener('click', closeAgentPromptPresetPanel);
  $('#agentPromptPresetPanel')?.addEventListener('click', handleAgentPromptPresetPanelClick);
  // 点击面板与按钮之外收起；面板挂在弹层内部，用 composedPath 判断是否点在面板里。
  // 编辑/另存弹窗（#promptPresetDialog）属于同一流程，点它不算"点外面"——否则从面板点 ✎
  // 进去改完保存，面板会在保存那一下被误关（冒烟实测）。
  document.addEventListener('click', (event) => {
    const panel = $('#agentPromptPresetPanel');
    if (!panel || panel.hidden) return;
    const path = event.composedPath ? event.composedPath() : [];
    if (path.includes(panel) || path.includes($('#agentPromptPresetButton'))
        || path.includes($('#promptPresetDialog'))) return;
    closeAgentPromptPresetPanel();
  });
  window.addEventListener('resize', positionAgentPromptPresetPanel);
  // 弹层里按 Esc：面板开着就先收面板，别把整个 Agent 弹层关掉。
  $('#agentDialog')?.addEventListener('cancel', (event) => {
    const panel = $('#agentPromptPresetPanel');
    if (panel && !panel.hidden) {
      event.preventDefault();
      closeAgentPromptPresetPanel();
    }
  });
  $('#saveAgentPromptPreset')?.addEventListener('click', openAgentPromptPresetSaveDialog);
  $('#promptPresetForm')?.addEventListener('submit', saveAgentPromptPreset);
  $('#importAgentCharacterCard')?.addEventListener('click', () => $('#agentCharacterCardFileInput')?.click());
  $('#agentCharacterCardFileInput')?.addEventListener('change', (event) => {
    const file = event.target.files?.[0];
    if (file) importAgentCharacterCard(file);
    event.target.value = '';
  });
  // 自定义头像：选图后本地预览，保存 Agent 时才上传（新建时还没有 id）。
  $('#pickAgentAvatar')?.addEventListener('click', pickAgentAvatar);
  $('#agentAvatarFileInput')?.addEventListener('change', (event) => {
    const file = event.target.files?.[0];
    if (file) handleAgentAvatarFile(file);
    event.target.value = '';
  });
  $('#skillSearch').addEventListener('input', (event) => renderSkills(event.target.value));
  // 桌面快捷键：搜索框内 Enter = 插入第一个匹配项（页脚提示「Enter 插入 · Esc 关闭」）。
  // 粗指针（手机抽屉）无物理键盘，不绑，避免软键盘「换行/完成」误插。
  $('#skillSearch').addEventListener('keydown', (event) => {
    if (isCoarsePointer() || event.key !== 'Enter' || event.isComposing) return;
    const first = $('#skillList')?.querySelector('[data-skill-insert]');
    if (!first) return;
    event.preventDefault();
    const skill = skillList().find((s) => s.id === first.dataset.skillInsert);
    if (!skill) return;
    insertSkillRefAtCursor(skill);
    renderInputMirror();
    $('#skillsDialog').close();
    $('#messageInput').focus();
  });
  $('#composerForm').addEventListener('submit', (event) => {
    event.preventDefault();
    // 输入区在编辑态下已移到消息处，提交同一表单时确认当前编辑。
    if (state.editingMessageId) { confirmActiveEdit(); return; }
    // GOAL 活跃时输入交给目标（sendChatMessage 内按目标状态路由或给出原因）；
    // 目标状态尚未确认/写入中也不再误判成「停止目标」。
    if (!goalDraftEnabled() && (goalInputGoal() || goalBlocksChat())) { void sendMessage(); return; }
    if (state.memberConversationId && $('#sendButton').dataset.sendMode === 'member-queue') { void sendMessage(); return; }
    if (state.chatRunId || state.abortController) cancelCurrentRun();
    else sendMessage();
  });
  // 「插话」按钮：运行中出现（可用性由 updateSendButtonState 单点维护），
  // 点了只是入队——真正的「现在就用上这条指令」是队列行上的「引导」。
  $('#interjectButton').addEventListener('click', () => { void sendRunInterjection(); });
  $('#messageInput').addEventListener('input', () => { resizeTextarea(); renderInputMirror(); updateSkillPopup(); updateFilePopup(); updateSendButtonState(); });
  // 光标移动（点选 / 方向键 / Home·End）也要把镜像层滚到同一位置，否则可见文字会与光标错行。
  $('#messageInput').addEventListener('select', () => { updateSkillPopup(); syncComposerMirrorScroll(); });
  $('#messageInput').addEventListener('click', () => { updateSkillPopup(); updateFilePopup(); syncComposerMirrorScroll(); });
  $('#messageInput').addEventListener('focus', () => { updateSkillPopup(); updateFilePopup(); syncComposerMirrorScroll(); });
  $('#messageInput').addEventListener('scroll', () => { syncComposerMirrorScroll(); positionSkillPopup(); positionFilePopup(); });
  // 弹层跟随：窗口 resize 之外还必须跟 visualViewport 的 resize/scroll —— 软键盘开合只走
  // visualViewport（布局视口不动），不跟的话手机上 @// 弹层拿到的是过期坐标、
  // 上半截被顶出可视屏幕（2026-09-30 手机截图报障）。三个来源复用同一重定位回调。
  const repositionComposerPopups = () => { positionSkillPopup(); positionFilePopup(); };
  window.addEventListener('resize', repositionComposerPopups);
  window.visualViewport?.addEventListener('resize', repositionComposerPopups);
  window.visualViewport?.addEventListener('scroll', repositionComposerPopups);
  $('#messageInput').addEventListener('keydown', (event) => {
    if (!goalInputGoal() && goalBlocksChat()) return;
    // @ 工作区引用弹层优先消费按键（Tab 进目录 / Shift+Tab 返回 / Enter 引用）。
    if (handleFilePopupKey(event)) {
      if (event.key === 'Escape') event.stopPropagation();
      return;
    }
    if (popupState.open) {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        moveSkillPopupSelection(event.key === 'ArrowDown' ? 1 : -1);
        return;
      }
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        const sel = popupState.items[popupState.selectedIndex];
        if (sel) commitSkillSelection(sel);
        return;
      }
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        hideSkillPopup();
        return;
      }
    }
    if (event.key === 'Escape' && state.editingMessageId) {
      event.preventDefault();
      event.stopPropagation();
      cancelActiveEdit();
      return;
    }
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      // 手机 / 平板（粗指针）：裸回车 = **换行**，不发送也不入队。
      // 理由：虚拟键盘上没有 Shift 键，若沿用桌面语义，用户永远敲不出换行（换行只能靠 Shift+Enter，
      // 而那个组合在触屏上不存在）；发送按钮就在右手边，手机不需要跟 Enter 抢这个键。
      // 外接键盘仍可用 Ctrl/Cmd+Enter 发送（下面的分支照旧命中），所以能力没有丢。
      if (isCoarsePointer() && !(event.ctrlKey || event.metaKey)) return;
      event.preventDefault();
      // 编辑态下回车同样确认编辑，与当前输入区的发送按钮保持一致。
      if (state.editingMessageId) { confirmActiveEdit(); return; }
      // 目标活跃：回车 = 把输入交给目标（不是 Run 插话队列；GOAL 下那条通道会被后端拒绝）。
      if (goalIsActive() && !goalDraftEnabled()) { void sendMessage(); return; }
      if (state.chatRunId || state.abortController) {
        // 运行中回车 = 入队插话（Ctrl/Cmd+回车 = 把队列里所有待引导项一次放行）。
        // 刻意不再是「回复进行中，请等待完成」——运行中打字本来就是合法输入通道。
        if (state.memberConversationId && !event.ctrlKey && !event.metaKey) void sendMessage();
        else if (event.ctrlKey || event.metaKey) void guideAllInterjections();
        else void sendRunInterjection();
      } else {
        sendMessage();
      }
    }
  });
  $('#skillPopup').addEventListener('mousedown', (event) => event.preventDefault());
  $('#filePopup').addEventListener('mousedown', (event) => event.preventDefault());
  $('#filePopup').addEventListener('click', handleFilePopupClick);
  $('#skillPopup').addEventListener('click', (event) => {
    const button = event.target.closest('[data-skill-index]');
    if (!button) return;
    const sel = popupState.items[Number(button.dataset.skillIndex)];
    if (sel) commitSkillSelection(sel);
  });
  $('#skillPopup').addEventListener('mouseover', (event) => {
    const button = event.target.closest('[data-skill-index]');
    if (!button) return;
    const idx = Number(button.dataset.skillIndex);
    if (idx !== popupState.selectedIndex) setSkillPopupSelection(idx);
  });
  $('#skillList').addEventListener('click', (event) => {
    // 行尾 ⋯：展开完整 description / 隐藏（阻止冒泡，别触发行的插入）。
    const more = event.target.closest('[data-skill-more]');
    if (more) {
      event.preventDefault();
      event.stopPropagation();
      toggleSkillQuickMenu(more);
      return;
    }
    // 展开态的完整说明块：点击任意处即收起（收起也用重渲染，与展开同一条路径）。
    const desc = event.target.closest('[data-skill-desc]');
    if (desc) {
      event.preventDefault();
      event.stopPropagation();
      state.skillQuickExpandedId = '';
      renderSkills($('#skillSearch')?.value || '');
      return;
    }
    const button = event.target.closest('[data-skill-insert]');
    if (!button) return;
    const skill = skillList().find((s) => s.id === button.dataset.skillInsert);
    if (!skill) return;
    insertSkillRefAtCursor(skill);
    renderInputMirror();
    $('#skillsDialog').close();
    $('#messageInput').focus();
  });
  document.addEventListener('click', (event) => {
    if (!event.target.closest('.skills-quick-more')) hideSkillQuickMenu();
  });
  // 主对话「＋」统一为添加菜单，手机保留原来的两种文件选择。
  $('#attachButton').addEventListener('click', (event) => {
    if (!goalInputGoal() && goalBlocksChat()) return;
    event.stopPropagation();  // 别让下面的 document 点击兜底立刻把它收起来
    if ($('#attachMenu')?.hidden === false) hideAttachMenu();
    else showAttachMenu(event.currentTarget);
  });
  // composer-meta「快捷消息」面板：按钮开合 + 点击委托（插入/编辑/删除/新建）+ 点外部关闭
  $('#quickMessageButton')?.addEventListener('click', (event) => {
    event.stopPropagation();
    closeChatStatusPopover();
    toggleQuickMessagePanel();
  });
  $('#quickMessagePanel')?.addEventListener('click', handleQuickMessagePanelClick);
  window.addEventListener('resize', positionQuickMessagePanel);
  window.addEventListener('scroll', positionQuickMessagePanel, true);
  document.addEventListener('click', (event) => {
    // 审批上拉框：点菜单与触发按钮之外的地方即收起（触发按钮自身已 stopPropagation）。
    if (permissionMenuState.open && !event.target.closest?.('#permissionModeMenu')) closePermissionModeMenu();
    // 模型搜索浮层：点浮层与触发按钮之外即收起（触发按钮自身已 stopPropagation）。
    if (composerPickerState.open && !event.target.closest?.('#composerModelPanel')) closeComposerModelPicker();
    if (!quickPanelState.open) return;
    if (event.target.closest?.('#quickMessagePanel')) return;
    if (event.target.closest?.('#quickMessageButton')) return;
    if (event.target.closest?.('#starterPromptDialog')) return;
    closeQuickMessagePanel();
  });
  $('#fileInput').addEventListener('change', (event) => { if (goalInputGoal() || !goalBlocksChat()) uploadFiles([...event.target.files]); event.target.value = ''; });
  // 全窗口兜底：拖放落点在输入区（或 Skill 上传区）之外时，只吞掉默认行为、什么都不做。
  // 不拦的话 WebView2 会把拖入的文件/文件夹当成 URL **导航走整个页面**（聊天记录、
  // 未发送内容全丢），而"顺手在消息区松手还建了索引 chip"也是没人想要的副作用。
  // dragover 也要 preventDefault：不声明"这里可以放"，drop 事件根本不会派发，
  // 也就轮不到这里的 preventDefault。输入区/Skill 区自己的处理器已各自 preventDefault，
  // 冒泡到这里时 defaultPrevented 已为 true，直接放行。
  document.addEventListener('dragover', (event) => {
    if (event.dataTransfer?.types?.includes('Files')) event.preventDefault();
  });
  document.addEventListener('drop', (event) => {
    if (!event.dataTransfer?.types?.includes('Files')) return;
    if (event.defaultPrevented) return;
    event.preventDefault();
  });
  const composerWrap = document.querySelector('.composer-wrap');
  if (composerWrap) {
    composerWrap.addEventListener('dragover', (event) => {
      const types = event.dataTransfer?.types || [];
      const hasFiles = types.includes('Files');
      const hasPath = types.includes('application/x-naiba-file-path');
      if (!hasFiles && !hasPath) return;
      event.preventDefault();
      composerWrap.classList.add('dragover');
    });
    composerWrap.addEventListener('dragleave', (event) => {
      if (event.relatedTarget && composerWrap.contains(event.relatedTarget)) return;
      composerWrap.classList.remove('dragover');
    });
    composerWrap.addEventListener('drop', (event) => {
      const droppedPath = event.dataTransfer?.getData('application/x-naiba-file-path')
        || event.dataTransfer?.getData('text/uri-list');
      if (!event.dataTransfer?.files?.length && !droppedPath) return;
      event.preventDefault();
      composerWrap.classList.remove('dragover');
      if (!goalInputGoal() && goalBlocksChat()) return;
      if (hasDroppedDirectory(event)) {
        // 必须在同步阶段把 File 对象交给原生（dataTransfer 出了事件就失效），
        // 顺便把原生这一步的异常抓下来传给 Python 侧做诊断。
        const nativeError = handFilesToNative(event.dataTransfer?.files);
        void handleFolderDrop(event, nativeError);
        return;
      }
      if (event.dataTransfer.files?.length) uploadFiles([...event.dataTransfer.files]);
      else {
        const path = String(droppedPath).split('\n').find((item) => item && !item.startsWith('#')) || '';
        if (path) {
          const name = path.split(/[\\/]/).pop() || 'image';
          state.pendingFiles.push({ name, path, size: 0 });
          renderPendingFiles();
        }
      }
    });
  }
  // 记录用户是否停留在底部：流式输出时只有跟随底部才自动滚动，上滑阅读则不抢滚动。
  $('#messages').addEventListener('scroll', () => {
    setStickToBottom(isNearBottom());
  }, { passive: true });
  $('#messages').addEventListener('dragstart', (event) => {
    // 缩略图（带 data-large-url）由全局 dragstart 统一以"大图 URL"拖动，这里跳过避免重复设置。
    if (event.target.closest?.('[data-large-url]')) return;
    const image = event.target.closest?.('.attachment-image img, .media-image-link img');
    if (!image || !event.dataTransfer) return;
    const source = image.closest('a')?.href || image.src;
    event.dataTransfer.effectAllowed = 'copy';
    event.dataTransfer.setData('text/uri-list', source);
    event.dataTransfer.setData('text/plain', source);
    const cached = draggedFileCache.get(source);
    if (cached && event.dataTransfer.items?.add) {
      try { event.dataTransfer.items.add(cached); } catch (_error) { /* browser may reject cross-origin items */ }
    }
    if (cached) {
      try { event.dataTransfer.setData('DownloadURL', `${cached.type || 'application/octet-stream'}:${cached.name}:${source}`); } catch (_error) { /* optional Chrome hint */ }
    }
    const path = decodeURIComponent(new URL(source, location.href).searchParams.get('path') || '');
    if (path) event.dataTransfer.setData('application/x-naiba-file-path', path);
  });
  document.addEventListener('cat-chat:model-overrides-updated', () => { void refreshCurrentReasoningOptions({ force: true }); });
  $('#composerModelSelect')?.addEventListener('change', () => { void refreshCurrentReasoningOptions(); });
  $('#modelSelect')?.addEventListener('change', () => { void refreshCurrentReasoningOptions(); });
  $('#deepReasoningButton').addEventListener('click', toggleDeepReasoning);
  $('#reasoningMenu')?.addEventListener('keydown', handleReasoningMenuKey);
  $('#reasoningMenu')?.addEventListener('click', async (event) => {
    const effort = event.target.closest?.('[data-reasoning-effort]')?.dataset.reasoningEffort;
    if (effort) await setReasoningEffort(effort);
  });
  $('#reasoningRange')?.addEventListener('input', (event) => {
    const options = [...$('#reasoningRangeLabels').querySelectorAll('[data-reasoning-effort]')];
    const index = Number(event.target.value);
    const item = options[index];
    if (!item) return;
    const effort = item.dataset.reasoningEffort;
    $('#reasoningMenu')?.style.setProperty('--reasoning-progress', String(options.length > 1 ? index / (options.length - 1) : 0));
    const current = document.querySelector('#reasoningMenuCurrent');
    if (current) current.textContent = item.textContent;
    const description = document.querySelector('#reasoningRangeDescription');
    const help = { low: '轻量推理，优先响应速度', medium: '兼顾响应速度与思考深度', high: '复杂问题深度思考', xhigh: '投入更多思考处理复杂问题', max: '使用模型支持的最高思考强度' };
    if (description) description.textContent = help[effort] || '';
    options.forEach((button, i) => button.setAttribute('aria-checked', String(i === index)));
  });
  $('#reasoningRange')?.addEventListener('change', async (event) => {
    const options = [...$('#reasoningRangeLabels').querySelectorAll('[data-reasoning-effort]')];
    const effort = options[Number(event.target.value)]?.dataset.reasoningEffort;
    if (effort) await setReasoningEffort(effort);
  });
  // 点空白处收起强度列表（与快捷消息面板同款交互）
  document.addEventListener('click', (event) => {
    if (event.target.closest?.('#reasoningMenu') || event.target.closest?.('#deepReasoningButton')) return;
    closeReasoningMenu();
  });
  window.addEventListener('resize', positionReasoningMenu);
  window.addEventListener('scroll', positionReasoningMenu, true);
  $('#contextUsageButton').addEventListener('click', toggleContextUsagePopover);
  $('#contextUsagePopover').addEventListener('click', (event) => event.stopPropagation());
  for (const button of [$('#localCompactOpen'), $('#localCompactQuick')]) {
    button.addEventListener('click', () => {
      closeContextUsagePopover();
      openLocalCompaction();
    });
  }
  // 上下文提醒弹窗：「继续发送」走待续动作；任何关闭路径（Esc/✕/知道了）都要清掉待续动作。
  $('#contextWarningContinue').addEventListener('click', continueAfterContextWarning);
  $('#contextWarningDialog').addEventListener('close', resetContextWarningResume);
  window.addEventListener('resize', positionContextUsagePopover);
  window.addEventListener('scroll', positionContextUsagePopover, true);
  document.addEventListener('click', closeContextUsagePopover);
  // Agent 说明弹层（顶栏「?」）：与上下文用量弹层同一套开合规则。
  $('#agentHelpButton').addEventListener('click', toggleAgentHelpPopover);
  $('#agentHelpPopover').addEventListener('click', (event) => event.stopPropagation());
  window.addEventListener('resize', positionAgentHelpPopover);
  window.addEventListener('scroll', positionAgentHelpPopover, true);
  document.addEventListener('click', closeAgentHelpPopover);
  // 当前能力只读弹层：内容来自当前会话 first_turn 快照，切换会话不保留旧面板。
  $('#agentAbilityButton')?.addEventListener('click', toggleAgentAbilityPopover);
  $('#agentAbilityClose')?.addEventListener('click', closeAgentAbilityPopover);
  // 「编辑工具集」先讲清生效时机，确认后直通当前 Agent 的「工具集」页签。
  $('#agentAbilityEditTools')?.addEventListener('click', () => {
    closeAgentAbilityPopover();
    $('#agentAbilityEditDialog')?.showModal();
  });
  $('#agentAbilityEditCancel')?.addEventListener('click', () => $('#agentAbilityEditDialog')?.close());
  $('#agentAbilityEditConfirm')?.addEventListener('click', () => {
    $('#agentAbilityEditDialog')?.close();
    const agentId = String($('#agentSelect')?.value || '');
    const agent = (state.bootstrap?.agents || []).find((item) => String(item.id) === agentId);
    if (!agent) {
      $('#settingsDialog').showModal();
      switchSettingsTab('agent');
      return;
    }
    openAgentCard(agentId);
    switchAgentTab('tools');
    $('#agentToolFilter')?.focus();
  });
  $('#agentAbilityPopover')?.addEventListener('click', (event) => event.stopPropagation());
  window.addEventListener('resize', positionAgentAbilityPopover);
  window.addEventListener('scroll', positionAgentAbilityPopover, true);
  document.addEventListener('click', closeAgentAbilityPopover);
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    closeAgentAbilityPopover();
    closeAgentHelpPopover();
  });
  $('#messageInput').addEventListener('paste', handlePasteImage);
  // 右键菜单的「粘贴」在桌面壳里要能粘图片/文件：把原生驱动注入底层模块
  // （01-core 不能反向 import 12-chat-input，见 setClipboardPasteDriver 注释）。
  setClipboardPasteDriver(clipboardPasteDriver);
  // 切到工作台 / 任务总管时退出批量管理（同一个防成环口径：01-core 不反向 import 08）。
  setAppViewLeaveChat(exitSidebarBatchMode);
  $('#saveVision').addEventListener('click', saveVisionSettings);
  $('#testVision').addEventListener('click', testVisionConnection);
  $('#visionProvider').addEventListener('change', async () => {
    // 换 API 后先读出该档案的模型列表，再保存（避免把上一家的模型名写过去）。
    await populateVisionModels($('#visionProvider')?.value || '', '', true);
    saveVisionSettings({ quiet: true });
  });
  $('#visionModel').addEventListener('change', () => saveVisionSettings({ quiet: true }));
  $('#saveSearch').addEventListener('click', saveSearchSettings);
  $('#testSearch').addEventListener('click', testSearchConnection);
  $('#searchProfileSelect').addEventListener('change', (event) => {
    const profile = searchProfiles().find((item) => item.id === event.target.value) || {};
    renderSearchProfileFields(profile);
    $('#deleteSearchProfile').disabled = !event.target.value;
    if (event.target.value) {
      const profiles = searchProfiles();
      persistSearchProfiles(profiles, event.target.value, true).catch((error) => toast(`搜索 API 切换失败：${error.message}`));
    }
  });
  $('#addSearchProfile').addEventListener('click', addSearchProfile);
  $('#deleteSearchProfile').addEventListener('click', deleteSearchProfile);
  $('#pendingFiles').addEventListener('click', (event) => {
    const button = event.target.closest('[data-remove-file]');
    if (!button) return;
    const index = Number(button.dataset.removeFile);
    const [chip] = state.pendingFiles.splice(index, 1);
    // 上传中 → 中止 XHR；新上传附件 → 删除未引用的缓存文件。
    // 从历史消息带入的附件仅从编辑列表移除，取消编辑后原消息仍需使用原文件。
    if (chip?.cancel) chip.cancel();
    if (chip?.path && !chip.uploading && !chip.existingAttachment && !isFolderChip(chip)) {
      api('/api/uploads/delete', { method: 'POST', body: { path: chip.path } }).catch(() => { /* 有引用/删除失败时保留文件，由清理机制回收 */ });
    }
    renderPendingFiles();
  });

  $('#messages').addEventListener('click', async (event) => {
    const codeCopyButton = event.target.closest('[data-copy-code]');
    if (codeCopyButton) {
      const code = codeCopyButton.closest('.code-block')?.querySelector('code');
      if (!code) return;
      try {
        await copyText(code.textContent);
        codeCopyButton.textContent = '已复制';
        clearTimeout(codeCopyButton.copyResetTimer);
        codeCopyButton.copyResetTimer = setTimeout(() => {
          if (codeCopyButton.isConnected) codeCopyButton.textContent = '复制';
        }, 1500);
        toast('已复制代码');
      } catch (error) {
        toast(`复制失败：${error.message}`);
      }
      return;
    }
    const handoffCopy = event.target.closest('[data-copy-handoff]');
    if (handoffCopy) {
      try {
        await copyText(handoffCopy.dataset.copyHandoff || '');
        toast('已复制正文');
      } catch (error) {
        toast(`复制失败：${error.message}`);
      }
      return;
    }
    const handoffPaths = event.target.closest('[data-copy-handoff-paths]');
    if (handoffPaths) {
      try {
        await copyText(handoffPaths.dataset.copyHandoffPaths || '');
        toast('已复制路径');
      } catch (error) {
        toast(`复制失败：${error.message}`);
      }
      return;
    }
    const copyButton = event.target.closest('[data-copy-message]');
    if (copyButton) {
      const row = copyButton.closest('.message-row');
      const userText = row?.__copyText;
      const text = userText ?? row?.querySelector('.answer-content')?.textContent ?? '';
      try {
        await copyText(text.trim());
        toast(userText != null ? '已复制消息' : '已复制回复');
      } catch (error) {
        toast(`复制失败：${error.message}`);
      }
      return;
    }
    const batchButton = event.target.closest('[data-send-to-comfyui]');
    if (batchButton) {
      sendMessageToComfyui(batchButton.closest('.message-row')?.__batchPromptText);
      return;
    }
    const regenerateButton = event.target.closest('[data-regenerate-message]');
    if (regenerateButton) {
      regenerateMessage(regenerateButton.dataset.regenerateMessage);
      return;
    }
    // 后台等待：停止只撤销自动回复（不取消任务本身）；继续只重新核对结果。
    const waitStopButton = event.target.closest('[data-job-wait-stop]');
    if (waitStopButton) {
      await jobWaitAction(waitStopButton.dataset.jobWaitStop, 'cancel');
      return;
    }
    const waitContinueButton = event.target.closest('[data-job-wait-continue]');
    if (waitContinueButton) {
      await jobWaitAction(waitContinueButton.dataset.jobWaitContinue, 'continue');
      return;
    }
    const choiceRelistButton = event.target.closest('[data-choice-relist]');
    if (choiceRelistButton) {
      const row = choiceRelistButton.closest('.message-row');
      const conversationId = String(row?.dataset.conversationId || '');
      if (!row || !$('#messages').contains(row)
          || !conversationId || conversationId !== String(state.conversationId || '')
          || conversationId !== String(state.messagesConversationId || '')) {
        toast('这条回复不属于当前会话，无法写入重列请求');
        return;
      }
      if (state.chatRunId || state.abortController || state.editingMessageId) {
        toast('请先结束当前回复或退出编辑，再写入重列请求');
        return;
      }
      const input = $('#messageInput');
      if (!input) return;
      const request = '上一条回复中的交互选项格式有误，请根据原问题重新列出选项，使用有效的 naiba-choices JSON 格式。';
      input.value = [input.value.trimEnd(), request].filter(Boolean).join('\n\n');
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.focus();
      return;
    }
    const choicePreviewToggle = event.target.closest('[data-choice-preview-toggle]');
    if (choicePreviewToggle) {
      // 正文里的「选择题」静态块默认折叠成一行，点开才展开选项（真正的答题入口是面板）
      const preview = choicePreviewToggle.closest('.choice-preview');
      if (preview) {
        const collapsed = preview.classList.toggle('is-collapsed');
        choicePreviewToggle.setAttribute('aria-expanded', String(!collapsed));
        const caret = choicePreviewToggle.querySelector('.choice-preview-caret');
        if (caret) caret.textContent = collapsed ? '▸' : '▾';
      }
      return;
    }
    // 文件 chip 的动作条（§九.135 第 5 项）。必须排在 `[data-open-file]` 之前：chip 本体
    // 仍是「打开文件面板」，动作条是纯增量的兄弟节点——两者属性名不同（file-open ↔ open-file），
    // 这里先返回只是为了让「点了动作条不动面板」这条语义一眼可读。
    const fileMoreButton = event.target.closest('[data-file-more]');
    if (fileMoreButton) {
      event.preventDefault();
      event.stopPropagation();
      if (fileMoreButton.getAttribute('aria-expanded') === 'true') hideFileActionMenu();
      else showFileActionMenu(fileMoreButton);
      return;
    }
    const fileActionButton = event.target.closest('[data-file-open], [data-file-reveal], [data-file-save-as]');
    if (fileActionButton) {
      event.preventDefault();
      event.stopPropagation();
      void runFileAction(fileActionButton);
      return;
    }
    const openFileButton = event.target.closest('[data-open-file]');
    if (openFileButton) {
      openFilePanel(openFileButton.dataset.openFile);
      return;
    }
    const branchButton = event.target.closest('[data-branch-message]');
    if (branchButton) {
      branchMessage(branchButton.closest('.message-row'));
      return;
    }
    const deleteButton = event.target.closest('[data-delete-message]');
    if (deleteButton) {
      void deleteMessageFlow(deleteButton.closest('.message-row'));
      return;
    }
    const sessionStartButton = event.target.closest('[data-session-start-after]');
    if (sessionStartButton) {
      startNewSession(sessionStartButton.dataset.sessionStartAfter);
      return;
    }
    const cancelSessionButton = event.target.closest('[data-cancel-session-start]');
    if (cancelSessionButton) {
      cancelSessionStart(cancelSessionButton.closest('.message-row')?.dataset.messageId);
      return;
    }
    const cancelCompactionButton = event.target.closest('[data-cancel-compaction]');
    if (cancelCompactionButton) {
      cancelCompaction(cancelCompactionButton.closest('.message-row')?.dataset.messageId);
      return;
    }
    const seedButton = event.target.closest('[data-fill-reset-seed]');
    if (seedButton) {
      const divider = seedButton.closest('.message-row.session-divider');
      let info = {};
      try {
        info = JSON.parse(divider?.dataset.resetSeedInfo || '{}');
      } catch (_error) {
        info = {};
      }
      if (fillContextResetSeed(info)) toast('种子消息已填入输入框，可编辑后发送');
      else toast('种子模板为空：请在「设置 → 运行设置」里填写或恢复默认');
      return;
    }
    const editButton = event.target.closest('[data-edit-message]');
    if (editButton) {
      startEditMessage(editButton.closest('.message-row'));
      return;
    }
  });
  $$('.starter-grid button').forEach((button) => button.addEventListener('click', () => {
    if (button.dataset.installSkill) startSkillInstall();
    else if (button.dataset.editSkill) startSkillEdit();
    else if (button.id === 'starterAddBtn') openStarterPromptDialog();
    else if (button.dataset.prompt != null) sendMessage(button.dataset.prompt);
  }));
  $('#saveStarterPrompt').addEventListener('click', saveStarterPrompt);
  $('#starterRestoreBtn')?.addEventListener('click', restoreStarterPresets);
  $('#copyAddress').addEventListener('click', async () => {
    if (!state.bootstrap?.lan_enabled || !state.bootstrap?.lan_url) return;
    try {
      await copyText(state.bootstrap.lan_url);
      toast('手机访问地址已复制');
    } catch (error) {
      toast(`复制失败：${error.message}`);
    }
  });
  $('#enableLanAccess').addEventListener('click', enableLanAccess);
  $('#openSidebar').addEventListener('click', openSidebar);
  $('#closeSidebar').addEventListener('click', closeSidebar);
  $('#sidebarBackdrop').addEventListener('click', closeSidebar);
  $('#sidebarWorkspaceTree').addEventListener('click', onSidebarTreeClick);
  // 侧栏虚拟化：滚动时按窗口重绘可视行
  $('#sidebarWorkspaceTree').addEventListener('scroll', () => {
    closeConversationMenu();
    closeSidebarViewMenu();
    // 分支链面板是 fixed 挂在 body 上的浮层，锚点（会话行）滚走了它必须跟着收，
    // 否则会悬在半空指着一个已经不在那里的会话。
    closeBranchChainPanel();
    if (sidebarScrollRaf) return;
    setSidebarScrollRaf(requestAnimationFrame(() => {
      setSidebarScrollRaf(0);
      const tree = $('#sidebarWorkspaceTree');
      if (tree && sidebarRowCache.length) renderSidebarWindow(tree.scrollTop);
    }));
  }, { passive: true });
  // 滚轮步进接管：虚拟列表每次滚动都重写 innerHTML（配合 CSS overflow-anchor:none），
  // 原生"每格 100px"在这类容器上手感发滞；鼠标滚轮格按 1.5 倍（≈150px）接管，
  // 触控板的小步进仍交给浏览器原生，避免过度加速。
  $('#sidebarWorkspaceTree').addEventListener('wheel', (event) => {
    const tree = event.currentTarget;
    if (!tree || event.ctrlKey) return;
    const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? tree.clientHeight : 1;
    const delta = event.deltaY * unit;
    if (Math.abs(delta) < 40) return;
    const maxScroll = tree.scrollHeight - tree.clientHeight;
    if (maxScroll <= 0) return;
    const next = Math.max(0, Math.min(tree.scrollTop + delta * 1.5, maxScroll));
    if (next === tree.scrollTop) return;
    event.preventDefault();
    tree.scrollTop = next;
  }, { passive: false });
  // 右侧文件面板：标签页 / 正文操作 / 关闭 / Esc / 窗口宽度
  $('#fileTabs').addEventListener('click', (event) => {
    const closeBtn = event.target.closest('[data-file-tab-close]');
    if (closeBtn) { removeFileTab(closeBtn.dataset.fileTabClose); return; }
    const tabEl = event.target.closest('[data-file-tab]');
    if (tabEl) activateFileTab(tabEl.dataset.fileTab);
  });
  $('#filePanelBody').addEventListener('click', async (event) => {
    if (event.target.closest('[data-file-edit]')) { startFileEdit(filePanelState.activeKey); return; }
    if (event.target.closest('[data-file-edit-cancel]')) { cancelFileEdit(filePanelState.activeKey); return; }
    if (event.target.closest('[data-file-save]')) { saveFileTab(filePanelState.activeKey); return; }
    if (event.target.closest('[data-file-encoding-reopen]')) {
      // 编码选择器「重新打开」（A.1）：带上所选编码强制重读当前标签。
      const tab = activeFileTab();
      const select = $('#fileEncodingSelect');
      if (!tab || !select) return;
      tab.encoding = select.value;
      await loadFileTab(tab, true);
      return;
    }
    if (event.target.closest('[data-file-download]')) {
      // 下载走 /file/raw（后端据 `download=1` 发 attachment），而不是自己拼字节流：
      // 与内联预览共用同一条 URL 生成器，文件改名/换会话时不会两处漂移。
      // 桌面/手机的分流在 saveLocalFile 单点决定（§九.135 补）：WebView2 里 `<a download>`
      // 不会弹保存框——用户实测「电脑上点下载没用」——所以桌面自动改走原生「另存为」。
      const tab = activeFileTab();
      const info = tab?.info || {};
      const target = info.path || tab?.raw || '';
      if (!target) { toast('这个文件没有可下载的路径'); return; }
      saveLocalFile(convFileRawUrl(target, fileVersionToken(info)), info.name || tab?.name || '');
      return;
    }
    const codeButton = event.target.closest('[data-copy-code]');
    if (codeButton) {
      const code = codeButton.closest('.code-block')?.querySelector('code');
      if (!code) return;
      try {
        await copyText(code.textContent);
        codeButton.textContent = '已复制';
        clearTimeout(codeButton.copyResetTimer);
        codeButton.copyResetTimer = setTimeout(() => {
          if (codeButton.isConnected) codeButton.textContent = '复制';
        }, 1500);
        toast('已复制代码');
      } catch (error) {
        toast(`复制失败：${error.message}`);
      }
      return;
    }
    const previewImage = event.target.closest('.file-image-wrap img[data-large-url]');
    if (previewImage) openImageLightbox(previewImage.dataset.largeUrl, previewImage);
  });
}

function bindSidebarEvents() {
  const closeFilePanelButton = $('#closeFilePanel');
  if (closeFilePanelButton) closeFilePanelButton.addEventListener('click', () => closeFilePanel());
  const collapseSidebarButton = $('#collapseSidebar');
  if (collapseSidebarButton) collapseSidebarButton.addEventListener('click', () => setLeftSidebarCollapsed(true));
  const expandSidebarButton = $('#expandSidebar');
  if (expandSidebarButton) expandSidebarButton.addEventListener('click', () => setLeftSidebarCollapsed(false));
  const openFileTabsButton = $('#openFileTabs');
  if (openFileTabsButton) openFileTabsButton.addEventListener('click', reopenFilePanel);
  window.addEventListener('resize', () => {
    // 文件面板在两种形态下都可用（桌面右栏 / 手机全屏抽屉），跨越 760px 时只需重算列宽，
    // 不再像以前那样把面板关掉——那正是手机端"没有打开文件能力"的来源。
    if (filePanelState.open) applyFilePanelOpenClass();
    if (!sidebarDesktop()) $('#appShell')?.classList.remove('sidebar-collapsed');
    updateFileTabsButton();
  });
  document.addEventListener('keydown', (event) => {
    // 大图灯箱打开时优先消费 ←/→/Esc（避免同时触发文件面板的 Esc 收尾）。
    if (handleImageLightboxKey(event)) return;
    if (event.key !== 'Escape' || !filePanelState.open || !filePanelUsable()) return;
    if (document.querySelector('dialog[open]')) return;
    const tab = activeFileTab();
    if (tab && tab.editing) { event.preventDefault(); cancelFileEdit(tab.key); return; }
    closeFilePanel();
  });
  // 侧栏宽度可调：拖动 resizer，限制在 [170, 窗口30%]，并持久化
  const sidebarResizer = $('#sidebarResizer');
  if (sidebarResizer) {
    const clampSidebarW = (w) => Math.max(170, Math.min(Math.max(170, window.innerWidth * 0.3), w));
    sidebarResizer.addEventListener('mousedown', (event) => {
      event.preventDefault();
      sidebarResizer.classList.add('dragging');
      const shellLeft = (document.querySelector('.app-shell')?.getBoundingClientRect().left || 0);
      const onMove = (e) => {
        document.documentElement.style.setProperty('--sidebar-w', clampSidebarW(e.clientX - shellLeft) + 'px');
      };
      const onUp = () => {
        sidebarResizer.classList.remove('dragging');
        document.removeEventListener('mousemove', onMove);
        document.removeEventListener('mouseup', onUp);
        const w = document.documentElement.style.getPropertyValue('--sidebar-w');
        localStorage.setItem('naibaChatSidebarW', w);
        renderSidebar();
      };
      document.addEventListener('mousemove', onMove);
      document.addEventListener('mouseup', onUp);
    });
  }
  const filePanelResizer = $('#filePanelResizer');
  if (filePanelResizer) filePanelResizer.addEventListener('mousedown', (event) => {
    if (!filePanelState.open) return; event.preventDefault(); filePanelResizer.classList.add('dragging');
    const move = (e) => { const w = Math.max(280, Math.min(Math.floor(window.innerWidth * 0.5), window.innerWidth - e.clientX)); $('#appShell')?.style.setProperty('--file-panel-w', `${w}px`); };
    const up = () => { filePanelResizer.classList.remove('dragging'); document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up); const w = parseFloat(getComputedStyle($('#appShell')).getPropertyValue('--file-panel-w')); if (Number.isFinite(w)) localStorage.setItem('naibaChatFilePanelW', String(Math.round(w))); };
    document.addEventListener('mousemove', move); document.addEventListener('mouseup', up);
  });
  // 窗口大小变化时，把侧栏宽度压回窗口 30% 上限，并重绘虚拟列表
  const recalcSidebarW = () => {
    const cur = parseFloat(document.documentElement.style.getPropertyValue('--sidebar-w') || 0) || 272;
    const maxW = Math.max(170, window.innerWidth * 0.3);
    if (cur > maxW) {
      document.documentElement.style.setProperty('--sidebar-w', maxW + 'px');
      localStorage.setItem('naibaChatSidebarW', maxW + 'px');
    }
    renderSidebar();
    if (filePanelState.open) applyFilePanelOpenClass();
  };
  window.addEventListener('resize', recalcSidebarW);
  $('#addWorkspace').addEventListener('click', createWorkspace);
  // 批量管理：标题行入口在「分组与排序」和「新建工作区」之间，再点一次等于「完成」。
  $('#workspaceBatchToggle').addEventListener('click', toggleSidebarBatchMode);
  $('#workspaceBatchAll').addEventListener('click', toggleSidebarBatchSelectAll);
  $('#workspaceBatchDone').addEventListener('click', () => {
    if (!sidebarBatchRunning()) exitSidebarBatchMode();
  });
  $('#workspaceBatchArchive').addEventListener('click', () => { void runSidebarBatchArchive(); });
  $('#workspaceBatchDelete').addEventListener('click', () => { void runSidebarBatchDelete(); });
  // Esc 退出批量模式。四个不退出条件：按键已被别处处理（搜索框里 Esc 是清关键词）、
  // 正在执行、有弹窗开着、有侧栏浮层菜单开着。
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || event.defaultPrevented || !sidebarBatchActive()) return;
    if (sidebarBatchRunning()) return;
    if (document.querySelector('dialog[open]')) return;
    for (const menuId of ['conversationItemMenu', 'sidebarViewMenu', 'branchChainPanel']) {
      const menu = $(`#${menuId}`);
      if (menu && !menu.hidden) return;
    }
    exitSidebarBatchMode();
  });
  // 「分组与排序」面板（替代旧的时间/名称硬切换按钮）：锚在按钮下方弹出。
  $('#workspaceSort').addEventListener('click', (event) => {
    event.stopPropagation();
    openSidebarViewMenu(event.currentTarget);
  });
  // 面板项点击：乐观改偏好 → 落库 → 重绘侧栏。
  $('#sidebarViewMenu')?.addEventListener('click', (event) => {
    const button = event.target.closest('[data-view-pref]');
    if (!button) return;
    void applySidebarViewPref(button.dataset.viewPref, button.dataset.viewValue);
  });
  // 点面板与按钮之外收起（按钮自己负责开/关切换，上面已 stopPropagation）。
  document.addEventListener('click', (event) => {
    const menu = $('#sidebarViewMenu');
    if (!menu || menu.hidden) return;
    if (menu.contains(event.target)) return;
    if (event.target.closest?.('#workspaceSort')) return;
    closeSidebarViewMenu();
  });
  // 单列表 + 手动排序：拖拽落序（委托绑定，虚拟化重写不洗掉）。
  bindSidebarDragDrop();
  const searchRow = $('#workspaceSearchRow');
  $('#workspaceSearch').addEventListener('click', () => {
    const input = $('#workspaceSearchInput');
    if (!searchRow || !input) return;
    searchRow.hidden = !searchRow.hidden;
    if (!searchRow.hidden) {
      syncSearchModeUi();
      input.focus();
    } else {
      // 关闭搜索：两种模式都要复位，否则树区域会停在「全文结果」上。
      input.value = '';
      state.workspaceSearch = '';
      state.searchResults = null;
      state.searchQuery = '';
      setWorkspaceSearchMode('title');
      renderSidebar();
    }
  });
  // 「标题｜全文」切换：默认标题（本地过滤，行为与升级前一致）；全文模式且有词时顺带检索一次。
  $('#workspaceSearchModeTitle')?.addEventListener('click', () => setWorkspaceSearchMode('title'));
  $('#workspaceSearchModeFull')?.addEventListener('click', () => setWorkspaceSearchMode('full'));
  // 输入：标题模式即时本地过滤；全文模式防抖 300ms 再打接口（逐字符打库没有必要）。
  let searchDebounceTimer = 0;
  $('#workspaceSearchInput').addEventListener('input', (event) => {
    state.workspaceSearch = event.target.value;
    if (state.workspaceSearchMode !== 'full') {
      renderSidebar();
      return;
    }
    window.clearTimeout(searchDebounceTimer);
    searchDebounceTimer = window.setTimeout(() => { void runFullTextSearch(); }, SEARCH_DEBOUNCE_MS);
  });
  // Esc：清空关键词退回会话树——结果列表是**替换**会话树渲染的，必须有键盘出口。
  $('#workspaceSearchInput').addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    event.target.value = '';
    state.workspaceSearch = '';
    state.searchResults = null;
    state.searchQuery = '';
    window.clearTimeout(searchDebounceTimer);
    renderSidebar();
  });
  $('#composerWorkspaceSelect').addEventListener('change', onComposerWorkspaceChange);
}

function bindSettingsEvents() {
  $('#saveWorkspace').addEventListener('click', saveWorkspaceSettings);
  $('#browseWorkspace')?.addEventListener('click', () => pickWorkspace('workspaceDialogInput'));
  $('#browseWorkspaceSettings')?.addEventListener('click', () => pickWorkspace('workspaceDir'));
  $('#workspaceRefresh')?.addEventListener('click', () => loadWorkspaceTree(state.workspaceBrowsePath || ''));
  $('#workspaceUp')?.addEventListener('click', () => {
    const current = String(state.workspaceBrowsePath || '');
    const parent = current.replace(/[\\/][^\\/]+[\\/]?$/, '');
    if (parent && parent !== current) loadWorkspaceTree(parent);
  });
  $$('.settings-nav button').forEach((button) => button.addEventListener('click', () => switchSettingsTab(button.dataset.settingsTab)));
  // 设置搜索：**同时搜左侧栏目名、栏目关键词、以及该页设置项的正文**。
  // 只搜按钮文字的话，「上下文」「圆环」这种只出现在设置项说明里的词永远搜不到，
  // 用户看到「没有匹配的设置」会以为功能不存在。
  $('#settingsSearch')?.addEventListener('input', (event) => {
    const query = String(event.target.value || '').trim().toLowerCase().replace(/\s+/g, ' ');
    clearTimeout(settingsSearchTimer);
    // 轻量防抖：搜索要读整页 textContent，逐字符读会把长页面（Skills / 用量）拖卡。
    settingsSearchTimer = setTimeout(() => applySettingsSearch(query), SETTINGS_SEARCH_DEBOUNCE_MS);
  });
  // API 供应商卡片：点卡编辑，复制只打开新草稿，× 删除；末尾卡片新建。
  $('#providerCards').addEventListener('click', (event) => {
    const copy = event.target.closest('[data-provider-copy]');
    if (copy) { copyProvider(copy.dataset.providerCopy); return; }
    const remove = event.target.closest('[data-provider-delete]');
    if (remove) {
      deleteProvider(remove.dataset.providerDelete).catch((error) => toast(`删除失败：${error.message}`));
      return;
    }
    if (event.target.closest('[data-provider-add]')) { addProvider(); return; }
    const card = event.target.closest('[data-provider-card]');
    if (card) openProviderCard(card.dataset.providerCard);
  });
  $('#providerCards').addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    if (event.target.closest('button')) return; // 子按钮由原生键盘 click 执行各自动作。
    const card = event.target.closest('[data-provider-card]');
    if (!card) return;
    event.preventDefault();
    openProviderCard(card.dataset.providerCard);
  });
  // Esc / 右上角关闭 / 取消：统一由 close 事件复位编辑态并重绘卡片。
  $('#providerDialog').addEventListener('close', () => cancelProviderEdit());
  $$('[data-provider-kind]').forEach((button) => button.addEventListener('click', () => {
    if (state.providerEditing || state.providerKindTab === button.dataset.providerKind) return;
    state.providerKindTab = button.dataset.providerKind;
    renderProviders();
  }));
  $('#providerForm').addEventListener('submit', saveProvider);
  $('#cancelProvider').addEventListener('click', cancelProviderEdit);
  $('#testProvider').addEventListener('click', testProvider);
  $('#loadProviderModels').addEventListener('click', () => loadProviderModels());
  $('#unloadProviderModel').addEventListener('click', unloadConfiguredProviderModel);
  $('#providerFormat').addEventListener('change', () => {
    syncProviderKindOptions();
    updateProviderFormatGuide();
    updateProviderContextField();
  });
  bindModelPickerDialog();
  bindModelOverrideDialog();
  $('#providerModelTrigger')?.addEventListener('click', openProviderModelPicker);
  $('#providerAddModelOverride')?.addEventListener('click', () => openProviderModelOverrideEditor());
  $('#providerModel').addEventListener('change', () => {
    toggleCustomModel();
    applyProviderModelCapabilities();
  });
  $('#applyProviderContextCapability').addEventListener('click', () => applyProviderCapability('context_window'));
  $('#applyProviderMaxOutputCapability').addEventListener('click', () => applyProviderCapability('max_output_tokens'));
  $('#providerSupportsImages').addEventListener('change', updateProviderVisionHint);
  hideLocalPickers();
  $('#toggleProviderKey').addEventListener('click', toggleProviderKey);
  $('#providerApiKey').addEventListener('input', (event) => {
    if (event.target.value) $('#providerKeyStatus').textContent = '待保存';
  });
  // 供应商模板网格：点一张卡即回填名称/地址/请求格式/推荐模型 + 切引导文案（事件委托，
  // 卡片是渲染出来的，逐张绑会在重渲染后丢）。
  $('#providerPresetGrid').addEventListener('click', (event) => {
    const card = event.target.closest('[data-provider-preset]');
    if (card) applyProviderPreset(card.dataset.providerPreset);
  });
  // 「打开注册页」：地址由服务端按预设白名单取，前端只递 preset_id（见 09-settings.js）。
  $('#providerPresetKeyUrl').addEventListener('click', (event) => {
    openProviderPresetKeyUrl(event.currentTarget.dataset.presetId).catch((error) => toast(`打开注册页失败：${error.message}`));
  });
  // 首启引导：填连接信息后检测模型，选好模型再测试/保存。
  $('#onboardingPresetGrid').addEventListener('click', (event) => {
    const card = event.target.closest('[data-provider-preset]');
    if (card) selectOnboardingPreset(card.dataset.providerPreset);
  });
  $('#onboardingKeyUrl').addEventListener('click', (event) => {
    openProviderPresetKeyUrl(event.currentTarget.dataset.presetId).catch((error) => toast(`打开注册页失败：${error.message}`));
  });
  $('#onboardingBack').addEventListener('click', resetOnboarding);
  $('#onboardingBaseUrl').addEventListener('input', scheduleOnboardingModelCheck);
  $('#onboardingApiKey').addEventListener('input', scheduleOnboardingModelCheck);
  $('#onboardingLoadModels').addEventListener('click', () => { loadOnboardingModels(); });
  $('#onboardingModelTrigger')?.addEventListener('click', openOnboardingModelPicker);
  $('#onboardingModel').addEventListener('change', changeOnboardingModel);
  $('#onboardingModelCustom').addEventListener('input', changeOnboardingModel);
  $('#onboardingSkip').addEventListener('click', () => $('#onboardingDialog').close());
  $('#onboardingTest').addEventListener('click', () => { testOnboardingConnection(); });
  $('#onboardingSave').addEventListener('click', () => { saveOnboardingProvider(); });
  $('#onboardingDialog').addEventListener('close', dismissOnboarding);
  // Agent 卡片：整张卡可点即打开设置弹层；右上角 × 删除；末尾「新增 Agent」卡片新建。
  $('#agentCards').addEventListener('click', (event) => {
    const remove = event.target.closest('[data-agent-delete]');
    if (remove) {
      deleteAgent(remove.dataset.agentDelete).catch((error) => toast(`删除失败：${error.message}`));
      return;
    }
    if (event.target.closest('[data-agent-add]')) { showAgentForm(null); return; }
    const card = event.target.closest('[data-agent-card]');
    if (card) openAgentCard(card.dataset.agentCard);
  });
  $('#agentCards').addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const card = event.target.closest('[data-agent-card]');
    if (!card) return;
    event.preventDefault();
    openAgentCard(card.dataset.agentCard);
  });
  // Esc / 右上角关闭 / 取消：统一由 close 事件复位（与供应商弹层同一套路）。
  $('#agentDialog').addEventListener('close', () => hideAgentForm());
  // 分区切换：顶端按钮（基本 / 系统提示词 / 固定 Skill / 工具集）
  $$('.agent-tabs button[data-agent-tab]').forEach((button) => {
    button.addEventListener('click', () => switchAgentTab(button.dataset.agentTab));
  });
  $('#agentSkillList').addEventListener('change', (event) => {
    if (event.target.type !== 'checkbox') return;
    state.agentFormSkillIds = event.target.checked
      ? [...new Set([...state.agentFormSkillIds, event.target.value])]
      : state.agentFormSkillIds.filter((id) => id !== event.target.value);
    updateAgentSkillTabCount();
  });
  $('#cancelAgent').addEventListener('click', hideAgentForm);
  $('#saveAgentForm').addEventListener('click', saveAgentForm);
  $('#restoreAgentPrompt').addEventListener('click', restoreAgentPrompt);
  $('#restoreAgentSkills').addEventListener('click', restoreAgentSkills);
  $('#restoreAgentTools').addEventListener('click', restoreAgentTools);
  // 复制为新 Agent：带当前配置进新建表单，保存时才分配新 ID。
  $('#duplicateAgent')?.addEventListener('click', duplicateAgent);
  $('#toggleAllToolGroups')?.addEventListener('click', toggleAllToolGroups);
  // 工具集搜索框：输入即重画列表（分组视图 ↔ 平铺搜索结果），不重拉目录、不动已选范围。
  $('#agentToolFilter')?.addEventListener('input', (event) => {
    state.agentToolFilter = event.target.value;
    renderToolScopeList();
  });
  // 编辑态「只看已选」：一键把当前勾选的工具按分类摊开（核对这套 Agent 到底开了什么）。
  $('#agentToolOnlySelected')?.addEventListener('click', toggleToolOnlySelected);
  // 只读清单默认收起，点「展开清单」临时展开（下面是可编辑的分组清单，同一份信息不摆两遍）。
  $('#toggleAgentToolPeek')?.addEventListener('click', toggleAgentToolPeek);
  // 模板下拉：选一套立即套用并复位到占位；旁边的「添加 / 删除工具集」按钮走同一个委托。
  $('#agentToolPresetCards')?.addEventListener('change', handleAgentToolPresetSelectChange);
  $('#agentToolPresetView')?.addEventListener('click', handleAgentToolPresetCardsClick);
  // 保存工具集 = 把当前勾选另存成可复用模板；改这个 Agent 本身要点右上「保存 Agent」。
  $('#agentToolEditorSave')?.addEventListener('click', saveAgentToolSet);
  $('#agentToolSetName')?.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      saveAgentToolSet();
    }
  });
  $('#saveRuntime').addEventListener('click', saveRuntimeSettings);
  // 运行设置面板统一走面板级委托：字段高亮 / 阈值刻度 / 未保存计数共用 syncRuntimeUi，
  // 分组锚点、单字段「恢复默认」与「全部恢复默认」按 data-* 分派。
  const runtimePanel = document.querySelector('[data-settings-panel="runtime"]');
  runtimePanel?.addEventListener('input', (event) => {
    const range = event.target.closest('.rt-range');
    if (range) {
      const input = document.getElementById(range.dataset.rtRange);
      if (input) input.value = range.value;
    }
    if (event.target.closest('.rt-box, .rt-range, textarea')) syncRuntimeUi();
  });
  runtimePanel?.addEventListener('change', (event) => {
    // 自动整理分段单选 → 写回隐藏 select（保存仍只读 select）。
    if (event.target.name === 'autoCompactionModeUi') {
      const modeSelect = document.querySelector('#autoCompactionMode');
      if (modeSelect) modeSelect.value = event.target.value;
    }
    if (event.target.closest('.rt-opt, .rt-switch, textarea')) syncRuntimeUi();
  });
  runtimePanel?.addEventListener('click', (event) => {
    const jump = event.target.closest('[data-rt-jump]');
    if (jump) {
      document.getElementById(jump.dataset.rtJump)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      return;
    }
    const reset = event.target.closest('[data-rt-reset]');
    if (reset) {
      resetRuntimeField(reset.closest('.rt-num')?.querySelector('input'));
      return;
    }
    if (event.target.closest('#rtResetAll')) resetRuntimeDefaults();
  });
  document.querySelectorAll('input[name="proxyMode"]').forEach((radio) => {
    radio.addEventListener('change', renderProxyRows);
  });
  const refreshCacheOnReturn = () => {
    if ($('#settingsDialog').open && !runtimePanel.hidden) void refreshImageCacheSize();
  };
  $$('[data-open-cache-folder]').forEach((button) => {
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        await api('/api/imaging/open-folder', { method: 'POST', body: { scope: button.dataset.openCacheFolder } });
        window.addEventListener('focus', refreshCacheOnReturn, { once: true });
      } catch (error) {
        toast(error.message);
      } finally {
        button.disabled = false;
      }
    });
  });
  // 缓存清理按 scope 分成两个按钮：各自只清自己的目录，互不牵连。
  $('#cleanUploadsCache')?.addEventListener('click', () => cleanImageCache('uploads'));
  $('#cleanGeneratedCache')?.addEventListener('click', () => cleanImageCache('generated'));
  $('#refreshStorageStats')?.addEventListener('click', loadStorageStats);
  $('#compactDatabase')?.addEventListener('click', compactDatabase);
  // 用量分析视图：工具行委托（范围 chips / 维度 / 分布图 / 指标共用一组 data-*），
  // 粒度是 select 单绑；两个弹窗的打开/应用/重置/保存各自单绑。dialog 的原生
  // close 事件（Esc / 关闭按钮 / 程序 close 都会触发）统一摘可视视口监听。
  $('#usageRangeChips')?.addEventListener('click', (event) => {
    const chip = event.target.closest('[data-usage-range]');
    if (chip) setUsageRange(chip.dataset.usageRange);
  });
  $('#usageDimSeg')?.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-usage-dim]');
    if (btn) setUsageDim(btn.dataset.usageDim);
  });
  $('#usageGranSel')?.addEventListener('change', (event) => setUsageGran(event.target.value));
  $('#usageChartSeg')?.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-usage-chart]');
    if (btn) setUsageChart(btn.dataset.usageChart);
  });
  $('#usageMetricSeg')?.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-usage-metric]');
    if (btn) setUsageMetric(btn.dataset.usageMetric);
  });
  $('#usageFilterChips')?.addEventListener('click', (event) => {
    const chip = event.target.closest('[data-usage-filter-range]');
    if (chip) selectUsageFilterRange(chip.dataset.usageFilterRange);
  });
  $('#usageFilterOpen')?.addEventListener('click', () => {
    // 「筛选」按钮与「自定义」chip 走同一个弹窗：setUsageRange('custom') 的分支。
    setUsageRange('custom');
  });
  $('#usageFilterApply')?.addEventListener('click', applyUsageFilter);
  $('#usageFilterReset')?.addEventListener('click', resetUsageFilter);
  $('#usageFilterDialog')?.addEventListener('close', usageUnbindDialogViewport);
  $('#usagePrefsOpen')?.addEventListener('click', openUsagePrefsDialog);
  $('#usagePrefsSave')?.addEventListener('click', saveUsagePrefs);
  $('#usagePrefsDialog')?.addEventListener('close', usageUnbindDialogViewport);
  // ---- 费用单价弹层：入口在用量统计面板头右上角，弹层内一级分组 → 二级条目 ----
  $('#usagePricingOpen')?.addEventListener('click', openUsagePricingDialog);
  $('#usagePricingDialog')?.addEventListener('close', () => {
    pricingCloseCustomCurrency();
    usageUnbindDialogViewport();
  });
  $('#usagePricingBack')?.addEventListener('click', pricingGoBackToList);
  $('#usagePricingDone')?.addEventListener('click', () => $('#usagePricingDialog')?.close());
  $('#usagePricingAdd')?.addEventListener('click', pricingTogglePool);
  $('#usagePricingCurOk')?.addEventListener('click', () => { void pricingConfirmCustomCurrency(); });
  $('#usagePricingCurCancel')?.addEventListener('click', pricingCloseCustomCurrency);
  $('#usagePricingCurInput')?.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') { event.preventDefault(); void pricingConfirmCustomCurrency(); }
    else if (event.key === 'Escape') { event.preventDefault(); pricingCloseCustomCurrency(); }
  });
  // 行 / chip 都是每次保存后重渲染出来的 ⇒ 一律走弹层上的事件委托，不留逐节点绑定。
  $('#usagePricingDialog')?.addEventListener('click', (event) => {
    const drop = event.target.closest('[data-pricing-drop-currency]');
    if (drop) { event.stopPropagation(); void pricingDropCurrency(drop.dataset.pricingDropCurrency); return; }
    const pick = event.target.closest('[data-pricing-pick]');
    if (pick) { pricingAddFromPool(Number(pick.dataset.pricingPick)); return; }
    const remove = event.target.closest('[data-pricing-remove]');
    if (remove) { void pricingRemoveRow(remove.closest('.pricing-row')); return; }
    const save = event.target.closest('[data-pricing-save]');
    if (save) { void pricingSaveRow(save.closest('.pricing-row')); return; }
    const rowCurrency = event.target.closest('[data-pricing-row-currency]');
    if (rowCurrency) { pricingCycleRowCurrency(rowCurrency.closest('.pricing-row')); return; }
    const chip = event.target.closest('[data-pricing-currency]');
    if (chip) { void pricingApplyGroupCurrency(chip.dataset.pricingCurrency); return; }
    if (event.target.closest('[data-pricing-custom]')) { pricingOpenCustomCurrency(); return; }
    const group = event.target.closest('[data-pricing-group]');
    if (group) pricingOpenGroup(Number(group.dataset.pricingGroup));
  });
  $('#usagePricingDialog')?.addEventListener('input', (event) => {
    if (event.target.closest('[data-pricing-price]')) pricingMarkRowDirty(event.target.closest('.pricing-row'));
  });
  $('#imageUploadOriginal')?.addEventListener('change', renderImageCompressRow);
  // 「插话直达」：即时生效（不走「保存参数」按钮）——它是行为开关，改完下一次插话就该按新口径走。
  $('#interjectDirectSend')?.addEventListener('change', (event) => {
    void saveInterjectDirectSend(event.target.checked);
  });
  $('#imageLightboxClose')?.addEventListener('click', closeImageLightbox);
  $('#imageLightboxPrev')?.addEventListener('click', (event) => { event.stopPropagation(); stepImageLightbox(-1); });
  $('#imageLightboxNext')?.addEventListener('click', (event) => { event.stopPropagation(); stepImageLightbox(1); });
  // 灯箱的点击翻页/缩放/拖动/触屏手势统一在 03-media 内初始化（状态就近管理）。
  initImageLightboxInteractions();
  initTurnRail();
  $('#saveToken').addEventListener('click', saveAccessToken);
  $('#checkUpdate').addEventListener('click', checkUpdate);
  $('#copyUpdateArtifactsDir')?.addEventListener('click', async () => {
    const path = $('#updateArtifactsDir')?.textContent || '';
    if (!path || path === '未知' || path === '-') return;
    try {
      await copyText(path);
      toast('已复制更新文件夹路径');
    } catch (_) {
      // 剪贴板被拒时把路径原样给出来，用户仍能手动选中复制。
      toast(`复制失败，请手动选择路径：${path}`);
    }
  });
  $('#installUpdate').addEventListener('click', installUpdate);
  $('#cancelUpdate').addEventListener('click', cancelUpdate);
  $('#restartNow').addEventListener('click', applyUpdate);
  $('#restartLater').addEventListener('click', dismissUpdateReady);
  $('#readyApply').addEventListener('click', applyUpdate);
  $('#readyDiscard').addEventListener('click', discardUpdate);
  $('#updateFloatCancel').addEventListener('click', (event) => { event.stopPropagation(); cancelUpdate(); });
  $('#updateFloatApply').addEventListener('click', (event) => { event.stopPropagation(); applyUpdate(); });
  $('#updateFloatDiscard').addEventListener('click', (event) => { event.stopPropagation(); discardUpdate(); });
  // 点悬浮卡回到设置：状态留在内存里，切到「软件更新」页即可看到完整信息。
  $('#updateFloat').addEventListener('click', () => {
    const dialog = $('#settingsDialog');
    if (!dialog) return;
    if (!dialog.open) dialog.showModal();
    dialog.querySelector('[data-settings-tab="updates"]')?.click();
  });
  // 设置窗口关闭后，下载进度/待重启入口由悬浮卡接管（位置规则见 styles.css）。
  $('#settingsDialog')?.addEventListener('close', () => syncUpdateFloat());
  // 「更新代理」四态：单选即时保存；地址输入框失焦/回车时保存（手动地址模式）。
  document.querySelectorAll('input[name="updateProxyMode"]').forEach((el) => {
    el.addEventListener('change', () => {
      const row = $('#updateProxyUrlRow');
      if (row) row.hidden = el.value !== 'manual';
      if (el.value !== 'manual' || String($('#updateProxyUrl')?.value || '').trim()) saveUpdateProxy();
      else renderUpdateProxyState();
    });
  });
  $('#updateProxyUrl').addEventListener('change', saveUpdateProxy);
  $('#expandComposer').addEventListener('click', toggleComposerExpanded);
  $('#updateVersionSelect').addEventListener('change', () => renderUpdateStatus(state.bootstrap.update || {}));
  $('#openSkillImport').addEventListener('click', () => {
    setSkillImportStatus('');
    $('#skillImportDialog').showModal();
  });
  $('#skillDeleteRecycle')?.addEventListener('click', () => runInstalledSkillDelete('recycle'));
  $('#skillDeletePermanent')?.addEventListener('click', () => runInstalledSkillDelete('permanent'));
  $('#clearSkillRecycle')?.addEventListener('click', clearSkillRecycle);
  // Skills 管理页：搜索框（name+alias+ref+note+description）、别名/备注保存、编辑重置。
  $('#skillAdminSearch')?.addEventListener('input', (event) => {
    adminSkillState.query = event.target.value;
    renderInstalledSkills(lastInstalledSkills);
  });
  // 分组标签（已安装 / 已隐藏 / 回收目录）
  $('#skillAdminTabs')?.addEventListener('click', (event) => {
    const button = event.target.closest('[data-skill-tab]');
    if (button) switchSkillAdminTab(button.dataset.skillTab);
  });
  // 来源筛选芯片（全部 / 内置 / 自装 / 外部 / 有备注）
  $('#skillAdminFilters')?.addEventListener('click', (event) => {
    const chip = event.target.closest('[data-skill-filter]');
    if (!chip) return;
    adminSkillState.filter = chip.dataset.skillFilter;
    $$('#skillAdminFilters [data-skill-filter]').forEach((c) => c.classList.toggle('active', c === chip));
    renderInstalledSkills(lastInstalledSkills);
  });
  $('#rescanSkills')?.addEventListener('click', () => {
    const btn = $('#rescanSkills');
    if (btn) btn.disabled = true;
    loadInstalledSkills(true).finally(() => { if (btn) btn.disabled = false; });
  });
  // 手机窄屏详情抽屉：关闭按钮 + 遮罩点击 + Esc
  $('#skillDetailClose')?.addEventListener('click', () => adminSetSheet(false));
  $('#skillAdminScrim')?.addEventListener('click', () => adminSetSheet(false));
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && $('#skillDetailCard')?.classList.contains('is-sheet-open')) {
      event.preventDefault();
      adminSetSheet(false);
    }
  });
  $('#skillDetailSaveAlias')?.addEventListener('click', saveSkillAlias);
  $('#skillDetailCancelAlias')?.addEventListener('click', resetSkillAliasEditor);
  $('#skillDetailSaveNote')?.addEventListener('click', saveSkillNote);
  $('#skillImportFolder').addEventListener('click', () => $('#skillImportFolderInput').click());
  $('#skillImportFiles').addEventListener('click', () => $('#skillImportFileInput').click());
  $('#saveSkillMaxSize')?.addEventListener('click', saveSkillMaxSize);
  $('#skillImportFolderInput').addEventListener('change', (event) => { skillImportFolderFiles(event.target.files); event.target.value = ''; });
  $('#skillImportFileInput').addEventListener('change', (event) => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    const lower = file.name.toLowerCase();
    if (lower.endsWith('.zip')) skillImportZipFile(file);
    else if (lower.endsWith('.md')) skillImportMdFile(file);
    else setSkillImportStatus('仅支持 .zip 或 .md 文件', 'error');
  });
  const dropZone = $('#skillDropZone');
  if (dropZone) {
    dropZone.addEventListener('dragover', (event) => { event.preventDefault(); dropZone.classList.add('dragover'); });
    dropZone.addEventListener('dragleave', () => dropZone.classList.remove('dragover'));
    dropZone.addEventListener('drop', (event) => {
      event.preventDefault();
      dropZone.classList.remove('dragover');
      const dt = event.dataTransfer;
      if (!dt) return;
      const folderEntry = [...dt.items].find((it) => it.kind === 'file' && it.webkitGetAsEntry && it.webkitGetAsEntry() && it.webkitGetAsEntry().isDirectory);
      if (folderEntry && folderEntry.webkitGetAsEntry) {
        readDirectoryEntry(folderEntry.webkitGetAsEntry()).then((files) => skillImportFolderFiles(files));
        return;
      }
      const files = [...dt.files];
      const zip = files.find((f) => f.name.toLowerCase().endsWith('.zip'));
      const md = files.find((f) => f.name.toLowerCase().endsWith('.md'));
      if (files.length === 1 && (zip || md)) {
        if (zip) skillImportZipFile(zip); else skillImportMdFile(md);
      } else if (files.length) {
        skillImportFolderFiles(files);
      }
    });
  }
  $('#settingsDialog').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-setting-folder]');
    if (!button) return;
    event.preventDefault();
    event.stopPropagation();
    void openSettingFolder(button);
  });
  $('#dataDir').addEventListener('input', syncPickedDataDir);
  $('#backupData').addEventListener('click', backupData);
  $('#applyDataDir').addEventListener('click', applyAndMigrateDataDir);
  $('#pickDataDir')?.addEventListener('click', pickDataDir);
}


export function setSkillImportStatus(message, kind) {
  const el = $('#skillImportStatus');
  if (!el) return;
  el.textContent = message;
  el.className = 'skill-import-status' + (kind ? ' ' + kind : '');
}

// 「Skill 大小上限」生效值（MB）：统一读服务端 settings.skill_size_limits 下发的口径，
// 前端不做任何推算（与后端 config.skill_size_limits() 同源）。拿不到时返回 null =
// 跳过前端预检，直接交给后端报错（旧版服务端没有该键时不阻断导入）。
function skillLimitMb(kind) {
  const limits = state.bootstrap?.settings?.skill_size_limits;
  if (!limits) return null;
  const value = Number(limits[kind]);
  return Number.isFinite(value) && value > 0 ? value : null;
}

export function hasSkillFrontmatter(text) {
  const m = text.match(/^---\s*\n([\s\S]*?)\n---/);
  if (!m) return false;
  const block = m[1];
  return /^\s*name\s*:/im.test(block) && /^\s*description\s*:/im.test(block);
}

export async function skillImportFolderFiles(fileList) {
  const files = [...fileList];
  if (!files.length) return;
  if (files.length > 2000) { setSkillImportStatus('文件夹内文件数量过多（超过 2000）', 'error'); return; }
  const totalSize = files.reduce((sum, f) => sum + f.size, 0);
  const folderLimit = skillLimitMb('folder_mb');
  if (folderLimit !== null && totalSize > folderLimit * 1024 * 1024) {
    setSkillImportStatus(
      `文件夹总大小超过当前上限（${folderLimit} MB）。可在 设置 → Skills 管理 调大「Skill 大小上限」后重试`,
      'error',
    );
    return;
  }
  setSkillImportStatus(`正在上传 ${files.length} 个文件…`);
  try {
    const payload = [];
    for (const file of files) {
      const data = await readAsDataUrl(file);
      payload.push({ path: file._relPath || file.webkitRelativePath || file.name, data });
    }
    const result = await api('/api/skills/install_folder', { method: 'POST', body: { files: payload } });
    if (result.configured) state.skillDirs = result.configured;
    renderInstalledSkills(result.skills || []);
    renderHiddenSkills(result.hidden_skills || []);
    renderRecycledSkills(result.recycled_skills || []);
    const unhiddenTag = (result.unhidden && result.unhidden.length) ? ` · 已安装并取消隐藏` : '';
    setSkillImportStatus(`已安装 ${result.files} 个文件到 ${result.dir}${unhiddenTag}`, 'ok');
  } catch (error) {
    setSkillImportStatus(`安装失败：${error.message}`, 'error');
  }
}

export async function skillImportZipFile(file) {
  const zipLimit = skillLimitMb('zip_mb');
  if (zipLimit !== null && file.size > zipLimit * 1024 * 1024) {
    setSkillImportStatus(
      `压缩包超过当前上限（${zipLimit} MB）。可在 设置 → Skills 管理 调大「Skill 大小上限」后重试`,
      'error',
    );
    return;
  }
  setSkillImportStatus(`正在上传 ${file.name}…`);
  try {
    const data = await readAsDataUrl(file);
    const result = await api('/api/skills/install', { method: 'POST', body: { name: file.name, data } });
    if (result.configured) state.skillDirs = result.configured;
    renderInstalledSkills(result.skills || []);
    renderHiddenSkills(result.hidden_skills || []);
    renderRecycledSkills(result.recycled_skills || []);
    const unhiddenTag = (result.unhidden && result.unhidden.length) ? ' · 已安装并取消隐藏' : '';
    setSkillImportStatus(`已安装到 ${result.dir}${unhiddenTag}`, 'ok');
  } catch (error) {
    setSkillImportStatus(`安装失败：${error.message}`, 'error');
  }
}

export async function skillImportMdFile(file) {
  setSkillImportStatus(`正在读取 ${file.name}…`);
  try {
    const data = await readAsDataUrl(file);
    const result = await api('/api/skills/install_folder', { method: 'POST', body: { files: [{ path: 'SKILL.md', data }] } });
    if (result.configured) state.skillDirs = result.configured;
    renderInstalledSkills(result.skills || []);
    renderHiddenSkills(result.hidden_skills || []);
    renderRecycledSkills(result.recycled_skills || []);
    const unhiddenTag = (result.unhidden && result.unhidden.length) ? ' · 已安装并取消隐藏' : '';
    setSkillImportStatus(`已作为 Skill 安装到 ${result.dir}${unhiddenTag}`, 'ok');
  } catch (error) {
    setSkillImportStatus(`安装失败：${error.message}`, 'error');
  }
}

export function readDirectoryEntry(entry) {
  const files = [];
  const walk = (ent, prefix) => new Promise((res) => {
    if (ent.isFile) {
      ent.file((file) => { file._relPath = prefix + file.name; files.push(file); res(); });
    } else if (ent.isDirectory) {
      const reader = ent.createReader();
      const readBatch = () => reader.readEntries((batch) => {
        if (!batch.length) { res(); return; }
        Promise.all(batch.map((b) => walk(b, prefix + ent.name + '/'))).then(readBatch);
      });
      readBatch();
    } else {
      res();
    }
  });
  return walk(entry, '').then(() => files);
}

// ---- Skill 快速引用弹窗：行尾 ⋯ 菜单（查看说明 / 隐藏）----

function hideSkillQuickMenu() {
  $('#skillQuickMoreMenu')?.remove();
}

function toggleSkillQuickMenu(anchor) {
  const existing = $('#skillQuickMoreMenu');
  if (existing) {
    const same = existing.dataset.anchor === anchor.dataset.skillMore;
    existing.remove();
    if (same) return;
  }
  const skillId = anchor.dataset.skillMore;
  const skill = skillList().find((s) => s.id === skillId);
  if (!skill) return;
  const menu = document.createElement('span');
  menu.id = 'skillQuickMoreMenu';
  menu.className = 'skills-quick-more-menu';
  menu.dataset.anchor = skillId;
  const mkItem = (icon, text, onclick, danger = false) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${icon}"></path></svg>${escapeHtml(text)}`;
    if (danger) btn.classList.add('danger');
    btn.addEventListener('click', (event) => {
      event.stopPropagation();
      hideSkillQuickMenu();
      onclick();
    });
    return btn;
  };
  menu.append(
    // 查看说明：切换该行「完整说明展开态」（state.skillQuickExpandedId 驱动重渲染，
    // 说明原位替换一行截断描述，列表不跳位）；展开时点说明块本身即收起（见 #skillList 委托）。
    mkItem('M8 6h13M8 12h13M8 18h13', '查看说明', () => {
      state.skillQuickExpandedId = state.skillQuickExpandedId === skillId ? '' : skillId;
      renderSkills($('#skillSearch')?.value || '');
    }),
    mkItem('M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z', '隐藏', async () => {
      if (!confirm(`隐藏 Skill「${skillDisplayName(skill)}」？可在 设置 → Skills 管理 中恢复。`)) return;
      try {
        const result = await api('/api/skills/delete', { method: 'POST', body: { skill_id: skill.id, mode: 'recycle' } });
        if (result.skills) state.bootstrap.skills = result.skills;
        renderInstalledSkills(result.skills || lastInstalledSkills);
        renderSkills($('#skillSearch')?.value || '');
        renderHiddenSkills(result.hidden_skills || []);
        renderRecycledSkills(result.recycled_skills || []);
        toast(result.hidden ? '已隐藏，可在设置 → Skills 管理 中恢复' : '操作完成');
      } catch (error) {
        toast(`隐藏失败：${error.message}`);
      }
    }),
  );
  anchor.append(menu);
}

export async function loadInstalledSkills(showToast) {
  try {
    const data = await api('/api/skills/scan', { method: 'POST', body: {} });
    if (data.configured) state.skillDirs = data.configured;
    renderInstalledSkills(data.skills || []);
    renderHiddenSkills(data.hidden_skills || []);
    renderRecycledSkills(data.recycled_skills || []);
    if (showToast) toast('已重新扫描 Skill');
  } catch (error) {
    toast(`扫描失败：${error.message}`);
  }
}

// ---- 覆盖层（别名/备注）保存 ----

export async function saveSkillAlias() {
  const skill = adminSelectedSkill();
  if (!skill) return;
  const value = $('#skillDetailName').value;
  try {
    await api(`/api/skills/${encodeURIComponent(skill.id)}/override`, { method: 'PATCH', body: { alias: value } });
    toast(value.trim() ? '别名已保存' : '别名已清除');
    await loadInstalledSkills(false);
  } catch (error) {
    toast(`保存别名失败：${error.message}`);
  }
}

export function resetSkillAliasEditor() {
  const skill = adminSelectedSkill();
  if (!skill) return;
  $('#skillDetailName').value = skillDisplayName(skill);
  $('#skillDetailSaveAlias').hidden = true;
  $('#skillDetailCancelAlias').hidden = true;
}

export async function saveSkillNote() {
  const skill = adminSelectedSkill();
  if (!skill) return;
  const value = $('#skillDetailNote').value;
  try {
    await api(`/api/skills/${encodeURIComponent(skill.id)}/override`, { method: 'PATCH', body: { note: value } });
    toast(value.trim() ? '备注已保存' : '备注已清除');
    await loadInstalledSkills(false);
  } catch (error) {
    toast(`保存备注失败：${error.message}`);
  }
}

// 详情卡「隐藏」入口：与旧行内删除同语义（隐藏 = 列表消失、可恢复）。
async function unhideFlowHide(skill) {
  if (!confirm(`隐藏 Skill「${skillDisplayName(skill)}」？可在「已隐藏 Skill」中恢复。`)) return;
  await runInstalledSkillDeleteById(skill, 'recycle');
}

export let lastInstalledSkills = [];
let lastHiddenSkills = [];
let pendingSkillDelete = null;
// Skills 管理页状态（运行时，不落库）：搜索词 + 来源筛选 + 当前分组 + 选中详情卡的 skill id。
const adminSkillState = { query: '', filter: 'all', tab: 'installed', selectedId: '' };

export function isSkillBuiltin(skill) {
  return skill.source === 'builtin';
}

// 来源展示口径：builtin=内置 / external=外部 / 其余（managed）= 自装。
const SKILL_SOURCE_LABEL = { builtin: '内置', external: '外部', managed: '自装' };
function adminSourceLabel(skill) {
  return SKILL_SOURCE_LABEL[skill?.source] || SKILL_SOURCE_LABEL.managed;
}

// 管理页搜索口径：name + alias + ref + note + description（与快速引用弹窗同一套 skillMatchesQuery）。
function adminSkillMatches(skill) {
  if (!skillMatchesQuery(skill, adminSkillState.query)) return false;
  const filter = adminSkillState.filter;
  if (filter === 'all') return true;
  if (filter === 'note') return Boolean(skill.note);
  return (skill.source || 'managed') === filter;
}

// 详情卡当前对象（含已隐藏列表的查找：内置 Skill 隐藏后仍可查看/取消隐藏）。
function adminSelectedSkill() {
  if (!adminSkillState.selectedId) return null;
  return lastInstalledSkills.find((s) => s.id === adminSkillState.selectedId)
    || (lastHiddenSkills || []).find((s) => s.id === adminSkillState.selectedId)
    || null;
}

// 首字母图标（列表行与详情抬头共用）。
function adminSkillInitial(skill) {
  return (skillDisplayName(skill) || '?').trim().charAt(0).toUpperCase() || '?';
}

function adminEl(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text != null) el.textContent = text;
  return el;
}

// 空态块（图标 + 标题 + 说明 + 可选操作）。
function adminEmptyState(iconPath, title, detail, action) {
  const box = adminEl('div', 'skill-admin-empty-state');
  box.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${iconPath}"></path></svg>`;
  box.append(adminEl('b', '', title));
  if (detail) box.append(adminEl('p', '', detail));
  if (action) {
    const btn = adminEl('button', 'control-button', action.label);
    btn.type = 'button';
    btn.addEventListener('click', action.onClick);
    box.append(btn);
  }
  return box;
}

// 手机窄屏：详情卡做成底部抽屉（点行打开，Esc / 点遮罩 / 点关闭收起）。
function adminIsNarrow() {
  return window.matchMedia?.('(max-width: 860px)').matches === true;
}

function adminSetSheet(open) {
  const card = $('#skillDetailCard');
  const scrim = $('#skillAdminScrim');
  if (card) card.classList.toggle('is-sheet-open', open);
  if (scrim) scrim.hidden = !open;
}

export function renderInstalledSkills(skills) {
  lastInstalledSkills = skills || [];
  if (state.bootstrap) {
    state.bootstrap.skills = lastInstalledSkills;
    state.bootstrap.skillsUnavailable = false;
    if (state.bootstrap.deferred?.includes('skills')) {
      state.bootstrap.deferred = state.bootstrap.deferred.filter(key => key !== 'skills');
      document.dispatchEvent(new Event('naiba:skills-loaded'));
    }
    const available = new Set(lastInstalledSkills.map((skill) => skill.id));
    state.selectedSkills = state.selectedSkills.filter((id) => available.has(id));
    localStorage.setItem('naibaChatSkillIds', JSON.stringify(state.selectedSkills));
    renderSkills($('#skillSearch')?.value || '');
    renderAgentSkillPicker();
  }
  const list = $('#installedSkillList');
  if (!list) return;
  list.innerHTML = '';
  const visible = lastInstalledSkills.filter(adminSkillMatches);
  const filtered = Boolean(adminSkillState.query.trim()) || adminSkillState.filter !== 'all';
  const count = $('#installedSkillCount');
  // 计数徽标：过滤时显示「命中/总数」，否则显示总数。
  if (count) count.textContent = filtered ? `${visible.length}/${lastInstalledSkills.length}` : String(lastInstalledSkills.length);
  if (!visible.length) {
    list.append(adminEmptyState(
      'M12 3.5 20 8v8l-8 4.5L4 16V8z M12 12 20 8 M12 12v8.5 M12 12 4 8',
      lastInstalledSkills.length ? '没有匹配的技能' : '还没有安装任何技能',
      lastInstalledSkills.length ? '换个关键词，或把筛选切回「全部」。' : '点右上角「导入 Skill」，上传含 SKILL.md 的文件夹、.zip 或单个 .md。',
      lastInstalledSkills.length ? { label: '清除搜索与筛选', onClick: adminResetFilters } : null,
    ));
    // 过滤把选中项滤没了：清掉选中，让详情卡回退到空态提示。
    if (adminSkillState.selectedId && !visible.some((s) => s.id === adminSkillState.selectedId)) {
      adminSkillState.selectedId = '';
    }
    renderSkillAdminDetail();
    return;
  }
  // 详情卡常驻（右侧始终有选中项）：没有选中或选中项已不在可见列表时选第一个。
  if (!adminSkillState.selectedId || !visible.some((s) => s.id === adminSkillState.selectedId)) {
    adminSkillState.selectedId = visible[0].id;
  }
  visible.forEach((skill) => {
    const item = adminEl('button', 'skill-item connection-item skill-admin-row');
    item.type = 'button';
    item.dataset.skillAdminId = skill.id;
    if (skill.id === adminSkillState.selectedId) item.classList.add('selected');
    item.append(adminEl('span', 'skill-admin-icon', adminSkillInitial(skill)));

    const main = adminEl('span', 'skill-admin-main');
    const nameRow = adminEl('span', 'skill-admin-name-row');
    const b = adminEl('b', '', skillDisplayName(skill));
    if (skill.alias) b.title = `本名：${skill.name}`;
    nameRow.append(b, adminEl('span', 'skill-admin-ref', `/${skill.ref || skill.name}`));
    main.append(nameRow);
    // 第二行给一句技能说明（单行截断），不再是「脚本 0 个 · 约 N 字符」。
    const desc = adminEl('span', 'skill-admin-desc', skill.description || '未提供描述');
    if (skill.note) desc.title = `备注：${skill.note}`;
    main.append(desc);

    // 右侧：来源 / 别名 / 备注小徽标 + 规模。
    const side = adminEl('span', 'skill-admin-side');
    const badges = adminEl('span', 'skill-admin-badges');
    const sourceTag = adminEl('span', `skill-tag ${skill.source || 'managed'}`, adminSourceLabel(skill));
    badges.append(sourceTag);
    if (skill.alias && skill.alias !== skill.name) badges.append(adminEl('span', 'skill-tag alias', '别名'));
    if (skill.note) badges.append(adminEl('span', 'skill-tag note', '备注'));
    side.append(badges);
    const chars = Number(skill.char_count || 0);
    side.append(adminEl('span', 'skill-admin-meta', `脚本 ${skill.script_count || 0} · ${chars >= 1000 ? `${(chars / 1000).toFixed(1)}k` : chars} 字`));

    item.append(main, side);
    item.addEventListener('click', () => {
      adminSkillState.selectedId = skill.id;
      renderInstalledSkills(lastInstalledSkills);
      if (adminIsNarrow()) adminSetSheet(true);
    });
    list.append(item);
  });
  renderSkillAdminDetail();
}

// 清除搜索与来源筛选（空态里的「清除搜索与筛选」按钮）。
export function adminResetFilters() {
  adminSkillState.query = '';
  adminSkillState.filter = 'all';
  const input = $('#skillAdminSearch');
  if (input) input.value = '';
  $$('#skillAdminFilters [data-skill-filter]').forEach((chip) => {
    chip.classList.toggle('active', chip.dataset.skillFilter === 'all');
  });
  renderInstalledSkills(lastInstalledSkills);
}

// 切换分组标签：已安装 / 已隐藏 / 回收目录。工具栏（搜索+筛选）只在「已安装」出现，
// 「清空回收目录」只在回收目录有内容时出现。
export function switchSkillAdminTab(tab) {
  if (!['installed', 'hidden', 'recycle'].includes(tab)) return;
  adminSkillState.tab = tab;
  adminSetSheet(false);
  $$('#skillAdminTabs [data-skill-tab]').forEach((button) => {
    const on = button.dataset.skillTab === tab;
    button.classList.toggle('active', on);
    button.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  const toolbar = $('#skillAdminToolbar');
  if (toolbar) toolbar.hidden = tab !== 'installed';
  const clear = $('#clearSkillRecycle');
  if (clear) clear.hidden = !(tab === 'recycle' && (lastRecycledSkills || []).length);
  const installed = $('#installedSkillList');
  const hidden = $('#hiddenSkillList');
  const recycle = $('#recycledSkillList');
  if (installed) installed.hidden = tab !== 'installed';
  if (hidden) hidden.hidden = tab !== 'hidden';
  if (recycle) recycle.hidden = tab !== 'recycle';
  // 非「已安装」分组没有详情对象可编辑：收起详情卡，给出该分组的操作提示。
  if (tab !== 'installed') {
    adminSkillState.selectedId = '';
  } else if (!adminSelectedSkill()) {
    adminSkillState.selectedId = lastInstalledSkills[0]?.id || '';
  }
  renderSkillAdminDetail();
  if (tab === 'installed') renderInstalledSkills(lastInstalledSkills);
}

// 多目录提供提示条文案（duplicate_dirs 非空时详情卡说明下方展示）。
function adminDupNotice(skill) {
  const dirs = Array.isArray(skill?.duplicate_dirs) ? skill.duplicate_dirs : [];
  if (dirs.length <= 1) return '';
  return `同一技能在 ${dirs.length} 个目录各有一份，删除时会按 ID 一起处理。`;
}

// ---- 详情卡：抬头（图标 + 标题 + 引用 + 来源）+ 说明 + 信息格 + 别名 + 备注 + 操作行 ----

export function renderSkillAdminDetail() {
  const card = $('#skillDetailCard');
  const empty = $('#skillDetailEmpty');
  if (!card) return;
  const skill = adminSelectedSkill();
  card.hidden = !skill;
  if (empty) {
    empty.hidden = Boolean(skill);
    // 非「已安装」分组：空态提示改成该分组的操作说明。
    const hint = empty.querySelector('.hint');
    if (hint) {
      hint.textContent = adminSkillState.tab === 'hidden'
        ? '已隐藏的技能可以直接「取消隐藏」，恢复后回到「已安装」。'
        : adminSkillState.tab === 'recycle'
          ? '回收目录里的技能可以「恢复」到托管目录并重新启用；清空后将永久删除。'
          : '点击左侧列表中的技能查看详情、设置别名与备注。';
    }
  }
  if (!skill) { adminSetSheet(false); return; }

  // 抬头：图标 + 标题 + 引用 + 来源（+ 本名，仅在设了别名时出现）。
  $('#skillDetailIcon').textContent = adminSkillInitial(skill);
  $('#skillDetailTitle').textContent = skillDisplayName(skill);
  $('#skillDetailRef').textContent = `/${skill.ref || skill.name}`;
  $('#skillDetailSource').textContent = adminSourceLabel(skill);
  const hasAlias = Boolean(skill.alias) && skill.alias !== skill.name;
  $('#skillDetailOrig').hidden = !hasAlias;
  $('#skillDetailOrigDot').hidden = !hasAlias;
  $('#skillDetailOrig').textContent = `本名 ${skill.name}`;

  // 说明 + 多目录提示
  $('#skillDetailDesc').textContent = skill.description || '未提供描述';
  const dup = adminDupNotice(skill);
  const dupBar = $('#skillDetailDup');
  dupBar.hidden = !dup;
  dupBar.textContent = dup;
  dupBar.title = Array.isArray(skill.duplicate_dirs) ? skill.duplicate_dirs.join('\n') : '';

  // 元信息：两列信息格（脚本 / 正文规模 / 来源 / 目录），不再是混排芯片。
  const kv = $('#skillDetailKv');
  kv.innerHTML = '';
  const addKv = (label, value, mono = false, title = '') => {
    const cell = adminEl('div', '');
    cell.append(adminEl('dt', '', label));
    const dd = adminEl('dd', mono ? 'mono' : '', value);
    if (title) dd.title = title;
    cell.append(dd);
    kv.append(cell);
  };
  addKv('脚本', `${skill.script_count || 0} 个`);
  addKv('正文规模', `约 ${(skill.char_count || 0) || 0} 字符`);
  addKv('来源', adminSourceLabel(skill) + (skill.requires_mcp ? ' · 需 MCP' : ''), false,
    skill.requires_mcp ? `声明依赖 MCP 服务：${(skill.mcp_servers || []).join('、') || '未列明'}` : '');
  addKv('目录', skill.root || skill.path || '-', true);

  // 别名：改动后才出现「保存 / 取消」。
  const aliasInput = $('#skillDetailName');
  aliasInput.value = skillDisplayName(skill);
  aliasInput.disabled = false;
  $('#skillDetailSaveAlias').hidden = true;
  $('#skillDetailCancelAlias').hidden = true;
  aliasInput.oninput = () => {
    const changed = aliasInput.value.trim() !== (skill.alias || '');
    $('#skillDetailSaveAlias').hidden = !changed;
    $('#skillDetailCancelAlias').hidden = !changed;
  };

  // 备注
  const noteArea = $('#skillDetailNote');
  noteArea.value = skill.note || '';
  const counter = $('#skillDetailNoteCount');
  counter.textContent = `${noteArea.value.length} / 500`;
  counter.classList.remove('is-error');
  $('#skillDetailSaveNote').hidden = true;
  noteArea.oninput = () => {
    const len = noteArea.value.length;
    counter.textContent = `${len} / 500`;
    counter.classList.toggle('is-error', len > 500);
    $('#skillDetailSaveNote').hidden = noteArea.value === (skill.note || '');
  };

  // 操作行：常规操作靠左，隐藏与删除用分隔线推到右侧。
  const actions = $('#skillDetailActions');
  actions.innerHTML = '';
  const mkBtn = (cls, text, title, onclick, icon = '') => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = cls;
    if (icon) btn.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${icon}"></path></svg>`;
    btn.append(document.createTextNode(text));
    if (title) btn.title = title;
    btn.addEventListener('click', onclick);
    return btn;
  };
  actions.append(
    mkBtn('control-button', '打开目录', '在资源管理器中打开 Skill 目录', () => {
      const root = skill.root || skill.path || '';
      if (!root) return;
      if (isPywebview()) void callDesktopFileAction({ method: 'naibaOpenFolder', args: [root], failure: '无法打开文件夹' });
      else void navigator.clipboard?.writeText(root).then(() => toast('已复制目录路径'));
    }, 'M3 7.5A1.5 1.5 0 0 1 4.5 6h4.2l2 2.2h8.8A1.5 1.5 0 0 1 21 9.7v8.8a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18.5z'),
    // SKILL.md 归到「打开」类操作：桌面原生打开；浏览器走 /api/file 预览。
    mkBtn('control-button', '查看 SKILL.md', '查看 SKILL.md 原文', () => {
      const mdPath = skill.path || '';
      if (!mdPath) return;
      // 桌面壳：原生打开（/api/file 对内置/外部目录的 SKILL.md 会 403，它只服务工作区与 data 目录）。
      if (isPywebview()) void callDesktopFileAction({ method: 'naibaOpenFile', args: [mdPath], failure: '无法打开文件' });
      else window.open(`/api/file?path=${encodeURIComponent(mdPath)}`, '_blank');
    }, 'M6 3.5h8l4 4V20a.5.5 0 0 1-.5.5h-11A.5.5 0 0 1 6 20V4a.5.5 0 0 1 .5-.5z M14 3.5V8h4'),
    mkBtn('control-button', '编辑 SKILL.md', '挂载文件工具，让模型在本会话中修改该 Skill 文件', () => startSkillEdit(skill),
      'M4 20h4L19.5 8.5a2.1 2.1 0 0 0-3-3L5 17z M13.5 6.5l3 3'),
  );
  const dangerZone = adminEl('span', 'skill-detail-danger');
  dangerZone.append(
    mkBtn('control-button', '隐藏', '从列表隐藏（可在「已隐藏」中恢复）', () => unhideFlowHide(skill)),
  );
  // 两级删除：主按钮 + 下拉（split-button）。
  const delWrap = document.createElement('span');
  delWrap.className = 'skill-delete-split';
  const delMain = document.createElement('button');
  delMain.type = 'button';
  delMain.className = 'danger-button';
  delMain.textContent = '删除';
  delMain.addEventListener('click', () => openInstalledSkillDelete(skill, 'recycle'));
  const delMore = document.createElement('button');
  delMore.type = 'button';
  delMore.className = 'danger-button skill-delete-more';
  delMore.title = '更多删除方式';
  delMore.setAttribute('aria-label', '更多删除方式');
  delMore.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"></path></svg>';
  const delMenu = document.createElement('span');
  delMenu.className = 'skill-delete-menu';
  delMenu.hidden = true;
  const mkMenuItem = (text, sub, mode, warning) => {
    const item = document.createElement('button');
    item.type = 'button';
    item.className = 'skill-delete-menu-item';
    item.append(document.createTextNode(text));
    if (sub) item.append(adminEl('small', '', sub));
    item.addEventListener('click', () => { delMenu.hidden = true; openInstalledSkillDelete(skill, mode); });
    if (warning) item.classList.add('danger');
    return item;
  };
  delMenu.append(
    mkMenuItem('移到回收目录', '可恢复', 'recycle'),
    mkMenuItem('彻底删除', '直接删文件，不可恢复', 'permanent', true),
  );
  delMore.addEventListener('click', (event) => {
    event.stopPropagation();
    delMenu.hidden = !delMenu.hidden;
  });
  delWrap.append(delMain, delMore, delMenu);
  dangerZone.append(delWrap);
  actions.append(dangerZone);
}

export function openInstalledSkillDelete(skill) {
  const refs = (state.bootstrap.agents || [])
    .filter((a) => (a.skill_ids || []).map(String).includes(String(skill.id)))
    .map((a) => a.name);
  const dir = skill.path || skill.root || '';
  const dupDirs = Array.isArray(skill.duplicate_dirs) ? skill.duplicate_dirs : [];
  const bundled = skill.source === 'builtin';
  const shared = skill.source !== 'managed' || dupDirs.length > 1;
  const canDeleteFiles = skill.source === 'managed' && !shared;
  const dialog = $('#skillDeleteDialog');
  if (!dialog) return;
  pendingSkillDelete = skill;
  $('#skillDeleteDialogSummary').textContent = `Skill：${skill.name}`;
  const refText = refs.length ? `被以下 Agent 引用：${refs.join('、')}。删除后会移除引用。` : '未被任何 Agent 引用。';
  let details = `位置：${dir}\n${refText}`;
  if (canDeleteFiles) {
    details += '\n可将整个托管目录移入回收目录，或直接永久删除。';
  } else if (bundled) {
    details += '\n这是程序内置 Skill。操作会按 ID 隐藏它；托管目录中的副本会一并处理，程序包原件不可删除。';
  } else {
    details += `\n该 Skill ${dupDirs.length > 1 ? '在多个目录中存在副本' : '来自外部目录'}，为了避免删除用户文件，只能隐藏全部同 ID 副本。`;
  }
  $('#skillDeleteDialogDetails').textContent = details;
  const recycle = $('#skillDeleteRecycle');
  const permanent = $('#skillDeletePermanent');
  recycle.textContent = canDeleteFiles ? '删除（移到回收目录，可恢复）' : '隐藏（可恢复）';
  permanent.hidden = !canDeleteFiles && !bundled;
  if (bundled) permanent.textContent = '彻底删除托管副本';
  else permanent.textContent = '彻底删除（直接删文件，不可恢复）';
  dialog.showModal();
}

export async function runInstalledSkillDelete(mode) {
  const skill = pendingSkillDelete;
  if (!skill) return;
  await runInstalledSkillDeleteById(skill, mode);
  pendingSkillDelete = null;
}

// 按 id 执行两级删除（弹窗按钮与管理页详情卡共用）；成功后详情卡若还开着会自动跟随刷新。
export async function runInstalledSkillDeleteById(skill, mode) {
  const dialog = $('#skillDeleteDialog');
  const recycle = $('#skillDeleteRecycle');
  const permanent = $('#skillDeletePermanent');
  if (mode === 'permanent' && !confirm(`彻底删除 Skill「${skillDisplayName(skill)}」的托管文件？此操作不可恢复。`)) return;
  if (dialog?.open) dialog.close();
  if (recycle) recycle.disabled = true;
  if (permanent) permanent.disabled = true;
  try {
    const result = await api('/api/skills/delete', { method: 'POST', body: { skill_id: skill.id, mode } });
    state.selectedSkills = state.selectedSkills.filter((id) => id !== skill.id);
    localStorage.setItem('naibaChatSkillIds', JSON.stringify(state.selectedSkills));
    if (result.skills) state.bootstrap.skills = result.skills;
    if (result.agents) state.bootstrap.agents = result.agents;
    renderInstalledSkills(result.skills || lastInstalledSkills.filter((s) => s.id !== skill.id));
    renderSkills($('#skillSearch')?.value || '');
    renderHiddenSkills(result.hidden_skills || []);
    renderRecycledSkills(result.recycled_skills || []);
    if (result.hidden) {
      toast(result.permanently_deleted ? '已隐藏，托管副本已彻底删除' : (result.managed_copy_removed ? '已隐藏，托管副本已移到回收目录' : '已隐藏，可在「已隐藏 Skill」中恢复'));
    } else if (result.permanently_deleted) {
      toast('已彻底删除');
    } else {
      toast(`已移到回收目录：${result.recycled_to || '未知'}`);
    }
  } catch (error) {
    toast(`删除失败：${error.message}`);
  } finally {
    if (recycle) recycle.disabled = false;
    if (permanent) permanent.disabled = false;
  }
}

export async function clearSkillRecycle() {
  if (!confirm('清空 Skill 回收目录？其中的文件将永久删除，且无法恢复。')) return;
  try {
    const result = await api('/api/skills/recycle/clear', { method: 'POST', body: {} });
    renderRecycledSkills([]);
    toast(result.deleted ? `已永久删除回收目录中的 ${result.deleted} 项` : '回收目录已是空的');
  } catch (error) {
    toast(`清空回收目录失败：${error.message}`);
  }
}

let lastRecycledSkills = [];

export function renderRecycledSkills(recycledSkills) {
  const list = $('#recycledSkillList');
  if (!list) return;
  const items = Array.isArray(recycledSkills) ? recycledSkills : [];
  lastRecycledSkills = items;
  const count = $('#recycledSkillCount');
  if (count) count.textContent = String(items.length);
  const clear = $('#clearSkillRecycle');
  if (clear) clear.hidden = !(adminSkillState.tab === 'recycle' && items.length);
  list.innerHTML = '';
  if (!items.length) {
    list.append(adminEmptyState(
      'M4 7h16 M9 7V5h6v2 M6 7l1 13h10l1-13',
      '回收目录为空',
      '删除技能时选择「移到回收目录」，文件会留在这里等待恢复。',
    ));
    return;
  }
  items.forEach((skill) => {
    const item = adminEl('div', 'skill-item connection-item skill-admin-row skill-admin-row-plain');
    item.append(adminEl('span', 'skill-admin-icon', (skill.name || '?').trim().charAt(0).toUpperCase() || '?'));
    const main = adminEl('span', 'skill-admin-main');
    const nameRow = adminEl('span', 'skill-admin-name-row');
    nameRow.append(adminEl('b', '', skill.name));
    main.append(nameRow, adminEl('span', 'skill-admin-desc skill-admin-path', skill.path || ''));
    const side = adminEl('span', 'skill-admin-side');
    appendSettingFolder(side, 'recycled', skill.path, `打开回收目录中的「${skill.name}」`);
    const restore = adminEl('button', 'control-button', '恢复');
    restore.type = 'button';
    restore.title = '恢复到托管 Skill 目录并重新启用';
    restore.addEventListener('click', () => restoreRecycledSkill(skill));
    side.append(restore);
    item.append(main, side);
    list.append(item);
  });
}

export async function restoreRecycledSkill(skill) {
  if (!skill?.entry) return;
  try {
    const result = await api('/api/skills/recycle/restore', { method: 'POST', body: { entry: skill.entry } });
    if (state.bootstrap && result.skills) state.bootstrap.skills = result.skills;
    renderInstalledSkills(result.skills || []);
    renderHiddenSkills(result.hidden_skills || []);
    renderRecycledSkills(result.recycled_skills || []);
    renderSkills($('#skillSearch')?.value || '');
    toast('Skill 已恢复');
  } catch (error) {
    toast(`恢复失败：${error.message}`);
  }
}

export function renderHiddenSkills(hiddenSkills) {
  const list = $('#hiddenSkillList');
  if (!list) return;
  const items = Array.isArray(hiddenSkills) ? hiddenSkills : [];
  lastHiddenSkills = items;
  const count = $('#hiddenSkillCount');
  if (count) count.textContent = String(items.length);
  list.innerHTML = '';
  if (!items.length) {
    list.append(adminEmptyState(
      'M3 3l18 18 M10.6 6.2A9.8 9.8 0 0 1 12 6c6.4 0 10 6 10 6a17 17 0 0 1-3.2 3.8 M6.3 8.3A17 17 0 0 0 2 12s3.6 6 10 6a9.6 9.6 0 0 0 4-.85',
      '没有已隐藏的技能',
      '在详情里点「隐藏」后，技能会从列表消失并出现在这里，可随时恢复。',
    ));
    return;
  }
  items.forEach((skill) => {
    const item = adminEl('div', 'skill-item connection-item skill-admin-row skill-admin-row-plain');
    item.append(adminEl('span', 'skill-admin-icon', adminSkillInitial(skill)));
    const main = adminEl('span', 'skill-admin-main');
    const nameRow = adminEl('span', 'skill-admin-name-row');
    nameRow.append(
      adminEl('b', '', skillDisplayName(skill)),
      adminEl('span', 'skill-admin-ref', `/${skill.ref || skill.name}`),
    );
    main.append(nameRow, adminEl('span', 'skill-admin-desc', skill.description || skill.path || ''));
    const side = adminEl('span', 'skill-admin-side');
    const unhide = adminEl('button', 'control-button', '取消隐藏');
    unhide.type = 'button';
    unhide.title = '取消隐藏，恢复为可用的 Skill';
    unhide.addEventListener('click', () => unhideSkill(skill.id));
    side.append(unhide);
    item.append(main, side);
    list.append(item);
  });
}

export async function unhideSkill(skillId) {
  if (!skillId) return;
  try {
    const result = await api('/api/skills/unhide', { method: 'POST', body: { skill_id: skillId } });
    if (state.bootstrap && result.skills) state.bootstrap.skills = result.skills;
    renderInstalledSkills(result.skills || []);
    renderHiddenSkills(result.hidden_skills || []);
    renderSkills($('#skillSearch')?.value || '');
    toast('已取消隐藏该 Skill');
  } catch (error) {
    toast(`取消隐藏失败：${error.message}`);
  }
}

function appendSettingFolder(host, scope, path, label) {
  const button = document.createElement('button');
  button.type = 'button';
  button.dataset.settingFolder = scope;
  button.title = label;
  button.setAttribute('aria-label', label);
  bindSettingFolder(button, path);
  if (!button.hidden) host.append(button);
}

function settingFolderLine(scope, path, label, text = path || '-') {
  const line = document.createElement('span');
  line.className = 'setting-folder-line';
  line.textContent = text;
  appendSettingFolder(line, scope, path, label);
  return line;
}

async function openSettingFolder(button) {
  const target = settingFolderTarget(button);
  if (!target || button.disabled || !button.getClientRects().length) return;
  const { scope, path } = target;
  if (scope === 'picked_data' && (pickedDataDir !== path || $('#dataDir').value !== path)) {
    syncPickedDataDir();
    return;
  }
  button.disabled = true;
  try {
    if (isPywebview()) {
      await callDesktopFileAction({ method: 'naibaOpenFolder', args: [path], failure: '无法打开文件夹' });
    } else {
      await api('/api/settings/open-folder', { method: 'POST', body: { scope, path } });
    }
  } catch (error) {
    toast(`无法打开文件夹：${error.message}`);
  } finally {
    button.disabled = false;
  }
}

function dataDirKey(path) {
  return String(path || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
}

// 手动编辑后不再沿用选择器授权；仅比较目录是否重复时才忽略大小写和分隔符。
let pickedDataDir = '';
function syncPickedDataDir() {
  if ($('#dataDir').value !== pickedDataDir) pickedDataDir = '';
  const m = state.bootstrap?.data_migration || {};
  const duplicate = [m.data_dir, m.configured_data_dir].some((dir) => dataDirKey(dir) === dataDirKey(pickedDataDir));
  bindSettingFolder($('#openPickedDataDir'), duplicate ? '' : pickedDataDir);
}

export function renderDataMigration({ preserveInput = false } = {}) {
  const m = state.bootstrap?.data_migration || {};
  const configured = m.configured_data_dir || state.bootstrap?.settings?.resolved_data_dir || m.data_dir || '';
  if (!preserveInput && $('#dataDir') && document.activeElement !== $('#dataDir')) $('#dataDir').value = configured;
  syncPickedDataDir();
  $('#migrationDbVersion').textContent = m.db_version != null ? String(m.db_version) : '-';
  const data = $('#migrationDataDir');
  data.replaceChildren(settingFolderLine('data', m.data_dir, '打开当前数据目录'));
  if (m.restart_required && configured && dataDirKey(configured) !== dataDirKey(m.data_dir)) {
    data.append(settingFolderLine('configured_data', configured, '打开重启后生效的数据目录', `重启后切换到 ${configured}`));
  }
  const skillsDirs = Array.isArray(m.resolved_skills_dirs) ? m.resolved_skills_dirs.filter(Boolean) : [];
  $('#migrationSkillsDir').replaceChildren(...(skillsDirs.length
    ? skillsDirs.map((path) => settingFolderLine('skills', path, `打开 Skills 目录：${path}`))
    : ['-']));
  $('#migrationHealthy').textContent = m.healthy === true ? '✓ 健康' : (m.healthy === false ? '✗ 异常' : '未检查');
  $('#migrationApplied').textContent = Array.isArray(m.applied_versions)
    ? (m.applied_versions.length ? m.applied_versions.join(', ') : '无')
    : '-';
  $('#migrationBackup').replaceChildren(settingFolderLine('backups', m.backup_location, '打开备份根目录'));
}

export async function pickDataDir() {
  const input = $('#dataDir');
  const btn = $('#pickDataDir');
  if (!input) return;
  const label = btn?.querySelector('span');
  const prevLabel = label ? label.textContent : '';
  if (btn) btn.disabled = true;
  if (label) label.textContent = '选择中…';
  try {
    const result = await api('/api/fs/pick', {
      method: 'POST',
      body: {
        mode: 'dir',
        initial: input.value.trim(),
        title: '选择目标数据目录',
      },
    });
    if (result.cancelled || !result.path) return;
    pickedDataDir = result.path;
    input.value = result.path;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    if ($('#migrationMessage')) {
      $('#migrationMessage').textContent = '已选择目标目录，点击「应用并迁移」开始迁移。';
    }
  } catch (error) {
    if ($('#migrationMessage')) {
      $('#migrationMessage').textContent = `选择文件夹失败：${error.message}`;
    } else {
      toast(`选择文件夹失败：${error.message}`);
    }
  } finally {
    if (btn) btn.disabled = false;
    if (label) label.textContent = prevLabel;
  }
}

export async function applyAndMigrateDataDir() {
  const value = $('#dataDir')?.value.trim() || '';
  if (!value) {
    $('#migrationMessage').textContent = '请先填写目标数据目录';
    return;
  }
  if (!confirm('将当前数据库、上传文件与 Skills 目录一并复制到新目录，并完成结构迁移。完成后需要重启，继续？')) return;
  const btn = $('#applyDataDir');
  const previousText = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.textContent = '迁移中…'; }
  try {
    const result = await api('/api/migration/move-data', { method: 'POST', body: { data_dir: value } });
    if (!result.ok) {
      $('#migrationMessage').textContent = `迁移失败：${result.error || '未知错误'}`;
      return;
    }
    const target = result.target_data_dir || value;
    const skills = result.target_skills_dir || (result.resolved_skills_dirs && result.resolved_skills_dirs[0]) || '';
    $('#migrationMessage').textContent = `数据库与 Skills 已复制到新目录（数据：${target}${skills ? `；Skills：${skills}` : ''}），请完全退出并重新启动 Cat Chat 生效。`;
    state.bootstrap.data_migration = result;
    renderDataMigration();
  } catch (error) {
    $('#migrationMessage').textContent = `迁移失败：${error.message}`;
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = previousText; }
  }
}

let migrationRead = null;
export async function loadDataMigrationHealth() {
  const home = state.bootstrap;
  if (!home || migrationRead === home) return;
  const previous = home.data_migration;
  migrationRead = home;
  renderDataMigration({ preserveInput: Boolean($('#dataDir')?.value) });
  $('#migrationHealthy').textContent = '检查中…';
  try {
    const m = await api('/api/migration/health');
    if (state.bootstrap !== home || home.data_migration !== previous) return;
    home.data_migration = m;
    renderDataMigration({ preserveInput: true });
  } catch (error) {
    if (state.bootstrap !== home || home.data_migration !== previous) return;
    $('#migrationHealthy').textContent = '检查失败';
    toast(`读取迁移状态失败：${error.message}`);
  } finally {
    if (migrationRead === home) migrationRead = null;
  }
}

export async function backupData() {
  try {
    const r = await api('/api/migration/backup', { method: 'POST', body: {} });
    if (r.error || r.ok === false) { $('#migrationMessage').textContent = '备份失败：' + (r.error || '未知错误'); return; }
    const files = Array.isArray(r.files) ? `（${r.files.length} 个文件）` : '';
    $('#migrationMessage').replaceChildren(settingFolderLine('backup', r.backup_dir, '打开本次备份目录', `已备份到：${r.backup_dir || '-'}${files}`));
    if (r.backup_location) { state.bootstrap.data_migration = state.bootstrap.data_migration || {}; state.bootstrap.data_migration.backup_location = r.backup_location; }
    renderDataMigration({ preserveInput: true });
  } catch (error) {
    $('#migrationMessage').textContent = '备份失败：' + error.message;
  }
}

function refreshRuntimeStats() {
  bindSettingFolder($('#openStorageDataDir'), state.bootstrap?.data_migration?.data_dir);
  void loadStorageStats();
  void refreshImageCacheSize();
}

export function switchSettingsTab(name) {
  if (name === 'onebot') void openOnebotSettings();
  else closeOnebotSettings();
  if (name === 'localmodels' && localModels) void localModels.openLocalModels();
  $$('.settings-nav button').forEach((button) => button.classList.toggle('active', button.dataset.settingsTab === name));
  $$('[data-settings-panel]').forEach((panel) => { panel.hidden = panel.dataset.settingsPanel !== name; });
  // 标题栏副标题跟随当前分类；切换后内容区回到顶部，避免带着上一页的滚动位置。
  const tabButton = $$('.settings-nav button[data-settings-tab]').find((button) => button.dataset.settingsTab === name);
  const toolbarSub = $('#settingsToolbarSub');
  if (toolbarSub && tabButton) toolbarSub.textContent = tabButton.textContent.trim();
  const content = $('.settings-dialog .settings-content');
  if (content) content.scrollTop = 0;
  if (name === 'appearance') {
    // 回显一律走 syncAppearanceControls：皮肤选中态现在跨「配色 radio + 模型皮肤卡片」
    // 两处表达，模式也有独立 radio。只回显 appearanceSkin 会让模型皮肤与模式在
    // 切回本页时看起来都没选中（状态其实是对的，纯粹是漏回显）。
    syncAppearanceControls();
  }
  if (name === 'agent') renderAgentManager();
  if (name === 'runtime') refreshRuntimeStats();
  if (name === 'skills') loadInstalledSkills(false);
  if (name === 'mcp') loadMcpServers();
  if (name === 'usage') { refreshUsagePricingBadge(); loadUsageStats(); }
  if (name === 'datamigration') loadDataMigrationHealth();
  if (name === 'updates') api('/api/update').then((status) => {
    state.bootstrap.update = status;
    renderUpdateStatus(status);
    syncUpdateProxyControls();
    syncUpdateFloat(status);
  }).catch((error) => toast(`读取更新状态失败：${error.message}`));
}

// ---- 设置搜索 ----
// 搜三层：左侧栏目名、栏目关键词（data-settings-search）、以及**该页设置项的正文**。
// 只搜前两层时，「上下文」「圆环」这类只写在设置项说明里的词永远搜不到，
// 用户看到「没有匹配的设置」会以为功能不存在。
const SETTINGS_SEARCH_DEBOUNCE_MS = 120;
let settingsSearchTimer = 0;
// 正文索引缓存（WeakMap：面板节点被回收时一起释放）。
// 用 textContent 而不是 innerText —— innerText 会强制布局，把面板逐个读一遍会让输入卡顿；
// 缓存带短 TTL 是因为部分页面的内容会在会话里变化（技能列表异步加载、用量统计刷新）。
const SETTINGS_PANEL_TEXT_TTL_MS = 4000;
const settingsPanelTextCache = new WeakMap();

function settingsPanelSearchText(panel) {
  const now = Date.now();
  const cached = settingsPanelTextCache.get(panel);
  if (cached && now - cached.at < SETTINGS_PANEL_TEXT_TTL_MS) return cached.text;
  const text = String(panel.textContent || '').toLowerCase().replace(/\s+/g, ' ');
  settingsPanelTextCache.set(panel, { text, at: now });
  return text;
}

function applySettingsSearch(query) {
  const panels = new Map();
  $$('[data-settings-panel]').forEach((panel) => {
    panels.set(String(panel.dataset.settingsPanel || ''), panel);
  });
  let visible = 0;
  $$('.settings-nav button[data-settings-tab]').forEach((button) => {
    let match = !query;
    if (query) {
      const own = `${button.textContent} ${button.dataset.settingsSearch || ''}`
        .toLowerCase().replace(/\s+/g, ' ');
      if (own.includes(query)) {
        match = true;
      } else {
        const panel = panels.get(String(button.dataset.settingsTab || ''));
        match = Boolean(panel) && settingsPanelSearchText(panel).includes(query);
      }
    }
    if (button.dataset.settingsTab === 'agent' && state.chatModePreference === 'smart') match = false;
    button.hidden = !match;
    if (match) visible += 1;
  });
  $$('.settings-nav-group').forEach((group) => {
    group.hidden = !group.querySelector('button[data-settings-tab]:not([hidden])');
  });
  const empty = $('#settingsNavEmpty');
  if (empty) empty.hidden = visible > 0;
}

bindEvents();
runStep('对话模式', () => bindChatMode(() => {
  const smart = state.chatModePreference === 'smart';
  if (smart) {
    closeAgentHelpPopover();
    closeAgentAbilityPopover();
    if ($('.settings-nav button.active')?.dataset.settingsTab === 'agent') switchSettingsTab('appearance');
  }
  applySettingsSearch(String($('#settingsSearch').value || '').trim().toLowerCase().replace(/\s+/g, ' '));
}));
void startHome();
runStep('发送按钮', updateSendButtonState);
runStep('侧栏折叠', restoreLeftSidebarCollapse);
runStep('顶栏', () => { restoreTopbarCompact(); });
runStep('顶栏宽度', () => { watchTopbarWidth(); });
runStep('文件标签', updateFileTabsButton);
runStep('辅助对话', () => { bindAuxChatEvents(); });
runStep('面板', restoreDockGroup);
runStep('恢复辅助对话', restoreAuxChats);
runStep('工作台导航', bindWorkbenchNavigation);
runStep('任务总管', () => { bindSuperAgentEvents(); });
runStep('贴签匠', () => { bindLabelerEvents(); });
runStep('造梦机', () => { bindComfyuiEvents(); });
runStep('拆书匠', () => { bindNovelEvents(); });
runStep('织书台', () => { bindWriterEvents(); });
runStep('互动卡片', () => { bindGenuiObserver(); });

// 各自加载，首页和导航不等待控制台、协作或提词库。
runStep('本地模型', async () => {
  const models = await import('./31-local-models.js');
  models.bindLocalModelsEvents();
  localModels = models;
  if (!$('#localModelsPanel').hidden) await models.openLocalModels();
}, featureFailure('#localModelsPanel'));
runStep('协作对话', async () => {
  const { bindCrewChat } = await import('./35-crew-chat.js');
  bindCrewChat({ catchUp: true });
}, error => {
  $('#taskPage').hidden = true;
  $('#crewPage').hidden = false;
  featureFailure('#crewBody')(error);
});
runStep('提词库', async () => {
  const { bindStudioEvents } = await import('./22-studio.js');
  bindStudioEvents();
}, featureFailure('#studioPageLibrary'));
