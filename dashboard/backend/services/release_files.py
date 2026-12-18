"""Bounded, read-only access to published snapshots. Never package the live workspace."""
import hashlib
import json
import os
import re
import stat
import unicodedata
from contextlib import ExitStack, contextmanager, nullcontext
from datetime import datetime

from core.v4 import assurance
from core.v4.file_policy import MAX_TEMPLATE_BYTES, is_env_template, safe_source_path, valid_env_template
from core.v4.workspace_manager import MAX_FILE_BYTES, MAX_FILES, MAX_PROJECT_BYTES, WorkspaceManager
from core.v4.requirement_gate import MAX_REQUIREMENT_BYTES, REQUIREMENT, rules_for, valid_proof

PROJECT = re.compile(r'[a-zA-Z0-9_-]{1,128}')
RELEASE = re.compile(r'release_(?:[a-f0-9]{12}|(?P<policy>v41|v44|v44e)_(?P<sha>[a-f0-9]{64})(?:_[a-f0-9]{12})?)')
DIGEST = re.compile(r'[a-f0-9]{64}')
EMPTY_SHA = hashlib.sha256(b'').hexdigest()
MANIFEST = 'manifest.json'
REPORT = 'reports/repair_report.json'
MAX_PREVIEW = 256 * 1024
MAX_MANIFEST = 10 * 1024 * 1024
DIRECTORY = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW


class InvalidRelease(ValueError):
    """Only fixed, public messages (or already validated manifest names)."""


class MissingFile(InvalidRelease):
    pass


class UnsupportedPreview(ValueError):
    pass


def _require(valid, message='交付清单格式异常'):
    if not valid:
        raise InvalidRelease(message)


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), '元数据字段重复')
    return result


def _object(raw):
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise InvalidRelease('交付元数据损坏') from None
    _require(isinstance(data, dict))
    return data


def _safe_path(name, *, legacy_empty_lock=False):
    _require(isinstance(name, str) and 0 < len(name) <= 1024 and name.isprintable())
    if legacy_empty_lock and name == 'source/.v3.lock':
        return
    if name in ('DELIVERY.md', REPORT):
        return
    _require(name.startswith('source/') and safe_source_path(name[7:]), '清单包含禁止导出的路径')


@contextmanager
def _directory(parent, name):
    fd = os.open(name, DIRECTORY, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def open_release(root, project_id, release_id):
    _require(PROJECT.fullmatch(project_id) and RELEASE.fullmatch(release_id), '非法交付版本')
    _require(root.is_absolute() and root.resolve() == root, '归档根目录异常')
    with _directory(None, root) as base, _directory(base, project_id) as folder, \
            _directory(folder, release_id) as fd:
        yield fd


@contextmanager
def _file(root, name, maximum):
    # All components are opened relative to pinned descriptors. No stat-then-open
    # path lookup; links, replacement FIFOs and extra hard links are not accepted.
    parts = name.split('/')
    with ExitStack() as stack:
        parent = root
        for part in parts[:-1]:
            parent = stack.enter_context(_directory(parent, part))
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
        try:
            info = os.fstat(fd)
            _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, '存在链接或特殊文件')
            _require(info.st_size <= maximum, '文件超出校验限制')
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                yield stream
            after = os.fstat(fd)
            _require((info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink) ==
                     (after.st_size, after.st_mtime_ns, after.st_ctime_ns, after.st_nlink),
                     '校验期间文件发生变化')
        finally:
            os.close(fd)


def _read(root, name, maximum):
    with _file(root, name, maximum) as src:
        content = src.read(maximum + 1)
        _require(len(content) <= maximum, '文件超出校验限制')
        return content


class _ListingLimit(Exception):
    pass


def _inventory(root, budget=None):
    files, count = {}, 0

    def walk(fd, prefix, depth):
        nonlocal count
        _require(depth < 32, '归档目录过深')
        with os.scandir(fd) as entries:
            for entry in entries:
                if budget is not None and next(budget, None) is None:
                    raise _ListingLimit
                count += 1
                _require(count <= MAX_FILES * 3 + 8, '归档内容超限')
                name = prefix + entry.name
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    # Empty directories have no manifest entry. An allowed template
                    # basename must never act as a directory, even an empty one.
                    if name.startswith('source/'):
                        _require(safe_source_path(name[7:]) and not is_env_template(name[7:]),
                                 '归档包含禁止导出的目录')
                    with _directory(fd, entry.name) as child:
                        walk(child, name + '/', depth + 1)
                else:
                    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, '存在链接或特殊文件')
                    files[name] = info.st_size
    walk(root, '', 0)
    return files


class ReleaseFiles:
    """Lightweight manifest on listing; inspect the full snapshot only on demand."""
    def __init__(self, fd, project_id, release_id):
        self.fd = fd
        self.raw = _read(fd, MANIFEST, MAX_MANIFEST)
        self.digest = hashlib.sha256(self.raw).hexdigest()
        data = _object(self.raw)
        match = RELEASE.fullmatch(release_id)
        _require(match, '非法交付版本')
        policy = match['policy']
        self.legacy = policy is None
        keys = {'created_at', 'total_files', 'total_bytes', 'files'}
        if not self.legacy:
            keys |= {'project_id', 'release_id', 'policy', 'source_sha256'}
        _require(set(data) == keys and isinstance(data['created_at'], str))
        try:
            self.created_at = datetime.strptime(data['created_at'], '%Y-%m-%d %H:%M:%S').strftime('%Y-%m-%d %H:%M:%S')
        except ValueError:
            raise InvalidRelease('交付时间无效') from None
        self.files = data['files']
        _require(isinstance(self.files, list) and 3 <= len(self.files) <= MAX_FILES + 2)
        names, aliases, hashes = set(), set(), {}
        self.total_bytes = 0
        for entry in self.files:
            _require(isinstance(entry, dict) and set(entry) == {'path', 'bytes', 'sha256'})
            name, size, digest = entry['path'], entry['bytes'], entry['sha256']
            # A few pre-v41 snapshots included this exact zero-byte runtime lock.
            # Never accept a nonempty lock, a nested alias or a modern lock file.
            _safe_path(name, legacy_empty_lock=self.legacy and size == 0 and digest == EMPTY_SHA)
            alias = unicodedata.normalize('NFC', name.casefold())
            _require(alias not in aliases, '清单包含重复或冲突的文件名')
            names.add(name)
            aliases.add(alias)
            _require(type(size) is int and 0 <= size <= MAX_FILE_BYTES and
                     isinstance(digest, str) and DIGEST.fullmatch(digest))
            self.total_bytes += size
            if name.startswith('source/'):
                if is_env_template(name[7:]):
                    _require(0 < size <= MAX_TEMPLATE_BYTES, '环境模板大小无效')
                hashes[name[7:]] = digest
        for alias in aliases:
            parts = alias.split('/')
            _require(not any('/'.join(parts[:i]) in aliases for i in range(1, len(parts))),
                     '同名文件与目录冲突')
        _require(REPORT in names and 'DELIVERY.md' in names and hashes, '交付清单不完整')
        _require(type(data['total_files']) is int and data['total_files'] == len(self.files) and
                 type(data['total_bytes']) is int and data['total_bytes'] == self.total_bytes and
                 self.total_bytes <= MAX_PROJECT_BYTES + 2 * MAX_PREVIEW, '文件数量或大小不一致')
        self.source_sha256 = None
        if not self.legacy:
            self.source_sha256 = WorkspaceManager.fingerprint(hashes)
            _require(data['policy'] == policy and data['project_id'] == project_id and
                     data['release_id'] == release_id and data['source_sha256'] == self.source_sha256 and
                     match['sha'] == self.source_sha256, '项目、版本或源码指纹不匹配')
        self.names = names
        self.sizes = {entry['path']: entry['bytes'] for entry in self.files}
        self.sizes[MANIFEST] = len(self.raw)
        report_raw = _read(fd, REPORT, MAX_PREVIEW)
        report_entry = next(item for item in self.files if item['path'] == REPORT)
        _require(len(report_raw) == report_entry['bytes'] and
                 hashlib.sha256(report_raw).hexdigest() == report_entry['sha256'], '验收摘要已变更')
        report = _object(report_raw)
        report_keys = {'repair_status', 'repair_attempts', 'quality_status', 'build_passed',
                       'tests_passed', 'build_modules', 'test_modules'}
        if not self.legacy:
            report_keys.add('source_sha256')
        extra = policy == assurance.POLICY
        if extra:
            report_keys.add('assurance_proof')
            plan = {}
            if assurance.PLAN in hashes:
                raw = _read(fd, 'source/' + assurance.PLAN, assurance.MAX_PLAN)
                _require(hashlib.sha256(raw).hexdigest() == hashes[assurance.PLAN], '规划文件已变化')
                plan = _object(raw)
        requirement = None
        if policy == 'v44' or (extra and REQUIREMENT in hashes):
            _require(REQUIREMENT in hashes, '缺少验收需求')
            raw = _read(fd, 'source/' + REQUIREMENT, MAX_REQUIREMENT_BYTES)
            _require(hashlib.sha256(raw).hexdigest() == hashes[REQUIREMENT], '验收需求已变更')
            try:
                requirement = raw.decode('utf-8')
                rules = rules_for(requirement)
            except UnicodeDecodeError:
                raise InvalidRelease('验收需求编码无效') from None
            if rules or policy == 'v44':
                report_keys.add('test_policy')
                _require(valid_proof(report.get('test_policy'), rules), '需求测试门槛证据不匹配')
        if extra:
            _require(assurance.valid_summary(report.get('assurance_proof'), plan, hashes, requirement),
                     '独立验收证据不匹配')
        _require(set(report) == report_keys and report.get('source_sha256') == self.source_sha256 and
                 report.get('quality_status') == 'passed' and report.get('build_passed') is True and
                 report.get('tests_passed') is True and type(report.get('repair_attempts')) is int and
                 report['repair_attempts'] >= 0 and all(type(report.get(k)) is int and report[k] >= 1
                     for k in ('build_modules', 'test_modules')), '验收摘要不匹配或验收未通过')
        self.verdict = {k: report[k] for k in ('quality_status', 'build_passed', 'tests_passed', 'repair_attempts')}
        if 'test_policy' in report_keys:
            self.verdict['test_policy'] = report['test_policy']

    def check_members(self, budget=None):
        """Cheap stat-only checks may find problems, but never certify a package."""
        try:
            found = _inventory(self.fd, budget)
        except _ListingLimit:
            return  # leave unchecked; detail/export always call without a budget
        missing = self.sizes.keys() - found.keys()
        if missing:
            raise MissingFile('缺少文件：' + min(missing))
        _require(found.keys() == self.sizes.keys(), '存在清单外文件')
        _require(found == self.sizes, '交付文件大小已变更')

    def verify(self, *, archive=None, preview=None):
        """Validate exactly the bytes returned, not a different read after checking."""
        if preview is not None:
            if preview not in self.names:
                raise UnsupportedPreview('只能预览清单中的文件')
            if next(f['bytes'] for f in self.files if f['path'] == preview) > MAX_PREVIEW:
                raise UnsupportedPreview('预览仅支持 256 KiB 以内的文本文件')
        self.check_members()
        content = bytearray()
        for item in self.files:
            name, expected_size = item['path'], item['bytes']
            if name.startswith('source/') and is_env_template(name[7:]):
                # A consistent manifest is not proof of safe template contents.
                # Validate and export the very same bounded bytes, with no reopen.
                raw = _read(self.fd, name, MAX_TEMPLATE_BYTES)
                _require(len(raw) == expected_size and hashlib.sha256(raw).hexdigest() == item['sha256'],
                         '环境模板校验不符')
                _require(valid_env_template(raw), '环境模板内容不符合安全要求')
                if archive is not None:
                    archive.writestr(name, raw)
                if preview == name:
                    content.extend(raw)
                continue
            digest, count = hashlib.sha256(), 0
            sink = archive.open(name, 'w') if archive is not None else nullcontext()
            with _file(self.fd, name, MAX_FILE_BYTES) as src, sink as out:
                for chunk in iter(lambda: src.read(256 * 1024), b''):
                    count += len(chunk)
                    _require(count <= expected_size, '文件大小已变更：' + name)
                    digest.update(chunk)
                    if out is not None:
                        out.write(chunk)
                    if preview == name:
                        content.extend(chunk)
            _require(count == expected_size and digest.hexdigest() == item['sha256'], '校验不符：' + name)
        _require(self.raw == _read(self.fd, MANIFEST, MAX_MANIFEST) and _inventory(self.fd) == self.sizes,
                 '校验期间目录或清单发生变化')
        if archive is not None:
            archive.writestr(MANIFEST, self.raw)
        if preview is not None:
            try:
                text = content.decode('utf-8-sig')
            except UnicodeDecodeError:
                raise UnsupportedPreview('不支持预览非 UTF-8 文件') from None
            if '\0' in text:
                raise UnsupportedPreview('不支持预览二进制文件')
            return text
