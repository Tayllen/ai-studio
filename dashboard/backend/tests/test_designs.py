"""ASGI-only tests; use throwaway control keys and a separate jobs file."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from dashboard.backend import settings
from dashboard.backend.services import designs
from dashboard.backend.services.job_store import JobStore
from dashboard.backend.services.design_snapshot import BrowserBusy, BrowserUnavailable


class DesignAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(settings, 'DASHBOARD_ROOT', base))
        self.store = JobStore(base/'jobs.db')
        with patch('dashboard.backend.services.job_store.JobStore', return_value=self.store):
            from dashboard.backend import security
            from dashboard.backend.api import designs as api, jobs
        self.enterContext(patch.object(jobs, 'store', self.store))
        self.enterContext(patch.object(security, 'CONTROL_KEY', 'local-fixture-key'))
        self.headers = {'X-AI-Studio-Key': security.CONTROL_KEY}
        app = FastAPI()
        app.include_router(jobs.router)
        app.include_router(api.router)
        self.api = api
        self.client = await self.enterAsyncContext(httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                                        base_url='http://127.0.0.1:7979'))
        ident = self.ident = self.store.submit('demo', 'private requirement')['id']
        self.route = '/api/designs/' + ident
        self.store.claim_next()
        self.store.save_plan(ident, {'targets': ['web'], 'tasks': []})
        self.store.approve(ident)
        self.publish('private source A')
        self.action = self.version_hash()

    def version_hash(self):
        v = designs.index(self.store)[0]['versions'][0]
        return dict(version=v['version'], sha256=v['sha256'])

    def publish(self, summary):
        request = designs.generation_input(self.store, self.store.claim_next())
        designs.publish(self.store, self.ident, request, {'summary': summary, 'css': '', 'screens': [
            {'id': 'home', 'title': 'Home', 'html': '<a href="#card">Details</a>'},
            {'id': 'card', 'title': 'Card', 'html': '<h1>Demo</h1>'}]})

    async def post(self, action, data):
        return await self.client.post(self.route + '/' + action, json=data)

    async def test_auth_every_read_and_action(self):
        for method, data in [('preview', {'version': 1}), ('snapshot', dict(self.action,page='home',width=390)),
                             ('approve', self.action), ('revise', dict(self.action,feedback='x'))]:
            url = self.route + '/' + method
            for extras, status in [({'Origin':''}, 403), ({'Origin':'null'}, 403), ({'Origin':'https://outside.invalid'}, 403),
                                   ({'Host':'outside.invalid'}, 403)]:
                headers = dict(self.headers, **extras) if extras else {}
                resp = await self.client.post(url, json=data, headers=headers)
                self.assertEqual(resp.status_code, status)
                self.assertNotIn('private', resp.text)
        self.assertEqual((await self.post('approve', self.action)).status_code, 409)
        self.assertEqual(self.store.get(self.ident)['status'], 'awaiting_design')

    async def test_preview_latest_feedback_and_revision_approval(self):
        preview = await self.post('preview', {'version':1,'page':'card'})
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.headers['cache-control'], 'no-store')
        self.assertIn('private source A', preview.text)
        self.assertIn('content-security-policy', preview.json()['html'].lower())
        self.assertEqual(preview.json()['page'],'card')
        self.assertEqual((await self.post('revise',dict(self.action,feedback='   '))).status_code,400)
        self.assertEqual((await self.post('revise',dict(self.action,feedback='new private look'))).json()['status'],'design_queued')
        self.publish('private version B')
        index = await self.client.get('/api/designs')
        self.assertNotIn('private', index.text)
        self.assertEqual([v['version'] for v in index.json()['jobs'][0]['versions']], [2,1])
        self.assertNotIn('new private look', (await self.client.get('/api/jobs/'+self.ident)).text)
        self.assertEqual((await self.post('approve', self.action)).status_code,409)
        self.assertEqual((await self.post('approve', self.version_hash())).status_code,409)
        self.assertEqual((await self.post('preview',{'version':2})).json()['feedback'],'new private look')
        self.assertEqual((await self.post('approve',dict(self.version_hash(), sha256='0'*64))).status_code,409)
        self.assertEqual((await self.post('approve',self.version_hash())).json()['status'],'awaiting_start')
        self.assertEqual((await self.post('approve',self.version_hash())).status_code,409)
        self.assertEqual((await self.client.get('/api/designs')).json()['jobs'][0]['approved_version'],2)
        self.assertEqual((await self.post('preview',{'version':1})).json()['summary'],'private source A')

    async def test_packed_version_is_protected_and_tampering_blocks_actions(self):
        from core.v4.design_document import prepare_generated_design
        from core.v4.design_review import encode
        await self.post('preview', {'version': 1})
        await self.post('revise', dict(self.action, feedback='large sample'))
        request = designs.generation_input(self.store, self.store.claim_next())
        large = dict(summary='private revision', css='.card{padding:8px}' * 1500,
                     screens=[dict(id=f'card{i}', title='private', html='<p>sample</p>' * 350)
                              for i in range(16)])
        stored = prepare_generated_design(large)
        self.assertTrue(designs.publish(self.store, self.ident, request, stored))
        current = self.version_hash()
        index = await self.client.get('/api/designs')
        for key in ('codec', 'storage', 'private', 'sample', 'expanded_bytes'):
            self.assertNotIn(key, index.text)
        self.assertEqual((await self.client.post(self.route+'/preview', json={'version': 2},
                                  headers={'Origin': 'https://outside.invalid'})).status_code, 403)
        self.assertEqual((await self.post('approve', current)).status_code, 409)
        view = await self.post('preview', {'version': 2, 'page': 'card15'})
        self.assertEqual(view.status_code, 200)
        self.assertEqual(view.json()['storage'], dict(compressed=True,
                         stored_bytes=len(encode(stored).encode()), expanded_bytes=len(encode(large).encode())))
        self.assertNotIn(stored['data'], view.text)
        with self.store.connect() as conn:
            conn.execute('UPDATE design_versions SET document=? WHERE version=2',
                         (encode(dict(stored, data=stored['data'][:-8])),))
        for name, data in [('preview', {'version': 2}), ('approve', current),
                           ('revise', dict(current, feedback='not allowed')),
                           ('snapshot', dict(current, width=390, page='card0'))]:
            response = await self.post(name, data)
            self.assertIn(response.status_code, (400, 409))
            self.assertNotIn('private', response.text)
        self.assertEqual(self.store.get(self.ident)['status'], 'awaiting_design')
        self.assertIsNone(designs.index(self.store)[0]['approved_version'])
        self.assertEqual((await self.post('preview', {'version': 1})).status_code, 200)

    async def test_invalid_input_does_not_mark_seen(self):
        for data in [{'version':True}, {'version':0}, {'version':'1'}, {'version':1,'path':'fake'}]:
            self.assertEqual((await self.post('preview',data)).status_code,422)
        self.assertEqual((await self.post('preview',{'version':1,'page':'other'})).status_code,400)
        self.assertEqual((await self.post('preview',{'version':2})).status_code,409)
        self.assertEqual((await self.post('approve',self.action)).status_code,409)
        self.assertEqual((await self.post('revise',dict(self.action,feedback='f'*2001))).status_code,422)

    async def test_snapshot_pinned_no_untrusted_urls(self):
        body = dict(self.action,page='card',width=768)
        with patch.object(self.api, 'capture', return_value=b'PNG') as render:
            for data in [dict(body,width=2000),dict(body,url='https://outside.invalid')]:
                self.assertEqual((await self.post('snapshot',data)).status_code,422)
            self.assertEqual((await self.post('snapshot',dict(body,sha256='1'*64))).status_code,409)
            render.assert_not_called()
            resp = await self.post('snapshot',body)
            self.assertEqual(resp.headers['content-type'],'image/png')
            self.assertEqual(resp.content,b'PNG')
            self.assertEqual(render.call_args.args[1],768)
            self.assertIn('<!doctype html>',render.call_args.args[0])
            for err,status in [(BrowserUnavailable,503),(BrowserBusy,429)]:
                render.side_effect = err('private')
                resp = await self.post('snapshot',body)
                self.assertEqual(resp.status_code,status)
                self.assertNotIn('private',resp.text)
            self.assertEqual((await self.post('approve',self.action)).status_code,409)

    async def test_modified_record_cannot_be_exported_or_approved(self):
        await self.post('preview',{'version':1})
        with self.store.connect() as conn:
            conn.execute("UPDATE design_versions SET document=replace(document,'source A','other')")
        self.assertEqual((await self.post('preview',{'version':1})).status_code,409)
        self.assertEqual((await self.post('approve',self.action)).status_code,409)
        self.assertEqual(self.store.get(self.ident)['status'],'awaiting_design')
