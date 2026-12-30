import { $, api, localFileUrl, onProvidersChanged, randomUuid, state, toast } from "./01-core.js";
import { isPywebview, saveLocalFile } from "./03-media.js";
import { composerModelChoice, loadModelCatalog } from "./07-models-agents.js";
import { createBodyDraftSession } from "./22b-body-drafts.js";
import { bindWorkEffort, workEffort } from "./22i-work-effort.js";
import * as view from "./22h-writing-views.js";

const { esc, btn, current } = view;
const request = body => api("/api/writing", { method: "POST", body });
const localKey = (module, id) => `naibaWriting:${module}:${id}`;
function load(key) {
  try { return JSON.parse(localStorage.getItem(key) || "null") || {}; } catch { return {}; }
}
function keep(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); return true; } catch { return false; }
}
export const readPosition = (module, id) => load(localKey(module, id));
const normalized = s => String(s ?? "").replace(/\r\n?/g, "\n");
// Textareas expose UTF-16 offsets and normalize CRLF. The server slices the original Unicode string.
function offset(raw, pos) {
  let units = 0, chars = 0;
  for (const token of raw.matchAll(/\r\n|./gsu)) {
    if (units >= pos) break;
    units += token[0] === "\r\n" ? 1 : token[0].length;
    chars += token[0] === "\r\n" ? 2 : 1;
  }
  return chars;
}
function parseRefs(value) {
  return value.trim() ? value.split(/[,，、\s]+/).map(Number) : [];
}
function download(title, text) {
  if (!text.trim()) throw new Error("还没有可导出的正文");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
  a.download = `${title.replace(/[\\/:*?"<>|]/g, "_")}.txt`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export function bindWriting(module, hooks) {
  const prose = module === "writer";
  const root = $(prose ? "#studioPageWriter" : "#studioPageNovel");
  const desk = $(`#${module}Writing`);
  const back = root.querySelector("[data-writing-desk]");
  const dialog = document.createElement("dialog");
  dialog.className = "wd-drawer";
  root.append(dialog);
  desk.innerHTML = `<div class="wd-shell"><div class="wd-model"><select name="provider" aria-label="创作供应商"></select><select name="model" aria-label="创作模型"></select></div>
    <p class="wd-status" role="status"></p><div class="wd-content"></div></div>`;
  const find = selector => desk.querySelector(selector);
  const field = name => {
    if (root.dataset.writing === "project" && name === "title") return find('.wd-settings [name="title"]');
    if (name === "people") return find('.wd-story [name="people"]');
    return find(`[name="${name}"]`);
  };
  const val = name => {
    const value = field(name)?.value || "";
    return name === "raw" && uploaded && normalized(uploaded) === value ? uploaded : value;
  };
  const content = find(".wd-content");
  const status = message => { find(".wd-status").textContent = message; };
  let kind = prose ? "prose" : "original", active = false, busy = false, epoch = 0, poll = 0, modelEpoch = 0;
  let bookId = "", work = null, tab = "story", target = "", sceneId = "", focusCandidate = "";
  let sourceRows = [], snapshot = null, sourceEpoch = 0, pendingCreate = null, modelPromise, uploaded = null;
  let draft = null, base = null, drawerRange = null, lastFocus = null, selectedModel = null;
  const drafts = createBodyDraftSession({ onStatus: (s, row) => {
    if (row.bookId !== bookId || row.sourceId !== base?.sourceId) return;
    if (s === "error") status("本机暂存失败，请复制文字或保存到作品再离开。");
    if (s === "saved") status("本机已暂存，尚未保存到作品");
  } });
  const pos = () => readPosition(module, bookId);
  const remember = patch => bookId && keep(localKey(module, bookId), { ...pos(), ...patch });
  const ep = () => work?.episodes.find(r => r.id === target);
  const scene = () => current(ep()).find(s => s.id === sceneId);
  const candidate = () => work?.candidates.find(r => r.id === focusCandidate);
  const homeKey = () => localKey(module, `home:${kind}`);
  const draftHome = () => Object.fromEntries([...content.querySelectorAll("[name]")].filter(el => el.type !== "file")
    .map(el => [el.name, el.type === "checkbox" ? el.checked : el.name === "raw" ? val("raw") : el.value]));
  const send = (op, data = {}) => request({ module, op, book_id: bookId, revision: work?.revision, request_key: randomUuid(), ...data });
  const read = (op, data = {}) => request({ module, op, book_id: bookId, revision: work?.revision, ...data });
  bindWorkEffort(module, field("provider"), field("model"));
  const model = () => ({ model_key: val("provider"), model_name: val("model"),
    reasoning_effort: workEffort(module, val("provider"), val("model")) });
  const isCurrent = token => token === epoch && active;

  function report(error) {
    const message = error.message || String(error);
    if (!desk.hidden) status(message);
    if (dialog.open) dialog.querySelector("[role=status]").textContent = message;
    toast(message);
  }
  async function exclusive(fn) {
    if (busy) return;
    busy = true;
    const token = epoch;
    try { await fn(); } catch (error) { if (token === epoch || active) report(error); }
    finally { busy = false; }
  }
  async function fillModels(choice) {
    const token = ++modelEpoch;
    const provider = field("provider"), select = field("model");
    const providers = state.bootstrap?.model_profiles || state.bootstrap?.providers || [];
    const key = choice?.model_key || $("#modelSelect")?.value || state.bootstrap?.default_model_key;
    provider.replaceChildren(...providers.map(p => new Option(p.name || p.model_key, p.model_key || `online:${p.id}`)));
    if (key) provider.value = key;
    if (!provider.value || !key) {
      provider.prepend(new Option("请选择供应商", ""));
      provider.value = "";
    }
    select.replaceChildren(new Option(provider.value ? "正在读取模型…" : "请选择模型", ""));
    if (!provider.value) return;
    let rows;
    try { rows = await loadModelCatalog(key); }
    catch { rows = [providers.find(p => p.model_key === key)?.model].filter(Boolean); }
    if (token !== modelEpoch || provider.value !== key) return;
    const ids = [...new Set((rows || []).map(r => typeof r === "string" ? r : r.id || r.model || r.name).filter(Boolean))];
    select.replaceChildren(new Option("请选择模型", ""), ...ids.map(id => new Option(id, id)));
    const wanted = choice ? choice.model_name : composerModelChoice() || providers.find(p => p.model_key === key)?.model;
    select.value = ids.includes(wanted) ? wanted : "";
  }
  onProvidersChanged(() => { if (active && !desk.hidden) modelPromise = fillModels(model()); });
  function chooseModel() {
    const saved = work?.models?.[tab === "draft" ? "script" : tab === "plan" ? "episodes" : "proposal"];
    modelPromise = fillModels(selectedModel || saved || Object.values(work?.models || {}).at(-1));
  }
  async function requireModel() {
    await modelPromise;
    if (!val("model") || !val("provider")) {
      desk.scrollTop = 0;
      field(val("provider") ? "model" : "provider").focus();
      throw new Error("请先在上方选择可用的模型");
    }
    return model();
  }

  function mode(value) {
    clearTimeout(poll);
    epoch++;
    sourceEpoch++;
    if (dialog.open) dialog.close();
    desk.hidden = value === "legacy";
    root.dataset.writing = value;
    back.hidden = !(prose && desk.hidden && bookId);
    back.textContent = "构思与目录";
    base = draft = null;
    status("");
    return epoch;
  }
  async function home(next = kind, resumeId = "") {
    const start = epoch;
    if (hooks.blocked() || !await drafts.flush() || !await hooks.preserve() || !isCurrent(start)) return;
    const token = mode("home");
    bookId = "";
    kind = next;
    work = selectedModel = snapshot = pendingCreate = null;
    sourceRows = [];
    const data = load(homeKey());
    uploaded = data.raw || null;
    content.innerHTML = view.home(prose, kind, data);
    // 升级后只展示一次首页，不把这次自动展示当成用户主动点了「新写一部」。
    keep(localKey(module, "landing"), { home: !resumeId, kind, homeSeen: true });
    find(`[data-wd=mode][data-value="${kind}"]`)?.setAttribute("aria-pressed", "true");
    if (Object.keys(data).length) status("已恢复本机草稿");
    formatChanged();
    chooseModel();
    desk.scrollTop = 0;
    if (kind === "adaptation") void sourceMode(data.sourceBook).catch(report);
    const list = await api(`/api/${module}/books`);
    if (!isCurrent(token)) return;
    const books = list.books || [];
    const last = resumeId ? books.findIndex(book => book.id === resumeId) : -1;
    if (last > 0) books.unshift(...books.splice(last, 1));
    find("[data-recent]").innerHTML = view.recent(books, id => readPosition(module, id), prose);
  }
  function formatChanged() {
    const single = ["电影剧本", "单篇故事", "自定义"].includes(val("format"));
    for (const name of ["count", "seconds"]) if (field(name)) field(name).closest("label").hidden = single;
    const outline = find('[data-wd="start"][data-value="episodes"]');
    if (outline) outline.textContent = single ? "生成故事大纲" : "生成分集大纲";
  }
  async function sourceMode(previous) {
    const token = ++sourceEpoch, from = val("from");
    const select = field("sourceBook");
    sourceRows = [];
    snapshot = null;
    find("[data-source]").replaceChildren();
    select.hidden = from === "paste";
    find("[data-paste]").hidden = !select.hidden;
    if (select.hidden) return;
    const { books } = await api(`/api/${from}/books`);
    if (token !== sourceEpoch) return;
    select.replaceChildren(new Option("选择作品", ""), ...books.filter(b => b.chapter_count).map(b => new Option(b.title, b.id)));
    if (previous) { select.value = previous; if (select.value) await sourceBook(); }
  }
  async function sourceBook() {
    const token = ++sourceEpoch, id = val("sourceBook"), from = val("from");
    snapshot = null;
    sourceRows = [];
    find("[data-source]").replaceChildren();
    if (!id) return;
    const { chapters } = await api(`/api/${from}/books/${encodeURIComponent(id)}`);
    if (token !== sourceEpoch) return;
    sourceRows = chapters.map(r => ({ ...r, i: r.no ?? r.i }));
    find("[data-source]").innerHTML = view.sourcePicker(sourceRows, from);
  }
  async function getSource() {
    const token = sourceEpoch, from = val("from");
    const ids = [...content.querySelectorAll("[data-ref]:checked")].map(el => Number(el.dataset.ref));
    const manuscripts = Object.fromEntries([...content.querySelectorAll("[data-manuscript]")].map(el => [el.dataset.manuscript, el.value]));
    const source = { module: from, book_id: from === "paste" ? "" : val("sourceBook"), ids, manuscripts,
      text: from === "paste" ? val("raw") : undefined };
    if (!ids.length) throw new Error("请先选择原文章节");
    const data = await read("source", { source });
    if (token !== sourceEpoch) return;
    find("[data-snapshot]").innerHTML = view.sourceList(data);
    snapshot = { source, fingerprint: data.fingerprint };
  }
  async function start(action) {
    const token = epoch;
    if (action && action !== "manual") selectedModel = await requireModel();
    if (!isCurrent(token)) return;
    if (kind === "adaptation") {
      if (!snapshot) await getSource();
      if (!snapshot || !isCurrent(token)) return;
      const ids = snapshot.source.ids;
      const format = field("seconds").closest("label").hidden ? val("format") : `${val("count")} 集，每集 ${val("seconds")} 秒`;
      if (!confirm(`使用第 ${ids.join("、")} 章，共 ${ids.length} 章，改成${format}。\n${val("idea")}\n确认取材？原著不会被修改。`)) return;
    }
    if (kind === "imported" && !find("[data-parts]")) { await parseScript(); return; }
    if (action === "outline" && !confirm("根据创意补齐主角目标、主要冲突、转折和结局，生成一卷故事大纲。继续吗？")) return;
    const details = [val("length"), val("audience"), val("details")].filter(v => v && v !== "不限").join("；");
    const body = { kind, title: val("title"), idea: val("idea"), genre: val("genre"), style: val("style"), details,
      format: val("format"), count: Number(val("count") || 6), seconds: Number(val("seconds") || 120),
      manual: action === "manual", ...(kind === "adaptation" ? snapshot : {}),
      ...(kind === "imported" ? { raw: val("raw"), whole: field("whole").checked } : {}) };
    const payload = JSON.stringify(body);
    if (pendingCreate?.payload !== payload) {
      const stored = load(homeKey());
      pendingCreate = { payload, key: stored.creationKey || randomUuid() };
      keep(homeKey(), { ...draftHome(), creationKey: pendingCreate.key });
    }
    const id = (await send("create", { ...body, request_key: pendingCreate.key })).book_id;
    if (!isCurrent(token)) return;
    if (JSON.stringify(draftHome()) === initialDraft) keep(homeKey(), {});
    await hooks.open(id);
    if (bookId !== id || !active || !work) return;
    if (action === "manual") return legacy("setup");
    if (action) await generate(action, {}, true);
  }
  async function parseScript() {
    const token = sourceEpoch;
    const { parts } = await read("preview_script", { raw: val("raw"), whole: field("whole").checked });
    if (token !== sourceEpoch) return;
    find("[data-source]").innerHTML = `<div data-parts class="wd-source">${parts.map(p => `<p>${esc(p.title)} · ${p.scenes} 场</p>`).join("")}</div>`;
    status("请核对分段，识别不准可以勾选保留整稿。再点确认导入即可编辑。");
  }

  function savePosition() {
    if (!active || !bookId || desk.hidden) return;
    const label = prose ? (tab === "plan" ? `大纲 · 已规划 ${work?.chapters?.length || 0} 章` : "故事构思") :
      ep() ? `${view.unit(work, work.episodes.indexOf(ep()))} · ${ep().title} · 已写 ${work.episodes.filter(r => r.current).length}/${work.episodes.length}` : "故事与原文";
    remember({ desk: true, tab, target, scene: sceneId, label, top: desk.scrollTop, bodyTop: field("body")?.scrollTop || 0 });
  }
  function legacy(stage, no) {
    mode("legacy");
    remember({ desk: false, stage, no, label: no ? `第 ${no} 章` : "完整设定与大纲" });
    return hooks.legacy?.(stage, no);
  }
  async function opened(book, same = false) {
    const wasLegacy = desk.hidden && bookId === book.id;
    const changed = bookId !== book.id;
    bookId = book.id;
    keep(localKey(module, "landing"), { home: false, homeSeen: true });
    const saved = pos();
    if (changed) {
      work = null;
      focusCandidate = "";
      if (!pendingCreate) selectedModel = null;
      pendingCreate = null;
    }
    if ((!book.writing_kind && (!prose || saved.desk !== true)) || (prose && (saved.desk === false || (same && wasLegacy)))) {
      mode("legacy");
      return;
    }
    const token = mode("project");
    tab = saved.tab || (book.writing_kind === "imported" ? "draft" : "story");
    target = saved.target || "";
    sceneId = saved.scene || "";
    content.textContent = "正在读取稿件…";
    await reload(token, saved);
    if (!isCurrent(token)) return;
    chooseModel();
    if (work?.source && work.source.module !== "paste") void checkSource(token);
  }
  async function checkSource(token) {
    try {
      const result = await read("check_source");
      if (isCurrent(token) && result.changed && find("[data-stale]")) {
        find("[data-stale]").innerHTML = `原作已更新，当前仍使用原快照。${btn("refresh-source", "重新取材", result.fingerprint)}`;
      }
    } catch {
      if (isCurrent(token)) status("无法核对原作，仍保留取材时的正文。");
    }
  }
  async function reload(token = epoch, saved = null) {
    const result = await read("get");
    if (!isCurrent(token) || result.book_id !== bookId) return;
    work = result;
    if (!ep() && work.episodes.length) {
      if (target && saved && !prose) { tab = "plan"; status("原来的集已不在目录中，请重新选择。"); }
      target = work.episodes[0].id;
    }
    await render(saved);
  }
  async function render(saved = null) {
    const token = epoch;
    if (!work || !isCurrent(token) || desk.hidden) return;
    if (!scene()) {
      if (sceneId && saved && !prose) { tab = "plan"; status("原场次已改变，请从目录重新打开。"); }
      sceneId = current(ep())[0]?.id || "";
    }
    content.innerHTML = view.project(work, prose, tab, ep(), scene());
    find(`[data-wd=tab][data-value="${tab}"]`)?.setAttribute("aria-pressed", "true");
    if (find(".wd-toc") && root.dataset.wbSize === "narrow") find(".wd-toc").open = false;
    base = draft = null;
    if (field("body")) {
      const body = field("body");
      const sourceId = `${target}:${sceneId}`;
      base = { module: "script", bookId, chapterNo: 1, sourceId, baseRevision: ep().current, baseContent: scene()?.text || "" };
      body.value = base.baseContent;
      const baseline = base;
      const recovered = await drafts.read(baseline).catch(() => { status("无法读取本机草稿"); return null; });
      if (token !== epoch || base !== baseline) return;
      if (!draft && recovered && recovered.content !== normalized(base.baseContent)) {
        if (!ep().locked && recovered.baseRevision === base.baseRevision && recovered.baseContent === base.baseContent) {
          draft = recovered;
          body.value = draft.content;
          status("已恢复本机草稿，保存后才会写入作品。");
        } else {
          const diff = document.createElement("details");
          diff.open = true;
          diff.innerHTML = `<summary>当前稿已变化，请先对照本机草稿</summary><pre>${esc(recovered.content)}</pre>${btn("restore", "取回到编辑框", "", false, ep().locked)}`;
          body.before(diff);
        }
      }
      body.scrollTop = saved?.bodyTop || 0;
    }
    recoverForm("settings");
    if (ep() && tab === "plan") recoverForm(`plan:${target}`);
    renderResults();
    desk.scrollTop = saved?.top || 0;
    savePosition();
  }
  // Local edits never choose a version. A changed server baseline opens a comparison, not a replacement.
  function scratchFields(key) {
    const selector = key === "settings" ? '.wd-settings [name], .wd-story [name="people"]'
      : key.startsWith("plan:") ? '.wd-story [name="epTitle"], .wd-story [name="plan"], .wd-story [name="refs"]'
        : '[data-candidate] textarea';
    return [...content.querySelectorAll(selector)].map(input => [input, `${input.closest('[data-structured]')?.dataset.structured || 0}:${input.name}`]);
  }
  function scratchRevision(key) {
    if (key.startsWith("candidate:")) return String(candidate()?.draft_revision || 0);
    return String(work.revision);
  }
  function stashForm(input) {
    const key = input.closest("[data-candidate]") ? `candidate:${focusCandidate}`
      : ["plan", "epTitle", "refs"].includes(input.name) ? `plan:${target}`
        : input.closest(".wd-settings") || input.name === "people" ? "settings" : "";
    if (!key) return;
    const slot = localKey(module, `${bookId}:${key}`);
    const before = load(slot);
    const values = { ...before.values, ...Object.fromEntries(scratchFields(key).map(([node, name]) => [name, node.value])) };
    const ok = keep(slot, { values, revision: scratchRevision(key), saved: randomUuid() });
    status(ok ? "本机已暂存，尚未保存到作品" : "本机暂存失败，请先保存或复制文字");
  }
  function recoverForm(key) {
    const fields = scratchFields(key);
    if (!fields.length) return;
    const saved = load(localKey(module, `${bookId}:${key}`));
    if (!saved.values) return;
    const differences = fields.filter(([node, name]) => name in saved.values && node.value !== saved.values[name]);
    if (!differences.length) return;
    if (saved.revision === scratchRevision(key)) {
      for (const [node, name] of differences) node.value = saved.values[name];
      status("已恢复本机草稿，保存后才会写入作品。");
    } else {
      const panel = document.createElement("details");
      panel.open = true;
      panel.innerHTML = `<summary>已保存版本有变化，以下是本机草稿，未覆盖当前稿</summary>${differences.map(([node, name]) => `<pre>${esc(node.closest('label')?.firstChild?.textContent || '')}：${esc(saved.values[name])}</pre>`).join("")}`;
      differences[0][0].closest(".wd-card,.wd-story,.wd-settings").prepend(panel);
    }
  }
  function renderResults() {
    if (!find("[data-progress]")) return;
    find("[data-progress]").innerHTML = view.progress(work.job);
    const pending = work.candidates.filter(c => !c.discarded && !c.adopted);
    const row = pending.find(r => r.id === focusCandidate) || (focusCandidate !== "hide" && pending.at(-1));
    if (row) focusCandidate = row.id;
    const select = pending.length ? `<div class="wd-row"><small>待查看 ${pending.length} 份</small>${pending.map((c, i) => btn("candidate", `${i + 1} · ${view.actionNames[c.action]}`, c.id, row === c)).join("")}</div>` : "";
    find("[data-candidates]").innerHTML = select + (row ? view.candidate(row, work) : "");
    if (row && field("candidate")) field("candidate").value = row.raw;
    if (row) recoverForm(`candidate:${row.id}`);
    clearTimeout(poll);
    if (work.job?.status === "running") watch(epoch);
  }
  function watch(token) {
    poll = setTimeout(async () => {
      if (!isCurrent(token)) return;
      try {
        const { job } = await read("progress");
        if (!isCurrent(token)) return;
        if (job?.status === "running") {
          find("[data-progress]").innerHTML = view.progress(job);
          watch(token);
        } else {
          focusCandidate = "";
          await reload(token);
          if (isCurrent(token)) status(job ? "本次生成未完成" : "待采用，当前稿未改变");
        }
      } catch (error) { if (isCurrent(token)) { status(`读取进度失败，正在重连：${error.message}`); watch(token); } }
    }, 1100);
  }

  async function generate(action, options = {}, fromHome = false) {
    const token = epoch;
    if (action === "outline" && !fromHome && !work.proposal && !confirm("会根据已保存的创意和设定补齐主角目标、冲突、转折和结局，生成一卷大纲。继续吗？")) return;
    const choice = await requireModel();
    const args = { ...choice, action, count: Number(val("directoryCount") || 6), ...options };
    if (["replan", "script"].includes(action) && !args.target) args.target = target;
    if (action === "replan" && !args.note) {
      args.note = prompt("希望这一集怎么改？");
      if (!args.note) return;
    }
    if (work.job && work.job.status !== "running" && !confirm("另开一次生成将结束上次的重试进度，已采用稿不变。继续吗？")) return;
    if (work.source || action === "episodes") {
      const preview = await read("preview", args);
      if (!isCurrent(token)) return;
      if (preview.total > 1 && !confirm(`预计分 ${preview.total} 次请求${preview.batches ? `，其中 ${preview.batches} 次整理原文` : ""}。中断可从未完成的一步重试。继续吗？`)) return;
    }
    if (!isCurrent(token)) return;
    await mutate("generate", args);
  }
  async function mutate(op, data = {}, next = null) {
    const token = epoch;
    const savedId = bookId;
    const editing = op === "body" ? draft : null;
    const editKey = data.candidate ? `candidate:${data.candidate}` : op === "plan" ? `plan:${target}` : op === "settings" ? "settings" : "";
    const scratch = editKey && load(localKey(module, `${savedId}:${editKey}`));
    if (data.candidate) data.candidate_revision = candidate()?.draft_revision || 0;
    const result = await send(op, data);
    if (editKey && op !== "generate" && scratch.saved && scratch.saved === load(localKey(module, `${savedId}:${editKey}`)).saved) {
      keep(localKey(module, `${savedId}:${editKey}`), {});
    }
    if (!isCurrent(token)) return;
    if (editing) await drafts.remove(editing);
    if (!isCurrent(token)) return;
    if (next) next();
    if (["generate", "retry", "correct"].includes(op)) focusCandidate = "";
    if (desk.hidden) {
      mode("project");
      tab = "story";
      chooseModel();
    }
    await reload(epoch);
    if (result.ok && !work?.job && !draft) status(["generate", "retry", "correct"].includes(op) ? "待采用，当前稿未改变" : "已保存到作品");
  }
  function rawCandidate() {
    const row = candidate();
    const fields = content.querySelectorAll("[data-structured]");
    if (!fields.length) return val("candidate") === normalized(row.raw) ? row.raw : val("candidate");
    const data = JSON.parse(row.raw);
    for (const item of fields) {
      const part = (data.episodes || data.chapters || [data])[Number(item.dataset.structured)];
      for (const el of item.querySelectorAll("textarea")) part[el.name] = el.name === "refs" ? parseRefs(el.value) : el.value;
    }
    return JSON.stringify(data);
  }
  async function adopt() {
    const row = candidate(), raw = rawCandidate();
    if (row.action === "replan" && ep()?.current && !confirm("这集已有正文，只改大纲，正文保留并标记待复核。继续吗？")) return;
    if (row.action === "trial" && work.opening && !confirm("保留这份新开篇用于规划？原试稿仍保存在作品中。")) return;
    if (row.action === "rewrite" && prose && hooks.dirty()) throw new Error("正文还有未保存的修改，请先核对当前稿");
    if (!prose && ["rewrite", "script"].includes(row.action) && draft) throw new Error("本机还有未保存的修改，请先保存或撤回");
    const id = bookId;
    await mutate("adopt", { candidate: row.id, raw }, () => {
      focusCandidate = "hide";
      if (["outline", "directory", "episodes", "replan"].includes(row.action)) tab = "plan";
      if (row.action === "proposal" || row.action === "trial") tab = "story";
      if (["script", "rewrite"].includes(row.action) && !prose) tab = "draft";
      if (row.target) { target = row.target; sceneId = row.scene; }
    });
    if (prose && id === bookId && row.action === "rewrite") await legacy("draft", Number(row.target));
  }
  function openDrawer(html) {
    lastFocus = document.activeElement;
    dialog.innerHTML = `<button class="control-button wd-x" type="button" data-wd="close" aria-label="关闭">×</button>${html}<p role="status"></p>`;
    dialog.showModal();
  }
  function selectedText(input, raw, label, id, sceneKey) {
    if (normalized(raw) !== input.value) throw new Error("请先保存手改的正文，再让助手修改");
    const a = input.selectionStart, b = input.selectionEnd;
    drawerRange = { input, a, b, top: input.scrollTop, target: id, scene: sceneKey, label,
      range: a === b ? [0, Array.from(raw).length] : [offset(raw, a), offset(raw, b)] };
    openDrawer(view.assistant(label, input.value.slice(a, b), !prose && current(ep()).length > 1));
    bindWorkEffort(module, field("provider"), field("model"), { anchor: dialog.querySelector("h3"), observe: false });
  }
  async function openAssistant() {
    if (prose) {
      const { chapter, input, dirty } = hooks.chapter();
      if (!chapter?.content || dirty) throw new Error("请先保存本章正文，再使用创作助手");
      const token = epoch;
      const data = await read("get");
      if (!isCurrent(token) || hooks.chapter().chapter !== chapter) return;
      if (data.chapters.find(c => c.no === chapter.no)?.current_version_id !== chapter.current_version_id) throw new Error("本章已有新版本，请先刷新");
      work = data;
      selectedModel = hooks.model();
      chooseModel();
      await modelPromise;
      if (!isCurrent(token) || hooks.chapter().chapter !== chapter) return;
      selectedText(input, chapter.content, `第 ${chapter.no} 章`, String(chapter.no), "");
    } else {
      const i = work.episodes.indexOf(ep());
      selectedText(field("body"), scene().text, `${view.unit(work, i)} · 第 ${current(ep()).indexOf(scene()) + 1} 场`, target, sceneId);
    }
  }
  async function history() {
    const token = epoch;
    const chapter = prose && hooks.chapter().chapter;
    if (prose && (!chapter || hooks.dirty())) throw new Error("请先选择章节并保存手改内容");
    const versions = prose ? (await read("history", { no: chapter.no })).versions : ep().versions;
    if (!isCurrent(token)) return;
    const id = prose ? chapter.current_version_id : ep().current;
    const raw = prose ? chapter.content : view.full(ep());
    const old = versions.map((v, i) => v.id === id ? "" : `<details><summary>第 ${v.version || i + 1} 版 · ${esc(new Date(v.updated_at).toLocaleString())}</summary>
      <pre>${esc(prose ? v.content : v.scenes.map(s => s.text).join(""))}</pre>${btn("select-version", "使用这一版", v.id)}</details>`).join("");
    openDrawer(`<h3>版本对比</h3><strong>当前使用 · 第 ${versions.findIndex(v => v.id === id) + 1} 版</strong><pre>${esc(raw)}</pre>${old || "尚无其他版本"}`);
  }
  async function inspect(check) {
    const needle = check ? "" : prompt("输入角色名、地名或伏笔关键词。只查找，不自动改稿。");
    if (needle === null) return;
    const token = epoch;
    const { issues } = await read("inspect", { needle });
    if (!isCurrent(token)) return;
    find("[data-issues]").innerHTML = issues.map(r => `<p>${r.no ? `第 ${r.no} ${prose ? "章" : "项"} · ` : ""}${esc(r.reason)} ${btn("issue", "去修改", `${r.target}:${r.scene || ""}`)}</p>`).join("") || "所选范围未发现匹配项";
  }
  async function structure(operation) {
    const data = { target, operation, to: Number(val("to")), scene: sceneId };
    if (operation === "split") data.offset = offset(scene().text, field("body").selectionStart);
    if (operation === "insert") { data.title = prompt("新标题"); if (!data.title) return; }
    const token = epoch;
    const { impact } = await send("restructure", data);
    if (!isCurrent(token)) return;
    const lines = impact.affected.map(r => `第 ${r.no} 项 ${r.title}（${r.versions} 版正文）${r.plan ? `\n${r.plan}` : ""}`);
    if (confirm(`${impact.merged ? `把《${impact.merged}》的场次接到本集，保留原版本。\n` : ""}调整后的目录：\n${lines.join("\n")}\n确认调整？`)) await mutate("restructure", { ...data, confirm: true });
  }
  async function locate(i) {
    const row = candidate(), issue = JSON.parse(row.raw).issues[i];
    const a = normalized(Array.from(row.base).slice(0, issue.offset).join("")).length;
    focusCandidate = "hide";
    if (prose) await legacy("draft", Number(row.target));
    else { target = row.target; sceneId = row.scene; tab = "draft"; await render(); }
    const input = prose ? hooks.chapter().input : field("body");
    if (input.value !== normalized(row.base)) throw new Error("原文已变化，请重新核对");
    input.focus();
    input.setSelectionRange(a, a + normalized(issue.quote).length);
  }

  let initialDraft = "";
  async function command(cmd, value, el) {
    const token = epoch;
    switch (cmd) {
      case "mode": return home(value);
      case "open": return hooks.open(value);
      case "continue": return $("#writerNovelContinueBtn").click();
      case "legacy-import": return $("#novelImportBtn").click();
      case "import-settings": return hooks.settings();
      case "example":
        if (val("idea")) return status("输入框里已有文字，示例不会覆盖它。");
        field("idea").value = value;
        field("idea").dispatchEvent(new Event("input", { bubbles: true }));
        return;
      case "start": case "commit-import": initialDraft = JSON.stringify(draftHome()); return start(value);
      case "upload": return field("file").click();
      case "parse": return parseScript();
      case "split": {
        const s = sourceEpoch;
        const result = await read("split", { raw: val("raw") });
        if (s !== sourceEpoch) return;
        sourceRows = result.rows;
        find("[data-source]").innerHTML = view.sourcePicker(sourceRows, "paste");
        return;
      }
      case "range":
        for (const input of content.querySelectorAll("[data-ref]")) input.checked = Number(input.dataset.ref) >= Number(val("first")) && Number(input.dataset.ref) <= Number(val("last"));
        snapshot = null;
        return getSource();
      case "versions": {
        const s = sourceEpoch;
        const chapter = await api(`/api/novel/books/${encodeURIComponent(val("sourceBook"))}/chapters/${Number(value)}`);
        if (s !== sourceEpoch) return;
        const select = document.createElement("select");
        select.dataset.manuscript = value;
        select.setAttribute("aria-label", `第 ${value} 章稿件`);
        select.replaceChildren(...chapter.manuscripts.map(r => new Option(r.label || r.id, r.id)));
        select.value = chapter.base_manuscript_id;
        el.replaceWith(select);
        return;
      }
      case "sources": return getSource();
      case "tab":
        if (prose && value === "draft" && !work.chapters.length) {
          tab = "plan";
          status(work.outline.id ? "先生成并确认章节目录，再选择要写的章。" : "先采用大纲并确认章节目录，或者在故事构思里试写第一章。");
          return render();
        }
        if (prose && value === "draft") return legacy("draft", work.chapters.find(c => !c.current_version_id)?.no || work.chapters.at(-1)?.no);
        tab = value;
        focusCandidate = "hide";
        return render();
      case "episode": target = value; sceneId = ""; focusCandidate = "hide"; return render();
      case "legacy": return legacy(value);
      case "chapter": return legacy("draft", Number(value));
      case "write": {
        const choice = await requireModel();
        if (!isCurrent(token)) return;
        const id = bookId;
        await legacy("draft", Number(value));
        if (id === bookId && active) await hooks.write(Number(value), choice, work.rules, work.details);
        return;
      }
      case "beat": {
        const row = work.chapters.find(c => c.no === Number(value));
        const beat = prompt("修改本章简述", row.beat);
        if (beat == null) return;
        await api(`/api/writer/books/${bookId}/chapters/${row.no}/meta`, { method: "PATCH", body: { beat, revision: work.revision[0] } });
        return reload(token);
      }
      case "original": {
        const { source } = await read("original");
        if (isCurrent(token)) find("[data-original]").innerHTML = view.sourceList(source);
        return;
      }
      case "refresh-source":
        if (confirm("按原范围重新取材？保留已有剧本，相关集标为待复核。")) return mutate("refresh_source", { fingerprint: value });
        return;
      case "generate": {
        if (dialog.open && drawerRange) {
          const note = dialog.querySelector("[name=note]").value;
          if (value === "rewrite" && !note.trim()) throw new Error("请先说明要怎么改");
          if (/跨[章集]|第[\d一二三四五六七八九十]+[、，和至到-]第?[\d一二三四五六七八九十]+[章集]/.test(note)) throw new Error("这里只改当前范围，请用「查找受影响的位置」核对其他章或集。");
          const whole = dialog.querySelector('[name="scope"]')?.value === "episode";
          const args = { note, target: drawerRange.target, scene: whole ? "" : drawerRange.scene, range: whole ? null : drawerRange.range };
          dialog.close();
          return generate(value, args);
        }
        if (value === "script" && draft) throw new Error("请先保存手改正文");
        return generate(value);
      }
      case "candidate": focusCandidate = value; return renderResults();
      case "hide-candidate": focusCandidate = "hide"; return renderResults();
      case "draft": return mutate("draft", { candidate: focusCandidate, raw: rawCandidate() }, () => { focusCandidate = "hide"; });
      case "refine": {
        const row = candidate();
        if (!val("refine").trim()) throw new Error("请说明要怎么改");
        return generate(row.action, { note: val("refine"), candidate: row.id, raw: rawCandidate(), count: row.count,
          range: row.range, target: row.target, scene: row.scene });
      }
      case "adopt": return adopt();
      case "discard": return mutate("discard", { candidate: focusCandidate }, () => { focusCandidate = "hide"; });
      case "retry": case "cancel": case "correct": return mutate(cmd, { key: work.job.key, raw: val("correction") });
      case "save-plan":
        if (ep().current && !confirm("已有正文将保留并标为待复核。仅修改大纲？")) return;
        return mutate("plan", { target, title: val("epTitle"), plan: val("plan"), refs: parseRefs(val("refs")) });
      case "save-body": return mutate("body", { target, scene: sceneId, raw: val("body") });
      case "restore": field("body").value = el.previousElementSibling.textContent; field("body").dispatchEvent(new Event("input", { bubbles: true })); return;
      case "structure": case "split-scene":
        if (draft) throw new Error("请先保存手改正文");
        if (cmd === "structure") return structure(value);
        return mutate("split_scene", { target, scene: sceneId, offset: offset(scene().text, field("body").selectionStart) });
      case "lock": return mutate("lock", { target });
      case "export": {
        const rows = value ? [ep()] : work.episodes;
        if (rows.some(r => !r.current) && !confirm("有些集尚无正文，只导出已保存的部分？")) return;
        const out = await send("export", { target: value ? target : "", local_file: isPywebview() });
        if (!isCurrent(token)) return;
        if (out.path) return saveLocalFile(localFileUrl(out.path), out.filename);
        return download(out.filename.replace(/\.txt$/, ""), out.text);
      }
      case "system": return $(`#${module}SystemPromptBtn`).click();
      case "save-settings": return mutate("settings", { title: val("title"), rules: val("rules"), details: val("details"), people: field("people") ? val("people") : work.people });
      case "save-rule": {
        const name = prompt("规则名称", work.genre);
        const key = localKey(module, "rules");
        if (name && !keep(key, { ...load(key), [name]: val("rules") })) throw new Error("本机存储失败");
        return;
      }
      case "load-rule": {
        const rules = load(localKey(module, "rules"));
        const names = Object.keys(rules);
        if (!names.length) throw new Error("还没有另存的规则");
        const name = prompt(`输入规则名：${names.join("、")}`, names[0]);
        if (Object.hasOwn(rules, name)) field("rules").value = rules[name];
        return;
      }
      case "assistant": return openAssistant();
      case "history": return history();
      case "select-version":
        dialog.close();
        if (prose) return hooks.select(value);
        return mutate("select", { target, version: value });
      case "inspect": case "impact": return inspect(cmd === "inspect");
      case "issue": {
        const [id, sceneKey] = value.split(":");
        if (prose) return ["setup", "outline"].includes(id) ? legacy(id) : legacy("draft", Number(id));
        target = id; sceneId = sceneKey; tab = sceneKey ? "draft" : "plan"; return render();
      }
      case "locate": return locate(Number(value));
      case "instruction": dialog.querySelector("[name=note]").value = value; return;
      case "close": dialog.close();
    }
  }

  dialog.addEventListener("close", () => {
    if (drawerRange) {
      const { input, a, b, top } = drawerRange;
      if (input.isConnected) { input.focus({ preventScroll: true }); input.setSelectionRange(a, b); input.scrollTop = top; }
      drawerRange = null;
    } else lastFocus?.focus({ preventScroll: true });
  });
  root.addEventListener("click", e => {
    const el = e.target.closest("[data-wd]");
    if (el) void exclusive(() => command(el.dataset.wd, el.dataset.value || "", el));
  });
  root.querySelector("[data-writing-books]").addEventListener("click", () => $(`#${module}BooksBtn`).click());
  root.querySelector("[data-writing-new]").addEventListener("click", () => void exclusive(() => home()));
  back.addEventListener("click", () => void exclusive(async () => {
    if (!await hooks.preserve()) return;
    remember({ desk: true });
    await opened(hooks.book());
  }));
  desk.addEventListener("input", e => {
    const name = e.target.name;
    if (root.dataset.writing === "home") {
      if (["raw", "whole"].includes(name)) { sourceEpoch++; snapshot = null; find("[data-source]")?.replaceChildren(); }
      if (e.target.matches("[data-ref],[data-manuscript]")) { sourceEpoch++; snapshot = null; find("[data-snapshot]")?.replaceChildren(); }
      status(keep(homeKey(), draftHome()) ? "本机已暂存" : "暂存失败，请先保存构思");
    } else if (name === "body" && base) draft = drafts.capture(base, e.target.value);
    else if (bookId && work) stashForm(e.target);
  });
  desk.addEventListener("change", async e => {
    const el = e.target;
    try {
      if (el.name === "provider") { modelPromise = fillModels({ model_key: val("provider"), model_name: "" }); await modelPromise; }
      if (["provider", "model"].includes(el.name)) selectedModel = model();
      if (el.name === "from") await sourceMode();
      if (el.name === "sourceBook") await sourceBook();
      if (el.name === "format") formatChanged();
      if (el.name === "scene") { sceneId = el.value; await render(); }
      if (el.name === "file" && el.files[0]) {
        const token = epoch;
        const bytes = await el.files[0].arrayBuffer();
        let raw;
        try { raw = new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
        catch { raw = new TextDecoder("gb18030").decode(bytes); }
        if (!isCurrent(token)) return;
        uploaded = raw;
        field("raw").value = raw;
        field("raw").dispatchEvent(new Event("input", { bubbles: true }));
        el.value = "";
        await command(kind === "imported" ? "parse" : "split");
      }
    } catch (error) { report(error); }
  });
  desk.addEventListener("scroll", savePosition, true);
  window.addEventListener("pagehide", savePosition);
  return {
    opened, home, owns: id => id === bookId,
    legacy: () => { bookId = ""; mode("legacy"); },
    leave() { savePosition(); active = false; epoch++; sourceEpoch++; clearTimeout(poll); if (dialog.open) dialog.close(); },
    enter(lastBookId, staged = false) {
      active = true;
      if (staged) { mode("legacy"); return true; }
      const landing = load(localKey(module, "landing"));
      if (landing.home || !lastBookId || !landing.homeSeen) {
        void home(landing.kind || kind, landing.home ? "" : lastBookId).catch(report);
        return true;
      }
      return false;
    },
    record(stage, no, label, scroll = {}) {
      if (bookId && active && desk.hidden) remember({ desk: false, stage, no, label, ...scroll });
    },
  };
}
