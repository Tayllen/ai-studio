// Exercise the real Vue setup with a synthetic, abort-insensitive transport.
// A delayed prompt/response must remain harmless even when a task is reselected.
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

test('design state: single-use authorization, latest-only writes, index changes and delayed results', async () => {
  const key = randomUUID(), fixture = createDesignFixture(new Map(), key)
  const { posts, jobs } = fixture
  let mount, dispose, pending, answer, prompts = 0, calls = 0
  const imports = {
    '../services/monitorProjects': { useMonitorProjects: () => ({ selected: vue.ref('review'), project: vue.ref(), ready: vue.ref(true) }) },
    vue: { ...vue, onMounted: fn => { mount = fn }, onBeforeUnmount: fn => { dispose = fn } },
    'lucide-vue-next': {}, 'element-plus': { ElMessageBox: { prompt: async (_, title, options) => {
      prompts++
      assert.equal(options.inputType, 'password'); assert.equal(options.inputValue, '')
      if (answer) return answer.promise
      return { value: key }
    } } }
  }
  const fetch = async (url, init) => {
    const headers = Object.fromEntries(new Headers(init.headers))
    calls++
    assert.equal(init.credentials, 'omit'); assert.equal(init.redirect, 'error'); assert.equal(init.cache, 'no-store')
    const result = fixture.reply({ url: origin + url, method: init.method, headers, body: init.body })
    assert(result, 'no unexpected API calls')
    if (pending && init.method === 'POST') await pending.promise
    return { ok: true, json: async () => result.json }
  }
  imports['../utils/designs'] = compile('utils/designs.ts', imports, fetch)
  imports['../components/DesignFrame.vue'] = compile('components/DesignFrame.vue', imports, fetch)
  const view = compile('views/Designs.vue', imports, fetch).default.setup({}, { expose() {}, emit() {} })
  await mount(); assert.equal(calls, 1); assert.equal(prompts, 0)
  assert.equal(view.revision.value.version, 2); assert(!view.editable.value)
  await view.run('approve'); assert.equal(prompts, 0)
  answer = Promise.withResolvers()
  const delayedPrompt = view.run('preview')
  view.selectJob('queued'); view.selectJob('review')
  answer.resolve({ value: key }); await delayedPrompt; answer = null
  assert.equal(calls, 1); assert(!view.primary.value)
  pending = Promise.withResolvers()
  const late = view.run('preview'); await new Promise(resolve => setImmediate(resolve))
  view.selectJob('failed'); view.selectJob('review'); pending.resolve(); await late; pending = null
  assert(!view.primary.value); assert(!view.editable.value)
  await view.run('preview'); assert(view.editable.value)
  await view.run('preview', 'main', 'detail'); assert.equal(view.primary.value.page, 'detail')
  view.chooseComparison('1'); await view.run('preview', 'compare')
  assert.equal(view.comparison.value.version, 1); assert.equal(view.primary.value.version, 2)
  const before = prompts
  await view.run('approve', 'compare'); view.feedback.value = '  '; await view.run('revise')
  view.feedback.value = 'a'.repeat(2001); await view.run('revise'); assert.equal(prompts, before)
  view.feedback.value = '保留排版'; await view.refresh(); assert.equal(prompts, before)
  assert.equal(view.feedback.value, '保留排版'); assert(view.editable.value)
  view.selectJob('review', 1); await view.run('preview'); await view.run('approve')
  assert.equal(prompts, before + 1); assert(!view.editable.value); assert.equal(view.feedback.value, '')
  view.selectJob('review', 2); await view.run('preview')
  answer = Promise.withResolvers(); const approval = view.run('approve')
  jobs[0].versions[0].sha256 = 'b'.repeat(64); await view.refresh()
  answer.resolve({ value: key }); await approval; answer = null
  assert(!view.primary.value); assert(!posts.some(p => p.action === 'approve'))
  await view.run('preview'); view.feedback.value = '  加大字号  '
  await Promise.all([view.run('revise'), view.run('revise')])
  assert.equal(posts.filter(p => p.action === 'revise').length, 1)
  assert.equal(posts.at(-1).body.feedback, '加大字号'); assert.equal(view.job.value.status, 'design_queued')
  assert(!view.primary.value); assert(!view.editable.value)
  jobs[0].status = 'awaiting_design'; await view.refresh(); await view.run('preview'); await view.run('approve')
  assert.equal(view.job.value.approved_version, 2); assert(!view.editable.value)
  assert.equal(posts.filter(p => p.action === 'approve').length, 1)
  answer = Promise.withResolvers(); const final = view.run('preview'); const count = calls
  dispose(); answer.resolve({ value: key }); await final; assert.equal(calls, count)
})
