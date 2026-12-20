"""Resolve approved links without mutating the plan or trusting generated status files."""
from pathlib import PurePosixPath
import re

from core.v4.file_policy import safe_source_path
from core.v4.receipts import IDENT, canonical, sha
from core.v4.unittest_evidence import parse_unittest_evidence


_RANGE = re.compile(r'([A-Za-z_]+)([0-9]{1,5})-([A-Za-z_]+)([0-9]{1,5})')


def ids(values, *, required=True):
    if not isinstance(values, list) or len(values) > 1000 or (required and not values):
        raise ValueError('invalid acceptance links')
    result = set()
    for token in values:
        if not isinstance(token, str) or not IDENT.fullmatch(token):
            raise ValueError('invalid linked id')
        m = _RANGE.fullmatch(token)
        if m:
            lo, hi = int(m[2]), int(m[4])
            if m[1] != m[3] or len(m[2]) != len(m[4]) or not 0 <= hi-lo <= 500:
                raise ValueError('invalid id interval')
            result.update(m[1] + str(i).zfill(len(m[2])) for i in range(lo, hi+1))
        else:
            result.add(token)
        if len(result) > 2000:
            raise ValueError('too many linked ids')
    return result


# Only explicit, line-leading IDs; do not count technology names or inline citations.
_NUMBER = re.compile(r'^[ \t]*(?:[-*#>|]+[ \t]*)?([A-Z]{1,3}[0-9]{2})(?=[ |:：.、\t]|$)', re.MULTILINE)


def numbered(text):
    codes = set(_NUMBER.findall((text or '').replace('\r', '')))
    cases = {c for c in codes if c.startswith('AC') and c[2:].isdigit()}
    return codes - cases, cases


def matrix(plan, requirement=None, *, source_refs=None):
    strict = 'acceptance_policy' in plan or source_refs is not None
    if strict:
        from core.v4.acceptance_planning import POLICY, source_index
        if plan.get('acceptance_policy', POLICY) != POLICY:
            raise ValueError('unknown acceptance policy')
        if requirement is not None:
            source_refs = source_index(requirement)
        if source_refs is None:
            review = plan['acceptance']['review']
            source_refs = review['sources'], review['original_cases']
        original, expected_cases = ({v['id'] for v in seq} for seq in source_refs)
        if not original:
            raise ValueError('empty source index')
    else:
        original, expected_cases = numbered(requirement)
    ac = plan.get('acceptance_plan')
    if not isinstance(ac, dict) or ('cases' not in ac and 'case_count' not in ac):
        if strict or expected_cases:
            raise ValueError('numbered acceptance cases missing from plan')
        return {'cases':[], 'requirements':{}, 'unmapped':[]}
    cases = ac.get('cases')
    count = ac.get('case_count', len(cases) if isinstance(cases, list) else 0)
    if (not isinstance(cases, list) or type(count) is not int or not 0 < count <= 256 or count != len(cases)):
        raise ValueError('acceptance case count')
    owners, tasks, links = {}, {}, {k: set() for k in original} if strict else {}
    assigned = {}
    for task in plan['tasks']:
        name = task['id']
        if not IDENT.fullmatch(name) or name in tasks:
            raise ValueError('duplicate task')
        tasks[name] = task['role']
        for path in task['deliverables']:
            if path in owners or not safe_source_path(path):
                raise ValueError('unknown deliverable')
            owners[path] = name
        assigned[name] = ids(task.get('requirements', []), required=False)
        for code in assigned[name]:
            if not re.fullmatch('AC[0-9]+', code):
                links.setdefault(code, set())
    module_refs = set()
    for module in (plan.get('prd') or {}).get('modules', []):
        if isinstance(module, dict) and isinstance(module.get('requirements'), list):
            for code in ids(module['requirements'], required=False):
                module_refs.add(code)
                if not re.fullmatch('AC[0-9]+', code):
                    links.setdefault(code, set())
    seen, rows = set(), []
    for case in cases:
        name = case['id']
        if not IDENT.fullmatch(name) or name in seen:
            raise ValueError('invalid case identifier')
        seen.add(name)
        expected, file = case['expected'], case['test_file']
        dev, test = ids(case['development_tasks']), ids(case['test_tasks'])
        paths = case['implementation_files']
        if (not isinstance(paths,list) or not 1 <= len(paths) <= 128 or len(set(paths)) != len(paths)
                or not isinstance(expected,str) or not expected.strip() or len(expected) > 8192
                or not dev.union(test) <= tasks.keys() or any(tasks[t] != 'tester' for t in test)
                or any(tasks[t]=='tester' for t in dev) or owners.get(file) not in test
                or any(p not in owners or tasks[owners[p]] == 'tester' for p in paths)):
            raise ValueError('missing or invalid owner')
        reqs = sorted(ids(case['requirements']))
        if any(re.fullmatch('AC[0-9]+', code) for code in reqs):
            raise ValueError('case is not a requirement')
        for code in reqs:
            links.setdefault(code, set()).add(name)
        rows.append(dict(id=name, requirements=reqs, development_tasks=sorted(dev), test_tasks=sorted(test),
                         implementation_files=paths, extra_owners=sorted({owners[p] for p in paths} - dev),
                         test_file=file, expected_sha256=sha(expected.encode()), status='not_run'))
        if strict:
            rows[-1].update(test_method=case['test_method'], action_sha256=sha(case['action'].encode()))
    if strict:
        if set(links) != original or not module_refs <= original | seen or any(
                not refs <= original | seen for refs in assigned.values()):
            raise ValueError('non-source reference')
        for name, refs in assigned.items():
            related = [r for r in rows if name in r['development_tasks'] or name in r['test_tasks']]
            if not refs <= {code for row in related for code in [row['id'], *row['requirements']]}:
                raise ValueError('task assigned to unrelated case')
    if not original <= links.keys() or not expected_cases <= seen:
        raise ValueError('numbered requirement or case missing from plan')
    return {'cases':rows, 'requirements':{k:sorted(v) for k,v in sorted(links.items())},
            'unmapped':sorted(k for k,v in links.items() if not v)}


def _witness(file, method, modules):
    if not isinstance(method, str):
        return False
    if file.endswith('.md'):
        return bool(re.fullmatch(r'manual:[A-Za-z0-9_-]{1,80}',method))
    rows = [m for m in modules if file in m.get('test_files', [])]
    if len(rows) != 1 or rows[0].get('status') != 'passed' or rows[0].get('success') is not True:
        return False
    row = rows[0]
    if row.get('suite') == 'device':
        return row.get('verification') == 'independent_devices' and row.get('device_runs', 0) >= 2
    if not (type(row.get('test_count')) is int and row['test_count'] > 0):
        return False
    if file.endswith('.py'):
        # Demand the specific unittest leaf and source module, not just a green process.
        if not re.fullmatch(r'test\w{0,100}', method, re.ASCII):
            return False
        module = row.get('unittest_modules', {}).get(file)
        if not module or module.split('.')[-1] != PurePosixPath(file).stem:
            return False
        output = row.get('result', {})
        text = (output.get('stdout', '') + '\n' + output.get('stderr', '')).replace('\r\n', '\n')
        evidence = parse_unittest_evidence(text)
        if not evidence or evidence['passed_tests'] != row['test_count']:
            return False
        rx = re.compile(r'^' + re.escape(method) + r' \(' + re.escape(module) + r'\.\w+\.' +
                        re.escape(method) + r'\)(?:\n[^\n]+)? \.\.\. ok$', re.MULTILINE)
        return len(rx.findall(text)) == 1
    if not re.fullmatch(r'[A-Za-z0-9_:. -]{1,128}', method) or not method.strip():
        return False
    # Generic console text, even a matching substring, is not a per-case pass record.
    patterns = {'go': r'^--- PASS: %s \([0-9.]+s\)$', 'nodejs': r'^ok [0-9]+ - %s$'}
    pattern = patterns.get(row.get('language'))
    return bool(pattern and re.search(pattern % re.escape(method), row.get('result', {}).get('stdout', ''), re.M))


def evaluate(plan, hashes, tests, business):
    result = matrix(plan)
    rows = result['cases']
    facts = business['facts'] if business else {}
    if not rows:
        return result
    verdicts = facts.get('cases', {})
    if not isinstance(verdicts, dict) or not isinstance(facts.get('coverage', {}), dict):
        raise ValueError('invalid business evidence')
    ids_expected = {r['id'] for r in rows}
    if business and (set(verdicts) != ids_expected or 'business.json' not in business['files'] or
                     business['files']['business.json'] != sha(canonical(facts))):
        raise ValueError('independent report mismatch')
    # A reviewer can add missing links, never remove approved coverage or supply a new case.
    for code, names in facts.get('coverage', {}).items():
        targets = ids(names)
        if code not in result['unmapped'] or not targets <= ids_expected:
            raise ValueError('unexpected coverage claim')
        result['requirements'][code] = sorted(targets)
        for row in rows:
            if row['id'] in targets:
                row['requirements'] = sorted({*row['requirements'], code})
    result['unmapped'] = [k for k in result['unmapped'] if not result['requirements'][k]]
    for row in rows:
        item = verdicts.get(row['id'], {})
        method = item.get('method', '')
        actual = item.get('actual')
        if any(p not in hashes for p in [row['test_file'], *row['implementation_files']]):
            row['status'] = 'missing_files'
        elif not business:
            row['status'] = 'awaiting_independent_result'
        elif (item.get('status') != 'passed' or not isinstance(actual,str) or not actual.strip()
              or ('test_method' in row and method != row['test_method'])
              or item.get('expected_sha256') != row['expected_sha256']
              or not _witness(row['test_file'], method, tests['modules'])):
            row['status'] = 'insufficient_evidence'
        else:
            row.update(status='passed', method=method, actual_sha256=sha(actual.encode()))
    return result
