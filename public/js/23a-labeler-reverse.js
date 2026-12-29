// Local, foreground editing. A file handle never leaves the browser.
import { $, api, copyText, localFileUrl, onProvidersChanged, randomUuid, state, toast } from './01-core.js';
import { isPywebview, saveLocalFile } from './03-media.js';
import { loadModelCatalog } from './07-models-agents.js';
import { bindWorkEffort, effortText } from './22i-work-effort.js';
import { checkDestination, importImages, directoryEntries, operation, sortImages, textName, writeBeside } from './23b-reverse-files.js';

const SETTINGS = 'naibaLabelerReverse';
const templates = {
  general: '请用中文客观描述参考图中清楚可见的主体、动作、环境、构图、色彩与光线。按画面层次分段，只输出正文，不猜测画外情节。',
  photo: '请以摄影师的视角反推这张照片，描述景别、视角、主体位置、前中后景、光线方向、色温、景深和质感。不要虚构器材型号或拍摄参数。只输出可复用的摄影提示词。',
  style: '请提炼这张图的绘画风格，描述线条、造型、色块、笔触、明暗、材质、透视和画面节奏。结合可见细节，不推断作者身份，只输出绘画提示词。',
};
const pickerAvailable = () => window.isSecureContext && typeof window.showDirectoryPicker === 'function';
const message = e => e?.message || String(e);
const normalized = value => value.replace(/\r\n?/g, '\n');

export function bindReverse({ collectDropFiles, imageExts }) {
  const root = $('#labelerReverse');
  if (!root) return null;
  const el = id => root.querySelector(`#lr${id}`);
  const cmd = name => root.querySelector(`[data-lr="${name}"]`);
  const provider = el('Provider'), model = el('Model'), editor = el('Text'), select = el('Select');
  const show = (name, visible) => { cmd(name).hidden = !visible; };
  const progress = value => { el('Progress').textContent = value; };
  const folderInput = el('Folder');
  const canImport = 'webkitdirectory' in folderInput;
  const uploadLimit = 100 * 1024 * 1024;
  let initialized = false, busy = false, stop = false, importing = false, leaving = false;
  let rows = [], selected = null, preview = null, activeRow = null, modelEpoch = 0;
  let folderName = '', writable = false, effort = 'auto', pasteNo = 0;
  const settings = () => ({ model_key: provider.value, model_name: model.value, reasoning_effort: effort,
    system_prompt: el('System').value, user_request: el('Note').value });
  bindWorkEffort('labeler-reverse', provider, model, {
    read: () => effort, save: value => { effort = value; el('OptionsNote').textContent = '点「保存设置」可记住本页的选择。'; },
  });
  async function loadModels(preferred = '') {
    const token = ++modelEpoch, key = provider.value;
    model.disabled = true;
    model.replaceChildren(new Option(key ? '读取模型中…' : '请选择供应商', ''));
    if (!key) return;
    try {
      const entries = await loadModelCatalog(key);
      if (token !== modelEpoch || key !== provider.value) return;
      const list = entries.map(m => new Option(m.name || m.id || m, m.id || m));
      model.replaceChildren(...list);
      if (preferred && !list.some(o => o.value === preferred)) {
        model.prepend(new Option('原模型不可用，请重新选择', ''));
        model.value = '';
        effort = 'auto';
      } else if (preferred) model.value = preferred;
      if (!list.length) model.append(new Option('请先在设置中检查模型', ''));
      model.disabled = !list.length;
    } catch (e) {
      if (token !== modelEpoch) return;
      model.replaceChildren(new Option('模型目录读取失败', ''));
      el('OptionsNote').textContent = message(e);
    }
    el('SettingsModel').textContent = model.value;
  }
  function providers(choice) {
    const profiles = state.bootstrap?.model_profiles || state.bootstrap?.providers || [];
    provider.replaceChildren(...profiles.map(p => new Option(p.name || p.model_key, p.model_key || `online:${p.id}`)));
    const wanted = choice.model_key || state.bootstrap?.default_model_key;
    if (wanted) provider.value = wanted;
    if (!provider.value) {
      provider.prepend(new Option('请选择供应商', ''));
      provider.value = '';
    }
    void loadModels(choice.model_name || profiles.find(p => p.model_key === provider.value)?.model);
  }
  function activate(active) {
    root.hidden = !active;
    if (!active || initialized) return;
    initialized = true;
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(SETTINGS) || '{}') || {}; } catch { el('OptionsNote').textContent = '无法恢复上次的设置'; }
    el('Settings').open = root.clientWidth > 760;
    el('System').value = saved.system_prompt ?? templates.general;
    el('Note').value = saved.user_request || '';
    effort = saved.reasoning_effort || 'auto';
    providers(saved);
    show('folder', pickerAvailable() || canImport);
    cmd('folder').textContent = pickerAvailable() ? '打开文件夹' : '导入文件夹';
    show('readonly', pickerAvailable() && canImport);
    show('paste', Boolean(navigator.clipboard?.read));
    render();
  }
  onProvidersChanged(() => { if (initialized) providers(settings()); });
  provider.addEventListener('change', () => { effort = 'auto'; void loadModels(); });
  model.addEventListener('change', () => { effort = 'auto'; el('SettingsModel').textContent = model.value; });
  el('Template').addEventListener('change', e => {
    const value = templates[e.target.value];
    e.target.value = '';
    const input = el('System');
    if (!value || (input.value.trim() && input.value !== value && !confirm('用模板替换当前系统提示词？'))) return;
    input.value = value;
  });
  el('EditDialog').addEventListener('close', () => {
    if (el('EditDialog').returnValue !== 'ok') return;
    el('System').value = el('BigSystem').value;
    el('Note').value = el('BigNote').value;
  });

  function matches(row) {
    switch (el('Filter').value) {
      case 'dirty': return row.dirty || Boolean(row.candidate);
      case 'failed': return Boolean(row.failure || row.blocked);
      case 'pending': return !row.text.trim() && !row.dirty;
      default: return true;
    }
  }
  function stateText(row) {
    if (row === activeRow) return '处理中';
    if (row.failure === 'save') return '写入失败 · 草稿保留';
    if (row.failure === 'uncertain') return '结果未确认';
    if (row.failure) return '反推失败';
    if (row.blocked) return '需检查';
    return row.dirty ? '未保存' : row.state;
  }
  function render({ keepFilter = false } = {}) {
    const row = selected;
    if (row && !matches(row) && !keepFilter) el('Filter').value = 'all';
    const visible = rows.filter(matches);
    const nav = visible.indexOf(row);
    select.replaceChildren(...visible.map(item => new Option(
      `${item.index + 1}/${rows.length} · ${item.path} · ${stateText(item)}`, item.id)));
    if (row) select.value = row.id;
    else select.add(new Option(rows.length ? '没有符合条件的图片' : '尚未添加图片', ''));
    select.disabled = !visible.length;
    cmd('prev').disabled = nav <= 0;
    cmd('next').disabled = nav < 0 || nav + 1 >= visible.length;
    if (preview?.id !== row?.id) {
      if (preview) URL.revokeObjectURL(preview.url);
      preview = row ? { id: row.id, url: URL.createObjectURL(row.file) } : null;
      if (preview) el('Image').src = preview.url;
      else el('Image').removeAttribute('src');
      editor.value = row?.text || '';
      editor.scrollTop = row?.scroll || 0;
    } else if (row && normalized(row.text) !== editor.value) editor.value = row.text;
    el('Empty').hidden = Boolean(row);
    el('Image').hidden = !row;
    editor.disabled = !row;
    const hasText = Boolean(row?.text.trim());
    el('State').textContent = row ? [stateText(row), row.used, row.dir ? '' : '仅可另存'].filter(Boolean).join(' · ') : '';
    el('Feedback').textContent = row ? [row.blocked, row.error, row.candidate ? '反推期间有手改，原稿保留。' : ''].filter(Boolean).join('；') : '';
    show('candidate', Boolean(row?.candidate));
    show('save', Boolean(row?.dir) && !row.blocked);
    cmd('save').textContent = row?.failure === 'save' ? '重试保存' : '保存到原图旁';
    cmd('save').disabled = busy || !row?.dirty || !hasText;
    cmd('txt').disabled = cmd('copy').disabled = !hasText;
    cmd('single').disabled = busy || importing || !row;
    cmd('single').textContent = row?.failure === 'generate' || row?.failure === 'uncertain' ? '重试反推' : '反推当前图';
    show('batch', rows.length > 1 && !busy);
    cmd('batch').textContent = writable ? '依次反推并写入' : '批量反推';
    show('zip', rows.length > 1);
    cmd('zip').disabled = !rows.some(r => r.text.trim());
    show('retry', rows.length > 1 && rows.some(r => ['generate', 'uncertain'].includes(r.failure)) && !busy);
    cmd('retry').textContent = '重试反推失败项';
    show('stop', busy && rows.length > 1);
    cmd('stop').disabled = stop;
    show('blank', pickerAvailable() && (writable || !rows.length));
    show('reload', Boolean(row?.dir));
    el('CoverBox').hidden = !writable;
    el('Cover').disabled = busy;
    for (const key of ['images', 'folder', 'readonly', 'blank', 'reload', 'paste', 'clear', 'remove']) cmd(key).disabled = busy || importing;
    if (!row) cmd('remove').disabled = true;
  }
  function jump(next) {
    if (selected) selected.scroll = editor.scrollTop;
    selected = next || null;
    render();
  }
  function move(n) {
    const list = rows.filter(matches);
    const row = list[list.indexOf(selected) + n];
    if (row) jump(row);
  }
  select.addEventListener('change', () => jump(rows.find(r => r.id === select.value)));
  el('Filter').addEventListener('change', () => jump(rows.find(matches)));
  editor.addEventListener('input', () => {
    if (!selected) return;
    selected.text = editor.value;
    selected.revision++;
    selected.dirty = true;
    selected.error = selected.failure = '';
    el('State').textContent = '未保存';
    cmd('copy').disabled = cmd('txt').disabled = !selected.text.trim();
    cmd('save').disabled = busy || !selected.text.trim();
    cmd('zip').disabled = !rows.some(r => r.text.trim());
    if (select.selectedOptions[0]) select.selectedOptions[0].textContent = `${selected.index + 1}/${rows.length} · ${selected.path} · 未保存`;
  });
  function unsaved(list) { return list.some(r => (r.dirty && r.exported !== r.revision) || r.candidate); }
  function abandon(list) { return !list.some(r => r.dirty || r.candidate) || confirm('有未写回的正文或候选稿。继续会丢弃这些内存稿，磁盘文件不变。继续吗？'); }
  function reindex() { rows.forEach((item, i) => { item.index = i; }); }
  async function add(files, { folder = false, grant = null, name = '' } = {}) {
    if (busy || importing || !files.length) return false;
    if (folder && !abandon(rows)) return false;
    importing = true;
    render();
    try {
      const fresh = await importImages(files, imageExts, { folder, writable: Boolean(grant) });
      if (fresh.length + (folder ? 0 : rows.length) > 9999) throw new Error('每次最多添加 9999 张图片');
      if (folder) {
        rows = [];
        folderName = name;
        writable = Boolean(grant);
        el('Cover').checked = false;
      }
      for (const row of fresh) row.id = randomUuid();
      rows.push(...fresh);
      sortImages(rows);
      reindex();
      el('Filter').value = 'all';
      jump(fresh[0]);
      const blocked = fresh.filter(r => r.blocked).length;
      const withText = fresh.filter(r => r.text.trim()).length;
      progress(`已添加 ${fresh.length} 张，已有正文 ${withText} 张${blocked ? `，需检查 ${blocked} 张` : ''}。${grant ? `可写入「${folderName}」` : '本次添加的图片仅可另存或导出。'}`);
      return true;
    } finally { importing = false; render(); }
  }
  async function chooseFolder() {
    if (!pickerAvailable()) { folderInput.click(); return false; }
    const dir = await window.showDirectoryPicker({ mode: 'readwrite' });
    const writable = await dir.queryPermission({ mode: 'readwrite' }) === 'granted';
    if (busy || importing) return false;
    progress('正在读取文件夹及同名 TXT…');
    return add(await directoryEntries(dir), { folder: true, grant: writable ? dir : null, name: dir.name });
  }
  function paste(files) {
    return add(files.map(file => {
      const suffix = file.type === 'image/jpeg' ? 'jpg' : file.type.split('/')[1];
      const name = `粘贴-${Date.now()}-${++pasteNo}.${suffix}`;
      return { file: new File([file], name, { type: file.type }), fullPath: name };
    }));
  }
  function run(fn) {
    Promise.resolve().then(fn).catch(error => { if (error.name !== 'AbortError') progress(message(error)); });
  }
  for (const input of [folderInput, el('Files')]) input.addEventListener('change', () => {
    const files = [...input.files].map(file => ({ file, fullPath: file.webkitRelativePath || file.name }));
    input.value = '';
    run(() => add(files, { folder: input === folderInput }));
  });
  for (const event of ['dragover', 'drop']) root.addEventListener(event, e => {
    if (!e.dataTransfer?.types.includes('Files')) return;
    e.preventDefault(); e.stopPropagation();
    if (event === 'drop' && !busy && !importing) {
      const folder = [...e.dataTransfer.items].some(i => i.webkitGetAsEntry?.()?.isDirectory);
      const files = collectDropFiles(e);
      run(async () => add(await files, { folder }));
    }
  });
  const visible = () => !root.hidden && root.getClientRects().length && !document.querySelector('dialog[open]');
  document.addEventListener('paste', e => {
    if (!visible() || busy || importing || e.clipboardData?.getData('text/plain')) return;
    const files = [...(e.clipboardData?.files || [])].filter(f => f.type.startsWith('image/'));
    if (!files.length) return;
    e.preventDefault(); e.stopPropagation(); run(() => paste(files));
  }, true);
  root.addEventListener('keydown', e => {
    if (!visible() || e.target.closest('input,textarea,select,[contenteditable]')) return;
    if (['ArrowLeft', 'ArrowRight'].includes(e.key)) { e.preventDefault(); move(e.key === 'ArrowLeft' ? -1 : 1); }
  });
  window.addEventListener('beforeunload', e => {
    if (!busy && !unsaved(rows)) return;
    e.preventDefault(); e.returnValue = '';
  });
  window.addEventListener('pagehide', () => { leaving = true; stop = true; });
  window.addEventListener('pageshow', () => { leaving = false; });

  async function download(list, format) {
    const records = list.filter(r => r.text.trim());
    if (!records.length) throw new Error('还没有可导出的正文');
    const seen = new Set();
    const items = records.map(r => {
      const stem = textName(r.path).slice(0, -4);
      let name = stem + '.txt', count = 1;
      while (seen.has(name.toLowerCase())) name = `${stem}-${++count}.txt`;
      seen.add(name.toLowerCase());
      return { name, text: r.text };
    });
    const versions = records.map(r => r.revision);
    const result = await api('/api/labeler/reverse/export', { method: 'POST', body: { format, items } });
    const url = localFileUrl(result.path);
    if (isPywebview()) {
      const mode = saveLocalFile(url, result.suggested_name);
      if (!mode) throw new Error('未能打开另存为');
      progress('已打开另存为，未写入原图文件夹。');
    } else {
      const response = await fetch(url);
      if (!response.ok) throw new Error(`读取导出文件失败（HTTP ${response.status}）`);
      const link = document.createElement('a');
      link.href = URL.createObjectURL(await response.blob());
      link.download = result.suggested_name;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 3000);
      records.forEach((r, n) => { if (versions[n] === r.revision) r.exported = r.revision; });
      progress(`已发起下载，共 ${records.length} 份正文，未写入原图文件夹。`);
    }
  }
  async function predict(row, config) {
    const revision = row.revision;
    if (row.file.size > uploadLimit) throw new Error('图片超过上传大小限制 100 MB');
    if (!row.upload) {
      const body = new FormData();
      body.append('file', row.file, row.file.name);
      const upload = await api('/api/labeler/uploads', { method: 'POST', body });
      if (!upload.path) throw new Error('上传没有返回图片，请重试');
      row.upload = { path: upload.path, name: row.file.name, cache_size: upload.size };
    }
    if (leaving || row.revision !== revision) return false;
    let result;
    try {
      result = await api('/api/labeler/reverse', { method: 'POST', body: { ...config, image_ref: row.upload } });
      if (!result.text?.trim()) throw new Error('没有收到完整结果');
    } catch (error) {
      if (!error.status || error.payload?.uncertain) row.failure = 'uncertain';
      if (error.status === 400) row.upload = null;
      throw error;
    }
    row.used = effortText(result);
    if (row.revision !== revision) { row.candidate = result.text; return false; }
    row.text = result.text;
    row.dirty = true;
    row.revision++;
    row.candidate = '';
    row.error = row.failure = '';
    return true;
  }
  function resetCover() { el('Cover').checked = false; }
  async function process(mode) {
    if (busy || importing) return;
    const override = el('Cover').checked;
    const config = settings();
    const one = mode === 'single' || mode === 'save';
    const list = one ? [selected].filter(Boolean) : rows.filter(r => mode !== 'retry' || ['generate', 'uncertain'].includes(r.failure));
    if (!list.length) return;
    busy = true; stop = false;
    const plan = [];
    try {
      const replace = [], warnings = [];
      const counts = { generate: 0, save: 0, skip: 0, blocked: 0, keep: 0, blank: 0 };
      for (const row of list) {
        let op = operation(row, override);
        if (mode === 'single') op = 'generate';
        if (mode === 'save') op = 'save';
        if (mode === 'retry' && !row.dirty && !row.blocked) op = row.base?.text.trim() && !override ? 'blocked' : 'generate';
        if (mode === 'blank') op = !row.dir || row.blocked ? 'blocked' : row.base ? 'skip' : 'blank';
        const write = Boolean(row.dir) && mode !== 'single' && ['generate', 'save', 'blank'].includes(op);
        if (write) {
          try { await checkDestination(row); }
          catch (error) { row.error = message(error); row.failure = row.dirty ? 'save' : 'file'; op = 'blocked'; }
          if (op !== 'blocked' && row.base?.text.trim()) replace.push(row.path);
        }
        if (op === 'blocked') warnings.push(`${row.path}：${row.blocked || row.error || '请确认覆盖或另存草稿'}`);
        counts[op]++;
        if (['generate', 'save', 'blank'].includes(op)) plan.push({ row, op, write, revision: row.revision });
      }
      if (counts.generate && (!config.model_name || !config.model_key || model.disabled)) {
        el('Settings').open = true;
        throw new Error('请先选择反推模型');
      }
      if (mode === 'single' && (list[0].dirty || list[0].candidate) && !confirm('反推成功后会替换编辑框里的草稿，磁盘文件不变。继续吗？')) return;
      const uncertain = plan.filter(p => p.op === 'generate' && p.row.failure === 'uncertain');
      if (uncertain.length && !confirm(`有 ${uncertain.length} 张上次结果未确认，重试可能再次计费。继续吗？`)) return;
      const writes = plan.filter(p => p.write).length;
      const summary = mode === 'blank' ? `将补建 ${counts.blank} 个空白 TXT，跳过 ${counts.skip} 个已有文件，${counts.blocked} 个需检查。不上传图片，不调用模型。`
        : `共 ${list.length} 张。直接保存草稿 ${counts.save} 张，跳过已有正文 ${counts.skip} 张，保留未导出稿 ${counts.keep} 张，还需反推 ${counts.generate} 张，需检查 ${counts.blocked} 张。`;
      const info = [summary, writes ? `${writes} 份写入「${folderName}」原图旁，其余新结果只放在编辑框。` : '仅在编辑框保留结果，不写回原目录。',
        replace.length ? `确认覆盖 ${replace.length} 份已有 TXT：\n${replace.join('\n')}` : '',
        warnings.length ? warnings.slice(0, 6).join('\n') : ''].filter(Boolean).join('\n');
      if (!plan.length) { progress(info); return; }
      if ((!one || replace.length) && !confirm(info)) { progress('已取消，没有上传或写入。'); return; }
      let done = 0, saved = 0, failed = 0, pending = 0;
      for (const job of plan) {
        if (stop || leaving) break;
        const { row, op, write, revision } = job;
        if (row.revision !== revision) { pending++; continue; }
        activeRow = row;
        progress(`${done + failed + pending + 1}/${plan.length} · ${row.path}`);
        render();
        let saving = op !== 'generate';
        try {
          if (write) await checkDestination(row);
          if (row.revision !== revision || leaving) { pending++; continue; }
          if (op === 'generate' && !await predict(row, config)) { pending++; continue; }
          if (write && !leaving) {
            saving = true;
            await writeBeside(row, override || mode === 'save', { blank: op === 'blank' });
            saved++;
          }
          row.error = row.failure = '';
          done++;
        } catch (e) {
          if (row.failure !== 'uncertain') row.failure = saving ? 'save' : 'generate';
          row.error = row.failure === 'uncertain' ? `结果未确认，重试可能再次计费。${message(e)}` : message(e);
          failed++;
        } finally { activeRow = null; render(); }
      }
      progress(`${stop ? '已停止' : '处理结束'} · 完成 ${done}，${mode === 'blank' ? '新建' : '写入'} ${saved}，跳过 ${counts.skip + counts.keep}，失败 ${failed}，待处理 ${counts.blocked + plan.length - done - failed}。${warnings[0] || ''}`);
    } finally { busy = false; activeRow = null; resetCover(); render(); }
  }

  async function command(name) {
    const row = selected;
    if (name === 'folder') return chooseFolder();
    if (name === 'readonly') return folderInput.click();
    if (name === 'images') return el('Files').click();
    if (name === 'paste') {
      const files = [];
      for (const item of await navigator.clipboard.read()) {
        const type = item.types.find(t => t.startsWith('image/'));
        if (type) files.push(await item.getType(type));
      }
      if (!files.length) throw new Error('剪贴板里没有图片');
      return paste(files);
    }
    if (name === 'expand') {
      el('BigSystem').value = el('System').value; el('BigNote').value = el('Note').value;
      el('EditDialog').returnValue = ''; el('EditDialog').showModal(); return;
    }
    if (name === 'settings') {
      localStorage.setItem(SETTINGS, JSON.stringify(settings()));
      el('OptionsNote').textContent = '已在本机保存模型与提示词设置。'; return;
    }
    if (name === 'zoom') {
      if (!preview) { if (!busy && !importing) el('Files').click(); return; }
      el('ZoomDialog').querySelector('img').src = preview.url;
      el('ZoomDialog').showModal(); return;
    }
    if (name === 'close-zoom') { el('ZoomDialog').close(); return; }
    if (name === 'next' || name === 'prev') return move(name === 'next' ? 1 : -1);
    if (name === 'copy') { await copyText(row.text); toast('已复制正文'); return; }
    if (name === 'txt' || name === 'zip') return download(name === 'txt' ? [row] : rows, name);
    if (name === 'stop') { stop = true; cmd('stop').disabled = true; progress('当前图片处理完后停止。'); return; }
    if (name === 'candidate') {
      if (confirm(`返回稿如下，是否替换编辑框的手改稿？\n\n${row.candidate}`)) {
        row.text = row.candidate; row.candidate = ''; row.revision++; row.dirty = true; render();
      }
      return;
    }
    if (busy || importing) return;
    if (name === 'clear' || name === 'remove') {
      if (!abandon(name === 'clear' ? rows : [row])) return;
      rows = name === 'clear' ? [] : rows.filter(r => r !== row);
      writable = rows.some(r => r.dir);
      resetCover(); reindex(); jump(rows[Math.min(row?.index || 0, rows.length - 1)]); progress(''); return;
    }
    if (name === 'reload') {
      if (!abandon([row])) return;
      const revision = row.revision;
      const entries = [{ file: row.file, handle: row.imageHandle, fullPath: row.file.name, dir: row.dir }];
      try { entries.push({ handle: await row.dir.getFileHandle(row.name), fullPath: row.name, dir: row.dir }); }
      catch (e) { if (e.name !== 'NotFoundError') throw e; }
      const [fresh] = await importImages(entries, imageExts, { folder: true, writable: true });
      if (row.revision !== revision || fresh.blocked) throw new Error('未重新读取，请先检查 TXT 或保存手改稿');
      Object.assign(row, { base: fresh.base, text: fresh.text, dirty: false, state: fresh.state, error: '', failure: '', revision: revision + 1 });
      render(); return;
    }
    if (name === 'blank' && !rows.length && !await chooseFolder()) return;
    if (['blank', 'save', 'single', 'batch', 'retry'].includes(name)) return process(name);
  }
  root.addEventListener('click', e => {
    const button = e.target.closest('[data-lr]');
    if (!button) return;
    root.querySelector('.lr-more').open = false;
    run(() => command(button.dataset.lr));
  });
  return { activate };
}
