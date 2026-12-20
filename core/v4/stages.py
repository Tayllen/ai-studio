"""Derive scheduling boundaries from approved files, never model-provided readiness."""
from graphlib import TopologicalSorter
from pathlib import PurePosixPath as Path

from core.v4 import target_matrix
from core.v4.dependency_manager import validate_tasks
from core.v4.receipts import IDENT

ORDER = ('base', 'mini_program', 'app', 'integration')
TERMINAL = frozenset(target_matrix.GROUP.values())


def _family(group):
    return 'mini_program' if group == 'mini_program' else 'app'


def _partition(tasks, matrix, missing):
    # An atomic task spanning two products waits for both. Test paths can mirror
    # a source root without depending directly on its manifest-producing task.
    roots = {}
    for role, target in matrix:
        roots.setdefault(Path(target), set()).add(_family(target_matrix.GROUP[role]))
    families = set().union(*roots.values())
    owners = {t['id']: t for t in tasks}
    blocked = {_family(group) for group in missing}
    deps = {key: task['dependencies'] for key, task in owners.items()}
    stages = {}
    for key in TopologicalSorter(deps).static_order():
        task = owners[key]
        needs = set()
        for name in task['deliverables']:
            path = Path(name)
            rel = Path(*path.parts[1:]) if path.parts[0] == 'tests' else path
            for p in (path, rel):
                for parent in (p, *p.parents):
                    if parent in roots:
                        needs.update(roots[parent])
            if 'mini_program' in families and set(rel.parts) & {'miniprogram', 'mini_program', 'wechat_mini'}:
                needs.add('mini_program')
            if 'app' in families and (task['role'] == 'frontend_app' or rel.is_relative_to('frontend/app')):
                needs.add('app')
            if path.is_relative_to('tests/e2e') or path.is_relative_to('tests/acceptance'):
                needs.add('integration')
        needs.update(stages[d] for d in deps[key])
        needs.discard('base')
        stages[key] = 'integration' if len(needs) > 1 else next(iter(needs), 'base')
    if blocked:
        blocked.add('integration')
    groups = []
    for group in ORDER:
        ids = [key for key in owners if stages[key] == group]
        if ids:
            groups.append(dict(id=group, tasks=ids, done=[], waiting=ids[:] if group in blocked else []))
    return dict(groups=groups, blockers=sorted(missing))


def _paths(plan):
    return {Path(f) for task in plan['tasks'] for f in task['deliverables']}


def preview(plan):
    """Dashboard hint only. Do not import the Docker/model runtime or edit the plan."""
    try:
        tasks = plan['tasks']
        if not isinstance(tasks, list) or not 1 <= len(tasks) <= 100 or any(
                not IDENT.fullmatch(t['id']) or not isinstance(t['dependencies'], list) for t in tasks):
            return None
        validate_tasks(tasks)
        paths = _paths(plan)
        matrix = target_matrix.targets(paths)
        if matrix:
            stations = target_matrix.preflight_targets(paths, {})
            missing = {target_matrix.GROUP[s['role']] for s in stations if not s['ready']}
            return _partition(tasks, matrix, missing)
    except (TypeError, ValueError, KeyError, AttributeError, RecursionError, OSError):
        return None
    return None


def schedule(plan, readiness):
    """Only structurally identified, unavailable physical targets may be deferred."""
    missing = set(readiness['blockers'])
    if not missing <= TERMINAL or not readiness.get('stations'):
        return None
    from core.v4.acceptance import native_plan_gap
    matrix = target_matrix.targets(_paths(plan))
    rows = readiness['stations']
    if not isinstance(rows, list) or any(not isinstance(s, dict) or
            not isinstance(s.get('role'), str) or not isinstance(s.get('target'), str) or
            type(s.get('ready')) is not bool for s in rows):
        return None
    if (not matrix or sorted((s['role'], s['target']) for s in rows) != matrix
            or {target_matrix.GROUP[s['role']] for s in rows if not s['ready']} != missing):
        return None
    if 'native' in missing and native_plan_gap(plan, readiness['stacks'], readiness['modules'], rows):
        return None
    return _partition(plan['tasks'], matrix, missing)


def restrict(plan, split):
    """A long generation can outlive a readiness receipt. Never expand the
    authorized run merely because a new station appeared in the meantime.
    """
    missing = set(split['blockers'])
    for station in target_matrix.preflight_targets(_paths(plan), {}):
        if not station['ready']:
            missing.add(target_matrix.GROUP[station['role']])
    split['blockers'] = sorted(missing)
    held = {_family(k) for k in missing}
    if held:
        held.add('integration')
    for group in split['groups']:
        if group['id'] in held:
            group['waiting'] = group['tasks'][:]
    return {key for group in split['groups'] for key in group['waiting']}


def summary(stages, tasks, check=None):
    done = {t['id'] for t in tasks if t['status'] == 'completed'}
    groups = [{**g, 'done': [k for k in g['tasks'] if k in done],
               'waiting': [k for k in g['waiting'] if k not in done]} for g in stages['groups']]
    result = dict(groups=groups, blockers=stages['blockers'])
    if check is not None:
        result['check'] = check
    return result
