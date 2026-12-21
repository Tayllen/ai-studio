<script setup lang="ts">
import { computed, ref, onMounted, onUnmounted } from 'vue'
import { Bot, Cpu, Info } from 'lucide-vue-next'
import { api } from '../services/api'
import { useMonitorProjects } from '../services/monitorProjects'
import { usePlanSummary } from '../services/planSummary'
import { modelWaitNames } from '../utils/modelWait'
import JobStage from '../components/JobStage.vue'

type Agent = { role: string; name: string; provider?: string; model?: string }
type Stats = {
  total?: number; completed?: number; running?: number; pending?: number
  blocked?: number; failed?: number; progress?: number; current_tasks?: string[]
}
type Activity = {
  label: string
  type: 'primary' | 'info' | 'warning' | 'danger' | 'success'
  detail: string
}
type Work = {
  activity: Activity
  stats?: Stats
  titles?: string[]
  progress?: number
}

const { projects, selected, project, monitorError } = useMonitorProjects()
const { summary, planError, planLoading } = usePlanSummary(project)
const catalog = ref<Agent[]>([])
const error = ref('')
let timer: ReturnType<typeof setTimeout>
let stopped = false

// Planning and prototype review are milestones, never development subtasks.
const planning: Record<string, Activity> = {
  queued: { label: '规划排队中', type: 'info', detail: '等待开始制定开发计划。' },
  planning: { label: '规划中', type: 'primary', detail: '正在梳理需求、制定开发计划。' },
  awaiting_approval: { label: '计划待审批', type: 'warning', detail: '开发计划已生成，等待审批。' }
}
const prototypes: Record<string, Activity> = {
  pending: { label: '待设计', type: 'info', detail: '计划通过审批后开始原型设计。' },
  design_queued: { label: '设计排队中', type: 'info', detail: '等待生成或修改设计原型。' },
  designing: { label: '设计中', type: 'primary', detail: '正在生成或修改设计原型。' },
  awaiting_design: { label: '原型待确认', type: 'warning', detail: '请在「设计中心」确认原型或提出修改意见。' },
  failed: { label: '设计失败', type: 'danger', detail: '原型未能生成，请在「开发任务」中查看原因并重试。' },
  cancelled: { label: '设计已取消', type: 'info', detail: '原型设计已取消。' },
  interrupted: { label: '设计已中断', type: 'warning', detail: '原型设计已中断。' },
  cancel_requested: { label: '正在取消设计', type: 'warning', detail: '已收到取消原型设计的请求。' }
}
const inactive: Record<string, string> = {
  ...modelWaitNames,
  failed: '任务失败', cancelled: '任务已取消', interrupted: '任务已中断',
  cancel_requested: '正在取消', paused: '已暂停', stage_waiting: '等待阶段环境', pause_requested: '正在暂停',
  completed: '任务已完成', awaiting_start: '待启动开发', approved: '等待开发'
}

const plan = computed(() => {
  const job = project.value?.job
  return job?.has_plan === true && !planError.value && summary.value?.id === job.id ? summary.value : null
})

const manager = computed<Activity | undefined>(() => {
  const job = project.value?.job
  if (!job) return
  if (job.has_plan === true) return { label: '已完成', type: 'success', detail: '项目规划已完成，开发计划已保存。' }
  if (job.status === 'failed' && job.has_plan === false && !job.project_id) {
    return { label: '规划失败', type: 'danger', detail: '开发计划未生成。' }
  }
  if (!job.project_id && ['cancelled', 'cancel_requested', 'interrupted'].includes(job.status)) {
    return { label: inactive[job.status] || '已停止', type: 'info', detail: '开发计划尚未生成。' }
  }
  return planning[job.status]
})

const designer = computed<Activity | undefined>(() => {
  const status = project.value?.job?.status
  if (!status) return
  const stage = plan.value?.design_stage
  // A generic failed job is not enough evidence to blame the prototype.
  if (stage && ['failed', 'cancelled', 'interrupted', 'cancel_requested'].includes(stage)) return prototypes[stage]
  if (['design_queued', 'designing', 'awaiting_design'].includes(status)) return prototypes[status]
  if (stage === 'pending' && status === 'awaiting_approval') return prototypes.pending
})

const noTasks = computed<Activity>(() => {
  const p = project.value
  if (!p) return { label: '暂无项目', type: 'info', detail: '请选择项目查看任务分配。' }
  if (planError.value) return { label: '分配未知', type: 'warning', detail: '暂时无法读取计划中的任务分配。' }
  if (!plan.value && planLoading.value) return { label: '读取中', type: 'info', detail: '正在读取开发任务分配。' }
  if (plan.value || (p.ready && !p.job?.has_plan)) {
    return { label: '未分配', type: 'info', detail: '该角色没有开发任务。' }
  }
  if (p.job?.has_plan === false && ['failed', 'cancelled', 'interrupted', 'cancel_requested'].includes(p.job.status)) {
    return { label: '计划未生成', type: 'info', detail: '暂无开发任务分配记录。' }
  }
  if (p.job?.has_plan === false || ['queued', 'planning'].includes(p.job?.status ?? '')) {
    return { label: '待规划', type: 'info', detail: '开发计划尚未生成。' }
  }
  return { label: '分配未知', type: 'warning', detail: '暂无可读取的任务分配。' }
})

function validCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

function taskActivity(stats: Stats, stopLabel?: string): Activity {
  // A stopped job can retain running rows in its latest workspace snapshot.
  if (stats.failed && (!stopLabel || !stats.running)) return { label: '失败', type: 'danger', detail: '存在失败的开发任务。' }
  if (!stats.running && stats.completed === stats.total) return { label: '已完成', type: 'success', detail: '该角色的开发任务已完成。' }
  if (stopLabel) return { label: stopLabel, type: 'info', detail: '显示最近记录的开发任务统计。' }
  if (stats.running) return { label: '运行中', type: 'primary', detail: '开发任务执行中。' }
  if (stats.blocked) return { label: '依赖阻塞', type: 'warning', detail: '等待前置任务完成。' }
  return { label: '待执行', type: 'info', detail: '等待执行开发任务。' }
}

function recordedWork(stats: Stats, stopLabel?: string): Work {
  const titles = Array.isArray(stats.current_tasks)
    ? stats.current_tasks.filter(title => typeof title === 'string' && title.trim()) : []
  const activity = taskActivity(stats, stopLabel)
  if (titles.length) activity.detail = stopLabel ? '上次记录的任务' : '当前任务'
  const progress = typeof stats.progress === 'number' && stats.progress >= 0 && stats.progress <= 100
    ? stats.progress : undefined
  return { activity, stats, titles, progress }
}

const agents = computed(() => {
  const p = project.value
  const status = p?.job?.status ?? p?.status ?? ''
  const stopLabel = inactive[status]
  // Keep recorded completions when a retry is waiting for an explicit start.
  const preparing = !!p?.job && (!!designer.value || ['queued', 'planning', 'awaiting_approval'].includes(status) ||
    (['awaiting_start', 'approved'].includes(status) && !p.job.project_id))
  const planned = new Map<string, string[]>()
  for (const task of plan.value?.tasks ?? []) {
    const titles = planned.get(task.role) ?? []
    titles.push(task.title)
    planned.set(task.role, titles)
  }

  function development(role: string): Work {
    const stats = p?.ready && !preparing ? p.agents?.[role] as Stats | undefined : undefined
    const titles = planned.get(role)
    if (stats && validCount(stats.total) && stats.total > 0) {
      const work = recordedWork(stats, stopLabel)
      if (!stopLabel && !work.titles?.length && stats.completed === 0 && stats.pending === stats.total &&
          !stats.running && !stats.failed && titles?.length === stats.total) {
        work.titles = titles
        work.activity.detail = '待执行的计划任务'
      }
      return work
    }
    if (!titles) return { activity: noTasks.value }
    // A plan has no execution data. Only count zero before development starts.
    if (!preparing) return {
      activity: { label: stopLabel || '统计待同步', type: 'info', detail: '计划任务 · 暂无执行统计' },
      stats: { total: titles.length }, titles
    }
    return {
      activity: { label: '待执行', type: 'info', detail: '待执行的计划任务' },
      stats: { total: titles.length, completed: 0 }, titles
    }
  }

  return catalog.value.map(agent => {
    const stage = agent.role === 'manager' ? manager.value : agent.role === 'designer' ? designer.value : undefined
    const work = development(agent.role)
    return {
      ...agent, stage, work, activity: stage ?? work.activity,
      needsApproval: agent.role === 'manager' && p?.job?.has_plan === true && status === 'awaiting_approval',
      prototypeDone: agent.role === 'designer' && plan.value?.design_stage === 'completed',
      showWork: !stage || agent.role !== 'manager' || !!work.stats,
      historical: !!stopLabel || preparing
    }
  })
})

async function refreshCatalog() {
  try {
    const result = await api<Agent[]>('/api/agents')
    if (stopped) return
    if (!Array.isArray(result)) throw new Error('Invalid agent catalog')
    catalog.value = result
    error.value = ''
  } catch {
    if (!stopped) error.value = 'Agent状态更新失败。'
  } finally {
    if (!stopped) timer = setTimeout(refreshCatalog, 3000)
  }
}

onMounted(refreshCatalog)

onUnmounted(() => {
  stopped = true
  clearTimeout(timer)
})
</script>

<template>
  <div>
    <h1>Agent 工作中心</h1>
    <p>{{ catalog.length ? `${catalog.length} 个` : '' }}开发角色 · 模型配置与真实任务状态</p>
    <p v-if="error" class="red" role="alert">{{ error }}</p>
    <p v-if="monitorError" class="red" role="alert">{{ monitorError }}</p>

    <section class="card section project-picker">
      <h2>当前项目</h2>
      <el-select
        v-model="selected"
        filterable
        aria-label="当前项目"
        placeholder="请选择项目"
        style="width:100%"
      >
        <el-option v-for="p in projects" :key="p.id" :label="p.label" :value="p.id" />
      </el-select>
      <JobStage v-if="project?.job" :job="project.job" :ready="project.ready" :design-stage="plan?.design_stage" />
      <p v-if="planError" data-testid="plan-error" class="red" role="alert">{{ planError }}</p>
      <p v-else-if="planLoading && !plan" role="status">正在读取开发计划与任务分配…</p>
    </section>

    <div class="agent-grid section">
      <section
        v-for="a in agents"
        :key="a.role"
        class="card agent-card"
        :data-role="a.role"
        :aria-label="a.name"
      >
        <div class="agent-heading">
          <div class="agent-icon"><Bot :size="20" aria-hidden="true" /></div>
          <div class="identity">
            <h3>{{ a.name }}</h3>
            <small>{{ a.role }}</small>
          </div>
          <el-tag data-testid="agent-status" :type="a.activity.type">{{ a.activity.label }}</el-tag>
        </div>

        <div v-if="a.stage || a.prototypeDone" class="milestone">
          <Info :size="15" aria-hidden="true" />
          <div>
            {{ a.stage?.detail || '设计原型已完成。' }}
            <strong v-if="a.needsApproval">计划待审批，请在「开发任务」中审核。</strong>
          </div>
        </div>

        <div v-if="a.showWork" class="development">
          <div v-if="a.stage || a.work.stats" class="work-heading">
            <strong>开发任务</strong>
            <span v-if="a.stage">{{ a.work.activity.label }}</span>
          </div>
          <div v-if="a.work.stats" class="task-stats">
            <span>总计 <strong data-count="total">{{ a.work.stats.total }}</strong></span>
            <span>完成 <strong v-if="validCount(a.work.stats.completed)" data-count="completed">{{ a.work.stats.completed }}</strong><template v-else>—</template></span>
            <span v-if="!a.historical && a.work.stats.running">运行 <b>{{ a.work.stats.running }}</b></span>
            <span v-if="a.work.stats.pending">等待 <b>{{ a.work.stats.pending }}</b></span>
            <span v-if="a.work.stats.failed" class="red">失败 <b>{{ a.work.stats.failed }}</b></span>
          </div>
          <el-progress
            v-if="a.work.progress !== undefined"
            :percentage="a.work.progress"
            :color="a.work.stats?.failed ? '#ff657a' : '#35d6ac'"
            :aria-label="`${a.name}开发任务进度`"
          />
          <div v-if="!a.stage || a.work.stats" class="current-task">
            {{ a.work.activity.detail }}
            <ul v-if="a.work.titles?.length" :key="project?.id" data-testid="agent-task-titles"
              :aria-label="`${a.name}的任务标题`" :tabindex="a.work.titles.length > 5 ? 0 : undefined">
              <li v-for="(title, index) in a.work.titles" :key="index">{{ title }}</li>
            </ul>
          </div>
        </div>

        <div class="model">
          <Cpu :size="15" aria-hidden="true" />
          <strong>{{ a.provider || '未配置' }}</strong>
          <span>{{ a.model || '默认或未指定模型' }}</span>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.project-picker h2 { margin-bottom:12px; }
.project-picker p { margin:12px 0 0; overflow-wrap:anywhere; }
.agent-grid {
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(min(260px,100%),1fr));
  gap:14px;
}
.agent-card {
  display:flex;
  flex-direction:column;
  gap:12px;
  padding:16px;
  font-size:13px;
  line-height:1.55;
  overflow-wrap:anywhere;
}
.agent-heading,.model,.milestone,.task-stats,.work-heading {
  display:flex;
  align-items:center;
  gap:9px;
}
.agent-icon { display:flex; padding:8px; color:#89b8ff; background:#1b3050; border-radius:10px; }
.identity { flex:1; min-width:0; }
h3 { margin:0; font-size:15px; }
.identity small,.current-task,.model,.task-stats { color:#a9b9cf; }
.agent-heading .el-tag { flex-shrink:0; }
.agent-heading .el-tag--success { --el-tag-text-color:#51dfb6; --el-tag-bg-color:#10332e; --el-tag-border-color:#20614e; }
.milestone { align-items:flex-start; color:#c8d7ec; }
.milestone strong { display:block; color:#f4c16e; font-weight:500; margin-top:4px; }
.milestone svg,.model svg { flex:none; margin-top:2px; color:#87adf1; }
.milestone + .development { border-top:1px solid #29364b; padding-top:10px; }
.work-heading { justify-content:space-between; margin-bottom:5px; }
.work-heading span { color:#b9c8df; font-size:12px; }
.task-stats { flex-wrap:wrap; gap:4px 14px; font-variant-numeric:tabular-nums; }
.task-stats strong { color:#e7eef8; font-size:18px; margin-left:2px; }
.task-stats [data-count="completed"] { color:#62dcba; }
.el-progress { margin:6px 0; }
.current-task { font-size:12px; }
.task-stats ~ .current-task { margin-top:8px; }
ul { margin:4px 0 0; padding:0 6px 0 18px; color:#d9e5f7; font-size:13px;
  max-height:148px; overflow-y:auto; scrollbar-color:#405773 transparent; }
ul:focus-visible { outline:2px solid #89bcff; outline-offset:2px; }
li + li { margin-top:3px; }
li::marker { color:#79adff; }
.model {
  align-items:flex-start;
  margin-top:auto;
  padding:9px 10px;
  background:#0d1420;
  border-radius:8px;
  font-size:12px;
}
.model strong { color:#d4e3fa; }
.model span { min-width:0; }
@media(max-width:600px) {
  .project-picker { padding:14px; }
  .agent-grid { gap:12px; }
}
</style>
