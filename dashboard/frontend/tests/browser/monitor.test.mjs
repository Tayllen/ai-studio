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

test('Job ID available before the workspace in Agent center and Workflow', {timeout:75000}, async t => {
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
  await t.test('ordinary polling shows planning and failure before files exist; no invented DAG or counters', async () => {
    job.status = 'planning'
    await stage(page,'规划中')
    await page.locator('.agent-card').filter({hasText:'项目经理'}).getByText('规划中',{exact:true}).waitFor()
    assert.equal(await page.locator('.agent-card .el-progress').count(),0)
    await shot('agents-planning')
    await nav(page,'工作流')
    await stage(page,'规划中')
    await page.getByText('项目规划',{exact:true}).waitFor()
    assert.equal(await page.locator('.flow-container').count(),0)
    await shot('workflow-planning')
    Object.assign(job,{status:'failed', failure_kind:'timeout'})
    await stage(page,'规划失败')
    await page.locator('.job-stage').getByText(/模型请求超时/).waitFor()
    assert.deepEqual(detailCalls,[])
    await shot('workflow-timeout')
    await nav(page,'Agent 中心')
    await page.locator('.agent-card').filter({hasText:'项目经理'}).getByText('规划失败',{exact:true}).waitFor()
    assert.equal(await page.locator('.agent-card').getByText('运行中',{exact:true}).count(),0)
  })
  await t.test('review and designer steps; same-ID graph appears only after attachment; updates preserve selection', async () => {
    await update('awaiting_approval',{failure_kind:null,has_plan:true}); await stage(page,'待审批')
    await update('design_queued'); await stage(page,'设计排队中')
    await update('designing'); await stage(page,'设计中')
    await page.locator('.agent-card').filter({hasText:'设计师'}).getByText('设计中',{exact:true}).waitFor()
    await nav(page,'工作流')
    await update('awaiting_design'); await stage(page,'待确认原型')
    await update('approved'); await stage(page,'等待开发')
    await update('developing',{project_id:id}); await stage(page,'开发中')
    assert.deepEqual(detailCalls,[])
    jobs.unshift({...job, id:'job_fedcba9876543210', project_id:null, status:'queued'})
    folders = [{ ...legacy, id, status:'running', running:1, agents:{backend:{total:1,running:1,completed:0,failed:0,progress:0,current_tasks:[task.title]}} }, legacy]
    await page.locator('.node-title').filter({hasText:task.title}).first().waitFor()
    await pick(page,new RegExp(id),false)
    await pick(page,/job_fedcba9876543210/,false)
    await page.locator('.job-stage').getByText(id,{exact:true}).waitFor()
    await shot('graph')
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
    assert.equal(await page.locator('.flow-container').count(),0)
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
  assert.ok(issued > 2)
  assert.deepEqual(posts, ['/api/jobs'])
  assert.deepEqual(errors,[])
})
