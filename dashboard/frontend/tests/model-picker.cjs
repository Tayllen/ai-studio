// Run the compiled Vue SFC and its actual listeners using a memory renderer.
// No browser, real key, live API or production model change.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { parse, compileScript } = require('vue/compiler-sfc')
const ts = require('typescript')
const vue = require('vue')
const { h, provide, inject, computed, nextTick } = vue
const filename = path.join(__dirname, '../src/views/Models.vue')
const { descriptor, errors } = parse(fs.readFileSync(filename, 'utf8'), { filename })
assert.deepEqual(errors, [])
const source = compileScript(descriptor, { id: 'picker', inlineTemplate: true }).content
const js = ts.transpileModule(source, { compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022
} }).outputText
const pinned = 'gpt-6.3-astra'
const initial = [
  { role: 'backend', name: '后端', provider: 'codex', model: null },
  { role: 'tester', name: '测试', provider: 'openrouter', model: 'openrouter/free' },
  { role: 'designer', name: '设计', provider: 'codex', model: 'retired' }
]
let agents = initial.slice()
let remote = async () => { throw Error('offline') }
let allow = true
let prompts = 0
const writes = []
const failures = []
const imports = {
  vue,
  'lucide-vue-next': Object.fromEntries(['Layers', 'ShieldCheck', 'Save', 'RefreshCw', 'History'].map(k => [k, () => h('i')])),
  'element-plus': {
    ElMessage: { success() {}, error: e => failures.push(e) },
    ElMessageBox: {
      confirm: async () => { if (!allow) throw Error('cancel') },
      prompt: async () => { prompts++; return { value: 'test-control' } }
    }
  },
  '../services/api': { api: async url => {
    if (url === '/api/models') return { agents, providers: [], codex_models: [pinned, pinned, 'gpt-6.2-sol', 'bad id', 'default'] }
    if (url === '/api/models/catalog') return remote()
    if (url === '/api/models/backups') return { backups: [] }
    throw Error('unsupported path')
  } }
}
async function publish(url, options) {
  assert.equal(url, '/api/models/update')
  assert.equal(options.method, 'POST')
  assert.equal(options.headers['X-AI-Studio-Key'], 'test-control')
  const body = JSON.parse(options.body)
  writes.push(body.agents)
  agents = agents.map(a => ({ ...a, ...body.agents.find(b => b.role === a.role) }))
  return { ok: true, status: 200, json: async () => ({ success: true }) }
}
const target = {}
new Function('exports', 'require', 'fetch', js)(target, k => { assert(k in imports, k); return imports[k] }, publish)
const node = (type, text = '') => ({ type, text, props: {}, children: [], parent: null })
function detach(child) {
  if (!child.parent) return
  const list = child.parent.children
  list.splice(list.indexOf(child), 1)
  child.parent = null
}
const renderer = vue.createRenderer({
  createElement: t => node(t), createText: s => node('#text', s), createComment: () => node('#comment'),
  setText: (n, text) => { n.text = text }, setElementText: (n, text) => { n.text = text; n.children = [] },
  patchProp: (n, k, _, v) => { n.props[k] = v }, remove: detach,
  insert(child, parent, before) {
    detach(child); child.parent = parent
    parent.children.splice(before ? parent.children.indexOf(before) : parent.children.length, 0, child)
  },
  parentNode: n => n.parent, nextSibling: n => n.parent?.children[n.parent.children.indexOf(n) + 1],
  insertStaticContent(text, parent, before) {
    const n = node('static', text); n.parent = parent
    parent.children.splice(before ? parent.children.indexOf(before) : parent.children.length, 0, n)
    return [n, n]
  }
})
const app = renderer.createApp(target.default)
app.directive('loading', {})
app.component('el-table', { props: ['data'], setup(props, { slots }) {
  provide('rows', computed(() => props.data)); return () => h('table', slots.default())
} })
app.component('el-table-column', { setup(_, { slots }) {
  const rows = inject('rows'); return () => h('column', rows.value.flatMap(row => slots.default?.({ row }) || []))
} })
for (const key of ['el-button', 'el-option', 'el-select', 'el-tag']) {
  app.component(key, { inheritAttrs: false, setup(_, { attrs, slots }) {
    return () => h(key, { ...attrs }, slots.default?.())
  } })
}
const root = node('root')
const all = n => [n, ...n.children.flatMap(all)]
const text = n => all(n).map(c => c.text).join('')
const select = label => {
  const n = all(root).find(x => x.type === 'el-select' && x.props['aria-label'] === label)
  assert(n, label); return n
}
const options = label => all(select(label)).filter(n => n.type === 'el-option')
const ids = label => options(label).map(n => n.props.value)
const button = label => {
  const result = all(root).find(n => n.type === 'el-button' && text(n).includes(label))
  assert(result, label); return result
}
async function flush() { await new Promise(resolve => setImmediate(resolve)); await nextTick() }
async function choose(label, value) {
  const v = select(label)
  assert(!v.props.disabled)
  assert(options(label).some(o => o.props.value === value && o.props.disabled === undefined), value)
  v.props['onUpdate:modelValue'](value); v.props.onChange?.(value); await nextTick()
}
async function click(label) {
  const el = button(label); assert(!el.props.disabled, label); await el.props.onClick(); await flush()
}
async function test() {
  app.mount(root); await flush()
  assert.equal(select('后端的模型').props.modelValue, 'default')
  assert.deepEqual(ids('后端的模型'), ['default', pinned, 'gpt-6.2-sol'])
  assert('filterable' in select('后端的模型').props)
  assert(!('allow-create' in select('后端的模型').props))
  assert('disabled' in options('设计的模型')[0].props)
  assert.equal(select('设计的模型').props.modelValue, 'retired')
  assert.deepEqual(ids('测试的模型'), ['openrouter/free'])
  assert(button('保存模型配置').props.disabled)
  await choose('测试的模型供应商', 'codex')
  assert.equal(select('测试的模型').props.modelValue, 'default')
  await choose('测试的模型', pinned)
  allow = false; await click('保存模型配置'); assert.equal(writes.length, 0); assert.equal(prompts, 0)
  allow = true; await click('保存模型配置')
  assert.deepEqual(writes[0], [{ role: 'tester', provider: 'codex', model: pinned }]); assert.equal(prompts, 1)
  assert(button('保存模型配置').props.disabled)
  await choose('测试的模型供应商', 'openrouter'); await choose('测试的模型供应商', 'codex')
  assert.equal(select('测试的模型').props.modelValue, pinned)
  let finish
  remote = () => new Promise(resolve => { finish = resolve })
  await click('刷新'); assert(ids('后端的模型').includes(pinned))
  await choose('批量选择模型', pinned); await choose('批量供应商', 'openrouter')
  assert.equal(select('批量选择模型').props.modelValue, '')
  assert(button('填入全部').props.disabled)
  finish({ available: true, models: [{ id: 'demo:free', free: true }, { id: 'paid', free: false },
    { id: 'demo:free', free: true }, { id: 'openrouter/free', free: true }] }); await flush()
  assert.deepEqual(ids('批量选择模型'), ['openrouter/free', 'demo:free'])
  await choose('批量选择模型', 'demo:free'); await click('填入全部')
  for (const name of ['测试', '设计', '后端']) assert.equal(select(name+'的模型').props.modelValue, 'demo:free')
  assert.equal(writes.length, 1); await click('放弃修改'); assert(button('保存模型配置').props.disabled)
  assert.equal(select('设计的模型').props.modelValue, 'retired')
  await choose('批量选择模型', pinned); await click('填入全部'); assert.equal(writes.length, 1)
  await click('保存模型配置'); assert.deepEqual(writes[1].map(a => a.role), ['backend', 'designer'])
  assert(writes[1].every(a => a.provider === 'codex' && a.model === pinned))
  assert.deepEqual(failures, []); app.unmount()
  console.log('Model picker: compiled Vue template + events, offline/slow catalogs, safe choices, draft/undo, confirmation, authorized changed-only saves OK')
}
test().catch(err => { console.error(err); process.exitCode = 1 })
