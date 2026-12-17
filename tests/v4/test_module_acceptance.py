"""Local fixtures: never install packages or run project code on the host."""
from dataclasses import dataclass
import json
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from core.v4.acceptance import preflight, Unavailable
from core.v4.build_engine import BuildEngine
from core.v4.module_workspace import stage, in_module
from core.v4.package_manager import DependencyManager
from core.v4.project_detector import ProjectDetector
from core.v4.quality_gate import QualityGate
from core.v4.test_engine import TestEngine
from core.v4.test_scope import resolve_test_modules, external_tests
from core.v4.workspace_manager import WorkspaceManager


@dataclass
class Result:
    success: bool = True
    stdout: str = ''
    stderr: str = ''


class MultiTargetTest(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.temp / 'project'
        self.manager = WorkspaceManager()
        self.enterContext(patch('core.v4.package_manager.DEPENDENCY_WORK_DIR', self.temp / 'deps'))
        self.enterContext(patch('core.v4.package_manager.CACHE_DIR', self.temp / 'cache'))

    def put(self, name, text=''):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding='utf-8')
        return file

    def flutter(self, name, *, library=False, dependencies=''):
        self.put(name + '/pubspec.yaml', 'name: demo\n' + dependencies)
        self.put(name + '/pubspec.lock')
        if library:
            self.put(name + '/lib/util.dart')
        else:
            self.put(name + '/lib/main.dart')
            self.put(name + '/web/index.html')

    def products(self):
        return {m['relative_path']: m for m in ProjectDetector(self.root).detect()}

    def suites(self):
        return resolve_test_modules(self.root, ProjectDetector(self.root).detect())

    def test_wrapper_is_not_a_service_but_separate_gradle_stays(self):
        for name in ['alpha', 'beta']:
            self.flutter(name)
            self.put(name + '/android/build.gradle.kts')
            self.put(name + '/android/app/build.gradle')
        self.put('alpha/android/independent/settings.gradle')
        self.put('alpha/android/independent/build.gradle')
        self.put('server/build.gradle.kts')
        self.put('tests/requirements.txt')
        self.put('tests/ui/package.json')
        self.put('tests/apps/pubspec.yaml')
        self.put('tests/fixtures/demo/build.gradle')
        self.flutter('common', library=True)
        products = self.products()
        self.assertEqual(set(products), {'alpha','beta','common','alpha/android/independent','server'})
        self.assertEqual(products['common']['kind'], 'package')
        self.assertEqual(products['alpha']['kind'], 'flutter_web')

    def test_native_and_mini_targets_are_not_web_evidence(self):
        self.flutter('phone')
        self.put('phone/android/build.gradle.kts')
        self.put('phone/ios/Runner.xcodeproj/project.pbxproj')
        self.put('phone/android/app/src/main/AndroidManifest.xml')
        self.put('pages/app.json'); self.put('pages/project.config.json')
        self.put('phone/integration_test/flow_test.dart')
        files = [p.as_posix() for p in ProjectDetector(self.root).paths()]
        plan = {'tasks':[{'deliverables':files}]}
        report = preflight(plan, {'flutter':'installed','java_gradle':'installed'})
        self.assertEqual(set(report['blockers']), {'native','mini_program','device'})
        self.assertIn('java_gradle', report['stacks'])
        gate = QualityGate.__new__(QualityGate)
        gate.log_root = self.temp / 'log'; gate.builder = Mock(); gate.tester = Mock()
        self.assertEqual(gate.run(self.root)['status'], 'verification_incomplete')
        gate.builder.build_project.assert_not_called(); gate.tester.test_project.assert_not_called()

    def test_test_manifest_cannot_supply_app_or_its_lockfile(self):
        plan = {'tasks':[{'deliverables':['src/main.ts','tests/package.json', 'phone/pubspec.yaml',
                                          'tests/phone/pubspec.yaml', 'tests/phone/pubspec.lock']}]}
        result = preflight(plan, {'nodejs':'installed','flutter':'installed'})
        self.assertEqual(set(result['blockers']), {'nodejs','flutter'})

    def test_staged_local_packages_have_correct_paths_and_fingerprint(self):
        self.flutter('ui/a', dependencies='dependencies: {lib: {path: ../lib}}')
        self.flutter('ui/lib', library=True, dependencies='dependencies: {base: {path: ../../base}}')
        self.flutter('base', library=True)
        self.flutter('ui/other')
        self.put('ui/lib/.env', 'PRIVATE=1'); self.put('ui/lib/.env.example','KEY=\n')
        self.put('ui/lib/.npmrc'); self.put('ui/lib/private.pem'); self.put('ui/lib/test/leak_test.dart')
        self.put('other/unrelated.txt'); self.put('ui/lib/link').unlink()
        (self.root/'ui/lib/link').symlink_to(self.root/'other/unrelated.txt')
        before = self.manager.hashes(self.root)
        out = self.temp / 'copy'
        _, cwd = stage(self.manager, self.products()['ui/a'], out)
        self.assertEqual(cwd, out / 'ui/a')
        self.assertTrue((cwd / '../lib/lib/util.dart').is_file()); self.assertTrue((out / 'base/lib/util.dart').is_file())
        self.assertEqual((out/'ui/lib/.env.example').read_bytes(),b'KEY=\n')
        for name in ['ui/other','ui/lib/.env','ui/lib/link','ui/lib/private.pem','ui/lib/.npmrc','ui/lib/test','other']:
            self.assertFalse((out / name).exists(), name)
        self.assertEqual(before, self.manager.hashes(self.root))
        dm = DependencyManager()
        def fingerprint(base):
            return dm.inspect(base/'ui/a','flutter',project_root=base)['fingerprint']
        self.assertEqual(fingerprint(self.root), fingerprint(out))
        self.put('base/pubspec.lock', 'changed')
        self.assertNotEqual(fingerprint(self.root), fingerprint(out))

    def test_missing_path_never_reaches_executor(self):
        self.flutter('ui/a', dependencies='dependencies: {lib: {path: ../../../outside}}')
        with self.assertRaises(Unavailable):
            stage(self.manager, self.products()['ui/a'], self.temp/'copy')

    def test_unsafe_template_in_dependency_is_still_blocked(self):
        self.flutter('app', dependencies='dependencies: {lib: {path: ../lib}}')
        self.flutter('lib', library=True); self.put('lib/.env.example','TOKEN=notempty')
        with self.assertRaises(ValueError):
            stage(self.manager, self.products()['app'], self.temp/'copy')

    def test_node_file_dependency_and_cwd_are_not_shell_text(self):
        name = 'frontend/app$(echo BAD)'
        self.put(name+'/package.json', json.dumps({'dependencies':{'ui':'file:../ui'}}))
        self.put('frontend/ui/package.json','{}'); self.put('frontend/ui/index.js')
        out = self.temp/'out'; _, cwd = stage(self.manager, self.products()[name], out)
        command = in_module(['npm','test'], out, cwd)
        self.assertNotIn(name, command[2]); self.assertEqual(command[-3:], ['/workspace/'+name,'npm','test'])
        self.assertTrue((cwd/'../ui/index.js').is_file())

    def test_test_harness_keeps_only_assigned_tests_and_companion_contracts(self):
        self.put('tests/ui/package.json','{"scripts":{"test":"node --test"}}')
        self.put('tests/ui/playwright.config.ts')
        for name in ['one','two']:
            self.put('ui/'+name+'/package.json','{}'); self.put('ui/'+name+'/index.html')
            self.put('tests/ui/'+name+'/page.spec.ts'); self.put('tests/ui/'+name+'/test_page.py')
        self.put('server/main.py');self.put('tests/server/test_api.py')
        suites = self.suites()
        self.assertEqual(len(suites),5)
        self.assertEqual(len({p for m in suites for p in m['assigned_tests']}),5)
        for i, row in enumerate(suites):
            out = self.temp/str(i); _, cwd = stage(self.manager,row,out,testing=True)
            self.assertEqual(len(row['assigned_tests']),1)
            self.assertTrue((out/row['assigned_tests'][0]).is_file())
            if row['language']=='nodejs':
                self.assertEqual(cwd,out/'tests/ui'); self.assertTrue((cwd/'playwright.config.ts').is_file())
                self.assertTrue((out/row['relative_path']/'index.html').is_file())
            for m in suites:
                if m is not row:
                    self.assertFalse((out/m['assigned_tests'][0]).exists())

    def test_dart_tests_and_device_cases_are_distinct(self):
        for name in ('one','two','core'):
            self.flutter('apps/'+name,library=name=='core')
            self.put('tests/apps/test/'+name+'_test.dart')
        self.put('tests/apps/pubspec.yaml','name: suites\ndependencies:\n'+''.join(
            f'  {n}: {{path: ../../apps/{n}}}\n' for n in ('one','two','core')))
        self.put('tests/apps/integration_test/one_checkout_test.dart')
        rows = self.suites();self.assertEqual(len(rows),4)
        for i,row in enumerate(rows):
            self.assertEqual(len(row['assigned_tests']),1)
            if row['suite']=='device':
                self.assertEqual(TestEngine.__new__(TestEngine).test_module(row)['status'],'unverified')
                continue
            out=self.temp/str(i); _, cwd=stage(self.manager,row,out,testing=True)
            self.assertEqual(cwd,out/'tests/apps'); self.assertEqual(len(list(out.rglob('*_test.dart'))),1)
            self.assertTrue((out / row['assigned_tests'][0]).is_file())
        self.put('tests/apps/pubspec.yaml','name: unrelated')
        with self.assertRaises(Unavailable):
            stage(self.manager, next(m for m in rows if m['suite']=='unit'),self.temp/'bad',testing=True)

    def test_ambiguous_or_absent_tests_never_count_as_coverage(self):
        for name in ['app','app_pro']:
            self.flutter('mobile/'+name)
        self.put('tests/mobile/pubspec.yaml','name: tests')
        self.put('tests/mobile/test/app_pro_test.dart'); self.put('tests/mobile/test/unrelated_test.dart')
        engine=TestEngine.__new__(TestEngine)
        rows=self.suites()
        self.assertEqual([engine.test_module(m)['status'] for m in rows],['no_tests','no_tests','unverified'])
        self.assertEqual(len(rows[-1]['assigned_tests']),2)

    def test_external_unit_placement_and_zero_test_command(self):
        self.flutter('phone');self.put('tests/phone/test/ui_test.dart')
        row, = self.suites();out=self.temp/'out'
        stage(self.manager,row,out,testing=True,extra=external_tests(row))
        self.assertTrue((out/'test/ui_test.dart').exists());self.assertFalse((out/'test/test').exists())
        engine=TestEngine.__new__(TestEngine); engine.images=Mock();engine.storage=Mock();engine.workspace=self.manager
        engine.executor=Mock(); engine.executor.sandbox.prepare_workspace.return_value=self.temp/'test'
        engine.executor.execute.return_value=Result(stdout='00:01 +0: All tests passed!')
        with patch('core.v4.test_engine.local_image',return_value={'id':'fixture','image':'fixture'}), \
             patch('core.v4.test_engine.prepare_command',side_effect=lambda *a,**kw:a[3]):
            report=engine.test_module(row)
        self.assertEqual(report['status'],'no_tests');self.assertFalse(report['success'])

    def test_library_analyzed_not_web_built(self):
        self.flutter('pkg',library=True)
        engine=BuildEngine.__new__(BuildEngine);engine.images=Mock();engine.storage=Mock();engine.workspace=self.manager
        engine.executor=Mock();engine.executor.sandbox.prepare_workspace.return_value=self.temp/'lib'
        engine.executor.execute.return_value=Result()
        with patch('core.v4.build_engine.local_image',return_value={'id':'fixture','image':'fixture'}), \
             patch('core.v4.build_engine.prepare_command',side_effect=lambda *a,**kw:a[3]):
            report=engine.build_module(self.products()['pkg'])
        self.assertEqual(report['command'],['flutter','analyze','--no-pub','lib'])
        self.assertEqual(report['verification'],'package_analysis')

    def test_static_site_keeps_workdir_and_cannot_borrow_design_contract(self):
        self.put('public/index.html')
        self.put('design/index.html')
        self.put('tests/design/test_prototype.py')
        self.put('tests/public/test_index.py')
        row, = [r for r in self.suites() if r['relative_path']=='public']
        out = self.temp / 'site'
        _, cwd = stage(self.manager, row, out, testing=True, extra=external_tests(row))
        self.assertTrue((cwd / 'index.html').is_file())
        self.assertTrue((cwd / 'tests/test_index.py').is_file())
        self.assertFalse(list(out.rglob('test_prototype.py')))
