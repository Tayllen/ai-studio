<script setup lang="ts">
import {
  ref,
  onMounted,
  computed
} from 'vue'

import {
  Layers,
  ShieldCheck,
  Save,
  RefreshCw,
  History
} from 'lucide-vue-next'

import {
  ElMessage,
  ElMessageBox
} from 'element-plus'

import { api } from '../services/api'

const agents = ref<any[]>([])
const original = ref<any[]>([])
const providers = ref<any[]>([])
const catalog = ref<any[]>([])
const codexModels = ref<string[]>([])
const codex63 = computed(() => codexModels.value.filter(id => /^gpt-6[.]3(?:$|[-.])/.test(id)))
const backups = ref<any[]>([])

const catalogAvailable = ref(false)
const controlKey = ref('')
const loading = ref(false)
const saving = ref(false)
const error = ref('')

const changed = computed(() =>
  agents.value.filter(agent => {

    const old = original.value.find(
      item => item.role === agent.role
    )

    return !old ||
      old.provider !== agent.provider ||
      old.model !== agent.model
  })
)

async function load() {

  loading.value = true

  try {

    const [config, models, history] =
      await Promise.all([
        api('/api/models'),
        api('/api/models/catalog'),
        api('/api/models/backups')
      ])

    agents.value = config.agents.map(
      (item: any) => ({ ...item })
    )

    original.value = config.agents.map(
      (item: any) => ({ ...item })
    )

    providers.value = config.providers
    codexModels.value = config.codex_models || []

    catalog.value = models.models

    catalogAvailable.value = models.available

    backups.value = history.backups

    error.value = ''

  } catch {

    error.value = '模型配置暂时无法读取。'

  } finally {

    loading.value = false
  }
}

function providerChanged(agent: any) {

  if (agent.provider === 'codex') {

    agent.model = 'default'

  } else if (agent.provider === 'openrouter') {

    agent.model = 'openrouter/free'
  }
}

async function authorizedPost(
  path: string,
  body?: unknown
) {

  if (!controlKey.value) {

    const result = await ElMessageBox.prompt(
      '请输入 AI Studio 操作密钥',
      '模型配置授权',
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

    throw new Error(
      data.detail || '操作失败'
    )
  }

  return response.json()
}

async function save() {

  if (!changed.value.length) return

  try {

    await ElMessageBox.confirm(
      `确认修改 ${changed.value.length} 个 Agent 的模型配置？`,
      '模型切换确认'
    )

  } catch {
    return
  }

  saving.value = true

  try {

    await authorizedPost(
      '/api/models/update',
      {
        agents: changed.value.map(a => ({
          role: a.role,
          provider: a.provider,
          model: a.model
        }))
      }
    )

    ElMessage.success(
      '模型配置已保存，原配置已自动备份'
    )

    await load()

  } catch (e) {

    if (e instanceof Error) {
      ElMessage.error(e.message)
    }

  } finally {

    saving.value = false
  }
}

async function restore(id: string) {

  try {

    await ElMessageBox.confirm(
      '确认恢复此历史模型配置？当前配置也会自动备份。',
      '配置回滚'
    )

  } catch {
    return
  }

  try {

    await authorizedPost(
      '/api/models/restore/' +
      encodeURIComponent(id)
    )

    ElMessage.success('模型配置已恢复')

    await load()

  } catch (e) {

    if (e instanceof Error) {
      ElMessage.error(e.message)
    }
  }
}

async function reload() {

  if (changed.value.length) {

    try {

      await ElMessageBox.confirm(
        '当前有未保存的修改，是否放弃修改并刷新？',
        '刷新确认'
      )

    } catch {
      return
    }
  }

  await load()
}

function reset() {

  agents.value = original.value.map(
    item => ({ ...item })
  )
}

onMounted(load)
</script>

<template>

  <div v-loading="loading">

    <header class="model-header">

      <div>

        <h1>AI 模型管理中心</h1>

        <p>
          模型供应商 · Agent独立配置 · 认证状态 · 配置回滚
        </p>

      </div>

      <el-button @click="reload">

        <RefreshCw :size="16" />

        刷新

      </el-button>

    </header>

    <p v-if="error" class="red">{{ error }}</p>

    <div class="provider-grid section">

      <section
        v-for="provider in providers"
        :key="provider.id"
        class="card"
      >

        <div class="provider-head">

          <Layers :size="25" />

          <el-tag
            :type="provider.available_for_routing
              ? 'success' : 'info'"
          >

            {{ provider.available_for_routing
              ? '已接入'
              : '独立服务 / 待接入' }}

          </el-tag>

        </div>

        <h3>{{ provider.name }}</h3>

        <p>{{ provider.account_scope }}</p>

        <p>

          认证状态：

          <span
            v-if="provider.authenticated === true"
            class="green"
          >
            已登录
          </span>

          <span
            v-else-if="provider.authenticated === false"
            class="red"
          >
            未登录或检查失败
          </span>

          <span v-else>
            未独立验证
          </span>

        </p>

        <small>

          {{ provider.configured
            ? '已检测到相关配置或服务'
            : '未检测到配置' }}

        </small>

      </section>

    </div>

    <section class="card section">

      <div class="model-header">

        <div>

          <h2>
            <ShieldCheck :size="19" />
            Agent 模型分配
          </h2>

          <p>
            各角色可以独立选择模型。
          </p>

        </div>

        <el-tag v-if="changed.length" type="warning">

          {{ changed.length }} 项未保存

        </el-tag>

      </div>

      <el-table :data="agents">

        <el-table-column
          prop="name"
          label="Agent角色"
          min-width="160"
        />

        <el-table-column
          prop="role"
          label="角色编号"
          min-width="150"
        />

        <el-table-column
          label="模型供应商"
          min-width="190"
        >

          <template #default="{ row }">

            <el-select
              v-model="row.provider"
              @change="providerChanged(row)"
              style="width:100%"
            >

              <el-option
                label="GPT Business / Codex"
                value="codex"
              />

              <el-option
                label="OpenRouter Free"
                value="openrouter"
              />

            </el-select>

          </template>

        </el-table-column>

        <el-table-column
          label="模型名称"
          min-width="300"
        >

          <template #default="{ row }">

            <el-select
              v-if="row.provider === 'openrouter'"
              v-model="row.model"
              filterable
              style="width:100%"
              placeholder="选择免费模型"
            >

              <el-option
                v-for="model in catalog"
                :key="model.id"
                :label="model.name"
                :value="model.id"
              />

            </el-select>

            <el-select v-else v-model="row.model" filterable allow-create
              placeholder="default · Codex 默认模型" style="width:100%">
              <el-option label="default · Codex 默认模型" value="default" />
              <el-option v-for="id in codexModels" :key="id" :label="id" :value="id" />
            </el-select>

          </template>

        </el-table-column>

      </el-table>

      <p v-if="!catalogAvailable" class="yellow">

        免费模型在线目录暂不可用。
        仍可使用 openrouter/free 自动路由。

      </p>

      <p>

        已检测到 {{ catalog.length }} 个免费模型选项。

        Codex Business 本地目录列出 {{ codexModels.length }} 个型号。default 使用 CLI 默认模型。
        <span v-if="codex63.length">可选 6.3：{{ codex63.join('、') }}。</span>
        <span v-else>当前目录未列出 6.3，未自动切换模型。</span>

      </p>

      <div class="actions">

        <el-button @click="reset">

          放弃修改

        </el-button>

        <el-button
          type="primary"
          :disabled="!changed.length"
          :loading="saving"
          @click="save"
        >

          <Save :size="16" />

          保存模型配置

        </el-button>

      </div>

    </section>

    <section class="card section">

      <h2>
        <History :size="19" />
        模型配置历史
      </h2>

      <el-table
        :data="backups"
        empty-text="暂无历史配置"
      >

        <el-table-column
          prop="id"
          label="备份编号"
          min-width="240"
        />

        <el-table-column
          prop="created_at"
          label="备份时间"
          min-width="200"
        />

        <el-table-column
          label="操作"
          width="140"
        >

          <template #default="{ row }">

            <el-button
              link
              type="warning"
              @click="restore(row.id)"
            >

              恢复配置

            </el-button>

          </template>

        </el-table-column>

      </el-table>

    </section>

    <section class="card section">

      <h2>账户与模型保护</h2>

      <p>

        GPT Business 使用独立 Codex 认证目录，
        不修改 OpenClaw 个人 Plus 认证。

      </p>

      <p>

        存在未结束的开发项目时禁止修改模型配置，
        避免同一项目执行过程中突然切换模型。

      </p>

      <p>

        当前不展示虚构的账户余额，
        免费模型也可能受到请求限流。

      </p>

    </section>

  </div>

</template>

<style scoped>

.model-header {
  display:flex;
  justify-content:space-between;
  align-items:center;
  gap:15px;
}

.provider-grid {
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(220px,1fr));
  gap:17px;
}

.provider-head {
  display:flex;
  justify-content:space-between;
  align-items:center;
  color:#79aaff;
  gap:8px;
}

.actions {
  display:flex;
  justify-content:flex-end;
  gap:12px;
  margin-top:24px;
}

.yellow {
  color:#f6bd60;
}

</style>
