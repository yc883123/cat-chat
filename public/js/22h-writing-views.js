// The writing desk lives inside each workbench page. The existing editors still own formal prose and three-act projects.
import { effortText } from "./22i-work-effort.js";

export function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

export const actionNames = { trial: "试写第一章", proposal: "故事提案", outline: "故事大纲", directory: "章节目录",
  episodes: "分集大纲", replan: "单集大纲", script: "剧本正文", rewrite: "改稿", review: "审稿" };
export const btn = (cmd, label, value = "", primary = false, disabled = false) =>
  `<button type="button" class="control-button${primary ? " wd-primary" : ""}" data-wd="${cmd}" data-value="${esc(value)}"${disabled ? " disabled" : ""}>${esc(label)}</button>`;
const options = (rows, value) => rows.map(item => {
  const [key, label] = Array.isArray(item) ? item : [item, item];
  return `<option value="${esc(key)}"${value === key ? " selected" : ""}>${esc(label)}</option>`;
}).join("");
const field = (label, name, value = "", attrs = "") => `<label>${esc(label)}<input name="${name}" value="${esc(value)}" ${attrs}></label>`;
const area = (name, value, rows = 4, attrs = "") => `<textarea name="${esc(name)}" rows="${rows}" spellcheck="false" ${attrs}>${esc(value)}</textarea>`;
const pick = (label, name, rows, value) => `<label>${label}<select name="${name}">${options(rows, value)}</select></label>`;
const block = (label, value) => `<details><summary>${esc(label)}</summary><pre>${esc(value)}</pre></details>`;
const generate = (action, label, primary = false) => btn("generate", label, action, primary);
const fields = { title: "标题", summary: "一句话简介", selling: "看点", dilemma: "主角困境", direction: "走向", beat: "章意", hook: "结尾",
  opening: "开场", conflict: "冲突", turn: "转折", ending: "结尾", people: "人物", places: "场景", events: "保留", cuts: "压缩或合并", added: "新增或缺口", refs: "来源章号（逗号分隔）" };
const standalone = ["电影剧本", "单篇故事", "自定义"];
export const current = ep => ep?.versions.find(v => v.id === ep.current)?.scenes || [];
export const full = ep => current(ep).map(s => s.text).join("");
export const unit = (w, i) => w.seconds ? `第 ${i + 1} 集` : w.episodes.length > 1 ? `第 ${i + 1} 幕` : "整稿";
const bookLabels = { prose: "原创小说", original: "原创剧本", adaptation: "小说改编", imported: "已有剧本" };

export function home(prose, kind, draft) {
  const adapt = kind === "adaptation", imported = kind === "imported";
  const example = prose ? "末日最后一天，外卖员收到一单送往昨天的晚餐。" : "失踪十年的证人回到了法庭，却只愿意和被告说话。";
  const formats = ["微短剧", "漫剧", "电视剧", ...standalone];
  return `<div class="wd-home">
    <h2>${prose ? "你想写一个什么故事？" : "你想写一个什么剧本？"}</h2>
    <nav class="wd-tabs">${prose ? btn("mode", "原创小说", "prose") + btn("continue", "续写小说") + btn("import-settings", "导入设定") :
      ["original", "adaptation", "imported"].map(k => btn("mode", bookLabels[k], k)).join("")}</nav>
    <div class="wd-sheet">
      ${adapt ? `<div class="wd-row">${pick("取材自", "from", [["paste", "粘贴或上传 TXT"], ["writer", "织书台"], ["novel", "拆书匠"]], draft.from)}<select name="sourceBook" aria-label="选择来源作品" hidden></select></div>` : ""}
      ${adapt || imported ? `<div data-paste>${area("raw", draft.raw, 7, `aria-label="${imported ? "剧本原稿" : "小说原文"}" placeholder="${imported ? "粘贴已有剧本，保留原排版…" : "粘贴要改编的原文…"}"`)}
        <div class="wd-row">${btn("upload", "上传 TXT")}<input name="file" type="file" accept=".txt,text/plain" hidden>
        ${imported ? `<label class="wd-check"><input type="checkbox" name="whole" ${draft.whole ? "checked" : ""}>保留整稿，不自动分场</label>${btn("parse", "预览分集分场")}` : btn("split", "选择原文章节")}</div></div>
        <div data-source></div>` : ""}
      ${imported ? "" : area("idea", draft.idea, adapt ? 3 : 6, `class="wd-idea" maxlength="60000" aria-label="${adapt ? "改编要求" : "故事创意"}" placeholder="${adapt ? "想保留哪些情节？哪些可以合并或删减？" : "一句话、一个人物、一段剧情都可以…"}"`)}
      <div class="wd-row wd-choices">${prose ? "" : pick("类型", "format", formats, draft.format)}
        ${pick("题材", "genre", [["", "不限"], "悬疑", "都市逆袭", "古装", "科幻", "言情", "奇幻"], draft.genre)}
        ${prose ? pick("文风", "style", [["web", "自由写作"], ["light", "轻松幽默"], ["sus", "悬疑烧脑"], ["realism", "现实主义"], ["romance", "浪漫主义"]], draft.style) :
          `${imported ? "" : field("集数", "count", draft.count || 6, 'type="number" min="1" max="120"')}${field("每集秒数", "seconds", draft.seconds || 120, 'type="number" min="1" max="7200"')}`}
        ${prose ? pick("篇幅", "length", ["不限", "短篇", "中篇", "长篇"], draft.length) + pick("受众", "audience", ["不限", "大众", "男频", "女频"], draft.audience) : ""}
      </div>
      <details><summary>更多设定</summary>${field("作品名（可留空）", "title", draft.title, 'maxlength="120"')}${field("其他要求、避雷", "details", draft.details, 'maxlength="400"')}</details>
    </div>
    <div class="wd-row wd-actions">${imported ? btn("commit-import", "确认导入并编辑", "", true) :
      (prose ? btn("start", "试写第一章", "trial") : "") + btn("start", prose ? "帮我完善创意" : "提炼故事卖点", "proposal", prose) +
      btn("start", prose ? "生成故事大纲" : "生成分集大纲", prose ? "outline" : "episodes", !prose) + btn("start", "保存构思")}</div>
    <div class="wd-row wd-links">${!adapt && !imported ? btn("example", `试试：${example}`, example) : ""}
    ${prose ? btn("start", "手动填写完整设定", "manual") : btn("legacy-import", "导入 TXT 做三幕改编")}</div>
    <section data-recent></section></div>`;
}

export function recent(books, positions, prose) {
  if (!books.length) return "";
  return `<h3>最近创作</h3>${books.slice(0, 5).map(book => {
    const pos = positions(book.id);
    const progress = pos.label || (book.writing_kind && !prose ? `${bookLabels[book.writing_kind]} · ${book.episode_count || 0} 项` : `目录 ${book.chapter_count || 0} 章`);
    return `<div class="wd-recent"><div><strong>${esc(book.title)}</strong><small>${esc(progress)}</small></div>${btn("open", "继续写", book.id)}</div>`;
  }).join("")}`;
}

export function sourcePicker(rows, source) {
  if (!rows.length) return `<p>没有可读取的章节。</p>`;
  return `<div class="wd-row">${field("从第几章", "first", rows[0].i, 'type="number" min="1"')}${field("到第几章", "last", rows.at(-1).i, 'type="number" min="1"')}${btn("range", "选中范围")}</div>
    <div class="wd-source">${rows.map(row => `<div class="wd-row"><label class="wd-check"><input type="checkbox" data-ref="${row.i}" checked>第 ${row.i} 章 · ${esc(row.title)}</label>${source === "novel" ? btn("versions", "选稿件", row.i) : ""}</div>`).join("")}</div>
    ${btn("sources", "核对所选原文")}<div data-snapshot></div>`;
}

export function sourceList(snapshot) {
  return `<strong>${esc(snapshot.title)} · 选中 ${snapshot.rows.length} 章</strong><div class="wd-source">${snapshot.rows.map(row => block(`第 ${row.i} 章 · ${row.title} · ${row.label || row.version}`, row.content)).join("")}</div>`;
}

function proposal(value) {
  return Object.entries(value).map(([k, v]) => `<p><strong>${fields[k] || ""}</strong>　${esc(v)}</p>`).join("");
}

function story(w, prose) {
  const opening = w.opening && !w.opening.registered;
  return `<article class="wd-story"><h3>故事构思</h3><pre>${esc(w.idea)}</pre>
    ${w.source ? `<p>本次使用：《${esc(w.source.title)}》 · 第 ${w.source.ids.join("、")} 章 · ${w.seconds ? `${w.count} 集，每集 ${w.seconds} 秒` : esc(w.format)}</p>${btn("original", "查看取材原文")}<div data-original></div>` : ""}
    ${w.proposal ? `<h3>当前使用的提案</h3>${proposal(w.proposal.value)}` : ""}
    ${w.opening && w.opening.registered ? "<small>已保留的开篇已登记到第 1 章，正文以章节当前版本为准。</small>" : ""}
    ${opening ? block("已保留开篇 · 确认目录后登记为第一章", w.opening.text) : ""}
    <div class="wd-row">${generate("proposal", prose ? "帮我完善创意" : "提炼故事卖点")}
    ${prose ? generate("trial", "试写第一章") + generate("outline", "生成故事大纲", true) + btn("legacy", "人物与世界", "setup") :
      !w.episodes.length ? generate("episodes", w.seconds ? "生成分集大纲" : "生成故事大纲", true) : btn("tab", "查看目录", "plan", true)}</div>
    ${prose ? `<small>大纲会补齐主角目标、冲突、转折和结局，不会运行整套设定。</small>` : ""}</article>`;
}

function proseOutline(w) {
  const next = w.chapters.find(row => !row.read_only && !row.current_version_id);
  const parts = w.outline.parts || [];
  return `<article class="wd-story"><h3>故事大纲 ${w.outline.id ? `· 第 ${w.outline.version} 版` : ""}</h3>
    ${parts.map(part => `<h4>${esc(part.title)}</h4><pre>${esc(part.text)}</pre>`).join("")}
    <div class="wd-row">${generate("outline", w.outline.id ? "另拟故事大纲" : "生成故事大纲", !w.outline.id)}${btn("legacy", "编辑分卷与大纲", "outline")}</div>
    <h3>章节目录</h3>${w.opening && !w.opening.registered ? "<p>第 1 章使用已保留的开篇，正文不重写。</p>" : ""}
    ${w.chapters.map(row => `<details><summary>第 ${row.no} 章　${esc(row.title)} · ${row.len ? `${row.len} 字` : "待写"}</summary>
      <pre>${esc(row.beat)}</pre>${btn("chapter", "打开正文", row.no)}${row.read_only ? "" : btn("beat", "修改章意", row.no)}</details>`).join("")}
    <div class="wd-row">${next ? btn("write", `写第 ${next.no} 章`, next.no, true) : ""}
    ${w.outline.id ? field(w.chapters.length ? "追加章数" : "章数", "directoryCount", 6, 'type="number" min="1" max="50"') + generate("directory", w.chapters.length ? "追加章节目录" : "生成章节目录", !next) : ""}
    ${btn("legacy", "拆章与字数设置", "chapter")}</div>${next ? "<small>正式写章会分别生成正文和章末状态，可能分多次请求。</small>" : ""}</article>`;
}

function episodeEditor(w, ep, scene, tab) {
  if (!ep) return `<div class="wd-story"><h3>还没有目录</h3>${generate("episodes", w.seconds ? "生成分集大纲" : "生成故事大纲", true)}</div>`;
  const i = w.episodes.indexOf(ep), label = unit(w, i), rows = current(ep);
  const noun = w.seconds ? "集" : "幕";
  const actions = `<div class="wd-row">${btn("lock", ep.locked ? "解锁" : `锁定本${noun}`)}${btn("export", `导出本${noun}`, "one", false, !rows.length)}${btn("export", "全剧导出")}</div>`;
  const head = `<h3>${label} · ${esc(ep.title)}</h3><small>本次使用：${ep.refs.length ? `原文第 ${ep.refs.join("、")} 章` : bookLabels[w.kind]}${ep.seconds ? ` · 目标 ${ep.seconds} 秒` : ""}${ep.review ? " · 内容有变化，请复核" : ""}${ep.locked ? " · 已锁定" : ""}</small>`;
  if (tab === "plan") return `<article class="wd-story">${head}
    <fieldset ${ep.locked ? "disabled" : ""}>${field("标题", "epTitle", ep.title, 'maxlength="120"')}
    <label>本集大纲${area("plan", ep.plan, 10)}</label>${w.source ? field("取自原文章号（逗号分隔）", "refs", ep.refs.join(",")) : ""}
    <div class="wd-row">${btn("save-plan", "保存大纲")}${generate("replan", "改这一集的大纲")}${generate("script", rows.length ? "重写这一集" : `写${label}`, true)}</div></fieldset>
    ${actions}<details><summary>调整目录</summary><div class="wd-row">${btn("structure", "后面插入一集", "insert")}${btn("structure", "合并下一集", "merge", false, i + 1 >= w.episodes.length)}${field("移到第几集", "to", i + 1, `type="number" min="1" max="${w.episodes.length}"`)}${btn("structure", "预览调序", "move")}</div></details>
    ${ep.plan_history.length ? `<details><summary>旧版大纲</summary>${ep.plan_history.map(v => block(v.title, v.plan)).join("")}</details>` : ""}</article>`;
  const estimate = Math.ceil(full(ep).replace(/\s/g, "").length / 4);
  const longest = rows.reduce((a, r, k) => r.text.length > (rows[a]?.text.length || 0) ? k : a, 0);
  return `<article class="wd-story">${head}${block("本集大纲", ep.plan || "尚未填写")}${w.people ? block("人物与场景", w.people) : ""}
    ${i ? block("上一集结尾", full(w.episodes[i - 1]).slice(-1200) || "上一集尚无正文") : ""}
    ${rows.length ? `<div class="wd-row">${pick("场次", "scene", rows.map((s, n) => [s.id, `第 ${n + 1} 场 · ${s.text.trim().replace(/^第\s*[\d一二三四五六七八九十]+\s*场\s*/, "").slice(0, 20)}`]), scene?.id)}
      <small>当前第 ${ep.versions.findIndex(v => v.id === ep.current) + 1} 版 · 估时 ${estimate} 秒（按每秒 4 字粗估）${ep.seconds && estimate > ep.seconds ? `，可先精简第 ${longest + 1} 场` : ""}</small></div>` : ""}
    <fieldset ${ep.locked ? "disabled" : ""}>${area("body", scene?.text, 15, 'aria-label="剧本正文" placeholder="在这里写下第一场…"')}
    <div class="wd-row">${btn("save-body", "保存为新版本", "", true)}${btn("assistant", "创作助手", "", false, !scene)}${btn("history", "版本对比", "", false, !rows.length)}${generate("script", rows.length ? "重写本集" : `写${label}`)}</div>
    ${rows.length ? `<details><summary>按光标位置分段</summary>${btn("split-scene", "分成两场")}${btn("structure", "从此处另起一集", "split")}</details>` : ""}</fieldset>${actions}</article>`;
}

export function project(w, prose, tab, ep, scene) {
  const tabs = prose ? [["story", "故事构思"], ["plan", "大纲与目录"], ["draft", "开始写作"]] :
    [["story", "故事与原文"], ["people", "人物与场景"], ["plan", w.seconds ? "分集大纲" : "故事大纲"], ["draft", "编写剧本"]];
  const showList = !prose && ["plan", "draft"].includes(tab) && w.episodes.length;
  const list = showList ? `<details class="wd-toc" open><summary>目录 · ${w.episodes.length} 项</summary>${w.episodes.map((r, i) => btn("episode", `${r.locked ? "🔒 " : ""}${unit(w, i)} · ${r.title}${r.current ? " ✓" : ""}`, r.id, r === ep)).join("")}</details>` : "";
  const content = tab === "story" ? story(w, prose) : tab === "people" ? `<article class="wd-story"><h3>人物与场景</h3>
    ${area("people", w.people, 12, 'aria-label="人物与场景" placeholder="人物关系、场景、已经确定的事实…"')}${btn("save-settings", "保存到作品", "", true)}</article>` : prose ? proseOutline(w) : episodeEditor(w, ep, scene, tab);
  const summary = w.episodes.length ? `${w.format} · 已写 ${w.episodes.filter(r => r.current).length}/${w.episodes.length}` : w.format;
  const info = prose ? `设定第 ${w.setup.version} 版${w.outline.id ? ` · 大纲第 ${w.outline.version} 版` : ""}` : summary;
  return `<div class="wd-project"><div class="wd-row"><h2>${esc(w.title)}</h2><small data-version>${esc(info)}</small></div>
    <nav class="wd-tabs">${tabs.map(([id, label]) => btn("tab", label, id)).join("")}</nav>
    <div data-stale></div><div data-progress></div><div data-candidates></div>
    <div class="wd-split${showList ? " has-toc" : ""}">${list}${content}</div>
    <div class="wd-row">${btn("inspect", "检查目录与引用")}${btn("impact", "查找受影响的位置")}${prose ? btn("legacy", "完整设定与生成参数", "setup") : ""}</div><div data-issues></div>
    <details class="wd-settings"><summary>更多设置</summary>${field("作品名", "title", w.title, 'maxlength="120"')}
    ${field("写作要求", "details", w.details, 'maxlength="2000"')}<label>本次题材建议（以你的要求和已采用稿为先）${area("rules", w.rules, 3)}</label>
    <div class="wd-row">${btn("save-settings", "保存到作品")}${btn("save-rule", "本机另存规则")}${btn("load-rule", "复用规则")}${btn("system", "作品系统提示词")}</div></details></div>`;
}

export function progress(job) {
  if (!job) return "";
  const active = job.status === "running";
  return `<div class="wd-callout" role="status"><strong>${esc(job.label)} · 第 ${job.done + 1}/${job.total} 步${active ? "进行中…" : "未完成"}</strong>
    ${job.covered.length ? `<p>已整理到第 ${job.covered.at(-1)} 章（按批记录）</p>` : ""}
    ${job.plans.length ? block(`前 ${job.plans.length} 集大纲已暂存，查看已有内容`, job.plans.map(r => `${r.no} ${r.title}\n${r.opening}\n${r.ending}`).join("\n\n")) : ""}
    ${active ? btn("cancel", "取消生成") : `<p>${esc(job.error)}</p>${btn("retry", `从第 ${job.done + 1} 步重试`)}${job.partial ? `<details><summary>手动修正这次结果</summary>${area("correction", job.partial, 9)}${btn("correct", job.done + 1 < job.total ? "校验并继续剩余生成" : "校验并存为候选")}</details>` : ""}`}</div>`;
}

export function candidate(row, w) {
  const action = row.action;
  const outdated = String(row.revision) !== String(w.revision);
  const ep = w.episodes.find(e => e.id === row.target);
  const location = row.target ? (ep ? unit(w, w.episodes.indexOf(ep)) : `第 ${row.target} 章`) : "";
  let editor;
  if (["proposal", "directory", "episodes", "replan"].includes(action)) {
    const data = JSON.parse(row.raw);
    const rows = data.episodes || data.chapters || [data];
    editor = rows.map((r, i) => `<details data-structured="${i}" ${!i ? "open" : ""}><summary>${r.no ? `${r.no} · ` : ""}${esc(r.title)}</summary>${Object.entries(fields).map(([k, label]) =>
      k in r && (k !== "refs" || w.source) ? `<label>${label}${area(k, Array.isArray(r[k]) ? r[k].join(",") : r[k], ["title", "refs"].includes(k) ? 1 : 2)}</label>` : "").join("")}</details>`).join("");
  } else if (action === "review") {
    const data = JSON.parse(row.raw);
    editor = `<p>仅检查本次选定的文字。${esc(data.limits)}</p>${data.issues.map((r, i) => `<p><strong>${esc(r.kind)}</strong>　${esc(r.reason)}</p><blockquote>${esc(r.quote)}</blockquote>${btn("locate", "去修改", i, false, outdated)}`).join("") || "未发现可定位的问题"}`;
  } else {
    const old = row.base.slice(...row.range);
    editor = `<div class="${old ? "wd-compare" : ""}">${old ? `<label>原文<pre>${esc(old)}</pre></label>` : ""}<label>候选稿${area("candidate", row.raw, 10)}</label></div>`;
  }
  const accept = { trial: "保留为第一章", directory: w.opening && !w.opening.registered ? "确认目录并登记第一章" : "采用目录", rewrite: "采用修改", script: "采用剧本" };
  return `<section class="wd-card" data-candidate="${esc(row.id)}"><strong>${action === "review" ? "审稿意见" : `待采用 · ${actionNames[action]}`} ${esc(location)}</strong><small>${esc([row.model.model_name, effortText(row)].filter(Boolean).join(" · "))} · 依据作品第 ${row.revision[0]} 版</small>
    ${outdated ? "<p>依据的版本已变化，请对照当前稿重新修改。旧稿不会自动替换。</p>" : ""}${editor}
    ${action === "review" ? "" : `<label>再改一下${area("refine", "", 2, 'placeholder="例如：保留动作，删掉解释…"')}</label>
      <div class="wd-row">${btn("adopt", accept[action] || "采用并继续", "", true, outdated || (action === "trial" && w.chapters?.some(r => r.no === 1)))}${btn("refine", "按要求再改", "", false, outdated)}${btn("draft", "只保存草稿")}</div>`}
    <div class="wd-row">${btn("hide-candidate", "先收起")}${btn("discard", action === "review" ? "关闭意见" : "放弃候选")}</div></section>`;
}

export function assistant(label, selection, whole = false) {
  return `<h3>创作助手</h3><p>${esc(label)} · ${selection ? "只修改选中的文字" : "未选中文字，处理全文"}</p>
    ${whole && !selection ? pick("处理范围", "scope", [["scene", "当前场"], ["episode", "整集"]], "scene") : ""}
    ${selection ? block("查看选区", selection) : ""}<div class="wd-row">${["润色", "扩写", "缩写", "改对白", "增强情绪", "去掉套话"].map(t => btn("instruction", t, t)).join("")}</div>
    ${area("note", "", 4, 'placeholder="说说哪里需要改…" aria-label="修改要求"')}<div class="wd-row">${generate("rewrite", "生成改稿候选", true)}${generate("review", "审查这段文字")}${btn("close", "关闭助手")}</div>`;
}
