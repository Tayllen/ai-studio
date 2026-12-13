<script setup lang="ts">
import {
  ref, computed, onMounted,
  onUnmounted, nextTick
} from 'vue'

import { Terminal, RefreshCw } from 'lucide-vue-next'
import { api } from '../services/api'

const service = ref('worker')
const level = ref('all')
const keyword = ref('')
const logs = ref<any[]>([])
const autoRefresh = ref(true)
const autoScroll = ref(true)
const error = ref('')
const terminal = ref<HTMLElement | null>(null)
const updated = ref('')

let stopped = false
let timer: ReturnType<typeof setTimeout>

const filtered = computed(() =>
  logs.value.filter(log =>
    (level.value === 'all' || log.level === level.value)
    &&
    (!keyword.value ||
      log.message.toLowerCase().includes(
        keyword.value.toLowerCase()
      ))
  )
)

async function refresh() {

  const current = service.value

  try {

    const data = await api(
      `/api/monitoring/logs?service=${current}&limit=500`
    )

    if (stopped || service.value !== current) return

    logs.value = data.logs
    error.value = ''
    updated.value = new Date().toLocaleTimeString()

    await nextTick()

    if (autoScroll.value && terminal.value) {
      terminal.value.scrollTop =
        terminal.value.scrollHeight
    }

  } catch {

    error.value = '日志读取失败，保留最后一次成功记录。'
  }
}

async function loop() {

  if (autoRefresh.value) await refresh()

  if (!stopped) {
    timer = setTimeout(loop, 2500)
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

    <h1>实时运行日志</h1>
    <p>Agent执行过程 · 系统事件 · 错误诊断</p>

    <section class="card section">

      <div class="log-toolbar">

        <el-select
          v-model="service"
          @change="refresh"
          style="width:180px"
        >
          <el-option label="开发 Worker" value="worker" />
          <el-option label="Web 控制台" value="dashboard" />
          <el-option label="OpenClaw" value="openclaw" />
          <el-option label="Docker" value="docker" />
        </el-select>

        <el-select v-model="level" style="width:140px">

          <el-option label="全部日志" value="all" />
          <el-option label="普通信息" value="info" />
          <el-option label="模型调用" value="model" />
          <el-option label="质量验收" value="quality" />
          <el-option label="Manager" value="manager" />
          <el-option label="Worker" value="worker" />
          <el-option label="错误" value="error" />
          <el-option label="警告" value="warning" />

        </el-select>

        <el-input
          v-model="keyword"
          placeholder="搜索日志"
          clearable
          style="width:220px"
        />

        <el-button @click="refresh">
          <RefreshCw :size="15" />
          刷新
        </el-button>

      </div>

      <div class="log-options">

        <el-checkbox v-model="autoRefresh">
          自动刷新
        </el-checkbox>

        <el-checkbox v-model="autoScroll">
          自动滚动
        </el-checkbox>

        <small>最后更新：{{ updated || '等待采集' }}</small>

      </div>

      <p v-if="error" class="red">{{ error }}</p>

      <div class="terminal-header">
        <Terminal :size="16" />
        <span>{{ service }} · {{ filtered.length }} 条日志</span>
      </div>

      <div ref="terminal" class="terminal">

        <div
          v-for="(log, index) in filtered"
          :key="log.id || index"
          class="log-line"
          :class="log.level"
        >

          <span class="log-time">{{ log.time }}</span>

          <span class="log-message">{{ log.message }}</span>

        </div>

        <div v-if="!filtered.length" class="muted">
          暂无符合条件的日志
        </div>

      </div>

    </section>

  </div>

</template>

<style scoped>

.log-toolbar {
  display:flex;
  flex-wrap:wrap;
  gap:12px;
}

.log-options {
  display:flex;
  align-items:center;
  flex-wrap:wrap;
  gap:20px;
  margin:15px 0;
}

.terminal-header {
  display:flex;
  align-items:center;
  gap:10px;
  background:#192536;
  padding:13px 18px;
  border-radius:10px 10px 0 0;
  font-size:13px;
}

.terminal {
  background:#080d15;
  border:1px solid #253044;
  border-radius:0 0 10px 10px;
  height:65vh;
  overflow:auto;
  padding:18px;
  font-family:Consolas,monospace;
  font-size:12px;
  line-height:1.9;
}

.log-line {
  display:flex;
  gap:14px;
  color:#b7c7db;
  margin-bottom:4px;
}

.log-time {
  color:#627792;
  white-space:nowrap;
  flex-shrink:0;
}

.log-message {
  white-space:pre-wrap;
  overflow-wrap:anywhere;
}

.log-line.error { color:#ff657a; }
.log-line.warning { color:#f6bd60; }
.log-line.model { color:#b59aff; }
.log-line.quality { color:#35d6ac; }
.log-line.manager { color:#5797ff; }
.log-line.worker { color:#77c8ff; }

</style>
