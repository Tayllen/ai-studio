"""Deterministic project-wide test constraints, not a claim of business coverage."""
import hashlib
import os
import re
import stat
from pathlib import Path

REQUIREMENT = 'docs/requirements.md'
MAX_REQUIREMENT_BYTES = 256 * 1024
# Deliberately limit the grammar to explicit lower bounds, not an LLM's interpretation.
_LIMIT = re.compile(
    r'(?:至少|最少|不少于|不低于|>=|≥|\bat\s+least\b|\bminimum\s+of\b)\s*'
    r'(?:有|执行|编写|提供|通过)?\s*([0-9０-９一二三四五六七八九十百千万两零〇.，,]{1,28})\s*'
    r'(?:个|条|项)?\s*(?:有效的?|通过的?|自动化|单元|集成|冒烟|valid\s+|passing\s+)*'
    r'(?:测试用例|测试案例|测试(?!人员|工程师|文件|环境|模块|报告)|tests?\b(?:\s+cases?\b)?)', re.I)
_NO_SKIP = re.compile(
    r'(?:禁止|严禁|不允许|不得|不能|不可|不准|不要)\s*(?:有|出现|使用)?\s*(?:任何|任一|全部|任意)?\s*'
    r'(?:跳过(?:\s*(?:任何|任一|任意|部分|所有|全部|一个)?\s*(?:测试(?:用例)?|用例)|(?=\s*(?:[，。；,.、]|$)))|skip\b)'
    r'|(?:测试(?:用例)?|用例)\s*(?:不得|禁止|不允许|不能)\s*(?:被)?跳过'
    r'|(?<![0-9０-９])(?:零|0)\s*跳过|\b(?:no skipped tests?|no skips?|do not skip (?:any )?tests?)\b', re.I)
_PER_GROUP = re.compile(r'(?:每(?:个|种|一)?(?:模块|文件|需求|接口|功能|方法|项目组)|per\s+(?:module|file|requirement))', re.I)
_COUNTS = ('passed_tests', 'skipped_tests')


def rules_for(text):
    """Return only constraints extracted from the user's input, never the generated plan."""
    # Bound optional whitespace matching on long pasted and archived requirements.
    text = re.sub(r'[^\S\n]+', ' ', text)
    minima, review = set(), False
    for phrase in re.split(r'[；;。\n]', text):
        for m in _LIMIT.finditer(phrase):
            token = m[1]
            if not token.isdecimal() or not 1 <= int(token) <= 1000000 or _PER_GROUP.search(phrase):
                review = True
            else:
                minima.add(int(token))
    forbid = bool(_NO_SKIP.search(text))
    if not (minima or review or forbid):
        return None
    return {'min_tests': max(minima, default=None), 'forbid_skips': forbid,
            'review_required': review or len(minima) > 1}


def approved_text(root, hashes=None, *, expected=None):
    """Load just the original requirement. Never follow a missing/replaced link."""
    root = Path(root)
    path = root / REQUIREMENT
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError('需求文件不允许链接')
    if not path.exists():
        if expected is not None or (hashes is not None and REQUIREMENT in hashes):
            raise ValueError('缺少已审批的需求文件')
        return None  # Standalone CLI build of a source-only project.
    if not path.is_file():
        raise ValueError('需求文件类型异常')
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
        with os.fdopen(fd, 'rb') as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError('需求文件类型异常')
            raw = stream.read(MAX_REQUIREMENT_BYTES + 1)
    finally:
        os.close(directory)
    if len(raw) > MAX_REQUIREMENT_BYTES or (hashes is not None and
            hashes.get(REQUIREMENT) != hashlib.sha256(raw).hexdigest()):
        raise ValueError('需求文件超限或已变更')
    text = raw.decode('utf-8')

    def normalized(value):
        return value.replace('\r\n', '\n').replace('\r', '\n')

    if expected is not None and normalized(text) != normalized(expected):
        raise ValueError('需求文件与已审批内容不一致')
    return text


def approved_rules(root, hashes=None, *, expected=None):
    text = approved_text(root, hashes, expected=expected)
    return rules_for(text) if text is not None else None


def _count(value):
    return type(value) is int and 0 <= value <= 1000000


def _totals(tests):
    modules = tests.get('modules')
    if not isinstance(modules, list) or not modules:
        return None, None
    seen = set()
    passed = skipped = 0
    for row in modules:
        if not isinstance(row, dict) or row.get('language') not in ('python', 'static_web'):
            return None, None
        key = (row['language'], row.get('relative_path'))
        evidence = row.get('case_evidence')
        if (not isinstance(key[1], str) or not key[1] or key in seen or
                not isinstance(evidence, dict) or set(evidence) != set(_COUNTS) or
                not all(_count(evidence[k]) for k in _COUNTS) or
                not _count(row.get('test_count')) or row['test_count'] != evidence['passed_tests'] or
                row.get('success') is not (row['test_count'] > 0) or
                row.get('status') != ('passed' if row['test_count'] > 0 else 'no_tests') or
                (tests.get('success') is True and row.get('success') is not True)):
            return None, None
        seen.add(key)
        passed += evidence['passed_tests']
        skipped += evidence['skipped_tests']
    if (type(tests.get('total')) is not int or len(seen) != tests['total'] or
            not _count(passed) or not _count(skipped)):
        return None, None
    return passed, skipped


def evaluate(rules, tests):
    passed, skipped = _totals(tests)
    minimum = rules['min_tests']
    reasons = []
    if rules['review_required']:
        reasons.append('ambiguous_requirement')
    if passed is None:
        reasons.append('evidence_missing')
    else:
        if minimum is not None and passed < minimum:
            reasons.append('below_minimum')
        if rules['forbid_skips'] and skipped:
            reasons.append('skips_forbidden')
        if tests.get('success') is not True and not reasons:
            reasons.append('evidence_missing')
    status = ('unverified' if rules['review_required'] or 'evidence_missing' in reasons else
              'blocked' if reasons else 'passed')
    return dict(version=1, min_tests=minimum, forbid_skips=rules['forbid_skips'],
                passed_tests=passed, skipped_tests=skipped, status=status, reasons=reasons)


def valid_proof(proof, rules):
    """Validate the bounded archive summary against that version's source requirement."""
    if (not rules or rules['review_required'] or not isinstance(proof, dict) or
            set(proof) != {'version', 'min_tests', 'forbid_skips', *_COUNTS, 'status', 'reasons'}):
        return False
    minimum = rules['min_tests']
    return bool(type(proof['version']) is int and proof['version'] == 1 and
                type(proof['min_tests']) is type(minimum) and proof['min_tests'] == minimum and
                proof['forbid_skips'] is rules['forbid_skips'] and proof['status'] == 'passed' and
                proof['reasons'] == [] and all(_count(proof[k]) for k in _COUNTS) and
                proof['passed_tests'] >= (minimum or 1) and
                (not rules['forbid_skips'] or proof['skipped_tests'] == 0))
