// Run via _serve_writing.py. Only the model is replaced; saves, task receipts and polling use HTTP.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const { NAIBA_SMOKE_BASE: base, NAIBA_SMOKE_OUTPUT: dir } = process.env;
assert.ok(base && dir && new URL(base).hostname === '127.0.0.1');

async function test(browser, width) {
  const page = await browser.newPage({ viewport: {width, height: width === 375 ? 812 : 900}, acceptDownloads: true });
  const errors = [];
  page.setDefaultTimeout(8500);
  await page.route('**/favicon.ico', route => route.fulfill({status: 204}));
  await page.route('**/api/file?*path=test-wallpaper.webp', route => route.fulfill({
    path: path.join(__dirname, '..', 'public', 'skins', '01_DeepSeek.webp'),
  }));
  page.on('pageerror', err => errors.push(err.stack));
  page.on('console', msg => { if (msg.type() === 'error') errors.push(msg.text()); });
  page.on('dialog', dialog => dialog.accept(dialog.type() === 'prompt' ? '第三集换成证人出庭' : undefined));
  page.on('response', r => { if (r.status() >= 400) errors.push(`${r.status()} ${r.url()}`); });
  const clean = () => assert.deepEqual(errors, []);
  const el = selector => page.locator(selector);
  const btn = label => page.getByRole('button', {name: label, exact: true});
  const click = async label => { await btn(label).click(); clean(); };
  const visible = async selector => { await el(selector).waitFor({state:'visible'}); clean(); };
  const shot = async tag => {
    const overflowing = await page.locator('.writing-desk:visible').evaluate(d => [d.scrollWidth, d.clientWidth]);
    assert.ok(overflowing[0] <= overflowing[1] + 2, `横向溢出 ${tag} ${overflowing}`);
    await page.screenshot({path: path.join(dir, `writing-${width}-${tag}.png`), animations:'disabled'});
    clean();
  };
  const checkWritingBackground = async tag => {
    const initial = page.viewportSize();
    const shell = el('.writing-desk:visible > .wd-shell');
    const appearance = await page.evaluate(async () => (await import('/js/01-core.js')).state.appearance);
    for (const [theme, skin, wallpaper] of [['dark', '01_deepseek', false], ['light', 'violet', true]]) {
      await page.evaluate(async ({theme, skin, wallpaper}) => {
        const {applyAppearance, applyChatBackground, localFileUrl, modelSkinImageUrl} = await import('/js/01-core.js');
        applyAppearance({theme, skin}, {cache:false});
        const source = wallpaper ? 'test-wallpaper.webp' : '';
        applyChatBackground({image:source, opacity:1});
        const image = new Image();
        image.src = wallpaper ? localFileUrl(source) : modelSkinImageUrl(skin);
        await image.decode();
      }, {theme, skin, wallpaper});
      const glass = await shell.evaluate(node => {
        const styles = getComputedStyle(node);
        const ctx = document.createElement('canvas').getContext('2d');
        ctx.fillStyle = styles.backgroundColor;
        ctx.fillRect(0, 0, 1, 1);
        return {rgba:[...ctx.getImageData(0, 0, 1, 1).data], blur:styles.backdropFilter};
      });
      assert.match(glass.blur, /blur\(/);
      assert.ok(glass.rgba[3] >= 180 && glass.rgba[3] < 255 && (theme === 'dark' ? glass.rgba[0] < 80 : glass.rgba[0] > 200));
      await shot(`${tag}-${theme}`);
      if (width === 1280) {
        await page.setViewportSize({width:768,height:1024});
        await shot(`${tag}-${theme}-tablet`);
        await page.setViewportSize(initial);
      }
    }
    await page.evaluate(async appearance => {
      const {applyAppearance, applyChatBackground} = await import('/js/01-core.js');
      applyChatBackground({image:''});
      applyAppearance(appearance, {cache:false});
    }, appearance);
    assert.deepEqual(await shell.evaluate(node => [getComputedStyle(node).backgroundColor, getComputedStyle(node).backdropFilter]), ['rgba(0, 0, 0, 0)', 'none']);
  };
  const open = async module => {
    await page.evaluate(async m => {
      const studio = await import('/js/22-studio.js');
      studio.openStudioView();
      studio.setStudioPage(m);
    }, module);
    await visible(`#${module}Writing .wd-content > div`);
  };
  try {
    await page.goto(base);
    await page.waitForFunction(() => document.querySelector('#modelSelect')?.value);
    await open('writer');
    await visible('#writerWriting [name=idea]');
    await shot('home');
    assert.equal(await el('#writerColumns').isVisible(), false);
    const idea = el('#writerWriting [name=idea]');
    await idea.fill('末日的外卖员只剩一份晚餐。');
    await click('帮我完善创意');
    await visible('[data-candidate]');
    await click('采用并继续');
    await page.getByText('当前使用的提案', {exact:true}).waitFor();
    await checkWritingBackground('writer-story');
    await click('试写第一章');
    await visible('[name=candidate]');
    const opening = await el('[name=candidate]').inputValue();
    assert.ok(opening.includes('小票还热着'));
    await click('保留为第一章');
    await page.getByText('已保留开篇', {exact:false}).waitFor();
    await click('生成故事大纲');
    await visible('[data-candidate]');
    await click('采用并继续');
    await visible('[name=directoryCount]');
    await el('[name=directoryCount]').fill('2');
    await click('生成章节目录');
    await visible('[data-structured="0"]');
    await click('确认目录并登记第一章');
    await btn('写第 2 章').waitFor();
    await shot('outline');
    await click('写第 2 章');
    await page.waitForFunction(() => document.querySelector('#writerDraftContent')?.value.includes('餐馆的灯灭了'));
    assert.ok((await el('#writerDraftTitle').textContent()).includes('第2章'));
    await page.waitForFunction(() => document.querySelector('#writerPipelineStatus')?.textContent.includes('完成'));
    await click('构思与目录');
    await visible('#writerWriting .wd-project');
    await click('大纲与目录');
    await el('[data-wd="chapter"][data-value="1"]').evaluate(b => b.closest('details').open = true);
    await el('[data-wd="chapter"][data-value="1"]').click();
    await page.waitForFunction(expected => document.querySelector('#writerDraftContent')?.value === expected, opening);
    clean();
    await el('#writerDraftContent').evaluate(e => { e.focus(); e.setSelectionRange(0,2); });
    await click('创作助手');
    const effort = el('.wd-drawer[open] [data-work-effort="writer"]');
    await effort.click();
    await el('.work-effort-menu [data-reasoning-effort="low"]').click();
    assert.equal(await effort.getAttribute('data-choice'), 'low');
    await click('润色');
    await click('生成改稿候选');
    await btn('采用修改').waitFor();
    await click('采用修改');
    await page.waitForFunction(expected => document.querySelector('#writerDraftContent')?.value === '明天见' + expected.slice(2), opening);
    await click('版本对比');
    await el('.wd-drawer[open] summary').click();
    await click('使用这一版');
    await page.waitForFunction(expected => document.querySelector('#writerDraftContent')?.value === expected, opening);
    await open('novel');
    await shot('script-home');
    await el('#novelWriting [name=idea]').fill('写一部六集悬疑剧');
    await click('生成分集大纲');
    await visible('#novelWriting [data-candidate]');
    assert.equal(await el('#novelWriting [data-structured]').count(), 6);
    await click('采用并继续');
    await visible('.wd-toc');
    if (!await el('.wd-toc').evaluate(d => d.open)) await el('.wd-toc summary').click();
    await click('第 3 集 · 门牌3');
    await btn('写第 3 集').waitFor();
    await click('改这一集的大纲');
    await visible('#novelWriting [data-candidate]');
    await el('#novelWriting [data-candidate] [name=ending]').fill('证人出庭');
    await click('采用并继续');
    await page.waitForFunction(() => document.querySelector('#novelWriting [name=plan]')?.value.includes('证人出庭'));
    await click('写第 3 集');
    await click('采用剧本');
    await visible('#novelWriting [name=body]');
    await shot('episode');
    assert.equal(await el('#novelWriting [name=scene] option').count(), 2);
    await click('新写一部');
    await click('已有剧本');
    const raw = '🚲前文\n骑手：再见。\n原样保留。';
    await el('#novelWriting [name=raw]').fill(raw);
    await click('预览分集分场');
    await visible('[data-parts]');
    await click('确认导入并编辑');
    const editor = el('#novelWriting [name=body]');
    await editor.waitFor();
    assert.equal(await editor.inputValue(), raw);
    await editor.evaluate(e => { const a=e.value.indexOf('再见'); e.focus(); e.setSelectionRange(a, a+2); });
    await click('创作助手');
    await click('改对白');
    await click('生成改稿候选');
    await btn('采用修改').waitFor();
    assert.equal(await editor.inputValue(), raw);
    await click('采用修改');
    await page.waitForFunction(() => document.querySelector('#novelWriting [name=body]')?.value.includes('明天见'));
    assert.equal(await editor.inputValue(), raw.replace('再见','明天见'));
    await click('版本对比');
    await el('.wd-drawer[open] summary').click();
    await click('使用这一版');
    await page.waitForFunction(s => document.querySelector('#novelWriting [name=body]')?.value === s, raw);
    await editor.fill(raw + '尚未保存');
    await page.getByText('本机已暂存，尚未保存到作品', {exact:true}).waitFor();
    // 模拟升级前停在剧本编辑器。首次只看首页，没点「继续写」也不应覆盖原位置。
    const previous = await page.evaluate(() => {
      localStorage.setItem('naibaWriting:novel:landing', JSON.stringify({home:false}));
      return localStorage.getItem('naibaNovelLastBookId');
    });
    await page.reload();
    await page.waitForFunction(() => document.querySelector('#modelSelect')?.value);
    await open('novel');
    await visible('#novelWriting [data-recent] h3');
    assert.equal(await el('#novelWriting .wd-recent button').first().getAttribute('data-value'), previous);
    await shot('upgrade');
    await page.reload();
    await page.waitForFunction(() => document.querySelector('#modelSelect')?.value);
    await open('novel');
    await page.waitForFunction(() => document.querySelector('#novelWriting [name=body]')?.value.endsWith('尚未保存'));
    await click('保存为新版本');
    await page.getByText('已保存到作品', {exact:true}).first().waitFor();
    const download = page.waitForEvent('download');
    await click('全剧导出');
    const file = await download;
    assert.equal(require('node:fs').readFileSync(await file.path(), 'utf8'), raw + '尚未保存');
    // The EXE consumes a concrete path. Spy only on the native save dialog, not the export endpoint.
    await page.evaluate(() => { window.pywebview = {api:{naibaSaveFileAs(path,name) { window.lastWritingExport = {path,name}; return {ok:true}; }}}; });
    await click('全剧导出');
    await page.waitForFunction(() => window.lastWritingExport?.name.endsWith('.txt'));
    const native = await page.evaluate(() => { const out = window.lastWritingExport; delete window.pywebview; return out; });
    assert.ok(path.resolve(native.path).startsWith(path.resolve(dir) + path.sep));
    assert.equal(require('node:fs').readFileSync(native.path, 'utf8'), raw + '尚未保存');
    await click('新写一部');
    await click('小说改编');
    await el('#novelWriting [name=raw]').fill('第1章 旧事\n雨落了。\n第2章 新证\n快递来了。\n第3章 未选\n隐藏。');
    await click('选择原文章节');
    await el('[name=last]').fill('2');
    await click('选中范围');
    await visible('[data-snapshot] strong');
    await el('[name=count]').fill('2');
    await click('生成分集大纲');
    await visible('#novelWriting [data-candidate]');
    assert.equal(await el('[data-structured="0"] [name=refs]').inputValue(), '1,2');
    await click('采用并继续');
    await visible('.wd-toc');
    await shot('adaptation');
    await click('故事与原文');
    await checkWritingBackground('novel-story');
    await click('查看取材原文');
    await visible('[data-original] .wd-source');
    const source = await el('[data-original]').textContent();
    assert.ok(source.includes('快递来了') && !source.includes('隐藏。'));
    await click('分集大纲');
    await click('锁定本集');
    await btn('解锁').waitFor();
    assert.equal(await el('.wd-story [name=plan]').isEditable(), false);
    await click('解锁');
    await btn('锁定本集').waitFor();
    await click('写第 1 集');
    await click('采用剧本');
    await editor.waitFor();
    await click('创作助手');
    await click('审查这段文字');
    await btn('去修改').waitFor();
    await click('去修改');
    await page.waitForFunction(() => {
      const input = document.querySelector('#novelWriting [name=body]');
      return input && document.activeElement === input && input.selectionEnd > input.selectionStart;
    });
    assert.equal(await editor.evaluate(e => e.value.slice(e.selectionStart,e.selectionEnd)), '第1');
    clean();
    console.log(`PASS writing ${width}: trial → chapter 2, episode 3, selection, history, restore, export, sources, lock, review`);
  } catch (error) {
    console.error(errors, await page.locator('[data-studio-page-view]:visible').innerText().then(s => s.slice(0,1200)).catch(() => ''));
    await page.screenshot({path:path.join(dir, `writing-${width}-failed.png`)});
    throw error;
  } finally { await page.close(); }
}
(async () => {
  const browser = await chromium.launch({channel:'msedge',headless:true});
  try { for (const width of [1280, 375]) await test(browser, width); }
  finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
