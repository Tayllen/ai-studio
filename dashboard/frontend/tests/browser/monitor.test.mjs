// Real Vue application in Chromium. Requests never leave the test context.
import test from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { mkdir, mkdtemp, readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import { chromium } from 'playwright-core'
import { build } from 'vite'
import { origin, reply } from './fixtures.mjs'
import { designContext } from './design-context.mjs'

// Concurrent test runs must not touch the dashboard build's cache or dist.
async function monitorAssets(dir) {
  const root = fileURLToPath(new URL('../../', import.meta.url))
  const cacheDir = `${dir}/vite-cache`
  await mkdir(cacheDir, { mode: 0o700 })
  const bundle = await build({ root, cacheDir, configLoader: 'runner', logLevel: 'error',
    mode: 'production', envFile: false, build: { write: false, copyPublicDir: false } })
  const files = new Map()
  const types = { html: 'text/html; charset=utf-8', js: 'application/javascript', css: 'text/css' }
  for (const {output} of [bundle].flat()) {
    for (const item of output) {
      const contentType = types[item.fileName.split('.').at(-1)]
      if (contentType) files.set(item.fileName === 'index.html' ? '/' : `/${item.fileName}`,
        { contentType, body: Buffer.from(item.type === 'asset' ? item.source : item.code) })
    }
  }
  files.set('/favicon.svg', { contentType:'image/svg+xml', body:await readFile(`${root}/public/favicon.svg`) })
  return files
}

const nav = (p, name) => p.locator('.sidebar .nav').getByText(name, { exact: true }).click()
const button = (p, name) => p.getByRole('button', { name, exact: true })
const stage = (p, name) => p.locator('.job-stage').getByText(name, { exact: true }).waitFor()
const id = 'job_0123456789abcdef', title = '示例 · 门店预约管理', key = randomUUID()
const now = '2026-01-01T08:30:00+08:00'
const job = { id, title, status:'queued', created_at:now, updated_at:now, project_id:null, has_plan:false, failure_kind:null }
const legacy = { id:'browser', agents:{}, total:1, running:0, completed:1, progress:100, status:'generated' }
const nextId = 'job_fedcba9876543210', plainId = 'job_f000000000000000'
const plan = [
  { id:'T-1', dependencies:['T-4'], role:'backend', title:'生成预约接口', deliverables:['backend/reservations.ts'] },
  { id:'T-2', dependencies:[], role:'designer', title:'整理设计变量', deliverables:['design/tokens.json'] },
  { id:'T-3', dependencies:['T-1','T-2'], role:'frontend_web', title:'开发预约表单', deliverables:['frontend/web/Form.vue','frontend/web/form.css'] },
  { id:'T-4', dependencies:[], role:'backend', title:'定义预约数据模型', deliverables:['backend/schema.ts'] }
]
const widePlan = Array.from({ length:40 }, (_, i) => ({ id:`W${i}`, role:'backend', title:`接口 ${i}`,
  dependencies:i ? [`W${i-1}`] : [], deliverables:[`backend/w${i}.py`] }))
const task = plan[0]
const plain = { ...job, id:plainId, title:'免原型审核的任务', status:'awaiting_approval', has_plan:true,
  created_at:'2025-12-01T08:30:00+08:00' }
const recorded = plan.map(({deliverables, ...row}, i) => ({ ...row, attempts:i === 2 ? 0 : 1,
  status:['running','completed','pending','completed'][i] })).reverse()
const life = { generation:{ completed:2, total:4 }, deliveries:[], workflow:{ completed:2, total:4,
  thread:'test-thread', status:'running', stage:'developing', checkpoints:[],
  nodes:[{ id:'T-1', status:'running', attempts:1, elapsed_ms:210, wait_ms:0 }] } }
const roles = [{role:'manager',name:'项目经理'}, {role:'designer',name:'设计师'}, {role:'backend',name:'后端工程师'},
  {role:'frontend_web',name:'Web 前端'}, {role:'frontend_admin',name:'管理后台'}, {role:'frontend_app',name:'App 前端'},
  {role:'frontend_h5',name:'H5 前端'}, {role:'tester',name:'测试工程师'}]
  .map(row => ({...row, provider:'codex', model:'fixture-model'}))

async function pick(p, pattern, select = true) {
  await p.locator('.main .el-select:visible').click()
  const choice = p.getByRole('option', { name:pattern })
  await choice.first().waitFor()
  assert.equal(await choice.count(),1)
  if (select) await choice.click()
  else await p.keyboard.press('Escape')
}

test('Job ID in Projects, Agent center and Workflow before and after the workspace', {timeout:100000}, async t => {
  const errors = [], posts = [], detailCalls = [], planCalls = []
  const base = process.env.AI_STUDIO_UI_RESULTS || fileURLToPath(new URL('../../test-results/', import.meta.url))
  await mkdir(base, {recursive:true, mode:0o700})
  const dir = await mkdtemp(join(base, 'monitor-'))
  t.diagnostic(`Evidence: ${dir}`)
  const files = await monitorAssets(dir)
  const browser = await chromium.launch({headless:true, chromiumSandbox:true, timeout:15000})
  t.after(() => browser.close())
  const ctx = await designContext(browser, files, {reducedMotion:'reduce', viewport:{width:1440,height:970}})
  ctx.setDefaultTimeout(6500)
  let jobs = [], folders = [legacy], holdList, holdLegacy, issued = 0, breakList = false
  let designStage = null, holdPlan, malformed = false, revision = 0
  const makePage = async () => {
    const page = await ctx.newPage()
    page.on('pageerror', e => errors.push(e.message))
    page.on('console', msg => { if (msg.type() === 'error') errors.push(msg.text()) })
    await page.goto(origin)
    await page.getByText(/实时连接/).waitFor()
    return page
  }
  await ctx.routeWebSocket('**/*', async ws => {errors.push('unexpected socket'); await ws.close()})
  await ctx.route('**/*', async route => {
    const r = route.request(), u = new URL(r.url()), path = u.pathname + u.search
    const data = { url:r.url(), headers:r.headers(), method:r.method(), body:r.postData() }
    const auth = data.headers['x-ai-studio-key']
    if (u.origin === origin && !data.url.includes(key) && !data.body?.includes(key)) {
      if (data.method === 'POST' && path === '/api/jobs' && auth === undefined) {
        const body = JSON.parse(data.body)
        if (body.title !== title || body.requirement !== 'private-fixture') errors.push('incorrect submission')
        jobs = [job]; posts.push(path)
        return route.fulfill({status:201, json:{...job, requirement:body.requirement}})
      }
      if (data.method === 'GET' && !auth) {
        if (path === '/api/jobs') return route.fulfill({json:{jobs}})
        if (path === '/api/jobs?monitor=true') {
          issued++
          if (holdList && r.frame().page() === page) await holdList.promise
          return route.fulfill({json:breakList ? {} : {jobs}})
        }
        if (path === '/api/projects') return route.fulfill({json:{projects:folders, unavailable:[]}})
        if (path === '/api/agents') return route.fulfill({json:roles})
        const source = jobs.find(j => j.has_plan === true && path === `/api/jobs/${j.id}/plan-summary`)
        if (source) {
          planCalls.push(source.id)
          const body = { id:source.id, status:source.status, updated_at:source.updated_at,
            tasks:structuredClone(source.id === id ? plan : source.id === nextId ? widePlan : [plan[1]]), design_stage:source.id === id ? designStage : null }
          if (malformed) { body.updated_at = 'stale'; body.tasks[0].title = '错误版本的标题' }
          if (holdPlan && source.id === id) {
            const held = holdPlan; holdPlan = null
            body.tasks[0].title = '不应显示的迟到标题'
            held.arrived.resolve(); await held.release.promise
            await route.fulfill({json:body}); held.done.resolve(); return
          }
          return route.fulfill({json:body})
        }
        for (const folder of folders) {
          const base = '/api/projects/' + folder.id
          if (path === base || path === base + '/lifecycle') {
            detailCalls.push(folder.id)
            if (folder.id === legacy.id && holdLegacy) await holdLegacy.promise
            const current = folder.id === id
            const tasks = current ? recorded : [{id:'OLD-1',role:'backend',title:'旧项目任务',status:'completed',attempts:1,dependencies:[]}]
            const report = current ? life : {generation:{completed:1,total:1},deliveries:[],workflow:null}
            return route.fulfill({json:path === base ? {id:folder.id, tasks} : {...report, project_id:folder.id}})
          }
        }
      }
    }
    const result = reply(files, key, data)
    if (result && data.method === 'GET') return route.fulfill(result)
    errors.push(`unexpected ${data.method} ${path}`)
    return route.abort()
  })
  const page = await makePage(), other = await makePage()
  const projectRow = jobId => page.locator(`[data-testid=project-row][data-project-id="${jobId}"]`)
  const node = page.getByTestId('planning-node')
  const design = page.getByTestId('design-stage-node')
  const card = role => page.locator(`.agent-card[data-role="${role}"]`)
  const statusIs = (role,label) => card(role).getByTestId('agent-status').filter({hasText:new RegExp('^'+label+'$')}).waitFor()
  const taskNode = tid => page.locator(`[data-testid=task-node][data-task-id="${tid}"]`)
  const checkSaved = async (review, source = 'plan') => {
    await page.locator('[data-testid=planning-node][data-status=completed][data-role=manager]').waitFor()
    assert.equal(await node.getByTestId('planning-status').innerText(),'已完成')
    assert.equal(await node.evaluate(n => getComputedStyle(n).borderTopColor),'rgb(53, 214, 172)')
    if (review) await page.locator(`[data-testid=design-stage-node][data-status="${review}"]`).waitFor()
    await page.waitForFunction(source => document.querySelectorAll(`[data-testid=task-node][data-source="${source}"]`).length === 4, source)
    await page.waitForFunction(() => document.querySelectorAll('.vue-flow__edge').length === 3)
    assert.equal(await design.count(), review ? 1 : 0)
    assert.equal(await page.locator('.vue-flow__node').count(),review ? 6 : 5)
    assert.equal(await page.getByTestId('task-node').count(),4)
    await page.locator('.vue-flow__edge-detour .vue-flow__edge-path').waitFor({state:'attached'})
    assert.deepEqual((await page.locator('.vue-flow__edge').evaluateAll(edges => edges.map(edge => edge.dataset.id))).sort(),
      ['3:T-1:T-3','3:T-2:T-3','3:T-4:T-1'])
    for (const item of plan) {
      assert.equal(await taskNode(item.id).count(),1)
      assert.equal(await taskNode(item.id).getAttribute('data-role'),item.role)
      if (source === 'plan') {
        assert.equal(await taskNode(item.id).getAttribute('data-status'),'planned')
        assert.doesNotMatch(await taskNode(item.id).innerText(),/运行中|已完成|执行中|尝试/)
      }
    }
    assert.equal(await page.locator('[data-testid=task-node][data-role=tester]').count(),0)
  }
  const checkStageNode = async (jobId, status, role = 'manager') => {
    await page.locator(`.vue-flow__node [data-testid=planning-node][data-status="${status}"][data-job-id="${jobId}"]`).waitFor()
    assert.equal(await page.locator('.vue-flow__node').count(), 1)
    assert.equal(await node.getAttribute('data-role'), role)
    assert.match(await node.innerText(), role === 'manager' ? /项目经理 Agent/ : /设计师 Agent/)
    assert.equal(await page.locator('.flow-container .node-title,.vue-flow__edge').count(), 0)
    assert.equal(await page.getByTestId('task-detail').count(), 0)
  }
  t.after(() => { if (errors.length) t.diagnostic(JSON.stringify(errors)) })
  const shot = name => page.screenshot({path:`${dir}/${name}.png`,animations:'disabled', fullPage:true})
  const update = async (status, patch = {}, review = designStage) => {
    designStage = review
    Object.assign(job, { status, updated_at:new Date(Date.parse(now) + (++revision)*1000).toISOString() }, patch)
    // Simulate a cross-tab invalidation; no business data is broadcast.
    await page.evaluate(() => { const c = new BroadcastChannel('ai-studio:job-created'); c.postMessage('refresh'); c.close() })
  }
  // This scenario shares a single job through its lifecycle. Surface the first
  // failure rather than reporting unrelated waits on an unreachable next stage.
  async function step(name, run) {
    let failure
    await t.test(name, async () => {
      try { await run() } catch (err) { failure = err; throw err }
    })
    if (failure) throw failure
  }
  await step('two tabs: POST selects locally before refresh; peer follows a new ID using only a refresh notice', async () => {
    await nav(other,'Agent 中心')
    await other.locator('.main .el-select:visible').getByText('browser',{exact:true}).waitFor()
    await other.evaluate(() => {
      window.notices = []; window.channel = new BroadcastChannel('ai-studio:job-created')
      window.channel.onmessage = e => window.notices.push(e.data)
    })
    await nav(page,'开发任务')
    await button(page,'新建开发项目').click()
    const dialog = page.locator('.el-dialog:visible')
    await dialog.locator('input').fill(title)
    await dialog.locator('textarea').fill('private-fixture')
    holdList = Promise.withResolvers()
    await button(dialog,'提交开发需求').click()
    assert.equal(await page.locator('input[type=password]:visible').count(),0)
    await page.locator('.el-table').getByText(title).waitFor()
    await other.waitForFunction(() => window.notices.length)
    assert.deepEqual(await other.evaluate(() => window.notices), ['refresh'])
    await pick(other, new RegExp(id), false)
    await other.locator('.job-stage code').filter({hasText:id}).waitFor()
    await stage(other,'排队中')
    await nav(page,'Agent 中心')
    await stage(page,'排队中') // the list response is still held
    await page.locator('.agent-card').filter({hasText:'项目经理'}).getByText('规划排队中').waitFor()
    assert.doesNotMatch(await page.locator('.main').innerText(),/private-fixture/)
    assert.deepEqual(planCalls,[])
    holdList.resolve(); holdList = null
    await other.close()
  })
  await step('Projects shows the early job and a legacy folder; a queued manager is not a running task', async () => {
    await nav(page,'项目管理')
    await projectRow(id).waitFor()
    assert.equal(await projectRow(id).count(),1)
    assert.equal(await projectRow('browser').count(),1)
    assert.equal(await projectRow(id).getAttribute('data-ready'),'false')
    assert((await projectRow(id).innerText()).includes(title))
    assert.equal(await projectRow(id).getByTestId('project-stage').innerText(),'排队中')
    assert.equal(await projectRow(id).getByTestId('project-progress').innerText(),'—')
    assert.equal(await projectRow(id).locator('.el-progress').count(),0)
    assert.deepEqual(await projectRow(id).locator('[data-count]').allTextContents(),Array(6).fill('—'))
    await projectRow(id).getByRole('button').click()
    await page.getByTestId('workspace-pending').waitFor()
    assert.equal(await page.getByTestId('project-detail').count(),0)
    assert.doesNotMatch(await page.locator('.main').innerText(),/private-fixture/)
    await shot('projects-queued')
    await nav(page,'工作流')
    await checkStageNode(id,'queued')
    await node.getByText('排队中',{exact:true}).waitFor()
    assert.doesNotMatch(await node.innerText(), /执行中|运行中|已用|尝试/)
    await nav(page,'Agent 中心')
  })
  await step('ordinary polling shows planning and failure before files exist; no invented DAG or counters', async () => {
    job.status = 'planning'
    await stage(page,'规划中')
    await page.locator('.agent-card').filter({hasText:'项目经理'}).getByText('规划中',{exact:true}).waitFor()
    assert.equal(await page.locator('.agent-card .el-progress').count(),0)
    await statusIs('backend','待规划')
    assert.equal(await card('backend').locator('[data-count]').count(),0)
    await shot('agents-planning')
    await nav(page,'工作流')
    await stage(page,'规划中')
    await page.getByText('项目规划',{exact:true}).waitFor()
    await checkStageNode(id,'planning')
    assert.equal(await page.getByTestId('planning-call').count(), 0)
    const call = { provider:'codex', model:'gpt-6.3-astra', elapsed_s:612, timeout_s:1800,
      events:3, last_event_age_s:1, phase:'activity' }
    await update('planning', { planning_call:call })
    await node.getByText('gpt-6.3-astra').waitFor()
    await page.locator('.job-stage .call').getByText('已收到响应事件').waitFor()
    assert.match(await page.locator('.job-stage .call').innerText(),/10:12.*30:00/)
    await shot('workflow-planning')
    await node.click()
    await page.getByTestId('planning-detail').waitFor()
    const detail = page.getByTestId('planning-detail')
    assert((await detail.innerText()).includes(id))
    assert.match(await detail.innerText(), /gpt-6\.3-astra · 已用 612 秒/)
    breakList = true
    await update('planning')
    await page.getByTestId('workflow-monitor-error').filter({hasText:/任务状态暂时无法更新/}).waitFor()
    await checkStageNode(id,'planning')
    assert.equal(await page.locator('.job-stage .call').count(),0)
    assert.equal(await page.getByTestId('planning-call').count(),0)
    assert.doesNotMatch(await detail.innerText(), /调用快照|612 秒/)
    breakList = false
    await update('planning',{ planning_call:{ ...call, phase:'waiting', elapsed_s:730, last_event_age_s:119 } })
    await page.locator('.job-stage .call').getByText('长时间没有新事件').waitFor()
    assert.match(await page.locator('.job-stage .call').innerText(), /119 秒前/)
    assert.match(await detail.innerText(), /已用 730 秒/)
    await nav(page,'项目管理')
    await projectRow(id).getByTestId('project-stage').filter({hasText:'规划中'}).waitFor()
    await page.locator('.job-stage .call').getByText('长时间没有新事件').waitFor()
    await shot('projects-planning')
    await page.setViewportSize({width:390,height:844})
    assert(await projectRow(id).evaluate(e=>e.getBoundingClientRect().right<=innerWidth+1 && e.scrollWidth<=e.clientWidth+1))
    await page.locator('.mobile-nav select').selectOption('workflow')
    await checkStageNode(id,'planning')
    await page.getByTestId('fit-workflow').click()
    await page.waitForFunction(() => {
      const card = document.querySelector('[data-testid=planning-node]')?.getBoundingClientRect()
      const box = document.querySelector('[data-testid=workflow-canvas]')?.getBoundingClientRect()
      return card && box && card.width > 180 && card.left >= Math.max(0, box.left) - 1 &&
        card.right <= Math.min(innerWidth, box.right) + 1 && card.top >= box.top - 1 && card.bottom <= box.bottom + 1
    })
    await node.click()
    await detail.getByText(/已用 730 秒/).waitFor()
    await shot('mobile-planning')
    await page.setViewportSize({width:1440,height:970})
    delete job.planning_call
    Object.assign(job,{status:'failed', failure_kind:'timeout'})
    await stage(page,'规划失败')
    await page.locator('.job-stage').getByText(/模型请求超时/).waitFor()
    assert.deepEqual(detailCalls,[])
    await checkStageNode(id,'failed')
    assert.equal(await page.getByTestId('planning-call').count(),0)
    await shot('workflow-timeout')
    await update('failed',{failure_kind:'planning_deadline'})
    await page.locator('.job-stage').getByText(/本地规划时限已到.*未自动重试/).waitFor()
    await node.getByText('本地规划时限已到').waitFor()
    await detail.getByText('本地规划时限已到').waitFor()
    assert.doesNotMatch(await detail.innerText(), /调用快照|730 秒|模型请求超时/)
    await nav(page,'项目管理')
    await projectRow(id).getByTestId('project-stage').filter({hasText:'规划失败'}).waitFor()
    assert.equal(await projectRow(id).count(),1)
    assert.equal(await projectRow(id).getByTestId('project-failure').innerText(),'本地规划时限已到')
    await shot('projects-deadline')
    await update('failed',{failure_kind:'planning_output_limit'})
    await projectRow(id).getByText('规划输出超过安全上限').waitFor()
    await page.locator('.job-stage').getByText(/未保存不完整方案/).waitFor()
    await nav(page,'Agent 中心')
    await page.locator('.agent-card').filter({hasText:'项目经理'}).getByText('规划失败',{exact:true}).waitFor()
    assert.equal(await page.locator('.agent-card').getByText('运行中',{exact:true}).count(),0)
  })
  await step('saved plan: approval is separate, assigned and unassigned roles, dependency-only graph, mobile files', async () => {
    assert.deepEqual(planCalls,[])
    jobs.push(plain)
    await update('awaiting_approval',{failure_kind:null,has_plan:true},'pending'); await stage(page,'待审批')
    await statusIs('manager','已完成'); await statusIs('backend','待执行'); await statusIs('tester','未分配')
    assert.equal(await page.locator('.agent-card').count(),roles.length)
    assert.match(await card('manager').innerText(),/计划待审批/)
    assert.equal(await card('backend').locator('[data-count=total]').innerText(),'2')
    assert.equal(await card('backend').locator('[data-count=completed]').innerText(),'0')
    assert.equal(await card('tester').locator('[data-count]').count(),0)
    assert.equal(await card('designer').locator('[data-count=total]').innerText(),'1')
    assert.match(await card('backend').innerText(),/生成预约接口/)
    assert.match(await card('backend').innerText(),/定义预约数据模型/)
    assert.equal(await page.locator('.agent-card .el-progress').count(),0)
    await shot('agents-assigned')
    await page.setViewportSize({width:390,height:844})
    assert(await page.locator('.agent-card').evaluateAll(cards => cards.every(c => c.getBoundingClientRect().right <= innerWidth + 1 && c.scrollWidth <= c.clientWidth + 1)))
    await statusIs('tester','未分配'); await shot('agents-mobile')
    await page.setViewportSize({width:1440,height:970})
    await nav(page,'工作流'); await stage(page,'待审批'); await checkSaved('pending')
    assert.equal(await page.locator('.workflow-overview').count(),0)
    assert.deepEqual(detailCalls,[])
    await taskNode('T-3').getByRole('button').click()
    const detail = page.getByTestId('task-detail')
    await detail.getByText('开发预约表单',{exact:true}).waitFor()
    assert.match(await detail.innerText(),/frontend_web/)
    assert.match(await detail.innerText(),/T-1, T-2/)
    assert.doesNotMatch(await detail.innerText(),/尝试次数|执行耗时/)
    assert.deepEqual(await detail.locator('code').allTextContents(), plan[2].deliverables)
    await shot('workflow-plan')
    const phaseSummary = page.getByTestId('phase-summary')
    assert.equal(await phaseSummary.count(),2)
    await phaseSummary.filter({hasText:'原型审核'}).click()
    await page.getByTestId('design-detail').getByText(/阶段状态：待审批/).waitFor()
    await page.setViewportSize({width:390,height:844})
    await page.getByTestId('mobile-phases').locator('[data-role=manager]').click()
    await page.getByTestId('planning-detail').getByText('开发计划已保存').waitFor()
    const list = page.getByTestId('task-list')
    await list.locator('summary').click()
    const roleFilter = list.getByTestId('task-role-filter')
    await roleFilter.selectOption('backend')
    assert.equal(await list.locator('button').count(),2)
    assert.equal(await list.locator('button[data-role=backend]').count(),2)
    assert.match(await list.getByTestId('task-rows').innerText(),/后端开发/)
    assert.equal(await roleFilter.locator('option[value=tester]').count(),0)
    await checkSaved('pending') // role filters cannot alter the real dependency graph
    await roleFilter.selectOption('')
    assert.equal(await list.locator('button').count(),4)
    await list.locator('[data-task-id="T-2"]').click()
    await detail.getByText('design/tokens.json').waitFor()
    assert(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth + 1))
    await shot('workflow-plan-mobile')
    await page.setViewportSize({width:1440,height:970})
  })
  await step('late plan A → B → A, no inferred review for a designer task, stale revision is not unassigned', async () => {
    const held = {arrived:Promise.withResolvers(), release:Promise.withResolvers(), done:Promise.withResolvers()}
    holdPlan = held
    const sent = page.waitForRequest(origin + '/api/jobs/' + id + '/plan-summary')
    await update('awaiting_approval'); await sent; await held.arrived.promise
    await pick(page,new RegExp(plainId))
    await page.locator(`[data-testid=planning-node][data-job-id="${plainId}"]`).waitFor()
    await taskNode('T-2').waitFor()
    assert.equal(await design.count(),0); assert.equal(await page.getByTestId('task-node').count(),1)
    assert.equal(await page.getByTestId('task-detail').count(),0)
    await pick(page,new RegExp(id)); await checkSaved('pending')
    held.release.resolve(); await held.done.promise
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
    assert.doesNotMatch(await page.locator('.main').innerText(),/不应显示的迟到标题/)
    malformed=true; await update('awaiting_approval'); await page.getByTestId('plan-error').waitFor()
    assert.equal(await page.getByTestId('task-node').count(),0)
    assert.equal(await node.getAttribute('data-status'),'completed')
    await nav(page,'Agent 中心'); await statusIs('backend','分配未知'); await statusIs('tester','分配未知')
    assert.doesNotMatch(await page.locator('.agent-grid:visible').innerText(),/错误版本的标题|未分配/)
    malformed=false; await update('awaiting_approval'); await statusIs('backend','待执行')
    await page.getByTestId('plan-error').waitFor({state:'hidden'})
  })
  await step('prototype is a distinct review; its failure never turns the manager or planned tasks red', async () => {
    await update('design_queued',{},'design_queued'); await stage(page,'设计排队中')
    await update('designing',{},'designing'); await stage(page,'设计中')
    await page.locator('.agent-card').filter({hasText:'设计师'}).getByText('设计中',{exact:true}).waitFor()
    await update('failed',{},'failed'); await statusIs('designer','设计失败')
    await statusIs('manager','已完成'); await statusIs('backend','待执行')
    assert.equal(await card('designer').locator('[data-count=completed]').innerText(),'0')
    assert.match(await card('designer').innerText(),/整理设计变量/)
    assert.match(await card('designer').innerText(),/开发任务.*重试/)
    assert.match(await page.locator('.job-stage').innerText(),/原型设计失败.*开发任务/)
    await shot('agents-design-failed')
    await nav(page,'工作流'); await checkSaved('failed'); assert.match(await design.innerText(),/设计失败/)
    await design.click(); await page.getByTestId('design-detail').getByText(/设计失败/).waitFor()
    await shot('workflow-design-failed')
    await update('awaiting_design',{},'awaiting_design'); await stage(page,'待确认原型'); await checkSaved('awaiting_design')
    await update('awaiting_start',{},'completed'); await stage(page,'待启动开发'); await checkSaved('completed')
    assert.deepEqual(detailCalls,[])
    assert.equal(await page.locator('.vue-flow__edge.animated').count(),0)
    await update('approved',{},'completed'); await stage(page,'等待开发'); await checkSaved('completed')
    await update('developing',{project_id:id}); await stage(page,'开发中')
    assert.deepEqual(detailCalls,[])
  })
  await step('automatic switch to a new record; manual choice survives refresh and real tasks take over once', async () => {
    jobs.unshift({...job,id:nextId,title:'更新的项目',project_id:null,has_plan:false,status:'queued',created_at:'2026-02-01T08:30:00+08:00'})
    await update('developing'); await checkStageNode(nextId,'queued')
    await pick(page,new RegExp(id)); await stage(page,'开发中')
    await update('developing')
    folders = [{ ...legacy, id, status:'running', total:4,completed:2,running:1,pending:1,progress:50,
      agents:{backend:{total:2,running:1,completed:1,failed:0,progress:50,current_tasks:[task.title]},
        designer:{total:1,running:0,completed:1,failed:0,progress:100,current_tasks:[]},
        frontend_web:{total:1,pending:1,running:0,completed:0,failed:0,progress:0,current_tasks:[]}} }, legacy]
    await checkSaved('completed','workspace')
    await page.locator('.node-title').filter({hasText:task.title}).first().waitFor()
    await pick(page,new RegExp(id),false)
    await pick(page,/job_fedcba9876543210/,false)
    await page.locator('.job-stage').getByText(id,{exact:true}).waitFor()
    assert.equal(await node.count(),1)
    assert.equal(await taskNode('T-1').getAttribute('data-status'),'running')
    assert.equal(await taskNode('T-2').getAttribute('data-status'),'completed')
    await taskNode('T-1').getByRole('button').click()
    const taskDetail = page.getByTestId('task-detail')
    await taskDetail.getByText('backend/reservations.ts').waitFor()
    assert.match(await taskDetail.innerText(),/执行耗时：210 ms/)
    assert.match(await page.locator('.workflow-overview').innerText(),/2\/4 个节点完成/)
    await shot('graph')
    await nav(page,'Agent 中心'); await statusIs('manager','已完成'); await statusIs('backend','运行中')
    assert.equal(await card('backend').locator('[data-count=completed]').innerText(),'1')
    assert.equal(await card('backend').locator('[data-count=total]').innerText(),'2')
    assert.match(await card('backend').innerText(),/当前任务/)
    assert.match(await card('backend').innerText(),/生成预约接口/)
    await card('designer').getByText(/设计原型已完成/).waitFor()
    await shot('agents-running')
    await nav(page,'项目管理')
    await page.getByTestId('project-detail').waitFor()
    assert.equal(await projectRow(id).count(),1)
    assert.equal(await projectRow(id).getAttribute('data-ready'),'true')
    assert.equal(await projectRow(id).locator('[data-count=total]').innerText(),'4')
    assert.equal(await projectRow(id).locator('.el-progress').count(),1)
    assert.equal(await page.getByTestId('project-detail').getAttribute('data-project-id'),id)
    await page.getByTestId('project-detail').getByText(task.title,{exact:true}).first().waitFor()
    await nav(page,'工作流')
    await checkSaved('completed','workspace')
    await update('testing'); await stage(page,'测试中')
    await update('paused'); await stage(page,'已暂停')
    await checkSaved('completed','workspace')
    assert.equal(await taskNode('T-1').getAttribute('data-status'),'paused')
    assert.equal(await page.locator('.vue-flow__edge.animated').count(),0)
    await nav(page,'Agent 中心'); await statusIs('manager','已完成')
    await page.locator('.agent-card').filter({hasText:'后端工程师'}).getByText('已暂停',{exact:true}).waitFor()
    assert.equal(await page.locator('.agent-card').getByText('运行中',{exact:true}).count(),0)
    // The workspace still reports one running node: a stage boundary must win
    // without losing the finished tasks or creating a failure/active edge.
    await update('stage_waiting'); await stage(page,'等待阶段环境'); await statusIs('backend','等待阶段环境')
    await statusIs('manager','已完成'); await statusIs('designer','已完成')
    assert.equal(await card('backend').locator('[data-count=completed]').innerText(),'1')
    assert.match(await card('backend').innerText(),/上次记录的任务/)
    assert.doesNotMatch(await card('backend').innerText(),/运行中|当前任务|任务失败/)
    await nav(page,'工作流'); await stage(page,'等待阶段环境'); await checkSaved('completed','workspace')
    assert.equal(await taskNode('T-1').getAttribute('data-status'),'stage_waiting')
    assert.equal(await taskNode('T-2').getAttribute('data-status'),'completed')
    assert.match(await page.locator('.workflow-overview').innerText(),/等待阶段环境/)
    assert.equal(await page.locator('.vue-flow__edge.animated').count(),0)
    await nav(page,'项目管理'); await stage(page,'等待阶段环境')
    assert.equal(await projectRow(id).locator('[data-count=running]').innerText(),'0')
    assert.equal(await projectRow(id).locator('[data-count=completed]').innerText(),'2')
    assert.doesNotMatch(await projectRow(id).innerText(),/运行中|stage_waiting/)
    for (const [status,label,auto] of [['quota_waiting','等待额度重置',true],['rate_waiting','等待限流解除',false]]) {
      await update(status,{auto_resume:auto,resume_at:Math.floor(Date.now()/1000)+120})
      await stage(page,label)
      await page.getByTestId('project-detail').getByText(label,{exact:true}).waitFor()
      assert.equal(await projectRow(id).locator('[data-count=running]').innerText(),'0')
      assert.equal(await projectRow(id).locator('[data-count=completed]').innerText(),'2')
      assert.doesNotMatch(await projectRow(id).innerText(),/运行中|quota_waiting|rate_waiting/)
      assert.equal(await page.getByTestId('resume-at').count(),auto ? 1 : 0)
      if (auto) assert.match(await page.getByTestId('resume-at').innerText(),/已授权自动尝试[\s\S]*还剩/)
      await nav(page,'Agent 中心'); await stage(page,label); await statusIs('backend',label)
      await statusIs('manager','已完成'); await statusIs('designer','已完成')
      assert.equal(await card('backend').locator('[data-count=completed]').innerText(),'1')
      assert.doesNotMatch(await card('backend').innerText(),/运行中|当前任务|任务失败/)
      await nav(page,'工作流'); await stage(page,label); await checkSaved('completed','workspace')
      assert.equal(await taskNode('T-1').getAttribute('data-status'),status)
      assert.equal(await taskNode('T-2').getAttribute('data-status'),'completed')
      assert((await page.locator('.workflow-overview').innerText()).includes(label))
      assert.equal(await page.locator('.vue-flow__edge.animated').count(),0)
      await nav(page,'项目管理'); await stage(page,label)
    }
    await nav(page,'Agent 中心')
    await update('awaiting_start'); await statusIs('backend','待启动开发')
    assert.equal(await card('backend').locator('[data-count=completed]').innerText(),'1')
    assert.equal(await page.locator('.agent-card').getByText('运行中',{exact:true}).count(),0)
    await update('approved'); await statusIs('backend','等待开发')
    assert.equal(await card('backend').locator('[data-count=completed]').innerText(),'1')
    await statusIs('designer','已完成')
    await nav(page,'工作流'); await checkSaved('completed','workspace')
    assert.equal(await taskNode('T-1').getAttribute('data-status'),'approved')
    assert.equal(await taskNode('T-2').getAttribute('data-status'),'completed')
    assert.equal(await page.locator('.vue-flow__edge.animated').count(),0)
    await update('cancelled'); await stage(page,'已取消')
  })
  await step('late legacy graph cannot overwrite another selection; malformed feed recovers; mobile layout fits', async () => {
    await nav(page,'工作流')
    await page.locator('.node-title').filter({hasText:task.title}).first().waitFor()
    holdLegacy = Promise.withResolvers()
    const sent = page.waitForRequest(origin + '/api/projects/browser/lifecycle')
    await pick(page,/^browser$/); await sent
    await pick(page,/job_fedcba9876543210/)
    await stage(page,'排队中')
    holdLegacy.resolve(); holdLegacy = null
    breakList = true; await update('cancelled')
    await page.getByTestId('workflow-monitor-error').filter({hasText:/任务状态暂时无法更新/}).waitFor()
    await stage(page,'排队中')
    breakList = false; await update('cancelled')
    await page.getByTestId('workflow-monitor-error').filter({hasText:/任务状态暂时无法更新/}).waitFor({state:'hidden'})
    await checkStageNode('job_fedcba9876543210','queued')
    assert.equal(await page.getByTestId('planning-detail').count(),0)
    await page.setViewportSize({width:390,height:844})
    await shot('mobile')
    assert.equal(await page.locator('.job-stage').evaluate(e => e.scrollWidth <= e.clientWidth + 1 && e.getBoundingClientRect().right <= innerWidth),true)
    await page.setViewportSize({width:1440,height:970})
    await pick(page,/^browser$/)
    await page.locator('.node-title').filter({hasText:'旧项目任务'}).first().waitFor()
    assert.equal(await node.count(),0); assert.equal(await design.count(),0)
    assert.equal(await page.getByTestId('task-node').count(),1)
    await nav(page,'Agent 中心')
    await page.locator('.main .el-select:visible').getByText('browser',{exact:true}).waitFor()
    assert.equal(await page.locator('.job-stage').count(),0)
  })
  await step('Projects drops a late folder response and shares the new selection with workflow', async () => {
    holdLegacy = Promise.withResolvers()
    const sent = page.waitForRequest(origin + '/api/projects/browser')
    await nav(page,'项目管理'); await sent
    await projectRow('job_fedcba9876543210').getByRole('button').click()
    await page.getByTestId('workspace-pending').waitFor()
    holdLegacy.resolve(); holdLegacy = null
    await page.locator('.job-stage code').filter({hasText:'job_fedcba9876543210'}).waitFor()
    assert.equal(await page.getByTestId('project-detail').count(),0)
    await nav(page,'工作流'); await checkStageNode('job_fedcba9876543210','queued')
    assert(!detailCalls.includes('job_fedcba9876543210'))
  })
  await step('fit keeps a wide plan in the phone viewport without losing its task list', async () => {
    await page.setViewportSize({width:390,height:844})
    Object.assign(jobs.find(row=>row.id===nextId),{has_plan:true,status:'awaiting_approval'})
    await page.evaluate(()=>{const c=new BroadcastChannel('ai-studio:job-created');c.postMessage('refresh');c.close()})
    await page.waitForFunction(()=>document.querySelectorAll('.vue-flow__edge').length===39)
    await page.getByTestId('fit-workflow').click()
    await page.waitForFunction(()=>{
      const b=document.querySelector('[data-testid=workflow-canvas]').getBoundingClientRect()
      const nodes=[...document.querySelectorAll('.vue-flow__node')]
      return nodes.length===41 && nodes.every(n=>{
        const a=n.getBoundingClientRect()
        return a.width>0 && a.left>=b.left-1 && a.right<=b.right+1 && a.top>=b.top-1 && a.bottom<=b.bottom+1
      })
    })
    await page.getByTestId('phase-summary').filter({hasText:'已完成'}).click()
    await page.getByTestId('planning-detail').waitFor()
    await page.getByTestId('task-list').locator('summary').click()
    await page.locator('[data-testid=task-rows] button[data-task-id=W39]').click()
    assert.equal(await page.getByTestId('task-dependencies').innerText(),'依赖任务：W38')
    assert.equal(await page.getByTestId('task-node').count(),40)
    assert.equal(await page.locator('.vue-flow__edge').count(),39)
  })
  assert.ok(issued > 2)
  assert.deepEqual([...new Set(planCalls)].sort(),[id,plainId,nextId].sort())
  assert.deepEqual(posts, ['/api/jobs'])
  assert.deepEqual(errors,[])
})
