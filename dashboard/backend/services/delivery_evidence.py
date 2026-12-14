"""Read-only, version-bound delivery evidence. Never load the execution stack."""
import json
import os
import re
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path

from dashboard.backend.services.release_files import PROJECT, RELEASE


_MAX_ROWS = 4096
_PIPELINE_BYTES = 1024 * 1024
_REPAIR_BYTES = 8 * _PIPELINE_BYTES
_ID = re.compile(r'[A-Za-z0-9_-]{1,160}')
_SHA = re.compile(r'[0-9a-f]{64}')
_MODEL = re.compile(r'[A-Za-z0-9_.:/+@-]{1,120}')
_SECRET = re.compile(r'(?i)sk-[\w-]{12,}|eyJ[\w.-]{20,}|bearer\s|'
                     r'(?:api[_-]?key|token|password|secret|authorization)\s*[:=]')
_BAD_DATA = (OSError, ValueError, RecursionError, sqlite3.Error)


def _safe(value, pattern=_ID):
    return value if isinstance(value, str) and pattern.fullmatch(value) and not _SECRET.search(value) else None


def _title(value):
    if isinstance(value, str) and value.isprintable() and len(value) <= 120:
        if not _SECRET.search(value) and not any(c in value for c in '<>'):
            return value.strip() or None


def _ms(seconds):
    if type(seconds) in (int, float) and 0 <= seconds <= 2**43:
        return round(seconds * 1000)


def _count(value):
    return value if type(value) is int and 0 <= value < 2**31 else None


def _regular(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve() != path:
        raise ValueError('unsafe evidence file')
    return info.st_size


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate JSON key')
    return obj


def _report(path, limit):
    # Only fixed subdirectories of logs and validated basenames are accepted.
    root = path.parent.parent
    if root.resolve() != root:
        raise ValueError('unsafe logs root')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    base = os.open(root, flags)
    try:
        folder = os.open(path.parent.name, flags, dir_fd=base)
    finally:
        os.close(base)
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    finally:
        os.close(folder)
    with os.fdopen(fd, 'rb') as f:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise ValueError('unsafe report')
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('oversized report')
    data = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(data, dict) or data.get('report_path', str(path)) != str(path):
        raise ValueError('invalid report')
    return data


@contextmanager
def _database(path):
    _regular(path)
    # Keep live WAL data visible, but don't create sidecars for a closed database.
    sidecars = set()
    for suffix in ('-wal', '-shm', '-journal'):
        try:
            _regular(path.with_name(path.name + suffix))
            sidecars.add(suffix)
        except FileNotFoundError:
            pass
    if sidecars and sidecars != {'-wal', '-shm'}:
        raise ValueError('incomplete database snapshot')
    uri = path.as_uri() + '?mode=ro' + ('' if sidecars else '&immutable=1')
    with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        yield db


class Evidence:
    def __init__(self, *, logs: Path, workspace: Path, jobs: Path, artifacts: Path):
        self.logs, self.workspace, self.artifacts = (p.absolute() for p in (logs, workspace, artifacts))
        self.attempts = self.succeeded = 0
        self.truncated = False
        self.keys: set[tuple[str, str]] = set()
        self._pipelines, self._jobs, self._titles = {}, {}, {}
        self._anchors = {}
        self._external = set()
        for read, path in ((self._scan, self.logs / 'pipeline'), (self._orders, jobs.absolute())):
            try:
                read(path)
            except FileNotFoundError:
                pass
            except _BAD_DATA:
                self.truncated = True

    def _anchor(self, key, delivery):
        if 'manifest_sha256' in delivery:
            digest = _safe(delivery['manifest_sha256'], _SHA)
            self._anchors.setdefault(key[:2], set()).add(digest)
            if not digest:
                raise ValueError('invalid manifest digest')

    def check_manifest(self, project, release, digest):
        """Require agreement with every independently recorded checksum, if any."""
        expected = self._anchors.get((project, release))
        return None if expected is None else expected == {digest}

    def _binding(self, data, project, *, root=None):
        """Both archives and job results must refer to the exact original publication."""
        delivery = data.get('delivery')
        if not isinstance(delivery, dict):
            raise ValueError('missing delivery')
        release = _safe(delivery.get('release_id'))
        sha = delivery.get('source_sha256')
        if (not release or not RELEASE.fullmatch(release) or not PROJECT.fullmatch(project)
                or sha != (release.split('_')[2] if release.startswith('release_v41_') else None)
                or data.get('project', str(self.workspace / project)) != (root or str(self.workspace / project))
                or delivery.get('delivery_path') != str(self.artifacts / project / release)
                or any(row.get('project_id', project) != project or row.get('success', True) is not True
                       or row.get('status', 'delivered') != 'delivered'
                       or row.get('reused', False) is not False for row in (data, delivery))):
            raise ValueError('inconsistent publication')
        return project, release, sha

    def _scan(self, directory):
        if directory.is_symlink() or directory.resolve() != directory:
            raise ValueError('unsafe pipeline directory')
        with os.scandir(directory) as entries:
            for i, entry in enumerate(entries):
                if i >= _MAX_ROWS:
                    self.truncated = True
                    break
                if not re.fullmatch(r'pipeline-[0-9a-f]{12}\.json', entry.name):
                    self.truncated = True
                    continue
                try:
                    self._index(Path(entry.path))
                except _BAD_DATA:
                    self.truncated = True

    def _index(self, path):
        data = _report(path, _PIPELINE_BYTES)
        delivery = data.get('delivery', {})
        if not isinstance(delivery, dict):
            raise ValueError('invalid delivery')
        if data.get('reused') is True or delivery.get('reused') is True:
            return
        root = data.get('project')
        project = _safe(Path(root).name) if isinstance(root, str) else None
        if not project or not PROJECT.fullmatch(project) or data.get('project_id', project) != project:
            raise ValueError('invalid project')
        external = root != str(self.workspace / project)
        # Legacy CLI ran outside the Dashboard workspace. Treat that absolute path
        # only as an opaque identity for matching archived reports, never open it.
        if external and (data.get('success') is not True or not Path(root).is_absolute()
                         or str(Path(root)) != root or '..' in Path(root).parts
                         or not root.isprintable() or len(root) > 4096
                         or not re.fullmatch(r'release_[a-f0-9]{12}', _safe(delivery.get('release_id')) or '')):
            raise ValueError('invalid project root')
        if data.get('success') is True and data.get('status') == 'delivered':
            key = self._binding(data, project, root=root)
            self._anchor(key, delivery)
            digest = delivery.get('manifest_sha256')
            if external:
                self._external.add(key)
            self.keys.add(key[:2])
            self.succeeded += 1
            if key in self._pipelines:
                # Conflicting originals: never pick one by mtime or directory order.
                self._pipelines[key] = None
                self.truncated = True
            else:
                ref = data.get('repair_report')
                if ref is not None and (not isinstance(ref, str) or len(ref) > 4096):
                    self.truncated = True
                    ref = None
                self._pipelines[key] = (str(path), _safe(data.get('thread_id')), _ms(data.get('duration')),
                                        digest, ref, root)
        elif (data.get('success') is not False or delivery or data.get('reused', False) is not False
              or data.get('status') not in ('quality_failed', 'pipeline_failed', 'environment_unavailable',
                                            'verification_incomplete')):
            raise ValueError('invalid attempt')
        self.attempts += 1

    def _orders(self, path):
        with _database(path) as db:
            rows = db.execute('''SELECT substr(id,1,161), substr(title,1,121), substr(project_id,1,161), substr(result,1,?)
                                 FROM jobs WHERE project_id IS NOT NULL LIMIT ?''',
                              (_PIPELINE_BYTES + 1, _MAX_ROWS + 1))
            for i, (job, title, project, result) in enumerate(rows):
                if i == _MAX_ROWS:
                    self.truncated = True
                    break
                if not _safe(project) or not _safe(job):
                    continue
                title = _title(title)
                if self._titles.setdefault(project, title) != title:
                    self._titles[project] = None
                if not result:
                    continue
                try:
                    if not isinstance(result, str) or len(result) > _PIPELINE_BYTES:
                        raise ValueError('invalid result')
                    data = json.loads(result, object_pairs_hook=_unique)
                    if not isinstance(data, dict):
                        raise ValueError('invalid result')
                    delivery = data.get('delivery')
                    if not delivery or data.get('reused') is True or (
                            isinstance(delivery, dict) and delivery.get('reused') is True):
                        continue
                    key = self._binding(data, project)
                    self._anchor(key, delivery)
                    ref = data.get('report_path')
                    if ref is not None and (not isinstance(ref, str) or len(ref) > 4096):
                        raise ValueError('invalid report reference')
                    if key in self._jobs:
                        self._jobs[key] = None
                        self.truncated = True
                    else:
                        self._jobs[key] = (job, title, _safe(data.get('thread_id')), ref)
                except _BAD_DATA:
                    self.truncated = True

    def _workflow(self, project, thread, out):
        with _database(self.workspace / project / 'tasks.db') as db:
            run = db.execute('SELECT started_ms, updated_ms FROM workflow_runs WHERE thread=?',
                             (thread,)).fetchone()
            if run and all(type(t) is int for t in run) and 0 <= run[0] <= run[1]:
                out['duration_ms'] = run[1] - run[0]
            events = db.execute("""SELECT substr(state,1,121) FROM workflow_events WHERE thread=?
                                  AND node GLOB 'model:*' ORDER BY seq LIMIT ?""", (thread, _MAX_ROWS + 1))
            models = {}
            for i, (name,) in enumerate(events):
                if i == _MAX_ROWS:
                    self.truncated = True
                    break
                if _safe(name, _MODEL) and '://' not in name:
                    models[name] = None
            out['models'] = list(models)

    def _repair(self, root, ref):
        out = dict(build=[], tests=[], repairs=[], test_count=None)
        path = Path(ref) if isinstance(ref, str) else None
        if (not path or not re.fullmatch(r'repair-[0-9a-f]{12}\.json', path.name)
                or ref != str(self.logs / 'repairs' / path.name)):
            raise ValueError('invalid repair path')
        data = _report(path, _REPAIR_BYTES)
        quality = data.get('quality')
        if not isinstance(quality, dict):
            raise ValueError('missing quality')
        build, tests = quality.get('build', {}), quality.get('tests', {})
        if any(not isinstance(row, dict) or row.get('project', root) != root
               for row in (data, quality, build, tests)):
            raise ValueError('foreign repair')
        for name, section in (('build', build), ('tests', tests)):
            modules = section.get('modules', [])
            if not isinstance(modules, list) or len(modules) > 512:
                raise ValueError('invalid modules')
            for row in modules:
                if not isinstance(row, dict) or not _safe(row.get('language')) or not _safe(row.get('status')):
                    raise ValueError('invalid module')
                out[name].append(dict(language=row['language'], status=row['status'],
                                      duration_ms=_ms(row.get('duration')), test_count=_count(row.get('test_count'))))
        counts = [m['test_count'] for m in out['tests']]
        if counts and None not in counts:
            out['test_count'] = sum(counts)
        history = data.get('history', [])
        if not isinstance(history, list) or len(history) > 128:
            raise ValueError('invalid history')
        for row in history:
            if isinstance(row, dict) and _count(row.get('attempt')) and _safe(row.get('status')):
                out['repairs'].append(dict(attempt=row['attempt'], status=row['status']))
        return out

    def for_release(self, project_id, release_id, source_sha256, *, workflow=True) -> dict:
        out = dict(project_name=self._titles.get(project_id) or project_id, job_id=None,
                   test_count=None, models=[], thread_id=None, duration_ms=None,
                   pipeline_ms=None, build=[], tests=[], repairs=[], manifest_sha256=None)
        key = project_id, release_id, source_sha256
        pipeline, job = self._pipelines.get(key), self._jobs.get(key)
        if key in self._external:
            out['project_name'], job = project_id, None
        if pipeline:
            path, thread, out['pipeline_ms'], out['manifest_sha256'], repair, root = pipeline
            if key not in self._external:
                out['thread_id'] = thread
            if job and ((job[3] is not None and job[3] != path)
                        or (job[2] and out['thread_id'] and job[2] != out['thread_id'])):
                job = None
            if repair is not None:
                try:
                    out.update(self._repair(root, repair))
                except _BAD_DATA:
                    self.truncated = True
        if job:
            out['job_id'] = job[0]
            out['project_name'] = job[1] or out['project_name']
            out['thread_id'] = out['thread_id'] or job[2]
        if workflow and out['thread_id']:
            try:
                self._workflow(project_id, out['thread_id'], out)
            except FileNotFoundError:
                pass
            except _BAD_DATA:
                self.truncated = True
        return out
