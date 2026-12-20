"""Offline stage boundaries: actual SQLite and ASGI, no graph, project or provider."""
import asyncio
import json
import runpy
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from fastapi import FastAPI

from dashboard.backend import settings
from dashboard.backend.services import designs, job_store, model_manager


PLAN = dict(tasks=[dict(id='T1', role='backend', title='API', description='private detail',
                        dependencies=[], deliverables=['backend/api.py'])])
PREVIEW = dict(groups=[dict(id='base', tasks=['T1'], done=[], waiting=['T1'])], blockers=[])
PROGRESS = dict(groups=[dict(id='base', tasks=['T1'], done=['T1'], waiting=[])],
                blockers=['mini_program'], check=dict(status='passed', builds=1, tests=2))
WAIT = dict(status='stage_waiting', success=False, thread_id='thread-1', stages=PROGRESS)
BACKEND = Path(__file__).resolve().parents[1]


def isolated_worker(store, adapter):
    # Exercise process_job without importing LangGraph/model SDKs or installing signals.
    deps = {'dashboard.backend.worker.development': SimpleNamespace(DevelopmentAdapter=None),
            'providers.model_router': SimpleNamespace(manager_planning=None),
            'core.v4.model_limiter': SimpleNamespace(POOL=None, LimitedModelRouter=None)}
    with patch.dict(sys.modules, deps), patch('signal.signal'):
        cls = runpy.run_path(str(BACKEND / 'worker/main.py'))['Worker']
    worker = cls.__new__(cls)
    worker.store, worker.adapter = store, adapter
    return worker


class StageWaiting(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = job_store.JobStore(self.root / 'jobs.db')
        with patch.object(settings, 'DASHBOARD_ROOT', self.root), \
                patch.object(settings, 'WORKSPACE_DIR', self.root), \
                patch.object(job_store, 'JobStore', return_value=self.store):
            from dashboard.backend import security
            router = runpy.run_path(str(BACKEND / 'api/jobs.py'))['router']
        self.enterContext(patch.object(security, 'CONTROL_KEY', 'test-only'))
        self.headers = {'X-AI-Studio-Key': security.CONTROL_KEY}
        app = FastAPI()
        app.include_router(router)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:7979'))
        self.id = self.store.submit('fixture', 'private input')['id']
        self.url = '/api/jobs/' + self.id
        self.store.claim_next()

    def job(self):
        return self.store.get(self.id)

    def claim(self, visual=False):
        self.store.save_plan(self.id, dict(PLAN, targets=['app']) if visual else PLAN)
        self.assertTrue(self.store.approve(self.id))
        if visual:
            request = designs.generation_input(self.store, self.store.claim_next())
            designs.publish(self.store, self.id, request, dict(summary='design', css='', screens=[
                dict(id='home', title='Home', html='<p>private prototype</p>')]))
            sha = designs.preview(self.store, self.id, 1)['sha256']
            designs.decide(self.store, self.id, 1, sha)
        self.start_stamp = self.job()['updated_at']
        self.assertTrue(self.store.start(self.id, self.start_stamp))
        return self.store.claim_next()

    def execute(self, result=WAIT, *, control_action=None, visual=False):
        job = self.claim(visual)
        adapter = Mock()
        adapter.initialize_project.return_value = self.root / self.id

        def execute(job, root, control):
            control('testing')
            if control_action:
                control_action()
            return dict(result, project_id=root.name)

        adapter.execute.side_effect = execute
        isolated_worker(self.store, adapter).process_job(job)
        adapter.execute.assert_called_once()
        return self.job()

    async def test_worker_waits_without_failing_claiming_or_recovering(self):
        job = self.execute()
        self.assertEqual((job['status'], job['error']), ('stage_waiting', None))
        self.assertEqual(job['result'], dict(WAIT, project_id=self.id))
        self.assertIn('stage_waiting', model_manager.ACTIVE_STATES)
        reopened = job_store.JobStore(self.store.db_path)
        self.assertEqual(reopened.recover_interrupted(), 0)
        self.assertIsNone(reopened.claim_next())
        self.assertEqual(reopened.get(self.id), job)
        for action in ('approve', 'pause', 'retry'):
            self.assertEqual((await self.client.post(self.url + '/' + action)).status_code, 409)
        with self.assertRaises(RuntimeError):
            self.store.set_stage(self.id, 'developing')
        other = reopened.submit('second', 'input')
        self.assertEqual(reopened.claim_next()['id'], other['id'])

    async def test_resume_requires_fresh_authorization_and_capacity(self):
        job = self.execute()
        async def start(stamp, headers):
            return await self.client.post(self.url + '/start', headers=headers, json={'updated_at': stamp})

        self.assertEqual((await start(job['updated_at'], self.headers)).status_code, 409)
        with patch.object(job_store, 'MAX_QUEUED_JOBS', 1):
            other = self.store.submit('second', 'input')
            self.assertEqual((await self.client.post(self.url + '/resume')).status_code, 409)
            self.assertTrue(self.store.cancel(other['id']))
            responses = await asyncio.gather(*(self.client.post(self.url + '/resume') for _ in range(3)))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 409, 409])
        new = self.job()
        self.assertEqual((new['status'], new['result'], new['error']), ('awaiting_start', None, None))
        self.assertEqual(new['plan'], PLAN)
        self.assertEqual((await start(self.start_stamp, self.headers)).status_code, 409)
        self.assertEqual((await start(new['updated_at'], {})).status_code, 401)
        self.assertIsNone(self.store.claim_next())
        self.assertEqual((await start(new['updated_at'], self.headers)).json()['status'], 'approved')
        self.assertEqual(self.store.claim_next()['project_id'], self.id)

    async def test_visual_review_survives_wait_but_tamper_blocks_restart(self):
        self.execute(visual=True)
        summary = (await self.client.get(self.url + '/plan-summary')).json()
        self.assertEqual((summary['status'], summary['design_stage']), ('stage_waiting', 'completed'))
        self.assertNotIn('private', json.dumps(summary))
        self.assertTrue(self.store.resume(self.id))
        with self.store.connect() as conn:
            conn.execute('UPDATE design_versions SET previewed_at=NULL')
        self.assertIsNone(self.store.start(self.id, self.job()['updated_at']))
        self.assertIsNone(self.store.claim_next())

    async def test_changed_input_blocks_resume_and_direct_cancel_closes_wait(self):
        self.execute()
        with self.store.connect() as conn:
            conn.execute("UPDATE jobs SET requirement='different'")
        self.assertFalse(self.store.resume(self.id))
        closed = (await self.client.post(self.url + '/cancel')).json()
        self.assertEqual((closed['status'], closed['result'], closed['error']), ('cancelled', None, None))
        self.assertFalse(self.store.resume(self.id))
        self.assertIsNone(self.store.claim_next())

    async def test_pause_wins_before_worker_finalizes(self):
        job = self.execute(control_action=lambda: self.store.pause(self.id))
        self.assertEqual((job['status'], job['result'], job['error']), ('paused', None, None))

    async def test_cancel_wins_over_pause_and_wait(self):
        def stop():
            self.assertTrue(self.store.pause(self.id))
            self.assertTrue(self.store.cancel(self.id))
        job = self.execute(control_action=stop)
        self.assertEqual((job['status'], job['result'], job['error']), ('cancelled', None, None))

    async def test_wait_is_not_a_running_stage_or_an_approval_shortcut(self):
        with self.assertRaises(RuntimeError):
            self.store.finish(self.id, False, WAIT)
        self.assertEqual(self.job()['status'], 'planning')
        self.claim()
        with self.assertRaises(ValueError):
            self.store.set_stage(self.id, 'stage_waiting')
        with self.assertRaises(ValueError):
            self.store.finish(self.id, True, WAIT)
        self.store.set_stage(self.id, 'delivering')
        with self.assertRaises(RuntimeError):
            self.store.finish(self.id, False, WAIT)
        self.assertEqual(self.job()['status'], 'delivering')
        self.assertFalse(self.store.resume(self.id))

    async def test_ordinary_failure_keeps_progress_and_retry(self):
        failed = dict(PROGRESS, check=dict(status='failed', builds=1, tests=0))
        job = self.execute(dict(WAIT, status='quality_failed', stages=failed))
        self.assertEqual(job['status'], 'failed')
        self.assertTrue(job['error'])
        self.assertEqual(job['result']['stages'], failed)
        self.assertFalse(self.store.resume(self.id))
        self.assertTrue(self.store.retry(self.id))
        self.assertEqual(self.job()['status'], 'awaiting_start')

    async def test_events_end_and_monitor_stays_compact(self):
        self.execute()
        events = await asyncio.wait_for(self.client.get(self.url + '/events'), timeout=3)
        self.assertEqual(json.loads(events.text.removeprefix('data: ')),
                         {'status': 'stage_waiting', 'workflow': None})
        monitor, = (await self.client.get('/api/jobs?monitor=true')).json()['jobs']
        self.assertEqual((monitor['status'], monitor['failure_kind']), ('stage_waiting', None))
        self.assertTrue(monitor['has_plan'])
        self.assertFalse({'plan', 'result', 'stage_preview', 'stages', 'error'} & monitor.keys())
        summary = (await self.client.get(self.url + '/plan-summary')).json()
        self.assertIsNone(summary['design_stage'])
        self.assertEqual(summary['status'], 'stage_waiting')

    async def test_detail_preview_separate_read_only_and_allowlisted(self):
        hidden = 'secret diagnostic'
        progress = dict(PROGRESS, check=dict(PROGRESS['check'], logs=hidden))
        self.execute(dict(WAIT, stages=progress))
        preview = Mock(return_value=dict(PREVIEW, debug=hidden, groups=[dict(PREVIEW['groups'][0], raw=hidden)]))
        with self.store.connect() as db, patch.dict(sys.modules, {'core.v4.stages': SimpleNamespace(preview=preview)}):
            before = db.execute('PRAGMA data_version').fetchone()[0]
            response = await self.client.get(self.url)
            self.assertEqual(db.execute('PRAGMA data_version').fetchone()[0], before)
            self.assertNotIn('stage_preview', db.execute('SELECT plan FROM jobs').fetchone()[0])
        preview.assert_called_once_with(PLAN)
        self.assertNotIn(designs.SOURCE_KEY, response.text)
        self.assertNotIn(hidden, response.text)
        self.assertEqual(response.json()['stage_preview'], PREVIEW)
        self.assertEqual(response.json()['result']['stages'], PROGRESS)
        self.assertEqual(response.json()['plan'], PLAN)

    async def test_absent_disabled_and_legacy_plans(self):
        preview = Mock(side_effect=[None, ValueError('secret'), {'groups': [{}], 'blockers': []}])
        with patch.dict(sys.modules, {'core.v4.stages': SimpleNamespace(preview=preview)}):
            self.assertNotIn('stage_preview', (await self.client.get(self.url)).json())
            preview.assert_not_called()
            self.store.save_plan(self.id, PLAN)
            for _ in range(3):
                response = await self.client.get(self.url)
                self.assertEqual(response.json(), self.job())
                self.assertNotIn('secret', response.text)
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET plan='not-json-secret'")
        response = await self.client.get(self.url)
        self.assertEqual(response.status_code, 409)
        self.assertNotIn('secret', response.text)

    async def test_real_preview_with_synthetic_station_readiness(self):
        mini = dict(id='T2', role='frontend_app', title='Mini', description='private',
                    dependencies=['T1'], deliverables=['frontend/app/mini_program/app.json',
                                                       'frontend/app/mini_program/project.config.json'])
        self.store.save_plan(self.id, {'tasks': [*PLAN['tasks'], mini]})
        saved = self.job()
        with patch('core.v4.receipts.ready', return_value=False) as ready:
            blocked = (await self.client.get(self.url)).json()
            ready.return_value = True
            available = (await self.client.get(self.url)).json()
        self.assertEqual(blocked['stage_preview'], dict(groups=[
            dict(id='base', tasks=['T1'], done=[], waiting=[]),
            dict(id='mini_program', tasks=['T2'], done=[], waiting=['T2'])], blockers=['mini_program']))
        self.assertEqual(available['stage_preview']['blockers'], [])
        self.assertEqual(available['stage_preview']['groups'][1]['waiting'], [])
        self.assertEqual(saved, self.job())
        self.assertEqual(available['plan'], saved['plan'])

    async def test_stage_summary_does_not_publish_nested_payloads(self):
        for bad in [dict(PROGRESS, blockers=['private diagnostic text']),
                    dict(PROGRESS, groups=[dict(PROGRESS['groups'][0], done=[PLAN])]),
                    dict(PROGRESS, blockers=['untrusted']),
                    dict(PROGRESS, groups=[dict(PROGRESS['groups'][0], waiting=['T1'])]),
                    dict(PROGRESS, groups=[dict(PROGRESS['groups'][0], done=['other'])]),
                    dict(PROGRESS, groups=PROGRESS['groups'] * 2),
                    dict(PROGRESS, check=dict(PROGRESS['check'], builds=0)),
                    dict(PROGRESS, check=dict(PROGRESS['check'], tests=0)),
                    dict(PROGRESS, check=dict(PROGRESS['check'], builds=True))]:
            self.assertIsNone(job_store.public_stages(bad))
