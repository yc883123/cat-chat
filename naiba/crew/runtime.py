"""Bounded crew execution with durable positions and one admission gate per crew.

A crew runs one worker per busy member: two idle members can work on two
different roots at the same time, while the three existing mutual exclusions
(the member inbox ticket, the member's own top-level Run and one root's single
position) still decide *which* (root, member) pairs are runnable.
"""
import json
import logging
import threading
import time

from naiba.crew.activity import public_history, public_text, request_snapshot, secrets, visible_reply
from naiba.crew.approvals import CrewApprovals
from naiba.crew.context import _public_row
from naiba.crew.store import CrewConflict, digest
from naiba.crew.runtime_member import MemberError, control, member_input, resolve_member, split_action
from naiba.storage.crews_runtime import DispatchLedger, initial_position


NOTES = {'queued':'已进入成员队列', 'running':'成员正在处理', 'completed':'成员已完成此轮处理',
         'failed':'本轮有成员执行失败，请查看记录', 'interrupted':'运行已中断，请核对记录后重新发送',
         'waiting_user':'组长已给出建议，等待用户继续', 'awaiting_runtime':'历史消息仅保存，未投递',
         'waiting_approval':'等待用户决定', 'interjection_pending':'插话已保存，下一步处理',
         'interjection_delivered':'插话已投递给成员'}
MAX_PENDING = 32


from naiba.crew.member_queue import MemberSlotBusy


class _Lane:
    def __init__(self):
        self.lock = threading.RLock()
        self.workers = {}          # member_id -> Thread
        self.run_ids = {}          # member_id -> 正在跑的成员 Run ID
        self.cancel = threading.Event()

    @property
    def worker(self):
        """The single busy worker, or ``None``; kept for single-member callers/tests."""
        for thread in self.workers.values():
            if thread.is_alive():
                return thread
        return None


class CrewRuntime:
    def __init__(self, app, store):
        self.app = app
        self.store = store
        self.ledger = DispatchLedger(store)
        from naiba.crew.member_queue import DirectDrain
        self.direct_drain = DirectDrain(app)
        self.approvals = CrewApprovals(app, store)
        self.approvals.recover()
        self.ledger.interrupt()
        self.lock = threading.Lock()
        self.lanes = {}
        self.closed = False

    def lane(self, crew_id):
        with self.lock:
            if self.closed:
                raise CrewConflict('协作运行器已关闭')
            return self.lanes.setdefault(crew_id, _Lane())

    def _runnable_members(self, crew_id, lane):
        rows = self.ledger.runnable_tasks(crew_id)
        if rows is None or isinstance(rows, str):
            return []
        return rows

    def kick(self, crew_id, lane):
        # Caller owns lane.lock. Selection, worker release and wake-up are
        # serialized, so a decision racing a worker's exit cannot be lost.
        with self.lock:
            if self.closed or self.ledger.is_paused(crew_id):
                return
            for row in self._runnable_members(crew_id, lane):
                member = row[1]
                worker = lane.workers.get(member)
                if worker and worker.is_alive():
                    continue
                worker = threading.Thread(target=self._work, args=(crew_id,lane,member),
                                          name=f'crew-dispatch:{member}', daemon=True)
                lane.workers[member] = worker
                worker.start()

    def wake_member(self, crew_id):
        try:
            lane = self.lane(crew_id)
        except CrewConflict:
            return
        with lane.lock:
            self.kick(crew_id, lane)

    def post(self, crew_id, args, *, interject=False, root=''):
        lane = self.lane(crew_id)
        with lane.lock:
            if interject:
                msg, state = self.ledger.interject(crew_id,root,args)
                self.kick(crew_id,lane)
            else:
                msg, fresh, state = self.ledger.admit(crew_id,args,{'delivery_status':'queued'},MAX_PENDING,
                    member_queue=getattr(self.app,'runs',None) is not None)
                if fresh:
                    self.kick(crew_id,lane)
            return {'message':msg, 'delivery_status':state, 'delivery_note':NOTES.get(state,NOTES['interrupted']),
                    'runtime':self.ledger.summary(crew_id)}

    def set_paused(self, crew_id, paused, key):
        lane = self.lane(crew_id)
        with lane.lock:
            self.ledger.pause(crew_id,paused,key)
            if paused:
                for run_id in [value for value in lane.run_ids.values() if value]:
                    self.app.runs.cancel(run_id)
            else:
                self.kick(crew_id,lane)
            return {'runtime':self.ledger.summary(crew_id)}

    def decide(self, crew_id, approval_id, body):
        lane = self.lane(crew_id)
        with lane.lock:
            self.store.get_crew(crew_id)
            result = self.approvals.decide(crew_id,approval_id,body)
            self.kick(crew_id,lane)
            return {**result,'runtime':self.ledger.summary(crew_id)}

    def page(self, crew_id, after, limit):
        lane = self.lane(crew_id)
        with lane.lock:
            page = self.ledger.page(crew_id, after, limit)
            runs = [{'member_id':mid,'run_id':rid} for mid,rid in lane.run_ids.items() if rid]
            page['runtime']['active_runs'] = runs
            page['runtime']['active_run_id'] = runs[0]['run_id'] if runs else ''
            confirmations = []
            for item in runs:
                confirmations.extend(self.app.runs.confirmation_snapshot(item['run_id']))
            page['runtime']['run_confirmations'] = confirmations
            page['approvals'] = self.approvals.cards(crew_id)
            runtime = page['runtime']
            if runtime['status'] in ('queued', 'running', 'waiting_approval') and not lane.workers:
                # 兜底唤醒：任何一次漏唤醒（或进程换来的第一轮）都能被下一次轮询接上，
                # 不会让一条还在进行中的根任务永远没人跑。
                self.kick(crew_id,lane)
            return page

    def shutdown(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            lanes = list(self.lanes.values())
            workers = [worker for lane in lanes for worker in lane.workers.values() if worker]
        for lane in lanes:
            lane.cancel.set()
        self.direct_drain.shutdown()
        deadline = time.monotonic()+3
        for worker in workers:
            worker.join(max(0,deadline-time.monotonic()))
        self.ledger.interrupt()

    def _release(self, lane, member_id):
        """注销本成员的 worker；必须在 lane.lock 内调用。

        注销与「选段」必须是同一个临界区：否则会出现这段窗口——worker 判定没活可干、
        还没把自己摘掉，另一个线程 kick 看到「线程仍在」就跳过了，随后 worker 退出，
        这个成员再也没有人唤醒（CI 的慢调度上就会偶发地永久卡住）。
        """
        if lane.workers.get(member_id) is threading.current_thread():
            lane.workers.pop(member_id, None)

    def _work(self, crew_id, lane, member_id):
        try:
            while True:
                with lane.lock:
                    if self.closed or self.ledger.is_paused(crew_id):
                        self._release(lane, member_id)
                        return
                    rows = self._runnable_members(crew_id, lane)
                    if rows is None:
                        self._release(lane, member_id)
                        return
                    if isinstance(rows, str):
                        # 有段等着跑，但没有一段可以跑（成员队列/在途 Run 占着）。
                        # 保留 worker 轮询，等占用的那一方放手。
                        turn, task = None, None
                    else:
                        row = next((item for item in rows if item[1] == member_id), None)
                        if row is None:
                            # 本成员此刻没有可跑的段：自己的活干完了，让位给别的成员。
                            self._release(lane, member_id)
                            return
                        root, _, _, position = row
                        turn = _Turn(self,crew_id,root,member_id,position,lane)
                        try:
                            task = turn.prepare()
                        except Exception as exc:
                            turn.fail(exc)
                            self.kick(crew_id,lane)
                            continue
                        if task == 'wait':
                            self._release(lane, member_id)
                            return
                        # prepare() may have handed the baton to another member.
                        self.kick(crew_id,lane)
                if task is None:
                    time.sleep(.12)
                elif task == 'call':
                    turn.call()
                    # A failed or routed turn can hand work to another member; that
                    # member needs a worker even though this one is about to exit.
                    with lane.lock:
                        self.kick(crew_id,lane)
        except Exception:
            logging.getLogger(__name__).exception('crew worker stopped')
        finally:
            with lane.lock:
                self._release(lane, member_id)


class _Turn:
    def __init__(self, runtime, crew_id, root, member_id, position, lane):
        self.runtime = runtime
        self.store = runtime.store
        self.ledger = runtime.ledger
        self.lane = lane
        self.cid = crew_id
        self.root = self.store.get_message(crew_id, root)
        self.crew = self.store.get_crew(crew_id, self.root['revision'])
        self.members = {m['member_id']:m for m in self.crew['members']}
        self.mid = member_id
        self.member = self.members[member_id]
        self.failed_here = False
        position = position or {}
        # 占位段（还没轮到过）只有空 position：真正的位置在接棒这一刻才生成。
        self.p = position if position.get('mid') == member_id else initial_position(self.root, member_id)
        self.source = self.store.get_message(crew_id,self.p['source'])

    def save(self, status='running', inflight=''):
        self.ledger.save(self.root['id'],self.mid,self.p,status,inflight=inflight)

    def write(self, source, sender, target, content, kind, rid='', **metadata):
        key = digest([source['id'],sender,target,kind,rid,metadata.get('member_id')])
        return self.store.append_message(self.cid, request_id=key, kind=kind, sender_id=sender,
            recipient_ids=[target], content=content, revision=self.crew['revision'],source_message_id=source['id'],
            run_id=rid,metadata={'root_message_id':self.root['id'], **metadata})

    def hand_over(self, source, mid):
        """把这一棒的后续工作交给 ``mid``：当前段结束，目标段开始。"""
        if mid == self.mid:
            self.p.update(stage='model', source=source['id'])
            self.save()
            return
        fresh = {'stage':'model','index':self.p['index'],'mid':mid,'source':source['id'],
                 'remaining':self.p['remaining'],'returned':list(self.p['returned']),
                 'failed':self.p['failed'],'waiting_user':self.p['waiting_user']}
        self.ledger.hand_over(self.root['id'], self.mid, mid, fresh,
                              status='failed' if self.failed_here else 'completed')
        self.p = fresh
        self.mid = mid
        self.member = self.members[mid]
        self.source = source
        self.failed_here = False

    def advance(self, source=None, mid=None):
        for key in ('reply','rid','history','approval'):
            self.p.pop(key,None)
        if not mid:
            self.p['index'] += 1
            if self.p['index'] >= len(self.root['recipient_ids']):
                self.save('failed' if self.p['failed'] else 'waiting_user' if self.p['waiting_user'] else 'completed')
                return
            mid = self.root['recipient_ids'][self.p['index']]
            source = self.root
        self.hand_over(source, mid)

    @staticmethod
    def failure_note(exc):
        return str(exc) if isinstance(exc, MemberError) else '成员模型或上下文读取失败，请检查供应商和附件'

    def fail(self, exc):
        note = self.failure_note(exc)
        if self.p['stage']=='route' and self.p.get('rid'):
            self.ledger.route_failure(self.p['rid'],note)
        self.write(self.source,'system','user',f"{self.member['name']}：{note}",'system',
                   delivery_status='failed', member_id=self.mid)
        self.p['failed'] = True
        self.failed_here = True
        self.advance()

    def prepare(self):
        stage = self.p['stage']
        self.inputs = self.ledger.inputs(self.root['id'])
        if self.inputs and stage != 'model':
            # The unsent assignment/proposal/reply belongs to the old user intent.
            for key in ('reply','rid','history','approval'):
                self.p.pop(key,None)
            self.p['stage'] = stage = 'model'
        if stage == 'model':
            self.save()
            return 'call'
        if stage == 'approval':
            self.runtime.approvals.expire(self.cid)
            card = next((c for c in self.runtime.approvals.cards(self.cid) if c['id']==self.p['approval']),None)
            if card and card['status']=='pending':
                self.save('waiting_approval')
                return 'wait'
            if not card:
                raise MemberError('找不到本轮工具审批记录，请核对消息')
            if card['status']=='approved':
                # Keep this *crew's* gate through the adapter boundary. No global
                # lock, no SQLite transaction spanning external IO. An ambiguous
                # crash is terminal and cannot automatically resubmit the effect.
                self.save(inflight='effect:'+card['id'])
                card = self.runtime.approvals.execute(self.cid,card['id'])['approval']
            if card['status']=='unknown':
                self.save('interrupted')
                return
            if card['status']=='failed':
                self.p['failed'] = True
                self.failed_here = True
            elif card['status'] not in ('completed','submitted'):
                self.p['waiting_user'] = True
            self.advance()
            return
        text, rid = self.p['reply'], self.p['rid']
        # 动作可以写在整条回复里，也可以写成「说明 + 末尾 JSON」。后半段正文不能丢：
        # 先按普通回复落一条，再按动作派发/审批/查记录。
        action, visible = split_action(text)
        if action is not None and visible.strip():
            self.write(self.source,self.mid,'user',visible,'assistant',rid)
        if action and action['crew_action']=='tool_proposal':
            resolve_member(self.runtime.app,self.ledger,self.crew,self.member)
            item = self.runtime.approvals.propose(self.cid,self.source['id'],self.mid,rid,action)
            self.p.update(stage='approval',approval=item['approval']['id'])
            self.save('waiting_approval')
        elif action and action['crew_action']=='history':
            from naiba.crew.context import CrewContext
            history = self.p.setdefault('history',[])
            if len(history)>=4 or set(action)-{'crew_action','query','after_seq','offset'}:
                raise MemberError('历史查询超过次数或参数无效')
            query = str(action.get('query') or '').strip()
            after_seq, offset = action.get('after_seq',0), action.get('offset',0)
            if not query and not after_seq and not offset:
                # 空关键词 + 0/0 等于“把全部历史再倒一遍”：模型会原地打转，
                # 第 4 次撞硬限制整轮失败。只回一条模型可见提示，不写群消息。
                history.extend([{'role':'assistant','content':text},
                                {'role':'user','content':'历史查询未执行：空关键词且没有游标。请给出关键词，或直接使用当前任务/最近消息继续；不要重复空查询。'}])
                self.p.update(stage='model')
                self.save()
                return
            ctx = CrewContext(self.store,self.cid,self.mid,self.source['id'])
            try:
                result = ctx.history(query=query, after_seq=after_seq, offset=offset,limit=8,budget_chars=6000)
            except ValueError as exc:
                # 参数坏（超范围/偏移越界）也只提示模型重试，不让整轮硬失败。
                history.extend([{'role':'assistant','content':text},
                                {'role':'user','content':f'历史查询未执行：{exc}。请改用有效关键词或游标，或直接继续。'}])
                self.p.update(stage='model')
                self.save()
                return
            history.extend([{'role':'assistant','content':text}, {'role':'user','content':json.dumps(result,ensure_ascii=False)}])
            self.p.update(stage='model')
            self.ledger.save_history(rid,json.dumps(public_history(result,secrets(self.runtime.app.config)),ensure_ascii=False),
                                     self.root['id'],self.p)
        else:
            self.advance(*self.route(self.source,self.mid,visible,action,rid))

    def call(self):
        admitted = stale = False
        output, usage = None, {}
        cancel = threading.Event()
        try:
            if self.p['remaining']<=0:
                raise MemberError('本轮模型调用已达上限')
            agent, profile, skills = resolve_member(self.runtime.app,self.ledger,self.crew,self.member)
            manifest = []
            private = secrets(self.runtime.app.config,profile)
            native_images = [] if getattr(self.runtime.app, 'runs', None) is not None else None
            _, messages = member_input(self.store,self.crew,self.member,self.source,agent,profile,skills,
                                       app=self.runtime.app,manifest=manifest,
                                       **({'native_images': native_images} if native_images is not None else {}))
            messages.extend(self.p.get('history',[]))
            total, corrections = self.ledger.input_context(self.root['id'])
            if corrections:
                texts = [_public_row(row)['content'] for row in corrections]
                messages.append({'role':'user','content':f'本任务插话共 {total} 条，按顺序展示最近 {len(texts)} 条；请按最新要求处理下一步。\n'+'\n'.join(texts)})
            snapshot = request_snapshot(messages,manifest,private)
            rid = self.ledger.begin_call(self.root['id'],self.source,self.mid)
            def allow_send():
                nonlocal admitted, stale
                with self.lane.lock:
                    if admitted or self.runtime.closed or cancel.is_set():
                        return False
                    if self.ledger.is_paused(self.cid) or self.ledger.inputs(self.root['id'])!=self.inputs:
                        stale = True
                        return False
                    resolve_member(self.runtime.app,self.ledger,self.crew,self.member)
                    self.p['remaining'] -= 1
                    admitted = self.ledger.mark_send(rid,self.root['id'],self.p,self.inputs,snapshot=snapshot)
                    return admitted
            # Some adapters can promote a reasoning-only action into complete()'s
            # return value. An authoritative content-only event takes precedence,
            # including when the provider returned no public text at all.
            public = {}
            def capture(event):
                if event['type']=='done':
                    public['content'] = event['content']
            opts = {'stream':False,'tools':[],'request_attempts':1,'request_timeout_seconds':45,
                    'raw_content_sink':capture,
                    'before_request_send':allow_send,'cancel_event':cancel,
                    'max_tokens':min(int(profile.get('max_output_tokens') or 4096),4096)}
            models = self.runtime.app.models
            models.last_usage = {}
            with self.lane.lock:
                if self.runtime.closed:
                    return
                self.lane.cancel = cancel
            if native_images is not None:
                from naiba.crew.chat_dispatch import execute
                text, usage = execute(self, rid, messages, native_images, cancel, allow_send)
            else:
                from naiba.llm.thinking import conversation_reasoning_effort
                effort = conversation_reasoning_effort(self.member, profile)
                profile['reasoning_effort'] = effort
                opts['reasoning_enabled'] = effort != 'off'
                text = models.complete(profile,messages,opts)
                usage = models.last_usage
            if 'content' in public:
                from naiba.llm.runtime import ModelRuntime
                text = ModelRuntime._clean_content(public['content'])
            text = visible_reply(text,private)
            output = public_text(text,private)
            with self.lane.lock:
                if self.runtime.closed or stale:
                    return
                if not admitted:
                    raise MemberError('模型请求未获准发送')
                if cancel.is_set():
                    raise MemberError('本轮已中断')
                if getattr(models,'last_finish_reason','') in ('length','tool_calls','content_filter'):
                    raise MemberError('模型返回截断、工具请求或被过滤的回复')
                control(text)
                self.p.update(stage='route',reply=text,rid=rid)
                self.ledger.finish_call(rid,output,usage,root=self.root['id'],position=self.p)
        except MemberSlotBusy as exc:
            from naiba.crew.member_queue import MemberInputYielded
            if isinstance(exc, MemberInputYielded):
                with self.lane.lock:
                    self.ledger.finish_call(rid, None, usage, error='先处理新的人工指令')
                    self.p.update(stage='model')
                    self.save()
            # A direct send won the slot after selection; leave the checkpoint unsent.
            return
        except Exception as exc:
            with self.lane.lock:
                if not self.runtime.closed and not stale:
                    if admitted:
                        self.ledger.finish_call(rid,output,usage,error=self.failure_note(exc))
                    if self.ledger.inputs(self.root['id']) and admitted:
                        self.p.update(stage='model')
                        self.save()
                    else:
                        self.fail(exc)

    def route(self, source, mid, text, command, rid):
        if command:
            action = command['crew_action']
            if set(command) != {'crew_action','member_id','content'} or action not in ('assign','return'):
                raise MemberError('成员请求了未开放的操作')
            target, body = command['member_id'], command['content']
            if (not isinstance(target,str) or target not in self.members or self.members[target]['reports_to'] != mid
                    or self.members[mid]['reports_to'] != 'user' or not isinstance(body,str) or not 0<len(body.strip())<=8000):
                raise MemberError('派活范围或任务正文无效')
            if action == 'return' and (source['metadata'].get('action') != 'deliver'
                                      or source['sender_id'] != target or target in self.p['returned']):
                raise MemberError('本次交付不能再次退回')
            if source['metadata'].get('action') == 'deliver' and self.crew['rules']['wait_after_review']:
                self.p['waiting_user'] = True
                verb = '退回给' if action == 'return' else '派给'
                suggestion = f"组长建议{verb}{self.members[target]['name']}：{body}\n发下一条消息后继续。"
                self.write(source,mid,'user',suggestion,'assistant',rid,delivery_status='waiting_user')
                return None, None
            if action == 'return':
                self.p['returned'].append(target)
            event = self.write(source,mid,target,body,'handoff' if action=='assign' else 'review',rid,action=action)
            return event, target
        if source['metadata'].get('action') in ('assign','return'):
            manager = self.members[mid]['reports_to']
            return self.write(source,mid,manager,text,'handoff',rid,action='deliver'), manager
        if source['metadata'].get('action') == 'deliver':
            self.write(source,mid,source['sender_id'],'已收取交付','review',rid,action='accept')
        self.write(source,mid,'user',text,'assistant',rid)
        return None, None
