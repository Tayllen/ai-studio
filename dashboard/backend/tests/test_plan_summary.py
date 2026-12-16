"""In-process ASGI requests only, using a throwaway DB and no real control key."""
import json
import runpy
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from dashboard.backend.services import designs, job_store


def task(name='T1', **fields):
    data = dict(id=name, role='backend', title='实现接口', dependencies=[],
                deliverables=[f'backend/{name}.py'])
    return dict(data, **fields)


class PlanSummaryTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.store = job_store.JobStore(self.base / 'jobs.db')
        route = Path(__file__).resolve().parents[1] / 'api/jobs.py'
        security = SimpleNamespace(require_control=lambda: None, require_local=lambda: None)
        with patch.dict(sys.modules, {'dashboard.backend.security': security}), \
                patch.object(job_store, 'JobStore', return_value=self.store):
            router = runpy.run_path(str(route))['router']
        app = FastAPI()
        app.include_router(router)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url='http://test'))
        self.ident = self.store.submit('private name', 'private requirement')['id']
        self.url = '/api/jobs/' + self.ident + '/plan-summary'
        self.store.claim_next()

    async def read(self, code=200):
        response = await self.client.get(self.url)
        self.assertEqual(response.status_code, code, response.text[:100])
        self.assertNotIn('private', response.text)
        body = response.json()
        if code == 200:
            self.assertEqual(set(body), {'id', 'status', 'updated_at', 'tasks', 'design_stage'})
            self.assertEqual(body['id'], self.ident)
        else:
            self.assertEqual(set(body), {'detail'})
        return body

    def save(self):
        self.store.save_plan(self.ident, {'targets': ['web'], 'tasks': [task(description='private details')]})

    def publish(self):
        request = designs.generation_input(self.store, self.store.claim_next())
        designs.publish(self.store, self.ident, request, {
            'summary': 'private summary', 'css': '', 'screens': [
                {'id': 'main', 'title': 'private title', 'html': '<p>private source</p>'}]})
        return designs.index(self.store)[0]['versions'][0]['sha256']

    def raw(self, plan):
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET status='awaiting_approval',plan=? WHERE id=?",
                       (plan if isinstance(plan, str) else json.dumps(plan), self.ident))

    async def test_unbound_whitelist_monitor_unchanged_and_read_only(self):
        tasks = [task(), task('T2', role='tester', dependencies=['T1'], deliverables=['tests/test.py'])]
        self.store.save_plan(self.ident, dict(api_contract='private spec', tasks=[
            dict(t, description='private text', feedback='private feedback', source='private code')
            for t in tasks]))
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET result='private unreadable JSON',error='private error'")
            stamp = db.execute('SELECT updated_at FROM jobs').fetchone()[0]
            version = db.execute('PRAGMA data_version').fetchone()[0]
            self.assertEqual(await self.read(), dict(id=self.ident, status='awaiting_approval',
                             updated_at=stamp, tasks=tasks, design_stage=None))
            self.assertEqual(db.execute('PRAGMA data_version').fetchone()[0], version)
        monitor = (await self.client.get('/api/jobs?monitor=true')).json()['jobs'][0]
        self.assertTrue(monitor['has_plan'])
        self.assertFalse(set(monitor) & {'plan', 'tasks', 'requirement', 'error', 'result'})

    async def test_lifecycle_and_development_failure(self):
        self.save()
        self.assertEqual((await self.read())['design_stage'], 'pending')
        self.assertTrue(self.store.approve(self.ident))
        self.assertEqual((await self.read())['design_stage'], 'design_queued')
        sha = self.publish()
        self.assertEqual((await self.read())['design_stage'], 'awaiting_design')
        with self.store.connect() as db:
            self.assertIsNone(db.execute('SELECT previewed_at FROM design_versions').fetchone()[0])
        designs.preview(self.store, self.ident, 1)
        designs.decide(self.store, self.ident, 1, sha, feedback='private feedback')
        sha = self.publish()
        designs.preview(self.store, self.ident, 2)
        designs.decide(self.store, self.ident, 2, sha)
        self.assertEqual((await self.read())['design_stage'], 'completed')
        waiting = await self.read()
        self.assertEqual(waiting['status'], 'awaiting_start')
        self.assertIsNone(self.store.claim_next())
        self.assertTrue(self.store.start(self.ident, waiting['updated_at']))
        self.store.claim_next()
        self.store.attach_project(self.ident, self.ident)
        self.store.finish(self.ident, False, error='private failure')
        row = await self.read()
        self.assertEqual((row['status'], row['design_stage']), ('failed', 'completed'))
        with self.store.connect() as db:
            db.execute("UPDATE design_reviews SET approved_sha256='private broken'")
        await self.read(409)

    async def test_design_failure_interruption_and_cancellation_request(self):
        self.save()
        self.store.approve(self.ident)
        self.store.claim_next()
        self.assertEqual((await self.read())['design_stage'], 'designing')
        self.store.finish(self.ident, False, error='private')
        self.assertEqual((await self.read())['design_stage'], 'failed')
        self.store.retry(self.ident)
        self.store.claim_next()
        self.store.recover_interrupted()
        self.assertEqual((await self.read())['design_stage'], 'interrupted')
        self.store.retry(self.ident)
        self.store.claim_next()
        self.store.cancel(self.ident)
        self.assertEqual((await self.read())['design_stage'], 'cancel_requested')

    async def test_cancelled_without_execution_evidence(self):
        self.save()
        self.store.cancel(self.ident)
        row = await self.read()
        self.assertEqual((row['status'], row['design_stage']), ('cancelled', None))

    async def test_cancelled_after_publication(self):
        self.save()
        self.store.approve(self.ident)
        self.publish()
        self.store.cancel(self.ident)
        self.assertEqual((await self.read())['design_stage'], 'cancelled')

    async def test_legacy_visual_plan_no_inferred_design(self):
        self.raw({'targets': ['web'], 'tasks': [
            task(role='frontend_web', deliverables=['frontend/web/index.html'])]})
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET project_id=id,status='completed'")
        self.assertIsNone((await self.read())['design_stage'])

    async def test_missing_malformed_and_unavailable(self):
        await self.read(404)
        for key in ('not-a-job', 'job_ffffffffffffffff'):
            response = await self.client.get('/api/jobs/' + key + '/plan-summary')
            self.assertEqual(response.status_code, 404)
        for value in ('private', '[]', '{"tasks":[],"tasks":[]}', '[' * 1200, 'x' * 1048577,
                      {}, {'tasks': []}, {'tasks': [None]}, {'tasks': [task(title='\ud800')]}):
            self.raw(value)
            await self.read(409)
        missing = self.base / 'missing.db'
        with patch.object(self.store, 'db_path', missing):
            await self.read(503)
        self.assertFalse(missing.exists())

    async def test_task_graph_and_size_bounds(self):
        tasks = [task(f'T{i}') for i in range(100)]
        self.raw({'tasks': tasks})
        self.assertEqual((await self.read())['tasks'], tasks)
        for invalid in ([*tasks, task('more')], [task(), task()], [task(title='x' * 257)],
                        [task(title={})], [task(role='private')], [task(dependencies='T2')],
                        [task(deliverables=['backend/../private'])], [task(deliverables='private')],
                        [task(deliverables=['tests/private'])], [task(deliverables=[])],
                        [task(dependencies=['missing']), task('T2')],
                        [task(dependencies=['T2']), task('T2', dependencies=['T1'])]):
            self.raw({'tasks': invalid})
            await self.read(409)

    async def test_mismatched_bindings(self):
        self.save()
        for statement in ("UPDATE jobs SET project_id='other'",
                          "UPDATE jobs SET project_id=NULL,status='awaiting_design'",
                          "UPDATE jobs SET status='awaiting_approval',requirement='private changed'",
                          "DELETE FROM design_reviews"):
            with self.store.connect() as db:
                db.execute(statement)
            await self.read(409)
        self.raw({'tasks': [task()]})
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET status='designing'")
        await self.read(409)

    async def test_cancelled_in_queue_before_first_version(self):
        self.save()
        self.store.approve(self.ident)
        self.store.cancel(self.ident)
        self.assertIsNone((await self.read())['design_stage'])

    async def test_bad_metadata_and_unconfirmed_development_rejected(self):
        self.raw(json.dumps({'tasks': [task()], 'extra': float('nan')}))
        await self.read(409)
        self.raw({'tasks': [task()], 'design_review': {'enabled': True}})
        await self.read(409)
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET status='planning',plan=NULL")
        self.save()
        for status in ('unknown', 'developing', 'completed'):
            with self.store.connect() as db:
                db.execute('UPDATE jobs SET status=?', (status,))
            await self.read(409)
