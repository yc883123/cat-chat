const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const BASE = process.env.NAIBA_SMOKE_BASE || 'http://127.0.0.1:8831';
const conversations = JSON.parse(process.env.NAIBA_COMPACTION_CONVERSATIONS || '{}');
const output = process.env.NAIBA_SMOKE_OUTPUT || __dirname;
const answer = '正式回复：整理后继续成功。';

async function run(browser, key, id) {
  const width = Number(key.split('-').pop());
  const scenario = key.slice(0, key.lastIndexOf('-'));
  const success = scenario === 'success' || scenario === 'below-warning';
  const expectedToast = success ? /整理成摘要|已整理较早|上下文已整理/
    : scenario === 'no-region' ? /暂时无法自动整理.*本地精简上下文/ : /完整性校验.*本地精简上下文/;
  const page = await browser.newPage({ viewport: { width, height: 900 } });
  const errors = [];
  page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`));
  page.on('console', (message) => {
    if (message.type() === 'error' && !/Failed to load resource/.test(message.text())) {
      errors.push(`console.error: ${message.text()}`);
    }
  });
  page.on('response', response => {
    if (response.status() >= 400 && !response.url().endsWith('/favicon.ico')) {
      errors.push(`HTTP ${response.status()} ${new URL(response.url()).pathname}`);
    }
  });
  const check = async () => {
    assert.deepEqual(errors, [], '无非预期接口或脚本错误');
    assert.equal(await page.locator('body').evaluate(el => /JS ERROR|PROMISE REJECT/.test(el.innerText)), false);
  };
  const snapshot = () => page.evaluate(() => ({
    usage: { ...window.compactionState.contextUsage },
    label: document.querySelector('#contextPercentLabel')?.textContent || '',
    warnings: window.warningCount,
    notices: window.compactionToasts,
  }));
  try {
    await page.addInitScript(() => localStorage.setItem('naibaOnboardingDismissed', '1'));
    await page.goto(`${BASE}/`, { waitUntil: 'load', timeout: 30000 });
    await page.evaluate(async () => {
      await import(document.querySelector('script[src*="/js/main.js"]').src);
      window.compactionState = (await import('/js/01-core.js')).state;
    });
    await page.waitForFunction(() => Boolean(window.compactionState.updatePollTimer));
    assert.ok(id, '隔离会话已播种');
    const settings = await page.evaluate(() => {
      const { auto_compaction: policy, context_warning_percent: warning } = window.compactionState.bootstrap.settings;
      return [policy.mode, policy.threshold_percent, policy.retain_turns, warning];
    });
    assert.deepEqual(settings, ['auto', 70, 3, 80], '自动整理与用量提醒使用预期阈值');
    await page.evaluate(() => {
      const dialog = document.querySelector('#contextWarningDialog');
      window.warningCount = Number(dialog.open);
      // 保留瞬时弹出又自动关闭的记录，避免只采样最终状态漏报。
      new MutationObserver(records => {
        window.warningCount += records.filter(record => record.oldValue === null).length;
      }).observe(dialog, { attributes: true, attributeFilter: ['open'], attributeOldValue: true });
      window.compactionToasts = [];
      new MutationObserver(records => {
        for (const record of records) {
          for (const node of record.addedNodes) {
            if (/上下文|整理|压缩|摘要|交接/.test(node.textContent)) window.compactionToasts.push(node.textContent);
          }
        }
      }).observe(document.querySelector('#toast'), { childList: true, subtree: true });
    });
    await page.evaluate(async id => {
      await (await import('/js/08-conversations.js')).openConversation(id);
    }, id);
    await page.waitForFunction(tokens => window.compactionState.contextUsage?.context_tokens === tokens,
      scenario === 'below-warning' ? 24200 : 27200);
    const before = await snapshot();
    assert.match(before.label, scenario === 'below-warning' ? /75\.6%/ : /85\.0%/, '落库占用已显示在圆环旁');
    assert.equal(before.warnings, 0, '打开高占用历史会话时不弹窗');
    assert.deepEqual(before.notices, [], '查看会话不发整理提示');
    await check();
    assert.equal((await page.request.post(`${BASE}/_fixture/hold-answer`, { data: { case: key } })).status(), 200);
    await page.waitForSelector('#messageInput', { timeout: 20000 });
    await page.fill('#messageInput', '整理后继续本轮：请给出最终确认。');
    await page.click('#sendButton');
    await page.waitForFunction(expectEstimate => window.warningCount > 0 || (window.compactionToasts.length > 0
      && (!expectEstimate || window.compactionState.contextUsage?.context_estimated)), success, { timeout: 20000 });
    const estimated = await snapshot();
    assert.equal(estimated.warnings, 0, '自动整理已接管，发送前和整理期间都不弹交接窗口');
    assert.equal(estimated.notices.length, 1, '正式回复前仅一条整理结果提示');
    assert.match(estimated.notices[0], expectedToast);
    if (success) {
      assert.ok(estimated.usage.context_tokens > 0 && estimated.usage.context_tokens < before.usage.context_tokens);
      const percent = label => Number(label.match(/([\d.]+)%/)?.[1]);
      assert.ok(percent(estimated.label) < percent(before.label), '正式回复用量到达前圆环已下降');
      assert.ok(estimated.label.includes('估算'), '估算值明确标识');
    } else {
      assert.equal(estimated.usage.context_tokens, before.usage.context_tokens, '没有整理成功，保留原用量');
      assert.equal(estimated.label.includes('估算'), false);
    }
    for (const field of ['input_tokens', 'output_tokens', 'total_tokens']) {
      assert.equal(estimated.usage[field], before.usage[field], `估算不改写实际计费用量 ${field}`);
    }
    assert.equal((await page.locator('#messages').textContent()).includes(answer), false);
    await check();
    await page.screenshot({ path: path.join(output, `compaction-pending-${key}.png`) });
    assert.equal((await page.request.post(`${BASE}/_fixture/release-answer`, { data: {} })).status(), 200);
    await page.waitForFunction(text => document.querySelector('#messages')?.textContent.includes(text), answer, { timeout: 20000 });
    await page.waitForFunction(() => window.compactionState.contextUsage?.context_tokens === 5640
      && !window.compactionState.contextUsage?.context_estimated && !window.compactionState.chatBusy);
    if (success) {
      await page.locator('.compaction-card').waitFor({ state: 'visible', timeout: 12000 });
      assert.ok((await page.locator('.compaction-card').textContent()).includes('自动整理请求已完成'));
    }
    assert.equal(await page.locator('.compaction-card').count(), success ? 1 : 0, '仅整理成功时有一张卡');
    const actual = await snapshot();
    assert.equal(actual.label.includes('估算'), false, '真实用量替换估算');
    assert.equal(actual.warnings, 0, '本轮没有旧交接弹窗');
    assert.deepEqual(actual.notices, estimated.notices, '正式回复不会重复提示');
    await check();
    await page.screenshot({ path: path.join(output, `compaction-actual-${key}.png`) });
    console.log(`PASS ${key}  ${before.label} → ${estimated.label} → ${actual.label}，无交接弹窗，${actual.notices[0]}`);
  } catch (error) {
    console.error('Compaction failure', JSON.stringify({ key, errors, state: await snapshot().catch(() => null) }));
    await page.screenshot({ path: path.join(output, `compaction-failed-${key}.png`) });
    throw error;
  } finally {
    await page.request.post(`${BASE}/_fixture/release-answer`, { data: {} }).catch(() => {});
    await page.close();
  }
}

(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    assert.ok(Object.keys(conversations).length, '需要隔离会话夹具');
    for (const [key, id] of Object.entries(conversations)) await run(browser, key, id);
  }
  finally { await browser.close(); }
})().catch(error => { console.error(error); process.exit(1); });
