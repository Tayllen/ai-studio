<script setup lang="ts">
import { computed, ref, onMounted, onUnmounted } from 'vue'
import { Bot, Cpu, CheckCircle2 } from 'lucide-vue-next'
import { api } from '../services/api'

const projects = ref<any[]>([])
const catalog = ref<any[]>([])
const selected = ref('')
const error = ref('')

let timer: ReturnType<typeof setTimeout>
let stopped = false

const project = computed(() =>
  projects.value.find(p => p.id === selected.value)
)

const agents = computed(() =>
  catalog.value.map(agent => ({
    ...agent,
    ...(project.value?.agents?.[agent.role] || {
      total: 0,
      completed: 0,
      running: 0,
      pending: 0,
      blocked: 0,
      failed: 0,
      progress: 0,
      current_tasks: []
    })
  }))
)

function status(agent: any) {

  if (agent.running) return '运行中'
  if (agent.failed) return '失败'
  if (agent.blocked) return '依赖阻塞'
  if (!agent.total) return '未分配'
  if (agent.completed === agent.total) return '已完成'

  return '等待中'
}

function tagType(agent: any) {

  if (agent.running) return 'primary'
  if (agent.failed) return 'danger'
  if (agent.blocked) return 'warning'

  if (
    agent.total &&
    agent.completed === agent.total
  ) return 'success'

  return 'info'
}

async function refresh() {

  try {

    const [p, a] = await Promise.all([
      api('/api/projects'),
      api('/api/agents')
    ])

    projects.value = p.projects
    catalog.value = a

    if (!projects.value.some(p => p.id === selected.value)) {
      selected.value = projects.value[0]?.id || ''
    }

    error.value = ''

  } catch {

    error.value = 'Agent状态更新失败。'

  } finally {

    if (!stopped) {
      timer = setTimeout(refresh, 3000)
    }

  }
}

onMounted(refresh)

onUnmounted(() => {
  stopped = true
  clearTimeout(timer)
})
</script>

<template>

  <div>

    <h1>Agent 工作中心</h1>

    <p>8个开发角色 · 模型配置与真实任务状态</p>

    <p v-if="error" class="red">{{ error }}</p>

    <section class="card section">

      <h2>当前项目</h2>

      <el-select
        v-model="selected"
        placeholder="请选择项目"
        style="width:100%"
      >

        <el-option
          v-for="p in projects"
          :key="p.id"
          :label="p.id"
          :value="p.id"
        />

      </el-select>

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

          <el-tag :type="tagType(a)">
            {{ status(a) }}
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

        <div class="number">
          {{ a.total ? a.progress + '%' : '—' }}
        </div>

        <el-progress
          :percentage="a.progress"
          :show-text="false"
          :color="a.failed ? '#ff657a' : '#35d6ac'"
        />

        <div class="task-stats">

          <div>
            <strong>{{ a.completed }}</strong>
            <small>完成</small>
          </div>

          <div>
            <strong>{{ a.running }}</strong>
            <small>运行</small>
          </div>

          <div>
            <strong>{{ a.pending }}</strong>
            <small>等待</small>
          </div>

          <div>
            <strong>{{ a.failed }}</strong>
            <small>失败</small>
          </div>

        </div>

        <div class="current-task">

          <CheckCircle2 :size="15" />

          <span>
            {{ a.current_tasks.join(' / ') || '暂无运行任务' }}
          </span>

        </div>

      </section>

    </div>

  </div>

</template>

<style scoped>

.agent-grid {
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(250px,1fr));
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
  color:#8798af;
}

</style>
