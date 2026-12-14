import io
import unittest

from core.v4.unittest_evidence import parse_unittest_evidence as parse


ONE = 'test_one (test_api.Suite.test_one)'
TWO = 'test_two (test_api.Suite.test_two)'
OK = ONE + ' ... ok'
SKIP = TWO + " ... skipped '暂不支持'"


def report(records, total=1, verdict='OK'):
    noun = 'test' if total == 1 else 'tests'
    return f"{records}\n\n{'-' * 70}\nRan {total} {noun} in 0.001s\n\n{verdict}\n"


def runner_output(*names):
    class Sample(unittest.TestCase):
        def test_one(self):
            pass

        def test_中文(self):
            """检查中文描述。"""

        @unittest.skip("don't count ... ok")
        def test_optional(self):
            """暂时跳过"""

        @unittest.expectedFailure
        def test_expected(self):
            self.fail()

    Sample.__qualname__ = 'Sample'
    stream = io.StringIO()
    suite = unittest.TestSuite(Sample(name) for name in names)
    unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    return '\n' + stream.getvalue()


class TestUnittestEvidence(unittest.TestCase):
    def test_real_verbose_output(self):
        for names, passed, skipped in (
            (['test_one'], 1, 0),
            (['test_中文', 'test_one'], 2, 0),
            (['test_optional'], 0, 1),
            (['test_optional', 'test_中文', 'test_one'], 2, 1),
        ):
            with self.subTest(names=names):
                self.assertEqual(parse(runner_output(*names)),
                                 {'passed_tests': passed, 'skipped_tests': skipped})

    def test_real_expected_failure_and_empty_suite(self):
        self.assertIsNone(parse(runner_output('test_expected', 'test_one')))
        self.assertIsNone(parse(runner_output()))

    def test_stdout_crlf_and_no_final_newline(self):
        raw = 'starting server\n' + report(OK).rstrip('\n')
        self.assertEqual(parse(raw.replace('\n', '\r\n')), {'passed_tests': 1, 'skipped_tests': 0})

    def test_docstrings_and_quoted_reasons(self):
        records = ONE + '\n中文说明 ... ok\n' + TWO + r"""
中文说明 ... skipped 'it\'s optional ... ok'"""
        self.assertEqual(parse(report(records, 2, 'OK (skipped=1)')),
                         {'passed_tests': 1, 'skipped_tests': 1})

    def test_all_skipped(self):
        records = ONE + " ... skipped ''\n" + SKIP
        self.assertEqual(parse(report(records, 2, 'OK (skipped=2)')),
                         {'passed_tests': 0, 'skipped_tests': 2})

    def test_counts_must_agree(self):
        for raw in (report(OK, 2), report(OK, 0), report(OK + '\n' + SKIP),
                    report(SKIP), report(SKIP, 1, 'OK (skipped=2)'),
                    report(OK, 1, 'OK (skipped=1)'), report(OK).replace('1 test ', '1 tests '),
                    report(OK + '\n' + OK, 2)):
            self.assertIsNone(parse(raw))

    def test_no_summary_only_or_duplicate_evidence(self):
        good = report(OK)
        for raw in ('', None, 'Ran 1 test in 0.001s', report(''), report('... ok'),
                    good + good, 'Ran 1 test in 0.001s\n' + good,
                    good + 'OK\n', good + 'other\n', report('fake ... ok'),
                    good.replace('-' * 70, ''), good.replace('\n\nOK', '\nOK')):
            self.assertIsNone(parse(raw))

    def test_truncation_at_either_end(self):
        good = report(OK + '\n' + SKIP, 2, 'OK (skipped=1)')
        for end in range(len(good) - 1):
            self.assertIsNone(parse(good[:end]))
        for start in (1, 5, good.index(TWO), good.index('Ran')):
            self.assertIsNone(parse(good[start:]))

    def test_ambiguous_or_unsupported_records(self):
        for line in (ONE, ONE + '\n' + SKIP, ONE + '\n' + TWO + ' ... ok',
                     ONE + ' ... expected failure', ONE + ' ... unexpected success',
                     ONE + ' ... ok ... ok', ONE + ' ... ERROR',
                     ONE + ' ... skipped', ONE + " ... skipped 'missing",
                     ONE + " ... skipped 'reason' ... ok", ONE + ' ... skipped run()',
                     'test_bad (test_api.Suite.test_other) ... ok',
                     '  ' + OK, 'setUpClass (test_api.Suite) ... skipped "reason"',
                     OK + '\n  ' + ONE + ' (a=1) ... ok', OK + '\rjunk',
                     OK + '\nnoise'):
            with self.subTest(line=line):
                self.assertIsNone(parse(report(line)))

    def test_skip_reason_is_never_executed(self):
        self.assertIsNone(parse(report(ONE + ' ... skipped print(42)', 1, 'OK (skipped=1)')))
        self.assertEqual(parse(report(ONE + " ... skipped 'print(42)'", 1, 'OK (skipped=1)')),
                         {'passed_tests': 0, 'skipped_tests': 1})

    def test_resource_limits(self):
        good = report(OK)
        for raw in ('x' * 8193 + '\n' + good, '\n' * 33000 + good,
                    ('x' * 4096 + '\n') * 256 + good, good.replace('1 test', '9' * 6000 + ' tests')):
            self.assertIsNone(parse(raw))
