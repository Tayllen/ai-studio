// Compile both SFCs in memory. No real timer, HTTP request, key or Worker.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { parse, compileScript, compileStyle } = require('vue/compiler-sfc')
const ts = require('typescript')
const vue = require('vue')
const { computed, h, inject, nextTick, provide } = vue

const timers = new Map()
let sequence = 0
function schedule(fn, ms) { timers.set(++sequence, { fn, ms }); return sequence }
function onlyTimer(ms) {
  assert.equal(timers.size, 1, 'a pending request must not have another poll scheduled')
  const [[id, timer]] = timers
  assert.equal(timer.ms, ms)
  return () => { timers.delete(id); timer.fn() }
}
async function flush() { await new Promise(resolve => setImmediate(resolve)); await nextTick() }
function compile(file, imports, fetch) {
  const filename = path.join(__dirname, '../src', file)
  const { descriptor, errors } = parse(fs.readFileSync(filename, 'utf8'), { filename })
  assert.deepEqual(errors, [])
  const id = 'data-v-fixture'
  for (const style of descriptor.styles) {
    assert.deepEqual(compileStyle({ filename, id, scoped: true, source: style.content }).errors, [])
  }
  const source = compileScript(descriptor, { id, inlineTemplate: true }).content
  const js = ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022
  } }).outputText
  const target = {}
  new Function('exports', 'require', 'fetch', 'setTimeout', 'clearTimeout', js)(
    target, k => { assert(k in imports, k); return imports[k] }, fetch, schedule, id => timers.delete(id))
  return target
}

const response = (data, status = 200) => ({ status, ok: status === 200, json: async () => data })
const polls = []
const panel = compile('components/ModelConcurrency.vue', { vue }, (url, options) =>
  new Promise((resolve, reject) => {
    polls.push({ url, options, resolve, reject })
    options.signal.addEventListener('abort', () => reject(Error('aborted')), { once: true })
  }))
const row = { limit: 3, effective: 3, active: 0, queued: 0, oldest_wait_ms: 0, last_wait_ms: 0,
  cooldown_ms: 0, rate_events: 0, completed: 12, failed: 0 }
const channels = {
  global: { ...row, limit: 6, effective: 6, active: 4, queued: 3, oldest_wait_ms: 61100, last_wait_ms: 27 },
  codex: { ...row, effective: 1, active: 1, queued: 2, cooldown_ms: 7500, rate_events: 3 },
  openrouter: { ...row, limit: 5, effective: 5, active: 3, queued: 1, last_wait_ms: 1250 }
}
const online = { available: true, channels }
function nextPoll() {
  const before = polls.length
  onlyTimer(2000)()
  assert.equal(polls.length, before + 1)
  onlyTimer(6000)
  return polls.at(-1)
}

const requests = [], confirmations = [], errors = []
let authorized = false, confirm = true, prompts = 0
const limits = {
  MODEL_GLOBAL_LIMIT: [1, 8], MODEL_CODEX_LIMIT: [1, 3], MODEL_OPENROUTER_LIMIT: [1, 5],
  MAX_WORKERS: [1, 10], MAX_QUEUED_TASKS: [10, 500], MAX_QUEUED_JOBS: [1, 100],
  TOTAL_CPU_BUDGET: [4, 36], TOTAL_MEMORY_MB: [4096, 32768], MIN_AVAILABLE_MEMORY_MB: [4096, 12288],
  MAX_TASK_CPU: [4, 16], MAX_TASK_MEMORY_MB: [4096, 16384], MAX_REPAIR_ATTEMPTS: [0, 5],
  CODEX_PLANNING_TIMEOUT: [60, 3600], DEFAULT_TIMEOUT: [60, 3600], HEAVY_TASK_TIMEOUT: [60, 7200], MIN_C_FREE_GB: [10, 100],
  MIN_D_FREE_GB: [15, 200], MIN_E_FREE_GB: [15, 200]
}
const initial = { ...Object.fromEntries(Object.entries(limits).map(([id, [min]]) => [id, min])),
  CODEX_PLANNING_TIMEOUT: 1800, MODEL_GLOBAL_LIMIT: 3, MODEL_CODEX_LIMIT: 1, MODEL_OPENROUTER_LIMIT: 2, ROLE_RESOURCES: {} }
let config = initial, revision = 'r1'
const settings = compile('views/Settings.vue', {
  vue, '../components/ModelConcurrency.vue': panel,
  'element-plus': {
    ElMessage: { success() {}, info() {}, error: message => errors.push(message) },
    ElMessageBox: {
      prompt: async () => { prompts++; return { value: 'fixture-only' } },
      confirm: async message => { confirmations.push(message); if (!confirm) throw Error('cancel') }
    }
  }
}, async (url, options) => {
  requests.push({ url, ...options })
  if (!authorized) return response({ detail: '需要授权' }, 401)
  if (url === '/api/settings') return response({ config, revision, limits, host: { cpu: 8, memory_mb: 16384 },
    defaults: { ...initial, MODEL_GLOBAL_LIMIT: 4 }, services: [], paths: {}, backups: [{ id: 'old/1' }] })
  if (url === '/api/settings/save') { config = JSON.parse(options.body).config; revision = 'r2' }
  else if (url === '/api/settings/restore/old%2F1') { config = initial; revision = 'r3' }
  else throw Error('unexpected request')
  return response({ success: true })
})

// Minimal host for Vue's renderer, including real v-model listeners and scoped table slots.
const node = (type, text = '') => ({ type, text, props: {}, children: [], parent: null })
function detach(child) {
  if (!child.parent) return
  const list = child.parent.children
  list.splice(list.indexOf(child), 1); child.parent = null
}
function insert(child, parent, before) {
  detach(child); child.parent = parent
  parent.children.splice(before ? parent.children.indexOf(before) : parent.children.length, 0, child)
}
const renderer = vue.createRenderer({
  createElement: t => node(t), createText: s => node('#text', s), createComment: () => node('#comment'),
  setText: (n, text) => { n.text = text }, setElementText: (n, text) => { n.text = text; n.children = [] },
  patchProp: (n, k, _, v) => { n.props[k] = v }, remove: detach, insert,
  parentNode: n => n.parent, nextSibling: n => n.parent?.children[n.parent.children.indexOf(n) + 1],
  insertStaticContent(text, parent, before) {
    const n = node('static', text); insert(n, parent, before); return [n, n]
  }
})
const app = renderer.createApp(settings.default)
app.directive('loading', {})
app.component('el-table', { props: ['data'], setup(props, { slots }) {
  provide('rows', computed(() => props.data)); return () => h('table', slots.default())
} })
app.component('el-table-column', { setup(_, { slots }) {
  const rows = inject('rows'); return () => h('column', rows.value.flatMap(row => slots.default?.({ row }) || []))
} })
for (const key of ['el-button', 'el-alert', 'el-input-number', 'el-tabs', 'el-tab-pane', 'el-tag']) {
  app.component(key, { inheritAttrs: false, setup(_, { attrs, slots }) {
    return () => h(key, { ...attrs }, slots.default?.())
  } })
}
const root = node('root')
const all = n => [n, ...n.children.flatMap(all)]
const text = n => all(n).map(c => c.text).join('').replace(/\s/g, '')
function find(type, match) {
  const item = all(root).find(n => n.type === type && match(n))
  assert(item, `${type} ${match}`); return item
}
const button = label => find('el-button', n => text(n).includes(label)).props
const input = label => find('el-input-number', n => n.props['aria-label'] === label).props
const lane = label => text(find('article', n => n.props['aria-label'] === label))
const panelText = () => text(find('section', n => n.props['aria-label'] === '模型实时并发'))
async function click(label) {
  const b = button(label); assert(!b.disabled, label); await b.onClick(); await flush()
}
async function change(label, value) { input(label)['onUpdate:modelValue'](value); await nextTick() }
function unavailable() {
  assert.match(panelText(), /暂不可用/)
  assert.doesNotMatch(panelText(), /[0-9]|已降档|未降档/)
  assert.match(lane('全局'), /运行中—排队—/)
}

async function test() {
  app.mount(root); await flush()
  assert.equal(requests.length + polls.length, 0)
  await click('授权并读取设置')
  assert.equal(polls.length, 0); assert(!text(root).includes('模型实时并发'))
  authorized = true; await click('授权并读取设置')
  assert.equal(prompts, 2); assert.equal(polls.length, 1)
  assert.match(panelText(), /正在读取/); onlyTimer(6000)
  polls[0].resolve(response(online)); await flush()
  assert.match(lane('全局'), /生效\/上限6\/6运行中4排队3最久等待1分1秒最近等待27ms/)
  assert.match(lane('Codex'), /1\/3运行中1排队2/)
  assert.match(lane('OpenRouter'), /5\/5运行中3排队1.*最近等待1.25秒/)
  assert.match(panelText(), /Codex已降档冷却剩余7.5秒累计限流3次/)
  assert.equal(input('模型总并发').modelValue, 3, 'live values must not replace the draft')
  assert(button('保存系统设置').disabled)
  for (const [name, max] of [['模型总并发', 8], ['Codex并发', 3], ['OpenRouter并发', 5]]) {
    const field = input(name); assert.deepEqual([field.min, field.max, field.precision], [1, max, 0])
  }
  const planning = input('项目规划时限')
  assert.deepEqual([planning.min, planning.max, planning.modelValue], [60, 3600, 1800])
  for (const seconds of [0, 59, 3601, 60.1, undefined]) {
    await change('项目规划时限', seconds); assert(button('保存系统设置').disabled)
    assert.match(text(root), /项目规划时限必须是/)
  }
  await change('项目规划时限', 2200); assert(!button('保存系统设置').disabled)
  await click('放弃修改'); assert.equal(input('项目规划时限').modelValue, 1800)
  await change('模型总并发', 1); assert(button('保存系统设置').disabled)
  assert.match(text(root), /OpenRouter并发不能超过模型总并发/)
  await change('模型总并发', 2); await change('Codex并发', 3)
  assert.match(text(root), /Codex并发不能超过模型总并发/)
  for (const invalid of [0, 4, 1.5, undefined]) {
    await change('Codex并发', invalid); assert(button('保存系统设置').disabled)
  }
  await click('恢复默认值'); assert.equal(input('模型总并发').modelValue, 4)
  await click('放弃修改'); assert(button('保存系统设置').disabled)
  await change('Codex并发', 2)
  for (const result of [response({ ...online, available: false }), response({ available: true }),
    response({ ...online, channels: { ...channels, codex: { ...row, active: null } } }), response(online, 503)]) {
    nextPoll().resolve(result); await flush(); unavailable()
  }
  nextPoll().reject(Error('offline')); await flush(); unavailable()
  const slow = nextPoll(); onlyTimer(6000)(); await flush()
  assert(slow.options.signal.aborted); unavailable()
  nextPoll().resolve(response({ available: true, channels: { ...channels, codex: row } })); await flush()
  assert.match(panelText(), /Codex未降档冷却剩余0ms/); assert.match(lane('Codex'), /运行中0排队0/)
  assert.equal(input('Codex并发').modelValue, 2)
  confirm = false; await click('保存系统设置'); assert.equal(requests.length, 2)
  confirm = true; await click('保存系统设置')
  assert.equal(requests[2].url, '/api/settings/save'); assert.equal(requests[2].method, 'POST')
  assert.deepEqual(JSON.parse(requests[2].body), { revision: 'r1', config: { ...initial, MODEL_CODEX_LIMIT: 2 } })
  assert(button('保存系统设置').disabled)
  await click('恢复配置')
  assert.equal(requests[4].url, '/api/settings/restore/old%2F1'); assert.equal(requests[4].method, 'POST')
  assert.deepEqual(JSON.parse(requests[4].body), { revision: 'r2' })
  assert.equal(input('Codex并发').modelValue, 1); assert.equal(requests.length, 6)
  assert(requests.every(r => r.headers['X-AI-Studio-Key'] === 'fixture-only'))
  assert(confirmations.every(s => /Worker 空闲.*自动重读.*其他设置需重启/.test(s)))
  assert.deepEqual(errors, []); assert.equal(prompts, 2)
  onlyTimer(2000); app.unmount(); assert.equal(timers.size, 0)

  // No parent/props needed. Even a late response body must not restart polling after unmount.
  const standalone = renderer.createApp(panel.default)
  standalone.mount(node('root'))
  const last = polls.at(-1)
  let finish
  last.resolve({ ok: true, json: () => new Promise(resolve => { finish = resolve }) })
  await flush(); standalone.unmount(); assert(last.options.signal.aborted)
  finish(online); await flush(); assert.equal(timers.size, 0)
  for (const { url, options } of polls) {
    assert.equal(url, '/api/concurrency'); assert.equal(options.method, 'GET')
    assert.equal(options.credentials, 'omit'); assert.equal(options.cache, 'no-store')
    assert.equal(options.headers, undefined); assert.equal(options.body, undefined)
  }
  console.log('Model concurrency: Vue render, auth, limits, save/restore, keyless polling, outage/recovery, timeout and cleanup OK')
}
test().catch(err => { console.error(err); process.exitCode = 1 })
