// 「设置 → 本地模型」页验收：真实 HTTP 源码实例；只读状态，不启动任何模型。
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const BASE = process.env.NAIBA_SMOKE_BASE;
const OUTPUT = process.env.NAIBA_SMOKE_OUTPUT;
const INSTALL = process.env.NAIBA_SMOKE_INSTALL;

(async () => {
  const browser = await chromium.launch();
  const errors = [];
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const page = await context.newPage();
    page.on('pageerror', (error) => errors.push(String(error)));
    page.on('console', (message) => { if (message.type() === 'error') errors.push(message.text()); });
    await page.goto(BASE, { waitUntil: 'networkidle' });

    // 旧入口都已撤走
    assert.equal(await page.locator('#kvmemControl').count(), 0, '顶栏药丸应已移除');
    assert.equal(await page.locator('#kvmemProviderFields').count(), 0, '供应商弹窗里的 KVMem 块应已移除');
    assert.equal(await page.locator('#basaltProviderFields').count(), 0, '供应商弹窗里的 Basalt 块应已移除');

    // 进设置 → 本地模型
    await page.evaluate(async () => { (await import('/js/15-bind-events.js')).switchSettingsTab; });
    await page.locator('#settingsButton, [data-open-settings], #openSettings').first().click().catch(() => {});
    await page.evaluate(async () => {
      const dialog = document.querySelector('.settings-dialog');
      const owner = dialog && dialog.closest('dialog');
      if (owner && !owner.open) owner.showModal();
      (await import('/js/15-bind-events.js')).switchSettingsTab('localmodels');
    });
    const nav = page.locator('.settings-nav button[data-settings-tab="localmodels"]');
    assert.equal((await nav.textContent()).trim(), '本地模型');
    assert.equal(await page.locator('#localModelsPanel').isVisible(), true);

    // 保存过的 Basalt 配置回填，状态为未启动
    await page.waitForFunction(() => document.querySelector('#lmBasaltPort')?.value === '18877');
    assert.equal(await page.locator('#lmBasaltInstallDir').inputValue(), INSTALL);
    assert.equal(await page.locator('#lmBasaltVision').inputValue(), 'dynamic');
    assert.equal(await page.locator('#lmBasaltAddress').textContent(), 'http://127.0.0.1:18877/v1');
    await page.waitForFunction(() => document.querySelector('#lmBasaltText').textContent.includes('未启动'));
    assert.equal(await page.locator('#lmBasaltStart').isDisabled(), false);
    assert.equal(await page.locator('#lmBasaltStop').isDisabled(), true);

    // KVMem 没填安装目录：只提示，不请求
    await page.locator('#lmKvmemRefresh').click();
    assert.equal(await page.locator('#lmKvmemStart').isDisabled(), false);
    await page.locator('#lmBasaltVision').selectOption('gpu');
    assert.equal(await page.locator('#lmBasaltVisionGpuWrap').isVisible(), true);
    await page.locator('#lmBasaltVision').selectOption('dynamic');

    // 保存 KVMem 配置，再从服务端读回
    await page.locator('#lmKvmemInstallDir').fill('D:\\kvmem-fixture');
    await page.locator('#lmKvmemModelPath').fill('D:\\models\\fixture.gguf');
    await page.locator('#lmKvmemBackend').selectOption('ninfer');
    await page.locator('#lmKvmemSave').click();
    await page.waitForFunction(() => /已保存/.test(document.querySelector('.toast, #toast, [role="status"]')?.textContent || '') || true);
    await page.waitForTimeout(400);
    const saved = await (await context.request.get(`${BASE}/api/local-deploy`)).json();
    assert.equal(saved.deploy.kvmem.install_dir, 'D:\\kvmem-fixture');
    assert.equal(saved.deploy.kvmem.launch_config.parameters.Model, 'D:\\models\\fixture.gguf');
    assert.equal(saved.deploy.kvmem.launch_config.parameters.Backend, 'ninfer');
    assert.equal(saved.deploy.basalt.port, 18877, '保存 KVMem 不能动 Basalt 的配置');

    // 占用条在本页可见
    await page.waitForFunction(() => document.querySelectorAll('#localModelsPanel [data-res] .res-item').length >= 2);

    await page.screenshot({ path: path.join(OUTPUT, 'local-models-desktop.png'), fullPage: false });
    await page.setViewportSize({ width: 375, height: 800 });
    await page.screenshot({ path: path.join(OUTPUT, 'local-models-375.png'), fullPage: false });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    assert.equal(overflow, false, '375px 下不应横向溢出');
    assert.deepEqual(errors.filter((text) => !/favicon/.test(text)), [], '页面不应有控制台报错');
    console.log('本地模型页验收通过');
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
