// 由 smart_chat_smoke.py 播种一条智能对话并启动隔离服务。
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const base = process.env.NAIBA_SMOKE_BASE;
const output = process.env.NAIBA_SMOKE_OUTPUT;
const diagram = process.env.NAIBA_SMOKE_DIAGRAM;

async function check(browser, width, height, colorScheme) {
  const page = await browser.newPage({ viewport: { width, height }, colorScheme });
  page.setDefaultTimeout(7000);
  const errors = [];
  const name = `${width}-${colorScheme}`;
  const shot = step => page.screenshot({ path: path.join(output, `${name}-${step}.png`), animations: 'disabled' });
  const mobile = width <= 760;
  const toggle = page.locator('#chatModeToggle');
  const menu = page.locator('#chatModeMenu');
  const draft = page.locator('#messageInput');
  const upgrade = page.locator('#chatModeUpgrade');
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('response', r => { if (r.status() >= 400) errors.push(`${r.status()} ${new URL(r.url()).pathname}`); });
  const checkErrors = async () => {
    assert.deepEqual(errors, []);
    assert.doesNotMatch(await page.locator('body').innerText(), /JS ERROR|PROMISE REJECT/);
  };
  async function openSidebar() {
    if (mobile) await page.locator('#openSidebar').click();
    await toggle.waitFor();
  }
  async function switchMode(mode) {
    await toggle.click();
    await menu.waitFor();
    const rect = await menu.boundingBox();
    assert.ok(rect.x >= 0 && rect.x + rect.width <= width && rect.y + rect.height <= height);
    await shot(`menu-${mode}`);
    await menu.locator(`[data-chat-mode-choice="${mode}"]`).click();
    await page.locator(`body[data-chat-mode="${mode}"]`).waitFor();
    await checkErrors();
  }
  try {
    await page.goto(base);
    const code = page.locator('.text-diagram code');
    await code.waitFor();
    await upgrade.waitFor({ state: 'attached' });
    await page.waitForFunction(() => document.body.dataset.chatMode === 'smart' && !document.querySelector('#chatModeUpgrade').hidden);
    assert.equal(await page.locator('html').getAttribute('data-theme'), colorScheme);
    assert.equal((await code.textContent()).trimEnd(), diagram);
    assert.equal(await page.locator('#agentSelect').isVisible(), false);
    assert.equal(await page.locator('#chatModeLabel').innerText(), '智能模式');
    await checkErrors();
    await shot('upgrade');
    await openSidebar();
    await upgrade.locator('[data-chat-mode-choice="smart"]').click();
    if (mobile) await page.locator('#closeSidebar').click();
    await page.waitForFunction(() => document.fonts.status === 'loaded');
    const layout = await page.evaluate(() => {
      const box = sel => document.querySelector(sel).getBoundingClientRect();
      const top = box('.topbar');
      const text = box('#messageInput');
      const send = box('#sendButton');
      const edges = new Map();
      for (const span of document.querySelectorAll('.text-diagram .diagram-line')) {
        const rect = span.getBoundingClientRect();
        edges.set(rect.top, Math.max(edges.get(rect.top) || 0, rect.right));
      }
      return { width: document.documentElement.scrollWidth, bottom: Math.max(text.bottom, send.bottom),
        right: Math.max(send.right, text.right), top: top.height, rows: edges.size,
        spread: Math.max(...edges.values()) - Math.min(...edges.values()) };
    });
    assert.ok(layout.width <= width && layout.bottom <= height && layout.right <= width, JSON.stringify(layout));
    assert.ok(layout.rows === diagram.split('\n').length && layout.spread < 1, JSON.stringify(layout));
    if (mobile) {
      assert.ok(layout.top <= 66, JSON.stringify(layout));
      await page.locator('#smartMoreButton').click();
      await page.locator('#smartMoreMenu #reloadPage').waitFor();
      await page.keyboard.press('Escape');
    }
    await shot('smart');
    await draft.fill('这份草稿要保留');
    await openSidebar();
    await switchMode('pro');
    assert.equal(await draft.inputValue(), '这份草稿要保留');
    assert.equal(await page.locator('#agentSelect').isDisabled(), true);
    if (mobile) await page.locator('#closeSidebar').click();
    await shot('pro');
    await page.reload();
    await page.locator('body[data-chat-mode="pro"]').waitFor();
    await code.waitFor();
    await openSidebar();
    assert.ok(await upgrade.isHidden());
    await switchMode('smart');
    if (mobile) await page.locator('#closeSidebar').click();
    // 共用一条对话，最后一个场景才实际续聊，保证每张截图起点相同。
    if (mobile && colorScheme === 'dark') {
      await draft.fill('请回复本地测试结果');
      await page.locator('#sendButton').click();
      await page.getByText('本地替身已回复。', { exact: true }).waitFor({ timeout: 15000 });
    }
    await checkErrors();
    console.log('PASS', name, layout);
  } catch (err) {
    await shot('failed');
    console.error(name, errors);
    throw err;
  } finally { await page.close(); }
}

(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    for (const [width, height] of [[1280, 800], [768, 1024], [375, 812]]) {
      for (const theme of ['light', 'dark']) await check(browser, width, height, theme);
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
