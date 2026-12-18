// Real SFC render and report-selection events, with only synthetic evidence and a local transport.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { parse, compileScript, compileStyle } = require('vue/compiler-sfc')
const ts = require('typescript')
const vue = require('vue')
const { h, provide, inject, computed, nextTick } = vue

const pass = { version: 1, min_tests: 5, forbid_skips: true, passed_tests: 7, skipped_tests: 0,
  status: 'passed', reasons: [] }
const latest = { status: 'verification_incomplete', success: true, test_policy: { ...pass, min_tests: 887766 } }
const reports = {
  quality: [{ id: 'q/a?', type: 'quality', status: 'verification_incomplete' }, { id: 'q-b', type: 'quality' }],
  build: [{ id: 'b', type: 'build' }], tests: [{ id: 't', type: 'tests' }]
}
const pending = []
const projects = vue.ref(['project/A','B'].map(id => ({ id, label:id, ready:true })))
const selected = vue.ref('project/A')
const project = computed(() => projects.value.find(row => row.id === selected.value))
let timer
function api(url) {
  if (['/api/quality/project%2FA', '/api/quality/B'].includes(url)) {
    return Promise.resolve({ project_id:decodeURIComponent(url.split('/').at(-1)), reports, latest: { quality: latest, tests: { ...latest, passed: 300 } } })
  }
  return new Promise(resolve => pending.push({ url, resolve }))
}
function compile(file, imports) {
  const filename = path.join(__dirname, '../src', file)
  const { descriptor, errors } = parse(fs.readFileSync(filename, 'utf8'), { filename })
  assert.deepEqual(errors, [])
  const id = 'data-v-policy'
  for (const style of descriptor.styles) {
    assert.deepEqual(compileStyle({ filename, id, scoped: true, source: style.content }).errors, [])
  }
  const source = compileScript(descriptor, { id, inlineTemplate: true }).content
  const js = ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022
  } }).outputText
  const target = {}
  new Function('exports', 'require', 'setTimeout', 'clearTimeout', js)(target,
    k => { assert(k in imports, k); return imports[k] }, fn => { timer = fn; return 1 }, () => { timer = null })
  return target
}
const panel = compile('components/TestPolicy.vue', { vue })
const page = compile('views/Quality.vue', {
  vue, '../components/AssurancePanel.vue': compile('components/AssurancePanel.vue', { vue }),
  '../components/TestPolicy.vue': panel, '../services/api': { api },
  '../services/monitorProjects': { useMonitorProjects: () => ({ projects, selected, project }) },
  'lucide-vue-next': Object.fromEntries(['Hammer', 'FlaskConical', 'ShieldCheck', 'Wrench', 'Package', 'RefreshCw', 'FileCode']
    .map(icon => [icon, () => h('i')]))
})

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
const app = renderer.createApp(page.default)
app.directive('loading', {})
app.component('el-table', { props: ['data'], setup(props, { slots }) {
  provide('rows', computed(() => props.data)); return () => h('table', slots.default())
} })
app.component('el-table-column', { setup(_, { slots }) {
  const rows = inject('rows'); return () => h('column', rows.value.flatMap(row => slots.default?.({ row }) || []))
} })
for (const type of ['el-button', 'el-dialog', 'el-select', 'el-option', 'el-tag', 'el-tabs', 'el-tab-pane',
  'el-collapse', 'el-collapse-item']) {
  app.component(type, { inheritAttrs: false, setup(_, { attrs, slots }) {
    return () => h(type, { ...attrs }, type === 'el-dialog' && !attrs.modelValue ? [] : slots.default?.())
  } })
}
const root = node('root')
const all = n => [n, ...n.children.flatMap(all)]
const text = (n = root) => all(n).map(c => c.text).join('').replace(/\s/g, '')
const nodes = type => all(root).filter(n => n.type === type)
const dialog = () => nodes('el-dialog')[0]
const policy = () => all(dialog()).find(n => n.props['aria-label'] === '需求测试门槛')
const state = () => all(policy()).find(n => n.type === 'strong').text
async function flush() { await new Promise(resolve => setImmediate(resolve)); await nextTick() }
async function select(type, value) {
  const control = nodes(type)[0].props
  control['onUpdate:modelValue'](value); control.onChange?.(value); await flush()
}
async function open(index = 0) {
  const count = pending.length
  nodes('el-button').filter(n => text(n) === '查看详情')[index].props.onClick()
  await flush(); assert.equal(pending.length, count + 1); assert(!policy())
  return pending.at(-1)
}
async function answer(task, value, row = reports.quality[0]) {
  task.resolve({ summary: { ...row, name: '选中报告' }, report: {
    marker: 'ordinary-report-data', modules: [], nested: { test_policy: latest.test_policy },
    ...(value === undefined ? {} : { test_policy: value })
  } })
  await flush(); assert(!text().includes('887766')); assert(!text().includes('RAW_ERROR'))
}
async function test() {
  app.mount(root); await flush(); assert(!policy())
  assert(nodes('el-tag').some(n => text(n) === '测试证据不足' && n.props.type === 'warning'))
  await answer(await open(), pass, reports.build[0]); assert(!policy())
  await select('el-tabs', 'quality'); assert(!dialog().props.modelValue)
  const first = await open()
  assert.equal(first.url, '/api/quality/project%2FA/report/quality?report_id=q%2Fa%3F')
  await answer(first, pass)
  assert.equal(state(), '通过'); assert.match(text(policy()), /最低通过数5有效通过数7跳过数0禁止跳过是/)
  assert(!text(policy()).includes('覆盖率')); assert(text(dialog()).includes('ordinary-report-data'))
  await answer(await open(), { ...pass, status: 'blocked', passed_tests: 0, skipped_tests: 2,
    reasons: ['below_minimum', 'skips_forbidden', 'below_minimum'] })
  assert.equal(state(), '已阻断'); assert.match(text(policy()), /有效通过数0跳过数2.*有效通过数不足.*发现跳过/)
  assert.equal(text(policy()).match(/有效通过数不足/g).length, 1)
  await answer(await open(), { ...pass, status: 'unverified', min_tests: null, passed_tests: null,
    skipped_tests: null, forbid_skips: false, reasons: ['evidence_missing', 'ambiguous_requirement'] })
  assert.equal(state(), '未验证'); assert.match(text(policy()), /最低通过数—有效通过数—跳过数—禁止跳过否.*测试证据不足.*人工澄清/)
  for (const bad of [{ version: 2 }, { status: 'RAW_ERROR' }, { passed_tests: null }, { skipped_tests: 1 },
    { passed_tests: 1 }, { reasons: ['RAW_ERROR', '__proto__', 'constructor'] }, { reasons: 'RAW_ERROR' },
    { forbid_skips: 'RAW_ERROR' }, { min_tests: -1 }, { skipped_tests: 'RAW_ERROR' }]) {
    await answer(await open(), { ...pass, ...bad, error: 'RAW_ERROR' }); assert.equal(state(), '未验证')
  }
  await answer(await open(), { ...pass, min_tests: 0, passed_tests: 0, forbid_skips: false })
  assert.equal(state(), '未验证'); assert.match(text(policy()), /最低通过数0有效通过数0跳过数0禁止跳过否/)
  await answer(await open(), undefined); assert(!policy()); assert(dialog().props.modelValue)
  await answer(await open(), null); assert(!policy())
  const extra = await open()
  extra.resolve({summary:reports.quality[0], report:{ assurance:{ status:'blocked', blockers:['business_evidence'],
    review:{status:'passed',independent:false}, targets:[{role:'ios',target:'phone',status:'unverified'}],
    trace:{ cases:[{id:'AC01',status:'not_run',requirements:['R01'],test_tasks:['T2'],development_tasks:['T1']}],unmapped:['R02'] } } }})
  await flush(); assert.match(text(dialog()), /独立验收.*业务验收证据不足.*缺少场景关联：R02.*iOS安装包.*业务验收.*0\/1.*AC01.*未运行/)
  await answer(await open(),undefined); assert(!text(dialog()).includes('缺少场景关联'))
  const slow = await open(); const fast = await open(1)
  await answer(fast, { ...pass, passed_tests: 42 }, reports.quality[1]); await answer(slow, pass)
  assert.match(text(policy()), /有效通过数42/)
  const staleCategory = await open()
  nodes('section').find(n => n.props.class?.includes('quality-card') && text(n).includes('自动化测试')).props.onClick()
  await flush(); await answer(staleCategory, pass); assert(!dialog().props.modelValue)
  await answer(await open(), pass, reports.tests[0]); assert(!policy())
  await select('el-tabs', 'quality'); const staleProject = await open()
  await select('el-select', 'B'); await select('el-select', 'project/A')
  await answer(staleProject, pass); assert(!dialog().props.modelValue)
  await answer(await open(), pass, reports.quality[1]); assert(!dialog().props.modelValue)
  await answer(await open(), pass); assert.equal(state(), '通过')
  projects.value = [{ id: 'B', label:'B', ready:true }]; selected.value = 'B'; await timer(); await flush(); assert(!dialog().props.modelValue)
  const late = await open(); app.unmount(); await answer(late, pass); assert.equal(timer, null)
  console.log('Test policy: compiled Vue, selected quality only, pass/block/missing evidence, legacy, safe reasons, zero, races and cleanup OK')
}
test().catch(err => { console.error(err); process.exitCode = 1 })
