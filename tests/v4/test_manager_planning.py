"""Offline queue → manager → CLI protocol → human approval, without an actual model."""
import io
import json
import os
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from agents.manager import planning
from core.v4 import model_limiter, system_config
from dashboard.backend.services.agents import ROLES
from dashboard.backend.services.job_store import JobStore
from dashboard.backend.worker import development, main
from providers import planning_process
from providers.model_router import ModelRouter, manager_planning
from dashboard.backend.services.planning_activity import PlanningActivity


PLAN = dict(project_name='demo', targets=['cli'], backend='Python', tasks=[
    dict(id='T1', role='backend', title='sample', description='sample',
         deliverables=['backend/main.py'], dependencies=[]),
    dict(id='T2', role='tester', title='check', description='check',
         deliverables=['tests/test_main.py'], dependencies=['T1'])])
PLAN['acceptance_plan'] = dict(case_count=2, cases=[
    dict(id=code, name=method, kind=kind, requirements=['REQ0001'], action=action, expected=expected,
         development_tasks=['T1'], implementation_files=['backend/main.py'], test_tasks=['T2'],
         test_file='tests/test_main.py', test_method=method)
    for code, kind, method, action, expected in [
        ('AC01', 'normal', 'test_input', '提交示例输入', '返回解析后的示例'),
        ('AC02', 'negative', 'test_empty', '提交空输入', '拒绝并返回明确错误')]])
START = {'type': 'turn.started'}
FINISH = {'type': 'turn.completed', 'usage': {'input_tokens': 11, 'output_tokens': 20}}
ANSWER = {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': json.dumps(PLAN)}}


def lines(*events):
    return '\n'.join(map(json.dumps, events))


class ManagerPlanningTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.store = JobStore(self.tmp / 'jobs.db')
        self.job_id = self.store.submit('example', 'private-fixture-' + '需求' * 7600)['id']
        self.job = self.store.claim_next()
        self.worker = main.Worker.__new__(main.Worker)
        self.worker.store = self.store
        self.worker.adapter = development.DevelopmentAdapter()
        self.enterContext(patch.object(development, 'WORKSPACE', self.tmp))
        self.enterContext(patch('core.v4.storage_manager.StorageManager.check_ready'))
        self.enterContext(patch('core.v4.acceptance.inventory', return_value={'python': 'installed'}))
        self.enterContext(patch.object(planning, 'ROOT', self.tmp))
        for part in ('config/tech_stacks.json', 'prompts/manager.md'):
            (self.tmp / part).parent.mkdir(exist_ok=True)
            (self.tmp / part).write_text('{}')
        models = self.tmp / 'config/models_v3.json'
        models.write_text(json.dumps({k: dict(provider='codex', model='gpt-6.3-astra')
                                      for k in ROLES}))
        self.enterContext(patch('providers.model_router.ROOT', self.tmp))
        self.enterContext(patch.object(model_limiter, 'MODEL_CONFIG', models))
        self.pool = model_limiter.ModelPool(system_config.DEFAULTS)
        self.enterContext(patch.object(model_limiter, 'POOL', self.pool))
        self.enterContext(patch.object(system_config, 'CONFIG_PATH', self.tmp / 'config/system.json'))
        self.enterContext(patch.dict(os.environ, {'PATH': str(self.tmp), 'HOME': str(self.tmp),
                                               'OPENAI_API_KEY': 'private-fixture', 'CODEX_API_KEY': 'private-fixture'}))
        self.log = io.StringIO()
        self.enterContext(redirect_stdout(self.log))

    def run_job(self):
        self.worker.process_job(self.job)
        self.assertNotIn('private-fixture', self.log.getvalue())
        self.assertFalse((self.tmp / 'jobs.db.planning.json').exists())
        self.assertFalse((self.tmp / self.job_id).exists())
        self.assertEqual(self.pool.snapshot()['codex']['active'], 0)
        self.assertIsNone(ModelRouter().get_provider('manager').planning)
        return self.store.get(self.job_id)

    def test_slow_model_crosses_old_deadline_then_requires_human_approval(self):
        # Advance the invocation clock only; a real pipe integration runs separately.
        exposures = []
        def legacy_boundary(command, **kwargs):
            self.assertEqual(command[:2], ['codex', 'exec'])
            self.assertIn('read-only', command)
            self.assertNotIn('private-fixture', str(command))
            self.assertNotIn('OPENAI_API_KEY', kwargs['env'])
            self.assertNotIn('CODEX_API_KEY', kwargs['env'])
            self.assertIn('private-fixture', kwargs['prompt'])
            self.assertGreater(len(kwargs['prompt']), 15200)
            self.assertEqual(kwargs['timeout'], 1800)
            kwargs['on_event']('started')
            clock.return_value += 610
            self.assertFalse(kwargs['cancelled']())
            exposures.append(self.store.list_for_monitor()[0]['planning_call'])
            kwargs['on_event']('activity')
            exposures.append(self.store.list_for_monitor()[0]['planning_call'])
            return subprocess.CompletedProcess(command, 0, lines(START, ANSWER, FINISH), '')
        with patch('time.monotonic', return_value=1000.0) as clock, \
                patch.object(planning_process, 'run_planning', side_effect=legacy_boundary) as cli:
            job = self.run_job()
        cli.assert_called_once()
        self.assertEqual([e['phase'] for e in exposures], ['waiting', 'activity'])
        self.assertEqual(exposures[0]['elapsed_s'], 610)
        self.assertEqual(job['status'], 'awaiting_approval')
        self.assertEqual(job['plan']['tasks'], PLAN['tasks'])
        self.assertIsNone(self.store.claim_next())

    def test_one_replan_keeps_original_and_only_corrected_plan(self):
        first = dict(tasks=PLAN['tasks'], acceptance={'review': {'status': 'ready'}},
                     irrelevant='private-model-response')
        with patch.object(planning.LimitedModelRouter, 'invoke', side_effect=[
                json.dumps(first), json.dumps(dict(PLAN, approved=True, design_review={'enabled': True}))]) as ask:
            job = self.run_job()
        self.assertEqual(ask.call_count, 2)
        self.assertTrue(all(c.args[0] == 'manager' for c in ask.call_args_list))
        prompt = ask.call_args.args[1]
        for text in ['missing_cases', 'REQ0001', self.job['requirement'], 'service_plan']:
            self.assertIn(text, prompt)
        self.assertNotIn('private-model-response', prompt)
        self.assertEqual(job['status'], 'awaiting_approval')
        self.assertNotIn('approved', job['plan'])
        self.assertNotIn('design_review', job['plan'])
        self.assertEqual(job['plan']['acceptance']['review']['attempts'], 2)
        self.assertTrue(self.store.approve(self.job_id))
        self.assertEqual(self.store.get(self.job_id)['status'], 'awaiting_start')
        self.assertIsNone(self.store.claim_next())

    def test_two_misses_no_plan_or_automatic_third_attempt(self):
        with patch.object(planning.LimitedModelRouter, 'invoke', return_value=json.dumps(
                dict(tasks=PLAN['tasks'], private='private-model-response'))) as ask:
            row = self.run_job()
        self.assertEqual(ask.call_count, 2)
        self.assertIsNone(row['plan'])
        self.assertEqual(row['status'], 'failed')
        self.assertFalse(self.store.approve(self.job_id))
        self.assertIsNone(self.store.claim_next())
        self.assertFalse((self.tmp/'logs/manager_v3_plan.json').exists())
        self.assertEqual(row['result']['review']['attempts'], 2)
        self.assertEqual(row['result']['review']['status'], 'blocked')
        self.assertEqual(row['result']['routing']['role'], 'manager')
        self.assertNotIn('private-', json.dumps(row['result']))
        self.assertTrue(self.store.retry(self.job_id))
        self.assertEqual(self.store.get(self.job_id)['status'], 'queued')

    def test_cancel_between_draft_and_correction(self):
        def cancel(*_):
            self.assertTrue(self.store.cancel(self.job_id))
            return json.dumps(dict(tasks=PLAN['tasks']))
        with patch.object(planning.LimitedModelRouter, 'invoke', side_effect=cancel) as ask:
            row = self.run_job()
        ask.assert_called_once()
        self.assertEqual(row['status'], 'cancelled')
        self.assertIsNone(row['plan'])
        self.assertIsNone(row['result'])

    def test_unsafe_path_is_never_a_replanning_trigger(self):
        bad = dict(tasks=[dict(PLAN['tasks'][0], deliverables=['backend/.env'])])
        with patch.object(planning.LimitedModelRouter, 'invoke', return_value=json.dumps(bad)) as ask:
            row = self.run_job()
        ask.assert_called_once()
        self.assertIsNone(row['plan'])
        self.assertIn('交付路径不允许', row['error'])

    def test_new_worker_cannot_save_unmarked_plan(self):
        with patch.object(self.worker.adapter, 'plan', return_value=PLAN):
            row = self.run_job()
        self.assertEqual(row['status'], 'failed')
        self.assertIsNone(row['plan'])

    def test_process_deadline_no_auto_retry_and_no_partial_plan(self):
        system_config.save_config(dict(system_config.DEFAULTS, CODEX_PLANNING_TIMEOUT=2400))
        with patch.object(planning_process, 'run_planning', side_effect=subprocess.TimeoutExpired(
                'private-fixture', 2400, output=lines(ANSWER).encode(), stderr=b'private-fixture')) as cli:
            job = self.run_job()
        cli.assert_called_once()
        self.assertEqual(cli.call_args.kwargs['timeout'], 2400)
        self.assertEqual(job['status'], 'failed')
        self.assertIsNone(job['plan'])
        self.assertIn('本地规划时限', job['error'])
        self.assertNotIn('private-fixture', job['error'])
        self.assertEqual(self.store.list_for_monitor()[0]['failure_kind'], 'planning_deadline')
        self.assertEqual(self.pool.snapshot()['codex']['rate_events'], 0)
        self.assertIsNone(self.store.claim_next())

    def test_codex_agents_and_cli_use_30_minutes_without_inheriting_planning_override(self):
        activity = PlanningActivity(self.store.db_path, self.job, 2400)
        router = model_limiter.LimitedModelRouter()
        with patch('providers.codex_provider.subprocess.run', return_value=Mock(
                returncode=0, stdout=lines(ANSWER, FINISH), stderr='')) as run:
            with manager_planning(activity):
                for role in ROLES:
                    if role != 'manager':
                        router.invoke(role, 'no network')
            router.invoke('manager', 'CLI planning')
        self.assertEqual([c.kwargs['timeout'] for c in run.call_args_list], [1800] * len(ROLES))
        self.assertEqual(self.pool.snapshot()['codex']['active'], 0)

    def test_openrouter_agents_use_30_minutes_without_sdk_retries(self):
        model_limiter.MODEL_CONFIG.write_text(json.dumps({
            role: dict(provider='openrouter', model='openrouter/free') for role in ROLES
        }))
        router = model_limiter.LimitedModelRouter()
        with patch.dict(os.environ, OPENROUTER_API_KEY='test'), patch('core.llm.ChatOpenAI') as sdk:
            sdk.return_value.invoke.return_value.content = 'ok'
            for role in ROLES:
                self.assertEqual(router.invoke(role, 'no network'), 'ok')
        self.assertEqual([c.kwargs['timeout'] for c in sdk.call_args_list], [1800] * len(ROLES))
        self.assertTrue(all(c.kwargs['max_retries'] == 0 for c in sdk.call_args_list))
        self.assertEqual(sdk.return_value.invoke.call_count, len(ROLES))

    def test_real_pipes_real_manager_saves_only_after_completed_turn(self):
        events = lines(START, ANSWER, FINISH)
        self.install_fake('import json,sys\nsys.stdin.read()\nprint(' + repr(events) + ')')
        job = self.run_job()
        self.assertEqual(job['status'], 'awaiting_approval')
        self.assertIsNone(job['project_id'])
        self.assertEqual(job['plan']['tasks'], PLAN['tasks'])
        self.assertEqual(self.pool.snapshot()['codex']['completed'], 1)

    def install_fake(self, script):
        # PATH contains this temporary directory only; even a broken fixture cannot run a real CLI.
        exe = self.tmp / 'codex'
        exe.write_text('#!' + sys.executable + ' -I\n' + script + '\n')
        exe.chmod(0o700)

    def test_no_commit_without_a_complete_turn(self):
        self.install_fake('import sys\nsys.stdin.read()\nprint(' + repr(lines(START, ANSWER)) + ')')
        row = self.run_job()
        self.assertEqual(row['status'], 'failed')
        self.assertIsNone(row['plan'])

    def test_remote_429_stays_a_rate_error_not_a_local_deadline(self):
        err = {'type': 'turn.failed', 'error': {'code': 'rate_limit_exceeded', 'message': 'private-fixture',
                                                'status_code': 429}}
        self.install_fake('import sys\nsys.stdin.read()\nprint(' + repr(lines(START, err)) + ')')
        job = self.run_job()
        self.assertIn('HTTP 429', job['error'])
        self.assertNotIn('private-fixture', job['error'])
        self.assertIsNone(self.store.list_for_monitor()[0]['failure_kind'])
        self.assertEqual(self.pool.snapshot()['codex']['rate_events'], 1)
        self.assertIsNone(self.store.claim_next())

    def test_cancel_silent_cli_releases_slot_without_failure_or_plan(self):
        self.install_fake('import sys,time\nsys.stdin.read()\nprint(' + repr(lines(START)) + ',flush=True)\ntime.sleep(6)')
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(self.worker.process_job, self.job)
            end = time.monotonic() + 3
            while time.monotonic() < end:
                if self.store.list_for_monitor()[0].get('planning_call', {}).get('phase') == 'started':
                    break
                time.sleep(0.02)
            else:
                self.fail('expected a CLI start event')
            self.assertTrue(self.store.cancel(self.job_id))
            result.result(timeout=3)
        job = self.store.get(self.job_id)
        self.assertEqual(job['status'], 'cancelled')
        self.assertIsNone(job['plan'])
        self.assertIsNone(job['error'])
        self.assertFalse((self.tmp / 'jobs.db.planning.json').exists())
        self.assertEqual(self.pool.snapshot()['codex']['failed'], 0)
        self.assertEqual(self.pool.snapshot()['codex']['active'], 0)
