// The browser and FastAPI communicate via a private pipe. No server, model, real data or live keys.
import test from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { mkdir, mkdtemp, readFile } from 'node:fs/promises'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { chromium } from 'playwright-core'
import { designContext } from './design-context.mjs'
import { assets, origin, reply } from './fixtures.mjs'

const root = fileURLToPath(new URL('../../../../', import.meta.url))
const button = (page, name) => page.getByRole('button', { name, exact: true })

test('Designer JSON → rendered API → sandboxed Vue comparison → keyless confirmation → explicit authorized start, without live services', { timeout: 90000 }, async t => {
  const files = await assets()
  const base = fileURLToPath(new URL('../../test-results/', import.meta.url))
  await mkdir(base, { recursive:true, mode:0o700 })
  const dir = await mkdtemp(`${base}design-integration-`)
  t.diagnostic(`Evidence: ${dir}`)
  const key = randomUUID()
  const bridge = spawn(process.env.DASHBOARD_PYTHON || `${root}dashboard/.venv/bin/python`,
    ['-B','-m','dashboard.backend.tests.design_bridge'], { cwd: root, stdio: ['pipe','pipe','inherit'] })
  const lines = createInterface({ input:bridge.stdout })[Symbol.asyncIterator]()
  const done = new Promise((resolve, reject) => { bridge.on('error', reject); bridge.on('exit', resolve) })
  t.after(async () => { bridge.stdin.end(); assert.equal(await done, 0) })
  bridge.stdin.write(key + '\n')
  let serial = Promise.resolve()
  const browser = await chromium.launch({ headless:true, chromiumSandbox:true, timeout:15000 })
  t.after(() => browser.close())
  const context = await designContext(browser, files, { viewport:{width:1640,height:1400},
    acceptDownloads:true, reducedMotion:'reduce' })
  context.setDefaultTimeout(8000)
  const errors = [], writes = []
  await context.routeWebSocket('**/*', async ws => { errors.push('unexpected WebSocket'); await ws.close() })
  await context.route('**/*', async route => {
    const req = route.request()
    const { origin: host, pathname: path } = new URL(req.url())
    const method = req.method(), headers = req.headers(), body = req.postData()
    const monitoring = method === 'GET' && !headers['x-ai-studio-key'] &&
      (req.url() === origin + '/api/jobs' || req.url() === origin + '/api/jobs?monitor=true' || /^\/api\/jobs\/job_[a-f0-9]{16}\/plan-summary$/.test(path))
    const start = method === 'POST' && /^\/api\/jobs\/job_[a-f0-9]{16}\/start$/.test(path)
    if (start ? headers['x-ai-studio-key'] !== key : headers['x-ai-studio-key'] !== undefined) {
      errors.push('wrong credential scope'); return route.abort()
    }
    if (host === origin && (path.startsWith('/api/designs') || monitoring || start) && !body?.includes(key) && !req.url().includes(key)) {
      const next = serial.then(async () => {
        const safeHeaders = method === 'POST' ? { 'Content-Type':'application/json', Origin:'http://127.0.0.1:7979' } : {}
        if (method === 'POST') writes.push(path.split('/').at(-1))
        if (start) {
          assert.deepEqual(Object.keys(JSON.parse(body)), ['updated_at'])
          safeHeaders['X-AI-Studio-Key'] = headers['x-ai-studio-key']
        }
        bridge.stdin.write(JSON.stringify({ path:path + new URL(req.url()).search, method, headers:safeHeaders, body }) + '\n')
        const row = await lines.next()
        if (row.done) throw Error('Design fixture closed unexpectedly')
        const response = JSON.parse(row.value)
        if (response.status !== 200) errors.push(`${method} ${path}: ${response.status}`)
        await route.fulfill({ ...response, body:Buffer.from(response.body, 'base64') })
      })
      serial = next.catch(error => { errors.push(error.message); return route.abort() })
      return serial
    }
    const response = reply(files, key, { url:req.url(),method,headers,body })
    if (response) return route.fulfill(response)
    errors.push('unexpected request'); return route.abort()
  })
  const page = await context.newPage()
  page.on('pageerror', error => errors.push([error.name,error.message,error.stack].join(' ').replaceAll(key,'[redacted]').slice(0,800)))
  page.on('console', msg => { if (msg.type() === 'error') errors.push('console error') })
  async function confirmWithoutKey(name) {
    await button(page,name).click()
    const box = page.locator('.el-message-box:visible')
    await box.waitFor()
    assert.equal(await box.locator('input[type=password]').count(),0)
    await button(box,'确认').click()
    await box.waitFor({state:'hidden'})
  }
  async function screenshot(name) {
    await page.evaluate(() => window.scrollTo(0,0))
    await page.screenshot({path:`${dir}/${name}.png`,animations:'disabled', fullPage:true})
  }
  async function verifyPlan(stage, statusLabel) {
    // Wait for the real monitor revision first, then read its plan over ASGI.
    await page.getByTestId('overview-stage').filter({hasText:statusLabel}).waitFor({state:'attached'})
    await page.locator('.sidebar .nav').getByText('工作流',{exact:true}).click()
    await page.locator('[data-testid=planning-node][data-status=completed]').waitFor()
    await page.locator(`[data-testid=design-stage-node][data-status=${stage}]`).waitFor()
    await page.locator('.vue-flow__edge[data-id="2:D1:F1"]').waitFor({state:'attached'})
    assert.equal(await page.locator('[data-testid=task-node][data-status=planned]').count(),2)
    assert.equal(await page.locator('.vue-flow__edge').count(),1)
    assert.doesNotMatch(await page.locator('.main').innerText(),/fictional, offline only/)
  }
  await page.goto(origin)
  await verifyPlan('awaiting_design','待确认原型')
  await page.locator('.sidebar .nav').getByText('设计中心',{exact:true}).click()
  await button(page,'预览原型').click()
  const frame = page.frameLocator('iframe').first()
  const prototype = page.locator('iframe').first()
  assert.equal(await prototype.getAttribute('sandbox'), '')
  await frame.getByText('查看书目',{exact:false}).click()
  await frame.getByText('返回书店').waitFor()
  assert.equal(page.url(), origin + '/')
  await page.getByLabel('改稿意见').fill('首页改用松绿色和杏色，加强荐读按钮。')
  await confirmWithoutKey('提交改稿')
  await page.getByText('主版本 · V2', {exact:true}).waitFor()
  await button(page,'预览原型').click()
  await page.getByLabel('手机 390').click()
  await frame.getByText('阅读本周推荐',{exact:false}).waitFor()
  await page.getByRole('combobox',{name:'对比版本',exact:true}).selectOption('1')
  await button(page,'加载对比').click()
  await page.frameLocator('iframe').last().getByText('查看书目',{exact:false}).waitFor()
  assert.equal(await page.locator('iframe').count(),2)
  await screenshot('compare')
  await page.getByRole('combobox',{name:'对比版本',exact:true}).selectOption('')
  const [download] = await Promise.all([page.waitForEvent('download'),button(page,'下载 HTML').click()])
  const filename = `${dir}/bookshop.html`
  await download.saveAs(filename)
  const text = await readFile(filename,'utf8')
  assert.ok(text.includes('Content-Security-Policy') && !text.includes(key) && !text.includes('<script'))
  const separate = await browser.newContext({ offline:true, javaScriptEnabled:false })
  const local = await separate.newPage()
  await local.goto(pathToFileURL(filename).href)
  await local.getByText('阅读本周推荐',{exact:false}).click({timeout:4000})
  await local.getByText('返回书店').waitFor({timeout:4000})
  await separate.close()
  for (const [device,width,height] of [['手机',390,844],['平板',768,1024],['桌面',1280,800]]) {
    await page.getByLabel(`${device} ${width}`).click()
    const [png] = await Promise.all([page.waitForEvent('download'),button(page,'导出 PNG').click()])
    const raw = await readFile(await png.path())
    assert.deepEqual([raw.readUInt32BE(16), raw.readUInt32BE(20)], [width,height])
    await png.saveAs(`${dir}/view-${width}.png`)
  }
  await screenshot('desktop')
  await confirmWithoutKey('确认设计')
  await page.locator('.design-center').getByText('待启动开发',{exact:true}).first().waitFor()
  assert.equal(writes.includes('start'),false)
  assert.equal(await page.locator('input[type=password]:visible').count(),0)
  assert.equal(await button(page,'提交改稿').count(),0)
  await button(page,'预览原型').click()
  await button(page,'对照成品截图').waitFor()
  const picker = page.getByLabel('选择成品截图')
  await picker.setInputFiles({ name:'invalid.png', mimeType:'image/png', buffer:Buffer.from('not-a-png') })
  await page.getByText(/请选择有效的 PNG/).waitFor()
  await picker.setInputFiles(`${dir}/view-1280.png`)
  await page.getByRole('img',{ name:'本机成品截图' }).waitFor()
  await screenshot('implementation-compare')
  await button(page,'移除截图').click()
  assert.equal(await page.getByRole('img',{ name:'本机成品截图' }).count(),0)
  await verifyPlan('completed','待启动开发')
  await page.locator('.sidebar .nav').getByText('开发任务',{exact:true}).click()
  const row = page.locator('.el-table__row').filter({hasText:'拾光书店'})
  await row.getByText('待启动开发',{exact:true}).waitFor()
  await screenshot('awaiting-start')
  assert.equal(writes.filter(name=>name==='approve').length,1)
  assert.equal(writes.includes('start'),false)
  const prompt = page.locator('.el-message-box:visible')
  const field = prompt.locator('input[type=password]')
  await button(row,'启动开发').click()
  await field.waitFor()
  assert.match(await prompt.innerText(),/拾光书店.*job_[0-9a-f]{16}/)
  assert.equal(await field.inputValue(),'')
  await field.fill('discard')
  await button(prompt,'取消').click();await prompt.waitFor({state:'hidden'})
  assert.equal(writes.includes('start'),false)
  await button(row,'启动开发').click();await field.waitFor()
  assert.equal(await field.inputValue(),'')
  await field.fill(key)
  await button(prompt,'启动开发').click()
  await row.getByText(/已授权.*排队中|正在开发/).waitFor()
  assert.equal(writes.filter(name=>name==='start').length,1)
  assert.equal(await page.evaluate(k=>JSON.stringify([localStorage,sessionStorage]).includes(k),key),false)
  assert.deepEqual(errors, [])
})
