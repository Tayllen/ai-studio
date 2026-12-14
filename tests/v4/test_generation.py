"""Offline contract checks for generation only. No live credentials or customer files."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core.v3.generation import GenerationError, checked_python, parse_envelope, public_issue
from core.v3.task_executor import TaskExecutor
from core.v3.validator import validate_deliverables
from core.v4.integrity import check_outputs
from core.v4.run_control import RunJournal, model_start, observe, snapshot
from core.v4.task_store import TaskStore
from providers.codex_provider import CodexProvider
from workflows import dev_workflow_v4 as wf


def item(name, path, *deps, role='backend'):
    return dict(id=name, title=name, description='fixture', role=role,
                deliverables=[path], dependencies=list(deps))


def output(path, content='x = 1\n'):
    return json.dumps({'files': [{'path': path, 'content': content}]})


API = item('api', 'backend/main.py')
GOOD = output(API['deliverables'][0])
QA = item('qa', 'tests/test_api.py', 'api', role='tester')


class FormatTests(unittest.TestCase):
    def test_blank_key_fragment_and_reversible_python(self):
        code = "import unittest\nclass Example(unittest.TestCase):\n    def test_value(self):\n        self.assertEqual(1, 1)\n"
        double = json.dumps(code)[1:-1]
        raw = output('tests/test_sample.py', double).replace('}]}', ',\n "   "}, {"path":"tests/__init__.py","content":""}]}')
        fixes = []
        result = parse_envelope(raw, fixes)
        self.assertEqual(checked_python(result['files'][0]['content'], 'f.py', fixes), code)
        self.assertEqual(fixes, ['blank_key_fragment', 'python_escapes'])
        self.assertEqual(result['files'][1]['content'], '')

    def test_tail_commas_only_at_parser_position(self):
        raw = '```json\n{"files":[{"path":"f","content":"literal ,} ,] \\"  \\"",},],}\n```'
        fixes = []
        self.assertEqual(parse_envelope(raw, fixes)['files'][0]['content'], 'literal ,} ,] "  "')
        self.assertEqual(fixes, ['trailing_comma'] * 3)

    def test_ambiguous_json_is_not_rewritten(self):
        for raw in ('{"files":[],"files":[]}', '{"files":[{"path":"a","path":"b"}]}',
                    '{"files":[],"missing"}', '{"files":[', 'garbage' + GOOD,
                    GOOD + GOOD, '{"files":[],"p":NaN}', '{"files":[1,,2]}',
                    '{"files":[],"tail":}', 'not a response', '[1]'):
            with self.subTest(raw=raw), self.assertRaises(GenerationError):
                parse_envelope(raw, [])

    def test_never_rewrite_valid_source_or_real_string_escapes(self):
        for source in (r"text = 'one\ntwo\nthree'", r"p = r'C:\new\name'", "# comment\nprint('\\n')\n"):
            fixes = []
            self.assertEqual(checked_python(source, 'x.py', fixes), source)
            self.assertEqual(fixes, [])
        original = "a = 'one\\ntwo'\nb = r'C:\\new'\nc = 1\n"
        self.assertEqual(checked_python(json.dumps(original)[1:-1], 'x.py', []), original)

    def test_invalid_python_stays_invalid(self):
        for source in ('if bad syntax:', 'x=1\\nif :\\n', 'x=1\\ny=2', 'pass\nx=2\\ny=3\\n', 'x=1\\ny=2\\n\\u0041=5'):
            with self.subTest(source=source), self.assertRaises(GenerationError):
                checked_python(source, 'bad.py', [])

    def test_legacy_messages_never_echo_details(self):
        for text, code in (("Expecting ':' delimiter: line 7 column 16 (char 6392)", 'json'),
                           ('unexpected character after line continuation character (private.py, line 1)', 'escapes'),
                           ('private /home/user/.env', 'unknown'), ('gen:private:1:1', 'unknown'),
                           ('gen:python:4:5', 'python')):
            issue = public_issue(text)
            self.assertEqual(issue['code'], code)
            self.assertNotIn('private', repr(issue))


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = TaskStore(self.root)
        self.router = Mock()
        self.enterContext(patch.object(wf.LimitedModelRouter, 'invoke', self.router.invoke))
        self.enterContext(patch.object(wf.StorageManager, 'check_ready'))
        self.enterContext(patch.object(wf, 'preflight', return_value={'blockers': {}}))
        self.deliver = self.enterContext(patch.object(wf.DeliveryPipeline, 'run', return_value={
            'success': True, 'status': 'delivered'}))

    def generate(self, tasks=(API,), **kw):
        for t in tasks:
            if t['id'] not in {row['id'] for row in self.store.get_tasks()}:
                self.store.add_task(t)
        return wf.run_project(self.root, {'tasks': list(tasks)}, 'demo', **kw)

    def test_exact_zero_byte_marker_passes_all_checks(self):
        pkg = item('package', 'backend/__init__.py')
        self.router.invoke.return_value = output('backend/__init__.py', '')
        self.assertTrue(self.generate([pkg])['success'])
        self.assertTrue(validate_deliverables(self.root, pkg['deliverables'])[0])
        self.assertIsNone(check_outputs(self.store, self.store.get_tasks()))
        (self.root / 'backend/__init__.py').write_text('# external edit')
        self.assertEqual(self.generate([pkg])['status'], 'integrity_failed')
        self.assertEqual(self.router.invoke.call_count, 1)

    def test_empty_or_whitespace_code_is_not_accepted(self):
        for name, text in [('backend/main.py', ''), ('backend/__init__.py', '  \n'), ('backend/init.py', ''),
                           ('backend/__init__.js', '')]:
            with self.subTest(name=name), self.assertRaises(GenerationError):
                TaskExecutor(self.root, self.store, self.router).validate_response(
                    item('check', name), json.loads(output(name, text)))

    def test_corrective_call_has_redacted_reason_and_own_log(self):
        self.router.invoke.side_effect = ['private model output', GOOD]
        self.assertTrue(self.generate()['success'])
        prompt = self.router.invoke.call_args_list[1].args[1]
        self.assertIn('上次输出未通过校验', prompt)
        self.assertIn('第 1 行', prompt)
        self.assertNotIn('private model output', prompt)
        self.assertEqual(self.store.get_tasks()[0]['attempts'], 2)
        self.assertFalse(self.store.claim_correction('api', 2))
        self.assertEqual((self.root/'logs/tasks/api_1_response.txt').read_text(), 'private model output')
        self.assertEqual((self.root/'logs/tasks/api_2_response.txt').read_text(), GOOD)
        self.assertIn('retry_json', [e['state'] for e in snapshot(self.root)['events']])

    def test_correction_stops_at_two_and_writes_nothing(self):
        task = dict(API, deliverables=['backend/main.py', 'backend/util.py'])
        self.router.invoke.return_value = json.dumps({'files': [
            {'path': 'backend/main.py', 'content': 'x=1'}, {'path': 'backend/util.py', 'content': 'def private ('}]})
        self.assertEqual(self.generate([task])['status'], 'generation_failed')
        self.assertEqual(self.router.invoke.call_count, 2)
        self.assertFalse((self.root/'backend/main.py').exists())
        run = snapshot(self.root)
        self.assertEqual(run['nodes'][0]['issue']['code'], 'python')
        self.assertNotIn('private', repr(run))
        self.deliver.assert_not_called()

    def test_scope_violation_is_never_retried(self):
        self.router.invoke.return_value = output('backend/../unowned.py')
        self.assertFalse(self.generate()['success'])
        self.assertEqual(self.router.invoke.call_count, 1)
        self.assertEqual(snapshot(self.root)['nodes'][0]['issue']['code'], 'scope')
        self.assertFalse((self.root/'unowned.py').exists())

    def test_provider_failure_not_retried_or_exposed(self):
        self.router.invoke.side_effect = RuntimeError('private trace')
        self.assertFalse(self.generate()['success'])
        self.assertEqual(self.router.invoke.call_count, 1)
        self.assertEqual(snapshot(self.root)['nodes'][0]['issue']['code'], 'provider')
        self.assertNotIn('private', repr(self.store.get_tasks()))

    def test_cancellation_prevents_correction(self):
        state = []
        def invalid(*args):
            state.append('cancel')
            return 'invalid'
        self.router.invoke.side_effect = invalid
        result = self.generate(control=lambda stage: state[0] if state else None)
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(self.router.invoke.call_count, 1)
        self.deliver.assert_not_called()

    def test_pause_prevents_correction_and_resume_uses_same_thread(self):
        state = []
        def invalid(*args):
            state.append('pause')
            return 'invalid'
        self.router.invoke.side_effect = invalid
        first = self.generate(control=lambda stage: state[0] if state else None)
        self.assertEqual(first['status'], 'paused')
        self.assertEqual(self.router.invoke.call_count, 1)
        self.router.invoke.side_effect = [GOOD]
        second = self.generate(control=lambda stage: None)
        self.assertTrue(second['success'])
        self.assertEqual(first['thread_id'], second['thread_id'])
        self.assertEqual(self.router.invoke.call_count, 2)

    def test_completed_sibling_is_not_regenerated_and_manual_retry_has_hint(self):
        sibling = item('docs', 'design/notes.md', role='designer')
        tasks = [API, QA, sibling]
        self.router.invoke.side_effect = lambda role, _: output('design/notes.md', 'ok') if role == 'designer' else 'broken'
        failed = self.generate(tasks)
        self.assertEqual(self.store.summary(), {'completed': 1, 'failed': 1, 'blocked': 1})
        self.assertEqual(self.router.invoke.call_count, 3)
        self.router.invoke.reset_mock()
        self.router.invoke.side_effect = [GOOD, output('tests/test_api.py')]
        second = self.generate(tasks, retry_failed=True)
        self.assertTrue(second['success'])
        self.assertNotEqual(failed['thread_id'], second['thread_id'])
        self.assertEqual([c.args[0] for c in self.router.invoke.call_args_list], ['backend', 'tester'])
        self.assertIn('上次输出未通过校验', self.router.invoke.call_args_list[0].args[1])
        self.assertEqual({t['id']: t['attempts'] for t in self.store.get_tasks()}, {'api': 3, 'qa': 1, 'docs': 1})
        self.deliver.assert_called_once()

    def test_external_change_prevents_correction(self):
        target = self.root / 'backend/main.py'
        def reply(*args):
            target.parent.mkdir(exist_ok=True)
            target.write_text('manual = True')
            return 'incomplete'
        self.router.invoke.side_effect = reply
        self.assertEqual(self.generate()['status'], 'generation_failed')
        self.assertEqual(self.router.invoke.call_count, 1)
        self.assertEqual(target.read_text(), 'manual = True')
        self.assertEqual(snapshot(self.root)['nodes'][0]['issue']['code'], 'conflict')
        self.deliver.assert_not_called()

    def test_codex_default_and_explicit_argument_without_live_auth(self):
        result = Mock(returncode=0, stdout='\n'.join(json.dumps(row) for row in [
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'ok'}},
            {'type': 'turn.completed'}]))
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'fixture', 'CODEX_API_KEY': 'fixture',
                                      'OPENROUTER_API_KEY': 'fixture'}, clear=True), \
                patch('providers.codex_provider.subprocess.run', return_value=result) as run:
            for label in (None, 'default', 'gpt-6.3-astra'):
                self.assertEqual(CodexProvider(label).invoke('no network'), 'ok')
                args = run.call_args.args[0]
                env = run.call_args.kwargs['env']
                self.assertEqual(set(env), {'CODEX_HOME'})
                self.assertTrue(env['CODEX_HOME'].endswith('/.codex-business'))
                if label in (None, 'default'):
                    self.assertNotIn('--model', args)
                else:
                    self.assertEqual(args[args.index('--model') + 1], label)

    def test_clean_labels_do_not_claim_unknown_model(self):
        journal = RunJournal(self.store, {}, '', None, reviewed={}, new_release=False)
        with observe(journal, 'task:api'):
            model_start('codex', None, 0)
            model_start('openrouter', 'openrouter/free', 0)
        with self.store.session() as db:
            labels = [r[0] for r in db.execute("SELECT state FROM workflow_events WHERE node LIKE 'model:%' ORDER BY seq")]
        self.assertEqual(labels, ['codex/default', 'openrouter/free'])


if __name__ == '__main__':
    unittest.main()
