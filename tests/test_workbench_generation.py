"""Task-local reasoning and one-shot image reverse. No real provider credentials or requests."""
import copy
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from naiba.labeler.gate import validate_concurrency_config
from naiba.labeler.jobs import normalize_config
from naiba.labeler.reverse import export_drafts, reverse_image
from naiba.labeler.store import LabelerStore
from naiba.llm.runtime import ModelRuntime
from naiba.llm.work_effort import capture_efforts, freeze_effort, record_request_effort
from naiba.novel.service import NovelService
from naiba.studio.jobs import StudioJobManager
from naiba.studio.runner import StudioRunner
from naiba.studio.service import StudioService
from naiba.studio.store import StudioStore
from naiba.writer.service import WriterService
from naiba.writing.service import WritingService


class WorkbenchGenerationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.file = self.folder / 'uploads' / 'input.png'
        self.file.parent.mkdir()
        Image.new('RGB', (17, 13), '#aaced4').save(self.file)
        self.base = {'id': 'p', 'kind': 'online', 'name': '本机替身', 'model': 'vision',
                     'request_format': 'codex_responses', 'base_url': 'http://127.0.0.1:1/v1',
                     'context_window': 64000, 'reasoning_effort': 'medium',
                     'model_overrides': {'vision': {'reasoning_efforts': ['xhigh', 'max'],
                                                   'reasoning_effort': 'max', 'supports_images': True},
                                         'text': {'supports_images': False}}}
        self.ref = {'model_key': 'online:p', 'model_name': 'vision'}
        self.body = {**self.ref, 'image_ref': {'path': str(self.file)}, 'system_prompt': '系统规则', 'user_request': '只说构图'}
        config = SimpleNamespace(data={}, profile=lambda key: copy.deepcopy(self.base), runtime_guard_options=lambda: {},
                                 model_profiles=lambda: [{**self.base, **self.ref}])
        self.app = SimpleNamespace(config=config, paths=SimpleNamespace(data_dir=self.folder), models=ModelRuntime())
        self.runner = StudioRunner(self.app, StudioStore(self.folder))
        self.addCleanup(self.runner.shutdown)
        self.runner.submit = Mock()
        self.app.studio = StudioService.__new__(StudioService)
        self.app.studio.app = self.app
        self.app.studio.jobs = StudioJobManager(self.app, self.runner.store, self.runner)

    def test_model_default_frozen_explicit_and_legacy(self):
        ref = {**self.ref, 'reasoning_effort': 'auto'}
        self.assertEqual(freeze_effort(self.app.config, self.ref), {})
        snap = {**ref, **freeze_effort(self.app.config, ref)}
        self.assertEqual(snap['reasoning_effort'], 'max')
        self.base['model_overrides']['vision']['reasoning_effort'] = 'high'
        self.assertEqual(self.runner._resolve_profile(snap)['reasoning_effort'], 'max')
        self.assertEqual(self.runner._resolve_profile(self.ref)['reasoning_effort'], 'high')
        self.assertEqual(self.runner._resolve_profile({**snap, 'reasoning_effort': 'auto'})['reasoning_effort'], 'auto')
        self.assertEqual(self.runner._resolve_profile({**snap, 'reasoning_effort': 'off'})['reasoning_effort'], 'off')
        self.base['model_overrides']['vision']['reasoning_efforts'] = []
        with self.assertRaises(ValueError):
            self.runner._resolve_profile(snap)
        for level in ('xhigh', 'max', 'other', [], 2, ''):
            with self.assertRaises(ValueError):
                freeze_effort(self.app.config, {**ref, 'reasoning_effort': level})

    def test_studio_followup_and_retry(self):
        studio = self.app.studio
        row, code = studio.api_generate({**self.ref, 'user_request': '创作', 'reasoning_effort': 'low'})
        self.assertEqual(code, 201, row)
        task = row['task']
        self.assertEqual(task['input']['reasoning_effort'], 'low')
        self.runner.store.update_task(task['id'], status='failed')
        child = studio.jobs.retry(task['id'])
        self.assertEqual(child['input']['reasoning_effort'], 'low')
        self.runner.store.update_task(child['id'], status='done', result='第一段')
        next_row, code = studio.api_task_followup(child['id'], {'user_request': '接着写', 'request_key': 'follow', 'reasoning_effort': 'xhigh'})
        self.assertEqual(code, 201, next_row)
        self.assertEqual(next_row['task']['input']['reasoning_effort'], 'xhigh')
        self.assertEqual(studio.jobs.task(child['id'])['input']['reasoning_effort'], 'low')
        self.assertEqual(self.base['model_overrides']['vision']['reasoning_effort'], 'max')

    def test_writer_pipeline_novel_and_new_candidate(self):
        writer, novel = WriterService(self.app), NovelService(self.app)
        book = writer.store.create_book(title='雨', setup={'idea': '门票'})
        record = writer.pipeline.start_pipeline(book['id'], kind='setup_all', **self.ref, reasoning_effort='low')
        self.assertEqual(record['request_snapshot']['reasoning_effort'], 'low')
        writer.pipeline.tick()
        task = writer.store.get_active_pipeline(book['id'])
        self.assertEqual(self.app.studio.jobs.task(task['current_task_id'])['input']['reasoning_effort'], 'low')
        staged = novel.store.stage_import(filename='test.txt', data='第1章 海风\n海风吹过村子。'.encode(), max_len=6000)
        book = novel.store.create_book(import_id=staged['import_id'], picked=[1])
        result, code = novel.api_stage(dict(self.ref, book_id=book['id'], chapter_ids=[1], stage='elements', reasoning_effort='xhigh'))
        self.assertEqual(code, 201, result)
        self.assertEqual(result['task']['input']['reasoning_effort'], 'xhigh')
        service = WritingService(writer, novel, self.app.studio.jobs)
        for module, kind, action in [('writer', 'prose', 'trial'), ('novel', 'original', 'episodes')]:
            created = service.request(dict(module=module, op='create', kind=kind, idea='灯', request_key='create-'+module))
            view = service.request(dict(module=module, op='get', **created))
            service.request(dict(module=module, op='generate', revision=view['revision'], action=action,
                                 **created, **self.ref, reasoning_effort='off', request_key='run-'+module))
            current = service.request(dict(module=module, op='get', **created))
            self.assertEqual(self.app.studio.jobs.task(current['job']['task_id'])['input']['reasoning_effort'], 'off')

    def test_labeler_roles_legacy_identity_and_settings(self):
        base = dict(self.ref, language='en', output_mode='keywords', preset='general')
        plain = normalize_config(self.app, base)
        a = normalize_config(self.app, dict(base, reasoning_effort='low'))
        self.assertNotEqual(plain['config_fingerprint'], a['config_fingerprint'])
        workers = [dict(self.ref, reasoning_effort='low'), dict(self.ref, reasoning_effort='xhigh')]
        config = dict(base, system_prompt='自定义', concurrency_enabled=True, workers=workers,
                      supervisor=dict(self.ref, reasoning_effort='auto'))
        frozen = normalize_config(self.app, config)
        self.assertEqual(frozen['workers'], workers)
        self.assertEqual(frozen['supervisor']['reasoning_effort'], 'max')
        self.assertNotIn('reasoning_effort', frozen)
        self.assertEqual(self.runner._resolve_profile(workers[1])['reasoning_effort'], 'xhigh')
        settings = validate_concurrency_config(dict(enabled=True, workers=workers, supervisor=config['supervisor']))
        store = LabelerStore(self.folder)
        store.patch_concurrency(settings)
        self.assertEqual(store.read_settings()['concurrency'], settings)
        self.assertNotIn('reasoning_effort', plain)

    def test_actual_wire_settings_capture_is_scoped(self):
        with capture_efforts() as first:
            record_request_effort({'reasoning': {'effort': 'max'}}, 'max')
            with capture_efforts() as worker:
                record_request_effort({'thinking': {'type': 'enabled'}, 'reasoning_effort': 'high'}, 'medium')
            record_request_effort({'reasoning': {'effort': 'xhigh'}}, 'xhigh')
            record_request_effort({}, 'max')
        self.assertEqual(first, ['max', 'xhigh', 'auto'])
        self.assertEqual(worker, ['high'])

    def test_reverse_exactly_one_image_free_text_and_rules(self):
        complete = Mock(return_value='第一段\n\n第二段\n')
        self.app.models.complete = complete
        result, status = reverse_image(self.app, dict(self.body, reasoning_effort='low'))
        self.assertEqual(status, 200, result)
        self.assertEqual(result['text'], '第一段\n\n第二段\n')
        complete.assert_called_once()
        profile, messages, options, _ = complete.call_args.args
        self.assertEqual(profile['reasoning_effort'], 'low')
        self.assertEqual(messages[0], {'role': 'system', 'content': '系统规则'})
        self.assertEqual([x['type'] for x in messages[1]['content']], ['image', 'text'])
        self.assertTrue(messages[1]['content'][1]['text'].endswith('只说构图'))
        self.assertNotIn('tools', options)
        self.assertEqual(options['request_attempts'], 1)
        self.assertFalse((self.folder / 'labeler').exists())

    def test_reverse_refuses_foreign_images_and_invalid_targets(self):
        self.app.models.complete = Mock()
        outside = self.folder / 'outside.png'
        outside.write_bytes(self.file.read_bytes())
        for updates in ({'image_ref': {'path': str(outside)}}, {'image_ref': [self.body['image_ref']]},
                        {'model_name': 'text'}, {'model_name': 'other', 'reasoning_effort': 'max'},
                        {'images': []}, {'model_key': ''}, {'api_key': 'not-accepted'}):
            self.assertEqual(reverse_image(self.app, {**self.body, **updates})[1], 400, updates)
        self.app.models.complete.assert_not_called()

    def test_uncertain_delivery_never_auto_replays(self):
        self.base['request_format'] = 'openai_chat'
        with patch('naiba.net.open', side_effect=TimeoutError('offline')) as send:
            data, status = reverse_image(self.app, dict(self.body, reasoning_effort='high'))
        self.assertEqual(status, 502)
        self.assertTrue(data['uncertain'])
        self.assertEqual(send.call_count, 1)

    def test_verbatim_txt_and_collision_safe_zip(self):
        row = {'name': '室内/1.txt', 'text': ' 留白\r\n第二行\n\n'}
        folder = self.folder / 'exports'
        txt = export_drafts(folder, {'format': 'txt', 'items': [row]})
        self.assertEqual(Path(txt['path']).read_bytes(), row['text'].encode())
        data = export_drafts(folder, {'format': 'zip', 'items': [row, dict(row, text='另一份'), dict(row, name='室外/1.txt')]})
        with zipfile.ZipFile(data['path']) as z:
            self.assertEqual(z.namelist(), ['室内/1.txt', '室内/1-2.txt', '室外/1.txt'])
            self.assertEqual(z.read('室内/1.txt'), row['text'].encode())
            self.assertEqual(z.read('室内/1-2.txt').decode(), '另一份')
        for name in ('../1.txt', 'sub/../1.txt', '/1.txt', 'sub\\1.txt', 'abc:stream.txt', '1.png', 'AUX.txt', 'a//1.txt'):
            with self.assertRaises(ValueError):
                export_drafts(folder, {'format': 'zip', 'items': [dict(row, name=name)]})
