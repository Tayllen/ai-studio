// No TCP listener, live URL, credentials or production API. Only explicitly
// allowed requests can be fulfilled, and every response is local to this run.
import { build } from 'vite'
import { fileURLToPath } from 'node:url'
import { readFile } from 'node:fs/promises'
import { createHash } from 'node:crypto'

export const origin = 'https://studio.invalid'
export const preview = '<strong>preview as text</strong>\n'
export const file = 'source/example.txt'
export const release = '/api/deliveries/browser/verified'
export const zip = Buffer.concat([Buffer.from('PK\x05\x06'), Buffer.alloc(18)]) // empty ZIP
const frontend = new URL('../../', import.meta.url)

export async function assets() {
  const bundle = await build({ root: fileURLToPath(frontend), logLevel: 'error',
    mode: 'production', envFile: false, configLoader: 'runner',
    build: { write: false, copyPublicDir: false } })
  const files = new Map()
  for (const part of [bundle].flat()) {
    for (const item of part.output) {
      const type = { html: 'text/html; charset=utf-8', js: 'application/javascript', css: 'text/css' }[item.fileName.split('.').at(-1)]
      if (!type) continue
      const path = item.fileName === 'index.html' ? '/' : `/${item.fileName}`
      files.set(path, { contentType: type, body: Buffer.from(item.type === 'asset' ? item.source : item.code) })
    }
  }
  files.set('/favicon.svg', { contentType: 'image/svg+xml', body: await readFile(new URL('public/favicon.svg', frontend)) })
  return files
}

const row = { project_id: 'browser', project_name: '浏览器样例', release_id: 'verified', job_id: null,
  created_at: null, total_files: 1, total_bytes: Buffer.byteLength(preview), integrity: 'unchecked', legacy: false,
  build_passed: true, tests_passed: true, quality_status: 'passed', test_count: 2, repair_attempts: 0 }
const old = { ...row, release_id: 'modified', integrity: 'modified' }
const detail = { ...row, integrity: 'verified', delivery_path: '/fixtures/browser', issues: [], models: ['fixture/model'],
  source_sha256: null, manifest_sha256: null, thread_id: null, duration_ms: 2000, pipeline_ms: 500,
  build: [], tests: [], repairs: [], files: [{ path: file, bytes: row.total_bytes,
    sha256: createHash('sha256').update(preview).digest('hex') }] }
const channel = { limit: 2, effective: 2, active: 0, queued: 0, oldest_wait_ms: 0, last_wait_ms: 0,
  cooldown_ms: 0, rate_events: 0, completed: 0, failed: 0, peak: 0 }
const qualityRow = { type: 'quality', name: 'quality-fixture.json', id: 'quality/quality-fixture.json',
  time: '2026-01-01 10:00:00', duration: 1, success: false, status: 'verification_incomplete' }
const qualityDetail = { summary: qualityRow, report: { status: qualityRow.status, success: false,
  test_policy: { version: 1, min_tests: 20, passed_tests: 20, skipped_tests: 1,
    forbid_skips: true, status: 'blocked', reasons: ['skips_forbidden'] } } }
export const qualityURL = '/api/quality/browser/report/quality?report_id=' + encodeURIComponent(qualityRow.id)
const responses = new Map(Object.entries({
  '/api/system': { cpu: { percent: 1, logical: 4 }, memory: { percent: 2, used_gb: 1, total_gb: 8 }, disks: {} },
  '/api/projects': { projects: [{ id: 'browser', status: 'failed', total: 2, running: 0,
    failed: 0, completed: 2, progress: 100, agents: {} }], unavailable: [] },
  '/api/quality/browser': { project_id: 'browser', reports: { quality: [qualityRow] }, latest: { quality: qualityRow } }, '/api/services': { 'fixture-worker': true },
  '/api/models': { providers: [], codex_models: ['fixture-alpha','fixture-beta'],
    agents: [{ role: 'tester', name: '测试角色', provider: 'codex', model: 'fixture-alpha' }] },
  '/api/models/backups': { backups: [] }, '/api/models/catalog': { available: true, models: [] },
  '/api/concurrency': { available: true, channels: { global: { ...channel, limit: 3, effective: 3 },
    codex: { ...channel, active: 2, queued: 1, peak: 2 }, openrouter: channel } },
  '/api/deliveries': { summary: { projects: 1, releases: 2, files: 2, attempts: 2, succeeded: 2,
    success_rate: 100, unavailable: 1, truncated: false }, releases: [row, old] },
  [release]: detail,
  '/api/deliveries/browser/modified': { ...detail, ...old, issues: ['存在清单外文件'] }
}))

export function reply(files, key, { url, method, headers = {}, body }) {
  const { origin: target, pathname, search, hash, username, password } = new URL(url)
  if (target !== origin || hash || username || password || url.includes(key) || body?.includes(key) ||
      Object.keys(headers).some(name => /^(x-ai-studio-key|authorization|cookie)$/i.test(name))) return null
  if (method === 'GET' && body == null) {
    if (url === origin + '/api/jobs?monitor=true') return { json: {jobs:[]} }
    if (url === origin + qualityURL) return { json: qualityDetail }
    if (search) return null
    if (files.has(pathname)) return files.get(pathname)
    if (responses.has(pathname)) return { json: responses.get(pathname) }
  }
  if (method === 'POST' && !search) {
    if (pathname === `${release}/preview` && body === JSON.stringify({ path: file })) {
      return { json: { path: file, content: preview } }
    }
    if (pathname === `${release}/download` && body == null) return { contentType: 'application/zip', body: zip }
  }
  return null
}
