<script setup lang="ts">
import { ref, shallowRef, watch } from 'vue'
import { api } from '../services/api'
import { planningFailure, stageName, useMonitorProjects, type MonitorProject } from '../services/monitorProjects'
import { roleNames, stateNames, type Task } from '../utils/workflow'
import { isIdleWait, modelWaitNames } from '../utils/modelWait'
import JobStage from '../components/JobStage.vue'

interface ProjectDetail {
  id?: string
  requirement?: string
  tasks: Task[]
}

const { projects, selected, project, monitorError } = useMonitorProjects()
const detail = shallowRef<ProjectDetail | null>(null)
const error = ref('')
const counters = [
  ['total', '任务数'], ['completed', '完成'], ['running', '运行'],
  ['pending', '等待'], ['blocked', '阻塞'], ['failed', '失败']
] as const
const workspaceStates: Record<string, string> = {
  ...modelWaitNames,
  running: '运行中', generated: '代码已生成', failed: '失败', pending: '等待中', completed: '已完成', stage_waiting: '等待阶段环境'
}

function hasProgress(row: MonitorProject) {
  return row.ready && row.total !== 0 && typeof row.progress === 'number' && row.progress >= 0 && row.progress <= 100
}

// Only an attached, readable workspace has a detail endpoint. Track the ID,
// not the row object: summary polls must not restart the detail request.
watch(() => project.value?.ready ? project.value.id : '', (id, _, onCleanup) => {
  detail.value = null
  error.value = ''
  if (!id) return

  let disposed = false
  let timer: ReturnType<typeof setTimeout>
  const current = () => !disposed && project.value?.id === id && project.value.ready
  onCleanup(() => { disposed = true; clearTimeout(timer) })

  async function refresh() {
    try {
      const result = await api<ProjectDetail>('/api/projects/' + encodeURIComponent(id))
      if (!current()) return
      if ((result.id != null && result.id !== id) || !Array.isArray(result.tasks)) throw new Error('Project mismatch')
      detail.value = result
      error.value = ''
    } catch {
      if (current()) error.value = detail.value ? '项目详情更新失败，保留上次记录。' : '项目详情暂时无法读取。'
    } finally {
      if (current()) timer = setTimeout(refresh, 4000)
    }
  }
  void refresh()
}, { immediate: true, flush: 'sync' })
</script>

<template>
  <div class="projects-page">
    <h1>项目管理</h1>
    <p>从需求规划到交付，查看项目阶段和开发任务。</p>
    <p v-if="monitorError" class="red" role="alert">{{ monitorError }}</p>

    <section class="card section directory">
      <h2>项目列表</h2>
      <div v-if="projects.length" class="project-scroll">
        <table class="project-table" data-testid="project-list" aria-label="项目列表">
          <thead>
            <tr>
              <th scope="col">项目名称 / 编号</th>
              <th scope="col">任务阶段 / 工作区状态</th>
              <th scope="col">代码开发进度</th>
              <th scope="col">开发任务统计</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in projects" :key="row.id" class="project-row" data-testid="project-row"
              :data-project-id="row.id" :data-ready="row.ready" :data-status="row.job?.status ?? row.status"
              :class="{ current: selected === row.id }"
              @click="selected = row.id">
              <td class="identity">
                <button type="button" :aria-pressed="selected === row.id" :aria-label="`查看项目 ${row.label}`"
                  @click.stop="selected = row.id">
                  <strong>{{ row.job?.title || row.id }}</strong>
                  <code v-if="row.job?.title">{{ row.id }}</code>
                </button>
              </td>
              <td class="state">
                <strong data-testid="project-stage" :class="{ red: row.job?.status === 'failed' }">
                  {{ row.job ? stageName(row.job) : '历史项目' }}
                </strong>
                <small v-if="row.job?.status === 'failed' && row.job.failure_kind" data-testid="project-failure">{{ planningFailure(row.job) }}</small>
                <small data-testid="workspace-status">工作区 · {{ row.ready && row.status ? workspaceStates[row.status] || row.status : '—' }}</small>
              </td>
              <td class="progress">
                <small class="compact-label">代码开发进度</small>
                <div class="progress-value" data-testid="project-progress">
                  <el-progress v-if="hasProgress(row)" :percentage="row.progress" />
                  <span v-else>—</span>
                </div>
              </td>
              <td class="counts">
                <dl>
                  <div v-for="[field, label] in counters" :key="field">
                    <dt>{{ label }}</dt>
                    <dd :data-count="field">{{ row.ready ? row[field] ?? '—' : '—' }}</dd>
                  </div>
                </dl>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else class="muted">暂无可显示的项目</p>
    </section>

    <JobStage v-if="project?.job" :job="project.job" :ready="project.ready" />
    <p v-if="project && !project.ready" class="unbound" data-testid="workspace-pending">
      暂无可读取的工作区，开发统计和需求详情尚不可用。
    </p>
    <p v-else-if="error" class="red section" role="alert">{{ error }}</p>
    <p v-else-if="project?.ready && !detail" class="muted section" role="status">正在读取项目详情…</p>

    <div v-if="project?.ready && detail" data-testid="project-detail" :data-project-id="project.id">
      <section class="card section">
        <h2>需求说明</h2>
        <p>{{ project.id }}</p>
        <pre class="requirement">{{ detail.requirement || '暂无需求说明' }}</pre>
      </section>
      <section class="card section">
        <h2>任务执行详情</h2>
        <el-table :data="detail.tasks" empty-text="暂无开发任务">
          <el-table-column prop="id" label="编号" min-width="100" />
          <el-table-column label="Agent" min-width="130">
            <template #default="{ row }">{{ roleNames[row.role] || row.role }}</template>
          </el-table-column>
          <el-table-column prop="title" label="任务名称" min-width="210" />
          <el-table-column label="状态" min-width="105">
            <template #default="{ row }">
              {{ project?.job && isIdleWait(project.job.status) && row.status === 'running' ? stateNames[project.job.status] : stateNames[row.status] || row.status }}
            </template>
          </el-table-column>
          <el-table-column prop="attempts" label="尝试次数" min-width="100" />
          <el-table-column label="依赖关系" min-width="160">
            <template #default="{ row }">{{ row.dependencies?.join(', ') || '无' }}</template>
          </el-table-column>
          <el-table-column prop="updated_at" label="更新时间" min-width="180" />
        </el-table>
      </section>
    </div>
  </div>
</template>

<style scoped>
.projects-page { --rule:#26364b; --accent:#8ebaff; min-width:0; overflow-wrap:anywhere; }
.directory { container-type:inline-size; }
.project-scroll { max-height:52vh; overflow:auto; scrollbar-color:#364965 transparent; }
.project-table { width:100%; border-spacing:0; table-layout:fixed; text-align:left; font-size:14px; }
th, td { padding:15px 12px; border-bottom:1px solid var(--rule); }
th { position:sticky; top:0; z-index:1; background:#111a27; color:#a8bad0; font-size:12px; }
th:first-child { width:27%; }
th:nth-child(2) { width:18%; }
th:nth-child(3) { width:18%; }
.project-row { cursor:pointer; }
.project-row:hover { background:#152335; }
.project-row.current { background:#182b43; }
.current .identity { box-shadow:inset 3px 0 #649fff; }
.identity button { width:100%; padding:0; text-align:left; font:inherit; cursor:pointer; background:none; border:0; color:inherit; overflow-wrap:anywhere; }
.identity button:focus-visible { outline:2px solid var(--accent); outline-offset:3px; }
.identity code, .state small { display:block; color:#a8bad0; margin-top:6px; font-size:12px; }
.state { color:var(--accent); font-size:13px; }
.state small[data-testid='project-failure'] { color:#ff9cab; }
.compact-label { display:none; }
dl { display:grid; grid-template-columns:repeat(6,minmax(0,1fr)); margin:0; text-align:center; gap:8px; }
dt { color:#a8bad0; font-size:12px; }
dd { margin:5px 0 0; font-variant-numeric:tabular-nums; font-weight:600; }
.unbound { margin:14px 0 0; font-size:13px; color:#a8bad0; }
.requirement { white-space:pre-wrap; overflow-wrap:anywhere; background:#0b1320; border-radius:10px; padding:18px; color:#b9c8da; font:inherit; font-size:14px; line-height:1.8; }
@container (max-width:880px) {
  .project-table, tbody { display:block; }
  thead { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); }
  .project-row { display:grid; grid-template-columns:minmax(0,1fr) minmax(95px,35%); border-bottom:1px solid var(--rule); padding:14px 10px; gap:13px; }
  td { padding:0; min-width:0; border:0; }
  .current .identity { box-shadow:none; }
  .current { box-shadow:inset 3px 0 #649fff; }
  .state { text-align:right; }
  .progress, .counts { grid-column:1 / -1; }
  .progress { display:flex; gap:12px; align-items:center; }
  .progress-value { flex:1; min-width:0; }
  .compact-label { display:block; color:#a8bad0; }
}
@container (max-width:320px) { dl { grid-template-columns:repeat(3,minmax(0,1fr)); } }
@media (max-width:600px) { .card { padding:14px; } .requirement { padding:12px; } }
</style>
