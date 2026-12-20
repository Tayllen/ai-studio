"""Trusted driver for browser -> offline container -> fresh SQLite, never a host project server."""
import base64
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from core.v4.acceptance import local_image, Unavailable
from core.v4.config import BASE_DIR
from core.v4.file_policy import safe_source_path
from core.v4.image_manager import ImageManager
from core.v4.journey_service import CHANNELS, LIMIT, MODES
from core.v4.offline_env import prepare_command
from core.v4.run_control import boundary
from core.v4.sandbox_executor import SandboxExecutor
from core.v4.workspace_manager import WorkspaceManager

KEY = re.compile(r'(GET|POST) /(?!/)[A-Za-z0-9_/?=&.%-]{0,240}')
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
ASSETS = {'.html', '.css', '.js', '.mjs', '.json', '.png', '.webp', '.jpg', '.jpeg', '.svg',
          '.gif', '.ico', '.woff', '.woff2', '.ttf', '.otf', '.webmanifest'}


def require(value, reason):
    if not value:
        raise ValueError(reason)


def _send(peer, message):
    raw = json.dumps(message, allow_nan=False, separators=(',', ':')).encode() + b'\n'
    require(len(raw) <= LIMIT, '联调请求过大')
    peer.sendall(raw)


def _receive(reader):
    raw = reader.readline(LIMIT + 1)
    require(raw.endswith(b'\n') and len(raw) <= LIMIT, '联调进程无响应或结果超限')
    data = json.loads(raw)
    require(isinstance(data, dict), '联调响应格式错误')
    return data


def _service_spec(spec, root):
    driver = spec.get('driver', 'asgi')
    entry = spec['entry']
    bootstrap = spec.get('bootstrap', [])
    require(driver in ('asgi', 'module') and isinstance(bootstrap, list) and len(bootstrap) <= 3,
            '服务启动模式不支持')
    for name in [entry, *bootstrap]:
        suffix = r':[a-zA-Z_]\w*' if name == entry and driver == 'asgi' else ''
        require(re.fullmatch(r'backend(?:\.[a-zA-Z_]\w*)+' + suffix, name, re.ASCII), '服务入口无效')
        path = root / (name.partition(':')[0].replace('.', '/') + '.py')
        require(path.resolve() == path and path.is_file() and path.stat().st_nlink == 1, '服务入口文件缺失')
    health = spec.get('health', '/health')
    require(KEY.fullmatch('GET ' + health), '健康检查路径无效')
    stateless = spec.get('storage') == 'none'
    require(not stateless or (not bootstrap and 'tables' not in spec), '无状态服务不能指定数据库参数')
    tables, modes = spec.get('tables', {}), spec.get('simulate', {})
    require(stateless or isinstance(tables, dict) and 0 < len(tables) <= 64 and all(
        re.fullmatch(r'[a-zA-Z_]\w{0,63}', k, re.ASCII) and type(v) is int and 0 <= v <= 10000000
        for k, v in tables.items()), '必须指定 SQLite 表及预期行数')
    require(isinstance(modes, dict) and all(k in CHANNELS and v in MODES for k, v in modes.items()), '无效仿真通道')
    return dict(driver=driver, entry=entry, bootstrap=bootstrap, health=health, tables=list(tables), simulate=modes)


@contextmanager
def _service(root, spec, report):
    config = _service_spec(spec, root)
    executor = SandboxExecutor()
    image = local_image(ImageManager(), 'python')
    task = 'journey-' + uuid.uuid4().hex
    work = executor.sandbox.prepare_workspace(task)
    require(not any(work.iterdir()), '工作区非空')
    manifests = {'requirements.txt', 'pyproject.toml', 'tests/requirements.txt', 'tests/pyproject.toml'}
    WorkspaceManager().copy_project(root, work, include=lambda p: p.parts[0] == 'backend' or p.as_posix() in manifests)
    script = Path(__file__).with_name('journey_service.py').read_text(encoding='utf-8')
    command = prepare_command('python', work, image['id'],
                              ['env', 'STUDIO_ISOLATED_JOURNEY=1', 'python', '-I', '-c', script], testing=True)
    report.update(task=task, image_id=image['id'], bootstraps=len(config['bootstrap']))
    # Bind by descriptor: long worktree names would exceed AF_UNIX.sun_path's 108-byte limit.
    with socket.socket(socket.AF_UNIX) as listener, ThreadPoolExecutor(max_workers=1) as pool:
        fd = os.open(work, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            listener.bind(f'/proc/self/fd/{fd}/.studio-journey.sock')
            os.chmod('.studio-journey.sock', 0o600, dir_fd=fd)
        finally:
            os.close(fd)
        listener.listen(1)
        listener.settimeout(.25)
        future = pool.submit(executor.execute, task, image['image'], command, role='tester', timeout=300)
        deadline = time.monotonic() + 100
        while True:
            try:
                peer, _ = listener.accept()
                break
            except TimeoutError:
                if future.done():
                    future.result()
                    raise Unavailable('联调容器未就绪，请核对依赖和沙箱日志')
                if time.monotonic() > deadline:
                    raise Unavailable('联调启动超时')
        listener.close()
        with peer, peer.makefile('rb') as reader:
            peer.settimeout(110)

            def call(message):
                _send(peer, message)
                return _receive(reader)

            require(call(config) == {'ready': True}, '服务未通过健康检查')
            report['healthy'] = True
            peer.settimeout(25)
            yield call
            proof = call({'finish': True})
            require(proof['tables'] == spec.get('tables', {}) and all(type(n) is int for n in proof['tables'].values()), 'SQLite 恢复后行数与预期不符')
            require(set(proof['simulated']) == set(config['simulate']) and all(
                type(v) is int and v > 0 for v in proof['simulated'].values()), '仿真通道未实际使用')
            report.update(tables=proof['tables'], simulated=proof['simulated'])
            if not config['tables']:
                report['storage'] = 'none'
        require(future.result().success, '联调容器未正常退出')


def _check_api(call, checks, report, phase='before_restart'):
    require(isinstance(checks, list) and 0 < len(checks) <= 40, '需要独立 API 断言')
    for check in checks:
        case = check.get('case_id')
        if case is not None:
            require(isinstance(case, str) and ID.fullmatch(case), '接口场景编号非法')
            report['failed_case_ids'] = [case]
        key = check['key']
        require(KEY.fullmatch(key) and isinstance(check.get('expected'), dict) and check['expected'], '接口缺少预期结果')
        answer = call({'key': key, 'body': check.get('body')})
        equal = lambda a, b: json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False)
        require(answer['status'] == check.get('status', 200) and isinstance(answer['body'], dict) and all(
            k in answer['body'] and equal(answer['body'][k], v) for k, v in check['expected'].items()), 'API 断言失败')
        report['api_checks'] += 1
        if case is not None:
            report.setdefault('api_evidence', []).append(dict(id=case, phase=phase, status=answer['status']))
            report.pop('failed_case_ids', None)


def _assets(root, build, module):
    require(module == '.' or safe_source_path(module + '/file'), '站点模块无效')
    rows = [m for m in build['modules'] if m['relative_path'] == module and m.get('success')
            and m['language'] in ('static_web', 'nodejs', 'flutter')]
    require(len(rows) == 1, '没有唯一的已构建站点')
    row = rows[0]
    base = Path(row['workspace'])
    # For a static site use only its staged files, not the entire source tree.
    folder = base / row.get('work_subdir', '.') / {'nodejs': 'dist', 'flutter': 'build/web', 'static_web': '.'}[row['language']]
    require(folder.is_relative_to(base) and folder.resolve() == folder and folder.is_dir(), '站点构建目录缺失或为链接')
    data, total = {}, 0
    for file, relative, size in WorkspaceManager().files(folder):
        if file.suffix.lower() not in ASSETS or any(p.startswith('.') for p in relative.parts):
            continue
        total += size
        require(len(data) < 256 and size <= 4 * 1024**2 and total <= 16 * 1024**2 and file.stat().st_nlink == 1
                and file.resolve() == file, '浏览器资源过大或含链接')
        data[relative.as_posix()] = base64.b64encode(file.read_bytes()).decode('ascii')
    require(data, '站点没有可访问的静态资源')
    return data


def _live_routes(group):
    routes, bodies = group.get('live', []), group.get('bodies', {})
    require(isinstance(routes, list) and len(routes) <= 32 and len(set(routes)) == len(routes)
            and all(KEY.fullmatch(k) and k.split(' ', 1)[1].startswith('/api/') for k in routes)
            and isinstance(bodies, dict) and set(bodies) <= {k for k in routes if k.startswith('POST ')},
            '实时接口范围无效')
    counts = group.get('counts')
    if counts is not None:
        require(isinstance(counts, dict) and set(counts) == set(routes)
                and all(type(v) is int and 1 <= v <= 32 for v in counts.values())
                and sum(counts.values()) <= 32, '实时请求次数无效')
    allow = {}
    for key in routes:
        options = bodies.get(key, [{}]) if key.startswith('POST ') else [None]
        require(isinstance(options, list) and 0 < len(options) <= 32, '缺少测试请求体')
        if key.startswith('POST '):
            require(all(isinstance(o, dict) for o in options), '仅允许合成对象')
        encoded = [json.dumps(o, sort_keys=True, allow_nan=False) for o in options]
        if counts is None:
            allow[key] = set(encoded)  # Retain legacy approved allowlist semantics.
        else:
            if key.startswith('GET '):
                encoded *= counts[key]
            require(len(encoded) == counts[key], '请求体与执行次数不一致')
            allow[key] = Counter(encoded)
    return allow


def _forward(sock, allowed, call, hits):
    with sock.makefile('rb') as stream:
        for _ in range(100):
            try:
                msg = _receive(stream)
            except ValueError:
                return
            key = msg.get('key')
            encoded = json.dumps(msg.get('body'), sort_keys=True, allow_nan=False)
            require(key in allowed and encoded in allowed[key], '未经批准的接口请求')
            if isinstance(allowed[key], Counter):
                require(allowed[key][encoded] > 0, '请求超过已规划次数')
                allowed[key][encoded] -= 1
            result = call({'key': key, 'body': msg.get('body')})
            hits.append(key)
            _send(sock, result)
        raise ValueError('浏览器实时请求过多')


def _play(payload, call, hits, allowed):
    node = os.environ.get('AI_STUDIO_NODE') or shutil.which('node')
    if not node or not Path('/usr/bin/unshare').is_file():
        raise Unavailable('缺少 Node 或 Linux 浏览器网络隔离工具')
    frontend = BASE_DIR / 'dashboard/frontend'
    args = ['/usr/bin/unshare', '--user', '--map-current-user', '--net', '--',
            '/usr/bin/prlimit','--core=0','--cpu=90:100','--fsize=67108864','--nofile=1024','--',
            node, '--max-old-space-size=384', str(frontend / 'scripts/project-probe.cjs')]
    parent, child = socket.socketpair()
    with tempfile.TemporaryDirectory() as home, parent, child, ThreadPoolExecutor(1) as pool:
        env = {k: os.environ[k] for k in ('PLAYWRIGHT_BROWSERS_PATH', 'AI_STUDIO_BROWSER_LIB', 'LANG') if k in os.environ}
        if env.get('AI_STUDIO_BROWSER_LIB'):
            env['LD_LIBRARY_PATH'] = env['AI_STUDIO_BROWSER_LIB']
        env.update(HOME=home, TMPDIR=home, PATH='/usr/bin:/bin')
        live = payload['live']
        if live:
            env.update(STUDIO_LIVE_BRIDGE='1', STUDIO_BRIDGE_FD=str(child.fileno()))
        process = subprocess.Popen(args, env=env, cwd=frontend, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, pass_fds=(child.fileno(),) if live else (), start_new_session=True)
        child.close()
        future = pool.submit(_forward, parent, allowed, call, hits) if live else None
        try:
            out, _ = process.communicate(json.dumps(payload).encode(), timeout=110)
        except BaseException:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            raise
        finally:
            parent.shutdown(socket.SHUT_RDWR)
        if future:
            future.result()
        if not out or len(out) > 24 * 1024**2:
            raise Unavailable('浏览器运行时或网络隔离不可用')
        result = json.loads(out)
        require(process.returncode == 0 and result.get('success') is True, '浏览器点击、断言或运行环境失败')
        return result


def _browsers(root, build, groups, evidence, report, call=None):
    require(isinstance(groups, list) and len(groups) <= 12, '浏览器场景过多')
    seen = set()
    for group in groups:
        boundary('testing', 'journey:browser')
        live, scenarios = group.get('live', []), group['scenarios']
        allowed = _live_routes(group)
        require(not live or call, '浏览器接口不在联调范围')
        ids = [item['id'] for item in scenarios]
        require(ids and all(ID.fullmatch(k) for k in ids) and len(set(ids)) == len(ids) and not seen.intersection(ids), '浏览器场景编号非法或重复')
        seen.update(ids)
        report['failed_case_ids'] = ids
        hits = []
        answer = _play({'files': _assets(root, build, group['module']), 'scenarios': scenarios, 'live': live}, call, hits, allowed)
        require(set(live) == set(hits) and [c['id'] for c in answer['cases']] == ids, '浏览器场景或接口未全部执行')
        require(all(not any(v.values()) for v in allowed.values() if isinstance(v, Counter)),
                '已规划的接口请求未全部执行')
        report['live_requests'] += len(hits)
        require(sum(c.get('live_calls',0) for c in answer['cases']) == len(hits), '实时请求证据不符')
        for row, scenario in zip(answer['cases'], scenarios):
            require(row['status'] == 'passed' and all(type(row[k]) is int and row[k] > 0 for k in ('assertions', 'clicks')), '缺少真实点击或断言')
            raw = base64.b64decode(row['screenshot'], validate=True)
            require(100 < len(raw) <= 4*1024**2 and raw.startswith(b'\x89PNG\r\n\x1a\n'), '缺少截图证据')
            digest = hashlib.sha256(raw).hexdigest()
            size = scenario.get('viewport', {'width':1280, 'height':800})
            require(digest == row.get('sha256') and row.get('viewport') == size
                    and int.from_bytes(raw[16:20], 'big') == size['width']
                    and int.from_bytes(raw[20:24], 'big') == size['height']
                    and raw.endswith(b'IEND\xaeB`\x82'), '截图摘要或尺寸无效')
            evidence.mkdir(mode=0o700, parents=True, exist_ok=True)
            target = evidence / (uuid.uuid4().hex + '.png')
            with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as stream:
                stream.write(raw)
            report['browser'].append(dict(id=row['id'], module=group['module'], assertions=row['assertions'],
                                          clicks=row['clicks'], screenshot=target.name, sha256=digest))
        report.pop('failed_case_ids', None)


def verify_journey(root, spec, build, evidence):
    report = dict(status='failed', api_checks=0, browser=[], live_requests=0)
    try:
        service, groups = spec.get('service'), spec.get('browsers', [])
        require(service or groups, '未配置联调场景')
        if service:
            with _service(root, service, report) as call:
                _check_api(call, service['checks'], report)
                _browsers(root, build, groups, evidence, report, call)
                if groups:
                    require(report['live_requests'] > 0, '页面与服务未发生实际交互')
                require(call({'restart': True}) == {'ready': True}, '重启后健康检查失败')
                _check_api(call, service['after_restart'], report, 'after_restart')
                report['restarted'] = True
        else:
            _browsers(root, build, groups, evidence, report)
        report['status'] = 'passed'
    except Unavailable as error:
        report.update(status='environment_unavailable', error=str(error)[:180])
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError, TypeError, KeyError, AttributeError) as error:
        # Do not leak responses, request bodies, secrets or stdout from a generated application.
        report['error'] = str(error) if type(error) is ValueError and str(error)[:1] and not str(error).isascii() else '服务、数据或浏览器验收未通过'
    return report
