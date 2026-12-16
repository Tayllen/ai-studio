import assert from 'node:assert/strict'
import test from 'node:test'
import { randomUUID } from 'node:crypto'
import { mkdir, mkdtemp, readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'
import { assets, origin } from './fixtures.mjs'
import { createDesignFixture } from './design-fixtures.mjs'
import { designContext } from './design-context.mjs'

const button = (scope, name) => scope.getByRole('button', { name, exact: true })
const combo = (page, name) => page.getByRole('combobox', { name, exact: true })
const routeBase = '/api/designs/review/'

test('design fixtures deny all credentials, non-current mutations, extra payload and arbitrary requests', () => {
  const key = randomUUID()
  const { reply, jobs, posts } = createDesignFixture(new Map(), key)
  const req = { url: origin + routeBase + 'preview', method: 'POST', headers: {}, body: '{"version":2}' }
  const [v2, v1] = jobs[0].versions
  for (const action of ['preview', 'approve', 'revise', 'snapshot']) {
    const body = {version: 2}
    if (action !== 'preview') body.sha256 = v2.sha256
    if (action === 'revise') body.feedback = '改稿'
    if (action === 'snapshot') Object.assign(body, {page:'home', width:390})
    const valid = { ...req, url: origin + routeBase + action, body: JSON.stringify(body) }
    for (const name of ['X-AI-Studio-Key', 'x-ai-studio-key', 'Authorization', 'Cookie']) {
      assert.equal(reply({ ...valid, headers: { [name]: key } }), null)
      assert.equal(reply({ ...valid, headers: { [name]: '' } }), null)
    }
    assert.equal(reply({ ...valid, body: JSON.stringify({...body,extra: true}) }), null)
  }
  for (const data of [ { ...req, url: req.url + '?k=' + key },
    { ...req, url: 'https://outside.invalid/' }, { ...req, body: JSON.stringify({ version: 2, page: key }) },
    { ...req, url: origin + '/api/designs', method: 'GET' },
    { ...req, url: origin + '/api/designs', method: 'GET', body: null, headers: { 'X-AI-Studio-Key': key } },
    { ...req, url: origin + '/api/jobs/review/start', body: '{}' },
    { ...req, url: origin + routeBase + 'revise', body: JSON.stringify({ version: 2, sha256: v2.sha256, feedback:'a'.repeat(2001) }) },
    { ...req, url: origin + routeBase + 'approve', body: JSON.stringify({ version: 1, sha256: v1.sha256 }) },
    { ...req, url: origin + routeBase + 'revise', body: JSON.stringify({ version: 2, sha256: v1.sha256, feedback: '改稿' }) }
  ]) assert.equal(reply(data), null)
  assert.equal(posts.length, 0)
  assert.equal(reply(req).json.version, 2)
  const approval = { ...req, url: origin + routeBase + 'approve', body: JSON.stringify({ version:2, sha256:v2.sha256 }) }
  assert.deepEqual(reply(approval).json, { status:'awaiting_start' })
  assert.equal(reply(approval), null)
})

test('Design review in sandboxed Chromium with no network fallback', { timeout: 85000 }, async t => {
  const files = await assets()
  const browser = await chromium.launch({ headless: true, chromiumSandbox: true, timeout: 15000 })
  t.after(() => browser.close())
  const context = await designContext(browser, files, { acceptDownloads: true,
    viewport: { width: 1440, height: 1000 }, reducedMotion: 'reduce' })
  context.setDefaultTimeout(5500)
  const key = randomUUID(), errors = []
  const { reply, jobs, posts, png } = createDesignFixture(files, key)
  const digest = jobs[0].versions[0].sha256
  const plan = { id: 'plan', title: '视觉方案', status: 'awaiting_approval', plan: { design_review: { enabled: true } } }
  let delay, unavailable = false, mismatch = false
  await context.routeWebSocket('**/*', async ws => { errors.push('unexpected WebSocket'); await ws.close() })
  await context.route('**/*', async route => {
    const r = route.request()
    const req = { url: r.url(), headers: await r.allHeaders(), method: r.method(), body: r.postData() }
    if (Object.keys(req.headers).some(h => /^(x-ai-studio-key|authorization|cookie)$/i.test(h))) {
      errors.push('unexpected credential header'); return route.abort('blockedbyclient')
    }
    if (req.url === origin + '/api/jobs' && req.method === 'GET' && req.body == null) {
      return route.fulfill({ json: { jobs: [plan, ...jobs] } })
    }
    const response = reply(req)
    if (!response) { errors.push('blocked unexpected ' + req.method); return route.abort('blockedbyclient') }
    if (req.url === origin + routeBase + 'preview') {
      if (response.json?.version === 2) {
        response.json.storage = { compressed: true, stored_bytes: 36864, expanded_bytes: 110592 }
      }
      if (mismatch) response.json.sha256 = 'unexpected'
      if (delay) {
        const held = delay; delay = null; held.signal(); await held.wait
        try { await route.fulfill(response) } catch { /* client aborted the old selection */ }
        held.done(); return
      }
    }
    if (unavailable && req.url === origin + routeBase + 'snapshot') return route.fulfill({ status: 503, json: { detail: 'no browser' } })
    await route.fulfill(response)
  })
  const page = await context.newPage()
  page.on('pageerror', e => errors.push(`${e.name}: ${e.stack || e.message}`.replaceAll(key, '[redacted]')))
  page.on('console', m => {
    if (m.type() !== 'error') return
    if (m.location().url === origin + routeBase + 'snapshot' && /^Failed to load resource: .*status of 503\b/.test(m.text())) return
    errors.push(m.text().replaceAll(key, '[redacted]'))
  })
  let dir
  async function screenshot(name) {
    if (process.env.DESIGN_SCREENSHOTS !== '1') return
    if (!dir) {
      const base = process.env.AI_STUDIO_UI_RESULTS || fileURLToPath(new URL('../../test-results/', import.meta.url))
      await mkdir(base, { recursive: true, mode: 0o700 })
      dir = await mkdtemp(`${base}/designs-`); t.diagnostic(`Screenshots: ${dir}`)
    }
    await page.screenshot({ path: `${dir}/${name}.png`, animations: 'disabled', fullPage: true })
  }
  const box = page.locator('.el-message-box:visible')
  const main = page.locator('iframe[title="主版本 V2 原型"]')
  const frame = page.frameLocator('iframe[title="主版本 V2 原型"]')
  const job = combo(page, '设计任务')
  async function direct(label, scope = page) {
    await button(scope, label).click()
    assert.equal(await box.count(), 0)
  }
  async function confirmAction(label, expected, cancel = false) {
    const count = posts.length
    await button(page, label).click(); await box.waitFor()
    assert.equal(await box.locator('input[type=password], input:visible, textarea:visible').count(), 0)
    const message = await box.innerText()
    assert.match(message, expected); assert.match(message, /拾光书店 · V2/)
    assert.doesNotMatch(message, /密钥|密码/); assert.equal(posts.length, count)
    await button(box, cancel ? '取消' : '确认').click(); await box.waitFor({ state: 'hidden' })
    if (cancel) assert.equal(posts.length, count)
  }
  async function noOverflow() {
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
  }
  await page.goto(origin); await page.getByText(/实时连接/).waitFor()
  await t.test('visual plan, cancellation-only design stages, job deep link and safe empty states', async () => {
    await button(page, '开发任务').click()
    const row = page.locator('.el-table__row')
    await button(row.filter({ hasText: '视觉方案' }), '确认规划').click()
    await box.getByText(/生成原型.*设计中心.*确认设计.*开发任务.*启动/).waitFor()
    assert.equal(await box.locator('input[type=password]').count(), 0)
    await page.keyboard.press('Escape'); await box.waitFor({ state: 'hidden' })
    for (const title of ['山野花房', '晴日咖啡', '拾光书店']) {
      const line = row.filter({ hasText: title })
      await button(line, '取消').waitFor()
      assert.equal(await button(line, '暂停').count(), 0)
      assert.equal(await button(line, '确认规划').count(), 0)
      assert.equal(await button(line, '启动开发').count(), 0)
    }
    await button(row.filter({ hasText: '海风旅舍' }), '重试').waitFor()
    await button(row.filter({ hasText: '晴日咖啡' }), '查看设计').click()
    await page.getByText(/正在生成原型/).waitFor(); assert.equal(await job.inputValue(), 'working')
    await job.selectOption('queued'); await page.getByText(/进入生成队列/).waitFor()
    await job.selectOption('failed'); await page.getByText(/原任务上重试/).waitFor()
    await job.selectOption('review'); await button(page, '预览原型').waitFor()
    await button(page, '刷新').click(); await button(page, '预览原型').waitFor()
    assert.equal(await button(page, '确认设计').count(), 0); assert.equal(await page.locator('iframe').count(), 0)
    assert.deepEqual(posts, [])
  })
  await t.test('reject mismatched hash; preview in an opaque sandbox with script-free radio navigation', async () => {
    mismatch = true; await direct('预览原型'); await page.getByText(/预览与所选版本或页面不匹配/).waitFor()
    assert.equal(await page.locator('iframe').count(), 0)
    mismatch = false; await direct('预览原型'); await main.waitFor()
    const capacity = page.getByLabel('原型容量')
    await capacity.getByText('无损压缩 · 展开 108.0 KiB', { exact:true }).waitFor()
    await capacity.getByText('存储 36.0 / 80 KiB', { exact:true }).waitFor()
    assert.equal(await main.getAttribute('sandbox'), ''); assert.equal(await main.getAttribute('referrerpolicy'), 'no-referrer')
    assert.equal(await main.evaluate(el => el.contentDocument), null)
    await frame.locator('label[for="show-detail"]').click(); await frame.locator('#detail').waitFor()
    assert(await frame.locator('#show-detail').isChecked())
    await frame.locator('label[for="show-home"]').click(); await frame.locator('#home').waitFor()
    assert(await frame.locator('#show-home').isChecked())
    assert.equal(page.url(), origin + '/'); assert.equal(posts.length, 2)
    await direct('详情', page.getByRole('group', { name: '主版本首屏' }))
    await frame.locator('#detail').waitFor()
    assert.deepEqual(posts.at(-1).body, { version: 2, page: 'detail' })
  })
  await t.test('device sizing, side-by-side comparison, narrow screens and offline HTML', async () => {
    for (const [label, width] of [['手机', 390], ['平板', 768], ['桌面', 1280]]) {
      await button(page, `${label} ${width}`).click()
      assert.equal(await main.evaluate(el => el.offsetWidth), width)
    }
    const before = posts.length
    await combo(page, '对比版本').selectOption('1'); await button(page, '加载对比').waitFor()
    assert.equal(posts.length, before); await direct('加载对比')
    const old = page.locator('iframe[title="对比版本 V1 原型"]'); await old.waitFor()
    const baseline = old.contentFrame().getByText('拾光书店 v1', {exact:true})
    await baseline.waitFor()
    assert.equal(await old.getAttribute('sandbox'), ''); assert.equal(await old.getAttribute('referrerpolicy'), 'no-referrer')
    assert.equal(await old.evaluate(el => el.contentDocument), null)
    const left = await main.boundingBox(), right = await old.boundingBox()
    assert(right.x > left.x && Math.abs(left.y - right.y) < 4)
    await noOverflow(); await screenshot('compare')
    await page.setViewportSize({ width: 768, height: 1024 }); await button(page, '平板 768').click(); await noOverflow()
    await page.setViewportSize({ width: 390, height: 844 }); await button(page, '手机 390').click()
    await noOverflow(); assert((await main.boundingBox()).width <= 390)
    // Offscreen opaque frames can have suspended animation frames. Scroll the host first.
    await old.evaluate(el => el.scrollIntoView({ block: 'center', behavior: 'instant' }))
    await baseline.waitFor()
    await old.contentFrame().locator('label[for="show-detail"]').click()
    await old.contentFrame().getByText('书籍详情 v1', {exact:true}).waitFor()
    await old.contentFrame().locator('label[for="show-home"]').click(); await baseline.waitFor()
    assert(await frame.locator('#show-detail').isChecked()); assert.equal(posts.length, before + 1)
    assert((await old.boundingBox()).width <= 390); assert((await old.boundingBox()).y > (await main.boundingBox()).y)
    await screenshot('mobile')
    await page.setViewportSize({ width: 1440, height: 1000 })
    const count = posts.length
    const [download] = await Promise.all([page.waitForEvent('download'), button(page, '下载 HTML').click()])
    assert.match(download.suggestedFilename(), /v2-detail\.html$/)
    assert.equal(await readFile(await download.path(), 'utf8'), await main.getAttribute('srcdoc'))
    assert.equal(posts.length, count)
  })
  await t.test('PNG export binds the primary page, size, and hash and handles browser unavailability', async () => {
    unavailable = true; await direct('导出 PNG'); await page.getByText(/暂无可用浏览器/).waitFor()
    unavailable = false
    const [download] = await Promise.all([page.waitForEvent('download'), direct('导出 PNG')])
    assert.deepEqual(posts.at(-1).body, { version: 2, sha256: digest, page: 'detail', width: 390 })
    assert.deepEqual(await readFile(await download.path()), png)
  })
  await t.test('history is read-only and switching jobs rejects late previews', async () => {
    await combo(page, '主版本').selectOption('1'); await direct('预览原型')
    assert.equal(await page.getByLabel('原型容量').count(), 0)
    await page.locator('iframe[title="主版本 V1 原型"]').waitFor(); await page.getByText(/历史版本只读/).waitFor()
    assert.equal(await button(page, '确认设计').count(), 0); assert.equal(await page.locator('textarea').count(), 0)
    await combo(page, '主版本').selectOption('2')
    const arrival = Promise.withResolvers(), release = Promise.withResolvers(), finish = Promise.withResolvers()
    delay = { signal: arrival.resolve, wait: release.promise, done: finish.resolve }
    await direct('预览原型'); await arrival.promise
    await job.selectOption('failed'); release.resolve(); await finish.promise
    await page.getByText(/原任务上重试/).waitFor(); assert.equal(await page.locator('iframe').count(), 0)
    await job.selectOption('review'); await direct('预览原型'); await main.waitFor()
  })
  await t.test('a revision needs text and explicit confirmation; cancellation preserves the draft', async () => {
    const feedback = page.getByLabel('改稿意见', { exact: true })
    assert.equal(await feedback.getAttribute('maxlength'), '2000')
    assert(await button(page, '提交改稿').isDisabled())
    await feedback.fill('  请把主按钮改成蓝色  '); await confirmAction('提交改稿', /再次调用模型/, true)
    assert.equal(await feedback.inputValue(), '  请把主按钮改成蓝色  ')
    await confirmAction('提交改稿', /再次调用模型/); await page.getByText(/进入生成队列/).waitFor()
    assert.deepEqual(posts.at(-1).body, { version: 2, sha256: digest, feedback: '请把主按钮改成蓝色' })
    assert.equal(await page.locator('iframe').count(), 0)
    jobs[0].status = 'awaiting_design'; await button(page, '刷新').click()
    await page.locator('.state.waiting').waitFor(); await direct('预览原型'); await main.waitFor()
    assert.equal(await feedback.inputValue(), '')
  })
  await t.test('approval stays in Design, read-only, waiting for a separate start; no auto-preview', async () => {
    const warning = /不会自动.*开发.*「开发任务」.*「启动开发」/
    await confirmAction('确认设计', warning, true)
    assert.equal(jobs[0].status, 'awaiting_design'); assert(await main.isVisible())
    await confirmAction('确认设计', warning)
    await page.getByText(/已确认 V2，所有设计版本只读.*「开发任务」.*「启动开发」/).waitFor()
    assert.equal(await page.locator('.design-center .state').innerText(), '待启动开发')
    assert.equal(await page.getByTestId('design-current').innerText(), '当前项目：拾光书店 · review')
    assert.equal(await job.inputValue(), 'review'); assert.equal(jobs[0].status, 'awaiting_start')
    assert.equal(posts.at(-1).action, 'approve'); assert.deepEqual(posts.at(-1).body, { version: 2, sha256: digest })
    assert.equal(posts.filter(p => p.action === 'approve').length, 1)
    assert.equal(await page.evaluate(k => JSON.stringify([localStorage, sessionStorage]).includes(k), key), false)
    for (const label of ['提交改稿', '确认设计', '启动开发', '对照成品截图']) assert.equal(await button(page, label).count(), 0)
    assert.equal(await page.locator('iframe').count(), 0); await button(page, '预览原型').waitFor()
    await screenshot('awaiting-start')
  })
  await t.test('approved preview and local screenshot comparison stay read-only and never upload', async () => {
    await direct('预览原型'); await main.waitFor(); await button(page, '对照成品截图').waitFor()
    assert.equal(await button(page, '确认设计').count(), 0); assert.equal(await button(page, '提交改稿').count(), 0)
    const count = posts.length
    const picker = page.getByLabel('选择成品截图')
    await picker.setInputFiles({name:'invalid.png', mimeType:'image/png', buffer:Buffer.from('not a PNG')})
    await page.getByText(/请选择有效的 PNG/).waitFor()
    await picker.setInputFiles({name:'local.png', mimeType:'image/png', buffer:png})
    const local = page.getByRole('img', {name:'本机成品截图'})
    await local.waitFor(); assert.match(await local.getAttribute('src'), /^blob:/)
    await button(page, '移除截图').click(); assert.equal(await local.count(), 0)
    assert.equal(posts.length, count); assert.equal(await main.getAttribute('sandbox'), '')
    assert.doesNotMatch(await page.locator('.design-center').innerText(), /密钥|授权/)
  })
  await context.close()
  assert.deepEqual(errors, [])
})
