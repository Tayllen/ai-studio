"""Read-only projection of an existing Dashboard plan, independent of workspace state."""
import json
import re
import sqlite3
from contextlib import closing
from graphlib import TopologicalSorter
from pathlib import PurePosixPath

from dashboard.backend.services import designs


_MAX_PLAN = 1024 * 1024
_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')
_SHA = re.compile(r'[0-9a-f]{64}')
# Mirror the planner's output scopes without importing task executors or model clients.
_SCOPES = {
    'designer': 'design/', 'backend': 'backend/', 'tester': 'tests/',
    **{'frontend_' + name: 'frontend/' + name + '/' for name in ('web', 'admin', 'app', 'h5')},
}
_DESIGN = {'design_queued', 'designing', 'awaiting_design'}
_DEVELOPMENT = {'awaiting_start', 'approved', 'developing', 'building', 'testing', 'repairing', 'verifying',
                'delivering', 'paused', 'stage_waiting', 'quota_waiting', 'rate_waiting',
                'pause_requested', 'completed'}
_SHARED = {'failed', 'interrupted', 'cancel_requested', 'cancelled'}


def _require(ok):
    if not ok:
        raise ValueError('任务方案记录不一致')


def _invalid_constant(_):
    raise ValueError('非标准 JSON 数值')


def _unique(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs))
    return obj


def _text(value, maximum):
    _require(isinstance(value, str) and 0 < len(value) <= maximum and value.strip() and value.isprintable())
    return value


def _tasks(plan):
    tasks = plan.get('tasks')
    _require(isinstance(tasks, list) and 1 <= len(tasks) <= 100)
    result, graph, paths = [], {}, set()
    for task in tasks:
        _require(isinstance(task, dict))
        ident = _text(task.get('id'), 128)
        role = _text(task.get('role'), 64)
        title = _text(task.get('title'), 256)
        _require(_ID.fullmatch(ident) and ident not in graph and role in _SCOPES)
        dependencies, files = task.get('dependencies'), task.get('deliverables')
        _require(isinstance(dependencies, list) and len(dependencies) < len(tasks))
        _require(all(_ID.fullmatch(_text(dep, 128)) for dep in dependencies))
        _require(len(set(dependencies)) == len(dependencies))
        _require(isinstance(files, list) and 1 <= len(files) <= 100)
        for name in files:
            path = PurePosixPath(_text(name, 512))
            _require(name.startswith(_SCOPES[role]) and path.as_posix() == name
                     and '..' not in path.parts and '\\' not in name and ':' not in name
                     and len(path.parts) <= 32 and path not in paths)
            paths.add(path)
        graph[ident] = dependencies
        result.append(dict(id=ident, role=role, title=title, dependencies=dependencies, deliverables=files))
    _require(not any(parent in paths for path in paths for parent in path.parents))
    _require(all(dep in graph for deps in graph.values() for dep in deps))
    TopologicalSorter(graph).prepare()  # reject cycles without changing saved order
    return result


def _design_stage(db, job_id, status, plan):
    # Only metadata is needed: never load design documents or reviewer feedback.
    review = db.execute('''SELECT source_sha256, approved_version, approved_sha256, approved_at
                           FROM design_reviews WHERE job_id=?''', (job_id,)).fetchone()
    latest = db.execute('''SELECT version, sha256, previewed_at FROM design_versions
                           WHERE job_id=? ORDER BY version DESC LIMIT 1''', (job_id,)).fetchone()
    if 'design_review' not in plan:
        # Never infer a review from frontend roles on pre-review jobs.
        _require(not review and not latest and status not in _DESIGN)
        return None
    marker = plan['design_review']
    _require(isinstance(marker, dict) and marker.keys() == {'enabled'} and marker['enabled'] is True and review)
    requirement = db.execute('''SELECT requirement FROM jobs WHERE id=?
                                AND length(CAST(requirement AS BLOB)) <= 120000''', (job_id,)).fetchone()
    _require(requirement and isinstance(requirement[0], str) and
             designs.source_digest(job_id, requirement[0], plan) == review['source_sha256'])
    if latest:
        _require(type(latest['version']) is int and latest['version'] > 0 and
                 _SHA.fullmatch(_text(latest['sha256'], 64)))
    if review['approved_version'] is not None:
        _require(status in _DEVELOPMENT | _SHARED and latest and latest['previewed_at']
                 and review['approved_at'] and latest['version'] == review['approved_version']
                 and latest['sha256'] == review['approved_sha256'])
        return 'completed'
    _require(review['approved_at'] is None and review['approved_sha256'] is None)
    if status == 'awaiting_approval':
        _require(not latest)
        return 'pending'
    _require(status in _DESIGN | _SHARED)
    if status == 'awaiting_design':
        _require(latest)
    # Cancelling before plan approval leaves the same row as cancellation
    # before the first design was published. Registration alone proves no run.
    if status == 'cancelled' and not latest:
        return None
    return status


def read_plan_summary(store, job_id):
    if not re.fullmatch(r'job_[0-9a-f]{16}', job_id):
        return None
    uri = store.db_path.absolute().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        row = db.execute('''SELECT status, updated_at, project_id, plan IS NULL AS missing,
                            CASE WHEN typeof(plan)='text' AND length(CAST(plan AS BLOB)) <= ?
                                 THEN plan END AS plan FROM jobs WHERE id=?''', (_MAX_PLAN, job_id)).fetchone()
        if not row or row['missing']:
            return None
        _require(row['project_id'] in (None, job_id) and row['plan'])
        status = row['status']
        _require(status in _DESIGN | _DEVELOPMENT | _SHARED | {'awaiting_approval'})
        plan = json.loads(row['plan'], object_pairs_hook=_unique, parse_constant=_invalid_constant)
        _require(isinstance(plan, dict))
        return dict(id=job_id, status=status, updated_at=_text(row['updated_at'], 64),
                    tasks=_tasks(plan), design_stage=_design_stage(db, job_id, status, plan))
