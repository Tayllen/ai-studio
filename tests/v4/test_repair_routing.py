"""Synthetic projects only. No real models, container, production logs or project DB."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from core.v4.delivery_pipeline import DeliveryPipeline
from core.v4.repair_engine import RepairEngine
from core.v4.run_control import StopWorkflow
from core.v4.workspace_manager import WorkspaceManager

SECRET = 'not-for-handoff-credential'
ROUTES = {'kind', 'role', 'task_id', 'case_ids', 'reason', 'automatic'}
TARGET = 'frontend/h5/src/main.js'
OTHER = 'frontend/admin/src/main.js'
TEST = 'tests/frontend/h5/check.test.js'
PLAN = 'docs/project_v3.json'


def passed():
    return dict(success=True, status='passed', build=dict(success=True, passed=1),
                tests=dict(success=True, passed=1, modules=[
                    dict(language='nodejs', status='passed', test_count=1, result={'stdout': SECRET})]))


def fail(*files, module='.', error='compile_error', testing=False, **extra):
    diagnosis = dict(repairable=True, error_type=error, relative_path=module, language='nodejs',
                     locations=[dict(file=f, line=1) for f in files], diagnostic_text=SECRET, **extra)
    return {'success': False, 'status': 'test_failed' if testing else 'build_failed',
            'tests' if testing else 'build': dict(failed=1, modules=[dict(status='failed', diagnosis=diagnosis)])}


def change(path=TARGET, text='fixed'):
    return json.dumps({'files': [dict(path=path, content=text)]})


class RoutingTests(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.base / 'demo'
        self.root.mkdir()
        for name in ('delivery_pipeline', 'repair_engine'):
            self.enterContext(patch('core.v4.' + name + '.ARCHIVE_LOG_DIR', self.base / 'logs'))
        self.enterContext(patch('core.v4.artifact_manager.ARTIFACT_DIR', self.base / 'artifacts'))
        self.enterContext(patch('core.v4.storage_manager.StorageManager.check_ready'))
        self.enterContext(patch('core.v4.repair_engine.LimitedModelRouter', side_effect=AssertionError('model')))
        self.router, self.quality = Mock(), Mock()
        self.router.invoke.return_value = change()
        self.engine = RepairEngine(self.router, self.quality)
        self.plan = {'tasks': [
            dict(id='H5', role='frontend_h5', deliverables=[TARGET, 'frontend/h5/src/helper.js'],
                 requirements=['R01'], constraints=['保持原接口']),
            dict(id='Admin', role='frontend_admin', deliverables=[OTHER]),
            dict(id='Web', role='frontend_web', deliverables=['frontend/web/src/main.js']),
            dict(id='App', role='frontend_app', deliverables=['frontend/app/lib/main.dart']),
            dict(id='Api', role='backend', deliverables=['backend/src/main.js']),
            dict(id='QA', role='tester', deliverables=[TEST])]}
        for task in self.plan['tasks']:
            for name in task['deliverables']:
                self.put(name, 'original')
        self.persist()

    def put(self, name, content):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(content, encoding='utf-8')
        return path

    def persist(self):
        self.put(PLAN, json.dumps(self.plan))

    def matrix(self):
        self.plan['acceptance_plan'] = dict(case_count=2, cases=[
            dict(id='AC01', expected='登录成功', requirements=['R01'], development_tasks=['H5'],
                 implementation_files=[TARGET], test_tasks=['QA'], test_file=TEST),
            dict(id='AC02', expected='管理端独立', requirements=['R02'], development_tasks=['Admin'],
                 implementation_files=[OTHER], test_tasks=['QA'], test_file=TEST)])
        self.persist()

    def run_gate(self, *reports):
        self.quality.run.side_effect = reports
        return self.engine.run(self.root)

    def safe(self, report):
        self.assertEqual(set(report['routing']), ROUTES)
        self.assertNotIn(SECRET, json.dumps(report, ensure_ascii=False))
        persisted = Path(report['report_path']).read_text()
        self.assertNotIn(SECRET, persisted)
        self.assertEqual(json.loads(persisted)['routing'], report['routing'])

    def blocked(self, report, role=None):
        self.safe(report)
        self.assertFalse(report['success'])
        self.assertFalse(report['routing']['automatic'])
        if role:
            self.assertEqual(report['routing']['role'], role)
        self.router.invoke.assert_not_called()

    def test_same_name_exact_owner_and_original_constraints(self):
        self.matrix()
        self.put('docs/requirements.md', 'R01 登录\nAC01 登录成功\n至少3条测试用例')
        result = self.run_gate(fail('/workspace/src/main.js', module='frontend/h5'), passed())
        self.safe(result)
        self.assertEqual(result['status'], 'repaired')
        role, prompt = self.router.invoke.call_args.args
        data = json.loads(prompt)
        self.assertEqual(role, 'frontend_h5')
        self.assertEqual(data['task_id'], 'H5')
        self.assertEqual(data['case_ids'], ['AC01'])
        self.assertEqual(data['allowed_files'], [TARGET])
        self.assertEqual(data['constraints']['cases'][0]['expected'], '登录成功')
        self.assertEqual(data['constraints']['test_policy']['min_tests'], 3)
        self.assertIn('保持原接口', prompt)
        for text in ('管理端独立', SECRET, OTHER, 'helper.js'):
            self.assertNotIn(text, prompt)
        self.assertEqual(result['routing'], result['history'][0]['routing'])
        self.assertEqual(self.quality.run.call_count, 2)
        self.assertEqual((self.root / OTHER).read_text(), 'original')
        self.assertEqual((self.root / TARGET).read_text(), 'fixed')

    def test_all_original_roles_even_with_same_language(self):
        for task in self.plan['tasks'][:-1]:
            name = task['deliverables'][0]
            with self.subTest(name=name):
                self.router.invoke.return_value = change(name)
                result = self.run_gate(fail('/workspace/' + name, testing=True, error='undefined_symbol'), passed())
                self.assertEqual(result['routing']['task_id'], task['id'])
                self.assertEqual(self.router.invoke.call_args.args[0], task['role'])
                self.assertEqual(result['routing']['kind'], 'source')

    def test_actual_build_shape_and_pipeline_private_quality(self):
        failure = dict(status='build_failed', success=False, build=dict(failed=1, modules=[
            dict(status='failed', language='nodejs', relative_path='frontend/admin',
                 result={'stderr': 'src/main.js:2:1 unexpected token ' + SECRET})]))
        self.quality.run.side_effect = [failure, passed()]
        self.router.invoke.return_value = change(OTHER)
        pipeline = DeliveryPipeline(self.engine, approved_plan=self.plan)
        report = pipeline.run(self.root, new_release=True)
        self.safe(report)
        self.assertTrue(report['success'], report)
        self.assertEqual(report['routing']['role'], 'frontend_admin')
        repair = json.loads(Path(report['repair_report']).read_text())
        self.assertEqual(report['routing'], repair['routing'])
        self.assertNotIn(SECRET, repr(repair))
        self.assertEqual(report['repair_hashes'][OTHER], hashlib.sha256(b'fixed').hexdigest())
        self.assertEqual(self.router.invoke.call_count, 1)

    def test_only_assertion_never_blames_business(self):
        self.matrix()
        for files in ((TEST,), (TARGET, TEST), ()):
            result = self.run_gate(fail(*files, error='test_failure', testing=True, test_files=[TEST]))
            self.blocked(result, 'tester')
            self.assertEqual(result['routing']['kind'], 'test')
            self.assertEqual(result['routing']['task_id'], 'QA')
            self.assertEqual(result['routing']['case_ids'], ['AC01', 'AC02'])
        self.assertEqual((self.root / TEST).read_text(), 'original')

    def test_source_frame_with_test_and_scenario(self):
        self.matrix()
        result = self.run_gate(fail(TEST, TARGET, testing=True, error='undefined_symbol', case_ids=['AC01']), passed())
        self.assertEqual(result['routing']['task_id'], 'H5')
        self.assertEqual(result['routing']['case_ids'], ['AC01'])
        self.assertEqual(json.loads(self.router.invoke.call_args.args[1])['allowed_files'], [TARGET])

    def test_ambiguous_unowned_or_mismatched_paths(self):
        self.put('frontend/h5/main.js', 'unowned')
        for failure in (fail('main.js'), fail(TARGET, OTHER), fail(OTHER, module='frontend/h5'),
                        fail('../' + TARGET), fail('/tmp/' + TARGET), fail('frontend/h5/main.js'),
                        fail(TARGET, 'unknown.js'), fail(), fail(TARGET, module='../admin')):
            self.blocked(self.run_gate(failure))
        multiple = fail(TARGET)
        multiple['build']['modules'].extend(fail(OTHER)['build']['modules'])
        multiple['build']['failed'] = 2
        self.blocked(self.run_gate(multiple))

    def test_mapping_must_match_diagnosis(self):
        self.matrix()
        for failure in (fail(TARGET, case_ids=['AC02']), fail('frontend/h5/src/helper.js')):
            self.blocked(self.run_gate(failure), 'manager')

    def test_invalid_missing_duplicate_or_symlink_plan_no_legacy_downgrade(self):
        original = json.dumps(self.plan)
        for value in ('{', '{}', '{"tasks":[],"tasks":' + json.dumps(self.plan['tasks']) + '}',
                      json.dumps({'tasks': self.plan['tasks'] + [dict(id='X', role='frontend_h5',
                                                                       deliverables=[TARGET])]})):
            self.put(PLAN, value)
            self.blocked(self.run_gate(fail(TARGET)), 'manager')
        plan = self.root / PLAN
        plan.unlink()
        self.put('docs/requirements.md', 'approved')
        self.blocked(self.run_gate(fail(TARGET)), 'manager')
        (self.root / 'docs/requirements.md').unlink()
        other = self.base / 'copy'
        other.write_text(original)
        plan.symlink_to(other)
        self.blocked(self.run_gate(fail(TARGET)), 'manager')
        plan.unlink()
        self.blocked(DeliveryPipeline(self.engine, approved_plan=self.plan).run(self.root), 'manager')

    def test_approval_mismatch_and_scope_conflict(self):
        pipeline = DeliveryPipeline(self.engine, approved_plan=json.loads(json.dumps(self.plan)))
        self.plan['tasks'][0]['id'] = 'changed'
        self.persist()
        self.blocked(pipeline.run(self.root), 'manager')
        self.plan['tasks'][0]['role'] = 'frontend_admin'
        self.persist()
        self.blocked(self.run_gate(fail(TARGET)), 'manager')

    def test_no_other_task_test_or_unlocated_file_changes(self):
        for path in (OTHER, TEST, 'frontend/h5/src/helper.js'):
            self.router.invoke.return_value = change(path)
            result = self.run_gate(fail(TARGET))
            self.assertTrue(result['rollback'])
            self.assertFalse(result['success'])
            self.assertEqual((self.root / path).read_text(), 'original')

    def test_every_attempt_rechecks_and_rolls_back(self):
        self.router.invoke.side_effect = [change(), change(OTHER)]
        result = self.run_gate(fail(TARGET), fail(OTHER), dict(status='environment_unavailable', success=False))
        self.assertEqual(result['routing']['role'], 'operator')
        self.assertEqual([h['routing']['task_id'] for h in result['history'][:2]], ['H5', 'Admin'])
        self.assertEqual(result['attempts'], 2)
        self.assertEqual(self.quality.run.call_count, 3)
        self.assertEqual((self.root / TARGET).read_text(), 'original')
        self.assertEqual((self.root / OTHER).read_text(), 'original')

    def test_attempt_limit_and_cancellation(self):
        with patch('core.v4.repair_engine.MAX_REPAIR_ATTEMPTS', 1):
            result = self.run_gate(fail(TARGET), fail(TARGET))
        self.assertEqual(result['attempts'], 1)
        self.assertEqual((self.root / TARGET).read_text(), 'original')
        with self.assertRaises(StopWorkflow):
            self.run_gate(fail(TARGET), StopWorkflow('cancel'))
        self.assertEqual((self.root / TARGET).read_text(), 'original')

    def test_assurance_and_preflight_handoffs_without_model(self):
        pipeline = DeliveryPipeline(self.engine)
        for flag, role in (('journey_specification', 'tester'), ('independent_review', 'reviewer'),
                           ('review_findings', 'reviewer'), ('invalid_mapping', 'manager'),
                           ('business_evidence', 'tester'), ('invalid_evidence', 'reviewer'),
                           ('unmapped_requirements', 'manager'), ('target_evidence', 'reviewer'),
                           ('missing_approval', 'reviewer'), ('missing_signature', 'reviewer')):
            with self.subTest(flag=flag):
                self.quality.run.return_value = dict(status='verification_incomplete', success=False,
                    assurance=dict(status='blocked', blockers=[flag], error=SECRET))
                result = pipeline.run(self.root, revalidate=True)
                self.blocked(result, role)
                repair = json.loads(Path(result['repair_report']).read_text())
                self.assertEqual(result['routing'], repair['routing'])
        for key, role in (('python','operator'), ('traceability','manager')):
            self.blocked(pipeline.run(self.root, revalidate=True, blockers={'blockers': {key:SECRET}}), role)

    def test_journey_ids_validated_against_approved_matrix(self):
        self.matrix()
        for codes, role in ((['AC02'], 'tester'), ([SECRET], 'manager')):
            verdict = dict(success=False, status='verification_incomplete', assurance=dict(status='blocked',
                           blockers=['journey_execution'], journey=dict(failed_case_ids=codes, error=SECRET)))
            result = self.run_gate(verdict)
            self.blocked(result, role)
            self.assertEqual(result['routing']['case_ids'], ['AC02'] if role == 'tester' else [])

    def test_environment_failure_and_exceptions_do_not_leak(self):
        self.blocked(self.run_gate(fail(TARGET, error='dependency_error')), 'operator')
        self.router.invoke.side_effect = RuntimeError(SECRET)
        result = self.run_gate(fail(TARGET))
        self.safe(result)
        self.assertFalse(result['success'])
        pipeline = DeliveryPipeline(self.engine)
        pipeline.storage = Mock()
        pipeline.storage.check_ready.side_effect = RuntimeError(SECRET)
        self.safe(pipeline.run(self.root))

    def test_standalone_legacy_still_repairs(self):
        (self.root / PLAN).unlink()
        result = self.run_gate(fail(TARGET, module='frontend/h5'), passed())
        self.assertTrue(result['success'])
        self.assertIsNone(result['routing']['task_id'])
        self.assertEqual(self.router.invoke.call_args.args[0], 'frontend_web')


    def test_undeclared_or_protected_or_linked_files_are_not_eligible(self):
        self.put('frontend/h5/integration_test/demo.dart', 'protected')
        self.put('frontend/h5/config/local.js', 'protected')
        self.plan['tasks'][0]['deliverables'].extend([
            'frontend/h5/integration_test/demo.dart', 'frontend/h5/config/local.js'])
        self.persist()
        for file in self.plan['tasks'][0]['deliverables'][2:]:
            self.blocked(self.run_gate(fail(file)))
        path = self.root / TARGET
        path.unlink()
        path.symlink_to(self.root / OTHER)
        self.blocked(self.run_gate(fail(TARGET)))
        path.unlink()
        path.hardlink_to(self.root / OTHER)
        self.blocked(self.run_gate(fail(TARGET)))
        self.assertEqual((self.root / OTHER).read_text(), 'original')

    def test_prevents_mismatch_with_module_metadata(self):
        result = self.run_gate(fail('src/main.js', module='frontend/h5', source=str(self.root/'frontend/admin')))
        self.blocked(result)
        self.matrix()
        failure = fail(TARGET, testing=True, error='undefined_symbol')
        failure['tests']['modules'][0]['relative_path'] = 'frontend/admin'
        self.blocked(self.run_gate(failure))

    def test_incomplete_review_or_controlled_run_never_falls_back(self):
        self.plan['acceptance_policy'] = 'unknown'
        self.persist()
        self.blocked(self.run_gate(fail(TARGET)), 'manager')
        (self.root / PLAN).unlink()
        with patch('core.v4.repair_engine.current_thread_id', return_value='synthetic'):
            self.blocked(self.run_gate(fail(TARGET)), 'manager')
        self.blocked(DeliveryPipeline(self.engine, expected_outputs=WorkspaceManager().hashes(self.root))
                     .run(self.root), 'manager')

    def test_independent_business_signoff_and_journey_environment(self):
        self.matrix()
        for details, role in ((dict(blockers=['business_evidence'], trace={'cases': [
                    dict(id='AC01', status='awaiting_independent_result')]}), 'reviewer'),
                (dict(blockers=['journey_execution'], journey=dict(
                    status='environment_unavailable', failed_case_ids=['AC01'])), 'operator')):
            outcome = self.run_gate(dict(success=False, status='verification_incomplete', assurance=details))
            self.blocked(outcome, role)
            self.assertEqual(outcome['routing']['case_ids'], ['AC01'])

    def test_exact_quality_only_reaches_private_archive_validation(self):
        original = passed()
        self.quality.run.return_value = original
        pipeline = DeliveryPipeline(self.engine)
        pipeline.artifacts.deliver = Mock(return_value={'reused': False})
        result = pipeline.run(self.root, revalidate=True)
        self.safe(result)
        self.assertIs(pipeline.artifacts.deliver.call_args.args[1]['quality'], original)
        repair = json.loads(Path(result['repair_report']).read_text())
        self.assertNotIn(SECRET, repr(repair))
        self.assertEqual(repair['quality']['tests']['modules'][0]['test_count'], 1)
        self.assertTrue(result['success'])

    def test_malformed_or_stale_diagnostics_not_loaded_from_project(self):
        report = self.put('diagnostics.json', json.dumps({'modules': [fail(TARGET)['build']['modules'][0]]}))
        self.blocked(self.run_gate(dict(success=False, status='build_failed',
                                       build=dict(diagnostics_path=str(report)))))
        failure = fail(TARGET)
        failure['build']['total'] = 2
        self.blocked(self.run_gate(failure))

    def test_assertion_message_is_not_source_authority(self):
        self.matrix()
        failure = fail(TARGET, testing=True, error='test_failure', test_files=[TEST], case_ids=['AC01'])
        failure['tests']['modules'][0]['diagnosis']['diagnostic_text'] = 'AssertionError: ' + SECRET
        result = self.run_gate(failure)
        self.blocked(result, 'tester')
        self.assertEqual(result['routing']['case_ids'], ['AC01'])
        self.assertEqual(result['routing']['task_id'], 'QA')

    def test_foreign_project_and_malformed_labels_are_not_proof(self):
        failure = fail(TARGET)
        failure.update(project=str(self.base / 'other'))
        failure['build']['modules'][0].update(language=SECRET, duration=SECRET)
        self.blocked(self.run_gate(failure))

    def test_test_policy_threshold_blocks_even_when_source_located(self):
        failure = fail(TARGET, testing=True)
        failure['test_policy'] = dict(status='blocked', reasons=['below_minimum'])
        self.blocked(self.run_gate(failure), 'tester')
