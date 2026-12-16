"""Only exercise the existing configuration API against disposable paths and jobs."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from core.v4 import system_config
from core.v4.process_lock import execution_lock
from dashboard.backend import settings
from dashboard.backend.services import job_store, model_manager, settings_manager


class SettingsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / 'system.json'
        self.lock = self.root / 'config.lock'
        self.jobs = job_store.JobStore(self.root / 'jobs.db')
        for obj, attr, value in ((settings, 'DASHBOARD_ROOT', self.root),
                                 (model_manager, 'GLOBAL_LOCK', self.lock),
                                 (model_manager, 'JobStore', lambda: self.jobs),
                                 (system_config, 'CONFIG_PATH', self.path),
                                 (settings_manager, 'CONFIG_PATH', self.path),
                                 (settings_manager, 'BACKUPS', self.root / 'backups'),
                                 (settings_manager, 'service_status', lambda: [])):
            self.enterContext(patch.object(obj, attr, value))
        from dashboard.backend import security
        from dashboard.backend.api import settings as api
        self.enterContext(patch.object(security, 'CONTROL_KEY', 'for-local-testing'))
        self.headers = {'X-AI-Studio-Key': security.CONTROL_KEY}
        app = FastAPI()
        app.include_router(api.router)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:7979'))
        self.cfg = system_config.load_config()
        self.revision = settings_manager.revision(self.cfg)

    async def save(self, **changes):
        return await self.client.post('/api/settings/save', headers=self.headers,
                                      json=dict(config=dict(self.cfg, **changes), revision=self.revision))

    async def test_authorization_backup_hot_limit_stale_and_restore(self):
        self.assertEqual((await self.client.get('/api/settings')).status_code, 401)
        data = dict(config=self.cfg, revision=self.revision)
        self.assertEqual((await self.client.post('/api/settings/save', json=data)).status_code, 401)
        self.assertFalse(self.path.exists())
        saved = await self.save(MODEL_CODEX_LIMIT=1)
        self.assertEqual(saved.status_code, 200)
        self.assertFalse(saved.json()['restart_required'])
        self.assertEqual(system_config.load_config()['MODEL_CODEX_LIMIT'], 1)
        self.assertEqual((await self.save(MODEL_CODEX_LIMIT=3)).status_code, 409)
        payload = (await self.client.get('/api/settings', headers=self.headers)).json()
        self.assertEqual(payload['config']['MODEL_CODEX_LIMIT'], 1)
        restored = await self.client.post('/api/settings/restore/' + saved.json()['backup_id'],
                                          headers=self.headers, json={'revision': payload['revision']})
        self.assertEqual(restored.status_code, 200)
        self.assertFalse(restored.json()['restart_required'])
        self.assertEqual(system_config.load_config(), self.cfg)
        saved = await self.save(MAX_WORKERS=5, MODEL_CODEX_LIMIT=1)
        self.assertTrue(saved.json()['restart_required'])

    async def test_ranges_active_jobs_and_cli_lock(self):
        for change in (dict(MODEL_GLOBAL_LIMIT=1), dict(MODEL_CODEX_LIMIT=4),
                       dict(MODEL_OPENROUTER_LIMIT=False), dict(MODEL_CODEX_LIMIT=1.5)):
            self.assertEqual((await self.save(**change)).status_code, 400)
        with execution_lock(self.lock):
            self.assertEqual((await self.save(MODEL_CODEX_LIMIT=1)).status_code, 409)
        self.jobs.submit('sample', 'local')
        self.assertEqual((await self.save(MODEL_CODEX_LIMIT=1)).status_code, 409)
        self.assertFalse(self.path.exists())
        self.assertEqual(settings_manager.list_backups(), [])

    async def test_planning_timeout_routing_and_legacy_config(self):
        key = 'CODEX_PLANNING_TIMEOUT'
        self.assertEqual(self.cfg[key], 1800)
        old = self.cfg.copy()
        old.pop(key)
        self.path.write_text(json.dumps(old))
        self.assertEqual(system_config.load_config(), self.cfg)
        self.assertEqual(json.loads(self.path.read_text()), old)
        for value in (0, 59, 3601, 80.1, True, '1800'):
            self.assertEqual((await self.save(**{key: value})).status_code, 400)
        broken = old.copy()
        broken.pop('MAX_WORKERS')
        with self.assertRaises(ValueError):
            system_config.validate(broken, legacy=True)
        with self.assertRaises(ValueError):
            system_config.validate(old)
        saved = await self.save(**{key: 2400})
        self.assertEqual(saved.status_code, 200)
        self.assertFalse(saved.json()['restart_required'])
        self.assertEqual(system_config.load_config(), dict(self.cfg, CODEX_PLANNING_TIMEOUT=2400))
        backup = saved.json()['backup_id']
        (settings_manager.BACKUPS / (backup + '.json')).write_text(json.dumps(old))
        restored = await self.client.post('/api/settings/restore/' + backup, headers=self.headers,
            json={'revision': settings_manager.revision(system_config.load_config())})
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(system_config.load_config(), self.cfg)
        self.jobs.submit('demo', 'demo')
        self.assertEqual((await self.save(**{key: 3600})).status_code, 409)
