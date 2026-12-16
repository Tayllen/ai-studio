<script setup lang="ts">
import { ref, watch, onMounted, onUnmounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Rocket, Plus, ClipboardList } from 'lucide-vue-next'
import { api } from '../services/api'
import { rememberSubmitted, useMonitorProjects } from '../services/monitorProjects'

const emit = defineEmits<{ 'open-design': [jobId: string] }>()

const { selected: activeId, project: active } = useMonitorProjects()
const title = ref('')
const requirement = ref('')
const jobs = ref<any[]>([])
const detail = ref<any>(null)
const submitting = ref(false)
const dialog = ref(false)
const error = ref('')

let stopped = false
let timer: ReturnType<typeof setTimeout>

const states: Record<string, string> = {
  queued: '等待规划',
  planning: '正在规划',
  awaiting_approval: '等待审批',
  design_queued: '原型待生成',
  designing: '原型生成中',
  awaiting_design: '原型待确认',
  approved: '等待开发',
  developing: '正在开发',
  pause_requested: '正在暂停 · 等待安全边界',
  paused: '已暂停',
  cancel_requested: '正在取消 · 等待安全边界',
  pending: '待执行', running: '运行中', blocked: '依赖阻塞',
  deferred: '已暂缓', started: '已开始', resuming: '恢复中', delivered: '已交付',
  verifying: '质量验收与交付',
  building: '正在构建',
  testing: '正在测试',
  repairing: '自动修复',
  delivering: '正在交付',
  completed: '已完成',
  failed: '失败',
  interrupted: '已中断',
  generation_failed: '代码生成失败', manual_retry: '按上次错误重新生成',
  trailing_comma: '已移除 JSON 尾逗号', blank_key_fragment: '已移除多余的空字段片段',
  python_escapes: '已还原重复转义的 Python 代码',
  retry_json: 'JSON 格式错误，自动重试一次', retry_python: 'Python 语法错误，自动重试一次',
  retry_shape: '交付结构错误，自动重试一次', retry_missing: '缺少交付文件，自动重试一次',
  retry_empty: '交付内容为空，自动重试一次', retry_escapes: '转义异常，自动重试一次',
  retry_file_json: 'JSON 文件格式错误，自动重试一次', retry_encoding: '文本编码错误，自动重试一次',
  cancelled: '已取消'
}

const designStages = ['design_queued', 'designing', 'awaiting_design']
const designFlow = '开发计划审批通过后，系统会先生成视觉原型。只有在设计中心确认原型后，才会开始开发。'
const mayPause = ['approved', 'developing', 'verifying', 'building', 'testing', 'repairing']
const mayCancel = [...mayPause, ...designStages, 'queued', 'planning', 'awaiting_approval', 'paused', 'pause_requested']
const settled = ['completed', 'cancelled', 'paused', 'interrupted', 'failed', 'awaiting_approval', 'awaiting_design']
const workflow = ref<any>(null)
const streamState = ref('')
let stream: EventSource | undefined
let selected = ''
let selectionVersion = 0

// Keep the queue browsable without implicitly fetching a requirement or
// starting an event stream just because the global project changed.
watch(activeId, () => {
  ++selectionVersion
  closeStream()
  selected = ''
  streamState.value = ''
  workflow.value = detail.value = null
  error.value = ''
}, { flush: 'sync' })

function needsDesignReview(plan: any) {
  return plan?.design_review?.enabled === true
}

function openDesign(job: any) {
  if (!designStages.includes(job.status)) return
  activeId.value = job.id
  emit('open-design', job.id)
}

function closeStream() {
  stream?.close()
  stream = undefined
}

function nodeIssues(run: any): string[] {
  return (run?.nodes || []).filter((node: any) => node.issue).map((node: any) => {
    const { message, line, column } = node.issue
    const where = (line ? ` · 第 ${line} 行` : '') + (column ? `，第 ${column} 列` : '')
    return `${node.id} · ${message}${where}`
  })
}

function duration(ms?: number) {
  if (ms == null) return '—'
  return ms >= 1000 ? (ms / 1000).toFixed(1) + ' s' : ms + ' ms'
}

async function monitor(job: any) {
  if (stopped || job.id !== selected) return
  const id = selected
  const version = selectionVersion
  const route = '/api/jobs/' + id
  if (settled.includes(job.status) || !window.EventSource) {
    closeStream()
    streamState.value = settled.includes(job.status) ? '最近记录' : '轮询更新'
    const data = await api(route + '/workflow')
    if (!stopped && version === selectionVersion && selected === id && !stream) workflow.value = data.workflow
    return
  }
  if (stream) return
  streamState.value = '连接中'
  const current = new EventSource(route + '/events')
  stream = current
  current.onmessage = event => {
    if (stream !== current || selected !== id) return
    const data = JSON.parse(event.data)
    workflow.value = data.workflow
    if (detail.value?.id === id) detail.value.status = data.status
    const row = jobs.value.find(x => x.id === id)
    if (row) row.status = data.status
    streamState.value = '实时更新'
    if (settled.includes(data.status)) {
      closeStream()
      streamState.value = '最近记录'
    }
  }
  current.onerror = () => {
    if (stream === current) {
      closeStream()
      streamState.value = '等待重连'
    }
  }
}

async function refresh() {
  const generation = selectionVersion
  try {

    const data = await api('/api/jobs')

    if (stopped || generation !== selectionVersion) return
    const current = active.value?.job
    jobs.value = current && !data.jobs.some((row: any) => row.id === current.id)
      ? [current, ...data.jobs] : data.jobs

    if (selected) {
      const version = selectionVersion
      const data = await api('/api/jobs/' + selected)
      if (!stopped && version === selectionVersion && data.id === selected) {
        detail.value = data
        await monitor(data)
      }
    }

    error.value = ''

  } catch {

    if (!stopped && generation === selectionVersion) error.value = '开发任务数据暂时无法读取'

  } finally {

    if (!stopped) {
      timer = setTimeout(refresh, 3000)
    }

  }
}

async function post(path: string, body?: unknown, version?: number) {

  let key: string
  try {
    const result = await ElMessageBox.prompt('请输入 AI Studio 操作密钥', '操作授权', {
      inputType: 'password', inputValue: '', confirmButtonText: '确认', cancelButtonText: '取消',
      inputValidator: (v: string) => !!v?.trim() || '请输入操作密钥'
    })
    key = result.value.trim()
  } catch {
    return null
  }
  if (!key || stopped || (version != null && version !== selectionVersion)) return null

  const response = await fetch(path, {
    method: 'POST', cache: 'no-store', redirect: 'error', credentials: 'omit',
    headers: {
      'Content-Type': 'application/json',
      'X-AI-Studio-Key': key
    },
    body: body === undefined
      ? undefined
      : JSON.stringify(body)
  })

  if (!response.ok) {
    const data = await response.json().catch(() => null)
    const reason = typeof data?.detail === 'string' ? data.detail : ''
    throw new Error(reason && !reason.includes(key) ? reason : '操作失败')
  }

  return response.json()
}

async function submit() {

  if (!title.value.trim() || !requirement.value.trim()) {

    ElMessage.warning('请填写项目名称和开发需求')
    return
  }

  submitting.value = true

  try {

    const job = await post('/api/jobs', {
      title: title.value,
      requirement: requirement.value
    })

    if (!job) return
    rememberSubmitted(job)
    if (stopped) return
    jobs.value = [job, ...jobs.value.filter(row => row.id !== job.id)]

    title.value = ''
    requirement.value = ''
    dialog.value = false

    ElMessage.success('项目已进入开发队列')

  } catch (e) {

    ElMessage.error(String(e))

  } finally {

    submitting.value = false

  }
}

async function openDetail(row: any) {
  activeId.value = row.id
  closeStream()
  workflow.value = null
  detail.value = null
  selected = row.id
  const version = ++selectionVersion
  try {
    const data = await api('/api/jobs/' + row.id)
    if (version !== selectionVersion || stopped) return
    if (data.id !== row.id) throw new Error('Job mismatch')
    detail.value = data
    await monitor(data)

  } catch {

    if (!stopped && version === selectionVersion) ElMessage.error('无法读取任务详情')

  }
}

async function action(job: any, name: string) {
  if (designStages.includes(job.status) && name !== 'cancel') return

  const version = selectionVersion
  let plan = job.plan
  // Queue summaries may omit the plan, but the approval prompt needs its review flag.
  if (name === 'approve' && !plan) {
    try {
      const current = await api('/api/jobs/' + job.id)
      if (stopped || version !== selectionVersion || current.id !== job.id) return
      if (current.status !== 'awaiting_approval') {
        ElMessage.warning('任务状态已更新，请重新查看任务详情')
        return
      }
      plan = current.plan
    } catch {
      ElMessage.error('无法读取开发方案，请稍后重试')
      return
    }
  }

  try {

    await ElMessageBox.confirm(
      ({
        approve: needsDesignReview(plan) ? `确认审批此开发计划？${designFlow}` : '确认此开发方案？',
        retry: '重试会复核并保留已完成文件，恢复失败及受阻任务，再执行验收。可能调用模型，确认重试？',
        pause: '停止派发新任务。已发出的调用或容器会在安全边界结束，然后保存检查点。',
        resume: '沿用已审批方案和已验证文件，恢复剩余工作？',
        cancel: '确认取消？运行中的调用会先收尾。已生成文件保留，不再继续交付。'
      } as Record<string, string>)[name] || '确认操作？',
      '操作确认', { confirmButtonText: '确认', cancelButtonText: '取消' }
    )

  } catch {
    return
  }

  try {

    if (stopped || version !== selectionVersion) return
    const updated = await post(
      '/api/jobs/' + job.id + '/' + name, undefined, version
    )

    if (!updated || stopped || version !== selectionVersion || updated.id !== job.id) return
    if (detail.value?.id === job.id) {
      ++selectionVersion
      detail.value = updated
      closeStream()
      void monitor(updated).catch(() => { streamState.value = '等待刷新' })
    }

    const index = jobs.value.findIndex(
      item => item.id === job.id
    )

    if (index >= 0) {
      jobs.value[index] = updated
    }

    ElMessage.success('操作成功')

  } catch (e) {

    ElMessage.error(String(e))

  }
}

onMounted(refresh)

onUnmounted(() => {
  stopped = true
  clearTimeout(timer)
  closeStream()
})
</script>

<template>

  <div>

    <header class="development-header">

      <div>
        <h1>开发任务中心</h1>
        <p>需求提交 · 开发方案审批 · LangGraph 运行监控</p>
      </div>

      <el-button type="primary" @click="dialog = true">
        <Plus :size="17" />
        新建开发项目
      </el-button>

    </header>

    <el-alert
      title="提交需求后，系统会生成开发计划。新视觉方案需先审批计划，再生成原型，在设计中心确认原型后才会开始开发。其他方案审批通过后直接进入开发。"
      type="info"
      :closable="false"
      show-icon
    />

    <p v-if="error" class="red">{{ error }}</p>

    <section class="card section">

      <h2><ClipboardList :size="19" /> 开发任务队列</h2>

      <p v-if="active" data-testid="development-current">当前项目：{{ active.label }}</p>
      <el-table
        :data="jobs"
        row-key="id" highlight-current-row :current-row-key="activeId"
        empty-text="暂无开发任务"
        @row-click="openDetail"
      >

        <el-table-column
          prop="title"
          label="项目名称"
          min-width="200"
        />

        <el-table-column label="状态" min-width="130">

          <template #default="{ row }">
            <el-tag>
              {{ states[row.status] || row.status }}
            </el-tag>
          </template>

        </el-table-column>

        <el-table-column
          prop="created_at"
          label="创建时间"
          min-width="200"
        />

        <el-table-column label="操作" min-width="230">

          <template #default="{ row }">

            <el-button
              link
              type="primary"
              @click.stop="openDetail(row)"
            >
              详情
            </el-button>

            <el-button
              v-if="designStages.includes(row.status)"
              link
              type="primary"
              @click.stop="openDesign(row)"
            >
              查看设计
            </el-button>

            <el-button
              v-if="row.status === 'awaiting_approval'"
              link
              type="success"
              @click.stop="action(row, 'approve')"
            >
              审批
            </el-button>

            <el-button
              v-if="['failed','interrupted'].includes(row.status)"
              link
              type="warning"
              @click.stop="action(row, 'retry')"
            >
              重试
            </el-button>

            <el-button v-if="mayPause.includes(row.status)" link type="warning"
              @click.stop="action(row, 'pause')">暂停</el-button>
            <el-button v-if="row.status === 'paused'" link type="success"
              @click.stop="action(row, 'resume')">继续</el-button>
            <el-button
              v-if="mayCancel.includes(row.status)"
              link
              type="danger"
              @click.stop="action(row, 'cancel')"
            >
              取消
            </el-button>

          </template>

        </el-table-column>

      </el-table>

    </section>

    <section v-if="detail" class="card section job-detail">

      <h2>项目详情</h2>

      <h3>{{ detail.title }}</h3>

      <p>任务编号：{{ detail.id }}</p>

      <p>
        当前状态：
        {{ states[detail.status] || detail.status }}
      </p>

      <div v-if="needsDesignReview(detail.plan) || designStages.includes(detail.status)" class="design-review">
        <el-alert
          :title="detail.status === 'awaiting_design' ? '原型已生成，请前往设计中心确认' : '新视觉方案审批流程'"
          :description="designFlow"
          :type="detail.status === 'awaiting_design' ? 'warning' : 'info'"
          :closable="false"
        />
        <div v-if="designStages.includes(detail.status)" class="design-actions">
          <el-button type="primary" @click="openDesign(detail)">查看设计</el-button>
          <el-button type="danger" plain @click="action(detail, 'cancel')">取消任务</el-button>
        </div>
      </div>

      <section v-if="workflow" class="workflow-panel">
        <div class="workflow-title">
          <h3>工作流监控 · {{ workflow.completed }}/{{ workflow.total }} 个节点完成</h3>
          <el-tag size="small" type="info">{{ streamState }}</el-tag>
        </div>
        <el-progress :percentage="Math.floor(100 * workflow.completed / Math.max(1,workflow.total))" />
        <p class="thread">Thread · {{ workflow.thread }}</p>
        <el-alert v-if="workflow.status === 'generation_failed'" type="error" :closable="false"
          title="代码生成失败，本轮尚未执行构建和测试。重试会重新校验已完成文件。" />
        <p v-for="reason in nodeIssues(workflow)" :key="reason" class="red">{{ reason }}</p>
        <el-table :data="workflow.nodes" max-height="380" size="small">
          <el-table-column prop="id" label="节点" min-width="100" />
          <el-table-column prop="role" label="角色" min-width="120" />
          <el-table-column label="任务状态" min-width="115">
            <template #default="{ row }">
              <el-tag :type="row.status === 'failed' ? 'danger' : row.status === 'completed' ? 'success' : 'info'">
                {{ states[row.status] || row.status }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="attempts" label="尝试" width="64" />
          <el-table-column label="就绪等待" min-width="100">
            <template #default="{ row }">{{ duration(row.wait_ms) }}</template>
          </el-table-column>
          <el-table-column label="执行耗时" min-width="100">
            <template #default="{ row }">{{ duration(row.elapsed_ms) }}</template>
          </el-table-column>
        </el-table>
        <el-collapse>
          <el-collapse-item title="最近节点事件、模型排队与修复记录" name="events">
            <div v-for="event in workflow.events" :key="event.seq" class="workflow-line">
              <time>{{ new Date(event.at_ms).toLocaleTimeString() }}</time>
              <code>{{ event.node }}</code>
              <span>{{ states[event.state] || event.state }}
                <small v-if="event.wait_ms != null"> · 等待 {{ duration(event.wait_ms) }}</small>
              </span>
            </div>
          </el-collapse-item>
          <el-collapse-item title="最近检查点" name="checkpoints">
            <div v-for="cp in workflow.checkpoints" :key="cp.cid" class="workflow-line">
              <time>{{ new Date(cp.at_ms).toLocaleTimeString() }}</time>
              <span>步骤 {{ cp.step }}</span><code>{{ cp.cid }}</code>
            </div>
          </el-collapse-item>
        </el-collapse>
      </section>
      <h3>开发需求</h3>

      <pre>{{ detail.requirement }}</pre>

      <h3>开发方案</h3>

      <pre>{{ detail.plan
        ? JSON.stringify(detail.plan, null, 2)
        : '尚未生成开发方案' }}</pre>

      <template v-if="detail.result">

        <h3>执行结果</h3>

        <pre>{{ JSON.stringify(detail.result, null, 2) }}</pre>

      </template>

      <p v-if="detail.project_id">
        关联项目：{{ detail.project_id }}
      </p>

      <p v-if="detail.error" class="red">
        {{ detail.error }}
      </p>

    </section>

    <el-dialog
      v-model="dialog"
      title="创建新的软件开发项目"
      width="min(720px, 95vw)"
    >

      <el-form label-position="top">

        <el-form-item label="项目名称">

          <el-input
            v-model="title"
            maxlength="120"
            placeholder="例如：Go用户管理系统"
          />

        </el-form-item>

        <el-form-item label="软件开发需求">

          <el-input
            v-model="requirement"
            type="textarea"
            :rows="12"
            maxlength="30000"
            show-word-limit
            placeholder="描述项目功能、开发语言、数据库、页面设计及验收要求..."
          />

        </el-form-item>

      </el-form>

      <template #footer>

        <el-button @click="dialog = false">
          取消
        </el-button>

        <el-button
          type="primary"
          :loading="submitting"
          @click="submit"
        >
          <Rocket :size="16" />
          提交开发需求
        </el-button>

      </template>

    </el-dialog>

  </div>

</template>

<style scoped>
.workflow-panel { margin: 18px 0; padding: 16px; border: 1px solid var(--el-border-color); border-radius: 12px; }
.workflow-title { display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; }
.workflow-line { display:grid; grid-template-columns: 90px minmax(90px, 1fr) 2fr; gap:12px; padding:5px 0; }
.workflow-line, .thread { overflow-wrap:anywhere; font-size:13px; }
.thread, .workflow-line time { color:var(--el-text-color-secondary); }
@media (max-width:600px) { .workflow-line { grid-template-columns: 1fr; gap:2px; } }


.development-header {
  display:flex;
  align-items:center;
  justify-content:space-between;
  flex-wrap:wrap;
  gap:12px;
  margin-bottom:25px;
}

.job-detail { overflow-wrap:anywhere; }
.design-review, .design-actions { display:flex; flex-wrap:wrap; align-items:center; gap:12px; }
.design-review { margin:16px 0; }
.design-review .el-alert { flex:1 1 340px; min-width:0; }
.design-actions .el-button + .el-button { margin-left:0; }
@media (max-width:600px) {
  .design-actions { width:100%; }
  .design-actions .el-button { flex:1 1 auto; }
}

pre {
  background:#0b1320;
  color:#b9c8da;
  padding:18px;
  border-radius:10px;
  white-space:pre-wrap;
  overflow-wrap:anywhere;
  line-height:1.7;
}

</style>
