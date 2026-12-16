"""Isolated Dashboard API checks; run with the Dashboard Python, without LangGraph."""
import asyncio
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from core.v4.run_control import RunJournal
from core.v4.task_store import TaskStore
from dashboard.backend import settings
from dashboard.backend.services.job_store import JobStore


class DashboardControls(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(settings, 'DASHBOARD_ROOT', self.base))
        self.enterContext(patch.object(settings, 'WORKSPACE_DIR', self.base))
        # The API normally creates the key and store at import. Use a disposable test process.
        self.store = JobStore(self.base / 'jobs.db')
        with patch('dashboard.backend.services.job_store.JobStore', return_value=self.store):
            from dashboard.backend.api import jobs
            from dashboard.backend import security
        self.enterContext(patch.object(jobs, 'WORKSPACE_DIR', self.base))
        self.enterContext(patch.object(jobs, 'store', self.store))
        self.enterContext(patch.object(security, 'CONTROL_KEY', 'temporary-test-key'))
        self.headers = {'X-AI-Studio-Key': security.CONTROL_KEY}
        app = FastAPI()
        app.include_router(jobs.router)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                                   base_url='http://127.0.0.1:7979'))
        self.ident = self.store.submit('test', 'private requirement')['id']
        self.route = '/api/jobs/' + self.ident
        self.store.claim_next()
        self.store.save_plan(self.ident, {'tasks': []})

    async def test_auth_and_state_transitions(self):
        for action in ('pause', 'resume', 'cancel', 'approve', 'retry'):
            self.assertEqual((await self.client.post(self.route + '/' + action,
                             headers={'Origin':'https://outside.invalid'})).status_code, 403)
        async def post(action):
            return await self.client.post(self.route + '/' + action)
        async def start():
            stamp = self.store.get(self.ident)['updated_at']
            self.assertIsNone(self.store.claim_next())
            for headers in ({}, {'X-AI-Studio-Key': 'wrong'}):
                response = await self.client.post(self.route + '/start', headers=headers, json={'updated_at': stamp})
                self.assertEqual(response.status_code, 401)
            result = await self.client.post(self.route + '/start', headers=self.headers, json={'updated_at': stamp})
            self.assertEqual(result.json()['status'], 'approved')
        self.assertEqual((await post('pause')).status_code, 409)
        self.assertEqual((await post('resume')).status_code, 409)
        self.assertEqual((await post('approve')).json()['status'], 'awaiting_start')
        await start()
        self.assertEqual((await post('pause')).json()['status'], 'paused')
        self.assertEqual((await post('resume')).json()['status'], 'awaiting_start')
        await start()
        self.store.claim_next()
        self.store.set_stage(self.ident, 'building')
        self.assertEqual((await post('pause')).json()['status'], 'pause_requested')
        self.assertEqual((await post('resume')).status_code, 409)
        self.assertEqual((await post('cancel')).json()['status'], 'cancel_requested')
        self.store.finish(self.ident, True)
        self.assertEqual(self.store.get(self.ident)['status'], 'cancelled')

    async def test_read_only_sse_lifecycle_and_redaction(self):
        from dashboard.backend.api.jobs import workflow_events
        self.assertIsNone((await self.client.get(self.route + '/workflow')).json()['workflow'])
        self.store.approve(self.ident)
        self.assertTrue(self.store.start(self.ident, self.store.get(self.ident)['updated_at']))
        self.store.claim_next()
        self.store.attach_project(self.ident, self.ident)
        store = TaskStore(self.base / self.ident)
        store.add_task({'id': 'api', 'role': 'backend', 'title': 'private title', 'description': 'private content',
                        'deliverables': ['backend/api.py'], 'dependencies': []})
        with store.session() as db:
            db.execute('CREATE TABLE lg_checkpoints(thread,ns,cid,step,at_ms,data)')
        journal = RunJournal(store, {}, 'private requirement', lambda s: None, reviewed={}, new_release=False)
        with store.session() as db:
            db.execute('INSERT INTO lg_checkpoints VALUES (?, ?, ?, ?, ?, ?)',
                       (journal.thread, '', '123', 1, 1000, 'private checkpoint'))
        resp = await workflow_events(self.ident)
        self.assertEqual(resp.media_type, 'text/event-stream')
        first = await anext(resp.body_iterator)
        self.assertNotIn('private', first)
        self.assertIn('developing', first)
        self.store.pause(self.ident)
        journal.finish('paused')
        self.store.finish(self.ident, False)
        second = await asyncio.wait_for(anext(resp.body_iterator), timeout=4)
        self.assertEqual(json.loads(second.removeprefix('data: '))['status'], 'paused')
        response = await self.client.get(self.route + '/events')
        self.assertIn('text/event-stream', response.headers['content-type'])
        self.assertNotIn('private', response.text)
        record = json.loads(response.text.removeprefix('data: '))['workflow']
        self.assertEqual(record['thread'], journal.thread)
        self.assertEqual(record['checkpoints'][0]['cid'], '123')
        self.assertEqual(record['nodes'][0]['id'], 'api')
        from dashboard.backend.services import lifecycle
        with patch.object(lifecycle, 'DB_PATH', self.store.db_path):
            self.assertEqual(lifecycle.live_workflow(store.root)['job_status'], 'paused')
            self.assertTrue(self.store.cancel(self.ident))
            self.assertEqual(lifecycle.live_workflow(store.root)['job_status'], 'cancelled')
        self.assertEqual((await self.client.get('/api/jobs/invalid/workflow')).status_code, 404)


    async def test_legacy_generation_errors_are_safe_in_snapshot_and_sse(self):
        self.store.approve(self.ident)
        self.assertTrue(self.store.start(self.ident, self.store.get(self.ident)['updated_at']))
        self.store.claim_next()
        self.store.attach_project(self.ident, self.ident)
        store = TaskStore(self.base / self.ident)
        for tid, error in [('T7', "Expecting ':' delimiter: line 7 column 16 (char 6392)"),
                           ('T8', 'unexpected character after line continuation character (private.py, line 1)'),
                           ('T9', 'provider returned private credentials /home/private/sample'),
                           ('T10', 'gen:provider_rate:0:0:openrouter:429'),
                           ('T11', 'gen:provider:0:0'), ('T12', 'gen:provider_auth:0:0:codex:401')]:
            store.add_task({'id': tid, 'role': 'tester', 'title': 'private', 'description': 'private',
                            'deliverables': ['tests/' + tid + '.py'], 'dependencies': []})
            store.set_status(tid, 'failed', error=error)
        with store.session() as db:
            db.execute('CREATE TABLE lg_checkpoints(thread,ns,cid,step,at_ms,data)')
        journal = RunJournal(store, {}, 'private', lambda s: None, reviewed={}, new_release=False)
        journal.finish('generation_failed')
        self.store.finish(self.ident, False)
        for suffix in ('/workflow', '/events'):
            response = await self.client.get(self.route + suffix)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn('private', response.text)
            data = json.loads(response.text.removeprefix('data: '))['workflow']
            self.assertEqual([n['issue']['code'] for n in data['nodes']], [
                'json', 'escapes', 'unknown', 'provider_rate', 'provider', 'provider_auth'])
            self.assertEqual(data['nodes'][3]['issue']['http_status'], 429)
            self.assertEqual(data['nodes'][3]['issue']['provider'], 'openrouter')
            self.assertIn('限流', data['nodes'][3]['issue']['message'])
            self.assertNotIn('http_status', data['nodes'][4]['issue'])
            self.assertIn('认证失败', data['nodes'][5]['issue']['message'])
            self.assertEqual(data['nodes'][0]['issue']['line'], 7)
            self.assertEqual(data['nodes'][0]['issue']['column'], 16)
            self.assertNotIn('raw_error', response.text)


    async def test_model_picker_auth_busy_queue_backup_and_restore(self):
        from dashboard.backend.api import models
        from dashboard.backend.services import model_manager as mm
        config, backups = self.base/'models.json', self.base/'backups'
        previous = {role: {'provider': 'codex', 'model': None} for role in mm.ROLES}
        previous['tester'] = {'provider': 'openrouter', 'model': 'openrouter/free'}
        config.write_text(json.dumps(previous))
        for name, value in [('BUSINESS_HOME', self.base), ('MODEL_CONFIG', config), ('BACKUP_DIR', backups),
                            ('GLOBAL_LOCK', self.base/'lock')]:
            self.enterContext(patch.object(mm, name, value))
        self.enterContext(patch.object(mm, 'JobStore', return_value=self.store))
        self.enterContext(patch.object(models, 'provider_status', return_value=[]))
        (self.base/'models_cache.json').write_text(json.dumps({'models': [
            {'slug': 'gpt-6.3-astra', 'visibility': 'list', 'supported_in_api': True},
            {'slug': 'gpt-6.3-hidden', 'visibility': 'hide'}]}))
        app = FastAPI()
        app.include_router(models.router)
        client = await self.enterAsyncContext(httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                                 base_url='http://127.0.0.1:7979'))
        self.assertEqual((await client.get('/api/models')).json()['codex_models'], ['gpt-6.3-astra'])
        payload = {'agents': [{'role': r, 'provider': 'codex', 'model': 'gpt-6.3-astra'} for r in mm.ROLES]}
        route = '/api/models/update'
        self.assertEqual((await client.post(route, json=payload)).status_code, 401)
        self.assertEqual((await client.post(route, headers=self.headers, json=payload)).status_code, 409)
        self.assertEqual(json.loads(config.read_text()), previous)
        self.assertFalse(backups.exists())
        self.assertTrue(self.store.cancel(self.ident))
        response = await client.post(route, headers=self.headers, json=payload)
        self.assertEqual(response.status_code, 200)
        current = json.loads(config.read_text())
        self.assertEqual(len(current), 8)
        self.assertTrue(all(a == {'provider': 'codex', 'model': 'gpt-6.3-astra'} for a in current.values()))
        backup_id = response.json()['backup_id']
        self.assertEqual(json.loads((backups/(backup_id+'.json')).read_text()), previous)
        payload['agents'][0]['model'] = 'gpt-6.3-hidden'
        self.assertEqual((await client.post(route, headers=self.headers, json=payload)).status_code, 400)
        self.assertEqual(json.loads(config.read_text()), current)
        restored = await client.post('/api/models/restore/'+backup_id, headers=self.headers)
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(json.loads(config.read_text()), previous)


class CodexCatalogTests(unittest.TestCase):
    def setUp(self):
        from dashboard.backend.services import model_manager
        self.manager = model_manager
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(model_manager, 'BUSINESS_HOME', self.root))
        self.cache = self.root / 'models_cache.json'

    def test_unlisted_63_never_writes_or_switches_provider(self):
        with patch.object(self.manager, 'write_config') as save:
            with self.assertRaises(ValueError):
                self.manager.update_models([{'role': 'backend', 'provider': 'codex', 'model': 'gpt-6.3-astra'}])
            save.assert_not_called()
        self.assertEqual(self.manager.validate_model('codex', 'default'), 'default')
        self.assertEqual(self.manager.validate_model('openrouter', 'openrouter/free'), 'openrouter/free')
        self.cache.write_text('{not json')
        self.assertEqual(self.manager.business_catalog(), [])

    def test_business_catalog_filters_hidden_and_never_exports_metadata(self):
        self.cache.write_text(json.dumps({'private': 'private', 'models': [
            {'slug': 'gpt-6.2-sol', 'priority': 8, 'visibility': 'list'},
            {'slug': 'gpt-6.3-astra', 'priority': 1, 'visibility': 'list', 'instructions': 'private'},
            {'slug': 'gpt-6.3-hidden', 'priority': 0, 'visibility': 'hide'},
            {'slug': 'gpt-6.3-disabled', 'visibility': 'list', 'supported_in_api': False}]}))
        self.assertEqual(self.manager.business_catalog(), ['gpt-6.3-astra', 'gpt-6.2-sol'])
        self.assertEqual(self.manager.validate_model('codex', 'gpt-6.3-astra'), 'gpt-6.3-astra')
        with self.assertRaises(ValueError):
            self.manager.validate_model('codex', 'gpt-6.3-hidden')
        with self.assertRaises(ValueError):
            self.manager.validate_model('codex', 'openai/gpt-6.3-astra')


if __name__ == '__main__':
    unittest.main()
