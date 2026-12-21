<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { countdown, unixSecond } from '../utils/modelWait'

const props = defineProps<{ at: number | null; label: string; attempt?: boolean }>()
const target = computed(() => unixSecond(props.at))
const date = computed(() => target.value === null ? null : new Date(target.value * 1000))
const now = ref(Math.floor(Date.now() / 1000))
const left = computed(() => (target.value ?? 0) - now.value)

// Display only. The worker owns scheduling, retries and all state changes.
// Recompute from wall time after a suspended tab; never tick below zero.
onMounted(() => {
  watch(target, (at, _, cleanup) => {
    now.value = Math.floor(Date.now() / 1000)
    if (at === null || at <= now.value) return
    const timer = setInterval(() => {
      now.value = Math.floor(Date.now() / 1000)
      if (now.value >= at) clearInterval(timer)
    }, 1000)
    cleanup(() => clearInterval(timer))
  }, { immediate: true })
})
</script>

<template>
  <div class="wait-time" :data-testid="attempt ? 'resume-at' : 'retry-at'">
    <span>{{ label }}</span>
    <template v-if="date">
      <strong v-if="left > 0" role="timer">还剩 {{ countdown(left) }}</strong>
      <strong v-else>{{ attempt ? '已到计划时间，等待服务端更新' : '已到参考时间，恢复情况待确认' }}</strong>
      <time :datetime="date.toISOString()">{{ date.toLocaleString('zh-CN', { hour12: false, timeZoneName: 'short' }) }}</time>
    </template>
    <strong v-else>时间未知</strong>
  </div>
</template>

<style scoped>
.wait-time { display:flex; align-items:baseline; flex-wrap:wrap; gap:2px 12px; margin-top:8px; font-size:13px;
  line-height:1.6; color:#bdcce0; overflow-wrap:anywhere; font-variant-numeric:tabular-nums; }
strong { color:#ffd28a; }
time { color:#a6bad4; font-size:12px; }
</style>
