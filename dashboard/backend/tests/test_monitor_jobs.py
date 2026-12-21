"""Isolated list API tests: no dashboard startup, real keys, sockets or runtime DB."""
import asyncio
import json
import runpy
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI

from dashboard.backend.services import job_store


FIELDS = {'id', 'title', 'status', 'project_id', 'created_at', 'updated_at'}
TIMEOUT = 'Codex · HTTP 504 · 模型请求超时，请检查网络或服务状态'


class MonitorJobsTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = job_store.JobStore(Path(tmp.name) / 'test.db')

    def insert(self, rows):
        with self.store.connect() as db:
            db.executemany("""
                INSERT INTO jobs(id, title, status, project_id, created_at, updated_at,
                                 requirement, plan, result, error)
                VALUES (?, ?, ?, ?, ?, ?, 'private requirement', 'private plan', 'private result', ?)
            """, [(str(i), f'Task {i}', status, project, f'{i:05}', f'{i:05}', error)
                  for i, status, project, error in rows])

    def test_recent_and_unfinished_once(self):
        old = ['queued', 'planning', 'awaiting_approval', 'awaiting_start', 'approved', 'design_queued',
               'designing', 'awaiting_design', 'developing', 'building', 'testing',
               'repairing', 'verifying', 'delivering', 'pause_requested', 'paused',
               'stage_waiting', 'quota_waiting', 'rate_waiting', 'cancel_requested']
        self.insert([(i, s, None, None) for i, s in enumerate(old)])
        self.insert([(30 + i, s, None, None) for i, s in enumerate(
            ['failed', 'cancelled', 'completed', 'interrupted'])])
        self.insert([(i, 'completed', 'project', None) for i in range(100, 300)])
        self.insert([(300, 'paused', 'project', None), (301, 'failed', None, TIMEOUT),
                     (302, 'cancelled', None, None)])
        default = self.store.list()
        self.assertEqual(len(default), 200)
        self.assertTrue(all(set(row) == FIELDS for row in default))
        monitor = self.store.list_for_monitor()
        self.assertEqual([row['id'] for row in monitor],
                         [row['id'] for row in default] + [str(i) for i in reversed(range(len(old)))])
        self.assertEqual([row['project_id'] for row in monitor[:2]], [None, None])
        self.assertEqual(self.store.list(), default)

    def test_only_known_failure_classification(self):
        self.insert([(1, 'failed', None, TIMEOUT), (2, 'failed', None, '自动修复未完成：' + TIMEOUT),
                     (3, 'failed', None, 'private build timeout'), (4, 'cancelled', None, TIMEOUT),
                     (5, 'failed', None, None), (6, 'testing', 'project', TIMEOUT)])
        rows = self.store.list_for_monitor()
        self.assertTrue(all(set(row) == FIELDS | {'failure_kind', 'has_plan'} for row in rows))
        self.assertEqual([row['failure_kind'] for row in rows],
                         [None, None, None, None, 'timeout', 'timeout'])
        self.assertNotIn('private', json.dumps(rows))
        self.assertNotIn('Codex', json.dumps(rows))

    def test_timeout_before_and_after_plan(self):
        job = self.store.submit('monitor fixture', 'private requirement')
        self.assertEqual(self.store.list_for_monitor()[0]['status'], 'queued')
        claimed = self.store.claim_next()
        self.assertEqual(claimed['id'], job['id'])
        self.assertEqual(self.store.list_for_monitor()[0]['status'], 'planning')
        self.store.finish(job['id'], success=False, error=TIMEOUT)
        failed = self.store.list_for_monitor()[0]
        self.assertIs(failed['has_plan'], False)
        self.assertEqual(failed['failure_kind'], 'timeout')
        self.assertIsNone(failed['project_id'])
        self.assertTrue(self.store.retry(job['id']))
        self.store.claim_next()
        self.store.save_plan(job['id'], {'tasks': []})
        approved = self.store.list_for_monitor()[0]
        self.assertIs(approved['has_plan'], True)
        self.assertEqual(approved['status'], 'awaiting_approval')
        self.assertIsNone(approved['failure_kind'])
        self.assertTrue(self.store.approve(job['id']))
        self.assertIsNone(self.store.claim_next())
        self.assertTrue(self.store.start(job['id'], self.store.get(job['id'])['updated_at']))
        self.store.claim_next()
        self.store.finish(job['id'], success=False, error=TIMEOUT)
        row, = self.store.list_for_monitor()
        self.assertTrue(row['has_plan'])
        self.assertEqual((row['id'], row['status'], row['failure_kind']),
                         (job['id'], 'failed', 'timeout'))

    def test_no_writes_or_schema_changes(self):
        self.insert([(1, 'paused', None, None)])
        with self.store.connect() as db:
            before = db.execute('PRAGMA data_version').fetchone()[0]
            self.assertEqual(len(self.store.list_for_monitor()), 1)
            self.assertEqual(db.execute('PRAGMA data_version').fetchone()[0], before)

    def test_get_query_and_legacy_response(self):
        self.insert([(1, 'failed', None, TIMEOUT)])
        # The route normally constructs a store and imports control-key initialization.
        route = Path(__file__).resolve().parents[1] / 'api/jobs.py'
        security = SimpleNamespace(require_control=lambda: None, require_local=lambda: None)
        with patch.dict(sys.modules, {'dashboard.backend.security': security}), \
                patch.object(job_store, 'JobStore', return_value=self.store):
            router = runpy.run_path(str(route))['router']
        app = FastAPI()
        app.include_router(router)

        async def get(query):
            messages = []

            async def send(message):
                messages.append(message)

            async def receive():
                return {'type': 'http.request', 'body': b''}

            await app({'type': 'http', 'method': 'GET', 'path': '/api/jobs',
                       'headers': [], 'query_string': query}, receive, send)
            self.assertEqual(messages[0]['status'], 200)
            return json.loads(b''.join(m.get('body', b'') for m in messages))

        legacy = {'jobs': self.store.list()}
        self.assertEqual(asyncio.run(get(b'')), legacy)
        self.assertEqual(asyncio.run(get(b'monitor=false')), legacy)
        self.assertEqual(asyncio.run(get(b'monitor=true')), {'jobs': self.store.list_for_monitor()})
