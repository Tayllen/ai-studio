"""Request-local, read-only join of publications and their original execution evidence."""
import os
from pathlib import Path

from dashboard.backend.services.delivery_evidence import Evidence
from dashboard.backend.services.release_files import (
    DIRECTORY, PROJECT, RELEASE, InvalidRelease, MissingFile, ReleaseFiles, open_release,
)

MAX_RELEASES = 512
MAX_ENTRIES = 8192
MAX_MEMBER_STATS = 4096
ROW_KEYS = ('project_id', 'project_name', 'job_id', 'release_id', 'created_at', 'total_files',
            'total_bytes', 'integrity', 'legacy', 'build_passed', 'tests_passed', 'quality_status',
            'test_count', 'repair_attempts')


class UnknownRelease(LookupError):
    pass


def _valid(project, release):
    return PROJECT.fullmatch(project) and RELEASE.fullmatch(release)


class DeliveryCatalog:
    def __init__(self, *, artifacts: Path, logs: Path, workspace: Path, jobs: Path):
        self.artifacts = artifacts.absolute()
        self.evidence = Evidence(logs=logs, workspace=workspace, jobs=jobs, artifacts=self.artifacts)
        self.truncated = False

    def _scan(self, keys):
        """Bound even unrelated entries; never descend through a project link."""
        if self.artifacts.resolve() != self.artifacts:
            raise InvalidRelease('归档根目录异常')
        count = 0
        root = os.open(self.artifacts, DIRECTORY)
        try:
            with os.scandir(root) as projects:
                for project in projects:
                    count += 1
                    if count > MAX_ENTRIES:
                        self.truncated = True
                        return
                    if not PROJECT.fullmatch(project.name):
                        continue
                    try:
                        parent = os.open(project.name, DIRECTORY, dir_fd=root)
                        try:
                            with os.scandir(parent) as versions:
                                for version in versions:
                                    count += 1
                                    if count > MAX_ENTRIES or len(keys) >= MAX_RELEASES:
                                        self.truncated = True
                                        return
                                    if RELEASE.fullmatch(version.name):
                                        keys.add((project.name, version.name))
                        finally:
                            os.close(parent)
                    except OSError:
                        self.truncated = True
        finally:
            os.close(root)

    def index(self):
        keys = set()
        try:
            self._scan(keys)
        except FileNotFoundError:
            pass
        except (InvalidRelease, OSError):
            self.truncated = True
        # Preserve successful publications that have disappeared from disk.
        for key in sorted(self.evidence.keys - keys):
            if len(keys) >= MAX_RELEASES:
                self.truncated = True
                break
            if _valid(*key):
                keys.add(key)
        rows = []
        budget = iter(range(MAX_MEMBER_STATS))
        for project, release in sorted(keys):
            item = self._inspect(project, release, full=False, budget=budget)
            rows.append({key: item[key] for key in ROW_KEYS})
        rows.sort(key=lambda row: row['created_at'] or '', reverse=True)
        attempts, succeeded = self.evidence.attempts, self.evidence.succeeded
        summary = dict(projects=len({p for p, _ in keys}), releases=len(rows),
                       files=sum(r['total_files'] or 0 for r in rows), attempts=attempts, succeeded=succeeded,
                       success_rate=round(100 * succeeded / attempts, 2) if attempts else None,
                       unavailable=sum(r['integrity'] != 'unchecked' for r in rows),
                       truncated=self.truncated or self.evidence.truncated)
        return dict(summary=summary, releases=rows)

    def _inspect(self, project, release, *, full, archive=None, preview=None, budget=None):
        if not _valid(project, release):
            raise UnknownRelease
        legacy = not release.startswith('release_v41_')
        source = None if legacy else release.split('_')[2]
        row = self.evidence.for_release(project, release, source, workflow=full)
        row.update(project_id=project, release_id=release, created_at=None, total_files=None,
                   total_bytes=None, integrity='invalid', legacy=legacy, build_passed=None,
                   tests_passed=None, quality_status=None, repair_attempts=None,
                   delivery_path=str(self.artifacts / project / release), source_sha256=None,
                   manifest_sha256=None, files=[], issues=[])
        opened = False
        try:
            with open_release(self.artifacts, project, release) as fd:
                opened = True
                package = ReleaseFiles(fd, project, release)
                row.update(created_at=package.created_at, total_files=len(package.files),
                           total_bytes=package.total_bytes, manifest_sha256=package.digest,
                           source_sha256=package.source_sha256)
                match = self.evidence.check_manifest(project, release, package.digest)
                if match is False:
                    row['integrity'] = 'modified'
                    raise InvalidRelease('清单与发布时记录的 SHA256 不一致')
                row.update(package.verdict, integrity='unchecked')
                if not full:
                    package.check_members(budget)
                else:
                    row['files'] = package.files
                    text = package.verify(archive=archive, preview=preview)
                    row['integrity'] = 'verified'
                    if preview is not None:
                        row['content'] = text
                    if match is None:
                        row['issues'].append('未找到独立的发布清单摘要；此版本仅校验归档自身的一致性。')
        except FileNotFoundError:
            if not opened and full and (project, release) not in self.evidence.keys:
                raise UnknownRelease from None
            row.update(integrity='missing', issues=['交付文件或清单缺失' if opened else '交付目录缺失'])
        except MissingFile as exc:
            row.update(integrity='missing', issues=[str(exc)])
        except InvalidRelease as exc:
            if row['integrity'] == 'unchecked':
                row['integrity'] = 'modified'
            row['issues'] = [str(exc)]
        except OSError:
            row.update(integrity='invalid', issues=['交付目录含链接、文件异常或无法读取'])
        return row

    def detail(self, project, release):
        return self._inspect(project, release, full=True)

    def export(self, project, release, *, archive=None, preview=None):
        # Reopen and recheck every time, independent of the last GET or the UI.
        row = self._inspect(project, release, full=True, archive=archive, preview=preview)
        if row['integrity'] != 'verified':
            raise InvalidRelease(row['issues'][0])
        if preview is not None:
            return dict(path=preview, content=row['content'])
