// Run against the isolated two-member CrewWireTests fixture, with its loopback model.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
(async () => {
  const [base, output] = process.argv.slice(2);
  if (!base || !output) throw Error('Pass the isolated fixture base URL and screenshot directory');
  fs.mkdirSync(output,{recursive:true});
  const browser = await chromium.launch({channel:'msedge',headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:900}});
    await page.addInitScript(() => localStorage.setItem('naibaOnboardingDismissed','1'));
    const errors=[];page.on('pageerror', e=>errors.push(e.message));
    // 夹具不提供 favicon，那条 404 是环境噪声；其余 console.error 一律算失败。
    const missing=[];page.on('response', r=>{ if (r.status()===404) missing.push(r.url()); });
    page.on('console', m=>{ if (m.type()==='error' && !/Failed to load resource/.test(m.text())) errors.push('console: '+m.text()); });
    // 只保留协作对话时页签行整条收掉，这里对两种状态都容忍。
    const enter = async () => { if (await page.locator('#crewTab').isVisible()) await page.locator('#crewTab').click(); };
    // 成员与 API / 成员与产物 / 显示交接都收进了头部 ⋯ 菜单。
    const menu = async selector => {
      if (!await page.locator('#crewMenu').isVisible()) await page.locator('#crewMenuBtn').click();
      await page.locator(`#crewMenu ${selector}`).click();
    };
    await page.goto(base);
    await page.locator('#openSuperAgent').click();
    await enter();
    await menu('[data-edit]');
    const permission = page.getByRole('combobox',{name:'导演 权限'});
    const effort = page.getByRole('combobox',{name:'导演 思考强度'});
    const writerPermission = page.getByRole('combobox',{name:'提示词师 权限'});
    const writerEffort = page.getByRole('combobox',{name:'提示词师 思考强度'});
    await permission.selectOption('full'); await effort.selectOption('high');
    await writerPermission.selectOption('auto'); await writerEffort.selectOption('low');
    for (const width of [1440,375]) {
      await page.setViewportSize({width,height:900});
      for (const field of [permission,effort,writerPermission,writerEffort]) {
        await field.scrollIntoViewIfNeeded(); const box = await field.boundingBox();
        assert.ok(box && box.x >= 0 && box.x + box.width <= width + 1);
      }
      await page.screenshot({path:path.join(output,`member-policy-${width}.png`)});
      // 设置页占满内容区，顶部返回键与底部「取消」同等可用。
      assert.equal(await page.locator('[data-back]').isVisible(),true,`${width}px 设置页有返回`);
      // 视图顶栏的侧栏入口：手机出汉堡，桌面在侧栏展开时不出「展开侧栏」。
      assert.equal(await page.locator('#crewOpenSidebar').isVisible(),width===375,`${width}px 汉堡显隐`);
      assert.equal(await page.locator('#crewExpandSidebar').isVisible(),false,`${width}px 侧栏展开时不出展开入口`);
    }
    // 保存是真保存：后端 200，回读仍是刚存下的档位。
    const saved = page.waitForResponse(r=>r.request().method()==='PATCH' && r.url().includes('/api/crews/'));
    await page.locator('[data-save]').click(); const response = await saved;
    assert.equal(response.status(),200,await response.text());
    await menu('[data-edit]');
    await permission.waitFor();
    assert.equal(await permission.inputValue(),'full');
    assert.equal(await effort.inputValue(),'high');
    assert.equal(await writerPermission.inputValue(),'auto');
    assert.equal(await writerEffort.inputValue(),'low');
    // 设置页顶部的返回键真的回到这条协作对话（与底部「取消」同一条收尾路径）。
    await page.locator('[data-back]').click(); await page.setViewportSize({width:1440,height:900});
    await page.locator('#crewInput').waitFor();
    await page.locator('#crewInput').fill('导演，请记下灯塔分镜的拍摄要求。');
    await page.locator('#crewBody [data-send]').click();
    await page.locator('#crewLog .message-row.user').waitFor();
    await page.locator('#crewLog .message-row.assistant .answer-content').first().waitFor();
    const image=page.locator('#crewLog img[data-large-url]').first();
    await image.waitFor({timeout:20000});
    await page.locator('#crewArtifacts a').filter({hasText:'灯塔分镜.png'}).first().waitFor();
    await image.click();await page.locator('#imageLightbox:not([hidden])').waitFor();
    await page.locator('#imageLightboxClose').click();
    await page.screenshot({path:path.join(output,'group-chat.png')});
    // 头部只占一行：组名 + 状态 + 页面切换器（群聊｜头像）+ 暂停 + ⋯；
    // 成员胶囊换成了头像，超过上限的进「+N」，不常用项收进 ⋯。
    const head = page.locator('.crew-chat-head');
    const boxes = await Promise.all(['#crewRunStatus','.crew-grp','#crewFilters .crew-av','#crewPause','#crewMenuBtn']
      .map(selector => page.locator(selector).first().boundingBox()));
    assert.ok(boxes.every(Boolean),'头部每一件都在');
    const top = boxes[0].y;
    for (const box of boxes) assert.ok(Math.abs(box.y - top) <= 4,'头部必须是一行');
    assert.equal(await page.locator('#crewFilters .crew-av').count(),2);
    assert.equal(await page.locator('#crewMemberMore').isVisible(),false,'两位成员不出「+N」');
    const headHeight = (await head.boundingBox()).height;
    assert.ok(headHeight <= 56,`头部单行高度 ${headHeight}`);
    // 输入区：收件人条 + 统一发送，不再只有 11px 灰字。
    assert.match((await page.locator('#crewToChip').textContent()).trim(),/导演/);
    assert.equal(await page.locator('#crewToMode,.crew-compose [data-mode]').count(),0);
    assert.equal(await page.locator('.crew-compose [data-send]').textContent(),'发送');
    assert.equal(await page.locator('.crew-ghosts').count(),1,'占位卡容器存在');
    // 侧栏入口在视图顶栏：收起后出现「展开侧栏」，点一下就恢复。
    await page.locator('#collapseSidebar').click();
    await page.locator('.app-shell.sidebar-collapsed').waitFor();
    assert.equal(await page.locator('#crewExpandSidebar').isVisible(),true,'收起侧栏后顶栏出现展开入口');
    await page.locator('#crewExpandSidebar').click();
    await page.locator('#appShell:not(.sidebar-collapsed)').waitFor();
    assert.equal(await page.locator('#crewExpandSidebar').isVisible(),false,'展开后收起入口隐藏');
    // ⋯ 菜单收着成员与 API、成员与产物和三档显示交接，并贴在 ⋯ 下方、不被协作页裁掉。
    await page.locator('#crewMenuBtn').click();
    const pageBox = await page.locator('#crewPage').boundingBox();
    const menuBox = await page.locator('#crewMenu').boundingBox();
    const menuBtnBox = await page.locator('#crewMenuBtn').boundingBox();
    assert.ok(pageBox && menuBox && menuBtnBox,'浮层与触发按钮都有几何');
    assert.ok(menuBox.y >= menuBtnBox.y + menuBtnBox.height - 1,`浮层贴在 ⋯ 下方 ${menuBox.y}`);
    assert.ok(Math.abs(menuBox.x + menuBox.width - (menuBtnBox.x + menuBtnBox.width)) <= 2,'浮层右缘对齐触发按钮');
    assert.ok(menuBox.x >= pageBox.x - 1 && menuBox.x + menuBox.width <= pageBox.x + pageBox.width + 1,'浮层横向不越出协作页');
    assert.ok(menuBox.y + menuBox.height <= pageBox.y + pageBox.height + 1,'浮层纵向不被 .crew-page 裁掉');
    // 桌面群聊右栏常显，菜单里不再重复一个点了没反应的「成员与产物」。
    assert.equal(await page.locator('#crewMenu [data-side]').isVisible(),false,'桌面群聊不出右栏入口');
    assert.equal((await page.locator('#crewMenu .crew-menu-item:visible').allTextContents()).join('|'),'成员与 API');
    assert.deepEqual(await page.locator('#crewMenu [data-handoff]').allTextContents(),['全部','只看交接','只看回复']);
    await page.locator('#crewMenu [data-handoff="handoff"]').click();
    assert.equal(await page.locator('#crewMenu [data-handoff="handoff"]').getAttribute('aria-pressed'),'true','点档位后菜单不收起');
    await page.locator('#crewMenu [data-handoff="all"]').click();
    await page.keyboard.press('Escape');
    await page.locator('#crewMenu').waitFor({state:'hidden'});
    await page.locator('[data-filter="director-fixture"]').click();
    const frame=page.frameLocator('iframe[title="导演的对话"]');
    await page.locator('iframe[title="导演的对话"][data-ready]').waitFor({timeout:15000});
    assert.equal(await frame.locator('#agentSelect').isEnabled(),false);
    for (const id of ['#permissionModeButton','#deepReasoningButton']) assert.equal(await frame.locator(id).isVisible(),false);
    await frame.locator('#attachButton').click();
    assert.equal(await frame.locator('[data-attach-kind="goal"]').count(),0);
    await frame.locator('#messageInput').click();
    const posted=page.waitForRequest(req=>req.url().endsWith('/api/chat') && req.method()==='POST');
    await frame.locator('#messageInput').fill('确认一下这一版镜头要求。');
    await frame.locator('#sendButton').click();
    const payload=(await posted).postDataJSON();
    assert.equal(payload.conversation_id,await page.locator('iframe[title="导演的对话"]').getAttribute('data-member-conversation'));
    assert.equal(payload.model_key,'online:director');
    await frame.locator('#messages .message-row.assistant .answer-content').filter({hasText:'收到'}).first().waitFor({timeout:15000});
    await frame.locator('#messages .message-row.assistant[data-message-id]:not([data-message-id=""])').nth(1).waitFor();
    await page.screenshot({path:path.join(output,'member-chat.png')});
    await page.setViewportSize({width:375,height:812});
    const composer = await frame.locator('#messageInput').boundingBox();
    assert.ok(composer && composer.x >= 0 && composer.x + composer.width <= 376 && composer.y + composer.height <= 813);
    await page.screenshot({path:path.join(output,'member-chat-mobile.png')});
    await page.locator('[data-filter=""]').click();
    await menu('[data-side]');
    await page.locator('#crewSide #crewArtifacts a').first().waitFor();
    await page.locator('#crewSide [data-side]').click();
    await page.screenshot({path:path.join(output,'group-chat-mobile.png')});
    await page.locator('[data-filter="director-fixture"]').click();
    await page.setViewportSize({width:1440,height:900});
    await frame.locator('#messageInput').fill('导演草稿');
    await page.locator('[data-filter="writer-fixture"]').click();
    const writer=page.frameLocator('iframe[title="提示词师的对话"]');
    await page.locator('iframe[title="提示词师的对话"][data-ready]').waitFor();assert.equal(await writer.locator('#messageInput').inputValue(),'');
    await page.locator('[data-filter="director-fixture"]').click();assert.equal(await frame.locator('#messageInput').inputValue(),'导演草稿');
    await page.locator('[data-filter=""]').click();assert.equal(await page.locator('#crewInput').isVisible(),true);
    await page.locator('[data-filter="director-fixture"]').click();
    await frame.locator('#messageInput').fill('');
    await page.context().grantPermissions(['clipboard-read','clipboard-write']);
    for (const [role, expected] of [['user','确认一下这一版镜头要求。'],['assistant',null]]) {
      const row=frame.locator(`#messages .message-row.${role}`).last();
      assert.deepEqual(await row.locator('.message-actions button').allTextContents(),['复制']);
      const text=expected ?? (await row.locator('.answer-content').textContent()).trim();
      await row.locator('[data-copy-message]').click();
      assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),text);
    }
    await frame.locator('#messageInput').fill('queue-browser-hold');
    await frame.locator('#sendButton').click();
    await frame.locator('#sendButton.is-stop').waitFor();
    await frame.locator('#messageInput').fill('刷新后仍在队列');
    const admitted = page.waitForResponse(r=>r.url().endsWith('/api/chat') && r.status()===202);
    await frame.locator('#sendButton[title="加入成员队列"]').click();
    assert.ok((await (await admitted).json()).member_queue_id);
    await page.locator('#crewQueueDetails summary').click();
    await page.locator('#crewQueueDetails li').filter({hasText:'刷新后仍在队列'}).waitFor();
    await page.reload();
    if (!await page.locator('#crewTab').isVisible()) await page.locator('#openSuperAgent').click();
    await enter();
    await page.locator('#crewQueueDetails summary').click();
    await page.locator('#crewQueueDetails li').filter({hasText:'刷新后仍在队列'}).waitFor();
    await page.locator('[data-filter="director-fixture"]').click();
    await frame.locator('#sendButton.is-stop').click();
    await page.locator('#crewQueueDetails').waitFor({state:'hidden'});
    // 成员页的右栏只能是整页覆盖：一列网格会把对话和右栏排成上下两行，成员对话只剩半截。
    const sideGeom = () => page.locator('#crewSide').evaluate(el => {
      const cs = getComputedStyle(el), r = el.getBoundingClientRect();
      const chat = el.closest('.crew-chat').getBoundingClientRect();
      return {display: cs.display, position: cs.position, h: Math.round(r.height), chatH: Math.round(chat.height),
        w: Math.round(r.width), chatW: Math.round(chat.width)};
    });
    const hiddenSide = await sideGeom();
    assert.ok(hiddenSide.display === 'none', `成员页默认收起右栏 ${JSON.stringify(hiddenSide)}`);
    await page.locator('#crewMenuBtn').click();
    assert.equal(await page.locator('#crewMenu [data-side]').isVisible(),true,'成员页保留右栏入口');
    await page.locator('#crewMenu [data-side]').click();
    await page.locator('#crewSide.crew-open').waitFor();
    const openSide = await sideGeom();
    assert.equal(openSide.position,'absolute',`成员页右栏是覆盖层 ${JSON.stringify(openSide)}`);
    assert.ok(Math.abs(openSide.h - openSide.chatH) <= 2 && Math.abs(openSide.w - openSide.chatW) <= 2,
      `成员页右栏铺满对话区 ${JSON.stringify(openSide)}`);
    assert.equal(await page.locator('#crewSide [data-side]').isVisible(),true,'覆盖层里有「返回对话」');
    await page.locator('#crewSide [data-side]').click();
    await page.waitForFunction(() => !document.querySelector('#crewSide')?.classList.contains('crew-open'));
    await page.locator('[data-filter=""]').click();
    // 切回群聊后右栏回到常显列，且不残留覆盖态。
    const groupSide = await sideGeom();
    assert.equal(groupSide.position,'static');
    assert.ok(Math.abs(groupSide.h - groupSide.chatH) <= 2,'群聊右栏与对话同高');
    // 窄容器里「成员与产物」仍然是右栏的唯一入口。
    await page.setViewportSize({width:375,height:812});
    await page.locator('#crewMenuBtn').click();
    assert.equal(await page.locator('#crewMenu [data-side]').isVisible(),true,'窄屏保留右栏入口');
    await page.locator('#crewMenu [data-side]').click();
    const narrowSide = await sideGeom();
    assert.equal(narrowSide.position,'absolute','窄屏右栏是覆盖层');
    await page.locator('#crewSide [data-side]').click();
    await page.setViewportSize({width:1440,height:900});
    assert.deepEqual(errors,[]);
    assert.ok(missing.every(url=>url.endsWith('/favicon.ico')),'404 只允许 favicon：'+missing.join(', '));
    console.log('PASS queued send, reload and drain; group and member chat, bound ordinary send, hidden GOAL, draft isolation, copy-only message actions, single-row header, member panel and menu');
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
