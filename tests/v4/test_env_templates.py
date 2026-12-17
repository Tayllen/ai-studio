"""Offline: no real application, credentials, model, container or network."""
import hashlib
import io
import json
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from agents.manager.planning import ManagerPlanner
from core.v3.context_manager import ContextManager
from core.v3.generation import public_issue
from core.v3.task_executor import TaskExecutor
from core.v3.validator import validate_deliverables, write_if_changed
from core.v4.artifact_manager import ArtifactManager
from core.v4.dependency_manager import UnsafeDeliverable, validate_tasks
from core.v4.file_policy import (MAX_TEMPLATE_BYTES, UnsafeTemplate, safe_source_path,
                                 valid_env_template)
from core.v4.integrity import check_outputs
from core.v4.task_store import TaskStore
from core.v4.workspace_manager import WorkspaceManager
from dashboard.backend.services.release_files import ReleaseFiles, open_release
from dashboard.backend.services.job_store import JobStore
from dashboard.backend.worker import development, main
from workflows.dev_workflow_v4 import run_workflow


NAME = 'backend/.env.example'
BODY = 'DATABASE_URL=\nAPI_KEY=\n'


def task(name=NAME, ident='api', role='backend', dependencies=()):
    return dict(id=ident, role=role, title='Test', description='fixture', dependencies=list(dependencies),
                deliverables=[name])


class TemplateTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.base / 'demo'
        (self.root / 'backend').mkdir(parents=True)
        self.file = self.root / NAME
        self.store = TaskStore(self.root)
        self.workspace = WorkspaceManager()
        self.enterContext(patch('core.v4.storage_manager.StorageManager.check_ready'))
        self.enterContext(patch('core.v4.artifact_manager.ARTIFACT_DIR', self.base / 'artifacts'))
        self.router = Mock()

    def generate(self, tasks, contents):
        for item in tasks:
            self.store.add_task(item)

        def reply(role, prompt):
            item, = [t for t in tasks if t['role'] == role]
            if any(p.endswith('/.env.example') for p in item['deliverables']):
                self.assertIn('API_URL=', prompt)
            return json.dumps({'files': [dict(path=f, content=contents[f]) for f in item['deliverables']]})

        self.router.invoke.side_effect = reply
        return run_workflow(self.root, self.store, {'tasks': tasks}, 'test', router=self.router)

    def test_manager_execution_and_archive_agree_on_paths(self):
        good = ['backend/main.py', NAME, 'backend/app/sub/.env.example', 'backend/说明.md']
        bad = ['.env', '.env.local', '.env.staging', '.ENV.EXAMPLE', '.env.Example',
               '.env.example.bak', '.env.example.', '.env.example/child', '.env.dev/file',
               '.ssh/key', '.aws/credentials', 'id_rsa', 'private.pem', 'control.key', 'x.DB',
               'tasks.db-wal', 'logs/.env.example', 'node_modules/pkg/index.js', 'dist/app.min.js',
               './.env.example', '.env.example ', 'x/../a', '/a', 'file:stream', 'nul.txt', 'x\\a',
               'x\n.py', 'x' * 256, '文' * 86]
        planner = ManagerPlanner()
        for name in good + ['backend/' + path for path in bad] + ['/outside/private', '../foo']:
            with self.subTest(path=name):
                tasks = [task(name)]
                self.assertEqual(safe_source_path(name), name in good)
                for check in (validate_tasks, lambda ts: planner.validate({'tasks': ts})):
                    if name in good:
                        self.assertTrue(check(tasks))
                    else:
                        with self.assertRaises(UnsafeDeliverable):
                            check(tasks)
        self.assertFalse(self.workspace.ignored(self.file))
        self.assertTrue(self.workspace.ignored(self.file, directory=True))
        for first, second in [('A', 'a'), ('A', 'a/page'), ('é', 'e\u0301')]:
            with self.assertRaises(UnsafeDeliverable):
                planner.validate({'tasks': [task('backend/' + first), task('backend/' + second, 'api2')]})

    def test_unsafe_plan_is_rejected_before_save_with_public_diagnosis(self):
        store = JobStore(self.base / 'jobs.db')
        worker = main.Worker.__new__(main.Worker)
        worker.store = store
        worker.adapter = development.DevelopmentAdapter()
        self.enterContext(patch('agents.manager.planning.ROOT', self.base))
        for name in ('config/tech_stacks.json', 'prompts/manager.md'):
            (self.base / name).parent.mkdir()
            (self.base / name).write_text('{}')
        for name in ['backend/.env.production', 'tests/outside.py', '/private/hidden-content', 'backend/../hidden-content',
                     'backend/.env\nhidden-content']:
            job = store.submit('offline', 'fixture')
            plan = {'tasks': [task(name)]}
            with patch('core.v4.acceptance.inventory', return_value={}), \
                    patch('agents.manager.planning.LimitedModelRouter.invoke', return_value=json.dumps(plan)):
                worker.process_job(store.claim_next())
            saved = store.get(job['id'])
            self.assertEqual(saved['status'], 'failed')
            self.assertIsNone(saved['plan'])
            self.assertIsNone(saved['project_id'])
            self.assertFalse((self.base / 'logs/manager_v3_plan.json').exists())
            self.assertIn('任务 api：交付路径不允许', saved['error'])
            self.assertNotIn('hidden-content', saved['error'])
            if name in ('backend/.env.production', 'tests/outside.py'):
                self.assertIn(name, saved['error'])

    def test_exact_grammar_and_size_bound(self):
        for raw in (b'A=', BODY, b'API_URL=\r\n\r\nB_1=\r\n', b'A=' + b'\n' * (MAX_TEMPLATE_BYTES - 2)):
            self.assertTrue(valid_env_template(raw))
        for raw in (None, b'', '\n', b'# secret\nA=', 'A=1', 'A=\nA=', 'A= ', 'A=""',
                    'A=${VALUE}', 'A=$(echo test)', 'A=\x00', 'A=\r', 'export A=', '1NAME=',
                    'A' * 65 + '=', 'A=\n\n #x', 'Ü=', b'A=\n\xff', 'X=' + '\n' * MAX_TEMPLATE_BYTES):
            self.assertFalse(valid_env_template(raw))

    def test_generated_templates_match_hashes_workspace_preview_and_zip(self):
        tasks = [task(), task('frontend/web/.env.example', 'web', 'frontend_web', ['api']),
                 task('frontend/admin/.env.example', 'admin', 'frontend_admin', ['web'])]
        contents = {t['deliverables'][0]: BODY for t in tasks}
        self.assertTrue(self.generate(tasks, contents))
        self.assertEqual(self.router.invoke.call_count, 3)
        hashes = self.workspace.hashes(self.root)
        self.assertEqual(hashes, {name: hashlib.sha256(BODY.encode()).hexdigest() for name in contents})
        self.assertIsNone(check_outputs(self.store, self.store.get_tasks()))
        # Raw secret files not owned by the plan must remain absent from snapshots.
        for n in ('.env', '.env.production', '.ENV.EXAMPLE', 'credentials.json', '.env.example.bak'):
            (self.file.parent / n).write_text('private-fixture')
        self.assertEqual(hashes, self.workspace.hashes(self.root))
        target = self.base / 'copy'
        self.workspace.copy_project(self.root, target)
        self.assertEqual(sorted(p.relative_to(target).as_posix() for p in target.rglob('*') if p.is_file()),
                         sorted(contents))
        # Synthetic quality evidence in a temporary artifact root, not a real build.
        ok = dict(success=True, passed=1)
        report = dict(success=True, status='passed', attempts=0,
                      quality=dict(success=True, status='passed', build=ok, tests=ok))
        manager = ArtifactManager()
        release = manager.deliver(self.root, report)
        data = io.BytesIO()
        with open_release(manager.root, self.root.name, release['release_id']) as fd:
            view = ReleaseFiles(fd, self.root.name, release['release_id'])
            for name in contents:
                self.assertEqual(view.verify(preview='source/' + name), BODY)
            with zipfile.ZipFile(data, 'w') as archive:
                view.verify(archive=archive)
        with zipfile.ZipFile(data) as archive:
            self.assertEqual({n[7:] for n in archive.namelist() if n.startswith('source/')}, set(contents))
            for name in contents:
                self.assertEqual(archive.read('source/' + name), BODY.encode())

    def test_template_with_value_stops_before_any_write_or_correction(self):
        item = task()
        item['deliverables'].insert(0, 'backend/app.py')
        self.assertFalse(self.generate([item], {'backend/app.py': 'pass', NAME: 'KEY=private-fixture'}))
        self.assertEqual(self.router.invoke.call_count, 1)
        self.assertFalse(self.file.exists())
        self.assertFalse((self.file.parent / 'app.py').exists())
        row, = self.store.get_tasks()
        self.assertEqual(public_issue(row['error'])['code'], 'unsafe_template')
        self.assertNotIn('private-fixture', repr(row))
        for log in (self.root / 'logs/tasks').iterdir():
            self.assertNotIn('private-fixture', log.read_text())

    def test_existing_unsafe_template_blocks_executor_before_model_call(self):
        self.store.add_task(task())
        self.file.write_text('KEY=private-fixture')
        executor = TaskExecutor(self.root, self.store, router=self.router)
        self.assertFalse(executor.execute(self.store.get_tasks()[0], {'tasks': [task()]}, 'test'))
        self.router.invoke.assert_not_called()
        self.assertEqual(self.file.read_text(), 'KEY=private-fixture')
        row, = self.store.get_tasks()
        self.assertEqual(public_issue(row['error'])['code'], 'unsafe_template')
        self.assertNotIn('private-fixture', repr(row))

    def test_tampering_cannot_be_reviewed_copied_or_passed_to_dependencies(self):
        self.assertTrue(self.generate([task()], {NAME: BODY}))
        self.file.write_text('KEY=private-fixture')
        rows = self.store.get_tasks()
        for review in (None, {}):
            conflict = check_outputs(self.store, rows, review=review)
            self.assertEqual(conflict['issues'], [dict(task='api', file=NAME, reason='unsafe_template')])
            self.assertFalse(review)
        self.assertFalse(validate_deliverables(self.root, [NAME])[0])
        with self.assertRaises(UnsafeTemplate):
            self.workspace.hashes(self.root)
        with self.assertRaises(UnsafeTemplate):
            self.workspace.copy_project(self.root, self.base / 'copy')
        self.assertFalse((self.base / 'copy' / NAME).exists())
        with self.assertRaises(UnsafeTemplate):
            ContextManager(self.root, self.store).build(task('backend/a.py', 'next', dependencies=['api']), {}, 'test')
        with self.assertRaises(UnsafeTemplate):
            write_if_changed(self.root, NAME, BODY)
        self.assertEqual(self.file.read_text(), 'KEY=private-fixture')
        self.file.write_text('OTHER=\n')
        self.assertEqual(check_outputs(self.store, rows)['issues'][0]['reason'], 'modified')

    def test_links_and_existing_unowned_template_stay_blocked(self):
        self.store.add_task(task())
        rows = self.store.get_tasks()
        elsewhere = self.base / 'outside'
        elsewhere.write_text(BODY)
        self.file.symlink_to(elsewhere)
        self.assertEqual(check_outputs(self.store, rows)['issues'][0]['reason'], 'unsafe_path')
        self.assertNotIn(NAME, self.workspace.hashes(self.root))
        self.file.unlink()
        self.file.hardlink_to(elsewhere)
        with self.assertRaises(UnsafeTemplate):
            self.workspace.hashes(self.root)
        self.assertEqual(check_outputs(self.store, rows)['issues'][0]['reason'], 'unowned_file')
        self.assertEqual(elsewhere.read_text(), BODY)
