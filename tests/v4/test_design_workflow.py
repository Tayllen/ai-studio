"""Exercise the production queue and Worker with an isolated DB and a fake model only."""
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from core.v3.context_manager import ContextManager
from core.v4.design_review import APPROVED_FILE, load_approved, tag_plan
from core.v4.task_store import TaskStore
from dashboard.backend.services import designs
from dashboard.backend.services.job_store import JobStore
from dashboard.backend.worker import design, development
from dashboard.backend.worker.main import Worker


DOC = {'summary': 'Simple interface', 'css': '.tile{color:green}', 'screens': [
       {'id': 'home', 'title': '商品', 'html': '<main class="tile"><a href="#details">查看详情</a></main>'},
       {'id': 'details', 'title': '书籍', 'html': '<article>安静的山谷</article>'}]}
PLAN = {'targets': ['web'], 'tasks': [{'id': 'web', 'title': 'frontend', 'description': 'demo',
        'role': 'frontend_web', 'dependencies': [], 'deliverables': ['frontend/web/index.html']}]}


class DesignWorkflow(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = JobStore(self.root / 'jobs.db')
        self.enterContext(patch.object(development, 'WORKSPACE', self.root))
        self.enterContext(patch('core.v4.storage_manager.StorageManager.check_ready'))
        self.router = Mock()
        self.router.invoke.return_value = json.dumps(DOC)
        self.enterContext(patch.object(design, 'LimitedModelRouter', return_value=self.router))
        self.worker = Worker.__new__(Worker)
        self.worker.store = self.store
        self.worker.adapter = development.DevelopmentAdapter()
        self.execution = self.enterContext(patch.object(self.worker.adapter, 'execute', return_value={'success': True, 'status': 'delivered'}))
        self.ident = self.store.submit('one', 'a private requirement')['id']
        self.store.claim_next()
        self.store.save_plan(self.ident, dict(PLAN, design_review={'enabled': False, 'approved': True}))
        self.assertEqual(self.job()['plan']['design_review'], {'enabled': True})
        self.assertFalse(designs.index(self.store))
        self.assertTrue(self.store.approve(self.ident))
        self.assertEqual(self.job()['status'], 'design_queued')

    def start(self):
        job = self.job()
        self.assertEqual(job['status'], 'awaiting_start')
        self.assertIsNone(self.store.claim_next())
        self.assertEqual(self.store.start(self.ident, job['updated_at'])['status'], 'approved')

    def job(self):
        return self.store.get(self.ident)

    def generate(self):
        claimed = self.store.claim_next()
        self.assertEqual(claimed['status'], 'designing')
        self.assertIsNone(self.store.claim_next())
        self.worker.process_job(claimed)
        self.assertEqual(self.job()['status'], 'awaiting_design')
        self.assertIsNone(self.store.claim_next())
        self.assertFalse((self.root / self.ident).exists())
        self.execution.assert_not_called()
        return designs.index(self.store)[0]['versions'][0]

    def act(self, version, **opts):
        return designs.decide(self.store, self.ident, version['version'], version['sha256'], **opts)

    def see(self, version=1):
        return designs.preview(self.store, self.ident, version)

    def test_approved_design_follows_into_development(self):
        first = self.generate()
        self.assertFalse(self.store.approve(self.ident))
        self.assertFalse(self.store.resume(self.ident))
        self.assertFalse(self.store.retry(self.ident))
        with self.assertRaises(designs.ReviewConflict):
            self.act(first)  # Metadata alone is not enough.
        self.see()
        self.act(first, feedback='改为暖色')
        self.router.invoke.return_value = json.dumps(dict(DOC, css='.tile{color:orange}'))
        second = self.generate()
        self.assertEqual([item['version'] for item in designs.index(self.store)[0]['versions']], [2, 1])
        self.assertNotEqual(first['sha256'], second['sha256'])
        self.assertIn('color:green', self.see()['html'])
        self.assertIn('color:orange', self.see(2)['html'])
        role, prompt = self.router.invoke.call_args.args
        self.assertEqual(role, 'designer')
        self.assertIn('改为暖色', prompt)
        self.assertIn('color:green', prompt)
        self.assertIn('a private requirement', prompt)
        with self.assertRaises(designs.ReviewConflict):
            self.act(first)
        self.assertEqual(self.act(second)['status'], 'awaiting_start')
        self.start()
        with self.assertRaises(designs.ReviewConflict):
            self.act(second, feedback='another change')
        self.worker.process_job(self.store.claim_next())
        self.execution.assert_called_once()
        job, directory = self.execution.call_args.args
        self.assertEqual(self.job()['status'], 'completed')
        plan = json.loads((directory / 'docs/project_v3.json').read_text())
        self.assertEqual(plan['design_review']['version'], 2)
        self.assertEqual(plan, job['plan'])
        self.assertNotIn('改为暖色', (directory / APPROVED_FILE).read_text())
        context = ContextManager(directory, TaskStore(directory)).build(PLAN['tasks'][0], plan, 'req')
        self.assertIn('color:orange', context)
        self.assertNotIn('color:green', context)
        (directory / APPROVED_FILE).write_text('{}')
        with self.assertRaises(ValueError):
            load_approved(directory, plan)
        with self.assertRaises(ValueError):
            self.worker.adapter.initialize_project(job)

    def test_large_draft_still_requires_preview_and_approval(self):
        self.router.invoke.return_value = json.dumps(dict(DOC, screens=[
            {'id': 'main', 'title': '示例', 'html': '<div class="long-component-name">x</div>' * 500 + '中'*21000}
        ]), ensure_ascii=False)
        version = self.generate()
        self.router.invoke.assert_called_once()
        with self.assertRaises(designs.ReviewConflict):
            self.act(version)
        self.assertEqual(self.see()['html'].count('中'), 21000)
        self.assertEqual(self.act(version)['status'], 'awaiting_start')
        self.start()
        self.execution.assert_not_called()

    def test_packed_design_revisions_approval_and_development(self):
        from tests.v4.test_design_storage import multipage
        doc = multipage()
        self.router.invoke.return_value = json.dumps(doc, ensure_ascii=False)
        first = self.generate()
        with self.assertRaises(designs.ReviewConflict):
            self.act(first)
        preview = self.see()
        self.assertEqual(len(preview['screens']), 16)
        self.assertGreater(preview['storage']['expanded_bytes'], 96 * 1024)
        self.assertLess(preview['storage']['stored_bytes'], 80 * 1024)
        self.assertNotIn('zlib-json-v1', preview['html'])
        self.assertNotIn('演示', json.dumps(designs.index(self.store), ensure_ascii=False))
        self.act(first, feedback='new revision')
        self.router.invoke.return_value = json.dumps(dict(doc, summary='new'), ensure_ascii=False)
        second = self.generate()
        self.assertEqual(self.router.invoke.call_count, 2)
        prompt = self.router.invoke.call_args.args[1]
        self.assertIn('第 15 屏', prompt)
        self.assertNotIn('zlib-json-v1', prompt)
        self.assertEqual(self.see(1)['html'], preview['html'])
        with self.assertRaises(designs.ReviewConflict):
            self.act(second)
        self.see(2)
        with self.assertRaises(designs.ReviewConflict):
            self.act(first)
        self.assertEqual(self.act(second)['status'], 'awaiting_start')
        self.start()
        self.worker.process_job(self.store.claim_next())
        self.execution.assert_called_once()
        job, directory = self.execution.call_args.args
        approved = directory / APPROVED_FILE
        self.assertLess(approved.stat().st_size, 100 * 1024)
        self.assertEqual(load_approved(directory, job['plan'])['screens'], doc['screens'])
        context = ContextManager(directory, TaskStore(directory)).build(PLAN['tasks'][0], job['plan'], 'req')
        self.assertIn('第 15 屏', context)
        self.assertNotIn('zlib-json-v1', context)
        approved.write_text('{}')
        with self.assertRaises(ValueError):
            load_approved(directory, job['plan'])

    def test_size_error_never_persists_an_invalid_version(self):
        self.router.invoke.return_value = json.dumps(dict(DOC, screens=[
            {'id': 'main', 'title': 'demo', 'html': 'private-draft' + '中'*28000}
        ]), ensure_ascii=False)
        self.worker.process_job(self.store.claim_next())
        self.assertEqual(self.job()['status'], 'failed')
        self.assertIn('80 KiB', self.job()['error'])
        self.assertNotIn('private-draft', self.job()['error'])
        self.assertEqual(designs.index(self.store)[0]['versions'], [])
        self.router.invoke.assert_called_once()
        self.execution.assert_not_called()

    def test_design_does_not_hold_the_worker_or_skip_other_jobs(self):
        self.generate()
        other = self.store.submit('cli', 'backend only')['id']
        self.assertEqual(self.store.claim_next()['id'], other)
        self.store.save_plan(other, {'targets': ['cli'], 'frontend': {}, 'tasks': [],
                                     'design_review': {'enabled': True}})
        self.assertNotIn('design_review', self.store.get(other)['plan'])
        self.assertTrue(self.store.approve(other))
        self.assertIsNone(self.store.claim_next())
        self.assertTrue(self.store.start(other, self.store.get(other)['updated_at']))
        self.assertEqual(self.store.claim_next()['status'], 'developing')
        self.assertTrue(self.store.cancel(self.ident))
        self.assertEqual(self.job()['status'], 'cancelled')

    def test_bad_json_never_approves_on_retry_or_restart(self):
        self.router.invoke.return_value = '{"summary":"private raw text","summary":"repeated"}'
        self.worker.process_job(self.store.claim_next())
        self.assertEqual(self.job()['status'], 'failed')
        self.assertNotIn('private raw text', self.job()['error'])
        self.assertTrue(self.store.retry(self.ident))
        self.assertEqual(self.store.claim_next()['status'], 'designing')
        self.assertEqual(self.store.recover_interrupted(), 1)
        self.assertTrue(self.store.retry(self.ident))
        self.assertEqual(self.job()['status'], 'design_queued')
        self.router.invoke.return_value = json.dumps(DOC)
        self.generate()
        self.assertEqual(self.store.recover_interrupted(), 0)
        self.assertEqual(JobStore(self.store.db_path).get(self.ident)['status'], 'awaiting_design')

    def test_failed_revision_keeps_feedback_and_previous_immutable(self):
        version = self.generate()
        self.see()
        self.act(version, feedback='Only change colors')
        self.router.invoke.return_value = json.dumps(dict(DOC, css='body{color:invalid!}'))
        self.worker.process_job(self.store.claim_next())
        self.assertEqual(self.job()['status'], 'failed')
        self.assertEqual(len(designs.index(self.store)[0]['versions']), 1)
        with self.assertRaises(designs.ReviewConflict):
            self.act(version)
        self.assertTrue(self.store.retry(self.ident))
        self.router.invoke.return_value = '```json\n' + json.dumps(DOC) + '\n```'
        self.assertEqual(self.generate()['version'], 2)
        self.assertIn('Only change colors', self.router.invoke.call_args.args[1])

    def test_cancel_discards_returning_model_result(self):
        self.router.invoke.side_effect = lambda *args: (self.store.cancel(self.ident), json.dumps(DOC))[1]
        self.worker.process_job(self.store.claim_next())
        self.assertEqual(self.job()['status'], 'cancelled')
        self.assertEqual(designs.index(self.store)[0]['versions'], [])
        self.assertFalse(self.store.retry(self.ident))

    def test_concurrent_decisions_allow_only_one_winner(self):
        version = self.generate()
        self.see()
        def attempt(feedback):
            try:
                return self.act(version, feedback=feedback)['status']
            except designs.ReviewConflict:
                return 'lost'
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(attempt, [None, 'try another version']))
        self.assertEqual(results.count('lost'), 1)
        self.assertIn(self.job()['status'], results)

    def test_approval_and_tampering_blocked_at_worker_boundary(self):
        version = self.generate()
        self.see()
        self.act(version)
        self.start()
        with self.store.connect() as conn:
            conn.execute("UPDATE design_versions SET feedback='modified' WHERE job_id=?", (self.ident,))
        self.worker.process_job(self.store.claim_next())
        self.assertEqual(self.job()['status'], 'failed')
        self.execution.assert_not_called()
        self.assertFalse((self.root/self.ident).exists())

    def test_changed_inputs_and_wrong_state_do_not_initialize(self):
        self.generate()
        with self.store.connect() as conn:
            conn.execute("UPDATE jobs SET status='approved',requirement='different' WHERE id=?", (self.ident,))
        self.worker.process_job(self.store.claim_next())
        self.execution.assert_not_called()
        self.assertFalse(self.store.retry(self.ident))
        self.assertFalse((self.root/self.ident).exists())

    def test_resume_after_approval_reuses_exact_version(self):
        version = self.generate()
        self.see()
        self.act(version)
        self.start()
        self.assertTrue(self.store.pause(self.ident))
        self.assertTrue(self.store.resume(self.ident))
        self.start()
        self.assertEqual(self.store.claim_next()['status'], 'developing')
        self.store.recover_interrupted()
        self.assertTrue(self.store.retry(self.ident))
        self.start()
        self.worker.process_job(self.store.claim_next())
        self.assertEqual(self.job()['status'], 'completed')
        self.router.invoke.assert_called_once()

    def test_target_and_role_detection(self):
        for plan in [{'targets': ['H5']}, {'frontend': {'web': 'Vue'}}, {'tasks': [{'role': 'designer'}]},
                     {'tasks': [{'role': 'frontend_admin'}]}, {'targets': 'app'}]:
            self.assertEqual(tag_plan(plan)['design_review'], {'enabled': True})
        for plan in [{'targets': ['cli']}, {'tasks': [{'role': 'backend'}]}]:
            self.assertNotIn('design_review', tag_plan(plan))

    def test_empty_stacks_and_non_list_targets_do_not_override_visual_tasks(self):
        for frontend in (None, ' 无 ', 'None', ' N/A ', {'web': '', 'app': None}, {'admin': [False, {}]}):
            plan = {'targets': ['cli'], 'frontend': frontend, 'tasks': [{'role': 'backend'}]}
            self.assertNotIn('design_review', tag_plan(plan))
        for targets in (None, 1, {'web': False, 'cli': True}):
            self.assertNotIn('design_review', tag_plan({'targets': targets}))
            self.assertIn('design_review', tag_plan(dict(PLAN, targets=targets, frontend='无')))
        self.assertIn('design_review', tag_plan({'targets': {'web': True}}))
        self.assertIn('design_review', tag_plan({'frontend': {'app': None, 'web': 'Vue'}}))

    def test_existing_visual_plan_is_not_retroactively_gated(self):
        ident = self.store.submit('legacy', 'existing project')['id']
        # Simulate a pre-upgrade pending plan without a review marker or review row.
        with self.store.connect() as conn:
            conn.execute("UPDATE jobs SET plan=?,status='awaiting_approval' WHERE id=?", (json.dumps(PLAN), ident))
        reopened = JobStore(self.store.db_path)
        self.assertTrue(reopened.approve(ident))
        self.assertEqual(reopened.get(ident)['status'], 'awaiting_start')
        self.assertTrue(reopened.start(ident, reopened.get(ident)['updated_at']))
        job = reopened.claim_next()
        self.assertEqual((job['id'], job['status']), (ident, 'developing'))
        self.worker.process_job(job)
        self.assertEqual(reopened.get(ident)['status'], 'completed')
        self.assertFalse((self.root / ident / APPROVED_FILE).exists())
        self.router.invoke.assert_not_called()


class DesignGraph(unittest.TestCase):
    def test_real_graph_receives_only_approved_version_and_pins_hash_for_delivery(self):
        from workflows import dev_workflow_v4 as graph
        root = Path(self.enterContext(TemporaryDirectory()))
        store = JobStore(root/'db')
        self.enterContext(patch.object(development, 'WORKSPACE', root))
        self.enterContext(patch('core.v4.storage_manager.StorageManager.check_ready'))
        self.enterContext(patch.object(graph, 'preflight', return_value={'blockers':{}}))
        pipeline = self.enterContext(patch.object(graph, 'DeliveryPipeline'))
        pipeline.return_value.run.return_value = {'success': True, 'status': 'delivered'}
        worker = Worker.__new__(Worker)
        worker.adapter, worker.store = development.DevelopmentAdapter(), store
        ident = store.submit('Graph test', 'approved visual baseline')['id']
        store.claim_next()
        tasks = PLAN['tasks'] + [dict(id='qa',title='qa',description='qa',role='tester',
                                      dependencies=['web'],deliverables=['tests/test_ui.py'])]
        store.save_plan(ident, dict(PLAN, tasks=tasks))
        store.approve(ident)
        calls = []

        def fake(role, prompt):
            calls.append((role,prompt))
            if role == 'designer':
                return json.dumps(dict(DOC, summary='first' if len(calls)==1 else 'approved-B'))
            path, body = {'frontend_web': ('frontend/web/index.html','<h1>Demo</h1>'),
                          'tester': ('tests/test_ui.py','assert True\n')}[role]
            return json.dumps({'files':[dict(path=path, content=body)]})

        self.enterContext(patch('core.v4.model_limiter.LimitedModelRouter.invoke',side_effect=fake))
        for number in (1, 2):
            worker.process_job(store.claim_next())
            self.assertIsNone(store.claim_next())
            view = designs.preview(store, ident, number)
            self.assertFalse((root/ident).exists())
            designs.decide(store, ident, number, view['sha256'], feedback='change title' if number==1 else None)
        self.assertIsNone(store.claim_next())
        self.assertTrue(store.start(ident, store.get(ident)['updated_at']))
        worker.process_job(store.claim_next())
        self.assertEqual(store.get(ident)['status'], 'completed',store.get(ident)['error'])
        self.assertEqual([item[0] for item in calls],['designer','designer','frontend_web','tester'])
        for _,prompt in calls[2:]:
            self.assertIn('approved-B',prompt)
            self.assertNotIn('change title',prompt)
            self.assertNotIn('"summary":"first"',prompt)
        import hashlib
        target = root/ident/APPROVED_FILE
        self.assertEqual(pipeline.call_args.kwargs['expected_outputs'][APPROVED_FILE],
                         hashlib.sha256(target.read_bytes()).hexdigest())
        self.assertEqual(TaskStore(root/ident).summary(),{'completed':2})
        self.assertEqual(json.loads(target.read_text())['version'],2)
