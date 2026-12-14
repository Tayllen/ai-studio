"""Strict gates driven by a real local unittest subprocess; no models or Docker."""
import hashlib
import json
import subprocess
import sys
import unittest
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from core.v4 import acceptance
from core.v4.delivery_pipeline import DeliveryPipeline
from core.v4.quality_gate import QualityGate
from core.v4.repair_engine import RepairEngine
from core.v4.requirement_gate import approved_rules, evaluate, rules_for, valid_proof
from core.v4.test_engine import TestEngine
from dashboard.backend.services.deliveries import DeliveryCatalog
from dashboard.backend.services.release_files import InvalidRelease


TEXT = '编写至少20个有效测试用例。\n禁止跳过测试或使用虚假测试结果。'
RULES = {'min_tests': 20, 'forbid_skips': True, 'review_required': False}


@dataclass
class Result:
    success: bool
    stdout: str
    stderr: str


class RuleTests(unittest.TestCase):
    def test_requirement_is_the_authority(self):
        self.assertEqual(rules_for(TEXT), RULES)
        self.assertEqual(rules_for(TEXT.replace('至少', '至少' + ' ' * 25000)), RULES)
        self.assertIsNone(rules_for('允许 10跳过'))
        self.assertEqual(rules_for('至少 ２０ 项通过的单元测试；不得跳过任何测试'), RULES)
        self.assertEqual(rules_for('At least 20 valid tests, no skipped tests.'), RULES)
        plan = {'tasks': [{'deliverables': ['backend/app.py']}], 'acceptance': {'test_policy': {}}}
        with patch.object(acceptance, 'inventory', return_value={'python':'installed'}), \
                patch('agents.manager.planning.ManagerPlanner.plan', return_value=plan):
            self.assertEqual(acceptance.plan_project(TEXT)['acceptance']['test_policy'], RULES)

    def test_non_test_numbers_and_simple_cases(self):
        self.assertIsNone(rules_for('满100减10。至少8个开发任务。编写测试用例。至少2个测试文件。'))
        self.assertEqual(rules_for('至少3条测试用例'), dict(min_tests=3, forbid_skips=False, review_required=False))
        self.assertTrue(rules_for('禁止跳过测试')['forbid_skips'])

    def test_unclear_scopes_and_numbers_are_not_passing_evidence(self):
        for text in ['每个模块至少3个测试', '至少二十个测试用例', '至少4个测试；至少3个测试', '至少0个测试']:
            rules = rules_for(text)
            self.assertTrue(rules['review_required'])
            self.assertIn('ambiguous_requirement', evaluate(rules, {})['reasons'])

    def test_incomplete_or_duplicate_module_evidence(self):
        unit = dict(language='python', relative_path='.', test_count=20, status='passed', success=True,
                    case_evidence={'passed_tests': 20, 'skipped_tests': 0})
        for modules in ([], [unit,unit], [dict(unit, language='php')], [dict(unit,test_count=21)],
                        [dict(unit, success=False)], [dict(unit, status='no_tests')],
                        [dict(unit,case_evidence={'passed_tests': True,'skipped_tests': False})]):
            verdict = evaluate(RULES, dict(modules=modules,total=len(modules),success=True))
            self.assertEqual(verdict['status'], 'unverified')
            self.assertIsNone(verdict['skipped_tests'])
        other = dict(unit,language='static_web',relative_path='frontend/web')
        verdict = evaluate(RULES, dict(modules=[unit, other],total=2,success=True))
        self.assertEqual(verdict['passed_tests'], 40)
        self.assertTrue(valid_proof(verdict, RULES))
        for patch_data in (dict(version=True),dict(forbid_skips=1),dict(skipped_tests=False),
                           dict(passed_tests=19),dict(extra='x'),dict(reasons=['below_minimum'])):
            self.assertFalse(valid_proof({**verdict, **patch_data}, RULES))


class GatePipelineTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.base / 'project' / 'local'
        for name in ['docs','tests','backend']:
            (self.root / name).mkdir(parents=True)
        self.requirement = self.root / 'docs/requirements.md'
        self.requirement.write_text(TEXT, encoding='utf-8')
        (self.root / 'backend/demo.py').write_text('answer=42\n')
        self.enterContext(patch('core.v4.storage_manager.StorageManager.check_ready'))
        for name, folder in [('artifact_manager.ARTIFACT_DIR','artifacts'), ('delivery_pipeline.ARCHIVE_LOG_DIR','logs'),
                             ('quality_gate.ARCHIVE_LOG_DIR','logs'), ('repair_engine.ARCHIVE_LOG_DIR','logs'),
                             ('test_engine.ARCHIVE_LOG_DIR','logs')]:
            self.enterContext(patch('core.v4.' + name, self.base / folder))
        self.gateway = Mock()
        self.gateway.invoke.side_effect = AssertionError('A policy failure must not invoke a model')
        self.quality = QualityGate.__new__(QualityGate)
        self.quality.log_root = self.base / 'logs/quality'
        self.quality.builder = Mock()
        self.quality.builder.build_project.return_value = {'success':True, 'passed':1}
        engine = self.quality.tester = TestEngine.__new__(TestEngine)
        engine.storage, engine.images, engine.executor, engine.detector = Mock(), Mock(), Mock(), Mock()
        engine.diagnostics = Mock()
        engine.log_root = self.base / 'logs/tests'
        engine.detector.detect.return_value = ['tests/test_demo.py']
        engine.workspace = Mock()
        engine.executor.sandbox.prepare_workspace.return_value = self.base / 'fake-workspace'
        engine.executor.execute.side_effect = self.run_local_unittest
        self.enterContext(patch('core.v4.test_engine.local_image', return_value={'id':'fixture','image':'fixture'}))
        self.enterContext(patch('core.v4.test_engine.prepare_command', side_effect=lambda *args,**kw: args[3]))
        self.enterContext(patch('core.v4.test_engine.external_tests', return_value=[]))
        self.enterContext(patch('core.v4.test_engine.copy_external_tests'))
        self.enterContext(patch('core.v4.test_engine.resolve_test_modules', return_value=[{
            'language':'python','path':str(self.root),'relative_path':'.'}]))
        self.pipeline = DeliveryPipeline(RepairEngine(self.gateway,self.quality),approved_requirement=TEXT)

    def run_local_unittest(self, **kw):
        # Only this file's own synthetic code runs; production code uses the sandbox.
        self.assertEqual(kw['command'][:4], ['python', '-m', 'unittest', 'discover'])
        result = subprocess.run([sys.executable,'-I','-B','-m','unittest','discover','-s','tests','-v'],
                                cwd=self.root, text=True, capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stderr)
        return Result(True, result.stdout, result.stderr)

    def put_cases(self, passed=20, skipped=0):
        text = 'import unittest\nclass Gate(unittest.TestCase):\n'
        for n in range(passed+skipped):
            if n >= passed:
                text += '    @unittest.skip("not available")\n'
            text += f'    def test_{n}(self):\n        """合计边界 {n}"""\n        self.assertEqual({n}+1, {n+1})\n'
        (self.root/'tests/test_demo.py').write_text(text,encoding='utf-8')

    def catalog(self):
        return DeliveryCatalog(artifacts=self.base/'artifacts', workspace=self.root.parent,
                               jobs=self.base/'no-db', logs=self.base/'logs')

    def assert_blocked(self, reason):
        report = self.pipeline.run(self.root)
        self.assertEqual(report['status'],'verification_incomplete',report)
        self.assertFalse(report['success'])
        self.assertIn(reason,report['test_policy']['reasons'])
        self.gateway.invoke.assert_not_called()
        self.assertFalse(list((self.base/'artifacts').glob('*/release_*')))
        return report['test_policy']

    def test_one_below_minimum_is_not_a_repair(self):
        self.put_cases(19)
        self.assertEqual(self.assert_blocked('below_minimum')['passed_tests'],19)

    def test_twenty_passing_and_one_skip_is_not_zero_skips(self):
        self.put_cases(20,1)
        proof = self.assert_blocked('skips_forbidden')
        self.assertEqual((proof['passed_tests'],proof['skipped_tests']), (20,1))

    def test_skip_is_recorded_but_not_prohibited_without_an_explicit_ban(self):
        self.put_cases(20, 1)
        text = '至少20条测试用例'
        self.requirement.write_text(text)
        self.pipeline.approved_requirement = text
        result = self.pipeline.run(self.root)
        self.assertTrue(result['success'], result)
        self.assertEqual(result['test_policy']['skipped_tests'], 1)
        self.assertEqual(result['test_policy']['passed_tests'], 20)
        self.assertFalse(result['test_policy']['forbid_skips'])

    def test_gate_does_not_accept_a_success_flag_without_matching_evidence(self):
        self.put_cases()
        quality = self.quality.run(self.root)
        self.assertTrue(quality['success'])
        quality['test_policy']['passed_tests'] = 21
        with self.assertRaises(RuntimeError):
            self.pipeline.artifacts.deliver(self.root, {'success': True, 'status': 'passed', 'quality': quality})
        self.assertFalse(list((self.base/'artifacts').glob('*/release_*')))

    def test_all_skipped_and_no_tests(self):
        self.put_cases(0,1)
        self.assertEqual(self.assert_blocked('skips_forbidden')['passed_tests'],0)

    def test_summary_without_cases_cannot_pass(self):
        self.put_cases()
        self.quality.tester.executor.execute.side_effect = None
        self.quality.tester.executor.execute.return_value = Result(True,'','Ran 20 tests in 0.01s\n\nOK\n')
        self.assertIsNone(self.assert_blocked('evidence_missing')['passed_tests'])

    def test_not_reusing_old_pointer_when_gate_is_new(self):
        self.put_cases()
        ok = {'passed':1, 'success':True}
        # Simulate an archive produced when the same source was evaluated by v41.
        with patch('core.v4.artifact_manager.approved_rules',return_value=None):
            legacy = self.pipeline.artifacts.deliver(self.root,{'status':'passed','success':True,
                'quality': {'success':True,'status':'passed','build':ok,'tests':ok}})
        self.assertTrue(legacy['release_id'].startswith('release_v41_'))
        new = self.pipeline.run(self.root)
        self.assertTrue(new['success'],new)
        self.assertFalse(new['reused'])
        release = new['delivery']['release_id']
        self.assertTrue(release.startswith('release_v44_'))
        self.assertEqual(new['test_policy']['passed_tests'],20)
        both = self.catalog()
        self.assertEqual(both.detail('local',legacy['release_id'])['integrity'],'verified')
        detail = both.detail('local',release)
        self.assertEqual(detail['manifest_sha256'],new['delivery']['manifest_sha256'])
        self.assertEqual(detail['integrity'],'verified',detail)
        self.assertEqual(detail['test_policy'],new['test_policy'])
        self.assertEqual(detail['test_count'],20)
        self.assertTrue(self.pipeline.run(self.root)['reused'])
        self.assertEqual(self.quality.tester.executor.execute.call_count,1)
        self.gateway.invoke.assert_not_called()

    def test_changed_requirement_is_rejected_before_build(self):
        self.put_cases()
        self.requirement.write_text('没有限制')
        self.assertEqual(self.pipeline.run(self.root)['status'], 'pipeline_failed')
        self.quality.builder.build_project.assert_not_called()

    def test_symlink_to_requirement_rejected(self):
        p = self.requirement.rename(self.base/'history.txt')
        self.requirement.symlink_to(p)
        with self.assertRaises(ValueError):
            approved_rules(self.root)

    def test_rewritten_gate_and_manifest_do_not_unlock_an_inconsistent_archive(self):
        self.put_cases()
        new = self.pipeline.run(self.root)
        self.assertTrue(new['success'],new)
        target = Path(new['delivery']['delivery_path'])
        report = target/'reports/repair_report.json'
        data = json.loads(report.read_bytes())
        data['test_policy']['min_tests'] = 1
        report.write_text(json.dumps(data))
        manifest = target/'manifest.json'
        meta = json.loads(manifest.read_bytes())
        entry = next(item for item in meta['files'] if item['path']=='reports/repair_report.json')
        entry.update(bytes=report.stat().st_size,sha256=hashlib.sha256(report.read_bytes()).hexdigest())
        meta['total_bytes'] = sum(item['bytes'] for item in meta['files'])
        manifest.write_text(json.dumps(meta))
        self.assertEqual(self.pipeline.run(self.root)['status'],'pipeline_failed')
        with self.assertRaises(InvalidRelease):
            self.catalog().export('local',target.name,preview='source/backend/demo.py')
