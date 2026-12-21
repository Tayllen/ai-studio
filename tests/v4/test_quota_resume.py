"""Real durable graph and admission, synthetic model boundaries only."""
import json
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from core.v4 import model_limiter, run_control
from core.v4.run_control import request_cli, snapshot
from core.v4.task_store import TaskStore
from providers.failures import ProviderFailure, codex_failure, from_exception
from workflows import dev_workflow_v4 as wf


def task(name, *dependencies):
    return dict(id=name, role='backend', title=name, description='private-description',
                dependencies=list(dependencies), deliverables=[f'backend/{name}.py'])


def answer(name):
    return json.dumps({'files': [{'path': f'backend/{name}.py', 'content': 'value = 1\n'}]})


def quota(delay=0):
    return ProviderFailure('provider_quota', 'codex', 429, retry_after=delay)


def control(stage):
    return None


class Transport(TestCase):
    def test_quota_balance_and_limiting_are_distinct(self):
        for code, reason, wait in [('insufficient_quota', 'quota', 500000), ('insufficient_credits', 'balance', 15),
                                   ('rate_limit_exceeded', 'rate', 45)]:
            exc = RuntimeError('private')
            exc.status_code = 429
            exc.response = Mock(headers={'Retry-After': str(wait), 'secret': 'private'})
            exc.body = {'error': {'code': code, 'message': 'private'}}
            failure = from_exception(exc, 'openrouter')
            self.assertEqual((failure.code, failure.retry_after), ('provider_' + reason, wait))
            self.assertNotIn('private', repr(failure.__dict__))
        self.assertEqual(from_exception(TimeoutError('quota')).code, 'provider_timeout')
        self.assertEqual(codex_failure({'error': {'message': 'stream disconnected before completion'}}).code,
                         'provider_network')

    def test_no_unattended_retry_for_denied_calls_or_ordinary_failures(self):
        for status, reason in ((401, 'provider_auth'), (403, 'provider_denied')):
            error = codex_failure({'error': {'status_code': status, 'code': 'insufficient_quota',
                                              'retry_after_seconds': 200}})
            self.assertEqual((error.code, error.retry_after), (reason, 0))
        generic = codex_failure({'error': {'status_code': 429, 'message': 'too many requests'}})
        self.assertEqual(generic.code, 'provider_rate')

    def test_cli_generic_429_does_not_erase_explicit_exhaustion(self):
        from providers.codex_provider import CodexProvider
        events = [{'type': 'error', 'error': {'code': 'usage_limit_reached', 'retry_after': 3600}},
                  {'type': 'turn.failed', 'error': {'status_code': 429}}]
        with patch('providers.codex_provider.subprocess.run', return_value=Mock(
                returncode=1, stdout='\n'.join(map(json.dumps, events)), stderr='')):
            with self.assertRaises(ProviderFailure) as error:
                CodexProvider().invoke('fixture')
        self.assertEqual((error.exception.code, error.exception.retry_after), ('provider_quota', 3600))

    def test_structured_reset_but_no_arbitrary_text_or_invalid_duration(self):
        now = 1800000000
        with patch('providers.failures.time.time', return_value=now):
            for stamp in [now + 2700, str(1000 * (now + 2700))]:
                error = codex_failure({'error': {'codexErrorInfo': {'usageLimitExceeded': {'resets_at': stamp}}}})
                self.assertEqual((error.code, error.retry_after), ('provider_quota', 2700))
            for unsafe in (True, None, -1, 1.2, '4e5', 'never', 10**40):
                exc = codex_failure({'error': {'code': 'insufficient_quota', 'retry_after': unsafe,
                                                'message': 'private retry 5s'}})
                self.assertEqual(exc.retry_after, 0)
                self.assertNotIn('private', repr(exc.__dict__))


class Resume(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = TaskStore(self.root)
        self.enterContext(patch.object(wf.StorageManager, 'check_ready'))
        self.enterContext(patch.object(wf, 'preflight', return_value={'blockers': {}}))
        self.publish = self.enterContext(patch.object(wf.DeliveryPipeline, 'run', return_value={
            'success': True, 'status': 'delivered'}))
        self.invoke = self.enterContext(patch.object(wf.LimitedModelRouter, 'invoke', side_effect=AssertionError))

    def prepare(self, *tasks):
        self.plan = {'tasks': list(tasks)}
        for spec in tasks:
            self.store.add_task(spec)

    def execute(self, *outcomes, **kwargs):
        self.invoke.side_effect = outcomes
        return wf.run_project(self.root, self.plan, 'private-requirement', **kwargs)

    def attempts(self):
        return [(t['status'], t['attempts']) for t in self.store.get_tasks()]

    def test_manual_same_thread_skip_done_and_hold_dependencies(self):
        self.prepare(task('a'), task('b', 'a'), task('c', 'b'))
        before = int(time.time())
        first = self.execute(answer('a'), quota(300))
        self.assertEqual(first['status'], 'quota_waiting')
        self.assertFalse(first['success'])
        self.assertEqual(self.attempts(), [('completed', 1), ('pending', 0), ('pending', 0)])
        self.assertEqual(first['wait']['task_id'], 'b')
        self.assertGreaterEqual(first['wait']['retry_at'], before + 300)
        self.assertEqual(first['wait']['provider'], 'codex')
        self.assertEqual(snapshot(self.root)['wait'], first['wait'])
        self.publish.assert_not_called()
        completed = self.store.get_tasks()[0]
        with self.store.session() as db:
            for table in ('workflow_waits', 'workflow_events', 'lg_writes', 'lg_checkpoints'):
                self.assertNotIn('private-', repr([tuple(r) for r in db.execute('SELECT * FROM ' + table)]))
        last = self.execute(answer('b'), answer('c'), retry_failed=True)
        self.assertTrue(last['success'])
        self.assertEqual(last['thread_id'], first['thread_id'])
        self.assertEqual(self.invoke.call_count, 4)
        self.assertEqual(self.store.get_tasks()[0], completed)
        self.assertEqual(self.attempts(), [('completed', 1)] * 3)
        self.assertNotIn('wait', snapshot(self.root))
        self.publish.assert_called_once()

    def test_automatic_continuation_requires_exact_unchanged_frontier(self):
        self.prepare(task('a'), task('b', 'a'))
        first = self.execute(answer('a'), quota(), control=control)
        thread = first['thread_id']
        with self.assertRaises(RuntimeError):
            self.execute(auto_thread='0'*32, control=control)
        with self.assertRaises(RuntimeError):
            self.execute(auto_thread=thread)
        p = self.root / 'backend/a.py'
        old = p.read_bytes()
        p.write_bytes(b'changed')
        self.assertEqual(self.execute(auto_thread=thread, control=control)['status'], 'integrity_failed')
        p.write_bytes(old)
        with self.store.session() as db:
            db.execute("UPDATE tasks SET attempts=7 WHERE id='b'")
        with self.assertRaisesRegex(RuntimeError, '任务位置'):
            self.execute(auto_thread=thread, control=control)
        with self.store.session() as db:
            db.execute("UPDATE tasks SET attempts=0 WHERE id='b'")
        limited = ProviderFailure('provider_rate', 'openrouter', 429, retry_after=90)
        second = self.execute(limited, auto_thread=thread, control=control)
        self.assertEqual(second['status'], 'rate_waiting')
        self.assertEqual(second['wait']['reason'], 'rate')
        self.assertEqual(self.attempts(), [('completed', 1), ('pending', 0)])
        last = self.execute(answer('b'), auto_thread=thread, control=control)
        self.assertEqual(last['thread_id'], thread)
        self.assertTrue(last['success'])
        self.assertEqual(self.invoke.call_count, 4)
        with self.assertRaises(RuntimeError):
            self.execute(auto_thread=thread, control=control)
        self.publish.assert_called_once()

    def test_correction_holds_only_unanswered_attempt_without_free_new_retry(self):
        self.prepare(task('a'))
        hold = self.execute('malformed', quota())
        self.assertEqual(hold['status'], 'quota_waiting')
        self.assertEqual(self.attempts(), [('pending', 1)])
        first = self.root / 'logs/tasks/a_1_response.txt'
        self.assertEqual(first.read_text(), 'malformed')
        correction = self.invoke.call_args.args[1]
        self.assertIn('上次输出未通过校验', correction)
        self.assertEqual(self.execute('still malformed')['status'], 'generation_failed')
        self.assertEqual(self.invoke.call_args.args[1], correction)
        self.assertEqual(self.invoke.call_count, 3)
        self.assertEqual(self.attempts(), [('failed', 2)])
        self.assertEqual(first.read_text(), 'malformed')

    def test_cancel_and_pause_win_over_quota(self):
        self.prepare(task('a'))
        for action, expected in [('pause', 'paused'), ('cancel', 'cancelled')]:
            def stop(role, prompt):
                self.assertTrue(request_cli(self.root, action))
                raise quota()
            self.invoke.side_effect = stop
            result = wf.run_project(self.root, self.plan, 'private-requirement')
            self.assertEqual(result['status'], expected)
            self.assertNotIn('wait', result)
            self.assertEqual(self.attempts(), [('pending', 0)])
        self.publish.assert_not_called()

    def test_cli_cancel_wait_without_changing_files(self):
        self.prepare(task('a'))
        self.assertEqual(self.execute(ProviderFailure('provider_balance', 'openrouter', 402))['status'],
                         'quota_waiting')
        self.assertTrue(request_cli(self.root, 'cancel'))
        self.assertEqual(snapshot(self.root)['status'], 'cancelled')
        self.assertNotIn('wait', snapshot(self.root))

    def test_network_one_retry_not_timeout_auth_or_process_failure(self):
        self.prepare(task('a'))
        offline = ProviderFailure('provider_network', 'codex')
        with patch.object(run_control, 'time', wraps=time) as clock:
            clock.sleep.return_value = None
            self.assertEqual(self.execute(offline, offline)['status'], 'generation_failed')
            clock.sleep.assert_called_once_with(1)
        self.assertEqual(self.invoke.call_count, 2)
        for failure in [TimeoutError(), ProviderFailure('provider_auth'), RuntimeError('private')]:
            self.assertEqual(self.execute(failure, retry_failed=True)['status'], 'generation_failed')
        self.assertEqual(self.invoke.call_count, 5)
        self.assertTrue(self.execute(offline, answer('a'), retry_failed=True)['success'])
        self.assertEqual(self.invoke.call_count, 7)

    def test_inflight_success_commits_and_only_interrupted_call_probes(self):
        self.prepare(task('a'), task('b'), task('c'))
        started = threading.Barrier(2)
        parked = threading.Event()
        def invoke(role, prompt):
            started.wait(4)
            if 'backend/b.py' in prompt:
                raise quota()
            if not parked.wait(5):
                raise AssertionError('missing stop signal')
            return answer('a')
        original = run_control.RunJournal.wait_for
        def mark(run, error, key):
            original(run, error, key)
            parked.set()
        self.invoke.side_effect = invoke
        with patch.object(run_control.RunJournal, 'wait_for', mark):
            hold = wf._run_graph(self.root, self.store, self.plan, 'private-requirement',
                                 deliver=True, control=control, max_workers=2)
        self.assertEqual(hold['status'], 'quota_waiting')
        self.assertEqual(self.attempts(), [('completed', 1), ('pending', 0), ('pending', 0)])
        thread = hold['thread_id']
        second = self.execute(quota(), control=control, auto_thread=thread)
        self.assertEqual(second['status'], 'quota_waiting')
        self.assertEqual(self.invoke.call_count, 3)
        self.assertIn('backend/b.py', self.invoke.call_args.args[1])
        self.assertTrue(self.execute(answer('b'), answer('c'), control=control, auto_thread=thread)['success'])
        self.assertEqual(self.invoke.call_count, 5)
        self.assertEqual(self.attempts(), [('completed', 1)] * 3)

    def test_quota_must_not_make_parallel_real_failures_auto_retryable(self):
        self.prepare(task('a'), task('b'))
        started = threading.Barrier(2)
        def invoke(role, prompt):
            started.wait(4)
            if 'backend/b.py' in prompt:
                raise quota()
            raise ProviderFailure('provider_denied', 'codex', 403)
        self.invoke.side_effect = invoke
        fail = wf.run_project(self.root, self.plan, 'private-requirement', control=control)
        self.assertEqual(fail['status'], 'generation_failed')
        self.assertNotIn('wait', fail)
        self.assertEqual(self.attempts(), [('failed', 1), ('pending', 0)])
        self.publish.assert_not_called()

    def test_real_slot_stops_all_queued_requests_before_release(self):
        self.prepare(*(task('task' + str(i)) for i in range(6)))
        pool = model_limiter.ModelPool(dict(model_limiter.load_config(), MODEL_GLOBAL_LIMIT=1))
        supplier = Mock()
        def exhausted(role, prompt):
            deadline = time.monotonic() + 4
            while not pool.snapshot()['global']['queued'] and time.monotonic() < deadline:
                threading.Event().wait(.01)
            self.assertGreater(pool.snapshot()['global']['queued'], 0)
            raise quota()
        supplier.invoke.side_effect = exhausted
        # Restore real admission for this test only, with an in-memory provider.
        self.invoke.side_effect = None
        with patch.object(model_limiter.LimitedModelRouter, 'invoke', _REAL_INVOKE):
            result = wf._run_graph(self.root, self.store, self.plan, 'private-requirement', deliver=True,
                                   router=model_limiter.LimitedModelRouter(supplier, pool=pool), max_workers=4)
        self.assertEqual(result['status'], 'quota_waiting')
        supplier.invoke.assert_called_once()
        self.assertEqual(self.attempts(), [('pending', 0)] * 6)
        self.assertEqual(pool.snapshot()['global']['active'], 0)
        self.assertEqual(pool.snapshot()['global']['queued'], 0)
        self.publish.assert_not_called()


_REAL_INVOKE = model_limiter.LimitedModelRouter.invoke


class WorkerResume(TestCase):
    """Actual jobs DB, Worker, adapter, graph, two tasks. No network, real projects or wall-clock waits."""
    def setUp(self):
        from dashboard.backend.services import job_store
        from dashboard.backend.worker import development
        with patch('signal.signal'):
            from dashboard.backend.worker.main import Worker
        self.cls = Worker
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(development, 'WORKSPACE', self.base))
        self.enterContext(patch.object(wf.StorageManager, 'check_ready'))
        self.enterContext(patch.object(wf, 'preflight', return_value={'blockers': {}}))
        self.publish = self.enterContext(patch.object(wf.DeliveryPipeline, 'run', return_value={
            'success': True, 'status': 'delivered'}))
        self.invoke = self.enterContext(patch.object(wf.LimitedModelRouter, 'invoke',
                                                    side_effect=[answer('a'), quota(), answer('b')]))
        self.time = self.enterContext(patch.object(job_store, 'time', wraps=time))
        self.time.time.return_value = 1800000000
        self.jobs = job_store.JobStore(self.base / 'jobs.db')
        self.id = self.jobs.submit('local', 'private-requirement')['id']
        self.root = self.base / self.id
        self.jobs.claim_next()
        self.jobs.save_plan(self.id, {'tasks': [task('a'), task('b', 'a')]})
        self.assertTrue(self.jobs.approve(self.id))

    def work(self, job):
        worker = self.cls.__new__(self.cls)
        from dashboard.backend.worker.development import DevelopmentAdapter
        worker.store, worker.adapter = self.jobs, DevelopmentAdapter()
        worker.process_job(job)
        return self.jobs.get(self.id)

    def begin(self, auto):
        self.assertTrue(self.jobs.start(self.id, self.jobs.get(self.id)['updated_at'], auto_resume=auto))
        job = self.work(self.jobs.claim_next())
        self.assertEqual(job['status'], 'quota_waiting', job.get('error'))
        self.assertEqual(job['auto_resume'], auto)
        self.assertEqual(job['result']['wait']['task_id'], 'b')
        self.assertEqual(job['result']['thread_id'], snapshot(self.root)['thread'])
        self.assertEqual(self.invoke.call_count, 2)
        self.publish.assert_not_called()
        return job['result']['thread_id']

    def restart(self):
        self.jobs = type(self.jobs)(self.base / 'jobs.db')
        self.assertEqual(self.jobs.recover_interrupted(), 0)

    def check_last(self, thread, job):
        last = self.work(job)
        self.assertEqual(last['status'], 'completed', last.get('error'))
        self.assertEqual(last['result']['thread_id'], thread)
        self.assertFalse(last['auto_resume'])
        self.assertEqual(self.invoke.call_count, 3)
        self.assertEqual([t['attempts'] for t in TaskStore(self.root).get_tasks()], [1, 1])
        self.assertEqual(self.invoke.call_args_list[1], self.invoke.call_args_list[2])
        self.publish.assert_called_once()
        self.assertIsNone(self.jobs.claim_next())

    def test_auto_due_reopen_and_single_claim(self):
        thread = self.begin(True)
        self.restart()
        self.assertEqual(self.jobs.get(self.id)['resume_at'], 1800000900)
        self.time.time.return_value = 1800000899
        self.assertIsNone(self.jobs.claim_next())
        self.time.time.return_value = 1800000900
        claimed = self.jobs.claim_next()
        self.assertIsNone(self.jobs.claim_next())
        self.assertEqual(claimed['auto_thread'], thread)
        self.check_last(thread, claimed)

    def test_manual_explicit_start_required(self):
        thread = self.begin(False)
        self.restart()
        self.time.time.return_value += 90000
        self.assertIsNone(self.jobs.claim_next())
        self.assertTrue(self.jobs.resume(self.id))
        self.assertIsNone(self.jobs.claim_next())
        self.assertTrue(self.jobs.start(self.id, self.jobs.get(self.id)['updated_at']))
        self.check_last(thread, self.jobs.claim_next())

    def test_manual_resume_with_missing_database_cannot_start_over(self):
        self.begin(False)
        db = self.root / 'tasks.db'
        db.rename(self.root / 'original.db')
        self.assertTrue(self.jobs.resume(self.id))
        self.assertTrue(self.jobs.start(self.id, self.jobs.get(self.id)['updated_at']))
        self.assertEqual(self.work(self.jobs.claim_next())['status'], 'failed')
        self.assertFalse(db.exists())
        self.assertEqual(self.invoke.call_count, 2)
        self.publish.assert_not_called()

    def test_lost_task_database_must_not_implicitly_reinitialize(self):
        self.begin(True)
        self.time.time.return_value += 900
        db = self.root / 'tasks.db'
        db.rename(self.root / 'saved.db')
        self.assertEqual(self.work(self.jobs.claim_next())['status'], 'failed')
        self.assertFalse(db.exists())
        self.assertEqual(self.invoke.call_count, 2)
        self.publish.assert_not_called()
