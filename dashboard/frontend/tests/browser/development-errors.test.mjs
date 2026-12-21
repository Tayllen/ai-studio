// Mount Development and its read-only panel with local Vue/Element Plus runtime assets.
// No Vite build, TCP listener, real jobs, API credentials or network fallback.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { chromium } from 'playwright-core'

const require = createRequire(import.meta.url)
const ts = require('typescript')
const { parse, compileScript, compileStyle } = require('vue/compiler-sfc')
const origin = 'https://development.invalid'
const read = path => readFile(new URL('../../' + path, import.meta.url), 'utf8')
const button = (scope, name) => scope.getByRole('button', {name, exact:true})

function moduleSource(source) {
  const code = ts.transpileModule(source, {compilerOptions:{module:ts.ModuleKind.CommonJS, target:ts.ScriptTarget.ES2022}}).outputText
  return `(() => { const exports = {}; ${code}\nreturn exports })()`
}

async function compileView(filename, id) {
  const {descriptor, errors} = parse(await read(filename), { filename })
  assert.deepEqual(errors, [])
  const component = compileScript(descriptor, {id, inlineTemplate:true})
  const style = compileStyle({source:descriptor.styles[0].content, scoped:true, filename, id})
  assert.deepEqual(style.errors, [])
  return { module: moduleSource(component.content), css: style.code, id }
}

async function assets() {
  const view = await compileView('src/views/Development.vue', 'data-v-development')
  const panel = await compileView('src/components/PlanAcceptance.vue', 'data-v-plan-acceptance')
  const stages = await compileView('src/components/ExecutionStages.vue', 'data-v-execution-stages')
  const clock = await compileView('src/components/WaitTime.vue', 'data-v-wait-time')
  const appStyle = parse(await read('src/App.vue')).descriptor.styles[0].content
  const init = `(() => {
    const active = Vue.ref('')
    const imports = {
      vue: Vue, 'element-plus': ElementPlus,
      'lucide-vue-next': { Plus:()=>null, Rocket:()=>null, ClipboardList:()=>null },
      '../services/monitorProjects': { useMonitorProjects: () => ({selected:active, project:Vue.ref()}),
        rememberSubmitted: () => { throw Error('unexpected submission') } }
    }
    const require = name => { if (!Object.hasOwn(imports,name)) throw Error('unexpected module'); return imports[name] }
    imports['../services/api'] = ${moduleSource(await read('src/services/api.ts'))}
    imports['../utils/jobFailure'] = imports['./jobFailure'] = ${moduleSource(await read('src/utils/jobFailure.ts'))}
    imports['../utils/modelWait'] = imports['./modelWait'] = ${moduleSource(await read('src/utils/modelWait.ts'))}
    imports['../components/WaitTime.vue'] = ${clock.module}
    imports['../components/WaitTime.vue'].default.__scopeId = '${clock.id}'
    imports['./workflow'] = ${moduleSource(await read('src/utils/workflow.ts'))}
    imports['../utils/planAcceptance'] = ${moduleSource(await read('src/utils/planAcceptance.ts'))}
    imports['../components/PlanAcceptance.vue'] = ${panel.module}
    imports['../components/PlanAcceptance.vue'].default.__scopeId = '${panel.id}'
    imports['../utils/executionStages'] = ${moduleSource(await read('src/utils/executionStages.ts'))}
    imports['../components/ExecutionStages.vue'] = ${stages.module}
    imports['../components/ExecutionStages.vue'].default.__scopeId = '${stages.id}'
    const component = ${view.module}.default
    component.__scopeId = '${view.id}'
    Vue.createApp(component).use(ElementPlus).mount('#app')
    window.selectFixture = id => {active.value = id}
  })()`
  return new Map([
    ['/', {contentType:'text/html; charset=utf-8',headers:{'Content-Security-Policy':"default-src 'self'; style-src 'self' 'unsafe-inline'; worker-src 'none'; img-src data:"},
      body:`<!doctype html><html lang="zh-CN" class="dark"><meta charset="utf-8"><link rel="stylesheet" href="/theme.css">
        <main id="app" class="main"></main><script src="/vue.js"></script><script src="/element.js"></script><script src="/view.js"></script></html>`}],
    ['/vue.js',{contentType:'application/javascript',body:await read('node_modules/vue/dist/vue.runtime.global.prod.js')}],
    ['/element.js',{contentType:'application/javascript',body:await read('node_modules/element-plus/dist/index.full.min.js')}],
    ['/theme.css',{contentType:'text/css',body:[await read('node_modules/element-plus/dist/index.css'),
      await read('node_modules/element-plus/theme-chalk/dark/css-vars.css'),appStyle,view.css,panel.css,stages.css,clock.css].join('\n')}],
    ['/view.js',{contentType:'application/javascript',body:init}]
  ])
}

const title = ['合成样例甲','合成样例乙','合成样例丙','合成样例丁','合成样例戊','合成路径样例','合成环境样例','合成冲突样例']
const jobs = title.map((name,i) => ({id:`job_${String(i+1).padStart(16,'0')}`,title:name,
  status:i === 4 ? 'awaiting_start' : 'failed',created_at:'2026-01-01',updated_at:'2026-01-01'}))
const longText = '仅供离线测试的需求说明。'.repeat(800)
const hidden = 'RAW_FIXTURE_DO_NOT_SHOW'
const review = { design_review:{enabled:true} }
const planError = 'Codex · 已达到本地规划时限，未取得完整方案，未自动重试'
const advice = '。请检查目录、保留文件名与敏感配置；配置示例只允许 .env.example 空值模板。'
const pathError = '任务 T1：交付路径不允许（backend/.env.local）' + advice
const conflictError = '任务 T2：交付路径冲突' + advice
const details = [
  {plan:review,requirement:longText,error:'交付文件缺失或变更；请查看受影响任务，未自动覆盖',
    result:{status:'integrity_failed', internal:`/private/${hidden}`,issues:[
      {task:'T005',file:'backend/.env.example',reason:'unsafe_path'},
      {task:'T005',file:'backend/dev/.env.example',reason:'unsafe_template'},
      {task:'T006',file:'docs/说明.md',reason:'modified'}],affected_tasks:['T005','T006','T007','T008','T007']}},
  {plan:null,result:null,error:planError,requirement:longText},
  {plan:review,error:`/private/${hidden}`,result:{status:'integrity_failed',issues:[
    {task:'T010',file:`/private/${hidden}`,reason:`<script>${hidden}</script>`},
    {task:`<b>${hidden}</b>`,file:`C:\\private\\${hidden}`,reason:'missing'},
    {task:'T011',file:`../${hidden}`,reason:'unreadable'},null,
    {task: 'T012', file:'a'.repeat(8000),reason:{message:hidden}}
  ],affected_tasks:[{},'T010']}},
  {plan:review,error:`<img src=x onerror=${hidden}>`,result:{status:'generation_failed',error:hidden}},
  {plan:review,requirement:'合成需求',result:null,error:null},
  {plan:null,result:null,error:pathError,requirement:longText},
  {plan:review,error:`/private/${hidden}`,result:{status:'environment_unavailable',acceptance:{
    stacks:['rust'],blockers:{java_gradle:hidden,nodejs:`/private/${hidden}`,flutter:'<inject>',native:hidden,mini_program:hidden,device:hidden,[hidden]:true}}}},
  {plan:null,result:null,error:conflictError,requirement:longText}
]

async function mount(t, jobs, details, workflowFor) {
  const files = await assets(), errors = [], writes = []
  const browser = await chromium.launch({ headless:true, chromiumSandbox:true, timeout:15000 })
  t.after(() => browser.close())
  const context = await browser.newContext({offline:true,serviceWorkers:'block',reducedMotion:'reduce',viewport:{width:1360,height:900}})
  context.setDefaultTimeout(5000)
  const held = Promise.withResolvers(), release = Promise.withResolvers(), returned = Promise.withResolvers()
  let delay = false
  t.after(() => { release.resolve(); if (errors.length) t.diagnostic(JSON.stringify(errors)) })
  await context.routeWebSocket('**/*', async ws => { errors.push('unexpected socket'); await ws.close() })
  await context.route('**/*', async route => {
    const request = route.request(), u = new URL(request.url()), path = u.pathname
    const headers = await request.allHeaders()
    if (request.method() !== 'GET') writes.push(path)
    if (u.origin !== origin || u.search || request.method() !== 'GET' || request.postData() != null ||
        Object.keys(headers).some(k => /^(authorization|cookie|x-ai-studio-key)$/i.test(k))) {
      errors.push('blocked request'); return route.abort()
    }
    if (files.has(path)) return route.fulfill(files.get(path))
    if (path === '/api/jobs') return route.fulfill({json:{jobs}})
    for (const [index, job] of jobs.entries()) {
      if (path === `/api/jobs/${job.id}`) {
        const response = {json:{...job,...details[index]}}
        if (delay && index === 0) {
          delay = false; held.resolve(); await release.promise
          try { await route.fulfill(response) } finally { returned.resolve() }
          return
        }
        return route.fulfill(response)
      }
      if (path === `/api/jobs/${job.id}/workflow`) {
        return route.fulfill({json:{workflow:workflowFor(index)}})
      }
    }
    errors.push('unexpected route'); return route.abort()
  })
  const page = await context.newPage()
  page.on('pageerror', e => errors.push(e.name))
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text().slice(0,120)) })
  await page.goto(origin)
  const row = i => page.locator('.el-table__row').filter({hasText:jobs[i].title})
  const open = i => button(row(i),'详情').click()
  return {page,context,errors,writes,row,open,held,release,returned,holdFirst:()=>{delay=true}}
}

test('Development details: bounded failure before workflow, requirement and plan; no implicit actions', {timeout:40000}, async t => {
  const {page,context,errors,writes,row,open,held,release,returned,holdFirst} = await mount(t,jobs,details,
    index => [0,3].includes(index) ? {thread:'fixture',total:1,completed:0,status:'generation_failed',
      nodes:[{id:'T005',role:'backend',status:'failed',issue:{message:`/private/${hidden}`,line:3}}],events:[],checkpoints:[]} : null)
  const detail = page.locator('.job-detail'), failure = page.getByTestId('job-failure')
  const reason = page.getByTestId('failure-reason'), item = page.getByTestId('integrity-issue')
  const noRaw = async () => {
    assert.doesNotMatch(await detail.innerHTML(), /RAW_FIXTURE|private|文件缺失或变更|视觉方案确认流程|请前往设计中心确认|unsafe_path|unsafe_template|affected_tasks/)
    assert.equal(await detail.locator('.design-review').count(), 0)
  }
  await open(0); await item.first().waitFor(); await detail.locator('.workflow-panel').waitFor()
  await noRaw(); assert.equal(await item.count(),3)
  assert.deepEqual(await failure.locator('strong[data-count]').allTextContents(), ['3','2','4'])
  assert.match(await item.first().innerText(), /T005[\s\S]*backend\/\.env\.example[\s\S]*安全/)
  assert.match(await item.nth(1).innerText(), /只允许 KEY= 空值/)
  assert.doesNotMatch(await failure.innerText(), /T007|T008/)
  assert.equal(await detail.locator('pre').count(),2)
  assert(await failure.evaluate(el => [...document.querySelectorAll('.job-detail pre,.workflow-panel')]
    .every(other => el.compareDocumentPosition(other) & Node.DOCUMENT_POSITION_FOLLOWING)))
  for (const width of [1360,390]) {
    await page.setViewportSize({width,height:844})
    assert(await failure.evaluate(el => el.scrollWidth <= el.clientWidth + 1 && el.getBoundingClientRect().right <= innerWidth + 1))
    assert(await item.first().evaluate(el => el.scrollWidth <= el.clientWidth + 1))
  }
  await page.setViewportSize({width:1360,height:900})
  await button(row(0),'重试').click()
  const dialog = page.locator('.el-message-box:visible'); await dialog.waitFor()
  await button(dialog,'取消').click(); await dialog.waitFor({state:'hidden'})
  assert.deepEqual(writes,[])
  await open(1); await reason.filter({hasText:planError}).waitFor()
  assert.equal(await reason.innerText(),planError); assert.equal(await item.count(),0)
  assert.match(await failure.innerText(), /规划失败/); await noRaw()
  await open(2); await item.first().waitFor(); await noRaw()
  assert.deepEqual(await failure.locator('strong[data-count]').allTextContents(), ['5','—','—'])
  assert.match(await failure.innerText(),/路径已隐藏/); assert.match(await failure.innerText(),/未识别/)
  await open(3); await detail.locator('.workflow-panel').waitFor(); await noRaw()
  assert.match(await reason.innerText(), /代码生成失败/); assert.doesNotMatch(await detail.innerText(),/\.env\.example/)
  for (const [index, expected] of [[5,pathError],[7,conflictError]]) {
    await open(index); await reason.filter({hasText:expected}).waitFor(); await noRaw()
    assert.equal(await reason.innerText(),expected); assert.match(await failure.innerText(), /规划失败/)
    assert.equal(await reason.locator('*').count(),0)
  }
  await open(6); await reason.filter({hasText:'Node.js'}).waitFor(); await noRaw()
  assert.match(await reason.innerText(), /环境未就绪.*Node\.js、Gradle、Flutter Web/)
  assert.match(await reason.innerText(), /原生应用、微信小程序、Flutter 设备集成测试.*Web 编译不能替代/)
  assert.doesNotMatch(await reason.innerText(), /inject|Rust|交付路径|\.env/)
  assert.equal(await item.count(),0)
  holdFirst(); await open(0); await held.promise; await open(4)
  await button(detail,'启动开发').waitFor(); release.resolve(); await returned.promise
  await button(detail,'启动开发').click(); await dialog.locator('input[type=password]').waitFor()
  await button(dialog,'取消').click(); await dialog.waitFor({state:'hidden'})
  assert.equal(await failure.count(),0); assert.deepEqual(writes,[])
  await open(0); await item.first().waitFor()
  await page.evaluate(() => window.selectFixture('another-fixture')); await detail.waitFor({state:'hidden'})
  assert.equal(await failure.count(),0); assert.deepEqual(writes,[])
  await context.close(); assert.deepEqual(errors,[])
})

test('Development planning: review is not execution, blocked approval, routing, manual retry and legacy jobs', {timeout:40000}, async t => {
  // As in the queue API, an awaiting_approval row has no plan or result.
  const queue = ['合成可审结构','合成缺项方案','合成补漏失败','合成源码定位','合成旧版方案'].map((title,i) => ({
    ...jobs[i], title, status:[2,3].includes(i) ? 'failed' : 'awaiting_approval'
  }))
  const ready = {version:1,status:'ready',attempts:1,requirements:3,mapped:3,cases:2,service:true,browsers:1,issues:[]}
  const blocked = {...ready,status:'blocked',attempts:2,mapped:1,service:false,browsers:0,issues:[
    {code:'test_order',message:'主测试任务未依赖全部被测开发任务。',requirements:['R02','R03'],tasks:['T07'],cases:['AC02']},
    {code:'journey',message:'浏览器实时接口仅限 /api/。',cases:['AC01']},
    {code:hidden,message:`请检查 /private/${hidden}`,requirements:[`../${hidden}`],tasks:[`<i>${hidden}</i>`]}
  ]}
  const cases = [
    {id:'AC01',name:'添加合成条目',requirements:['R01-R03'],test_file:'tests/test_entry.py',test_method:'test_add_entry',
      action:'点击新增',development_tasks:['T01','T02'],test_tasks:['T03'],expected:'条目数变为 1',internal:hidden},
    {id:'AC02',name:`<img src=x onerror=${hidden}>`,requirements:['R02',null],test_file:`/private/${hidden}`,
      test_method:`../${hidden}`,expected:'结果'.repeat(500) + hidden}
  ]
  const routing = {kind:'planning',role:'manager',task_id:null,case_ids:['AC02'],automatic:false,
    reason:'请项目经理修正验收规划，未生成可审批的开发方案。'}
  const payloads = [
    {plan:{acceptance_policy:'source-v1',acceptance:{review:{...ready,internal:hidden,
      sources:[{id:'R01',line:1,part:1},{id:'R02',line:2,part:1},{id:'R03',line:2,part:2}]}},acceptance_plan:{case_count:2,cases},tasks:[]},
      result:{review:blocked,status:'draft'},requirement:longText},
    {plan:{...review,acceptance:{review:blocked}},requirement:longText},
    {plan:null,error:`/private/${hidden}`,result:{status:'planning_incomplete',review:blocked,routing},requirement:longText},
    {plan:{acceptance:{review:ready}},result:{status:'quality_failed',routing:{kind:'source',role:'frontend_web',
      task_id:'T09',case_ids:['AC01','AC02'],automatic:true,reason:'已按诊断路径和审批交付归属定位原开发任务。'}},requirement:'合成任务'},
    {plan:review,requirement:'合成历史记录'}
  ]
  const {page,context,errors,writes,row,open} = await mount(t,queue,payloads,i => i === 0 ?
    {thread:'fixture',total:1,completed:0,nodes:[],events:[],checkpoints:[]} : null)
  const detail = page.locator('.job-detail'), panel = page.getByTestId('plan-acceptance')
  const status = page.getByTestId('plan-review'), route = page.getByTestId('failure-routing')
  const approve = index => button(row(index),'确认规划')
  const dialog = page.locator('.el-message-box:visible')
  const cancel = async pattern => {
    await dialog.waitFor(); assert.match(await dialog.innerText(),pattern)
    assert.equal(await dialog.locator('input[type=password],input:visible,textarea:visible').count(),0)
    await button(dialog,'取消').click(); await dialog.waitFor({state:'hidden'})
    assert.deepEqual(writes,[])
  }
  const noRaw = async () => {
    assert.doesNotMatch(await detail.innerHTML(), /RAW_FIXTURE|private|onerror=|<script|test_order/)
    assert.doesNotMatch((await detail.locator('pre').allTextContents()).join(''), /"(issues|routing|review|cases)"\s*:/)
    assert.equal(await panel.locator('button,input,a,img,iframe').count(),0)
    assert.deepEqual(writes,[])
  }
  const fits = async () => {
    for (const width of [1360,390]) {
      await page.setViewportSize({width,height:844})
      assert(await panel.evaluate(el => el.getBoundingClientRect().right <= innerWidth + 1 &&
        [el,...el.querySelectorAll('section,.scroll,article,dd')].every(item => item.scrollWidth <= item.clientWidth + 1)))
    }
    await page.setViewportSize({width:1360,height:900})
  }
  await open(0); await status.filter({hasText:'结构可审核'}).waitFor(); await detail.locator('.workflow-panel').waitFor()
  assert.equal(await status.getAttribute('data-state'),'ready')
  assert.match(await status.innerText(),/仅检查结构.*未执行验收用例.*不代表验收通过/)
  assert.deepEqual(await status.locator('dd').allTextContents(),['3 / 3','2','已规划','1'])
  assert.equal(await page.getByTestId('review-issue').count(),0)
  assert(await panel.evaluate(el => [...document.querySelectorAll('.job-detail pre,.workflow-panel')]
    .every(other => el.compareDocumentPosition(other) & Node.DOCUMENT_POSITION_FOLLOWING)))
  const refs = page.getByTestId('source-references')
  await refs.locator('summary').click()
  assert.match(await refs.innerText(), /R03 · 第 2 行第 2 段/)
  const examples = page.getByTestId('planned-case')
  assert.equal(await examples.first().isVisible(),false)
  await page.getByTestId('planned-cases').locator('summary').click(); await examples.first().waitFor()
  assert.equal(await examples.count(),2)
  assert.match(await examples.first().innerText(), /AC01[\s\S]*添加合成条目/)
  assert.deepEqual(await examples.first().locator('dd').allTextContents(),['R01-R03','点击新增','T01、T02','T03','tests/test_entry.py','test_add_entry','条目数变为 1'])
  assert.equal((await examples.nth(1).locator('dd').last().innerText()).length,321)
  assert.doesNotMatch((await detail.locator('pre').allTextContents()).join(''),/AC01|test_add_entry|条目数/)
  await noRaw(); await fits()
  await approve(0).click(); await cancel(/确认此规划.*待启动开发.*不会自动开工/)

  // No prior detail selected for this row. The extra GET must stop the action before confirmation.
  await approve(1).click(); await page.getByText(/规划验收尚未就绪，不能审批/).waitFor()
  assert.equal(await dialog.count(),0); assert.equal(await status.getAttribute('data-state'),'ready')
  await open(1); await status.filter({hasText:'不可审批'}).waitFor()
  assert.equal(await status.getAttribute('data-state'),'blocked'); assert(await approve(1).isDisabled())
  assert(await approve(0).isEnabled()); assert(await button(row(1),'取消').isEnabled())
  assert.equal(await detail.locator('.design-review').count(),0); assert.equal(await examples.count(),0)
  assert.deepEqual(await status.locator('dd').allTextContents(),['1 / 3','2','未规划','0'])
  const problems = page.getByTestId('review-issue'); assert.equal(await problems.count(),3)
  assert.match(await problems.first().innerText(),/主测试任务未依赖[\s\S]*需求 R02、R03[\s\S]*任务 T07[\s\S]*用例 AC02/)
  assert.match(await problems.nth(1).innerText(),/仅限 \/api\//); assert.match(await problems.last().innerText(),/问题说明不可用/)
  await noRaw(); await fits()

  await open(2); await page.getByTestId('job-failure').filter({hasText:'验收规划不完整'}).waitFor()
  assert.match(await page.getByTestId('failure-reason').innerText(),/未生成可审批.*手动重试/)
  assert.equal(await status.getAttribute('data-state'),'blocked'); assert.match(await status.innerText(),/第 2 次审查/)
  assert.match(await route.innerText(),/规划方案[\s\S]*需人工介入[\s\S]*项目经理[\s\S]*修正验收规划[\s\S]*用例 AC02/)
  assert.equal(await approve(2).count(),0); assert.equal(await button(row(2),'启动开发').count(),0)
  await noRaw(); await fits()
  await button(row(2),'重试').click(); await cancel(/规划或原型设计失败.*确认重试/)

  await open(3); await route.filter({hasText:'Web前端'}).waitFor()
  assert.match(await route.innerText(),/实现代码[\s\S]*可自动处理[\s\S]*归属定位原开发任务[\s\S]*任务 T09[\s\S]*用例 AC01、AC02/)
  assert.match(await page.getByTestId('failure-reason').innerText(),/质量验收未通过/)
  assert.equal(await status.getAttribute('data-state'),'ready'); await noRaw()
  await open(4); await detail.getByText('视觉方案确认流程').waitFor()
  assert.equal(await panel.count(),0); assert.equal(await page.getByTestId('job-failure').count(),0)
  assert(await approve(4).isEnabled()); await approve(4).click(); await cancel(/生成原型.*设计中心.*确认设计.*授权启动/)
  await context.close(); assert.deepEqual(errors,[]); assert.deepEqual(writes,[])
})

test('Staged development: estimates, real progress, environment wait and explicit resume only', {timeout:40000}, async t => {
  const queue = ['阶段预估样例','阶段待环境样例','异常记录样例','非阶段样例'].map((title,i) => ({
    ...jobs[i], title, status:['awaiting_approval','stage_waiting','completed','paused'][i]
  }))
  const preview = {groups:[{id:'app',tasks:['P01','P02'],done:['P01'],waiting:['P02']}],
    blockers:['native'],check:{status:'passed',builds:99,tests:99}}
  const actual = {groups:[
    {id:'base',tasks:['T01','T02'],done:['T01','T02'],waiting:[]},
    {id:'mini_program',tasks:['T03'],done:[],waiting:['T03']},
    {id:'app',tasks:['T04'],done:[],waiting:['T04']},
    {id:'integration',tasks:['T05','T'.repeat(128)],done:[],waiting:['T05']}
  ],blockers:['mini_program','device'],check:{status:'passed',builds:2,tests:3}}
  const payloads = [
    {plan:{tasks:[]},stage_preview:preview},
    {plan:{tasks:[]},stage_preview:preview,requirement:longText,result:{status:'stage_waiting',success:false,stages:actual}},
    {plan:{},result:{status:'delivered',stages:{groups:[{id:'base',tasks:['T06'],done:['../'+hidden],waiting:[]},
      {id:'app',tasks:[`<img onerror=${hidden}>`],done:[],waiting:[]}],blockers:[hidden],
      check:{status:hidden,builds:-1,tests:'bad'}}}},
    {plan:{tasks:[]},result:null}
  ]
  const {page,context,errors,writes,open,row} = await mount(t,queue,payloads,i => i !== 1 ? null : {
    thread:'staged',total:6,completed:2,status:'stage_waiting',events:[],checkpoints:[],
    nodes:[{id:'T04',role:'frontend_app',status:'running'}]
  })
  const panel = page.getByTestId('execution-stages'), detail = page.locator('.job-detail')
  const check = page.getByTestId('stage-check'), dialog = page.locator('.el-message-box:visible')
  const fits = async () => {
    for (const width of [1360,390]) {
      await page.setViewportSize({width,height:844})
      assert(await panel.evaluate(el => el.getBoundingClientRect().right <= innerWidth + 1 &&
        [el,...el.querySelectorAll('section,ul,li')].every(item => item.scrollWidth <= item.clientWidth + 1)))
    }
    await page.setViewportSize({width:1360,height:900})
  }
  await open(0); await panel.filter({hasText:'阶段预估'}).waitFor()
  assert.equal(await panel.getAttribute('data-source'),'preview')
  assert.match(await panel.innerText(),/不是执行结果[\s\S]*原生应用[\s\S]*预计待环境 1[\s\S]*P01/)
  assert.doesNotMatch(await panel.innerText(),/已完成|验证：通过|99/); assert.equal(await check.count(),0)
  await fits()
  await open(1); await page.getByTestId('stage-waiting').waitFor(); await detail.locator('.workflow-panel').waitFor()
  assert.equal(await panel.getAttribute('data-source'),'actual'); assert.match(await row(1).innerText(),/等待阶段环境/)
  assert.match(await panel.innerText(),/已完成的任务已保留[\s\S]*不会自动重试[\s\S]*单独授权启动[\s\S]*不能替代全部验收/)
  assert.match(await page.getByTestId('stage-blockers').innerText(),/微信小程序、设备集成测试/)
  assert.deepEqual(await page.getByTestId('stage-group').locator('strong').allTextContents(),['基础开发','小程序','App 应用','集成联调'])
  assert.match(await panel.locator('[data-group=base]').innerText(),/已完成 2[\s\S]*待环境 0[\s\S]*T01/)
  assert.match(await panel.locator('[data-group=mini_program]').innerText(),/已完成 0[\s\S]*待环境 1[\s\S]*T03/)
  assert.match(await check.innerText(),/基础阶段验证：通过[\s\S]*构建 2[\s\S]*测试 3/)
  assert.doesNotMatch(await detail.innerText(),/P01|P02|原生应用|执行结果|运行中|stage_waiting|任务失败/)
  assert.equal(await page.getByTestId('job-failure').count(),0)
  for (const name of ['重试','暂停','确认规划','启动开发']) assert.equal(await button(row(1),name).count(),0)
  assert.equal(await panel.locator('button,input,iframe,img').count(),0)
  await fits(); assert.deepEqual(writes,[])
  await button(row(1),'取消').click(); await dialog.waitFor(); await button(dialog,'取消').click()
  await dialog.waitFor({state:'hidden'}); assert.deepEqual(writes,[])
  await open(2); await panel.filter({hasText:'阶段信息不完整'}).waitFor()
  assert.doesNotMatch(await detail.innerHTML(),/RAW_FIXTURE|onerror=|<img|"stages"\s*:|验证：通过/)
  assert.match(await check.innerText(),/记录待核对[\s\S]*构建 —[\s\S]*测试 —/)
  await open(3); await detail.getByText('非阶段样例',{exact:true}).waitFor(); assert.equal(await panel.count(),0)
  await open(1); await page.getByTestId('stage-waiting').waitFor()
  await button(row(1),'继续').click(); await dialog.waitFor()
  assert.match(await dialog.innerText(),/待启动开发.*授权启动/)
  assert.equal(await dialog.locator('input[type=password],input:visible,textarea:visible').count(),0)
  assert.deepEqual(writes,[])
  // Permit only the one user-confirmed synthetic resume; the existing guard
  // still rejects starts, retries, credentials, and every other write.
  const resume = `/api/jobs/${queue[1].id}/resume`
  await context.route(origin + resume, async route => {
    const req = route.request()
    if (req.method() !== 'POST' || writes.length || req.postData() != null ||
      Object.keys(await req.allHeaders()).some(k => /^(authorization|cookie|x-ai-studio-key)$/i.test(k))) {
      errors.push('unexpected resume request'); return route.abort()
    }
    writes.push(resume); queue[1].status = 'awaiting_start'; payloads[1] = {plan:{},result:null}
    return route.fulfill({json:{...queue[1],...payloads[1]}})
  })
  await button(dialog,'确认').click(); await dialog.waitFor({state:'hidden'})
  await button(detail,'启动开发').waitFor(); assert.equal(await panel.count(),0)
  assert.equal(await button(row(1),'继续').count(),0); assert.equal(await dialog.count(),0)
  await context.close(); assert.deepEqual(errors,[]); assert.deepEqual(writes,[resume])
})

test('Model waits: independent reference and attempt clocks, malformed data, explicit controls only', {timeout:55000}, async t => {
  const now = 1893456000
  const queue = ['额度等待样例','限流等待样例','异常时间样例','未知重试样例','旧任务样例'].map((title,i) => ({
    ...jobs[i], title, status:i === 4 ? 'paused' : i % 2 ? 'rate_waiting' : 'quota_waiting'
  }))
  const wait = {reason:'quota',provider:'codex',task_id:'T001',retry_at:now+65}
  const payloads = [
    {auto_resume:true,resume_at:now+185,result:{status:'quota_waiting',success:false,wait,internal:hidden},requirement:longText},
    {auto_resume:false,resume_at:now+20,result:{wait:{reason:'rate',provider:'openrouter',task_id:null,retry_at:now+75}}},
    {auto_resume:'true',resume_at:now+30,result:{wait:{...wait,provider:hidden,task_id:`<img src=${hidden}>`,retry_at:now*1000}}},
    {auto_resume:true,resume_at:null,result:{wait:{reason:'rate',provider:'unknown',task_id:null,retry_at:null}}},
    {result:{wait:{...wait,provider:hidden}}}
  ]
  const {page,context,errors,writes,row,open,holdFirst,held,release,returned} = await mount(t,queue,payloads,i => i ? null : {
    thread:'fixture',total:2,completed:1,status:'generation_failed',events:[],checkpoints:[],
    nodes:[{id:'T001',role:'backend',status:'running',issue:{message:hidden}},{id:'T002',role:'tester',status:'completed'}]
  })
  const detail = page.locator('.job-detail'), panel = page.getByTestId('model-wait')
  const ref = page.getByTestId('retry-at'), auto = page.getByTestId('resume-at'), dialog = page.locator('.el-message-box:visible')
  const fixTime = seconds => page.clock.setFixedTime(new Date(seconds * 1000))
  await fixTime(now); await open(0); await panel.waitFor(); await detail.locator('.workflow-panel').waitFor()
  assert.match(await row(0).innerText(),/等待额度重置/); assert.match(await panel.innerText(),/Codex[\s\S]*T001[\s\S]*未交付/)
  assert.match(await ref.innerText(),/预计额度重置（参考）[\s\S]*00:01:05/)
  assert.match(await auto.innerText(),/已授权自动尝试[\s\S]*00:03:05/)
  assert.equal(await ref.locator('time').getAttribute('datetime'),new Date((now+65)*1000).toISOString())
  assert.equal(await auto.locator('time').getAttribute('datetime'),new Date((now+185)*1000).toISOString())
  assert.doesNotMatch(await detail.innerText(),/RAW_FIXTURE|执行结果|运行中|代码生成失败|节点执行失败|quota_waiting|任务失败/)
  assert.equal(await page.getByTestId('job-failure').count(),0)
  for (const name of ['暂停','继续','取消']) assert.equal(await button(row(0),name).count(),1)
  for (const name of ['启动开发','重试','确认规划']) assert.equal(await button(row(0),name).count(),0)
  for (const width of [1360,390]) {
    await page.setViewportSize({width,height:844})
    assert(await panel.evaluate(el => el.getBoundingClientRect().right <= innerWidth + 1 &&
      [el,...el.querySelectorAll('header,.wait-time,.wait-actions')].every(item => item.scrollWidth <= item.clientWidth + 1)))
  }
  await fixTime(now+66); await ref.getByText(/已到参考时间/).waitFor(); await auto.getByText(/00:01:59/).waitFor()
  await fixTime(now+190); await auto.getByText(/已到计划时间，等待服务端更新/).waitFor()
  assert.doesNotMatch(await panel.innerText(),/已恢复成功|已自动启动|NaN|Invalid Date/); assert.deepEqual(writes,[])
  await page.setViewportSize({width:1360,height:900})
  await open(1); await panel.filter({hasText:'OpenRouter'}).waitFor()
  assert.match(await row(1).innerText(),/等待限流解除/); assert.match(await ref.innerText(),/建议重试时间（参考）/)
  assert.match(await panel.innerText(),/未授权自动恢复.*手动继续/); assert.equal(await auto.count(),0)
  await open(2); await panel.filter({hasText:'授权状态待核对'}).waitFor()
  assert.match(await ref.innerText(),/时间未知/); assert.equal(await auto.count(),0)
  assert.doesNotMatch(await detail.innerHTML(),/RAW_FIXTURE|<img|Invalid Date|NaN|还剩/)
  await open(3); await auto.getByText('时间未知').waitFor(); assert.match(await ref.innerText(),/时间未知/)
  assert.match(await panel.innerText(),/尚无有效的自动尝试时间/); assert.doesNotMatch(await panel.innerText(),/已恢复|已自动启动/)
  assert.equal(await panel.locator('time').count(),0)
  await open(4); await detail.getByText(queue[4].title,{exact:true}).waitFor()
  assert.equal(await panel.count(),0); assert.doesNotMatch(await detail.innerText(),/RAW_FIXTURE|retry_at/)
  assert.deepEqual(writes,[])
  const allowed = [[0,'pause','paused'],[1,'resume','awaiting_start'],[3,'cancel','cancelled']]
  const paths = allowed.map(([i,action]) => `/api/jobs/${queue[i].id}/${action}`)
  for (const [n,[i,,status]] of allowed.entries()) {
    await context.route(origin + paths[n],async route => {
      const request = route.request()
      if (writes.length !== n || request.method() !== 'POST' || request.postData() != null ||
          Object.keys(await request.allHeaders()).some(k => /^(authorization|cookie|x-ai-studio-key)$/i.test(k))) {
        errors.push('invalid control request'); return route.abort()
      }
      writes.push(paths[n]); Object.assign(queue[i],{status,updated_at:'2026-01-02'})
      payloads[i] = {plan:{},result:null,auto_resume:false,resume_at:null}
      return route.fulfill({json:{...queue[i],...payloads[i]}})
    })
  }
  // Capture a read before pause. A late response must not restore the grant.
  holdFirst(); await open(0); await held.promise
  await button(row(0),'暂停').click(); await dialog.waitFor(); assert.match(await dialog.innerText(),/撤销.*自动恢复授权/)
  assert.equal(await dialog.locator('input:visible').count(),0); await button(dialog,'确认').click()
  await detail.getByText(/当前状态：\s*已暂停/).waitFor(); release.resolve(); await returned.promise
  await dialog.waitFor({state:'hidden'}); assert.equal(await panel.count(),0); assert.deepEqual(writes,paths.slice(0,1))
  await open(1); await panel.waitFor(); await button(panel,'继续').click(); await dialog.waitFor()
  assert.match(await dialog.innerText(),/待启动开发.*授权启动/); assert.equal(await dialog.locator('input:visible').count(),0)
  await button(dialog,'确认').click(); await button(detail,'启动开发').waitFor(); await dialog.waitFor({state:'hidden'})
  assert.equal(await panel.count(),0); assert.deepEqual(writes,paths.slice(0,2))
  await button(detail,'启动开发').click(); await dialog.locator('input[type=password]').waitFor()
  assert(!(await dialog.getByRole('checkbox').isChecked())); await button(dialog,'取消').click(); await dialog.waitFor({state:'hidden'})
  await open(3); await panel.waitFor(); await button(panel,'取消').click(); await button(dialog,'确认').click()
  await detail.getByText(/当前状态：\s*已取消/).waitFor(); assert.equal(await panel.count(),0)
  await context.close(); assert.deepEqual(errors,[]); assert.deepEqual(writes,paths)
})

test('Start prompt: opt-in is per attempt, scoped to one job; terminal SSE only updates the display', {timeout:45000}, async t => {
  const queue = ['本次授权样例','默认授权样例'].map((title,i) => ({...jobs[i], title, status:'awaiting_start'}))
  const payloads = queue.map(() => ({plan:{},result:null,auto_resume:true}))
  const {page,context,errors,writes,row,open} = await mount(t,queue,payloads,() => null)
  const dialog = page.locator('.el-message-box:visible'), checkbox = dialog.getByRole('checkbox')
  const input = dialog.locator('input[type=password]'), detail = page.locator('.job-detail')
  const prompt = async scope => {
    await button(scope,'启动开发').click(); await input.waitFor()
    assert.equal(await input.inputValue(),''); assert(!(await checkbox.isChecked()))
    assert.match(await dialog.innerText(),/仅本次启动.*额度不足或限流.*自动从断点恢复[\s\S]*重发未完成.*消耗额度[\s\S]*本次最多自动尝试 3 次.*时间未知.*逐步延长间隔.*暂停.*撤销授权/)
  }
  const key = 'synthetic-only-start-key'
  const calls = queue.map(job => `/api/jobs/${job.id}/start`)
  let events = 0
  for (const [i,job] of queue.entries()) {
    await context.route(origin + calls[i], async route => {
      const request = route.request(), headers = await request.allHeaders()
      const expected = i ? {updated_at:job.updated_at} : {updated_at:job.updated_at,auto_resume:true}
      if (i !== writes.length || request.method() !== 'POST' || headers['x-ai-studio-key'] !== key ||
          headers.authorization || headers.cookie || request.postData()?.includes(key)) {
        errors.push('invalid credential scope'); return route.abort()
      }
      try { assert.deepEqual(request.postDataJSON(),expected) } catch {errors.push('incorrect start body');return route.abort()}
      writes.push(calls[i]); Object.assign(job,{status:'approved',updated_at:'2026-01-02'})
      return route.fulfill({json:{...job,auto_resume:i === 0,plan:{},result:null}})
    })
  }
  await context.route(origin + `/api/jobs/${queue[0].id}/events`, async route => {
    const req = route.request()
    if (events++ || req.method() !== 'GET' || req.postData() != null ||
        Object.keys(await req.allHeaders()).some(k => /^(authorization|cookie|x-ai-studio-key)$/i.test(k))) {
      errors.push('unexpected event stream'); return route.abort()
    }
    queue[0].status = 'rate_waiting'; queue[0].updated_at = '2026-01-03'
    payloads[0] = {auto_resume:true,resume_at:1,result:{wait:{reason:'rate',provider:'openrouter',retry_at:null,task_id:'T002'}}}
    return route.fulfill({contentType:'text/event-stream',body:'data: {"status":"rate_waiting","workflow":null}\n\n'})
  })
  await open(0); await button(detail,'启动开发').waitFor(); await prompt(detail)
  await checkbox.check(); await input.fill(key); await button(dialog,'取消').click(); await dialog.waitFor({state:'hidden'})
  await prompt(detail); await checkbox.check(); await input.fill(key)
  await page.evaluate(() => window.selectFixture('another-job')); await dialog.waitFor({state:'hidden'})
  assert.deepEqual(writes,[]); await open(0); await prompt(detail)
  await page.setViewportSize({width:390,height:844})
  assert(await dialog.evaluate(el => el.getBoundingClientRect().right <= innerWidth+1 && el.scrollWidth <= el.clientWidth+1))
  await checkbox.check(); await input.fill(key); await button(dialog,'启动开发').click(); await dialog.waitFor({state:'hidden'})
  await page.getByTestId('model-wait').filter({hasText:'等待限流解除'}).waitFor()
  await page.getByTestId('resume-at').filter({hasText:'已到计划时间'}).waitFor({timeout:8000})
  assert.match(await detail.innerText(),/OpenRouter[\s\S]*T002/); assert.equal(events,1); assert.deepEqual(writes,[calls[0]])
  await page.setViewportSize({width:1360,height:900}); await prompt(row(1))
  await input.fill(key); await button(dialog,'启动开发').click(); await dialog.waitFor({state:'hidden'})
  await row(1).getByText(/已授权.*排队中/).waitFor(); assert.equal(events,1)
  assert(await page.evaluate(key => !document.body.innerText.includes(key) &&
    !JSON.stringify([localStorage,sessionStorage]).includes(key),key))
  await context.close(); assert.deepEqual(errors,[]); assert.deepEqual(writes,calls)
})
