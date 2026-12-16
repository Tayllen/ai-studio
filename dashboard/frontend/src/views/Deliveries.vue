<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { Copy, Download, FileText, RefreshCw, Search, ShieldCheck } from 'lucide-vue-next'
import { useMonitorProjects } from '../services/monitorProjects'
import DeliveryFileTree from '../components/DeliveryFileTree.vue'
import DeliveryReport from '../components/DeliveryReport.vue'
import {
  created, DeliveryError, downloadZip, integrityLabels, releaseURL, request, sameRelease, size,
  type Catalog, type Delivery, type Release
} from '../utils/deliveries'

type Operation = 'preview' | 'download'
const catalog = ref<Catalog | null>(null)
const summary = computed(() => catalog.value?.summary)
const { selected: activeId, project: active, projects, ready, monitorError } = useMonitorProjects()
const allHistory = ref(false)
const historyVisible = computed(() => allHistory.value || (ready.value && !activeId.value && !monitorError.value))
const boundId = computed(() => {
  const p = active.value
  if (!p || (p.job && p.job.project_id !== p.id)) return ''
  return p.id
})
function belongs(row: Release) {
  return historyVisible.value || (!!boundId.value && row.project_id === boundId.value &&
    (row.job_id == null || !active.value?.job || row.job_id === activeId.value))
}
const releases = computed(() => (catalog.value?.releases ?? []).filter(belongs))
const query = ref('')
const selected = shallowRef<Release | null>(null)
const detail = shallowRef<Delivery | null>(null)
const file = shallowRef<Delivery['files'][number] | null>(null)
const tab = ref<'report' | 'files'>('report')
const preview = ref<string | null>(null)
const busy = ref<Operation | null>(null)
const loading = ref(false)
const checking = ref(false)
const listError = ref('')
const detailError = ref('')
const actionError = ref('')
const notice = ref('')
const verified = computed(() => detail.value?.integrity === 'verified')
const filtered = computed(() => {
  const term = query.value.trim().toLowerCase()
  return term ? releases.value.filter(row =>
    [row.project_name, row.project_id, row.release_id, row.job_id]
      .some(value => value?.toLowerCase().includes(term))
  ) : releases.value
})
const history = computed(() => releases.value.filter(r => r.project_id === selected.value?.project_id))

let listing: AbortController | undefined
let inspection: AbortController | undefined
let operation: AbortController | undefined

function clearOperation() {
  operation?.abort()
  operation = undefined
  busy.value = null
  preview.value = null
  actionError.value = ''
  notice.value = ''
}

function clearDetail() {
  inspection?.abort()
  clearOperation()
  detail.value = null
  file.value = null
  checking.value = false
  detailError.value = ''
}

async function refresh() {
  const previous = selected.value
  listing?.abort()
  const task = listing = new AbortController()
  clearDetail()
  selected.value = null
  catalog.value = null
  listError.value = ''
  loading.value = false
  if (!historyVisible.value && !boundId.value) return
  loading.value = true
  try {
    const result: Catalog = await (await request('/api/deliveries', task.signal)).json()
    if (task.signal.aborted) return
    if (!result?.summary || !Array.isArray(result.releases)) throw new DeliveryError('交付列表格式异常。')
    catalog.value = result
    const row = releases.value.find(r => sameRelease(r, previous)) ?? filtered.value[0] ?? releases.value[0]
    if (row) void inspect(row)
  } catch (error) {
    if (!task.signal.aborted) listError.value = error instanceof DeliveryError ? error.message : '无法读取交付列表，请重试。'
  } finally {
    if (!task.signal.aborted) loading.value = false
  }
}

async function inspect(row: Release) {
  if (!belongs(row)) return
  clearDetail()
  const task = inspection = new AbortController()
  if (!sameRelease(row, selected.value)) tab.value = 'report'
  selected.value = row
  row.integrity = 'unchecked'
  checking.value = true
  try {
    const data: Delivery = await (await request(releaseURL(row), task.signal)).json()
    if (task.signal.aborted) return
    if (!data || !sameRelease(row, data) || !belongs(data) || !Object.hasOwn(integrityLabels, data.integrity) ||
        ![data.files, data.issues, data.models, data.build, data.tests, data.repairs].every(Array.isArray)) {
      throw new DeliveryError('版本信息不匹配或不完整，请重新校验。')
    }
    row.integrity = data.integrity
    detail.value = data
    file.value = data.files[0] ?? null
  } catch (error) {
    if (!task.signal.aborted) detailError.value = error instanceof DeliveryError ? error.message : '读取交付详情失败，请重新校验。'
  } finally {
    if (!task.signal.aborted) checking.value = false
  }
}

function switchVersion(event: Event) {
  const id = (event.target as HTMLSelectElement).value
  const row = history.value.find(r => r.release_id === id)
  if (row) void inspect(row)
}

function selectFile(path: string) {
  const next = detail.value?.files.find(entry => entry.path === path)
  if (!next || file.value === next) return
  if (busy.value !== 'download') clearOperation()
  else preview.value = null
  file.value = next
}

function showReport() {
  if (busy.value === 'preview') clearOperation()
  preview.value = null
  tab.value = 'report'
}

async function copyPath() {
  const current = detail.value
  if (!current?.delivery_path) return
  notice.value = ''
  try {
    await navigator.clipboard.writeText(current.delivery_path)
    if (detail.value === current) notice.value = '交付路径已复制'
  } catch {
    if (detail.value === current) notice.value = '复制失败，请手动复制交付路径。'
  }
}

async function authorize(kind: Operation) {
  try {
    const result = await ElMessageBox.prompt('请输入 AI Studio 操作密钥',
      kind === 'preview' ? '授权预览文件' : '授权下载 ZIP', {
        inputType: 'password', confirmButtonText: '确认', cancelButtonText: '取消',
        inputValidator: (value: string) => !!value?.trim() || '请输入操作密钥'
      })
    return result.value.trim()
  } catch {
    return ''
  }
}

async function access(kind: Operation) {
  const current = detail.value
  const path = kind === 'preview' ? file.value?.path : undefined
  if (busy.value || current?.integrity !== 'verified' || (kind === 'preview' && !path)) return
  const task = operation = new AbortController()
  busy.value = kind
  actionError.value = ''
  notice.value = ''
  if (kind === 'preview') preview.value = null
  try {
    const key = await authorize(kind)
    // A prompt may resolve after navigation, revalidation or unmount.
    if (!key || task.signal.aborted) return
    const response = await request(`${releaseURL(current)}/${kind}`, task.signal, { key, path })
    if (task.signal.aborted) return
    if (kind === 'preview') {
      const data = await response.json()
      if (task.signal.aborted) return
      if (data?.path !== path || typeof data.content !== 'string') throw new DeliveryError('预览文件不匹配，请重新选择。')
      preview.value = data.content
    } else {
      const blob = await response.blob()
      if (!task.signal.aborted) downloadZip(blob, current)
    }
  } catch (error) {
    if (task.signal.aborted) return
    if (error instanceof DeliveryError && [404, 409, 410, 412].includes(error.status)) {
      // The publication may have changed since verification. Lock both actions.
      detail.value = { ...current, integrity: 'unchecked' }
      if (selected.value) selected.value.integrity = 'unchecked'
      preview.value = null
    }
    actionError.value = error instanceof DeliveryError ? error.message : '操作失败，请稍后重试。'
  } finally {
    if (!task.signal.aborted) {
      operation = undefined
      busy.value = null
    }
  }
}

function chooseScope(id: string) {
  if (id) activeId.value = id
  allHistory.value = !id
}

// Abort pending catalog, integrity, preview and download operations even
// during A → B → A. Never auto-open the first release of another job.
watch(activeId, () => { allHistory.value = false }, { flush: 'sync' })
watch([activeId, historyVisible, boundId, () => active.value?.job?.status === 'completed'], () => {
  query.value = ''
  tab.value = 'report'
  void refresh()
}, { flush: 'sync' })
onMounted(refresh)
onBeforeUnmount(() => {
  listing?.abort()
  clearDetail()
})
</script>

<template>
  <div class="deliveries">
    <header class="bar heading">
      <div><div class="eyebrow">AI STUDIO / RELEASES</div><h1>交付中心</h1></div>
      <button :disabled="loading" @click="refresh"><RefreshCw :size="15" />刷新列表</button>
    </header>

    <label v-if="projects.length" class="bar card scope">当前项目
      <select aria-label="交付当前项目" :value="historyVisible ? '' : activeId"
        @change="chooseScope(($event.target as HTMLSelectElement).value)">
        <option v-for="row in projects" :key="row.id" :value="row.id">{{ row.label }}</option>
        <option value="">全部历史交付</option>
      </select>
    </label>
    <p v-if="monitorError" class="problem" role="alert">{{ monitorError }}</p>
    <p v-if="!historyVisible && !boundId" class="card empty" data-testid="delivery-empty">
      {{ activeId ? '当前项目暂无交付记录。' : '正在读取当前项目…' }}
    </p>
    <p v-else-if="loading" role="status" class="card empty">正在读取交付记录…</p>
    <p v-else-if="listError" class="problem" role="alert">{{ listError }}</p>
    <template v-else-if="summary">
      <dl v-if="historyVisible" class="card totals" aria-label="交付概览">
        <div><dt>交付项目</dt><dd>{{ summary.projects ?? '—' }}</dd></div>
        <div><dt>交付版本</dt><dd>{{ summary.releases ?? '—' }}</dd></div>
        <div><dt>交付文件</dt><dd>{{ summary.files ?? '—' }}</dd></div>
        <div class="rate">
          <dt>流水线成功率</dt><dd>{{ summary.success_rate == null ? '—' : `${summary.success_rate}%` }}</dd>
          <small>仅非复用流水线 · 成功 {{ summary.succeeded ?? '—' }} / {{ summary.attempts ?? '—' }}</small>
          <span v-if="summary.success_rate != null" class="track" aria-hidden="true"><i :style="{ width: `${summary.success_rate}%` }" /></span>
        </div>
      </dl>
      <div v-if="historyVisible && (summary.truncated || summary.unavailable)" class="warning" role="status">
        <span v-if="summary.unavailable">{{ summary.unavailable }} 个版本不可用。</span>
        <span v-if="summary.truncated">部分记录未纳入列表，统计可能不完整。</span>
      </div>
      <p v-if="!releases.length" class="card empty" data-testid="delivery-empty">
        {{ historyVisible ? '暂无交付记录' : '当前项目暂无交付记录。' }}
      </p>
      <div v-else class="workspace">
        <aside class="card recent" aria-label="最近交付">
          <div class="bar"><h2>最近交付</h2><small>{{ filtered.length }} / {{ releases.length }}</small></div>
          <label class="search">
            <Search :size="15" />
            <input type="search" aria-label="搜索交付" placeholder="项目、版本或任务 ID" :value="query"
              @input="query = ($event.target as HTMLInputElement).value" />
          </label>
          <div class="releases">
            <button v-for="row in filtered" :key="releaseURL(row)" class="release"
              :aria-label="`查看交付 ${row.project_id} / ${row.release_id}`"
              :aria-pressed="sameRelease(row, selected)" @click="inspect(row)">
              <span class="bar"><strong>{{ row.project_name || row.project_id }}</strong>
                <span class="state" :class="row.integrity">{{ integrityLabels[row.integrity] }}</span>
              </span>
              <code>{{ row.release_id }}</code>
              <span class="bar"><small>{{ created(row.created_at) }}</small><small>{{ row.total_files ?? '—' }} 个文件</small></span>
            </button>
          </div>
          <div v-if="!filtered.length" class="empty">未找到匹配记录 <button @click="query = ''">清除搜索</button></div>
        </aside>

        <section v-if="selected" class="card detail" aria-label="交付详情" :aria-busy="checking">
          <div class="bar versions">
            <label>同项目历史版本
              <select :value="selected.release_id" aria-label="同项目历史版本" @change="switchVersion">
                <option v-for="row in history" :key="row.release_id" :value="row.release_id">
                  {{ row.release_id }} · {{ created(row.created_at) }}
                </option>
              </select>
            </label>
            <button :disabled="checking" @click="inspect(selected)"><ShieldCheck :size="16" />重新校验</button>
          </div>
          <p v-if="checking" class="empty" role="status">正在校验 {{ selected.release_id }}…</p>
          <p v-else-if="detailError" class="problem" role="alert">{{ detailError }}</p>
          <template v-else-if="detail">
            <div class="bar title-line">
              <div>
                <div class="identity">
                  <h2>{{ detail.project_name || detail.project_id }}</h2>
                  <span class="state" :class="detail.integrity">{{ integrityLabels[detail.integrity] }}</span>
                  <span v-if="detail.legacy" class="state unchecked">旧版交付</span>
                </div>
                <code>{{ detail.release_id }}</code>
                <p>{{ created(detail.created_at) }} · {{ detail.total_files ?? '—' }} 个文件 · {{ size(detail.total_bytes) }}</p>
              </div>
              <button class="primary" :disabled="!verified || !!busy" @click="access('download')">
                <Download :size="16" />{{ busy === 'download' ? '准备下载…' : '下载 ZIP' }}
              </button>
            </div>
            <div class="bar path">
              <code>{{ detail.delivery_path || '—' }}</code>
              <button :disabled="!detail.delivery_path" @click="copyPath"><Copy :size="14" />复制路径</button>
            </div>
            <p v-if="notice" role="status">{{ notice }}</p>
            <div v-if="!verified || detail.issues.length" class="warning" role="alert">
              <strong v-if="!verified">完整性校验未通过，无法预览或下载。请重新校验。</strong>
              <div v-for="(issue, i) in detail.issues" :key="i">{{ issue }}</div>
            </div>
            <p v-if="actionError" class="problem" role="alert">{{ actionError }}</p>

            <nav aria-label="交付内容">
              <button :aria-pressed="tab === 'report'" @click="showReport">交付报告</button>
              <button :aria-pressed="tab === 'files'" @click="tab = 'files'">文件清单</button>
            </nav>
            <DeliveryReport v-if="tab === 'report'" :delivery="detail" />
            <div v-else class="files">
              <DeliveryFileTree :files="detail.files" :selected-path="file?.path ?? ''" @select="selectFile" />
              <div v-if="file" class="viewer">
                <code>{{ file.path }}</code>
                <div class="bar">
                  <small>{{ size(file.bytes) }}</small>
                  <button :disabled="!verified || !!busy" @click="access('preview')">
                    <FileText :size="15" />{{ busy === 'preview' ? '正在预览…' : '预览文件' }}
                  </button>
                </div>
                <small class="hash">SHA-256 · {{ file.sha256 || '—' }}</small>
                <pre v-if="preview !== null" aria-label="文件内容">{{ preview }}</pre>
                <p v-if="preview === ''">空文件</p>
                <p v-else-if="preview === null && verified">选择文件并授权后，以纯文本查看内容。</p>
              </div>
            </div>
          </template>
        </section>
      </div>
    </template>
  </div>
</template>

<style scoped>
.scope { margin: 18px 0; gap: 12px; padding: 16px; font-weight: 600; }
.scope select { flex: 1; min-width: 0; min-height: 36px; max-width: 100%; }
.deliveries {
  --ink: #e7eef8;
  --muted: #a4b1c4;
  --blue: #88b7ff;
  --green: #49dbb6;
  --red: #ff8c9c;
  --line: #29374a;
  --inset: #0b1320;
  --tint: #192f4c;
  --mono: 'Cascadia Code', 'SFMono-Regular', Consolas, monospace;
  container: deliveries / inline-size;
  color: var(--ink);
  font: 13px/1.5 'HarmonyOS Sans SC', 'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
h1, h2, dl, dd, p { margin: 0; }
h1 { margin-top: 5px; }
h2 { display: block; }
p, small, dt { color: var(--muted); }
code, pre, .hash { font: 12px/1.6 var(--mono); }
code { color: var(--blue); }
.bar, .identity, nav, button, .search { display: flex; align-items: center; gap: 8px; }
.bar { justify-content: space-between; }
.heading, .identity, .versions, .title-line, .viewer .bar { flex-wrap: wrap; }
.heading { margin-bottom: 20px; }
button, input, select { font: inherit; color: inherit; min-width: 0; }
button, select, .search {
  min-height: 36px; border: 1px solid #354660; border-radius: 8px; padding: 7px 12px;
  background: var(--inset);
}
button, select { cursor: pointer; }
button { justify-content: center; }
button:hover:not(:disabled), select:hover { border-color: var(--blue); background: var(--tint); }
button:disabled { opacity: .53; cursor: not-allowed; }
button:focus-visible, select:focus-visible, .search:focus-within {
  outline: 2px solid var(--blue); outline-offset: 2px;
}
button.primary { background: #2262ce; border-color: #3978e0; color: white; }
button.primary:hover:not(:disabled) { background: #184fae; }
.totals {
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)) minmax(200px, 1.6fr);
  gap: 18px; align-items: center; margin-bottom: 18px;
}
.totals > div { padding-left: 16px; border-left: 2px solid var(--line); }
.totals .rate { border-color: var(--green); }
dd { font-size: clamp(23px, 3cqi, 32px); font-weight: 650; letter-spacing: -.03em; }
.rate dd { color: var(--green); }
.track { display: block; background: var(--line); border-radius: 4px; margin-top: 8px; overflow: hidden; }
.track i { display: block; height: 3px; background: var(--green); }
.problem, .warning { border-radius: 8px; padding: 12px 14px; line-height: 1.7; margin: 12px 0; }
.problem { background: #3c202d; color: var(--red); }
.warning { background: #342a1e; color: #ffce83; }
.empty { color: var(--muted); padding: 26px 10px; text-align: center; }
.empty button { margin: 12px auto 0; }
.workspace {
  display: grid; grid-template-columns: clamp(254px, 28%, 340px) minmax(0, 1fr);
  align-items: start; gap: 18px;
}
.recent { position: sticky; top: 16px; padding: 16px; }
.search { margin: 14px 0 10px; color: var(--muted); }
input { border: none; outline: none; background: transparent; flex: 1; color: var(--ink); }
input::placeholder { color: var(--muted); }
.releases { display: grid; gap: 6px; overflow-y: auto; max-height: min(72vh, 840px); padding: 4px; margin: 0 -4px; }
.release { display: grid; grid-template-columns: minmax(0, 1fr); width: 100%; text-align: left; padding: 12px; background: transparent; border-color: transparent; }
.release + .release { border-top-color: var(--line); }
.release[aria-pressed="true"] { border-color: #3e659a; background: var(--tint); box-shadow: inset 3px 0 var(--blue); }
.release code { color: var(--muted); }
.release[aria-pressed="true"] code { color: var(--blue); }
.state { flex: none; border-radius: 5px; padding: 2px 7px; font-size: 12px; color: var(--red); background: #432330; }
.state.unchecked { color: #bbcae0; background: #243349; }
.state.verified { color: var(--green); background: #103832; }
.state.modified { color: #ffce83; background: #42321b; }
.detail { container: release / inline-size; }
.versions { align-items: flex-end; gap: 12px; border-bottom: 1px solid var(--line); padding-bottom: 18px; }
.versions label { display: grid; grid-template-columns: minmax(0, 1fr); gap: 6px; min-width: 0; flex: 1 1 190px; color: var(--muted); }
select { width: 100%; color: var(--ink); text-overflow: ellipsis; }
.title-line { margin: 19px 0 13px; }
.title-line h2 { font-size: 19px; }
.title-line code { display: inline-block; margin: 5px 0; }
.path { padding: 8px 12px; background: var(--inset); border-radius: 8px; margin-bottom: 10px; }
.path code { user-select: all; color: var(--muted); }
.path button { flex: none; background: none; color: var(--blue); border: none; padding: 4px; }
nav { margin: 16px 0; border-bottom: 1px solid var(--line); }
nav button { background: none; border: 0; border-bottom: 2px solid transparent; border-radius: 0; padding: 10px 14px; color: var(--muted); }
nav button[aria-pressed="true"] { border-bottom-color: var(--blue); color: var(--blue); }
.files { display: grid; grid-template-columns: minmax(210px, 32%) minmax(0, 1fr); align-items: start; gap: 14px; }
.viewer { min-width: 0; display: grid; gap: 12px; grid-template-columns: minmax(0, 1fr); }
.viewer code { color: var(--ink); font-size: 13px; }
pre { max-height: 60vh; min-height: 50px; overflow: auto; margin: 0; background: var(--inset); padding: 14px; border-radius: 8px; tab-size: 2; white-space: pre; }
@container deliveries (max-width: 825px) {
  .workspace { grid-template-columns: minmax(0, 1fr); }
  .recent { position: static; }
  .releases { max-height: min(35vh, 320px); }
}
@container deliveries (max-width: 620px) {
  .totals { grid-template-columns: repeat(2, minmax(0, 1fr)); padding: 14px; }
  .totals > div { padding-left: 10px; }
  .detail, .recent { padding: 14px; }
  .heading { margin-bottom: 14px; }
  .path { flex-wrap: wrap; }
  button, select, .search { min-height: 40px; }
}
@container release (max-width: 580px) {
  .files { grid-template-columns: minmax(0, 1fr); }
  .versions label { flex-basis: 100%; }
  .title-line { align-items: start; flex-direction: column; }
}
</style>
