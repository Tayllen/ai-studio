"""No API calls, no live accounts, no production task changes."""
import io
import json
import subprocess
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from core.v3.generation import RETRYABLE, public_issue
from core.v3.task_executor import TaskExecutor
from core.v4.delivery_pipeline import DeliveryPipeline
from core.v4.task_store import TaskStore
from core.v4.run_control import StopWorkflow
from providers.codex_provider import CodexProvider
from providers.failures import ProviderFailure, from_exception, codex_failure
from providers.openrouter_provider import OpenRouterProvider


SECRET = 'private-key-response-and-credentials'


class FailureTests(unittest.TestCase):
    def check(self, failure, code, status=0):
        self.assertIsInstance(failure, ProviderFailure)
        self.assertEqual(failure.code, 'provider_' + code)
        self.assertEqual(failure.status, status)
        self.assertNotIn(failure.code, RETRYABLE)
        issue = public_issue(failure.marker())
        self.assertEqual(issue, failure.issue())
        self.assertEqual(issue.get('http_status', 0), status)
        self.assertNotIn(SECRET, repr((failure, failure.__dict__, issue)))

    def test_openrouter_http_status_and_credits_or_quota_are_distinct(self):
        for status, subcode, code in [
            (401, None, 'auth'), (402, None, 'balance'), (403, None, 'denied'),
            (429, None, 'rate'), (429, 'insufficient_quota', 'quota'),
            (429, 'insufficient_credits', 'balance'), (400, 'model_not_found', 'model'),
            (422, None, 'request'), (503, None, 'unavailable'), (504, None, 'timeout'),
        ]:
            with self.subTest(status=status, subcode=subcode):
                exc = RuntimeError(SECRET)
                exc.status_code = status
                exc.body = {'error': {'code': subcode, 'message': SECRET}}
                model = Mock()
                model.invoke.side_effect = exc
                with patch('providers.openrouter_provider.get_model', return_value=model):
                    with self.assertRaises(ProviderFailure) as caught:
                        OpenRouterProvider().invoke('fixture')
                self.check(caught.exception, code, status)
                self.assertEqual(caught.exception.provider, 'openrouter')
                self.assertIn('HTTP ' + str(status), str(caught.exception))
                model.invoke.assert_called_once()

    def test_missing_key_and_empty_response(self):
        with patch('providers.openrouter_provider.get_model', side_effect=ValueError('未配置 API Key')):
            with self.assertRaises(ProviderFailure) as caught:
                OpenRouterProvider()
            self.check(caught.exception, 'auth')
        for value in [None, [], ' ', '']:
            model = Mock()
            model.invoke.return_value.content = value
            with patch('providers.openrouter_provider.get_model', return_value=model):
                with self.assertRaises(ProviderFailure) as caught:
                    OpenRouterProvider().invoke('fixture')
            self.check(caught.exception, 'empty')

    def test_timeout_network_and_missing_binary(self):
        for exc, code in [(TimeoutError(SECRET), 'timeout'), (ConnectionError(SECRET), 'network'),
                          (subprocess.TimeoutExpired(SECRET, 600), 'timeout'), (FileNotFoundError(SECRET), 'client')]:
            self.check(from_exception(exc, 'codex'), code)
        with patch('providers.codex_provider.subprocess.run', side_effect=subprocess.TimeoutExpired(SECRET, 600)) as call:
            with self.assertRaises(ProviderFailure) as caught:
                CodexProvider().invoke('fixture')
        self.check(caught.exception, 'timeout')
        call.assert_called_once()

    def test_sdk_exception_types_without_mining_arbitrary_text(self):
        for name, category in [('APITimeoutError', 'timeout'), ('APIConnectionError', 'network'),
                               ('AuthenticationError', 'auth'), ('PermissionDeniedError', 'denied'),
                               ('RateLimitError', 'rate')]:
            self.check(from_exception(type(name, (Exception,), {})(SECRET), 'openrouter'), category)
        self.assertEqual(from_exception(RuntimeError('429 timeout ' + SECRET)).code, 'provider')

    def test_codex_only_reads_failure_fields(self):
        for data, code, status in [
            ({'message': 'unexpected status 429 Too Many Requests ' + SECRET}, 'rate', 429),
            ({'message': "You've hit your usage limit " + SECRET}, 'quota', 0),
            ({'code': 'invalid_api_key', 'message': SECRET}, 'auth', 0),
            ({'message': 'The model is not supported ' + SECRET}, 'model', 0),
            ({'message': 'HTTP/2 403 ' + SECRET}, 'denied', 403),
            ({'message': 'request timed out ' + SECRET}, 'timeout', 0),
        ]:
            out = json.dumps({'type': 'turn.failed', 'error': data})
            with patch('providers.codex_provider.subprocess.run', return_value=Mock(
                    returncode=1, stdout=out, stderr=SECRET)) as call:
                with self.assertRaises(ProviderFailure) as caught:
                    CodexProvider('gpt-6.3-astra').invoke('fixture')
            self.check(caught.exception, code, status)
            call.assert_called_once()
        self.check(codex_failure({}, 'unexpected status 502 ' + SECRET), 'unavailable', 502)

    def test_codex_nested_info_and_explicit_quota(self):
        for key, status in [('http_status_code', 429), ('httpStatusCode', '429')]:
            detail = {'httpConnectionFailed': {key: status, 'message': SECRET}}
            self.check(codex_failure({'error': {'codex_error_info': detail}}), 'rate', 429)
        self.check(codex_failure({'error': {'codexErrorInfo': 'usageLimitExceeded',
                                            'status_code': 429}}), 'quota', 429)
        self.check(codex_failure({'error': {'codexErrorInfo': 'contextWindowExceeded'}}), 'request')

    def test_workflow_control_is_not_a_provider_failure(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = TaskStore(root)
            task = dict(id='T8', role='tester', title='fixture', description='fixture',
                        deliverables=['tests/test_demo.py'], dependencies=[])
            store.add_task(task)
            router = Mock()
            router.invoke.side_effect = StopWorkflow('pause')
            with self.assertRaises(StopWorkflow):
                TaskExecutor(root, store, router).execute(store.get_tasks()[0], {'tasks': [task]}, 'fixture')
            row = store.get_tasks()[0]
            self.assertEqual(row['status'], 'pending')
            self.assertFalse(row.get('error'))
            router.invoke.assert_called_once()

    def test_transient_codex_event_does_not_override_completed_turn(self):
        out = '\n'.join(map(json.dumps, [{'type': 'error', 'message': 'request timed out ' + SECRET},
              {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'OK'}},
              {'type': 'turn.completed', 'usage': {}}]))
        with patch('providers.codex_provider.subprocess.run', return_value=Mock(returncode=0, stdout=out, stderr=SECRET)):
            self.assertEqual(CodexProvider().invoke('fixture'), 'OK')
        with patch('providers.codex_provider.subprocess.run', return_value=Mock(
                returncode=0, stdout='{"type":"turn.completed"}', stderr=SECRET)):
            with self.assertRaises(ProviderFailure) as caught:
                CodexProvider().invoke('fixture')
        self.check(caught.exception, 'empty')

    def test_legacy_unknown_and_invalid_markers(self):
        old = public_issue('gen:provider:0:0')
        self.assertEqual(old['code'], 'provider')
        self.assertNotIn('http_status', old)
        self.assertNotIn('配额', old['message'])
        for text in ['gen:provider_rate:0:0:openrouter:429:' + SECRET,
                     'gen:provider_rate:0:0:codex:999', 'gen:provider_rate:0:0:other:429',
                     'gen:provider_madeup:0:0:codex:403', SECRET]:
            self.assertEqual(public_issue(text)['code'], 'unknown')
            self.assertNotIn(SECRET, repr(public_issue(text)))

    def test_failure_is_not_retried_and_only_safe_marker_persists(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = TaskStore(root)
            spec = dict(id='T7', role='tester', title='fixture', description='fixture',
                        deliverables=['tests/test_demo.py'], dependencies=[])
            store.add_task(spec)
            router = Mock()
            exc = RuntimeError(SECRET)
            exc.status_code = 429
            router.invoke.side_effect = from_exception(exc, 'openrouter')
            output = io.StringIO()
            with redirect_stdout(output):
                result = TaskExecutor(root, store, router, create_only=True).execute(
                    store.get_tasks()[0], {'tasks': [spec]}, 'fixture')
            self.assertFalse(result)
            self.assertEqual(router.invoke.call_count, 1)
            row = store.get_tasks()[0]
            self.assertEqual((row['status'], row['attempts']), ('failed', 1))
            self.assertEqual(row['error'], 'gen:provider_rate:0:0:openrouter:429')
            log = (root/'logs/tasks/T7_1.jsonl').read_text()
            self.assertIn(row['error'], log)
            self.assertNotIn(SECRET, output.getvalue()+log+repr(row))
            self.assertFalse((root/'logs/tasks/T7_1_response.txt').exists())
            self.assertFalse((root/'tests/test_demo.py').exists())

    def test_failed_repair_surfaces_safe_reason_without_delivering(self):
        pipeline = DeliveryPipeline.__new__(DeliveryPipeline)
        pipeline.artifacts = Mock()
        pipeline.artifacts.workspace.hashes.return_value = {'a.py': 'digest'}
        pipeline.expected_outputs = {}
        pipeline.approved_requirement = None  # No approved project in this standalone repair fixture.
        pipeline.repair = Mock()
        pipeline.repair.run.return_value = {'status': 'repair_failed', 'success': False,
            'history': [{'provider_marker': 'gen:provider_rate:0:0:codex:429', 'error': SECRET}]}
        report = {}
        pipeline._execute(Path('/unused'), report, new_release=True, revalidate=False, blockers={})
        self.assertEqual(report['status'], 'quality_failed')
        self.assertEqual(report['provider_issue']['http_status'], 429)
        self.assertNotIn(SECRET, repr(report))
        pipeline.artifacts.deliver.assert_not_called()


if __name__ == '__main__':
    unittest.main()
