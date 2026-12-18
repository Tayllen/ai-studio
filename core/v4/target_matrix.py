"""One job per application and per terminal. No project-supplied status or host commands."""
from pathlib import PurePosixPath as Path
from core.v4 import receipts
from core.v4.file_policy import safe_source_path
from core.v4.project_detector import test_tree

GROUP = {'android': 'native', 'ios':'native', 'mini_program':'mini_program',
         'wechat_android':'mini_program', 'wechat_ios':'mini_program',
         'device_android':'device', 'device_ios':'device'}
ARTIFACT = {'android':'application.apk', 'ios':'application.ipa', 'mini_program':'preview.png'}


def targets(paths):
    paths = {Path(p) for p in paths}
    packages = {p.parent for p in paths if p.name == 'pubspec.yaml' and not test_tree(p.parent)}
    found = set()
    for p in paths:
        if test_tree(p.parent):
            if 'integration_test' in p.parts and p.name.endswith('_test.dart'):
                found.update((role, p.as_posix()) for role in ('device_android','device_ios'))
            continue
        if p.name == 'project.config.json' and p.with_name('app.json') in paths:
            found.update((role, str(p.parent)) for role in ('mini_program','wechat_android','wechat_ios'))
        if p.name == 'AndroidManifest.xml' or (p.name == 'project.pbxproj' and 'ios' in p.parts):
            role = 'android' if p.name == 'AndroidManifest.xml' else 'ios'
            owner = next((ancestor for ancestor in p.parents if ancestor in packages), p.parent)
            found.add((role, str(owner)))
    return sorted(found)


def preflight_targets(paths, gaps):
    matrix = targets(paths)
    states = {role:receipts.ready(role) for role in sorted({k for k, _ in matrix})}
    for group in list(gaps):
        needed = [ok for role,ok in states.items() if GROUP[role] == group]
        if needed and all(needed):
            gaps.pop(group)
    return [dict(role=k, target=t, ready=states[k]) for k, t in matrix]


def verified(row, role, target):
    if not row or (target != '.' and not safe_source_path(target)):
        return False
    facts, files = row['facts'], row['files']
    if not isinstance(facts.get('toolchain'), str) or not facts['toolchain'].strip() or 'run.log' not in files:
        return False
    if role in ARTIFACT:
        if ARTIFACT[role] not in files or facts.get('compiled') is not True:
            return False
        if role in ('android','ios') and facts.get('signature_verified') is not True:
            return False
        return True
    if role.startswith('device_'):
        app = facts.get('application')
        if not isinstance(app, str) or not (app == '.' or safe_source_path(app)):
            return False
    elif role.startswith('wechat_'):
        if not receipts.HEX.fullmatch(str(facts.get('preview_sha256', ''))):
            return False
    else:
        return False
    return (facts.get('physical_device') is True and facts.get('os') == role.rsplit('_', 1)[1]
            and facts.get('failed') == 0 and type(facts.get('failed')) is int
            and type(facts.get('passed')) is int and 0 < facts['passed'] <= 100000
            and type(facts.get('skipped')) is int and facts.get('skipped') == 0
            and 'screen.png' in files)


def collect(project, source, matrix):
    results, proofs = [], {}
    for item in matrix:
        key = item['role'], item['target']
        proof = receipts.receipt(project, source, *key) if item['ready'] else None
        if verified(proof, *key):
            proofs[key] = proof
    for item in matrix:
        role, target = item['role'], item['target']
        proof = proofs.get((role, target))
        if proof and role.startswith('wechat_'):
            preview = proofs.get(('mini_program', target))
            if not preview or preview['files']['preview.png'] != proof['facts']['preview_sha256']:
                proof = None
        row = {**item, 'status':'passed' if proof else 'unverified', 'sha256':proof['proof'] if proof else None}
        if proof and role.startswith('device_'):
            row['application'] = proof['facts']['application']
        results.append(row)
    return results


def device_result(module, rows):
    files = module['assigned_tests']
    passed = {(r['role'], r['target']) for r in rows if r['status'] == 'passed'
              and r.get('application') == module['relative_path']}
    if files and all((role, name) in passed for name in files for role in ('device_android','device_ios')):
        return dict(status='passed', success=True, suite='device', language='flutter', test_files=files,
                    relative_path=module['relative_path'], verification='independent_devices',
                    device_runs=len(files)*2)
    return None
