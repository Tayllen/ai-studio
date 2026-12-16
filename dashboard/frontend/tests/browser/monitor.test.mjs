// Real Vue application in Chromium. Requests never leave the test context.
import test from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { mkdir, mkdtemp } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'
import { assets, origin, reply } from './fixtures.mjs'

const nav = (p, name) => p.locator('.sidebar .nav').getByText(name, { exact: true }).click()
const button = (p, name) => p.getByRole('button', { name, exact: true })
const stage = (p, name) => p.locator('.job-stage').getByText(name, { exact: true }).waitFor()
const id = 'job_0123456789abcdef', title = '示例 · 门店预约管理', key = randomUUID()
const now = '2026-01-01T08:30:00+08:00'
const job = { id, title, status:'queued', created_at:now, updated_at:now, project_id:null, has_plan:false, failure_kind:null }
const legacy = { id:'browser', agents:{}, total:1, running:0, completed:1, progress:100, status:'generated' }
const task = { id:'T-1', dependencies:[], role:'backend', status:'running', attempts:1, title:'生成预约接口' }
const life = { generation:{ completed:0, total:1 }, deliveries:[], workflow:null }
const roles = [{ role:'manager', name:'项目经理' }, { role:'designer', name:'设计师' }, { role:'backend', name:'后端工程师' }]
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
  const files = await assets(), errors = [], posts = [], detailCalls = []
  const base = fileURLToPath(new URL('../../test-results/', import.meta.url))
  await mkdir(base, {recursive:true, mode:0o700})
  const dir = await mkdtemp(base + 'monitor-')
  t.diagnostic(`Evidence: ${dir}`)
  const browser = await chromium.launch({headless:true, chromiumSandbox:true, timeout:15000})
  t.after(() => browser.close())
  const ctx = await browser.newContext({serviceWorkers:'block', reducedMotion:'reduce', viewport:{width:1440,height:970}})
  ctx.setDefaultTimeout(6500)
  let jobs = [], folders = [legacy], holdList, holdLegacy, issued = 0, breakList = false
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
      if (data.method === 'POST' && path === '/api/jobs' && auth === key) {
        const body = JSON.parse(data.body)
        if (body.title !== title || body.requirement !== 'private-fixture') errors.push('incorrect submission')
        jobs = [job]; posts.push(path)
        return route.fulfill({status:201, json:{...job, requirement:body.requirement}})
      }
      if (data.method === 'GET' && !auth) {
        if (path === '/api/jobs') return route.fulfill({json:{jobs}})
        if (path === '/api/jobs?monitor=true') {
          issued++
          if (holdList) await holdList.promise
          return route.fulfill({json:breakList ? {} : {jobs}})
        }
        if (path === '/api/projects') return route.fulfill({json:{projects:folders, unavailable:[]}})
        if (path === '/api/agents') return route.fulfill({json:roles})
        for (const folder of folders) {
          const base = '/api/projects/' + folder.id
          if (path === base || path === base + '/lifecycle') {
            detailCalls.push(folder.id)
            if (folder.id === legacy.id && holdLegacy) await holdLegacy.promise
            const title = folder.id === id ? task.title : '旧项目任务'
            return route.fulfill({json:path === base ? {tasks:[{...task, title}]} : {...life, project_id:folder.id}})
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
  const update = async (status, patch = {}) => {
    Object.assign(job, { status }, patch)
    // Simulate a cross-tab invalidation; no business data is broadcast.
    await page.evaluate(() => { const c = new BroadcastChannel('ai-studio:job-created'); c.postMessage('refresh'); c.close() })
  }
  await t.test('two tabs: submit, immediate cache, notify without changing an existing selection', async () => {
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
    await button(dialog,'提交开发需求').click()
    await page.locator('.el-message-box:visible input[type=password]').fill(key)
    await button(page,'确认').click()
    await page.locator('.el-table').getByText(title).waitFor()
    await other.waitForFunction(() => window.notices.length)
    assert.deepEqual(await other.evaluate(() => window.notices), ['refresh'])
    await pick(other, new RegExp(id), false)
    assert.equal(await other.locator('.job-stage').count(),0)
    holdList = Promise.withResolvers()
    await nav(page,'Agent 中心')
    await stage(page,'排队中') // the list response is still held
    await page.locator('.agent-card').filter({hasText:'项目经理'}).getByText('规划排队中').waitFor()
    assert.doesNotMatch(await page.locator('.main').innerText(),/private-fixture/)
    holdList.resolve(); holdList = null
    await other.close()
  })
  await t.test('Projects shows the early job and a legacy folder; a queued manager is not a running task', async () => {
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
  await t.test('ordinary polling shows planning and failure before files exist; no invented DAG or counters', async () => {
    job.status = 'planning'
    await stage(page,'规划中')
    await page.locator('.agent-card').filter({hasText:'项目经理'}).getByText('规划中',{exact:true}).waitFor()
    assert.equal(await page.locator('.agent-card .el-progress').count(),0)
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
    await page.getByText(/任务状态暂时无法更新/).waitFor()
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
  await t.test('review and designer steps; same-ID graph appears only after attachment; updates preserve selection', async () => {
    await update('awaiting_approval',{failure_kind:null,has_plan:true}); await stage(page,'待审批')
    await nav(page,'工作流'); await checkStageNode(id,'awaiting_approval')
    await nav(page,'Agent 中心')
    await update('design_queued'); await stage(page,'设计排队中')
    await update('designing'); await stage(page,'设计中')
    await page.locator('.agent-card').filter({hasText:'设计师'}).getByText('设计中',{exact:true}).waitFor()
    await nav(page,'工作流')
    await update('awaiting_design'); await stage(page,'待确认原型'); await checkStageNode(id,'awaiting_design','designer')
    await update('approved'); await stage(page,'等待开发')
    await update('developing',{project_id:id}); await stage(page,'开发中')
    assert.deepEqual(detailCalls,[])
    jobs.unshift({...job, id:'job_fedcba9876543210', project_id:null, status:'queued'})
    folders = [{ ...legacy, id, status:'running', running:1, agents:{backend:{total:1,running:1,completed:0,failed:0,progress:0,current_tasks:[task.title]}} }, legacy]
    await page.locator('.node-title').filter({hasText:task.title}).first().waitFor()
    await pick(page,new RegExp(id),false)
    await pick(page,/job_fedcba9876543210/,false)
    await page.locator('.job-stage').getByText(id,{exact:true}).waitFor()
    assert.equal(await node.count(),0)
    await shot('graph')
    await nav(page,'项目管理')
    await page.getByTestId('project-detail').waitFor()
    assert.equal(await projectRow(id).count(),1)
    assert.equal(await projectRow(id).getAttribute('data-ready'),'true')
    assert.equal(await projectRow(id).locator('[data-count=total]').innerText(),'1')
    assert.equal(await projectRow(id).locator('.el-progress').count(),1)
    assert.equal(await page.getByTestId('project-detail').getAttribute('data-project-id'),id)
    await page.getByTestId('project-detail').getByText(task.title,{exact:true}).first().waitFor()
    await nav(page,'工作流')
    await page.locator('.node-title').filter({hasText:task.title}).first().waitFor()
    await update('testing'); await stage(page,'测试中')
    await update('paused'); await stage(page,'已暂停')
    await nav(page,'Agent 中心')
    await page.locator('.agent-card').filter({hasText:'后端工程师'}).getByText('已暂停',{exact:true}).waitFor()
    assert.equal(await page.locator('.agent-card').getByText('运行中',{exact:true}).count(),0)
    await update('cancelled'); await stage(page,'已取消')
  })
  await t.test('late legacy graph cannot overwrite another selection; malformed feed recovers; mobile layout fits', async () => {
    await nav(page,'工作流')
    await page.locator('.node-title').filter({hasText:task.title}).first().waitFor()
    holdLegacy = Promise.withResolvers()
    const sent = page.waitForRequest(origin + '/api/projects/browser/lifecycle')
    await pick(page,/^browser$/); await sent
    await pick(page,/job_fedcba9876543210/)
    await stage(page,'排队中')
    holdLegacy.resolve(); holdLegacy = null
    breakList = true; await update('cancelled')
    await page.getByText(/任务状态暂时无法更新/).waitFor()
    await stage(page,'排队中')
    breakList = false; await update('cancelled')
    await page.getByText(/任务状态暂时无法更新/).waitFor({state:'hidden'})
    await checkStageNode('job_fedcba9876543210','queued')
    assert.equal(await page.getByTestId('planning-detail').count(),0)
    await page.setViewportSize({width:390,height:844})
    await shot('mobile')
    assert.equal(await page.locator('.job-stage').evaluate(e => e.scrollWidth <= e.clientWidth + 1 && e.getBoundingClientRect().right <= innerWidth),true)
    await page.setViewportSize({width:1440,height:970})
    await pick(page,/^browser$/)
    await page.locator('.node-title').filter({hasText:'旧项目任务'}).first().waitFor()
    await nav(page,'Agent 中心')
    await page.locator('.main .el-select:visible').getByText('browser',{exact:true}).waitFor()
    assert.equal(await page.locator('.job-stage').count(),0)
  })
  await t.test('Projects drops a late folder response and shares the new selection with workflow', async () => {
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
  assert.ok(issued > 2)
  assert.deepEqual(posts, ['/api/jobs'])
  assert.deepEqual(errors,[])
})
