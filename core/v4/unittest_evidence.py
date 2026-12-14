"""Conservative evidence for successful Python 3.13 unittest discovery (-v)."""
import re


_SEPARATOR = '-' * 70
_SUMMARY = re.compile(r'Ran ([1-9][0-9]{0,5}) (tests?) in [0-9]{1,9}\.[0-9]{3}s')


def _case(header):
    method, _, path = header.partition(' (')
    if not method.startswith('test') or not method.isidentifier() or not path.endswith(')'):
        return False
    parts = path[:-1].split('.')
    return len(parts) >= 3 and parts[-1] == method and all(p.isidentifier() for p in parts)


def _skip(status):
    # unittest uses repr(reason). Never evaluate it or count words inside it.
    if not status.startswith('skipped '):
        return False
    reason = status[8:]
    if len(reason) < 2 or reason[0] not in "'\"" or reason[-1] != reason[0]:
        return False
    escaped = False
    for char in reason[1:-1]:
        if escaped:
            escaped = False
        elif char == '\\':
            escaped = True
        elif char == reason[0]:
            return False
    return not escaped


def parse_unittest_evidence(output: str) -> dict | None:
    """Cross-check verbose records and footer, not the exit status or authenticity."""
    if not isinstance(output, str) or len(output) > 1024 * 1024 or output.count('\n') > 32768:
        return None
    lines = output.replace('\r\n', '\n').rstrip('\n').split('\n')
    if len(lines) < 5 or lines[-4] != _SEPARATOR or lines[-2] != '':
        return None
    summary = _SUMMARY.fullmatch(lines[-3])
    if not summary or any(len(line) > 8192 or not line.isprintable() for line in lines):
        return None

    seen = set()
    passed = skipped = 0
    records = iter(lines[:-5] if not lines[-5] else lines[:-4])
    for line in records:
        header, marker, status = line.partition(' ... ')
        if not _case(header):
            # stdout precedes stderr. Only ignore unambiguous non-result preamble.
            if seen or marker or line.lstrip().startswith((
                    'test', 'Ran ', 'OK', 'FAILED', 'ERROR', 'FAIL:', 'Traceback',
                    'NO TESTS RAN', '...', _SEPARATOR, '=' * 70)):
                return None
            continue
        if header in seen:
            return None
        seen.add(header)
        if not marker:
            # A shortDescription occupies the next line, not another test.
            description, marker, status = next(records, '').partition(' ... ')
            if (not marker or not description.strip() or _case(description)
                    or description.startswith(('Ran ', 'OK (', _SEPARATOR))):
                return None
        if status == 'ok':
            passed += 1
        elif _skip(status):
            skipped += 1
        else:
            return None

    total = passed + skipped
    if summary.groups() != (str(total), 'test' if total == 1 else 'tests'):
        return None
    if lines[-1] != (f'OK (skipped={skipped})' if skipped else 'OK'):
        return None
    return {'passed_tests': passed, 'skipped_tests': skipped}
