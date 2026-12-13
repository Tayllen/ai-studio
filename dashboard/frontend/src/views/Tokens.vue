<script setup lang="ts">
import {
  ref, computed, onMounted, onUnmounted
} from 'vue'

import { use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { BarChart } from 'echarts/charts'

import {
  GridComponent,
  TooltipComponent
} from 'echarts/components'

import VChart from 'vue-echarts'
import { api } from '../services/api'

use([
  CanvasRenderer,
  BarChart,
  GridComponent,
  TooltipComponent
])

const data = ref<any>(null)
const hours = ref(24)
const error = ref('')

let stopped = false
let timer: ReturnType<typeof setTimeout>

function format(value: number | undefined) {
  return value === undefined || value === null
    ? '—'
    : value.toLocaleString()
}

const providers = computed(() =>
  Object.entries(data.value?.providers || {}).map(
    ([provider, usage]: [string, any]) => ({
      provider,
      ...usage
    })
  )
)

function providerName(provider: string) {

  if (provider === 'codex') return 'Codex / Business 配置'
  if (provider === 'openrouter') return 'OpenRouter'

  return '未知来源'
}

const chart = computed(() => ({
  animation: false,
  tooltip: { trigger: 'axis' },
  grid: { left: 70, right: 20, top: 15, bottom: 45 },
  xAxis: {
    type: 'category',
    data: (data.value?.history || []).map(
      (x: any) => x.time
    ),
    axisLabel: {
      color: '#8190a7',
      rotate: 25
    }
  },
  yAxis: {
    type: 'value',
    axisLabel: { color: '#8190a7' },
    splitLine: {
      lineStyle: { color: '#253044' }
    }
  },
  series: [{
    type: 'bar',
    data: (data.value?.history || []).map(
      (x: any) => x.total
    ),
    itemStyle: {
      color: '#5797ff',
      borderRadius: [5, 5, 0, 0]
    }
  }]
}))

async function refresh() {

  const current = hours.value

  try {

    const result = await api(
      `/api/monitoring/tokens?hours=${current}`
    )

    if (stopped || current !== hours.value) return

    data.value = result
    error.value = ''

  } catch {

    error.value = 'Token统计暂时不可用。'
  }
}

async function loop() {

  await refresh()

  if (!stopped) {
    timer = setTimeout(loop, 10000)
  }
}

onMounted(loop)

onUnmounted(() => {
  stopped = true
  clearTimeout(timer)
})
</script>

<template>

  <div>

    <div class="token-header">

      <div>
        <h1>模型 Token 使用统计</h1>
        <p>实际模型响应记录 · 不重复计算缓存及推理Token</p>
      </div>

      <el-select
        v-model="hours"
        @change="refresh"
        style="width:160px"
      >
        <el-option label="最近1小时" :value="1" />
        <el-option label="最近24小时" :value="24" />
        <el-option label="最近7天" :value="168" />
      </el-select>

    </div>

    <p v-if="error" class="red">{{ error }}</p>

    <div class="token-grid">

      <div class="card">

        <small>总 Token</small>
        <div class="number">{{ format(data?.totals.total) }}</div>

      </div>

      <div class="card">

        <small>输入 Token</small>
        <div class="number">{{ format(data?.totals.input) }}</div>

      </div>

      <div class="card">

        <small>输出 Token</small>
        <div class="number">{{ format(data?.totals.output) }}</div>

      </div>

      <div class="card">

        <small>已记录调用次数</small>
        <div class="number">{{ format(data?.totals.calls) }}</div>

      </div>

      <div class="card">

        <small>缓存 Token</small>
        <div class="number green">{{ format(data?.totals.cached) }}</div>

      </div>

      <div class="card">

        <small>推理 Token</small>
        <div class="number">{{ format(data?.totals.reasoning) }}</div>

      </div>

    </div>

    <section class="card section">

      <h2>Token 消耗趋势</h2>

      <VChart
        style="height:300px"
        :option="chart"
        autoresize
      />

    </section>

    <section class="card section">

      <h2>模型供应商统计</h2>

      <el-table :data="providers">

        <el-table-column label="供应商" min-width="210">
          <template #default="{ row }">
            {{ providerName(row.provider) }}
          </template>
        </el-table-column>

        <el-table-column prop="calls" label="调用次数" />
        <el-table-column prop="input" label="输入Token" />
        <el-table-column prop="output" label="输出Token" />
        <el-table-column prop="cached" label="缓存Token" />
        <el-table-column prop="reasoning" label="推理Token" />
        <el-table-column prop="total" label="总Token" />

      </el-table>

    </section>

    <section class="card section">

      <h2>模型调用历史</h2>

      <el-table
        :data="data?.records || []"
        max-height="550"
      >

        <el-table-column prop="time" label="调用时间" min-width="180" />

        <el-table-column label="供应商" min-width="200">
          <template #default="{ row }">
            {{ providerName(row.provider) }}
          </template>
        </el-table-column>

        <el-table-column prop="input" label="输入" />
        <el-table-column prop="output" label="输出" />
        <el-table-column prop="cached" label="缓存" />
        <el-table-column prop="reasoning" label="推理" />
        <el-table-column prop="total" label="总计" />

      </el-table>

      <p>
        数据来源：Worker 实际运行日志。
        供应商按日志字段识别，暂不精确归属到单个Agent。
      </p>

      <p>
        此处不是账户订阅余额或账单金额。
        日志保留周期及查询上限可能影响统计完整性。
      </p>

    </section>

  </div>

</template>

<style scoped>

.token-header {
  display:flex;
  justify-content:space-between;
  align-items:center;
  gap:15px;
  margin-bottom:25px;
}

.token-grid {
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(230px,1fr));
  gap:17px;
}

</style>
