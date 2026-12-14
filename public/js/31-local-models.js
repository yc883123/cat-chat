// 「设置 → 本地模型」：KVMem / Basalt / Strata 的控制台。
// 只负责把本机模型启动起来、停下来、看占用；启动后到「API 供应商」里添加对应的本地预设即可使用。
// 页面里填的路径和参数直接随请求发给后端，不要求先保存，也不依赖任何供应商卡片。
import { $, api, state, toast } from './01-core.js';
import { ensureResourceMonitor, KVMEM_FAIL_STATES, KVMEM_POLL_INTERVAL_MS, KVMEM_POLL_LIMITS } from './07-models-agents.js';

const KINDS = {
  kvmem: { label: 'KVMem', prefix: 'lmKvmem', body: 'kvmem_deploy' },
  basalt: { label: 'Basalt', prefix: 'lmBasalt', body: 'basalt_config' },
  strata: { label: 'Strata', prefix: 'lmStrata', body: 'strata_config' },
};
const STATUS_LABELS = {
  stopped: '未启动', starting: '启动中', stopping: '停止中', ready: '运行中', running: '运行中',
  failed: '启动失败', error: '读取失败', port_mismatch: '端口不一致', model_missing: '缺少模型', unknown: '未知',
};
const BASALT_DEFAULTS = { port: 8080, max_context: 32768, kv: 'int8' };
const STRATA_DEFAULTS = { port: 8080, max_context: 32768, kv: 'int8' };
const KVMEM_DEFAULTS = { manager_url: 'http://127.0.0.1:18199', base_url: 'http://127.0.0.1:18200/v1' };

const runtime = {
  kvmem: { busy: false, request: 0, status: 'unknown' },
  basalt: { busy: false, request: 0, status: 'unknown' },
  strata: { busy: false, request: 0, status: 'unknown' },
};
let bound = false;
let loaded = false;
let loading = null;
let captureInFlight = false;

const field = (kind, suffix) => $(`#${KINDS[kind].prefix}${suffix}`);
const statusLabel = (status) => STATUS_LABELS[status] || STATUS_LABELS.unknown;

// ---- 表单 ⇄ 配置 ----

function collectKvmem() {
  const rawJson = field('kvmem', 'ConfigJson').value.trim();
  let params = {};
  if (rawJson) {
    let parsed;
    try {
      parsed = JSON.parse(rawJson);
    } catch {
      throw new Error('完整启动参数不是合法 JSON，请修正或清空后再试');
    }
    if (!parsed || typeof parsed !== 'object' || parsed.schema_version !== 1 || typeof parsed.parameters !== 'object' || !parsed.parameters) {
      throw new Error('完整启动参数必须是 {schema_version: 1, parameters: {...}} 结构');
    }
    params = { ...parsed.parameters };
  }
  const model = field('kvmem', 'ModelPath').value.trim();
  if (model) params.Model = model;
  else delete params.Model;
  params.Backend = field('kvmem', 'Backend').value || params.Backend || '';
  const gpu = field('kvmem', 'Gpu').value.trim();
  if (gpu) params.Gpu = gpu;
  else delete params.Gpu;
  params.VisionResidency = field('kvmem', 'VisionResidency').value === 'resident' ? 'resident' : 'cpu';
  const deploy = {
    manager_url: field('kvmem', 'ManagerUrl').value.trim() || KVMEM_DEFAULTS.manager_url,
    base_url: field('kvmem', 'BaseUrl').value.trim() || KVMEM_DEFAULTS.base_url,
    install_dir: field('kvmem', 'InstallDir').value.trim(),
  };
  if (Object.keys(params).some((key) => params[key] !== '')) deploy.launch_config = { schema_version: 1, parameters: params };
  return deploy;
}

function collectBasalt() {
  const visionMode = field('basalt', 'Vision').value;
  const gpu = field('basalt', 'VisionGpu').value.trim();
  if (visionMode === 'gpu' && !/^\d+$/.test(gpu)) throw new Error('识图选了「指定显卡」，请填写显卡编号（数字）');
  return {
    install_dir: field('basalt', 'InstallDir').value.trim(),
    model: field('basalt', 'ModelPath').value.trim(),
    port: Number(field('basalt', 'Port').value) || BASALT_DEFAULTS.port,
    max_context: Number(field('basalt', 'MaxContext').value) || BASALT_DEFAULTS.max_context,
    kv: field('basalt', 'Kv').value,
    vision: visionMode === 'gpu' ? gpu : visionMode,
    stop_comfyui: field('basalt', 'StopComfy').checked,
    extra_args: field('basalt', 'ExtraArgs').value.trim(),
  };
}

function collectStrata() {
  return {
    install_dir: field('strata', 'InstallDir').value.trim(),
    model: field('strata', 'ModelPath').value.trim(),
    port: Number(field('strata', 'Port').value) || STRATA_DEFAULTS.port,
    max_context: Number(field('strata', 'MaxContext').value) || STRATA_DEFAULTS.max_context,
    kv: field('strata', 'Kv').value,
    vision: field('strata', 'Vision').value,
    stop_comfyui: field('strata', 'StopComfy').checked,
    extra_args: field('strata', 'ExtraArgs').value.trim(),
  };
}

const collect = (kind) => {
  if (kind === 'kvmem') return collectKvmem();
  return kind === 'strata' ? collectStrata() : collectBasalt();
};

function fillKvmem(cfg = {}) {
  const params = (cfg.launch_config && cfg.launch_config.parameters) || {};
  field('kvmem', 'ManagerUrl').value = cfg.manager_url || KVMEM_DEFAULTS.manager_url;
  field('kvmem', 'BaseUrl').value = cfg.base_url || KVMEM_DEFAULTS.base_url;
  field('kvmem', 'InstallDir').value = cfg.install_dir || '';
  field('kvmem', 'ModelPath').value = params.Model || '';
  field('kvmem', 'Backend').value = params.Backend || '';
  field('kvmem', 'Gpu').value = params.Gpu ?? '';
  field('kvmem', 'VisionResidency').value = params.VisionResidency === 'resident' ? 'resident' : 'cpu';
  field('kvmem', 'ConfigJson').value = cfg.launch_config ? JSON.stringify(cfg.launch_config, null, 2) : '';
  field('kvmem', 'CaptureHint').textContent = '';
}

function fillBasalt(cfg = {}) {
  field('basalt', 'InstallDir').value = cfg.install_dir || '';
  field('basalt', 'ModelPath').value = cfg.model || '';
  field('basalt', 'Port').value = cfg.port || BASALT_DEFAULTS.port;
  field('basalt', 'MaxContext').value = cfg.max_context || BASALT_DEFAULTS.max_context;
  field('basalt', 'Kv').value = cfg.kv || BASALT_DEFAULTS.kv;
  const vision = String(cfg.vision || 'off');
  const isGpu = /^\d+$/.test(vision);
  field('basalt', 'Vision').value = isGpu ? 'gpu' : (['off', 'dynamic'].includes(vision) ? vision : 'off');
  field('basalt', 'VisionGpu').value = isGpu ? vision : '';
  field('basalt', 'StopComfy').checked = Boolean(cfg.stop_comfyui);
  field('basalt', 'ExtraArgs').value = cfg.extra_args || '';
  syncBasaltFields();
}

function fillStrata(cfg = {}) {
  field('strata', 'InstallDir').value = cfg.install_dir || '';
  field('strata', 'ModelPath').value = cfg.model || '';
  field('strata', 'Port').value = cfg.port || STRATA_DEFAULTS.port;
  field('strata', 'MaxContext').value = cfg.max_context || STRATA_DEFAULTS.max_context;
  field('strata', 'Kv').value = cfg.kv || STRATA_DEFAULTS.kv;
  const vision = String(cfg.vision || 'off');
  field('strata', 'Vision').value = ['off', 'on', 'cpu', 'gpu'].includes(vision) ? vision : 'off';
  field('strata', 'StopComfy').checked = Boolean(cfg.stop_comfyui);
  field('strata', 'ExtraArgs').value = cfg.extra_args || '';
  syncStrataFields();
}

function syncStrataFields() {
  const port = Number(field('strata', 'Port').value) || STRATA_DEFAULTS.port;
  field('strata', 'Address').textContent = `http://127.0.0.1:${port}/v1`;
}

function syncBasaltFields() {
  field('basalt', 'VisionGpuWrap').hidden = field('basalt', 'Vision').value !== 'gpu';
  const port = Number(field('basalt', 'Port').value) || BASALT_DEFAULTS.port;
  field('basalt', 'Address').textContent = `http://127.0.0.1:${port}/v1`;
}

function syncKvmemFields() {
  field('kvmem', 'Address').textContent = field('kvmem', 'BaseUrl').value.trim() || KVMEM_DEFAULTS.base_url;
}

// ---- 状态行 ----

function render(kind, payload) {
  const rt = runtime[kind];
  const status = payload?.status || 'unknown';
  rt.status = status;
  field(kind, 'Dot').dataset.status = status;
  field(kind, 'Text').textContent = `状态：${statusLabel(status)}`;
  const external = kind !== 'kvmem' && payload?.external;
  field(kind, 'Hint').textContent = payload?.error
    || (external ? '该服务不是 Cat Chat 启动的，这里只显示状态，不能停止它。' : (payload?.hint || ''));
  field(kind, 'Refresh').disabled = rt.busy && !rt.waiting;
  field(kind, 'Start').disabled = rt.busy || external || ['ready', 'running', 'starting', 'stopping'].includes(status);
  field(kind, 'Stop').disabled = (rt.busy && !rt.waiting) || external || ['stopped', 'stopping', 'unknown', 'error'].includes(status);
}

function requestBody(kind) {
  return { [KINDS[kind].body]: collect(kind) };
}

// 必填项没填完时不请求后端，只在状态行提示；填完才有意义。
function missingHint(kind) {
  if (kind === 'basalt') {
    if (!field('basalt', 'InstallDir').value.trim() || !field('basalt', 'ModelPath').value.trim()) return '先填写安装目录和模型文件';
  } else if (kind === 'strata') {
    if (!field('strata', 'InstallDir').value.trim() || !field('strata', 'ModelPath').value.trim()) return '先填写安装目录和模型路径';
  } else if (!field('kvmem', 'InstallDir').value.trim() && !field('kvmem', 'ManagerUrl').value.trim()) {
    return '先填写安装目录';
  }
  return '';
}

function localPost(kind, path, body, timeout = 12000) {
  const options = { method: 'POST', body };
  if (kind === 'strata') options.signal = AbortSignal.timeout(timeout);
  return api(path, options);
}

async function fetchStatus(kind, body = requestBody(kind)) {
  return localPost(kind, `/api/${kind}/status`, body);
}

export async function refreshLocalModel(kind, { quiet = true } = {}) {
  const rt = runtime[kind];
  if (rt.busy) {
    if (!rt.waiting || quiet) return null;
    const current = rt.request;
    try {
      const payload = await fetchStatus(kind, rt.waiting);
      if (current === rt.request && rt.waiting) {
        render(kind, payload);
        toast(payload.error || 'Strata：' + statusLabel(payload.status));
      }
    } catch (error) { if (current === rt.request) toast(error.message); }
    return null;
  }
  const request = ++rt.request;
  const missing = missingHint(kind);
  if (missing) { render(kind, { status: 'unknown', hint: missing }); return null; }
  let body;
  try {
    body = requestBody(kind);
  } catch (error) {
    render(kind, { status: 'unknown', error: error.message });
    return null;
  }
  try {
    const payload = await fetchStatus(kind, body);
    if (request !== rt.request || rt.busy) return null;
    render(kind, payload);
    if (!quiet && kind === 'strata') toast(payload.error || 'Strata：' + statusLabel(payload.status));
    return payload;
  } catch (error) {
    if (request !== rt.request || rt.busy) return null;
    render(kind, { ...(error.payload || {}), status: 'error', error: error.message });
    if (!quiet) toast(`${KINDS[kind].label} 状态读取失败：${error.message}`);
    return null;
  }
}

async function runAction(kind, action) {
  const rt = runtime[kind];
  const label = KINDS[kind].label;
  if (rt.busy && !(rt.waiting && action === 'stop')) return;
  const missing = rt.waiting ? '' : missingHint(kind);
  if (missing) { toast(missing); return; }
  let body;
  try {
    body = rt.waiting || requestBody(kind);
  } catch (error) {
    toast(error.message);
    return;
  }
  const request = ++rt.request;
  rt.waiting = null;
  rt.busy = true;
  const alive = () => rt.busy && request === rt.request;
  render(kind, { status: action === 'start' ? 'starting' : 'stopping' });
  try {
    // 启动成功后要能记住这套配置，下次打开页面直接是填好的；失败不影响启动本身。
    if (action === 'start') await saveLocalModel(kind, { silent: true }).catch(() => {});
    await localPost(kind, '/api/' + kind + '/' + action, { ...body, confirm: true }, 75000);
    if (!alive()) return;
    if (kind === 'strata' && action === 'start') {
      rt.waiting = body;
      render(kind, { status: 'starting' });
    }
    const targets = action === 'start' ? ['ready', 'running'] : ['stopped'];
    const deadline = Date.now() + (rt.waiting ? 605000 : KVMEM_POLL_LIMITS[action]);
    let final = null;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, KVMEM_POLL_INTERVAL_MS));
      if (!alive()) return;
      const payload = kind === 'strata' ? await fetchStatus(kind, body) : await fetchStatus(kind).catch(() => null);
      if (!alive()) return;
      if (!payload) continue;
      render(kind, targets.includes(payload.status) || KVMEM_FAIL_STATES.includes(payload.status)
        ? payload : { ...payload, status: action === 'start' ? 'starting' : 'stopping', error: '' });
      if (targets.includes(payload.status) || KVMEM_FAIL_STATES.includes(payload.status)) { final = payload; break; }
    }
    if (!alive()) return;
    if (final && targets.includes(final.status)) {
      toast(action === 'start' ? `${label} 模型已就绪，可以在「API 供应商」里添加本地预设使用` : `${label} 模型已停止，显存已释放`);
    } else if (final) {
      toast(`${label} ${action === 'start' ? '启动' : '停止'}未完成：${final.error || statusLabel(final.status)}`);
    } else {
      toast(action === 'start' ? `${label} 启动仍在进行，可稍后点「刷新」查看` : `${label} 停止仍未确认，可稍后点「刷新」查看`);
    }
  } catch (error) {
    if (alive()) toast(`${label} 操作失败：${error.message}`);
  } finally {
    if (request === rt.request) {
      rt.busy = false;
      rt.waiting = null;
      void refreshLocalModel(kind);
    }
  }
}

// ---- 保存 / 读取 ----

export async function saveLocalModel(kind, { silent = false } = {}) {
  const label = KINDS[kind].label;
  const deploy = collect(kind);
  const result = await localPost(kind, '/api/local-deploy', { [kind]: deploy });
  state.localDeploy = result.deploy || {};
  if (!silent) toast(`${label} 配置已保存`);
  return state.localDeploy;
}

async function onSave(kind) {
  const button = field(kind, 'Save');
  button.disabled = true;
  try {
    await saveLocalModel(kind);
  } catch (error) {
    toast(`保存失败：${error.message}`);
  } finally {
    button.disabled = false;
  }
}

function loadDeploy() {
  if (loading) return loading;
  loading = api('/api/local-deploy').then((result) => {
    state.localDeploy = result.deploy || {};
    fillKvmem(state.localDeploy.kvmem);
    fillBasalt(state.localDeploy.basalt);
    fillStrata(state.localDeploy.strata);
    syncKvmemFields();
    loaded = true;
  }).catch((error) => {
    toast(`读取本地模型配置失败：${error.message}`);
    fillKvmem();
    fillBasalt();
    fillStrata();
    syncKvmemFields();
  }).finally(() => { loading = null; });
  return loading;
}

export async function openLocalModels() {
  if (!bound) return;
  if (!loaded) await loadDeploy();
  // 切标签时本函数在面板取消隐藏之前被调用；已加载过就没有 await，ensureResourceMonitor 会看到面板仍隐藏而不启动。
  // 让出一拍，等 switchSettingsTab 把面板显示出来再启动占用轮询。
  await new Promise((resolve) => setTimeout(resolve, 0));
  ensureResourceMonitor();
  void refreshLocalModel('kvmem');
  void refreshLocalModel('basalt');
  void refreshLocalModel('strata');
}

// ---- KVMem：读取当前运行配置 ----

async function captureKvmem() {
  if (captureInFlight) return;
  const managerUrl = field('kvmem', 'ManagerUrl').value.trim() || KVMEM_DEFAULTS.manager_url;
  const installDir = field('kvmem', 'InstallDir').value.trim();
  const button = field('kvmem', 'Capture');
  const hint = field('kvmem', 'CaptureHint');
  captureInFlight = true;
  button.disabled = true;
  hint.textContent = '正在读取运行配置……';
  try {
    let payload;
    try {
      payload = await api('/api/kvmem/capture', { method: 'POST', body: { manager_url: managerUrl, install_dir: installDir } });
    } catch (error) {
      if (error.status !== 409 || !error.payload?.needs_confirm) throw error;
      if (!confirm('KVMem 控制程序未运行。要后台拉起它读取默认参数吗？\n不会启动模型，也不会弹控制台窗口。')) {
        hint.textContent = '';
        return;
      }
      payload = await api('/api/kvmem/capture', { method: 'POST', body: { manager_url: managerUrl, install_dir: installDir, confirm: true } });
    }
    applyCapture(payload);
    hint.textContent = payload.source === 'active' ? '已导入当前运行配置。' : '已导入默认参数，记得填写模型路径。';
  } catch (error) {
    hint.textContent = `读取失败：${error.message}`;
  } finally {
    captureInFlight = false;
    button.disabled = false;
  }
}

function applyCapture(payload) {
  const params = (payload && payload.parameters) || {};
  field('kvmem', 'ModelPath').value = params.Model || '';
  field('kvmem', 'Backend').value = params.Backend || '';
  field('kvmem', 'Gpu').value = params.Gpu ?? '';
  field('kvmem', 'VisionResidency').value = params.VisionResidency === 'resident' ? 'resident' : 'cpu';
  field('kvmem', 'ConfigJson').value = JSON.stringify({ schema_version: 1, parameters: params }, null, 2);
  const gpus = Array.isArray(payload?.gpus) ? payload.gpus : [];
  field('kvmem', 'GpuList').replaceChildren(...gpus.map((gpu) => {
    const option = document.createElement('option');
    option.value = gpu.uuid || '';
    option.label = gpu.name ? `${gpu.name}（${gpu.memory_mib || '?'} MiB）` : '';
    return option;
  }));
  if (!field('kvmem', 'Gpu').value && gpus.length === 1) field('kvmem', 'Gpu').value = gpus[0].uuid || '';
}

// ---- 本机原生选择器（安装目录选文件夹、模型选文件） ----

async function pickPath(kind, targetSuffix, mode, buttonSuffix = '') {
  const input = field(kind, targetSuffix);
  const button = field(kind, buttonSuffix || (mode === 'file' ? 'PickFile' : 'PickDir'));
  button.disabled = true;
  try {
    const result = await api('/api/fs/pick', {
      method: 'POST',
      body: {
        mode: mode === 'file' ? 'file' : 'dir',
        initial: input.value.trim(),
        title: mode === 'file' ? '选择模型文件' : (targetSuffix === 'ModelPath' ? '选择存放模型分片的文件夹' : `选择 ${KINDS[kind].label} 安装目录`),
      },
    });
    if (result.cancelled) return;
    input.value = result.path || '';
    input.dispatchEvent(new Event('input', { bubbles: true }));
  } catch (error) {
    toast(`选择失败：${error.message}`);
  } finally {
    button.disabled = false;
  }
}

export function bindLocalModelsEvents() {
  if (bound || !$('#localModelsPanel')) return;
  bound = true;
  // 设置窗口关闭后占用轮询会自行停掉；再次打开时若仍停在本地模型页，没有切标签动作，需要在这里重新启动。
  const settingsDialog = $('#settingsDialog');
  if (settingsDialog) {
    new MutationObserver(() => { if (settingsDialog.open) ensureResourceMonitor(); })
      .observe(settingsDialog, { attributes: true, attributeFilter: ['open'] });
  }
  for (const kind of Object.keys(KINDS)) {
    field(kind, 'Refresh').addEventListener('click', () => void refreshLocalModel(kind, { quiet: false }));
    field(kind, 'Start').addEventListener('click', () => void runAction(kind, 'start'));
    field(kind, 'Stop').addEventListener('click', () => void runAction(kind, 'stop'));
    field(kind, 'Save').addEventListener('click', () => void onSave(kind));
    field(kind, 'PickDir').addEventListener('click', () => void pickPath(kind, 'InstallDir', 'dir'));
    field(kind, 'PickFile').addEventListener('click', () => void pickPath(kind, 'ModelPath', 'file'));
  }
  field('strata', 'PickModelDir').addEventListener('click', () => void pickPath('strata', 'ModelPath', 'dir', 'PickModelDir'));
  field('strata', 'Port').addEventListener('input', syncStrataFields);
  field('kvmem', 'Capture').addEventListener('click', () => void captureKvmem());
  field('kvmem', 'BaseUrl').addEventListener('input', syncKvmemFields);
  field('basalt', 'Vision').addEventListener('change', syncBasaltFields);
  field('basalt', 'Port').addEventListener('input', syncBasaltFields);
  // 顶部标签：一次只显示一张卡，占用条在标签上方三家共用。
  const tabs = document.querySelectorAll('[data-local-model-tab]');
  const selectTab = (selected) => {
    tabs.forEach((tab) => {
      const on = tab.dataset.localModelTab === selected;
      tab.classList.toggle('active', on);
      tab.setAttribute('aria-selected', String(on));
    });
    for (const kind of Object.keys(KINDS)) {
      const card = document.getElementById(`localModel${kind[0].toUpperCase()}${kind.slice(1)}`);
      if (card) card.hidden = kind !== selected;
    }
  };
  tabs.forEach((tab) => tab.addEventListener('click', () => selectTab(tab.dataset.localModelTab)));
  // 配置一改，旧的状态提示就过期了，等用户点「刷新」或启动时再读。
  fillKvmem();
  fillBasalt();
  fillStrata();
  syncKvmemFields();
  for (const kind of Object.keys(KINDS)) render(kind, { status: 'unknown' });
}
