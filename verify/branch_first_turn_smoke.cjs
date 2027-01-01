// 仅由 branch_first_turn_smoke.py 调用。两个视口共用隔离库，必须按 ID 回到源会话。
const assert = require('node:assert/strict');
const { chromium } = require('playwright');

const {
  NAIBA_SMOKE_BASE: BASE, NAIBA_SMOKE_SRC_ID: SOURCE_ID, NAIBA_FIRST_TURN_TEXT: SYSTEM_TEXT,
  NAIBA_SMOKE_READER_ID: READER_ID, NAIBA_SMOKE_REPLY: REPLY,
} = process.env;
assert.ok(/^http:\/\/127\.0\.0\.1:\d+$/.test(BASE) && SOURCE_ID && SYSTEM_TEXT?.trim() && READER_ID && REPLY,
  '请用 branch_first_turn_smoke.py 启动隔离实例');

async function openSource(page) {
  const drawer = page.locator('#openSidebar:visible, #studioOpenSidebar:visible, #crewOpenSidebar:visible');
  if (await drawer.isVisible()) await drawer.click();
  await page.locator('#openChatMode').click();
  await page.locator('body[data-app-view="chat"] #messageInput').waitFor();
  const sourceRow = page.locator(`#messages .message-row[data-conversation-id="${SOURCE_ID}"]`).first();
  if (!await sourceRow.isVisible()) {
    await page.locator(`#sidebarWorkspaceTree [data-conversation-id="${SOURCE_ID}"] .conversation-open`).click();
    await sourceRow.waitFor();
  } else if (await page.locator('#sidebar.open').count()) {
    await page.locator('#closeSidebar').click();
  }
  await page.locator('#sidebar.open').waitFor({ state: 'hidden' });
}

async function readPrompt(page) {
  const card = page.locator('#messages > .first-turn-card');
  await card.locator(':scope > summary').click();
  const system = card.locator('.ft-section').filter({ has: page.locator('summary', { hasText: '系统提示词' }) });
  await system.locator('summary').click();
  const prompt = system.locator('.ft-prompt');
  await prompt.waitFor();
  return prompt.textContent();
}

async function checkRows(page, messages) {
  const rows = page.locator('#messages .message-row');
  assert.deepEqual(await rows.evaluateAll(items => items.map(row => row.dataset.messageId)),
    messages.map(m => m.id), '显示的消息必须与当前会话历史逐条一致');
  const buttons = page.locator('#messages [data-branch-message]');
  assert.deepEqual(await buttons.evaluateAll(items => items.map(b => b.closest('.message-row').dataset.messageId)),
    messages.filter(m => m.role === 'user').map(m => m.id), '每条用户消息有且仅有一个分支按钮');
}

async function postByUi(page, path, action) {
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url() === BASE + path && r.request().method() === 'POST'), action(),
  ]);
  assert.ok(response.ok(), `${path} HTTP ${response.status()}`);
  return response;
}

async function branch(page, source, reset) {
  const point = source.messages[2];
  await page.locator(`#messages [data-message-id="${point.id}"] [data-branch-message]`).click();
  const dialog = page.locator('#branchAgentDialog[open]');
  await dialog.waitFor();
  const response = await postByUi(page, `/api/conversations/${SOURCE_ID}/branch`,
    () => dialog.locator(reset ? '#branchAgentReset' : '#branchAgentKeep').click());
  const { conversation } = await response.json();
  assert.ok(conversation.id && conversation.id !== SOURCE_ID);
  assert.equal(conversation.branched_from_id, SOURCE_ID);
  assert.equal(conversation.branch_message_id, point.id);
  const contents = messages => messages.map(m => [m.role, m.content]);
  assert.deepEqual(contents(conversation.messages), contents(source.messages.slice(0, 2)), '只复制分支点之前的两条原文');
  // 等待新 ID 的消息和预填草稿，不能把仍在显示的源会话卡片当成分支结果。
  await page.locator(`#messages .message-row[data-conversation-id="${conversation.id}"]`).first().waitFor();
  await page.waitForFunction(text => document.querySelector('#messageInput').value === text, point.content);
  await checkRows(page, conversation.messages);
  return conversation;
}

async function selectAndSend(page, id) {
  assert.equal(await page.locator('body').getAttribute('data-chat-mode'), 'smart', '重选分支不应改写智能偏好');
  const agent = page.locator('#agentSelect');
  assert.ok(await agent.isVisible(), '智能偏好下点更换 Agent 后，下拉框应直接可见');
  assert.ok(await agent.isEnabled(), '更换 Agent 后下拉框仍被锁定');
  await agent.click({ trial: true }); // 还需在视口内可点击，不能只对隐藏的 select 赋值。
  const settings = `/api/conversations/${id}/settings`;
  const saved = await postByUi(page, settings, () => agent.selectOption(READER_ID));
  assert.equal((await saved.json()).agent_id, READER_ID);
  await page.locator('#permissionModeButton[data-mode="auto"]').click();
  const confirmed = await postByUi(page, settings,
    () => page.locator('#permissionModeMenu [data-permission-mode="confirm"]').click());
  assert.equal((await confirmed.json()).permission_mode, 'confirm');
  await page.locator('#permissionModeButton[data-mode="confirm"]').waitFor();
  assert.equal(await agent.inputValue(), READER_ID);
  await postByUi(page, '/api/chat', () => page.locator('#sendButton').click());
  await page.locator(`#messages .assistant[data-conversation-id="${id}"]`).filter({ hasText: REPLY }).waitFor();
  await page.locator('#agentSelect:disabled').waitFor({ state: 'attached' });
  assert.ok(await agent.isHidden(), '首发固化后智能偏好应重新隐藏 Agent 下拉框');
  const label = page.locator('#chatModeLabel');
  await label.waitFor();
  assert.equal(await label.textContent(), '专业对话', '分支仍应是专业对话');
  console.log('PASS  限读 Agent 可直接选择、审批改为确认；收到离线回复后下拉锁定隐藏，标签显示专业对话');
}

async function run(browser, viewport) {
  console.log(`\nEdge ${viewport.width}×${viewport.height}`);
  const page = await browser.newPage({ viewport });
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on('pageerror', err => errors.push(`pageerror: ${err.message}`));
  page.on('console', msg => { if (msg.type() === 'error') errors.push(`console.error: ${msg.text()}`); });
  page.on('response', r => { if (r.status() >= 400) errors.push(`HTTP ${r.status()} ${r.url()}`); });
  await page.route('**/*', route => {
    if (new URL(route.request().url()).origin === BASE) return route.continue();
    errors.push(`非隔离实例请求：${route.request().url()}`);
    return route.abort();
  });
  try {
    await page.addInitScript(() => localStorage.setItem('naibaOnboardingDismissed', '1'));
    await page.goto(`${BASE}/`, { waitUntil: 'load', timeout: 20000 });
    await page.waitForFunction(() => window.naibaStartup?.stage === 'initialize 完成');
    await openSource(page);
    const source = await (await page.request.get(`${BASE}/api/conversations/${SOURCE_ID}`, { failOnStatusCode: true })).json();
    assert.deepEqual(source.messages.map(m => m.role), ['user', 'assistant', 'user', 'assistant']);
    await checkRows(page, source.messages);
    const before = await readPrompt(page);
    assert.equal(before, SYSTEM_TEXT, '源会话系统提示词必须逐字等于非空种子');
    console.log('PASS  原会话 4 条消息、2 个分支按钮，首轮提示词原文逐字相等');

    const kept = await branch(page, source, false);
    assert.equal(kept.chat_mode, source.chat_mode);
    assert.equal(await readPrompt(page), before, '保持 Agent 的新分支必须继承同一份首轮系统提示词');
    console.log('PASS  保持 Agent：首轮提示词逐字相等，仅保留分支点之前 2 条消息、1 个分支按钮');

    await openSource(page);
    const reset = await branch(page, source, true);
    assert.equal(reset.chat_mode, 'pro');
    assert.deepEqual(reset.enabled_tool_ids, []);
    assert.equal(await page.locator('#messages .first-turn-card').count(), 0, '重选分支不能残留源会话首轮卡片');
    await selectAndSend(page, reset.id);
    assert.doesNotMatch(await page.locator('body').innerText(), /JS ERROR|PROMISE REJECT/);
  } finally {
    await page.close();
    assert.deepEqual(errors, [], '出现页面、控制台或 HTTP 错误');
  }
  console.log('PASS  无 pageerror、console.error、HTTP 错误或脚本错误条');
}

(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    for (const viewport of [{ width: 1280, height: 900 }, { width: 375, height: 812 }]) {
      await run(browser, viewport);
    }
  } finally {
    await browser.close();
  }
  console.log('\nALL PASS');
})().catch(error => { console.error(error); process.exitCode = 1; });
