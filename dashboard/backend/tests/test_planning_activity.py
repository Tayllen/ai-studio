"""No network, auth, real model, or live database. Match a single claim only."""
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from dashboard.backend.services.job_store import JobStore
from dashboard.backend.services.planning_activity import PlanningActivity, _path, read_activity
from providers.failures import ProviderFailure


class PlanningActivityTest(unittest.TestCase):
    def setUp(self):
        db = Path(self.enterContext(TemporaryDirectory())) / 'jobs.db'
        self.store = JobStore(db)
        self.store.submit('sample', 'private requirement')
        self.job = self.store.claim_next()
        self.call = PlanningActivity(db, self.job, 1800)
        self.path = _path(db)
        self.clock = self.enterContext(patch('dashboard.backend.services.planning_activity.time.monotonic'))
        self.clock.return_value = 1000.0

    def monitor(self):
        row, = self.store.list_for_monitor()
        return row.get('planning_call')

    def test_fresh_private_heartbeat_and_real_events_only(self):
        self.assertIsNone(self.monitor())
        with self.call.observe('gpt-6.3-astra'):
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn('private requirement', self.path.read_text())
            self.assertNotIn('planning_call', self.store.list()[0])
            self.call.on_event('private text')
            self.assertEqual(self.monitor(), dict(provider='codex', model='gpt-6.3-astra', phase='starting',
                elapsed_s=0, timeout_s=1800, events=0, last_event_age_s=None))
            self.clock.return_value += 1
            self.call.on_event('started')
            self.assertEqual(self.monitor()['phase'], 'started')
            self.clock.return_value += 91
            self.assertIsNone(self.monitor())  # heartbeat stale, do not infer an idle job
            self.assertFalse(self.call.cancelled())
            self.assertEqual(self.monitor()['phase'], 'waiting')
            self.assertEqual(self.monitor()['last_event_age_s'], 91)
            self.assertEqual(self.monitor()['events'], 1)
            self.call.on_event('activity')
            self.assertEqual(self.monitor()['phase'], 'activity')
            self.assertEqual(self.monitor()['elapsed_s'], 92)
            self.assertEqual(self.monitor()['events'], 2)
            self.call.on_event('finishing')
            self.assertEqual(self.monitor()['phase'], 'finishing')
        self.assertFalse(self.path.exists())
        self.assertIsNone(self.monitor())

    def test_cancel_and_retry_do_not_inherit_previous_call(self):
        with self.call.observe('gpt-6.3-astra'):
            self.assertFalse(self.call.cancelled())
            self.assertTrue(self.store.cancel(self.job['id']))
            self.clock.return_value += 1
            self.assertTrue(self.call.cancelled())
            self.assertIsNone(self.monitor())
            self.store.finish(self.job['id'], success=False)
            self.assertEqual(self.store.get(self.job['id'])['status'], 'cancelled')
            self.assertFalse(self.store.retry(self.job['id']))

    def test_failed_retry_rejects_snapshot_for_the_same_id(self):
        with self.call.observe('gpt-6.3-astra'):
            self.store.finish(self.job['id'], success=False, error='fixture')
            self.assertIsNone(self.monitor())
            self.assertTrue(self.store.retry(self.job['id']))
            claimed = self.store.claim_next()
            self.assertNotEqual(claimed['updated_at'], self.job['updated_at'])
            self.assertIsNone(self.monitor())
            self.assertIsNone(read_activity(self.store.db_path, dict(self.job, id='different')))

    def test_untrusted_and_malformed_diagnostics_are_ignored(self):
        with self.call.observe('not a safe label'):
            data = json.loads(self.path.read_text())
            self.assertEqual(self.monitor()['model'], 'default')
            self.path.write_text(json.dumps(dict(data, debug='private', secret='forbidden')))
            self.assertNotIn('private', json.dumps(self.monitor()))
            for invalid in [dict(events=True), dict(timeout=999999), dict(started=1001), dict(last=float('nan')),
                            dict(phase='response text'), dict(model='sk-secret'), dict(events=1), dict(sample=1001)]:
                self.path.write_text(json.dumps({**data, **invalid}))
                self.assertIsNone(self.monitor())
            self.path.write_bytes(b'{' + b' ' * 2500)
            self.assertIsNone(self.monitor())
            self.path.write_bytes(b'\xff')
            self.assertIsNone(self.monitor())
            self.path.write_text(json.dumps(data))
            os.chmod(self.path, 0o644)
            self.assertIsNone(self.monitor())
            os.chmod(self.path, 0o600)
            src = self.path.with_suffix('.fixture')
            self.path.rename(src)
            self.path.symlink_to(src)
            self.assertIsNone(self.monitor())
        self.assertTrue(src.exists())

    def test_unavailable_telemetry_does_not_block_cancellation(self):
        with patch('dashboard.backend.services.planning_activity.tempfile.mkstemp', side_effect=OSError()):
            with self.call.observe('default'):
                self.call.on_event('activity')
                self.assertIsNone(self.monitor())
                self.store.cancel(self.job['id'])
                self.assertTrue(self.call.cancelled())

    def test_local_deadline_is_not_reported_as_a_network_error(self):
        for code, expected in [('provider_plan_timeout', 'planning_deadline'),
                               ('provider_plan_limit', 'planning_output_limit'),
                               ('provider_timeout', 'timeout')]:
            self.store.finish(self.job['id'], success=False, error=str(ProviderFailure(code, 'codex')))
            row, = self.store.list_for_monitor()
            self.assertEqual(row['failure_kind'], expected)
            self.assertNotIn('error', row)
            self.assertNotIn('planning_call', row)
            self.assertTrue(self.store.retry(self.job['id']))
            self.store.claim_next()
