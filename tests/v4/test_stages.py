"""Synthetic projects only: no network, real station, worker, device or model."""
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from core.v4 import acceptance, receipts, stage_checks, stages
from core.v4.run_control import request_cli, snapshot
from core.v4.task_store import TaskStore
from workflows import dev_workflow_v4 as wf


def task(key, role, files, *deps):
    return dict(id=key, title=key, description='sample', role=role, deliverables=files, dependencies=list(deps))


API = task('api', 'backend', ['backend/main.py'])
TEST = task('qa', 'tester', ['tests/backend/test_main.py'], 'api')
MINI = task('mini', 'frontend_h5', ['frontend/h5/wx/app.json', 'frontend/h5/wx/project.config.json'], 'api')
NATIVE = task('app', 'frontend_app', ['frontend/app/client/pubspec.yaml', 'frontend/app/client/pubspec.lock',
    'frontend/app/client/lib/main.dart', 'frontend/app/client/web/index.html',
    'frontend/app/client/android/app/src/main/AndroidManifest.xml', 'frontend/app/client/ios/Runner.xcodeproj/project.pbxproj'], 'api')
DEVICE = task('device', 'tester', ['tests/frontend/app/integration_test/client_test.dart'], 'app')
END = task('join', 'tester', ['tests/e2e/test_all.py'], 'qa', 'device', 'mini')
PLAN = dict(tasks=[END, DEVICE, NATIVE, MINI, TEST, API])
ALL = {'android', 'ios', 'mini_program', 'wechat_android', 'wechat_ios', 'device_android', 'device_ios'}
WX = {'mini_program', 'wechat_android', 'wechat_ios'}
LOCAL = dict(status='passed', builds=1, tests=2)


def flight(plan, **kwargs):
    return acceptance.preflight(plan, {s: 'installed' for s in acceptance.required_stacks(plan)}, **kwargs)


def groups(data):
    return {g['id']: set(g['tasks']) for g in data['groups']}


def waiting(data):
    return {key for group in data['groups'] for key in group['waiting']}


class Planning(TestCase):
    def setUp(self):
        self.ready = set()
        self.enterContext(patch.object(receipts, 'ready', side_effect=self.ready.__contains__))

    def test_topological_closure_atomic_mixed_and_mirrored_paths(self):
        after = task('after', 'backend', ['backend/client.py'], 'mini')
        mirror = task('mirror', 'tester', ['tests/frontend/h5/wx/test_index.py'])
        both = task('both', 'tester', ['tests/frontend/h5/wx/test_page.py', 'tests/frontend/app/test/unit_test.dart'])
        child = task('child', 'tester', ['tests/test_other.py'], 'after', 'app')
        shared = task('shared', 'frontend_app', ['frontend/app/shared/lib/base.dart'])
        plan = dict(tasks=[child, both, after, mirror, shared, *PLAN['tasks']])
        before = deepcopy(plan)
        data = stages.preview(plan)
        self.assertEqual(plan, before)
        self.assertEqual(groups(data), dict(base={'api','qa'}, mini_program={'after','mini','mirror'},
                                         app={'shared','app','device'}, integration={'join','child','both'}))
        self.assertEqual(data, stages.schedule(plan, flight(plan)))
        self.assertEqual(len(waiting(data)), 9)
        self.ready.update(WX)
        self.assertEqual(waiting(stages.preview(plan)), {'shared','app','device','join','child','both'})
        self.ready.update(ALL)
        self.assertFalse(waiting(stages.preview(plan)))

    def test_no_fake_stations_or_unsupported_blockers(self):
        for issue in ['traceability', 'nodejs', 'python', 'unexpected']:
            ready = flight(PLAN)
            ready['blockers'][issue] = 'blocked'
            self.assertIsNone(stages.schedule(PLAN, ready))
        for mutate in [lambda rows: rows.pop(), lambda rows: rows.append(rows[0]),
                       lambda rows: rows[0].update(ready=1),lambda rows: rows[0].update(target='elsewhere')]:
            ready = flight(PLAN)
            mutate(ready['stations'])
            self.assertIsNone(stages.schedule(PLAN, ready))
        plan = dict(targets=['mini_program'], tasks=[API,TEST])
        self.assertIsNone(stages.schedule(plan, flight(plan)))
        self.assertIsNone(stages.preview(plan))

    def test_offline_sibling_cannot_mask_a_missing_native_project(self):
        no_ios = dict(NATIVE, deliverables=NATIVE['deliverables'][:-1])
        unowned = task('extra', 'frontend_app', ['frontend/app/other/pubspec.yaml',
                       'frontend/app/other/pubspec.lock', 'frontend/app/other/lib/main.dart'])
        for plan in [dict(tasks=[API, no_ios], targets=['android', 'ios']),
                     dict(tasks=[API, NATIVE, unowned]),
                     dict(tasks=[API, NATIVE], targets=['React Native'])]:
            ready = flight(plan)
            self.assertEqual(set(ready['blockers']), {'native'})
            self.assertTrue(any(not r['ready'] for r in ready['stations']))
            self.assertIsNone(stages.schedule(plan, ready))

    def test_invalid_and_untrusted_preview_never_activates(self):
        for plan in [None, {}, {'tasks': [API, API]}, {'tasks': [{'id': []}]},
                     {'tasks':[dict(API,dependencies=['missing'])]}, {'tasks':[dict(API,id='<foo>')]},
                     {'tasks':[dict(API,deliverables=['backend/.env'])]}]:
            self.assertIsNone(stages.preview(plan))
        fake = dict(PLAN, stage_preview={'groups':[]}, stages={'blockers':[]}, acceptance={'stations':[]})
        self.assertEqual(stages.preview(fake), stages.preview(PLAN))

    def test_single_missing_device_holds_whole_app_not_mini(self):
        self.ready.update(ALL-{'device_ios'})
        data = stages.schedule(PLAN, flight(PLAN))
        self.assertEqual(data['blockers'], ['device'])
        self.assertEqual(waiting(data), {'app','device','join'})


class LocalChecks(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / 'main.py').write_text('print(1)')
        self.build = self.enterContext(patch.object(stage_checks.BuildEngine, 'build_project'))
        self.tests = self.enterContext(patch.object(stage_checks.TestEngine, 'test_project'))
        self.build.return_value = dict(total=1, passed=1, failed=0, success=True)

    def test_missing_or_skipped_unittest_proof_is_not_a_pass(self):
        for language in ('python', 'static_web'):
            for evidence in [None, {}, dict(passed_tests=1), dict(passed_tests=1, skipped_tests=1),
                             dict(passed_tests=2, skipped_tests=0), dict(passed_tests=True, skipped_tests=0),
                             dict(passed_tests=1, skipped_tests=0)]:
                row = dict(language=language, status='passed', success=True, test_count=1, case_evidence=evidence)
                self.tests.return_value = dict(total=1, success=True, failed=0, modules=[row])
                valid = evidence and type(evidence.get('passed_tests')) is int and evidence == dict(passed_tests=1, skipped_tests=0)
                check = stage_checks._local(self.root)
                self.assertEqual(check['status'], 'passed' if valid else 'verification_incomplete')
                self.assertEqual(check['tests'], 1 if valid else 0)

    def test_no_tests_failures_and_missing_dependencies(self):
        for status, expected in [('no_tests', 'verification_incomplete'), ('unverified', 'verification_incomplete'),
                                 ('failed', 'failed'), ('environment_unavailable', 'environment_unavailable')]:
            self.tests.return_value = dict(total=1, success=False, failed=int(status=='failed'),
                environment_unavailable=int(status=='environment_unavailable'), modules=[dict(status=status, success=False)])
            self.assertEqual(stage_checks._local(self.root)['status'], expected)
        self.tests.return_value = dict(total=1, success=True, failed=0, modules=[
            dict(language='nodejs', status='passed', success=True, test_count=0)])
        self.assertEqual(stage_checks._local(self.root)['status'], 'verification_incomplete')

    def test_build_failure_or_missing_environment_does_not_test(self):
        for errors, expected in [({}, 'failed'), ({'dependency_error': 1}, 'environment_unavailable')]:
            self.build.return_value = dict(total=1, success=False, passed=0, failed=1, error_counts=errors)
            self.assertEqual(stage_checks._local(self.root)['status'], expected)
        self.build.return_value = dict(total=0, success=True, passed=0, failed=0)
        self.assertEqual(stage_checks._local(self.root)['status'], 'verification_incomplete')
        self.tests.assert_not_called()


class Graph(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = TaskStore(self.root)
        self.plan = deepcopy(PLAN)
        for t in self.plan['tasks']:
            self.store.add_task(t)
        (self.root/'docs').mkdir()
        (self.root/'docs/project_v3.json').write_text(json.dumps(self.plan))
        (self.root/'docs/requirements.md').write_text('sample')
        self.ready = set()
        self.enterContext(patch.object(receipts, 'ready', side_effect=self.ready.__contains__))
        self.enterContext(patch.object(wf.StorageManager, 'check_ready'))
        self.preflight = self.enterContext(patch.object(wf, 'preflight', side_effect=flight))
        self.delivery = self.enterContext(patch.object(wf, 'DeliveryPipeline'))
        self.delivery.return_value.run.return_value = dict(success=False, status='verification_incomplete')
        self.local = self.enterContext(patch('core.v4.stage_checks._local', side_effect=self.local_check))
        self.invoke = self.enterContext(patch.object(wf.LimitedModelRouter, 'invoke', side_effect=self.answer))
        self.issued = []

    def answer(self, role, prompt):
        current, = [t for t in self.store.get_tasks() if t['role']==role and t['status']=='running']
        self.issued.append(current['id'])
        return json.dumps({'files':[dict(path=f,content='{}\n' if f.endswith('.json') else '# sample\n')
                                    for f in current['deliverables']]})

    def local_check(self, snapshot_root):
        self.assertNotEqual(snapshot_root, self.root)
        self.assertEqual({f.relative_to(snapshot_root).as_posix() for f in snapshot_root.rglob('*') if f.is_file()},
                         {'backend/main.py','tests/backend/test_main.py'})
        return LOCAL.copy()

    def run_graph(self, **kwargs):
        return wf.run_project(self.root, self.plan, 'sample', **kwargs)

    def test_wait_resume_without_regeneration_then_full_gate(self):
        first = self.run_graph()
        self.assertEqual(first['status'], 'stage_waiting')
        self.assertFalse(first['success'])
        self.assertEqual(first['stages']['check'], LOCAL)
        self.assertEqual(waiting(first['stages']), {'mini','app','device','join'})
        self.assertEqual(self.issued, ['api','qa'])
        self.assertEqual(self.store.summary(), {'completed':2,'pending':4})
        self.assertEqual(snapshot(self.root)['status'], 'stage_waiting')
        self.assertNotIn('delivery', first)
        saved = self.store.get_tasks()
        again = self.run_graph(retry_failed=True)
        self.assertEqual(again['thread_id'],first['thread_id'])
        self.assertTrue(again['stages']['check']['reused'])
        self.assertEqual(saved, self.store.get_tasks())
        self.ready.update(WX)
        second = self.run_graph(retry_failed=True)
        self.assertEqual(second['thread_id'],first['thread_id'])
        self.assertEqual(second['status'],'stage_waiting')
        self.assertEqual(waiting(second['stages']),{'app','device','join'})
        self.assertEqual(self.issued, ['api','qa','mini'])
        self.local.assert_called_once()
        self.delivery.assert_not_called()
        self.ready.update(ALL)
        last = self.run_graph(retry_failed=True)
        self.assertEqual(last['thread_id'], first['thread_id'])
        self.assertFalse(last['success'])
        self.assertEqual(last['status'], 'verification_incomplete')
        self.assertEqual(self.issued,['api','qa','mini','app','device','join'])
        self.assertTrue(all(t['attempts']==1 for t in self.store.get_tasks()))
        self.assertEqual(self.delivery.call_args.kwargs['approved_plan'],self.plan)
        self.assertEqual(len(self.delivery.call_args.kwargs['expected_outputs']),sum(len(t['deliverables']) for t in PLAN['tasks']))
        self.delivery.return_value.run.assert_called_once_with(self.root)

    def test_automatic_quota_resume_does_not_add_newly_ready_targets(self):
        from providers.failures import ProviderFailure
        def wait(role, prompt):
            if role == 'tester':
                raise ProviderFailure('provider_quota', 'codex')
            return self.answer(role, prompt)
        self.invoke.side_effect = wait
        active = lambda stage: None
        first = self.run_graph(control=active)
        self.assertEqual(first['status'], 'quota_waiting')
        self.assertEqual(self.issued, ['api'])
        self.local.assert_not_called()
        self.ready.update(ALL)
        self.invoke.side_effect = self.answer
        second = self.run_graph(control=active, auto_thread=first['thread_id'])
        self.assertEqual(second['status'], 'stage_waiting')
        self.assertEqual(waiting(second['stages']), {'mini', 'app', 'device', 'join'})
        self.assertEqual(self.issued, ['api', 'qa'])
        self.delivery.assert_not_called()
        final = self.run_graph(control=active)
        self.assertEqual(final['thread_id'], first['thread_id'])
        self.assertEqual(self.issued, ['api', 'qa', 'mini', 'app', 'device', 'join'])
        self.assertEqual(final['status'], 'verification_incomplete')

    def test_ready_app_branch_need_not_wait_for_independent_mini(self):
        self.ready.update(ALL - WX)
        report = self.run_graph()
        self.assertEqual(self.issued,['api','qa','app','device'])
        self.assertEqual(waiting(report['stages']),{'mini','join'})
        self.assertEqual(report['status'],'stage_waiting')
        self.delivery.assert_not_called()

    def test_all_ready_has_one_full_gate_not_two_suites(self):
        self.ready.update(ALL)
        self.delivery.return_value.run.return_value=dict(success=True,status='delivered')
        self.assertTrue(self.run_graph()['success'])
        self.assertEqual(self.issued,['api','qa','mini','app','device','join'])
        self.local.assert_not_called()
        self.delivery.return_value.run.assert_called_once_with(self.root)

    def test_revoked_station_before_phase_waits_and_new_station_needs_restart(self):
        self.ready.update(WX)
        def change(role, prompt):
            self.ready.clear()
            self.ready.update(ALL - WX)
            return self.answer(role, prompt)
        self.invoke.side_effect = change
        result = self.run_graph()
        self.assertEqual(self.issued, ['api', 'qa'])
        self.assertEqual(result['status'], 'stage_waiting')
        self.assertEqual(waiting(result['stages']), {'mini', 'app', 'device', 'join'})
        self.assertEqual(set(result['stages']['blockers']), {'mini_program', 'device', 'native'})
        self.delivery.assert_not_called()

    def test_cached_phase_never_authorizes_a_changed_input(self):
        self.run_graph()
        (self.root / 'docs/requirements.md').write_text('changed')
        with self.assertRaises(ValueError):
            self.run_graph(retry_failed=True)
        self.local.assert_called_once()
        self.delivery.assert_not_called()

    def test_snapshot_rejects_mutation_and_never_publishes(self):
        def replace(path):
            (path / 'backend/main.py').write_text('changed')
            return LOCAL.copy()
        self.local.side_effect = replace
        with self.assertRaisesRegex(ValueError, '快照已变更'):
            self.run_graph()
        self.assertEqual(snapshot(self.root)['status'], 'interrupted')
        self.assertEqual((self.root / 'backend/main.py').read_text(), '# sample\n')
        self.local.side_effect = self.local_check
        self.assertEqual(self.run_graph()['status'], 'stage_waiting')
        self.assertEqual(self.local.call_count, 2)
        self.delivery.assert_not_called()

    def test_nonterminal_blockers_and_manual_rebase_stay_closed(self):
        for options in [dict(accept_existing=True),dict(new_release=True)]:
            self.assertEqual(self.run_graph(**options)['status'],'environment_unavailable')
        for flag, status in [('traceability','verification_incomplete'),('nodejs','environment_unavailable')]:
            result=flight(self.plan);result['blockers'][flag]='missing'
            self.preflight.side_effect=None;self.preflight.return_value=result
            self.assertEqual(self.run_graph()['status'],status)
        self.invoke.assert_not_called();self.delivery.assert_not_called();self.local.assert_not_called()

    def test_real_failure_not_waiting_and_retry_only_eligible(self):
        self.invoke.side_effect=RuntimeError('synthetic failure')
        report=self.run_graph()
        self.assertEqual(report['status'],'generation_failed')
        self.assertEqual(self.store.summary(),dict(failed=1,blocked=1,pending=4))
        self.assertTrue(all(t['attempts']==0 for t in self.store.get_tasks() if t['id']!='api'))
        self.invoke.side_effect=self.answer
        self.assertEqual(self.run_graph(retry_failed=True)['status'],'stage_waiting')
        self.assertEqual(self.issued, ['api','qa'])
        self.delivery.assert_not_called()

    def test_changed_completed_file_and_unowned_deferred_file_refuse_resume(self):
        self.run_graph();self.ready.update(ALL)
        for name in ['backend/main.py','frontend/h5/wx/app.json']:
            f=self.root/name;f.parent.mkdir(parents=True,exist_ok=True);f.write_text('# changed')
            self.assertEqual(self.run_graph()['status'],'integrity_failed')
            self.assertEqual(self.issued,['api','qa'])
            if name=='backend/main.py':f.write_text('# sample\n')
        self.delivery.assert_not_called()

    def test_plan_and_requirements_rechecked_before_generation(self):
        for file in ['requirements.md','project_v3.json']:
            path=self.root/'docs'/file;original=path.read_text();path.write_text('{}')
            with self.assertRaises(ValueError):self.run_graph()
            path.write_text(original)
        self.invoke.assert_not_called()

    def test_pause_and_cancel_during_check(self):
        def pause(path):
            self.assertTrue(request_cli(self.root,'pause'))
            return self.local_check(path)
        self.local.side_effect=pause
        first=self.run_graph();self.assertEqual(first['status'],'paused')
        self.local.side_effect=self.local_check
        second=self.run_graph();self.assertEqual(second['status'],'stage_waiting')
        self.assertEqual(first['thread_id'],second['thread_id']);self.assertEqual(self.issued,['api','qa'])
        self.assertTrue(request_cli(self.root,'cancel'));self.assertEqual(snapshot(self.root)['status'],'cancelled')
        self.delivery.assert_not_called()

    def test_local_failure_is_not_cached_as_pass_or_published(self):
        self.local.side_effect=[dict(LOCAL,status='failed'),dict(LOCAL,status='environment_unavailable'),
                                dict(LOCAL,status='verification_incomplete')]
        for status in ['quality_failed','environment_unavailable','stage_waiting']:
            value=self.run_graph();self.assertFalse(value['success']);self.assertEqual(value['status'],status)
        self.assertEqual(self.issued,['api','qa']);self.delivery.assert_not_called()

    def test_waiting_thread_cannot_change_owner(self):
        self.run_graph()
        with self.assertRaises(RuntimeError):self.run_graph(control=lambda stage:None)
        self.delivery.assert_not_called()
