"""Opt-in Rootless Docker checks: production images/cache read only, no live model calls."""
import hashlib
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from core.v4.artifact_manager import ArtifactManager
from core.v4.delivery_pipeline import DeliveryPipeline
from core.v4.process_lock import execution_lock
from core.v4.sandbox import DockerSandbox
from core.v4.task_store import TaskStore
from dashboard.backend.services.deliveries import DeliveryCatalog
from dashboard.backend.worker import development
import main_v4


@unittest.skipUnless(os.environ.get('AI_STUDIO_LOCAL_DOCKER') == '1', 'explicit local Docker opt-in required')
class DockerAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(execution_lock())
        self.base = Path(self.enterContext(TemporaryDirectory(prefix='studio41-')))
        self.root = self.base / 'sample'
        self.root.mkdir()
        for module in ('sandbox', 'build_engine', 'test_engine', 'quality_gate', 'diagnostics_engine',
                       'repair_engine', 'delivery_pipeline'):
            self.enterContext(patch(f'core.v4.{module}.ARCHIVE_LOG_DIR', self.base / 'logs'))
        for key, path in {'sandbox.SANDBOX_DIR': 'sandbox', 'image_manager.BASE_DIR': 'images',
                          'artifact_manager.ARTIFACT_DIR': 'artifacts',
                          'package_manager.DEPENDENCY_WORK_DIR': 'deps'}.items():
            self.enterContext(patch(f'core.v4.{key}', self.base / path))
        (self.base / 'projects').mkdir()
        self.enterContext(patch.object(development, 'WORKSPACE', self.base / 'projects'))
        self.live = self.enterContext(patch('providers.model_router.ModelRouter.invoke',
                                          side_effect=AssertionError('live model forbidden')))
        self.calls = self.enterContext(patch('core.v4.model_limiter.LimitedModelRouter.invoke',
                                           side_effect=AssertionError('unexpected repair')))
        self.pulls = self.enterContext(patch('core.v4.image_manager.ImageManager.ensure',
                                           side_effect=AssertionError('image pull forbidden')))

    def tearDown(self):
        self.live.assert_not_called()
        self.calls.assert_not_called()
        self.pulls.assert_not_called()
        docker = DockerSandbox()
        for path in (self.base / 'logs/sandbox').glob('*.json'):
            result = json.loads(path.read_text())
            check = docker.docker(['ps', '-aq', '--filter', f'name=^/{result["container"]}$'])
            self.assertEqual((check.returncode, check.stdout.strip()), (0, ''))

    def put(self, files):
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')

    def run_pipeline(self, expected='delivered'):
        result = DeliveryPipeline().run(self.root)
        messages = []
        for folder in ('build', 'tests'):
            for path in (self.base / 'logs' / folder).glob('*.json'):
                for mod in json.loads(path.read_text())['modules']:
                    if not mod['success']:
                        messages.append((mod['language'], mod['status'], mod.get('error'),
                                         (mod.get('result') or {}).get('stderr', '')[-650:]))
        self.assertEqual(result['status'], expected, (result, messages))
        if expected != 'delivered':
            self.assertFalse(result['success'])
            self.assertFalse(list((self.base / 'artifacts').glob('*/release_*')))
            return
        self.assertTrue(result['success'])
        target = Path(result['delivery']['delivery_path'])
        self.assertTrue(target.is_relative_to(self.base))
        self.assertTrue(ArtifactManager().verify(target))
        self.assertFalse(list((target / 'source').rglob('.studio-deps')))
        self.assertFalse((target / 'source/.env').exists())
        self.assertFalse((target / 'source/tasks.db').exists())
        self.assertFalse((target / 'source/.v3.lock').exists())
        return target

    def test_recovered_envelope_empty_package_and_reuse(self):
        # Synthetic model text, not a real user's workspace or model log.
        tasks = [dict(id='lib', title='source', role='backend', description='source', dependencies=[],
                      deliverables=['backend/main.py', 'backend/__init__.py']),
                 dict(id='qa', title='test', role='tester', description='test', dependencies=['lib'],
                      deliverables=['tests/test_main.py', 'tests/__init__.py'])]
        job = dict(id='job_0000000000000420', project_id=None, plan={'tasks': tasks}, requirement='test')
        adapter = development.DevelopmentAdapter()
        self.root = adapter.initialize_project(job)
        program = ('import unittest\nfrom backend.main import fee\n'
                   'class Check(unittest.TestCase):\n'
                   '    def test_lower(self): self.assertEqual(fee(9899), 800)\n'
                   '    def test_equal(self): self.assertEqual(fee(9900), 0)\n'
                   '    def test_upper(self): self.assertEqual(fee(9999), 0)\n')
        api = json.dumps({'files': [{'path': 'backend/main.py', 'content':
                                     'def fee(cents): return 0 if cents >= 9900 else 800\n'},
                                    {'path': 'backend/__init__.py', 'content': ''}]})
        qa = json.dumps({'files': [{'path': 'tests/test_main.py', 'content': json.dumps(program)[1:-1]},
                                   {'path': 'tests/__init__.py', 'content': ''}]})
        qa = qa.replace('}, {', ', "  "}, {', 1)
        with patch('core.v4.model_limiter.LimitedModelRouter.invoke', side_effect=[api, qa]) as stub:
            result = adapter.execute(job, self.root)
            self.assertTrue(result['success'], result.get('status'))
            destination = Path(result['delivery']['delivery_path'])
            self.assertTrue(destination.is_relative_to(self.base))
            self.assertTrue(ArtifactManager().verify(destination))
            catalog = DeliveryCatalog(artifacts=self.base / 'artifacts', workspace=self.base / 'projects',
                                      jobs=self.base / 'no-jobs.db', logs=self.base / 'logs')
            detail = catalog.detail(self.root.name, destination.name)
            self.assertEqual(detail['integrity'], 'verified')
            self.assertEqual(detail['issues'], [])
            self.assertEqual(detail['test_count'], 3)
            self.assertTrue(detail['thread_id'])
            self.assertEqual(detail['thread_id'], result['thread_id'])
            self.assertEqual(detail['manifest_sha256'], hashlib.sha256((destination / 'manifest.json').read_bytes()).hexdigest())
            self.assertEqual((destination / 'source/tests/test_main.py').read_text(), program)
            self.assertEqual((destination / 'source/tests/__init__.py').read_bytes(), b'')
            self.assertEqual((destination / 'source/backend/__init__.py').read_bytes(), b'')
            reports = list((self.base / 'logs/tests').glob('*.json'))
            self.assertEqual(len(reports), 1)
            self.assertEqual(json.loads(reports[0].read_text())['modules'][0]['test_count'], 3)
            self.assertTrue(adapter.execute(job, self.root)['success'])
            self.assertEqual(stub.call_count, 2)
            self.assertEqual(len(list((self.base / 'logs/tests').glob('*.json'))), 1)

    def test_python_wheels_graph_worker_cli_and_release(self):
        files = {'backend/requirements.txt': 'requests==2.32.5\n',
                 'backend/main.py': 'import requests\ndef version(): return requests.__version__\n',
                 'tests/test_main.py': 'import unittest\nfrom backend.main import version\n'
                    'class Check(unittest.TestCase):\n def test_version(self): self.assertEqual(version(), "2.32.5")\n'}
        tasks = [dict(id='api', title='api', description='demo', role='backend', dependencies=[],
                      deliverables=['backend/main.py', 'backend/requirements.txt']),
                 dict(id='qa', title='qa', description='demo', role='tester', dependencies=['api'],
                      deliverables=['tests/test_main.py'])]
        job = {'id': 'job_0123456789abcdef', 'plan': {'tasks': tasks}, 'requirement': 'offline wheel check',
               'project_id': None}
        adapter = development.DevelopmentAdapter()
        self.root = adapter.initialize_project(job)
        self.put({'.env': 'IGNORE_ME=1'})
        def fixture(role, prompt):
            paths = next(t['deliverables'] for t in tasks if t['role'] == role)
            return json.dumps({'files': [{'path': name, 'content': files[name]} for name in paths]})
        with patch('core.v4.model_limiter.LimitedModelRouter.invoke', side_effect=fixture) as local:
            first = adapter.execute(job, self.root, lambda stage: None)
            self.assertTrue(first['success'], first)
            self.assertEqual(local.call_count, 2)
        self.assertEqual(TaskStore(self.root).summary(), {'completed': 2})
        self.assertTrue(main_v4.execute_project(self.root))
        self.assertEqual(len(list((self.base / 'logs/quality').glob('*.json'))), 1)
        target = self.run_pipeline()
        self.assertEqual(target.name, first['delivery']['release_id'])
        self.assertTrue(main_v4.execute_project(self.root, new_release=True))
        self.assertEqual(len(list(target.parent.glob('release_*'))), 2)
        self.assertEqual(len(list((self.base / 'logs/quality').glob('*.json'))), 2)
        (target / 'source/backend/main.py').write_text('modified')
        with self.assertRaises(RuntimeError):
            ArtifactManager().verify(target)
        self.assertEqual(DeliveryPipeline().run(self.root)['status'], 'pipeline_failed')

    def test_real_failure_fixture_repair_rebase_and_resume(self):
        tasks = [dict(id='api', title='api', description='demo', role='backend', dependencies=[],
                      deliverables=['backend/main.py']),
                 dict(id='qa', title='qa', description='demo', role='tester', dependencies=['api'],
                      deliverables=['tests/test_main.py'])]
        job = {'id': 'job_0123456789abcdef', 'plan': {'tasks': tasks}, 'requirement': 'offline repair',
               'project_id': None}
        adapter = development.DevelopmentAdapter()
        self.root = adapter.initialize_project(job)
        def message(name, content):
            return json.dumps({'files': [{'path': name, 'content': content}]})
        # A real source frame, not just a test expectation, is required for automatic repair.
        fixed = 'def get_value(): return 42\n'
        responses = [message('backend/main.py', 'def get_value(): return missing_value\n'),
                     message('tests/test_main.py', 'import unittest\nfrom backend.main import get_value\n'
                             'class API(unittest.TestCase):\n def test_value(self): self.assertEqual(get_value(), 42)\n'),
                     message('backend/main.py', fixed)]
        with patch('core.v4.model_limiter.LimitedModelRouter.invoke', side_effect=responses) as local:
            first = adapter.execute(job, self.root, lambda stage: None)
            self.assertEqual(first.get('repair_status'), 'repaired', first)
            self.assertTrue(first['success'], first)
            self.assertEqual(local.call_count, 3)
        self.assertEqual(first['routing']['task_id'], 'api')
        self.assertEqual(local.call_args.args[0], 'backend')
        self.assertEqual(json.loads(local.call_args.args[1])['allowed_files'], ['backend/main.py'])
        task = next(t for t in TaskStore(self.root).get_tasks() if t['id'] == 'api')
        digest = json.loads(task['result'])['deliverable_sha256']['backend/main.py']
        self.assertEqual(digest, hashlib.sha256(fixed.encode()).hexdigest())
        with patch('workflows.dev_workflow_v4.preflight', return_value={'blockers': {'python': 'missing'}}):
            resumed = adapter.execute(job, self.root, lambda stage: None)
        self.assertTrue(resumed['reused'])
        self.assertEqual(first['delivery']['release_id'], resumed['delivery']['release_id'])
        self.assertEqual(len(list((self.base / 'logs/quality').glob('*.json'))), 2)

    def test_quota_in_repair_never_reissues_generation_or_delivers_partial_work(self):
        from providers.failures import ProviderFailure
        from core.v4.run_control import snapshot
        tasks = [dict(id='api', title='api', description='demo', role='backend', dependencies=[],
                      deliverables=['backend/main.py']),
                 dict(id='qa', title='qa', description='demo', role='tester', dependencies=['api'],
                      deliverables=['tests/test_main.py'])]
        job = dict(id='job_0123456789abcdea', project_id=None, plan={'tasks': tasks}, requirement='offline repair')
        adapter = development.DevelopmentAdapter()
        root = adapter.initialize_project(job)
        def message(path, content):
            return json.dumps({'files': [dict(path=path, content=content)]})
        original = 'def value(): return missing_value\n'
        fixed = 'def value(): return 42\n'
        responses = [message('backend/main.py', original),
                     message('tests/test_main.py', 'import unittest\nfrom backend.main import value\n'
                             'class API(unittest.TestCase):\n def test_value(self): self.assertEqual(value(), 42)\n'),
                     message('backend/main.py', 'def value(): return second_missing_value\n'),
                     ProviderFailure('provider_quota', 'codex', 429), message('backend/main.py', fixed)]
        with patch('core.v4.model_limiter.LimitedModelRouter.invoke', side_effect=responses) as local:
            waiting = adapter.execute(job, root, control=lambda stage: None)
            self.assertEqual(waiting['status'], 'quota_waiting', waiting)
            self.assertFalse(waiting['success'])
            self.assertEqual(snapshot(root)['stage'], 'repairing')
            self.assertEqual(snapshot(root)['completed'], 2)
            self.assertEqual((root / 'backend/main.py').read_text(), original)
            self.assertFalse(list((self.base / 'artifacts').glob('*/release_*')))
            job.update(project_id=root.name, auto_thread=waiting['thread_id'])
            self.assertEqual(adapter.initialize_project(job), root)
            done = adapter.execute(job, root, control=lambda stage: None)
            self.assertTrue(done['success'], done)
            self.assertEqual(done['thread_id'], waiting['thread_id'])
            self.assertEqual(local.call_count, 5)
            self.assertEqual(local.call_args_list[3], local.call_args_list[4])
            self.assertIn('second_missing_value', local.call_args_list[4].args[1])
            self.assertEqual([call.args[0] for call in local.call_args_list],
                             ['backend', 'tester', 'backend', 'backend', 'backend'])
            self.assertEqual([r['attempts'] for r in TaskStore(root).get_tasks()], [1, 1])
            self.assertEqual((root / 'backend/main.py').read_text(), fixed)
            with TaskStore(root).session() as db:
                self.assertFalse(db.execute('SELECT 1 FROM workflow_repair_drafts').fetchone())
            self.assertNotIn('second_missing_value', repr(snapshot(root)))
            self.assertEqual(len(list((self.base / 'artifacts').glob('*/release_*'))), 1)
            self.assertTrue(ArtifactManager().verify(Path(done['delivery']['delivery_path'])))

    def test_assertion_only_routes_to_tester_without_source_change(self):
        tasks = [dict(id='api', title='api', description='demo', role='backend', dependencies=[],
                      deliverables=['backend/main.py']),
                 dict(id='qa', title='qa', description='demo', role='tester', dependencies=['api'],
                      deliverables=['tests/test_main.py'])]
        job = dict(id='job_0123456789abcdef', plan={'tasks':tasks}, requirement='offline assertion', project_id=None)
        adapter = development.DevelopmentAdapter()
        self.root = adapter.initialize_project(job)
        files = {'backend/main.py':'value=0\n', 'tests/test_main.py':'import unittest\nfrom backend.main import value\n'
                 'class API(unittest.TestCase):\n def test_value(self): self.assertEqual(value, 42)\n'}
        answers = [json.dumps({'files':[{'path':name,'content':body}]}) for name, body in files.items()]
        with patch('core.v4.model_limiter.LimitedModelRouter.invoke', side_effect=answers) as local:
            result = adapter.execute(job, self.root, lambda stage: None)
        self.assertFalse(result['success'])
        self.assertEqual(local.call_count, 2)  # generation only
        self.assertEqual(result['routing']['task_id'], 'qa')
        self.assertEqual(result['routing']['kind'], 'test')
        self.assertFalse(result['routing']['automatic'])
        for name, data in files.items():
            self.assertEqual((self.root/name).read_text(), data)
        self.assertFalse(list((self.base/'artifacts').glob('*/release_*')))

    def test_staged_worker_real_base_wait_and_unproven_terminal_never_released(self):
        from core.v4 import receipts
        from dashboard.backend.services.job_store import JobStore
        from dashboard.backend.services import designs
        with patch('signal.signal'):
            from dashboard.backend.worker.main import Worker

        def item(key, role, files, *deps):
            return dict(id=key, title=key, description='fixture', role=role,
                        dependencies=list(deps), deliverables=list(files))

        code = {
            'api': {'backend/main.py': 'def total(): return 42\n'},
            'qa': {'tests/backend/test_total.py': 'import unittest\nfrom backend.main import total\n'
                   'class Check(unittest.TestCase):\n    def test_total(self): self.assertEqual(total(),42)\n'},
            'wx': {'frontend/h5/miniprogram/app.json': '{"pages":["home"]}',
                   'frontend/h5/miniprogram/project.config.json': '{"projectname":"fixture"}'},
            'end': {'tests/e2e/test_terminal.py': 'import unittest\nclass End(unittest.TestCase):\n'
                    '    def test_fixture(self): self.assertTrue(True)\n'},
        }
        plan = dict(tasks=[item('end','tester',code['end'],'qa','wx'),
                           item('wx','frontend_h5',code['wx'],'api'),
                           item('qa','tester',code['qa'],'api'), item('api','backend',code['api'])])
        self.enterContext(patch.object(receipts, 'STORE', self.base / 'trust'))
        jobs = JobStore(self.base/'jobs.db')
        worker = Worker.__new__(Worker)
        worker.store, worker.adapter = jobs, development.DevelopmentAdapter()
        jid = jobs.submit('offline fixture', 'synthetic web and terminal')['id']
        jobs.claim_next()
        jobs.save_plan(jid, plan)
        self.assertTrue(jobs.approve(jid))
        request = designs.generation_input(jobs, jobs.claim_next())
        designs.publish(jobs, jid, request, dict(summary='fixture', css='', screens=[
            dict(id='home', title='home', html='<main>Fixture</main>')]))
        designs.decide(jobs, jid, 1, designs.preview(jobs, jid, 1)['sha256'])
        root = self.base / 'projects' / jid
        issued = []

        def reply(role, prompt):
            current, = [t for t in TaskStore(root).get_tasks() if t['status'] == 'running']
            issued.append(current['id'])
            return json.dumps(dict(files=[dict(path=name,content=text)
                                          for name,text in code[current['id']].items()]))

        def start():
            self.assertEqual(jobs.get(jid)['status'], 'awaiting_start')
            self.assertIsNone(jobs.claim_next())
            self.assertTrue(jobs.start(jid, jobs.get(jid)['updated_at']))
            with patch('core.v4.model_limiter.LimitedModelRouter.invoke', side_effect=reply):
                worker.process_job(jobs.claim_next())
            return jobs.get(jid)

        first = start()
        self.assertEqual(first['status'], 'stage_waiting', first['error'])
        self.assertEqual(first['result']['stages']['check'], dict(status='passed', builds=1, tests=1))
        self.assertEqual(issued, ['api','qa'])
        self.assertEqual(TaskStore(root).summary(), {'completed':2, 'pending':2})
        self.assertFalse((root/'frontend/h5/miniprogram/app.json').exists())
        self.assertFalse(list((self.base/'artifacts').glob('*/release_*')))
        self.assertIsNone(jobs.claim_next())
        self.assertTrue(jobs.resume(jid))
        again = start()
        self.assertEqual(first['result']['thread_id'], again['result']['thread_id'])
        self.assertEqual(again['status'], 'stage_waiting')
        self.assertEqual(len(list((self.base/'logs/sandbox').glob('*.json'))), 2)
        self.assertTrue(jobs.resume(jid))
        # Readiness alone is not a receipt for a frozen source revision.
        with patch.object(receipts, 'ready', return_value=True):
            outcome = start()
        self.assertEqual(issued, ['api','qa','wx','end'])
        self.assertEqual(outcome['status'], 'failed')
        self.assertEqual(outcome['result']['status'], 'verification_incomplete')
        self.assertEqual(outcome['result']['routing']['role'], 'reviewer')
        self.assertTrue(all(t['attempts'] == 1 for t in TaskStore(root).get_tasks()))
        self.assertFalse(list((self.base/'artifacts').glob('*/release_*')))

    def test_mixed_html_contract_and_python(self):
        self.put({'frontend/web/index.html': '<!doctype html><title>Offline</title>\n',
                  'tests/frontend/web/test_page.py': 'import unittest\nfrom pathlib import Path\n'
                  'class Page(unittest.TestCase):\n def test_title(self): self.assertIn("<title>Offline</title>", Path("index.html").read_text())\n',
                  'backend/main.py': 'answer=42\n',
                  'tests/test_main.py': 'import unittest\nfrom backend.main import answer\n'
                  'class API(unittest.TestCase):\n def test_answer(self): self.assertEqual(answer,42)\n'})
        self.run_pipeline()
        tests = json.loads(next((self.base / 'logs/tests').glob('*.json')).read_text())
        self.assertEqual({m['language']: m['test_count'] for m in tests['modules']}, {'python': 1, 'static_web': 1})

    def test_pause_after_real_build_and_resume_without_regeneration(self):
        from core.v4.run_control import snapshot
        from dashboard.backend.services.job_store import JobStore
        jobs = JobStore(self.base / 'jobs.db')
        job = jobs.submit('pause', 'offline pause')
        ident = job['id']
        jobs.claim_next()
        tasks = [dict(id='api', title='api', description='demo', role='backend', dependencies=[],
                      deliverables=['backend/main.py']),
                 dict(id='qa', title='qa', description='demo', role='tester', dependencies=['api'],
                      deliverables=['tests/test_main.py'])]
        jobs.save_plan(ident, {'tasks': tasks})
        jobs.approve(ident)
        self.assertIsNone(jobs.claim_next())
        self.assertTrue(jobs.start(ident, jobs.get(ident)['updated_at']))
        job = jobs.claim_next()
        adapter = development.DevelopmentAdapter()
        root = adapter.initialize_project(job)
        jobs.attach_project(ident, root.name)
        responses = [json.dumps({'files': [{'path': 'backend/main.py', 'content': 'value=42'}]}),
                     json.dumps({'files': [{'path': 'tests/test_main.py', 'content':
                         'import unittest\nfrom backend.main import value\nclass T(unittest.TestCase):\n'
                         ' def test_value(self): self.assertEqual(value,42)\n'}]})]
        def control(stage):
            if stage is None and jobs.get(ident)['status'] == 'building' and list(
                    (self.base / 'logs/sandbox').glob('build-*.json')):
                self.assertTrue(jobs.pause(ident))
            return jobs.set_stage(ident, stage)
        with patch('core.v4.model_limiter.LimitedModelRouter.invoke', side_effect=responses) as local:
            first = adapter.execute(job, root, control=control)
            self.assertEqual(local.call_count, 2)
        jobs.finish(ident, False, first)
        self.assertEqual(first['status'], 'paused')
        self.assertFalse(list((self.base / 'artifacts').glob('*/release_*')))
        self.assertEqual(snapshot(root)['completed'], 2)
        self.assertTrue(jobs.resume(ident))
        self.assertIsNone(jobs.claim_next())
        self.assertTrue(jobs.start(ident, jobs.get(ident)['updated_at']))
        result = adapter.execute(jobs.claim_next(), root, control=lambda stage: jobs.set_stage(ident, stage))
        self.assertEqual(jobs.get(ident)['status'], 'delivering')
        self.assertFalse(jobs.cancel(ident))
        jobs.finish(ident, result['success'], result)
        self.assertTrue(result['success'], result)
        self.assertEqual(result['thread_id'], first['thread_id'])
        self.assertEqual(len(list((self.base / 'artifacts').glob('*/release_*'))), 1)
        self.assertEqual([t['attempts'] for t in TaskStore(root).get_tasks()], [1, 1])

    def test_gradle_declared_volume_is_read_only(self):
        sandbox = DockerSandbox()
        image = 'gradle:8-jdk21'
        if sandbox.docker(['image', 'inspect', image]).returncode != 0:
            self.skipTest('Gradle toolchain not installed')
        result = sandbox.run('gradle-volume', image, ['sh', '-ec',
            'test ! -w /home/gradle/.gradle && test -w /workspace && '
            'test -w /tmp && grep -q " /home/gradle/.gradle ro," /proc/self/mountinfo'],
            role='java_build', timeout=60)
        self.assertTrue(result.success, result.stderr)

    def test_go(self):
        self.put({'backend/go.mod': 'module example.local/calc\n\ngo 1.25\n',
                  'backend/main.go': 'package calc\nfunc Add(a,b int) int {return a+b}\n',
                  'tests/calc_test.go': 'package calc\nimport "testing"\nfunc TestAdd(t *testing.T) {if Add(2,3)!=5 { t.Fatal("sum") }}\n'})
        self.run_pipeline()

    def test_php(self):
        self.put({'backend/calc.php': '<?php function add($a,$b){return $a+$b;}\n',
                  'tests/test_calc.php': '<?php require __DIR__."/../calc.php"; assert(add(2,3)===5);\n'})
        self.run_pipeline()

    def test_skipped_python_is_not_verification(self):
        self.put({'backend/main.py': 'value=1\n', 'tests/test_example.py': 'import unittest\n'
                  'class Case(unittest.TestCase):\n @unittest.skip("fixture")\n def test_skip(self): pass\n'})
        self.run_pipeline('verification_incomplete')

    def test_missing_wheel_never_triggers_ai(self):
        self.put({'backend/requirements.txt': 'example-offline-fixture==0.0.0\n',
                  'backend/main.py': 'value=1\n', 'tests/test_example.py': 'import unittest\n'})
        self.run_pipeline('environment_unavailable')


if __name__ == '__main__':
    unittest.main()
