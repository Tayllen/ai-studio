// Exercise the real Vue setup with a synthetic, abort-insensitive transport.
// A delayed confirmation/response must remain harmless even when a task is reselected.
import test from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { createDesignFixture } from './design-fixtures.mjs'
import { origin } from './fixtures.mjs'

const require = createRequire(import.meta.url)
const { parse, compileScript, compileStyle } = require('vue/compiler-sfc')
const vue = require('vue'), ts = require('typescript')
function compile(name, imports, fetch) {
  const filename = new URL(`../../src/${name}`, import.meta.url).pathname
  let source = readFileSync(filename, 'utf8')
  if (name.endsWith('.vue')) {
    const { descriptor, errors } = parse(source, { filename })
    assert.deepEqual(errors, [])
    const id = 'data-v-design'
    for (const style of descriptor.styles) {
      assert.deepEqual(compileStyle({ filename, id, source: style.content, scoped: true }).errors, [])
    }
    // Compile template bindings as well as the separately exercisable setup.
    compileScript(descriptor, { id, inlineTemplate: true })
    source = compileScript(descriptor, { id }).content
  }
  const js = ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022
  } }).outputText
  const target = {}
  new Function('exports', 'require', 'fetch', 'setTimeout', 'clearTimeout', js)(target,
    k => { assert(k in imports, k); return imports[k] }, fetch, () => 1, () => {})
  return target
}

test('design state: explicit review, keyless transport, latest-only writes, index changes and delayed results', async () => {
  const key = randomUUID(), fixture = createDesignFixture(new Map(), key)
  const { posts, jobs } = fixture
  const dialogs = [], calls = [], emitted = []
  let mount, dispose, pending, answer, staleApproval = false
  const imports = {
    '../services/monitorProjects': { useMonitorProjects: () => ({ selected: vue.ref('review'), project: vue.ref(), ready: vue.ref(true) }) },
    vue: { ...vue, onMounted: fn => { mount = fn }, onBeforeUnmount: fn => { dispose = fn } },
    'lucide-vue-next': {}, 'element-plus': { ElMessageBox: { confirm: async (message, title, options) => {
      dialogs.push({ message, title, options })
      return answer ? answer.promise : 'confirm'
    } } }
  }
  const fetch = async (url, init) => {
    const headers = Object.fromEntries(new Headers(init.headers))
    calls.push({url, ...init, headers})
    const result = fixture.reply({ url: origin + url, method: init.method, headers, body: init.body })
    assert(result, 'no unexpected API calls')
    if (pending && init.method === 'POST') await pending.promise
    return { ok: true, json: async () => staleApproval && url.endsWith('/approve') ? {status:'developing'} : result.json }
  }
  imports['../utils/designs'] = compile('utils/designs.ts', imports, fetch)
  imports['../components/DesignFrame.vue'] = compile('components/DesignFrame.vue', imports, fetch)
  const view = compile('views/Designs.vue', imports, fetch).default.setup({}, { expose() {}, emit: (...args) => emitted.push(args) })
  await mount(); assert.equal(calls.length, 1); assert.equal(dialogs.length, 0)
  assert.equal(view.revision.value.version, 2); assert(!view.editable.value)
  await view.run('approve'); await view.run('snapshot'); assert.equal(dialogs.length, 0)
  assert.equal(calls.length, 1); assert(!view.primary.value)
  pending = Promise.withResolvers()
  const late = view.run('preview'); await new Promise(resolve => setImmediate(resolve))
  const old = calls.at(-1)
  view.selectJob('failed'); view.selectJob('review'); pending.resolve(); await late; pending = null
  assert(old.signal.aborted); assert(!view.primary.value); assert(!view.editable.value)
  await view.run('preview'); assert(view.editable.value)
  await view.run('preview', 'main', 'detail'); assert.equal(view.primary.value.page, 'detail')
  view.chooseComparison('1'); await view.run('preview', 'compare')
  assert.equal(view.comparison.value.version, 1); assert.equal(view.primary.value.version, 2)
  await view.run('approve', 'compare'); view.feedback.value = '  '; await view.run('revise')
  view.feedback.value = 'a'.repeat(2001); await view.run('revise'); assert.equal(dialogs.length, 0)
  view.feedback.value = '保留排版'; await view.refresh(); assert.equal(dialogs.length, 0)
  assert.equal(view.feedback.value, '保留排版'); assert(view.editable.value)
  for (const action of ['approve', 'revise']) {
    const before = calls.length
    answer = Promise.withResolvers(); const cancelled = view.run(action)
    answer.reject('cancel'); await cancelled; answer = null
    assert.equal(calls.length, before); assert(view.editable.value); assert.equal(view.feedback.value, '保留排版')
  }
  assert.equal(dialogs.length, 2)
  assert.match(dialogs[0].message, /不会自动.*开发.*「开发任务」.*「启动开发」/)
  assert.match(dialogs[1].message, /再次调用模型/)
  answer = Promise.withResolvers(); const delayed = view.run('revise'); const before = calls.length
  view.selectJob('queued'); view.selectJob('review'); answer.resolve('confirm'); await delayed; answer = null
  assert.equal(calls.length, before); assert(!view.primary.value)
  view.selectJob('review', 1); await view.run('preview'); await view.run('approve')
  assert.equal(dialogs.length, 3); assert(!view.editable.value); assert.equal(view.feedback.value, '')
  view.selectJob('review', 2); await view.run('preview')
  answer = Promise.withResolvers(); const approval = view.run('approve')
  jobs[0].versions[0].sha256 = 'b'.repeat(64); await view.refresh()
  answer.resolve('confirm'); await approval; answer = null
  assert(!view.primary.value); assert(!posts.some(p => p.action === 'approve'))
  await view.run('preview'); view.feedback.value = '  加大字号  '
  await Promise.all([view.run('revise'), view.run('revise')])
  assert.equal(posts.filter(p => p.action === 'revise').length, 1)
  assert.equal(posts.at(-1).body.feedback, '加大字号'); assert.equal(view.job.value.status, 'design_queued')
  assert(!view.primary.value); assert(!view.editable.value)
  jobs[0].status = 'awaiting_design'; await view.refresh(); await view.run('preview')
  // A 2xx response with an unexpected stage and stale index is not proof of approval.
  staleApproval = true; pending = Promise.withResolvers(); const unexpected = view.run('approve')
  await new Promise(resolve => setImmediate(resolve))
  jobs[0].status = 'awaiting_design'; jobs[0].approved_version = null
  pending.resolve(); await unexpected; staleApproval = false; pending = null
  assert.match(view.problem.value, /无法核对/); assert.equal(view.notice.value, ''); assert(!view.editable.value)
  view.selectJob('review'); await view.run('preview'); const count = posts.length
  await Promise.all([view.run('approve'), view.run('approve')]); await view.run('approve')
  assert.equal(view.job.value.approved_version, 2); assert(!view.editable.value)
  assert.equal(view.job.value.status, 'awaiting_start'); assert.match(view.statusHint.value, /开发任务.*启动开发/)
  assert.equal(posts.length, count + 1); assert.equal(posts.at(-1).action, 'approve'); assert(!view.primary.value)
  assert.deepEqual(emitted, [])
  pending = Promise.withResolvers(); const final = view.run('preview'); const outgoing = calls.at(-1)
  dispose(); pending.resolve(); await final; assert(outgoing.signal.aborted); assert(!view.primary.value)
  for (const call of calls) {
    assert.equal(call.credentials, 'omit'); assert.equal(call.redirect, 'error'); assert.equal(call.cache, 'no-store')
    assert.deepEqual(call.headers, call.method === 'POST' ? { 'content-type': 'application/json' } : {})
    assert(!call.url.includes(key)); assert(!call.body?.includes(key))
  }
  for (const {options, message} of dialogs) {
    assert.equal(options.confirmButtonText, '确认'); assert.equal(options.cancelButtonText, '取消')
    assert(!options.inputType && !options.showInput && !options.dangerouslyUseHTMLString)
    assert.doesNotMatch(message, /密钥|密码/)
  }
})
