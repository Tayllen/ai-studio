// Compile the page, report and tree in memory. All browser capabilities are fixtures.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vue = require('vue')
const ts = require('typescript')
const { parse, compileScript, compileStyle } = require('vue/compiler-sfc')

const requests = [], copied = [], downloads = [], urls = [], revoked = [], deferred = []
let attached = null, clipboardEnabled = true
const browser = {
  // Deliberately allow responses after abort to exercise the stale-result guards.
  fetch: (url, options) => new Promise(resolve => requests.push({ url, ...options, resolve })),
  navigator: { clipboard: { writeText: async s => { if (!clipboardEnabled) throw Error(); copied.push(s) } } },
  URL: { createObjectURL: blob => `blob:fixture-${urls.push(blob)}`, revokeObjectURL: url => revoked.push(url) },
  document: {
    body: { appendChild: element => { attached = element } },
    createElement: type => {
      assert.equal(type, 'a')
      return { click() { assert.equal(attached, this); downloads.push([this.href, this.download]) },
        remove() { attached = null } }
    }
  },
  setTimeout: (fn, ms) => { assert.equal(ms, 0); deferred.push(fn) }
}
const imports = {
  vue,
  '../services/monitorProjects': { useMonitorProjects: () => ({ projects:vue.ref([]),
    selected:vue.ref(''), project:vue.ref(), ready:vue.ref(true), monitorError:vue.ref('') }) },
  'lucide-vue-next': Object.fromEntries(['Copy', 'Download', 'FileText', 'RefreshCw', 'Search', 'ShieldCheck']
    .map(name => [name, () => vue.h('i')]))
}
function compile(file) {
  const filename = path.join(__dirname, '../src', file)
  let source = fs.readFileSync(filename, 'utf8')
  if (file.endsWith('.vue')) {
    const { descriptor, errors } = parse(source, { filename })
    assert.deepEqual(errors, [])
    const id = 'data-v-offline'
    for (const style of descriptor.styles) {
      assert.deepEqual(compileStyle({ filename, id, scoped: true, source: style.content }).errors, [])
    }
    source = compileScript(descriptor, { id, inlineTemplate: true }).content
  }
  const js = ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022
  } }).outputText
  const result = {}
  new Function('exports', 'require', ...Object.keys(browser), js)(result,
    k => { assert(k in imports, k); return imports[k] }, ...Object.values(browser))
  return result
}
imports['../utils/deliveries'] = compile('utils/deliveries.ts')
imports['../components/DeliveryFileTree.vue'] = compile('components/DeliveryFileTree.vue')
imports['../components/DeliveryReport.vue'] = compile('components/DeliveryReport.vue')
const page = compile('views/Deliveries.vue')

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
const root = node('root')
const all = n => [n, ...n.children.flatMap(all)]
const text = (n = root) => all(n).map(c => c.text).join('').replace(/\s/g, '')
const nodes = type => all(root).filter(n => n.type === type)
const byLabel = label => all(root).find(n => n.props['aria-label'] === label)
function button(label) {
  const result = byLabel(label) || nodes('button').find(n => text(n) === label.replace(/\s/g, ''))
  assert(result, label); return result.props
}
async function flush() { await new Promise(resolve => setImmediate(resolve)); await vue.nextTick() }
async function click(label) {
  const b = button(label); assert(!b.disabled, label); b.onClick(); await flush()
}
const last = () => requests.at(-1)
async function reply(payload, status = 200, request = last()) {
  request.resolve({ ok: status === 200, status, json: async () => structuredClone(payload), blob: async () => payload })
  await flush()
}
async function post(label) {
  const initial = requests.length
  await click(label)
  assert.equal(requests.length, initial + 1)
  assert.equal(last().method, 'POST')
  assert(!nodes('input').some(n => n.props.type === 'password'))
  assert.doesNotMatch(text(), /密钥|授权/)
  return last()
}

const newest = { project_id: 'ui/甲 +', project_name: '订单面板', release_id: 'v1/?#', job_id: 'Job-Primary',
  created_at: '2026-09-14 18:02:03', total_files: 3, total_bytes: 2048, integrity: 'unchecked', legacy: false,
  build_passed: true, tests_passed: false, quality_status: 'quality_failed', test_count: 0, repair_attempts: 1 }
const other = { ...newest, project_id: 'other', project_name: '第二项目', job_id: 'job-2' }
const old = { ...newest, release_id: 'previous', legacy: true, job_id: null, created_at: null,
  build_passed: null, tests_passed: null, quality_status: null, total_files: null, total_bytes: null,
  test_count: null, repair_attempts: null }
const files = ['src/main.txt', 'lib/main.txt', '__proto__/子目录/文件.txt'].map((path, i) =>
  ({ path, bytes: i * 1024, sha256: String(i).repeat(64) }))
const detail = { ...newest, integrity: 'verified', delivery_path: '/fixtures/订单', issues: [],
  source_sha256: 'a'.repeat(64), manifest_sha256: 'b'.repeat(64), models: ['fixture/model'], thread_id: 'thread1',
  duration_ms: 62500, pipeline_ms: 1750, build: [{ language: 'Vue', status: 'passed', duration_ms: 90, test_count: null }],
  tests: [{ language: 'Node', status: 'failed', duration_ms: 0, test_count: 0 }],
  repairs: [{ attempt: 1, status: 'repaired' }], files }
const modified = { ...detail, ...old, integrity: 'modified', issues: ['校验值不同'],
  duration_ms: null, pipeline_ms: null, models: [], build: [], tests: [], repairs: [] }
const summary = { projects: 2, releases: 3, files: 6, attempts: 3, succeeded: 2,
  success_rate: 66.67, unavailable: 1, truncated: true }
const base = '/api/deliveries/ui%2F%E7%94%B2%20%2B/v1%2F%3F%23'
const open = row => click(`查看交付 ${row.project_id} / ${row.release_id}`)
async function search(value) { byLabel('搜索交付').props.onInput({ target: { value } }); await flush() }
async function test() {
  app.mount(root); await flush()
  assert.equal(last().url, '/api/deliveries'); await reply({ detail: '索引暂不可读' }, 503)
  assert(text().includes('索引暂不可读')); await click('刷新列表')
  await reply({ summary: { ...summary, releases: 0, attempts: 0, succeeded: 0, success_rate: null }, releases: [] })
  assert.match(text(), /流水线成功率—/); assert(text().includes('暂无交付记录'))
  await click('刷新列表'); await reply({ summary, releases: [newest, other, old] })
  assert.match(text(), /66.67%仅非复用流水线·成功2\/3/); assert.match(text(), /1个版本不可用.*统计可能不完整/)
  const first = last(); assert.equal(first.url, base)
  assert.deepEqual(nodes('option').map(n => n.props.value), [newest.release_id, old.release_id])
  await search('JOB-primary'); assert.equal(nodes('button').filter(n => n.props['aria-label']?.startsWith('查看交付')).length, 1)
  await search('不存在'); assert(text().includes('未找到匹配记录')); await click('清除搜索')
  await open(old); assert(first.signal.aborted); assert(last().url.endsWith('/previous'))
  await reply(modified); await reply(detail, 200, first)
  assert.match(text(), /旧版交付.*校验值不同/); assert.match(text(), /测试用例—修复次数—工作流耗时—流水线耗时—/)
  await click('文件清单')
  const blocked = requests.length
  for (const label of ['预览文件', '下载 ZIP']) {
    const b = button(label); assert(b.disabled); b.onClick(); await flush()
  }
  assert.equal(requests.length, blocked)
  byLabel('同项目历史版本').props.onChange({ target: { value: newest.release_id } }); await flush()
  assert.equal(last().url, base); await reply({ ...detail, ...other, integrity: 'verified' })
  assert(text().includes('版本信息不匹配')); await click('重新校验'); await reply(detail)
  assert.match(text(), /编译通过测试未通过质量验收验收失败测试用例0修复次数1/)
  assert.match(text(), /工作流耗时1分2秒流水线耗时1.75秒使用模型fixture\/model/)
  assert.match(text(), /Vue通过—90ms.*Node未通过00ms.*第1次·已修复/)
  assert(text().includes(detail.manifest_sha256)); assert(text().includes('2KiB'))
  await click('复制路径'); assert.deepEqual(copied, [detail.delivery_path])
  clipboardEnabled = false; await click('复制路径'); assert(text().includes('请手动复制交付路径'))
  await click('文件清单'); await click('目录 src')
  assert(!byLabel('选择文件 src/main.txt')); assert(byLabel('选择文件 lib/main.txt'))
  await click('目录 src'); assert(byLabel('选择文件 __proto__/子目录/文件.txt'))
  await click('选择文件 lib/main.txt'); assert.equal(button('选择文件 lib/main.txt')['aria-current'], 'true')
  assert(!requests.some(r => r.method === 'POST'), 'no automatic preview')
  await post('预览文件')
  assert.equal(last().url, base + '/preview'); assert.equal(last().headers['Content-Type'], 'application/json')
  assert.deepEqual(JSON.parse(last().body), { path: files[1].path })
  const markup = '<b>not HTML</b>\n<script>untrusted</script>'
  await reply({ path: files[1].path, content: markup })
  assert.equal(byLabel('文件内容').text, markup); assert(!all(root).some(n => 'innerHTML' in n.props))
  for (const status of [401, 403]) {
    await post('预览文件'); await reply({ detail: 'do-not-echo' }, status)
    assert(text().includes(`请求被拒绝（HTTP${status}）`)); assert(!text().includes('do-not-echo'))
    assert(!byLabel('文件内容'))
  }
  await post('预览文件'); await reply({ path: files[0].path, content: 'wrong-file' })
  assert(!text().includes('wrong-file')); assert(text().includes('预览文件不匹配'))
  const cancelled = await post('预览文件')
  const count = requests.length
  button('正在预览…').onClick(); button('下载 ZIP').onClick(); await flush()
  assert.equal(requests.length, count)
  await click('交付报告'); assert(cancelled.signal.aborted)
  await reply({ path: files[1].path, content: 'cancelled' }, 200, cancelled)
  await click('文件清单'); assert(!byLabel('文件内容'))
  const slowPreview = await post('预览文件')
  await click('选择文件 src/main.txt'); assert(slowPreview.signal.aborted)
  await reply({ path: files[1].path, content: 'late-file' }); assert(!text().includes('late-file'))
  await post('预览文件'); await reply({ path: files[0].path, content: '' })
  assert(text().includes('空文件'))
  const zip = new Blob(['fixture'], { type: 'application/zip' })
  await post('下载 ZIP'); assert.equal(last().url, base + '/download'); assert.equal(last().body, undefined)
  assert.equal(last().headers, undefined); await reply(zip)
  assert.deepEqual(urls, [zip]); assert.equal(attached, null); assert.equal(downloads[0][0], 'blob:fixture-1')
  assert.match(downloads[0][1], /^[\w.-]+\.zip$/); deferred.splice(0).forEach(fn => fn())
  assert.deepEqual(revoked, ['blob:fixture-1'])
  await post('下载 ZIP'); await reply(new Blob(['text'], { type: 'text/plain' }))
  assert.equal(urls.length, 1); assert(text().includes('未收到有效的ZIP'))
  await post('下载 ZIP'); await reply({ detail: '交付已变化' }, 409)
  assert(text().includes('交付已变化')); assert(button('下载 ZIP').disabled && button('预览文件').disabled)
  await click('重新校验'); await reply(detail)
  const revalidated = await post('下载 ZIP')
  await click('重新校验'); assert(revalidated.signal.aborted)
  await reply(zip, 200, revalidated); assert.equal(downloads.length, 1)
  await reply(detail); await open(other)
  assert.equal(last().url, '/api/deliveries/other/v1%2F%3F%23')
  await reply({ ...detail, ...other, integrity: 'verified' }); assert.equal(nodes('option').length, 1)
  await post('下载 ZIP'); const slowDownload = last()
  await open(newest); assert(slowDownload.signal.aborted); await reply(zip, 200, slowDownload)
  assert.equal(downloads.length, 1)
  for (const state of ['unchecked', 'invalid', 'missing']) {
    await reply({ ...detail, integrity: state }); assert(button('下载 ZIP').disabled)
    await click('重新校验')
  }
  app.unmount(); assert(last().signal.aborted); await reply(detail)
  for (const r of requests) {
    assert.equal(r.credentials, 'omit'); assert.equal(r.redirect, 'error'); assert.equal(r.cache, 'no-store')
    if (r.method === 'GET') { assert.equal(r.headers, undefined); assert.equal(r.body, undefined) }
    else {
      assert.equal(r.method, 'POST'); assert.match(r.url, /\/(preview|download)$/)
      if (r.url.endsWith('/preview')) {
        assert.deepEqual(r.headers, { 'Content-Type': 'application/json' })
        const body = JSON.parse(r.body)
        assert.deepEqual(Object.keys(body), ['path']); assert(files.some(f => f.path === body.path))
      } else { assert.equal(r.headers, undefined); assert.equal(r.body, undefined) }
    }
  }
  console.log('Deliveries: compiled SFCs, overview, search, history, reports, file tree, credential-free text/ZIP, races and cleanup OK')
}
test().catch(err => { console.error(err); process.exitCode = 1 })
