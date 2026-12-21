"""Offline provider-wait tests: disposable jobs, synthetic clock and fake graph."""
import asyncio
import json
import runpy
import sqlite3
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from fastapi import FastAPI

from dashboard.backend import settings
from dashboard.backend.services import designs, job_store, model_manager
from dashboard.backend.tests.test_stage_waiting import BACKEND, PLAN, PROGRESS, isolated_worker

THREAD = 'd' * 32
START = 1_800_000_000


def report(reason='quota', retry_at=None, **extra):
    wait = dict(reason=reason, provider='codex', retry_at=retry_at, task_id='T1')
    return dict(status=reason + '_waiting', success=False, thread_id=THREAD, wait=wait, **extra)


class Fixture:
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.clock = self.enterContext(patch.object(job_store, 'time')).time
        self.clock.return_value = START
        self.store = job_store.JobStore(self.root / 'jobs.db')

    def prepare(self, visual=False):
        self.id = self.store.submit('fixture', 'requirement')['id']
        self.store.claim_next()
        self.store.save_plan(self.id, dict(PLAN, targets=['app']) if visual else PLAN)
        self.assertTrue(self.store.approve(self.id))
        if visual:
            request = designs.generation_input(self.store, self.store.claim_next())
            designs.publish(self.store, self.id, request, dict(summary='demo', css='', screens=[
                dict(id='home', title='Home', html='<p>prototype</p>')]))
            sha = designs.preview(self.store, self.id, 1)['sha256']
            designs.decide(self.store, self.id, 1, sha)
        self.stamp = self.job()['updated_at']

    def job(self):
        return self.store.get(self.id)

    def claim(self, *, auto=True, visual=False):
        self.prepare(visual)
        accepted = self.store.start(self.id, self.stamp, auto_resume=auto)
        self.assertIs(accepted['auto_resume'], auto)
        self.assertIsNone(accepted['resume_at'])
        job = self.store.claim_next()
        self.assertNotIn('auto_thread', job)
        self.store.attach_project(self.id, self.id)
        return job

    def finish(self, result):
        self.store.finish(self.id, False, result=result, error='not a real failure')
        return self.job()

    def revoked(self):
        self.assertIs(self.job()['auto_resume'], False)
        self.assertIsNone(self.job()['resume_at'])
        with self.store.connect() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM job_resume_grants WHERE job_id=?', (self.id,)).fetchone())


class GrantTests(Fixture, unittest.TestCase):
    def test_deadline_restart_and_only_one_claim_across_connections(self):
        self.claim(visual=True)
        due = START + 7250
        job = self.finish(report('quota', due))
        self.assertEqual((job['status'], job['error'], job['resume_at']), ('quota_waiting', None, due))
        stores = [job_store.JobStore(self.store.db_path) for _ in range(6)]
        self.assertEqual(stores[0].recover_interrupted(), 0)
        self.clock.return_value = due - 1
        self.assertIsNone(stores[0].claim_next())
        self.clock.return_value = due
        with ThreadPoolExecutor(6) as pool:
            winners = list(filter(None, pool.map(lambda s: s.claim_next(), stores)))
        winner, = winners
        self.assertEqual((winner['id'], winner['project_id'], winner['status'], winner['auto_thread']),
                         (self.id, self.id, 'developing', THREAD))
        self.assertIn('approved_design', designs.approved_job(self.store, winner))
        self.assertNotIn('auto_thread', self.job())
        self.assertIsNone(self.job()['resume_at'])
        self.assertIsNone(self.job()['result'])
        self.store.finish(self.id, True)
        self.revoked()

    def test_fallback_backoff_and_three_attempt_cap(self):
        for reason, delays in [('quota', (900, 1800, 3600)), ('rate', (60, 120, 240))]:
            self.claim()
            for seconds in delays:
                due = self.clock.return_value + seconds
                self.assertEqual(self.finish(report(reason))['resume_at'], due)
                self.store = job_store.JobStore(self.store.db_path)
                self.clock.return_value = due - 1
                self.assertIsNone(self.store.claim_next())
                self.clock.return_value = due
                self.assertEqual(self.store.claim_next()['auto_thread'], THREAD)
            self.assertEqual(self.finish(report(reason))['status'], reason + '_waiting')
            self.revoked()
            self.clock.return_value += 1_000_000
            self.assertIsNone(self.store.claim_next())
            self.assertFalse(self.store.retry(self.id))
            self.assertTrue(self.store.cancel(self.id))

    def test_expired_timestamp_cannot_spin_or_reset_on_change_of_reason(self):
        self.claim()
        for reason, delay in [('rate', 60), ('quota', 1800), ('rate', 240)]:
            row = self.finish(report(reason, START - 30))
            self.assertEqual(row['resume_at'], self.clock.return_value + delay)
            self.assertIsNone(self.store.claim_next())
            self.clock.return_value += delay
            self.assertEqual(self.store.claim_next()['auto_thread'], THREAD)
        self.finish(report('quota', self.clock.return_value + 70))
        self.revoked()

    def test_no_opt_in_no_inference_from_result_and_no_queue_block(self):
        self.claim(auto=False)
        self.finish(report(auto_resume=True, resume_at=1))
        self.revoked()
        self.clock.return_value += 99999
        self.assertIsNone(self.store.claim_next())
        other = self.store.submit('next', 'next')
        self.assertEqual(self.store.claim_next()['id'], other['id'])
        self.assertFalse(self.store.retry(self.id))

    def test_legacy_jobs_db_migration_is_additive_and_idempotent(self):
        db_path = self.root / 'legacy.db'
        with sqlite3.connect(db_path) as db:
            db.execute('''CREATE TABLE jobs (id TEXT PRIMARY KEY,title TEXT,requirement TEXT,status TEXT,
                       project_id TEXT,plan TEXT,result TEXT,error TEXT,created_at TEXT,updated_at TEXT)''')
            self.id = 'job_' + '1' * 16
            db.execute("INSERT INTO jobs VALUES (?,'old','old','approved',?,?,NULL,NULL,'a','b')",
                       (self.id, self.id, json.dumps(PLAN)))
            before = db.execute('SELECT * FROM jobs').fetchall()
        db.close()
        for _ in range(2):
            self.store = job_store.JobStore(db_path)
            with self.store.connect() as db:
                self.assertEqual([tuple(r) for r in db.execute('SELECT * FROM jobs')], before)
        self.assertEqual(self.store.claim_next()['status'], 'developing')
        self.finish(report('rate'))
        self.revoked()
        self.clock.return_value += 1000
        self.assertIsNone(self.store.claim_next())

    def test_non_waiting_outcomes_and_crash_revoke(self):
        for outcome in ('failed', 'stage_waiting', 'interrupted', 'completed'):
            self.claim()
            if outcome == 'interrupted':
                self.finish(report('quota', START + 10))
                self.clock.return_value = START + 10
                self.assertIsNotNone(self.store.claim_next())
                self.assertEqual(self.store.recover_interrupted(), 1)
            elif outcome == 'completed':
                self.store.set_stage(self.id, 'delivering')
                self.store.finish(self.id, True)
            else:
                self.finish(dict(status=outcome, success=False))
            self.assertEqual(self.job()['status'], outcome)
            self.revoked()
            self.assertIsNone(self.store.claim_next())

    def test_revocation_on_control_before_during_and_after_wait(self):
        for phase in ('approved', 'running', 'waiting', 'claimed'):
            for action in ('pause', 'cancel'):
                self.prepare()
                self.store.start(self.id, self.stamp, auto_resume=True)
                if phase != 'approved':
                    self.store.claim_next()
                    self.store.attach_project(self.id, self.id)
                if phase in ('waiting', 'claimed'):
                    self.finish(report('rate'))
                    self.clock.return_value += 60
                    if phase == 'claimed':
                        claimed = self.store.claim_next()
                self.assertTrue(getattr(self.store, action)(self.id))
                self.revoked()
                if phase == 'running':
                    self.finish(report())
                if phase == 'claimed':
                    adapter = Mock()
                    isolated_worker(self.store, adapter).process_job(claimed)
                    adapter.initialize_project.assert_not_called()
                    adapter.execute.assert_not_called()
                self.assertEqual(self.job()['status'], 'paused' if action == 'pause' else 'cancelled')
                self.assertIsNone(self.job()['result'])
                self.assertIsNone(self.store.claim_next())

    def test_invalid_or_unbound_wait_never_schedules(self):
        for field, value in [('provider', 'private'), ('reason', 'rate'), ('task_id', 'private'),
                             ('retry_at', True), ('retry_at', '1'), ('retry_at', -2), ('retry_at', 2**80)]:
            self.claim()
            result = report()
            result['wait'][field] = value
            saved = self.finish(result)
            self.assertNotIn('private', json.dumps(saved['result']))
            self.revoked()
        self.claim()
        result = report()
        result.pop('thread_id')
        self.finish(result)
        self.revoked()

    def test_tamper_rechecked_before_due_claim(self):
        for change in ["UPDATE jobs SET project_id=NULL", "UPDATE jobs SET requirement='modified'",
                       "UPDATE jobs SET plan='{}'", "UPDATE jobs SET result='{}'",
                       "UPDATE job_resume_grants SET resume_at=1", "UPDATE job_resume_grants SET attempts=2",
                       "UPDATE job_resume_grants SET thread_id='changed'",
                       "UPDATE design_versions SET document='{}'",
                       "UPDATE design_versions SET previewed_at=NULL",
                       "UPDATE design_reviews SET approved_sha256=NULL"]:
            with self.subTest(change=change):
                self.claim(visual=True)
                self.finish(report('quota', self.clock.return_value + 150))
                with self.store.connect() as db:
                    db.execute(change)
                self.clock.return_value += 150
                self.assertIsNone(self.store.claim_next())
                self.revoked()
                self.assertEqual(self.job()['status'], 'quota_waiting')
                self.assertTrue(self.store.cancel(self.id))

    def test_even_self_consistent_replacement_of_source_pin_is_denied(self):
        self.claim()
        self.finish(report())
        changed = dict(PLAN, title='different')
        changed[designs.SOURCE_KEY] = designs.source_digest(self.id, 'requirement', changed)
        with self.store.connect() as db:
            db.execute('UPDATE jobs SET plan=?', (json.dumps(changed),))
        self.clock.return_value += 900
        self.assertIsNone(self.store.claim_next())
        self.revoked()

    def test_worker_rechecks_approval_after_atomic_claim(self):
        self.claim(visual=True)
        self.finish(report('rate'))
        self.clock.return_value += 60
        claimed = self.store.claim_next()
        with self.store.connect() as db:
            db.execute("UPDATE design_reviews SET approved_at='different'")
        adapter = Mock()
        isolated_worker(self.store, adapter).process_job(claimed)
        adapter.initialize_project.assert_not_called()
        adapter.execute.assert_not_called()
        self.assertEqual(self.job()['status'], 'failed')
        self.revoked()

    def test_missing_task_allowed_but_thread_change_stops_continuation(self):
        self.claim()
        result = report('rate')
        result['wait'].update(task_id=None, provider='openrouter')
        self.assertEqual(self.finish(result)['result']['wait'], result['wait'])
        self.clock.return_value += 60
        self.assertEqual(self.store.claim_next()['auto_thread'], THREAD)
        self.finish(dict(result, thread_id='e' * 32))
        self.assertEqual(self.job()['status'], 'rate_waiting')
        self.revoked()

    def test_worker_result_wait_and_control_priority(self):
        job = self.claim()
        adapter = Mock()
        adapter.initialize_project.return_value = self.root / self.id
        adapter.execute.return_value = report('rate', stages=PROGRESS, raw='private-log-sentinel', provider_issue={'unsafe': 1})
        worker = isolated_worker(self.store, adapter)
        worker.process_job(job)
        saved = self.job()
        self.assertEqual(saved['status'], 'rate_waiting')
        self.assertIsNone(saved['error'])
        self.assertEqual(saved['result']['stages'], PROGRESS)
        self.assertNotIn('private-log-sentinel', json.dumps(saved))
        self.clock.return_value += 60
        job = self.store.claim_next()
        def stopped(*args, **kwargs):
            self.store.pause(self.id)
            self.store.cancel(self.id)
            return report('quota')
        adapter.execute.side_effect = stopped
        worker.process_job(job)
        self.assertEqual(adapter.execute.call_args.args[0]['auto_thread'], THREAD)
        self.assertEqual(self.job()['status'], 'cancelled')
        self.revoked()

    def test_adapter_passes_original_thread_and_never_recreates_missing_workspace(self):
        self.claim()
        self.finish(report('rate'))
        self.clock.return_value += 60
        job = self.store.claim_next()
        graph = Mock(return_value=report())
        deps = {'agents.manager.planning': SimpleNamespace(ManagerPlanner=Mock()),
                'core.v4.acceptance': SimpleNamespace(plan_project=None),
                'core.v4.storage_manager': SimpleNamespace(StorageManager=Mock()),
                'workflows.dev_workflow_v4': SimpleNamespace(run_project=graph)}
        with patch.dict(sys.modules, deps):
            cls = runpy.run_path(str(BACKEND / 'worker/development.py'))['DevelopmentAdapter']
        adapter = cls()
        adapter.initialize_project.__globals__['WORKSPACE'] = self.root
        path = self.root / self.id
        with self.assertRaises(RuntimeError):
            adapter.initialize_project(job)
        self.assertFalse(path.exists())
        (path / 'docs').mkdir(parents=True)
        with self.assertRaises(RuntimeError):
            adapter.initialize_project(job)
        self.assertFalse((path / 'tasks.db').exists())
        (path / 'docs/project_v3.json').write_text(json.dumps(PLAN))
        (path / 'docs/requirements.md').write_text(job['requirement'])
        from core.v4.task_store import TaskStore
        TaskStore(path).add_task(PLAN['tasks'][0])
        worker = isolated_worker(self.store, adapter)
        worker.process_job(job)
        graph.assert_called_once()
        self.assertEqual(graph.call_args.kwargs['auto_thread'], THREAD)
        self.assertFalse(graph.call_args.kwargs['retry_failed'])
        self.assertEqual(self.job()['status'], 'quota_waiting')
        self.assertEqual(self.job()['resume_at'], self.clock.return_value + 1800)

    def test_control_stops_after_initialization_before_graph(self):
        job = self.claim()
        adapter = Mock()
        def stop(_):
            self.assertTrue(self.store.cancel(self.id))
            return self.root / self.id
        adapter.initialize_project.side_effect = stop
        isolated_worker(self.store, adapter).process_job(job)
        adapter.execute.assert_not_called()
        self.assertEqual(self.job()['status'], 'cancelled')
        self.revoked()

    def test_due_job_cannot_overlap_active_job_or_preempt_explicit_queue(self):
        self.claim()
        self.finish(report('rate'))
        other = self.store.submit('next', 'work')
        self.clock.return_value += 60
        self.assertEqual(self.store.claim_next()['id'], other['id'])
        self.assertIsNone(self.store.claim_next())
        self.store.finish(other['id'], False)
        self.assertEqual(self.store.claim_next()['id'], self.id)

    def test_wait_not_accepted_during_planning_or_delivery(self):
        self.id = self.store.submit('another', 'another')['id']
        self.store.claim_next()
        with self.assertRaises(RuntimeError):
            self.finish(report())
        self.store.finish(self.id, False)
        self.claim()
        with self.assertRaises(ValueError):
            self.store.finish(self.id, True, report())
        self.store.set_stage(self.id, 'delivering')
        with self.assertRaises(RuntimeError):
            self.finish(report('rate'))
        self.revoked()


class WaitAPI(Fixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.object(settings, 'DASHBOARD_ROOT', self.root), \
                patch.object(settings, 'WORKSPACE_DIR', self.root), \
                patch.object(job_store, 'JobStore', return_value=self.store):
            from dashboard.backend import security
            router = runpy.run_path(str(BACKEND / 'api/jobs.py'))['router']
        self.enterContext(patch.object(security, 'CONTROL_KEY', 'local-only-test-sentinel'))
        self.headers = {'X-AI-Studio-Key': security.CONTROL_KEY}
        app = FastAPI()
        app.include_router(router)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:7979'))

    @property
    def url(self):
        return '/api/jobs/' + self.id

    async def post(self, action, **kwargs):
        return await self.client.post(self.url + '/' + action, **kwargs)

    async def test_start_strict_bool_requires_control_and_stamp(self):
        self.prepare()
        body = dict(updated_at=self.stamp, auto_resume=True)
        for headers, expected in [({}, 401), ({'X-AI-Studio-Key': 'bad'}, 401),
                                  (dict(self.headers, Origin='https://outside.invalid'), 403)]:
            self.assertEqual((await self.post('start', headers=headers, json=body)).status_code, expected)
        for value in ('true', 'false', 0, 1, None, [], {}):
            invalid = dict(body, auto_resume=value)
            self.assertEqual((await self.post('start', headers=self.headers, json=invalid)).status_code, 422)
        self.assertEqual((await self.post('start', headers=self.headers,
                                          json=dict(body, updated_at='old'))).status_code, 409)
        self.revoked()
        response = await self.post('start', headers=self.headers, json=body)
        self.assertEqual(response.json(), self.job())
        self.assertIs(response.json()['auto_resume'], True)
        self.assertIsNone(response.json()['resume_at'])
        self.assertEqual((await self.post('start', headers=self.headers, json=body)).status_code, 409)
        with self.store.connect() as db:
            self.assertNotIn('local-only-test-sentinel', '\n'.join(db.iterdump()))

    async def test_manual_resume_revokes_and_needs_a_new_keyed_start(self):
        self.claim()
        self.finish(report('rate'))
        self.assertEqual((await self.post('retry')).status_code, 409)
        self.assertEqual((await self.post('resume', headers={'Origin':'null'})).status_code, 403)
        resumed = (await self.post('resume')).json()
        self.assertEqual((resumed['status'], resumed['result']), ('awaiting_start', None))
        self.revoked()
        self.clock.return_value += 10000
        self.assertIsNone(self.store.claim_next())
        body = dict(updated_at=resumed['updated_at'])
        self.assertEqual((await self.post('start', json=body)).status_code, 401)
        started = await self.post('start', json=body, headers=self.headers)
        self.assertIs(started.json()['auto_resume'], False)
        self.store.claim_next()
        self.finish(report())
        self.revoked()

    async def test_monitor_summary_sse_and_safe_details_for_both_waits(self):
        for reason in ('quota', 'rate'):
            self.claim(visual=True)
            result = report(reason, START + 120, raw='secret-log', stages=PROGRESS)
            result['wait'].update(debug='secret-log', token='secret-log')
            self.finish(result)
            with self.store.connect() as db:
                raw = db.execute('SELECT result FROM jobs WHERE id=?', (self.id,)).fetchone()[0]
                self.assertNotIn('secret-log', raw)
                # Validate the read boundary separately, even for a legacy or polluted row.
                db.execute('UPDATE jobs SET result=? WHERE id=?', (json.dumps(result), self.id))
            detail = await self.client.get(self.url)
            for text in ('secret-log', 'wait_digest', 'binding', 'attempts', 'auto_thread', designs.SOURCE_KEY):
                self.assertNotIn(text, detail.text)
            data = detail.json()
            self.assertEqual(data['result']['wait'], report(reason, START + 120)['wait'])
            self.assertEqual(data['result']['stages'], PROGRESS)
            self.assertTrue(data['auto_resume'])
            self.assertEqual(data['resume_at'], START + 120)
            self.assertIn(data['status'], model_manager.ACTIVE_STATES)
            monitor = (await self.client.get('/api/jobs?monitor=true')).json()['jobs'][0]
            self.assertEqual((monitor['status'], monitor['failure_kind']), (reason + '_waiting', None))
            self.assertEqual((monitor['auto_resume'], monitor['resume_at']), (True, START + 120))
            self.assertFalse({'result', 'plan', 'error', 'wait', 'binding'} & monitor.keys())
            summary = (await self.client.get(self.url + '/plan-summary')).json()
            self.assertEqual((summary['status'], summary['design_stage']), (data['status'], 'completed'))
            events = await asyncio.wait_for(self.client.get(self.url + '/events'), timeout=3)
            self.assertEqual(json.loads(events.text.removeprefix('data: ')),
                             {'status': data['status'], 'workflow': None})
            self.assertEqual((await self.post('pause')).json()['status'], 'paused')
            self.revoked()
            self.assertEqual((await self.post('cancel')).json()['status'], 'cancelled')
