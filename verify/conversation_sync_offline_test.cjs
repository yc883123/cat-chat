// Execute the production sync scheduler with deterministic request failures.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = name => fs.readFileSync(path.join(__dirname, '../public/js', name), 'utf8')
  .replace(/^import .*;\r?\n/gm, '').replace(/^export /gm, '');
const tick = async () => { for (let i = 0; i < 30; i++) await Promise.resolve(); };
const noop = () => {};
function harness() {
  let now = 0, serial = 0, failRender = false;
  const timers = new Map(), requests = [], views = [], listeners = {};
  const state = { conversationId: 'a', conversations: [{ id: 'a' }], tasks: [], bootstrap: {} };
  const document = { visibilityState: 'visible', addEventListener: (name, fn) => { listeners[name] = fn; }, dispatchEvent: noop };
  const timeout = (fn, delay) => { const id = ++serial; timers.set(id, { fn, at: now + delay }); return id; };
  const context = vm.createContext({ console, state, document, AbortController, Set, Map,
    setTimeout: timeout, clearTimeout: id => timers.delete(id), window: { setTimeout: timeout, clearTimeout: id => timers.delete(id), addEventListener: noop },
    CustomEvent: function () {}, activeTaskStatuses: new Set(), updateDeepReasoningButton: noop,
    renderPermissionModeSwitch: noop, renderMemberQueue: noop,
    api: (url, options = {}) => new Promise((resolve, reject) => { requests.push({ url, options, resolve, reject }); }),
    renderMessages: rows => { if (failRender) { failRender = false; throw Error('fixture render failure'); } views.push(rows); },
  });
  vm.runInContext(source('08-conversations.js') + '\nrenderSidebar = () => {};', context);
  const advance = async ms => {
    const end = now + ms;
    for (;;) {
      const next = [...timers].sort((a, b) => a[1].at - b[1].at).find(([, timer]) => timer.at <= end);
      if (!next) break;
      now = next[1].at; timers.delete(next[0]); next[1].fn(); await tick();
    }
    now = end; await tick();
  };
  const detail = { id: 'a', updated_at: 2, messages: [{ id: 'm', role: 'assistant', content: 'new reply' }] };
  return { context, state, requests, views, document, listeners, detail, advance, failRender: () => { failRender = true; } };
}
const tests = [];
const test = (name, fn) => tests.push([name, fn]);
test('foreground idle sync uses real scheduler and repeats', async () => {
  const h = harness(); h.context.startConversationSync(); await h.advance(1800);
  assert.equal(h.requests.length, 1); h.requests[0].resolve(h.detail); await tick();
  assert.equal(h.views.length, 1); await h.advance(10000); assert.equal(h.requests.length, 2);
});
test('hung request releases lock and retries after finite wait', async () => {
  const h = harness(); h.context.startConversationSync(); await h.advance(1800);
  await h.advance(30000);
  assert.ok(h.requests.length >= 2, 'hung detail must not stop polling');
  assert.equal(h.requests[0].options.signal.aborted, true);
  h.requests.at(-1).resolve(h.detail); await tick(); assert.equal(h.views.length, 1);
  h.requests[0].resolve({ ...h.detail, messages: [{ content: 'late obsolete reply' }] }); await tick();
  assert.equal(h.views.at(-1)[0].content, 'new reply');
});
test('timeout includes a response body that never completes', async () => {
  const h = harness();
  const apiSource = source('01-core.js');
  const start = apiSource.indexOf('async function api(');
  const end = apiSource.indexOf('\nfunction toast(', start);
  h.context.FormData = class {};
  h.context.setServerStatus = noop;
  const signals = [];
  h.context.fetch = async (_url, options) => {
    signals.push(options.signal);
    return { ok: true, json: () => new Promise(() => {}) };
  };
  vm.runInContext(apiSource.slice(start, end), h.context);
  h.context.startConversationSync(); await h.advance(1800); await h.advance(30000);
  assert.ok(signals.length >= 2, 'body stall must not stop polling');
  assert.equal(signals[0].aborted, true);
  assert.equal(h.views.length, 0);
});
test('request failure releases lock and retries', async () => {
  const h = harness(); h.context.startConversationSync(); await h.advance(1800);
  h.requests[0].reject(Error('fixture offline')); await tick();
  assert.equal(h.state.syncInFlight, false);
  await h.advance(10000); h.requests[1].resolve(h.detail); await tick();
  assert.equal(h.views.length, 1);
});
test('render failure retries unchanged server data', async () => {
  const h = harness(); h.context.startConversationSync(); h.failRender(); await h.advance(1800);
  h.requests[0].resolve(h.detail); await tick(); assert.equal(h.views.length, 0);
  await h.advance(10000); h.requests[1].resolve(h.detail); await tick();
  assert.equal(h.views.length, 1, 'failed render must not commit snapshot');
});
test('navigation invalidates late sync detail', async () => {
  const h = harness(); const sync = h.context.syncCurrentConversation();
  h.context.beginConversationNavigation('b'); h.state.conversationId = 'b';
  h.requests[0].resolve(h.detail); await sync; assert.equal(h.views.length, 0);
});
test('local stream stays protected, member queue still syncs', async () => {
  const h = harness(); h.state.abortController = new AbortController();
  await h.context.syncCurrentConversation(); assert.equal(h.requests.length, 0);
  h.state.memberConversationId = 'a'; const sync = h.context.syncCurrentConversation();
  assert.equal(h.requests[0].url, '/api/conversations/a?member_queue_only=1');
  h.requests[0].resolve({ member_queue: [] }); await sync; assert.equal(h.views.length, 0);
});
test('hidden page resumes scheduling when visible', async () => {
  const h = harness(); h.context.startConversationSync();
  h.document.visibilityState = 'hidden'; h.listeners.visibilitychange(); await h.advance(30000);
  assert.equal(h.requests.length, 0); h.document.visibilityState = 'visible'; h.listeners.visibilitychange();
  await h.advance(0); assert.equal(h.requests.length, 1);
});
test('starter loading cannot prevent conversation sync from starting', async () => {
  const h = harness();
  const context = h.context;
  const functions = ['setAppView', 'initializeAppearance', 'restoreSidebarWidth', 'setSidebarScrollToActive',
    'syncAppearanceFromBootstrap', 'syncSidebarPrefsFromBootstrap', 'populateAppearanceSettings',
    'setServerStatus', 'populateModels', 'renderAgents', 'renderAgentManager', 'populateRuntimeSettings',
    'populateVisionSettings', 'populateSearchSettings', 'populateSkillSizeSetting', 'renderSkills',
    'renderProviders', 'renderMcp', 'renderUpdateStatus', 'restoreStudioViewFromPrefs', 'startTaskSync',
    'startMcpPoll', 'maybeShowOnboarding', 'startFastUpdatePoll'];
  for (const name of functions) context[name] = noop;
  context.$ = () => ({ textContent: '', hidden: false, disabled: false });
  context.$$ = () => [];
  context.migrateLegacyToolTemplates = async () => {};
  context.loadStarterPrompts = () => new Promise(() => {});
  context.loadTasks = context.loadProviderPresets = async () => {};
  vm.runInContext(source('05-bootstrap.js') + '\nrenderNetworkAccess = () => {}; loadConversationPromptPresets = loadConversations = async () => {};', context);
  void context.initialize();
  h.requests[0].resolve({ settings: {} }); await tick();
  assert.equal(h.state.syncPolling, true, 'starter request must not block sync startup');
});
(async () => {
  let failed = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log(`PASS ${name}`); }
    catch (error) { failed++; console.error(`FAIL ${name}: ${error.stack}`); }
  }
  if (failed) process.exitCode = 1;
})();
