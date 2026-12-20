"""Early feedback on a closed base slice. Never a release or an assurance receipt."""
from pathlib import Path
from tempfile import TemporaryDirectory

from core.v4 import assurance, receipts
from core.v4.build_engine import BuildEngine
from core.v4.design_review import APPROVED_FILE, load_approved
from core.v4.project_detector import ProjectDetector, capability_gaps
from core.v4.quality_gate import missing_environment
from core.v4.requirement_gate import approved_text
from core.v4.run_control import boundary
from core.v4.test_engine import TestEngine
from core.v4.workspace_manager import WorkspaceManager


def _verify(root, plan, requirement, expected):
    current = WorkspaceManager().hashes(root)
    if assurance.read_plan(root, current) != plan:
        raise ValueError('阶段规划与已审批方案不一致')
    approved_text(root, current, expected=requirement)
    if plan.get('design_review'):
        load_approved(root, plan)
    if any(current.get(k) != v for k, v in expected.items()):
        raise ValueError('阶段文件已变更')


def _verified_tests(module):
    count = module.get('test_count')
    if (module.get('status') != 'passed' or module.get('success') is not True or
            type(count) is not int or not 0 < count <= 1_000_000):
        return False
    # The unittest runner can exit successfully without verifiable case output.
    if module.get('language') in ('python', 'static_web'):
        proof = module.get('case_evidence')
        return (isinstance(proof, dict) and type(proof.get('passed_tests')) is int
                and proof['passed_tests'] == count and type(proof.get('skipped_tests')) is int
                and proof['skipped_tests'] == 0)
    return bool(module.get('language'))


def _local(snapshot):
    result = dict(status='verification_incomplete', builds=0, tests=0)
    detector = ProjectDetector(snapshot)
    if capability_gaps(detector.paths()) or not detector.detect():
        return result
    boundary('building', 'stage:base:build')
    build = BuildEngine().build_project(snapshot)
    result['builds'] = build['passed']
    if not build['success']:
        if missing_environment(build):
            result['status'] = 'environment_unavailable'
        elif build['failed']:
            result['status'] = 'failed'
        return result
    if type(result['builds']) is not int or not 0 < result['builds'] == build['total']:
        return result
    boundary('testing', 'stage:base:test')
    tests = TestEngine().test_project(snapshot)
    verified = [m['test_count'] for m in tests['modules'] if _verified_tests(m)]
    result['tests'] = sum(verified)
    if missing_environment(tests):
        result['status'] = 'environment_unavailable'
    elif tests['failed']:
        result['status'] = 'failed'
    elif tests['success'] and 0 < len(verified) == len(tests['modules']) == tests['total']:
        result['status'] = 'passed'
    return result


def check_base(store, journal, stages, plan, requirement, verified):
    root = Path(store.root).resolve()
    ids = {k for g in stages['groups'] if g['id'] == 'base' for k in g['tasks']}
    paths = {f for t in plan['tasks'] if t['id'] in ids for f in t['deliverables']}
    if not paths:
        return dict(status='not_run', builds=0, tests=0)
    expected = {k: verified[k] for k in paths}
    if plan.get('design_review'):
        expected[APPROVED_FILE] = plan['design_review']['file_sha256']
    _verify(root, plan, requirement, expected)
    # Only a local progress hint, scoped to the same approved run. Final quality
    # and artifact lookup never read this table, even for an unchanged snapshot.
    signature = receipts.sha(receipts.canonical(expected))
    key = (journal.thread, signature)
    with store.session() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS workflow_stage_checks (
            thread TEXT NOT NULL, fingerprint TEXT NOT NULL, builds INTEGER NOT NULL,
            tests INTEGER NOT NULL, PRIMARY KEY(thread, fingerprint))''')
        saved = db.execute('SELECT builds,tests FROM workflow_stage_checks WHERE thread=? AND fingerprint=?', key).fetchone()
    if saved and all(type(n) is int and n > 0 for n in saved):
        journal.event('stage:base:check', 'reused')
        return dict(status='passed', builds=saved[0], tests=saved[1], reused=True)
    workspace = WorkspaceManager()
    with TemporaryDirectory(prefix='studio-stage-') as tmp:
        snapshot = Path(tmp).resolve()
        workspace.copy_project(root, snapshot, include=lambda p: p.as_posix() in expected)
        if workspace.hashes(snapshot) != expected:
            raise ValueError('阶段快照与任务产物不一致')
        check = _local(snapshot)
        if workspace.hashes(snapshot) != expected:
            raise ValueError('阶段检查期间快照已变更')
    boundary()
    _verify(root, plan, requirement, expected)
    if check['status'] == 'passed':
        with store.session() as db:
            db.execute('INSERT OR REPLACE INTO workflow_stage_checks VALUES (?,?,?,?)',
                       (*key, check['builds'], check['tests']))
    journal.event('stage:base:check', check['status'])
    return check
