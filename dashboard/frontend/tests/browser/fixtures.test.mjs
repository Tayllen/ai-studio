import test from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { assets, origin, release, file, reply, preview, zip, qualityURL } from './fixtures.mjs'

const key = randomUUID()
const get = path => ({ method: 'GET', url: origin + path, headers: {} })
const post = { ...get(`${release}/preview`), method: 'POST', body: JSON.stringify({ path: file }) }
const download = { ...get(`${release}/download`), method: 'POST' }

test('fresh in-memory Vite HTML, JS and CSS resolve without a server', async () => {
  const files = await assets()
  const html = reply(files, key, get('/')).body.toString()
  const refs = Array.from(html.matchAll(/(?:src|href)="(\/[^" ]+)"/g), m => m[1])
  for (const end of ['.js', '.css']) assert.ok(refs.some(path => path.endsWith(end)))
  for (const path of refs) assert.ok(reply(files, key, get(path))?.body.length, path)
})

test('no network fallback, production host, management writes or credentials on any request', () => {
  const reject = req => assert.equal(reply(new Map(), key, req), null)
  reject({ ...get('/'), url: 'http://127.0.0.1:7979/api/health' })
  reject({ ...get('/'), url: 'https://outside.invalid/api/system' })
  reject(get('/api/unknown'))
  reject({ ...post, url: origin + '/api/models/update' })
  reject({ ...post, url: origin + '/api/settings/save' })
  for (const name of ['X-AI-Studio-Key', 'x-ai-studio-key', 'Authorization', 'Cookie']) {
    for (const request of [post, download, get('/api/projects')]) {
      reject({ ...request, headers: { [name]: key } })
      reject({ ...request, headers: { [name]: '' } })
    }
  }
  reject({ ...post, url: post.url + '?' + key })
  reject({ ...post, body: JSON.stringify({ key }) })
  reject({ ...download, body: '{}' })
  reject({ ...download, url: download.url + '?extra=1' })
  reject({ ...post, body: JSON.stringify({ path: file, extra: true }) })
  reject({ ...post, body: JSON.stringify({ path: '../example.txt' }) })
  reject({ ...post, method: 'GET' })
  reject({ ...post, url: origin + '/api/deliveries/browser/modified/preview' })
})

test('preview and ZIP respond only to the expected synthetic release and request', () => {
  assert.equal(reply(new Map(), key, post).json.content, preview)
  assert.deepEqual(reply(new Map(), key, download).body, zip)
})

test('quality detail only permits the selected offline report', () => {
  const index = reply(new Map(), key, get('/api/quality/browser')).json
  const detail = reply(new Map(), key, get(qualityURL)).json
  assert.equal(detail.summary.id, index.reports.quality[0].id)
  assert.equal(detail.report.test_policy.status, 'blocked')
  assert.equal(reply(new Map(), key, get(qualityURL + '&extra=1')), null)
})
