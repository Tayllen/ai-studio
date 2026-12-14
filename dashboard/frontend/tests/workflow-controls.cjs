// Run the actual <script setup> against a local transport, no browser or production endpoints.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { parse, compileScript } = require('vue/compiler-sfc')
const ts = require('typescript')
const vue = require('vue')
const filename = path.join(__dirname, '../src/views/Development.vue')
const { descriptor, errors } = parse(fs.readFileSync(filename, 'utf8'), { filename })
assert.deepEqual(errors, [])
const source = compileScript(descriptor, { id: 'fixture' }).content
const javascript = ts.transpileModule(source, { compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022
} }).outputText
const streams = []
const posts = []
const failures = []
let cleanup
class LocalStream {
  constructor(url) { this.url = url; streams.push(this) }
  close() { this.closed = true }
  update(payload) { this.onmessage({ data: JSON.stringify(payload) }) }
}
const job = { id: 'job_0123456789abcdef', status: 'developing' }
const data = { thread: 'test-thread', nodes: [], events: [], checkpoints: [], completed: 1, total: 2 }
const imports = {
  vue: { ...vue, onMounted: () => {}, onUnmounted: fn => { cleanup = fn } },
  'element-plus': {
    ElMessage: { error: e => failures.push(e), success() {} },
    ElMessageBox: { confirm: async () => true, prompt: async () => ({ value: 'fixture' }) }
  },
  'lucide-vue-next': {},
  '../services/api': { api: async url => url.endsWith('/workflow') ? { workflow: data } : { ...job } }
}
async function request(url, options) {
  assert.equal(options.method, 'POST')
  assert.equal(options.headers['X-AI-Studio-Key'], 'fixture')
  posts.push(url)
  return { ok: true, json: async () => ({ ...job, status: url.endsWith('/pause') ? 'pause_requested' : 'approved' }) }
}
const compiled = {}
const load = new Function('exports', 'require', 'window', 'EventSource', 'fetch', javascript)
load(compiled, key => { assert(key in imports, key); return imports[key] }, { EventSource: LocalStream }, LocalStream, request)
async function test() {
  const vm = compiled.default.setup({}, { expose() {} })
  assert.deepEqual(vm.nodeIssues({ nodes: [
    { id: 'T7', issue: { message: '格式错误', line: 7, column: 16 } },
    { id: 'T8', issue: { message: '换行异常', line: 1, column: 0 } },
    { id: 'T9', status: 'completed' }
  ] }), ['T7 · 格式错误 · 第 7 行，第 16 列', 'T8 · 换行异常 · 第 1 行'])
  assert.deepEqual(vm.nodeIssues(null), [])
  vm.jobs.value = [{ ...job }]
  await vm.openDetail(job)
  assert.equal(streams[0].url, '/api/jobs/' + job.id + '/events')
  streams[0].update({ status: 'testing', workflow: data })
  assert.equal(vm.workflow.value.completed, 1)
  assert.equal(vm.detail.value.status, 'testing')
  await vm.action(job, 'pause')
  assert(streams[0].closed)
  assert.equal(vm.detail.value.status, 'pause_requested')
  streams[1].update({ status: 'paused', workflow: data })
  assert(streams[1].closed)
  assert.equal(vm.jobs.value[0].status, 'paused')
  await vm.action(job, 'resume')
  assert.equal(vm.detail.value.status, 'approved')
  streams[0].update({ status: 'cancelled', workflow: null })
  assert.equal(vm.detail.value.status, 'approved', 'an old connection must not overwrite a later selection')
  assert.deepEqual(posts, ['pause', 'resume'].map(action => `/api/jobs/${job.id}/${action}`))
  cleanup()
  assert(streams.every(stream => stream.closed))
  assert.deepEqual(failures, [])
  console.log('Vue setup: SSE, pause request, pause confirmed, resume, stale stream and cleanup OK')
}
test().catch(error => { console.error(error); process.exitCode = 1 })
