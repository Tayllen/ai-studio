"""Extended acceptance for a signed-off case matrix, journey specification or physical targets."""
import json
import re
from pathlib import Path

from agents.reviewer.independent import review, signed_review
from core.v4 import receipts, target_matrix, traceability
from core.v4.project_detector import capability_gaps
from core.v4.workspace_manager import WorkspaceManager
from core.v4.requirement_gate import approved_text
from core.v4.acceptance_planning import validate_review

PLAN = 'docs/project_v3.json'
MAX_PLAN = 2 * 1024**2
POLICY = 'v44e'


def structured(plan):
    ac = plan.get('acceptance_plan')
    return ('acceptance_policy' in plan or 'verification_suite' in plan or isinstance(ac,dict) and ('cases' in ac or 'case_count' in ac))


def read_plan(root, hashes):
    if PLAN not in hashes:
        return {}
    path = root / PLAN
    if path.resolve() != path or path.stat().st_nlink != 1 or path.stat().st_size > MAX_PLAN:
        raise ValueError('规划文件无效')
    data = path.read_bytes()
    if receipts.sha(data) != hashes[PLAN]:
        raise ValueError('验收期间规划已变化')
    plan = json.loads(data)
    if not isinstance(plan, dict):
        raise ValueError('规划格式无效')
    return plan


def _planned_targets(plan):
    return target_matrix.targets(path for task in plan.get('tasks', []) for path in task.get('deliverables', []))


def planned(plan):
    return structured(plan) or bool(_planned_targets(plan))


def enabled(plan, hashes):
    return planned(plan) or bool(target_matrix.targets(hashes))


def policy(root, hashes):
    # A missing case list cannot cause reuse of a weaker legacy release.
    return (enabled(read_plan(root, hashes), hashes)
            or bool(traceability.numbered(approved_text(root, hashes))[1]))


def _suite(root, plan, hashes):
    if 'verification_suite' in plan:
        spec = plan['verification_suite']
    elif 'acceptance_policy' in plan:
        return None  # New plans are self-contained; no late substitution via supplements.
    elif PLAN in hashes and receipts.IDENT.fullmatch(root.name):
        # Historical approvals stay immutable; a trusted, plan-scoped supplement can add scenarios.
        path = receipts.STORE / 'suites' / root.name / (hashes[PLAN] + '.json')
        if path.exists() or path.is_symlink():
            spec = json.loads(receipts.read(path, 256*1024))
        else:
            return None
    else:
        return None
    if not isinstance(spec,dict) or not spec or set(spec)-{'service','browsers'}:
        raise ValueError('联调配置无效')
    if ('acceptance_policy' not in plan and isinstance(spec.get('service'), dict)
            and 'storage' in spec['service']):
        raise ValueError('历史配置不能取消数据库验收')
    return spec


def requirements(plan, hashes):
    # Rich plans must not get a green result for HTML contracts instead of real interactions.
    cases = bool((plan.get('acceptance_plan') or {}).get('cases')) if isinstance(plan.get('acceptance_plan'),dict) else False
    service = cases and (plan.get('backend','') == 'FastAPI' or 'backend/scripts/bootstrap.py' in hashes)
    browser = cases and (any(Path(name).name.startswith('playwright.config.') for name in hashes)
                         or any('browser' in name for name in hashes if name.startswith('tests/frontend/')))
    return service, browser


def start(root, hashes, paths):
    plan = read_plan(root, hashes)
    text = approved_text(root, hashes)
    validate_review(plan, text)
    trace = traceability.matrix(plan, text)
    if not enabled(plan, hashes):
        return None, {}
    source = WorkspaceManager.fingerprint(hashes)
    gaps = capability_gaps(paths)
    stations = target_matrix.preflight_targets(paths, gaps)
    results = target_matrix.collect(root.name, source, stations)
    plan_targets = set(_planned_targets(plan))
    if plan_targets - set(target_matrix.targets(paths)):
        gaps['missing_targets'] = '原规划中的终端工程缺少源码'
    return {'source_sha256':source, 'status':'pending', 'targets':results,
            'trace':trace}, gaps


def finish(root, hashes, assurance, report, evidence):
    plan = read_plan(root, hashes)
    from core.v4.run_control import boundary
    identifier = assurance['source_sha256']
    boundary('testing','assurance:code-review')
    audit = review(root, hashes)
    code = receipts.receipt(root.name, identifier, 'review','source')
    business = receipts.receipt(root.name, identifier, 'business','cases') if assurance['trace']['cases'] else None
    audit['independent'] = signed_review(code, business)
    assurance['review'] = audit
    boundary('testing','assurance:business')
    trace = traceability.evaluate(plan, hashes, report['tests'], business)
    assurance['trace'] = trace
    missing = []
    if audit['findings']:
        missing.append('review_findings')
    if not audit['independent']:
        missing.append('independent_review')
    if trace['unmapped']:
        missing.append('unmapped_requirements')
    if any(row['status'] != 'passed' for row in trace['cases']):
        missing.append('business_evidence')
    service, browser = requirements(plan, hashes)
    suite = _suite(root, plan, hashes)
    if (service and not (suite or {}).get('service')) or (browser and not (suite or {}).get('browsers')):
        missing.append('journey_specification')
    if suite:
        from core.v4.journey import verify_journey
        boundary('testing','assurance:journey')
        assurance['journey'] = verify_journey(root, suite, report['build'], evidence)
        if assurance['journey']['status'] != 'passed':
            missing.append('journey_execution')
    if any(row['status'] != 'passed' for row in assurance['targets']):
        missing.append('target_evidence')
    if WorkspaceManager().hashes(root) != hashes:
        missing.append('source_changed')
    assurance.update(status='blocked' if missing else 'passed', blockers=missing)
    if missing:
        return None
    return dict(version=1, source_sha256=identifier, review=code['proof'],
                business=business['proof'] if business else None,
                case_count=len(trace['cases']), requirement_count=len(trace['requirements']),
                trace=receipts.sha(receipts.canonical(trace)),
                target_count=len(assurance['targets']), targets=receipts.sha(receipts.canonical(assurance['targets'])),
                suite=receipts.sha(receipts.canonical(suite)) if suite else None,
                journey=receipts.sha(receipts.canonical(assurance['journey'])) if suite else None)


def stamp(report, filename):
    # The archive, not caller-provided evidence or a project-supplied path, is authoritative.
    proof = report['assurance_proof']
    proof['archive'] = filename
    proof['execution'] = _execution_digest(report)


def _execution_digest(report):
    return receipts.sha(receipts.canonical({k:v for k,v in report.items() if k != 'assurance_proof'}))


def valid_summary(proof, plan, hashes, requirement=None):
    try:
        if not isinstance(proof,dict) or set(proof) != {'version','source_sha256','review','business','case_count',
                'requirement_count','trace','target_count','targets','suite','journey','archive','execution'}:
            return False
        if not re.fullmatch(r'quality-[a-f0-9]{12}\.json', proof['archive']):
            return False
        if not set(_planned_targets(plan)) <= set(target_matrix.targets(hashes)):
            return False
        validate_review(plan, requirement)
        matrix = traceability.matrix(plan, requirement)
        cases = len(matrix['cases'])
        targets = len(target_matrix.targets(hashes))
        required = 'verification_suite' in plan or any(requirements(plan, hashes))
        if not (enabled(plan, hashes) and proof['source_sha256'] == WorkspaceManager.fingerprint(hashes)
                and all(type(proof[k]) is int and proof[k]==n for k,n in (
                    ('version',1),('case_count',cases),('target_count',targets),('requirement_count',len(matrix['requirements']))))):
            return False
        if 'verification_suite' in plan and proof['suite'] != receipts.sha(receipts.canonical(plan['verification_suite'])):
            return False
        for k in ('review','business','trace','targets','suite','journey','execution'):
            if k == 'business' and not cases:
                if proof[k] is not None:
                    return False
            elif k in ('suite','journey') and not required and proof['suite'] is None:
                if proof[k] is not None:
                    return False
            elif not receipts.HEX.fullmatch(proof[k]):
                return False
        return True
    except (AttributeError, ValueError, TypeError, KeyError, RecursionError):
        return False


def _read_archive(path, limit):
    if (path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1
            or not 0 < path.stat().st_size <= limit):
        raise ValueError('验收归档损坏或超限')
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('验收归档超限')
    return data


def _archive(root, proof, quality):
    from core.v4.quality_gate import ARCHIVE_LOG_DIR
    directory = ARCHIVE_LOG_DIR / 'quality'
    path = directory / proof['archive']
    report = json.loads(_read_archive(path, 64 * 1024**2))
    if (report['report_path'] != str(path) or report['project'] != str(root)
            or report['success'] is not True or report['status'] != 'passed'
            or report['assurance_proof'] != proof or _execution_digest(report) != proof['execution']
            or (quality is not None and _execution_digest(quality) != proof['execution'])
            or not all(report[k]['success'] is True and report[k]['passed'] > 0 for k in ('build','tests'))):
        raise ValueError('验收记录与交付不符')
    details = report['assurance']
    if (details['status'] != 'passed' or details['blockers'] or details['source_sha256'] != proof['source_sha256']
            or not match_details(proof, details)):
        raise ValueError('缺少归档验收证据')
    for case in details.get('journey', {}).get('browser', []):
        name = case['screenshot']
        if not re.fullmatch(r'[0-9a-f]{32}\.png', name):
            raise ValueError('截图路径无效')
        png = _read_archive(directory / 'screens' / proof['source_sha256'] / name, 2 * 1024**2)
        if receipts.sha(png) != case['sha256']:
            raise ValueError('验收截图不匹配')
    return report


def check_current(root, hashes, proof, quality=None):
    try:
        plan = read_plan(root, hashes)
        if not valid_summary(proof, plan, hashes, approved_text(root, hashes)):
            return False
        spec = _suite(root, plan, hashes)
        if proof['suite'] != (receipts.sha(receipts.canonical(spec)) if spec else None):
            return False
        source = proof['source_sha256']
        code = receipts.receipt(root.name, source, 'review', 'source')
        business = receipts.receipt(root.name, source, 'business', 'cases') if proof['case_count'] else None
        if not signed_review(code, business) or code['proof'] != proof['review']:
            return False
        if proof['case_count'] and (not business or business['proof'] != proof['business']):
            return False
        report = _archive(root, proof, quality)
        expected = traceability.evaluate(plan, hashes, report['tests'], business)
        if expected != report['assurance']['trace']:
            return False
        rows = target_matrix.collect(root.name, source, [{'role':k, 'target':v, 'ready':True}
                                                       for k,v in target_matrix.targets(hashes)])
        return all(row['status'] == 'passed' for row in rows) and rows == report['assurance']['targets']
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return False


def match_details(proof, details):
    for key in ('trace','targets','journey'):
        value = details.get(key)
        if (receipts.sha(receipts.canonical(value)) if value is not None else None) != proof[key]:
            return False
    trace = details['trace']
    return (not trace['unmapped'] and len(trace['cases'])==proof['case_count']
            and all(row['status']=='passed' for row in trace['cases'])
            and all(row['status']=='passed' for row in details['targets'])
            and (not proof['journey'] or details['journey']['status']=='passed')
            and details['review']['status'] == 'passed' and details['review']['independent'] is True
            and not details['review']['findings'])
