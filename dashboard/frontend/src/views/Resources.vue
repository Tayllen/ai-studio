<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { Cpu, HardDrive, MemoryStick, Network, Container } from 'lucide-vue-next'
import { api } from '../services/api'

const system = ref<any>(null)
const docker = ref<any>(null)
const error = ref('')

let timer: ReturnType<typeof setTimeout>
let stopped = false

function coreColor(value: number) {
  if (value >= 85) return '#ff657a'
  if (value >= 60) return '#f6bd60'
  if (value >= 30) return '#5797ff'
  return '#35d6ac'
}

async function refresh() {

  try {

    const [s, d] = await Promise.all([
      api('/api/system'),
      api('/api/docker')
    ])

    system.value = s
    docker.value = d
    error.value = ''

  } catch {

    error.value = '资源采集失败，显示最后一次有效数据。'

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

    <h1>专业资源监控</h1>
    <p>WSL2 实际资源 · 独立容器统计</p>

    <p v-if="error" class="red">{{ error }}</p>

    <section class="card section">

      <h2><Cpu :size="19" /> CPU 逻辑处理器负载</h2>

      <div class="core-grid">

        <div
          v-for="(value, index) in system?.cpu.cores || []"
          :key="index"
          class="core"
        >
          <small>CPU {{ index }}</small>

          <strong :style="{ color: coreColor(Number(value)) }">
            {{ value }}%
          </strong>

          <el-progress
            :percentage="Number(value)"
            :show-text="false"
            :color="coreColor(Number(value))"
          />

        </div>

      </div>

    </section>

    <div class="resource-grid section">

      <section class="card">

        <h2><MemoryStick :size="19" /> 内存资源</h2>

        <div class="number">
          {{ system?.memory.percent ?? '—' }}%
        </div>

        <el-progress
          :percentage="system?.memory.percent || 0"
          color="#35d6ac"
        />

        <p>总容量：{{ system?.memory.total_gb }} GiB</p>
        <p>已使用：{{ system?.memory.used_gb }} GiB</p>
        <p>可用：{{ system?.memory.available_gb }} GiB</p>
        <p>缓存：{{ system?.memory.cached_gb }} GiB</p>

      </section>

      <section class="card">

        <h2><HardDrive :size="19" /> Swap</h2>

        <div class="number">
          {{ system?.swap.percent ?? '—' }}%
        </div>

        <el-progress
          :percentage="system?.swap.percent || 0"
        />

        <p>总容量：{{ system?.swap.total_gb }} GiB</p>
        <p>已使用：{{ system?.swap.used_gb }} GiB</p>
        <p>系统进程：{{ system?.processes ?? '—' }}</p>

      </section>

      <section class="card">

        <h2><Network :size="19" /> 网络监控</h2>

        <small>实时下载</small>

        <div class="number green">
          {{ system?.network.download_kbs ?? '—' }}
          <small>KiB/s</small>
        </div>

        <small>实时上传</small>

        <div class="number">
          {{ system?.network.upload_kbs ?? '—' }}
          <small>KiB/s</small>
        </div>

      </section>

    </div>

    <section class="card section">

      <h2><Container :size="19" /> Docker 容器</h2>

      <p>
        运行中容器：
        {{ docker?.active ?? '未知' }}
      </p>

      <el-table
        :data="docker?.containers || []"
        empty-text="当前没有正在运行的容器"
      >

        <el-table-column prop="name" label="容器名称" min-width="200" />
        <el-table-column prop="cpu" label="CPU" />
        <el-table-column prop="memory" label="内存占用" min-width="150" />
        <el-table-column prop="memory_percent" label="内存比例" />
        <el-table-column prop="network" label="网络流量" min-width="150" />
        <el-table-column prop="disk" label="磁盘读写" min-width="150" />
        <el-table-column prop="pids" label="PID" />

      </el-table>

      <p v-if="docker && !docker.available" class="red">
        Docker 统计暂不可用。
      </p>

    </section>

  </div>

</template>

<style scoped>

.core-grid {
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(95px,1fr));
  gap:12px;
}

.core {
  background:#0b1320;
  border:1px solid #253044;
  border-radius:9px;
  padding:13px;
}

.core strong {
  display:block;
  font-size:21px;
  margin:8px 0;
}

.resource-grid {
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(240px,1fr));
  gap:17px;
}

</style>
