"""Never connect to a model, real queue, service, or real metrics file."""
import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from core.v4.model_limiter import LimitedModelRouter, ModelPool
from core.v4.model_metrics import read_metrics, report_metrics
from core.v4.run_control import StopWorkflow, observe
from core.v4.system_config import DEFAULTS, load_config
from providers.failures import ProviderFailure, codex_failure


def eventually(condition, timeout=3):
    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() >= end:
            raise AssertionError('timed out waiting for local thread')
        time.sleep(0.01)


class Concurrency(unittest.TestCase):
    def setUp(self):
        self.now = 1000
        self.pool = ModelPool(DEFAULTS, clock=lambda: self.now)

    def test_two_codex_and_global_three_without_head_of_line_blocking(self):
        cfg = load_config()
        self.assertEqual([cfg[k] for k in ('MAX_WORKERS', 'MODEL_GLOBAL_LIMIT',
                         'MODEL_CODEX_LIMIT', 'MODEL_OPENROUTER_LIMIT')], [6, 3, 2, 2])
        release = threading.Event()
        started, order = [], []
        def call(provider, number):
            with self.pool.slot(provider) as delay:
                started.append(number)
                if number < 3:
                    self.assertTrue(release.wait(5))
                if provider == 'codex' and number >= 3:
                    order.append(number)
                return delay
        with ThreadPoolExecutor(6) as exe:
            futures = [exe.submit(call, 'codex', n) for n in range(2)]
            try:
                eventually(lambda: len(started) == 2)
                futures.append(exe.submit(call, 'codex', 3))
                eventually(lambda: self.pool.snapshot()['codex']['queued'] == 1)
                futures.append(exe.submit(call, 'openrouter', 2))
                eventually(lambda: 2 in started)
                futures.append(exe.submit(call, 'openrouter', 4))
                eventually(lambda: self.pool.snapshot()['global']['queued'] == 2)
                self.now += 2
                state = self.pool.snapshot()
                self.assertEqual(state['global']['oldest_wait_ms'], 2000)
                self.assertEqual(state['global']['active'], 3)
                self.assertEqual(state['codex']['active'], 2)
                self.assertCountEqual(started, [0, 1, 2])
                with self.assertRaises(RuntimeError):
                    self.pool.configure(DEFAULTS)
            finally:
                release.set()
            self.assertEqual([f.result(3) for f in futures], [0, 0, 2000, 0, 2000])
        self.assertEqual(order, [3])
        snap = self.pool.snapshot()
        self.assertEqual([snap[k]['peak'] for k in ('global', 'codex')], [3, 2])
        self.assertEqual(snap['global']['completed'], 5)
        self.assertEqual(snap['global']['active'], 0)

    def test_fifo_with_one_slot(self):
        self.pool.configure(dict(DEFAULTS, MODEL_CODEX_LIMIT=1))
        ordered = []
        def run(n):
            with self.pool.slot('codex'):
                ordered.append(n)
        with ThreadPoolExecutor(4) as exe:
            with self.pool.slot('codex'):
                for n in range(4):
                    exe.submit(run, n)
                    eventually(lambda: self.pool.snapshot()['codex']['queued'] == n + 1)
        self.assertEqual(ordered, [0, 1, 2, 3])

    def rate(self, delay=0):
        with self.assertRaises(ProviderFailure):
            with self.pool.slot('codex'):
                raise ProviderFailure('provider_rate', 'codex', 429, retry_after=delay)

    def test_adaptive_cooldown_ignores_older_success_reloads_then_recovers(self):
        cfg = dict(DEFAULTS, MODEL_CODEX_LIMIT=3)
        self.pool.configure(cfg)
        with self.pool.slot('codex'):
            self.rate(90)
        self.pool.configure(cfg)
        self.assertEqual(self.pool.snapshot()['codex']['effective'], 1)
        self.assertEqual(self.pool.snapshot()['codex']['cooldown_ms'], 90000)
        with self.pool.slot('openrouter'):
            self.assertEqual(self.pool.snapshot()['codex']['active'], 0)
        self.now += 91
        with self.pool.slot('codex'):
            self.assertEqual(self.pool.snapshot()['codex']['effective'], 1)
        self.assertEqual(self.pool.snapshot()['codex']['effective'], 2)
        with self.pool.slot('codex'):
            pass
        self.assertEqual(self.pool.snapshot()['codex']['effective'], 3)
        self.rate()
        self.assertEqual(self.pool.snapshot()['codex']['cooldown_ms'], 60000)
        self.assertEqual(self.pool.snapshot()['codex']['rate_events'], 2)

    def test_classified_quota_is_not_rate_and_failures_do_not_retry(self):
        router = Mock()
        limited = LimitedModelRouter(router, pool=self.pool)
        router.invoke.side_effect = ProviderFailure('provider_quota', 'codex', 429)
        with self.assertRaises(ProviderFailure):
            limited.invoke('tester', 'not recorded')
        router.invoke.assert_called_once()
        self.assertEqual(self.pool.snapshot()['codex']['effective'], 2)
        self.assertEqual(limited.status(), dict(active=0, peak=1, completed=0, failed=1))
        error = codex_failure({'error': {'code': 'rate_limit_exceeded', 'retry_after': '125'}})
        self.assertEqual(error.retry_after, 125)
        self.assertNotIn('125', str(error.issue()))
        self.assertEqual(codex_failure({'error': {'code': 429, 'retryAfter': 'secret'}}).retry_after, 0)

    def test_interrupt_queued_cooldown_does_not_send_or_consume_slot(self):
        self.rate()
        router, journal = Mock(), Mock()
        journal.signal.return_value = None
        def call():
            with observe(journal, 'task:test'):
                LimitedModelRouter(router, pool=self.pool).invoke('tester', 'private')
        with ThreadPoolExecutor(1) as exe:
            result = exe.submit(call)
            eventually(lambda: self.pool.snapshot()['codex']['queued'] == 1)
            journal.signal.return_value = 'cancel'
            with self.assertRaises(StopWorkflow):
                result.result(2)
        router.invoke.assert_not_called()
        state = self.pool.snapshot()['global']
        self.assertEqual((state['queued'], state['active'], state['failed']), (0, 0, 1))

    def test_metrics_visible_while_busy_stale_and_bad_files_rejected(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / 'metrics.json'
            self.assertEqual(read_metrics(p), {'available': False})
            with report_metrics(self.pool, p, 0.02):
                with self.pool.slot('codex'):
                    eventually(lambda: read_metrics(p).get('channels', {}).get('codex', {}).get('active') == 1)
                    self.assertEqual(p.stat().st_mode & 0o777, 0o600)
                    data = json.loads(p.read_bytes())
            self.assertFalse(p.exists())
            data['channels']['global']['prompt'] = 'not-public'
            p.write_text(json.dumps(data))
            self.assertNotIn('not-public', str(read_metrics(p)))
            data['at'] -= 10_000_000_000
            p.write_text(json.dumps(data))
            self.assertFalse(read_metrics(p)['available'])
            p.write_text('bad snapshot')
            self.assertFalse(read_metrics(p)['available'])
            link = p.with_suffix('.link')
            link.symlink_to(p)
            self.assertFalse(read_metrics(link)['available'])

    def test_worker_refreshes_before_claiming_a_job(self):
        from unittest.mock import patch
        with patch('signal.signal'):
            from dashboard.backend.worker import main as worker
        with TemporaryDirectory() as tmp, patch.object(worker, 'STOP_REQUESTED', False), \
                patch.object(worker, 'GLOBAL_LOCK', Path(tmp) / 'test.lock'), \
                patch.object(worker, 'POOL', self.pool), patch.object(worker, 'JobStore') as store, \
                patch.object(worker, 'DevelopmentAdapter'), patch.object(worker, 'load_config') as config, \
                patch.object(worker.time, 'sleep', side_effect=AssertionError('unexpected poll')):
            config.return_value = dict(DEFAULTS, MODEL_CODEX_LIMIT=1)
            limits = []
            def claim():
                limits.append(self.pool.snapshot()['codex']['effective'])
                worker.STOP_REQUESTED = True
            store.return_value.claim_next.side_effect = claim
            worker.Worker().run()
            self.assertEqual(limits, [1])

    def test_codex_router_two_in_flight_then_terminal_rate_no_replay(self):
        # Mock at the subprocess boundary: use the production router and the CLI
        # event decoder, without starting Codex, reading its login or using a model.
        from unittest.mock import patch
        from providers.model_router import ModelRouter
        release = threading.Event()
        started = []
        def fake_run(command, **kwargs):
            self.assertEqual(command[:2], ['codex', 'exec'])
            started.append(kwargs['input'])
            self.assertTrue(release.wait(4))
            if kwargs['input'] == 'limited':
                failure = dict(type='turn.failed', error=dict(code='rate_limit_exceeded',
                                                             status_code=429, retry_after_seconds=119))
                return Mock(returncode=1, stdout=json.dumps(failure), stderr='')
            events = [dict(type='item.completed', item=dict(type='agent_message', text='answer')),
                      dict(type='turn.completed')]
            return Mock(returncode=0, stdout='\n'.join(map(json.dumps, events)), stderr='')
        with TemporaryDirectory() as tmp:
            config = Path(tmp) / 'models.json'
            config.write_text(json.dumps(dict(tester=dict(provider='codex', model='fixture'))))
            base = ModelRouter()
            base.config_path = config
            router = LimitedModelRouter(base, pool=self.pool)
            with patch('core.v4.model_limiter.MODEL_CONFIG', config), \
                    patch('providers.codex_provider.subprocess.run', side_effect=fake_run) as calls, \
                    ThreadPoolExecutor(3) as executor:
                futures = [executor.submit(router.invoke, 'tester', str(i)) for i in range(3)]
                try:
                    eventually(lambda: len(started) == 2 and self.pool.snapshot()['codex']['queued'] == 1)
                    self.assertEqual(calls.call_count, 2)
                finally:
                    release.set()
                self.assertEqual([f.result(4) for f in futures], ['answer'] * 3)
                with self.assertRaises(ProviderFailure):
                    router.invoke('tester', 'limited')
                self.assertEqual(calls.call_count, 4)
                row = self.pool.snapshot()['codex']
                self.assertEqual((row['peak'], row['effective'], row['cooldown_ms']), (2, 1, 119000))
