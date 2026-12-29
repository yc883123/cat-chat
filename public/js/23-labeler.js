// ============================================================
// 23-labeler.js —— 工作台「打标器」功能页（docs/plans/2026-10-23-打标器接入工作台计划.md）
// 批量打标（模型来自设置里的 provider，云端与本地后端都算）：
// 文件夹拖入 → 逐批上传到受管 uploads → 提交批次 → 逐图进度 →
// 结果三档（按图 / 按标签 / 句子库）→ 导出 JSON / CSV / .txt。
// 与聊天域零耦合；只调 /api/labeler/*（含打标专用上传）。
// ============================================================

import { $, $$, api, applyModelSkinFor, onProvidersChanged, state, toast, triggerDownload } from "./01-core.js";
import { bindWorkEffort, workEffort, effortText } from "./22i-work-effort.js";
import { bindReverse } from "./23a-labeler-reverse.js";
import { loadModelCatalog } from "./07-models-agents.js";
import { fileUrl, isPywebview } from "./03-media.js";
import { currentStudioPage, onStudioPageChange } from "./22-navigation.js";
import { bindWorkbenchDetails, watchWorkbenchSize, workbenchWidth } from "./22a-workbench-ui.js";

// ---- 与服务端一致的批量上限（前端只做提前提示，服务端仍逐项校验） ----
const IMAGE_EXTS = new Set([".png", ".jpg", ".jpeg", ".webp", ".gif"]);
const MAX_BATCH_IMAGES = 9999;
const MAX_IMAGE_BYTES = 20 * 1024 * 1024;
const MAX_SOURCE_IMAGE_BYTES = 100 * 1024 * 1024;
const MAX_BATCH_BYTES = 20 * 1024 * 1024 * 1024;
// 上传并发：与聊天附件一致（3），既能跑满带宽又不会打爆连接。
const UPLOAD_CONCURRENCY = 3;
const POLL_MS = 1200;
const SEARCH_DEBOUNCE_MS = 300;

const STATUS_LABELS = {
  queued: "排队中",
  running: "打标中",
  done: "已完成",
  failed: "失败",
  cancelled: "已取消",
  interrupted: "已中断",
};
// 终态批次才可删除；排队/打标中的先取消，等结束再删（打标按图计费，取消必须显式）。
const TERMINAL_BATCH_STATUSES = new Set(["done", "failed", "cancelled", "interrupted"]);
const ITEM_STATE_LABELS = {
  queued: "待处理",
  running: "处理中",
  supervising: "检查中",
  revising: "退回重做",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
  uncertain: "结果不确定",
};
const MAX_WORKERS = 9;
const DEFAULT_PROVIDER_LIMIT = 3;

const labeler = {
  initialized: false,
  presets: [],
  presetId: "",
  providerKey: "",
  modelName: "",
  modelToken: 0,
  // 待上传/已上传图片：status = pending | uploading | uploaded | failed
  selected: [],
  uploadToken: 0,
  uploading: false,
  // 当前批次
  taskId: "",
  task: null,
  items: [],
  // 懒加载：首屏只渲染 100 张，「加载更多」每次追加 100；轮询数据没变化时跳过重建。
  imageResultLimit: 100,
  lastImageSignature: "",
  annotations: [],
  // 打标中逐图文本增量：只在成功取回当前任务正文后推进完成数检查点。
  resultsSyncTaskId: "",
  resultsSyncDetailToken: -1,
  resultsSyncDoneCount: 0,
  resultsSyncPending: null,
  // 按标签视图命中集：与按图共用 annotations 会互相覆盖，单独存一份。
  tagMatches: [],
  tags: [],
  sentences: [],
  resultTab: "images",
  search: "",
  activeTag: "",
  batches: [],
  pollTimer: null,
  pollBusy: false,
  detailToken: 0,
  itemsToken: 0,
  resultsToken: 0,
  retryBusy: false,
  searchTimer: null,
  pane: "config",
  // 预设打标 / 自定义打标 两页签（写进 #studioPageLabeler 的 data-labeler-page）。
  page: "preset",
  // 自定义档选中的 Skill（选中即走对话链路打标，engine=chat + skill_id 提交，
  // 正文不进提示词框）：{id, name} | null
  skillPick: null,
  // 写入本地 TXT：两个页签各记各的开关（互不影响，提交时只取当前页签的值）。
  writeTxtPreset: false,
  writeTxtCustom: false,
  txtFiles: new Map(),
  // 并发打标（仅自定义页）：开关、监督员、1–9 个打标员槽位。
  // workers = [{providerKey, modelName}]，槽位顺序即服务端冻结顺序。
  concurrencyEnabled: false,
  workers: [],
  supervisor: { providerKey: "", modelName: "" },
  // 供应商档案并发上限：{model_key: 1..9}；未设置的走默认值。
  providerLimits: {},
  providerLimitDefault: DEFAULT_PROVIDER_LIMIT,
  providerLimitMax: 9,
  slotsToken: 0,
  supervisorToken: 0,
  providerSettingsToken: 0,
  providerLimitSaves: new Map(),
  providerLimitPending: new Map(),
  // 并发配置保存：用户改过槽位/监督员/开关后防抖整份写回 settings.json，
  // 下次进页面按保存值恢复（concurrencyDirty 区分「恢复渲染」与「用户改动」）。
  concurrencyDirty: false,
  concurrencySaveTimer: null,
};

// ============================================================
// 小工具
// ============================================================

function setHint(text, isError = false) {
  const node = $("#labelerTaskHint");
  if (!node) return;
  node.textContent = String(text || "");
  node.classList.toggle("error", Boolean(isError));
}

function setPickStatus(text) {
  const node = $("#labelerPickStatus");
  if (node) node.textContent = String(text || "");
}

function extOf(name) {
  const index = String(name || "").lastIndexOf(".");
  return index >= 0 ? String(name).slice(index).toLowerCase() : "";
}

function formatBytes(bytes) {
  const value = Number(bytes || 0);
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  if (value < 1024 * 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(1)} MB`;
  return `${(value / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function selectedCounts() {
  const counts = { pending: 0, uploading: 0, uploaded: 0, failed: 0 };
  for (const row of labeler.selected) counts[row.status] = (counts[row.status] || 0) + 1;
  return counts;
}

let selectedUiTimer = null;

function scheduleSelectedUi() {
  if (selectedUiTimer) return;
  selectedUiTimer = setTimeout(() => {
    selectedUiTimer = null;
    updateSelectedUi();
  }, 150);
}

function updateSelectedUi() {
  const wrap = $("#labelerSelected");
  const strip = $("#labelerSelectedStrip");
  const summary = $("#labelerSelectedSummary");
  const retryBtn = $("#labelerRetryUpload");
  if (!wrap || !strip || !summary) return;
  const counts = selectedCounts();
  wrap.hidden = labeler.selected.length === 0;
  if (retryBtn) retryBtn.hidden = counts.failed === 0;
  const parts = [`已选 ${labeler.selected.length} 张`];
  if (counts.uploaded) parts.push(`已上传 ${counts.uploaded}`);
  if (counts.uploading) parts.push(`上传中 ${counts.uploading}`);
  if (counts.failed) parts.push(`失败 ${counts.failed}`);
  summary.textContent = parts.join(" · ");
  strip.replaceChildren(...labeler.selected.slice(0, 60).map((row) => {
      const item = document.createElement("div");
    item.className = "labeler-thumb";
    const img = document.createElement("img");
    img.alt = row.name;
    img.loading = "lazy";
    // 每个文件只建一次 object URL（500 张图时反复 create 会泄漏内存）。
    if (!row.objectUrl) row.objectUrl = URL.createObjectURL(row.file);
    img.src = row.objectUrl;
    const label = document.createElement("span");
    const state = row.status === "uploaded" ? "" : `（${
      row.status === "failed" ? "上传失败" : row.status === "uploading" ? (row.processing ? "自动压缩中" : `${row.progress || 0}%`) : "待上传"
    }）`;
    label.textContent = row.name + state;
    label.title = row.relative_path || row.name;
    item.append(img, label);
    return item;
  }));
  const startBtn = $("#labelerStart");
  if (startBtn) {
    startBtn.disabled = labeler.uploading || counts.uploaded === 0;
    startBtn.textContent = labeler.uploading ? "正在上传…" : "开始打标";
  }
  updateCostNote();
}

function selectedProviderKind() {
  const key = String(labeler.providerKey || $("#labelerProviderSelect")?.value || "");
  const profiles = state.bootstrap?.model_profiles || state.bootstrap?.providers || [];
  return String(profiles.find((profile) => profile.model_key === key)?.kind || "");
}

function updateCostNote() {
  const node = $("#labelerCostNote");
  if (!node) return;
  const counts = selectedCounts();
  const uploaded = counts.uploaded;
  const concurrent = currentLabelerPage() === "custom"
    && Boolean($("#labelerConcurrencyEnabled")?.checked);
  const refs = concurrent ? collectWorkerRefs() : [];
  const local = !concurrent && selectedProviderKind() === "local";
  const localNote = concurrent
    ? "并发档只支持在线 API 供应商；请求按各供应商额度排队，不会挤占本地模型。"
    : local
      ? "本地模型与聊天共用同一份执行资源：打标按一张一张来，聊天仍可用，只是会等当前这张处理完。"
      : "打标在后台线程执行，不占用聊天页面；聊天与其它功能可以同时使用。";
  if (!uploaded) {
    node.textContent = `拖入文件夹后，先上传图片；开始前会显示张数与最多请求数。${localNote}`;
    return;
  }
  if (concurrent) {
    const maxLabel = uploaded * 3;
    const maxReview = uploaded * 3;
    const writeTxt = Boolean($("#labelerWriteTxtCustom")?.checked);
    node.textContent = `本批 ${uploaded} 张、${refs.length || "若干"} 个打标员槽位：`
      + `最多 ${uploaded} 次打标请求（TXT 没写完最多重做 2 次，合计最多 ${maxLabel} 次）。`
      + (writeTxt
        ? `监督员只检查 TXT 是否写完，最多 ${maxReview} 次检查请求。`
        : "未开启「写入本地 TXT」，不调用监督员。")
      + "费用由各供应商按实际用量计，单价无法事先预估；"
      + "Skill 可能多轮工具调用，请求数不等于模型调用轮数。"
      + localNote;
    return;
  }
  node.textContent = `本批 ${uploaded} 张：将发起最多 ${uploaded} 次请求（失败重试可能增加）。`
    + "费用由供应商按实际用量计，结束后汇总显示；单价无法事先预估。"
    + localNote;
}

// ============================================================
// 初始化
// ============================================================

async function ensurePresets() {
  if (labeler.presets.length) return;
  try {
    const payload = await api("/api/labeler/presets");
    labeler.presets = payload.presets || [];
    const select = $("#labelerPreset");
    if (select) {
      select.replaceChildren(...labeler.presets.map((preset) => {
        const option = document.createElement("option");
        option.value = preset.id;
        option.textContent = preset.label;
        return option;
      }));
      if (!labeler.presetId && labeler.presets.length) labeler.presetId = labeler.presets[0].id;
      if (labeler.presetId) select.value = labeler.presetId;
    }
    renderPresetDescription();
  } catch (error) {
    setHint(`生成模式读取失败：${error.message}`, true);
  }
}

function renderPresetDescription() {
  const node = $("#labelerPresetDesc");
  if (!node) return;
  const preset = labeler.presets.find((row) => row.id === labeler.presetId);
  if (!preset) {
    node.textContent = "";
    return;
  }
  // 口径固定为「选什么就忽略什么」：先把要忽略的写清楚，再补说明。
  node.textContent = preset.ignored
    ? `描述会忽略：${preset.ignored}。${preset.description || ""}`
    : (preset.description || "");
}

async function ensureModels() {
  const providerSelect = $("#labelerProviderSelect");
  if (!providerSelect) return;
  const profiles = state.bootstrap?.model_profiles || state.bootstrap?.providers || [];
  const preferred = [labeler.providerKey, providerSelect.value, state.bootstrap?.default_model_key]
    .find((value) => value && profiles.some((profile) => profile.model_key === value)) || "";
  const key = fillSelect(providerSelect, profiles.map((profile) => ({
    value: profile.model_key, label: profile.name || profile.model_key,
  })), preferred, "请先在设置中添加模型");
  if (labeler.providerKey !== key) labeler.modelName = "";
  labeler.providerKey = key;
  updateCostNote();
  await loadModelOptions();
}

async function modelOptionsFor(providerKey, { isCurrent = () => true } = {}) {
  const key = String(providerKey || "");
  if (!key) return [];
  try {
    return await loadModelCatalog(key);
  } catch (error) {
    if (isCurrent()) setHint(`模型目录读取失败：${error.message}`, true);
    return [];
  }
}

function fillSelect(select, rows, preferred, placeholder = "") {
  if (!select) return "";
  const options = rows.map((row) => {
    const option = document.createElement("option");
    option.value = String(row.value ?? row);
    option.textContent = String(row.label ?? row.value ?? row);
    return option;
  });
  if (!options.length && placeholder) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = placeholder;
    options.push(option);
  }
  select.replaceChildren(...options);
  const values = options.map((option) => option.value);
  const pick = values.includes(String(preferred || "")) ? String(preferred) : (values[0] || "");
  select.value = pick;
  return pick;
}

async function loadModelOptions() {
  const modelSelect = $("#labelerModelSelect");
  if (!modelSelect) return;
  const token = ++labeler.modelToken;
  const providerKey = String(labeler.providerKey || "");
  const isCurrent = () => token === labeler.modelToken && providerKey === labeler.providerKey;
  if (!providerKey) {
    labeler.modelName = "";
    modelSelect.disabled = false;
    fillSelect(modelSelect, [], "", "请先在设置中添加模型");
    return;
  }
  modelSelect.disabled = true;
  fillSelect(modelSelect, [], "", "读取模型中…");
  const models = await modelOptionsFor(providerKey, { isCurrent });
  if (!isCurrent()) return;
  modelSelect.disabled = false;
  labeler.modelName = fillSelect(
    modelSelect,
    models.map((model) => ({ value: model.id || model.name, label: model.name || model.id })),
    labeler.modelName,
    "请先在设置中检查模型",
  );
}

let labelerActivation = null;

async function activateLabeler({ refresh = true } = {}) {
  // 切页时 setStudioPage 与 refreshStudio 会各触发一次：合并成一次，别并发拉两遍批次。
  if (labelerActivation) return labelerActivation;
  labelerActivation = (async () => {
    if (!labeler.initialized) {
      labeler.initialized = true;
      setLabelerPane(labeler.pane);
      setLabelerPage(labeler.page);
      // 先渲染一次结果区：三档说明行不依赖批次存在，进页就能看到「按图」是什么。
      renderResultBody();
      await ensurePresets();
      await ensureModels();
      await ensureLabelerSettings();
      syncCustomEngineUi();
      void ensureSkills();
    }
    if (refresh) {
      await refreshBatches();
      // 离开期间任务可能已结束：按服务端详情校准，而不是信旧快照。
      await reconcileTask();
    }
  })().finally(() => { labelerActivation = null; });
  return labelerActivation;
}

// ============================================================
// 手机三档
// ============================================================

function setLabelerPane(pane) {
  const next = ["queue", "config", "results"].includes(pane) ? pane : "config";
  labeler.pane = next;
  const page = $("#studioPageLabeler");
  if (page) page.dataset.labelerPane = next;
  $$("#labelerPanes .labeler-pane-btn").forEach((btn) => {
    const active = btn.dataset.labelerPane === next;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
}

// ============================================================
// 预设打标 / 自定义打标 两页签
// ============================================================

let reversePage;
function currentLabelerPage() {
  return $("#studioPageLabeler")?.dataset.labelerPage || "preset";
}

function setLabelerPage(page) {
  const next = ["custom", "reverse"].includes(page) ? page : "preset";
  labeler.page = next;
  const page2 = $("#studioPageLabeler");
  if (page2) page2.dataset.labelerPage = next;
  reversePage?.activate(next === "reverse");
  $$("#labelerPanes .labeler-page-btn").forEach((btn) => {
    const active = btn.dataset.labelerPageTab === next;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  syncConcurrencyUi();
}

// 自定义页的 Skill 下拉：与聊天同一份列表（/api/skills/scan），只做展示与选用入口。
function skillPlaceholderOption() {
  const option = document.createElement("option");
  option.value = "";
  option.textContent = "不用 Skill（手输规则）";
  return option;
}

async function ensureSkills() {
  const select = $("#labelerSkillSelect");
  if (!select || select.options.length) return;
  try {
    // 与聊天同一份接口：POST 空体（GET 会 404，见 15-bind-events.js 同款调用）。
    const payload = await api("/api/skills/scan", { method: "POST", body: {} });
    const skills = (payload.skills || []).filter((row) => row && row.id);
    select.replaceChildren(
      skillPlaceholderOption(),
      ...skills.map((skill) => {
        const option = document.createElement("option");
        option.value = String(skill.id || "");
        option.textContent = String(skill.name || skill.id);
        return option;
      }),
    );
  } catch (error) {
    select.replaceChildren(skillPlaceholderOption());
    setSkillNote(`Skill 列表读取失败：${error.message}`, true);
  }
}

function setSkillNote(text, isError = false) {
  const node = $("#labelerSkillNote");
  if (!node) return;
  node.textContent = String(text || "");
  node.classList.toggle("error", Boolean(isError));
}

// 自定义档的规则来源切换：选了 Skill 走对话链路（engine=chat，输出规则由 Skill 决定），
// 没选就走普通单轮打标（手输提示词即规则）。输出形式/语言两行只在手输模式下有意义。
function syncCustomEngineUi() {
  const picked = Boolean(labeler.skillPick?.id);
  const outputRow = $("#labelerCustomOutputRow");
  if (outputRow) outputRow.hidden = picked;
  syncConcurrencyUi();
}

// 选中即生效：只记录选择，不取正文不显示（对话链路里模型自己按需读 Skill 文件）。
function applySelectedSkill() {
  const select = $("#labelerSkillSelect");
  const id = String(select?.value || "").trim();
  if (!id) {
    labeler.skillPick = null;
    setSkillNote("未使用 Skill：用提示词框里的手输内容当打标规则（普通单轮打标）。");
    syncCustomEngineUi();
    return;
  }
  const name = String(select.selectedOptions?.[0]?.textContent || id);
  labeler.skillPick = { id, name };
  setSkillNote(
    `已选 Skill「${name}」：与手写系统提示词共同生效，模型可读取参考文件，`
    + `不做截断。每张图可能多轮工具调用，耗时与费用高于普通打标；输出形式与语言由 Skill 决定。`,
  );
  syncCustomEngineUi();
}

function clearSystemPrompt() {
  const textarea = $("#labelerCustomSystemPrompt");
  if (textarea) textarea.value = "";
  setSkillNote(labeler.skillPick?.id ? "已清空手写系统提示词，所选 Skill 继续生效。" : "已清空手写系统提示词。");
  syncCustomEngineUi();
}

// ============================================================
// 并发打标（自定义页）：监督员 + 1–9 个打标员槽位 + 供应商并发上限
// ============================================================

function providerProfiles() {
  return state.bootstrap?.model_profiles || state.bootstrap?.providers || [];
}

function providerLabel(key) {
  const row = providerProfiles().find((profile) => profile.model_key === key);
  return String(row?.name || key || "");
}

function providerIsLocal(key) {
  const row = providerProfiles().find((profile) => profile.model_key === key);
  return String(row?.kind || "") === "local";
}

function ensureConcurrencyState() {
  if (!labeler.workers.length) {
    labeler.workers = [{ providerKey: labeler.providerKey || "", modelName: labeler.modelName || "" }];
  }
  if (!labeler.supervisor.providerKey) {
    labeler.supervisor = {
      providerKey: labeler.workers[0]?.providerKey || labeler.providerKey || "",
      modelName: labeler.workers[0]?.modelName || labeler.modelName || "",
    };
  }
}

function collectWorkerRefs() {
  return labeler.workers
    .map((worker) => ({
      model_key: String(worker.providerKey || ""),
      model_name: String(worker.modelName || ""),
      reasoning_effort: worker.effort || "auto",
    }))
    .filter((worker) => worker.model_key && worker.model_name);
}

function collectSupervisorRef() {
  return {
    model_key: String(labeler.supervisor.providerKey || ""),
    model_name: String(labeler.supervisor.modelName || ""),
    reasoning_effort: labeler.supervisor.effort || "auto",
  };
}

function updateConcurrencySummary() {
  const node = $("#labelerConcurrencyNote");
  if (!node) return;
  node.classList.remove("error");
  const refs = collectWorkerRefs();
  const supervisor = collectSupervisorRef();
  const incomplete = labeler.workers.length - refs.length;
  const locals = [...new Set([
    ...labeler.workers.map((worker) => worker.providerKey),
    labeler.supervisor.providerKey,
  ].filter(Boolean))].filter(providerIsLocal);
  if (locals.length) {
    node.textContent = `并发打标只支持在线 API 供应商：${locals.map(providerLabel).join("、")} 是本地模型，请换在线模型或关闭并发。`;
    node.classList.add("error");
    return;
  }
  if (!refs.length) {
    node.textContent = "至少添加 1 个打标员槽位，并选好供应商与模型。";
    return;
  }
  const bits = [`${refs.length} 个打标员槽位`];
  if (incomplete > 0) bits.push(`还有 ${incomplete} 个槽位没选完`);
  if (supervisor.model_key && supervisor.model_name) {
    bits.push(`监督员 ${providerLabel(supervisor.model_key)} · ${supervisor.model_name}`);
  } else {
    bits.push("还没选监督员");
  }
  node.textContent = bits.join(" · ");
}

async function renderWorkerSlots() {
  const wrap = $("#labelerWorkerSlots");
  if (!wrap) return;
  const token = ++labeler.slotsToken;
  const profiles = providerProfiles().map((profile) => ({
    value: profile.model_key,
    label: profile.name || profile.model_key,
  }));
  const rows = labeler.workers.map((worker, index) => {
    const row = document.createElement("div");
    row.className = "labeler-worker-slot";
    row.dataset.workerSlot = String(index);
    const label = document.createElement("span");
    label.className = "labeler-worker-slot-index";
    label.textContent = `#${index + 1}`;
    const providerLabelNode = document.createElement("label");
    providerLabelNode.append("供应商");
    const providerSelect = document.createElement("select");
    providerSelect.dataset.workerProvider = String(index);
    providerSelect.setAttribute("aria-label", `打标员 ${index + 1} 供应商`);
    const key = fillSelect(providerSelect, profiles, worker.providerKey, "请先在设置中添加模型");
    if (worker.providerKey !== key) worker.modelName = "";
    worker.providerKey = key;
    providerLabelNode.append(providerSelect);
    const modelLabelNode = document.createElement("label");
    modelLabelNode.append("模型");
    const modelSelect = document.createElement("select");
    modelSelect.dataset.workerModel = String(index);
    modelSelect.setAttribute("aria-label", `打标员 ${index + 1} 模型`);
    const loading = document.createElement("option");
    loading.value = "";
    loading.textContent = "读取模型中…";
    modelSelect.append(loading);
    modelLabelNode.append(modelSelect);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "control-button tiny";
    remove.dataset.workerRemove = String(index);
    remove.textContent = "删除";
    remove.disabled = labeler.workers.length <= 1;
    row.append(label, providerLabelNode, modelLabelNode, remove);
    bindWorkEffort("labeler-worker", providerSelect, modelSelect, {
      label: `打标员 ${index + 1}`, read: () => worker.effort,
      save: value => { worker.effort = value; scheduleConcurrencySave(); },
    });
    return row;
  });
  wrap.replaceChildren(...rows);
  await Promise.all(labeler.workers.map(async (worker, index) => {
    const key = String(worker.providerKey || "");
    const row = wrap.querySelector(`[data-worker-slot="${index}"]`);
    const modelSelect = row?.querySelector("[data-worker-model]");
    if (!modelSelect) return;
    const isCurrent = () => token === labeler.slotsToken
      && labeler.workers[index] === worker && String(worker.providerKey || "") === key;
    modelSelect.disabled = true;
    const models = await modelOptionsFor(key, { isCurrent });
    if (!isCurrent()) return;
    modelSelect.disabled = false;
    worker.modelName = fillSelect(
      modelSelect,
      models.map((model) => ({ value: model.id || model.name, label: model.name || model.id })),
      worker.modelName,
      "请先在设置中检查模型",
    );
  }));
  if (token !== labeler.slotsToken) return;
  updateConcurrencySummary();
  renderProviderLimitRows();
  // 模型列表是异步补选的：用户改过配置就再延长一次防抖，把自动选中的最终值写回。
  if (labeler.concurrencyDirty || labeler.concurrencySaveTimer) scheduleConcurrencySave();
}

async function renderSupervisorSelects() {
  const providerSelect = $("#labelerSupervisorProvider");
  const modelSelect = $("#labelerSupervisorModel");
  if (!providerSelect || !modelSelect) return;
  const token = ++labeler.supervisorToken;
  const profiles = providerProfiles().map((profile) => ({
    value: profile.model_key,
    label: profile.name || profile.model_key,
  }));
  const previousKey = labeler.supervisor.providerKey;
  labeler.supervisor.providerKey = fillSelect(
    providerSelect, profiles, previousKey, "请先在设置中添加模型");
  if (labeler.supervisor.providerKey !== previousKey) labeler.supervisor.modelName = "";
  modelSelect.disabled = true;
  const status = document.createElement("option");
  status.value = "";
  status.textContent = "读取模型中…";
  modelSelect.replaceChildren(status);
  const key = labeler.supervisor.providerKey;
  const isCurrent = () => token === labeler.supervisorToken && key === labeler.supervisor.providerKey;
  const models = await modelOptionsFor(key, { isCurrent });
  if (!isCurrent()) return;
  modelSelect.disabled = false;
  labeler.supervisor.modelName = fillSelect(
    modelSelect,
    models.map((model) => ({ value: model.id || model.name, label: model.name || model.id })),
    labeler.supervisor.modelName,
    "请先在设置中检查模型",
  );
  updateConcurrencySummary();
  renderProviderLimitRows();
  if (labeler.concurrencyDirty || labeler.concurrencySaveTimer) scheduleConcurrencySave();
}

function syncConcurrencyUi() {
  const custom = currentLabelerPage() === "custom";
  const enabled = custom && Boolean($("#labelerConcurrencyEnabled")?.checked);
  labeler.concurrencyEnabled = enabled;
  const block = $("#labelerConcurrencyBlock");
  if (block) block.hidden = !custom;
  const body = $("#labelerConcurrencyBody");
  if (body) body.hidden = !enabled;
  // 并发模式不使用原单模型控件（避免误以为它还参与打标），「同时处理」由槽位决定。
  const mainRow = $("#labelerMainModelRow");
  if (mainRow) mainRow.hidden = enabled;
  const concurrencyRow = $("#labelerConcurrencyRow");
  if (concurrencyRow) concurrencyRow.hidden = enabled;
  updateCostNote();
  if (enabled) {
    ensureConcurrencyState();
    void renderSupervisorSelects();
    void renderWorkerSlots();
  } else {
    labeler.supervisorToken += 1;
  }
}

async function ensureLabelerSettings() {
  const token = ++labeler.providerSettingsToken;
  try {
    const payload = await api("/api/labeler/settings");
    if (token !== labeler.providerSettingsToken) return;
    labeler.providerLimits = payload.provider_limits || {};
    labeler.providerLimitDefault = Number(payload.default_provider_limit || DEFAULT_PROVIDER_LIMIT);
    labeler.providerLimitMax = Number(payload.max_provider_limit || 9);
    applySavedConcurrency(payload.concurrency);
  } catch (error) {
    if (token !== labeler.providerSettingsToken) return;
    setHint(`并发设置读取失败：${error.message}`, true);
  }
  renderProviderLimitRows();
}

// 用服务端保存的并发配置恢复槽位（供应商/模型被删时由下拉框占位兜底，
// 不在这里校验档案是否存在）。恢复过程不触发保存。
function applySavedConcurrency(saved) {
  const row = saved && typeof saved === "object" ? saved : {};
  const workers = Array.isArray(row.workers) ? row.workers : [];
  const restored = workers.slice(0, MAX_WORKERS).map((worker) => ({
    providerKey: String(worker?.model_key || ""),
    modelName: String(worker?.model_name || ""),
    effort: worker?.reasoning_effort || "auto",
  }));
  if (restored.length) labeler.workers = restored;
  const supervisor = row.supervisor && typeof row.supervisor === "object" ? row.supervisor : {};
  const supervisorKey = String(supervisor.model_key || "");
  const supervisorModel = String(supervisor.model_name || "");
  if (supervisorKey || supervisorModel) {
    labeler.supervisor = { providerKey: supervisorKey, modelName: supervisorModel, effort: supervisor.reasoning_effort || "auto" };
  }
  const toggle = $("#labelerConcurrencyEnabled");
  if (toggle) toggle.checked = Boolean(row.enabled);
  syncConcurrencyUi();
}

function concurrencySnapshot() {
  return {
    enabled: Boolean($("#labelerConcurrencyEnabled")?.checked),
    workers: labeler.workers.map((worker) => ({
      model_key: String(worker.providerKey || ""),
      model_name: String(worker.modelName || ""),
      reasoning_effort: worker.effort || "auto",
    })),
    supervisor: {
      model_key: String(labeler.supervisor.providerKey || ""),
      model_name: String(labeler.supervisor.modelName || ""),
      reasoning_effort: labeler.supervisor.effort || "auto",
    },
  };
}

async function saveConcurrencySettings() {
  if (!labeler.workers.length) return;
  try {
    await api("/api/labeler/settings", {
      method: "POST", body: { concurrency: concurrencySnapshot() },
    });
    setHint("并发配置已保存");
  } catch (error) {
    setHint(`并发配置保存失败：${error.message}`, true);
  }
}

// 用户改动槽位/监督员/开关后延迟整份保存：切换供应商会连发多次渲染，
// 防抖只落最终状态；恢复过程不置脏，避免进页面就写一次。
function scheduleConcurrencySave() {
  if (!labeler.initialized) return;
  labeler.concurrencyDirty = true;
  if (labeler.concurrencySaveTimer) clearTimeout(labeler.concurrencySaveTimer);
  labeler.concurrencySaveTimer = setTimeout(() => {
    labeler.concurrencySaveTimer = null;
    if (!labeler.concurrencyDirty) return;
    labeler.concurrencyDirty = false;
    void saveConcurrencySettings();
  }, 400);
}

function usedProviderKeys() {
  const keys = new Set();
  for (const worker of labeler.workers) {
    if (worker.providerKey) keys.add(String(worker.providerKey));
  }
  if (labeler.supervisor.providerKey) keys.add(String(labeler.supervisor.providerKey));
  return [...keys];
}

function renderProviderLimitRows() {
  const wrap = $("#labelerProviderLimitRows");
  if (!wrap) return;
  const keys = usedProviderKeys();
  if (!keys.length) {
    const note = document.createElement("p");
    note.className = "labeler-skill-note";
    note.textContent = "选好打标员槽位后，这里会列出需要限流的供应商档案。";
    wrap.replaceChildren(note);
    return;
  }
  wrap.replaceChildren(...keys.map((key) => {
    const row = document.createElement("div");
    row.className = "labeler-limit-row";
    const name = document.createElement("span");
    name.textContent = providerLabel(key);
    name.title = key;
    const input = document.createElement("input");
    input.type = "number";
    input.min = "1";
    input.max = String(labeler.providerLimitMax || 9);
    input.step = "1";
    input.value = String(labeler.providerLimitPending.get(key)?.value
      ?? labeler.providerLimits[key] ?? labeler.providerLimitDefault);
    input.dataset.limitKey = key;
    input.setAttribute("aria-label", `${providerLabel(key)} 并发上限`);
    row.append(name, input);
    return row;
  }));
}

async function saveProviderLimit(key, rawValue) {
  const name = String(key || "");
  if (!name) return;
  const number = Number(rawValue);
  const max = Number(labeler.providerLimitMax || 9);
  if (!Number.isInteger(number) || number < 1 || number > max) {
    setHint(`「${providerLabel(name)}」的并发上限必须在 1 到 ${max} 之间`, true);
    renderProviderLimitRows();
    return;
  }
  labeler.providerSettingsToken += 1;
  const pending = { value: number };
  labeler.providerLimitPending.set(name, pending);
  // 同档案顺序保存，不同档案用服务端原子补丁并行；完整回包只采纳本次改的键。
  const previous = labeler.providerLimitSaves.get(name) || Promise.resolve();
  const saving = previous.then(async () => {
    try {
      const payload = await api("/api/labeler/settings", {
        method: "POST", body: { provider_limits_patch: { [name]: number } },
      });
      labeler.providerLimits = { ...labeler.providerLimits,
        [name]: payload.provider_limits?.[name] ?? number };
      if (labeler.providerLimitPending.get(name) === pending) {
        setHint(`已保存「${providerLabel(name)}」并发上限：${number}`);
      }
    } catch (error) {
      if (labeler.providerLimitPending.get(name) === pending) {
        setHint(`并发上限保存失败：${error.message}`, true);
      }
    } finally {
      labeler.providerSettingsToken += 1;
      if (labeler.providerLimitPending.get(name) === pending) {
        labeler.providerLimitPending.delete(name);
        renderProviderLimitRows();
      }
    }
  });
  labeler.providerLimitSaves.set(name, saving);
  await saving;
  if (labeler.providerLimitSaves.get(name) === saving) labeler.providerLimitSaves.delete(name);
}

// ============================================================
// 文件夹拖放与上传
// ============================================================

function entryToFile(entry) {
  return new Promise((resolve) => {
    entry.file((file) => resolve({ file, fullPath: entry.fullPath || file.name }), () => resolve(null));
  });
}

function readDirectoryEntries(reader) {
  return new Promise((resolve, reject) => {
    reader.readEntries((rows) => resolve(rows), reject);
  });
}

async function walkEntry(entry, out, depth = 0) {
  if (!entry || depth > 24) return;
  if (entry.isFile) {
    const row = await entryToFile(entry);
    if (row) out.push(row);
    return;
  }
  if (!entry.isDirectory) return;
  const reader = entry.createReader();
  // readEntries 一次只给一批（Chrome/WebView2 通常 100 条），必须循环读到空。
  for (;;) {
    const rows = await readDirectoryEntries(reader);
    if (!rows.length) break;
    for (const child of rows) await walkEntry(child, out, depth + 1);
  }
}

async function collectDropFiles(event) {
  const data = event.dataTransfer;
  if (!data) return [];
  const out = [];
  const items = data.items ? [...data.items] : [];
  const entries = [];
  for (const item of items) {
    if (item.kind !== "file") continue;
    const entry = typeof item.webkitGetAsEntry === "function" ? item.webkitGetAsEntry() : null;
    if (entry) entries.push(entry);
  }
  if (entries.length) {
    for (const entry of entries) await walkEntry(entry, out);
    return out;
  }
  // 备用：直接拖入若干图片文件（不含目录）。
  return [...(data.files || [])].map((file) => ({ file, fullPath: file.webkitRelativePath || file.name }));
}

function normalizeRelativePath(raw, fallback) {
  const text = String(raw || "").replace(/\\/g, "/").replace(/^\/+/, "");
  return text || String(fallback || "");
}

async function acceptFiles(picked) {
  if (labeler.uploading) {
    setPickStatus("正在上传，先取消或等本批上传完成");
    return;
  }
  const images = [];
  let skipped = 0;
  for (const row of picked) {
    if (!IMAGE_EXTS.has(extOf(row.file.name))) {
      skipped += 1;
      continue;
    }
    images.push(row);
  }
  if (!images.length) {
    setPickStatus(skipped ? `没有可用的图片（跳过 ${skipped} 个非图片文件）` : "没有可用的图片");
    return;
  }
  if (images.length > MAX_BATCH_IMAGES) {
    setPickStatus(`本批 ${images.length} 张，超过每批 ${MAX_BATCH_IMAGES} 张上限：请拆成多个文件夹后再试`);
    return;
  }
  for (const row of images) {
    if (row.file.size > MAX_SOURCE_IMAGE_BYTES) {
      setPickStatus(`「${row.file.name}」超过上传传输上限 ${formatBytes(MAX_SOURCE_IMAGE_BYTES)}，无法接收`);
      return;
    }
  }
  // 替换旧选择：一次拖入 = 一个批次；重复拖入不会把两批混在一起。
  abortUploads();
  labeler.selected = images.map((row, index) => ({
    id: `${Date.now()}-${index}`,
    file: row.file,
    name: row.file.name,
    relative_path: normalizeRelativePath(row.fullPath, row.file.name),
    size: row.file.size,
    cacheSize: 0,
    status: "pending",
    progress: 0,
    path: "",
    thumb_path: "",
    original_sha256: "",
    error: "",
    xhr: null,
  }));
  const groups = new Set(labeler.selected.map((row) => String(row.relative_path).split("/")[0]).filter(Boolean));
  setPickStatus(
    `已选 ${labeler.selected.length} 张`
    + (groups.size > 1 ? `，来自 ${groups.size} 个顶层文件夹` : "")
    + (skipped ? `；跳过 ${skipped} 个非图片文件` : "")
  );
  updateSelectedUi();
  await uploadAll();
}

function abortUploads() {
  labeler.uploadToken += 1;
  for (const row of labeler.selected) {
    if (row.xhr) {
      try { row.xhr.abort(); } catch (_) { /* 已结束 */ }
      row.xhr = null;
    }
    if (row.status === "uploading") row.status = "pending";
  }
  labeler.uploading = false;
}

function uploadOne(row, token) {
  return new Promise((resolve) => {
    const xhr = new XMLHttpRequest();
    row.xhr = xhr;
    row.status = "uploading";
    row.processing = row.file.size > MAX_IMAGE_BYTES;
    row.progress = 0;
    row.error = "";
    if (row.processing) setPickStatus(`正在自动压缩「${row.name}」的缓存副本…原图会保留用于导出`);
    // 打标专用上传：原图留存用于训练包导出，缓存副本按运行设置压缩。
    xhr.open("POST", "/api/labeler/uploads");
    if (state.token) xhr.setRequestHeader("Authorization", `Bearer ${state.token}`);
    xhr.upload.onprogress = (event) => {
      if (!event.lengthComputable) return;
      row.progress = Math.round((event.loaded / event.total) * 100);
      // 500 张的批次里进度事件非常密集：重绘缩略条要节流，否则界面会卡。
      scheduleSelectedUi();
    };
    xhr.onload = () => {
      row.xhr = null;
      if (token !== labeler.uploadToken) return resolve();
      let payload = {};
      try { payload = JSON.parse(xhr.responseText || "{}"); } catch (_) { /* 非 JSON */ }
      if (xhr.status >= 200 && xhr.status < 300 && payload.path) {
        row.status = "uploaded";
        row.path = String(payload.path);
        row.thumb_path = String(payload.thumb_path || "");
        row.original_sha256 = String(payload.original_sha256 || "");
        row.cacheSize = Number(payload.size || 0);
        row.progress = 100;
        // 显示名/提交名保持原文件名：只认 path（缓存落盘位置），结果区标题
        // 才能和导出文件相对路径一致。不去重时代缓存可能改名落盘，那个名字
        // 会把「naiba_chat_时间戳_…」顶进结果区，不能再回填。
      } else {
        row.status = "failed";
        row.error = String(payload.error || `HTTP ${xhr.status}`);
      }
      updateSelectedUi();
      resolve();
    };
    xhr.onerror = () => {
      row.xhr = null;
      if (token !== labeler.uploadToken) return resolve();
      row.status = "failed";
      row.error = "网络错误";
      updateSelectedUi();
      resolve();
    };
    xhr.onabort = () => {
      row.xhr = null;
      resolve();
    };
    const form = new FormData();
    form.append("file", row.file, row.file.name);
    xhr.send(form);
  });
}

async function uploadAll({ retryFailed = false } = {}) {
  if (labeler.uploading) return;
  const wanted = labeler.selected.filter((row) =>
    retryFailed ? row.status === "failed" : row.status === "pending");
  if (!wanted.length) return;
  const token = ++labeler.uploadToken;
  labeler.uploading = true;
  updateSelectedUi();
  setPickStatus(`正在上传 ${wanted.length} 张…`);
  let index = 0;
  const runNext = async () => {
    while (index < wanted.length) {
      if (token !== labeler.uploadToken) return;
      const row = wanted[index++];
      await uploadOne(row, token);
    }
  };
  await Promise.all(Array.from({ length: Math.min(UPLOAD_CONCURRENCY, wanted.length) }, runNext));
  if (token !== labeler.uploadToken) return;
  labeler.uploading = false;
  updateSelectedUi();
  const counts = selectedCounts();
  if (counts.failed) {
    setPickStatus(`上传完成：成功 ${counts.uploaded} 张，失败 ${counts.failed} 张（可点「重试失败」）`);
  } else {
    setPickStatus(`上传完成：${counts.uploaded} 张，可以开始打标`);
  }
}

// ============================================================
// 配置收集 / 提交
// ============================================================

// 输出形式 ↔ 输出语言联动（2026-10-26 计划）：语言选项只显示当前形式下
// 有明确含义的；「英文标签 + 中文描述（mixed）」只在「标签 + 自然语言」出现，
// 文案随之切换（全中文 / 全英文），隐藏值绝不保留生效。
const LABELER_LANGUAGE_LABELS = {
  single: { zh: "中文", en: "英文" },
  both: { zh: "全中文", en: "全英文", mixed: "英文标签 + 中文描述" },
};

function syncLanguageOptions() {
  const modeSelect = $("#labelerOutputMode");
  const langSelect = $("#labelerLanguage");
  if (!modeSelect || !langSelect) return;
  const mode = String(modeSelect.value || "keywords");
  const labels = mode === "both" ? LABELER_LANGUAGE_LABELS.both : LABELER_LANGUAGE_LABELS.single;
  for (const option of Array.from(langSelect.options)) {
    const value = String(option.value || "");
    option.hidden = !(value in labels);
    if (value in labels) option.textContent = labels[value];
  }
  // 语言值必须始终映射到当前可见选项：mixed 在单一形式下按计划规则映射
  // （切到「标签」选英文，切到「词组短语 / 自然语言」选中文）。
  if (!(String(langSelect.value || "") in labels)) {
    langSelect.value = mode === "keywords" ? "en" : "zh";
  }
}

function collectConfig() {
  const providerSelect = $("#labelerProviderSelect");
  const modelSelect = $("#labelerModelSelect");
  const config = {
    engine: "provider",
    output_mode: $("#labelerOutputMode")?.value || "keywords",
    language: $("#labelerLanguage")?.value || "mixed",
    preset: $("#labelerPreset")?.value || labeler.presetId || "",
    model_key: String(providerSelect?.value || ""),
    model_name: String(modelSelect?.value || ""),
    reasoning_effort: workEffort("labeler", providerSelect?.value, modelSelect?.value),
    confidence_threshold: Number($("#labelerConfidence")?.value || 0.35),
    max_tags: Number($("#labelerMaxTags")?.value || 24),
    custom_prompt: String($("#labelerCustomPrompt")?.value || "").trim(),
    trigger_word: {
      enabled: Boolean($("#labelerTriggerEnabled")?.checked),
      value: String($("#labelerTriggerWord")?.value || "").trim(),
    },
    concurrency: Number($("#labelerConcurrency")?.value || 1),
    retry_limit: Number($("#labelerRetryLimit")?.value || 2),
    timeout_seconds: Number($("#labelerTimeout")?.value || 90),
    prompt_version: 2,
    // 写入本地 TXT：两个页签各用各的开关；关闭时不提供工具，保持原打标路径。
    write_txt: Boolean($("#labelerWriteTxtPreset")?.checked),
  };
  if (currentLabelerPage() === "custom") {
    // Skill 与手写系统词共同生效；未选 Skill 时使用普通打标链路。
    // 输出形式/语言默认「以提示词为准」（auto）= 不追加规则。
    config.output_mode = $("#labelerCustomOutputMode")?.value || "auto";
    config.language = $("#labelerCustomLanguage")?.value || "auto";
    config.preset = "general";
    config.custom_prompt = "";
    config.write_txt = Boolean($("#labelerWriteTxtCustom")?.checked);
    config.system_prompt = String($("#labelerCustomSystemPrompt")?.value || "").trim();
    if (labeler.skillPick?.id) {
      config.engine = "chat";
      config.skill_id = labeler.skillPick.id;
    }
    if ($("#labelerConcurrencyEnabled")?.checked) {
      const workers = collectWorkerRefs();
      const supervisor = collectSupervisorRef();
      delete config.reasoning_effort;
      config.concurrency_enabled = true;
      config.workers = workers;
      config.supervisor = supervisor;
      // 槽位数即服务端打标并发；顶层模型固定取第一个槽位（服务端同样会校验）。
      config.concurrency = workers.length || 1;
      if (workers.length) {
        config.model_key = workers[0].model_key;
        config.model_name = workers[0].model_name;
      }
    }
  }
  return config;
}

// 接管一个刚提交/刚续跑的批次：清掉上一批的结果缓存，按服务端详情重画。
function adoptLabelerTask(task) {
  labeler.taskId = String(task?.id || "");
  labeler.task = task;
  labeler.items = task?.items || [];
  labeler.imageResultLimit = 100;
  labeler.annotations = [];
  labeler.annotationTotal = 0;
  labeler.tagMatches = [];
  labeler.tags = [];
  labeler.sentences = [];
  labeler.txtFiles = new Map();
  setResultTab("images");
  renderTask(task);
}

async function startTask() {
  const uploaded = labeler.selected.filter((row) => row.status === "uploaded" && row.path);
  if (!uploaded.length) {
    setHint("请先拖入文件夹并等待图片上传完成", true);
    return;
  }
  const totalBytes = uploaded.reduce((sum, row) => sum + Number(row.cacheSize || 0), 0);
  if (totalBytes > MAX_BATCH_BYTES) {
    setHint(`处理后缓存合计 ${formatBytes(totalBytes)}，超过 ${formatBytes(MAX_BATCH_BYTES)} 上限，请拆分批次`, true);
    return;
  }
  const config = collectConfig();
  if (config.concurrency_enabled) {
    const supervisor = config.supervisor || {};
    if (!config.workers?.length) {
      setHint("并发打标至少要有一个选好供应商和模型的打标员槽位", true);
      return;
    }
    if (config.workers.length !== labeler.workers.length) {
      setHint("还有打标员槽位没选完供应商或模型，请补齐后再开始", true);
      return;
    }
    if (!supervisor.model_key || !supervisor.model_name) {
      setHint("并发打标要先选择监督员模型配置与模型", true);
      return;
    }
    const localKeys = [...new Set([
      ...config.workers.map((worker) => worker.model_key),
      supervisor.model_key,
    ])].filter(providerIsLocal);
    if (localKeys.length) {
      setHint(`并发打标只支持在线 API 供应商：${localKeys.map(providerLabel).join("、")} 是本地模型，请换在线模型或关闭并发`, true);
      return;
    }
  }
  if (!config.model_key || !config.model_name) {
    setHint("请选择模型配置与模型", true);
    return;
  }
  if (currentLabelerPage() === "custom" && !labeler.skillPick?.id
      && !String(config.system_prompt || "").trim()) {
    setHint("自定义打标要先选一个 Skill，或在系统提示词框手输规则", true);
    return;
  }
  if (config.trigger_word.enabled && !config.trigger_word.value) {
    setHint("启用触发词后，请先填写触发词内容", true);
    return;
  }
  const failed = labeler.selected.filter((row) => row.status !== "uploaded").length;
  if (failed) {
    const proceed = window.confirm(`还有 ${failed} 张没有上传成功，本次只打标已上传的 ${uploaded.length} 张。继续吗？`);
    if (!proceed) return;
  }
  setHint("正在提交批次…");
  const startBtn = $("#labelerStart");
  if (startBtn) startBtn.disabled = true;
  const imageRefs = uploaded.map((row) => ({
    path: row.path,
    thumb_path: row.thumb_path || "",
    name: row.name,
    relative_path: row.relative_path,
    cache_size: row.cacheSize,
    original_sha256: row.original_sha256 || "",
  }));
  try {
    // 重新拖入同一文件夹后缓存路径会变：先按原图身份找上次没跑完的批次，
    // 命中就确认是否接着跑（沿用上次的模型与参数，已成功的图不重复调用）。
    let resumeTaskId = "";
    let resumeUncertain = false;
    try {
      const candidate = await api("/api/labeler/tasks/resume-candidate", {
        method: "POST",
        body: { image_refs: imageRefs },
      });
      const previous = candidate?.task;
      if (previous?.id) {
        const done = Number(previous.progress?.done || 0);
        const total = Number(previous.progress?.total || 0);
        const pending = Number(candidate.pending || 0);
        const uncertain = Number(candidate.uncertain_count || 0);
        const lines = [
          `找到上次没跑完的批次「${previous.label || previous.id}」：已完成 ${done}/${total} 张。`,
          `接着上次继续吗？会用上次的模型和参数，只处理剩下的 ${pending} 张。`,
        ];
        if (uncertain) {
          lines.push(`其中 ${uncertain} 张结果不确定，重打可能产生第二次费用。`);
        }
        if (window.confirm(lines.join("\n"))) {
          resumeTaskId = String(previous.id);
          resumeUncertain = uncertain > 0;
        }
      } else if (candidate?.blocked_reason) {
        toast(candidate.blocked_reason);
      }
    } catch {
      // 查旧批次失败不拦新批次：下面照常提交。
    }
    if (resumeTaskId) {
      let payload;
      try {
        payload = await api(`/api/labeler/tasks/${encodeURIComponent(resumeTaskId)}/resume`, {
          method: "POST",
          body: { confirm_uncertain: resumeUncertain },
        });
      } catch (error) {
        setHint(`继续失败：${error.message}`, true);
        return;
      }
      const task = payload.task || {};
      adoptLabelerTask(task);
      await refreshBatches();
      startPolling();
      const width = workbenchWidth($("#studioPageLabeler"));
      if (width > 0 && width < 1120) setLabelerPane("results");
      setHint(`已接着上次批次继续，跳过 ${Number(payload.skipped_succeeded || 0)} 张已完成`);
      return;
    }
    const payload = await api("/api/labeler/tasks", {
      method: "POST",
      body: {
        image_refs: imageRefs,
        config,
      },
    });
    const task = payload.task || {};
    adoptLabelerTask(task);
    await refreshBatches();
    startPolling();
    const width = workbenchWidth($("#studioPageLabeler"));
    if (width > 0 && width < 1120) setLabelerPane("results");
    setHint("");
  } catch (error) {
    setHint(`提交失败：${error.message}`, true);
  } finally {
    if (startBtn) startBtn.disabled = false;
    updateSelectedUi();
  }
}

function startPolling() {
  stopPolling();
  if (currentStudioPage() !== "labeler") return;
  labeler.pollTimer = setInterval(() => { void pollTask(); }, POLL_MS);
}

function stopPolling() {
  if (labeler.pollTimer) {
    clearInterval(labeler.pollTimer);
    labeler.pollTimer = null;
  }
}

async function pollTask() {
  const taskId = labeler.taskId;
  if (!taskId || labeler.pollBusy) return;
  const token = labeler.detailToken;
  labeler.pollBusy = true;
  try {
    const { task } = await api(`/api/labeler/tasks/${encodeURIComponent(taskId)}`);
    if (labeler.taskId !== taskId || token !== labeler.detailToken) return;
    labeler.task = task;
    // 轮询不重置浏览位置：用户已点「加载更多」的进度保持，由签名 diff 决定要不要重绘。
    const active = ["queued", "running"].includes(String(task.status || ""));
    // 终态详情不带逐图数据（items 走分页接口）：空数组别覆盖已渲染的列表，
    // 否则结果区先闪一屏空态、再由下面的 loadTaskItems 补回来。
    const detailItems = task.items || [];
    if (active || detailItems.length) labeler.items = mergeTaskItemRows(labeler.items, detailItems);
    if (active) syncAnnotationsIfDue(taskId, labeler.items);
    renderTask(task);
    // 左侧批次卡的进度也一起走：只刷新底部进度条的话，卡片会停在开局那个数。
    if (active) syncBatchCard(task);
    if (!active) {
      stopPolling();
      const loaded = await loadTaskItems(taskId, { refresh: true });
      if (labeler.taskId !== taskId || token !== labeler.detailToken) return;
      if (!loaded) {
        startPolling();
        return;
      }
      const resultsLoaded = await loadTaskResults(taskId);
      if (labeler.taskId !== taskId || token !== labeler.detailToken) return;
      if (!resultsLoaded) {
        startPolling();
        return;
      }
      await refreshBatches();
    }
  } catch (error) {
    if (labeler.taskId !== taskId || token !== labeler.detailToken) return;
    if (error.status === 404) {
      stopPolling();
      labeler.taskId = "";
      setHint("任务记录已不存在，已回到空状态", true);
    }
  } finally {
    labeler.pollBusy = false;
  }
}

// 已完成图计数：拿到标注行的逐图条数（打标中文本增量口径，见 syncAnnotationsIfDue）。
function annotatedCount(items) {
  let count = 0;
  for (const item of items) if (Number(item.annotation_id || 0)) count += 1;
  return count;
}

// 打标中的「按图」逐图卡要随一张完成长出一张文本：已完成标注数比上次记录变多时，
// 补拉一次标注内容（limit=500 一次查询，代价可忽略），重绘消抖交给签名 diff。
// 任务切换后按 taskId 失效重计；终态由 pollTask/reconcileTask 的全量加载收尾，不走这里。
function syncAnnotationsIfDue(taskId, items) {
  taskId = String(taskId || "");
  if (!taskId || String(labeler.taskId || "") !== taskId) return;
  const done = annotatedCount(items);
  const detailToken = labeler.detailToken;
  const due = labeler.resultsSyncTaskId !== taskId
    || labeler.resultsSyncDetailToken !== detailToken
    || done > Number(labeler.resultsSyncDoneCount || 0);
  const pending = labeler.resultsSyncPending;
  if (!due || !done || (pending?.taskId === taskId && pending.detailToken === detailToken)) return;
  const request = { taskId, detailToken };
  labeler.resultsSyncPending = request;
  void (async () => {
    try {
      const loaded = await loadTaskResults(taskId);
      if (!loaded || labeler.taskId !== taskId || labeler.detailToken !== detailToken
          || labeler.resultsSyncPending !== request) return;
      labeler.resultsSyncTaskId = taskId;
      labeler.resultsSyncDetailToken = detailToken;
      labeler.resultsSyncDoneCount = done;
    } catch (error) {
      if (labeler.taskId === taskId && labeler.detailToken === detailToken) {
        setHint(`标注结果读取失败：${error.message}`, true);
      }
    } finally {
      if (labeler.resultsSyncPending === request) labeler.resultsSyncPending = null;
    }
  })();
}

// 切回页面 / 窗口重新可见时立即按服务端校准一次：手机后台、窗口被遮挡期间浏览器会
// 挂起甚至暂停 1.2s 轮询，回来那一刻不赌下一轮轮询的运气；发现已终态顺手刷新批次列表。
async function wakeLabeler() {
  if (currentStudioPage() !== "labeler" || !labeler.taskId) return;
  const finished = await reconcileTask();
  if (finished) void refreshBatches();
}

// 重进打标页 / 页面刷新后按服务端校准当前批次；返回 true = 已终态（wakeLabeler 用）。
async function reconcileTask() {
  const taskId = labeler.taskId;
  if (!taskId) return false;
  const token = ++labeler.detailToken;
  try {
    const { task } = await api(`/api/labeler/tasks/${encodeURIComponent(taskId)}`);
    if (token !== labeler.detailToken || labeler.taskId !== taskId) return false;
    labeler.task = task;
    const active = ["queued", "running"].includes(String(task.status || ""));
    if (active) labeler.items = mergeTaskItemRows(labeler.items, task.items || []);
    renderTask(task);
    if (active) {
      startPolling();
      syncAnnotationsIfDue(taskId, labeler.items);
      syncBatchCard(task);
      return false;
    }
    stopPolling();
    const loaded = await loadTaskItems(taskId, { refresh: true });
    if (token !== labeler.detailToken || labeler.taskId !== taskId) return false;
    if (!loaded) {
      startPolling();
      return false;
    }
    const resultsLoaded = await loadTaskResults(taskId);
    if (token !== labeler.detailToken || labeler.taskId !== taskId) return false;
    if (!resultsLoaded) {
      startPolling();
      return false;
    }
    return true;
  } catch (error) {
    if (token !== labeler.detailToken) return false;
    stopPolling();
    if (error.status === 404) {
      labeler.taskId = "";
      return false;
    }
    setHint(`任务状态读取失败：${error.message}`, true);
    return false;
  }
}

async function cancelTask() {
  const taskId = labeler.taskId;
  if (!taskId) return;
  const cancelBtn = $("#labelerCancel");
  if (cancelBtn) cancelBtn.disabled = true;
  try {
    await api(`/api/labeler/tasks/${encodeURIComponent(taskId)}/cancel`, { method: "POST", body: {} });
    setHint("已请求取消：正在处理的这张可能仍会被供应商计费。");
    await pollTask();
  } catch (error) {
    setHint(`取消失败：${error.message}`, true);
  } finally {
    if (cancelBtn) cancelBtn.disabled = false;
  }
}

async function continueTask() {
  return retryTask("unfinished");
}

async function retryFailedTask() {
  return retryTask("failed_only");
}

async function retryTask(mode) {
  const taskId = labeler.taskId;
  if (!taskId || labeler.retryBusy) return;
  let token = labeler.detailToken;
  const task = labeler.task || {};
  const uncertain = mode === "unfinished" ? Number(task.uncertain_count || 0) : 0;
  let confirmUncertain = false;
  if (uncertain > 0) {
    confirmUncertain = window.confirm(
      `有 ${uncertain} 张图片的结果不确定：请求可能已经发出并被供应商计费，但结果没来得及落库。`
      + "继续会重新打标这些图片，可能产生第二次费用。要继续吗？"
    );
    if (!confirmUncertain) {
      // 用户拒绝 = 只继续「明确未完成」的图片（跳过不确定项）。
      confirmUncertain = false;
    }
  }
  labeler.retryBusy = true;
  renderTask(task);
  try {
    const payload = await api(`/api/labeler/tasks/${encodeURIComponent(taskId)}/retry`, {
      method: "POST",
      body: { mode, confirm_uncertain: confirmUncertain },
    });
    if (labeler.taskId !== taskId || token !== labeler.detailToken) return;
    const next = payload.task || {};
    // 原批次重试仍用同一个 ID：作废上一轮在途回包，保留已成功图片的正文。
    token = ++labeler.detailToken;
    labeler.itemsToken += 1;
    labeler.resultsToken += 1;
    const sameTask = String(next.id || "") === taskId;
    if (sameTask) {
      labeler.task = next;
      labeler.items = mergeTaskItemRows(labeler.items, next.items || []);
      labeler.resultsSyncTaskId = "";
      labeler.resultsSyncDoneCount = 0;
      setResultTab("images");
      renderTask(next);
    } else {
      adoptLabelerTask(next);
    }
    const skipped = Number(payload.skipped_succeeded || 0);
    const skippedUncertain = Number(payload.skipped_uncertain || 0);
    const notes = [mode === "failed_only" && sameTask
      ? "已在原批次中重试失败图片"
      : (mode === "failed_only" ? "已创建失败图片重试任务" : "已创建继续任务")];
    if (skipped) notes.push(`${skipped} 张已完成，未重复调用`);
    if (skippedUncertain) notes.push(`${skippedUncertain} 张结果不确定，本次跳过`);
    setHint(notes.join("；"));
    await refreshBatches();
    if (labeler.taskId !== String(next.id || "") || token !== labeler.detailToken) return;
    startPolling();
    await pollTask();
  } catch (error) {
    if (labeler.taskId === taskId && token === labeler.detailToken) {
      setHint(`${mode === "failed_only" ? "重试" : "继续"}失败：${error.message}`, true);
    }
  } finally {
    labeler.retryBusy = false;
    if (labeler.task) renderTask(labeler.task);
  }
}

// ============================================================
// 批次列表与进度
// ============================================================

async function refreshBatches() {
  try {
    const { tasks } = await api("/api/labeler/tasks");
    labeler.batches = tasks || [];
  } catch (error) {
    setHint(`批次列表读取失败：${error.message}`, true);
    return;
  }
  // 刷新页面/重启应用后的恢复：当前没有选中批次时，自动接上最近一个还在跑的批次。
  if (!labeler.taskId) {
    const active = labeler.batches.find((task) => ["queued", "running"].includes(String(task.status || "")));
    if (active?.id) labeler.taskId = String(active.id);
  }
  renderBatches();
}

function renderBatches() {
  const list = $("#labelerBatchList");
  const empty = $("#labelerBatchEmpty");
  if (!list) return;
  if (!labeler.batches.length) {
    list.replaceChildren();
    if (empty) {
      empty.hidden = false;
      list.append(empty);
    }
    return;
  }
  if (empty) empty.hidden = true;
  const rows = labeler.batches.map((task) => {
    // 行容器：主按钮（选批次）+ 终态批次的删除按钮，不能是按钮套按钮。
    const row = document.createElement("div");
    row.className = "labeler-batch" + (task.id === labeler.taskId ? " active" : "");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "labeler-batch-main";
    button.dataset.labelerTask = String(task.id || "");
    const top = document.createElement("div");
    top.className = "labeler-batch-top";
    const title = document.createElement("span");
    title.className = "labeler-batch-title";
    title.textContent = String(task.label || task.id || "批次");
    const state = document.createElement("span");
    state.className = "labeler-batch-state";
    state.dataset.state = String(task.status || "unknown");
    state.textContent = STATUS_LABELS[task.status] || String(task.status || "");
    top.append(title, state);
    const meta = document.createElement("div");
    meta.className = "labeler-batch-meta";
    meta.textContent = batchMetaText(task);
    button.append(top, meta);
    row.append(button);
    if (TERMINAL_BATCH_STATUSES.has(String(task.status || ""))) {
      const del = document.createElement("button");
      del.type = "button";
      del.className = "labeler-batch-delete";
      del.dataset.labelerDelete = String(task.id || "");
      del.textContent = "删除";
      del.title = "删除这条批次记录（已生成的标注仍保留在标注库，可继续查询和导出）";
      row.append(del);
    }
    return row;
  });
  list.replaceChildren(...rows);
}

// 批次卡第二行文案（进度 + 生成模式 + 并发信息）：列表整体重绘与逐条同步共用，
// 两处各写一份的话，哪天文案一改就会出现「点了刷新才变」的不一致。
function batchMetaText(task) {
  const progress = task?.progress || {};
  const bits = [`${Number(progress.done || 0)}/${Number(progress.total || 0)} 完成`];
  if (effortText(task)) bits.push(effortText(task));
  if (Number(progress.failed || 0)) bits.push(`失败 ${progress.failed}`);
  if (Number(progress.uncertain || 0)) bits.push(`不确定 ${progress.uncertain}`);
  // 批次历史显示用户能看懂的生成模式名，不暴露 face_lora 这类内部 ID；
  // 自定义打标的任务没有预设，显示成「自定义」。
  const preset = labeler.presets.find((row2) => row2.id === task?.preset);
  bits.push(preset?.label || (String(task?.preset || "") === "custom" ? "自定义" : String(task?.preset || "")));
  if (task?.concurrency_enabled) {
    bits.push(`${Number(task.worker_count || 0)} 个打标员`);
    if (task.supervisor_model_name) bits.push(`监督 ${task.supervisor_model_name}`);
  }
  return bits.filter(Boolean).join(" · ");
}

// 打标中把进度就地写回批次卡：批次列表只在切页/终态重新拉取，靠它一份数据的话
// 左边会一直停在开局那个「0/N」，而底部进度条每 1.2s 都在动（2026-11-18 远端反馈）。
// 只改文字与状态属性，不重建行——重建会打断用户的点击/滚动，也会闪。
function syncBatchCard(task) {
  const id = String(task?.id || "");
  if (!id) return;
  const index = labeler.batches.findIndex((row) => String(row.id || "") === id);
  if (index >= 0) labeler.batches[index] = { ...labeler.batches[index], ...task };
  const button = $$("#labelerBatchList .labeler-batch-main")
    .find((el) => String(el.dataset.labelerTask || "") === id);
  if (!button) return;
  const status = String(task.status || "unknown");
  const state = button.querySelector(".labeler-batch-state");
  if (state) {
    const label = STATUS_LABELS[status] || status;
    if (state.dataset.state !== status) state.dataset.state = status;
    if (state.textContent !== label) state.textContent = label;
  }
  const meta = button.querySelector(".labeler-batch-meta");
  if (meta) {
    const text = batchMetaText(labeler.batches[index] || task);
    if (meta.textContent !== text) meta.textContent = text;
  }
}

// 删除的是批次记录与逐图运行行；标注库按「图片内容 + 配置」全局复用，不受影响。
async function deleteBatchTask(taskId) {
  const id = String(taskId || "");
  if (!id) return;
  const row = labeler.batches.find((item) => String(item.id) === id);
  if (!window.confirm(
    `删除批次「${row?.label || id}」？\n已生成的标注仍保留在标注库，可继续查询和导出。`,
  )) return;
  try {
    const payload = await api("/api/labeler/tasks", { method: "DELETE", body: { task_ids: [id] } });
    if (Array.isArray(payload.skipped) && payload.skipped.length) {
      toast("这条批次还在排队或打标中，没有删除；请先取消，等它结束后再删");
    } else {
      toast("已删除这条批次记录（标注库不受影响）");
    }
  } catch (error) {
    toast(`删除失败：${error.message}`);
  }
  if (labeler.taskId === id) clearSelectedBatch();
  await refreshBatches();
}

async function clearFinishedBatches() {
  const finished = labeler.batches.filter(
    (row) => TERMINAL_BATCH_STATUSES.has(String(row.status || "")));
  if (!finished.length) {
    toast("没有已结束的批次可清理");
    return;
  }
  if (!window.confirm(
    `清理 ${finished.length} 条已结束的批次记录？\n排队或打标中的批次不会动；已生成的标注仍保留在标注库，可继续查询和导出。`,
  )) return;
  try {
    const payload = await api("/api/labeler/tasks", { method: "DELETE", body: {} });
    const skipped = Array.isArray(payload.skipped) ? payload.skipped.length : 0;
    toast(`已清理 ${Number(payload.deleted || 0)} 条批次记录${skipped ? `，${skipped} 条还在执行已跳过` : ""}`);
  } catch (error) {
    toast(`清理失败：${error.message}`);
  }
  if (finished.some((row) => String(row.id) === labeler.taskId)) clearSelectedBatch();
  await refreshBatches();
}

// 清空整个标注库（用户显式操作）：标注全删、复用缓存失效（同图重打会重新计费）；
// 批次记录不动；原图留存由启动恢复的 prune 链路按保护窗口自然回收。
async function wipeAnnotations() {
  if (!window.confirm(
    "清空整个标注库？\n所有图的标签与描述都会删除，按标签 / 句子库会清空；\n同样的图再打标会重新调用模型、重新计费；\n原图留存失去保护，之后会按缓存策略自动回收。",
  )) return;
  const button = $("#labelerWipeAnnotations");
  if (button) button.disabled = true;
  try {
    const payload = await api("/api/labeler/annotations", { method: "DELETE", body: {} });
    toast(`已清空标注库（${Number(payload.deleted || 0)} 条标注）`);
  } catch (error) {
    toast(`清空失败：${error.message}`);
    return;
  } finally {
    if (button) button.disabled = false;
  }
  labeler.annotations = [];
  labeler.tagMatches = [];
  labeler.tags = [];
  labeler.sentences = [];
  // 选中批次还在：逐图行的 annotation_id 已被服务端置空，按服务端详情校准一遍。
  if (labeler.taskId) await reconcileTask();
  else renderResultBody();
}

// 正在查看的批次被删掉时：停轮询、清选择与结果缓存，界面回到未选批次的空态。
function clearSelectedBatch() {
  stopPolling();
  labeler.detailToken += 1;
  labeler.itemsToken += 1;
  labeler.taskId = "";
  labeler.task = null;
  labeler.items = [];
  labeler.annotations = [];
  labeler.annotationTotal = 0;
  labeler.tagMatches = [];
  labeler.tags = [];
  labeler.sentences = [];
  labeler.txtFiles = new Map();
  renderRetryButtons(null);
  const box = $("#labelerQueueStatus");
  if (box) box.hidden = true;
  const txtBtn = $("#labelerOpenTxt");
  if (txtBtn) txtBtn.hidden = true;
  renderResultBody();
}

async function openBatch(taskId) {
  if (!taskId || taskId === labeler.taskId) return;
  stopPolling();
  labeler.taskId = taskId;
  labeler.task = null;
  labeler.items = [];
  labeler.imageResultLimit = 100;
  renderRetryButtons(null);
  labeler.annotations = [];
  labeler.tagMatches = [];
  labeler.tags = [];
  labeler.sentences = [];
  setResultTab("images");
  await reconcileTask();
  renderBatches();
}

function renderTask(task) {
  const status = String(task.status || "");
  const progress = task.progress || {};
  const total = Number(progress.total || 0);
  const done = Number(progress.done || 0);
  const failed = Number(progress.failed || 0);
  const uncertain = Number(progress.uncertain || 0);
  const cancelled = Number(progress.cancelled || 0);
  const finished = done + failed + uncertain + cancelled;
  const box = $("#labelerQueueStatus");
  if (box) box.hidden = false;
  const label = $("#labelerProgressLabel");
  if (label) label.textContent = STATUS_LABELS[status] || status || "准备中";
  const count = $("#labelerProgressCount");
  if (count) count.textContent = `${done} / ${total}`;
  const bar = $("#labelerProgressBar");
  if (bar) bar.style.width = total ? `${Math.min(100, Math.round((finished / total) * 100))}%` : "0";
  const note = $("#labelerProgressNote");
  if (note) {
    const bits = [];
    if (task.detail) bits.push(String(task.detail));
    if (effortText(task)) bits.push(effortText(task));
    if (cancelled) bits.push(`已取消 ${cancelled} 张`);
    if (task.usage && Object.keys(task.usage).length) {
      const tokens = Number(task.usage.total_tokens || 0);
      bits.push(tokens ? `累计 ${tokens} tokens（供应商读数）` : "已记录供应商用量");
    } else if (done) {
      bits.push("供应商未返回用量，费用未知");
    }
    note.textContent = bits.join("；");
  }
  const cancelBtn = $("#labelerCancel");
  if (cancelBtn) cancelBtn.hidden = !["queued", "running"].includes(status);
  renderRetryButtons(task);
  // TXT 文件夹入口只在本批次开启过「写入本地 TXT」时出现。
  const txtBtn = $("#labelerOpenTxt");
  if (txtBtn) txtBtn.hidden = !Boolean(task.input?.config?.write_txt);
  renderResultBody();
}

function renderRetryButtons(task) {
  const failedBtn = $("#labelerRetryModelFailed");
  if (failedBtn) {
    failedBtn.hidden = !task?.can_retry_failed;
    failedBtn.disabled = labeler.retryBusy;
  }
  const continueBtn = $("#labelerContinue");
  if (continueBtn) {
    continueBtn.hidden = !task?.can_continue;
    continueBtn.disabled = labeler.retryBusy;
  }
}

// ============================================================
// 结果三档
// ============================================================

function setResultTab(tab) {
  const next = ["images", "tags", "sentences"].includes(tab) ? tab : "images";
  labeler.resultTab = next;
  labeler.activeTag = "";
  // 切页签必须让「按图」重画一次：标签云/句子库把 body 换掉了，但 items 与标注
  // 没变，按图那边的签名 diff 会判成「没变化」直接早退，屏幕停在上一档的内容上，
  // 要等下一轮轮询改到数据才补出来（2026-11-18 远端反馈：切回来一片空白）。
  labeler.lastImageSignature = "";
  $$("#studioPageLabeler .labeler-result-tab").forEach((btn) => {
    const active = btn.dataset.labelerResult === next;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  renderResultBody();
  if (next === "tags") void ensureTagView();
  if (next === "sentences") void loadSentences();
}

/** 按标签视图：确保既有标签统计，也有可筛选的标注集合（当前批次或全库）。 */
async function ensureTagView() {
  await loadTags();
  if (!labeler.annotations.length) {
    try {
      const query = labeler.taskId ? `task_id=${encodeURIComponent(labeler.taskId)}&` : "";
      const { annotations } = await api(`/api/labeler/annotations?${query}limit=1000`);
      labeler.annotations = annotations || [];
    } catch (error) {
      setHint(`标注读取失败：${error.message}`, true);
    }
  }
  renderResultBody();
}

function mergeTaskItemRows(current, incoming) {
  const merged = new Map(current.map((item) => [item.item_id, item]));
  for (const item of incoming) merged.set(item.item_id, item);
  return [...merged.values()];
}

async function loadTaskItems(taskId, { reset = false, refresh = false } = {}) {
  if (!taskId || taskId !== labeler.taskId) return false;
  const token = ++labeler.itemsToken;
  const detailToken = labeler.detailToken;
  const isCurrent = () => taskId === labeler.taskId && token === labeler.itemsToken
    && detailToken === labeler.detailToken;
  const pageSize = 500;
  const replace = reset || refresh;
  const target = replace ? Math.max(pageSize, labeler.items.length) : 0;
  let offset = replace ? 0 : labeler.items.length;
  let total = 0;
  const rows = new Map();
  try {
    // 终态必须重取已加载范围：保留旧卡直到所有页成功，再按 item_id 原子替换。
    do {
      const payload = await api(`/api/labeler/tasks/${encodeURIComponent(taskId)}/items?offset=${offset}&limit=${pageSize}`);
      if (!isCurrent()) return false;
      const page = payload.items || [];
      total = Number(payload.total || 0);
      for (const item of page) rows.set(item.item_id, item);
      offset += page.length;
      if (!page.length) break;
    } while (replace && offset < target && offset < total);
    labeler.items = replace ? [...rows.values()] : mergeTaskItemRows(labeler.items, rows.values());
    labeler.task = { ...(labeler.task || {}), items_total: total };
    renderResultBody();
    return true;
  } catch (error) {
    if (isCurrent()) setHint(`图片列表读取失败：${error.message}`, true);
    return false;
  }
}

async function loadNextTaskItems() {
  return loadTaskItems(labeler.taskId);
}

async function loadTaskResults(taskId) {
  if (!taskId || taskId !== labeler.taskId) return false;
  const token = ++labeler.resultsToken;
  const detailToken = labeler.detailToken;
  const isCurrent = () => labeler.taskId === taskId && token === labeler.resultsToken
    && detailToken === labeler.detailToken;
  try {
    const payload = await api(`/api/labeler/annotations?task_id=${encodeURIComponent(taskId)}&limit=500&offset=0`);
    if (!isCurrent()) return false;
    labeler.annotations = payload.annotations || [];
    labeler.annotationTotal = Number(payload.total || 0);
  } catch (error) {
    if (!isCurrent()) return false;
    setHint(`标注结果读取失败：${error.message}`, true);
    return false;
  }
  if (labeler.resultTab === "tags") await loadTags();
  if (!isCurrent()) return false;
  if (labeler.resultTab === "sentences") await loadSentences();
  if (!isCurrent()) return false;
  renderResultBody();
  return true;
}

async function loadNextAnnotations() {
  const taskId = labeler.taskId;
  if (!taskId || labeler.annotations.length >= Number(labeler.annotationTotal || 0)) return;
  const token = labeler.resultsToken;
  const detailToken = labeler.detailToken;
  const isCurrent = () => labeler.taskId === taskId && token === labeler.resultsToken
    && detailToken === labeler.detailToken;
  const offset = labeler.annotations.length;
  try {
    const payload = await api(`/api/labeler/annotations?task_id=${encodeURIComponent(taskId)}&limit=500&offset=${offset}`);
    if (!isCurrent()) return;
    const merged = new Map(labeler.annotations.map((row) => [Number(row.id), row]));
    for (const row of payload.annotations || []) merged.set(Number(row.id), row);
    labeler.annotations = [...merged.values()];
    renderResultBody();
  } catch (error) {
    if (isCurrent()) setHint(`更多标注读取失败：${error.message}`, true);
  }
}

async function loadTags() {
  try {
    const { tags } = await api("/api/labeler/tags?limit=300");
    labeler.tags = tags || [];
  } catch (error) {
    setHint(`标签统计读取失败：${error.message}`, true);
    labeler.tags = [];
  }
  renderResultBody();
}

async function loadSentences() {
  try {
    const query = labeler.search ? `&q=${encodeURIComponent(labeler.search)}` : "";
    const payload = await api(`/api/labeler/sentences/stats?limit=300${query}`);
    labeler.sentences = payload.items || [];
    renderResultBody(payload);
  } catch (error) {
    setHint(`句子库读取失败：${error.message}`, true);
    labeler.sentences = [];
    renderResultBody();
  }
}

function annotationForItem(item) {
  const id = Number(item.annotation_id || 0);
  if (!id) return null;
  return labeler.annotations.find((row) => Number(row.id) === id) || null;
}

// 空字符串也是已采纳正文；未保存交付正文的记录才回退描述。
function annotationBody(row) {
  return typeof row?.approved_txt === "string" ? row.approved_txt : (row?.description || "");
}

function appendAnnotationBody(card, row, legacyTxt = false) {
  if (!row) return;
  const approved = typeof row.approved_txt === "string";
  if (!approved && legacyTxt) {
    const note = document.createElement("p");
    note.className = "labeler-anno-meta";
    note.textContent = "历史标注：未保存交付正文，显示当时的标签和描述。";
    card.append(note);
  }
  const text = annotationBody(row);
  if (approved || text) {
    const desc = document.createElement("p");
    desc.className = "labeler-anno-desc";
    desc.textContent = text;
    desc.title = approved ? "交付正文" : "历史描述";
    card.append(desc);
  }
}

function matchesSearch(row) {
  const needle = labeler.search.trim().toLowerCase();
  if (!needle) return true;
  const haystack = [
    row.name, row.relative_path, annotationBody(row), ...(row.tags || []),
  ].join(" ").toLowerCase();
  return haystack.includes(needle);
}

// 三档结果视图的一句话说明：随当前标签显示在结果区头部（用户口径，不讲内部实现）。
const RESULT_TAB_HINTS = {
  images: "当前批次的逐图结果，跟着批次走——批次记录删除后这里会清空；成果仍在标注库，可在「按标签」「句子库」查看或随时导出。",
  tags: "标注库里全部标签的出现次数，跨批次；点标签可筛出带它的图。",
  sentences: "描述类输出拆句去重的统计，跨批次；×N 越高说明这句话被重复得越多。",
};

function renderResultBody(sentencePayload = null) {
  const body = $("#labelerResultBody");
  if (!body) return;
  const hint = $("#labelerResultsHint");
  if (hint) hint.textContent = RESULT_TAB_HINTS[labeler.resultTab] || "";
  if (labeler.resultTab === "tags") {
    renderTagCloud(body);
    return;
  }
  if (labeler.resultTab === "sentences") {
    renderSentences(body, sentencePayload);
    return;
  }
  renderImageResults(body);
}

function renderImageResults(body) {
  if (!labeler.taskId) {
    body.replaceChildren(emptyPanel("还没有结果", "当前没有选中批次：按图跟的是批次，批次记录删除后这里会清空；标注库里的成果仍可在「按标签」「句子库」查看或随时导出。"));
    return;
  }
  const annotationById = new Map(labeler.annotations.map((row) => [Number(row.id), row]));
  const rows = [];
  for (const item of labeler.items) {
    const annotation = Number(item.annotation_id || 0)
      ? annotationById.get(Number(item.annotation_id))
      : null;
    const probe = {
      name: item.name, relative_path: item.relative_path,
      approved_txt: annotation?.approved_txt,
      description: annotation?.description || "", tags: annotation?.tags || [],
    };
    if (labeler.search && !matchesSearch(probe)) continue;
    rows.push({ item, annotation });
  }
  if (!rows.length) {
    body.replaceChildren(emptyPanel(
      labeler.search ? "没有匹配的图片" : "还没有逐图结果",
      labeler.search ? "换个关键词试试。" : "批次开始后，每处理完一张就会出现在这里。"
    ));
    // 空态也要清掉签名：批次转终态时详情接口不带逐图数据（先清空、再靠
    // loadTaskItems 补拉回来），补回来的签名与上一轮「有内容」的一模一样，
    // 不清就会命中下面的 diff 直接返回，把「还没有逐图结果」永久留在屏幕上。
    labeler.lastImageSignature = "";
    return;
  }
  const visible = rows.slice(0, labeler.imageResultLimit);
  // 懒加载签名 diff：任务、搜索、渲染上限、每条图片的状态与标注摘录都没变时，
  // 跳过整段 DOM 重建——打标进行中每 1.2s 的轮询大多数轮次在这里直接返回。
  const signature = JSON.stringify([
    labeler.resultTab, labeler.taskId, labeler.search, labeler.imageResultLimit,
    labeler.items.length, labeler.annotations.length, labeler.annotationTotal,
    Number(labeler.task?.items_total || 0),
    visible.map(({ item, annotation }) => [
      item.item_id, item.state, item.annotation_id || 0, item.error || "",
      annotation?.tags || [], annotation?.confidences || [],
      typeof annotation?.approved_txt === "string", annotationBody(annotation),
      item.txt_state || "", item.txt_path || "", Number(item.txt_chars || 0),
      item.worker_slot || 0, item.worker_model_name || "",
      item.supervisor_decision || "", Number(item.supervisor_attempts || 0),
      item.supervisor_reason || "",
    ]),
  ]);
  if (labeler.lastImageSignature === signature) return;
  labeler.lastImageSignature = signature;
  const scrollTop = body.scrollTop;
  const scrollLeft = body.scrollLeft;
  const cards = visible.map(({ item, annotation }) => {
    const card = document.createElement("article");
    card.className = "labeler-anno";
    const head = document.createElement("div");
    head.className = "labeler-anno-head";
    const name = document.createElement("span");
    name.className = "labeler-anno-name";
    // 标题与导出同一口径（relative_path || name），逐行对得上导出文件：
    // 旧批次的 name 曾被服务端缓存名（naiba_chat_…）顶替过，不能当标题用。
    const displayName = item.relative_path || item.name || item.item_id;
    name.textContent = displayName;
    name.title = displayName;
    const state = document.createElement("span");
    state.className = "labeler-anno-state";
    state.dataset.state = String(item.state || "unknown");
    const concurrentTask = Boolean(labeler.task?.concurrency_enabled);
    let label = ITEM_STATE_LABELS[item.state] || item.state;
    if (item.state === "running" && item.phase === "labeling") label = "打标中";
    else if (item.state === "queued" && concurrentTask) label = "待分配";
    else if (item.state === "succeeded" && concurrentTask) label = "通过";
    state.textContent = label;
    if (["failed", "uncertain"].includes(item.state)) state.classList.add("failed");
    head.append(name, state);
    card.append(head);
    const meta = reviewMetaLine(item);
    if (meta) card.append(meta);
    if (annotation?.tags?.length) {
      card.append(tagList(annotation.tags, annotation.confidences));
    }
    appendAnnotationBody(card, annotation, Boolean(item.txt_state));
    if (item.txt_state) card.append(txtStatusRow(item));
    if (item.error) {
      const err = document.createElement("p");
      err.className = "labeler-anno-desc";
      err.textContent = `失败原因：${item.error}`;
      card.append(err);
    }
    return card;
  });
  body.replaceChildren(...cards);
  const hasMoreRendered = rows.length > visible.length;
  const hasMoreItems = labeler.items.length < Number(labeler.task?.items_total || labeler.items.length);
  const hasMoreAnnotations = labeler.annotations.length < Number(labeler.annotationTotal || labeler.annotations.length);
  if (hasMoreRendered || hasMoreItems || hasMoreAnnotations) {
    const more = document.createElement("button");
    more.type = "button";
    more.className = "control-button tiny";
    if (hasMoreRendered || hasMoreItems) {
      const shownTotal = hasMoreRendered ? rows.length : Number(labeler.task?.items_total || 0);
      more.textContent = `显示更多图片（${visible.length}/${shownTotal}）`;
    } else {
      more.textContent = `加载更多标注（${labeler.annotations.length}/${labeler.annotationTotal || 0}）`;
    }
    more.addEventListener("click", () => {
      if (hasMoreRendered || hasMoreItems) {
        labeler.imageResultLimit += 100;
        if (hasMoreItems) void loadNextTaskItems();
        else renderResultBody();
      } else {
        void loadNextAnnotations();
      }
    });
    body.append(more);
  }
  body.scrollTop = scrollTop;
  body.scrollLeft = scrollLeft;
}

function reviewMetaLine(item) {
  const bits = [];
  if (item.worker_model_name) {
    const slot = Number(item.worker_slot ?? -1);
    const author = slot < 0 ? "打标员（原槽位未知）" : `打标员 #${slot + 1}`;
    bits.push(`${author} · ${item.worker_model_name}`);
  }
  if (item.supervisor_decision === "reused") {
    bits.push("复用已通过结果");
  } else if (item.supervisor_decision === "approve") {
    bits.push(`TXT 检查通过${Number(item.supervisor_attempts || 0) ? `（退回 ${item.supervisor_attempts} 次后）` : ""}`);
  } else if (item.supervisor_decision === "revise") {
    bits.push(`TXT 没写完，退回重做 ${Number(item.supervisor_attempts || 0)} 次`);
  } else if (item.supervisor_decision === "skipped") {
    bits.push("TXT 无需检查");
  } else if (item.state === "supervising") {
    bits.push("检查中");
  } else if (item.state === "revising") {
    bits.push("退回重做中");
  }
  const reason = String(item.supervisor_reason || "").trim();
  if (reason && item.supervisor_decision === "revise") {
    bits.push(reason);
  }
  if (!bits.length) return null;
  const node = document.createElement("p");
  node.className = "labeler-anno-meta";
  const badge = document.createElement("span");
  const decision = String(item.supervisor_decision || "");
  badge.className = "labeler-anno-review " + (
    decision === "approve" || decision === "reused" ? "approve"
      : decision === "revise" || item.state === "revising" ? "revise" : "");
  badge.textContent = decision === "reused" ? "复用"
    : decision === "approve" ? "TXT 完整"
      : decision === "revise" ? "已退回"
        : decision === "skipped" ? "无需检查" : "并发";
  node.append(badge, document.createTextNode(bits.join(" · ")));
  return node;
}

function tagList(tags, confidences) {
  const wrap = document.createElement("div");
  wrap.className = "labeler-taglist";
  tags.forEach((tag, index) => {
    const span = document.createElement("span");
    span.className = "labeler-tag";
    span.textContent = String(tag);
    const conf = Number((confidences || [])[index]);
    if (Number.isFinite(conf) && conf >= 0) {
      const em = document.createElement("em");
      em.textContent = conf.toFixed(2);
      span.append(em);
    }
    wrap.append(span);
  });
  return wrap;
}

// ---- 写入本地 TXT：结果卡状态 + 查看/下载 + 打开任务输出目录 ----

function txtStateLabel(item) {
  if (item.txt_state === "written") return "TXT 已写入（模型分段）";
  if (item.txt_state === "auto") return "TXT 已按标注生成";
  if (item.txt_state === "failed") return "TXT 写入失败";
  return "TXT";
}

function txtStatusRow(item) {
  const row = document.createElement("div");
  row.className = "labeler-anno-txt" + (item.txt_state === "failed" ? " failed" : "");
  const label = document.createElement("span");
  const name = String(item.txt_path || "");
  const chars = Number(item.txt_chars || 0);
  // 卡片标题已经是相对路径：这里只报状态与字数，不重复一层路径（路径放 title）。
  label.textContent = txtStateLabel(item) + (chars ? ` · ${chars} 字` : "");
  label.title = name;
  row.append(label);
  if (item.txt_state !== "failed") {
    const view = document.createElement("button");
    view.type = "button";
    view.className = "control-button tiny";
    view.textContent = "查看";
    view.dataset.labelerTxtView = String(item.item_id || "");
    const download = document.createElement("button");
    download.type = "button";
    download.className = "control-button tiny";
    download.textContent = "下载";
    download.dataset.labelerTxtDownload = String(item.item_id || "");
    row.append(view, download);
  }
  return row;
}

async function fetchTxtFiles(taskId = labeler.taskId) {
  const id = String(taskId || "");
  if (!id) return [];
  try {
    const payload = await api(`/api/labeler/tasks/${encodeURIComponent(id)}/txt`);
    if (labeler.taskId !== id) return [];
    labeler.txtFiles = new Map((payload.files || []).map((row) => [String(row.item_id || ""), row]));
    return payload.files || [];
  } catch (error) {
    setHint(`TXT 文件列表读取失败：${error.message}`, true);
    return [];
  }
}

async function viewTxt(itemId) {
  const taskId = labeler.taskId;
  const id = String(itemId || "");
  if (!taskId || !id) return;
  try {
    const payload = await api(
      `/api/labeler/tasks/${encodeURIComponent(taskId)}/txt/${encodeURIComponent(id)}`);
    if (labeler.taskId !== taskId) return;
    const dialog = $("#labelerTxtDialog");
    const title = $("#labelerTxtDialogTitle");
    const body = $("#labelerTxtDialogBody");
    if (title) title.textContent = payload.relative_path || payload.txt_path || "TXT";
    if (body) {
      body.textContent = String(payload.content || "")
        + (payload.truncated ? "\n\n…（内容过长，已截断显示；下载可看完整文件）" : "");
    }
    if (dialog) {
      dialog.dataset.itemId = id;
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
    }
  } catch (error) {
    setHint(`TXT 读取失败：${error.message}`, true);
  }
}

async function downloadTxt(itemId) {
  const id = String(itemId || "");
  if (!id) return;
  let entry = labeler.txtFiles.get(id);
  if (!entry?.path) {
    const rows = await fetchTxtFiles();
    entry = rows.find((row) => String(row.item_id || "") === id) || labeler.txtFiles.get(id);
  }
  if (!entry?.path) {
    setHint("TXT 文件尚未生成或已被清理", true);
    return;
  }
  triggerDownload(fileUrl(entry.path));
}

async function openTxtFolder() {
  const taskId = labeler.taskId;
  if (!taskId) return;
  const button = $("#labelerOpenTxt");
  if (button) button.disabled = true;
  try {
    const payload = await api(
      `/api/labeler/tasks/${encodeURIComponent(taskId)}/txt/open`, { method: "POST", body: {} });
    setHint(payload?.path ? `已打开 TXT 文件夹：${payload.path}` : "已打开 TXT 文件夹");
  } catch (error) {
    setHint(`无法打开 TXT 文件夹：${error.message}`, true);
  } finally {
    if (button) button.disabled = false;
  }
}

function closeTxtDialog() {
  const dialog = $("#labelerTxtDialog");
  if (!dialog) return;
  if (typeof dialog.close === "function") dialog.close();
  else dialog.removeAttribute("open");
}

function renderTagCloud(body) {
  const needle = labeler.search.trim().toLowerCase();
  const tags = needle
    ? labeler.tags.filter((row) => String(row.tag).toLowerCase().includes(needle))
    : labeler.tags;
  if (!tags.length) {
    body.replaceChildren(emptyPanel(
      needle ? "没有匹配的标签" : "还没有标签",
      needle ? "换个关键词试试。" : "完成一批打标后，这里会按出现次数列出全部标签。"
    ));
    return;
  }
  const cloud = document.createElement("div");
  cloud.className = "labeler-tagcloud";
  for (const row of tags) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "labeler-tag" + (row.tag === labeler.activeTag ? " active" : "");
    button.textContent = `${row.tag} ×${row.count}`;
    button.dataset.labelerTag = row.tag;
    cloud.append(button);
  }
  body.replaceChildren(cloud);
  const matched = labeler.activeTag
    ? labeler.tagMatches.filter((row) => (row.tags || []).includes(labeler.activeTag))
    : [];
  if (matched.length) {
    body.append(...matched.map((row) => {
      const card = document.createElement("article");
      card.className = "labeler-anno";
      const head = document.createElement("div");
      head.className = "labeler-anno-head";
      const name = document.createElement("span");
      name.className = "labeler-anno-name";
      name.textContent = row.relative_path || row.name;
      head.append(name);
      card.append(head, tagList(row.tags || [], row.confidences || []));
      appendAnnotationBody(card, row, Boolean(labeler.task?.input?.config?.write_txt
        && row.source_task_id === labeler.taskId));
      return card;
    }));
  }
}

function renderSentences(body, payload) {
  if (payload?.degraded) {
    const note = document.createElement("p");
    note.className = "labeler-degraded";
    note.textContent = payload.note || "规则分句，结果仅供参考。";
    body.replaceChildren(note);
  }
  if (!labeler.sentences.length) {
    if (!payload?.degraded) {
      body.replaceChildren(emptyPanel("还没有句子", "描述类输出会进入句子库；只打标签时这里为空。"));
    }
    return;
  }
  const list = document.createElement("div");
  for (const row of labeler.sentences) {
    const item = document.createElement("div");
    item.className = "labeler-sentence";
    const count = document.createElement("b");
    count.textContent = `×${row.count}`;
    const text = document.createElement("span");
    text.textContent = row.sentence;
    item.append(count, text);
    list.append(item);
  }
  body.append(list);
}

function emptyPanel(title, hint) {
  const wrap = document.createElement("div");
  wrap.className = "labeler-empty";
  const strong = document.createElement("p");
  strong.textContent = title;
  strong.style.margin = "0 0 4px";
  strong.style.color = "var(--text)";
  const text = document.createElement("p");
  text.textContent = hint;
  text.style.margin = "0";
  wrap.append(strong, text);
  return wrap;
}

// ============================================================
// 导出
// ============================================================

async function exportResults() {
  const format = $("#labelerExportFormat")?.value || "captions";
  const body = { format };
  if (labeler.taskId) body.task_id = labeler.taskId;
  else if (labeler.search) body.q = labeler.search;
  // 包名可选项：填了就叫这个名字；留空由服务端自动命名（同一文件夹时
  // 直接用文件夹本来的名字，多个包一眼分清谁是谁的数据集）。
  const customName = String($("#labelerExportName")?.value || "").trim();
  if (customName) body.name = customName;
  const button = $("#labelerExport");
  if (button) button.disabled = true;
  try {
    const payload = await api("/api/labeler/export", { method: "POST", body });
    if (payload?.path) {
      const noun = format === "lora" ? "张" : "条";
      if (isPywebview()) {
        // 桌面端不下载副本：WebView2 不处理 <a download>，点了也没反应；
        // 文件已经在应用数据目录里，直接告诉用户位置，交给「打开文件夹」。
        const text = `已导出 ${payload.count} ${noun}：${payload.name}，位置：${payload.path}`;
        setHint(text);
        // 导出按钮在右侧结果区、hint 在左侧配置栏底部，光写 hint 等于没提示（2026-11-18）。
        toast(`已导出 ${payload.count} ${noun}：${payload.name}，可点「打开文件夹」取走`);
      } else {
        triggerDownload(fileUrl(payload.path));
        const text = `已导出 ${payload.count} ${noun}：${payload.name}（已开始下载）`;
        setHint(text);
        toast(text);
      }
    } else {
      setHint("导出完成，但没有返回文件信息", true);
      toast("导出完成，但没有返回文件信息");
    }
  } catch (error) {
    setHint(`导出失败：${error.message}`, true);
    toast(`导出失败：${error.message}`);
  } finally {
    if (button) button.disabled = false;
  }
}

async function openExportFolder() {
  const button = $("#labelerOpenExports");
  if (button) button.disabled = true;
  try {
    const payload = await api("/api/labeler/exports/open", { method: "POST", body: {} });
    setHint(payload?.path ? `已打开导出文件夹：${payload.path}` : "已打开导出文件夹");
  } catch (error) {
    setHint(`无法打开导出文件夹：${error.message}`, true);
  } finally {
    if (button) button.disabled = false;
  }
}

// ============================================================
// 事件接线
// ============================================================

export function bindLabelerEvents() {
  reversePage = bindReverse({ collectDropFiles, imageExts: IMAGE_EXTS });
  bindWorkEffort("labeler", $("#labelerProviderSelect"), $("#labelerModelSelect"));
  bindWorkEffort("labeler-supervisor", $("#labelerSupervisorProvider"), $("#labelerSupervisorModel"), {
    label: "监督员", read: () => labeler.supervisor.effort,
    save: value => { labeler.supervisor.effort = value; scheduleConcurrencySave(); },
  });
  onProvidersChanged(() => {
    if (!labeler.initialized) return;
    // 只刷新模型控件：不能重读 settings 覆盖尚未保存的槽位或并发额度。
    void Promise.all([
      ensureModels(), renderWorkerSlots(), renderSupervisorSelects(),
    ]).catch((error) => setHint(`贴签匠模型刷新失败：${error.message}`, true));
  });
  watchWorkbenchSize($("#studioPageLabeler"), () => {}, { wide: 1120, narrow: 720 });
  bindWorkbenchDetails($("#studioPageLabeler"));
  const dropzone = $("#labelerDropzone");
  const folderInput = $("#labelerFolderInput");
  if (dropzone) {
    // 打标页的拖放必须吃掉事件：应用级/聊天区的 drop handler 会先抢走它。
    for (const name of ["dragenter", "dragover"]) {
      dropzone.addEventListener(name, (event) => {
        event.preventDefault();
        event.stopPropagation();
        dropzone.classList.add("dragover");
      });
    }
    for (const name of ["dragleave", "dragend"]) {
      dropzone.addEventListener(name, (event) => {
        event.preventDefault();
        event.stopPropagation();
        dropzone.classList.remove("dragover");
      });
    }
    dropzone.addEventListener("drop", async (event) => {
      event.preventDefault();
      event.stopPropagation();
      dropzone.classList.remove("dragover");
      try {
        const picked = await collectDropFiles(event);
        await acceptFiles(picked);
      } catch (error) {
        setPickStatus(`读取拖入内容失败：${error.message}`);
      }
    });
    dropzone.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        folderInput?.click();
      }
    });
    dropzone.addEventListener("click", () => folderInput?.click());
  }
  // 应用级 drop 兜底：拖到打标页其它位置时不要让浏览器直接打开图片。
  const page = $("#studioPageLabeler");
  if (page) {
    page.addEventListener("dragover", (event) => {
      if (event.dataTransfer?.types?.includes("Files")) event.preventDefault();
    });
  }
  folderInput?.addEventListener("change", () => {
    const files = [...(folderInput.files || [])];
    folderInput.value = "";
    void acceptFiles(files.map((file) => ({
      file, fullPath: file.webkitRelativePath || file.name,
    })));
  });
  $("#labelerClearSelected")?.addEventListener("click", () => {
    abortUploads();
    labeler.selected = [];
    setPickStatus("");
    updateSelectedUi();
  });
  $("#labelerRetryUpload")?.addEventListener("click", () => { void uploadAll({ retryFailed: true }); });
  $("#labelerPreset")?.addEventListener("change", () => {
    labeler.presetId = String($("#labelerPreset")?.value || "");
    renderPresetDescription();
  });
  $("#labelerProviderSelect")?.addEventListener("change", () => {
    labeler.providerKey = String($("#labelerProviderSelect")?.value || "");
    labeler.modelName = "";
    updateCostNote();
    void loadModelOptions();
  });
  $("#labelerModelSelect")?.addEventListener("change", () => {
    labeler.modelName = String($("#labelerModelSelect")?.value || "");
    // 打标器换模型也跟随皮肤（规则与主对话一致：自动模式才生效，识别不出家族不换）。
    void applyModelSkinFor(labeler.modelName);
  });
  // 输出形式变化 → 同步输出语言的可见选项与有效值（隐藏值不保留生效）。
  $("#labelerOutputMode")?.addEventListener("change", syncLanguageOptions);
  syncLanguageOptions();
  // 触发词开关：打开才可填；提交前 startTask 会校验「启用必须已填写」。
  const triggerEnabled = $("#labelerTriggerEnabled");
  const triggerWord = $("#labelerTriggerWord");
  triggerEnabled?.addEventListener("change", () => {
    if (triggerWord) triggerWord.disabled = !triggerEnabled.checked;
  });
  // 写入本地 TXT：两个页签各记各的开关，互不覆盖。
  const writeTxtPreset = $("#labelerWriteTxtPreset");
  const writeTxtCustom = $("#labelerWriteTxtCustom");
  if (writeTxtPreset) {
    writeTxtPreset.checked = Boolean(labeler.writeTxtPreset);
    writeTxtPreset.addEventListener("change", () => {
      labeler.writeTxtPreset = Boolean(writeTxtPreset.checked);
    });
  }
  if (writeTxtCustom) {
    writeTxtCustom.checked = Boolean(labeler.writeTxtCustom);
    writeTxtCustom.addEventListener("change", () => {
      labeler.writeTxtCustom = Boolean(writeTxtCustom.checked);
    });
  }
  // ---- 并发打标接线：开关 / 槽位增删 / 供应商切换 / 并发上限保存 ----
  $("#labelerConcurrencyEnabled")?.addEventListener("change", () => {
    syncConcurrencyUi();
    scheduleConcurrencySave();
  });
  $("#labelerWorkerAdd")?.addEventListener("click", () => {
    if (labeler.workers.length >= MAX_WORKERS) {
      setHint(`打标员槽位最多 ${MAX_WORKERS} 个`, true);
      return;
    }
    const seed = labeler.workers[labeler.workers.length - 1] || {};
    labeler.workers.push({ providerKey: seed.providerKey || "", modelName: "" });
    void renderWorkerSlots();
    scheduleConcurrencySave();
  });
  $("#labelerWorkerSlots")?.addEventListener("change", (event) => {
    const providerSelect = event.target.closest("[data-worker-provider]");
    if (providerSelect) {
      const index = Number(providerSelect.dataset.workerProvider);
      const worker = labeler.workers[index];
      if (!worker) return;
      worker.effort = "auto";
      worker.providerKey = providerSelect.value;
      worker.modelName = "";
      void renderWorkerSlots();
      scheduleConcurrencySave();
      return;
    }
    const modelSelect = event.target.closest("[data-worker-model]");
    if (modelSelect) {
      const index = Number(modelSelect.dataset.workerModel);
      const worker = labeler.workers[index];
      if (!worker) return;
      worker.effort = "auto";
      worker.modelName = modelSelect.value;
      updateConcurrencySummary();
      updateCostNote();
      scheduleConcurrencySave();
    }
  });
  $("#labelerWorkerSlots")?.addEventListener("click", (event) => {
    const remove = event.target.closest("[data-worker-remove]");
    if (!remove) return;
    if (labeler.workers.length <= 1) {
      setHint("至少保留 1 个打标员槽位", true);
      return;
    }
    labeler.workers.splice(Number(remove.dataset.workerRemove), 1);
    void renderWorkerSlots();
    scheduleConcurrencySave();
  });
  $("#labelerSupervisorProvider")?.addEventListener("change", () => {
    labeler.supervisor.effort = "auto";
    labeler.supervisor.providerKey = String($("#labelerSupervisorProvider")?.value || "");
    labeler.supervisor.modelName = "";
    void renderSupervisorSelects();
    scheduleConcurrencySave();
  });
  $("#labelerSupervisorModel")?.addEventListener("change", () => {
    labeler.supervisor.effort = "auto";
    labeler.supervisor.modelName = String($("#labelerSupervisorModel")?.value || "");
    updateConcurrencySummary();
    scheduleConcurrencySave();
  });
  $("#labelerProviderLimitRows")?.addEventListener("change", (event) => {
    const input = event.target.closest("[data-limit-key]");
    if (!input) return;
    void saveProviderLimit(input.dataset.limitKey, input.value);
  });
  $("#labelerStart")?.addEventListener("click", () => { void startTask(); });
  $("#labelerCancel")?.addEventListener("click", () => { void cancelTask(); });
  $("#labelerContinue")?.addEventListener("click", () => { void continueTask(); });
  $("#labelerRetryModelFailed")?.addEventListener("click", () => { void retryFailedTask(); });
  $("#labelerRefreshRecent")?.addEventListener("click", () => { void refreshBatches(); });
  $("#labelerClearFinished")?.addEventListener("click", () => { void clearFinishedBatches(); });
  $("#labelerBatchList")?.addEventListener("click", (event) => {
    const del = event.target.closest("[data-labeler-delete]");
    if (del) {
      void deleteBatchTask(del.dataset.labelerDelete);
      return;
    }
    const button = event.target.closest("[data-labeler-task]");
    if (!button) return;
    void openBatch(button.dataset.labelerTask);
  });
  $("#labelerPanes")?.addEventListener("click", (event) => {
    const pageBtn = event.target.closest("[data-labeler-page-tab]");
    if (pageBtn) {
      setLabelerPage(pageBtn.dataset.labelerPageTab);
      if (pageBtn.dataset.labelerPageTab === "reverse") return;
      // 两页签的内容只住在「设置」档（手机三档）里：点页签同时切到设置档，
      // 否则在批次/结果档上点页签只有高亮变化、页面不切换（2026-11-10 反馈）。
      setLabelerPane("config");
      return;
    }
    const btn = event.target.closest("[data-labeler-pane]");
    if (!btn) return;
    setLabelerPane(btn.dataset.labelerPane);
  });
  $("#labelerSkillSelect")?.addEventListener("change", () => { void applySelectedSkill(); });
  $("#labelerSkillClear")?.addEventListener("click", clearSystemPrompt);
  $("#studioPageLabeler .labeler-result-tabs")?.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-labeler-result]");
    if (!btn) return;
    setResultTab(btn.dataset.labelerResult);
  });
  $("#labelerResultBody")?.addEventListener("click", (event) => {
    const view = event.target.closest("[data-labeler-txt-view]");
    if (view) {
      void viewTxt(view.dataset.labelerTxtView);
      return;
    }
    const download = event.target.closest("[data-labeler-txt-download]");
    if (download) {
      void downloadTxt(download.dataset.labelerTxtDownload);
      return;
    }
    const btn = event.target.closest("[data-labeler-tag]");
    if (!btn) return;
    labeler.activeTag = labeler.activeTag === btn.dataset.labelerTag ? "" : btn.dataset.labelerTag;
    if (labeler.activeTag) void loadAnnotationsForTag(labeler.activeTag);
    renderResultBody();
  });
  $("#labelerSearch")?.addEventListener("input", () => {
    labeler.search = String($("#labelerSearch")?.value || "");
    if (labeler.searchTimer) clearTimeout(labeler.searchTimer);
    labeler.searchTimer = setTimeout(() => {
      if (labeler.resultTab === "sentences") void loadSentences();
      else renderResultBody();
    }, SEARCH_DEBOUNCE_MS);
  });
  $("#labelerExport")?.addEventListener("click", () => { void exportResults(); });
  $("#labelerOpenExports")?.addEventListener("click", () => { void openExportFolder(); });
  $("#labelerOpenTxt")?.addEventListener("click", () => { void openTxtFolder(); });
  $("#labelerTxtDialogClose")?.addEventListener("click", closeTxtDialog);
  $("#labelerTxtDialogDownload")?.addEventListener("click", () => {
    const itemId = $("#labelerTxtDialog")?.dataset.itemId || "";
    void downloadTxt(itemId);
  });
  $("#labelerTxtDialog")?.addEventListener("close", () => {
    const dialog = $("#labelerTxtDialog");
    if (dialog) delete dialog.dataset.itemId;
  });
  $("#labelerWipeAnnotations")?.addEventListener("click", () => { void wipeAnnotations(); });

  // 功能页切换：切走暂停轮询，切回来按服务端校准。
  onStudioPageChange((next, detail) => {
    if (detail?.closed || next !== "labeler") {
      stopPolling();
      return;
    }
    void activateLabeler({ refresh: true });
  });

  // 手机后台 / 窗口完全遮挡时浏览器会把 1.2s 轮询挂起甚至暂停：切回可见的当刻
  // 按服务端校准（wakeLabeler），不赌下一轮轮询（2026-11-09 远端反馈口径）。
  document.addEventListener("visibilitychange", wakeLabeler);
  window.addEventListener("focus", wakeLabeler);
}

async function loadAnnotationsForTag(tag) {
  try {
    const { annotations } = await api(
      `/api/labeler/annotations?q=${encodeURIComponent(tag)}&limit=500`
    );
    labeler.tagMatches = annotations || [];
  } catch (error) {
    setHint(`按标签读取失败：${error.message}`, true);
    labeler.tagMatches = [];
  }
  renderResultBody();
}
