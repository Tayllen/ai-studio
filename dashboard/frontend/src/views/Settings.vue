<script setup lang="ts">
import { ref, computed } from 'vue'
import {
  ElMessage,
  ElMessageBox
} from 'element-plus'
import ModelConcurrency from '../components/ModelConcurrency.vue'

const data = ref<any>(null)
const config = ref<any>(null)
const key = ref('')
const loading = ref(false)
const saving = ref(false)
const error = ref('')
const tab = ref('resource')
const settingsUpdated = ref(false)
const applyHint = 'Worker 空闲后会自动重读模型并发上限和 Codex 规划时限，无需重启。其他设置需重启 Worker 和 Dashboard 才能生效。'

const modelLimits = [
  ['MODEL_GLOBAL_LIMIT', '模型总并发', '个'],
  ['MODEL_CODEX_LIMIT', 'Codex并发', '个'],
  ['MODEL_OPENROUTER_LIMIT', 'OpenRouter并发', '个']
] as const

const groups = [
  {
    title: '模型并发上限',
    hint: '各渠道上限不能超过模型总并发。保存后，Worker 会在空闲时自动重读。',
    fields: modelLimits
  },
  {
    title: '项目经理 · Codex 规划',
    hint: '仅影响下一次 Dashboard 规划。默认 1800 秒，达到上限即停止本次调用，不自动重试。其他角色和构建超时不变。',
    fields: [['CODEX_PLANNING_TIMEOUT', '项目规划时限', '秒']]
  },
  {
    title: 'Agent与任务调度',
    fields: [
      ['MAX_WORKERS', 'Agent最大并发', '个'],
      ['MAX_QUEUED_TASKS', '资源等待队列', '个'],
      ['MAX_QUEUED_JOBS', '项目等待队列', '个']
    ]
  },
  {
    title: 'Docker资源预算',
    fields: [
      ['TOTAL_CPU_BUDGET', 'CPU总预算', '线程'],
      ['TOTAL_MEMORY_MB', '内存总预算', 'MiB'],
      ['MIN_AVAILABLE_MEMORY_MB', '最低预留内存', 'MiB'],
      ['MAX_TASK_CPU', '单任务CPU上限', '线程'],
      ['MAX_TASK_MEMORY_MB', '单任务内存上限', 'MiB']
    ]
  },
  {
    title: '开发执行与修复',
    fields: [
      ['MAX_REPAIR_ATTEMPTS', '最大修复次数', '次'],
      ['DEFAULT_TIMEOUT', '默认任务超时', '秒'],
      ['HEAVY_TASK_TIMEOUT', '重型任务超时', '秒']
    ]
  },
  {
    title: '磁盘保护',
    fields: [
      ['MIN_C_FREE_GB', 'C盘最低剩余空间', 'GiB'],
      ['MIN_D_FREE_GB', 'D盘最低剩余空间', 'GiB'],
      ['MIN_E_FREE_GB', 'E盘最低剩余空间', 'GiB']
    ]
  }
]

const roleNames: Record<string, string> = {
  designer: 'UI设计',
  frontend_app: 'App开发',
  frontend_web: 'Web开发',
  frontend_h5: 'H5开发',
  frontend_admin: '后台管理',
  backend: '后端开发',
  tester: '测试工程师',
  java_build: 'Java构建'
}

const changed = computed(() =>
  config.value &&
  data.value &&
  JSON.stringify(config.value) !==
    JSON.stringify(data.value.config)
)

const limitError = computed(() => {
  if (!data.value || !config.value) return ''
  const seconds = config.value.CODEX_PLANNING_TIMEOUT
  const limits = data.value.limits.CODEX_PLANNING_TIMEOUT
  if (limits && (!Number.isInteger(seconds) || seconds < limits[0] || seconds > limits[1])) {
    return `项目规划时限必须是 ${limits[0]} 至 ${limits[1]} 之间的整数秒`
  }
  for (const [id, label] of modelLimits) {
    const value = config.value[id]
    const [min, max] = data.value.limits[id]
    if (!Number.isInteger(value) || value < min || value > max) {
      return `${label}必须是 ${min} 至 ${max} 之间的整数`
    }
    if (value > config.value.MODEL_GLOBAL_LIMIT) return `${label}不能超过模型总并发`
  }
  return ''
})

const roles = computed(() =>
  Object.entries(
    config.value?.ROLE_RESOURCES || {}
  ).map(([role, resources]) => ({
    role,
    resources: resources as any
  }))
)

async function request(
  path: string,
  method = 'GET',
  body?: unknown
) {

  if (!key.value) {

    const result = await ElMessageBox.prompt(
      '请输入AI Studio操作密钥',
      '系统设置授权',
      {
        inputType: 'password',
        confirmButtonText: '确认',
        cancelButtonText: '取消'
      }
    )

    key.value = result.value.trim()
  }

  const response = await fetch(path, {
    method,
    headers: {
      'Content-Type': 'application/json',
      'X-AI-Studio-Key': key.value
    },
    body: body === undefined
      ? undefined
      : JSON.stringify(body),
    cache: 'no-store',
    signal: AbortSignal.timeout(30000)
  })

  if (response.status === 401) {
    key.value = ''
  }

  const result = await response.json()

  if (!response.ok) {

    throw new Error(
      result.detail || '请求失败'
    )
  }

  return result
}

async function load() {

  loading.value = true

  try {

    data.value = await request('/api/settings')

    config.value = JSON.parse(
      JSON.stringify(data.value.config)
    )

    error.value = ''

  } catch (e) {

    if (e instanceof Error) {
      error.value = e.message
    }

  } finally {

    loading.value = false
  }
}

async function save() {

  if (limitError.value) return

  try {

    await ElMessageBox.confirm(
      applyHint,
      '保存系统设置'
    )

  } catch {
    return
  }

  saving.value = true

  try {

    await request(
      '/api/settings/save',
      'POST',
      {
        config: config.value,
        revision: data.value.revision
      }
    )

    settingsUpdated.value = true

    ElMessage.success('配置已保存，原配置已备份')

    await load()

  } catch (e) {

    if (e instanceof Error) {
      ElMessage.error(e.message)
    }

  } finally {

    saving.value = false
  }
}

function defaults() {

  config.value = JSON.parse(
    JSON.stringify(data.value.defaults)
  )

  ElMessage.info('默认配置已载入，保存后才会写入')
}

function reset() {

  config.value = JSON.parse(
    JSON.stringify(data.value.config)
  )
}

async function restore(id: string) {

  try {

    await ElMessageBox.confirm(
      '恢复此历史配置？当前配置将自动备份。' + applyHint,
      '恢复系统设置'
    )

  } catch {
    return
  }

  try {

    await request(
      '/api/settings/restore/' +
      encodeURIComponent(id),
      'POST',
      {
        revision: data.value.revision
      }
    )

    settingsUpdated.value = true

    ElMessage.success('历史配置已恢复')

    await load()

  } catch (e) {

    if (e instanceof Error) {
      ElMessage.error(e.message)
    }
  }
}

function copyRestart() {

  navigator.clipboard.writeText(
    'systemctl --user restart ai-studio-worker.service ai-studio-dashboard.service'
  ).then(() => {

    ElMessage.success('重启命令已复制')

  }).catch(() => {

    ElMessage.warning('请手动复制重启命令')
  })
}
</script>

<template>

  <div v-loading="loading">

    <div class="settings-header">

      <div>
        <h1>系统设置</h1>
        <p>资源配置 · Agent调度 · 服务状态 · 配置备份</p>
      </div>

      <el-button
        :disabled="!!changed"
        @click="load"
      >
        {{ data ? '刷新配置' : '授权并读取设置' }}
      </el-button>

    </div>

    <p v-if="error" class="red">
      {{ error }}
    </p>

    <template v-if="!data">

      <section class="card section">
        系统设置包含敏感操作，需要操作密钥授权后查看。
      </section>

    </template>

    <template v-if="data && config">

      <el-alert
        v-if="settingsUpdated"
        :title="applyHint"
        type="info"
        :closable="false"
        show-icon
      />

      <div class="host-grid section">

        <div class="card">

          <small>WSL CPU线程</small>

          <div class="number">
            {{ data.host.cpu }}
          </div>

        </div>

        <div class="card">

          <small>WSL系统内存</small>

          <div class="number">
            {{ (data.host.memory_mb / 1024).toFixed(2) }}
            GiB
          </div>

        </div>

        <div class="card">

          <small>已配置CPU预算</small>

          <div class="number">
            {{ data.config.TOTAL_CPU_BUDGET }}
          </div>

        </div>

        <div class="card">

          <small>已配置内存预算</small>

          <div class="number">
            {{ (data.config.TOTAL_MEMORY_MB / 1024).toFixed(1) }}
            GiB
          </div>

        </div>

      </div>

      <ModelConcurrency />

      <section class="card section">

        <el-tabs v-model="tab">

          <el-tab-pane
            label="资源与调度"
            name="resource"
          >

            <section
              v-for="group in groups"
              :key="group.title"
              class="setting-group"
            >

              <h3>{{ group.title }}</h3>
              <p v-if="group.hint">{{ group.hint }}</p>

              <div
                v-for="field in group.fields.filter(f => data.limits[f[0]!])"
                :key="field[0]"
                class="setting-row"
              >

                <span>{{ field[1] }}</span>

                <div class="setting-control">

                  <el-input-number
                    v-model="config[field[0]!]"
                    :aria-label="field[1]"
                    :min="data.limits[field[0]!][0]"
                    :max="data.limits[field[0]!][1]"
                    :step="field[2] === 'MiB' ? 512 : 1"
                    :precision="0"
                    controls-position="right"
                  />

                  <span>{{ field[2] }}</span>

                </div>

              </div>

            </section>

          </el-tab-pane>

          <el-tab-pane
            label="Agent资源"
            name="agents"
          >

            <el-table :data="roles">

              <el-table-column
                label="Agent角色"
                min-width="140"
              >

                <template #default="{ row }">
                  {{ roleNames[row.role] || row.role }}
                </template>

              </el-table-column>

              <el-table-column
                label="CPU线程"
                min-width="150"
              >

                <template #default="{ row }">

                  <el-input-number
                    v-model="row.resources.cpu"
                    :min="1"
                    :max="config.MAX_TASK_CPU"
                    size="small"
                  />

                </template>

              </el-table-column>

              <el-table-column
                label="内存MiB"
                min-width="165"
              >

                <template #default="{ row }">

                  <el-input-number
                    v-model="row.resources.memory_mb"
                    :min="512"
                    :max="config.MAX_TASK_MEMORY_MB"
                    :step="512"
                    size="small"
                  />

                </template>

              </el-table-column>

              <el-table-column
                label="进程数上限"
                min-width="155"
              >

                <template #default="{ row }">

                  <el-input-number
                    v-model="row.resources.pids"
                    :min="64"
                    :max="2048"
                    :step="64"
                    size="small"
                  />

                </template>

              </el-table-column>

              <el-table-column
                label="超时秒数"
                min-width="155"
              >

                <template #default="{ row }">

                  <el-input-number
                    v-model="row.resources.timeout"
                    :min="60"
                    :max="config.HEAVY_TASK_TIMEOUT"
                    :step="60"
                    size="small"
                  />

                </template>

              </el-table-column>

            </el-table>

          </el-tab-pane>

          <el-tab-pane
            label="存储目录"
            name="storage"
          >

            <div
              v-for="(path, name) in data.paths"
              :key="name"
              class="setting-row"
            >

              <span>{{ name }}</span>

              <code>{{ path }}</code>

            </div>

            <p>当前仅查看目录，不移动现有项目及交付文件。</p>

          </el-tab-pane>

          <el-tab-pane
            label="服务管理"
            name="services"
          >

            <el-table :data="data.services">

              <el-table-column
                prop="unit"
                label="系统服务"
                min-width="280"
              />

              <el-table-column label="当前状态">

                <template #default="{ row }">

                  <el-tag
                    :type="row.status === 'active'
                      ? 'success' : 'warning'"
                  >
                    {{ row.status }}
                  </el-tag>

                </template>

              </el-table-column>

            </el-table>

            <h3>应用系统设置</h3>

            <p>
              {{ applyHint }} 如需重启，确认没有运行中的开发任务后，在 WSL 执行：
            </p>

            <pre>systemctl --user restart ai-studio-worker.service ai-studio-dashboard.service</pre>

            <el-button @click="copyRestart">
              复制重启命令
            </el-button>

          </el-tab-pane>

          <el-tab-pane
            label="配置备份"
            name="backups"
          >

            <el-table
              :data="data.backups"
              empty-text="暂无配置备份"
            >

              <el-table-column
                prop="id"
                label="备份编号"
                min-width="240"
              />

              <el-table-column
                prop="created_at"
                label="创建时间"
                min-width="200"
              />

              <el-table-column
                label="操作"
                width="140"
              >

                <template #default="{ row }">

                  <el-button
                    type="warning"
                    link
                    @click="restore(row.id)"
                  >

                    恢复配置

                  </el-button>

                </template>

              </el-table-column>

            </el-table>

          </el-tab-pane>

        </el-tabs>

        <p v-if="limitError" class="red" role="alert">{{ limitError }}</p>

        <div class="settings-actions">

          <el-button @click="defaults">
            恢复默认值
          </el-button>

          <el-button @click="reset">
            放弃修改
          </el-button>

          <el-button
            type="primary"
            :disabled="!changed || !!limitError"
            :loading="saving"
            @click="save"
          >
            保存系统设置
          </el-button>

        </div>

      </section>

      <section class="card section">

        <h3>系统安全策略</h3>

        <div class="security-grid">

          <span>Rootless Docker</span>
          <span>禁止特权容器</span>
          <span>禁止挂载Docker Socket</span>
          <span>默认禁止容器外网</span>
          <span>只读容器根文件系统</span>
          <span>操作密钥认证</span>

        </div>

        <p>
          以上安全策略保留现有核心配置，不允许通过网页关闭。
        </p>

      </section>

    </template>

  </div>

</template>

<style scoped>

.settings-header {
  display:flex;
  justify-content:space-between;
  align-items:center;
  gap:15px;
}

.host-grid {
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(210px,1fr));
  gap:16px;
}

.setting-group {
  margin:16px 0 28px;
}

.setting-group h3 {
  color:#80adf8;
  margin-bottom:16px;
}

.setting-row {
  display:flex;
  align-items:center;
  justify-content:space-between;
  gap:18px;
  padding:14px 4px;
  border-bottom:1px solid #253044;
}

.setting-control {
  display:flex;
  align-items:center;
  gap:12px;
}

.setting-control > span {
  min-width:48px;
  color:#8291a8;
}

.settings-actions {
  display:flex;
  justify-content:flex-end;
  gap:12px;
  margin-top:25px;
}

.security-grid {
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(210px,1fr));
  gap:16px;
  color:#35d6ac;
}

@media (max-width: 600px) {
  .settings-header, .setting-row, .settings-actions {
    flex-wrap: wrap;
    gap: 10px;
  }
  .settings-actions :deep(.el-button + .el-button) { margin-left: 0; }
}

code, pre {
  color:#9fbbdf;
  white-space:pre-wrap;
  overflow-wrap:anywhere;
}

</style>
