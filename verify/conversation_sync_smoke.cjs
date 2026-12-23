// Real scheduler, real isolated storage and real loopback model. No manual sync calls.
const { chromium } = require('playwright');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const fixture = JSON.parse(fs.readFileSync(process.env.NAIBA_SYNC_FIXTURE, 'utf8'));
const errors = [];
let offlineExpected = false;
async function checkScripts() { assert.deepEqual(errors, []); }
(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: false,
    ignoreDefaultArgs: ['--disable-background-timer-throttling', '--disable-backgrounding-occluded-windows', '--disable-renderer-backgrounding'] });
  const desktop = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const mobile = await browser.newContext({ viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true, reducedMotion: 'reduce' });
  for (const context of [desktop, mobile]) {
    await context.addInitScript(() => { try { localStorage.setItem('naibaOnboardingDismissed', '1'); } catch (_) {} });
    context.on('page', page => {
      page.on('pageerror', error => errors.push(error.message));
      page.on('console', message => {
        if (message.type() !== 'error' || /\/favicon\.ico$/.test(message.location().url)) return;
        if (offlineExpected && /ERR_INTERNET_DISCONNECTED|Failed to fetch|ERR_NETWORK_CHANGED/.test(message.text())) return;
        errors.push(`${message.text()} ${message.location().url}`);
      });
    });
  }
  const a = await desktop.newPage(), b = await mobile.newPage();
  const ready = async page => {
    await page.goto(fixture.base);
    await page.waitForSelector('#messages .message-row[data-message-id]');
    await checkScripts();
  };
  const waitServerIdle = async text => {
    const deadline = Date.now() + 65000;
    while (Date.now() < deadline) {
      const detail = await (await fetch(`${fixture.base}/api/conversations/${fixture.conversation_id}`)).json();
      const runs = await (await fetch(`${fixture.base}/api/runs?active_only=1`)).json();
      if (detail.messages.some(m => m.role === 'user' && m.content === text)
        && detail.messages.at(-1)?.content === 'fixture sync answer complete' && !runs.runs.length) return;
      await new Promise(resolve => setTimeout(resolve, 200));
    }
    throw Error(`Server did not complete ${text}`);
  };
  const send = async (page, text, wait = true) => {
    await page.fill('#messageInput', text);
    const submitted = page.waitForResponse(response => response.url().endsWith('/api/chat') && response.request().method() === 'POST');
    await page.click('#sendButton');
    const response = await submitted;
    assert.equal(response.ok(), true, `chat HTTP ${response.status()}`);
    if (!wait) return;
    await waitServerIdle(text);
    await page.waitForFunction(() => document.querySelector('#sendButton')?.dataset.sendMode === 'send', null, { timeout: 20000 });
    await checkScripts();
  };
  const waitText = async (page, text, timeout = 26000) => {
    await page.waitForFunction(wanted => document.querySelector('#messages')?.textContent.includes(wanted), text, { timeout });
    await checkScripts();
  };
  try {
    await ready(a); await ready(b);
    console.log('PASS both pages loaded');
    if (process.env.NAIBA_SYNC_BACKGROUND === '1') {
      const windowControl = await mobile.newCDPSession(b);
      const { windowId } = await windowControl.send('Browser.getWindowForTarget');
      await windowControl.send('Emulation.setFocusEmulationEnabled', { enabled: false });
      await windowControl.send('Browser.setWindowBounds', { windowId, bounds: { windowState: 'minimized' } });
      await b.waitForFunction(() => document.visibilityState === 'hidden', null, { timeout: 5000 });
      await send(a, 'background-return-sync');
      await windowControl.send('Browser.setWindowBounds', { windowId, bounds: { windowState: 'normal' } });
      await b.bringToFront();
      assert.equal(await b.evaluate(() => document.visibilityState), 'visible');
      await waitText(b, 'background-return-sync');
      console.log('PASS mobile viewport genuinely hidden then visible resumes sync');
    } else {
      console.log('SKIP real background visibility; set NAIBA_SYNC_BACKGROUND=1 for a strict environment check');
    }
    await b.fill('#messageInput', 'mobile draft keep');
    await send(a, 'desktop-to-mobile-sync');
    await waitText(b, 'desktop-to-mobile-sync');
    await waitText(b, 'fixture sync answer complete');
    assert.equal(await b.inputValue('#messageInput'), 'mobile draft keep');
    console.log('PASS desktop to mobile short reply and draft preservation');
    await send(b, 'mobile-to-desktop-sync'); await waitText(a, 'mobile-to-desktop-sync');
    console.log('PASS mobile to desktop short reply');
    await b.locator('#messages .message-row.user [data-edit-message]').first().click();
    const editing = b.locator('#messageInput');
    await editing.waitFor({ state: 'visible' });
    await editing.fill('edited text survives polling');
    await send(a, 'edit-preservation-sync'); await waitText(b, 'edit-preservation-sync');
    assert.equal(await editing.inputValue(), 'edited text survives polling');
    console.log('PASS inline editing survives timed sync');
    // Reload only this test page to leave editing. Never reload an original incident page.
    await ready(b);
    await send(a, 'slow-sync', false);
    await b.waitForFunction(() => document.querySelector('#sendButton')?.dataset.sendMode === 'stop', null, { timeout: 13000 });
    await waitText(b, 'slow-sync');
    await waitServerIdle('slow-sync');
    for (const page of [a, b]) {
      await page.waitForFunction(() => document.querySelector('#sendButton')?.dataset.sendMode === 'send', null, { timeout: 25000 });
    }
    console.log('PASS remote active Run discovery and terminal history');
    // Keep the network failure in a disposable page context, then restore it.
    offlineExpected = true;
    await mobile.setOffline(true);
    await send(a, 'offline-recovery-sync');
    await b.waitForTimeout(11000);
    await mobile.setOffline(false);
    await waitText(b, 'offline-recovery-sync');
    offlineExpected = false;
    await checkScripts();
    console.log('PASS offline reconnect resumes polling');
    await a.screenshot({ path: path.join(fixture.output, 'sync-desktop.png') });
    await b.screenshot({ path: path.join(fixture.output, 'sync-mobile.png') });
    await checkScripts();
  } catch (error) {
    for (const [name, page] of [['desktop', a], ['mobile', b]]) {
      console.log(name, await page.evaluate(async () => {
        const { state } = await import('/js/01-core.js');
        return { conversationId: state.conversationId, syncPolling: state.syncPolling, syncTimer: state.syncTimer,
          syncInFlight: state.syncInFlight, controller: Boolean(state.abortController), run: state.chatRunId,
          input: document.querySelector('#messageInput')?.value, messages: state.messages.map(m => [m.role, m.content]),
          visibility: document.visibilityState, connection: state.connectionState };
      }));
    }
    throw error;
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
