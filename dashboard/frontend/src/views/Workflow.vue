<script setup lang="ts">
import {
  computed,
  ref,
  shallowRef,
  watch,
  nextTick
} from 'vue'

import {
  VueFlow,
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
  stateNames,
  roleNames
} from '../utils/workflow'

import { api } from '../services/api'
import { planningFailure, stageName, useMonitorProjects } from '../services/monitorProjects'
import JobStage from '../components/JobStage.vue'

import '@vue-flow/core/dist/style.css'
import '@vue-flow/core/dist/theme-default.css'
import '@vue-flow/controls/dist/style.css'
import '@vue-flow/minimap/dist/style.css'

const { projects, selected, project, monitorError } = useMonitorProjects()
const tasks = ref<any[]>([])
const lifecycle = ref<any>(null)
const selectedTask = ref<any>(null)
const nodes = shallowRef<Node[]>([])
const edges = shallowRef<Edge[]>([])
const error = ref('')
const updated = ref('')

const { fitView, dimensions } = useVueFlow('project-workflow')

// The pre-workspace graph represents one observed stage. It is never passed
// through layoutTasks and has no invented tasks, attempts or dependency edges.
const planning = computed(() => {
  const row = project.value
  const job = row?.job
  if (!job || row.ready) return null
  const design = ['design_queued', 'designing', 'awaiting_design'].includes(job.status)
  const earlyStop = ['failed', 'interrupted', 'cancelled', 'cancel_requested'].includes(job.status)
    && !job.project_id && job.has_plan !== true
  if (!design && !earlyStop && !['queued', 'planning', 'awaiting_approval'].includes(job.status)) return null
  const role = design ? 'designer' as const : 'manager' as const
  return { id: `stage:${role}:${job.id}`, role, job }
})
const planningSelected = ref(false)
const canvasKey = computed(() => project.value?.ready ? `workspace:${project.value.id}` : planning.value?.id || '')

let lastProject = ''
let topology = ''

const stages: Record<string, string> = {
  approved: '等待开发', completed: '已完成', failed: '失败', pause_requested: '正在暂停', cancel_requested: '正在取消',
  running: '运行中', developing: '开发中', verifying: '验收中', building: '构建中', testing: '测试中',
  repairing: '修复中', delivering: '交付中', delivered: '已交付', paused: '已暂停', cancelled: '已取消',
  interrupted: '已中断', integrity_failed: '完整性检查失败', environment_unavailable: '环境未就绪',
  generation_failed: '生成失败', verification_incomplete: '测试证据不足', quality_failed: '验收失败',
  pipeline_failed: '交付失败', pause: '等待暂停', cancel: '等待取消'
}
function currentStage(run: any) {
  const key = run.job_status || run.request || (run.status === 'running' ? run.stage : run.status)
  return stages[key] || key
}

function openTask({ node }: NodeMouseEvent) {
  if (node.type === 'planning') {
    planningSelected.value = planning.value?.id === node.id
    return
  }
  if (project.value?.ready) selectedTask.value = tasks.value.find(task => task.id === node.id) || null
}

function resetView() {
  if (nodes.value.length) void fitView(planning.value ? { padding: 0.1, maxZoom: 1.15 } : { padding: 0.2 })
}

// Refit the single stage when rotating a phone, but do not recenter on each
// telemetry refresh or discard the user's zoom on the development graph.
watch(() => [dimensions.value.width, dimensions.value.height], () => {
  if (planning.value) resetView()
}, { flush: 'post' })

function reportStatus(report: any) {

  if (!report) return '暂无记录'

  if (report.success === true) return '历史通过'

  if (report.success === false) return '历史失败'

  return report.status || '未知'
}

async function loadProject(id: string, current: () => boolean) {
  try {

    const [detail, life] = await Promise.all([
      api('/api/projects/' + encodeURIComponent(id)),
      api('/api/projects/' + encodeURIComponent(id) + '/lifecycle')
    ])

    if (!current()) return

    if (!Array.isArray(detail.tasks) || (detail.id != null && detail.id !== id) ||
        (life.project_id != null && life.project_id !== id)) throw new Error('Project mismatch')

    const timings = new Map<string, any>((life.workflow?.nodes || []).map((n: any) => [n.id, n]))
    tasks.value = detail.tasks.map((t: any) => ({ ...t, ...timings.get(t.id) }))
    lifecycle.value = life

    const graph = layoutTasks(tasks.value)

    const signature = JSON.stringify(
      detail.tasks.map((task: any) => [
        task.id, task.dependencies
      ])
    )

    const changed =
      lastProject !== id ||
      topology !== signature

    const oldPositions = new Map<
      string,
      { x: number; y: number }
    >()

    for (const node of nodes.value) {
      oldPositions.set(node.id, {
        x: node.position.x,
        y: node.position.y
      })
    }

    nodes.value = graph.nodes.map(n => ({
      ...n,
      position: changed
        ? n.position
        : oldPositions.get(n.id) || n.position
    }))

    edges.value = graph.edges

    if (selectedTask.value) {

      selectedTask.value = tasks.value.find(
        (task: any) => task.id === selectedTask.value.id
      ) || null
    }

    if (changed) {

      lastProject = id
      topology = signature

      await nextTick()
      if (!current()) return
      requestAnimationFrame(() => { if (current()) resetView() })
    }

    updated.value = new Date().toLocaleTimeString()
    error.value = ''

  } catch {

    if (current()) error.value = '工作流数据暂时无法读取。'
  }
}

// The same Job ID can acquire a workspace while selected. Invalidate the
// previous generation synchronously, including fast A → B → A selections.
watch(canvasKey, (key, _, onCleanup) => {
  selectedTask.value = null
  planningSelected.value = false
  lifecycle.value = null
  nodes.value = []
  edges.value = []
  tasks.value = []
  lastProject = ''
  topology = ''
  updated.value = ''
  error.value = ''
  if (!key) return

  const stage = planning.value
  if (stage) {
    nodes.value = [{
      id: stage.id, type: 'planning', position: { x: 0, y: 0 },
      data: { jobId: stage.job.id, role: stage.role },
      connectable: false, deletable: false, focusable: false
    }]
    return
  }

  const id = project.value?.id
  if (!id || !project.value?.ready) return
  let disposed = false
  let timer: ReturnType<typeof setTimeout>
  const current = () => !disposed && canvasKey.value === key
  const poll = async () => {
    await loadProject(id, current)
    if (current()) timer = setTimeout(poll, 5000)
  }
  onCleanup(() => { disposed = true; clearTimeout(timer) })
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

    <p v-if="monitorError" class="red">{{ monitorError }}</p>
    <p v-if="error" class="red">{{ error }}</p>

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

      <JobStage v-if="project?.job" :job="project.job" :ready="project.ready" show-steps />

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

      <div v-if="project?.ready" class="legend">

        <span style="color:#35d6ac">● 已完成</span>
        <span style="color:#5797ff">● 执行中</span>
        <span style="color:#8190a7">● 等待</span>
        <span style="color:#ff657a">● 失败</span>
        <span style="color:#f6bd60">● 阻塞</span>

        <small>更新：{{ updated || '等待采集' }}</small>

      </div>

    </section>

    <section v-if="canvasKey" class="flow-container section" data-testid="workflow-canvas"
      :class="{ 'planning-canvas': planning }" :data-mode="planning ? 'stage' : 'tasks'"
      :data-project-id="project?.id" aria-label="Agent 工作流画布">

      <VueFlow
        id="project-workflow"
        v-model:nodes="nodes"
        v-model:edges="edges"
        :min-zoom="0.1"
        :max-zoom="2"
        :nodes-connectable="false"
        :delete-key-code="null"
        fit-view-on-init
        @nodes-initialized="resetView"
        @node-click="openTask"
      >

        <template #node-planning="{ data }">
          <PlanningNode v-if="planning && data.jobId === planning.job.id" :job="planning.job" :role="planning.role" />
        </template>

        <template #node-agentTask="nodeProps">
          <AgentTaskNode :data="nodeProps.data" />
        </template>

        <Background
          :gap="25"
          color="#243247"
        />

        <Controls />

        <MiniMap
          v-if="!planning"
          pannable
          zoomable
        />

      </VueFlow>

    </section>

    <section v-if="planning && planningSelected" class="card section node-detail" data-testid="planning-detail"
      :data-job-id="planning.job.id">
      <h2>{{ planning.role === 'manager' ? '项目经理' : '设计师' }} Agent · 节点详情</h2>
      <h3>{{ planning.job.title }}</h3>
      <p>任务编号：{{ planning.job.id }}</p>
      <p>当前状态：{{ stageName(planning.job) }}</p>
      <p v-if="planning.job.status === 'failed'" class="red">{{ planningFailure(planning.job) }}</p>
      <p v-if="planning.job.status === 'planning' && planning.job.planning_call">
        调用快照：{{ planning.job.planning_call.model === 'default' ? '默认模型' : planning.job.planning_call.model }} · 已用 {{ planning.job.planning_call.elapsed_s }} 秒
      </p>
      <p v-if="planning.job.updated_at">更新时间：{{ planning.job.updated_at }}</p>
    </section>

    <section
      v-if="selectedTask"
      class="card section node-detail"
      data-testid="task-detail"
    >

      <h2>任务详情</h2>

      <h3>{{ selectedTask.title }}</h3>

      <p>编号：{{ selectedTask.id }}</p>

      <p>
        Agent：
        {{ roleNames[selectedTask.role] || selectedTask.role }}
      </p>

      <p>
        状态：
        {{ stateNames[selectedTask.status] || selectedTask.status }}
      </p>

      <p>尝试次数：{{ selectedTask.attempts }}</p>
      <p v-if="selectedTask.issue" class="red">
        {{ selectedTask.issue.message }}
        <span v-if="selectedTask.issue.line"> · 第 {{ selectedTask.issue.line }} 行</span>
        <span v-if="selectedTask.issue.column">，第 {{ selectedTask.issue.column }} 列</span>
      </p>
      <p v-if="selectedTask.elapsed_ms != null">
        就绪等待：{{ selectedTask.wait_ms ?? 0 }} ms · 执行耗时：{{ selectedTask.elapsed_ms }} ms
      </p>

      <p>
        依赖任务：
        {{ selectedTask.dependencies?.join(', ') || '无' }}
      </p>

      <p>更新时间：{{ selectedTask.updated_at || '未知' }}</p>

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

.node-detail { overflow-wrap:anywhere; }
.node-detail p { margin:8px 0; }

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
  .flow-container:not(.planning-canvas) { height:clamp(340px,60vh,540px); }
  .flow-container :deep(.vue-flow__minimap) { display:none; }
  .legend { gap:10px; }
  .legend small { margin-left:0; width:100%; }
}
</style>
