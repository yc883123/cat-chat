// Local Edge E2E. The picker is replaced with a private browser directory;
// file handles, file streams, the model HTTP transport and Cat Chat are real.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const base = process.env.NAIBA_SMOKE_BASE;
const output = process.env.NAIBA_SMOKE_OUTPUT;
assert.equal(new URL(base).hostname, '127.0.0.1');

async function run(browser, width) {
  const page = await browser.newPage({viewport: {width, height: width === 375 ? 812 : 890}});
  page.setDefaultTimeout(7500);
  const errors = [], messages = [], requests = [];
  let accept = true;
  page.on('pageerror', e => errors.push(e.message));
  page.on('request', r => { if (r.method()==='POST') requests.push(new URL(r.url()).pathname); });
  page.on('dialog', d => {messages.push(d.message());return accept ? d.accept() : d.dismiss();});
  const check = () => assert.deepEqual(errors, []);
  const loc = q => page.locator(q);
  const cmd = name => loc(`[data-lr="${name}"]`);
  const text = () => loc('#lrText').inputValue();
  const click = async name => { await cmd(name).click();check(); };
  const wait = async label => {await page.waitForFunction(s => document.querySelector('#lrProgress').textContent.includes(s),label);check();};
  const calls = async () => (await (await page.request.get(`${base}/_fixture/calls`)).json()).calls;
  const tab = async name => {await loc(`[data-labeler-page-tab="${name}"]`).click();check();};
  const open = async module => {
    await page.evaluate(async m => {
      const studio = await import('/js/22-studio.js');
      studio.openStudioView({page:m});
      document.querySelector(`#studioPages [data-studio-page="${m}"]`).click();
    },module);
    await loc(`[data-studio-page-view="${module}"]`).waitFor();check();
  };
  const shot = async name => {
    const geometry = await loc('#labelerReverse').evaluate(node => {
      const r = node.getBoundingClientRect();
      return Array.from(node.querySelectorAll('button,select,textarea,summary,img,.lr-work,.lr-row')).filter(el => {
        const b=el.getBoundingClientRect();return b.width && (b.right>r.right+2 || b.left<r.left-2);
      }).map(el=>el.id||el.className||el.textContent.slice(0,24));
    });
    assert.deepEqual(geometry,[]);check();
    await page.screenshot({path:path.join(output,`reverse-${width}-${name}.png`)});
  };
  const choose = async (button,value) => {
    await button.click();const menu=loc('.work-effort-menu');await menu.waitFor();
    await menu.locator(`[data-reasoning-effort="${value}"]`).click();
    await menu.waitFor({state:'hidden'});assert.equal(await button.getAttribute('data-choice'),value);check();
  };
  const count = route => requests.filter(r => r===route).length;
  const read = name => page.evaluate(async name => (await (await window.testDir.getFileHandle(name)).getFile()).text(),name);
  const write = (name,value) => page.evaluate(([name,value])=>window.put(name,value),[name,value]);
  const select = async index => {await loc('#lrSelect').selectOption({index});check();};
  try {
    await page.goto(base,{waitUntil:'load'});
    await page.waitForFunction(()=>document.querySelector('#modelSelect').value);
    const initial=(await calls()).length;
    await open('labeler');await tab('reverse');
    await page.waitForFunction(()=>document.querySelector('#lrModel').value==='vision-demo');
    assert.ok(!(await loc('#labelerColumns').isVisible()));
    assert.ok(!(await loc('#labelerPanes .labeler-view-tabs').isVisible()));
    await shot('empty');
    if (width===375) await loc('#lrSettings summary').click();
    const reverse = loc('#lrSettings [data-work-effort]');
    await choose(reverse,'xhigh');
    await loc('#lrSystem').fill('固定系统规则');await loc('#lrNote').fill('只说构图');
    await click('settings');
    if (width===375) await loc('#lrSettings summary').click();
    await page.evaluate(async()=>{
      const root=await navigator.storage.getDirectory();const dir=await root.getDirectoryHandle('样片',{create:true});
      window.testDir=dir;
      window.put=async(name,content,folder=dir)=>{const h=await folder.getFileHandle(name,{create:true});const w=await h.createWritable();await w.write(content);await w.close();};
      window.showDirectoryPicker=async()=>window.testDir;
      const c=document.createElement('canvas');c.width=480;c.height=240;const ctx=c.getContext('2d');
      for (const i of [12,11,2,1,10,8,5,3,6,4,9,7]) {
        ctx.fillStyle='#b7dac6';ctx.fillRect(0,0,480,240);ctx.fillStyle='#edb473';ctx.beginPath();ctx.arc(150,130,78,0,Math.PI*2);ctx.fill();
        ctx.fillStyle='#244c45';ctx.font='bold 45px sans-serif';ctx.fillText(`样片 ${i}`,212,120);
        const blob=await new Promise(res=>c.toBlob(res,'image/png'));await window.put(`${i}.png`,blob);
        if(i<4)await window.put(`${i}.txt`,`原文 ${i}\r\n第二行`);
      }
      await window.put('4.txt',' \r\n ');
    });
    await click('folder');await wait('已添加 12');
    assert.equal(count('/api/labeler/uploads'),0);
    assert.ok((await loc('#lrSelect option').nth(1).textContent()).includes('2.png'));
    assert.ok((await loc('#lrSelect option').nth(9).textContent()).includes('10.png'));
    await select(4);await click('single');await wait('完成 1');
    assert.match(await text(),/第二段保留换行/);
    const changed='手改的第 5 张\n\n新的一行';await loc('#lrText').fill(changed);
    await select(0);assert.equal(await text(),'原文 1\n第二行');await select(4);assert.equal(await text(),changed);
    await tab('custom');await tab('reverse');assert.equal(await text(),changed);
    await click('batch');await wait('完成 9');
    assert.match(messages.at(-1),/直接保存草稿 1 张，跳过已有正文 3 张.*还需反推 8 张/);
    const called = (await calls()).slice(initial);
    assert.equal(called.length,9);assert.equal(count('/api/labeler/uploads'),9);
    assert.ok(called.every(r=>r.effort==='xhigh' && r.images===1 && r.system==='固定系统规则' && r.prompt.includes('只说构图')));
    assert.equal(await read('5.txt'),changed);
    for(let i=1;i<4;i++)assert.equal(await read(`${i}.txt`),`原文 ${i}\r\n第二行`);
    assert.match(await read('4.txt'),/试图/);assert.equal(await text(),changed);
    await shot('done');
    await click('folder');await wait('已有正文 12');await click('batch');await wait('跳过已有正文 12');
    assert.equal((await calls()).length,initial+9);
    await loc('#lrCover').check();accept=false;await click('batch');await wait('已取消');accept=true;
    assert.equal(await loc('#lrCover').isChecked(),false);assert.equal((await calls()).length,initial+9);
    await loc('#lrText').fill('仅在页面里的手改稿');await write('1.txt','外部刚刚修改');
    await click('save');await wait('需检查 1');assert.equal(await read('1.txt'),'外部刚刚修改');assert.equal(await text(),'仅在页面里的手改稿');
    const dl=page.waitForEvent('download');await click('txt');const f=await dl;assert.equal(fs.readFileSync(await f.path(),'utf8'),'仅在页面里的手改稿');
    const dlZip=page.waitForEvent('download');await click('zip');const zip=await dlZip;assert.ok(fs.statSync(await zip.path()).size>100);
    await page.evaluate(async()=>{
      const dir=await (await navigator.storage.getDirectory()).getDirectoryHandle('空白测试',{create:true});
      const b=await (await window.testDir.getFileHandle('1.png')).getFile();
      for(const n of ['1.png','2.png','3.png','4.png','4.jpg'])await window.put(n,b,dir);
      await window.put('1.txt','旧文件',dir);await window.put('2.txt',' \n',dir);window.testDir=dir;
    });
    await click('folder');await wait('已添加 5');
    await loc('.lr-more summary').click();await click('blank');await wait('新建 1');
    assert.equal(await read('1.txt'),'旧文件');assert.equal(await read('2.txt'),' \n');assert.equal(await read('3.txt'),'');
    assert.equal(await page.evaluate(async()=>{try{await window.testDir.getFileHandle('4.txt');return true;}catch{return false;}}),false);
    assert.equal((await calls()).length,initial+9);assert.equal(count('/api/labeler/uploads'),9);
    await select(2);await loc('#lrText').fill('写入失败也保留');
    await page.evaluate(()=>{window.testDir.queryPermission=async()=> 'denied';});
    await click('save');await wait('需检查');assert.equal(await read('3.txt'),'');assert.equal(await text(),'写入失败也保留');
    await page.evaluate(()=>delete window.testDir.queryPermission);await click('save');await wait('写入 1');
    assert.equal(await read('3.txt'),'写入失败也保留');assert.equal((await calls()).length,initial+9);
    await click('images').catch(()=>{});
    await loc('#lrFiles').setInputFiles({name:'外加.png',mimeType:'image/png',buffer:Buffer.from(await page.evaluate(async()=>Array.from(new Uint8Array(await (await (await window.testDir.getFileHandle('1.png')).getFile()).arrayBuffer()))))});
    await wait('已添加 1 张');assert.ok(!await cmd('save').isVisible());
    await loc('.lr-more summary').click();await click('clear');
    const buffer=Buffer.from(await page.evaluate(async()=>Array.from(new Uint8Array(await (await (await window.testDir.getFileHandle('1.png')).getFile()).arrayBuffer()))));
    const two = ['a','b'].map(n=>({name:`${n}.png`,mimeType:'image/png',buffer}));
    await loc('#lrFiles').setInputFiles(two);await wait('已添加 2 张');
    assert.ok(!await loc('#lrCoverBox').isVisible());
    const beforeStop=(await calls()).length;
    let resume;
    const gate=new Promise(r=>{resume=r;});
    await page.route('**/api/labeler/reverse',async route=>{await gate;await route.continue();},{times:1});
    const started=page.waitForRequest(r=>r.url().endsWith('/api/labeler/reverse'));
    await click('batch');await started;await click('next');await click('stop');resume();
    await wait('已停止');assert.equal((await calls()).length,beforeStop+1);assert.equal(await text(),'');
    await click('prev');assert.match(await text(),/第二段保留换行/);await click('next');
    let release;
    const paused=new Promise(r=>{release=r;});
    await page.route('**/api/labeler/reverse',async route=>{await paused;await route.continue();},{times:1});
    const running=page.waitForRequest(r=>r.url().endsWith('/api/labeler/reverse'));
    await click('single');await running;await loc('#lrText').fill('请求途中手改');release();
    await cmd('candidate').waitFor();assert.equal(await text(),'请求途中手改');
    await click('candidate');assert.match(await text(),/试图/);
    await page.route('**/api/labeler/reverse',r=>r.abort('connectionreset'),{times:1});
    const sent=count('/api/labeler/reverse');await click('single');await wait('失败 1');
    assert.match(await loc('#lrFeedback').textContent(),/结果未确认/);assert.equal(count('/api/labeler/reverse'),sent+1);
    assert.match(await text(),/试图/);
    await tab('preset');assert.ok(await loc('#labelerColumns').isVisible());
    const primary=loc('#labelerMainModelRow [data-work-effort]');await choose(primary,'low');
    await tab('custom');await loc('#labelerConcurrencyEnabled').check();
    const worker=loc('[data-work-effort="labeler-worker"]').first();
    await choose(worker,'high');await choose(loc('[data-work-effort="labeler-supervisor"]'),'off');
    await tab('reverse');assert.equal(await reverse.getAttribute('data-choice'),'xhigh');
    await open('writer');const writer=loc('#writerWriting [data-work-effort]');await choose(writer,'low');
    await open('novel');const novel=loc('#novelWriting [data-work-effort]');await choose(novel,'max');
    await open('writer');await page.waitForFunction(()=>document.querySelector('#writerWriting [data-work-effort]')?.dataset.choice==='low');
    await open('library');await choose(loc('.studio-model-row [data-work-effort]'),'medium');
    await loc('#studioModelSelect').selectOption('plain-demo');
    await loc('.studio-model-row [data-work-effort]').click();
    await loc('.work-effort-menu [data-reasoning-effort=low]').waitFor();
    assert.equal(await loc('.work-effort-menu [data-reasoning-effort=max]').count(),0);
    await page.keyboard.press('Escape');check();
    const workflow={id:'cw-test-effort',name:'测试提示词转换',workflow_fingerprint:'effort-fp',node_count:1,param_count:1,
      prompt:{'3':{class_type:'Textbox',inputs:{text:''}}},
      params:[{node_id:'3',field_name:'text',field_type:'text',control:'multiline',role:'positive_prompt',label:'提示词',default:''}]};
    await page.route('**/api/comfyui/**',route=>{
      const p=new URL(route.request().url()).pathname;
      const result={'/api/comfyui/health':{ok:true,url:'http://127.0.0.1:8188',devices:[]},
        '/api/comfyui/models':{models:[],loras:[]},'/api/comfyui/workflows':{workflows:[workflow]},
        [`/api/comfyui/workflows/${workflow.id}`]:{workflow},'/api/comfyui/tasks':{tasks:[]},'/api/comfyui/batches':{batches:[]}};
      return route.fulfill({json:result[p]||{}});
    });
    await open('comfyui');
    await loc('#comfyuiPanes [data-comfyui-pane="batch"]').click();
    await loc('[data-batch-select="workflow"]').first().selectOption(workflow.id);
    await loc('[data-batch-item="script"]').first().fill('海面上有一只帆船。');
    await loc('[data-batch-field="convertProvider"]').selectOption('online:generation');
    await loc('[data-batch-field="convertModel"]').selectOption('vision-demo');
    await choose(loc('[data-work-effort="comfyui-convert"]'),'high');
    const converted=page.waitForRequest(r=>r.url().endsWith('/api/studio/generate'));
    await loc('[data-batch-action="convert-item"]').first().click();
    assert.equal((await converted).postDataJSON().reasoning_effort,'high');
    await page.waitForFunction(()=>document.querySelector('[data-batch-item="prompt"]')?.value.includes('试图'));
    assert.equal((await calls()).at(-1).effort,'high');
    check();
    console.log('PASS',width,'12 images, drafts, conflicts, retry, stop, uncertain, all five effort controls and real conversion payload');
  } catch (e) {
    console.error(errors, messages.slice(-2),await loc('#lrProgress').textContent());
    await page.screenshot({path:path.join(output,`failure-${width}.png`)});throw e;
  } finally {await page.close({runBeforeUnload:false});}
}
(async()=>{const browser=await chromium.launch({channel:'msedge',headless:true});
  try {for(const w of [1280,375]) await run(browser,w);} finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
