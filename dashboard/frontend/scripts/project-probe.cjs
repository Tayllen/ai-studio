'use strict'

// Trusted runner; project bytes are ONLY served to an offline, sandboxed renderer.
// No file names, URLs, code, browser options or commands are read from the host project.
const { createHash } = require('node:crypto')
const { fstatSync } = require('node:fs')
const { Socket } = require('node:net')
const { setTimeout: sleep } = require('node:timers/promises')
const MiB = 1024 * 1024
const ORIGIN = 'https://probe.invalid'
const WORLD = 'studio_evidence'
const MIME = new Map(Object.entries({
  html: 'text/html; charset=utf-8', css: 'text/css; charset=utf-8', js: 'text/javascript; charset=utf-8',
  mjs: 'text/javascript; charset=utf-8', json: 'application/json', webmanifest: 'application/manifest+json',
  png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp', gif: 'image/gif',
  svg: 'image/svg+xml', ico: 'image/x-icon', woff: 'font/woff', woff2: 'font/woff2', ttf: 'font/ttf', otf: 'font/otf'
}))
const POLICY = ["default-src 'none'", "script-src 'self' 'unsafe-inline'", "style-src 'self' 'unsafe-inline'",
  "img-src 'self'", "font-src 'self'", "manifest-src 'self'", `connect-src ${ORIGIN}`,
  "worker-src 'none'", "frame-src 'none'", "frame-ancestors 'none'", "object-src 'none'", "form-action 'none'",
  "base-uri 'self'", 'sandbox allow-scripts allow-same-origin'].join('; ')
const HEADERS = { 'Content-Security-Policy': POLICY, 'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer', 'Cache-Control': 'no-store', 'X-DNS-Prefetch-Control': 'off',
  'Cross-Origin-Resource-Policy': 'same-origin', 'Cross-Origin-Opener-Policy': 'same-origin',
  'Permissions-Policy': 'camera=(),microphone=(),geolocation=(),usb=(),payment=(),display-capture=(),clipboard-read=(),clipboard-write=()' }
class Rejected extends Error {}
function check(ok, code = 'invalid_input') { if (!ok) throw new Rejected(code) }
const record = v => v !== null && typeof v === 'object' && !Array.isArray(v)
const string = (s, max) => typeof s === 'string' && s.length <= max && !/[\x00-\x1f\x7f]/.test(s)
const bounded = (v, min, max) => Number.isSafeInteger(v) && v >= min && v <= max
function shape(o, required, optional = []) {
  check(record(o) && required.every(k => Object.hasOwn(o, k)) &&
    Object.keys(o).every(k => required.includes(k) || optional.includes(k)))
}
function parse(bytes) { return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)) }
async function input() {
  const chunks = []; let total = 0
  for await (const chunk of process.stdin) {
    total += chunk.length; check(total <= 24 * MiB); chunks.push(chunk)
  }
  return parse(Buffer.concat(chunks))
}
function pathAllowed(s) {
  return string(s, 240) && !s.includes('..') && s.split('/').every(part => /^[A-Za-z0-9_@-][A-Za-z0-9_.@-]{0,95}$/.test(part))
}
function apiKey(key) {
  const m = string(key, 250) && /^(GET|POST) \/(api\/.+)$/.exec(key)
  return m && pathAllowed(m[2])
}
function selector(s) {
  // A small, unambiguous CSS subset. No Playwright engines, combinator chains via >>, regex or pseudo selectors.
  if (!string(s, 160) || !s.trim() || s !== s.trim()) return false
  const tokens = s.split(/ +/)
  return tokens.length <= 6 && tokens.every(part => {
    const atom = /^(?:[A-Za-z][\w-]*)?(?:[.#][A-Za-z_][\w-]*|\[(?:data-[\w-]+|name|type|id|role|aria-label)(?:=(?:"[\p{L}\p{N}_-]+"|'[\p{L}\p{N}_-]+'|[a-zA-Z_][\w-]*))?\])*$/u
    return part.length && atom.test(part)
  })
}
function viewport(v) {
  shape(v, ['width', 'height']); check(bounded(v.width, 320, 1440) && bounded(v.height, 240, 1080)); return v
}
function jsonBody(value, depth = 0) {
  check(depth <= 12)
  if (value !== null && typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      check(!['__proto__', 'prototype', 'constructor'].includes(k)); jsonBody(v, depth + 1)
    }
  } else if (typeof value === 'number') check(Number.isFinite(value))
}
function response(r, live = false) {
  shape(r, ['status', 'body'])
  check(bounded(r.status, 200, 299) || (!live && bounded(r.status, 400, 599)))
  check(![204, 205].includes(r.status) || r.body === null)
  jsonBody(r.body)
  const body = Buffer.from([204, 205].includes(r.status) ? '' : JSON.stringify(r.body))
  check(body.length <= 256 * 1024)
  return { status: r.status, body, contentType: 'application/json; charset=utf-8' }
}
function rasterSize(b, ext) {
  if (ext === 'png') {
    check(b.subarray(0, 16).toString('hex') === '89504e470d0a1a0a0000000d49484452')
    return [b.readUInt32BE(16), b.readUInt32BE(20)]
  }
  if (ext === 'gif') {
    check(['GIF89a', 'GIF87a'].includes(b.toString('latin1', 0, 6)))
    return [b.readUInt16LE(6), b.readUInt16LE(8)]
  }
  if (ext === 'webp') {
    check(b.toString('latin1', 0, 4) === 'RIFF' && b.toString('latin1', 8, 12) === 'WEBP')
    switch (b.toString('ascii', 12, 16)) {
      case 'VP8X': return [1 + b.readUIntLE(24, 3), 1 + b.readUIntLE(27, 3)]
      case 'VP8 ': return [b.readUInt16LE(26) & 16383, b.readUInt16LE(28) & 16383]
      case 'VP8L': return [1 + (b.readUInt16LE(21) & 16383), 1 + ((b.readUInt32LE(21) >>> 14) & 16383)]
    }
  }
  if (ext === 'jpg' || ext === 'jpeg') {
    check(b.readUInt16BE(0) === 0xffd8)
    for (let i = 2; i + 8 < b.length && b[i] === 255; i += 2 + b.readUInt16BE(i + 2)) {
      const type = b[i + 1]
      if (type >= 192 && type <= 207 && ![196, 200, 204].includes(type)) return [b.readUInt16BE(i + 7), b.readUInt16BE(i + 5)]
      if (type === 218) break
    }
  }
  if (ext === 'ico') { check(b.readUInt32LE(0) === 65536 && bounded(b.readUInt16LE(4), 1, 16)); return [256, 256] }
  if (ext === 'svg') { check(b.length <= 256 * 1024); return [0, 0] }
  throw new Rejected('invalid_input')
}
function validate(data) {
  shape(data, ['files', 'scenarios'], ['api', 'live', 'viewport'])
  const { files, scenarios, api = {}, live = [], viewport: size = { width: 1280, height: 800 } } = data
  check(record(files) && bounded(Object.keys(files).length, 1, 256))
  check(Array.isArray(scenarios) && bounded(scenarios.length, 1, 8)); viewport(size)
  check(record(api) && Array.isArray(live) && live.length + Object.keys(api).length <= 32)
  const assets = new Map(), recordings = new Map(), ids = new Set(), allowed = new Set()
  let bytes = 0, images = 0, pixels = 0
  for (const [path, encoded] of Object.entries(files)) {
    const ext = path.split('.').pop().toLowerCase(), contentType = MIME.get(ext)
    check(pathAllowed(path) && path.includes('.') && !path.startsWith('api/') && contentType)
    check(typeof encoded === 'string' && encoded.length <= 4 * Math.ceil(4 * MiB / 3))
    const body = Buffer.from(encoded, 'base64')
    check(body.length <= 4 * MiB && body.toString('base64') === encoded && (bytes += body.length) <= 16 * MiB)
    if (contentType.startsWith('image/')) {
      check(++images <= 64 && body.length <= 2 * MiB)
      const [w, h] = rasterSize(body, ext)
      check((ext === 'svg' || (bounded(w, 1, 4096) && bounded(h, 1, 4096))) && (pixels += w * h) <= 32 * MiB)
    }
    assets.set('/' + path, { ext, body, contentType })
  }
  for (const [key, r] of Object.entries(api)) { check(apiKey(key)); recordings.set(key, response(r)) }
  for (const key of live) { check(apiKey(key) && !allowed.has(key) && !recordings.has(key)); allowed.add(key) }
  for (const s of scenarios) {
    shape(s, ['id', 'path', 'steps'], ['viewport'])
    check(string(s.id, 64) && /^[A-Za-z0-9][\w-]*$/.test(s.id) && !ids.has(s.id)); ids.add(s.id)
    check(pathAllowed(s.path) && assets.get('/' + s.path)?.ext === 'html')
    s.viewport = viewport(Object.hasOwn(s, 'viewport') ? s.viewport : size)
    check(Array.isArray(s.steps) && bounded(s.steps.length, 1, 16))
    for (const step of s.steps) {
      check(record(step) && ['click', 'fill', 'text'].includes(step.action) && selector(step.selector))
      if (step.action === 'click') shape(step, ['action', 'selector'])
      else {
        shape(step, ['action', 'selector', 'value'])
        check(string(step.value, 512) && (step.action !== 'text' || step.value.trim()))
      }
    }
  }
  return { assets, scenarios, recordings, allowed }
}

// Only a preconnected, parent-owned socket. Never connect/listen, forward headers,
// route by an untrusted host, or fall back to a recording after bridge failure.
class Bridge {
  constructor() {
    const fd = process.env.STUDIO_BRIDGE_FD
    check(process.env.STUDIO_LIVE_BRIDGE === '1' && /^[1-9]\d{0,6}$/.test(fd || '') && +fd >= 3 && fstatSync(+fd).isSocket())
    this.socket = new Socket({ fd: +fd, readable: true, writable: true })
    // An inherited Internet socket is not the local socketpair protocol.
    if (this.socket.remoteAddress || this.socket.localAddress) {
      this.socket.destroy(); throw new Rejected('bridge_unavailable')
    }
    this.queue = Promise.resolve()
    this.socket.on('error', () => this.fail())
    this.socket.on('end', () => { if (this.pending) this.fail() })
    this.socket.on('close', () => { if (this.pending) this.fail() })
    this.socket.on('data', chunk => {
      const p = this.pending
      if (!p || (p.length += chunk.length) > 256 * 1024 + 1) return this.fail()
      p.chunks.push(chunk)
      const i = chunk.indexOf(10)
      if (i === -1) return
      if (i !== chunk.length - 1) return this.fail()
      try {
        const r = response(parse(Buffer.concat(p.chunks).subarray(0, -1)), true)
        clearTimeout(p.timer); this.pending = null; p.resolve(r)
      } catch { this.fail() }
    })
  }
  fail() {
    this.broken = true
    if (this.pending) {
      clearTimeout(this.pending.timer); this.pending.reject(new Rejected('bridge_failed')); this.pending = null
    }
    this.socket.destroy()
  }
  send(key, body) {
    const line = JSON.stringify({ key, body }) + '\n'
    check(Buffer.byteLength(line) <= 65536, 'bridge_failed')
    const task = this.queue.then(() => new Promise((resolve, reject) => {
      check(!this.broken && this.socket.writable && !this.socket.readableEnded, 'bridge_failed')
      this.pending = { resolve, reject, length: 0, chunks: [], timer: setTimeout(() => this.fail(), 3000) }
      this.socket.write(line, err => { if (err) this.fail() })
    }))
    this.queue = task.catch(() => this.fail())
    return task
  }
}

function local(url, assets) {
  try {
    const u = new URL(url)
    if (u.origin !== ORIGIN || u.username || u.password || u.search || u.protocol !== 'https:') return null
    const path = u.pathname === '/' ? '/index.html' : u.pathname
    if (assets && assets.get(path)?.ext !== 'html') return null
    return path
  } catch { return null }
}
function resource(asset, kind) {
  if (!asset) return false
  const { ext, contentType: type } = asset
  return (kind === 'document' && ext === 'html') || (kind === 'stylesheet' && ext === 'css') ||
    (kind === 'script' && ['js', 'mjs'].includes(ext)) || (kind === 'font' && type.startsWith('font/')) ||
    (kind === 'image' && type.startsWith('image/')) || (kind === 'manifest' && ['json', 'webmanifest'].includes(ext)) ||
    (['fetch', 'xhr'].includes(kind) && ext === 'json')
}
function postBody(req) {
  const data = req.postDataBuffer()
  if (req.method() === 'GET') { check(!data); return null }
  check(req.method() === 'POST' && data && data.length <= 32768 &&
    /^application\/json(?:\s*;\s*charset=utf-8)?$/i.test(req.headers()['content-type'] || ''))
  const obj = parse(data); check(record(obj)); jsonBody(obj); return obj
}

// Static code in a separate Chromium world. Only this world has the one-way
// evidence signal. Document scripts cannot replace its DOM getters/observers.
function observe() {
  const fail = () => globalThis.studioSignal('blocked')
  addEventListener('securitypolicyviolation', fail, true)
  addEventListener('studio-denied', fail, true)
  addEventListener('click', event => {
    const link = event.target.closest?.('a,area')
    if (link && (link.hasAttribute('download') || (link.target && link.target !== '_self') ||
        (link.href && new URL(link.href, location.href).origin !== location.origin))) fail()
    if (event.isTrusted && event.button === 0 && event.detail > 0 && event.composedPath().includes(globalThis.armed)) {
      globalThis.armed = null; globalThis.studioSignal('click')
    }
  }, true)
}
function inspectElement(selector, action, expected) {
  const matches = document.querySelectorAll(selector)
  if (matches.length !== 1) return false
  const el = matches[0]
  const visible = node => node.checkVisibility({ opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true })
  if (!(el instanceof HTMLElement) || !visible(el)) return false
  if (action === 'click') { globalThis.armed = el; return true }
  if (action === 'fill') return el.matches('textarea,input:not([type=file]):not([type=password]):not([type=hidden])')
  const norm = s => s.replace(/\s+/gu, ' ').trim()
  if (norm(el.innerText) !== norm(expected)) return false
  // innerText alone includes transparent or occluded descendants. Require
  // painted, in-viewport text boxes, not a matching hidden textContent.
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
  const range = document.createRange(), seen = []
  for (let n; (n = walker.nextNode());) {
    if (!n.data.trim() || !visible(n.parentElement)) continue
    const style = getComputedStyle(n.parentElement)
    if (/^rgba\(.*?, 0\)$/.test(style.color) || /^rgba\(.*?, 0\)$/.test(style.webkitTextFillColor)) continue
    range.selectNodeContents(n)
    if ([...range.getClientRects()].some(r => {
      const x = r.left + r.width / 2, y = r.top + r.height / 2
      const hit = document.elementFromPoint(x, y)
      return r.width > 0 && r.height > 0 && hit && (hit === n.parentElement || (el.contains(hit) && hit.contains(n.parentElement)))
    })) seen.push(n.data)
  }
  return seen.join('').replace(/\s/gu, '') === expected.replace(/\s/gu, '')
}
// Defense in depth for channels outside HTTP routing (including WebRTC ICE).
function restrictChannels() {
  const dispatch = window.dispatchEvent.bind(window), Denied = Event
  const deny = function () { dispatch(new Denied('studio-denied')); throw new DOMException('Blocked', 'SecurityError') }
  for (const name of ['open', 'RTCPeerConnection', 'webkitRTCPeerConnection', 'WebTransport', 'SharedWorker', 'Worker', 'WebSocket', 'EventSource', 'showOpenFilePicker', 'showSaveFilePicker', 'showDirectoryPicker']) {
    if (name in window) Object.defineProperty(window, name, { value: deny, configurable: false, writable: false })
  }
  if ('serviceWorker' in navigator) Object.defineProperty(navigator.serviceWorker, 'register', { value: deny })
}
async function observer(context, page, deny) {
  const session = await context.newCDPSession(page)
  let world, trusted = 0
  session.on('Runtime.executionContextCreated', ({ context: c }) => {
    if (c.name === WORLD && c.auxData?.type === 'isolated') world = c.id
  })
  session.on('Runtime.bindingCalled', e => {
    if (e.name !== 'studioSignal' || e.executionContextId !== world) return
    if (e.payload === 'click') trusted++
    else deny()
  })
  session.on('Page.frameRequestedNavigation', e => { if (!local(e.url)) deny() })
  session.on('Log.entryAdded', ({ entry }) => { if (entry.source === 'security' && entry.level === 'error') deny() })
  await session.send('Runtime.enable'); await session.send('Page.enable'); await session.send('Log.enable')
  await session.send('Runtime.addBinding', { name: 'studioSignal', executionContextName: WORLD })
  await session.send('Page.addScriptToEvaluateOnNewDocument', { worldName: WORLD, source: `(${observe.toString()})()` })
  return {
    clicks: () => trusted,
    async check(step) {
      check(world, 'evidence_failed')
      const result = await session.send('Runtime.callFunctionOn', {
        executionContextId: world, functionDeclaration: inspectElement.toString(), returnByValue: true,
        arguments: [step.selector, step.action, step.value ?? ''].map(value => ({ value }))
      })
      return !result.exceptionDetails && result.result.value === true
    }
  }
}
async function deadline(work, ms, code) {
  let timer
  try { return await Promise.race([work, new Promise((_, reject) => { timer = setTimeout(() => reject(new Rejected(code)), ms) })]) }
  finally { clearTimeout(timer) }
}
async function runCase(browser, suite, scenario, budget) {
  const out = { id: scenario.id, status: 'failed', clicks: 0, assertions: 0, api_calls: 0, live_calls: 0, screenshot: '' }
  const { assets, recordings, allowed, bridge } = suite
  const { steps, viewport } = scenario
  if (!steps.some(s => s.action === 'click') || steps.at(-1).action !== 'text') return { ...out, error: 'missing_evidence' }
  let ctx, page, error, png, phase = 'browser_failed', active = 0, requests = 0, transferred = 0, calls = 0
  const deny = () => { error ||= 'policy_blocked' }
  const healthy = () => { if (error) throw new Rejected(error); check(!bridge?.broken, 'bridge_failed') }
  async function handle(route) {
    active++
    try {
      healthy()
      const req = route.request(), path = local(req.url()), method = req.method(), kind = req.resourceType()
      check(path && ++requests <= 256 && req.frame() === page.mainFrame())
      check(!Object.keys(req.headers()).some(h => /^(authorization|proxy-authorization|cookie|x-ai-studio-key)$/i.test(h)))
      const key = `${method} ${path}`
      let reply
      if (recordings.has(key) || allowed.has(key)) {
        check(['xhr', 'fetch'].includes(kind) && ++calls <= 24)
        const body = postBody(req)
        if (allowed.has(key)) {
          try { reply = await bridge.send(key, body) } catch { error = 'bridge_failed'; throw new Rejected(error) }
          out.live_calls++
        } else { reply = recordings.get(key); out.api_calls++ }
      } else {
        const asset = assets.get(path)
        check(method === 'GET' && !req.postDataBuffer() && resource(asset, kind))
        reply = { body: asset.body, contentType: asset.contentType }
      }
      check((transferred += reply.body.length) <= 32 * MiB)
      await route.fulfill({ ...reply, headers: HEADERS })
    } catch {
      deny(); await route.abort('blockedbyclient').catch(() => {})
    } finally { active-- }
  }
  async function exercise() {
    ctx = await browser.newContext({ viewport, deviceScaleFactor: 1, offline: true, serviceWorkers: 'block',
      acceptDownloads: false, bypassCSP: false, permissions: [], reducedMotion: 'reduce' })
    ctx.setDefaultTimeout(2100); ctx.setDefaultNavigationTimeout(4000)
    ctx.on('serviceworker', deny)
    ctx.on('page', p => { if (page && p !== page) { deny(); void p.close().catch(() => {}) } })
    await ctx.routeWebSocket(/.*/, async ws => { deny(); await ws.close().catch(() => {}) })
    await ctx.route(/.*/, handle)
    await ctx.addInitScript(restrictChannels)
    page = await ctx.newPage()
    for (const event of ['worker', 'popup', 'filechooser', 'frameattached', 'crash']) page.on(event, deny)
    page.on('pageerror', () => { error ||= 'page_error' })
    page.on('dialog', d => { deny(); void d.dismiss().catch(() => {}) })
    page.on('download', d => { deny(); void d.cancel().catch(() => {}) })
    page.on('framenavigated', f => { if (f !== page.mainFrame() || !local(f.url(), assets)) deny() })
    const evidence = await observer(ctx, page, deny)
    phase = 'navigation_failed'
    const r = await page.goto(`${ORIGIN}/${scenario.path}`, { waitUntil: 'load' })
    healthy(); check(r?.ok() && local(page.url(), assets), phase)
    for (const step of steps) {
      healthy()
      phase = step.action === 'text' ? 'assertion_failed' : 'action_failed'
      const locator = page.locator(`css=${step.selector}`)
      await locator.waitFor({ state: 'visible', timeout: step.action === 'text' ? 3600 : 2100 })
      await locator.scrollIntoViewIfNeeded()
      if (step.action === 'text') {
        const until = Date.now() + 3500
        while (!await evidence.check(step)) { healthy(); check(Date.now() < until, phase); await sleep(60) }
        out.assertions++
      } else {
        check(await evidence.check(step), phase)
        if (step.action === 'click') {
          const before = evidence.clicks()
          await locator.click({ button: 'left' })
          healthy(); check(evidence.clicks() === before + 1, 'evidence_failed'); out.clicks++
        } else await locator.fill(step.value)
      }
    }
    phase = 'evidence_failed'
    await sleep(70); healthy()
    while (active) { await sleep(30); healthy() }
    check(out.clicks && out.assertions && await evidence.check(steps.at(-1)), phase)
    const image = await page.screenshot({ type: 'png', fullPage: false, scale: 'css', timeout: 2500 })
    check(image.length > 64 && image.length <= 2 * MiB && image.length <= budget.left &&
      image.subarray(0, 16).toString('hex') === '89504e470d0a1a0a0000000d49484452' &&
      image.readUInt32BE(16) === viewport.width && image.readUInt32BE(20) === viewport.height &&
      image.subarray(-8).toString('hex') === '49454e44ae426082', phase)
    check(await evidence.check(steps.at(-1)) && !active && local(page.url(), assets), phase)
    healthy(); png = image
  }
  try { await deadline(exercise(), 14000, 'timeout') }
  catch (e) { error ||= e instanceof Rejected ? e.message : phase }
  finally {
    // A failed/expired case cannot leave queued live writes for the next case.
    if (active && bridge) bridge.fail()
    if (ctx) await deadline(ctx.close(), 2500, 'browser_failed').catch(() => { error ||= 'browser_failed' })
  }
  if (error || !png || active || bridge?.broken) return { ...out, error: error || (bridge?.broken ? 'bridge_failed' : 'evidence_failed') }
  budget.left -= png.length
  return { ...out, status: 'passed', viewport, screenshot: png.toString('base64'), sha256: createHash('sha256').update(png).digest('hex') }
}
async function main() {
  let suite, browser
  try { suite = validate(await deadline(input(), 6000, 'invalid_input')) }
  catch { return { success: false, error: 'invalid_input', cases: [] } }
  if (suite.allowed.size) {
    try { suite.bridge = new Bridge() }
    catch { return { success: false, error: 'bridge_unavailable', cases: [] } }
  }
  const cases = [], budget = { left: 8 * MiB }
  try {
    // Never honor an inherited Selenium endpoint or interactive debug mode.
    for (const key of ['DEBUG', 'PWDEBUG', 'SELENIUM_REMOTE_URL', 'SELENIUM_REMOTE_CAPABILITIES', 'SELENIUM_REMOTE_HEADERS']) delete process.env[key]
    const { chromium } = require('playwright-core')
    const tmp = process.env.TMPDIR || '/tmp'
    const env = { PATH: '/usr/bin:/bin', HOME: tmp, TMPDIR: tmp, LANG: 'C.UTF-8' }
    if (process.env.LD_LIBRARY_PATH) env.LD_LIBRARY_PATH = process.env.LD_LIBRARY_PATH
    browser = await chromium.launch({ headless: true, chromiumSandbox: true, timeout: 12000, env,
      args: ['--host-resolver-rules=MAP * ~NOTFOUND', '--disable-quic', '--no-proxy-server', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'] })
    for (const scenario of suite.scenarios) cases.push(await runCase(browser, suite, scenario, budget))
    if (suite.bridge?.broken || (suite.allowed.size && !cases.some(c => c.live_calls))) {
      return { success: false, error: 'bridge_failed', cases: cases.map(c => ({ id: c.id, status: 'failed', clicks: c.clicks,
        assertions: c.assertions, api_calls: c.api_calls, live_calls: c.live_calls, screenshot: '', error: 'bridge_failed' })) }
    }
    return { success: cases.every(c => c.status === 'passed'), cases }
  } finally {
    suite.bridge?.socket.destroy()
    if (browser) await deadline(browser.close(), 3000, 'browser_failed')
  }
}
let finished = false
function finish(value) {
  if (finished) return
  finished = true
  process.stdout.write(JSON.stringify(value) + '\n', () => process.exit(0))
}
const failClosed = () => finish({ success: false, error: 'browser_failed', cases: [] })
process.on('uncaughtException', failClosed); process.on('unhandledRejection', failClosed)
setTimeout(() => finish({ success: false, error: 'timeout', cases: [] }), 60000).unref()
main().then(finish, failClosed)
