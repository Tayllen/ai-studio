<script setup lang="ts">
import {
  ref,
  computed,
  watch,
  onMounted,
  onUnmounted
} from 'vue'

import {
  Hammer,
  FlaskConical,
  ShieldCheck,
  Wrench,
  Package,
  RefreshCw,
  FileCode
} from 'lucide-vue-next'

import { api } from '../services/api'
import { useMonitorProjects } from '../services/monitorProjects'
import TestPolicy from '../components/TestPolicy.vue'
import AssurancePanel from '../components/AssurancePanel.vue'

const { projects, selected, project, monitorError } = useMonitorProjects()
const data = ref<any>(null)
const detail = ref<any>(null)
const category = ref('build')
const dialog = ref(false)
const error = ref('')
const updated = ref('')
const loading = ref(false)

let stopped = false
let timer: ReturnType<typeof setTimeout>
let detailRequest = 0
let listRequest = 0

const categories = [
  {
    key: 'build',
    title: '自动编译',
    icon: Hammer
  },
  {
    key: 'tests',
    title: '自动化测试',
    icon: FlaskConical
  },
  {
    key: 'quality',
    title: '质量验收',
    icon: ShieldCheck
  },
  {
    key: 'repair',
    title: 'AI 自动修复',
    icon: Wrench
  },
  {
    key: 'pipeline',
    title: '交付流水线',
    icon: Package
  }
]

const rows = computed(() =>
  data.value?.reports?.[category.value] || []
)

const modules = computed<any[]>(() => {
  const value = detail.value?.report?.modules
  return Array.isArray(value) ? value : []
})

// Policy evidence has a dedicated, allowlisted presentation. Never echo raw
// reasons or extra policy fields via the general JSON viewer (even nested).
const reportJson = computed(() => JSON.stringify(
  detail.value?.report,
  (key, value) => key === 'test_policy' ? undefined : value,
  2
))

const states: Record<string, string> = {
  passed: '通过',
  failed: '失败',
  completed: '已完成',
  delivered: '已交付',
  quality_failed: '质量验收失败',
  verification_incomplete: '测试证据不足',
  environment_unavailable: '环境未就绪',
  pipeline_failed: '流水线失败',
  no_tests: '未发现测试',
  unsupported: '暂不支持',
  already_passed: '无需修复',
  repaired: '已修复',
  pending: '等待执行'
}

function stateName(report: any) {

  if (!report) return '暂无报告'

  if (report.status) {
    return states[report.status] || report.status
  }

  if (report.success === true) return '通过'

  if (report.success === false) return '失败'

  return '未知'
}

function tagType(report: any) {

  if (report?.status === 'verification_incomplete') return 'warning'

  if (report?.success === true) return 'success'

  if (report?.success === false) return 'danger'

  if (['failed', 'quality_failed', 'pipeline_failed'].includes(
    report?.status
  )) return 'danger'

  if (['passed', 'delivered', 'repaired'].includes(
    report?.status
  )) return 'success'

  return 'info'
}

function number(value: any) {
  return value === undefined || value === null
    ? '—'
    : value
}

function duration(value: any) {

  if (typeof value !== 'number') return '—'

  return value.toFixed(2) + ' s'
}

async function refresh() {
  const id = selected.value
  const request = ++listRequest
  if (!id || !project.value?.ready || project.value.id !== id) return
  const current = () => !stopped && request === listRequest && selected.value === id && project.value?.ready
  try {
    const result = await api('/api/quality/' + encodeURIComponent(id))
    if (!current()) return
    if (result?.project_id !== id || !result.reports || !result.latest) throw new Error('Report mismatch')
    data.value = result
    updated.value = new Date().toLocaleTimeString()
    error.value = ''
  } catch {
    if (current()) error.value = '质量报告暂时无法读取。'
  }
}

async function loop() {

  await refresh()

  if (!stopped) {
    timer = setTimeout(loop, 5000)
  }
}

// Both tabs and summary cards change category. Invalidate in-flight reads
// even if the user immediately switches back to the original selection.
watch([selected, category, () => project.value?.ready], () => {
  detailRequest++
  loading.value = false
  detail.value = null
  dialog.value = false
}, { flush: 'sync' })

// A new job does not have reports until its own workspace is available.
// Guard both the polling request and modal against late A → B → A replies.
watch([selected, () => project.value?.ready], () => {
  data.value = null
  updated.value = error.value = ''
  void refresh()
}, { flush: 'sync' })

async function openReport(row: any) {

  if (row.type !== category.value) return
  const request = ++detailRequest
  const project = selected.value
  const { type, id } = row

  detail.value = null
  dialog.value = false
  loading.value = true

  try {

    const url =
      '/api/quality/' +
      encodeURIComponent(project) +
      '/report/' +
      encodeURIComponent(type) +
      '?report_id=' +
      encodeURIComponent(id)

    const result = await api(url)

    if (
      stopped ||
      request !== detailRequest ||
      project !== selected.value
    ) return

    const summary = result?.summary
    if (!summary || (summary.type != null && summary.type !== type) ||
        (summary.id != null && summary.id !== id)) {
      error.value = '报告详情与所选报告不匹配。'
      return
    }
    error.value = ''
    detail.value = result
    dialog.value = true

  } catch {

    if (request === detailRequest) {
      error.value = '报告详情读取失败。'
    }

  } finally {

    if (request === detailRequest) {
      loading.value = false
    }

  }
}

onMounted(loop)

onUnmounted(() => {
  stopped = true
  clearTimeout(timer)
})
</script>

<template>

  <div>

    <header class="quality-header">

      <div>
        <h1>编译、测试与修复中心</h1>
        <p>真实构建 · 自动化测试 · AI 修复 · 质量验收</p>
      </div>

      <el-button @click="refresh">
        <RefreshCw :size="16" />
        刷新报告
      </el-button>

    </header>

    <section class="card section">

      <h2>选择开发项目</h2>

      <el-select
        v-model="selected"
        aria-label="编译测试当前项目"
        placeholder="暂无项目"
        style="width:100%"
      >

        <el-option
          v-for="project in projects"
          :key="project.id"
          :label="project.label"
          :value="project.id"
        />

      </el-select>

      <p v-if="project && !project.ready" data-testid="quality-empty">当前项目暂无编译、测试或交付报告。</p>
      <p v-else>最后更新：{{ updated || '等待采集' }}</p>

    </section>

    <p v-if="monitorError" class="red">{{ monitorError }}</p>
    <p v-if="error" class="red">{{ error }}</p>

    <div class="quality-grid section">

      <section
        v-for="item in categories"
        :key="item.key"
        class="card quality-card"
        :class="{ selected: category === item.key }"
        @click="category = item.key"
      >

        <div class="quality-card-head">

          <component :is="item.icon" :size="24" />

          <el-tag
            :type="tagType(data?.latest?.[item.key])"
          >
            {{ stateName(data?.latest?.[item.key]) }}
          </el-tag>

        </div>

        <h3>{{ item.title }}</h3>

        <div class="number">
          {{ data?.reports?.[item.key]?.length ?? '—' }}
        </div>

        <small>可读取的历史报告数量</small>

        <p>
          最近耗时：
          {{ duration(data?.latest?.[item.key]?.duration) }}
        </p>

      </section>

    </div>

    <section class="card section">

      <h2>最新验收记录</h2>

      <div class="summary-grid">

        <div>
          <small>编译模块</small>
          <strong>{{ number(data?.latest?.build?.total) }}</strong>
        </div>

        <div>
          <small>编译通过模块</small>
          <strong class="green">
            {{ number(data?.latest?.build?.passed) }}
          </strong>
        </div>

        <div>
          <small>测试通过模块</small>
          <strong class="green">
            {{ number(data?.latest?.tests?.passed) }}
          </strong>
        </div>

        <div>
          <small>测试失败模块</small>
          <strong class="red">
            {{ number(data?.latest?.tests?.failed) }}
          </strong>
        </div>

        <div>
          <small>修复次数</small>
          <strong>
            {{ number(data?.latest?.repair?.attempts) }}
          </strong>
        </div>

        <div>
          <small>最终流水线状态</small>
          <el-tag :type="tagType(data?.latest?.pipeline)">
            {{ stateName(data?.latest?.pipeline) }}
          </el-tag>
        </div>

      </div>

      <p>
        以上数据来自各类型最新历史报告，
        不代表同一次执行，也不代表当前源代码已重新通过验收。
      </p>

    </section>

    <section class="card section">

      <h2><FileCode :size="18" /> 历史执行报告</h2>

      <el-tabs v-model="category">

        <el-tab-pane
          v-for="item in categories"
          :key="item.key"
          :label="item.title"
          :name="item.key"
        />

      </el-tabs>

      <el-table
        :data="rows"
        v-loading="loading"
        empty-text="暂无对应执行报告"
      >

        <el-table-column
          prop="time"
          label="执行时间"
          min-width="180"
        />

        <el-table-column label="状态" min-width="150">

          <template #default="{ row }">

            <el-tag :type="tagType(row)">
              {{ stateName(row) }}
            </el-tag>

          </template>

        </el-table-column>

        <el-table-column label="模块数量">

          <template #default="{ row }">
            {{ number(row.total) }}
          </template>

        </el-table-column>

        <el-table-column label="通过">

          <template #default="{ row }">
            {{ number(row.passed) }}
          </template>

        </el-table-column>

        <el-table-column label="失败">

          <template #default="{ row }">
            {{ number(row.failed) }}
          </template>

        </el-table-column>

        <el-table-column label="耗时">

          <template #default="{ row }">
            {{ duration(row.duration) }}
          </template>

        </el-table-column>

        <el-table-column label="操作">

          <template #default="{ row }">

            <el-button
              type="primary"
              link
              @click="openReport(row)"
            >
              查看详情
            </el-button>

          </template>

        </el-table-column>

      </el-table>

      <p v-if="data?.truncated" class="muted">
        历史报告较多，当前仅展示最近记录。
      </p>

      <p v-if="data?.errors" class="red">
        有 {{ data.errors }} 份候选报告无法正常读取。
      </p>

    </section>

    <el-dialog
      v-model="dialog"
      title="质量报告详情"
      width="min(1100px, 95vw)"
      top="5vh"
    >

      <template v-if="detail">

        <div class="report-heading">

          <h3>{{ detail.summary.name }}</h3>

          <el-tag :type="tagType(detail.summary)">
            {{ stateName(detail.summary) }}
          </el-tag>

        </div>

        <p>执行时间：{{ detail.summary.time }}</p>

        <p>执行耗时：{{ duration(detail.summary.duration) }}</p>

        <AssurancePanel
          v-if="dialog && category === 'quality' && detail.report?.assurance"
          :report="detail.report.assurance"
        />

        <TestPolicy
          v-if="dialog && category === 'quality' && detail.report?.test_policy != null"
          :policy="detail.report.test_policy"
        />

        <section
          v-for="(module, index) in modules"
          :key="index"
          class="module-card"
        >

          <div class="report-heading">

            <strong>
              {{ module.language || '模块' }} ·
              {{ module.relative_path || '.' }}
            </strong>

            <el-tag :type="tagType(module)">
              {{ stateName(module) }}
            </el-tag>

          </div>

          <p>
            测试数量：{{ number(module.test_count) }}
          </p>

          <p v-if="module.diagnosis">
            错误分类：
            {{ module.diagnosis.error_type || '未知' }}
          </p>

          <p v-if="module.diagnosis">
            是否支持自动修复：
            {{ module.diagnosis.repairable === true
              ? '是'
              : module.diagnosis.repairable === false
              ? '否'
              : '未知' }}
          </p>

          <p v-if="module.diagnosis?.description">
            {{ module.diagnosis.description }}
          </p>

          <template v-if="module.result?.stdout">

            <h4>标准输出 STDOUT</h4>
            <pre>{{ module.result.stdout }}</pre>

          </template>

          <template v-if="module.result?.stderr">

            <h4>运行输出 STDERR</h4>
            <pre>{{ module.result.stderr }}</pre>

          </template>

          <template v-if="module.diagnosis?.locations?.length">

            <h4>诊断文件位置</h4>

            <pre>{{ JSON.stringify(module.diagnosis.locations, null, 2) }}</pre>

          </template>

        </section>

        <el-collapse>

          <el-collapse-item
            title="查看结构化 JSON 报告"
            name="json"
          >

            <pre>{{ reportJson }}</pre>

          </el-collapse-item>

        </el-collapse>

      </template>

    </el-dialog>

  </div>

</template>

<style scoped>

.quality-header {
  display:flex;
  justify-content:space-between;
  align-items:center;
  gap:15px;
}

.quality-grid {
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(170px,1fr));
  gap:16px;
}

.quality-card {
  cursor:pointer;
  transition:border-color .2s,background .2s;
}

.quality-card:hover {
  border-color:#5797ff;
}

.quality-card.selected {
  border-color:#5797ff;
  background:#14233a;
}

.quality-card-head {
  display:flex;
  justify-content:space-between;
  align-items:center;
  color:#79aaff;
}

.quality-card h3 {
  font-size:15px;
  margin-top:22px;
}

.summary-grid {
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(140px,1fr));
  gap:15px;
}

.summary-grid > div {
  background:#0b1320;
  padding:18px;
  border-radius:10px;
  min-width:0;
}

.summary-grid strong {
  display:block;
  font-size:27px;
  margin-top:12px;
}

.summary-grid .el-tag {
  margin-top:15px;
  max-width:100%;
}

.report-heading {
  display:flex;
  align-items:center;
  justify-content:space-between;
  gap:10px;
}

.module-card {
  padding:18px;
  margin:15px 0;
  border:1px solid #253044;
  border-radius:10px;
  background:#101925;
}

pre {
  padding:18px;
  background:#080d15;
  border:1px solid #253044;
  border-radius:8px;
  color:#b9c8da;
  white-space:pre-wrap;
  overflow-wrap:anywhere;
  max-height:450px;
  overflow:auto;
  font-size:12px;
  line-height:1.8;
}

</style>
