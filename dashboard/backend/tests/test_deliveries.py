"""In-process HTTP tests. Only temporary keys, fake local sources and archives are used."""
import hashlib
import io
import json
import os
import threading
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from core.v4 import artifact_manager
from dashboard.backend import settings
from dashboard.backend.services import job_store
from dashboard.backend.services.release_files import MAX_PREVIEW, MANIFEST, REPORT


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Deliveries(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.project = 'job_abc123'
        self.source = self.root / 'workspace' / self.project
        self.source.mkdir(parents=True)
        self.artifacts = self.root / 'artifacts'
        self.pipeline = self.root / 'logs/pipeline'
        self.pipeline.mkdir(parents=True)
        for obj, attr, value in ((settings, 'DASHBOARD_ROOT', self.root), (settings, 'DATA_ROOT', self.root),
                                 (settings, 'WORKSPACE_DIR', self.source.parent),
                                 (settings, 'ARTIFACT_DIR', self.artifacts),
                                 (job_store, 'DB_PATH', self.root / 'unused.db'),
                                 (artifact_manager, 'ARTIFACT_DIR', self.artifacts)):
            self.enterContext(patch.object(obj, attr, value))
        from dashboard.backend import security
        from dashboard.backend.api import deliveries
        self.api = deliveries
        self.enterContext(patch.object(security, 'CONTROL_KEY', 'local-test-only'))
        self.headers = {'X-AI-Studio-Key': security.CONTROL_KEY}
        app = FastAPI()
        app.include_router(deliveries.router)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:7979'))
        self.text = '<script>private-source</script>\n示例\n'
        (self.source / 'app.py').write_text(self.text)
        (self.source / 'binary.dat').write_bytes(b'\x00\xff')
        (self.source / 'large.txt').write_bytes(b'a' * (MAX_PREVIEW + 1))
        (self.source / '.env').write_text('not-exported')
        self.manager = artifact_manager.ArtifactManager()
        self.enterContext(patch.object(self.manager.storage, 'check_ready'))
        self.release = self.publish()
        self.path = Path(self.release['delivery_path'])
        self.manifest = self.path / MANIFEST
        self.base = f'/api/deliveries/{self.project}/{self.path.name}'

    def publish(self):
        ok = dict(success=True, passed=1)
        return self.manager.deliver(self.source, dict(success=True, status='passed', attempts=0,
                                    quality=dict(success=True, status='passed', build=ok, tests=ok)), new_release=True)

    def record(self, number=1, **changes):
        row = dict(project=str(self.source), success=True, status='delivered', delivery=self.release,
                   prompt='private-prompt', duration=2)
        row.update(changes)
        (self.pipeline / f'pipeline-{number:012x}.json').write_text(json.dumps(row))

    async def detail(self):
        result = await self.client.get(self.base)
        self.assertEqual(result.status_code, 200)
        return result.json()

    async def post(self, path=None):
        if path is None:
            return await self.client.post(self.base + '/download', headers=self.headers)
        return await self.client.post(self.base + '/preview', headers=self.headers, json=dict(path=path))

    async def assert_locked(self, state):
        data = await self.detail()
        self.assertEqual(data['integrity'], state, data.get('issues'))
        self.assertTrue(data['issues'])
        for path in (None, 'source/app.py'):
            result = await self.post(path)
            self.assertEqual(result.status_code, 409)
            self.assertNotIn('private-source', result.text)
            self.assertIsInstance(result.json()['detail'], str)

    async def test_overview_versions_failures_reuse_and_no_body_leak(self):
        self.record()
        self.record(2, success=False, status='quality_failed', delivery={})
        self.record(3, reused=True)
        other = Path(self.publish()['delivery_path'])
        second = json.loads((other / MANIFEST).read_bytes())
        second['created_at'] = '2001-12-10 11:22:33'
        (other / MANIFEST).write_text(json.dumps(second))
        result = await self.client.get('/api/deliveries')
        self.assertEqual(result.json()['summary'], dict(projects=1, releases=2, files=10, attempts=2,
                         succeeded=1, success_rate=50, unavailable=0, truncated=False))
        first, last = result.json()['releases']
        self.assertEqual((first['release_id'], last['release_id']), (self.path.name, other.name))
        self.assertNotIn('files', first)
        self.assertEqual(first['integrity'], 'unchecked')
        detail = await self.detail()
        self.assertEqual(detail['integrity'], 'verified')
        self.assertEqual(detail['issues'], [])
        self.assertEqual(detail['pipeline_ms'], 2000)
        self.assertIsNone(detail['test_count'])
        self.assertEqual(detail['repair_attempts'], 0)
        self.assertEqual(detail['manifest_sha256'], sha(self.manifest.read_bytes()))
        for value in ('private-source', 'private-prompt', 'local-test-only', 'not-exported', 'content'):
            self.assertNotIn(value, result.text + str(detail))
        self.assertFalse((self.root / 'unused.db').exists())

    async def test_strict_release_can_export_only_with_matching_gate_evidence(self):
        (self.source / 'docs').mkdir()
        (self.source / 'docs/requirements.md').write_text('至少2个有效测试用例。禁止跳过测试。')
        policy = dict(version=1, min_tests=2, forbid_skips=True, passed_tests=2, skipped_tests=0,
                      status='passed', reasons=[])
        module = dict(language='python', relative_path='.', success=True, status='passed', test_count=2,
                      case_evidence=dict(passed_tests=2, skipped_tests=0))
        quality = dict(success=True, status='passed', test_policy=policy, build=dict(success=True, passed=1),
                       tests=dict(success=True, total=1, passed=1, modules=[module]))
        release = self.manager.deliver(self.source, dict(success=True, status='passed', quality=quality))
        self.path = Path(release['delivery_path'])
        self.assertTrue(self.path.name.startswith('release_v44_'))
        self.base = f'/api/deliveries/{self.project}/{self.path.name}'
        self.manifest = self.path / MANIFEST
        detail = await self.detail()
        self.assertEqual(detail['integrity'], 'verified')
        self.assertFalse(detail['legacy'])
        self.assertEqual(detail['test_policy'], policy)
        self.assertEqual((await self.post('source/app.py')).json()['content'], self.text)
        download = await self.post()
        self.assertEqual(download.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
            self.assertEqual(json.loads(archive.read(REPORT))['test_policy'], policy)
        # Even if the manifest has been rewritten to match the new summary and no
        # separate digest is available, the unchanged requirement is authoritative.
        path = self.path / REPORT
        summary = json.loads(path.read_bytes())
        summary['test_policy']['min_tests'] = 1
        path.write_text(json.dumps(summary))
        self.rebuild_manifest_for_report(path)
        await self.assert_locked('invalid')

    def rebuild_manifest_for_report(self, path):
        data = json.loads(self.manifest.read_bytes())
        entry = next(f for f in data['files'] if f['path'] == REPORT)
        entry.update(bytes=path.stat().st_size, sha256=sha(path.read_bytes()))
        data['total_bytes'] = sum(f['bytes'] for f in data['files'])
        self.manifest.write_text(json.dumps(data))

    async def test_auth_origin_host_and_method(self):
        for suffix in ('/preview', '/download'):
            route = self.base + suffix
            for headers, status in (({'Origin':''}, 403), ({'Origin':'null'}, 403),
                                    ({**self.headers, 'Origin': 'https://other.invalid'}, 403),
                                    ({**self.headers, 'Host': 'other.invalid'}, 403)):
                response = await self.client.post(route, headers=headers, json=dict(path='source/app.py'))
                self.assertEqual(response.status_code, status)
            self.assertEqual((await self.client.get(route, headers=self.headers)).status_code, 405)
            for headers in ({}, {'X-AI-Studio-Key': 'wrong'}):
                response = await self.client.post(route, headers=headers, json=dict(path='source/app.py'))
                self.assertEqual(response.status_code, 200)

    async def test_text_preview_and_exact_zip(self):
        self.record()
        result = await self.post('source/app.py')
        self.assertEqual(result.json(), dict(path='source/app.py', content=self.text))
        self.assertEqual(result.headers['cache-control'], 'no-store')
        result = await self.post()
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers['content-type'], 'application/zip')
        self.assertEqual(int(result.headers['content-length']), len(result.content))
        self.assertEqual(result.headers['cache-control'], 'no-store')
        with zipfile.ZipFile(io.BytesIO(result.content)) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read(MANIFEST), self.manifest.read_bytes())
            files = json.loads(archive.read(MANIFEST))['files']
            self.assertCountEqual(archive.namelist(), [e['path'] for e in files] + [MANIFEST])
            for item in files:
                data = archive.read(item['path'])
                self.assertEqual((len(data), sha(data)), (item['bytes'], item['sha256']))
        self.assertFalse(list(self.artifacts.rglob('*.zip')))

    async def test_preview_rejects_binary_oversize_and_nonmembers(self):
        for path in ('source/binary.dat', 'source/large.txt', MANIFEST, 'source/.env', '../app.py',
                     'source/../../secret', '/etc/passwd', 'C:\\file', 'source/app.py\x00'):
            self.assertEqual((await self.post(path)).status_code, 400, path)
        for path in ('/api/deliveries/bad.id/' + self.path.name, self.base + '-suffix',
                     '/api/deliveries/missing/release_0123456789ab'):
            self.assertEqual((await self.client.get(path)).status_code, 404)
            self.assertEqual((await self.client.post(path + '/download', headers=self.headers)).status_code, 404)

    async def test_recheck_before_preview_and_download(self):
        self.assertEqual((await self.detail())['integrity'], 'verified')
        # Even a different file's same-size edit must prevent preview of app.py.
        (self.path / 'source/binary.dat').write_bytes(b'xx')
        await self.assert_locked('modified')
        (self.path / 'source/binary.dat').unlink()
        await self.assert_locked('missing')

    async def test_added_file_and_rewritten_manifest(self):
        self.record()
        extra = self.path / 'extra.txt'
        extra.write_text('unlisted')
        listing = (await self.client.get('/api/deliveries')).json()
        self.assertEqual(listing['summary']['unavailable'], 1)
        self.assertEqual(listing['releases'][0]['integrity'], 'modified')
        with patch('dashboard.backend.services.deliveries.MAX_MEMBER_STATS', 1):
            limited = (await self.client.get('/api/deliveries')).json()
            self.assertEqual(limited['releases'][0]['integrity'], 'unchecked')
            await self.assert_locked('modified')
        extra.unlink()
        self.manifest.write_bytes(self.manifest.read_bytes() + b'\n')
        await self.assert_locked('modified')
        self.assertIn('SHA256', (await self.detail())['issues'][0])

    async def test_missing_publication_and_malformed_neighbor(self):
        self.record()
        self.path.rename(self.root / 'gone')
        other = self.path.parent / 'release_111111111111'
        other.mkdir()
        (other / MANIFEST).write_text('{"files":[],"files":[]}')
        result = (await self.client.get('/api/deliveries')).json()
        self.assertEqual(result['summary']['unavailable'], 2)
        self.assertCountEqual([r['integrity'] for r in result['releases']], ['missing', 'invalid'])
        await self.assert_locked('missing')

    async def test_linked_source_hardlink_directory_symlink_and_fifo(self):
        app = self.path / 'source/app.py'
        app.unlink()
        app.symlink_to(self.source / 'app.py')
        await self.assert_locked('modified')
        app.unlink()
        os.link(self.source / 'app.py', app)
        await self.assert_locked('modified')
        app.unlink()
        os.mkfifo(app)
        await self.assert_locked('modified')
        self.path.rename(self.root / 'other')
        self.path.symlink_to(self.root / 'other', target_is_directory=True)
        await self.assert_locked('invalid')

    async def test_poisoned_names_and_collisions(self):
        original = json.loads(self.manifest.read_bytes())
        entry = next(e for e in original['files'] if e['path'] == 'source/app.py')
        for name in ('source/../app.py', 'source/./a', 'source/.ENV', 'source/.ssh/priv',
                     'source/.v3.lock', 'source/credentials.json', 'source/a.db', 'source/com1.txt',
                     'source/a:stream', 'source/a\\x', '/absolute', 'source/BINARY.DAT', 'source/large.txt/z'):
            entry['path'] = name
            self.manifest.write_text(json.dumps(original))
            self.assertEqual((await self.detail())['integrity'], 'invalid', name)
            self.assertEqual((await self.post()).status_code, 409, name)

    async def test_legacy_zero_byte_lock_is_the_only_exception(self):
        self.path = self.path.rename(self.path.parent / 'release_0123456789ab')
        self.base = f'/api/deliveries/{self.project}/{self.path.name}'
        report = json.loads((self.path / REPORT).read_bytes())
        del report['source_sha256']
        (self.path / REPORT).write_text(json.dumps(report))
        (self.path / MANIFEST).unlink()
        lock = self.path / 'source/.v3.lock'
        lock.touch()
        (self.path / MANIFEST).write_text(json.dumps(self.manager.create_manifest(self.path)))
        data = await self.detail()
        self.assertTrue(data['legacy'])
        self.assertTrue(data['issues'])
        self.assertEqual(data['integrity'], 'verified')
        (self.path / MANIFEST).unlink()
        lock.write_text('private-source')
        (self.path / MANIFEST).write_text(json.dumps(self.manager.create_manifest(self.path)))
        await self.assert_locked('invalid')

    async def test_aborted_download_and_slot_limit(self):
        with patch.object(self.api, '_DOWNLOADS', threading.BoundedSemaphore(1)):
            response = self.api.download(self.project, self.path.name)
            self.assertEqual((await self.post()).status_code, 429)
            async def disconnected(message):
                raise OSError('disconnected')
            with self.assertRaises(Exception):
                await response({'type': 'http', 'asgi': {'spec_version': '2.4'}}, None, disconnected)
            self.assertTrue(response.stream.closed)
            self.assertEqual((await self.post()).status_code, 200)

    async def test_source_absent_from_publication_list_when_empty(self):
        self.path.rename(self.root / 'gone')
        result = (await self.client.get('/api/deliveries')).json()
        self.assertEqual(result['releases'], [])
        self.assertIsNone(result['summary']['success_rate'])
