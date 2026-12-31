const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const read = file => fs.readFileSync('public/' + file, 'utf8');

// Link the real graph, without evaluating optional features or making network requests.
async function checkGraph() {
  const modules = new Map();
  function load(file) {
    if (!modules.has(file)) modules.set(file, new vm.SourceTextModule(read('js/' + file), { identifier: file }));
    return modules.get(file);
  }
  const link = path => load(path.replace(/^\.\//, ''));
  await load('main.js').link(link);
  for (const name of ['22-studio.js', '31-local-models.js', '35-crew-chat.js']) {
    assert(!modules.has(name), `unexpected static import: ${name}`);
    await load(name).link(link);
  }
}

function checkStorage(value) {
  const data = new Map([['naibaChatSkillIds', value], ['naibaChatSkillMode', 'auto']]);
  const localStorage = {getItem(key) { return data.get(key) ?? null; }};
  const source = read('js/01-core.js').replace(/^import .*;\r?$/gm, '').replace(/^export /gm, '');
  const ctx = { localStorage, location: {search:''}, window:{}, document:{querySelector:()=>null,querySelectorAll:()=>[]}, URLSearchParams, console };
  vm.runInNewContext(source + '\nglobalThis.result = storedSkillIds;', ctx);
  assert.deepEqual(Array.from(ctx.result), []);
  assert.equal(data.get('naibaChatSkillIds'), value);
  assert.equal(data.get('naibaChatSkillMode'), 'auto');
}

function checkBindings() {
  const source = read('js/15-bind-events.js');
  const steps = [], errors = [];
  const ctx = { window: { naibaStartup: { record: name => errors.push(name), show() {} } } };
  for (const name of ['bindNavigation','bindChatState','bindContextMenus','bindModelSettings','bindAppearance',
                      'bindConversationEvents','bindSidebarEvents','bindSettingsEvents','bindOnebotSettingsEvents']) {
    ctx[name] = () => { steps.push(name); if (name === 'bindChatState') throw new Error('fixture'); };
  }
  const block = source.slice(source.indexOf('function runStep('), source.indexOf('function bindNavigation('));
  vm.runInNewContext(block.replace('export function', 'function') + '\nbindEvents();', ctx);
  assert.equal(steps[0], 'bindNavigation');
  assert.deepEqual(errors, ['对话状态']);
  assert(steps.includes('bindConversationEvents') && steps.includes('bindSettingsEvents'));
}

function checkGuard() {
  const source = read('index.html').split('<script id="startupGuard">')[1].split('</script>')[0];
  const storage = new Map();
  function load(draft, files) {
    let panel, reloads = 0;
    const listeners = {};
    const document = {
      addEventListener() {}, querySelectorAll: () => [],
      getElementById: id => id === 'messageInput' ? {value:draft} : id === 'pendingFiles' ? {childElementCount:files} : null,
      createElement: () => ({style:{},setAttribute(){},append(...children){this.children=children;}}),
      body:{append(el){panel=el;}},
    };
    const window = {addEventListener: (type, callback) => listeners[type] = callback};
    const location = {pathname:'/', href:'http://localhost/', replace(url){assert(new URL(url).searchParams.has('_r')); reloads++;}};
    vm.runInNewContext(source, {window,document,location,URL,sessionStorage:{getItem:k=>storage.get(k), setItem:(k,v)=>storage.set(k,v)},
      performance:{getEntriesByType:()=>[]}, console:{error(){}},setTimeout:(fn,ms)=>{if(!ms)fn();},clearTimeout(){}});
    window.naibaStartup.begin();
    listeners.error({target:{tagName:'SCRIPT',src:'/js/main.js'}});
    listeners.unhandledrejection({reason:'same fault'});
    if (panel) assert.deepEqual(panel.children.map(el=>el.textContent), ['页面加载失败','重新加载','复制错误信息']);
    return [reloads,Boolean(panel)];
  }
  assert.deepEqual(load('草稿',0),[0,true]);
  assert.deepEqual(load('',1),[0,true]);
  assert.deepEqual(load('',0),[1,false]);
  assert.deepEqual(load('',0),[0,true]);
}

async function checkHistoryPages() {
  const requests = [];
  const state = { conversations: [{id: 'b'}], conversationId: 'a' };
  const context = { state, isConversationOpenCurrent: () => true, conversationOpenGeneration: () => 1,
    conversationModelGeneration: () => 0, mergeConversationModelSelection: item => item,
    api: url => new Promise((resolve, reject) => requests.push({url, resolve, reject})),
    renderSidebar() {}, renderComposerWorkspace() {}, toast: assert.fail };
  const source = read('js/08-conversations.js');
  vm.runInNewContext(source.slice(source.indexOf('let listRevision'), source.indexOf('export function formatRelativeTime'))
    .replace('export async function', 'async function'), context);
  const first = {conversations:[{id:'a', updated_at:10}], has_more:true};
  const load = () => context.loadConversations({startupHeaders:{'X-Cat-Startup':'1'}});
  const one = load();
  requests.shift().resolve(first); await one;
  const old = requests.shift();
  assert.match(old.url, /before=10%3Aa/);
  const two = load();
  requests.shift().resolve(first); await two;
  state.conversations[0].title = 'edited';
  old.resolve({conversations:[{id:'stale'}]});
  requests.shift().resolve({conversations:[{id:'a', title:'old'}, {id:'b'}]});
  await new Promise(setImmediate);
  assert.deepEqual(Array.from(state.conversations, row => row.id), ['a', 'b']);
  assert.equal(state.conversations[0].title, 'edited');
  const three = load(); requests.shift().resolve(first); await three;
  state.conversations = [{id:'new'}];
  requests.shift().reject(new Error('offline page'));
  await new Promise(setImmediate);
  requests.shift().resolve({conversations:[{id:'a'}, {id:'b'}, {id:'new'}]});
  await new Promise(setImmediate);
  assert.deepEqual(Array.from(state.conversations, row => row.id), ['new', 'b']);
}

checkGraph().then(async () => {
  await checkHistoryPages();
  for (const value of ['{','null','{}','123']) checkStorage(value);
  checkBindings();
  checkGuard();
}).catch(error => { console.error(error); process.exitCode = 1; });
