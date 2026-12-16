"""Offline start authorization tests; ASGI only, isolated SQLite and control key."""
import asyncio
import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from dashboard.backend import settings
from dashboard.backend.services import designs, job_store, model_manager


PLAN = {'tasks': [dict(id='T1', role='backend', title='API', description='private',
                       dependencies=[], deliverables=['backend/api.py'])]}


class StartGate(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(settings, 'DASHBOARD_ROOT', root))
        self.store = job_store.JobStore(root / 'jobs.db')
        with patch.object(job_store, 'JobStore', return_value=self.store):
            from dashboard.backend.api import jobs
            from dashboard.backend import security
        self.enterContext(patch.object(jobs, 'store', self.store))
        self.enterContext(patch.object(security, 'CONTROL_KEY', 'isolated-only'))
        self.key = {'X-AI-Studio-Key': security.CONTROL_KEY}
        app = FastAPI()
        app.include_router(jobs.router)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:7979'))
        response = await self.client.post('/api/jobs', json={'title': 'demo', 'requirement': 'private input'})
        self.assertEqual(response.status_code, 201)
        self.ident = response.json()['id']
        self.url = '/api/jobs/' + self.ident
        self.store.claim_next()

    def job(self):
        return self.store.get(self.ident)

    async def approve(self):
        self.store.save_plan(self.ident, copy.deepcopy(PLAN))
        result = await self.client.post(self.url + '/approve', headers={'Origin': 'http://127.0.0.1:7979'})
        self.assertEqual(result.json()['status'], 'awaiting_start')
        self.assertEqual(result.json()['plan'], PLAN)
        self.assertIsNone(self.store.claim_next())
        return {'updated_at': result.json()['updated_at']}

    async def start(self, body):
        return await self.client.post(self.url + '/start', headers=self.key, json=body)

    async def test_key_origin_revision_body_and_single_winner(self):
        before = self.job()['updated_at']
        body = await self.approve()
        for extras, status in [({}, 401), ({'X-AI-Studio-Key': 'wrong'}, 401),
                               ({**self.key, 'Origin': ''}, 403), ({**self.key, 'Origin': 'null'}, 403),
                               ({**self.key, 'Origin': 'https://outside.invalid'}, 403),
                               ({**self.key, 'Host': 'outside.invalid'}, 403),
                               ({**self.key, 'Origin': 'http://localhost:7979'}, 403),
                               (list(self.key.items()) * 2, 401)]:
            response = await self.client.post(self.url + '/start', headers=extras, json=body)
            self.assertEqual(response.status_code, status)
        for invalid in ({}, {'updated_at': 42}, dict(body, extra='no')):
            self.assertEqual((await self.start(invalid)).status_code, 422)
        self.assertEqual((await self.start({'updated_at': before})).status_code, 409)
        self.assertIsNone(self.store.claim_next())
        self.assertIsNone((await self.client.get(self.url + '/plan-summary')).json()['design_stage'])
        events = await asyncio.wait_for(self.client.get(self.url + '/events'), 3)
        self.assertIn('awaiting_start', events.text)
        results = await asyncio.gather(*(self.start(body) for _ in range(4)))
        self.assertEqual(sorted(r.status_code for r in results), [200, 409, 409, 409])
        self.assertEqual(next(r.json() for r in results if r.status_code == 200), self.job())
        self.assertEqual(self.job()['status'], 'approved')
        self.assertEqual(self.store.claim_next()['status'], 'developing')
        self.store.finish(self.ident, False, error='failed')
        retry = await self.client.post(self.url + '/retry')
        self.assertEqual(retry.json()['status'], 'awaiting_start')
        self.assertEqual((await self.start(body)).status_code, 409)
        self.assertIsNone(self.store.claim_next())
        self.assertEqual((await self.start({'updated_at': retry.json()['updated_at']})).status_code, 200)

    async def test_keyless_endpoints_reject_foreign_and_ambiguous_requests(self):
        for headers in ({'Origin': ''}, {'Origin': 'null'}, {'Host': 'outside.invalid'},
                        {'Origin': 'https://outside.invalid'}, {'Sec-Fetch-Site': 'cross-site'},
                        [('Sec-Fetch-Site', 'same-origin'), ('Sec-Fetch-Site', 'cross-site')],
                        [('Origin', 'http://127.0.0.1:7979'), ('Origin', 'https://outside.invalid')]):
            result = await self.client.post('/api/jobs', json={'title': 'bad', 'requirement': 'bad'},
                                            headers=headers)
            self.assertEqual(result.status_code, 403)
        self.assertEqual(len(self.store.list()), 1)
        body = await self.approve()
        self.assertIn('awaiting_start', model_manager.ACTIVE_STATES)
        with patch.object(job_store, 'MAX_QUEUED_JOBS', 1):
            with self.assertRaises(RuntimeError):
                self.store.submit('another', 'input')
        self.assertEqual((await self.client.post(self.url + '/cancel')).json()['status'], 'cancelled')
        self.assertEqual((await self.start(body)).status_code, 409)

    async def test_nonvisual_source_and_worker_recheck(self):
        body = await self.approve()
        with self.store.connect() as db:
            raw = db.execute('SELECT plan FROM jobs').fetchone()[0]
        for column, value in [('plan', '{}'), ('plan', json.dumps(dict(PLAN, changed=True))),
                              ('requirement', 'wrong')]:
            with self.store.connect() as db:
                db.execute('UPDATE jobs SET ' + column + '=?', (value,))
            self.assertEqual((await self.start(body)).status_code, 409)
            with self.store.connect() as db:
                db.execute("UPDATE jobs SET plan=?,requirement='private input'", (raw,))
        self.assertEqual((await self.start(body)).status_code, 200)
        job = self.store.claim_next()
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET requirement='changed'")
        with self.assertRaises(designs.ReviewConflict):
            designs.approved_job(self.store, job)

    async def test_visual_must_still_match_preview_and_latest(self):
        self.store.save_plan(self.ident, dict(PLAN, targets=['web']))
        self.store.approve(self.ident)
        request = designs.generation_input(self.store, self.store.claim_next())
        designs.publish(self.store, self.ident, request, dict(summary='demo', css='', screens=[
            dict(id='home', title='home', html='<p>private</p>')]))
        sha = designs.preview(self.store, self.ident, 1)['sha256']
        self.assertEqual(designs.decide(self.store, self.ident, 1, sha)['status'], 'awaiting_start')
        body = {'updated_at': self.job()['updated_at']}
        self.assertIsNone(self.store.claim_next())
        self.assertEqual((await self.client.get(self.url + '/plan-summary')).json()['design_stage'], 'completed')
        for change, restore in [
            ("UPDATE design_reviews SET approved_sha256=NULL", f"UPDATE design_reviews SET approved_sha256='{sha}'"),
            ("UPDATE design_versions SET previewed_at=NULL", "UPDATE design_versions SET previewed_at='seen'"),
            ("UPDATE design_versions SET feedback='mutated'", "UPDATE design_versions SET feedback=''"),
            ("UPDATE jobs SET requirement='other'", "UPDATE jobs SET requirement='private input'"),
            ("INSERT INTO design_versions SELECT job_id,2,document,feedback,sha256,created_at,previewed_at FROM design_versions",
             'DELETE FROM design_versions WHERE version=2')]:
            with self.store.connect() as db:
                db.execute(change)
            self.assertEqual((await self.start(body)).status_code, 409)
            self.assertIsNone(self.store.claim_next())
            with self.store.connect() as db:
                db.execute(restore)
        self.assertEqual((await self.start(body)).status_code, 200)

    async def test_private_binding_is_server_owned_and_not_returned(self):
        untrusted = dict(PLAN, **{designs.SOURCE_KEY: 'from-planner'})
        self.store.save_plan(self.ident, untrusted)
        self.assertTrue(self.store.approve(self.ident))
        with self.store.connect() as db:
            raw = json.loads(db.execute('SELECT plan FROM jobs').fetchone()[0])
        self.assertEqual(raw[designs.SOURCE_KEY], designs.source_digest(self.ident, 'private input', PLAN))
        for route in (self.url, self.url + '/plan-summary', '/api/jobs', '/api/jobs?monitor=true'):
            response = await self.client.get(route)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(designs.SOURCE_KEY, response.text)
        result = await self.start({'updated_at': self.job()['updated_at']})
        self.assertEqual(result.json()['plan'], PLAN)
        claimed = self.store.claim_next()
        self.assertEqual(designs.approved_job(self.store, claimed)['plan'], PLAN)

    async def test_legacy_paused_job_requires_a_fresh_start_after_reopen(self):
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET plan=?,status='paused',project_id=id", (json.dumps(PLAN),))
        result = await self.client.post(self.url + '/resume')
        self.assertEqual(result.json()['status'], 'awaiting_start')
        reopened = job_store.JobStore(self.store.db_path)
        self.assertEqual(reopened.recover_interrupted(), 0)
        self.assertIsNone(reopened.claim_next())
        body = {'updated_at': result.json()['updated_at']}
        self.assertEqual((await self.client.post(self.url + '/start', json=body)).status_code, 401)
        self.assertIsNone(reopened.claim_next())
        self.assertEqual((await self.start(body)).status_code, 200)
        claimed = reopened.claim_next()
        self.assertEqual((claimed['id'], claimed['project_id']), (self.ident, self.ident))
        self.assertEqual(designs.approved_job(reopened, claimed)['plan'], PLAN)

    async def test_legacy_approved_queue_is_not_migrated(self):
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET plan=?,status='approved'", (json.dumps(PLAN),))
        reopened = job_store.JobStore(self.store.db_path)
        job = reopened.claim_next()
        self.assertEqual(job['status'], 'developing')
        self.assertEqual(designs.approved_job(reopened, job)['plan'], PLAN)
