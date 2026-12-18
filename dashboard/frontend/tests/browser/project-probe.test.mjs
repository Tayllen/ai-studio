// Only synthetic bytes. The fourth extra stdio entry is a local duplex pipe on
// Linux; no HTTP server, real project, credentials, additional dependencies or ports.
import test from 'node:test'
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createHash } from 'node:crypto'
import { fileURLToPath } from 'node:url'

const probe = fileURLToPath(new URL('../../scripts/project-probe.cjs', import.meta.url))
const secret = 'SYNTHETIC_DO_NOT_REPORT_79'
const b64 = s => Buffer.from(s).toString('base64')
const click = (selector = '#go') => ({ action: 'click', selector })
const text = (value = 'ready', selector = '#out') => ({ action: 'text', selector, value })
const fill = (value, selector = '#x') => ({ action: 'fill', selector, value })
const scenario = (id, steps = [click(), text()], path = 'index.html') => ({ id, steps, path })
const page = (code = '', extra = '') => `<!doctype html><meta charset="utf-8"><title>Sample</title>
  <button id="go">Continue</button><p id="out">waiting</p>${extra}
  <script>const result=document.querySelector('#out');document.querySelector('#go').onclick=async e=>{
    if(!e.isTrusted || !e.detail)throw Error('untrusted');${code};result.textContent='ready'
  }</script>`
const sample = (html = page(), steps) => ({ files: { 'index.html': b64(html) }, scenarios: [scenario('AC01', steps)] })
function pages(snippets) {
  const files = {}, scenarios = []
  for (const [i, html] of snippets.entries()) {
    files[`${i}.html`] = b64(html); scenarios.push(scenario('AC' + i, undefined, `${i}.html`))
  }
  return { files, scenarios, viewport: { width: 390, height: 700 } }
}
async function run(data, { live, enable = !!live, fd = 5, timeout = 45000 } = {}) {
  const env = { ...process.env, SELENIUM_REMOTE_URL: 'not-a-valid-endpoint' }
  delete env.STUDIO_LIVE_BRIDGE; delete env.STUDIO_BRIDGE_FD
  if (enable) { env.STUDIO_LIVE_BRIDGE = '1'; env.STUDIO_BRIDGE_FD = String(fd) }
  const child = spawn(process.execPath, [probe], {
    env, timeout, killSignal: 'SIGKILL', stdio: ['pipe', 'pipe', 'pipe', 'ignore', 'ignore', live ? 'pipe' : 'ignore']
  })
  const closed = once(child, 'close')
  const out = [], messages = []; let bytes = 0, errors = 0, remainder = '', serialError = false
  let pending = false
  child.stdout.on('data', b => { if ((bytes += b.length) > 12 * 1024 ** 2) child.kill('SIGKILL'); else out.push(b) })
  child.stderr.on('data', b => { errors += b.length })
  child.stdin.on('error', () => {}) // Runner can reject excessive input before EOF.
  if (live) {
    const socket = child.stdio[5]
    socket.setEncoding('utf8'); socket.on('error', () => {})
    socket.on('data', chunk => {
      remainder += chunk
      while (remainder.includes('\n')) {
        const i = remainder.indexOf('\n')
        const message = JSON.parse(remainder.slice(0, i)); remainder = remainder.slice(i + 1)
        if (pending) serialError = true
        messages.push(message); pending = true
        live(message, socket, () => { pending = false })
      }
    })
  }
  child.stdin.end(typeof data === 'string' ? data : JSON.stringify(data))
  const [code, signal] = await closed
  assert.equal(signal, null); assert.equal(code, 0); assert.equal(errors, 0)
  assert.equal(remainder, ''); assert.equal(serialError, false, 'only one outstanding request permitted')
  const raw = Buffer.concat(out).toString('utf8')
  assert.equal(raw.endsWith('\n'), true); assert.equal(raw.indexOf('\n'), raw.length - 1)
  assert.equal(raw.includes(secret), false, 'no stderr, exception details, expected text, paths or API bodies in JSON')
  const result = JSON.parse(raw)
  assert.equal(typeof result.success, 'boolean'); assert(Array.isArray(result.cases))
  return { ...result, messages }
}
function passed(c, w, h, clicks = 1, assertions = 1) {
  assert.equal(c.status, 'passed', c.error); assert.equal(c.clicks, clicks); assert.equal(c.assertions, assertions)
  assert.deepEqual(c.viewport, { width: w, height: h })
  const buf = Buffer.from(c.screenshot, 'base64')
  assert.equal(buf.subarray(0, 8).toString('hex'), '89504e470d0a1a0a'); assert(buf.length > 100 && buf.length <= 2 * 1024 ** 2)
  assert.equal(buf.readUInt32BE(16), w); assert.equal(buf.readUInt32BE(20), h)
  assert.equal(c.sha256, createHash('sha256').update(buf).digest('hex'))
}
function failed(result, count = 1) {
  assert.equal(result.success, false); assert.equal(result.cases.length, count)
  for (const c of result.cases) {
    assert.equal(c.status, 'failed', c.id); assert.equal(c.screenshot.length, 0); assert(!c.sha256)
    assert.match(c.error, /^[a-z_]+$/)
  }
}

test('real trusted clicks + fill + exact post-click text, local bundle and recorded GET; fresh contexts and bounded PNGs', async () => {
  const files = {
    'index.html': b64(`<!doctype html><meta charset=utf-8><link rel=stylesheet href=assets/main.css>
      <main><button id=go>Go</button><input id=x><button data-testid="send" disabled>Save</button><p id=out></p></main>
      <script type=module src="assets/main.js"></script>`),
    'assets/main.css': b64('button{padding:12px} main{width:300px} p{color:#123}'),
    'assets/main.js': b64(`const go=document.querySelector('#go'), send=document.querySelector('button[data-testid="send"]');
      if(localStorage.getItem('used')||typeof process!=='undefined'||typeof require!=='undefined'||typeof studioSignal!=='undefined'||navigator.onLine)throw Error('not isolated');
      localStorage.setItem('used','1'); console.log('${secret}');
      go.onclick=e=>{if(e.isTrusted&&e.detail===1)send.disabled=false};
      send.onclick=async e=>{if(!e.isTrusted)throw Error('untrusted');
        const reply=await (await fetch('/api/health')).json();
        document.querySelector('#out').textContent=reply.ok?'已保存 '+document.querySelector('#x').value:'拒绝';};`)
  }
  const steps = [click(), fill('示例'), click('main button[data-testid="send"]'), text('已保存 示例')]
  const result = await run({ files, scenarios: [scenario('AC01', steps),
    { ...scenario('AC02', steps), viewport: { width: 390, height: 844 } }],
    api: { 'GET /api/health': { status: 200, body: { ok: true, unused: secret } } } })
  assert.equal(result.success, true, result.error || result.cases[0]?.error)
  assert.deepEqual(result.cases.map(c => c.id), ['AC01', 'AC02'])
  passed(result.cases[0], 1280, 800, 2); passed(result.cases[1], 390, 844, 2)
  for (const c of result.cases) { assert.equal(c.api_calls, 1); assert.equal(c.live_calls, 0) }
})

test('navigation between two supplied documents and multiple assertions use the actual browser', async () => {
  const data = sample('<a id=go href="next.html">Go</a>', [click(), text(), text('done', '.message')])
  data.files['next.html'] = b64('<p id=out>ready</p><p class=message>done</p>')
  data.viewport = { width: 768, height: 900 }
  const result = await run(data); assert(result.success, result.cases[0]?.error); passed(result.cases[0], 768, 900, 1, 2)
})

test('wrong expectation, no click, no final assertion, disabled controls and page exceptions never pass', async () => {
  const data = sample(page())
  data.scenarios = [scenario('good'), scenario('wrong', [click(), text(secret)]), scenario('empty', [text('waiting')]),
    scenario('no_assertion', [click()]), scenario('pre_only', [text('waiting'), click()]),
    scenario('disabled', undefined, 'disabled.html'), scenario('exception', undefined, 'error.html')]
  data.files['disabled.html'] = b64('<button disabled id=go>go</button><p id=out>ready</p>')
  data.files['error.html'] = b64(page(`throw Error('${secret}')`))
  const result = await run(data)
  assert.equal(result.success, false); passed(result.cases[0], 1280, 800)
  failed({ ...result, cases: result.cases.slice(1) }, 6)
  assert.equal(result.cases[1].clicks, 1); assert.equal(result.cases[1].assertions, 0)
  assert.equal(result.cases[1].error, 'assertion_failed'); assert.equal(result.cases[5].clicks, 0)
})

test('no hidden, occluded, spoofed text or oversized screenshot evidence', { timeout: 50000 }, async () => {
  const result = await run(pages([
    page(`result.style.display='none'`), page(`result.style.opacity=0`),
    page(`result.insertAdjacentHTML('afterend','<div style="position:fixed;inset:0;background:white"></div>')`),
    page(`Object.defineProperty(HTMLElement.prototype,'innerText',{get:()=> 'ready'});result.textContent='no';return`),
    page(`result.style.color='transparent'`)
  ]))
  failed(result, 5)
  const noise = sample(page(`const c=document.querySelector('canvas'),ctx=c.getContext('2d'),d=ctx.createImageData(c.width,c.height);
    for(let i=0;i<d.data.length;i+=4){d.data[i]=Math.random()*256;d.data[i+1]=Math.random()*256;d.data[i+2]=Math.random()*256;d.data[i+3]=255}ctx.putImageData(d,0,0)`,
  '<canvas width=1440 height=950 style="position:absolute;left:0;top:120px"></canvas>'))
  noise.viewport = { width: 1440, height: 1080 }
  const tooBig = await run(noise); failed(tooBig); assert.equal(tooBig.cases[0].error, 'evidence_failed')
})

test('CSP, routing and browser policy fail closed on network, file, WS, popup, downloads, JS eval and worker attempts', async () => {
  const cases = [
    `await fetch('https://denied.invalid/${secret}').catch(()=>{})`, `await fetch('file:///not-a-real-probe-file').catch(()=>{})`,
    `new WebSocket('wss://denied.invalid/socket')`, `open('/index.html','_blank')`,
    `const a=document.createElement('a');a.href='index.html';a.download='sample';document.body.append(a);a.click()`,
    `window.eval('1+2')`, `new Worker('/worker.js')`, `await navigator.serviceWorker.register('/worker.js')`
  ]
  const result = await run(pages(cases.map(code => page(`try{${code}}catch{}`))))
  failed(result, cases.length)
  for (const c of result.cases) assert.equal(c.error, 'policy_blocked', c.id)
})

test('non-resources, unexpected methods, credentials, frames, dialogs, and interactive prompts cannot pass', async () => {
  const cases = [`fetch('/api/unknown').catch(()=>{})`, `fetch('/api/health',{method:'POST'}).catch(()=>{})`,
    `fetch('/api/health',{headers:{authorization:'Bearer ${secret}'}}).catch(()=>{})`,
    `document.body.append(document.createElement('iframe'))`, 'alert(1)',
    `const file=document.createElement('input'); file.type='file';document.body.append(file);file.click()`,
    `new RTCPeerConnection()`, `navigator.sendBeacon('/api/health','data')`]
  const data = pages(cases.map(code => page(`try{${code}}catch{}`)))
  data.api = { 'GET /api/health': { status: 200, body: { ok: true } } }
  const result = await run(data); failed(result, cases.length)
  assert(result.cases.every(c => c.api_calls === 0 && c.live_calls === 0))
})

test('malformed and excessive input, filesystem/URL/JS/selector injection and ambiguous routes rejected before launch', async () => {
  const base = sample(), s = base.scenarios[0]
  const bad = ['{', '[]', '{}\n{}', { ...base, command: 'anything' }, { ...base, url: 'https://forbidden.invalid' },
    ...['/index.html', '../index.html', 'file:///index.html', '..\\x.html', 'https://denied.invalid/', 'x%2findex.html', '.env', 'package.cjs'].map(k => ({ ...base, files: { ...base.files, [k]: 'AA==' } })),
    { ...base, files: { 'index.html': 'a==!' } }, { ...base, files: { ...base.files, 'x.png': b64(Buffer.alloc(64, 255)) } },
    { ...base, files: { ...base.files, 'large.js': b64(Buffer.alloc(4 * 1024 ** 2 + 1)) } },
    { ...base, files: { ...base.files, 'huge.png': b64(Buffer.from('89504e470d0a1a0a0000000d494844520000100100000002','hex')) } },
    { ...base, files: { ...base.files, ...Object.fromEntries(Array.from({length:256}, (_, i) => [i+'.js',''])) } },
    ' '.repeat(24 * 1024 ** 2 + 1),
    ...['xpath=//button', 'text=go', '#go >> nth=1', ':has-text("ok")', '#go,html', '#x\n#go', '[onclick=evil()]'].map(k => sample(page(), [click(k), text()])),
    sample(page(), [{ action: 'evaluate', selector: '#go', value: secret }, text()]),
    sample(page(), [{ ...click(), script: secret }, text()]), sample(page(), Array(17).fill(click())),
    { ...base, viewport: { width: 5000, height: 800 } }, { ...base, scenarios: Array(9).fill(s) }, { ...base, scenarios: [s, s] },
    { ...base, scenarios: [{ ...s, path: '../../index.html' }] }, { ...base, scenarios: [{ ...s, id: secret + '/' }] },
    { ...base, live: ['GET /api/x?url=bad'] }, { ...base, live: ['GET /api/a', 'GET /api/a'] },
    { ...base, api: { 'GET /api/health': { status: 302, body: null } } },
    { ...base, api: { 'GET /api/health': { status: 200, body: {} } }, live: ['GET /api/health'] },
    { ...base, api: { 'GET https://denied.invalid/': { status: 200, body: {} } } }]
  for (const [i, data] of bad.entries()) {
    const result = await run(data); failed(result, 0); assert.equal(result.error, 'invalid_input', `case ${i}`)
  }
})

const livePage = () => ({ ...sample(page(`const reply=await (await fetch('/api/health')).json(); if(!reply.ok)return`)), live: ['GET /api/health'] })
test('inherited descriptor only: serial GET/POST, split UTF-8 replies, no URL, headers or transport metadata', async () => {
  const data = { ...sample(page(`const responses=await Promise.all([fetch('/api/health',{headers:{'X-Not-Forwarded':'${secret}'}}),
      fetch('/api/submit',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:'示例'})})]);
    for(const r of responses)if((await r.json()).value!=='通过')return`)), live: ['GET /api/health', 'POST /api/submit'] }
  const result = await run(data, { live: (_msg, socket, done) => {
    const reply = Buffer.from(JSON.stringify({ status: 200, body: { value: '通过' } }) + '\n')
    const split = reply.indexOf('通') + 1
    socket.write(reply.subarray(0, split))
    setTimeout(() => { done(); socket.write(reply.subarray(split)) }, 45)
  } })
  assert.equal(result.success, true, result.error || result.cases[0]?.error); passed(result.cases[0], 1280, 800)
  assert.equal(result.cases[0].live_calls, 2); assert.equal(result.cases[0].api_calls, 0)
  assert.deepEqual(result.messages.sort((a, b) => a.key.localeCompare(b.key)), [
    { key: 'GET /api/health', body: null }, { key: 'POST /api/submit', body: { text: '示例' } }
  ])
})

test('no implicit live mode or fallback: missing authorization, unused route, oversize/invalid/error/EOF/timeout responses', { timeout: 45000 }, async () => {
  const normal = await run({ ...sample(), live: [] }, { enable: true, fd: 1 }); assert(normal.success)
  for (const options of [{}, { enable: true, fd: 1 }, { enable: true, fd: '05' }, { enable: true, fd: 999999 }]) {
    const result = await run(livePage(), options); failed(result, 0); assert.equal(result.error, 'bridge_unavailable')
  }
  const unused = await run({ ...sample(), live: ['GET /api/health'] }, { live: () => {} }); failed(unused)
  const invalidPost = await run({ ...pages([`'[]'`, `JSON.stringify({value:'a'.repeat(32769)})`, `'no-json'`].map(body =>
    page(`fetch('/api/post',{method:'POST',headers:{'content-type':'application/json'},body:${body}}).catch(()=>{})`))),
    live: ['POST /api/post'] }, { live: () => {} })
  failed(invalidPost, 3); assert.deepEqual(invalidPost.messages, [])
  for (const reply of [null, 'malformed\n', '{"status":200,"body":{}}\n{}\n', '{"status":500,"body":{}}\n',
    '{"status":200,"body":{},"extra":1}\n', 'x'.repeat(256 * 1024 + 2), 'timeout']) {
    const result = await run(livePage(), { live: (_message, socket, done) => {
      done(); if (reply === null) socket.end(); else if (reply !== 'timeout') socket.write(reply)
    } })
    failed(result); assert.equal(result.error, 'bridge_failed'); assert.equal(result.messages.length, 1)
  }
})
