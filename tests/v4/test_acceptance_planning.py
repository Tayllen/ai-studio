"""Offline source binding, approval and independent-witness regressions."""
import copy
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from core.v3.context_manager import ContextManager
from core.v4 import acceptance_planning as policy, traceability, receipts
from dashboard.backend.services.job_store import JobStore

TEXT = '支持录入。空值应拒绝。'


def task(key, role, files, deps=()):
    return dict(id=key, title='demo', description='demo', role=role, deliverables=files, dependencies=list(deps))


def draft():
    return dict(project_name='demo', targets=['cli'], backend='Python', tasks=[
        task('T01', 'backend', ['backend/form.py']),
        task('T02', 'tester', ['tests/backend/test_form.py'], ['T01'])],
        acceptance_plan=dict(case_count=2, cases=[dict(id='AC0'+str(n), name=method, kind=kind,
            action=action, expected=expected, requirements=[f'REQ{n:04d}'], development_tasks=['T01'],
            implementation_files=['backend/form.py'], test_tasks=['T02'], test_file='tests/backend/test_form.py',
            test_method=method) for n, (kind, method, action, expected) in enumerate([
                ('normal', 'test_valid', '输入一个名称', '返回已保存名称'),
                ('negative', 'test_empty', '输入空值', '显示必填提示')], 1)]))


def bind(plan, text=TEXT):
    plan['acceptance_policy'] = policy.POLICY
    review = policy.assess(plan, text, 1, generating=True)
    if review['issues']:
        raise AssertionError(review['issues'])
    plan['acceptance'] = {'review': review}
    policy.validate_review(plan, text, mandatory=True)
    return plan


class SourceBinding(TestCase):
    def test_mixed_numbered_and_free_text_keeps_original_cases(self):
        text = 'REQ0001: fixed\r\n  - R02：保留。\n另一条；多项！\nAC123: 用户指定\n'
        rows, original = policy.source_index(text)
        self.assertEqual([r['id'] for r in rows], ['REQ0001', 'R02', 'REQ0002', 'REQ0003'])
        self.assertEqual(rows[-1]['part'], 2)
        self.assertEqual(original, [dict(id='AC123', line=4, part=1)])
        self.assertEqual(policy.source_index('AC01: first')[0][0]['id'], 'REQ0001')
        self.assertIn('多项', policy.instructions(text))

    def test_short_refs_and_unrelated_module_ids(self):
        text = 'R1: 输入\nR2: 空值\nAC1: 保存'
        plan = draft()
        first, second = plan['acceptance_plan']['cases']
        first.update(id='AC1',requirements=['R1'])
        second.update(requirements=['R2'])
        self.assertEqual(policy.assess(plan,text,1)['status'],'ready')
        plan['prd'] = {'modules':[{'requirements':['AC99']}]}
        self.assertEqual(policy.assess(plan,text,1)['status'],'blocked')

    def test_missing_method_identified_and_task_storage_fields_required(self):
        plan = draft()
        del plan['acceptance_plan']['cases'][0]['test_method']
        issue = policy.assess(plan,TEXT,1)['issues'][0]
        self.assertIn('test_method',issue['message'])
        self.assertEqual(issue['cases'], ['AC01'])
        plan = draft()
        del plan['tasks'][0]['description']
        self.assertIn('task_definition', [i['code'] for i in policy.assess(plan,TEXT,1)['issues']])

    def test_no_silent_truncation_or_duplicate_number(self):
        for text in ('   ', 'R01: A\nR01: B', '条。'*513, 'AC01: A\nAC01: B'):
            with self.subTest(text=text[:8]), self.assertRaises(policy.PlanningIncomplete):
                policy.catalogue(text)

    def test_source_not_model_and_no_indirect_coverage(self):
        plan = bind(draft())
        self.assertEqual(traceability.matrix(plan)['requirements'], {'REQ0001': ['AC01'], 'REQ0002': ['AC02']})
        for text in [TEXT+'\nR04: 必须审批', TEXT+'\nAC03: 冲突提示']:
            report = policy.assess(draft(), text, 1, generating=True)
            self.assertEqual(report['status'], 'blocked')
            self.assertIn(report['issues'][0]['code'], ('unmapped', 'missing_original_cases'))
        changed = draft()
        changed['tasks'][0]['requirements'] = ['REQ0001', 'REQ0002']
        changed['acceptance_plan']['cases'][1]['requirements'] = ['REQ0001']
        report = policy.assess(changed, TEXT, 1)
        self.assertIn('unmapped', [i['code'] for i in report['issues']])

    def test_definition_method_unknown_ids_and_bad_result_rejected(self):
        for change in [dict(name=''), dict(action=''), dict(expected='功能正常'), dict(status='passed'),
                       dict(test_method='test_valid'), dict(test_method='test;exec'), dict(actual='already done'),
                       dict(kind='normal'), dict(requirements=['R88']), dict(test_file='tests/missing.py'),
                       dict(test_tasks=['T01']), dict(development_tasks=['T02']), dict(id='AC01')]:
            with self.subTest(change=change):
                plan = draft()
                plan['acceptance_plan']['cases'][1].update(change)
                self.assertEqual(policy.assess(plan, TEXT, 1)['status'], 'blocked')

    def test_tasks_and_test_discovery_are_not_trusted(self):
        for field, value in [('dependencies', []), ('requirements', ['AC99']), ('requirements', ['R04'])]:
            plan = draft()
            plan['tasks'][1][field] = value
            self.assertEqual(policy.assess(plan, TEXT, 2)['status'], 'blocked')
        plan = draft()
        plan['tasks'][1]['deliverables'] = ['tests/other/test_form.py']
        for case in plan['acceptance_plan']['cases']:
            case['test_file'] = 'tests/other/test_form.py'
        self.assertIn('test_scope', {i['code'] for i in policy.assess(plan, TEXT, 2)['issues']})
        plan = draft()
        plan['tasks'].append(task('T03', 'designer', ['design/ui.md']))
        self.assertIn('untested_tasks', {i['code'] for i in policy.assess(plan, TEXT, 1)['issues']})

    def test_transitive_test_dependency_and_filtered_contract(self):
        plan = draft()
        plan['tasks'].append(task('T03', 'backend', ['backend/other.py'], ['T01']))
        plan['tasks'][1]['dependencies'] = ['T03']
        plan['acceptance_plan']['cases'][1].update(development_tasks=['T03'], implementation_files=['backend/other.py'])
        plan = bind(plan)
        with TemporaryDirectory() as td:
            manager = ContextManager(Path(td), Mock(get_tasks=Mock(return_value=plan['tasks'])))
            first = manager.build(plan['tasks'][0], plan, TEXT)
            both = manager.build(plan['tasks'][1], plan, TEXT)
        self.assertIn('test_valid', first)
        self.assertNotIn('test_empty', first)
        self.assertIn('test_empty', both)
        self.assertNotIn('definition_sha256', both)

    def test_method_mismatch_despite_two_green_results(self):
        plan = bind(draft())
        file = 'tests/backend/test_form.py'
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root/file
        path.parent.mkdir(parents=True)
        for sub in (path.parent, path.parent.parent):
            (sub/'__init__.py').touch()
        path.write_text('import unittest\nclass C(unittest.TestCase):\n'
                        '    def test_valid(self): self.assertEqual("A".strip(), "A")\n'
                        '    def test_empty(self): self.assertFalse(" ".strip())\n')
        run = subprocess.run([sys.executable, '-B', '-m', 'unittest', '-v', './'+file], cwd=root,
                             env={'PYTHONNOUSERSITE':'1'}, capture_output=True, text=True, check=True, timeout=10)
        tests = dict(modules=[dict(test_files=[file], status='passed', success=True, test_count=2,
            unittest_modules={file:'tests.backend.test_form'},
            result=dict(stderr=run.stderr,stdout=run.stdout))])
        rows = traceability.matrix(plan)['cases']
        facts = dict(cases={c['id']:dict(method=c['test_method'], actual='observed value',
                       expected_sha256=c['expected_sha256'], status='passed') for c in rows})
        def status():
            evidence = dict(facts=facts, files={'business.json':receipts.sha(receipts.canonical(facts))})
            result = traceability.evaluate(plan, {file:1,'backend/form.py':1}, tests, evidence)
            return [row['status'] for row in result['cases']]
        self.assertEqual(status(), ['passed','passed'])
        facts['cases']['AC02']['method'] = 'test_valid'
        self.assertEqual(status(), ['passed','insufficient_evidence'])

    def test_legacy_no_rewrite_and_mandatory_new_policy(self):
        legacy = draft()
        before = copy.deepcopy(legacy)
        policy.validate_review(legacy, TEXT)
        self.assertEqual(legacy, before)
        with self.assertRaises(ValueError):
            policy.validate_review(legacy, TEXT, mandatory=True)
        plan = bind(draft())
        for field in ['action', 'name', 'expected', 'test_method']:
            changed = copy.deepcopy(plan)
            changed['acceptance_plan']['cases'][0][field] += '_change'
            with self.assertRaises(ValueError):
                policy.validate_review(changed, TEXT)
        with self.assertRaises(ValueError):
            policy.validate_review(plan, TEXT + '修改')

    def test_unapproved_dispatch_never_reaches_tasks(self):
        from workflows.dev_workflow_v4 import run_project, run_workflow
        plan = bind(draft())
        plan['acceptance']['review']['mapped'] = 0
        tasks = Mock()
        with TemporaryDirectory() as root, patch('workflows.dev_workflow_v4.TaskStore',return_value=tasks):
            self.assertFalse(run_workflow(root, tasks, plan, TEXT))
            result = run_project(root, plan, TEXT)
        self.assertEqual(result['routing']['role'], 'manager')
        tasks.get_tasks.assert_not_called()


class ApprovalGuards(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.store = JobStore(root/'jobs.db')
        self.key = self.store.submit('local', TEXT)['id']
        self.store.claim_next()
        self.plan = bind(draft())

    def test_save_rechecks_against_persisted_requirement(self):
        with self.store.connect() as db:
            db.execute('UPDATE jobs SET requirement=? WHERE id=?', (TEXT+'新增需求', self.key))
        with self.assertRaises(ValueError):
            self.store.save_plan(self.key, self.plan)
        self.assertIsNone(self.store.get(self.key)['plan'])

    def test_removed_policy_not_legacy_even_if_all_plan_markers_missing(self):
        self.store.save_plan(self.key, self.plan)
        with self.store.connect() as db:
            db.execute('UPDATE jobs SET plan=? WHERE id=?', (json.dumps(draft()), self.key))
        self.assertFalse(self.store.approve(self.key))

    def test_start_revalidates_without_autostart(self):
        self.store.save_plan(self.key, self.plan)
        self.assertTrue(self.store.approve(self.key))
        row = self.store.get(self.key)
        self.assertEqual(row['status'], 'awaiting_start')
        self.assertIsNone(self.store.claim_next())
        with self.store.connect() as db:
            db.execute('UPDATE jobs SET requirement=? WHERE id=?', (TEXT+'变更', self.key))
        self.assertIsNone(self.store.start(self.key, row['updated_at']))
        self.assertIsNone(self.store.claim_next())

    def test_start_requires_matching_revision(self):
        self.store.save_plan(self.key, self.plan)
        self.assertTrue(self.store.approve(self.key))
        stamp = self.store.get(self.key)['updated_at']
        self.assertIsNone(self.store.start(self.key, 'other'))
        self.assertEqual(self.store.start(self.key, stamp)['status'], 'approved')
        self.assertIsNone(self.store.start(self.key, stamp))
