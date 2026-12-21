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
function helper(name, imports = {}) {
  const source = fs.readFileSync(path.join(__dirname, `../src/utils/${name}.ts`), 'utf8')
  const exports = {}
  new Function('exports', 'require', ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022
  } }).outputText)(exports, key => { assert(Object.hasOwn(imports, key), key); return imports[key] })
  return exports
}
const diagnostics = helper('jobFailure')
const waits = helper('modelWait', { './jobFailure': diagnostics })
const stages = helper('executionStages', { './jobFailure': diagnostics })
const planning = helper('planAcceptance', { './jobFailure': diagnostics, './workflow': helper('workflow', { './modelWait': waits }) })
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
const startBodies = []
let expectedAuto = false
let getFixture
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
  '../utils/modelWait': waits,
  '../components/WaitTime.vue': { default: {} },
  '../utils/planAcceptance': planning,
  '../utils/executionStages': stages,
  '../components/ExecutionStages.vue': { default: {} },
  '../components/PlanAcceptance.vue': { default: {} }, // real SFC mounted in development-errors.test.mjs
  vue: { ...vue, onMounted: () => {}, onUnmounted: fn => { cleanup = fn } },
  'element-plus': {
    ElMessage: { error: e => failures.push(e), warning: e => warnings.push(e), success() {} },
    ElMessageBox: { confirm: async message => { confirmations.push(message); return true }, prompt: async (message, title, options) => {
      const box = {cancelled:false, render:() => message({cancel:() => {box.cancelled=true}})}
      const content = box.render().children
      const input = () => box.render().children[1].children[0].props
      assert.equal(input().type,'checkbox'); assert.equal(input().checked,false)
      assert.match(content[1].children[1],/本次启动.*额度.*限流.*自动从断点恢复/)
      assert.match(content[2].children,/重发未完成.*消耗额度.*本次最多自动尝试 3 次.*时间未知.*逐步延长间隔.*暂停.*撤销授权/)
      prompts.push({message:content[0].children,title})
      assert.equal(options.inputType,'password');assert.equal(options.inputValue,'')
      return promptResult({box,input,toggle:checked => input().onChange({target:{checked}})})
    } }
  },
  'lucide-vue-next': {},
  '../services/monitorProjects': { rememberSubmitted() {}, useMonitorProjects: () => ({ selected, project: vue.ref() }) },
  '../services/api': { api: async url => getFixture ? getFixture(url) : url.endsWith('/workflow') ? { workflow: data } : { ...currentJob } }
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
    const body = JSON.parse(options.body)
    startBodies.push(body)
    assert.deepEqual(body, expectedAuto ? { updated_at:job.updated_at, auto_resume:true } : { updated_at:job.updated_at })
    if (key !== 'fixture') return { ok:false, status:401, json:async()=>({detail:key}) }
  }
  if (waits.isModelWait(currentJob.status)) {
    assert.match(url,/\/(resume|pause|cancel)$/); assert.equal(options.body,undefined)
    const status = url.endsWith('/resume') ? 'awaiting_start' : url.endsWith('/pause') ? 'paused' : 'cancelled'
    return {ok:true,json:async()=>({...job,status,result:null,auto_resume:false,resume_at:null})}
  }
  if (currentJob.status === 'stage_waiting') {
    assert.match(url,/\/(resume|cancel)$/); assert.equal(options.body,undefined)
    return {ok:true,json:async()=>({...job,status:url.endsWith('/resume') ? 'awaiting_start' : 'cancelled',result:null})}
  }
  if (url.endsWith('/retry') && currentJob.result?.status === 'planning_incomplete' && currentJob.plan === null) {
    return { ok: true, json: async () => ({ ...currentJob, status: 'queued', result: null, error: null }) }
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
async function checkPlanning(vm) {
  const { planAcceptance, blocksApproval, detailJson } = planning
  const summary = { ...job, status:'awaiting_approval' }
  const review = { version:1, status:'ready', attempts:1, requirements:3, mapped:3, cases:2,
    service:false, browsers:0, issues:[] }
  const issue = { code:'owner', message:'实现文件的责任任务与场景所列开发任务不一致。',
    tasks:['T01','T02'], requirements:['R01-R03'], cases:['AC01'] }
  const blocked = { ...review, status:'blocked', attempts:2, mapped:1, issues:[issue] }
  const example = { id:'AC01', name:'新增/修改', requirements:['R01-R03'], test_file:'tests/合同.test.js',
    test_method:'cart: save item', expected:'显示已保存的条目', internal:'PRIVATE_FIXTURE' }
  const plan = { acceptance:{review, keep:true}, acceptance_plan:{cases:[example], case_count:1}, tasks:[] }
  const ready = { ...summary, plan, result:{review:blocked} }
  const stopped = { ...summary, plan:{acceptance:{review:blocked}, design_review:{enabled:true}}, result:{review} }
  const route = { kind:'planning', role:'manager', task_id:null, case_ids:['AC01'],
    reason:'请项目经理修正验收规划，未生成可审批的开发方案。', automatic:false }
  const failed = { ...summary, status:'failed', plan:null, error:'PRIVATE_FIXTURE',
    result:{status:'planning_incomplete',review:blocked,routing:route} }
  assert.equal(planAcceptance({ ...summary, plan:{tasks:[]} }),null)
  assert.equal(blocksApproval({ ...summary, plan:{acceptance:{}} }),false)
  assert.equal(planAcceptance({ ...summary, plan:{acceptance_plan:plan.acceptance_plan} }).review,null)
  const before = structuredClone(ready)
  const presentation = planAcceptance(ready)
  assert.equal(presentation.review.state,'ready'); assert.equal(blocksApproval(ready),false)
  assert.deepEqual([presentation.review.service,presentation.review.browsers],[false,0])
  assert.deepEqual(presentation.cases,[{id:'AC01',name:'新增/修改',requirements:'R01-R03',
    action:'',developers:'',testers:'',file:example.test_file,method:example.test_method,expected:example.expected}])
  assert.deepEqual(JSON.parse(detailJson(plan,'plan')), {acceptance:{keep:true}, acceptance_plan:{case_count:1}, tasks:[]})
  assert.deepEqual(JSON.parse(detailJson(failed.result,'result')), {status:'planning_incomplete'})
  assert.deepEqual(ready,before)
  assert.equal(blocksApproval(stopped),true)
  assert.equal(blocksApproval(failed),true)
  assert.equal(planAcceptance(stopped).review.state,'blocked')
  assert.deepEqual(planAcceptance(failed).review.issues,[{message:issue.message,requirements:'R01-R03',tasks:'T01、T02',cases:'AC01'}])
  for (const value of [false, [], 'ready', {...review,version:2}, {...review,attempts:3}, {...review,issues:[issue]},
    {...review,mapped:4}, {...review,mapped:1}, {...review,cases:0}, {...review,cases:-1}, {...review,service:'true'}, {...review,browsers:null}]) {
    const malformed = {plan:{acceptance:{review:value}}, result:{review}}
    assert.equal(planAcceptance(malformed).review.state,'unknown'); assert(blocksApproval(malformed))
  }
  assert(blocksApproval({plan:{acceptance_policy:'source-v1'}}))
  assert(blocksApproval({plan:{acceptance_policy:'source-v1'}, result:{review}}))
  assert(blocksApproval({...ready,plan:{...plan,acceptance_policy:'source-v1'}})) // case_count != review.cases
  const strict = {...plan, acceptance_policy:'source-v1', acceptance:{review:{...review,sources:[{id:'R01',line:3,part:1}]}},
    acceptance_plan:{case_count:2,cases:[{...example,action:'填写后提交',development_tasks:['T01'],test_tasks:['T02']},{id:'AC02'}]}}
  assert(!blocksApproval({plan:strict}))
  assert.deepEqual(planAcceptance({plan:strict}).review.sources,['R01 · 第 3 行第 1 段'])
  assert.equal(planAcceptance({plan:strict}).cases[0].action,'填写后提交')
  assert.equal(planAcceptance({plan:strict}).cases[0].developers,'T01')
  assert.equal(planAcceptance({plan:strict}).cases[0].testers,'T02')
  assert.equal(planAcceptance({result:{review:{...blocked,attempts:0}}}).review.attempts,null)
  for (const [kind,role,name] of [['planning','manager','项目经理'], ['source','frontend_web','Web前端'],
    ['source','backend','后端开发'], ['test','tester','测试工程师'], ['evidence','reviewer','审查员'],
    ['environment','operator','运维人员'], ['manual','manual','人工处理']]) {
    const routing = { ...route, kind, role, task_id:'T42', automatic:kind === 'source' }
    const item = planAcceptance({result:{routing}}).routing
    assert.equal(item.role,name); assert.equal(item.task,'T42'); assert.equal(item.cases,'AC01')
    assert.equal(item.mode,routing.automatic ? '可自动处理' : '需人工介入')
  }
  assert.equal(planAcceptance({result:{routing:{...route,kind:'manual',role:'manual',reason:'验收已通过，无需修复。'}}}),null)
  const unsafe = ['请检查 /private/PRIVATE_FIXTURE', '请检查 C:\\PRIVATE_FIXTURE', '请检查 token=PRIVATE_FIXTURE',
    '请检查 <img src=PRIVATE_FIXTURE>', '跳转 https://PRIVATE_FIXTURE', '请检查 \u202ePRIVATE_FIXTURE',
    '请检查 Bearer PRIVATE_FIXTURE', '请检查 '+ 'PRIVATE_FIXTURE'.repeat(1024), {raw:'PRIVATE_FIXTURE'}]
  for (const value of unsafe) {
    const bad = { ...blocked, issues:[{code:value,message:value,requirements:[value],tasks:[value],cases:[value]},null] }
    const input = { plan:{acceptance:{review:bad},acceptance_plan:{cases:[null,
      {id:value,name:value,expected:value,test_file:value,test_method:value,requirements:[value]}]}},
      result:{routing:{...route,task_id:value,case_ids:[value],reason:value}} }
    assert.doesNotMatch(JSON.stringify(planAcceptance(input)), /PRIVATE_FIXTURE/)
    assert.doesNotMatch(detailJson(input.plan,'plan') + detailJson(input.result,'result'), /PRIVATE_FIXTURE/)
  }
  const unknown = planAcceptance({result:{routing:{...route,kind:'__proto__',role:'toString',reason:'隐藏 PRIVATE_FIXTURE'}}})
  assert.equal(unknown.routing.role,'处理人待确认'); assert.doesNotMatch(JSON.stringify(unknown),/PRIVATE_FIXTURE/)
  const many = planAcceptance({result:{review:{...blocked,issues:Array(100).fill(issue)}},plan:{acceptance_plan:{
    cases:Array(300).fill({...example,expected:'长'.repeat(800),name:'名'.repeat(400),requirements:Array(100).fill('R01')})}}})
  assert.deepEqual([many.review.issues.length,many.review.omitted,many.cases.length,many.omitted],[24,76,256,44])
  assert.equal(many.cases[0].name.length,101); assert.equal(many.cases[0].expected.length,321)
  assert.equal(many.cases[0].requirements.split('、').length,24)

  const initial = [posts.length,confirmations.length,prompts.length]
  vm.jobs.value = [summary]; vm.detail.value = null
  for (const plan of [stopped, {...summary,result:{review:blocked}}, {...summary,plan:{acceptance:{review:{}}}}]) {
    await vm.action(plan,'approve') // neither bypassing the button nor passing a partial row may approve
    assert.match(warnings.at(-1),/不能审批/)
  }
  for (currentJob of [stopped, {...summary,plan:{},result:{review:blocked}}, failed, {...summary,plan:null}]) {
    await vm.action(summary,'approve') // fetched review includes the result-only failure case
  }
  vm.detail.value = stopped; currentJob = ready
  assert(vm.approvalBlocked(summary)); await vm.action(ready,'approve')
  vm.detail.value = null; vm.jobs.value = [stopped]; await vm.action(ready,'approve')
  assert.deepEqual([posts.length,confirmations.length,prompts.length],initial)
  for (const update of [() => { vm.jobs.value = [stopped] }, () => { vm.detail.value = stopped },
    () => { vm.jobs.value = [{...summary,updated_at:'new'}] }, () => { vm.detail.value = failed }]) {
    vm.jobs.value = [summary]; vm.detail.value = ready
    const confirms = confirmations.length
    const pending = vm.action(ready,'approve')
    assert.equal(confirmations.length,confirms + 1)
    update(); await pending
    assert.equal(posts.length,initial[0], 'a poll changed the review during confirmation')
  }
  vm.jobs.value = [summary]; vm.detail.value = {...stopped,id:'unrelated'}
  assert(!vm.approvalBlocked(summary)); await vm.action(summary,'approve')
  assert.match(confirmations.at(-1),/不会自动开工/)
  assert.equal(vm.jobs.value[0].status,'awaiting_start')
  currentJob = failed; vm.jobs.value = [failed]; vm.detail.value = failed
  assert.equal(vm.acceptance.value.review.attempts,2); assert.equal(vm.acceptance.value.routing.role,'项目经理')
  assert.match(vm.failure.value.message,/手动重试/); assert.equal(vm.failure.value.title,'验收规划不完整')
  await vm.action(failed,'retry'); assert.match(confirmations.at(-1),/确认重试/)
  assert.equal(vm.jobs.value[0].status,'queued'); assert.equal(vm.acceptance.value,null)
  assert.equal(prompts.length,initial[2]); assert.deepEqual(posts.slice(initial[0]),['approve','retry'].map(op=>`/api/jobs/${job.id}/${op}`))
}
async function checkStages(vm) {
  const { executionStages } = stages
  const file = path.join(__dirname,'../src/components/ExecutionStages.vue')
  const panel = parse(fs.readFileSync(file,'utf8'), {filename:file})
  assert.deepEqual(panel.errors,[])
  const component = compileScript(panel.descriptor,{id:'stage-fixture',inlineTemplate:true})
  const compiled = {}
  new Function('exports','require',ts.transpileModule(component.content, {compilerOptions:{
    module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022
  }}).outputText)(compiled, key => {assert.equal(key,'vue');return vue})
  const render = view => require('vue/server-renderer').renderToString(vue.h(compiled.default,{view}))
  const preview = {groups:[{id:'app',tasks:['P01','P02'],done:['P01'],waiting:['P02']}],
    blockers:['native'],check:{status:'passed',builds:99,tests:99}}
  const actual = {groups:[
    {id:'base',tasks:['T1','T2'],done:['T1','T2'],waiting:[]},
    {id:'mini_program',tasks:['T3'],done:[],waiting:['T3']},
    {id:'app',tasks:['T4'],done:['T4'],waiting:[]},
    {id:'integration',tasks:['T5'],done:[],waiting:['T5']}
  ],blockers:['mini_program','device','device'],check:{status:'passed',builds:1,tests:2}}
  const waiting = {...job,status:'stage_waiting',stage_preview:preview,result:{status:'stage_waiting',success:false,stages:actual}}
  const original = structuredClone(waiting)
  assert.equal(executionStages(job),null); assert.equal(executionStages({stage_preview:null,result:{stages:null}}),null)
  assert.equal(executionStages({stage_preview:{groups:[],blockers:[]}}),null)
  assert.equal(executionStages({result:{stages:{check:actual.check}}}),null)
  const duplicate = executionStages({result:{stages:{...actual,groups:[actual.groups[0],{...actual.groups[0],id:'app'}]}}})
  assert(duplicate.incomplete); assert.equal(duplicate.groups.length,1); assert.equal(duplicate.check.label,'记录待核对')
  const projection = executionStages({...job,stage_preview:preview})
  assert(projection.preview && !projection.actual); assert.equal(projection.groups[0].done,null)
  assert.equal(projection.check,null); assert.equal(projection.groups[0].waiting,1)
  const previewHtml = await render(projection)
  assert.match(previewHtml,/阶段预估[\s\S]*不是执行结果[\s\S]*原生应用[\s\S]*P01/)
  assert.doesNotMatch(previewHtml,/已完成|阶段验证：|通过|99/)
  const view = executionStages(waiting)
  assert(view.waiting && view.actual && !view.preview && !view.incomplete)
  assert.deepEqual(view.groups.map(g=>[g.id,g.done,g.waiting]),[['base',2,0],['mini_program',0,1],['app',1,0],['integration',0,1]])
  assert.deepEqual(view.blockers,['微信小程序','设备集成测试'])
  assert.equal(view.check.tests,2); assert.equal(view.check.label,'通过')
  assert.doesNotMatch(JSON.stringify(view),/P01|P02|原生应用|99/)
  const html = await render(view)
  assert.match(html,/实际执行记录[\s\S]*单独授权启动[\s\S]*阶段验证：通过[\s\S]*不能替代全部验收/)
  assert.doesNotMatch(html,/<button|<input|P01|99/)
  assert.deepEqual(JSON.parse(planning.detailJson(waiting.result,'result')),{status:'stage_waiting',success:false})
  assert.deepEqual(waiting,original)
  for (const [status,label] of Object.entries({passed:'通过',failed:'未通过',environment_unavailable:'环境未就绪',
      verification_incomplete:'验证证据不足',not_run:'未执行'})) {
    const data = executionStages({result:{stages:{...actual,check:{status,builds:1,tests:3}}}})
    assert.equal(data.check.label,label); assert.equal(data.check.builds,1)
  }
  for (const [builds,tests] of [[0,1],[1,0],[0,0]]) {
    const data = executionStages({result:{stages:{...actual,check:{status:'passed',builds,tests}}}})
    assert.equal(data.check.label,'记录待核对')
    assert.doesNotMatch(await render(data),/阶段验证：通过/)
  }
  const hidden = '<img src=x onerror=RAW_STAGE>'
  const bad = executionStages({...waiting,result:{stages:{groups:[
    {id:'__proto__',tasks:[hidden]}, {id:'base',tasks:['T1'],done:['T1'],waiting:['T1']},
    {id:'app',tasks:['T2'],done:['OTHER'],waiting:[hidden]}, {id:'integration',tasks:Array(101).fill('HUGE')}],
    blockers:[hidden,'constructor','native'],check:{status:'passed',builds:-1,tests:'3',detail:hidden}}}})
  assert(bad.incomplete); assert.equal(bad.groups.length,2); assert.deepEqual(bad.blockers,['原生应用'])
  assert(bad.groups.every(g=>g.done === null && g.waiting === null))
  assert.deepEqual(bad.check,{label:'记录待核对',builds:null,tests:null})
  assert.doesNotMatch(await render(bad),/RAW_STAGE|HUGE|OTHER|P01|constructor|阶段验证：通过/)
  for (const invalid of [false,'RAW_STAGE',[],{groups:[null],blockers:'RAW_STAGE'}]) {
    const safe = executionStages({...waiting,result:{stages:invalid}})
    assert(safe.incomplete && safe.waiting); assert.doesNotMatch(JSON.stringify(safe),/RAW_STAGE|P01/)
  }
  const graph = helper('planGraph',{'../services/monitorProjects':{},'./modelWait':waits})
  const stale = [{id:'T1',status:'completed'},{id:'T2',status:'running',elapsed_ms:600,wait_ms:5}]
  const rows = graph.mergedTasks('stage_waiting',null,stale,true)
  assert.deepEqual(rows.map(row=>row.status),['completed','stage_waiting']); assert.equal(rows[1].elapsed_ms,undefined)
  assert.equal(stale[1].status,'running')
  const start = posts.length, asks = prompts.length, confirms = confirmations.length
  currentJob = {...job,stage_preview:preview}; vm.jobs.value = [currentJob]; await vm.openDetail(currentJob)
  const feed = streams.at(-1), connections = streams.length
  assert(vm.stages.value.preview); assert(!feed.closed)
  feed.update({status:'stage_waiting',workflow:data})
  assert(feed.closed); assert.equal(vm.streamState.value,'最近记录'); assert.equal(vm.jobs.value[0].status,'stage_waiting')
  feed.update({status:'developing',workflow:null}); assert.equal(vm.detail.value.status,'stage_waiting')
  currentJob = waiting; vm.jobs.value = [waiting]; await vm.openDetail(waiting)
  assert(vm.stages.value.actual); assert.equal(vm.failure.value,null); assert.equal(streams.length,connections)
  assert.equal(vm.states.stage_waiting,'等待阶段环境'); assert(vm.settled.includes('stage_waiting'))
  assert(vm.mayResume.includes('stage_waiting') && vm.mayCancel.includes('stage_waiting') && !vm.mayPause.includes('stage_waiting'))
  for (const name of ['pause','approve','retry','start']) await vm.action(waiting,name)
  await vm.startDevelopment(waiting)
  assert.equal(posts.length,start); assert.equal(confirmations.length,confirms); assert.equal(prompts.length,asks)
  const held = vm.action(waiting,'resume'); vm.jobs.value = [{...waiting,status:'cancelled'}]; await held
  assert.equal(posts.length,start)
  vm.jobs.value = [{...waiting}]
  const staleResume = vm.action(vm.jobs.value[0],'resume')
  vm.jobs.value[0].updated_at = 'new'; await staleResume; assert.equal(posts.length,start)
  vm.jobs.value = [waiting]; await vm.action(waiting,'resume')
  assert.match(confirmations.at(-1),/待启动开发.*授权启动/)
  assert.equal(vm.detail.value.status,'awaiting_start'); assert.equal(vm.stages.value,null)
  vm.jobs.value = [waiting]; await vm.openDetail(waiting); await vm.action(waiting,'cancel')
  assert.equal(vm.detail.value.status,'cancelled'); assert.equal(vm.stages.value,null)
  assert.equal(prompts.length,asks); assert.equal(streams.length,connections)
  assert.deepEqual(posts.slice(start),['resume','cancel'].map(name=>`/api/jobs/${job.id}/${name}`))
}
async function checkWaits(vm) {
  const { modelWait, unixSecond, countdown } = waits
  const wake = 1893456000, retry = wake - 60
  const wait = {reason:'quota',provider:'codex',retry_at:retry,task_id:'T001'}
  const quota = {...job,status:'quota_waiting',auto_resume:true,resume_at:wake,
    result:{status:'quota_waiting',success:false,wait}}
  const rate = {...job,status:'rate_waiting',result:{wait:{reason:'rate',provider:'openrouter',retry_at:null,task_id:null}}}
  const original = structuredClone(quota)
  assert.equal(modelWait(job),null); assert.equal(modelWait({...quota,status:'completed'}),null)
  assert.equal(modelWait(null),null); assert.equal(modelWait({status:'__proto__'}),null)
  assert.deepEqual(modelWait(quota),{label:'等待额度重置',provider:'Codex',task:'T001',reference:'预计额度重置',
    retryAt:retry,auto:true,resumeAt:wake})
  assert.deepEqual(modelWait(rate),{label:'等待限流解除',provider:'OpenRouter',task:null,reference:'建议重试时间',
    retryAt:null,auto:false,resumeAt:null})
  assert.equal(modelWait({...rate,resume_at:wake}).resumeAt,null)
  assert.equal(modelWait({...quota,auto_resume:false}).resumeAt,null)
  for (const bad of ['true',1,[],{},null]) {
    const view = modelWait({...quota,auto_resume:bad}); assert.equal(view.auto,null); assert.equal(view.resumeAt,null)
  }
  assert.equal(unixSecond(0),0); assert.equal(unixSecond(253402300799),253402300799)
  for (const bad of [undefined,null,'',String(wake),false,true,[],{},-1,1.1,NaN,Infinity,253402300800,wake*1000,Number.MAX_SAFE_INTEGER]) {
    const view = modelWait({...quota,resume_at:bad,result:{wait:{...wait,retry_at:bad}}})
    assert.equal(view.retryAt,null); assert.equal(view.resumeAt,null)
  }
  for (const bad of [undefined,[],null,'RAW_FIXTURE',{wait:{...wait,reason:'rate'}},{status:'completed',wait},
      {wait:{reason:'quota',provider:'<img src=RAW_FIXTURE>',task_id:'../RAW_FIXTURE',retry_at:'RAW_FIXTURE'}}]) {
    const view = modelWait({...quota,result:bad})
    assert.equal(view.provider,'未知'); assert.equal(view.task,null); assert.equal(view.retryAt,null)
    assert.doesNotMatch(JSON.stringify(view),/RAW_FIXTURE/)
  }
  assert.equal(countdown(86400 + 3661),'1 天 01:01:01'); assert.equal(countdown(3),'00:00:03')
  assert.deepEqual(JSON.parse(planning.detailJson(quota.result,'result')),{success:false,status:'quota_waiting'})
  assert.deepEqual(quota,original)
  const file = path.join(__dirname,'../src/components/WaitTime.vue')
  const panel = parse(fs.readFileSync(file,'utf8'),{filename:file}); assert.deepEqual(panel.errors,[])
  const component = compileScript(panel.descriptor,{id:'wait-fixture',inlineTemplate:true}), exports = {}
  new Function('exports','require',ts.transpileModule(component.content,{compilerOptions:{
    module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022
  }}).outputText)(exports,key => {assert(key === 'vue' || key === '../utils/modelWait');return key === 'vue' ? vue : waits})
  const render = (at,attempt=false) => require('vue/server-renderer').renderToString(vue.h(exports.default,{at,label:'参考',attempt}))
  assert.match(await render(null),/时间未知/); assert.match(await render(0),/已到参考时间，恢复情况待确认/)
  assert.match(await render(1,true),/已到计划时间，等待服务端更新/)
  assert.match(await render(Math.floor(Date.now()/1000)+80),/还剩 00:01:/)
  assert.doesNotMatch(await render(wake*1000),/Invalid|NaN|还剩|已恢复/)
  const graph = helper('planGraph',{'../services/monitorProjects':{},'./modelWait':waits})
  const start = posts.length, asks = prompts.length
  const newest = {...quota,updated_at:'2026-01-01T00:00:00.000990+08:00'}
  const older = {...job,updated_at:'2026-01-01T00:00:00.000432+08:00'}
  currentJob = newest; vm.jobs.value = [{...newest}]; await vm.openDetail(newest)
  currentJob = older; await vm.readDetail(job.id)
  assert.equal(vm.applyUpdate(older),false); assert.equal(vm.detail.value.updated_at,newest.updated_at)
  assert.equal(vm.jobs.value[0].status,'quota_waiting'); assert.equal(vm.waiting.value.resumeAt,wake)
  for (const record of [quota,rate]) {
    const { status } = record
    assert(vm.mayPause.includes(status) && vm.mayResume.includes(status) && vm.mayCancel.includes(status) && vm.settled.includes(status))
    assert.equal(vm.states[status],modelWait(record).label)
    const graphRows = graph.mergedTasks(status,null,[{id:'T1',status:'running',elapsed_ms:20},{id:'T2',status:'completed'}],true)
    assert.deepEqual(graphRows.map(row=>row.status),[status,'completed']); assert.equal(graphRows[0].elapsed_ms,undefined)
    currentJob = {...job,result:quota.result,auto_resume:true,resume_at:wake}
    vm.jobs.value = [{...job}]; await vm.openDetail(currentJob)
    const stream = streams.at(-1), total = streams.length
    const delayed = Promise.withResolvers()
    getFixture = () => delayed.promise
    const old = vm.readDetail(job.id)
    stream.update({status,workflow:data}); assert(stream.closed)
    assert.equal(vm.detail.value.result,null); assert(vm.syncingWait.value); assert.equal(vm.waiting.value.resumeAt,null)
    delayed.resolve({...job}); await old
    assert.equal(vm.detail.value.status,status); assert.equal(vm.jobs.value[0].status,status)
    stream.update({status:'developing',workflow:null}); assert.equal(vm.detail.value.status,status)
    const pending = Promise.withResolvers()
    getFixture = () => pending.promise
    const obsolete = vm.readDetail(job.id)
    getFixture = null; currentJob = record; await vm.readDetail(job.id)
    pending.resolve({...job}); await obsolete
    assert(!vm.syncingWait.value); assert.equal(vm.failure.value,null); assert.deepEqual(vm.waiting.value,modelWait(record))
    assert.equal(streams.length,total); assert.equal(vm.streamState.value,'最近记录')
    const confirms = confirmations.length, before = posts.length
    for (const op of ['approve','retry','start']) await vm.action(record,op)
    await vm.startDevelopment(record); assert.equal(confirmations.length,confirms); assert.equal(posts.length,before)
    const stale = vm.action(record,'resume'); vm.jobs.value = [{...record,status:'approved'}]; await stale
    vm.jobs.value = [{...record}]
    const changed = vm.action(vm.jobs.value[0],'pause'); vm.jobs.value[0].updated_at='newer'; await changed
    vm.jobs.value = [record]
    const switchWait = vm.action(record,'cancel'); vm.detail.value = status === quota.status ? rate : quota; await switchWait
    assert.equal(posts.length,before)
    for (const [op,after] of [['pause','paused'],['cancel','cancelled'],['resume','awaiting_start']]) {
      vm.jobs.value = [record]; await vm.openDetail(record); await vm.action(record,op)
      if (op === 'pause') assert.match(confirmations.at(-1),/撤销.*自动恢复授权/)
      if (op === 'resume') assert.match(confirmations.at(-1),/待启动开发.*授权启动/)
      assert.equal(vm.detail.value.status,after); assert.equal(vm.waiting.value,null)
      assert.equal(vm.detail.value.auto_resume,false); assert.equal(streams.length,total)
    }
  }
  assert.deepEqual(posts.slice(start),Array(2).fill(['pause','cancel','resume']).flat().map(name=>`/api/jobs/${job.id}/${name}`))
  assert.equal(prompts.length,asks)
  currentJob = {...job,status:'awaiting_start',auto_resume:true}
  const ready = async () => { vm.jobs.value = [{...currentJob}]; await vm.openDetail(currentJob) }
  await ready()
  const before = posts.length
  promptResult = async ({toggle,input}) => { toggle(true); assert(input().checked); throw 'cancel' }
  await vm.startDevelopment(currentJob)
  let dismissed = false
  promptResult = async ({toggle,box,input}) => {
    toggle(true); selected.value = 'other'; dismissed = box.cancelled && !input().checked; return {value:'fixture'}
  }
  await vm.startDevelopment(currentJob); assert(dismissed); assert.equal(posts.length,before)
  await ready(); expectedAuto = true
  promptResult = async ({toggle}) => { toggle(true); return {value:'fixture'} }
  await vm.startDevelopment(currentJob); assert.equal(vm.jobs.value[0].status,'approved')
  await ready(); expectedAuto = false
  promptResult = async ({toggle}) => { toggle(true); toggle(false); return {value:'fixture'} }
  await vm.startDevelopment(currentJob)
  assert.deepEqual(startBodies.slice(-2),[{updated_at:job.updated_at,auto_resume:true},{updated_at:job.updated_at}])
  assert.deepEqual(posts.slice(before),Array(2).fill(`/api/jobs/${job.id}/start`))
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
    vm.jobs.value = [summary]; vm.detail.value = currentJob
    const before = posts.length
    await vm.action(currentJob, 'approve')
    assert.deepEqual(posts.slice(before), [`/api/jobs/${job.id}/approve`])
    assert.match(confirmations.at(-1), /确认此规划.*待启动开发.*不会自动开工/)
    assert.equal(vm.detail.value.status, 'awaiting_start')
  }
  currentJob = { ...summary, plan: { design_review: { enabled: true } } }
  vm.jobs.value = [summary]; vm.detail.value = currentJob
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
  rejected = false
  await checkPlanning(vm)
  await checkStages(vm)
  await checkWaits(vm)
  cleanup()
  assert(streams.every(stream => stream.closed))
  assert.deepEqual(failures, [])
  console.log('Vue setup: quota/rate waiting, distinct clocks, authorization reset, revoke/resume/cancel, stale reads, stage preview/records, stopped SSE and explicit resume, safe failures, bounded plan review, routing, approval gates and retry, credential-free controls, start credential scope, stale binding, wrong key and duplicate click OK')
}
test().catch(error => { console.error(error); process.exitCode = 1 })
