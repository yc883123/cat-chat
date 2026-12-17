"""Loopback member Runs: independently control the first read and the decision."""
import json
from itertools import product
from pathlib import Path
import threading
import time
import unittest
import urllib.request
from unittest.mock import patch

import test_crew_member_runs as fixtures


class BoundaryTests(unittest.TestCase):
    fixture = fixtures.MemberRunsTests
    setUp = fixture.setUp
    serve = fixture.serve
    api = fixture.api
    create_team = fixture.create_team
    bind = fixture.bind
    agent_id = fixture.agent_id
    AGENT_SUFFIX = fixture.AGENT_SUFFIX

    def test_delta_skips_projection(self):
        crew = self.create_team()
        url = f'/{crew}/messages?after=0'
        first = self.api(url)['runtime']
        delta = url+'&runtime_cursor='+first['runtime_cursor']
        with patch('naiba.crew.tasks.project', side_effect=AssertionError('redundant projection')):
            self.assertNotIn('root_summaries', self.api(delta)['runtime'])
        self.assertIn('root_summaries', self.api(url)['runtime'])
        self.assertIn('root_summaries', self.api(url+'&runtime_cursor=expired')['runtime'])
        self.api(f'/{crew}/messages', dict(request_id='new',content='test'))
        self.fixture.wait_for_reply(self,crew,'收到，已记下拍摄要求。')
        self.assertTrue(self.api(delta)['runtime']['root_summaries'])

    def test_presets_are_independent(self):
        crew = self.create_team()
        original = self.api('/'+crew)['crew']
        from naiba.core.contracts import CREW_MEMBER_FIELDS
        members = [{k:m[k] for k in CREW_MEMBER_FIELDS} for m in original['members']]
        saved = self.api('/presets', dict(name='film',members=members,rules={'cross_group':True}))['preset']
        self.assertFalse(saved['rules']['cross_group'])
        self.assertEqual(members, saved['members'])
        self.assertEqual(self.api('/presets')['presets'], [saved])
        updated = self.api('/presets/'+saved['id'],dict(name='new'))['preset']
        self.assertEqual(updated['name'], 'new')
        new = self.api(body=dict(name='second',request_id='second',members=updated['members'],rules=updated['rules']))['crew']
        self.api('/presets/'+saved['id']+'/delete', {})
        self.assertEqual(self.api('/presets')['presets'], [])
        self.assertEqual(original,self.api('/'+crew)['crew'])
        self.assertFalse(self.api('/'+new['id'])['crew']['rules']['cross_group'])

    def test_ready_group(self):
        self.ready_work(False)

    def test_progress_between_reads(self):
        self.progress_between_reads(False)

    def test_direct_progress_history(self):
        self.progress_between_reads(True)

    def progress_between_reads(self, direct):
        crew = self.create_team()
        cid = self.bind(crew)
        workspace = self.app.config.resolve_workspace_dir()
        workspace.mkdir(parents=True, exist_ok=True)
        replies = []
        for name in ('first', 'second'):
            path = workspace / (name + '.txt')
            path.write_text('result-' + name + '-719', encoding='utf8')
            replies.append(json.dumps(dict(type='tool', tool='read_file', arguments={'path': str(path)})))
        self.script['director'] = replies + ['finished']
        entered, release, captured = (threading.Event() for _ in range(3))
        complete = self.app.models.complete
        spec = self.app.tool_registry.get('read_file')
        execute = spec.execute
        reads, wire = [], []

        def record(args, active, context):
            reads.append(Path(args['path']).stem)
            return execute(args, active, context)

        def model(profile, messages, options, *args, **kwargs):
            if options.get('crew_decision'):
                wire.extend(messages)
                captured.set()
                return json.dumps(dict(action='progress', reply='report'))
            if reads == ['first']:
                entered.set()
                self.assertTrue(release.wait(12))
            return complete(profile, messages, options, *args, **kwargs)

        with patch.object(spec, 'execute', record), patch.object(self.app.models, 'complete', model):
            try:
                self.api(f'/{crew}/messages', dict(request_id='read-both', content='Read first then second', recipient_ids=['director']))
                self.assertTrue(entered.wait(5))
                if direct:
                    self.app.runs.submit_chat(dict(conversation_id=cid, request_id='ask', message='progress?',
                                                   member_receipt_only=True))
                else:
                    self.api(f'/{crew}/messages', dict(request_id='ask', content='progress?', recipient_ids=['director']))
                self.assertTrue(captured.wait(5))
                self.assertEqual(reads, ['first'])
            finally:
                release.set()
            self.fixture.wait_for_reply(self, crew, 'finished')
        self.assertEqual(reads, ['first', 'second'])
        if direct:
            self.app.runs.submit_chat(dict(conversation_id=cid, request_id='ask', message='progress?',
                                           member_receipt_only=True))
            with self.app.storage._connect() as db:
                history = db.execute("""SELECT role,content FROM messages WHERE conversation_id=?
                    AND content IN ('progress?', 'report') ORDER BY rowid""", (cid,)).fetchall()
            self.assertEqual([tuple(row) for row in history], [('user', 'progress?'), ('assistant', 'report')])
        payload = json.dumps(wire, ensure_ascii=False)
        self.assertIn('result-first-719', payload)
        self.assertNotIn('result-second-719', payload)

    def test_progress_wire_records(self):
        from naiba.crew.decisions import CREW_DECISION
        crew = self.create_team()
        entered, release, captured = (threading.Event() for _ in range(3))
        complete = self.app.models.complete
        self.script.update(director=['delivered-582', json.dumps(dict(action='progress', reply='report')), 'finished'])

        def block(profile, messages, options, *args, **kwargs):
            if options.get(CREW_DECISION):
                result = complete(profile, messages, options, *args, **kwargs)
                captured.set()
                return result
            if 'draft-active-719' in str(messages):
                entered.set()
                self.assertTrue(release.wait(12))
            return complete(profile, messages, options, *args, **kwargs)

        def send(key):
            self.api(f'/{crew}/messages', dict(request_id=key, content=key, recipient_ids=['director']))

        with patch.object(self.app.models, 'complete', block):
            send('first-draft')
            self.fixture.wait_for_reply(self, crew, 'delivered-582')
            try:
                send('draft-active-719')
                self.assertTrue(entered.wait(5))
                send('progress-query')
                self.assertTrue(captured.wait(5))
                self.assertEqual(len(self.requests), 2)
                payload = json.dumps(self.requests[1][1]['messages'], ensure_ascii=False)
                self.assertIn('progress-query', payload)
            finally:
                release.set()
            self.fixture.wait_for_reply(self, crew, 'finished')
            self.assertIn('draft-active-719', payload)
            self.assertIn('delivered-582', payload)

    def test_summary_usage_totals(self):
        self.exercise('menu', 'direct', False, 'summary', check_usage=True)

    def test_ready_direct(self):
        self.ready_work(True)

    def ready_work(self, direct):
        crew = self.create_team()
        cid = self.bind(crew, 'writer')
        entered, release, ready = (threading.Event() for _ in range(3))
        complete = self.app.models.complete
        self.script.update(director=['A done'], writer=['B independent', 'B dependent'])

        def block(profile, messages, options, *args, **kwargs):
            from naiba.crew.decisions import CREW_DECISION
            if options.get(CREW_DECISION):
                self.assertEqual(profile['id'], 'writer')
                self.assertIn('independent_8723', messages[-1]['content'])
                return json.dumps(dict(action='new', reply='ok'))
            if profile['id'] == 'director':
                entered.set()
                self.assertTrue(release.wait(10))
            elif 'independent_8723' in json.dumps(messages):
                ready.set()
            return complete(profile, messages, options, *args, **kwargs)

        with patch.object(self.app.models, 'complete', block):
            try:
                self.api(f'/{crew}/messages', dict(request_id='a',content='walk',recipient_ids=['director','writer']))
                self.assertTrue(entered.wait(4))
                if direct:
                    self.app.runs.submit_chat(dict(conversation_id=cid,request_id='b',message='independent_8723'))
                else:
                    self.api(f'/{crew}/messages', dict(request_id='b',content='independent_8723',recipient_ids=['writer']))
                self.assertTrue(ready.wait(3))
            finally:
                release.set()
            self.fixture.wait_for_reply(self, crew, 'B dependent')
            self.assertEqual([mid for mid,_ in self.requests].count('writer'), 2)

    def test_ordinary_parallel_reads(self):
        self.exercise('ordinary', None, True, None)

    def test_resume_group(self):
        self.exercise('menu','direct',False,'pause',resume=True)

    def test_resume_direct(self):
        self.exercise('direct','menu',False,'pause',resume=True)

    def exercise(self, origin, route, together, decision, resume=False, check_usage=False):
        crew = self.create_team()
        cid = self.bind(crew)
        if origin == 'ordinary':
            cid = self.app.storage.create_conversation(provider_id='director',agent_id='director',
                model_key='online:director',model_name='story-model')['id']
        workspace = self.app.config.resolve_workspace_dir()
        workspace.mkdir(parents=True, exist_ok=True)
        batch = []
        for number in ('1', '2'):
            path = workspace / (number + '.txt')
            path.write_text('MARKER_' + number, encoding='utf8')
            batch.append(dict(type='tool', tool='read_file', arguments={'path': str(path)}))
        replies = [json.dumps(dict(type='tools', calls=batch))] if together else list(map(json.dumps, batch))
        self.script['director'] = replies + ['finished', 'new reply']
        entered, release, deciding, decide, second = (threading.Event() for _ in range(5))
        spec = self.app.tool_registry.get('read_file')
        execute = spec.execute
        complete = self.app.models.complete
        calls = []
        summaries = []
        summarized = threading.Event()

        def blocked(args, active, context):
            number = Path(args['path']).stem
            calls.append(number)
            if number == '1':
                entered.set()
                self.assertTrue(release.wait(10))
            else:
                second.set()
            return execute(args, active, context)

        def model(profile, messages, options, *args, **kwargs):
            if options.get('crew_summary'):
                if check_usage:
                    self.app.models.last_usage = {'input_tokens': 17, 'output_tokens': 5}
                summaries.append(json.dumps(messages, ensure_ascii=False))
                summarized.set()
                return '已总结第一份'
            if options.get('crew_decision'):
                self.assertEqual(options['tools'], [])
                if check_usage:
                    self.app.models.last_usage = {'input_tokens': 11, 'output_tokens': 3}
                deciding.set()
                self.assertTrue(decide.wait(10))
                return json.dumps({'action': 'resume' if '继续第二份' in messages[-1]['content'] else decision, 'reply': 'decision reply'})
            return complete(profile, messages, options, *args, **kwargs)

        def send(entry, text, key):
            if entry in ('direct','ordinary'):
                payload = dict(conversation_id=cid, message=text, request_id=key, member_receipt_only=True)
                request = urllib.request.Request(self.base.removesuffix('/crews') + '/chat',
                    data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json'})
                with urllib.request.urlopen(request, timeout=5) as response:
                    return json.load(response)
            return self.api(f'/{crew}/messages', dict(content=('@导演 ' if entry == 'typed' else '') + text,
                recipient_ids=['director'], attachments=[], request_id=key))

        with patch.object(spec, 'execute', blocked), patch.object(self.app.models, 'complete', model):
            try:
                send(origin, '依次读取两份文件', 'start')
                self.assertTrue(entered.wait(5))
                if origin == 'ordinary':
                    self.assertTrue(second.wait(4))
                    return
                send(route, {'pause':'先停一下','progress':'现在做到哪了？','summary':'第二份先别读，先总结第一份。'}[decision], 'next')
                release.set()
                deadline = time.monotonic() + 5
                while not deciding.is_set() and not second.is_set() and time.monotonic() < deadline:
                    deciding.wait(.01)
                self.assertEqual(calls, ['1'])
                self.assertTrue(deciding.is_set())
                self.assertEqual(len(self.requests), 1)
            finally:
                release.set()
                decide.set()
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                rows = self.app.storage.get_conversation(cid)['messages']
                if any(m['role'] == 'assistant' and (m['metadata'].get('member_input_yielded')
                        if decision != 'progress' else m['content'] == 'finished') for m in rows):
                    break
                second.wait(.01) if not second.is_set() else time.sleep(.01)
            else:
                self.fail('original Run did not reach the expected boundary')
            if decision == 'summary':
                self.assertTrue(summarized.wait(3))
                self.assertIn('MARKER_1', summaries[0])
                self.assertNotIn('MARKER_2', summaries[0])
            self.assertEqual(calls, ['1'] if decision != 'progress' else ['1', '2'])

            if resume:
                send(route,'继续第二份','resume')
                self.assertTrue(second.wait(4))
                self.assertEqual(calls,['1','2'])
                self.assertIn('MARKER_1',json.dumps(self.requests[1][1]['messages']))

        if check_usage:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                usage = self.app.crews.runtime.ledger.summary(crew)['usage']
                if usage['calls'] >= 3 and usage['input_tokens'] is not None:
                    break
                time.sleep(.02)
            self.assertEqual(usage['calls'], 3)
            self.assertEqual(usage['judge_calls'], 1)
            self.assertEqual(usage['summary_calls'], 1)
            self.assertEqual(usage['input_tokens'], 31 + 11 + 17)
            self.assertEqual(usage['output_tokens'], 9 + 3 + 5)


for case in product(('menu', 'direct'), ('typed', 'menu', 'direct'), (True, False), ('pause', 'progress', 'summary')):
    setattr(BoundaryTests, 'test_' + '_'.join(map(str, case)), lambda self, case=case: self.exercise(*case))
