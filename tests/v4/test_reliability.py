"""V4.1 offline checks. Fixtures never write to production log, artifact or cache roots."""
import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from core.v4 import acceptance
from core.v4.artifact_manager import ArtifactManager
from core.v4.delivery_pipeline import DeliveryPipeline
from core.v4.offline_env import prepare_command, executed_tests
from core.v4.package_manager import DependencyManager
from core.v4.process_lock import execution_lock
from core.v4.quality_gate import missing_environment
from core.v4.project_detector import ProjectDetector
from core.v4.repair_engine import RepairEngine
from core.v4.repair_transaction import RepairTransaction
from core.v4.test_scope import resolve_test_modules, external_tests, copy_external_tests
from core.v4.workspace_manager import WorkspaceManager


def passed():
    return {'success': True, 'status': 'passed', 'build': {'passed': 1, 'success': True},
            'tests': {'passed': 1, 'success': True}}


class OfflineTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.base / 'sample'
        self.root.mkdir()
        self.enterContext(patch('core.v4.storage_manager.StorageManager.check_ready'))
        for key, suffix in {'artifact_manager.ARTIFACT_DIR': 'output', 'delivery_pipeline.ARCHIVE_LOG_DIR': 'logs',
                            'repair_engine.ARCHIVE_LOG_DIR': 'logs', 'package_manager.CACHE_DIR': 'cache',
                            'package_manager.DEPENDENCY_WORK_DIR': 'work', 'offline_env.CACHE_ROOT': 'wheels'}.items():
            self.enterContext(patch('core.v4.' + key, self.base / suffix))

    def put(self, name, data='fixture'):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(data)
        return target

    def test_plan_inventory_and_runtime_preflight(self):
        plan = {'frontend': {'web': 'Vue'}, 'backend': 'Spring Boot', 'tasks': [
            {'deliverables': ['frontend/web/package.json', 'backend/pom.xml']}]}
        available = {'nodejs': 'missing', 'java_maven': 'installed'}
        with patch.object(acceptance, 'inventory', return_value=available), \
                patch('agents.manager.planning.ManagerPlanner.plan', return_value=plan) as planner:
            result = acceptance.plan_project('demo')
        planner.assert_called_once_with('demo', acceptance=available)
        self.assertEqual(result['acceptance']['blockers'], {'nodejs': 'missing'})
        self.assertEqual(acceptance.preflight(plan, {**available, 'nodejs': 'installed'})['blockers'], {})

    def test_missing_manifest_or_native_build_is_not_supported(self):
        plan = {'targets': ['android'], 'tasks': [{'deliverables': ['frontend/app/demo.dart', 'backend/main.go']}]}
        result = acceptance.preflight(plan, {'go': 'installed', 'flutter': 'installed'})
        self.assertEqual(set(result['blockers']), {'native', 'go', 'flutter'})
        images = Mock()
        images.inspect.return_value = None
        with self.assertRaises(acceptance.Unavailable):
            acceptance.local_image(images, 'nodejs')
        images.ensure.assert_not_called()

    def test_runner_evidence(self):
        for lang, text, expected in (
            ('nodejs', '# pass 2\n# skip 1', 2), ('nodejs', 'Tests: 1 skipped, 2 passed, 3 total', 2),
            ('nodejs', ' Tests  2 passed (2)', 2), ('nodejs', '# pass 0', 0),
            ('java_maven', 'Tests run: 2, Failures: 0, Errors: 0, Skipped: 2', 0),
            ('java_maven', 'Tests run: 4, Failures: 0, Errors: 0, Skipped: 1', 3),
            ('java_gradle', 'STUDIO_PASSED=1', 1), ('rust', 'test result: ok. 2 passed; 0 failed', 2),
            ('flutter', '00:02 +4: All tests passed!', 4)):
            with self.subTest(language=lang, text=text):
                self.assertEqual(executed_tests(lang, text), expected)
                self.assertIsNone(executed_tests(lang, 'exit 0'))

    def test_mixed_modules_do_not_share_tests(self):
        self.put('backend/main.py')
        self.put('backend/requirements.txt')
        self.put('backend/pkg/sub.py')
        self.put('backend/templates/page.html')
        self.put('tests/test_api.py')
        self.put('frontend/web/index.html')
        self.put('frontend/admin/package.json', '{}')
        self.put('frontend/admin/public/index.html')
        self.put('tests/frontend/admin/app.test.js')
        modules = resolve_test_modules(self.root, ProjectDetector(self.root).detect())
        self.assertCountEqual([m['language'] for m in modules], ['python', 'static_web', 'nodejs'])
        web = next(m for m in modules if m['language'] == 'static_web')
        self.assertEqual(external_tests(web), [])
        node = next(m for m in modules if m['language'] == 'nodejs')
        workspace = self.base / 'copy'
        copy_external_tests(node, external_tests(node), workspace)
        self.assertTrue((workspace / 'tests/app.test.js').is_file())
        with self.assertRaises(ValueError):
            copy_external_tests(node, external_tests(node), workspace)

    def test_external_java_ownership(self):
        self.put('backend/pom.xml')
        self.put('tests/backend/org/demo/CalcTest.java')
        self.put('tests/backend/UiTest.kt')
        mods = resolve_test_modules(self.root, ProjectDetector(self.root).detect())
        self.assertEqual(len(mods), 1)
        workspace = self.base / 'copy'
        copy_external_tests(mods[0], external_tests(mods[0]), workspace)
        self.assertTrue((workspace / 'src/test/java/org/demo/CalcTest.java').exists())
        self.assertTrue((workspace / 'src/test/kotlin/UiTest.kt').exists())

    def test_missing_cache_or_unpinned_dependencies(self):
        for lang, name, data in [('java_maven', 'pom.xml', '<project/>'),
                                 ('java_gradle', 'build.gradle', 'plugins {}'),
                                 ('nodejs', 'package.json', '{"scripts":{"test":"node --test"},"dependencies":{"p":"1"}}'),
                                 ('flutter', 'pubspec.yaml', 'name: demo'), ('rust', 'Cargo.toml', '[package]'),
                                 ('python', 'requirements.txt', 'requests>=2')]:
            with self.subTest(language=lang):
                self.put(lang + '/' + name, data)
                with self.assertRaises(acceptance.Unavailable):
                    prepare_command(lang, self.root / lang, 'image', ['test'], testing=True)

    def test_bundle_requires_matching_fingerprint_image_and_sha(self):
        package = '{"scripts":{"test":"node --test"},"dependencies":{"p":"1"}}'
        for key in ('ok', 'bad_image', 'corrupt', 'unsafe', 'wrong_hash'):
            self.put(key + '/package.json', package)
            self.put(key + '/package-lock.json', '{}')
            source = self.root / key
            info = DependencyManager().inspect(source, 'nodejs')
            cache = Path(info['cache_path'])
            name = '_cacache/fixture'
            (cache / 'bundle/_cacache').mkdir(parents=True, exist_ok=True)
            (cache / 'bundle' / name).write_bytes(b'broken' if key == 'corrupt' else b'sample')
            data = {'image_id': 'other' if key == 'bad_image' else 'image',
                    'fingerprint': 'other' if key == 'wrong_hash' else info['fingerprint'],
                    'files': {'../unsafe' if key == 'unsafe' else name: hashlib.sha256(b'sample').hexdigest()}}
            (cache / 'manifest.json').write_text(json.dumps(data))
            if key == 'ok':
                cmd = prepare_command('nodejs', source, 'image', ['npm', 'test'], testing=True)
                self.assertIn('npm ci --offline', ' '.join(cmd))
                self.assertEqual((source / '.studio-deps' / name).read_bytes(), b'sample')
            else:
                with self.assertRaises(acceptance.Unavailable):
                    prepare_command('nodejs', source, 'image', ['npm', 'test'], testing=True)

    def test_diagnostics_distinguish_code_failure_from_missing_dependency(self):
        def failure(kind):
            return {'modules': [{'status': 'failed', 'diagnosis': {'error_type': kind}}]}
        self.assertFalse(missing_environment(failure('test_failure')))
        self.assertTrue(missing_environment(failure('dependency_error')))
        self.assertFalse(missing_environment({'error_counts': {'syntax_error': 1}}))
        self.assertTrue(missing_environment({'error_counts': {'version_error': 1}}))

    def test_environment_and_no_evidence_never_request_repairs(self):
        router, quality = Mock(), Mock()
        for status in ('environment_unavailable', 'verification_incomplete'):
            quality.run.return_value = {'success': False, 'status': status}
            report = DeliveryPipeline(RepairEngine(router, quality)).run(self.root_with_file())
            self.assertEqual(report['status'], status)
        router.invoke.assert_not_called()

    def root_with_file(self):
        self.put('backend/main.py', 'x=1\n')
        return self.root

    def pipeline(self):
        self.root_with_file()
        repair = Mock()
        repair.run.return_value = {'success': True, 'status': 'already_passed', 'quality': passed()}
        return DeliveryPipeline(repair)

    def test_duplicate_forced_and_changed_release(self):
        pipeline = self.pipeline()
        for name in ('logs/task.json', '.env', '.v3.lock', 'tasks.db', '.studio-deps/wheel', 'private.key'):
            self.put(name)
        first = pipeline.run(self.root)
        target = Path(first['delivery']['delivery_path'])
        self.assertEqual(set(WorkspaceManager().hashes(target / 'source')), {'backend/main.py'})
        self.assertFalse((target / 'source/.env').exists())
        self.put('logs/task.json', 'changed')
        second = pipeline.run(self.root, blockers={'blockers': {'python': 'offline'}})
        self.assertTrue(second['reused'])
        self.assertEqual(second['delivery']['release_id'], target.name)
        self.assertEqual(pipeline.repair.run.call_count, 1)
        self.assertNotEqual(pipeline.run(self.root, new_release=True)['delivery']['release_id'], target.name)
        self.put('docs/requirements.md', 'new')
        self.assertFalse(pipeline.run(self.root)['reused'])
        self.assertEqual(pipeline.repair.run.call_count, 3)
        self.assertEqual(len(list(target.parent.glob('release_*'))), 3)
        self.assertFalse(list(target.parent.glob('.staging_*')))

    def test_bad_quality_or_damaged_summary_never_reused(self):
        pipeline = self.pipeline()
        with self.assertRaises(RuntimeError):
            ArtifactManager().deliver(self.root, {'success': True, 'quality': {}})
        target = Path(pipeline.run(self.root)['delivery']['delivery_path'])
        summary = target / 'reports/repair_report.json'
        summary.write_text('{"quality_status":"failed"}')
        self.assertFalse(pipeline.run(self.root)['success'])
        # A recomputed file list cannot make a failed verification into a passing verdict.
        path = target / 'manifest.json'
        data = json.loads(path.read_text())
        path.unlink()
        data.update(pipeline.artifacts.create_manifest(target))
        path.write_text(json.dumps(data))
        self.assertEqual(pipeline.run(self.root)['status'], 'pipeline_failed')
        self.assertEqual(pipeline.repair.run.call_count, 1)

    def test_conflict_and_failed_staging_do_not_overwrite(self):
        pipeline = self.pipeline()
        folder = pipeline.artifacts.project_dir(self.root)
        unrelated = folder / '.staging_unrelated'
        unrelated.mkdir()
        with execution_lock(folder / '.delivery.lock'):
            self.assertEqual(pipeline.run(self.root)['status'], 'pipeline_failed')
            pipeline.repair.run.assert_not_called()
        with patch.object(pipeline.artifacts, 'verify', side_effect=RuntimeError('invalid')):
            self.assertFalse(pipeline.run(self.root)['success'])
        self.assertEqual(list(folder.glob('.staging_*')), [unrelated])
        self.assertFalse(list(folder.glob('release_*')))

    def test_change_during_verification_cannot_be_published(self):
        pipeline = self.pipeline()
        def edit(root):
            self.put('backend/unrelated.py', 'manual')
            return pipeline.repair.run.return_value
        pipeline.repair.run.side_effect = edit
        self.assertEqual(pipeline.run(self.root)['status'], 'pipeline_failed')
        self.assertFalse(list((self.base / 'output').glob('*/release_*')))

    def test_rollback_protects_concurrent_manual_changes(self):
        path = self.put('backend/main.py', 'original')
        other = self.put('backend/other.py', 'original')
        with self.assertRaisesRegex(RuntimeError, '回滚冲突'):
            with RepairTransaction(self.root) as transaction:
                transaction.apply({'backend/main.py': 'auto', 'backend/other.py': 'auto'})
                path.write_text('manual')
        self.assertEqual(path.read_text(), 'manual')
        self.assertEqual(other.read_text(), 'original')

    def test_repair_failure_rolls_back_all_changes(self):
        path = self.put('backend/main.py', 'value=1')
        router, quality = Mock(), Mock()
        router.invoke.return_value = json.dumps({'files': [{'path': 'backend/main.py', 'content': 'value=2'}]})
        failure = {'status': 'failed', 'diagnosis': {'language': 'python', 'repairable': True}}
        quality.run.side_effect = [{'status': 'test_failed', 'success': False, 'tests': {'modules': [failure]}},
                                   {'status': 'verification_incomplete', 'success': False}]
        result = RepairEngine(router, quality).run(self.root)
        self.assertFalse(result['success'])
        self.assertTrue(result['rollback'])
        self.assertEqual(path.read_text(), 'value=1')
        self.assertNotIn('repair_hashes', result)


if __name__ == '__main__':
    unittest.main()
