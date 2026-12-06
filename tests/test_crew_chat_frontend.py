"""Exercise the actual crew tab modules with delayed API replies and isolated form controls."""
from pathlib import Path
import json
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
HARNESS = r'''
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const body = JSON.parse(fs.readFileSync(0, 'utf8'));
const source = fs.readFileSync('public/js/' + body.module, 'utf8').replace(/^import .*;\r?\n/gm,'').replace(/^export /gm,'');
const elements = new Map();
function element(id = '') {
  return {id, textContent:'', value:'', hidden:false, dataset:{}, listeners:{}, children:[],
    get innerHTML(){return this.html || '';}, set innerHTML(html){this.html=html;this.children=[];},
    append(el){this.insertBefore(el,null);},
    addEventListener(k,fn){this.listeners[k]=fn;}, replaceChildren(...els){this.innerHTML=els.map(el=>el.outerHTML).join('');}, focus(){},
    insertBefore(el,before){el.remove();const i=this.children.indexOf(before);this.children.splice(i<0?this.children.length:i,0,el);el.parent=this;},
    remove(){if(this.parent){this.parent.children=this.parent.children.filter(el=>el!==this);this.parent=null;}},
    setAttribute(){}, closest:$, querySelectorAll(){return [];}, querySelector:$, classList:{toggle(){}}};
}
const $ = selector => {
  if (!elements.has(selector)) elements.set(selector,element(selector.replace(/^#/,'')));
  return elements.get(selector);
};
const ctx = {location:{href:"http://fixture.invalid/"},messageElement:(m,tmp,opts)=>{
    // 近似真实 message-row：头部能接上下文、正文能追加审批卡，outerHTML 反映追加结果。
    const body={html:'',insertAdjacentHTML(pos,markup){this.html+=markup;}},
      header={html:'',insertAdjacentHTML(pos,markup){this.html+=markup;}};
    const row={__html:JSON.stringify(m),__copyText:m.content||'',
      get innerHTML(){return this.__html;}, set innerHTML(html){this.__html=html;},
      get outerHTML(){return this.__html+'<body>'+(body.html||'')+'</body>'+header.html;},
      querySelector(selector){ return selector==='.message-body' ? body : selector==='.message-header' ? header : null; },
      querySelectorAll:()=>[]};
    Object.defineProperty(row,'__body',{get:()=>body.html,set:v=>{body.html=v;}});
    return row;
  },assert,$,AbortController, FormData, Promise, URL, process,console,
  state:{bootstrap:{model_profiles:[{id:'P',model_key:'online:P',model:'first'},{id:'Q',model_key:'online:Q',model:'last'}]},appView:'super-agent',taskManagerTab:'crew'},
  escapeHtml:s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;'),
  agentAvatarSrc:()=>'',agentAvatarEmoji:()=>'',onProvidersChanged:()=>()=>{},sidebarDesktop:()=>true,
  setTimeout:()=>1,clearTimeout(){}, document:{visibilityState:'visible',dispatchEvent(){},addEventListener(){},created:[],
    createElement(tag){ const el=Object.assign(element(),{tag}); this.created.push(el); return el; },
    querySelectorAll(selector){
      // 只实现等待节点查询：把已渲染卡片里的 [data-approval-wait] 报回来，写入即回写那段 HTML，
      // 这样「原地改文本、不重建卡片」在夹具里也是可观察的。
      const found=[];
      const scan=[...elements.values(),...this.created];
      for(const el of scan){
        // 卡片正文是 messageElement 追加进 .message-body 的：整行看 outerHTML，
        // 而 stream 里的 article 只把整段 markup 存进 innerHTML。
        const markup=String(el.outerHTML ?? el.innerHTML ?? '');
        const match=/data-approval-wait="([^"]*)">([^<]*)</.exec(markup);
        if(!match) continue;
        const id=match[1]; let text=match[2];
        const node={getAttribute:()=>id,
          get textContent(){return text;},
          set textContent(value){
            text=value;
            // 正文片段存在 __body 里，原地改文本只动这一段，不重建整张卡。
            if(el.__body!==undefined) el.__body=String(el.__body).replace(new RegExp(`(data-approval-wait="${id}">)[^<]*(<)`), `$1${value}$2`);
            else el.__html=String(el.__html).replace(new RegExp(`(data-approval-wait="${id}">)[^<]*(<)`), `$1${value}$2`);
          }};
        found.push(node);
      }
      return found;
    }},
  requestId:(()=>{let n=0;return ()=>`request-${++n}`;})(),avatar:()=>'',markdown:s=>s,
  // 35-crew-chat.js 从 02c-handoff.js 引入；harness 只加载单个模块，这里给同语义的最小实现。
  isHistoryAction:text=>{try{const s=String(text??'').trim(),at=s.indexOf('{');return at>=0&&JSON.parse(s.slice(at)).crew_action==='history';}catch(_){return false;}},
  turn:()=>new Promise(resolve=>setImmediate(resolve)),
  deferred:()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};},
};
// An unresolved await alone does not keep Node alive. Fail if the scenario never finished.
process.exitCode=1;
vm.runInNewContext(source + '\n(async()=>{\n'+ body.test +'\n})()',ctx).then(()=>{process.exitCode=0;},e=>console.error(e));
'''


# Drive the listeners attached by bindCrewChat. No sleeps or live server are needed:
# a test chooses exactly when each upload, send, or activity read completes.
INTERACTIONS = r'''
const members = [{member_id:'director',name:'导演',reports_to:'user'},
                 {member_id:'writer',name:'提示词师',reports_to:'director'}];
const room = {id:'room',name:'短片组',members,rules:{show_handoffs:false},status:'idle'};
const posts=[], reads=[], unexpected=[];
let activeRoot = '', groupMessages=[];
let runtime=()=>({status:activeRoot?'running':'idle',active_root_id:activeRoot,active_member_ids:[],usage:{}});
let post = () => ({delivery_note:'已保存'}), attach=()=>({attachment:{id:'file',name:'稿.txt'}});
const page = (mid,items=[],next_cursor=0,has_more=false)=>({crew_id:room.id,member_id:mid,items,next_cursor,has_more});
let activity = mid => page(mid);
const bindings=[];
let bind = mid=>({crew_id:room.id,member_id:mid,conversation_id:'conv-'+mid});
api = (path,opts={}) => {
  if (opts.method==='POST' && path==='/api/crews/room/messages') {posts.push(opts.body);return post(opts.body);}
  if (opts.method==='POST' && path==='/api/crews/room/uploads') return attach(opts.body);
  if (path==='/api/crews/room') return {crew:room};
  const url = new URL(path,'http://fixture.invalid');
  const cursor = url.searchParams.get('after');
  if(url.pathname==='/api/crews/room/messages') return {messages:groupMessages.filter(m=>m.seq>Number(cursor)),runtime:runtime(),has_more:false};
  const member = url.pathname.match(/^\/api\/crews\/room\/members\/(director|writer)\/conversation$/);
  if(member) {assert.equal(opts.method,'POST'); assert.deepEqual(opts.body,{});bindings.push(member[1]);return bind(member[1]);}
  const match = url.pathname.match(/^\/api\/crews\/room\/members\/(director|writer)\/activity$/);
  if(match) {reads.push([match[1],cursor]);return activity(match[1],cursor);}
  unexpected.push(path); throw Error('Unexpected request: '+path);
};
const pane=$('#crewBody'), input=$('#crewInput');
const click = dataset => pane.listeners.click({target:{closest:()=>({dataset})}});
const tab = async id => {click({filter:id});await turn();};
const type = text => {input.value=text;pane.listeners.input({target:input});};
const file = () => pane.listeners.change({target:{id:'crewUpload', files:['fixture file']}});
const sendClick = () => {assert.equal($('[data-send]').disabled,false);click({send:''});};
const start = async () => {
  bindCrewChat(); state.taskManagerTab='crew'; await openCrew(room.id);
  assert.match($('#crewFilters').innerHTML,/data-filter="writer"/);
};
'''


@unittest.skipUnless(shutil.which('node'), 'node required for frontend behavior tests')
class CrewChatFrontend(unittest.TestCase):
    def execute(self, module, test):
        result = subprocess.run(['node', '-e', HARNESS], cwd=ROOT, input=json.dumps(dict(module=module, test=test)),
                                capture_output=True, text=True, encoding='utf-8', timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_two_level_tree_guards_and_multiple_leaders(self):
        self.execute('35a-crew-setup.js', r'''
const rows = (...parents) => parents.map((p,i)=>({member_id:String(i+1),reports_to:p,name:'m'+i}));
assert.match(hierarchyError([]),/一位/);
assert.match(hierarchyError(rows('1')),/循环/);
assert.match(hierarchyError(rows('2','3','1')),/循环/);
assert.match(hierarchyError(rows('4','')),/未加入/);
assert.match(hierarchyError(rows('','1','2')),/两层/);
assert.equal(hierarchyError(rows('','','2','1')), '');
assert.match(orgTree(rows('','1','1')),/组长/);
''')

    def test_catalog_late_reply_create_and_retry_preserve_form(self):
        self.execute('35a-crew-setup.js', r'''
api = async()=>({agents:[{id:'ignored',name:'builtin',built_in:true},{id:'a',name:'导演'},{id:'b',name:'编程'}]});
const requests=[]; loadModelCatalog = key => {const req=deferred(); requests.push({key,...req});return req.promise;};
const root=$('root'); const submits=[];
const dispose=mountSetup(root,null,{save:async body=>{submits.push(body);throw new Error('reply lost');},cancel(){}});
await turn(); assert.ok($('#crewRows').innerHTML.includes('builtin'));
$('#crewName').value='拍摄小组';
const change=(id, field, value) => root.listeners.change({target:{dataset:{field},checked:value,value,closest:()=>({dataset:{row:id}})}});
change('a','selected',true); change('a','model_key','online:Q'); change('b','selected',true);
assert.deepEqual(requests.map(r=>r.key),['online:P','online:Q','online:P']);
requests[1].resolve([{id:'last'}]);requests[2].resolve([{id:'first'}]);await turn();
requests[0].resolve([{id:'stale-model'}]);await turn();
assert.ok(!$('#crewRows').innerHTML.includes('stale-model'));assert.equal($('[data-save]').disabled,false);
change('a','reports_to','b');assert.match($('#crewSetupError').textContent,/循环/);assert.equal($('[data-save]').disabled,true);
change('a','reports_to','');change('a','permission_mode','full');change('a','reasoning_effort','high');
const submit=()=>root.listeners.click({target:{closest:q=>q==='[data-save]'}});
await submit();await submit();assert.equal(submits[0].request_id,submits[1].request_id);
assert.equal(submits[0].members[0].reports_to,'user');assert.equal(submits[0].members[1].reports_to,'a');
assert.equal(submits[0].members[0].provider_id,'Q');assert.equal(submits[0].members[0].model_name,'last');
assert.equal(submits[0].rules.wait_after_review,false);assert.equal(submits[0].rules.ask_before_execute,true);
assert.deepEqual(Object.keys(submits[0].members[0]).sort(),['agent_id','model_key','model_name','permission_mode','provider_id','reasoning_effort','reports_to']);
assert.deepEqual(submits[0].members.map(m=>[m.permission_mode,m.reasoning_effort]),[['full','high'],['confirm','auto']]);
assert.equal($('#crewName').value,'拍摄小组');assert.match($('#crewSetupError').textContent,/reply lost/);dispose();
''')

    def test_blank_name_falls_back_to_member_default_and_edit_keeps_existing(self):
        self.execute('35a-crew-setup.js', r'''
api = async()=>({agents:[{id:'a',name:'导演'},{id:'b',name:'编程'}]});
loadModelCatalog = () => Promise.resolve([{id:'m'}]);
const submits=[], cancelled=[];
const save = async body => { submits.push(body); };
const root=$('root');
const change=(row,field,value)=>root.listeners.change({target:{dataset:{field},checked:value,value,closest:()=>({dataset:{row}})}});
const submit=()=>root.listeners.click({target:{closest:q=>q==='[data-save]'}});
assert.equal(defaultCrewName([]),'协作对话');
assert.equal(defaultCrewName([{name:'导演',reports_to:''}]),'导演 的协作对话');
assert.equal(defaultCrewName([{name:'导演',reports_to:''},{name:'编剧',reports_to:'1'}]),'导演 等 2 位的协作对话');
assert.equal(defaultCrewName([{name:'一'.repeat(30),reports_to:''}]),'一'.repeat(24)+' 的协作对话');
// 名称留空也能保存：默认名按勾选的组长生成，提示里先写出来。
let dispose = mountSetup(root,null,{save,cancel(){}});
await turn();
assert.equal($('[data-save]').disabled,true,'没选成员不能保存');
change('a','selected',true); await turn();
assert.equal($('[data-save]').disabled,false,'名称留空也要能保存');
assert.match($('#crewName').placeholder,/导演 的协作对话/);
await submit();
assert.equal(submits[0].name,'导演 的协作对话');
dispose();
// 编辑已有协作时把名称清空：沿用原名，不改成默认名。
dispose = mountSetup(root,{id:'c',revision:1,name:'旧名字',rules:{},
  members:[{member_id:'a',agent_id:'a',model_key:'online:P',model_name:'m',reports_to:'user'}]},{save,cancel(){}});
await turn();
assert.equal($('#crewName').value,'');
await submit();
assert.equal(submits[1].name,'旧名字');
assert.equal(submits[1].expected_revision,1);
dispose();
// 设置页占满整个内容区，顶部返回键必须能把人送回协作对话。
const root3=$('root3');
dispose = mountSetup(root3,null,{save,cancel:()=>cancelled.push(1)});
await turn();
await root3.listeners.click({target:{closest:q=>q==='[data-back]'}});
assert.equal(cancelled.length,1);
dispose();
''')

    def test_view_topbar_carries_sidebar_entry_and_popovers_anchor_to_buttons(self):
        html = (ROOT / 'public/index.html').read_text('utf-8')
        tabs = html[html.index('class="crew-tabs"'):html.index('id="crewActions"')]
        self.assertIn('id="crewExpandSidebar"', tabs)
        self.assertIn('id="crewOpenSidebar"', tabs)
        self.assertNotIn('id="crewBack"', tabs)
        source = (ROOT / 'public/js/35-crew-chat.js').read_text('utf-8')
        # 群聊头部不再用 ‹ 顶替侧栏入口，浮层改挂在各自的触发按钮下。
        self.assertNotIn('crew-back', source)
        self.assertNotIn('crew-only', source)
        self.assertIn('<span class="crew-pop"><button type="button" id="crewMemberMore"', source)
        self.assertIn('<span class="crew-pop"><button type="button" id="crewMenuBtn"', source)
        css = (ROOT / 'public/styles.css').read_text('utf-8')
        self.assertNotIn('body.crew-only', css)
        self.assertIn('.crew-pop{position:relative;display:inline-flex', css)
        self.assertIn('.crew-pop:has(>button[hidden]){display:none}', css)
        self.assertIn('.crew-menu{position:absolute;top:calc(100% + 4px);right:0;', css)
        # 窄容器下 +N 面板改贴 header 右缘，否则 300px 面板会从左边被 .crew-page 裁掉。
        self.assertIn('.crew-switcher .crew-pop>.crew-mpanel{right:8px}', css)
        self.assertNotIn('crew-back', css)

    def test_menu_items_look_clickable_without_hover(self):
        """⋯ 菜单项与「显示交接」档位在**静止态**就要看得出是按钮。

        曾经的写法是 `background:transparent` + `border:0`：桌面只有悬停时才有底色，
        触摸屏没有 hover，于是整片菜单看起来像一段纯文字，用户反映「感觉不到可以点击」。
        这里钉死常态底色，防止再退回透明。
        """
        css = (ROOT / 'public/styles.css').read_text('utf-8')
        item = css[css.index('.crew-page .crew-menu .crew-menu-item{'):]
        item = item[:item.index('}')]
        self.assertNotIn('background:transparent', item, '菜单项常态不能是透明底')
        self.assertIn('background:var(--surface-2)', item)
        self.assertIn('cursor:pointer', item, '按钮要显式声明可点击光标')
        hover = css[css.index('.crew-page .crew-menu .crew-menu-item:hover{'):]
        hover = hover[:hover.index('}')]
        self.assertIn('background', hover, '悬停态仍需给出反馈')
        seg = css[css.index('.crew-page .crew-menu .crew-menu-seg button{'):]
        seg = seg[:seg.index('}')]
        self.assertIn('background:var(--surface)', seg, '未选中的档位也要有底，否则像纯文字')
        # 触控目标高度：实测 40px（含内边距），低于 32px 会明显难点。
        self.assertIn('padding:9px 10px', item)

    def test_manage_delete_modal_lists_the_rows_it_will_delete(self):
        """管理页单条删除的确认框必须真的带按钮。

        曾经的写法用多选集合 `managePickedCrews()` 取待删清单，而单条删除只写
        `manage.deleting`、不写 `picked`：确认框拿到空数组 → 渲染出一个只有遮罩、
        没有卡片和「删除」按钮的弹层，整页被挡住又点不动，删除也就从未发生。
        这里同时钉住三件事：清单来源、空清单兜底、以及缓存不能吞掉重绘。
        """
        source = (ROOT / 'public/js/35-crew-chat.js').read_text('utf-8')
        modal = source[source.index('function renderModal()'):]
        modal = modal[:modal.index('\nfunction renameModal')]
        self.assertIn('manage.deleting', modal, '待删清单必须来自 manage.deleting')
        self.assertNotIn('deleteModal(managePickedCrews())', modal,
                         '不能用多选集合代替待删清单，否则单条删除会得到空弹层')
        # 空清单必须收起弹层，不能留一层挡住整页的遮罩。
        self.assertIn('if (!markup)', modal, '空弹层要有兜底')
        # #crewBody 每次进入页面都会被清空，缓存只比对字符串会让第二次进入白屏。
        manage = source[source.index('function renderManage()'):]
        manage = manage[:manage.index('\nfunction renderModal')]
        self.assertIn('!host.childElementCount', manage, '内容被清空后缓存必须失效')

    def test_manage_reentry_redraws_after_the_host_was_cleared(self):
        """第二次进入「管理」页不能白屏。

        `#crewBody` 在每次进入页面时都会 `replaceChildren()`；`renderManage()` 却只
        比对缓存的 shell 字符串。数据没变时它以为「已经画过了」，整页留空。
        这里直接驱动真实的 renderManage：清空宿主后再画一次，列表必须回来。
        """
        self.execute('35-crew-chat.js', r'''
bindCrewChat();
const room = {id:'room',name:'短片组',status:'idle',revision:1,archived:false,
  members:[{member_id:'director',name:'导演',reports_to:'user',permission_mode:'confirm',reasoning_effort:'auto'}],
  rules:{show_handoffs:true}};
api = async path => {
  if (path === '/api/crews') return {crews:[room]};
  if (path === '/api/crews/room') return {crew:room};
  throw Error('Unexpected request: ' + path);
};
state.appView = 'super-agent'; state.taskManagerTab = 'crew';
const body = $('#crewBody');
await openManage();
assert.match(body.innerHTML, /crew-manage/, '第一次进入要画出管理页');
// 离开页面：resetPage 会清空宿主，但缓存字符串还留在 dataset 上。
await openCrew('room');
assert.doesNotMatch(body.innerHTML, /crew-manage/);
assert.equal((body.dataset.manageMarkup || '').length > 0, true, '缓存字符串仍留在 dataset 上');
await openManage();
assert.match(body.innerHTML, /crew-manage/, '再次进入要重新画出管理页');
assert.match(body.innerHTML, /data-manage-row/, '再次进入要有行');
''')

    def test_setup_page_returns_to_the_page_it_was_opened_from(self):
        """从管理页进「成员与 API」，返回键与「取消」都要回管理页。

        此前 `edit()` 一律把 `cancel` 接到 `enter()`（群聊），于是从管理页进来再返回，
        会落到某条群聊上、管理页的筛选和选中全丢。
        """
        source = (ROOT / 'public/js/35-crew-chat.js').read_text('utf-8')
        self.assertIn("let setupReturn = 'list'", source)
        self.assertIn("function edit(existing, from = 'list')", source)
        self.assertIn("if (setupReturn === 'manage') void openManage();", source)
        self.assertIn("edit(target, 'manage')", source, '管理页「成员与 API」要标记来源')
        self.assertIn("edit(null, mode === 'manage' ? 'manage' : 'list')", source,
                      '管理页「新建」取消后也要回管理页')

    def test_manage_search_patch_does_not_freeze_the_whole_page(self):
        """搜索框就地换列表后，整页缓存必须失效。

        搜索框每次按键只替换 `#crewManageList` 与计数，不重建外壳（重建会让输入框
        失焦）。但这样一来 DOM 与 `dataset.manageMarkup` 缓存的 shell 就对不上了：
        之后点「清空筛选」算出的 shell 恰好等于缓存值，`renderManage()` 认为无需重绘，
        列表停在上一次的空状态 —— 表现为「清空筛选点了没反应、还是 0 行」。
        """
        source = (ROOT / 'public/js/35-crew-chat.js').read_text('utf-8')
        self.assertIn('function patchManageList()', source)
        patch = source[source.index('function patchManageList()'):]
        patch = patch[:patch.index('\nfunction renderManage')]
        self.assertIn("host.dataset.manageMarkup = ''", patch, '局部更新后必须让整体缓存失效')
        # 输入处理只能走这个入口，别再自己拼一份局部重绘。
        handler = source[source.index("if (e.target.id === 'crewManageQuery'"):]
        handler = handler[:handler.index('\n    }')]
        self.assertIn('patchManageList()', handler)
        self.assertNotIn('manageListMarkup', handler, '局部重绘只有一个出口')

    def test_member_rail_is_overlay_and_menu_entry_only_when_rail_hidden(self):
        css = (ROOT / 'public/styles.css').read_text('utf-8')
        # 成员页没有常显右栏：宽屏下也必须是整页覆盖，否则一列网格会把对话和右栏排成上下两行。
        self.assertIn('.crew-chat.crew-member-open{position:relative}', css)
        self.assertIn('.crew-chat.crew-member-open .crew-side.crew-open{display:block;position:absolute', css)
        self.assertIn('.crew-chat.crew-member-open .crew-side-toggle{display:inline-block}', css)
        # 桌面群聊右栏本来就常显，菜单里不再放一个点了没反应的入口。
        self.assertIn('@container task-workspace (min-width:701px)', css)
        self.assertIn('.crew-chat:not(.crew-member-open) .crew-menu [data-side]{display:none}', css)
        source = (ROOT / 'public/js/35-crew-chat.js').read_text('utf-8')
        switch = source[source.index('function switchMember'):]
        switch = switch[:switch.index('\n}')]
        self.assertIn("classList.toggle('crew-open', false)", switch, '切成员时收掉右栏覆盖态')

    def test_message_routing_uses_stable_ids_and_server_default(self):
        self.execute('35-crew-chat.js', r'''
const members=[{member_id:'one',name:'同名'},{member_id:'two',name:'同名'},{member_id:'three',name:'导演'}];
assert.deepEqual(resolveRecipients('hi',members,[]).ids,[]);
assert.deepEqual(resolveRecipients('@导演 核对',members,['one']).ids,['one','three']);
assert.match(resolveRecipients('@同名',members,[]).error,/多位/);
assert.deepEqual(resolveRecipients('@同名',members,['two']).ids,['two']);
assert.match(resolveRecipients('@不存在',members,[]).error,/找不到/);
assert.match(resolveRecipients('hi',members,['old']).error,/变更/);
state.token = 'test token';
const card = messageCard({sender_id:'user',content:'资料',crew_id:'room',created_at:1,
  attachments:[{id:'a',name:'资料.txt',path:'/unused'}]});
assert.ok(card.outerHTML.includes('/api/crews/room/uploads/a?token=test%20token'));
assert.ok(!card.outerHTML.includes('/unused'));
''')

    def test_mentions_send_exact_text_to_selected_member_even_while_running(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
click({mention:''});click({recipient:'writer'});
type('菜单选择后的完整正文 4938');await send();
assert.deepEqual(posts[0].recipient_ids,['writer']);assert.equal(posts[0].content,'菜单选择后的完整正文 4938');
activeRoot='other-running-task';await poll(epoch);
type('先写正文');assert.equal($('[data-send]').textContent,'发送');
type('@');assert.equal($('[data-send]').textContent,'发送');assert.equal($('#crewMention').hidden,false);
type('@提示词师 后面的完整正文 6027');
assert.equal($('[data-send]').textContent,'发送');
assert.equal($('#crewRecipients').textContent,'发给：提示词师');
await send();
assert.deepEqual(posts[1].recipient_ids,['writer']);assert.equal(posts[1].content,'@提示词师 后面的完整正文 6027');
assert.equal(posts[1].interject,undefined);assert.equal(posts[1].source_message_id,undefined);
''')

    def test_group_composer_defaults_to_queue_and_explicit_interject(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
activeRoot='other-running-task';await poll(epoch);
type('普通提问');
assert.equal($('[data-send]').textContent,'发送');
assert.equal($('[data-mode]').textContent,'改为插话');
await send();
assert.equal(posts[0].interject,undefined);
assert.equal(posts[0].source_message_id,undefined);
click({mode:''});
type('纠正一下');
assert.equal($('[data-send]').textContent,'插话');
assert.equal($('#crewRecipients').textContent,'插话 · 下步生效');
await send();
assert.equal(posts[1].interject,true);
assert.equal(posts[1].source_message_id,'other-running-task');
''')

    def test_late_list_message_and_upload_are_scoped_even_if_abort_ignored(self):
        self.execute('35-crew-chat.js', r'''
const first=deferred();api=()=>first.promise;
const entering=enter();resetPage('list');state.taskManagerTab='tasks';first.resolve({crews:[{id:'wrong'}]});await entering;
assert.equal(rows.length,0);
state.taskManagerTab='crew';selected='A';crew={id:'A',members:[]};mode='chat';const pending=deferred();api=()=>pending.promise;
const reading=poll(epoch);resetPage('list');selected='B';pending.resolve({messages:[{crew_id:'A',id:'old',seq:1}],has_more:false});await reading;assert.equal(messages.length,0);
const saving=deferred();let path;api=(p)=>{path=p;return saving.promise;};
selected='A';crew={id:'A',members:[]};mode='chat';draft().text='A only';
const post=send();assert.equal(path,'/api/crews/A/messages');resetPage('list');selected='B';draft().text='B only';saving.resolve({message:{id:'a'}});await post;
assert.equal(draft().text,'B only');assert.equal(drafts.get('A').text,'');
selected='A';crew={id:'A',members:[]};mode='chat';const up=deferred();api=p=>{path=p;return up.promise;};
const uploadDone=upload(['one-file']);assert.equal(path,'/api/crews/A/uploads');resetPage('list');selected='B';up.resolve({attachment:{id:'file-a',name:'one-file'}});await uploadDone;
assert.equal(draft().files.length,0);assert.equal(drafts.get('A').files[0].id,'file-a');
''')

    def test_member_tab_mounts_bound_document_and_keeps_group_draft_and_run_separate(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
activeRoot='group-run'; await start(); click({mode:''}); type('补充群任务');
await tab('writer'); const writer=memberFrames.get('writer');
assert.equal(writer.tag,'iframe');assert.equal(writer.src,'./?surface=crew-member');assert.equal(writer.dataset.memberConversation,'conv-writer');
assert.equal($('.crew-compose').hidden,true); assert.equal($('#crewLog').hidden,true);
writer.listeners['member-chat-ready'](); await send(); assert.equal(posts.length,0);
await tab('director'); assert.equal(writer.hidden,true);
assert.equal(memberFrames.get('director').dataset.memberConversation,'conv-director');
await tab('writer'); assert.equal(memberFrames.get('writer'),writer); assert.equal(writer.hidden,false);
assert.deepEqual(bindings,['writer','director']); assert.deepEqual(reads,[]);
await tab(''); assert.equal($('.crew-compose').hidden,false); assert.equal(writer.hidden,true);
assert.equal(input.value,'补充群任务');sendClick();await turn();assert.equal(posts[0].source_message_id,'group-run');
assert.deepEqual(unexpected,[]);
''')

    def test_member_binding_fails_closed_and_retries_after_a_stale_read(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
const old=deferred(); bind=mid=>mid==='writer'?old.promise:{crew_id:'wrong',member_id:mid,conversation_id:'private'};
await start();await tab('writer');await tab('director');
old.resolve({crew_id:'room',member_id:'writer',conversation_id:'old'});await turn();
assert.equal(memberFrames.size,0); assert.match($('#crewMemberStatus').innerHTML,/归属不匹配/);
bind=mid=>({crew_id:'room',member_id:mid,conversation_id:'correct'});click({memberRetry:''});await turn();
const frame=memberFrames.get('director'); assert.equal(frame.dataset.memberConversation,'correct');
frame.listeners['member-chat-error']({detail:'加载失败'});assert.equal(memberFrames.size,0);assert.match($('#crewMemberStatus').innerHTML,/加载失败/);
click({memberRetry:''});await turn();assert.ok(memberFrames.get('director')!==frame);
''')

    def test_member_history_preserves_legacy_handoffs_and_upserts_paginated_calls(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
const msg=(id,seq,kind,content)=>({id,seq,kind,content,crew_id:'room',sender_id:'director',recipient_ids:['writer']});
groupMessages=[msg('group',1,'member','群组公告'),msg('old',2,'handoff','旧版交接正文')];
const old={id:'item-old',order:1,type:'message',message_id:'old'};
const noSnapshot={id:'call-legacy',order:2,type:'call',snapshot_known:false,status:'completed'};
const run={id:'call-3',order:3,type:'call',snapshot_known:true,status:'running',messages:[{role:'user',content:'本次上下文标记'}]};
const done={...run,status:'completed',action:{crew_action:'history',query:'灯塔'},
            history_result:{messages:[{seq:2,content:'查回来的文本'}]},output:'最终输出标记'};
activity=(mid,after)=> after==='0' ? page(mid,[run,old,noSnapshot],'p:8:6:3',true) : page(mid,[done],'11',false);
const cards=()=>$(memberView?.history?'#crewArchive':'#crewLog').children.map(el=>el.innerHTML);
await start(); assert.match(cards().join(''),/群组公告/); assert.doesNotMatch(cards().join(''),/旧版交接正文/);
await tab('writer');assert.deepEqual(reads,[]);click({memberHistory:''});await turn();assert.deepEqual(reads,[['writer','0'],['writer','p:8:6:3']]);
assert.equal(cards().length,3); assert.match(cards()[0],/旧版交接正文/);
assert.match(cards()[1],/未保存.*快照/); assert.doesNotMatch(cards()[1],/本次收到的上下文/);
for(const text of ['本次上下文标记','灯塔','查回来的文本','最终输出标记']) assert.ok(cards()[2].includes(text));
assert.doesNotMatch(cards().join(''),/群组公告/);
await tab(''); assert.match(cards().join(''),/群组公告/);
assert.doesNotMatch(cards().join(''),/旧版交接正文|本次上下文标记|最终输出标记/);
assert.deepEqual(unexpected,[]);
''')

    def test_activity_response_is_ignored_after_leaving_and_reopening_same_member(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
const first=deferred(), second=deferred(), latest=deferred();
const tickets=[first,second,latest]; activity=()=>tickets.shift().promise;
const record=(mid,label)=>page(mid,[{id:'same',order:1,type:'call',status:'completed',snapshot_known:false,output:label}]);
await start();for (const id of ['writer','director','writer']) {await tab(id);click({memberHistory:''});await turn();}
assert.deepEqual(reads,[['writer','0'],['director','0'],['writer','0']]);
latest.resolve(record('writer','当前提示词师记录')); await turn();
second.reject(Error('迟到的导演错误')); first.resolve(record('writer','迟到的旧提示词师记录')); await turn();
const html=$('#crewArchive').children.map(el=>el.innerHTML).join('');
assert.match(html,/当前提示词师记录/); assert.doesNotMatch(html,/迟到/);
assert.equal($('#crewNotice').hidden,true); assert.deepEqual(unexpected,[]);
''')

    def test_runtime_status_uses_server_counts_and_keeps_unknown_usage_distinct(self):
        self.execute('35-crew-chat.js', r'''
crew={id:'a',status:'idle',members:[{member_id:'d',name:'导演'}]};
const usage = () => $('#crewUsage').innerHTML;
showRuntime({status:'running',active_member_ids:['d'],queued_count:1,usage:{calls:2,input_tokens:null,output_tokens:0}});
assert.match($('#crewRunStatus').textContent,/导演回复中.*1 项排队/);
assert.match(usage(),/<b>2<\/b><small>调用次数<\/small>/);
assert.match(usage(),/<b>0<\/b><small>输出 token<\/small>/);
assert.ok(!usage().includes('输入 token'),'未知输入用量不得补 0');
showRuntime({status:'idle',active_member_ids:[],queued_count:0,usage:{calls:3,input_tokens:50,output_tokens:12}});
assert.equal($('#crewRunStatus').textContent,'待命');assert.match(usage(),/<b>50<\/b><small>输入 token<\/small>/);
''')

    def test_ghost_cards_report_who_is_replying_once_per_member(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
const ghostHtml = () => $('#crewGhosts').innerHTML;
runtime=()=>({status:'running',active_member_ids:['director','writer'],queued_count:0,usage:{},
  active_steps:[{member_id:'director',step:'model'}]});
showRuntime(runtime());
assert.equal((ghostHtml().match(/data-filter="director"/g)||[]).length,1);
assert.equal((ghostHtml().match(/data-filter="writer"/g)||[]).length,1);
assert.match(ghostHtml(),/正在调用模型/);assert.match(ghostHtml(),/正在回复…/);
assert.match(ghostHtml(),/已 \d+ 秒/);
showRuntime(runtime());
assert.equal((ghostHtml().match(/data-filter="director"/g)||[]).length,1,'同一成员同时只有一张占位卡');
// 导演的正文在同一个轮询里落库：它的占位卡让位，还在跑的提示词师不受影响。
groupMessages=[{id:'g1',crew_id:'room',seq:1,kind:'assistant',sender_id:'director',content:'镜头表',recipient_ids:['user'],member_snapshot:{name:'导演'}}];
await poll(epoch);
assert.ok(!ghostHtml().includes('data-filter="director"'),'正文落库后占位卡原地让位');
assert.ok(ghostHtml().includes('data-filter="writer"'),'还在跑的成员不受影响');
// 成员掉线且整轮失败：红卡留住一轮，等后端那条 system（带 member_id）替换。
// 判据按成员：任务投影里这位成员的段 failed（并发时根级状态可能还是 running）。
runtime=()=>({status:'failed',active_member_ids:[],queued_count:0,usage:{},
  root_summaries:[{root_id:'r1',seq:1,revision:1,total:2,status:'failed',counts:{failed:1},tasks:[
    {task_key:'r1:writer',root_id:'r1',member_id:'writer',name:'提示词师',status:'failed',waiting_on:''}]}]});
await poll(epoch);
assert.match(ghostHtml(),/本轮失败/);assert.match(ghostHtml(),/看原因/);
// 别的成员这条系统提示不算数：红卡要留着等自己的那条。
groupMessages.push({id:'g2',crew_id:'room',seq:2,kind:'system',sender_id:'system',content:'别的失败',metadata:{member_id:'director'}});
await poll(epoch);
assert.match(ghostHtml(),/本轮失败/,'别的成员的失败提示不能顺手清掉红卡');
groupMessages.push({id:'g3',crew_id:'room',seq:3,kind:'system',sender_id:'system',content:'本轮失败',metadata:{member_id:'writer'}});
await poll(epoch);
assert.ok(!ghostHtml().includes('本轮失败'),'失败提示落库后红卡消失');
// 后端那条 system 一直不来：红卡也不能永远挂着。
ghosts.set('writer',{since:Date.now() - 1000,failedUntil:Date.now() - 1});
renderGhosts();
assert.ok(!ghostHtml().includes('本轮失败'),'超过兜底存活时间红卡自己收掉');
assert.deepEqual(unexpected,[]);
''')

    def test_handoff_renders_task_card_with_action_tone_and_foot(self):
        self.execute('35-crew-chat.js', r'''
crew={id:'a',name:'组',status:'running',rules:{},members:[{member_id:'d',name:'导演',reports_to:'user'},{member_id:'w',name:'提示词师',reports_to:'d'}]};
runState={status:'running',active_member_ids:['w'],usage:{}};
const assign={id:'h1',crew_id:'a',kind:'handoff',sender_id:'d',recipient_ids:['w'],content:'请列出两个场景的镜头表。',created_at:1,
  metadata:{action:'assign'},member_snapshot:{name:'导演',reports_to:'user',recipient_names:{w:'提示词师'}}};
const card=messageCard(assign);
assert.equal(card.className,'message-row assistant crew-task-row crew-task-assign');
assert.match(card.innerHTML,/派活/);assert.match(card.innerHTML,/导演/);assert.match(card.innerHTML,/提示词师/);
assert.match(card.innerHTML,/正在处理/);assert.match(card.innerHTML,/data-filter="w"/);
assert.match(card.innerHTML,/请列出两个场景的镜头表。/);
const deliver=messageCard({...assign,id:'h2',kind:'handoff',sender_id:'w',recipient_ids:['d'],content:'写好了',metadata:{action:'deliver'},
  member_snapshot:{name:'提示词师',reports_to:'d',recipient_names:{d:'导演'}}});
assert.equal(deliver.className,'message-row assistant crew-task-row crew-task-deliver');
assert.match(deliver.innerHTML,/交付/);assert.match(deliver.innerHTML,/等组长验收/);
const back=messageCard({...assign,id:'h3',kind:'review',metadata:{action:'return'},content:'补夜戏光线'});
assert.match(back.className,/crew-task-return/);assert.match(back.innerHTML,/已退回修改/);
const legacy=messageCard({...assign,id:'h4',metadata:{},content:'旧版交接正文'});
assert.match(legacy.className,/crew-task-assign/);assert.match(legacy.innerHTML,/交接已记录/);
''')

    def test_handoff_filter_switches_between_all_handoffs_and_replies(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
handoffMode='all';renderStream();
groupMessages=[
 {id:'u1',crew_id:'room',seq:1,kind:'user',sender_id:'user',content:'开始吧',recipient_ids:['director']},
 {id:'h1',crew_id:'room',seq:2,kind:'handoff',sender_id:'director',recipient_ids:['writer'],content:'派活正文',metadata:{action:'assign'},member_snapshot:{name:'导演'}},
 {id:'a1',crew_id:'room',seq:3,kind:'assistant',sender_id:'writer',recipient_ids:['user'],content:'普通回复',member_snapshot:{name:'提示词师'}},
];
await poll(epoch);
const shown = () => $('#crewLog').children.map(el=>el.innerHTML).join('');
assert.match(shown(),/派活正文/);assert.match(shown(),/普通回复/);
click({handoff:'handoff'});
assert.match(shown(),/派活正文/);assert.doesNotMatch(shown(),/普通回复/);assert.match(shown(),/开始吧/);
click({handoff:'reply'});
assert.doesNotMatch(shown(),/派活正文/);assert.match(shown(),/普通回复/);
click({handoff:'all'});
assert.match(shown(),/派活正文/);assert.match(shown(),/普通回复/);
''')

    def test_header_switcher_caps_avatars_and_menu_holds_handoff_modes(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
bindCrewChat();
crew={id:'room',name:'灯塔分组',status:'idle',rules:{},members:[
 {member_id:'a',name:'甲',reports_to:'user'},{member_id:'b',name:'乙',reports_to:'a'},
 {member_id:'c',name:'丙',reports_to:'a'},{member_id:'d',name:'丁',reports_to:'a'}]};
selected='room';mode='chat';renderChat();
const avatars=()=>$('#crewFilters').innerHTML;
assert.match(avatars(),/data-filter="a"/);
assert.equal((avatars().match(/data-filter=/g)||[]).length,3,'头像最多 3 个');
assert.match($('#crewMemberMore').innerHTML,/\+1/);
click({members:''});
assert.match($('#crewMemberPanelList').innerHTML,/data-filter="d"/);
assert.match($('#crewMemberPanel').innerHTML,/成员 4/);
// 面板外壳只建一次：输入时只换列表，否则搜索框每敲一个字就被换掉、只能打一个字。
const find = $('#crewMemberFind');
assert.ok(!$('#crewMemberPanel').innerHTML.includes('data-filter='),'行只能在列表容器里');
memberFind = '丁';
renderMemberPanelList();
assert.match($('#crewMemberPanelList').innerHTML,/data-filter="d"/);
assert.doesNotMatch($('#crewMemberPanelList').innerHTML,/data-filter="b"/);
assert.match($('#crewMemberPanelFoot').textContent,/已筛选 1 \/ 4/);
assert.equal($('#crewMemberPanel').dataset.markup, $('#crewMemberPanel').dataset.markup);
void find;
click({menu:''});
assert.match($('#crewMenu').innerHTML,/成员与 API/);
assert.match($('#crewMenu').innerHTML,/data-handoff="reply"/);
assert.match($('#crewMenu').innerHTML,/只看交接/);
''')

    def test_task_foot_follows_run_state_without_new_messages(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
handoffMode='all';
groupMessages=[
 {id:'u1',crew_id:'room',seq:1,kind:'user',sender_id:'user',content:'开始',recipient_ids:['director']},
 {id:'h1',crew_id:'room',seq:2,kind:'handoff',sender_id:'director',recipient_ids:['writer'],content:'写出镜头表',metadata:{action:'assign'},member_snapshot:{name:'导演'}},
];
runtime=()=>({status:'running',active_member_ids:['writer'],queued_count:0,usage:{}});
renderStream();
await poll(epoch);
const shown = () => $('#crewLog').children.map(el=>el.innerHTML).join('');
assert.match(shown(),/正在处理/);
// 只说「成员在等你确认」：没有新消息，也必须重绘成待确认。
syncApprovals([{id:'appr',status:'pending',choices:['allow','reject'],member_id:'writer',source_message_id:'h1'}],{prune:true});
runtime=()=>({status:'waiting_approval',active_member_ids:[],queued_count:0,usage:{}});
await poll(epoch);
assert.match(shown(),/工具有待确认/,'没有新消息也要跟运行态走');
assert.match(shown(),/data-state="approval"/);
syncApprovals([],{prune:true});
runtime=()=>({status:'waiting_user',active_member_ids:[],queued_count:0,usage:{}});
await poll(epoch);
assert.doesNotMatch(shown(),/工具有待确认/);
assert.match(shown(),/等 提示词师 处理/,'人不在跑就不能说正在处理');
assert.deepEqual(unexpected,[]);
''')

    def test_summary_card_counts_delivery_apart_from_acceptance(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
handoffMode='all';
groupMessages=[
 {id:'u1',crew_id:'room',seq:1,kind:'user',sender_id:'user',content:'20 章',recipient_ids:['director']},
];
const task = (mid,status,waiting_on='')=>({task_key:'u1:'+mid,root_id:'u1',member_id:mid,name:mid,status,waiting_on});
runtime=()=>({status:'running',active_root_id:'u1',active_member_ids:['director'],queued_count:0,usage:{},
  runtime_cursor:'c1',active_tasks:[task('director','running')],
  root_summaries:[{root_id:'u1',seq:1,revision:1,total:3,status:'running',tasks:[
    task('director','running'),task('writer','delivered','等组长验收'),task('x','pending','等前置交付')],
    counts:{running:1,delivered:1,pending:1}}]});
showRuntime(runtime());
renderStream();
await poll(epoch);
const shown = () => $('#crewLog').children.map(el=>el.outerHTML ?? el.innerHTML).join('');
assert.match(shown(),/本次安排 3 项/);
assert.match(shown(),/1 项已交付待验收/,'交付要单独写，不能算成完成');
assert.match(shown(),/1 项等前置/);
assert.doesNotMatch(shown(),/crew-summary-list/,'20 项默认不展开');
assert.match(shown(),/看看 3 项/);
// 点「看看」就地展开，重绘后仍然展开（状态每轮都在变）。
click({summaryToggle:'u1'});
assert.match(shown(),/crew-summary-list/);
renderStream();
assert.match(shown(),/crew-summary-list/,'轮询重绘不得把用户展开的列表收回去');
assert.match(shown(),/data-task-key="u1:writer"/);
click({summaryToggle:'u1'});
assert.doesNotMatch(shown(),/crew-summary-list/);
assert.deepEqual(unexpected,[]);
''')

    def test_status_capsule_reports_mixed_state_and_queue_reasons(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
runtime=()=>({status:'running',active_root_id:'u1',active_member_ids:['director'],queued_count:2,usage:{},
  member_queue:[{seq:1,member_id:'writer',kind:'group',status:'queued',preview:'第 2 章'},
                {seq:2,member_id:'director',kind:'direct',status:'failed',error:'供应商超时',preview:'直聊'}],
  root_summaries:[{root_id:'u1',seq:1,revision:1,total:4,status:'running',
    counts:{running:1,waiting_approval:1,delivered:1,failed:1}}]});
showRuntime(runtime());
const capsule = $('#crewRunStatus').textContent;
assert.match(capsule,/导演回复中/);
assert.match(capsule,/1 项等验收/);
assert.match(capsule,/1 项等确认/);
assert.match(capsule,/1 项失败或取消/);
assert.equal($('#crewRunStatus').dataset.state,'approval','混合态优先把待确认顶出来');
// 队列面板：排队与失败分开写，都在同一个折叠块里（DOM 由 querySelector 分片取）。
const queue = String($('#crewQueueDetails').querySelector('ol').innerHTML || '');
assert.match(queue,/群指令 · 已排队/);
assert.match(queue,/直发 · 供应商超时/,'失败的直发要写真实原因');
assert.equal($('#crewQueueDetails').hidden,false);
assert.deepEqual(unexpected,[]);
''')

    def test_link_state_is_separate_from_task_state(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
runState={status:'running',active_member_ids:['director'],usage:{}};
markLink('lost');
assert.equal(linkState,'lost');
// 断线后任务状态保持最后同步值，不改成暂停。
assert.equal(runState.status,'running');
// 对账入口只在断线时出现在菜单里。
assert.match(menuMarkup(),/data-resync/,'断线时给「重新同步状态」');
markLink('ok');
assert.doesNotMatch(menuMarkup(),/data-resync/);
assert.deepEqual(unexpected,[]);
''')

    def test_resync_reloads_snapshot_without_resending_anything(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
const sent = posts.length;
groupMessages=[{id:'u1',crew_id:'room',seq:1,kind:'user',sender_id:'user',content:'开始',recipient_ids:['director']}];
await resync();
assert.equal(posts.length,sent,'对账不得重发任何请求');
assert.equal(messages.length,1);
assert.equal(messages[0].id,'u1','按服务端快照重建本地消息');
assert.deepEqual(unexpected,[]);
''')

    def test_task_foot_reads_the_projection_and_detail_is_fetched(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
handoffMode='all';
groupMessages=[
 {id:'u1',crew_id:'room',seq:1,kind:'user',sender_id:'user',content:'开始',recipient_ids:['director']},
 {id:'h1',crew_id:'room',seq:2,kind:'handoff',sender_id:'director',recipient_ids:['writer'],
  content:'写出镜头表',metadata:{action:'assign',root_message_id:'u1'},member_snapshot:{name:'导演'}},
];
const task = (status,waiting_on='')=>({task_key:'u1:writer',root_id:'u1',member_id:'writer',name:'提示词师',status,waiting_on});
runtime=()=>({status:'running',active_root_id:'u1',active_member_ids:['writer'],queued_count:0,usage:{},
  runtime_cursor:'c1',active_tasks:[task('delivered','等组长验收')],
  root_summaries:[{root_id:'u1',seq:1,revision:1,total:1,status:'running',counts:{delivered:1}}]});
showRuntime(runtime());
renderStream();
await poll(epoch);
const cards = () => $('#crewLog').children.map(el=>String(el.innerHTML ?? el.outerHTML ?? '')).join('');
assert.match(cards(),/已交付，等验收/,'状态脚读服务端任务投影');
// 详情走服务端投影；本地不编造。
const key='u1:writer';
let fetched=null;
const original=api;
api=(path,opts)=>{
  if(path==='/api/crews/room/tasks/'+encodeURIComponent(key)){fetched=path;
    return {task:{task:{task_key:key,root_id:'u1',member_id:'writer',name:'提示词师',status:'delivered',waiting_on:'等组长验收'},
      facts:[{action:'assign',sender_id:'director',recipient_ids:['writer'],note:'',seq:2}],
      root_excerpt:'开始',artifacts:[{id:7,name:'分镜.txt',kind:'text'}]}};}
  return original(path,opts);
};
await openTaskDetail(key);
assert.ok(fetched,'详情必须走服务端');
const panel=$('#crewTaskDetail');
assert.equal(panel.hidden,false);
assert.match(panel.innerHTML,/提示词师/);
assert.match(panel.innerHTML,/等组长验收/);
assert.match(panel.innerHTML,/分镜\.txt/);
assert.match(panel.innerHTML,/派活/);
closeTaskDetail();
assert.equal(panel.hidden,true);
assert.deepEqual(unexpected,[]);
''')

    def test_interject_target_is_chosen_among_live_roots(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
const task = (root,mid,status)=>({task_key:root+':'+mid,root_id:root,member_id:mid,name:mid,status,waiting_on:''});
runtime=()=>({status:'running',active_root_id:'u1',active_member_ids:['director'],queued_count:0,usage:{},
  runtime_cursor:'c1',active_tasks:[task('u2','writer','running')],
  root_summaries:[{root_id:'u1',seq:1,revision:1,total:1,status:'running',counts:{running:1}},
                  {root_id:'u2',seq:2,revision:1,total:1,status:'running',counts:{running:1}}]});
draft().targetRoot='u2';
showRuntime(runtime());
renderComposer();
assert.equal($('[data-mode]').textContent,'改为新任务');
assert.match($('#crewRecipients').textContent,/下步生效/);
// 目标根还在跑就算有效，哪怕它不是 active_root_id。
assert.equal($('[data-send]').disabled,true,'没有正文时不能发送');
draft().text='再加一条';
renderComposer();
assert.equal($('[data-send]').disabled,false,'目标根仍在跑，插话可提交');
assert.doesNotMatch($('#crewRecipients').textContent,/原任务已结束/);
// 目标根结束后才判失效。
runtime=()=>({status:'running',active_root_id:'u1',active_member_ids:['director'],queued_count:0,usage:{},
  runtime_cursor:'c2',active_tasks:[],
  root_summaries:[{root_id:'u1',seq:1,revision:1,total:1,status:'running',counts:{running:1}}]});
showRuntime(runtime());
renderComposer();
assert.match($('#crewRecipients').textContent,/原任务已结束/);
assert.deepEqual(unexpected,[]);
''')

    def test_interject_mode_asks_which_live_root_to_pick(self):
        """真并发下「改为插话」必须先选目标根：不能默默取单一的 active_root_id。"""
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
const task = (root,mid,status)=>({task_key:root+':'+mid,root_id:root,member_id:mid,name:mid,status,waiting_on:''});
const two = () => ({status:'running',active_root_id:'u1',active_member_ids:['director'],queued_count:0,usage:{},
  runtime_cursor:'c-two',
  root_summaries:[{root_id:'u1',seq:1,revision:1,total:1,status:'running',counts:{running:1},tasks:[task('u1','director','running')]},
                  {root_id:'u2',seq:2,revision:1,total:1,status:'running',counts:{running:1},tasks:[task('u2','writer','running')]}]});
runtime=two;
showRuntime(runtime());
draft().targetRoot='';
click({mode:''});
assert.equal($('#crewMention').hidden,false,'多条根同时在跑时要弹出目标选择');
assert.match($('#crewMention').innerHTML,/data-interject-root="u1"/);
assert.match($('#crewMention').innerHTML,/data-interject-root="u2"/);
assert.equal(draft().targetRoot,'','没选之前不能默认绑到某一条根');
click({interjectRoot:'u2'});
assert.equal(draft().targetRoot,'u2');
assert.equal($('#crewMention').hidden,true,'选完收起选择器');
assert.match($('#crewRecipients').textContent,/下步生效/);
draft().text='只补这一条';renderComposer();
assert.equal($('[data-send]').disabled,false);
// 只有一条在跑根时不必多一步：直接进入插话，再点一次退回新任务。
runtime=()=>({status:'running',active_root_id:'u1',active_member_ids:['director'],queued_count:0,usage:{},
  runtime_cursor:'c-one',
  root_summaries:[{root_id:'u1',seq:1,revision:1,total:1,status:'running',counts:{running:1},tasks:[task('u1','director','running')]}]});
showRuntime(runtime());
draft().targetRoot='';draft().text='';renderComposer();
click({mode:''});
assert.equal(draft().targetRoot,'u1','只有一条在跑根时直接选中，不弹选择器');
assert.equal($('[data-mode]').textContent,'改为新任务');
click({mode:''});
assert.equal(draft().targetRoot,'','再点一次退回新任务');
assert.equal($('[data-mode]').textContent,'改为插话');
''')


        self.execute('35-crew-chat.js', r'''
selected='room';crew={id:'room',name:'组',status:'running',rules:{},members:[{member_id:'director',name:'导演',reports_to:'user'}]};
runState={status:'waiting_approval',active_member_ids:[],usage:{}};
const card={id:'appr',status:'pending',choices:['allow','reject'],member_id:'director',source_message_id:'u1',
  summary:'写文件',detail:'写入 a.md\n工具：write_file'};
syncApprovals([card],{prune:true});
approvalsSince.set('appr',Date.now()-125000);
const markup=approvalCard(approvals.get('appr'));
assert.match(markup,/已等 2 分/,'待确认要显示已经等了多久');
assert.match(markup,/data-approval-wait="appr"/,'等待时长要挂一个可原地更新的节点');
// 1 秒表只改这段文本，不重建整张卡（重建会丢按钮焦点、也会打断滚动）。
const node={id:'appr',textContent:'已等 2 分 5 秒',
  getAttribute(key){return key==='data-approval-wait'?this.id:null;}};
document.querySelectorAll=selector=>selector==='[data-approval-wait]'?[node]:[];
approvalsSince.set('appr',Date.now()-600000);
updateWaitTexts();
assert.equal(node.textContent,'已等 10 分');
assert.equal(approvals.get('appr'),card,'更新时长不得替换卡片对象');
// 卡已经被决定：不再挂等待节点，表也不必再跑。
syncApprovals([{...card,status:'approved',choices:[]}],{prune:true});
assert.doesNotMatch(approvalCard(approvals.get('appr')),/data-approval-wait/);
tickUi();
''')

    def test_member_panel_search_keeps_the_input_alive(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
bindCrewChat();
crew={id:'room',name:'组',status:'idle',rules:{},members:[
 {member_id:'a',name:'甲',reports_to:'user'},{member_id:'b',name:'组员甲',reports_to:'a'},
 {member_id:'c',name:'组员乙',reports_to:'a'},{member_id:'d',name:'组员丙',reports_to:'a'}]};
selected='room';mode='chat';renderChat();
click({members:''});
const shell = $('#crewMemberPanel').dataset.markup;
const field = $('#crewMemberFind');
// 模拟逐字输入：外壳（含输入框）不能被换掉。
memberFind='组员甲';renderMemberPanelList();
assert.equal($('#crewMemberPanel').dataset.markup,shell,'输入时外壳不重建');
assert.equal($('#crewMemberFind'),field,'输入框还是同一个节点');
assert.match($('#crewMemberPanelList').innerHTML,/data-filter="b"/);
assert.doesNotMatch($('#crewMemberPanelList').innerHTML,/data-filter="c"/);
assert.match($('#crewMemberPanelFoot').textContent,/已筛选 1 \/ 4/);
''')

    def test_unchanged_runtime_does_not_rebuild_composer_or_queue(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
const snapshot={status:'running',active_member_ids:['writer'],queued_count:1,member_queue:[
  {seq:1,member_id:'writer',kind:'direct',preview:'先处理新命令',status:'queued'}],usage:{}};
showRuntime(snapshot);
Object.defineProperty($('#crewFiles'),'innerHTML',{get(){return '';},set(){throw Error('unchanged composer rebuilt');}});
Object.defineProperty($('ol'),'innerHTML',{get(){return '';},set(){throw Error('unchanged queue rebuilt');}});
showRuntime({...snapshot});
''')

    def test_confirmation_card_is_scoped_to_member_message_and_offered_choices(self):
        self.execute('35-crew-chat.js', r'''
selected='one';const row={id:'card',source_message_id:'origin',card_message_id:'proposal',status:'pending',summary:'测试',detail:'<x>',choices:['allow','trial','reject']};
assert.equal(syncApprovals([row]), true);assert.equal(syncApprovals([row]), false);
assert.equal(messageApproval({id:'origin',kind:'user'}),null);
assert.equal(messageApproval({id:'proposal',kind:'tool_proposal'}).id,'card');
assert.match(approvalCard(row),/先只跑第 1 段/);assert.ok(!approvalCard(row).includes('<x>'));
assert.match(approvalCard(row),/crew-danger/,'「不行」要和另外两个按钮区分开');
assert.match(approvalCard(row),/已等 \d+ 秒/,'待确认要显示等了多久');
assert.match(approvalCard({...row,detail:'提交 8 段至 ComfyUI。\n第 1 段节点：PreviewImage\n参数指纹：e6857e'}),/crew-approval-kv/);
assert.ok(!approvalCard({...row,choices:['allow','reject']}).includes('先只跑第 1 段'));
syncApprovals([{...row,status:'submitted',choices:[]}]);assert.ok(!approvalCard(messageApproval({metadata:{approval:row}})).includes('<button'));
// 决定后回单张卡不得连带删掉同组别的待确认卡；只有整组清单能判「谁不在了」。
const a={id:'a',status:'pending',choices:['allow'],source_message_id:'s',member_id:'m'};
const b={id:'b',status:'pending',choices:['allow'],source_message_id:'s',member_id:'m'};
syncApprovals([a,b],{prune:true});assert.equal(approvals.size,2);
syncApprovals([a]);assert.equal(approvals.size,2,'单张回执不剪枝');
syncApprovals([a],{prune:true});assert.equal(approvals.size,1,'整组清单才剪枝');
''')

    def test_correction_request_stays_bound_to_the_original_run(self):
        self.execute('35-crew-chat.js', r'''
selected='one';crew={id:'one',members:[]};mode='chat';runState={active_root_id:'first'};
const d=draft();d.targetRoot='first';d.text='第七镜先别跑';let payload, count=0;
api=(path, opts)=>{count++;payload=opts.body;return Promise.reject(new Error('未提交'));};
await send();assert.equal(payload.interject,true);assert.equal(payload.source_message_id,'first');assert.deepEqual(payload.recipient_ids,[]);
runState={active_root_id:'later'};await send();assert.equal(count,1);assert.equal(d.text,'第七镜先别跑');
''')

    def test_old_task_list_does_not_replace_crew_or_returned_task_list(self):
        self.execute('28-super-agent.js', r'''
state.taskManagerTab='tasks';const pending=deferred();api=()=>pending.promise;
const loading=loadThreads();stopTaskRefresh();state.taskManagerTab='crew';
await loadThreads();state.taskManagerTab='tasks';viewState.threads=[{thread_id:'new'}];
pending.resolve({threads:[{thread_id:'old'}]});await loading;assert.equal(viewState.threads[0].thread_id,'new');
''')

    def test_group_composer_accepts_dropped_files(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
const compose = { classList:{ add(){}, remove(){} }, contains(){ return false; } };
const drop = (files, types = ['Files'], extra = {}) => pane.listeners.drop({
  target:{ closest: () => compose }, preventDefault(){},
  dataTransfer:{ files, types, items:[], getData:()=>'', ...extra },
});
drop(['dropped-file']); await turn();
assert.equal(draft().files.length, 1);
assert.equal(draft().files[0].id, 'file');
$('[data-attach]').disabled = true;
drop(['blocked-file']); await turn();
assert.equal(draft().files.length, 1);
$('[data-attach]').disabled = false;
drop(['folder'], ['Files'], { items:[{ webkitGetAsEntry: () => ({ isDirectory:true }) }] });
await turn();
assert.equal(draft().files.length, 1);
assert.match($('#crewNotice').textContent, /不支持文件夹/);
''')

    def test_super_agent_only_shows_crew_tab(self):
        self.execute('35-crew-chat.js', INTERACTIONS + r'''
await start();
assert.equal($('#taskTab').hidden, true);
assert.equal($('#taskPage').hidden, true);
assert.equal($('#crewPage').hidden, false);
assert.equal(state.taskManagerTab, 'crew');
changeTab('tasks');
assert.equal(state.taskManagerTab, 'crew');
''')

    def test_new_page_uses_internal_tabs_and_ime_composition_guard(self):
        html = (ROOT / 'public/index.html').read_text('utf-8')
        self.assertIn('id="crewPage"', html[html.index('id="superAgentView"'):])
        source = (ROOT / 'public/js/35-crew-chat.js').read_text('utf-8')
        self.assertIn('!e.isComposing && !composing && e.keyCode !== 229', source)
        self.assertNotIn('state.pendingFiles', source)
        self.assertNotIn('/api/uploads', source)

    def test_member_queue_lives_outside_messages_and_202_rolls_back(self):
        html = (ROOT / 'public/index.html').read_text('utf-8')
        composer = html[html.index('class="composer-wrap"'):html.index('id="composerForm"')]
        self.assertIn('id="memberInbox"', composer)
        messages = (ROOT / 'public/js/04-messages.js').read_text('utf-8')
        queue_body = messages[messages.index('export function renderMemberQueue'):]
        # CI 检出是 CRLF：函数末尾是 \r\n}，只认行首的 \n + }，不要写 \n}\n。
        queue_body = queue_body[:queue_body.index('\n}')]
        self.assertIn("$('#memberInbox')", queue_body)
        self.assertNotIn("$('#messages')", queue_body)
        self.assertNotIn('container.append(host)', queue_body)
        self.assertNotIn('scrollToBottom', queue_body)
        stream = (ROOT / 'public/js/11-run-stream.js').read_text('utf-8')
        rollback = stream[stream.index('if (response.status === 202)'):]
        rollback = rollback[:rollback.index('return;')]
        self.assertIn('optimisticRow.remove()', rollback)
        self.assertIn('state.messages = state.messages.slice(0, -1)', rollback)
        self.assertIn('renderMemberQueue(payload.member_queue || [])', rollback)
        bind = (ROOT / 'public/js/15-bind-events.js').read_text('utf-8')
        self.assertIn("dataset.sendMode === 'member-queue'", bind)
        self.assertNotIn("$('#sendButton').title === '加入成员队列'", bind)

    def test_handoff_card_parses_prose_and_trailing_json(self):
        self.execute('02c-handoff.js', r'''
const action = { crew_action:'assign', member_id:'prompter',
  content:'【任务：反推】\n\n图片（打开看）：\nD:\\work\\ref.png\n\n产出：写到这个路径：\nD:\\work\\out.md\n\n1.【正向】120 词\n2.【负面】85 词' };
const parsed = parseHandoff('图片已定位。\n\n' + JSON.stringify(action));
assert.equal(parsed.action.crew_action, 'assign');
assert.equal(parsed.action.member_id, 'prompter');
assert.equal(parsed.prose, '图片已定位。');
const view = handoffView(parsed.action, { authorName:'导演 Agent' });
assert.equal(view.verb, '派活');
assert.equal(view.from, '导演 Agent');
assert.equal(view.to, 'prompter');
assert.equal(view.title, '【任务：反推】');
assert.deepEqual(view.paths.map((item) => item.label), ['输入图片', '产出路径']);
assert.equal(view.paths[1].path, 'D:\\work\\out.md');
assert.deepEqual(view.steps, ['【正向】120 词', '【负面】85 词']);
assert.ok(view.copyText.includes('【任务：反推】'));
assert.equal(parseHandoff(JSON.stringify(action)).prose, '');
assert.equal(parseHandoff('说明\n\n```json\n' + JSON.stringify(action) + '\n```').prose, '说明');
const broken = JSON.stringify({ crew_action:'assign', member_id:'x', content:'[图]' }).replace('[', '\\[');
assert.equal(parseHandoff(broken).action.member_id, 'x');
assert.equal(parseHandoff('普通回复，没有动作'), null);
assert.equal(parseHandoff('{"crew_action":"delete"}'), null);
assert.equal(parseHandoff('说明\n\n{"crew_action":'), null);
const history = handoffView({ crew_action:'history', query:'灯塔', after_seq:3, offset:1 }, { authorName:'提示词师' });
assert.equal(history.verb, '查记录');
assert.deepEqual(history.fields, [['关键词','灯塔'],['起始序号','3'],['偏移','1']]);
const emptyHistory = handoffView({ crew_action:'history', query:'', after_seq:0, offset:0 }, { authorName:'导演' });
assert.equal(emptyHistory.fields[0][1], '（空）');
assert.match(emptyHistory.note, /全部历史/);
assert.equal(isHistoryAction(JSON.stringify({ crew_action:'history', query:'x' })), true);
assert.equal(isHistoryAction(JSON.stringify({ crew_action:'assign', member_id:'x', content:'y' })), false);
const proposal = handoffView({ crew_action:'tool_proposal', tool_name:'write_file', arguments:{path:'a.md'} }, { authorName:'导演' });
assert.equal(proposal.title, 'write_file');
assert.deepEqual(proposal.fields, [['path','a.md']]);
''')
        media = (ROOT / 'public/js/03-media.js').read_text('utf-8')
        self.assertIn('handoffCardMarkup(parseHandoff(run.result)', media)
        self.assertIn('handoffCardMarkup(parseHandoff(item.text)', media)
        self.assertIn('view.lead', media, 'JSON 前的说明必须保留为卡片首段')
        messages = (ROOT / 'public/js/04-messages.js').read_text('utf-8')
        self.assertIn('handoffMarkup(message.content', messages, '无 activity 的后台任务回复也要渲染交接卡')
        self.assertIn('isHistoryAction(message.content)', messages, '内部历史查询不进入聊天流')
        crew = (ROOT / 'public/js/35-crew-chat.js').read_text('utf-8')
        self.assertIn('isHistoryAction(m.content)', crew, '群聊不展示内部历史查询')
        self.assertIn('const CREW_ONLY = true', crew, '临时只保留协作对话页签')
        css = (ROOT / 'public/styles.css').read_text('utf-8')
        self.assertIn('.handoff {', css)
        bind = (ROOT / 'public/js/15-bind-events.js').read_text('utf-8')
        self.assertIn('data-copy-handoff', bind)


# Run with: python -m tests.test_crew_chat_frontend <screenshot-directory>
# Write a product to the assistant message after its first native DTO is read, exactly
# as a finishing Job would. The same page must then pick it up without navigation.
if __name__ == '__main__':
    import sys
    from unittest.mock import patch
    from PIL import Image, ImageDraw
    from naiba.crew.native_messages import native_replies
    from tests.test_crew_e2e import CrewWireTests

    fixture = CrewWireTests()
    # 浏览器验收要真的保存「成员与 API」：agent id 撞上内置「导演 Agent」(built_in) 会让
    # /api/agents 返回两行同 id，后端按「成员 ID 重复或保留」拒掉。后缀避开内置名。
    fixture.AGENT_SUFFIX = '-fixture'
    fixture.setUp()
    try:
        fixture.create_team()
        art = Path(fixture.app.config.data['workspace_dir']) / '灯塔分镜.png'
        art.parent.mkdir(parents=True, exist_ok=True)
        pic = Image.new('RGB', (400, 200), '#23364c')
        draw = ImageDraw.Draw(pic)
        draw.polygon([(0,155),(155,126),(245,148),(312,135),(400,166),(400,200),(0,200)], fill='#537486')
        draw.polygon([(270,138),(278,69),(294,69),(301,139)], fill='#ebe1c4')
        draw.rectangle((275,62,297,72),fill='#ffd784')
        draw.polygon([(272,62),(286,52),(300,62)], fill='#b86558')
        pic.save(art)
        injected = set()
        # A deterministic busy member for the reload/queued-send browser check.
        original_chat = fixture.app.runs._run_chat
        def held_chat(rid,cancel):
            if fixture.app.runs.get(rid)['message'] == 'queue-browser-hold':
                cancel.wait(35)
            return original_chat(rid,cancel)
        fixture.app.runs._run_chat = held_chat

        def read_then_finish(store, crew_id, ids):
            result = native_replies(store,crew_id,ids)
            for msg in result.values():
                if msg['id'] not in injected:
                    injected.add(msg['id'])
                    from naiba.crew.artifacts import lookup
                    scope = lookup(store.storage,msg['metadata']['run_id'],msg['conversation_id'])
                    with art.open('rb') as stream:
                        source = scope.store_stream(stream,art.name)
                    item = {'name':art.name,'source':source,'path':source,'thumb_path':source}
                    fixture.app.storage.merge_message_metadata(msg['conversation_id'],msg['id'],{'attachments':[item]})
            return result

        with patch('naiba.crew.native_messages.native_replies',side_effect=read_then_finish):
            subprocess.run(['node',str(ROOT/'tests/crew_member_browser.cjs'),fixture.base.split('/api/')[0],sys.argv[1]],check=True)
    finally:
        fixture.doCleanups()
