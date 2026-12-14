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

type Provider = 'codex' | 'openrouter'
type Choice = { id: string; label: string }
type Agent = { role: string; name: string; provider: Provider; model: string }
const agents = ref<Agent[]>([])
const original = ref<Agent[]>([])
const providers = ref<any[]>([])
const freeDefault = 'openrouter/free'
const catalog = ref<Choice[]>([])
const loadingFree = ref(false)
let revision = 0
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

const choices = computed<Record<Provider, Choice[]>>(() => ({
  codex: [
    { id: 'default', label: 'default · Codex 默认模型' },
    ...codexModels.value.map(id => ({ id, label: id }))
  ],
  openrouter: [
    { id: freeDefault, label: 'openrouter/free · 免费自动路由' },
    ...catalog.value
  ]
}))

// Use one list for individual rows and batch edits. A missing pinned ID must
// remain visible, never silently migrate to the top option on refresh.
function listed(agent: Pick<Agent, 'provider' | 'model'>) {
  return choices.value[agent.provider]?.some(m => m.id === agent.model) ?? false
}
const invalidChanges = computed(() => changed.value.some(agent => !listed(agent)))
const batch = ref<{ provider: Provider; model: string }>({ provider: 'codex', model: '' })

function normalize(agent: Agent): Agent {
  return { ...agent, model: agent.model || (agent.provider === 'codex' ? 'default' : freeDefault) }
}

async function loadFree(version: number) {
  loadingFree.value = true
  try {
    const data = await api('/api/models/catalog')
    if (version !== revision) return
    const results = new Map<string, Choice>()
    for (const item of (Array.isArray(data.models) ? data.models : [])) {
      const id = item?.id
      if (typeof id !== 'string' || id.length > 200 || !/^[A-Za-z0-9._:/-]+:free$/.test(id)
        || item.free !== true || results.has(id)) continue
      const name = typeof item.name === 'string' ? item.name.trim() : ''
      results.set(id, { id, label: name && name !== id ? `${id} · ${name}` : id })
    }
    catalog.value = [...results.values()]
    catalogAvailable.value = data.available === true
  } catch {
    if (version !== revision) return
    catalog.value = []
    catalogAvailable.value = false
  } finally {
    if (version === revision) loadingFree.value = false
  }
}

async function load() {
  const version = ++revision
  loading.value = true
  loadingFree.value = false
  try {
    const [config, history] = await Promise.all([
      api('/api/models'), api('/api/models/backups')
    ])
    if (version !== revision) return
    agents.value = config.agents.map(normalize)
    original.value = agents.value.map(item => ({ ...item }))
    providers.value = config.providers
    const ids: string[] = Array.isArray(config.codex_models) ? config.codex_models : []
    codexModels.value = [...new Set(ids.filter(id => typeof id === 'string'
      && id !== 'default' && /^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$/.test(id)))]
    backups.value = history.backups
    batch.value = { provider: 'codex', model: '' }
    catalog.value = []
    catalogAvailable.value = false
    error.value = ''
    // An unavailable remote free catalog must not hide the local Codex picker.
    void loadFree(version)
  } catch {
    if (version === revision) error.value = '模型配置暂时无法读取，请刷新后再编辑。'
  } finally {
    if (version === revision) loading.value = false
  }
}

function providerChanged(agent: Agent) {
  const originalAgent = original.value.find(a => a.role === agent.role)
  agent.model = originalAgent?.provider === agent.provider
    ? originalAgent.model : agent.provider === 'codex' ? 'default' : freeDefault
}

function applyBatch() {
  if (!listed(batch.value) || saving.value || loading.value || error.value) return
  agents.value = agents.value.map(a => ({ ...a, ...batch.value }))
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

  if (!changed.value.length || invalidChanges.value || saving.value || loading.value || error.value) return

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

  agents.value = original.value.map(item => ({ ...item }))
  batch.value = { provider: 'codex', model: '' }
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

      <el-button @click="reload" :disabled="saving || loading">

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
            按角色选择供应商和模型，输入关键词可筛选。保存后仅影响后续调用。
          </p>

        </div>

        <el-tag v-if="changed.length" type="warning">

          {{ changed.length }} 项未保存

        </el-tag>

      </div>

      <div class="batch-bar" role="group" aria-label="批量设置模型">
        <strong>批量设置</strong>
        <el-select v-model="batch.provider" aria-label="批量供应商"
          :disabled="saving || !!error" @change="batch.model = ''">
          <el-option label="GPT Business / Codex" value="codex" />
          <el-option label="OpenRouter Free" value="openrouter" />
        </el-select>
        <el-select v-model="batch.model" :key="batch.provider" filterable clearable
          aria-label="批量选择模型" placeholder="下拉选择或搜索型号" no-match-text="目录中没有匹配型号"
          :disabled="saving || !!error">
          <el-option v-for="option in choices[batch.provider]" :key="option.id"
            :label="option.label" :value="option.id" />
        </el-select>
        <el-button :disabled="!agents.length || !listed(batch) || saving || !!error" @click="applyBatch">
          填入全部 {{ agents.length }} 个角色
        </el-button>
        <small>仅填入下方表格，点击「保存模型配置」并授权后生效。</small>
      </div>

      <el-table :data="agents" row-key="role">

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
              :aria-label="`${row.name}的模型供应商`"
              :disabled="saving || !!error"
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
              :key="`${row.role}:${row.provider}`"
              v-model="row.model" filterable
              :aria-label="`${row.name}的模型`"
              :disabled="saving || !!error"
              placeholder="下拉选择或搜索型号" no-match-text="目录中没有匹配型号"
              style="width:100%"
            >
              <el-option v-if="!listed(row)" :value="row.model" disabled
                :label="`${row.model} · ${row.provider === 'openrouter' && loadingFree ? '目录加载中' : '当前目录未列出'}`" />
              <el-option v-for="option in choices[row.provider as Provider]" :key="option.id"
                :label="option.label" :value="option.id" />
            </el-select>

          </template>

        </el-table-column>

      </el-table>

      <p v-if="invalidChanges" class="red">修改项包含未列出的型号，请重新选择后保存。</p>
      <p v-if="loadingFree">正在读取免费模型目录，不影响 Codex 选择。</p>
      <p v-else-if="!catalogAvailable" class="yellow">

        免费模型在线目录暂不可用。
        仍可使用 openrouter/free 自动路由。

      </p>

      <p>

        可选 {{ choices.openrouter.length }} 个免费路由（含自动路由）。

        Codex Business 本地目录列出 {{ codexModels.length }} 个型号。default 使用 CLI 默认模型。
        <span v-if="codex63.length">可选 6.3：{{ codex63.join('、') }}。</span>
        <span v-else>当前目录未列出 6.3，未自动切换模型。</span>

      </p>

      <div class="actions">

        <el-button @click="reset" :disabled="saving">

          放弃修改

        </el-button>

        <el-button
          type="primary"
          :disabled="!changed.length || invalidChanges || !!error || loading"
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
              :disabled="saving || loading"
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

.batch-bar {
  display:grid;
  grid-template-columns:auto minmax(190px,1fr) minmax(230px,1.6fr) auto;
  align-items:center;
  gap:12px;
  margin:18px 0;
  padding:16px;
  background:var(--el-fill-color-light);
  border-radius:10px;
}
.batch-bar small { grid-column:1/-1; color:var(--el-text-color-secondary); }
@media (max-width:1100px) {
  .batch-bar { grid-template-columns:minmax(0,1fr); }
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
