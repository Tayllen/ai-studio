// Exercise the real mounted app in three tabs. No listener, real jobs or keys.
import test from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { chromium } from 'playwright-core'
import { assets, origin, release, reply } from './fixtures.mjs'

const nav = (p, name) => p.locator('.sidebar .nav').getByText(name, {exact:true}).click()
const button = (p, name) => p.getByRole('button', { name, exact:true })
const created = '2026-01-01T08:30:00+08:00'
const job = { id:'job_abcd1234abcd1234', title:'新项目 · 案例 A', status:'queued', project_id:null,
  created_at:created, updated_at:created, has_plan:false, failure_kind:null }
const old = { id:'browser', title:'历史订单', status:'completed', project_id:'browser', has_plan:true,
  created_at:'2025-01-01T08:30:00+08:00', updated_at:created }
const roles = ['manager','backend','tester'].map(role => ({role,name:role}))

async function selectProject(p, name) {
  await p.locator('.main .el-select:visible').click()
  await p.getByRole('option', {name}).click()
}

test('a successful job creation is the current project, not a fallback workspace', {timeout:72000}, async t => {
  const files = await assets(), errors = [], key = randomUUID(), writes = [], reads = []
  const browser = await chromium.launch({headless:true, chromiumSandbox:true, timeout:15000})
  t.after(() => browser.close())
  const ctx = await browser.newContext({offline:true,serviceWorkers:'block',reducedMotion:'reduce',viewport:{width:1440,height:960}})
  ctx.setDefaultTimeout(7000)
  const hold = Promise.withResolvers(), started = Promise.withResolvers()
  let jobs = [old], delay = true
  const detail = { ...old, requirement:'旧详情不得残留', plan:{tasks:[]} }
  await ctx.routeWebSocket('**/*', async ws => { errors.push('socket'); await ws.close() })
  await ctx.route('**/*', async route => {
    const r = route.request(), data = {url:r.url(), method:r.method(), headers:r.headers(), body:r.postData()}
    const u = new URL(data.url), path = u.pathname + u.search, auth = data.headers['x-ai-studio-key']
    if (u.origin !== origin || data.url.includes(key) || data.body?.includes(key)) {
      errors.push('unexpected destination or key'); return route.abort()
    }
    if (data.method === 'POST' && path === '/api/jobs' && auth === undefined) {
      if (JSON.parse(data.body).requirement !== 'private-fixture') errors.push('wrong requirement')
      writes.push(path); jobs = [job, old]
      return route.fulfill({status:201,json:{...job, requirement:'private-fixture'}})
    }
    if (data.method === 'GET' && !auth) {
      reads.push(path)
      if (['/api/jobs','/api/jobs?monitor=true'].includes(path)) return route.fulfill({json:{jobs}})
      if (path === '/api/jobs/browser') return route.fulfill({json:detail})
      if (path === '/api/jobs/browser/workflow') return route.fulfill({json:{workflow:null}})
      if (path === '/api/designs') return route.fulfill({json:{jobs:[{...old,versions:[],approved_version:null}]}})
      if (path === '/api/agents') return route.fulfill({json:roles})
      if (delay && path === release) { started.resolve(); await hold.promise }
    }
    const response = reply(files,key,data)
    if (!response || data.method !== 'GET') {errors.push('unexpected '+path);return route.abort()}
    return route.fulfill(response)
  })
  const open = async name => {
    const p = await ctx.newPage()
    p.on('pageerror', err => errors.push(err.name))
    p.on('console', event => { if (event.type() === 'error') errors.push(event.text().replaceAll(key,'[redacted]').slice(0,100)) })
    await p.goto(origin)
    await p.getByTestId('overview-stage').filter({hasText:'历史订单'}).waitFor()
    await nav(p,name)
    return p
  }
  t.after(()=>{hold.resolve();if(errors.length)t.diagnostic(JSON.stringify(errors))})
  const [p,q,d] = await Promise.all(['开发任务','编译与测试','交付中心'].map(open))
  await started.promise
  await q.getByRole('tab',{name:'质量验收'}).click();await button(q,'查看详情').click()
  const policy = q.getByRole('region',{name:'需求测试门槛'})
  await policy.waitFor()
  await button(p,'详情').click();await p.getByText('旧详情不得残留',{exact:true}).first().waitFor()
  await t.test('cancel preserves the old binding; a successful create replaces all selected contexts', async () => {
    await button(p,'新建开发项目').click()
    const dialog = p.locator('.el-dialog:visible')
    await dialog.locator('input').fill(job.title);await dialog.locator('textarea').fill('private-fixture')
    await button(dialog,'取消').click();await dialog.waitFor({state:'hidden'})
    assert.equal(writes.length,0);assert.match(await p.getByTestId('development-current').innerText(),/历史订单/)
    await button(p,'新建开发项目').click()
    await dialog.locator('input').fill(job.title);await dialog.locator('textarea').fill('private-fixture')
    await button(dialog,'提交开发需求').click();await dialog.waitFor({state:'hidden'})
    assert.equal(await p.locator('input[type=password]:visible').count(),0)
    await p.getByTestId('development-current').filter({hasText:job.id}).waitFor()
    await q.getByTestId('quality-empty').waitFor();await policy.waitFor({state:'hidden'})
    await d.getByTestId('delivery-empty').waitFor()
    delay=false;hold.resolve()
    assert.equal(await d.locator('select[aria-label="交付当前项目"]').inputValue(),job.id)
    assert.doesNotMatch(await p.locator('.main').innerText(),/旧详情不得残留|private-fixture/)
    assert.equal(await q.locator('.quality-card').getByText('暂无报告',{exact:true}).count(),5)
    assert.equal(await button(q,'查看详情').count(),0)
    assert.equal(await d.locator('.detail,.totals,.release').count(),0)
    assert.equal(await button(d,'下载 ZIP').count(),0)
    assert.deepEqual(writes,['/api/jobs'])
  })
  await t.test('overview, projects, design, agents and workflow all stay on the new pre-workspace job', async () => {
    await nav(p,'全局总览');await p.getByTestId('overview-stage').filter({hasText:job.title}).waitFor()
    await nav(p,'项目管理');await p.locator(`[data-project-id="${job.id}"].current`).waitFor()
    await nav(p,'设计中心');await p.getByTestId('design-current').filter({hasText:job.id}).waitFor()
    await p.getByText(/当前项目暂无设计记录/).waitFor()
    assert.equal(await p.locator('.design-center iframe').count(),0)
    await nav(p,'Agent 中心');await p.locator('.job-stage').filter({hasText:job.id}).waitFor()
    await nav(p,'工作流');await p.locator(`[data-role=manager][data-job-id="${job.id}"]`).waitFor()
    await nav(p,'交付中心');await p.getByTestId('delivery-empty').waitFor()
    await nav(p,'编译与测试');await p.getByTestId('quality-empty').waitFor()
    assert(!reads.some(url=>url.includes('/api/quality/'+job.id) || url.includes('/api/projects/'+job.id)))
    assert.equal(await d.locator('.detail,.totals,.release').count(),0)
  })
  await t.test('manual history stays selected across polls and reload, reselecting empty clears reports again', async () => {
    await selectProject(p,/历史订单/)
    await p.getByRole('tab',{name:'质量验收'}).click();await button(p,'查看详情').waitFor()
    await nav(p,'交付中心');await p.locator('.detail .verified').waitFor()
    await p.evaluate(()=>{const c=new BroadcastChannel('ai-studio:job-created');c.postMessage('refresh');c.close()})
    await p.reload();await p.getByTestId('overview-stage').filter({hasText:old.title}).waitFor()
    await nav(p,'交付中心');await p.locator('.detail .verified').waitFor()
    await p.locator('select[aria-label="交付当前项目"]').selectOption(job.id)
    await p.getByTestId('delivery-empty').waitFor();await nav(p,'编译与测试');await p.getByTestId('quality-empty').waitFor()
    await p.reload();await p.getByTestId('overview-stage').filter({hasText:job.title}).waitFor()
    assert.equal(await p.evaluate(k=>[k,'private-fixture','旧详情不得残留'].some(s=>JSON.stringify([sessionStorage,localStorage]).includes(s)),key),false)
    assert.deepEqual(writes,['/api/jobs']);assert.deepEqual(errors,[])
  })
  await t.test('all-history is explicit; returning to the same project or creating in a peer clears that scope', async () => {
    const scope = d.locator('select[aria-label="交付当前项目"]')
    await scope.selectOption(''); await d.locator('.detail .verified').waitFor()
    assert.equal(await d.locator('.totals').count(),1)
    await scope.selectOption(job.id); await d.getByTestId('delivery-empty').waitFor()
    assert.equal(await d.locator('.detail,.totals,.release').count(),0)
    await scope.selectOption(''); await d.locator('.detail .verified').waitFor()
    const newer = {...job, id:'job_0000111122223333',title:'新项目 · 案例 B',created_at:'2026-02-01T08:00:00+08:00'}
    jobs = [newer,...jobs]
    await p.evaluate(()=>{const c=new BroadcastChannel('ai-studio:job-created');c.postMessage('refresh');c.close()})
    await d.getByTestId('delivery-empty').waitFor()
    assert.equal(await scope.inputValue(),newer.id)
    assert.equal(await d.locator('.detail,.totals,.release').count(),0)
    assert.deepEqual(writes,['/api/jobs']);assert.deepEqual(errors,[])
  })
  await t.test('failed first monitor read does not make existing jobs look new; an in-flight creation still wins', async () => {
    const peer = await ctx.newPage()
    peer.on('pageerror',err=>errors.push(err.name))
    peer.on('console',event=>{if(event.type()==='error')errors.push(event.text().slice(0,100))})
    await peer.addInitScript(id=>sessionStorage.setItem('ai-studio:current-project',id),old.id)
    const arrived = Promise.withResolvers(), release = Promise.withResolvers()
    let attempts = 0, slow = false
    await peer.route(url=>url.origin===origin && url.pathname+url.search==='/api/jobs?monitor=true',async route=>{
      assert.equal(route.request().method(),'GET')
      if (++attempts===1) return route.fulfill({json:{jobs:null}})
      const snapshot = jobs
      if (slow) { slow=false;arrived.resolve();await release.promise }
      return route.fulfill({json:{jobs:snapshot}})
    })
    try {
      await peer.goto(origin)
      await peer.getByText(/任务状态暂时无法更新/).waitFor()
      await peer.getByTestId('overview-stage').filter({hasText:old.title}).waitFor()
      assert(attempts>=2)
      slow=true
      await peer.reload({waitUntil:'domcontentloaded'});await arrived.promise
      const newest = {...job,id:'job_0000111122224444',title:'新项目 · 案例 C',created_at:'2026-03-01T08:00:00+08:00'}
      jobs=[newest,...jobs]
      await peer.evaluate(async()=>{
        const done=Promise.withResolvers(),sender=new BroadcastChannel('ai-studio:job-created'),receiver=new BroadcastChannel('ai-studio:job-created')
        receiver.onmessage=()=>done.resolve();sender.postMessage('refresh');await done.promise;sender.close();receiver.close()
      })
      release.resolve()
      await peer.getByTestId('overview-stage').filter({hasText:newest.title}).waitFor()
      assert.equal(await peer.evaluate(()=>sessionStorage.getItem('ai-studio:current-project')),newest.id)
    } finally { release.resolve();await peer.close() }
    assert.deepEqual(writes,['/api/jobs']);assert.deepEqual(errors,[])
  })
})
