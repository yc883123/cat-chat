// 仅配合 _serve_local_models.py：配置在隔离实例保存、读回；模型启停全部由浏览器拦截。
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const BASE = process.env.NAIBA_SMOKE_BASE;
const OUTPUT = process.env.NAIBA_SMOKE_OUTPUT;
const INSTALL = process.env.NAIBA_SMOKE_INSTALL;
const STRATA_INSTALL = process.env.NAIBA_SMOKE_STRATA_INSTALL;
const STRATA_MODEL = process.env.NAIBA_SMOKE_STRATA_MODEL;
const PREFIX = { basalt: '#lmBasalt', kvmem: '#lmKvmem' };
const STOPPED = { status: 'stopped', managed: false, external: false };
const READY = { status: 'ready', managed: true, external: false };

(async () => {
  assert(BASE && OUTPUT && INSTALL && STRATA_INSTALL && STRATA_MODEL
    && ['127.0.0.1', 'localhost', '[::1]'].includes(new URL(BASE).hostname), '请使用本机隔离夹具运行');
  const deployUrl = new URL('/api/local-deploy', BASE).href;
  const kvmemInstall = path.resolve(OUTPUT, 'kvmem-fixture');
  const kvmemModel = path.resolve(OUTPUT, 'fixture.gguf');
  const browser = await chromium.launch();
  const errors = [];
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: 'block' });
    const states = { basalt: STOPPED, kvmem: STOPPED };
    const actions = [];
    const rejectedSaves = [];

    // 首次导航前就接管启停，包括旧供应商路径。只应收到明确点击的停止请求。
    await context.route(url => /\/(basalt|kvmem|strata)\/(start|stop)\/?$/.test(url.pathname), route => {
      const endpoint = new URL(route.request().url()).pathname;
      actions.push(endpoint);
      const stop = endpoint.match(/^\/api\/(basalt|kvmem)\/stop$/);
      if (!stop) return route.fulfill({ status: 409, json: { error: `不应请求 ${endpoint}` } });
      states[stop[1]] = STOPPED;
      return route.fulfill({ json: { ok: true, accepted: true, status: 'stopped' } });
    });
    await context.route(url => /\/(basalt|kvmem)\/status$/.test(url.pathname), route => {
      const kind = new URL(route.request().url()).pathname.split('/').at(-2);
      return route.fulfill({ json: { ok: true, ...states[kind] } });
    });

    const page = await context.newPage();
    await page.addInitScript(() => localStorage.setItem('naibaOnboardingDismissed', '1'));
    page.on('pageerror', (error) => errors.push(String(error)));
    page.on('console', (message) => {
      if (message.type() !== 'error') return;
      const url = message.location().url;
      if (url.endsWith('/favicon.ico') && /^Failed to load resource:.*404\b/.test(message.text())) return;
      if (rejectedSaves.length && url === deployUrl && /^Failed to load resource:.*400\b/.test(message.text())) return;
      errors.push(`${message.text()} ${url}`);
    });

    const nav = page.locator('.settings-nav button[data-settings-tab="localmodels"]');
    async function openConsole() {
      await page.locator('#openSettings').click();
      // 已停在本地模型页时只重开弹窗，不能靠重点击分类或手动刷新掩盖旧状态。
      if (!(await page.locator('#localModelsPanel').isVisible())) await nav.click();
      await page.locator('#localModelsPanel').waitFor();
    }
    async function clickForPost(selector, url) {
      const [response] = await Promise.all([
        page.waitForResponse(res => res.url() === url && res.request().method() === 'POST'),
        page.locator(selector).click(),
      ]);
      return response;
    }
    async function saveAndRead(selector, label) {
      const response = await clickForPost(selector, deployUrl);
      assert.equal(response.status(), 200, `${label} 保存配置`);
      await page.locator('#toast.show', { hasText: `${label} 配置已保存` }).waitFor();
      const saved = await context.request.get(deployUrl);
      assert(saved.ok(), `${label} 读回配置`);
      return saved.json();
    }
    async function checkControls(kind, status, enabled) {
      const id = PREFIX[kind];
      // 两张卡在打开设置时就应取回状态，包括未选中的那张。
      await page.locator(`${id}Dot[data-status="${status}"]`).waitFor({ state: 'attached' });
      if (status === 'ready') assert.match(await page.locator(`${id}Text`).textContent(), /运行中/);
      if (status === 'stopped') assert.match(await page.locator(`${id}Text`).textContent(), /未启动/);
      for (const action of ['Start', 'Stop']) {
        assert.equal(await page.locator(id + action).isEnabled(), action === enabled, `${kind} ${status} ${action}`);
      }
    }
    await page.goto(BASE, { waitUntil: 'networkidle' });

    // 旧入口都已撤走
    assert.equal(await page.locator('#kvmemControl').count(), 0, '顶栏药丸应已移除');
    assert.equal(await page.locator('#kvmemProviderFields').count(), 0, '供应商弹窗里的 KVMem 块应已移除');
    assert.equal(await page.locator('#basaltProviderFields').count(), 0, '供应商弹窗里的 Basalt 块应已移除');

    // 进设置 → 本地模型
    await openConsole();
    assert.equal((await nav.textContent()).trim(), '本地模型');

    // 保存过的 Basalt 配置回填，状态为未启动
    await page.waitForFunction(() => document.querySelector('#lmBasaltPort')?.value === '18877');
    assert.equal(await page.locator('#lmBasaltInstallDir').inputValue(), INSTALL);
    assert.equal(await page.locator('#lmBasaltVision').inputValue(), 'dynamic');
    assert.equal(await page.locator('#lmBasaltAddress').textContent(), 'http://127.0.0.1:18877/v1');
    await checkControls('basalt', 'stopped', 'Start');

    // 保存过的 Strata 配置回填，状态为未启动，识图与 KV 选项带出
    await page.waitForFunction(() => document.querySelector('#lmStrataPort')?.value === '18876');
    assert.equal(await page.locator('#lmStrataInstallDir').inputValue(), STRATA_INSTALL);
    assert.equal(await page.locator('#lmStrataModelPath').inputValue(), STRATA_MODEL);
    assert.equal(await page.locator('#lmStrataVision').inputValue(), 'on');
    assert.equal(await page.locator('#lmStrataKv').inputValue(), 'q4_0');
    assert.equal(await page.locator('#lmStrataAddress').textContent(), 'http://127.0.0.1:18876/v1');
    await page.waitForFunction(() => document.querySelector('#lmStrataText').textContent.includes('未启动'));
    assert.equal(await page.locator('#lmStrataStart').isDisabled(), false);
    assert.equal(await page.locator('#lmStrataStop').isDisabled(), true);
    assert.equal(await page.locator('#lmStrataPickModelDir').count(), 1, 'Strata 模型可以选文件夹');

    // 夹具还没配置 KVMem；默认控制台地址的状态查询也必须由浏览器接管。
    assert.equal(await page.locator('#lmKvmemInstallDir').inputValue(), '');
    await page.locator('#lmKvmemRefresh').click();
    await checkControls('kvmem', 'stopped', 'Start');
    await page.locator('[data-local-model-tab="basalt"]').click();
    assert.equal(await page.locator('#localModelKvmem').isHidden(), true, '一次只显示一张卡');
    await page.locator('#lmBasaltVision').selectOption('gpu');
    assert.equal(await page.locator('#lmBasaltVisionGpuWrap').isVisible(), true);
    await page.locator('#lmBasaltVision').selectOption('dynamic');
    await page.locator('[data-local-model-tab="kvmem"]').click();

    // 保存 KVMem 配置，再从服务端读回
    await page.locator('#lmKvmemInstallDir').fill(kvmemInstall);
    await page.locator('#lmKvmemModelPath').fill(kvmemModel);
    await page.locator('#lmKvmemBackend').selectOption('ninfer');
    const saved = await saveAndRead('#lmKvmemSave', 'KVMem');
    assert.equal(saved.deploy.kvmem.install_dir, kvmemInstall);
    assert.equal(saved.deploy.kvmem.launch_config.parameters.Model, kvmemModel);
    assert.equal(saved.deploy.kvmem.launch_config.parameters.Backend, 'ninfer');
    assert.equal(saved.deploy.basalt.port, 18877, '保存 KVMem 不能动 Basalt 的配置');
    assert.equal(saved.deploy.strata.port, 18876, '保存 KVMem 不能动 Strata 的配置');

    // 保存 Strata 配置：只改它自己，端口变化同步到地址提示
    await page.locator('[data-local-model-tab="strata"]').click();
    await page.locator('#lmStrataPort').fill('18899');
    await page.locator('#lmStrataMaxContext').fill('65536');
    assert.equal(await page.locator('#lmStrataAddress').textContent(), 'http://127.0.0.1:18899/v1');
    const savedStrata = await saveAndRead('#lmStrataSave', 'Strata');
    assert.equal(savedStrata.deploy.strata.port, 18899);
    assert.equal(savedStrata.deploy.strata.max_context, 65536);
    assert.equal(savedStrata.deploy.basalt.port, 18877, '保存 Strata 不能动 Basalt 的配置');
    assert.equal(savedStrata.deploy.kvmem.install_dir, kvmemInstall);

    // 成功保存已验完。从这里起只读隔离配置，启动前的自动保存一律模拟失败。
    await context.route(deployUrl, route => {
      const request = route.request();
      if (request.method() === 'GET') return route.continue();
      const [kind] = Object.keys(request.postDataJSON());
      rejectedSaves.push(kind);
      return route.fulfill({ status: 400, json: { error: `${kind} 配置写入失败（测试）` } });
    });

    // 关掉设置后两个模型均恢复运行。重开时页面原本是 stopped，不能沿用旧按钮状态。
    await page.locator('[data-local-model-tab="kvmem"]').click();
    await page.locator('#settingsDialog [data-close="settingsDialog"]').click();
    states.basalt = READY;
    states.kvmem = READY;
    await openConsole();
    for (const kind of Object.keys(PREFIX)) await checkControls(kind, 'ready', 'Stop');

    // 整页重载后再点停止，检查实际请求带着读回的配置，并等状态轮询确认停止。
    await page.reload({ waitUntil: 'networkidle' });
    await openConsole();
    async function stop(kind) {
      const response = await clickForPost(`${PREFIX[kind]}Stop`, new URL(`/api/${kind}/stop`, BASE).href);
      const key = kind === 'basalt' ? 'basalt_config' : 'kvmem_deploy';
      assert.deepEqual(response.request().postDataJSON(), { confirm: true, [key]: savedStrata.deploy[kind] });
      await checkControls(kind, 'stopped', 'Start');
    }
    async function refresh(kind, payload, enabled = null) {
      states[kind] = payload;
      await page.locator(`${PREFIX[kind]}Refresh`).click();
      const reason = payload.error || payload.hint;
      if (reason) await page.locator(`${PREFIX[kind]}Hint`, { hasText: reason }).waitFor();
      await checkControls(kind, payload.status, enabled);
    }
    for (const kind of Object.keys(PREFIX)) {
      await page.locator(`[data-local-model-tab="${kind}"]`).click();
      await checkControls(kind, 'ready', 'Stop');
      await page.locator('#toast.show').waitFor({ state: 'hidden' });
      for (const [width, height, colorScheme] of [[1280, 800, 'light'], [768, 1024, 'dark'], [375, 812, 'light']]) {
        await page.setViewportSize({ width, height });
        await page.emulateMedia({ colorScheme });
        const stopButton = page.locator(`${PREFIX[kind]}Stop`);
        await stopButton.scrollIntoViewIfNeeded();
        await stopButton.click({ trial: true });
        assert(await page.locator('#localModelsPanel').evaluate(el => el.scrollWidth <= el.clientWidth + 1), `${kind} ${width} 列溢出`);
        await page.screenshot({ path: path.join(OUTPUT, `${kind}-recovered-${width}.png`) });
      }
      await page.setViewportSize({ width: 1280, height: 900 });
      await stop(kind);

      // ready 本身会禁用启动，failed 本身会禁用停止；两种都验，才知道只读确实锁住了两键。
      await refresh(kind, { status: 'ready', managed: false, external: true, hint: `${kind} 外部服务，只读` });
      await refresh(kind, { status: 'failed', managed: false, external: true, error: `${kind} 无法确认服务归属` });
    }
    await refresh('kvmem', { status: 'port_mismatch', error: 'KVMem 实际推理端口与 Cat Chat 配置不一致' });
    await refresh('kvmem', {
      status: 'failed', managed: true, external: false, error: 'KVMem 推理服务未通过就绪检查',
    }, 'Stop');
    await stop('kvmem');

    // 确认启动按钮实际触发了保存，失败提示出现且控件恢复后，仍不应有任何启动请求。
    for (const kind of Object.keys(PREFIX)) {
      await page.locator(`[data-local-model-tab="${kind}"]`).click();
      await refresh(kind, STOPPED, 'Start');
      if (kind === 'basalt') await page.locator('#lmBasaltMaxContext').fill('65536');
      else await page.locator('#lmKvmemBackend').selectOption('llamacpp');
      const failed = await clickForPost(`${PREFIX[kind]}Start`, deployUrl);
      assert.equal(failed.status(), 400);
      assert.deepEqual(Object.keys(failed.request().postDataJSON()), [kind]);
      await page.locator('#toast.show', { hasText: `${kind} 配置写入失败（测试）` }).waitFor();
      await checkControls(kind, 'stopped', 'Start');
    }
    assert.deepEqual(rejectedSaves, ['basalt', 'kvmem']);
    assert.deepEqual((await (await context.request.get(deployUrl)).json()).deploy, savedStrata.deploy, '保存失败不能改动配置');
    await page.locator('[data-local-model-tab="strata"]').click();
    await page.locator('#toast.show').waitFor({ state: 'hidden' });
    assert.equal(await page.locator('#localModelsPanel [data-res]').count(), 1, '占用条只有顶部一条，三家共用');
    // 占用条在本页可见
    await page.waitForFunction(() => document.querySelectorAll('#localModelsPanel [data-res] .res-item').length >= 2);

    await page.screenshot({ path: path.join(OUTPUT, 'local-models-desktop.png'), fullPage: false });
    await page.setViewportSize({ width: 375, height: 800 });
    await page.screenshot({ path: path.join(OUTPUT, 'local-models-375.png'), fullPage: false });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    assert.equal(overflow, false, '375px 下不应横向溢出');
    assert.deepEqual(actions, ['/api/basalt/stop', '/api/kvmem/stop', '/api/kvmem/stop'], '只允许三次显式停止，保存失败不得启动');
    assert.deepEqual(errors, [], '页面不应有控制台报错');
    console.log('本地模型页验收通过');
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
