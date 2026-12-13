<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { api } from '../services/api'

const projects = ref<any[]>([])
const selected = ref('')
const detail = ref<any>(null)
const error = ref('')

let timer: ReturnType<typeof setTimeout>
let stopped = false

async function loadDetail() {

  const id = selected.value

  if (!id) {
    detail.value = null
    return
  }

  try {

    const data = await api(
      '/api/projects/' + encodeURIComponent(id)
    )

    if (selected.value === id) {
      detail.value = data
    }

  } catch {

    error.value = '项目详情暂时无法读取。'

  }
}

async function refresh() {

  try {

    const data = await api('/api/projects')

    projects.value = data.projects

    if (!projects.value.some(p => p.id === selected.value)) {
      selected.value = projects.value[0]?.id || ''
    }

    error.value = ''

    await loadDetail()

  } catch {

    error.value = '项目列表更新失败。'

  } finally {

    if (!stopped) {
      timer = setTimeout(refresh, 4000)
    }

  }
}

function selectProject(row: any) {

  selected.value = row.id

  detail.value = null

  loadDetail()
}

onMounted(refresh)

onUnmounted(() => {
  stopped = true
  clearTimeout(timer)
})
</script>

<template>

  <div>

    <h1>项目管理</h1>

    <p>项目历史、任务分配与需求详情</p>

    <p v-if="error" class="red">{{ error }}</p>

    <section class="card section">

      <h2>项目列表</h2>

      <el-table
        :data="projects"
        @row-click="selectProject"
        highlight-current-row
      >

        <el-table-column prop="id" label="项目编号" min-width="210" />

        <el-table-column prop="status" label="任务状态" />

        <el-table-column label="代码开发进度" min-width="170">

          <template #default="{ row }">
            <el-progress :percentage="row.progress" />
          </template>

        </el-table-column>

        <el-table-column prop="total" label="任务数" />
        <el-table-column prop="completed" label="完成" />
        <el-table-column prop="running" label="运行" />
        <el-table-column prop="failed" label="失败" />

      </el-table>

    </section>

    <template v-if="detail">

      <section class="card section">

        <h2>需求说明</h2>

        <p>{{ detail.id }}</p>

        <pre class="requirement">{{ detail.requirement || '暂无需求说明' }}</pre>

      </section>

      <section class="card section">

        <h2>任务执行详情</h2>

        <el-table :data="detail.tasks">

          <el-table-column prop="id" label="编号" />
          <el-table-column prop="role" label="Agent" min-width="150" />
          <el-table-column prop="title" label="任务名称" min-width="240" />
          <el-table-column prop="status" label="状态" />
          <el-table-column prop="attempts" label="尝试次数" />

          <el-table-column label="依赖关系" min-width="160">
            <template #default="{ row }">
              {{ row.dependencies.join(', ') || '无' }}
            </template>
          </el-table-column>

          <el-table-column prop="updated_at" label="更新时间" min-width="180" />

        </el-table>

      </section>

    </template>

  </div>

</template>

<style scoped>

.requirement {
  white-space:pre-wrap;
  overflow-wrap:anywhere;
  background:#0b1320;
  border-radius:10px;
  padding:20px;
  color:#b9c8da;
  font:inherit;
  font-size:14px;
  line-height:1.8;
}

</style>
