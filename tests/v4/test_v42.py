"""LangGraph V4.2 cross-process recovery and control checks. No production resources."""
import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from core.v4.graph_checkpoint import ProjectSaver
from core.v4.run_control import RunJournal, StopWorkflow, observe, request_cli, snapshot
from core.v4.repair_engine import RepairEngine
from core.v4.task_store import TaskStore
from dashboard.backend.services.job_store import JobStore
from dashboard.backend.worker import development
from workflows import dev_workflow_v4 as wf


def item(name, role, path, *parents):
    return {'id': name, 'role': role, 'title': name, 'description': 'private-fixture-description',
            'dependencies': list(parents), 'deliverables': [path]}


API = item('api', 'backend', 'backend/main.py')
QA = item('qa', 'tester', 'tests/test_api.py', 'api')
PLAN = {'tasks': [API, QA]}


def answer(current):
    return json.dumps({'summary': 'private-model-summary', 'files': [
        {'path': current['deliverables'][0], 'content': '# private-generated-content\n'}]})


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.base / 'workspace'
        self.root.mkdir()
        self.enterContext(patch.object(development, 'WORKSPACE', self.root))
        self.enterContext(patch.object(wf.StorageManager, 'check_ready'))
        self.enterContext(patch.object(wf, 'preflight', return_value={'blockers': {}}))
        self.deliver = self.enterContext(patch.object(wf.DeliveryPipeline, 'run', return_value={
            'success': True, 'status': 'delivered'}))
        self.invoke = self.enterContext(patch.object(wf.LimitedModelRouter, 'invoke', side_effect=AssertionError))
        self.jobs = JobStore(self.base / 'jobs.db')

    def prepare(self, plan=PLAN):
        store = TaskStore(self.root)
        for current in plan['tasks']:
            store.add_task(current)
        return store

    def approved(self):
        job = self.jobs.submit('test', 'private-requirement')
        self.jobs.claim_next()
        self.jobs.save_plan(job['id'], PLAN)
        self.assertTrue(self.jobs.approve(job['id']))
        self.assertIsNone(self.jobs.claim_next())
        self.assertTrue(self.jobs.start(job['id'], self.jobs.get(job['id'])['updated_at']))
        return self.jobs.claim_next()

    def worker(self, job):
        adapter = development.DevelopmentAdapter()
        root = adapter.initialize_project(job)
        ident = job['id']
        self.jobs.attach_project(ident, root.name)
        result = adapter.execute(job, root, control=lambda stage: self.jobs.set_stage(ident, stage))
        self.jobs.finish(ident, result['success'], result)
        return root, result

    def test_fast_successor_releases_slow_sibling_without_level_barrier(self):
        slow = item('slow', 'designer', 'design/notes.md')
        plan = {'tasks': [slow, QA, API]}
        store = self.prepare(plan)
        started, child = threading.Event(), threading.Event()
        order = []
        def invoke(role, prompt):
            if role == 'designer':
                started.set()
                if not child.wait(5):
                    raise AssertionError('slow branch blocked the ready successor')
                order.append('slow-end')
                return answer(slow)
            if role == 'backend':
                if not started.wait(3):
                    raise AssertionError('not parallel')
                order.append('fast-end')
                return answer(API)
            order.append('child-start')
            child.set()
            return answer(QA)
        self.invoke.side_effect = invoke
        self.assertTrue(wf.run_workflow(self.root, store, plan, 'demo', max_workers=2))
        self.assertEqual(order, ['fast-end', 'child-start', 'slow-end'])

    def test_one_slot_never_deadlocks(self):
        store = self.prepare()
        self.invoke.side_effect = [answer(API), answer(QA)]
        self.assertTrue(wf.run_workflow(self.root, store, PLAN, 'demo', max_workers=1))
        self.assertEqual(self.invoke.call_count, 2)

    def test_worker_pause_native_interrupt_and_resume(self):
        job = self.approved()
        ident = job['id']
        root = self.root / ident
        def invoke(role, prompt):
            if role == 'backend':
                progress = snapshot(root)
                self.assertEqual(progress['nodes'][0]['status'], 'running')
                self.assertTrue(self.jobs.pause(ident))
                self.assertFalse(self.jobs.resume(ident))
                self.assertEqual(self.jobs.get(ident)['status'], 'pause_requested')
                self.assertIsNone(self.jobs.claim_next())
                self.assertFalse(request_cli(root, 'cancel'))
                return answer(API)
            return answer(QA)
        self.invoke.side_effect = invoke
        _, paused = self.worker(job)
        self.assertEqual(paused['status'], 'paused')
        self.assertEqual(self.jobs.get(ident)['status'], 'paused')
        self.assertEqual(self.invoke.call_count, 1)
        self.deliver.assert_not_called()
        info = snapshot(root)
        self.assertEqual((info['completed'], info['total']), (1, 2))
        self.assertEqual(info['thread'], paused['thread_id'])
        store = TaskStore(root)
        cfg = {'configurable': {'thread_id': info['thread']}}
        saver = ProjectSaver(store)
        cp = saver.get_tuple(cfg)
        self.assertIn('__interrupt__', [name for _, name, _ in cp.pending_writes])
        with store.session() as db:
            for table in ['lg_checkpoints', 'lg_writes', 'workflow_events']:
                for row in db.execute('SELECT * FROM ' + table):
                    self.assertNotIn('private-', repr(tuple(row)))
        self.assertTrue(self.jobs.resume(ident))
        self.assertIsNone(self.jobs.claim_next())
        self.assertTrue(self.jobs.start(ident, self.jobs.get(ident)['updated_at']))
        self.assertFalse(self.jobs.resume(ident))
        _, resumed = self.worker(self.jobs.claim_next())
        self.assertTrue(resumed['success'])
        self.assertEqual(resumed['thread_id'], info['thread'])
        self.assertEqual(self.invoke.call_count, 2)
        self.deliver.assert_called_once()
        self.assertGreater(len(list(saver.list(cfg))), len(info['checkpoints']))
        self.assertEqual(snapshot(root)['completed'], 2)
        self.assertEqual(self.jobs.get(ident)['status'], 'completed')

    def test_worker_cancel_overrides_pending_pause(self):
        job = self.approved()
        def cancel(role, prompt):
            self.assertTrue(self.jobs.pause(job['id']))
            self.assertTrue(self.jobs.cancel(job['id']))
            self.assertEqual(self.jobs.set_stage(job['id'], 'testing'), 'cancel')
            return answer(API)
        self.invoke.side_effect = cancel
        root, result = self.worker(job)
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(self.jobs.get(job['id'])['status'], 'cancelled')
        self.assertTrue((root / 'backend/main.py').exists())
        self.assertFalse((root / 'tests/test_api.py').exists())
        self.assertFalse(self.jobs.resume(job['id']))
        self.deliver.assert_not_called()

    def test_worker_process_job_handles_pause_then_resume(self):
        with patch('signal.signal'):
            from dashboard.backend.worker import main as worker_module
        with patch.object(worker_module, 'JobStore', return_value=self.jobs):
            worker = worker_module.Worker()
        job = self.approved()
        def reply(role, prompt):
            if role == 'backend':
                self.jobs.pause(job['id'])
                return answer(API)
            return answer(QA)
        self.invoke.side_effect = reply
        worker.process_job(job)
        self.assertEqual(self.jobs.get(job['id'])['status'], 'paused')
        self.assertTrue(self.jobs.resume(job['id']))
        self.assertIsNone(self.jobs.claim_next())
        self.assertTrue(self.jobs.start(job['id'], self.jobs.get(job['id'])['updated_at']))
        worker.process_job(self.jobs.claim_next())
        self.assertEqual(self.jobs.get(job['id'])['status'], 'completed')
        self.assertEqual(self.invoke.call_count, 2)
        self.deliver.assert_called_once()

    def test_worker_cancel_before_planning_skips_manager(self):
        with patch('signal.signal'):
            from dashboard.backend.worker import main as worker_module
        with patch.object(worker_module, 'JobStore', return_value=self.jobs):
            worker = worker_module.Worker()
        job = self.jobs.submit('cancel', 'before planning')
        active = self.jobs.claim_next()
        self.assertTrue(self.jobs.cancel(job['id']))
        with patch.object(worker.adapter, 'plan') as planner:
            worker.process_job(active)
            planner.assert_not_called()
        self.assertEqual(self.jobs.get(job['id'])['status'], 'cancelled')

    def test_cancel_planning_does_not_bypass_approval(self):
        ident = self.jobs.submit('planning', 'request')['id']
        self.jobs.claim_next()
        self.assertFalse(self.jobs.pause(ident))
        self.assertTrue(self.jobs.cancel(ident))
        self.jobs.save_plan(ident, PLAN)
        self.assertEqual(self.jobs.get(ident)['status'], 'cancelled')
        self.assertIsNone(self.jobs.get(ident)['plan'])
        self.assertFalse(self.jobs.approve(ident))
        self.assertFalse(self.jobs.resume(ident))

    def test_delivery_seals_controls_and_interrupted_requests_survive(self):
        job = self.approved()
        self.assertTrue(self.jobs.pause(job['id']))
        self.jobs.recover_interrupted()
        self.assertEqual(self.jobs.get(job['id'])['status'], 'paused')
        self.assertTrue(self.jobs.resume(job['id']))
        self.assertIsNone(self.jobs.claim_next())
        self.assertTrue(self.jobs.start(job['id'], self.jobs.get(job['id'])['updated_at']))
        self.jobs.claim_next()
        self.jobs.set_stage(job['id'], 'delivering')
        self.assertFalse(self.jobs.cancel(job['id']))
        self.assertFalse(self.jobs.pause(job['id']))
        self.jobs.finish(job['id'], True)
        job = self.approved()
        self.jobs.cancel(job['id'])
        self.jobs.recover_interrupted()
        self.assertEqual(self.jobs.get(job['id'])['status'], 'cancelled')

    def test_pause_in_repair_rolls_back_before_interrupt(self):
        store = self.prepare()
        root = self.root
        (root / 'backend').mkdir()
        path = root / 'backend/main.py'
        path.write_text('value=1')
        quality, router = Mock(), Mock()
        (root/'docs').mkdir()
        (root/'docs/project_v3.json').write_text(json.dumps(PLAN))
        failure = {'status': 'failed', 'relative_path': 'backend',
                   'diagnosis': {'repairable': True, 'error_type':'undefined_symbol', 'language': 'python',
                                 'locations': [{'file': '/workspace/backend/main.py', 'line':1}]}}
        quality.run.side_effect = [{'status': 'test_failed', 'success': False, 'tests': {'modules': [failure]}},
                                   {'status': 'passed', 'success': True}]
        router.invoke.return_value = json.dumps({'files': [{'path': 'backend/main.py', 'content': 'value=2'}]})
        def control(stage):
            if stage == 'delivering':
                return 'pause'
        journal = RunJournal(store, PLAN, '', control, reviewed={}, new_release=False)
        with patch('core.v4.repair_engine.ARCHIVE_LOG_DIR', self.base / 'logs'), observe(journal):
            with self.assertRaises(StopWorkflow):
                RepairEngine(router, quality).run(root)
        self.assertEqual(path.read_text(), 'value=1')
        router.invoke.assert_called_once()
        self.assertEqual(json.loads(router.invoke.call_args.args[1])['task_id'], 'api')
        self.assertEqual(quality.run.call_count, 2)

    def subprocess_run(self, action):
        code = '''
import json, os, sys
from pathlib import Path
from unittest.mock import patch
from workflows import dev_workflow_v4 as wf
from core.v4.run_control import request_cli
root, action, plan = Path(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3])
def generate(role, prompt):
    if role=='backend' and action=='pause':
        assert request_cli(root, 'pause')
    if role=='tester' and action=='quota':
        from providers.failures import ProviderFailure
        raise ProviderFailure('provider_quota', 'codex', 429)
    if role=='tester' and action=='crash':
        os._exit(37)  # This disposable child only, after task 1 committed.
    path=next(t for t in plan['tasks'] if t['role']==role)['deliverables'][0]
    return json.dumps({'files':[{'path':path,'content':'# offline fixture'}]})
with patch.object(wf.StorageManager,'check_ready'),patch.object(wf,'preflight',return_value={'blockers':{}}),patch.object(wf.LimitedModelRouter,'invoke',side_effect=generate),patch.object(wf.DeliveryPipeline,'run',return_value={'success':True,'status':'delivered'}):
    result = wf.run_project(root,plan,'test')
    print(json.dumps(result))
'''
        result = subprocess.run([sys.executable, '-B', '-c', code, str(self.root), action, json.dumps(PLAN)],
                                capture_output=True, text=True, timeout=25,
                                env={**os.environ, 'LANGSMITH_TRACING': 'false', 'LANGCHAIN_TRACING_V2': 'false'})
        if action == 'crash':
            self.assertEqual(result.returncode, 37, result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.strip().splitlines()[-1])

    def test_separate_process_resume_and_tamper_guard(self):
        store = self.prepare()
        first = self.subprocess_run('pause')
        self.assertEqual(first['status'], 'paused')
        path = self.root / 'backend/main.py'
        original = path.read_bytes()
        path.write_text('changed')
        self.assertEqual(wf.run_project(self.root, PLAN, 'test')['status'], 'integrity_failed')
        path.write_bytes(original)
        with self.assertRaisesRegex(RuntimeError, '检查点'):
            wf.run_project(self.root, PLAN, 'different requirement')
        last = self.subprocess_run('resume')
        self.assertEqual(first['thread_id'], last['thread_id'])
        self.assertTrue(last['success'])
        self.assertEqual([t['attempts'] for t in store.get_tasks()], [1, 1])

    def test_quota_checkpoint_survives_process_exit_and_no_cli_auto_start(self):
        store = self.prepare()
        first = self.subprocess_run('quota')
        self.assertEqual(first['status'], 'quota_waiting')
        self.assertEqual(first['wait']['task_id'], 'qa')
        self.assertEqual([t['attempts'] for t in store.get_tasks()], [1, 0])
        previous = store.get_tasks()[0]
        self.assertEqual(snapshot(self.root)['wait'], first['wait'])
        resumed = self.subprocess_run('resume')
        self.assertEqual(resumed['thread_id'], first['thread_id'])
        self.assertTrue(resumed['success'])
        self.assertEqual(previous, store.get_tasks()[0])
        self.assertEqual([t['attempts'] for t in store.get_tasks()], [1, 1])

    def test_abrupt_child_exit_reconciles_tasks_not_positional_futures(self):
        store = self.prepare()
        self.subprocess_run('crash')
        thread = snapshot(self.root)['thread']
        self.assertEqual(store.summary(), {'completed': 1, 'running': 1})
        last = self.subprocess_run('resume')
        self.assertTrue(last['success'])
        self.assertEqual(thread, last['thread_id'])
        self.assertEqual([t['attempts'] for t in store.get_tasks()], [1, 2])
        self.assertEqual(store.database_status()['integrity'], 'ok')

    def test_legacy_read_only_snapshot_and_symlink_guard(self):
        self.prepare()
        self.assertIsNone(snapshot(self.root))
        self.assertFalse(request_cli(self.root, 'pause'))
        other = self.base / 'other'
        other.mkdir()
        (other / 'tasks.db').symlink_to(self.root / 'tasks.db')
        self.assertIsNone(snapshot(other))
        self.assertFalse(request_cli(other, 'cancel'))


class ModelQueueControl(unittest.TestCase):
    def test_pause_while_waiting_for_provider_prevents_late_invocation(self):
        from core.v4 import model_limiter as limiter
        with TemporaryDirectory() as d:
            root = Path(d)
            store = TaskStore(root)
            store.add_task(API)
            config = root / 'fixture-model.json'
            config.write_text(json.dumps({'backend': {'provider': 'codex', 'model': 'fixture'}}))
            journal = RunJournal(store, PLAN, 'private', None, reviewed={}, new_release=False)
            # Exercise the real admission queue, not a mocked semaphore. The waiter
            # must honour pause before the active call releases its only slot.
            pool = limiter.ModelPool(dict(limiter.load_config(), MODEL_CODEX_LIMIT=1))
            router, outcome = Mock(), []
            def attempt():
                with observe(journal, 'task:api'):
                    try:
                        wf.TaskExecutor(root, store, limiter.LimitedModelRouter(router, pool=pool), create_only=True).execute(
                            store.get_tasks()[0], PLAN, 'fixture')
                    except StopWorkflow as stop:
                        outcome.append(stop.action)
            with patch.object(limiter, 'MODEL_CONFIG', config), pool.slot('codex'):
                worker = threading.Thread(target=attempt)
                worker.start()
                for _ in range(250):
                    if pool.snapshot()['codex']['queued']:
                        break
                    threading.Event().wait(0.02)
                self.assertEqual(pool.snapshot()['codex']['queued'], 1)
                self.assertTrue(request_cli(root, 'pause'))
                worker.join(5)
                self.assertFalse(worker.is_alive())
                self.assertEqual(pool.snapshot()['codex']['queued'], 0)
            self.assertFalse(worker.is_alive())
            self.assertEqual(outcome, ['pause'])
            router.invoke.assert_not_called()
            self.assertEqual(store.summary(), {'pending': 1})
            self.assertFalse((root / 'backend/main.py').exists())


if __name__ == '__main__':
    unittest.main()
