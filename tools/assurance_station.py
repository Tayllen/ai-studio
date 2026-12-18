"""Offline handoff. Run tools only on an explicitly commissioned disposable station, never the Worker.

The station produces *unsigned* materials. An independent operator signs only after inspection,
on a different machine that has no project code executing. Nothing is uploaded by the Worker.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from itertools import combinations
from pathlib import Path

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.v4 import receipts as r
from core.v4.target_matrix import targets, GROUP, ARTIFACT, verified
from core.v4.workspace_manager import WorkspaceManager


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def separate(*folders):
    for path in folders:
        check(path.is_absolute() and path.resolve() == path, 'use canonical station paths')
    for left, right in combinations(folders, 2):
        check(not left.is_relative_to(right) and not right.is_relative_to(left), 'station paths overlap')


def requests(project, root):
    hashes = WorkspaceManager().hashes(root)
    source = WorkspaceManager.fingerprint(hashes)
    check(hashes, 'empty project')
    jobs = [r.binding(project, source, role, topic) for role, topic in targets(hashes)]
    return jobs + [r.binding(project, source, 'review', 'source'), r.binding(project, source, 'business', 'cases')]


def executable(name):
    path = shutil.which(name)
    check(path and os.path.isabs(path), 'missing station tool: ' + name)
    return path


def invoke(cmd, cwd, log, timeout=1200):
    result = subprocess.run([executable(cmd[0]), *cmd[1:]], cwd=cwd, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    log.write(result.stdout)
    check(result.returncode == 0, 'station tool did not succeed')
    return result.stdout.decode('utf-8', errors='replace')


def device_info(serial, os_name, cwd, log):
    check(serial and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9:_-]{0,127}', serial), 'select one physical device')
    rows = json.loads(invoke(['flutter', 'devices', '--machine'], cwd, log, 60))
    matches = [x for x in rows if x.get('id') == serial and x.get('emulator') is False
               and x.get('targetPlatform', '').split('-')[0] == os_name]
    check(len(matches) == 1, 'device is missing, virtual or on the wrong platform')


def export(src, dst):
    check(src.is_file() and src.resolve() == src and src.stat().st_nlink == 1 and
          0 < src.stat().st_size <= 2 * 1024**3, 'bad output file')
    with src.open('rb') as i, dst.open('xb') as o:
        shutil.copyfileobj(i, o)


def stage_device(work, topic, os_name):
    """Resolve the identical test assignment as the Worker; stage only in that app copy."""
    from core.v4.project_detector import ProjectDetector
    from core.v4.test_scope import resolve_test_modules
    rows = resolve_test_modules(work, ProjectDetector(work).detect())
    owners = [row for row in rows if row['suite'] == 'device' and topic in row['assigned_tests']]
    check(len(owners) == 1, 'device test must have one owner')
    app = owners[0]['relative_path']
    run = work / app
    check((os_name, app) in targets(WorkspaceManager().hashes(work)) and (run/'pubspec.lock').is_file(),
          'native project or app lock is missing')
    case = work / topic
    if case.is_relative_to(run/'integration_test'):
        return run, case
    parts = Path(topic).parts
    check(parts.count('integration_test') == 1, 'ambiguous device path')
    staged = run.joinpath(*parts[parts.index('integration_test'):])
    check(not os.path.lexists(staged), 'refusing to replace an existing app test')
    staged.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    export(case, staged)
    return run, staged


def check_material(file):
    if file.suffix == '.png':
        check(32 < file.stat().st_size <= 32 * 1024**2, 'invalid image size')
        with file.open('rb') as stream:
            header = stream.read(24)
            stream.seek(-8, os.SEEK_END)
            end = stream.read(8)
        check(header[:16] == b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'
              and all(0 < int.from_bytes(header[i:i+4], 'big') <= 16384 for i in (16, 20))
              and end == b'IEND\xaeB`\x82', 'invalid PNG evidence')
    elif file.suffix in ('.apk', '.ipa'):
        with zipfile.ZipFile(file) as archive:
            names = archive.namelist()
            check(0 < len(names) <= 100000 and len(set(names)) == len(names), 'invalid native archive')
            check({'AndroidManifest.xml', 'classes.dex'} <= set(names) if file.suffix == '.apk' else any(
                re.fullmatch(r'Payload/[^/]+\.app/_CodeSignature/CodeResources', name)
                for name in names), 'missing application or code-signature manifest')


def run_job(bind, source, work, out, serial=None, preview=False):
    check(os.getenv('STUDIO_DEDICATED_STATION') == '1', 'dedicated station required')
    check(bind in requests(bind['project'], source), 'wrong source fingerprint or target')
    role = bind['role']
    check(role in ('android','ios','mini_program','device_android','device_ios'), 'manual witness required for this role')
    if role in ('ios','device_ios'):
        check(sys.platform == 'darwin', 'Xcode on a Mac is required')
    separate(source, work, out)
    check(not os.path.lexists(work) and not os.path.lexists(out), 'use fresh separate folders')
    if role == 'mini_program':
        check(preview, 'WeChat preview needs explicit external approval')
    WorkspaceManager().copy_project(source, work)
    check(bind in requests(bind['project'], work), 'staging changed source')
    out.mkdir(mode=0o700)
    (out / 'request.json').write_bytes(r.canonical(bind))
    base = work / bind['topic']
    with (out / 'run.log').open('xb') as log:
        if role == 'mini_program':
            cli = executable('cli')
            invoke([cli, 'preview', '--project', str(base), '--qr-format', 'image',
                    '--qr-output', str(out/'preview.png'), '--info-output', str(out/'preview-info.json')], base, log)
            check((out/'preview.png').read_bytes().startswith(b'\x89PNG\r\n\x1a\n'), 'missing preview QR')
            check(json.loads((out/'preview-info.json').read_text()), 'missing compile information')
            return dict(toolchain='WeChat DevTools preview', compiled=True)
        run = base
        if role.startswith('device_'):
            run, base = stage_device(work, bind['topic'], role.split('_')[1])
        version = json.loads(invoke(['flutter','--version','--machine'], run, log, 90))['frameworkVersion']
        invoke(['flutter','pub','get','--offline','--enforce-lockfile'], run, log)
        facts = {'toolchain':'Flutter ' + version}
        if role.startswith('device_'):
            os_name = role.split('_')[1]
            device_info(serial, os_name, run, log)
            data = invoke(['flutter','test','--no-pub','--reporter','expanded','-d',serial,str(base.relative_to(run))], run, log)
            passes = re.findall(r'\+(\d+): All tests passed!', data)
            check(len(passes)==1 and int(passes[0]) > 0 and not re.search(r'~[1-9]', data), 'no complete device test proof')
            invoke(['flutter','screenshot','-d',serial,'--out',str(out/'screen.png')], run, log, 60)
            check((out/'screen.png').read_bytes().startswith(b'\x89PNG\r\n\x1a\n'), 'device capture missing')
            return dict(facts, physical_device=True, os=os_name, application=run.relative_to(work).as_posix(),
                        passed=int(passes[0]), skipped=0, failed=0)
        if role == 'android':
            invoke(['flutter','build','apk','--debug','--no-pub'], run, log)
            artifact = run / 'build/app/outputs/flutter-apk/app-debug.apk'
            invoke(['apksigner','verify','--verbose',str(artifact)], run, log, 120)
        else:
            invoke(['flutter','build','ipa','--release','--no-pub'], run, log)
            artifacts = list((run/'build/ios/ipa').glob('*.ipa'))
            check(len(artifacts)==1, 'one signed IPA expected')
            artifact = artifacts[0]
            apps = list((run/'build/ios/archive').glob('*.xcarchive/Products/Applications/*.app'))
            check(len(apps)==1, 'one iOS archive expected')
            invoke(['codesign','--verify','--deep','--strict',str(apps[0])], run, log, 120)
        with zipfile.ZipFile(artifact) as archive:
            names = archive.namelist()
            check('AndroidManifest.xml' in names if role == 'android' else any(
                re.fullmatch(r'Payload/[^/]+\.app/_CodeSignature/CodeResources', name) for name in names), 'invalid native archive')
        export(artifact, out/ARTIFACT[role])
        return dict(facts, compiled=True, signature_verified=True)


def seal(bind, facts, materials, key, destination):
    check(r.canonical(bind) == r.canonical(r.binding(bind['project'], bind['source'], bind['role'], bind['topic'])),
          'wrong binding')
    separate(materials, destination, key)
    check(key.is_file() and key.stat().st_nlink == 1 and not key.stat().st_mode & 0o077,
          'keep signing key private and separate')
    folder = destination / r.slot(bind)
    check(isinstance(facts, dict), 'invalid facts')
    files = {}
    role = bind['role']
    if bind['source'] == r.READY:
        check(bind['project'] == 'station' and bind['topic'] == 'readiness' and role in GROUP
              and facts.get('checked') is True and isinstance(facts.get('toolchain'), str)
              and 0 < len(facts['toolchain'].strip()) <= 200, 'invalid readiness check')
        allowed = {'probe.log'}
    elif role in GROUP:
        allowed = {'run.log', ARTIFACT.get(role, 'screen.png')}
        check(verified({'facts':facts, 'files':allowed}, role, bind['topic']), 'incomplete station result')
    elif role == 'review':
        from agents.reviewer.independent import signed_review
        allowed = {'review.md'}
        check(bind['topic'] == 'source' and signed_review({'facts':facts, 'files':allowed}, None), 'incomplete review')
    else:
        allowed = {'business.json'}
        check(bind['topic'] == 'cases' and isinstance(facts.get('cases'), dict) and facts['cases'], 'missing business checks')
    check(all((materials / item).is_file() for item in allowed), 'missing required material')
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    for src in sorted(materials.iterdir()):
        if src.name not in allowed:
            continue
        dst = folder / src.name
        export(src, dst)
        check_material(dst)
        with dst.open('rb') as stream:
            files[dst.name] = hashlib.file_digest(stream, 'sha256').hexdigest()
    check(set(files) == allowed, 'missing material')
    if 'business.json' in files:
        check(files['business.json'] == r.sha(r.canonical(facts)), 'business material differs from facts')
    data = dict(binding=bind, status='passed', issued=int(time.time()), files=files, facts=facts)
    raw = r.canonical(data)
    check(len(raw) <= 256 * 1024, 'receipt too large')
    (folder/'receipt.json').write_bytes(raw)
    subprocess.run(['openssl','pkeyutl','-sign','-rawin','-inkey',str(key),'-in',str(folder/'receipt.json'),
                    '-out',str(folder/'receipt.sig')], stdin=subprocess.DEVNULL, check=True, timeout=10)
    return folder


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest='action', required=True)
    listing = cmd.add_parser('requests');listing.add_argument('project');listing.add_argument('source', type=Path)
    readiness = cmd.add_parser('readiness');readiness.add_argument('role', choices=sorted(GROUP))
    run = cmd.add_parser('run');run.add_argument('request', type=Path);run.add_argument('source', type=Path)
    run.add_argument('work', type=Path);run.add_argument('out', type=Path);run.add_argument('--serial');run.add_argument('--allow-preview',action='store_true')
    attest = cmd.add_parser('seal');attest.add_argument('materials',type=Path);attest.add_argument('key',type=Path)
    attest.add_argument('destination',type=Path);attest.add_argument('--independently-verified', action='store_true',required=True)
    args = parser.parse_args()
    if args.action == 'requests':
        print(json.dumps(requests(args.project, args.source.resolve()), indent=2))
    elif args.action == 'readiness':
        print(json.dumps(r.binding('station', r.READY, args.role, 'readiness')))
    elif args.action == 'run':
        facts = run_job(json.loads(args.request.read_bytes()), args.source.resolve(), args.work.resolve(), args.out.resolve(), args.serial, args.allow_preview)
        (args.out/'facts.json').write_bytes(r.canonical(facts))
    else:
        d = args.materials.resolve()
        print(seal(json.loads((d/'request.json').read_bytes()), json.loads((d/'facts.json').read_bytes()), d,
                   args.key.absolute(), args.destination.resolve()))


if __name__ == '__main__':
    main()
