<script setup lang="ts">
import {
  computed,
  ref,
  shallowRef,
  watch,
  nextTick,
  onBeforeUnmount
} from 'vue'

import {
  VueFlow,
  BaseEdge,
  useVueFlow
} from '@vue-flow/core'

import type {
  Node,
  Edge,
  NodeMouseEvent
} from '@vue-flow/core'

import { Background } from '@vue-flow/background'
import { Controls } from '@vue-flow/controls'
import { MiniMap } from '@vue-flow/minimap'

import AgentTaskNode from '../components/AgentTaskNode.vue'
import PlanningNode from '../components/PlanningNode.vue'

import {
  layoutTasks,
  dependencyPath,
  stateNames,
  roleNames,
  type Task
} from '../utils/workflow'

import { api } from '../services/api'
import { useMonitorProjects } from '../services/monitorProjects'
import { usePlanSummary } from '../services/planSummary'
import { phaseNodes, workspaceTasks, mergedTasks } from '../utils/planGraph'
import { modelWaitNames } from '../utils/modelWait'
import JobStage from '../components/JobStage.vue'

import '@vue-flow/core/dist/style.css'
import '@vue-flow/core/dist/theme-default.css'
import '@vue-flow/controls/dist/style.css'
import '@vue-flow/minimap/dist/style.css'

const { projects, selected, project, monitorError } = useMonitorProjects()
const { summary, planError, planLoading } = usePlanSummary(project)
const live = shallowRef<Task[] | null>(null)
const lifecycle = shallowRef<any>(null)
const nodes = shallowRef<Node[]>([])
const edges = shallowRef<Edge[]>([])
const error = ref('')
const updated = ref('')
const selectedId = ref('')
const roleFilter = ref('')
const detailSection = ref<HTMLElement | null>(null)
const { fitView, dimensions } = useVueFlow('project-workflow')
const projectId = computed(() => project.value?.id)
const jobStatus = computed(() => project.value?.job?.status)
const phases = computed(() => phaseNodes(project.value?.job, summary.value))
const phaseKey = computed(() => phases.value.map(phase => phase.id).join('|'))
const tasks = computed(() => mergedTasks(jobStatus.value, summary.value, live.value, !!project.value?.job?.project_id))
// A chain can span 100 columns of 334px. Fit even on a phone, but retain
// the original zoom floor for small graphs. The task list stays readable.
const minZoom = computed(() => Math.min(0.1, 0.5 / Math.max(1, tasks.value.length)))
// Filter only the accessible text list; never remove nodes or dependencies.
const roleCounts = computed(() => {
  const counts = new Map<string, number>()
  for (const { role } of tasks.value) counts.set(role, (counts.get(role) ?? 0) + 1)
  return counts
})
const visibleTasks = computed(() => roleFilter.value
  ? tasks.value.filter(task => task.role === roleFilter.value) : tasks.value)
const selectedPhase = computed(() => phases.value.find(phase => phase.id === selectedId.value))
const selectedTask = computed(() => tasks.value.find(task => task.id === selectedId.value))
const compact = computed(() => phases.value.length === 1 && !tasks.value.length)
const canvasKey = computed(() => !!(phases.value.length || project.value?.ready))

const stages: Record<string, string> = {
  ...modelWaitNames,
  awaiting_start: '待启动开发', approved: '等待开发', completed: '已完成', failed: '失败', pause_requested: '正在暂停', cancel_requested: '正在取消',
  running: '运行中', developing: '开发中', verifying: '验收中', building: '构建中', testing: '测试中',
  repairing: '修复中', delivering: '交付中', delivered: '已交付', paused: '已暂停', cancelled: '已取消',
  interrupted: '已中断', integrity_failed: '完整性检查失败', environment_unavailable: '环境未就绪', stage_waiting: '等待阶段环境',
  generation_failed: '生成失败', verification_incomplete: '测试证据不足', quality_failed: '验收失败',
  pipeline_failed: '交付失败', pause: '等待暂停', cancel: '等待取消'
}
function currentStage(run: any) {
  const key = jobStatus.value || run.job_status || run.request || (run.status === 'running' ? run.stage : run.status)
  return stages[key] || key
}

function openTask({ node }: NodeMouseEvent) {
  if (node.data.projectId === projectId.value) selectedId.value = node.id
}

async function inspectNode(id: string) {
  selectedId.value = id
  await nextTick()
  if (selectedId.value === id) detailSection.value?.scrollIntoView({ block: 'nearest' })
}

function resetView() {
  if (nodes.value.length) void fitView({ padding: compact.value ? 0.1 : 0.14, maxZoom: 1.15 })
}

// Only graph structure and viewport changes re-fit the canvas. A clock tick,
// status change or polling result must not move a user-positioned node.
let topology = ''
let frame = 0
function scheduleFit() {
  cancelAnimationFrame(frame)
  frame = requestAnimationFrame(resetView)
}
onBeforeUnmount(() => cancelAnimationFrame(frame))
watch(() => [dimensions.value.width, dimensions.value.height], scheduleFit, { flush: 'post' })
watch(projectId, () => { selectedId.value = ''; roleFilter.value = '' }, { flush: 'sync' })
watch(roleFilter, role => {
  if (role && selectedTask.value && selectedTask.value.role !== role) selectedId.value = ''
})
watch(roleCounts, counts => {
  if (counts.size && roleFilter.value && !counts.has(roleFilter.value)) roleFilter.value = ''
})
watch([projectId, phaseKey, tasks], ([id, phasesKey, rows]) => {
  const signature = JSON.stringify([id, phasesKey, rows.map(task => [task.id, task.dependencies])])
  const changed = signature !== topology
  const positions = new Map(nodes.value.map(n => [n.id, n.position]))
  const graph = layoutTasks(rows, phases.value.length ? 194 : 0)
  const stageNodes: Node[] = phases.value.map((stage, index) => ({
    id: stage.id, type: 'planning', position: { x: index * 334, y: 0 },
    data: { projectId: id, index, stageId: stage.id },
    connectable: false, deletable: false, focusable: false
  }))
  const taskNodes: Node[] = graph.nodes.map(node => ({
    ...node, data: { projectId: id, task: node.data }, focusable: false
  }))
  nodes.value = [...stageNodes, ...taskNodes].map(node => ({
    ...node, position: changed ? node.position : positions.get(node.id) ?? node.position
  }))
  edges.value = graph.edges
  topology = signature
  if (changed) scheduleFit()
}, { immediate: true })

function reportStatus(report: any) {

  if (!report) return '暂无记录'

  if (report.success === true) return '历史通过'

  if (report.success === false) return '历史失败'

  return report.status || '未知'
}

// A job may be visible long before the folder exists. The revision and
// per-watch disposal flag protect both success and error paths, including ABA.
const workspaceKey = computed(() => {
  const row = project.value
  if (!row?.ready || ['queued', 'planning', 'awaiting_approval', 'design_queued', 'designing', 'awaiting_design']
      .includes(row.job?.status ?? '')) return ''
  return JSON.stringify([row.id, row.job?.status, row.job?.updated_at])
})
watch(workspaceKey, (key, _, onCleanup) => {
  live.value = null
  lifecycle.value = null
  updated.value = ''
  error.value = ''
  const id = projectId.value
  if (!key || !id) return
  let disposed = false
  let timer: ReturnType<typeof setTimeout>
  const current = () => !disposed && workspaceKey.value === key
  onCleanup(() => { disposed = true; clearTimeout(timer) })
  const base = '/api/projects/' + encodeURIComponent(id)
  async function poll() {
    try {
      const [detail, report] = await Promise.all([
        api<{ id?: string; tasks: Task[] }>(base),
        api(base + '/lifecycle').catch(() => null)
      ])
      if (!current()) return
      if (!Array.isArray(detail.tasks) || (detail.id != null && detail.id !== id)) throw new Error('Invalid workspace')
      const life = report && (report.project_id == null || report.project_id === id) &&
        report.generation && Array.isArray(report.deliveries) ? report : null
      const samples = Array.isArray(life?.workflow?.nodes) ? life.workflow.nodes : []
      live.value = workspaceTasks(detail.tasks, samples)
      lifecycle.value = life
      error.value = life ? '' : '项目生命周期暂时无法读取，仅显示任务记录。'
      updated.value = new Date().toLocaleTimeString()
    } catch {
      if (!current()) return
      live.value = null
      lifecycle.value = null
      updated.value = ''
      error.value = '工作流数据暂时无法读取，执行状态未知。'
    } finally {
      if (current()) timer = setTimeout(poll, 5000)
    }
  }
  void poll()
}, { immediate: true, flush: 'sync' })
</script>

<template>

  <div>

    <div class="workflow-header">

      <div>
        <h1>Agent 可视化工作流</h1>
        <p>真实任务依赖 · 实时状态 · 开发生命周期</p>
      </div>

      <el-button v-if="canvasKey" data-testid="fit-workflow" @click="resetView">
        适应画布
      </el-button>

    </div>

    <p v-if="monitorError" class="red" role="alert" data-testid="workflow-monitor-error">{{ monitorError }}</p>
    <p v-if="error" class="red" role="alert">{{ error }}</p>
    <p v-if="planError" class="red" role="alert" data-testid="plan-error">{{ planError }}</p>

    <section class="card section">

      <el-select
        v-model="selected"
        data-testid="workflow-project"
        aria-label="选择项目"
        filterable
        placeholder="选择项目"
        style="width:100%"
      >

        <el-option
          v-for="p in projects"
          :key="p.id"
          :label="p.label"
          :value="p.id"
        />

      </el-select>

      <JobStage v-if="project?.job" :job="project.job" :ready="project.ready" :design-stage="summary?.design_stage" show-steps />
      <small v-if="planLoading && !planError" role="status">正在读取计划分工…</small>

      <div v-if="lifecycle?.workflow" class="workflow-overview">
        <el-tag>{{ currentStage(lifecycle.workflow) }}</el-tag>
        <span>{{ lifecycle.workflow.completed }}/{{ lifecycle.workflow.total }} 个节点完成</span>
        <small>Thread · {{ lifecycle.workflow.thread }}</small>
        <details v-if="lifecycle.workflow.checkpoints?.length">
          <summary>最近检查点</summary>
          <p v-for="cp in lifecycle.workflow.checkpoints" :key="cp.cid">
            {{ new Date(cp.at_ms).toLocaleString() }} · 步骤 {{ cp.step }} · {{ cp.cid }}
          </p>
        </details>
      </div>

      <div v-if="tasks.length" class="legend">
        <span v-if="phases.length" class="legend-hint">画布首行为项目阶段，不计入开发任务。连线仅表示任务依赖。</span>

        <span style="color:#35d6ac">● 已完成</span>
        <span style="color:#5797ff">● 执行中</span>
        <span style="color:#8190a7">● 等待</span>
        <span style="color:#ff657a">● 失败</span>
        <span style="color:#f6bd60">● 阻塞</span>

        <small v-if="workspaceKey">执行记录：{{ updated || '等待采集' }}</small>
        <small v-else>已计划 {{ tasks.length }} 项开发任务</small>

      </div>

    </section>

    <div v-if="tasks.length && phases.length" class="mobile-phases section" data-testid="mobile-phases"
      role="group" aria-label="项目阶段摘要">
      <button v-for="phase in phases" :key="phase.id" type="button" :data-role="phase.role" data-testid="phase-summary"
        :data-status="phase.status" :aria-pressed="selectedId === phase.id" @click="inspectNode(phase.id)">
        <span>{{ phase.role === 'manager' ? '项目经理 · 规划' : '设计师 · 原型审核' }}</span>
        <strong :class="{ green: phase.status === 'completed', red: phase.status === 'failed' }">{{ phase.label }}</strong>
      </button>
    </div>

    <section v-if="canvasKey" class="flow-container section" data-testid="workflow-canvas"
      :class="{ 'planning-canvas': compact }" :data-mode="workspaceKey ? 'tasks' : tasks.length ? 'plan' : 'stage'"
      :data-project-id="project?.id" aria-label="Agent 工作流画布">

      <VueFlow
        id="project-workflow"
        v-model:nodes="nodes"
        v-model:edges="edges"
        :min-zoom="minZoom"
        :max-zoom="2"
        :nodes-connectable="false"
        :delete-key-code="null"
        fit-view-on-init
        @nodes-initialized="scheduleFit"
        @node-click="openTask"
      >

        <template #node-planning="{ data }">
          <PlanningNode v-if="project?.job && data.projectId === project.id && phases[data.index]?.id === data.stageId"
            :job="project.job" :stage="phases[data.index]!" />
        </template>

        <template #node-agentTask="nodeProps">
          <AgentTaskNode v-if="nodeProps.data.projectId === projectId" :data="nodeProps.data.task" />
        </template>

        <template #edge-detour="edge">
          <BaseEdge :id="edge.id" :path="dependencyPath(edge)" :style="edge.style" />
        </template>

        <Background
          :gap="25"
          color="#243247"
        />

        <Controls />

        <MiniMap
          v-if="tasks.length"
          node-color="#58728f" mask-color="rgba(4, 12, 22, 0.55)"
          pannable
          zoomable
        />

      </VueFlow>

    </section>

    <details v-if="tasks.length" :key="projectId" class="card section task-list" data-testid="task-list">
      <summary>开发任务清单 · {{ tasks.length }} 项</summary>
      <label class="role-filter">按角色查看
        <select v-model="roleFilter" data-testid="task-role-filter">
          <option value="">全部角色（{{ tasks.length }}）</option>
          <option v-for="[role, count] in roleCounts" :key="role" :value="role">
            {{ roleNames[role] || role }}（{{ count }}）
          </option>
        </select>
      </label>
      <div class="task-rows" :key="roleFilter" data-testid="task-rows">
        <button v-for="task in visibleTasks" :key="task.id" type="button" :aria-pressed="selectedId === task.id"
          :data-task-id="task.id" :data-role="task.role" @click="inspectNode(task.id)">
          <span><small>{{ roleNames[task.role] || task.role }} · {{ task.id }}</small>{{ task.title }}</span>
          <span>{{ stateNames[task.status] || task.status }}</span>
        </button>
      </div>
    </details>

    <section v-if="project?.job && selectedPhase" ref="detailSection" class="card section node-detail"
      :data-testid="selectedPhase.role === 'manager' ? 'planning-detail' : 'design-detail'" :data-job-id="project.job.id">
      <h2>{{ selectedPhase.role === 'manager' ? '项目经理 Agent · 规划详情' : '设计师 Agent · 原型审核详情' }}</h2>
      <h3>{{ project.job.title }}</h3>
      <p>任务编号：{{ project.job.id }}</p>
      <p>阶段状态：{{ selectedPhase.label }}</p>
      <p v-if="selectedPhase.status === 'planning' && project.job.planning_call">
        调用快照：{{ project.job.planning_call.model === 'default' ? '默认模型' : project.job.planning_call.model }} · 已用 {{ project.job.planning_call.elapsed_s }} 秒
      </p>
      <p v-else :class="{ red: selectedPhase.status === 'failed' }">{{ selectedPhase.note }}</p>
      <p v-if="project.job.updated_at">任务更新时间：{{ project.job.updated_at }}</p>
    </section>

    <section v-if="selectedTask" ref="detailSection" class="card section node-detail" data-testid="task-detail"
      :data-project-id="projectId" :data-task-id="selectedTask.id" :data-source="selectedTask.source">
      <h2>任务详情</h2>
      <h3>{{ selectedTask.title }}</h3>
      <p>编号：{{ selectedTask.id }}</p>
      <p>Agent：{{ roleNames[selectedTask.role] || selectedTask.role }} · {{ selectedTask.role }}</p>
      <p>状态：{{ stateNames[selectedTask.status] || selectedTask.status }}</p>
      <p v-if="selectedTask.attempts != null">尝试次数：{{ selectedTask.attempts }}</p>
      <p v-if="selectedTask.issue" class="red">
        {{ selectedTask.issue.message }}
        <span v-if="selectedTask.issue.line"> · 第 {{ selectedTask.issue.line }} 行</span>
        <span v-if="selectedTask.issue.column">，第 {{ selectedTask.issue.column }} 列</span>
      </p>
      <p v-if="selectedTask.elapsed_ms != null">
        <span v-if="selectedTask.wait_ms != null">就绪等待：{{ selectedTask.wait_ms }} ms · </span>执行耗时：{{ selectedTask.elapsed_ms }} ms
      </p>
      <p data-testid="task-dependencies">依赖任务：{{ selectedTask.dependencies.join(', ') || '无' }}</p>
      <div v-if="selectedTask.deliverables" data-testid="task-deliverables">
        <strong>计划交付文件</strong>
        <ul><li v-for="path in selectedTask.deliverables" :key="path"><code>{{ path }}</code></li></ul>
      </div>
      <p v-if="selectedTask.updated_at">更新时间：{{ selectedTask.updated_at }}</p>
    </section>

    <section
      v-if="lifecycle"
      class="card section"
    >

      <h2>项目生命周期</h2>

      <div class="stages">

        <div class="stage">
          <small>01 · 代码开发</small>
          <strong>
            {{ lifecycle.generation.completed }} /
            {{ lifecycle.generation.total }}
          </strong>
        </div>

        <div class="stage">
          <small>02 · 自动构建</small>
          <strong>{{ reportStatus(lifecycle.build) }}</strong>
        </div>

        <div class="stage">
          <small>03 · 自动测试</small>
          <strong>{{ reportStatus(lifecycle.tests) }}</strong>
        </div>

        <div class="stage">
          <small>04 · 质量验收</small>
          <strong>{{ reportStatus(lifecycle.quality) }}</strong>
        </div>

        <div class="stage">
          <small>05 · 修复及交付流水线</small>
          <strong>
            {{ lifecycle.pipeline?.repair_status || '暂无记录' }}
          </strong>
        </div>

        <div class="stage">
          <small>06 · 项目交付</small>
          <strong>
            {{ lifecycle.deliveries.length }} 个历史版本
          </strong>
        </div>

      </div>

      <p>
        构建、测试及交付状态来自历史报告，
        不代表当前源代码已经重新验收。
      </p>

    </section>

  </div>

</template>

<style scoped>
.workflow-overview { display:flex; flex-wrap:wrap; gap:12px; align-items:center; margin-top:16px; overflow-wrap:anywhere; }
.workflow-overview summary { cursor:pointer; color:#84b7ff; }
.workflow-overview details { font-size:13px; }

.workflow-header {
  display:flex;
  justify-content:space-between;
  align-items:center;
  flex-wrap:wrap;
  gap:12px;
}

.mobile-phases { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(245px,100%),1fr)); gap:10px; }
.mobile-phases button { display:flex; gap:10px; align-items:center; text-align:left; font:inherit; font-size:14px;
  padding:13px 16px; border-radius:9px; color:#bbcee6; background:#111d2e; border:1px solid #293a53; cursor:pointer; }
.mobile-phases button::after { content:'›'; margin-left:auto; color:#8dbfff; }
.mobile-phases button:is(:hover,[aria-pressed='true']) { border-color:#89bcff; }
.mobile-phases button:focus-visible, .role-filter select:focus-visible { outline:2px solid #89bcff; }
.role-filter { margin-top:15px; display:flex; align-items:center; gap:12px; font-size:13px; color:#aec4e0; }
.role-filter select { padding:8px; max-width:66%; border:1px solid #324561; border-radius:7px; color:#ddecff; font:inherit; background:#0d1828; }
.task-rows { max-height:min(45vh,420px); overflow:auto; scrollbar-color:#405773 transparent; }
.task-rows small { display:block; color:#93b9ea; margin-bottom:4px; }
.node-detail { overflow-wrap:anywhere; }
.node-detail p { margin:8px 0; }
.node-detail code { color:#abc9ff; }
.node-detail ul { margin:8px 0; padding-left:20px; }
.task-list summary { cursor:pointer; color:#aacbff; }
.task-list button { width:100%; display:flex; gap:12px; justify-content:space-between; text-align:left; background:none;
  color:inherit; font:inherit; padding:14px 8px; border:0; border-bottom:1px solid #263a51; cursor:pointer; overflow-wrap:anywhere; }
.task-list button span:last-child { flex-shrink:0; color:#aec4e0; }
.task-list button[aria-pressed='true'] { background:#192f4a; }
.task-list button:focus-visible, .task-list summary:focus-visible { outline:2px solid #89bcff; }
.legend-hint { width:100%; color:#b5c8e0; line-height:1.5; }

.legend {
  display:flex;
  flex-wrap:wrap;
  gap:20px;
  margin-top:20px;
  font-size:12px;
}

.legend small {
  margin-left:auto;
}

.flow-container {
  height:620px;
  background:#0a101a;
  border:1px solid #253044;
  border-radius:12px;
  overflow:hidden;
}

.flow-container :deep(.vue-flow__minimap) { background:#142233; border:1px solid #2d4158; border-radius:8px; overflow:hidden; }
.planning-canvas { height:clamp(280px,39vh,370px); }
.planning-canvas :deep(.vue-flow__controls) { display:flex; flex-direction:row; }

.stages {
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
  gap:12px;
}

.stage {
  background:#0b1320;
  padding:18px;
  border:1px solid #253044;
  border-radius:9px;
}

.stage strong {
  display:block;
  font-size:16px;
  margin-top:15px;
}

:deep(.vue-flow__controls) {
  box-shadow:0 0 15px #0005;
}

@media(max-width:650px) {
  .workflow-header h1 { font-size:23px; }
  .card { padding:14px; }
  .flow-container:not(.planning-canvas) { height:clamp(270px,40vh,380px); }
  .mobile-phases { grid-template-columns:repeat(auto-fit,minmax(125px,1fr)); }
  .mobile-phases button { display:block; padding:12px; }
  .mobile-phases button::after { display:none; }
  .mobile-phases span { font-size:12px; }
  .mobile-phases strong { display:block; margin-top:6px; font-size:14px; }
  .flow-container :deep(.vue-flow__minimap) { display:none; }
  .legend { gap:10px; }
  .legend small { margin-left:0; width:100%; }
}
</style>
