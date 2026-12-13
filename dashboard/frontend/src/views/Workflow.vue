<script setup lang="ts">
import {
  ref,
  shallowRef,
  onMounted,
  onUnmounted,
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

import {
  layoutTasks,
  stateNames,
  roleNames
} from '../utils/workflow'

import { api } from '../services/api'

import '@vue-flow/core/dist/style.css'
import '@vue-flow/core/dist/theme-default.css'
import '@vue-flow/controls/dist/style.css'
import '@vue-flow/minimap/dist/style.css'

const projects = ref<any[]>([])
const selected = ref('')
const tasks = ref<any[]>([])
const lifecycle = ref<any>(null)
const selectedTask = ref<any>(null)
const nodes = shallowRef<Node[]>([])
const edges = shallowRef<Edge[]>([])
const error = ref('')
const updated = ref('')

const { fitView } = useVueFlow({
  id: 'project-workflow'
})

let timer: ReturnType<typeof setTimeout>
let stopped = false
let lastProject = ''
let topology = ''

function openTask(event: NodeMouseEvent) {
  selectedTask.value = event.node.data
}

function resetView() {
  fitView({ padding: 0.2 })
}

function reportStatus(report: any) {

  if (!report) return '暂无记录'

  if (report.success === true) return '历史通过'

  if (report.success === false) return '历史失败'

  return report.status || '未知'
}

async function loadProject() {

  const id = selected.value

  if (!id) {

    nodes.value = []
    edges.value = []
    tasks.value = []
    lifecycle.value = null
    return
  }

  try {

    const [detail, life] = await Promise.all([
      api('/api/projects/' + encodeURIComponent(id)),
      api('/api/projects/' + encodeURIComponent(id) + '/lifecycle')
    ])

    if (selected.value !== id || stopped) return

    tasks.value = detail.tasks
    lifecycle.value = life

    const graph = layoutTasks(detail.tasks)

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

      selectedTask.value = detail.tasks.find(
        (task: any) => task.id === selectedTask.value.id
      ) || null
    }

    if (changed) {

      lastProject = id
      topology = signature

      await nextTick()

      requestAnimationFrame(resetView)
    }

    updated.value = new Date().toLocaleTimeString()
    error.value = ''

  } catch {

    error.value = '工作流数据暂时无法读取。'
  }
}

async function refresh() {

  try {

    const data = await api('/api/projects')

    projects.value = data.projects

    if (
      !projects.value.some(
        p => p.id === selected.value
      )
    ) {
      selected.value = projects.value[0]?.id || ''
    }

    await loadProject()

  } catch {

    error.value = '项目列表更新失败。'

  } finally {

    if (!stopped) {
      timer = setTimeout(refresh, 5000)
    }
  }
}

function changeProject() {

  selectedTask.value = null
  lifecycle.value = null
  nodes.value = []
  edges.value = []
  tasks.value = []
  lastProject = ''

  loadProject()
}

onMounted(refresh)

onUnmounted(() => {

  stopped = true
  clearTimeout(timer)
})
</script>

<template>

  <div>

    <div class="workflow-header">

      <div>
        <h1>Agent 可视化工作流</h1>
        <p>真实任务依赖 · 实时状态 · 开发生命周期</p>
      </div>

      <el-button @click="resetView">
        适应画布
      </el-button>

    </div>

    <p v-if="error" class="red">{{ error }}</p>

    <section class="card section">

      <el-select
        v-model="selected"
        @change="changeProject"
        placeholder="选择项目"
        style="width:100%"
      >

        <el-option
          v-for="p in projects"
          :key="p.id"
          :label="p.id"
          :value="p.id"
        />

      </el-select>

      <div class="legend">

        <span style="color:#35d6ac">● 已完成</span>
        <span style="color:#5797ff">● 执行中</span>
        <span style="color:#8190a7">● 等待</span>
        <span style="color:#ff657a">● 失败</span>
        <span style="color:#f6bd60">● 阻塞</span>

        <small>更新：{{ updated || '等待采集' }}</small>

      </div>

    </section>

    <section class="flow-container section">

      <VueFlow
        id="project-workflow"
        v-model:nodes="nodes"
        v-model:edges="edges"
        :min-zoom="0.1"
        :max-zoom="2"
        :nodes-connectable="false"
        :delete-key-code="null"
        fit-view-on-init
        @node-click="openTask"
      >

        <template #node-agentTask="nodeProps">
          <AgentTaskNode :data="nodeProps.data" />
        </template>

        <Background
          :gap="25"
          color="#243247"
        />

        <Controls />

        <MiniMap
          pannable
          zoomable
        />

      </VueFlow>

    </section>

    <section
      v-if="selectedTask"
      class="card section"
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

      <p>
        依赖任务：
        {{ selectedTask.dependencies.join(', ') || '无' }}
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

.workflow-header {
  display:flex;
  justify-content:space-between;
  align-items:center;
}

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

</style>
