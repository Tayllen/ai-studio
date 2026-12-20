"""Fail-closed dispatch from approved ownership and structured diagnostics only."""
import hashlib
import json
import os
import stat
from dataclasses import dataclass
from pathlib import PurePosixPath

from core.v4 import assurance, traceability
from core.v4.acceptance_planning import validate_review
from core.v4.build_registry import BUILD_REGISTRY
from core.v4.dependency_manager import validate_tasks
from core.v4.diagnostic_registry import get_error_policy
from core.v4.file_policy import safe_source_path
from core.v4.project_detector import test_tree
from core.v4.receipts import IDENT
from core.v4.repair_policy import MAX_FILE_BYTES, MAX_REPAIR_FILES, validate_repair_path
from core.v4.requirement_gate import approved_text, rules_for
from core.v4.test_detector import test_language


DEVELOPERS = {'backend', 'frontend_app', 'frontend_web', 'frontend_admin', 'frontend_h5'}
_REASONS = {
    'plan': ('planning', 'manager', '请核对已审批规划、任务归属和验收映射，禁止推测修复。'),
    'mapping': ('planning', 'manager', '请补齐需求与验收场景的唯一任务、文件映射。'),
    'environment': ('environment', 'operator', '请检查验收环境、离线依赖、工具链及资源。'),
    'approval': ('evidence', 'reviewer', '请核验审批记录和独立签署凭据。'),
    'review': ('evidence', 'reviewer', '请完成独立审查并复核审查结论。'),
    'evidence': ('evidence', 'tester', '请补齐业务验收和可验证的测试证据。'),
    'journey': ('evidence', 'tester', '请补齐联调场景配置并核验真实联调结果。'),
    'test': ('test', 'tester', '请复核测试断言、测试范围与预期，不自动修改测试或推测业务缺陷。'),
    'manual': ('manual', 'manual', '无法唯一定位可修复的业务源码，请人工复核。'),
    'stopped': ('manual', 'manual', '自动修复未通过完整复验，已停止，请人工复核。'),
    'passed': ('manual', 'manual', '验收已通过，无需修复。'),
}
_SOURCE = '已按诊断路径和审批交付归属定位原开发任务。'
_LEGACY = '历史无规划项目，按原受限修复策略处理。'
INVALID = (ValueError, KeyError, TypeError, AttributeError, OSError, RecursionError, OverflowError)


def handoff(code, case_ids=(), task_id=None):
    kind, role, reason = _REASONS[code]
    return dict(kind=kind, role=role, task_id=task_id, case_ids=sorted(set(case_ids)),
                reason=reason, automatic=False)


def source(role, task_id=None, case_ids=()):
    return dict(kind='source', role=role, task_id=task_id, case_ids=sorted(set(case_ids)),
                reason=_SOURCE if task_id else _LEGACY, automatic=True)


def public_route(value):
    """Never forward arbitrary provider text, diagnosis fields or unknown role names."""
    try:
        task, cases = value['task_id'], value['case_ids']
        if task is not None and not IDENT.fullmatch(task):
            return handoff('manual')
        if not isinstance(cases, list) or len(cases) > 256 or not all(IDENT.fullmatch(c) for c in cases):
            return handoff('manual')
        if value['automatic'] is True and value['role'] in DEVELOPERS:
            return source(value['role'], task, cases)
        for code, (kind, role, reason) in _REASONS.items():
            if (value['kind'], value['role'], value['reason']) == (kind, role, reason):
                return handoff(code, cases, task)
    except INVALID:
        pass
    return handoff('manual')


def blocker(report, plan=None):
    """Classify terminal gates before considering any model or source edit."""
    status = report.get('status')
    details = report.get('assurance') or {}
    journey = details.get('journey') or {}
    failed = journey.get('failed_case_ids', [])
    if not isinstance(failed, list) or len(failed) > 256 or not all(isinstance(k, str) for k in failed):
        return handoff('mapping')
    if failed and (not plan or not set(failed) <= plan.expected.keys()):
        return handoff('mapping')
    if status == 'environment_unavailable' or journey.get('status') == 'environment_unavailable':
        return handoff('environment', failed)
    flags = set(details.get('blockers') or ())
    trace = details.get('trace') or {}
    if flags & {'invalid_mapping', 'unmapped_requirements', 'missing_mapping', 'traceability'} or trace.get('unmapped'):
        return handoff('mapping')
    if flags & {'source_changed'}:
        return handoff('manual')
    if failed or flags & {'journey_specification', 'journey_execution'}:
        owners = {plan.owners[c['test_file']]['id'] for c in plan.cases if c['id'] in failed} if failed else set()
        return handoff('journey', failed, next(iter(owners)) if len(owners) == 1 else None)
    if 'target_evidence' in flags and (report.get('unsupported_targets') or any(
            row.get('ready') is False for row in details.get('targets', []))):
        return handoff('environment')
    if flags & {'target_evidence', 'invalid_evidence', 'missing_signature', 'missing_approval',
                'signature_missing', 'approval_missing'}:
        return handoff('approval')
    if flags & {'independent_review', 'review_findings'}:
        return handoff('review')
    if 'business_evidence' in flags:
        rows = [c for c in trace.get('cases', []) if c.get('status') != 'passed']
        ids = [c.get('id') for c in rows]
        if ids and (not plan or any(not isinstance(k, str) or k not in plan.expected for k in ids)):
            return handoff('mapping')
        if any(c.get('status') == 'awaiting_independent_result' for c in rows):
            return handoff('approval', ids)
        return handoff('evidence', ids)
    if 'ambiguous_requirement' in (report.get('test_policy') or {}).get('reasons', []):
        return handoff('mapping')
    if (report.get('test_policy') or {}).get('status') == 'blocked':
        return handoff('evidence')
    if flags or details.get('status') == 'blocked':
        return handoff('manual')
    if status == 'verification_incomplete':
        return handoff('evidence')
    return None


def preflight(readiness):
    flags = readiness.get('blockers', readiness)
    if isinstance(flags, (dict, list)):
        known = {'traceability', 'unmapped_requirements', 'missing_mapping', 'invalid_mapping',
                 'missing_approval', 'missing_signature', 'signature_missing', 'approval_missing',
                 'independent_review', 'review_findings', 'journey_specification', 'journey_execution',
                 'business_evidence', 'target_evidence', 'invalid_evidence'}
        selected = [k for k in flags if isinstance(k, str) and k in known]
        if selected:
            return blocker({'assurance': {'blockers': selected}})
    return handoff('environment')


def _invalid_number(_):
    raise ValueError('非法规划数字')


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('重复的规划字段')
    return result


def _read_plan(root, digest):
    # Workspace hashes intentionally omit links. An omitted plan is not proof of a legacy project.
    directory = os.open(root / 'docs', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(PurePosixPath(assurance.PLAN).name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                     dir_fd=directory)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > assurance.MAX_PLAN:
                raise ValueError('无效规划')
            raw = stream.read(assurance.MAX_PLAN + 1)
    finally:
        os.close(directory)
    if len(raw) > assurance.MAX_PLAN or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('规划已更改')
    return json.loads(raw.decode('utf-8'), object_pairs_hook=_unique, parse_constant=_invalid_number)


@dataclass
class Ownership:
    owners: dict
    cases: list
    expected: dict
    policy: dict | None
    incomplete: bool


def ownership(root, hashes, *, required=False, approved_plan=None, outputs=None):
    """None means genuinely unplanned. Invalid or missing managed plans raise, never fall back."""
    if assurance.PLAN not in hashes:
        if (required or approved_plan is not None or outputs or (root / 'docs').is_symlink()
                or os.path.lexists(root / assurance.PLAN)):
            raise ValueError('缺少审批规划')
        return None
    plan = _read_plan(root, hashes[assurance.PLAN])
    if approved_plan is not None and plan != approved_plan:
        raise ValueError('规划不匹配')
    tasks = plan['tasks']
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 100:
        raise ValueError('任务无效')
    if any(not IDENT.fullmatch(t['id']) or not isinstance(t.get('dependencies', []), list) for t in tasks):
        raise ValueError('任务编号或依赖无效')
    # Older snapshots omit empty dependencies. Apply the generator's full path, scope and DAG checks.
    validate_tasks([{'dependencies': [], **t} for t in tasks])
    owners = {file: task for task in tasks for file in task['deliverables']}
    if outputs and not owners.keys() <= outputs.keys():
        raise ValueError('规划与汇总不符')
    text = approved_text(root, hashes)
    validate_review(plan, text)
    if 'acceptance_plan' in plan and not isinstance(plan['acceptance_plan'], dict):
        raise ValueError('验收规划无效')
    matrix = traceability.matrix(plan, text)
    incomplete = bool(matrix['unmapped'] or any(c['extra_owners'] for c in matrix['cases']))
    expected = {}
    if matrix['cases']:
        for case in plan['acceptance_plan']['cases']:
            expected[case['id']] = {key: case[key] for key in ('expected', 'action', 'kind', 'test_method')
                                    if isinstance(case.get(key), str)}
    return Ownership(owners, matrix['cases'], expected, rules_for(text) if text else None, incomplete)


def is_test_file(name):
    path = PurePosixPath(name.lower())
    return (test_tree(path.parent) or path.name.startswith('test') or path.name.endswith(
        ('_test.py', '_test.dart', '_test.go', '_test.php', 'test.java', 'tests.java'))
        or '.test.' in path.name or '.spec.' in path.name or test_language(path) not in (None, 'rust'))


def _resolve(module, file, hashes, owners):
    # The runner mounts either the entire project or just the module at /workspace.
    # Try both exact layouts; never search for a basename elsewhere.
    if not isinstance(file, str):
        return None
    path = file.removeprefix('/workspace/').removeprefix('./')
    if not safe_source_path(path):
        return None
    choices = {p for p in (path, (module / path).as_posix()) if p in hashes or p in owners}
    if len(choices) != 1:
        return None
    name = choices.pop()
    if name not in hashes or name not in owners:
        return None
    if not is_test_file(name) and not PurePosixPath(name).is_relative_to(module):
        return None
    return name


def _review_test(plan, tests, declared):
    rows = [case for case in plan.cases if case['test_file'] in tests or (not tests and case['id'] in declared)]
    if declared:
        if not set(declared) <= {c['id'] for c in rows}:
            return handoff('mapping')
        rows = [c for c in rows if c['id'] in declared]
        tests = {c['test_file'] for c in rows}
    tasks = {plan.owners[name]['id'] for name in tests if plan.owners[name]['role'] == 'tester'}
    return handoff('test', [c['id'] for c in rows], next(iter(tasks)) if len(tasks) == 1 else None)


def _locate(root, hashes, plan, failure, testing):
    module = failure.get('relative_path', '.')
    if module != '.' and not safe_source_path(module):
        return handoff('manual'), []
    module = PurePosixPath(module)
    if failure.get('suite') == 'contract' and module.parts[:1] == ('tests',):
        if failure.get('source') not in (None, str(root)):
            return handoff('manual'), []
        module = PurePosixPath(*module.parts[1:])
    elif failure.get('source') not in (None, str(root / module)):
        return handoff('manual'), []
    locations = failure.get('locations', [])
    if not isinstance(locations, list) or len(locations) > 30:
        return handoff('manual'), []
    files, tests = set(), set()
    for location in locations:
        name = _resolve(module, location['file'], hashes, plan.owners)
        if not name:
            return handoff('test' if testing else 'manual'), []
        if is_test_file(name) or plan.owners[name]['role'] == 'tester':
            tests.add(name)
        else:
            files.add(name)
    assigned = {p for p in failure.get('test_files', []) if p in plan.owners and plan.owners[p]['role'] == 'tester'}
    if tests and assigned and not tests <= assigned:
        return handoff('test'), []
    declared = failure.get('case_ids', [])
    if (not isinstance(declared, list) or len(declared) > 256
            or any(not isinstance(k, str) or k not in plan.expected for k in declared)):
        return handoff('mapping'), []
    assertion = (failure.get('error_type') == 'test_failure'
                 and (tests or 'assertionerror' in str(failure.get('diagnostic_text', '')).lower()))
    if not files or assertion:
        if testing or tests:
            return _review_test(plan, tests or assigned, declared), []
        return handoff('manual'), []
    owners = {plan.owners[name]['id'] for name in files}
    if len(owners) != 1 or len(files) > MAX_REPAIR_FILES:
        return handoff('manual'), []
    task = plan.owners[next(iter(files))]
    if task['role'] not in DEVELOPERS:
        return handoff('manual'), []
    for name in files:
        info = validate_repair_path(root, name).stat()
        if info.st_nlink != 1 or info.st_size > MAX_FILE_BYTES:
            return handoff('manual'), []
    scope = tests or assigned
    cases = [c for c in plan.cases if task['id'] in c['development_tasks']
             and files.intersection(c['implementation_files']) and (not scope or c['test_file'] in scope)]
    if not set(declared) <= {case['id'] for case in cases}:
        return handoff('mapping'), []
    if declared:
        cases = [c for c in cases if c['id'] in declared]
    if plan.cases and (not files.issubset({p for c in cases for p in c['implementation_files']})
                       or not tests.issubset({c['test_file'] for c in cases})):
        return handoff('mapping'), []
    return source(task['role'], task['id'], [c['id'] for c in cases]), sorted(files)


def dispatch(root, hashes, plan, failures, testing):
    """Every failure must be attributable to the same developer before any call."""
    if plan and plan.incomplete:
        return handoff("mapping"), []
    if not failures:
        return handoff('test' if testing else 'manual'), []
    for item in failures:
        policy = get_error_policy(item.get('error_type'))
        if policy['category'] not in ('code', 'unknown', 'security'):
            return handoff('environment'), []
        if item.get('repairable') is not True or (plan and not policy['repairable']):
            return handoff('test' if testing else 'manual'), []
    if plan is None:
        return None, []  # legacy selector in RepairEngine
    routes = [_locate(root, hashes, plan, item, testing) for item in failures]
    for route, _ in routes:
        if not route['automatic']:
            return route, []
    files = sorted({name for _, names in routes for name in names})
    if len({r['task_id'] for r, _ in routes}) != 1 or len(files) > MAX_REPAIR_FILES:
        return handoff('manual'), []
    route = routes[0][0]
    return source(route['role'], route['task_id'], [c for r, _ in routes for c in r['case_ids']]), files


def context(plan, route, files):
    """Only constraints linked to this approved owner; never send the complete plan."""
    task = plan.owners[files[0]]
    cases = [dict(id=row['id'], requirements=row['requirements'], **plan.expected[row['id']])
             for row in plan.cases if row['id'] in route['case_ids']]
    constraints = dict(cases=cases, test_policy=plan.policy, requirements=task.get('requirements', []),
                       task_constraints=task.get('constraints', []))
    if len(json.dumps(constraints, ensure_ascii=False)) > 20000:
        raise ValueError('约束过长')
    return dict(task_id=route['task_id'], role=route['role'], case_ids=route['case_ids'], constraints=constraints)


def diagnostic_summary(failures):
    rows = []
    for failure in failures:
        locations = [{k: item[k] for k in ('file', 'line', 'column') if k in item
                      and (k == 'file' or type(item[k]) is int)}
                     for item in failure.get('locations', [])]
        rows.append(dict(error_type=failure['error_type'], relative_path=failure.get('relative_path', '.'),
                         locations=locations))
    return rows


def quality_summary(report):
    """Keep the fields consumed by the Dashboard, never stderr, logs, prompts or model output."""
    states = {'pending', 'passed', 'failed', 'blocked', 'unsupported', 'unverified', 'no_tests',
              'verification_incomplete', 'environment_unavailable', 'build_failed', 'test_failed'}

    def pick(row, keys):
        result = {}
        for key in keys:
            value = row.get(key)
            if key == 'status' and isinstance(value, str) and value in states:
                result[key] = value
            elif key == 'language' and isinstance(value, str) and value in BUILD_REGISTRY:
                result[key] = value
            elif key not in ('status', 'language') and type(value) in (int, float, bool):
                result[key] = value
        return result

    summary = pick(report, ('status', 'success', 'duration'))
    for key in ('build', 'tests'):
        stage = report.get(key)
        if isinstance(stage, dict):
            section = pick(stage, ('status', 'success', 'duration', 'passed', 'failed', 'total'))
            section['modules'] = [pick(row, ('language', 'status', 'duration', 'test_count', 'success'))
                                  for row in stage.get('modules', []) if isinstance(row, dict)]
            summary[key] = section
    if policy := report.get('test_policy'):
        summary['test_policy'] = pick(policy, ('version', 'min_tests', 'forbid_skips', 'passed_tests',
                                               'skipped_tests', 'status'))
        for key in ('min_tests', 'passed_tests', 'skipped_tests'):
            summary['test_policy'].setdefault(key, None)
        summary['test_policy']['reasons'] = [reason for reason in policy.get('reasons', [])
            if reason in ('below_minimum', 'skips_forbidden', 'ambiguous_requirement', 'evidence_missing')]
    if details := report.get('assurance'):
        flags = {'invalid_mapping', 'invalid_evidence', 'source_changed', 'unmapped_requirements',
                 'journey_specification', 'journey_execution', 'target_evidence', 'business_evidence',
                 'independent_review', 'review_findings', 'missing_approval', 'missing_signature'}
        summary['assurance'] = dict(status=pick(details, ('status',)).get('status', 'blocked'),
            blockers=[flag for flag in details.get('blockers', []) if flag in flags],
            trace={'unmapped': [v for v in (details.get('trace') or {}).get('unmapped', [])
                                if isinstance(v, str) and IDENT.fullmatch(v)]})
    return summary
