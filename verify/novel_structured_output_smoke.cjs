// 拆书匠结构化输出（JSON）前端冒烟：开关、任务模式冻结、业务校验与修正后采用。
//
// 覆盖：
// - 开关只在要素/大纲/剧本出现，分镜不出现；点击后马上生效并带入下一次提交；
// - 提交体 output_mode=json；任务卡片按冻结模式展示；
// - TXT 完成但 schema 不合格：原始结果保留、逐字段问题可见、直接保存按钮隐藏；
// - 「修正后采用」带出原文，修正稿走 /apply 且保存成功；
// - 「重新生成」入口存在；手机 375px 无横向溢出、无脚本异常。
//
// 全部走路由注入，只连 127.0.0.1 隔离实例（默认 verify/_serve_tmp.py 的 8799），
// 不读真实书、不调真实模型。
// 运行：
//   .venv\Scripts\python.exe verify\_serve_tmp.py
//   node verify\novel_structured_output_smoke.cjs
const { chromium } = require('playwright');

const BASE = process.env.NAIBA_SMOKE_BASE || 'http://127.0.0.1:8799';
const BOOK_ID = 'book-20261202-abcdefabcdef';
const TASK_ID = 'st-smoke-json-1';
const VALID_JSON = JSON.stringify({
  characters: [{ name: '沈砚', identity: '书生', traits: ['谨慎'], actions: '夜探老宅' }],
  scenes: [{ name: '老宅书房', chapters: '第1章', function: '揭示线索' }],
  props: [{ name: '无名信', chapters: '第1章', function: '推动调查' }],
});
const INVALID_JSON = '{"characters":[{"name":"沈砚"}],"scenes":[],"props":[]}';

const CHAPTERS = [
  { i: 1, title: '第1章 雨夜来客', len: 4860, manuscript_count: 1, adapted_count: 0,
    base_manuscript_id: 'ms-aaaaaaaaaaa1', base_kind: 'original', base_kind_label: '原文' },
  { i: 2, title: '第2章 灯下密信', len: 5120, manuscript_count: 1, adapted_count: 0,
    base_manuscript_id: 'ms-aaaaaaaaaaa2', base_kind: 'original', base_kind_label: '原文' },
];

function bookPayload(elements) {
  return {
    id: BOOK_ID, title: '长夜灯', revision: elements ? 2 : 1, chapter_count: 2,
    created_at: 1750000000000, updated_at: 1750000100000,
    source: { name: '长夜灯.txt', encoding: 'utf-8', bytes: 12000, split_level: 'heading',
      split_level_label: '按章节标题识别', max_len: 6000, total_len: 14382 },
    global_system_prompt: '', global_system_prompt_revision: 0,
    elements: elements || { characters: [], scenes: [], props: [], raw: '', version: 0 },
    elements_versions: elements ? [{
      id: 'el-000000000001', version: 1, raw: '## 人物\n· 沈砚｜身份：书生｜性格：谨慎｜本批行为：夜探老宅',
      updated_at: 1750000500000, task_id: TASK_ID, chapter_ids: [1],
      manuscripts: [{ chapter_no: 1, manuscript_id: 'ms-aaaaaaaaaaa1' }],
      output_mode: 'json', schema_version: 1,
    }] : [],
    outline: '', outline_versions: [], outline_task_id: '', outline_updated_at: 0,
    summaries: {}, script: [], script_versions: [], script_version: 0,
  };
}

let failures = [];
let pageRef = null;

function check(name, ok, detail = '') {
  if (ok) {
    console.log(`PASS ${name}`);
    return;
  }
  failures.push(`${name}${detail ? `：${detail}` : ''}`);
  console.log(`FAIL ${name}${detail ? `：${detail}` : ''}`);
  void pageRef;
}

async function main() {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  const state = {
    generated: false,
    elements: null,
    stageBody: null,
    applyBody: null,
    previewBody: null,
    validateCalls: 0,
  };

  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  pageRef = page;
  const errors = [];
  page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`));
  page.on('console', (message) => {
    if (message.type() !== 'error') return;
    const url = message.location()?.url || '';
    if (url.includes('/api/providers/models')) return;
    errors.push(`console.error: ${message.text()}${url ? ` @ ${url}` : ''}`);
  });
  await page.addInitScript(() => {
    localStorage.setItem('naibaOnboardingDismissed', '1');
    localStorage.removeItem('naibaNovelOutputMode');
    window.__novelErrors = [];
    window.addEventListener('error', (event) => {
      window.__novelErrors.push({
        message: event.message,
        file: String(event.filename || '').split('/').pop(),
        line: event.lineno,
      });
    });
  });

  const taskDetail = () => ({
    id: TASK_ID,
    status: state.generated ? 'done' : 'queued',
    title: '《长夜灯》· 要素',
    created_at: 1750000200000, updated_at: 1750000300000,
    module: 'novel', origin_label: '拆书匠',
    input: {
      module: 'novel', title: '《长夜灯》· 要素', content: '生成要素',
      model_key: 'online:probe-te', model_name: 'probe-default',
      novel: {
        book_id: BOOK_ID, stage: 'elements', chapter_ids: [1],
        output_mode: 'json', schema_version: 1,
        sources: { chapters: [], continues_outline: false },
      },
    },
    result: state.generated ? INVALID_JSON : '',
    result_partial: '',
    result_artifact: state.generated
      ? { schema_version: 1, status: 'final', chars: INVALID_JSON.length, segments: 1 }
      : { schema_version: 1, status: 'partial', chars: 0, segments: 0 },
    logical_generation_id: TASK_ID,
    output_contract_version: 1,
    result_issue: '', error: '', usage: {},
  });
  const taskSlim = () => {
    const detail = taskDetail();
    return {
      id: detail.id, status: detail.status, title: detail.title,
      created_at: detail.created_at, updated_at: detail.updated_at,
      module: 'novel', origin_label: '拆书匠',
      result: '', result_partial: '', error: '', usage: {},
      result_artifact: detail.result_artifact,
      output_contract_version: 1, logical_generation_id: TASK_ID,
      novel: { book_id: BOOK_ID, stage: 'elements', chapter_ids: [1],
        output_mode: 'json', schema_version: 1 },
    };
  };
  const budget = (overrides = {}) => ({
    chars: 4200, total_source_chars: 4200, used_chars: 4200, dropped_chars: 0,
    estimated_tokens: 2100, estimate_note: 'token 为估算值，不等于实际用量',
    context_window: 0, context_known: false, output_reserve: 4096,
    available_tokens: 0, fits: null, suggestions: [], warnings: [],
    body_limit: 3000, max_chapters: 6, chapter_count: 1, kg_entities: 0,
    system_chars: 0, overhead_chars: 0,
    chapters: [{ i: 1, title: '第1章 雨夜来客', manuscript_id: 'ms-aaaaaaaaaaa1',
      manuscript_label: '原文', manuscript_kind: 'original',
      total_chars: 4200, used_chars: 4200, dropped_chars: 0 }],
    ...overrides,
  });

  await page.route('**/api/providers/models', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({ models: [{ id: 'probe-default', name: 'probe-default' }] }),
  }));

  await page.route('**/api/novel/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    const json = (body, status = 200) => route.fulfill({
      status, contentType: 'application/json', body: JSON.stringify(body),
    });
    if (path === '/api/novel/books' && method === 'GET') {
      return json({ books: [{ id: BOOK_ID, title: '长夜灯', revision: 1,
        chapter_count: 2, created_at: 1750000000000, updated_at: 1750000100000 }], corrupt: [] });
    }
    if (path === `/api/novel/books/${BOOK_ID}` && method === 'GET') {
      return json({ book: bookPayload(state.elements), chapters: CHAPTERS, broken: [],
        location: 'X:/smoke/book' });
    }
    if (path === '/api/novel/location') {
      return json({ data_dir: 'X:/smoke/data', novel_root: 'X:/smoke/data/studio/novel',
        can_open_folder: true, export_note: '导出由浏览器发起下载。' });
    }
    const chapterMatch = path.match(new RegExp(`^/api/novel/books/${BOOK_ID}/chapters/(\\d+)$`));
    if (chapterMatch && method === 'GET') {
      const no = Number(chapterMatch[1]);
      const manuscriptId = `ms-aaaaaaaaaaa${no}`;
      return json({
        chapter: { i: no, title: CHAPTERS[no - 1]?.title || `第${no}章` },
        i: no, title: CHAPTERS[no - 1]?.title || `第${no}章`,
        content: `第${no}章正文，用于逐章选稿。`, content_manuscript_id: manuscriptId,
        manuscripts: [{ id: manuscriptId, chapter_no: no, kind: 'original', kind_label: '原文',
          no: 0, label: '原文', len: 16, created_at: 1750000000000, broken: false }],
      });
    }
    if (path === '/api/novel/stage/preview' && method === 'POST') {
      state.previewBody = JSON.parse(request.postData() || '{}');
      return json({
        stage: state.previewBody.stage,
        output_mode: state.previewBody.output_mode || 'text',
        schema_version: state.previewBody.output_mode === 'json' ? 1 : 0,
        budget: budget(), warnings: [],
        chapters: budget().chapters,
        sources: { chapters: [], elements_version: 0, outline_version: 0,
          elements_label: '', outline_label: '', uses_outline: false,
          uses_characters: false, has_summaries: false },
        limits: { body_chars: 3000, max_chapters: 6 },
      });
    }
    if (path === '/api/novel/stage' && method === 'POST') {
      state.stageBody = JSON.parse(request.postData() || '{}');
      state.generated = true;
      return json({
        task: taskSlim(), warnings: [], budget: budget(),
        sources: { chapters: [], elements_version: 0, outline_version: 0 },
        output_mode: state.stageBody.output_mode || 'text', book_revision: 1,
      }, 201);
    }
    if (path === `/api/novel/books/${BOOK_ID}/validate-content` && method === 'POST') {
      state.validateCalls += 1;
      const body = JSON.parse(request.postData() || '{}');
      const draft = String(body.draft || '');
      if (draft && draft.trim().startsWith('{') && draft.includes('"traits"')) {
        return json({ valid: true, output_mode: 'json', schema_version: 1,
          issues: [], counts: { characters: 1, scenes: 1, props: 1 }, raw_chars: draft.length,
          canonical_chars: 120, corrected: true });
      }
      return json({ valid: false, output_mode: 'json', schema_version: 1,
        issues: [
          { path: 'characters[0].identity', code: 'missing', message: '缺少必填字段' },
          { path: 'characters[0].traits', code: 'missing', message: '缺少必填数组' },
          { path: 'characters[0].actions', code: 'missing', message: '缺少必填字段' },
        ], raw_chars: INVALID_JSON.length });
    }
    if (path === `/api/novel/books/${BOOK_ID}/apply` && method === 'POST') {
      state.applyBody = JSON.parse(request.postData() || '{}');
      state.elements = { characters: ['沈砚｜身份：书生｜性格：谨慎｜本批行为：夜探老宅'],
        scenes: [], props: [], raw: '## 人物\n· 沈砚｜身份：书生｜性格：谨慎｜本批行为：夜探老宅',
        version: 1, task_id: TASK_ID };
      return json({ book: bookPayload(state.elements), corrected: true });
    }
    return route.fallback();
  });

  await page.route('**/api/studio/tasks**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const json = (body, status = 200) => route.fulfill({
      status, contentType: 'application/json', body: JSON.stringify(body),
    });
    if (path === '/api/studio/tasks' && request.method() === 'GET') {
      return json({ tasks: state.generated ? [taskSlim()] : [] });
    }
    if (path === `/api/studio/tasks/${TASK_ID}` && request.method() === 'GET') {
      return json({ task: taskDetail() });
    }
    if (path === `/api/studio/tasks/${TASK_ID}/events`) {
      return json({ events: [], count: 0, after: 0, last_seq: 0, terminal: true,
        terminal_seq: 0, status: state.generated ? 'done' : 'queued' });
    }
    if (path === `/api/studio/tasks/${TASK_ID}/artifact`) {
      return json({ task_id: TASK_ID, text: INVALID_JSON,
        artifact: { schema_version: 1, status: 'final', chars: INVALID_JSON.length } });
    }
    return route.fallback();
  });

  const openBook = async () => {
    await page.evaluate((bookId) => {
      window.dispatchEvent(new CustomEvent('naiba-open-domain', {
        detail: { domain: 'novel', bookId },
      }));
    }, BOOK_ID);
    await page.waitForSelector('#studioPageNovel:not([hidden])', { timeout: 10000 });
  };

  await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded' });
  await page.locator('#studioPages [data-studio-page="novel"]').click();
  await page.waitForSelector('#studioPageNovel', { timeout: 10000 });
  await openBook();
  await page.locator('#novelStages [data-novel-stage="elements"]').click();

  // 开关只在结构化阶段出现。
  await page.waitForSelector('#novelOutputModeRow:not([hidden])', { timeout: 10000 });
  const toggle = page.locator('#novelJsonOutput');
  check('要素阶段出现 JSON 开关', await toggle.isVisible());
  check('默认是自由文本', (await toggle.getAttribute('aria-checked')) === 'false');
  await page.locator('#novelStages [data-novel-stage="storyboard"]').click();
  check('分镜阶段不出现 JSON 开关',
    await page.locator('[data-novel-control="novelOutputModeRow"]').last().isHidden());
  await page.locator('#novelStages [data-novel-stage="elements"]').click();

  // 勾选章节 + 等模型目录，再开 JSON 并生成。
  await page.locator('[data-novel-pick="1"]').first().check();
  await page.waitForFunction(() => {
    const select = document.querySelector('#novelStageModel');
    return select && select.options.length && select.value;
  }, { timeout: 10000 });
  await toggle.click();
  check('点击后开关为选中', (await toggle.getAttribute('aria-checked')) === 'true');
  await page.waitForFunction(() => {
    const button = document.querySelector('#novelStageGenerate');
    return button && !button.disabled;
  }, { timeout: 10000 });
  await page.locator('#novelStageGenerate').click();
  await page.waitForSelector('#novelStageReview:not([hidden])', { timeout: 10000 });

  check('提交体冻结 output_mode=json', state.stageBody?.output_mode === 'json',
    JSON.stringify(state.stageBody || null).slice(0, 160));
  check('预检也按 JSON 模式请求', state.previewBody?.output_mode === 'json');
  const note = await page.locator('#novelStageTaskNote').textContent();
  check('任务卡片标明结构化模式', String(note || '').includes('结构化输出（JSON）'));
  const issues = await page.locator('#novelStageReviewIssues li').count();
  check('逐字段问题可见', issues === 3, `实际 ${issues} 条`);
  check('校验未通过时隐藏直接保存', await page.locator('#novelStageApply').isHidden());
  check('提供重新生成入口', await page.locator('#novelStageReviewRegenerate').isVisible());

  // 修正后采用：带出原始 JSON，改完仍走服务端校验与 apply。
  await page.locator('#novelStageReviewEdit').click();
  const editor = page.locator('#novelStageReviewText');
  await page.waitForSelector('#novelStageReviewText:not([hidden])', { timeout: 5000 });
  check('修正框带出原始 TXT', (await editor.inputValue()) === INVALID_JSON);
  await editor.fill(VALID_JSON);
  await page.locator('#novelStageReviewSave').click();
  await page.waitForFunction(() => {
    const toast = document.querySelector('#toast');
    return toast && String(toast.textContent || '').includes('已保存到作品');
  }, { timeout: 10000 });
  check('修正稿按原任务写回', state.applyBody?.task_id === TASK_ID);
  check('修正稿正文随保存提交', state.applyBody?.text === VALID_JSON);
  check('写回成功后状态说明已保存',
    String(await page.locator('#novelSaveState').textContent() || '').includes('已保存'));

  // 手机：开关与校验面板可读，无横向溢出。
  await page.setViewportSize({ width: 375, height: 812 });
  await page.waitForTimeout(300);
  const geometry = await page.evaluate(() => {
    const row = document.querySelector('#novelOutputModeRow:not([hidden])');
    const panel = document.querySelector('#novelStagePanel');
    return {
      rowRight: row ? row.getBoundingClientRect().right : 0,
      panelRight: panel ? panel.getBoundingClientRect().right : 0,
      width: window.innerWidth,
    };
  });
  check('手机 375px 开关行不溢出', geometry.rowRight <= geometry.width + 1,
    JSON.stringify(geometry));
  check('手机 375px 面板不超出视口', geometry.panelRight <= geometry.width + 1,
    JSON.stringify(geometry));

  const pageErrors = await page.evaluate(() => window.__novelErrors || []);
  check('无页面脚本错误', errors.length === 0 && pageErrors.length === 0,
    [...errors, ...pageErrors.map((row) => `${row.file}:${row.line} ${row.message}`)].join(' | '));

  await context.close();
  await browser.close();
  if (failures.length) {
    console.error(`\n${failures.length} 项失败：`);
    failures.forEach((row) => console.error(` - ${row}`));
    process.exit(1);
  }
  console.log('\n全部通过');
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
