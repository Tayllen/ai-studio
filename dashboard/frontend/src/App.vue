<script setup lang="ts">
import Resources from './views/Resources.vue'
import Deliveries from './views/Deliveries.vue'
import ModelConcurrency from './components/ModelConcurrency.vue'
import SettingsView from './views/Settings.vue'
import ModelsView from './views/Models.vue'
import QualityView from './views/Quality.vue'
import Logs from './views/Logs.vue'
import Tokens from './views/Tokens.vue'
import Development from './views/Development.vue'
import Designs from './views/Designs.vue'
import WorkflowView from './views/Workflow.vue'
import Agents from './views/Agents.vue'
import Projects from './views/Projects.vue'
import { startProjectMonitor, stageName } from './services/monitorProjects'
import { isIdleWait, modelWaitNames } from './utils/modelWait'


import { ref, computed, onMounted, onUnmounted } from 'vue'
import {
  LayoutDashboard, Cpu, MemoryStick, Bot,
  FolderKanban, Workflow, Terminal, Settings,
  HardDrive, Layers, Package, Activity, Palette,
  CircleDot, Server, ChevronRight
} from 'lucide-vue-next'

import { use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { LineChart } from 'echarts/charts'
import {
  GridComponent,
  TooltipComponent
} from 'echarts/components'

import VChart from 'vue-echarts'

use([
  CanvasRenderer,
  LineChart,
  GridComponent,
  TooltipComponent
])

const page = ref('overview')
const designJob = ref('')

function navigate(next: string, jobId = '') {
  if (next === page.value) return
  designJob.value = jobId
  page.value = next
}

const system = ref<any>(null)
const { projects, selected, project: currentProject, monitorError } = startProjectMonitor()
const services = ref<Record<string, boolean | null>>({})
const online = ref(false)
const updated = ref('')
const history = ref<any[]>([])
const error = ref('')

let timer: ReturnType<typeof setTimeout>
let stopped = false

const navigation: {
  title: string
  icon: any
  enabled?: boolean
  page?: string
}[] = [
  { title: '全局总览', icon: LayoutDashboard, enabled: true, page: 'overview' },
  { title: '项目管理', icon: FolderKanban, enabled: true, page: 'projects' },
  { title: '开发任务', icon: Terminal, enabled: true, page: 'development' },
  { title: '设计中心', icon: Palette, enabled: true, page: 'designs' },
  { title: 'Agent 中心', icon: Bot, enabled: true, page: 'agents' },
  { title: '工作流', icon: Workflow, enabled: true, page: 'workflow' },
  { title: '资源监控', icon: Activity, enabled: true, page: 'resources' },
  { title: '实时日志', icon: Terminal, enabled: true, page: 'logs' },
  { title: 'Token 统计', icon: Layers, enabled: true, page: 'tokens' },
  { title: '模型管理', icon: Layers, enabled: true, page: 'models' },
  { title: '编译与测试', icon: Terminal, enabled: true, page: 'quality' },
  { title: '交付中心', icon: Package, enabled: true, page: 'deliveries' },
  { title: '系统设置', icon: Settings, enabled: true, page: 'settings' },
]

const activeAgents = computed(() =>
  projects.value.reduce(
    (sum, p) => sum + (p.running ?? 0), 0
  )
)


const roleNames: Record<string, string> = {
  designer: 'UI 设计',
  backend: '后端开发',
  frontend_web: 'Web 前端',
  frontend_app: 'App 开发',
  frontend_h5: 'H5 开发',
  frontend_admin: '管理后台',
  tester: '测试工程师',
}

const statusNames: Record<string, string> = {
  ...modelWaitNames,
  stage_waiting: '等待阶段环境',
  running: '运行中',
  generated: '代码生成完成',
  failed: '失败',
  pending: '等待中',
}

async function api(path: string) {
  const response = await fetch(path, {
    cache: 'no-store',
    signal: AbortSignal.timeout(8000)
  })
  if (!response.ok) throw new Error(String(response.status))
  return response.json()
}

async function refresh() {
  try {
    const [s, v] = await Promise.all([
      api('/api/system'),
      api('/api/services')
    ])

    system.value = s
    services.value = v

    history.value.push({
      time: new Date().toLocaleTimeString(),
      cpu: s.cpu.percent,
      memory: s.memory.percent
    })

    if (history.value.length > 150) {
      history.value.shift()
    }

    updated.value = new Date().toLocaleTimeString()
    online.value = true
    error.value = ''

  } catch {
    online.value = false
    error.value = '数据更新失败，当前显示最后一次成功采集的数据。'
  } finally {
    if (!stopped) timer = setTimeout(refresh, 2500)
  }
}

onMounted(refresh)

onUnmounted(() => {
  stopped = true
  clearTimeout(timer)
})

function chartOption(key: string, color: string) {
  return {
    animation: false,
    tooltip: { trigger: 'axis' },
    grid: { left: 48, right: 15, top: 15, bottom: 30 },
    xAxis: {
      type: 'category',
      data: history.value.map(x => x.time),
      axisLabel: { color: '#8190a7' },
      boundaryGap: false
    },
    yAxis: {
      type: 'value',
      min: 0,
      max: 100,
      axisLabel: { color: '#8190a7', formatter: '{value}%' },
      splitLine: { lineStyle: { color: '#202b3c' } }
    },
    series: [{
      type: 'line',
      data: history.value.map(x => x[key]),
      smooth: true,
      showSymbol: false,
      lineStyle: { color, width: 2 },
      areaStyle: { color, opacity: 0.10 }
    }]
  }
}

const cpuChart = computed(() =>
  chartOption('cpu', '#5797ff')
)

const memoryChart = computed(() =>
  chartOption('memory', '#35d6ac')
)

</script>

<template>
  <div class="shell">

    <aside class="sidebar">

      <div class="brand">
        <div class="brand-icon"><Bot :size="26" /></div>
        <div>
          <strong>AI STUDIO</strong>
          <small>CONTROL CENTER</small>
        </div>
      </div>

      <div class="nav-label">WORKSPACE</div>

      <button
        v-for="item in navigation"
        :key="item.title"
        class="nav"
        :class="{ active: item.page === page, disabled: !item.enabled }"
        :disabled="!item.enabled"
        :aria-current="item.page === page ? 'page' : undefined"
        @click="item.page && navigate(item.page)"
      >
        <component :is="item.icon" :size="19" />
        <span>{{ item.title }}</span>
        <ChevronRight v-if="item.enabled" :size="15" />
        <small v-else>待接入</small>
      </button>

      <div class="sidebar-bottom">
        <Server :size="17" />
        <div>
          <strong>Local Workspace</strong>
          <small>WSL2 · Port 7979</small>
        </div>
      </div>

    </aside>

    <nav class="mobile-nav" aria-label="工作区">
      <strong>AI STUDIO</strong>
      <select aria-label="工作区导航" :value="page" @change="navigate(($event.target as HTMLSelectElement).value)">
        <option v-for="item in navigation" :key="item.title" :value="item.page" :disabled="!item.enabled">
          {{ item.title }}
        </option>
      </select>
    </nav>

    <main class="main">

      <Resources v-if="page === 'resources'" />

      <Logs v-else-if="page === 'logs'" />

      <Tokens v-else-if="page === 'tokens'" />

      <QualityView v-else-if="page === 'quality'" />

      <Deliveries v-else-if="page === 'deliveries'" />

      <div v-else-if="page === 'models'">
        <ModelsView />
        <ModelConcurrency />
      </div>

      <SettingsView v-else-if="page === 'settings'" />

      <Agents v-else-if="page === 'agents'" />

      <Projects v-else-if="page === 'projects'" />

      <Development v-else-if="page === 'development'" @open-design="navigate('designs', $event)" />

      <Designs v-else-if="page === 'designs'" :initial-job-id="designJob" @development="navigate('development')" />

      <WorkflowView v-else-if="page === 'workflow'" />

      <div v-show="page === 'overview'">


      <header class="topbar">
        <div>
          <div class="eyebrow">AI STUDIO / OVERVIEW</div>
          <h1>全局运行总览</h1>
          <p>多 Agent 开发系统 · 实时运行监控</p>
        </div>

        <div class="connection">
          <span :class="online ? 'green' : 'red'">
            ● {{ online ? '实时连接' : '未连接' }}
          </span>
          <small>更新：{{ updated || '等待采集' }}</small>
        </div>
      </header>

      <div v-if="error" class="alert">{{ error }}</div>

      <div class="metrics">

        <div class="card metric">
          <div class="metric-label"><Cpu /> CPU 使用率</div>
          <div class="number">{{ system?.cpu.percent ?? '—' }}%</div>
          <small>{{ system?.cpu.logical ?? '—' }} 个逻辑处理器</small>
          <el-progress
            :percentage="system?.cpu.percent || 0"
            :show-text="false"
          />
        </div>

        <div class="card metric">
          <div class="metric-label"><MemoryStick /> 内存使用率</div>
          <div class="number">{{ system?.memory.percent ?? '—' }}%</div>
          <small>
            {{ system?.memory.used_gb ?? '—' }} /
            {{ system?.memory.total_gb ?? '—' }} GiB
          </small>
          <el-progress
            :percentage="system?.memory.percent || 0"
            :show-text="false"
            color="#35d6ac"
          />
        </div>

        <div class="card metric">
          <div class="metric-label"><Bot /> 运行中代码任务</div>
          <div class="number">{{ online ? activeAgents : '—' }}</div>
          <small>来自项目任务数据库</small>
        </div>

        <div class="card metric">
          <div class="metric-label"><FolderKanban /> 项目数量</div>
          <div class="number">{{ online ? projects.length : '—' }}</div>
          <small>已识别的 AI Studio 项目</small>
        </div>

      </div>

      <div class="charts">

        <section class="card">
          <h2><Activity :size="18" /> CPU 实时趋势</h2>
          <VChart class="chart" :option="cpuChart" autoresize />
        </section>

        <section class="card">
          <h2><Activity :size="18" /> 内存实时趋势</h2>
          <VChart class="chart" :option="memoryChart" autoresize />
        </section>

      </div>

      <section class="card section">

        <h2><HardDrive :size="18" /> 存储资源</h2>

        <div class="disk-grid">

          <div
            v-for="(disk, name) in system?.disks || {}"
            :key="name"
            class="disk"
          >
            <strong>{{ name }} 盘</strong>

            <template v-if="disk.mounted">

              <div class="disk-number">{{ disk.free_gb }} GiB</div>

              <small>剩余空间 / {{ disk.total_gb }} GiB</small>

              <el-progress
                :percentage="disk.percent"
                :color="disk.status === 'healthy'
                  ? '#35d6ac' : disk.status === 'warning'
                  ? '#f6bd60' : '#ff657a'"
              />

            </template>

            <p v-else>未挂载</p>

          </div>

        </div>

      </section>

      <section class="card section">

        <h2><Server :size="18" /> 核心服务状态</h2>

        <div class="service-grid">

          <div v-for="(state, name) in services" :key="name">
            <CircleDot
              :size="15"
              :class="state ? 'green' : 'muted'"
            />
            <strong>{{ name }}</strong>
            <small>{{ state === null ? '未知' : state ? '运行中' : '未运行' }}</small>
          </div>

        </div>

      </section>

      <section class="card section">

        <h2><FolderKanban :size="18" /> 项目工作中心</h2>

        <el-select
          v-model="selected"
          aria-label="总览当前项目"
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

        <p v-if="currentProject?.job" data-testid="overview-stage">
          {{ currentProject.job.title }} · {{ stageName(currentProject.job) }}
        </p>
        <div v-if="currentProject?.ready && currentProject.progress != null" class="project-info">

          <div class="number">{{ currentProject.progress }}%</div>

          <el-tag>
            {{ statusNames[currentProject.status ?? ''] || currentProject.status || '—' }}
          </el-tag>

          <el-progress :percentage="currentProject.progress" />

          <p>
            已完成 {{ currentProject.completed }} /
            {{ currentProject.total }} 个任务，
            运行中 {{ currentProject.running }}，
            失败 {{ currentProject.failed }}
          </p>

          <small>代码任务进度不等同于最终质量验收进度。</small>

        </div>

        <p v-else class="muted">{{ currentProject ? '当前项目尚无代码任务统计。' : '暂无可读取的开发项目。' }}</p>
        <p v-if="monitorError" class="red">{{ monitorError }}</p>

      </section>

      <section class="section">

        <h2><Bot :size="18" /> Agent 任务进度</h2>

        <div v-if="currentProject?.ready" class="agent-grid">

          <div
            class="card"
            v-for="(agent, role) in currentProject.agents"
            :key="role"
          >
            <div class="agent-head">
              <Bot :size="24" />
              <strong>{{ roleNames[String(role)] || role }}</strong>
            </div>

            <div class="number">{{ agent.progress }}%</div>

            <el-progress :percentage="agent.progress" />

            <p>{{ agent.completed }} / {{ agent.total }} 个任务完成</p>

            <small>
              {{ isIdleWait(currentProject?.job?.status) ? '暂无运行任务' : agent.current_tasks?.join(' / ') || '暂无运行任务' }}
            </small>

          </div>

        </div>

        <div v-else class="card muted">等待项目数据</div>

      </section>

      <footer>
        AI Studio V4 · Dashboard V1.0 · 本地只读监控
      </footer>

    </div>

    </main>

  </div>
</template>

<style>
* { box-sizing: border-box; }

:root {
  font-family: Inter, system-ui, "Microsoft YaHei", sans-serif;
  color: #e7eef8;
  background: #090e17;
  font-synthesis: none;
}

body { margin: 0; }

.shell {
  display: flex;
  min-height: 100vh;
}

.mobile-nav { display: none; }

.sidebar {
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  width: 238px;
  background: #101722;
  border-right: 1px solid #232d3d;
  position: fixed;
  inset: 0 auto 0 0;
  padding: 24px 14px;
}

.brand {
  display: flex;
  gap: 12px;
  align-items: center;
  padding: 0 10px 35px;
}

.brand-icon {
  background: #2864d7;
  border-radius: 11px;
  padding: 10px;
  display: flex;
}

.brand strong {
  letter-spacing: 1.4px;
}

small {
  color: #8291a7;
  display: block;
  font-size: 12px;
}

.brand small {
  font-size: 9px;
  margin-top: 5px;
  letter-spacing: 1.5px;
}

.nav-label {
  font-size: 11px;
  color: #62728a;
  padding: 0 12px 14px;
}

.nav {
  flex: none;
  background: transparent;
  border: 0;
  text-align: left;
  font-family: inherit;
  width: 100%;
  padding: 13px 12px;
  margin-bottom: 5px;
  border-radius: 8px;
  display: flex;
  gap: 11px;
  align-items: center;
  color: #9aaac0;
  font-size: 14px;
}

.nav span { flex: 1; }

.nav.active {
  color: #76aaff;
  background: #1b3050;
}

.nav.disabled { opacity: .65; cursor: not-allowed; }

.nav:not(.disabled) { cursor: pointer; }

.nav:not(.disabled):hover {
  background: #1b3050;
  color: #76aaff;
}

.nav small { font-size: 10px; }

.sidebar-bottom {
  margin: auto 0 0 11px;
  padding-top: 20px;
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 13px;
}

.main {
  margin-left: 238px;
  width: calc(100% - 238px);
  padding: 30px;
}

.topbar {
  display: flex;
  justify-content: space-between;
  margin-bottom: 28px;
  align-items: center;
}

.eyebrow {
  font-size: 11px;
  letter-spacing: 2px;
  color: #6d9df0;
}

h1 {
  font-size: 28px;
  margin: 12px 0;
}

h2 {
  display: flex;
  align-items: center;
  gap: 9px;
  font-size: 15px;
  font-weight: 600;
  margin: 0 0 22px;
}

p { color: #98a7bc; font-size: 13px; }

.connection {
  text-align: right;
  font-size: 13px;
}

.connection small { margin-top: 8px; }

.card {
  background: #111a27;
  border: 1px solid #253044;
  border-radius: 13px;
  padding: 22px;
  min-width: 0;
}

.metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0,1fr));
  gap: 17px;
}

.metric-label {
  display: flex;
  align-items: center;
  gap: 9px;
  color: #a4b1c4;
  font-size: 13px;
}

.metric-label svg {
  width: 18px;
  color: #729fff;
}

.number {
  font-size: 34px;
  font-weight: 650;
  margin: 15px 0;
  letter-spacing: -1px;
}

.metric .el-progress {
  margin-top: 18px;
}

.charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0,1fr));
  gap: 17px;
  margin-top: 20px;
}

.chart { height: 220px; }

.section { margin-top: 20px; }

.disk-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0,1fr));
  gap: 15px;
}

.disk {
  padding: 18px;
  background: #0d1420;
  border-radius: 10px;
}

.disk-number {
  font-size: 25px;
  margin: 12px 0;
}

.disk .el-progress { margin-top: 18px; }

.service-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0,1fr));
  gap: 15px;
}

.service-grid strong {
  font-size: 13px;
  margin-left: 7px;
}

.service-grid small { margin-top: 10px; }

.agent-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px,1fr));
  gap: 17px;
}

.agent-head {
  display: flex;
  align-items: center;
  gap: 10px;
  color: #7ca9ff;
}

.project-info { margin-top: 15px; }

.green { color: #35d6ac; }
.red { color: #ff657a; }
.muted { color: #8190a7; }

.alert {
  padding: 14px;
  background: #44202c;
  margin-bottom: 18px;
  border-radius: 8px;
}

footer {
  text-align: center;
  padding: 35px;
  color: #60728e;
  font-size: 12px;
}

@media(max-width: 1100px) {
  .metrics { grid-template-columns: repeat(2,1fr); }
  .service-grid { grid-template-columns: repeat(2,1fr); }
}

@media(max-width: 840px) {
  .shell { flex-direction:column; }
  .sidebar { display:none; }
  .mobile-nav {
    display:flex; align-items:center; justify-content:space-between; gap:12px;
    padding:12px 16px; background:#101722; border-bottom:1px solid #253044;
    font-size:13px; letter-spacing:1px;
  }
  .mobile-nav select {
    max-width:65%; padding:9px; background:#19273b; color:#e7eef8;
    border:1px solid #354660; border-radius:8px; font:inherit;
  }
  .main { margin-left:0; width:100%; min-width:0; padding:16px; }
}

@media(max-width: 750px) {
  .charts, .disk-grid { grid-template-columns: 1fr; }
}
</style>
