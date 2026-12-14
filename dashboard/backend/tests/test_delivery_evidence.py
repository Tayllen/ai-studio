import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from dashboard.backend.services.delivery_evidence import Evidence


class EvidenceTest(unittest.TestCase):
    project = 'job_0123456789abcdef'
    sha = 'a' * 64
    release = 'release_v41_' + sha

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.logs = self.base / 'logs'
        self.workspace = self.base / 'workspace'
        self.artifacts = self.base / 'artifacts'
        self.jobs = self.base / 'jobs.db'
        self.root = self.workspace / self.project
        self.root.mkdir(parents=True)
        self.pipeline = self.logs / 'pipeline'
        self.pipeline.mkdir(parents=True)
        self.repair = self.logs / 'repairs' / 'repair-0123456789ab.json'
        self.repair.parent.mkdir()
        self.serial = 0

    def index(self):
        return Evidence(logs=self.logs, workspace=self.workspace, jobs=self.jobs, artifacts=self.artifacts)

    def get(self, index):
        return index.for_release(self.project, self.release, self.sha)

    def success(self, **kwargs):
        delivery = dict(project_id=self.project, release_id=self.release, source_sha256=self.sha,
                        delivery_path=str(self.artifacts / self.project / self.release), reused=False)
        return dict(project=str(self.root), success=True, status='delivered',
                    delivery=delivery, duration=1.123, **kwargs)

    def save(self, data):
        self.serial += 1
        path = self.pipeline / f'pipeline-{self.serial:012x}.json'
        data['report_path'] = str(path)
        path.write_text(json.dumps(data))
        return path

    def order(self, result, title='示例项目'):
        with closing(sqlite3.connect(self.jobs)) as db, db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE jobs(id, title, project_id, result, requirement)')
            db.execute('INSERT INTO jobs VALUES (?,?,?,?,?)',
                       ('job_test', title, self.project, json.dumps(result), 'private'))

    def workflow(self, db):
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE workflow_runs(thread,started_ms,updated_ms)')
        db.execute('CREATE TABLE workflow_events(seq INTEGER PRIMARY KEY,thread,node,state)')
        db.executemany('INSERT INTO workflow_runs VALUES (?,?,?)',
                       [('original', 10, 12345), ('latest', 100, 200)])
        db.executemany('INSERT INTO workflow_events(thread,node,state) VALUES (?,?,?)', [
            ('original', 'task:worker', 'private'), ('original', 'model:worker', 'openai/model-1'),
            ('latest', 'model:worker', 'wrong/model'), ('original', 'model:repair', 'local/other:1'),
            ('original', 'model:worker', 'openai/model-1'), ('original', 'model:qa', 'private text')])
        db.commit()

    def test_original_job_and_live_wal(self):
        report = self.success(repair_report=str(self.repair))
        report['delivery']['manifest_sha256'] = 'b' * 64
        self.save(report)
        self.order(dict(report, thread_id='original', prompt='private'))
        self.save(self.success(reused=True, thread_id='latest'))
        self.save(dict(project=str(self.root), status='quality_failed', success=False, error='private'))
        self.repair.write_text(json.dumps(dict(
            history=[dict(attempt=1, status='passed', prompt='private')],
            quality=dict(project=str(self.root), build=dict(modules=[
                dict(language='python', status='passed', duration=0.023, stdout='private')]),
                tests=dict(modules=[dict(language='python', status='passed', test_count=3, duration=0.5),
                                    dict(language='go', status='passed', test_count=2, details='private')])))))
        with closing(sqlite3.connect(self.root / 'tasks.db')) as db:
            self.workflow(db)
            before = set(self.base.rglob('*'))
            index = self.index()
            result = self.get(index)
            self.assertEqual(before, set(self.base.rglob('*')))
        self.assertFalse(index.truncated)
        self.assertEqual((index.attempts, index.succeeded), (2, 1))
        self.assertEqual(index.keys, {(self.project, self.release)})  # package absent
        self.assertEqual(result, dict(
            project_name='示例项目', job_id='job_test', test_count=5,
            models=['openai/model-1', 'local/other:1'], thread_id='original',
            duration_ms=12335, pipeline_ms=1123, manifest_sha256='b' * 64,
            build=[dict(language='python', status='passed', duration_ms=23, test_count=None)],
            tests=[dict(language='python', status='passed', duration_ms=500, test_count=3),
                   dict(language='go', status='passed', duration_ms=None, test_count=2)],
            repairs=[dict(attempt=1, status='passed')]))

    def test_no_data_no_side_effects(self):
        before = set(self.base.rglob('*'))
        index = self.index()
        self.assertEqual(self.get(index), dict(
            project_name=self.project, job_id=None, test_count=None, models=[], thread_id=None,
            duration_ms=None, pipeline_ms=None, build=[], tests=[], repairs=[], manifest_sha256=None))
        self.assertEqual((index.attempts, index.succeeded, index.keys, index.truncated), (0, 0, set(), False))
        self.assertEqual(before, set(self.base.rglob('*')))

    def test_legacy_and_future_direct_thread(self):
        old = self.success(thread_id='original')
        del old['delivery']['source_sha256']
        self.release = 'release_123456789abc'
        old['delivery'].update(release_id=self.release, delivery_path=str(self.artifacts / self.project / self.release))
        self.save(old)
        with closing(sqlite3.connect(self.root / 'tasks.db')) as db:
            self.workflow(db)
        index = self.index()
        row = index.for_release(self.project, self.release, None)
        self.assertEqual(row['duration_ms'], 12335)
        self.assertIsNone(row['manifest_sha256'])
        self.assertIsNone(self.get(index)['thread_id'])
        self.assertFalse((self.root / 'tasks.db-wal').exists())

    def test_wrong_binding_cannot_supply_thread(self):
        self.save(self.success())
        for change in (dict(reused=True), dict(project_id='other'), dict(source_sha256='f' * 64),
                       dict(delivery_path='/outside'), dict(release_id='release_new',
                       delivery_path=str(self.artifacts / self.project / 'release_new'))):
            with self.subTest(change=change):
                report = self.success(thread_id='latest')
                report['delivery'].update(change)
                self.order(report)
                result = self.get(self.index())
                self.assertIsNone(result['thread_id'])
                self.assertIsNone(result['job_id'])
                self.assertEqual(result['pipeline_ms'], 1123)
                self.jobs.unlink()

    def test_skip_invalid_attempts_and_links(self):
        for data in ({}, dict(project=str(self.root), success='false'),
                     dict(project=str(self.root), success=False, status='pending'),
                     dict(project=str(self.root), success=False, status='invalid'),
                     dict(project='/outside', success=False), self.success()):
            if data.get('delivery'):
                data['delivery']['delivery_path'] = '/outside'
            self.save(data)
        self.save({}).write_text('broken')
        self.save({}).write_bytes(b' ' * (1024 * 1024 + 1))
        outside = self.base / 'outside.json'
        outside.write_text(json.dumps(self.success()))
        (self.pipeline / 'pipeline-abcdef012345.json').symlink_to(outside)
        self.jobs.symlink_to(outside)
        index = self.index()
        self.assertTrue(index.truncated)
        self.assertEqual((index.attempts, index.succeeded, index.keys), (0, 0, set()))

    def test_repair_never_follows_links_or_foreign_paths(self):
        outside = self.base / self.repair.name
        outside.write_text(json.dumps(dict(quality=dict(tests=dict(modules=[
            dict(language='python', status='passed', test_count=99)])))))
        self.repair.symlink_to(outside)
        for ref in (str(self.repair), str(outside), str(self.repair.parent / '..' / '..' / outside.name)):
            with self.subTest(ref=ref):
                path = self.save(self.success(repair_report=ref))
                index = self.index()
                self.assertIsNone(self.get(index)['test_count'])
                self.assertTrue(index.truncated)
                path.unlink()
        self.repair.unlink()
        self.repair.write_text(json.dumps(dict(quality=dict(project='/outside'))))
        self.save(self.success(repair_report=str(self.repair)))
        index = self.index()
        self.assertEqual(self.get(index)['tests'], [])
        self.assertTrue(index.truncated)

    def test_partial_counts_and_unsafe_title(self):
        data = self.success(repair_report=str(self.repair))
        self.save(data)
        self.order(data, title='private\ntext')
        self.repair.write_text(json.dumps(dict(quality=dict(tests=dict(modules=[
            dict(language='python', status='passed', test_count=3),
            dict(language='go', status='passed', test_count=True, duration=-1)])))))
        result = self.get(self.index())
        self.assertEqual(result['project_name'], self.project)
        self.assertIsNone(result['test_count'])
        self.assertIsNone(result['tests'][1]['duration_ms'])

    def test_scan_limit(self):
        for _ in range(3):
            self.save(dict(project=str(self.root), success=False, status='pipeline_failed'))
        with patch('dashboard.backend.services.delivery_evidence._MAX_ROWS', 2):
            index = self.index()
        self.assertEqual((index.attempts, index.succeeded, index.truncated), (2, 0, True))

    def test_duplicate_keys_and_conflicting_originals(self):
        path = self.save({})
        path.write_text('{"project": "%s", "success": true, "success": false}' % self.root)
        self.save(self.success(thread_id='original'))
        self.save(self.success(thread_id='latest'))
        index = self.index()
        self.assertTrue(index.truncated)
        self.assertEqual((index.attempts, index.succeeded), (2, 2))
        self.assertIsNone(self.get(index)['thread_id'])

    def test_bad_repair_does_not_publish_partial_rows(self):
        self.save(self.success(repair_report=str(self.repair)))
        self.repair.write_text(json.dumps(dict(quality=dict(tests=dict(modules=[
            dict(language='python', status='passed', test_count=7), None])))))
        index = self.index()
        self.assertEqual(self.get(index)['tests'], [])
        self.assertTrue(index.truncated)
        self.repair.parent.rename(self.base / 'other')
        self.repair.parent.symlink_to(self.base / 'other', target_is_directory=True)
        (self.base / 'other' / self.repair.name).write_text(json.dumps(dict(quality=dict(), history=[
            dict(attempt=1, status='passed')])))
        index = self.index()
        self.assertEqual(self.get(index)['repairs'], [])
        self.assertTrue(index.truncated)

    def test_job_is_not_an_archived_attempt(self):
        self.order(self.success(thread_id='original'))
        index = self.index()
        self.assertEqual((index.attempts, index.succeeded, index.keys), (0, 0, set()))
        self.assertIsNone(self.get(index)['pipeline_ms'])

    def test_thread_disagreement_keeps_pipeline_binding(self):
        report = self.success(thread_id='original')
        self.save(report)
        self.order(dict(report, thread_id='latest'))
        result = self.get(self.index())
        self.assertEqual(result['thread_id'], 'original')
        self.assertIsNone(result['job_id'])

    def test_old_cli_binds_only_archives_not_a_local_job_or_thread(self):
        report = self.success(thread_id='foreign', repair_report=str(self.repair))
        report['project'] = '/old/external/' + self.project
        release = 'release_987654321abc'
        report['delivery'].update(release_id=release, delivery_path=str(self.artifacts / self.project / release))
        del report['delivery']['source_sha256']
        self.save(report)
        self.repair.write_text(json.dumps(dict(quality=dict(project=report['project'], tests=dict(modules=[
            dict(language='python', status='passed', test_count=4)])))))
        self.order(dict(report, project=str(self.root)))
        index = self.index()
        row = index.for_release(self.project, release, None)
        self.assertEqual((index.succeeded, index.attempts, row['test_count']), (1, 1, 4))
        self.assertEqual((row['thread_id'], row['job_id'], row['project_name']), (None, None, self.project))

    def test_anchors_cannot_disagree_or_become_silent_on_conflict(self):
        report = self.success()
        report['delivery']['manifest_sha256'] = 'a' * 64
        self.save(report)
        self.assertTrue(self.index().check_manifest(self.project, self.release, 'a' * 64))
        report['delivery']['manifest_sha256'] = 'b' * 64
        self.order(report)
        index = self.index()
        for digest in ('a' * 64, 'b' * 64):
            self.assertFalse(index.check_manifest(self.project, self.release, digest))
