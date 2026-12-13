<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Rocket, Plus, ClipboardList } from 'lucide-vue-next'
import { api } from '../services/api'

const controlKey = ref('')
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
  approved: '等待开发',
  developing: '正在开发',
  verifying: '质量验收与交付',
  building: '正在构建',
  testing: '正在测试',
  repairing: '自动修复',
  delivering: '正在交付',
  completed: '已完成',
  failed: '失败',
  interrupted: '已中断',
  cancelled: '已取消'
}

async function refresh() {

  try {

    const data = await api('/api/jobs')

    jobs.value = data.jobs

    if (detail.value) {
      detail.value = await api(
        '/api/jobs/' + detail.value.id
      )
    }

    error.value = ''

  } catch {

    error.value = '开发任务数据暂时无法读取'

  } finally {

    if (!stopped) {
      timer = setTimeout(refresh, 3000)
    }

  }
}

async function post(path: string, body?: unknown) {

  if (!controlKey.value) {
    const result = await ElMessageBox.prompt(
      '请输入 AI Studio 操作密钥',
      '操作授权',
      {
        inputType: 'password',
        confirmButtonText: '确认',
        cancelButtonText: '取消'
      }
    )

    controlKey.value = result.value.trim()
  }


  const response = await fetch(path, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-AI-Studio-Key': controlKey.value
    },
    body: body === undefined
      ? undefined
      : JSON.stringify(body)
  })

  if (response.status === 401) {
    controlKey.value = ''
  }

  if (!response.ok) {
    const data = await response.json()
    throw new Error(data.detail || '操作失败')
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

    jobs.value.unshift(job)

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

  try {

    detail.value = await api('/api/jobs/' + row.id)

  } catch {

    ElMessage.error('无法读取任务详情')

  }
}

async function action(job: any, name: string) {

  try {

    await ElMessageBox.confirm(
      name === 'approve'
        ? '确认此开发方案？'
        : name === 'retry'
          ? '确认重新执行这个项目？'
          : '确认取消这个等待中的项目？',
      '操作确认'
    )

  } catch {
    return
  }

  try {

    const updated = await post(
      '/api/jobs/' + job.id + '/' + name
    )

    if (detail.value?.id === job.id) {
      detail.value = updated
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
})
</script>

<template>

  <div>

    <header class="development-header">

      <div>
        <h1>开发任务中心</h1>
        <p>需求提交 · 开发方案审批 · 项目队列</p>
      </div>

      <el-button type="primary" @click="dialog = true">
        <Plus :size="17" />
        新建开发项目
      </el-button>

    </header>

    <el-alert
      title="提交需求后由后台Worker生成开发方案，审批后开始正式开发。"
      type="info"
      :closable="false"
      show-icon
    />

    <p v-if="error" class="red">{{ error }}</p>

    <section class="card section">

      <h2><ClipboardList :size="19" /> 开发任务队列</h2>

      <el-table
        :data="jobs"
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

        <el-table-column label="操作" min-width="180">

          <template #default="{ row }">

            <el-button
              link
              type="primary"
              @click.stop="openDetail(row)"
            >
              详情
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

            <el-button
              v-if="['queued','approved','awaiting_approval'].includes(row.status)" 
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

    <section v-if="detail" class="card section">

      <h2>项目详情</h2>

      <h3>{{ detail.title }}</h3>

      <p>任务编号：{{ detail.id }}</p>

      <p>
        当前状态：
        {{ states[detail.status] || detail.status }}
      </p>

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

.development-header {
  display:flex;
  align-items:center;
  justify-content:space-between;
  margin-bottom:25px;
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
