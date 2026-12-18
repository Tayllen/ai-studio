"""Offline, operator-approved cache publication. No package tools, network, or project code."""
import base64
import ctypes
import errno
import hashlib
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from core.v4 import package_manager
from core.v4.acceptance import Unavailable
from core.v4.config import BASE_DIR, DATA_DIR
from core.v4.workspace_manager import MAX_FILES, MAX_PROJECT_BYTES


SUPPLY_ROOT = BASE_DIR / 'workspace' / 'offline-supply'
SUPPORTED = ('python', 'nodejs', 'flutter', 'java_gradle')
_ALLOWED = {'nodejs': {'_cacache'}, 'java_gradle': {'caches'},
            'flutter': {'hosted', 'hosted-hashes', 'git'}, 'rust': {'registry', 'git'}}
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_MANIFEST = 'manifest.json'
_MAX_MANIFEST = 5 * 1024**2
_DIGEST = re.compile('[0-9a-f]{64}')


def require(value, message):
    if not value:
        raise Unavailable(message)


@contextmanager
def _errors():
    try:
        yield
    except FileNotFoundError:
        raise Unavailable('离线依赖包缺少目录、清单或文件，请核对库存') from None
    except OSError as exc:
        if exc.errno in (errno.ENOSPC, errno.EDQUOT):
            raise Unavailable('离线缓存空间或配额不足') from None
        raise Unavailable('离线依赖读写失败，请检查链接、权限和文件类型') from None
    except Unavailable:
        raise
    except (AttributeError, TypeError, ValueError, OverflowError, RuntimeError):
        raise Unavailable('离线依赖清单格式异常或路径无效') from None


def _separate(a, b):
    require(not a.is_relative_to(b) and not b.is_relative_to(a), '项目、库存与缓存目录不能重叠')


@dataclass(frozen=True)
class Request:
    language: str
    image_id: str
    fingerprint: str
    cache: Path
    project: Path
    packages: tuple = ()

    def __post_init__(self):
        require(self.language in (*SUPPORTED, 'rust', 'java_maven') and _DIGEST.fullmatch(self.fingerprint)
                and isinstance(self.image_id, str) and 0 < len(self.image_id) <= 256
                and self.image_id.isprintable(), '依赖指纹或镜像 ID 无效')
        for path in (self.project, self.cache, SUPPLY_ROOT):
            require(path.is_absolute() and '..' not in path.parts and path.resolve() == path,
                    '项目、库存与缓存路径禁止链接或越界')
        _separate(self.project, SUPPLY_ROOT)
        _separate(self.project, self.cache.parent)
        _separate(SUPPLY_ROOT, self.cache.parent)

    @property
    def supply(self):
        image = hashlib.sha256(self.image_id.encode()).hexdigest()
        return SUPPLY_ROOT / self.language / self.fingerprint / image

    @property
    def wheel(self):
        return self.language == 'python'


@contextmanager
def _directory(path, *, create=False):
    """Pin each ancestor without following symlinks, including during mkdir."""
    require(path.is_absolute() and '..' not in path.parts, '离线目录无效')
    fd = os.open('/', _DIRECTORY)
    try:
        for name in path.parts[1:]:
            if create:
                try:
                    os.mkdir(name, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(name, _DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _file(parent, name, maximum):
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, '离线包不允许链接或特殊文件')
        require(info.st_size <= maximum, '离线包文件或总体积超限')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            yield stream, info.st_size
        after = os.fstat(fd)
        require((info.st_size, info.st_ctime_ns, info.st_mtime_ns) ==
                (after.st_size, after.st_ctime_ns, after.st_mtime_ns), '离线文件读取期间发生变化')
    finally:
        os.close(fd)


def _unique(pairs):
    values = dict(pairs)
    require(len(values) == len(pairs), '离线清单存在重复字段')
    return values


def _manifest(fd, request):
    with _file(fd, _MANIFEST, _MAX_MANIFEST) as (stream, size):
        raw = stream.read(size + 1)
        require(len(raw) == size, '离线清单发生变化')
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    require(isinstance(data, dict) and data.get('image_id') == request.image_id, '离线缓存镜像 ID 不匹配')
    if request.wheel:
        require(data.get('packages') == list(request.packages), 'wheel 清单与固定版本不匹配')
    if not request.wheel or 'fingerprint' in data:
        require(data.get('fingerprint') == request.fingerprint, '离线缓存与项目指纹不匹配')
    files = data.get('wheels' if request.wheel else 'files')
    require(isinstance(files, dict) and 0 < len(files) <= MAX_FILES and
            all(isinstance(d, str) and _DIGEST.fullmatch(d) for d in files.values()),
            '离线缓存文件数量或摘要无效')
    return files, data.get('total_bytes')


def _walk(fd, request, budget, prefix=()):
    with os.scandir(fd) as entries:
        for entry in entries:
            require(next(budget, None) is not None, '离线包目录或文件数量超限')
            name = entry.name
            parts = (*prefix, name)
            rel = '/'.join(parts)
            require(len(parts) <= 64 and len(rel) <= 2048 and name.isprintable()
                    and not any(c in name for c in '\\:') and not name.endswith((' ', '.')),
                    '离线包路径不安全或超限')
            info = entry.stat(follow_symlinks=False)
            if request.wheel:
                require(len(parts) == 1 and stat.S_ISREG(info.st_mode)
                        and (name == _MANIFEST or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.!+-]*\.whl', name)),
                        'wheel 库只能包含普通 .whl 文件')
            elif request.language in _ALLOWED:
                require(parts[0] in _ALLOWED[request.language] and
                        (len(parts) > 1 or stat.S_ISDIR(info.st_mode)),
                        '离线包包含未允许的目录、用户配置或初始化脚本')
            if stat.S_ISDIR(info.st_mode):
                child = os.open(name, _DIRECTORY, dir_fd=fd)
                try:
                    yield from _walk(child, request, budget, parts)
                finally:
                    os.close(child)
            else:
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, '离线包禁止链接或特殊文件')
                yield fd, name, rel


def _pin(name):
    return re.sub('[-_.]+', '-', name).lower()


def _npm_selection(module):
    """A lock selects approved blobs by SRI only; no URL or path comes from the lock."""
    lock = "npm-shrinkwrap.json" if os.path.lexists(module / "npm-shrinkwrap.json") else "package-lock.json"
    with _directory(module) as fd, _file(fd, lock, _MAX_MANIFEST) as (stream, size):
        doc = json.loads(stream.read(size + 1).decode("utf-8"), object_pairs_hook=_unique)
    packages = doc.get("packages")
    require(doc.get("lockfileVersion") in (2, 3) and isinstance(packages, dict)
            and len(packages) <= MAX_FILES + 1, "库存筛选要求 npm v2/v3 锁且条目数量不能超限")
    selected = {}
    for name, record in packages.items():
        if not name or record.get("link") is True:
            continue
        sri = record.get("integrity", "")
        require(isinstance(sri, str) and re.fullmatch(r"sha(256|384|512)-[A-Za-z0-9+/]{40,88}={0,2}", sri),
                "npm 锁缺少单一强 integrity，请使用已审批的完整库存")
        algorithm, value = sri.split("-", 1)
        digest = base64.b64decode(value, validate=True).hex()
        require(len(digest) == hashlib.new(algorithm).digest_size * 2, "npm 锁摘要长度无效")
        path = f"_cacache/content-v2/{algorithm}/{digest[:2]}/{digest[2:4]}/{digest[4:]}"
        selected[path] = (algorithm, digest)
    require(selected, "npm 锁未列出可筛选的离线包")
    return selected


def _transfer(fd, request, target, expected=None, *, pins_only=False, selected=None):
    """Hash the same stream that is copied. Paths come from scandir, never manifest keys."""
    files, total = {}, 0
    pins = {(_pin(name), version.lower()) for name, version in
            (p.split('==', 1) for p in request.packages)}
    found = set()
    for parent, name, rel in _walk(fd, request, iter(range(MAX_FILES * 3 + 1))):
        if request.wheel:
            if name == _MANIFEST and expected is not None:
                continue
            parts = name[:-4].split('-')
            require(len(parts) in (5, 6) and all(parts), 'wheel 文件名无效')
            key = (_pin(parts[0]), parts[1].lower())
            if pins_only and key not in pins:
                continue
            found.add(key)
        integrity = None
        if selected is not None:
            if rel not in selected:
                continue
            integrity = hashlib.new(selected[rel][0])
        if expected is not None:
            require(rel in expected, '离线缓存受污染：存在清单外文件')
        require(len(files) < MAX_FILES, '离线包文件数量超限')
        digest = hashlib.sha256()
        with _file(parent, name, MAX_PROJECT_BYTES - total) as (stream, size):
            if target is not None:
                out = target / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                sink = out.open('xb')
            else:
                sink = None
            try:
                remaining = size
                while remaining:
                    block = stream.read(min(remaining, 1024**2))
                    require(block, '离线文件被截断')
                    digest.update(block)
                    if integrity is not None:
                        integrity.update(block)
                    if sink is not None:
                        sink.write(block)
                    remaining -= len(block)
            finally:
                if sink is not None:
                    sink.close()
        if integrity is not None:
            require(integrity.hexdigest() == selected[rel][1], 'npm 库存内容与锁文件 integrity 不符')
        total += size
        files[rel] = digest.hexdigest()
        if expected is not None:
            require(files[rel] == expected[rel], '离线缓存受污染：文件 SHA256 不匹配')
    if selected is not None:
        require(files.keys() == selected.keys(), f'npm 库存缺少锁文件列出的 {len(selected) - len(files)} 个包')
    require(not pins - found, f'wheel 库缺少 {len(pins - found)} 项固定版本依赖，请核对包名和版本')
    require(files and (expected is None or files.keys() == expected.keys()), '离线包为空或缺少清单文件')
    return files, total


def _consume(source, request, target=None):
    with _directory(source) as fd:
        expected, declared = _manifest(fd, request)
        if request.wheel:
            actual = _transfer(fd, request, target, expected)
        else:
            with os.scandir(fd) as entries:
                require(all(e.name in (_MANIFEST, 'bundle') for e in entries), '离线包包含额外文件')
            bundle = os.open('bundle', _DIRECTORY, dir_fd=fd)
            try:
                actual = _transfer(bundle, request, target, expected)
            finally:
                os.close(bundle)
        require(declared is None or (type(declared) is int and declared == actual[1]), '离线包总大小不符')
        return actual


def _publish(stage, name, parent):
    # rename(2) alone could silently replace an empty directory. Linux only,
    # fail closed on filesystems with no RENAME_NOREPLACE support.
    rename = getattr(ctypes.CDLL(None, use_errno=True), 'renameat2', None)
    require(rename is not None, '系统不支持安全的原子导入')
    if rename(parent, os.fsencode(stage), parent, os.fsencode(name), 1) != 0:
        code = ctypes.get_errno()
        if code == errno.EEXIST:
            return False
        raise OSError(code, 'atomic publish')
    return True


def _install(request, destination, raw=None, *, pins_only=False, selected=None):
    """Stage next to the destination; concurrent identical publishers may share a hit."""
    budget = None
    if raw is None and destination.is_relative_to(DATA_DIR):
        from core.v4.storage_manager import StorageManager
        try:
            StorageManager().check_ready()
            if package_manager.CACHE_DIR.exists():
                status = package_manager.DependencyManager().cache_status()
                budget = (status['budget_gb'] - status['total_gb']) * 1024**3
        except RuntimeError:
            raise Unavailable('缓存磁盘未挂载或余量不足') from None
        require(budget is None or budget > 0, '离线依赖缓存超过容量预算')
    with _directory(destination.parent, create=True) as parent:
        # Pin the temporary path to this directory even if an ancestor is replaced.
        directory = Path('/proc/self/fd') / str(parent)
        with tempfile.TemporaryDirectory(prefix='.supply-', dir=directory) as temporary:
            stage = Path(temporary)
            payload = stage if request.wheel else stage / 'bundle'
            if raw is None:
                files, size = _consume(request.supply, request, payload)
            else:
                with _directory(raw) as fd:
                    files, size = _transfer(fd, request, payload, pins_only=pins_only, selected=selected)
            data = dict(image_id=request.image_id, fingerprint=request.fingerprint, total_bytes=size)
            if request.wheel:
                data.update(wheels=files, packages=list(request.packages))
            else:
                data['files'] = files
            contents = json.dumps(data, sort_keys=True, separators=(',', ':')).encode()
            require(len(contents) <= _MAX_MANIFEST, '离线缓存清单体积超限')
            require(budget is None or size + len(contents) <= budget, '离线依赖缓存超过容量预算')
            (stage / _MANIFEST).write_bytes(contents)
            if not _publish(stage.name, destination.name, parent):
                require(_consume(destination, request) == (files, size), '已有缓存与库存冲突，禁止覆盖')
                return 'existing'
    return 'packed' if raw is not None else 'imported'


def pack(request, source, *, pins_only=False, npm_module=None):
    """Operator-only import boundary: source must already be trusted, and outside the project."""
    with _errors():
        require(request.language in SUPPORTED and (not pins_only or request.wheel), '不支持该离线包装模式')
        source = Path(source).absolute()
        for path in (request.project, SUPPLY_ROOT, request.cache.parent):
            _separate(source, path)
        selected = None
        if npm_module is not None:
            module = Path(npm_module).absolute()
            require(request.language == 'nodejs' and module.is_relative_to(request.project),
                    'npm 锁文件只能来自所选项目')
            selected = _npm_selection(module)
        return _install(request, request.supply, source, pins_only=pins_only, selected=selected)


def prepare(request, target=None, *, required=True):
    """On a cache miss only, import the fixed supply matching this request."""
    with _errors():
        result = 'existing'
        if not os.path.lexists(request.cache):
            if request.language not in SUPPORTED or not os.path.lexists(request.supply):
                require(not required, f'{request.language} 缺少匹配的离线包，请用 offline_supply pack 预置')
                return None
            result = _install(request, request.cache)
        _consume(request.cache, request, target)
        return result


@contextmanager
def sandbox_target(workspace):
    """Never expose a partial or unverified tree to a later step."""
    with _directory(workspace) as parent:
        directory = Path('/proc/self/fd') / str(parent)
        name = '.studio-deps'
        require(not os.path.lexists(directory / name), '项目占用离线缓存保留目录')
        with tempfile.TemporaryDirectory(prefix='.deps-', dir=directory) as temporary:
            stage = Path(temporary)
            yield stage
            require(_publish(stage.name, name, parent), '项目占用离线缓存保留目录')


def import_cache(request):
    """Explicit operator import also checks the supply when a cache already exists."""
    with _errors():
        require(request.language in SUPPORTED, '不支持该离线依赖类型')
        if os.path.lexists(request.cache):
            require(_consume(request.supply, request) == _consume(request.cache, request),
                    '已有缓存与库存冲突，禁止覆盖')
            return 'existing'
        return prepare(request)
