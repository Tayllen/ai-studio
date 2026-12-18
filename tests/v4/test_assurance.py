"""All signatures are ephemeral and synthetic; these tests never claim hardware availability."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from agents.reviewer.independent import review, DOMAINS, signed_review
from core.v4 import assurance, receipts, target_matrix, traceability
from core.v4.acceptance import preflight
from core.v4.artifact_manager import ArtifactManager
from core.v4.quality_gate import QualityGate
from core.v4.workspace_manager import WorkspaceManager
from tools.assurance_station import seal, requests, run_job, device_info, stage_device, check_material


def test_plan():
    return {'tasks':[{'id':'T001','role':'backend','deliverables':['backend/calc.py'],'requirements':['R01-R02']},
                     {'id':'T002','role':'tester','deliverables':['tests/backend/test_calc.py'],'requirements':['AC01']}],
            'acceptance_plan':{'case_count':1,'cases':[dict(id='AC01',requirements=['R01'],development_tasks=['T001'],
                implementation_files=['backend/calc.py'],test_tasks=['T002'],test_file='tests/backend/test_calc.py',expected='42')]}}


def facts(plan, method='test_calc', **links):
    expected = plan['acceptance_plan']['cases'][0]['expected']
    return dict(cases={'AC01':dict(method=method,status='passed',actual='observed expected result',
                                   expected_sha256=receipts.sha(expected.encode()))},coverage=links)


def audit():
    return dict(independent=True, open_findings=0, domains={x:'passed' for x in DOMAINS})


def sign(store, binding, details, files):
    role = binding['role']
    with TemporaryDirectory() as td:
        base = Path(td)
        material = base/'material'; material.mkdir()
        key = base/'tmp-key'
        (store/'keys').mkdir(parents=True,exist_ok=True)
        pub = store/'keys'/(role+'.der')
        subprocess.run(['/usr/bin/openssl','genpkey','-algorithm','Ed25519','-out',str(key)], check=True)
        subprocess.run(['/usr/bin/openssl','pkey','-in',str(key),'-pubout','-outform','DER','-out',str(pub)],check=True)
        for name, data in files.items():
            (material/name).write_bytes(data)
        return seal(binding, details, material, key, store/'receipts')


class AssuranceTests(TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.tmp/'sample'; self.store = self.tmp/'store'
        self.enterContext(patch.object(receipts,'STORE',self.store))
        self.enterContext(patch('core.v4.artifact_manager.ARTIFACT_DIR',self.tmp/'artifacts'))
        self.plan = test_plan()
        for file, value in [('docs/project_v3.json',json.dumps(self.plan)),('backend/calc.py','x = 42'),
                            ('tests/backend/test_calc.py','def test_calc(): pass')]:
            src = self.root/file;src.parent.mkdir(parents=True, exist_ok=True);src.write_text(value)
        self.hashes = WorkspaceManager().hashes(self.root)
        self.source = WorkspaceManager.fingerprint(self.hashes)
        self.enterContext(patch('core.v4.quality_gate.ARCHIVE_LOG_DIR', self.tmp/'logs'))
        self.gate = QualityGate.__new__(QualityGate);self.gate.log_root = self.tmp/'logs/quality'
        self.gate.builder = Mock();self.gate.tester = Mock()
        self.gate.builder.build_project.return_value = {'success':True,'passed':1,'modules':[]}
        self.gate.tester.test_project.return_value = {'success':True,'passed':1,'modules':[
            dict(test_files=['tests/backend/test_calc.py'],success=True,status='passed',test_count=1,
                 unittest_modules={'tests/backend/test_calc.py':'tests.backend.test_calc'},
                 result={'stderr':'test_calc (tests.backend.test_calc.Math.test_calc) ... ok\n\n'
                                  + '-' * 70 + '\nRan 1 test in 0.200s\n\nOK\n'})]}

    def approve(self,method='test_calc'):
        doc = facts(self.plan,method,R02=['AC01'])
        sign(self.store,receipts.binding('sample',self.source,'business','cases'),doc,{'business.json':receipts.canonical(doc)})
        return sign(self.store,receipts.binding('sample',self.source,'review','source'),audit(),{'review.md':b'synthetic review'})

    def test_distinct_role_source_and_material_binding(self):
        folder = self.approve()
        load = lambda project: receipts.receipt(project,self.source,'review','source')
        self.assertIsNotNone(load('sample')); self.assertIsNone(load('other'))
        self.assertIsNone(receipts.receipt('sample','0'*64,'review','source'))
        self.assertIsNone(receipts.receipt('sample',self.source,'business','source'))
        (folder/'review.md').write_bytes(b'changed')
        self.assertIsNone(load('sample'))

    def test_symlinked_and_expired_receipts_rejected(self):
        folder = self.approve()
        with patch.object(receipts.time,'time',return_value=9999999999):
            self.assertIsNone(receipts.receipt('sample',self.source,'review','source'))
        key = folder/'receipt.sig'; key.rename(folder/'original');key.symlink_to(folder/'original')
        self.assertIsNone(receipts.receipt('sample',self.source,'review','source'))

    def test_no_generated_report_can_supply_independent_checks(self):
        file = self.root/'tests/report.json';file.write_text('{"status":"passed","independent":true}')
        q = self.gate.run(self.root)
        self.assertEqual(q['status'],'verification_incomplete');self.assertIn('independent_review',q['assurance']['blockers'])
        self.assertIn('business_evidence',q['assurance']['blockers'])
        self.assertIn('unmapped_requirements',q['assurance']['blockers'])

    def test_mismatched_method_is_not_verification(self):
        self.approve('test_something_else')
        self.assertEqual(self.gate.run(self.root)['assurance']['trace']['cases'][0]['status'],'insufficient_evidence')

    def test_false_passing_or_skipped_line_fails(self):
        self.approve()
        row = self.gate.tester.test_project.return_value['modules'][0]
        row['result']['stderr']='test_calc (tests.backend.test_other.Math.test_calc) ... ok\n'
        self.assertFalse(self.gate.run(self.root)['success'])
        row['result']['stderr']='test_calc (tests.backend.test_calc.Math.test_calc) ... skipped\n'
        self.assertFalse(self.gate.run(self.root)['success'])

    def test_pass_release_reuse_and_revoke(self):
        from dashboard.backend.services.release_files import open_release,ReleaseFiles
        folder = self.approve();q = self.gate.run(self.root);self.assertTrue(q['success'],q)
        am = ArtifactManager();am.storage=Mock();repair=dict(success=True,status='passed',quality=q)
        d=am.deliver(self.root,repair);self.assertTrue(d['release_id'].startswith('release_v44e_'))
        self.assertTrue(am.lookup(self.root,self.hashes)['reused'])
        with open_release(am.root,'sample',d['release_id']) as fd:
            release=ReleaseFiles(fd,'sample',d['release_id']);release.check_members()
        q['assurance']['trace']['cases'][0]['status']='not_run'
        with self.assertRaises(RuntimeError):am.deliver(self.root,repair)
        (folder/'review.md').write_bytes(b'not matching')
        with self.assertRaises(RuntimeError):am.lookup(self.root,self.hashes)

    def test_unproven_legacy_acceptance_never_reused(self):
        am=ArtifactManager();am.storage=Mock()
        q=dict(success=True,status='passed',build=dict(success=True,passed=1),tests=dict(success=True,passed=1))
        with self.assertRaises(RuntimeError):am.deliver(self.root,dict(success=True,status='passed',quality=q))
        self.assertIsNone(am.lookup(self.root,self.hashes))

    def test_same_identity_cannot_review_and_accept(self):
        self.assertFalse(signed_review(dict(signer='same',facts=audit(),files={'review.md':'ok'}),dict(signer='same')))

    def test_unreviewed_data_and_skipped_tests_never_green(self):
        path=self.root/'backend/calc.py'
        path.write_text('password="private-demo-only"\n')
        result=review(self.root,WorkspaceManager().hashes(self.root));self.assertEqual(result['status'],'blocked')
        self.assertNotIn('private-demo-only',json.dumps(result))

    def test_intervals_missing_requirements_and_duplicate_case(self):
        self.assertEqual(traceability.ids(['T038-T064']),{f'T{i:03}' for i in range(38,65)})
        self.assertEqual(traceability.matrix(self.plan)['unmapped'],['R02'])
        for token in ['T007-T001','T003-A009','T0000-T9999']:
            with self.assertRaises(ValueError):traceability.ids([token])
        cases=self.plan['acceptance_plan'];cases['cases']*=2;cases['case_count']=2
        self.assertIn('traceability',preflight(self.plan,{'python':'installed'})['blockers'])

    def test_missing_test_owner_fails(self):
        self.plan['tasks'][1]['role']='backend'
        with self.assertRaises(ValueError):traceability.matrix(self.plan)

    def test_device_and_channel_counts_and_unready_station(self):
        files=[]
        for app in ['one','two']:
            files += [f'{app}/pubspec.yaml',f'{app}/pubspec.lock',f'{app}/lib/main.dart',f'{app}/web/index.html',
                      f'{app}/android/app/src/main/AndroidManifest.xml',f'{app}/ios/Runner.xcodeproj/project.pbxproj',
                      f'{app}/mini/project.config.json',f'{app}/mini/app.json',f'tests/integration_test/{app}_test.dart']
        plan={'tasks':[{'deliverables':files}]}
        r=preflight(plan,{'flutter':'installed'});self.assertEqual(len(r['stations']),14)
        self.assertEqual(set(r['blockers']),{'native','device','mini_program'})
        with patch.object(receipts,'ready',side_effect=lambda k:k!='ios'):
            r=preflight(plan,{'flutter':'installed'});self.assertEqual(set(r['blockers']),{'native'})
        self.assertTrue(all(row['status']=='unverified' for row in target_matrix.collect('sample',self.source,r['stations'])))

    def test_verified_readiness_is_not_an_app_result(self):
        bind=receipts.binding('station',receipts.READY,'ios','readiness')
        sign(self.store,bind,dict(checked=True,toolchain='simulated-station'),{'probe.log':b'simulated version'})
        self.assertTrue(receipts.ready('ios'));self.assertFalse(receipts.ready('android'))
        self.assertIsNone(receipts.receipt('sample',self.source,'ios','one'))

    def test_no_substitute_or_empty_device_tests(self):
        row=dict(facts=dict(physical_device=True,application='app',os='android',passed=1,skipped=0,failed=0,toolchain='fixture'),
                 files={'run.log':'digest','screen.png':'digest'})
        self.assertTrue(target_matrix.verified(row,'device_android','app/test.dart'))
        self.assertFalse(target_matrix.verified(row,'device_ios','app/test.dart'))
        row['facts']['passed']=0;self.assertFalse(target_matrix.verified(row,'device_android','app/test.dart'))
        scope={'assigned_tests':['app/test.dart'],'relative_path':'app'}
        self.assertIsNone(target_matrix.device_result(scope,[{'role':'device_android','target':'app/test.dart','status':'passed'}]))

    def test_station_not_armed_and_emulator_rejected(self):
        with patch.dict('os.environ',{'STUDIO_DEDICATED_STATION':''}), patch('tools.assurance_station.invoke') as invoke:
            with self.assertRaises(ValueError):run_job(requests('sample',self.root)[0],self.root,self.tmp/'work',self.tmp/'out')
            invoke.assert_not_called()
            invoke.return_value='[{"id":"device","emulator":true,"targetPlatform":"android-arm64"}]'
            with self.assertRaises(ValueError):device_info('device','android',self.root,None)


    def test_source_numbered_links_checked_before_generation(self):
        text = 'R01 one\nR02 two\nAC01 verify\nUse UTF8, SHA256, and inline A99.'
        self.assertNotIn('traceability', preflight(self.plan, {'python':'installed'}, requirement=text)['blockers'])
        for omission in ['R03 another', 'AC02 another', '- R03 another']:
            response = preflight(self.plan, {'python':'installed'}, requirement=text+'\n'+omission)
            self.assertIn('traceability', response['blockers'])
        (self.root/'docs/requirements.md').write_text(text+'\nR03 omitted')
        self.assertFalse(self.gate.run(self.root)['success'])
        self.gate.builder.build_project.assert_not_called()
        with self.assertRaises(ValueError):
            traceability.matrix({'tasks':[]}, text)

    def test_missing_native_markers_never_fall_back_to_legacy(self):
        plan={'tasks':[{'deliverables':['phone/pubspec.yaml','phone/android/app/AndroidManifest.xml']}]}
        (self.root/'docs/project_v3.json').write_text(json.dumps(plan))
        q=self.gate.run(self.root)
        self.assertIn('missing_targets',q['unsupported_targets'])
        self.gate.builder.build_project.assert_not_called()
        self.assertTrue(assurance.policy(self.root, WorkspaceManager().hashes(self.root)))
        with patch.object(receipts, 'ready', return_value=True):
            plan['frontend'] = 'React Native'
            self.assertIn('native',preflight(plan,{'flutter':'installed','nodejs':'installed'})['blockers'])

    def test_bound_report_must_exist_and_match_on_reuse(self):
        self.approve(); q = self.gate.run(self.root); self.assertTrue(q['success'], q)
        am = ArtifactManager(); am.storage=Mock()
        repair = dict(success=True, status='passed', quality=q)
        am.deliver(self.root, repair)
        path = Path(q['report_path'])
        original = path.read_bytes()
        q['tests']['modules'][0]['result']['stderr'] = 'no execution'
        with self.assertRaises(RuntimeError): am.deliver(self.root, repair, new_release=True)
        path.write_text('{}')
        with self.assertRaises(RuntimeError): am.lookup(self.root, self.hashes)
        path.write_bytes(original)
        self.assertTrue(am.lookup(self.root, self.hashes)['reused'])
        path.rename(path.with_suffix('.bak'))
        with self.assertRaises(RuntimeError): am.lookup(self.root, self.hashes)

    def test_duplicate_test_stem_and_docstring(self):
        self.approve()
        row=self.gate.tester.test_project.return_value['modules'][0]; raw=row['result']['stderr']
        row['result']['stderr']=raw.replace('tests.backend.','tests.other.')
        self.assertFalse(self.gate.run(self.root)['success'])
        row['result']['stderr']=raw.replace(') ... ok',')\nexplain result ... ok')
        q=self.gate.run(self.root); self.assertTrue(q['success'],q)
        self.assertEqual(q['assurance']['trace']['cases'][0]['requirements'], ['R01','R02'])

    def test_station_rejects_overlaps_before_copy(self):
        marker=self.root/'phone/android/app/AndroidManifest.xml'
        marker.parent.mkdir(parents=True); marker.write_text('fixture')
        job=requests('sample',self.root)[0]
        with patch.dict('os.environ',{'STUDIO_DEDICATED_STATION':'1'}), patch('tools.assurance_station.invoke') as invoke:
            for work,out in [(self.root/'tmp',self.tmp/'out'),(self.tmp/'out/work',self.tmp/'out'),
                             (self.tmp/'work',self.tmp/'work/out'),(self.tmp/'work',self.root/'out')]:
                with self.assertRaisesRegex(ValueError,'overlap'):
                    run_job(job,self.root,work,out)
            invoke.assert_not_called()

    def test_wrong_role_cannot_sign_material_for_other_target(self):
        bind=receipts.binding('sample',self.source,'android','app')
        with self.assertRaises(ValueError):
            sign(self.store,bind,dict(compiled=True,toolchain='test',signature_verified=True),
                 {'run.log':b'test','application.ipa':b'not-android'})
        self.assertIsNone(receipts.receipt('sample',self.source,'android','app'))


    def test_external_suites_run_in_the_specific_app_copy(self):
        for role in ('customer','merchant'):
            for name in [f'app/{role}/pubspec.yaml', f'app/{role}/pubspec.lock', f'app/{role}/lib/main.dart',
                         f'app/{role}/android/app/src/main/AndroidManifest.xml', 'tests/app/pubspec.yaml',
                         f'tests/app/integration_test/{role}_flow_test.dart']:
                path=self.root/name; path.parent.mkdir(parents=True,exist_ok=True); path.write_text(role)
        for role in ('customer','merchant'):
            copy=self.tmp/('copy_'+role)
            WorkspaceManager().copy_project(self.root,copy)
            case=f'tests/app/integration_test/{role}_flow_test.dart'
            working, staged=stage_device(copy,case,'android')
            self.assertEqual(working,copy/'app'/role)
            self.assertEqual(staged,working/'integration_test'/Path(case).name)
            self.assertEqual(staged.read_text(),role)
            self.assertFalse((self.root/'app'/role/'integration_test').exists())
            with self.assertRaises(ValueError):stage_device(copy,case,'ios')

    def test_no_cross_app_reuse_and_no_cross_preview(self):
        scope={'assigned_tests':['customer_test.dart'],'relative_path':'customer'}
        rows=[dict(role='device_'+os,target='customer_test.dart',application='customer',status='passed')
              for os in ('android','ios')]
        self.assertEqual(target_matrix.device_result(scope,rows)['device_runs'],2)
        rows[0]['application']='merchant'
        self.assertIsNone(target_matrix.device_result(scope,rows))
        matrix=[dict(role=role,target='customer',ready=True) for role in ('mini_program','wechat_android','wechat_ios')]
        def receipt(project, source, role, target):
            if role == 'mini_program':
                return dict(proof='p',facts={'toolchain':'demo','compiled':True},files={'run.log':'h','preview.png':'a'*64})
            return dict(proof='p',facts=dict(physical_device=True,toolchain='demo',os=role.split('_')[1],passed=1,
                        skipped=0,failed=0,preview_sha256=('a' if role=='wechat_android' else 'b')*64),
                        files={'run.log':'h','screen.png':'x'})
        with patch.object(receipts,'receipt',side_effect=receipt):
            results=target_matrix.collect('sample',self.source,matrix)
        self.assertEqual([r['status'] for r in results],['passed','passed','unverified'])

    def test_station_checks_archive_and_image_format(self):
        from zipfile import ZipFile
        bad=self.tmp/'empty.apk'
        with ZipFile(bad,'w') as zipfile:zipfile.writestr('AndroidManifest.xml',b'test')
        with self.assertRaises(ValueError):check_material(bad)
        image=self.tmp/'empty.png';image.write_bytes(b'\x89PNG\r\n\x1a\n'+b'x'*60)
        with self.assertRaises(ValueError):check_material(image)
