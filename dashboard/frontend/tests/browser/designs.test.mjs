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

test('design fixtures deny wrong credentials, non-current mutations and arbitrary requests', () => {
  const key = randomUUID()
  const { reply, jobs, posts } = createDesignFixture(new Map(), key)
  const req = { url: origin + routeBase + 'preview', method: 'POST', headers: { 'x-ai-studio-key': key }, body: '{"version":2}' }
  const v1 = jobs[0].versions[1]
  for (const data of [ { ...req, headers: {} }, { ...req, url: req.url + '?k=' + key },
    { ...req, url: 'https://outside.invalid/' }, { ...req, body: JSON.stringify({ version: 2, page: key }) },
    { ...req, url: origin + '/api/designs', method: 'GET' },
    { ...req, url: origin + routeBase + 'approve', body: JSON.stringify({ version: 1, sha256: v1.sha256 }) },
    { ...req, url: origin + routeBase + 'revise', body: JSON.stringify({ version: 2, sha256: v1.sha256, feedback: '改稿' }) }
  ]) assert.equal(reply(data), null)
  assert.equal(posts.length, 0)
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
    const req = { url: r.url(), headers: r.headers(), method: r.method(), body: r.postData() }
    if (req.url === origin + '/api/jobs' && req.method === 'GET' && !req.headers['x-ai-studio-key']) {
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
      const base = fileURLToPath(new URL('../../test-results/', import.meta.url))
      await mkdir(base, { recursive: true, mode: 0o700 })
      dir = await mkdtemp(`${base}designs-`); t.diagnostic(`Screenshots: ${dir}`)
    }
    await page.screenshot({ path: `${dir}/${name}.png`, animations: 'disabled', fullPage: true })
  }
  const box = page.locator('.el-message-box:visible')
  const input = box.locator('input[type=password]')
  const main = page.locator('iframe[title="主版本 V2 原型"]')
  const frame = page.frameLocator('iframe[title="主版本 V2 原型"]')
  const job = combo(page, '设计任务')
  async function authorize(label, expected, scope = page) {
    await button(scope, label).click(); await input.waitFor()
    assert.equal(await input.inputValue(), '')
    if (expected) assert((await box.innerText()).includes(expected))
    await input.fill(key); await button(box, '确认').click(); await input.waitFor({ state: 'hidden' })
  }
  async function cancel(label) {
    const count = posts.length
    await button(page, label).click(); await input.waitFor(); await button(box, '取消').click()
    await input.waitFor({ state: 'hidden' }); assert.equal(posts.length, count)
  }
  async function noOverflow() {
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
  }
  await page.goto(origin); await page.getByText(/实时连接/).waitFor()
  await t.test('visual plan, cancellation-only design stages, job deep link and safe empty states', async () => {
    await button(page, '开发任务').click()
    const row = page.locator('.el-table__row')
    await button(row.filter({ hasText: '视觉方案' }), '审批').click()
    await box.getByText(/先生成视觉原型/).waitFor()
    // The plan confirmation inherits Element Plus' locale, unlike the explicit key prompts.
    await page.keyboard.press('Escape'); await box.waitFor({ state: 'hidden' })
    for (const title of ['山野花房', '晴日咖啡', '拾光书店']) {
      const line = row.filter({ hasText: title })
      await button(line, '取消').waitFor()
      assert.equal(await button(line, '暂停').count(), 0)
      assert.equal(await button(line, '审批').count(), 0)
    }
    await button(row.filter({ hasText: '海风旅舍' }), '重试').waitFor()
    await button(row.filter({ hasText: '晴日咖啡' }), '查看设计').click()
    await page.getByText(/正在生成原型/).waitFor(); assert.equal(await job.inputValue(), 'working')
    await job.selectOption('queued'); await page.getByText(/进入生成队列/).waitFor()
    await job.selectOption('failed'); await page.getByText(/原任务上重试/).waitFor()
    await job.selectOption('review'); await cancel('授权预览'); assert.deepEqual(posts, [])
  })
  await t.test('reject mismatched hash; preview in an opaque sandbox with script-free radio navigation', async () => {
    mismatch = true; await authorize('授权预览'); await page.getByText(/预览与所选版本或页面不匹配/).waitFor()
    assert.equal(await page.locator('iframe').count(), 0)
    mismatch = false; await authorize('授权预览'); await main.waitFor()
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
    await authorize('详情', undefined, page.getByRole('group', { name: '主版本首屏' }))
    await frame.locator('#detail').waitFor()
    assert.deepEqual(posts.at(-1).body, { version: 2, page: 'detail' })
  })
  await t.test('device sizing, side-by-side comparison, narrow screens and offline HTML', async () => {
    for (const [label, width] of [['手机', 390], ['平板', 768], ['桌面', 1280]]) {
      await button(page, `${label} ${width}`).click()
      assert.equal(await main.evaluate(el => el.offsetWidth), width)
    }
    await combo(page, '对比版本').selectOption('1'); await authorize('加载对比')
    const old = page.locator('iframe[title="对比版本 V1 原型"]'); await old.waitFor()
    const left = await main.boundingBox(), right = await old.boundingBox()
    assert(right.x > left.x && Math.abs(left.y - right.y) < 4)
    await noOverflow(); await screenshot('compare')
    await page.setViewportSize({ width: 768, height: 1024 }); await button(page, '平板 768').click(); await noOverflow()
    await page.setViewportSize({ width: 390, height: 844 }); await button(page, '手机 390').click()
    await noOverflow(); assert((await main.boundingBox()).width <= 390); await screenshot('mobile')
    await page.setViewportSize({ width: 1440, height: 1000 })
    const count = posts.length
    const [download] = await Promise.all([page.waitForEvent('download'), button(page, '下载 HTML').click()])
    assert.match(download.suggestedFilename(), /v2-detail\.html$/)
    assert.equal(await readFile(await download.path(), 'utf8'), await main.getAttribute('srcdoc'))
    assert.equal(posts.length, count)
  })
  await t.test('PNG export binds the primary page, size, and hash and handles browser unavailability', async () => {
    unavailable = true; await authorize('导出 PNG'); await page.getByText(/暂无可用浏览器/).waitFor()
    unavailable = false
    const [download] = await Promise.all([page.waitForEvent('download'), authorize('导出 PNG')])
    assert.deepEqual(posts.at(-1).body, { version: 2, sha256: digest, page: 'detail', width: 390 })
    assert.deepEqual(await readFile(await download.path()), png)
  })
  await t.test('history is read-only and switching jobs rejects late previews', async () => {
    await combo(page, '主版本').selectOption('1'); await authorize('授权预览')
    assert.equal(await page.getByLabel('原型容量').count(), 0)
    await page.locator('iframe[title="主版本 V1 原型"]').waitFor(); await page.getByText(/历史版本只读/).waitFor()
    assert.equal(await button(page, '确认并开始开发').count(), 0); assert.equal(await page.locator('textarea').count(), 0)
    await combo(page, '主版本').selectOption('2')
    const arrival = Promise.withResolvers(), release = Promise.withResolvers(), finish = Promise.withResolvers()
    delay = { signal: arrival.resolve, wait: release.promise, done: finish.resolve }
    await authorize('授权预览'); await arrival.promise
    await job.selectOption('failed'); release.resolve(); await finish.promise
    await page.getByText(/原任务上重试/).waitFor(); assert.equal(await page.locator('iframe').count(), 0)
    await job.selectOption('review'); await authorize('授权预览'); await main.waitFor()
  })
  await t.test('a revision needs text and fresh authorization, then waits for generation', async () => {
    const feedback = page.getByLabel('改稿意见', { exact: true })
    assert.equal(await feedback.getAttribute('maxlength'), '2000')
    assert(await button(page, '提交改稿').isDisabled())
    await feedback.fill('  请把主按钮改成蓝色  '); await cancel('提交改稿')
    await authorize('提交改稿', '再次调用模型'); await page.getByText(/进入生成队列/).waitFor()
    assert.deepEqual(posts.at(-1).body, { version: 2, sha256: digest, feedback: '请把主按钮改成蓝色' })
    assert.equal(await page.locator('iframe').count(), 0)
    jobs[0].status = 'awaiting_design'; await button(page, '刷新').click()
    await page.locator('.state.waiting').waitFor(); await authorize('授权预览'); await main.waitFor()
    assert.equal(await feedback.inputValue(), '')
  })
  await t.test('approval is explicit, version-bound, then read-only with no persisted key', async () => {
    await cancel('确认并开始开发'); await authorize('确认并开始开发', '确认后将开始开发')
    await page.getByText(/所有设计版本只读/).waitFor()
    assert.deepEqual(posts.at(-1).body, { version: 2, sha256: digest })
    assert.equal(posts.filter(p => p.action === 'approve').length, 1)
    assert.equal(await page.evaluate(k => JSON.stringify([localStorage, sessionStorage]).includes(k), key), false)
    assert.equal(await button(page, '提交改稿').count(), 0)
  })
  await context.close()
  assert.deepEqual(errors, [])
})
