<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import {
  Check, Columns2, Download, Eye, Image, Monitor, Palette, RefreshCw,
  Send, Smartphone, Tablet
} from 'lucide-vue-next'
import { useMonitorProjects } from '../services/monitorProjects'
import DesignFrame from '../components/DesignFrame.vue'
import {
  checkPreview, DesignError, designPost, listDesigns, matches, savePrototype, startHint,
  type Action, type DesignJob, type Preview
} from '../utils/designs'

const props = defineProps<{ initialJobId?: string }>()
const emit = defineEmits<{ development: [] }>()
const devices = [
  { name: '手机', width: 390, icon: Smartphone },
  { name: '平板', width: 768, icon: Tablet },
  { name: '桌面', width: 1280, icon: Monitor }
]
const states = new Map([
  ['quota_waiting', '等待额度重置'], ['rate_waiting', '等待限流解除'],
  ['design_queued', '待生成'], ['designing', '生成中'], ['awaiting_design', '待确认'],
  ['awaiting_start', '待启动开发'], ['approved', '等待开发'], ['developing', '开发中'], ['completed', '已完成'],
  ['failed', '失败'], ['interrupted', '已中断'], ['cancel_requested', '取消中'],
  ['cancelled', '已取消'], ['paused', '已暂停'], ['stage_waiting', '等待阶段环境'], ['verifying', '验收中']
])
const jobs = shallowRef<DesignJob[]>([])
const { selected: activeId, project: active, ready: monitorReady } = useMonitorProjects()
const jobId = ref(activeId.value || props.initialJobId || '')
const job = computed(() => jobs.value.find(item => item.id === jobId.value))
const primaryVersion = ref<number | null>(null)
const compareVersion = ref<number | null>(null)
const primary = shallowRef<Preview | null>(null)
const comparison = shallowRef<Preview | null>(null)
const frameKey = ref({ main: 0, compare: 0 })
const width = ref(1280)
const fit = ref(true)
const feedback = ref('')
const localImage = ref('')
const imagePicker = ref<HTMLInputElement>()
const loading = ref(false)
const listError = ref('')
const problem = ref('')
const notice = ref('')
const locked = ref(false)
const busy = ref<Action | null>(null)
const revision = computed(() => job.value?.versions.find(v => v.version === primaryVersion.value))
const baseline = computed(() => job.value?.versions.find(v => v.version === compareVersion.value))
const others = computed(() => job.value?.versions.filter(v => v.version !== primaryVersion.value) ?? [])
const latest = computed(() => !!revision.value && revision.value === job.value?.versions[0])
const reviewable = computed(() => latest.value && job.value?.status === 'awaiting_design' &&
  job.value.approved_version === null && !locked.value && !listError.value)
const editable = computed(() => reviewable.value && matches(primary.value, revision.value) && !busy.value)
const canRevise = computed(() => editable.value && !!feedback.value.trim() && feedback.value.length <= 2000)
const failed = computed(() => ['failed', 'interrupted'].includes(job.value?.status ?? ''))
const panels = computed(() => [
  { side: 'main' as const, name: '主版本', version: revision.value, preview: primary.value },
  { side: 'compare' as const, name: '对比版本', version: baseline.value, preview: comparison.value }
].filter(panel => !!panel.version))
const statusHint = computed(() => {
  const current = job.value
  if (!current) return ''
  if (current.status === 'design_queued') return '原型已进入生成队列，完成后可在这里预览。'
  if (current.status === 'designing') return '正在生成原型，完成后将自动更新版本列表。'
  if (failed.value) return '任务未完成，请先到「开发任务」查看失败原因。在原任务上重试设计会再次调用模型。'
  if (current.approved_version != null) {
    const readOnly = `已确认 V${current.approved_version}，所有设计版本只读。`
    return current.status === 'awaiting_start' ? readOnly + startHint : readOnly
  }
  if (current.status === 'awaiting_start') return startHint
  if (!current.versions.length) return '当前任务暂无可预览的版本。'
  if (!latest.value) return '历史版本只读。请选择最新版本并加载预览后再提交改稿或审批。'
  if (current.status !== 'awaiting_design') return '当前任务不在设计确认阶段，版本只读。'
  return ''
})

type Side = 'main' | 'compare'
let pollTimer: ReturnType<typeof setTimeout> | undefined
let listing: AbortController | undefined
let operation: AbortController | undefined

function displayDate(iso: string) {
  const date = new Date(iso)
  return Number.isFinite(date.valueOf()) ? date.toLocaleString('zh-CN', { hour12: false }) : '—'
}

let fileEpoch = 0
function clearImage() {
  ++fileEpoch
  if (localImage.value) URL.revokeObjectURL(localImage.value)
  localImage.value = ''
}

async function compareImage(event: Event) {
  const picker = event.target as HTMLInputElement
  const file = picker.files?.[0]
  picker.value = ''
  if (!file || !primary.value || job.value?.approved_version !== primaryVersion.value) return
  chooseComparison('')
  const epoch = fileEpoch
  try {
    if (file.type !== 'image/png' || file.size > 8 * 1024 * 1024) throw new Error()
    const header = new DataView(await file.slice(0, 24).arrayBuffer())
    const w = header.getUint32(16), h = header.getUint32(20)
    if (header.getUint32(0) !== 0x89504e47 || header.getUint32(4) !== 0x0d0a1a0a ||
        header.getUint32(12) !== 0x49484452 || !w || !h || w * h > 16000000) throw new Error()
    if (epoch !== fileEpoch) return
    const url = URL.createObjectURL(file)
    try {
      const image = new window.Image()
      image.src = url
      await image.decode()
      if (epoch === fileEpoch) localImage.value = url
    } finally {
      if (localImage.value !== url) URL.revokeObjectURL(url)
    }
  } catch {
    if (epoch === fileEpoch) problem.value = '请选择有效的 PNG 截图（最大 8 MiB、1600 万像素）。'
  }
}

function cancelOperation() {
  clearImage()
  operation?.abort()
  operation = undefined
  busy.value = null
}

function selectJob(id: string, version?: number) {
  cancelOperation()
  jobId.value = id
  primaryVersion.value = version ?? job.value?.versions[0]?.version ?? null
  compareVersion.value = null
  primary.value = comparison.value = null
  feedback.value = problem.value = notice.value = ''
  locked.value = false
}

function chooseProject(id: string) {
  if (jobs.value.some(row => row.id === id)) activeId.value = id
}

// A project can exist without a prototype. Do not substitute another
// project's design or keep its pending operations, feedback or frame alive.
watch(activeId, id => selectJob(id), { flush: 'sync' })

function chooseComparison(value: string) {
  cancelOperation()
  compareVersion.value = value === '' ? null : Number(value)
  comparison.value = null
  problem.value = ''
}

// An unchanged poll keeps the preview. A different publication or workflow
// state invalidates the pending confirmation, draft and frames.
function identity(item?: DesignJob) {
  return item && JSON.stringify([item.id, item.status, item.approved_version,
    item.versions.map(v => [v.version, v.sha256])])
}

async function refresh() {
  clearTimeout(pollTimer)
  listing?.abort()
  const task = listing = new AbortController()
  loading.value = true
  try {
    const result = await listDesigns(task.signal)
    if (task.signal.aborted) return
    const before = identity(job.value)
    jobs.value = result
    listError.value = ''
    if (!jobId.value && monitorReady.value && !activeId.value && result[0]) chooseProject(result[0].id)
    else if (before !== identity(job.value)) {
      // Use the server's current stage, not an older submission notice.
      selectJob(jobId.value)
    }
  } catch {
    if (task.signal.aborted) return
    listError.value = '设计任务列表暂不可用，已暂停审批和改稿。请刷新重试。'
    cancelOperation()
  } finally {
    if (!task.signal.aborted) {
      loading.value = false
      pollTimer = setTimeout(refresh, 5000)
    }
  }
}

function downloadHtml() {
  const current = primary.value
  if (!current || !matches(current, revision.value)) return
  savePrototype(new Blob([current.html], { type: 'text/html;charset=utf-8' }), jobId.value, current)
}

async function run(action: Action, side: Side = 'main', page?: string) {
  const current = job.value
  const version = side === 'main' ? revision.value : baseline.value
  const preview = side === 'main' ? primary.value : comparison.value
  if (!current || !version || busy.value || listError.value) return
  if (action !== 'preview' && (side !== 'main' || !matches(preview, version))) return
  if (page !== undefined && !preview?.screens.some(s => s.id === page)) return
  if (action === 'approve' && !editable.value) return
  if (action === 'revise' && !canRevise.value) return

  const deviceWidth = width.value
  const body: Record<string, number | string> = { version: version.version }
  if (action === 'preview') {
    if (page !== undefined) body.page = page
  } else {
    body.sha256 = version.sha256
    if (action === 'revise') body.feedback = feedback.value.trim()
    if (action === 'snapshot' && preview) {
      body.page = preview.page
      body.width = deviceWidth
    }
  }

  const task = operation = new AbortController()
  busy.value = action
  problem.value = notice.value = ''
  try {
    const response = await designPost(current, version, action, body, task.signal)
    if (task.signal.aborted || !response) return
    if (action === 'preview') {
      const result = await response.json()
      if (task.signal.aborted) return
      const checked = checkPreview(result, version, page)
      frameKey.value[side]++
      if (side === 'main') primary.value = checked
      else comparison.value = checked
    } else if (action === 'snapshot' && preview) {
      const png = await response.blob()
      if (!task.signal.aborted) savePrototype(png, current.id, preview, deviceWidth)
    } else {
      // No duplicate approval while a stale index is catching up.
      locked.value = true
      if (action === 'approve') {
        const result = await response.json().catch(() => null)
        if (task.signal.aborted) return
        if (result?.status !== 'awaiting_start' || (result.id != null && result.id !== current.id) ||
            (result.approved_version != null && result.approved_version !== version.version)) {
          problem.value = '无法核对设计确认结果，请刷新任务状态。'
          await refresh()
          return
        }
        notice.value = `已确认 V${version.version}，待启动开发。${startHint}`
      } else {
        notice.value = '改稿意见已提交，正在等待新版本。'
      }
      feedback.value = ''
      await refresh()
    }
  } catch (error) {
    if (task.signal.aborted) return
    if (error instanceof DesignError && [404, 409, 410, 412].includes(error.status)) {
      primary.value = comparison.value = null
      compareVersion.value = null
      feedback.value = ''
      void refresh()
    }
    problem.value = error instanceof DesignError ? error.message : '请求未完成，请刷新任务状态后重试。'
  } finally {
    if (operation === task) { busy.value = null; operation = undefined }
  }
}

onMounted(refresh)
onBeforeUnmount(() => {
  clearTimeout(pollTimer)
  listing?.abort()
  cancelOperation()
})
</script>

<template>
  <div class="design-center">
    <header class="page-head bar">
      <div><div class="eyebrow">AI STUDIO / DESIGN</div><h1>设计中心</h1></div>
      <div class="tools">
        <button @click="emit('development')">开发任务</button>
        <button :disabled="loading" @click="refresh"><RefreshCw :size="15" />刷新</button>
      </div>
    </header>

    <!-- The global monitor can trail the design response by one poll. Show phase only from the design index. -->
    <p v-if="active" data-testid="design-current">当前项目：{{ job ? `${job.title} · ${job.id}` : active.label }}</p>
    <div v-if="listError" class="banner danger" role="alert">{{ listError }}</div>
    <div v-if="!jobs.length" class="card placeholder">
      <Palette :size="34" />
      <h2>{{ loading ? '正在读取设计任务…' : listError ? '暂时无法读取任务' : '暂无设计任务' }}</h2>
      <p>视觉方案审批通过后，生成的原型会在这里等待确认。</p>
      <button @click="emit('development')">前往开发任务</button>
    </div>
    <template v-else>
      <section class="card selectors" aria-label="选择设计">
        <label>设计任务
          <select :value="jobId" aria-label="设计任务" @change="chooseProject(($event.target as HTMLSelectElement).value)">
            <option v-if="!job" :value="jobId" disabled>{{ active?.job?.title || jobId }} · 暂无原型</option>
            <option v-for="item in jobs" :key="item.id" :value="item.id">
              {{ item.title }} · {{ states.get(item.status) ?? '只读' }} · {{ item.id }}
            </option>
          </select>
        </label>
        <label>主版本
          <select :value="primaryVersion ?? ''" aria-label="主版本" :disabled="!revision"
            @change="selectJob(jobId, Number(($event.target as HTMLSelectElement).value))">
            <option v-if="!revision" value="">暂无版本</option>
            <option v-for="(v, index) in job?.versions" :key="v.version" :value="v.version">
              V{{ v.version }}{{ index === 0 ? ' · 最新' : ' · 历史' }}{{ job?.approved_version === v.version ? ' · 已确认' : '' }}
            </option>
          </select>
        </label>
        <label>对比版本
          <select :value="compareVersion ?? ''" aria-label="对比版本" :disabled="!primary || !others.length || !!busy"
            @change="chooseComparison(($event.target as HTMLSelectElement).value)">
            <option value="">不对比</option>
            <option v-for="v in others" :key="v.version" :value="v.version">V{{ v.version }} · {{ displayDate(v.created_at) }}</option>
          </select>
        </label>
      </section>
      <p v-if="!job" class="banner">当前项目暂无设计记录。你可以等待原型生成，或切换到其他项目。</p>
      <template v-else>
        <section class="card workspace" aria-label="原型工作台">
          <div class="bar title-row">
            <div class="identity"><h2>{{ job.title }}</h2><span class="state" :class="{ waiting: job.status === 'awaiting_design' || job.status === 'awaiting_start', failed }">{{ states.get(job.status) ?? '只读' }}</span></div>
            <small>更新于 {{ displayDate(job.updated_at) }}</small>
          </div>
          <div v-if="notice" class="banner success" role="status">{{ notice }}</div>
          <div v-if="statusHint" class="banner" :class="{ danger: failed }" role="status">
            {{ statusHint }} <button v-if="failed" @click="emit('development')">返回开发任务</button>
          </div>
          <div v-if="problem" class="banner danger" role="alert">{{ problem }}</div>
          <template v-if="revision">
            <div class="toolbar bar">
              <div class="tools" role="group" aria-label="设备视口">
                <button v-for="device in devices" :key="device.width" :aria-pressed="width === device.width"
                  :aria-label="`${device.name} ${device.width}`" @click="width = device.width">
                  <component :is="device.icon" :size="16" />{{ device.name }} <span>{{ device.width }}</span>
                </button>
                <button :aria-pressed="fit" aria-label="适应宽度" @click="fit = !fit">{{ fit ? '适应宽度' : '1:1' }}</button>
              </div>
              <div class="tools">
                <template v-if="primary && job.approved_version === primaryVersion">
                  <input ref="imagePicker" hidden type="file" accept="image/png" aria-label="选择成品截图" @change="compareImage" />
                  <button :disabled="!!busy" @click="imagePicker?.click()">对照成品截图</button>
                </template>
                <button :disabled="!primary" @click="downloadHtml"><Download :size="15" />下载 HTML</button>
                <button :disabled="!primary || !!busy || !!listError" @click="run('snapshot')"><Image :size="15" />导出 PNG</button>
              </div>
            </div>
            <div class="panes" :class="{ comparing: baseline || localImage }">
              <article v-for="panel in panels" :key="panel.side" :aria-label="panel.name">
                <header class="bar pane-head">
                  <strong>{{ panel.name }} · V{{ panel.version?.version }}</strong>
                  <small>{{ panel.side === 'compare' || !reviewable ? '只读' : '待审阅' }} · {{ displayDate(panel.version?.created_at || '') }}</small>
                </header>
                <template v-if="panel.preview">
                  <div class="pages tools" role="group" :aria-label="`${panel.name}首屏`">
                    <span>首屏</span>
                    <button v-for="screen in panel.preview.screens" :key="screen.id" :aria-pressed="panel.preview.page === screen.id"
                      :disabled="!!busy || !!listError" @click="run('preview', panel.side, screen.id)">{{ screen.title }}</button>
                  </div>
                  <DesignFrame :key="frameKey[panel.side]" :html="panel.preview.html" :width="width" :fit="fit"
                    :title="`${panel.name} V${panel.preview.version} 原型`" />
                  <div v-if="panel.preview.storage" class="storage" aria-label="原型容量">
                    <strong>{{ panel.preview.screens.length }} 屏</strong>
                    <span v-if="panel.preview.storage.compressed">无损压缩 · 展开 {{ (panel.preview.storage.expanded_bytes / 1024).toFixed(1) }} KiB</span>
                    <span>存储 {{ (panel.preview.storage.stored_bytes / 1024).toFixed(1) }} / 80 KiB</span>
                  </div>
                  <p v-if="panel.preview.summary" class="summary">{{ panel.preview.summary }}</p>
                  <p v-if="panel.preview.feedback" class="summary"><span>上次改稿意见：</span>{{ panel.preview.feedback }}</p>
                </template>
                <div v-else class="placeholder canvas">
                  <Eye :size="28" />
                  <h3>{{ panel.side === 'main' ? '交互原型' : '历史版本' }}</h3>
                  <p>点击下方按钮加载所选版本，不会自动预览。</p>
                  <button class="blue" :disabled="!!busy || !!listError" @click="run('preview', panel.side)">
                    <Columns2 v-if="panel.side === 'compare'" :size="16" />{{ panel.side === 'main' ? '预览原型' : '加载对比' }}
                  </button>
                </div>
              </article>
              <article v-if="localImage" aria-label="成品截图">
                <header class="bar pane-head"><strong>成品截图 · 仅本机</strong><small>手动对照</small></header>
                <div class="pages tools"><button @click="clearImage">移除截图</button></div>
                <DesignFrame html="" :image="localImage" :width="width" :fit="fit" title="本机成品截图" />
                <p class="summary">只在本机浏览器显示，不上传或保存。请选择与设计相同设备和页面的截图。</p>
              </article>
            </div>
            <p v-if="primary" class="help">原型内可点击链接切页。导出使用主版本选定的首屏，PNG 还会使用当前设备宽度。</p>
          </template>
        </section>
        <section v-if="reviewable && revision" class="card review" aria-label="设计审批">
          <div class="bar"><h2>审阅 V{{ revision.version }}</h2><small :title="revision.sha256">SHA-256 · {{ revision.sha256.slice(0, 12) }}</small></div>
          <p v-if="!primary">请先预览最新版本，再提交改稿意见或确认设计。</p>
          <template v-else>
            <p>确认设计后不会自动开始开发。{{ startHint }}</p>
            <label for="design-feedback">改稿意见</label>
            <textarea id="design-feedback" v-model="feedback" :disabled="!!busy" maxlength="2000" rows="3"
              placeholder="例如：把首页筛选移到顶部，突出主按钮，保留当前配色。" />
            <div class="bar review-actions">
              <small>改稿会再次调用模型 · {{ feedback.length }} / 2000</small>
              <div class="tools">
                <button :disabled="!canRevise" @click="run('revise')"><Send :size="15" />提交改稿</button>
                <button class="blue" :disabled="!editable" @click="run('approve')"><Check :size="16" />确认设计</button>
              </div>
            </div>
          </template>
        </section>
      </template>
    </template>
  </div>
</template>

<style scoped>
.design-center {
  --ink: #e7eef8;
  --quiet: #a5b6cb;
  --blue: #8bb8ff;
  --line: #29384e;
  --paper: #0c1522;
  --tint: #192f4d;
  container: design / inline-size;
  color: var(--ink);
  font: 13px/1.55 'HarmonyOS Sans SC', 'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
h1, h2, h3, p { margin: 0; }
h1 { margin-top: 4px; }
h2 { font-size: 17px; }
p, small, label { color: var(--quiet); }
small { font-size: 12px; }
.bar, .identity, .tools, button { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.bar { justify-content: space-between; }
.page-head { margin-bottom: 18px; }
.card + .card { margin-top: 16px; }
button, textarea, select {
  min-width: 0; max-width: 100%; font: inherit; color: var(--ink);
  border: 1px solid #354760; border-radius: 8px; background: var(--paper);
}
button, select { min-height: 36px; cursor: pointer; padding: 7px 12px; }
button { justify-content: center; gap: 6px; }
button:disabled { opacity: .5; cursor: not-allowed; }
button:hover:not(:disabled), select:hover:not(:disabled), button[aria-pressed="true"] {
  color: #badaff; border-color: #4979b3; background: var(--tint);
}
button.blue { color: #fff; border-color: #4481e9; background: #245fc8; }
button.blue:hover:not(:disabled) { background: #174fae; color: #fff; border-color: #6197ee; }
button:focus-visible, textarea:focus-visible, select:focus-visible { outline: 2px solid var(--blue); outline-offset: 3px; }
.selectors {
  display: grid; grid-template-columns: minmax(0, 2fr) minmax(145px, 1fr) minmax(150px, 1.1fr);
  gap: 16px; padding-block: 16px;
}
.selectors label { min-width: 0; }
select { display: block; width: 100%; text-overflow: ellipsis; margin-top: 5px; }
select:disabled { color: #8a9ab1; cursor: not-allowed; }
.title-row { margin-bottom: 16px; }
.identity { min-width: 0; }
.state { padding: 2px 9px; font-size: 12px; border-radius: 5px; background: #22334b; color: #b2d0fc; }
.state.waiting, .success { color: #58e4c0; background: #113831; }
.banner {
  display: flex; align-items: center; flex-wrap: wrap; gap: 10px;
  background: var(--tint); color: #bed7fb; padding: 12px 14px; margin: 12px 0; border-radius: 9px;
}
.banner:last-child { margin-bottom: 0; }
.banner.success { color: #58e4c0; background: #113831; }
.state.failed, .danger { color: #ffacb5; background: #402532; }
.toolbar { padding: 14px 0; border-block: 1px solid var(--line); gap: 12px; }
.toolbar button span { color: #a4bce1; font-size: 12px; }
.panes { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; }
.panes.comparing { grid-template-columns: repeat(2, minmax(0, 1fr)); }
article { min-width: 0; }
.pane-head { min-height: 46px; padding: 10px 0; }
.pane-head strong { color: var(--blue); }
.storage { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 14px; margin-top: 10px; color: var(--quiet); font-size: 12px; font-variant-numeric: tabular-nums; }
.storage strong { color: #58e4c0; }
.pages { margin-bottom: 12px; gap: 6px; }
.pages > span { color: var(--quiet); margin-right: 4px; }
.pages button { min-height: 30px; padding: 4px 10px; font-size: 12px; border-radius: 6px; }
.placeholder { display: grid; justify-items: center; align-content: center; text-align: center; gap: 9px; min-height: 280px; }
.placeholder svg { color: var(--blue); }
.placeholder h3 { font-size: 16px; font-weight: 600; }
.placeholder button { margin-top: 8px; }
.canvas {
  min-height: clamp(264px, 42vh, 470px); border-radius: 10px; border: 1px solid var(--line); padding: 18px;
  background: radial-gradient(ellipse at center, #101c30 0, #0a111ed4 42%, transparent 80%),
    radial-gradient(#29364b 0.8px, transparent 0.9px) 0 0 / 15px 15px, #0a111e;
}
.summary { color: #d4e1f2; margin-top: 12px; white-space: pre-wrap; }
.summary span { color: var(--quiet); }
.help { font-size: 12px; margin-top: 16px; }
.review > .bar:first-child { margin-bottom: 12px; }
.review small[title] { font-family: 'Cascadia Code', Consolas, monospace; }
textarea { width: 100%; display: block; margin: 6px 0 12px; padding: 12px; resize: vertical; }
textarea::placeholder { color: #869ab6; }
@container design (max-width: 735px) {
  .selectors { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
  .selectors label:first-child { grid-column: 1 / -1; }
  .card { padding: 14px; }
  .toolbar { gap: 10px; }
  .toolbar .tools { gap: 5px; }
  .toolbar button { padding-inline: 9px; }
  .review-actions { align-items: flex-start; flex-direction: column; }
}
@container design (max-width: 535px) {
  .panes.comparing { grid-template-columns: minmax(0, 1fr); }
  .panes.comparing article + article { border-top: 1px solid var(--line); }
  .tools { gap: 6px; }
  button, select { min-height: 39px; padding-inline: 9px; }
  .toolbar .tools:first-child { display: grid; width: 100%; grid-template-columns: repeat(3, minmax(0, 1fr)) auto; }
  .toolbar button span { display: none; }
  .toolbar .tools:first-child button { padding-inline: 5px; font-size: 12px; gap: 3px; }
  .page-head h1 { font-size: 24px; }
  .page-head .eyebrow { display: none; }
  .review-actions .tools { width: 100%; }
  .review-actions button { flex: 1 1 auto; }
}
</style>
