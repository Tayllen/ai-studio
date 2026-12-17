// Mount only the Development SFC, with local Vue/Element Plus runtime assets.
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

async function assets() {
  const filename = 'src/views/Development.vue', id = 'data-v-development'
  const {descriptor, errors} = parse(await read(filename), { filename })
  assert.deepEqual(errors, [])
  const component = compileScript(descriptor, {id, inlineTemplate:true})
  const style = compileStyle({source:descriptor.styles[0].content, scoped:true, filename, id})
  assert.deepEqual(style.errors, [])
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
    imports['../utils/jobFailure'] = ${moduleSource(await read('src/utils/jobFailure.ts'))}
    const component = ${moduleSource(component.content)}.default
    component.__scopeId = '${id}'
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
      await read('node_modules/element-plus/theme-chalk/dark/css-vars.css'),appStyle,style.code].join('\n')}],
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

test('Development details: bounded failure before workflow, requirement and plan; no implicit actions', {timeout:40000}, async t => {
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
        const workflow = [0,3].includes(index) ? {thread:'fixture',total:1,completed:0,status:'generation_failed',
          nodes:[{id:'T005',role:'backend',status:'failed',issue:{message:`/private/${hidden}`,line:3}}],events:[],checkpoints:[]} : null
        return route.fulfill({json:{workflow}})
      }
    }
    errors.push('unexpected route'); return route.abort()
  })
  const page = await context.newPage()
  page.on('pageerror', e => errors.push(e.name))
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text().slice(0,120)) })
  await page.goto(origin)
  const row = i => page.locator('.el-table__row').filter({hasText:title[i]})
  const open = i => button(row(i),'详情').click()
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
  delay = true; await open(0); await held.promise; await open(4)
  await button(detail,'启动开发').waitFor(); release.resolve(); await returned.promise
  await button(detail,'启动开发').click(); await dialog.locator('input[type=password]').waitFor()
  await button(dialog,'取消').click(); await dialog.waitFor({state:'hidden'})
  assert.equal(await failure.count(),0); assert.deepEqual(writes,[])
  await open(0); await item.first().waitFor()
  await page.evaluate(() => window.selectFixture('another-fixture')); await detail.waitFor({state:'hidden'})
  assert.equal(await failure.count(),0); assert.deepEqual(writes,[])
  await context.close(); assert.deepEqual(errors,[])
})
