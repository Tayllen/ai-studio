"""Declarative journey compiler. Only fixtures, no real credentials or services."""
import copy
import json
import socket
from unittest.mock import patch
from unittest import TestCase

from core.v4 import acceptance_planning as policy, journey_plan, journey
from tests.v4.test_acceptance_planning import draft, task, bind, TEXT


def web_plan():
    plan = draft()
    plan.update(targets=['web'], frontend={'web':'HTML'}, backend='Python HTTPServer', database='SQLite',
                service_plan=dict(driver='module', entry='backend.service', bootstrap=['backend.bootstrap'],
                                  health='/health', tables={'orders':1}, simulate={'payment':'replay'}))
    plan['tasks'] = [task('T01', 'backend', ['backend/bootstrap.py','backend/service.py']),
                     task('T02', 'frontend_web', ['frontend/web/index.html']),
                     task('T03', 'tester', ['tests/frontend/web/test_entry.py','tests/backend/test_service.py'], ['T01','T02'])]
    first, second = plan['acceptance_plan']['cases']
    first.update(action='提交一次本地预约', expected='显示订单一笔，重启后仍为一笔',
                 development_tasks=['T01','T02'], implementation_files=['backend/service.py','frontend/web/index.html'],
                 test_tasks=['T03'], test_file='tests/frontend/web/test_entry.py', test_method='test_entry',
                 browser=dict(module='frontend/web',path='index.html', steps=[dict(action='click',selector='#pay'),
                      dict(action='text',selector='#receipt',value='Orders: 1')],
                      requests=[dict(key='POST /api/book',body={})]),
                 after_restart=[dict(key='GET /api/current',expected={'orders':1})])
    second.update(action='检查空库', expected='无订单记录', kind='boundary', test_method='test_initial',
                  implementation_files=['backend/bootstrap.py','backend/service.py'], test_tasks=['T03'],
                  test_file='tests/backend/test_service.py', api_checks=[dict(key='GET /api/current',expected={'orders':0})])
    return plan


class JourneyPlanning(TestCase):
    def test_real_spec_is_compiled_not_model_supplied(self):
        plan = bind(web_plan())
        suite = plan['verification_suite']
        self.assertEqual(suite['browsers'][0]['live'], ['POST /api/book'])
        self.assertEqual(suite['browsers'][0]['bodies'], {'POST /api/book':[{}]})
        self.assertEqual(suite['service']['checks'][0]['case_id'], 'AC02')
        self.assertEqual(suite['service']['after_restart'][0]['case_id'], 'AC01')
        self.assertEqual(plan['acceptance']['review']['browsers'], 1)
        self.assertTrue(plan['acceptance']['review']['service'])
        self.assertIn('STUDIO_SQLITE', policy.task_contract(plan, plan['tasks'][0]))
        self.assertIn('#pay', policy.task_contract(plan, plan['tasks'][1]))
        plan['verification_suite']['service']['tables'] = {'alternate':3}
        with self.assertRaises(ValueError):
            policy.validate_review(plan, TEXT)
        self.assertEqual(policy.assess(plan, TEXT, 2, generating=True)['status'], 'blocked')

    def test_static_site_and_cli_never_get_fake_server(self):
        plan = web_plan()
        del plan['service_plan'], plan['tasks'][0]
        plan['backend'] = plan['database'] = None
        plan['tasks'][-1]['dependencies'] = ['T02']
        plan['tasks'][-1]['deliverables'] = ['tests/frontend/web/test_entry.py']
        first, second = plan['acceptance_plan']['cases']
        del first['after_restart'], first['browser']['requests'], second['api_checks']
        for c in [first,second]:
            c.update(development_tasks=['T02'], implementation_files=['frontend/web/index.html'],test_file=first['test_file'])
        self.assertEqual(set(bind(copy.deepcopy(plan))['verification_suite']), {'browsers'})
        del first['browser']
        self.assertEqual(policy.assess(plan,TEXT,1,generating=True)['status'], 'blocked')
        self.assertNotIn('verification_suite', bind(draft()))

    def test_reject_undeclared_or_unsafe_runtime_inputs(self):
        for change in [dict(entry='backend.service ; run'), dict(entry='backend.missing'), dict(health='//other'),
                       dict(tables={'unsafe;sql':0}),dict(tables={'orders':True}),dict(simulate={'bank':'real'}),
                       dict(bootstrap=['backend.unknown']),dict(command='run'),dict(driver='shell')]:
            with self.subTest(change=change):
                plan = web_plan()
                plan['service_plan'].update(change)
                with self.assertRaises(journey_plan.InvalidJourney):
                    journey_plan.compile_suite(plan)

    def test_no_unapproved_browser_path_or_data(self):
        for change in [dict(module='other'),dict(path='../../etc'),dict(path='missing.html'),dict(requests=[]),
                       dict(requests=[dict(key='GET //example.org')]),dict(requests=[dict(key='GET /private')]),
                       dict(requests=[dict(key='POST /api/book',body={'token':'fixture'})]),
                       dict(requests=[dict(key='POST /api/book',body={'url':'https://example.invalid'})]),
                       dict(viewport={'width':True,'height':800}),dict(steps=[dict(action='click',selector='#x')])]:
            with self.subTest(change=change):
                plan = web_plan()
                plan['acceptance_plan']['cases'][0]['browser'].update(change)
                with self.assertRaises(journey_plan.InvalidJourney):
                    journey_plan.compile_suite(plan)

    def test_stateless_requires_explicit_absence_and_still_verifies_restart(self):
        plan = web_plan()
        plan['service_plan'] = {'driver':'module', 'entry':'backend.service', 'storage':'none'}
        with self.assertRaises(journey_plan.InvalidJourney):
            journey_plan.compile_suite(plan)
        plan['database'] = None
        compiled = bind(copy.deepcopy(plan))['verification_suite']['service']
        self.assertNotIn('tables', compiled)
        self.assertEqual(compiled['storage'], 'none')
        for bad in ({'bootstrap':['backend.bootstrap']},{'tables':{}},{'storage':'external'}):
            changed = copy.deepcopy(plan)
            changed['service_plan'].update(bad)
            with self.assertRaises(journey_plan.InvalidJourney):
                journey_plan.compile_suite(changed)
        del plan['acceptance_plan']['cases'][0]['after_restart']
        with self.assertRaises(journey_plan.InvalidJourney):
            journey_plan.compile_suite(plan)

    def test_web_target_cannot_be_replaced_by_a_cli(self):
        plan = draft()
        plan['targets'] = ['web']
        self.assertEqual(policy.assess(plan, TEXT, 1, generating=True)['status'], 'blocked')

    def test_known_test_assigned_only_to_an_unrelated_module(self):
        plan = web_plan()
        plan['acceptance_plan']['cases'][1]['test_file'] = 'tests/frontend/web/test_entry.py'
        self.assertIn('test_module', [i['code'] for i in policy.assess(plan, TEXT, 1, generating=True)['issues']])

    def test_no_selector_injection_or_invisible_assertion(self):
        for field, value in [('selector','button >> text=test'),('selector','javascript:alert(1)'),
                             ('selector','input[type=password]'),('action','evaluate'),('value','')]:
            with self.subTest(value=value):
                plan = web_plan()
                plan['acceptance_plan']['cases'][0]['browser']['steps'][-1][field] = value
                with self.assertRaises(journey_plan.InvalidJourney):
                    journey_plan.compile_suite(plan)

    def test_no_missing_pre_post_or_ambiguous_api_contract(self):
        for checks in [[],[dict(key='GET /api/a',expected={})], [dict(key='GET /data',body={},expected={'k':1})],
                       [dict(key='POST /api/a',expected={'ok':True})],[dict(key='GET /api/a',status=True,expected={'ok':1})]]:
            plan = web_plan()
            plan['acceptance_plan']['cases'][0]['after_restart'] = checks
            with self.assertRaises(journey_plan.InvalidJourney):
                journey_plan.compile_suite(plan)
        plan = web_plan()
        del plan['service_plan']
        with self.assertRaises(journey_plan.InvalidJourney):
            journey_plan.compile_suite(plan)

    def test_duplicate_live_calls_must_match_each_planned_body_and_count(self):
        plan = web_plan()
        route = 'POST /api/book'
        plan['acceptance_plan']['cases'][0]['browser']['requests'] = [
            {'key':route,'body':{'n':n}} for n in (1, 1, 2)]
        group = journey_plan.compile_suite(plan)['browsers'][0]
        self.assertEqual(group['counts'], {route:3})
        called = []
        def service(msg):
            called.append(msg['body']['n'])
            return {'status':200,'body':{}}
        def forward(allowed, hits, values):
            server, client = socket.socketpair()
            with server, client:
                for n in values:
                    journey._send(client, {'key':route,'body':{'n':n}})
                client.shutdown(socket.SHUT_WR)
                journey._forward(server,allowed,service,hits)
        allowed = journey._live_routes(group)
        forward(allowed, [], [1,2,1])
        self.assertFalse(any(allowed[route].values()))
        with self.assertRaises(ValueError):
            forward(allowed, [], [1])
        self.assertEqual(called,[1,2,1])
        def incomplete(payload,call,hits,allowed):
            forward(allowed, hits, [1])
            return {'cases':[{'id':'AC01','live_calls':1}]}
        with patch.object(journey, '_assets',return_value={}), patch.object(journey,'_play',side_effect=incomplete):
            with self.assertRaisesRegex(ValueError, '未全部执行'):
                journey._browsers(None, {}, [group], None, {}, service)

    def test_case_id_evidence_without_payload(self):
        suite = journey_plan.compile_suite(web_plan())
        out = {'api_checks':0}
        journey._check_api(lambda _:dict(status=200,body={'orders':0,'other':'private'}),suite['service']['checks'],out)
        self.assertEqual(out['api_evidence'],[dict(id='AC02',phase='before_restart',status=200)])
        self.assertNotIn('private',json.dumps(out))
        with self.assertRaises(ValueError):
            journey._check_api(lambda _:dict(status=200,body={'orders':True}),suite['service']['after_restart'],out)
        self.assertEqual(out['failed_case_ids'],['AC01'])
