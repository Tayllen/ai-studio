"""Offline Linux transport tests. Every command is an isolated local Python fake."""
import fcntl
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from providers.planning_process import PlanningCancelled, PlanningOutputLimit, run_planning


class PlanningProcessTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[2])
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        self.events = []

    def launch(self, script, **kwargs):
        command = [sys.executable, '-I', '-c', textwrap.dedent(script)]
        options = dict(prompt='', cwd=self.cwd, env={'LANG': 'C.UTF-8'}, timeout=4,
                       on_event=self.events.append, cancelled=lambda: False)
        options.update(kwargs)
        original = subprocess.Popen
        children = []

        def spawn(*args, **kw):
            child = original(*args, **kw)
            children.append(child)
            return child

        try:
            with patch('providers.planning_process.subprocess.Popen', side_effect=spawn):
                return run_planning(command, **options)
        finally:
            self.assertLessEqual(len(children), 1)
            for child in children:
                self.assertIsNotNone(child.returncode)
                self.assertTrue(all(p.closed for p in (child.stdin, child.stdout, child.stderr)))
                with self.assertRaises(ChildProcessError):
                    os.waitpid(child.pid, os.WNOHANG)

    def test_fast_exit_and_unterminated_last_event(self):
        raw = '{"type":"thread.started"}\r\n{"type":"turn.started"}\n{"type":"turn.completed"}'
        result = self.launch(f'import sys;sys.stdout.buffer.write({raw.encode()!r})')
        self.assertIsInstance(result, subprocess.CompletedProcess)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, raw)
        self.assertEqual(result.stderr, '')
        self.assertEqual(self.events, ['started', 'started', 'finishing'])

    def test_nonzero_early_stdin_close_and_stderr_tail(self):
        result = self.launch("""
            import os, sys
            os.close(0)
            sys.stderr.write("discard this" + "x" * 200000 + " HTTP 429")
            sys.exit(7)
        """, prompt='p' * 2000000)
        self.assertEqual(result.returncode, 7)
        self.assertLessEqual(len(result.stderr.encode()), 8192)
        self.assertTrue(result.stderr.endswith(' HTTP 429'))
        self.assertNotIn('discard this', result.stderr)
        self.assertEqual(self.events, [])

    def test_full_duplex_and_fragmented_large_json(self):
        prompt = '输入' * 300000
        result = self.launch(r"""
            import os, sys, time
            assert os.getpid() == os.getpgrp() == os.getsid(0)
            sys.stderr.buffer.write(b'x' * 500000)
            sys.stderr.buffer.flush()
            sys.stdout.buffer.write(b'{"type":"item.completed","item":{"type":"agent_message","text":"' + b'y' * 800000)
            word = "你好".encode()
            sys.stdout.buffer.write(word[:1])
            sys.stdout.buffer.flush()
            time.sleep(.03)
            sys.stdout.buffer.write(word[1:] + b'"}}\n')
            sys.stdout.buffer.flush()
            assert sys.stdin.buffer.read() == ('输入' * 300000).encode()
            print('{"type":"turn.completed"}')
        """, prompt=prompt)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout.splitlines()[0])['item']['text'], 'y' * 800000 + '你好')
        self.assertEqual(self.events, ['activity', 'finishing'])

    def test_only_recognized_progress_no_payload(self):
        raw = '\n'.join([
            'private log', 'null', '{"type":[]}', '[' * 1100, '{}',
            '{"type":"connected"}', '{"type":"response.created"}',
            '{"type":"item.started"}', '{"type":"item.updated","item":"private"}',
            '{"type":"item.completed","item":{"type":"userMessage","text":"private"}}',
            '{"type":"item.completed","item":{"type":"user_message"}}',
            '{"type":"item.started","item":{"type":"message","role":"user"}}',
            '{"type":"item.started","item":{"type":"log"}}',
            '{"type":"error","message":"private"}', '{"type":"turn.failed"}',
            '{"type":"response.output_text.delta","delta":""}',
            '{"type":"thread.started","thread_id":"private"}',
            '{"type":"item.started","item":{"type":"reasoning","text":"private"}}',
            '{"type":"item.updated","item":{"type":"agentMessage"}}',
            '{"type":"response.output_text.delta","delta":"private"}',
            '{"type":"turn.completed","usage":{"private":1}}',
        ])
        result = self.launch(f"""import sys
print('{{"type":"item.completed","item":{{"type":"agent_message"}}}}',file=sys.stderr)
sys.stdout.write({raw!r})""")
        self.assertEqual(result.stdout, raw)
        self.assertEqual(self.events, ['started', 'activity', 'activity', 'activity', 'finishing'])

    def test_hard_deadline_under_silence_and_traffic(self):
        for script in (
            'import time;time.sleep(15)',
            'import os,time;os.close(1);os.close(2);time.sleep(15)',
            'import os,time\nwhile True: os.write(1,b"private"*500);time.sleep(.001)',
            'import os,time\nwhile True: os.write(2,b"private"*500);time.sleep(.001)',
            'import time\nwhile True: print(\'{"type":"turn.started"}\',flush=True);time.sleep(.01)',
        ):
            with self.subTest(script=script):
                start = time.monotonic()
                with self.assertRaises(subprocess.TimeoutExpired) as caught:
                    self.launch(script, timeout=.25, prompt='private' * 300000)
                elapsed = time.monotonic() - start
                self.assertGreaterEqual(elapsed, .23)
                self.assertLess(elapsed, 2)
                self.assertIsNone(caught.exception.output)
                self.assertIsNone(caught.exception.stderr)
                self.assertNotIn('private', str(caught.exception))

    def test_pre_cancelled_never_spawns(self):
        with self.assertRaises(PlanningCancelled):
            self.launch('open("ran","w")', cancelled=lambda: True)
        self.assertFalse((self.cwd / 'ran').exists())

    def test_live_cancellation_and_low_poll_rate(self):
        checks = []

        def cancelled():
            checks.append(time.monotonic())
            return bool(self.events)

        with self.assertRaises(PlanningCancelled):
            self.launch("""
                import time
                print('{"type":"turn.started"}', flush=True)
                time.sleep(15)
            """, cancelled=cancelled)
        self.assertEqual(self.events, ['started'])
        self.assertLess(len(checks), 12)
        self.assertLess(checks[-1] - checks[0], 1.5)

    def test_callback_failure_still_reaps(self):
        def fail(_):
            raise RuntimeError('callback')

        with self.assertRaisesRegex(RuntimeError, 'callback'):
            self.launch("""
                import time
                print('{"type":"thread.started"}', flush=True)
                time.sleep(15)
            """, on_event=fail)

    def test_combined_limit_includes_discarded_stderr(self):
        with self.assertRaises(PlanningOutputLimit) as caught:
            self.launch("""
                import sys,time
                sys.stderr.write("private" + "x" * (5 * 1024 * 1024))
                sys.stderr.flush()
                sys.stdout.write("y" * (4 * 1024 * 1024))
                sys.stdout.flush()
                time.sleep(15)
            """)
        self.assertNotIn('private', str(caught.exception))

    def test_inherited_pipes_do_not_keep_group_alive(self):
        script = """
            import os, time, fcntl
            r, w = os.pipe()
            if os.fork() == 0:
                with open('lock', 'w') as f:
                    fcntl.flock(f, fcntl.LOCK_EX)
                    os.write(w, b'1')
                    time.sleep(15)
                os._exit(0)
            os.read(r, 1)
            print('{"type":"thread.started"}', flush=True)
        """
        for mode in ('exit', 'cancel', 'timeout'):
            with self.subTest(mode=mode):
                self.events.clear()
                if mode == 'exit':
                    self.assertEqual(self.launch(script, timeout=2).returncode, 0)
                else:
                    expected = PlanningCancelled if mode == 'cancel' else subprocess.TimeoutExpired
                    with self.assertRaises(expected):
                        self.launch(textwrap.dedent(script) + 'time.sleep(15)', timeout=.5,
                                    cancelled=lambda: mode == 'cancel' and bool(self.events))
                self.assertEqual(self.events, ['started'])
                with (self.cwd / 'lock').open() as f:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_fast_exit_cancellation_wins_before_return(self):
        with self.assertRaises(PlanningCancelled):
            self.launch("""print('{"type":"turn.completed"}')""", cancelled=lambda: bool(self.events))
        self.assertEqual(self.events, ['finishing'])

    def test_cancel_check_failure_reaps_live_process(self):
        def check():
            if self.events:
                raise RuntimeError('check failed')
            return False

        with self.assertRaisesRegex(RuntimeError, 'check failed'):
            self.launch("""
                import time
                print('{"type":"turn.started"}', flush=True)
                time.sleep(15)
            """, cancelled=check)
