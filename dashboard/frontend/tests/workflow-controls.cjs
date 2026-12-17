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
compileScript(descriptor, { id: 'fixture', inlineTemplate: true })
const diagnostics = {}
const helper = fs.readFileSync(path.join(__dirname, '../src/utils/jobFailure.ts'), 'utf8')
new Function('exports', ts.transpileModule(helper, { compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022
} }).outputText)(diagnostics)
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
let currentJob = job, rejected = false
const data = { thread: 'test-thread', nodes: [], events: [], checkpoints: [], completed: 1, total: 2 }
const imports = {
  '../utils/jobFailure': diagnostics,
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
  if (rejected) return {ok:false, status:409, json:async () => ({detail:'do-not-display /private/file'})}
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
function checkFailures(vm) {
  const issues = [
    { task: 'T005', file: 'backend/.env.example', reason: 'unsafe_path' },
    { task: 'T005', file: 'backend/config.env.example', reason: 'unsafe_template' },
    { task: 'T006', file: 'frontend/说明.md', reason: 'modified' }
  ]
  const failed = { ...job, status:'failed', plan: {design_review:{enabled:true}},
    error:'交付文件缺失或变更；请查看受影响任务，未自动覆盖',
    result: { status:'integrity_failed', issues, affected_tasks:['T005','T006','T007','T007','T008'] } }
  vm.detail.value = failed
  const summary = vm.failure.value.integrity
  assert.deepEqual([summary.count,summary.direct,summary.total],[3,2,4])
  assert.deepEqual(summary.rows.map(x=>x.task),['T005','T005','T006'])
  assert.deepEqual(summary.rows.map(x=>x.file),issues.map(x=>x.file))
  assert.match(summary.rows[0].reason,/路径.*安全/)
  assert.match(summary.rows[1].reason,/只允许 KEY= 空值/)
  assert.doesNotMatch(JSON.stringify(vm.failure.value),/缺失或变更|unsafe_path|T007/)
  const report = result => diagnostics.jobFailure({...failed,result:{status:'integrity_failed',...result}}).integrity
  for (const [reason,label] of Object.entries({missing:'缺失',modified:'变更',legacy_no_hash:'校验值',
    unowned_file:'归属',invalid_result:'任务结果',oversized:'超过',empty:'为空',unreadable:'无法读取'})) {
    const issue = report({issues:[{task:'T1', reason}]}).rows[0]
    assert(issue.reason.includes(label)); assert.equal(issue.file,'未提供文件路径')
  }
  for (const file of ['/private/fixture', '../fixture', 'a/../fixture', 'a/./fixture', 'a//fixture',
    'C:/private/fixture', 'C:\\private\\fixture', '\\\\server\\fixture', 'file:///fixture', '~/fixture',
    'a/%2e%2e/fixture', 'a/\u202efixture', 'a/fixture\n', 'a/fixture\0', 'a/fixture=bad', 'a/<fixture>',
    'fixture'.repeat(200), {fixture:true}, ['fixture'], false]) {
    const {rows, direct, total} = report({issues:[{task:'<fixture>', reason:'__proto__', file}],affected_tasks:[file, null]})
    assert.equal(rows[0].file,'路径已隐藏'); assert.equal(rows[0].task,'任务编号不可用')
    assert.match(rows[0].reason,/未识别/); assert.equal(direct,null); assert.equal(total,null)
    assert(!JSON.stringify(rows).includes('fixture'))
  }
  for (const bad of [null, [], false, {}, 'fixture']) {
    const data = report({issues:bad,affected_tasks:bad})
    assert.deepEqual([data.count,data.direct,data.total],[null,null,null]);assert.deepEqual(data.rows,[])
  }
  assert.equal(report({issues,affected_tasks:['T005']}).total,null)
  assert.equal(report({issues,affected_tasks:['T005','T006','../T007']}).total,null)
  const huge = report({issues:Array(2500).fill(issues[0]),affected_tasks:Array(2500).fill('T005')})
  assert(huge.truncated); assert.equal(huge.count,2500); assert.equal(huge.rows.length,100)
  assert.equal(huge.direct,null);assert.equal(huge.total,null)
  const malformed = report({issues:[null, 'fixture', {task:['fixture'],file:'<fixture>',reason:{fixture:true}}]})
  assert.equal(malformed.rows.length,3);assert(!JSON.stringify(malformed).includes('fixture'))
  for (const status of ['awaiting_design','awaiting_start','developing','completed','cancelled']) {
    assert.equal(diagnostics.jobFailure({...failed,status}),null)
  }
  const plan = { ...job,status:'failed',plan:null,result:null }
  for (const error of ['Codex · 已达到本地规划时限，未取得完整方案，未自动重试',
    'Codex · 规划输出超过本地安全上限，未保存不完整方案',
    'OpenRouter · HTTP 429 · 请求被限流，请稍后再试','模型请求超时，请检查网络或服务状态']) {
    const why = diagnostics.jobFailure({...plan,error})
    assert.equal(why.title,'规划失败'); assert.equal(why.message,error); assert(!why.integrity)
  }
  for (const error of ['Codex · 模型请求超时 /private/fixture', 'HTTP 401 · <fixture>', 'fixture'.repeat(5000),
    null, ['fixture'], { message: 'fixture' }]) {
    const why = diagnostics.jobFailure({...plan,error})
    assert.match(why.message,/本地运行记录/);assert(!JSON.stringify(why).includes('fixture'))
  }
  const advice = '。请检查目录、保留文件名与敏感配置；配置示例只允许 .env.example 空值模板。'
  const planningMessage = error => diagnostics.jobFailure({...plan,error}).message
  for (const name of ['交付路径不允许','交付路径冲突']) {
    for (const path of ['', '（backend/.env.local）', '（frontend/web/assets/图标.svg）', '（tests/test.py）',
      '（design/.env）','（frontend/admin/CON）','（frontend/app/pubspec.yaml）','（frontend/h5/README.md）']) {
      const error = `任务 A_1-3：${name}${path}${advice}`
      assert.equal(planningMessage(error), error)
    }
  }
  const prefix = '任务 T1：交付路径不允许'
  for (const file of ['/private/fixture','C:/fixture','backend/../fixture','other/fixture','frontend/fixture',
    'backend/fixture=secret','backend/%2e%2e/fixture','backend/<fixture>','backend/'+'a'.repeat(153)]) {
    assert.match(planningMessage(`${prefix}（${file}）${advice}`), /没有可安全显示/)
  }
  for (const error of [`${prefix}${advice}fixture`, `${prefix}${advice}\n`, `${prefix}（）${advice}`,
    `fixture${prefix}${advice}`, `任务 ../fixture：交付路径冲突${advice}`, `${prefix}（backend/.env.local）`]) {
    assert.match(planningMessage(error), /没有可安全显示/)
  }
  const template = '配置模板 .env.example 只允许 KEY= 空值声明，禁止真实值、注释或链接'
  assert.equal(planningMessage(template),template)
  const generated = '配置模板 .env.example 必须逐行使用 KEY= 空值声明，不得包含值、注释或重复项'
  assert.deepEqual(vm.nodeIssues({nodes:[{id:'T1',issue:{message:generated}}]}), [`T1 · ${generated}`])
  assert.equal(diagnostics.publicFailure(generated + ' /private/fixture'), '')
  const environment = blockers => diagnostics.jobFailure({...failed,error:'fixture',result:{
    status:'environment_unavailable',acceptance:{blockers,stacks:['rust','fixture']}}})
  const blocked = environment({nodejs:'/private/fixture',flutter:['fixture'],java_gradle:{error:'fixture'},fixture:'leak'})
  assert.match(blocked.message,/Node\.js、Gradle、Flutter Web/)
  assert.doesNotMatch(JSON.stringify(blocked),/fixture|private|leak|Rust/)
  assert.equal(blocked.integrity,null)
  for (const bad of [null,'nodejs',['nodejs'],{unknown:'nodejs'},Object.create({nodejs:'fixture'})]) {
    assert.match(environment(bad).message,/离线依赖未就绪/)
    assert.doesNotMatch(environment(bad).message,/Node|Rust|fixture/)
  }
  assert.match(diagnostics.jobFailure({...plan,failure_kind:'planning_output_limit'}).message,/安全上限/)
  assert.match(diagnostics.jobFailure({...plan,error:'执行失败: ValueError，请检查本地运行记录'}).message,/ValueError/)
  assert.match(diagnostics.jobFailure({...plan,result:{status:'quality_failed'}}).message,/质量验收/)
  assert.deepEqual(vm.nodeIssues({nodes:'fixture'}),[])
  assert.doesNotMatch(vm.nodeIssues({nodes:[null,{id:'/fixture',issue:{message:'fixture',line:'fixture',column:1}}]}).join(''),/fixture/)
  vm.detail.value = null; assert.equal(vm.failure.value,null)
  assert.equal(posts.length,0); assert.equal(prompts.length,0); assert.equal(confirmations.length,0)
}
async function test() {
  const vm = compiled.default.setup({}, { expose() {}, emit: (...args) => emitted.push(args) })
  checkFailures(vm)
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
  rejected = true
  await vm.action({...job,status:'failed'},'retry')
  assert.equal(failures.length,1); assert.doesNotMatch(failures[0],/do-not-display|private/)
  failures.length=0
  cleanup()
  assert(streams.every(stream => stream.closed))
  assert.deepEqual(failures, [])
  console.log('Vue setup: safe integrity/plan failures, credential-free review and controls, start credential scope, stale binding, wrong key and duplicate click OK')
}
test().catch(error => { console.error(error); process.exitCode = 1 })
