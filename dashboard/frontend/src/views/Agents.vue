<script setup lang="ts">
import { computed, ref, onMounted, onUnmounted } from 'vue'
import { Bot, Cpu, Info } from 'lucide-vue-next'
import { api } from '../services/api'
import { useMonitorProjects } from '../services/monitorProjects'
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

const { projects, selected, project, monitorError } = useMonitorProjects()
const catalog = ref<Agent[]>([])
const error = ref('')
let timer: ReturnType<typeof setTimeout>
let stopped = false

// These describe a job stage, not a model invocation or a development subtask.
const stages: Record<string, Activity & { role: string }> = {
  queued: { role: 'manager', label: '规划排队中', type: 'info', detail: '等待开始制定开发计划。' },
  planning: { role: 'manager', label: '规划中', type: 'primary', detail: '当前阶段：梳理需求、制定开发计划。' },
  awaiting_approval: { role: 'manager', label: '计划待审批', type: 'warning', detail: '开发计划已生成，等待审批。' },
  design_queued: { role: 'designer', label: '设计排队中', type: 'info', detail: '等待生成或修改设计原型。' },
  designing: { role: 'designer', label: '设计中', type: 'primary', detail: '当前阶段：生成或修改设计原型。' },
  awaiting_design: { role: 'designer', label: '原型待确认', type: 'warning', detail: '原型已生成，请在设计中心确认或提出修改意见。' }
}

const inactive: Record<string, string> = {
  failed: '任务失败', cancelled: '任务已取消', interrupted: '任务已中断',
  cancel_requested: '正在取消', paused: '已暂停', pause_requested: '正在暂停',
  completed: '任务已完成', approved: '等待开发'
}

function taskActivity(stats: Stats | undefined): Activity {
  if (stats?.failed) return { label: '失败', type: 'danger', detail: '存在失败的开发子任务。' }
  if (stats?.running) {
    const titles = Array.isArray(stats.current_tasks) ? stats.current_tasks.join(' / ') : ''
    return { label: '运行中', type: 'primary', detail: titles || '开发子任务执行中。' }
  }
  if (stats?.blocked) return { label: '依赖阻塞', type: 'warning', detail: '等待前置任务完成。' }
  if (!stats?.total) return { label: '未分配', type: 'info', detail: '暂无开发子任务。' }
  if (stats.completed === stats.total) return { label: '已完成', type: 'success', detail: '该角色的开发子任务已完成。' }
  return { label: '等待中', type: 'info', detail: '等待执行开发子任务。' }
}

const agents = computed(() => {
  const p = project.value
  const status = p?.job?.status ?? p?.status ?? ''
  const stage = status === 'failed' && p?.job?.has_plan === false && !p.job.project_id
    ? { role: 'manager', label: '规划失败', type: 'danger' as const, detail: '开发计划未生成。' }
    : stages[status]
  const stopLabel = inactive[status]
  return catalog.value.map(agent => {
    const stats = p?.ready ? (p.agents?.[agent.role] as Stats | undefined) : undefined
    const progress = stats?.total && typeof stats.progress === 'number' && stats.progress >= 0 && stats.progress <= 100
      ? stats.progress : null
    // Keep recorded outcomes, but never present an old running task as live.
    const historical = !!(stage || stopLabel)
    let activity: Activity
    if (stage?.role === agent.role) {
      activity = stage
    } else if (historical && stats?.total && !stats.running && (stats.failed || stats.completed === stats.total)) {
      activity = taskActivity(stats)
    } else if (stopLabel && !stats?.total) {
      activity = taskActivity(undefined)
    } else if (stopLabel) {
      activity = { label: stopLabel, type: 'info', detail: stats ? '以下为已记录的开发子任务统计。' : '暂无开发子任务记录。' }
    } else if (stage) {
      activity = { label: '待开发', type: 'info', detail: '当前仍处于开发前的准备阶段。' }
    } else if (!p?.ready) {
      activity = { label: p ? '暂无统计' : '暂无项目', type: 'info', detail: '暂无可读取的开发子任务。' }
    } else {
      activity = taskActivity(stats)
    }
    return { ...agent, stats, progress, activity, historical }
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

    <section class="card section">

      <h2>当前项目</h2>

      <el-select
        v-model="selected"
        filterable
        placeholder="请选择项目"
        style="width:100%"
      >

        <el-option
          v-for="p in projects"
          :key="p.id"
          :label="p.label"
          :value="p.id"
        />

      </el-select>

      <JobStage v-if="project?.job" :job="project.job" :ready="project.ready" />

    </section>

    <div class="agent-grid section">

      <section
        v-for="a in agents"
        :key="a.role"
        class="card agent-card"
      >

        <div class="agent-heading">

          <div class="agent-icon">
            <Bot :size="26" />
          </div>

          <el-tag :type="a.activity.type">
            {{ a.activity.label }}
          </el-tag>

        </div>

        <h3>{{ a.name }}</h3>
        <small>{{ a.role }}</small>

        <div class="model">

          <Cpu :size="15" />

          <div>
            <strong>{{ a.provider || '未配置' }}</strong>
            <small>{{ a.model || '默认或未指定模型' }}</small>
          </div>

        </div>

        <div class="current-task">
          <Info :size="15" aria-hidden="true" />
          <span>{{ a.activity.detail }}</span>
        </div>

        <template v-if="a.stats">
          <div class="number">
            {{ a.progress === null ? '—' : a.progress + '%' }}
          </div>

          <el-progress
            v-if="a.progress !== null"
            :percentage="a.progress"
            :show-text="false"
            :color="a.stats.failed ? '#ff657a' : '#35d6ac'"
          />

          <div class="task-stats">
            <div>
              <strong>{{ a.stats.completed ?? '—' }}</strong>
              <small>完成</small>
            </div>
            <div v-if="a.historical">
              <strong>{{ a.stats.total ?? '—' }}</strong>
              <small>总计</small>
            </div>
            <div v-else>
              <strong>{{ a.stats.running ?? '—' }}</strong>
              <small>运行</small>
            </div>
            <div>
              <strong>{{ a.stats.pending ?? '—' }}</strong>
              <small>等待</small>
            </div>
            <div>
              <strong>{{ a.stats.failed ?? '—' }}</strong>
              <small>失败</small>
            </div>
          </div>
        </template>

      </section>

    </div>

  </div>

</template>

<style scoped>

.agent-grid {
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(min(250px,100%),1fr));
  gap:18px;
}

.agent-heading {
  display:flex;
  align-items:center;
  justify-content:space-between;
}

.agent-icon {
  color:#77aaff;
  background:#1b3050;
  border-radius:12px;
  padding:12px;
  display:flex;
}

.model {
  background:#0d1420;
  padding:12px;
  border-radius:8px;
  display:flex;
  gap:10px;
  margin-top:18px;
  overflow-wrap:anywhere;
}

.model strong {
  font-size:13px;
}

.model small {
  margin-top:5px;
}

.task-stats {
  display:grid;
  grid-template-columns:repeat(4,1fr);
  margin-top:25px;
  text-align:center;
}

.task-stats strong {
  font-size:20px;
}

.task-stats small {
  margin-top:8px;
}

.current-task {
  border-top:1px solid #253044;
  margin-top:20px;
  padding-top:15px;
  display:flex;
  gap:8px;
  font-size:12px;
  color:#a9b9cf;
  line-height:1.5;
  overflow-wrap:anywhere;
}

.current-task svg {
  flex-shrink:0;
  margin-top:2px;
}

</style>
