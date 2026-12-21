"""Authenticated crew API domain. Only server-resolved member and upload data enter the ledger."""
from __future__ import annotations

import copy
from http import HTTPStatus

from naiba.core.contracts import CREW_MEMBER_FIELDS, CREW_MEMBER_POLICY_DEFAULTS, CREW_RULE_DEFAULTS
from naiba.llm.thinking import THINKING_EFFORT_KEYS
from naiba.crew.store import CrewConflict, CrewStore, digest, request_key


DELIVERY = {'delivery_status': 'awaiting_runtime', 'delivery_note': '消息已保存，成员尚未接入执行'}


def _fields(value, allowed):
    if not isinstance(value, dict) or set(value) - set(allowed):
        raise ValueError('包含不支持的字段；不能提交供应商配置、权限或运行记录')


def _text(value, label, maximum):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f'{label}需要 1–{maximum} 个字符')
    return value.strip()


class CrewService:
    def __init__(self, app, *, enable_runtime=False):
        self.app = app
        self.store = CrewStore(app.storage)
        self.runtime = None
        if enable_runtime:
            from naiba.crew.runtime import CrewRuntime
            self.runtime = CrewRuntime(app, self.store)

    def _member_selection(self, body):
        raw = body.get('members')
        if not isinstance(raw, list) or not 1 <= len(raw) <= 64:
            raise ValueError('请选择 1–64 位成员')
        members = []
        by_id = {}
        for row in raw:
            _fields(row, CREW_MEMBER_FIELDS)
            member = {key: _text(row.get(key, CREW_MEMBER_POLICY_DEFAULTS.get(key)), key, 512) for key in CREW_MEMBER_FIELDS}
            if member['permission_mode'] not in ('confirm', 'auto', 'full'):
                raise ValueError('成员权限档位无效')
            if member['reasoning_effort'] not in ('auto', 'off', 'low', 'medium', 'high'):
                raise ValueError('成员思考强度无效')
            mid = member['agent_id']
            if mid in by_id or mid in {'user', 'system'}:
                raise ValueError('成员 ID 重复或保留')
            by_id[mid] = member
            members.append(member)
        for member in members:
            parent = member['reports_to']
            if parent != 'user' and (parent not in by_id or by_id[parent]['reports_to'] != 'user'):
                raise ValueError('仅支持用户→组长→组员，不允许循环、自指或向未入组成员汇报')
        return members

    def _bindings(self, members):
        config = self.app.config
        agents, profiles = {}, {}
        for row in members:
            mid, pid, key = row['agent_id'], row['provider_id'], row['model_key']
            agent = config.get_agent(mid)
            if not agent or agent.get('id') != mid:
                raise ValueError('所选 Agent 已不存在')
            agents[mid] = copy.deepcopy(agent)
            if key not in profiles:
                profile = config.profile(key)
                if not profile or key != f"{profile['kind']}:{profile['id']}":
                    raise ValueError('模型档案不匹配')
                profiles[key] = copy.deepcopy(profile)
            if profiles[key]['id'] != pid:
                raise ValueError('供应商与模型档案不匹配')
        return agents, profiles

    def configure(self, crew_id, body):
        fields = {'name','members','rules','request_id'}
        _fields(body, fields | ({'expected_revision'} if crew_id else set()))
        request_key(body.get('request_id'))
        if crew_id and (type(body.get('expected_revision')) is not int or body['expected_revision'] < 1):
            raise ValueError('修改需要有效的 expected_revision')
        old = self.store.replayed_config(crew_id, body)
        if old:
            return old
        if crew_id and self.store.get_crew(crew_id)['revision'] != body['expected_revision']:
            raise CrewConflict('成员版本已更新，请重新加载')
        name = _text(body.get('name'), '对话名称', 160)
        rules = body.get('rules', {})
        _fields(rules, CREW_RULE_DEFAULTS)
        if not all(type(v) is bool for v in rules.values()):
            raise ValueError('组队规则必须为布尔值')
        rules = {**CREW_RULE_DEFAULTS, **rules}
        members = self._member_selection(body)
        config = self.app.config
        with config.lock:
            agents, profiles = self._bindings(members)
        catalogs = {}
        for key, profile in profiles.items():
            try:
                rows = self.app.models.list_online_models(profile)
                catalogs[key] = {row['id']: row for row in rows}
            except Exception as exc:
                # Upstream errors may contain endpoints or credentials.
                raise ValueError('供应商模型目录读取失败，请检查连接后重试') from exc
        snapshots = []
        for member in members:
            mid, key = member['agent_id'], member['model_key']
            model = catalogs[key].get(member['model_name'])
            if not model:
                raise ValueError('所选模型不在该供应商的当前目录中')
            agent, profile = agents[mid], profiles[key]
            snapshots.append({**member, 'member_id':mid, 'name':agent['name'], 'avatar':agent.get('avatar') or '',
                              'role':'leader' if member['reports_to'] == 'user' else 'member',
                              'provider_name':profile.get('name') or profile['id'],
                              'agent_fingerprint':digest(agent),
                              'profile_fingerprint':digest({k:profile.get(k) for k in (
                                  'kind', 'id', 'name', 'request_format', 'context_window', 'supports_images')}),
                              'tool_fingerprint':digest([agent.get('tool_scope'),agent.get('tool_opt_ins')]),
                              'skill_fingerprint':digest(agent.get('skill_ids') or []),
                              'model_capabilities':{k:model[k] for k in ('supports_images','context_window','max_output_tokens') if k in model}})
        # Discovery runs outside the config lock. Never accept results fetched for an old binding.
        with config.lock:
            if self._bindings(members) != (agents, profiles):
                raise CrewConflict('模型目录加载期间配置已更新，请重新选择')
            if self.runtime:
                from naiba.crew.runtime_member import MemberError, skill_text
                from naiba.storage.crews_runtime import save_bound_config
                try:
                    for m in snapshots:
                        m['skill_content_fingerprint'] = digest(skill_text(self.app, agents[m['agent_id']]))
                except MemberError as exc:
                    raise ValueError(str(exc)) from exc
                return save_bound_config(self.store, crew_id, body, name, rules, snapshots, profiles)
            return self.store.save_config(crew_id, body, name, rules, snapshots)

    def post_message(self, crew_id, body):
        _fields(body, {'request_id','content','recipient_ids','attachments','interject','source_message_id'})
        interject = body.get('interject',False)
        if type(interject) is not bool or ('source_message_id' in body and not interject):
            raise ValueError('插话标识或来源不正确')
        if interject:
            _text(body.get('source_message_id'),'原任务 ID',256)
            _text(body.get('content'),'插话',8000)
            if body.get('recipient_ids') or body.get('attachments'):
                raise ValueError('插话只接受文字；指定收件人或发送附件请新建任务')
            if not self.runtime:
                raise CrewConflict('成员尚未接入执行，无法插话')
        content = body.get('content', '')
        attachments = body.get('attachments', [])
        if not isinstance(attachments,list) or len(attachments)>64:
            raise ValueError('附件必须是最多 64 个上传凭据')
        if not isinstance(content,str) or len(content)>1_000_000 or not (content.strip() or attachments):
            raise ValueError('需要正文或附件，正文上限为 100 万字符')
        args = dict(request_id=request_key(body.get('request_id')), kind='user', sender_id='user',
                    recipient_ids=body.get('recipient_ids', []), content=content, attachments=attachments)
        if self.runtime:
            return self.runtime.post(crew_id,args,interject=interject,root=body.get('source_message_id',''))
        msg = self.store.append_message(crew_id, **args, metadata=DELIVERY)
        return {'message':msg, **DELIVERY}

    def api(self, method, parts, body, query):
        try:
            if parts[:1] == ['presets']:
                from naiba.crew.presets import handle
                return handle(self, method, parts[1:], body), HTTPStatus.OK
            if not parts and method=='GET':
                return {'crews':self.store.list_crews()}, HTTPStatus.OK
            if not parts and method=='POST':
                return {'crew':self.configure('', body)}, HTTPStatus.OK
            if len(parts)==1 and method=='GET':
                return {'crew':self.store.get_crew(parts[0])}, HTTPStatus.OK
            if len(parts)==1 and method=='PATCH':
                return {'crew':self.configure(parts[0],body)}, HTTPStatus.OK
            if method=='POST' and len(parts)==4 and parts[1]=='members' and parts[3]=='conversation':
                from urllib.parse import unquote
                from naiba.crew.sessions import bind
                _fields(body, set())
                return bind(self, parts[0], unquote(parts[2])), HTTPStatus.OK
            if method=='GET' and len(parts)==4 and parts[1]=='members' and parts[3]=='activity':
                from urllib.parse import unquote
                from naiba.crew.activity import activity_page, secrets
                return activity_page(self.store, parts[0], unquote(parts[2]), query.get('after',['0'])[0],
                                     int(query.get('limit',['30'])[0]), secrets(self.app.config)), HTTPStatus.OK
            if method=='GET' and len(parts)==4 and parts[1]=='messages' and parts[3]=='native':
                from naiba.crew.native_messages import native_replies
                self.store.get_message(parts[0],parts[2])
                return {'native_message':native_replies(self.store,parts[0],[parts[2]]).get(parts[2])}, HTTPStatus.OK
            if method == 'GET' and len(parts)==2 and parts[1]=='artifacts':
                from naiba.crew.artifacts import page as artifact_page
                self.store.get_crew(parts[0])
                return artifact_page(self.store.storage,parts[0],query.get('before',[None])[0]), HTTPStatus.OK
            if method == 'GET' and len(parts)==2 and parts[1]=='runtime':
                # 运行投影与聊天正文分开读：没有新消息也能刷新任务状态。
                self.store.get_crew(parts[0])
                if not self.runtime:
                    return {'runtime':None,'code':'crew_runtime_unavailable'}, HTTPStatus.OK
                return {'runtime':self.runtime.ledger.summary(parts[0])}, HTTPStatus.OK
            if method == 'GET' and len(parts)==2 and parts[1]=='tasks':
                # 任务列表：只读推导，按根分组计数，服务端分页。前端不自己数。
                self.store.get_crew(parts[0])
                from naiba.crew.tasks import page as task_page
                return task_page(self.store.storage, parts[0], query.get('root_id',[None])[0],
                                 query.get('bucket',[None])[0], query.get('cursor',[None])[0],
                                 int(query.get('limit',['20'])[0])), HTTPStatus.OK
            if method == 'GET' and len(parts)==3 and parts[1]=='tasks':
                self.store.get_crew(parts[0])
                from urllib.parse import unquote
                from naiba.crew.tasks import detail
                with self.store.storage._connect() as db:
                    return {'task':detail(db,parts[0],unquote(parts[2]))}, HTTPStatus.OK
            if method == 'GET' and len(parts)==2 and parts[1]=='summary':
                from naiba.crew.tasks import summary as crew_summary
                return crew_summary(self.store.storage, parts[0]), HTTPStatus.OK
            if len(parts)==2 and parts[1] == 'name' and method == 'PATCH':
                from naiba.crew.removal import rename
                return {'crew': rename(self.store, parts[0], body)}, HTTPStatus.OK
            if len(parts)==2 and parts[1] == 'archive' and method == 'POST':
                from naiba.crew.removal import archive
                return {'crew': archive(self.store, parts[0], body)}, HTTPStatus.OK
            if len(parts)==1 and method == 'DELETE':
                from naiba.crew.removal import delete
                result = delete(self.store, parts[0])
                return result, HTTPStatus.OK
            if method == 'POST' and parts == ['batch']:
                from naiba.crew.removal import batch
                return batch(self.store, body), HTTPStatus.OK
            if len(parts)==2 and parts[1]=='messages':
                if method=='GET':
                    if not self.runtime and 'native_after' not in query:
                        return self.store.messages(parts[0],int(query.get('after',['0'])[0]),int(query.get('limit',['100'])[0])), HTTPStatus.OK
                    read = self.runtime.page if self.runtime else self.store.messages
                    from naiba.crew.native_messages import updates
                    delta = updates(self.store, parts[0], query.get('native_after',[None])[0])
                    page = read(parts[0], int(query.get('after',['0'])[0]), int(query.get('limit',['100'])[0]),
                                **({'runtime_cursor':query['runtime_cursor'][0]} if self.runtime and query.get('runtime_cursor') else {}))
                    from naiba.crew.native_messages import native_replies
                    native = native_replies(self.store, parts[0], [m['id'] for m in page['messages'] if m['run_id']])
                    for msg in page['messages']:
                        if msg['id'] in native:
                            msg['native_message'] = native[msg['id']]
                    from naiba.crew.artifacts import page as artifact_page
                    return {**page, **delta, 'artifacts':artifact_page(self.store.storage,parts[0])}, HTTPStatus.OK
                if method=='POST':
                    return self.post_message(parts[0],body), HTTPStatus.OK
            if method=='POST' and ((len(parts)==2 and parts[1] in ('pause','resume','stop')) or
                                   (len(parts)==3 and parts[1]=='confirmations')):
                self.store.get_crew(parts[0])
                if not self.runtime:
                    return {'error':'成员尚未接入执行，此操作不可用','code':'crew_runtime_unavailable'}, HTTPStatus.CONFLICT
                if len(parts)==2:
                    _fields(body, {'request_id'})
                    if parts[1]=='stop':
                        return self.runtime.stop_current(parts[0],request_key(body.get('request_id'))), HTTPStatus.OK
                    return self.runtime.set_paused(parts[0],parts[1]=='pause',request_key(body.get('request_id'))), HTTPStatus.OK
                _fields(body, {'request_id','source_message_id','choice'})
                return self.runtime.decide(parts[0],parts[2],body), HTTPStatus.OK
            return {'error':'未知协作接口'}, HTTPStatus.NOT_FOUND
        except LookupError as exc:
            return {'error':str(exc)}, HTTPStatus.NOT_FOUND
        except CrewConflict as exc:
            return {'error':str(exc)}, HTTPStatus.CONFLICT
        except (ValueError,TypeError) as exc:
            return {'error':str(exc)}, HTTPStatus.BAD_REQUEST
