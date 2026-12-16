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
const confirmations = []
const emitted = []
const failures = []
const warnings = []
const prompts = []
const selected = vue.ref('')
let promptResult = async () => ({value:'fixture'})
let cleanup
class LocalStream {
  constructor(url) { this.url = url; streams.push(this) }
  close() { this.closed = true }
  update(payload) { this.onmessage({ data: JSON.stringify(payload) }) }
}
const job = { id: 'job_0123456789abcdef', title:'Sample', status: 'developing', updated_at:'2026-01-01T00:00:00+08:00' }
let currentJob = job
const data = { thread: 'test-thread', nodes: [], events: [], checkpoints: [], completed: 1, total: 2 }
const imports = {
  vue: { ...vue, onMounted: () => {}, onUnmounted: fn => { cleanup = fn } },
  'element-plus': {
    ElMessage: { error: e => failures.push(e), warning: e => warnings.push(e), success() {} },
    ElMessageBox: { confirm: async message => { confirmations.push(message); return true }, prompt: async (message, title, options) => {
      prompts.push({message,title})
      assert.equal(options.inputType,'password');assert.equal(options.inputValue,'')
      return promptResult()
    } }
  },
  'lucide-vue-next': {},
  '../services/monitorProjects': { rememberSubmitted() {}, useMonitorProjects: () => ({ selected, project: vue.ref() }) },
  '../services/api': { api: async url => url.endsWith('/workflow') ? { workflow: data } : { ...currentJob } }
}
async function request(url, options) {
  assert.equal(options.method, 'POST')
  const start = url.endsWith('/start')
  const key = options.headers['X-AI-Studio-Key']
  assert.equal(Object.hasOwn(options.headers,'X-AI-Studio-Key'),start)
  assert.equal(options.redirect,'error');assert.equal(options.credentials,'omit')
  posts.push(url)
  if (start) {
    assert.deepEqual(JSON.parse(options.body), { updated_at:job.updated_at })
    if (key !== 'fixture') return { ok:false, status:401, json:async()=>({detail:key}) }
  }
  const status = url.endsWith('/pause') ? 'pause_requested' : url.endsWith('/cancel') ? 'cancelled'
    : url.endsWith('/approve') && currentJob.plan?.design_review?.enabled === true ? 'design_queued' : start ? 'approved' : 'awaiting_start'
  return { ok: true, json: async () => ({ ...currentJob, status }) }
}
const compiled = {}
const load = new Function('exports', 'require', 'window', 'EventSource', 'fetch', javascript)
load(compiled, key => { assert(key in imports, key); return imports[key] }, { EventSource: LocalStream }, LocalStream, request)
async function test() {
  const vm = compiled.default.setup({}, { expose() {}, emit: (...args) => emitted.push(args) })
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
  assert.equal(vm.detail.value.status, 'awaiting_start')
  streams[0].update({ status: 'cancelled', workflow: null })
  assert.equal(vm.detail.value.status, 'awaiting_start', 'an old connection must not overwrite a later selection')
  assert.deepEqual(posts, ['pause', 'resume'].map(action => `/api/jobs/${job.id}/${action}`))

  const summary = { ...job, status: 'awaiting_approval' }
  for (const enabled of [false, 'true', undefined]) {
    currentJob = { ...summary, plan: { design_review: { enabled } } }
    await vm.action(currentJob, 'approve')
    assert.match(confirmations.at(-1), /确认此规划.*待启动开发.*不会自动开工/)
    assert.equal(vm.detail.value.status, 'awaiting_start')
  }
  currentJob = { ...summary, plan: { design_review: { enabled: true } } }
  await vm.action(summary, 'approve') // The list entry may not include its plan.
  assert.match(confirmations.at(-1), /确认.*生成.*原型.*设计中心.*确认设计.*授权启动/)
  assert.equal(posts.at(-1), `/api/jobs/${job.id}/approve`)
  assert.equal(vm.detail.value.status, 'design_queued')
  const designStream = streams.at(-1)
  designStream.update({ status: 'designing', workflow: data })
  assert.equal(vm.detail.value.status, 'designing')
  designStream.update({ status: 'awaiting_design', workflow: data })
  assert.equal(vm.jobs.value[0].status, 'awaiting_design')
  assert(designStream.closed)

  for (const [status, label] of Object.entries({ design_queued: '待生成', designing: '生成中', awaiting_design: '待确认' })) {
    const designJob = { ...currentJob, status }
    assert(vm.states[status].includes(label))
    assert(vm.mayCancel.includes(status) && !vm.mayPause.includes(status))
    await vm.startDevelopment(designJob)
    vm.openDesign(designJob)
    assert.deepEqual(emitted.pop(), ['open-design', job.id])
    const before = posts.length
    for (const action of ['pause', 'resume', 'approve', 'start']) await vm.action(designJob, action)
    assert.equal(posts.length, before)
    await vm.action(designJob, 'cancel')
    assert.equal(posts.at(-1), `/api/jobs/${job.id}/cancel`)
    assert.equal(vm.detail.value.status, 'cancelled')
  }
  await vm.action({ ...currentJob, status: 'failed' }, 'retry')
  assert.equal(posts.at(-1), `/api/jobs/${job.id}/retry`)
  assert.equal(prompts.length,0)
  assert.equal(vm.states.awaiting_start,'待启动开发')
  assert(vm.mayCancel.includes('awaiting_start') && !vm.mayPause.includes('awaiting_start'))
  const ready = { ...job, status:'awaiting_start' }
  currentJob = ready
  vm.jobs.value = [{...ready}]
  const count = posts.length
  await vm.action(ready,'start') // cannot reach the generic password-free endpoint
  await vm.startDevelopment({...ready,id:'bad/path'})
  assert.equal(prompts.length,0)
  promptResult = async () => { throw 'cancel' }
  await vm.startDevelopment(ready)
  promptResult = async () => { selected.value = 'another';return {value:'fixture'} }
  await vm.startDevelopment(ready)
  promptResult = async () => { vm.jobs.value[0].updated_at='new';return {value:'fixture'} }
  await vm.startDevelopment(ready)
  assert.equal(posts.length,count)
  assert.equal(warnings.length,1)
  vm.jobs.value = [{...ready}]
  promptResult = async () => ({value:'should-not-echo'})
  await vm.startDevelopment(ready)
  assert.deepEqual(failures,['操作密钥无效，未启动开发']); failures.length = 0
  assert.equal(vm.jobs.value[0].status,'awaiting_start')
  const hold = Promise.withResolvers()
  promptResult = () => hold.promise
  const first = vm.startDevelopment(ready)
  await vm.startDevelopment(ready)
  assert.equal(prompts.length,5)
  assert(prompts.every(p=>p.message.includes(job.id)&&p.message.includes(job.title)))
  hold.resolve({value:'fixture'});await first
  assert.equal(vm.jobs.value[0].status,'approved')
  assert.deepEqual(posts.slice(count),Array(2).fill(`/api/jobs/${job.id}/start`))
  cleanup()
  assert(streams.every(stream => stream.closed))
  assert.deepEqual(failures, [])
  console.log('Vue setup: keyless review and controls, start credential scope, stale binding, wrong key and duplicate click OK')
}
test().catch(error => { console.error(error); process.exitCode = 1 })
