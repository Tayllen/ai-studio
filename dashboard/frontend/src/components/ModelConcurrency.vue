<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, shallowRef } from 'vue'

const channels = [
  { id: 'global', label: '全局' },
  { id: 'codex', label: 'Codex' },
  { id: 'openrouter', label: 'OpenRouter' }
] as const
const fields = [
  'limit', 'effective', 'active', 'queued', 'oldest_wait_ms', 'last_wait_ms',
  'cooldown_ms', 'rate_events', 'completed', 'failed'
] as const

type Row = Record<typeof fields[number], number>
type Snapshot = Record<typeof channels[number]['id'], Row>

// undefined: first request still pending; null: no trustworthy live sample.
const snapshot = shallowRef<Snapshot | null>()
const rows = computed(() => channels.map(channel => ({
  ...channel, row: snapshot.value?.[channel.id]
})))
const codex = computed(() => snapshot.value?.codex)
const reduced = computed(() => codex.value && codex.value.effective < codex.value.limit)

function readSnapshot(data: { available: boolean; channels?: Snapshot } | null) {
  if (data?.available !== true || !data.channels) return null
  for (const { id } of channels) {
    const row = data.channels[id]
    if (!row || !fields.every(key => Number.isFinite(row[key]) && row[key] >= 0)) return null
  }
  return data.channels
}

function duration(ms?: number) {
  if (ms === undefined) return '—'
  if (ms < 1000) return `${Math.ceil(ms)} ms`
  if (ms < 60000) return `${Math.round(ms / 10) / 100} 秒`
  return `${Math.floor(ms / 60000)} 分 ${Math.floor(ms / 1000) % 60} 秒`
}

let timer: ReturnType<typeof setTimeout> | undefined
let pending: AbortController | undefined

async function poll() {
  const request = new AbortController()
  pending = request
  timer = setTimeout(() => request.abort(), 6000)
  let sample: Snapshot | null = null
  try {
    const response = await fetch('/api/concurrency', {
      method: 'GET', cache: 'no-store', credentials: 'omit', signal: request.signal
    })
    if (response.ok) sample = readSnapshot(await response.json())
  } catch {
    // Treat transport errors and invalid JSON like an unavailable Worker.
  }

  // Unmount can race with either fetch or response.json(). Only a settled
  // request schedules the next one, even when a poll takes longer than 2 s.
  if (pending !== request) return
  pending = undefined
  clearTimeout(timer)
  snapshot.value = request.signal.aborted ? null : sample
  timer = setTimeout(poll, 2000)
}

onMounted(poll)
onBeforeUnmount(() => {
  clearTimeout(timer)
  pending?.abort()
  pending = undefined
})
</script>

<template>
  <section class="card section concurrency" aria-label="模型实时并发">
    <div class="panel-head">
      <h2>模型实时并发</h2>
      <span role="status" :class="{ live: snapshot, warning: snapshot === null }">
        {{ snapshot ? '实时 · 约每 2 秒刷新' : snapshot === null ? '暂不可用 · 正在重试' : '正在读取…' }}
      </span>
    </div>

    <div class="channel-grid">
      <article v-for="{ id, label, row } in rows" :key="id" :aria-label="label">
        <div class="channel-head">
          <h3>{{ label }}</h3>
          <span>生效 / 上限 <strong>{{ row ? `${row.effective} / ${row.limit}` : '—' }}</strong></span>
        </div>
        <dl>
          <div><dt>运行中</dt><dd>{{ row?.active ?? '—' }}</dd></div>
          <div><dt>排队</dt><dd :class="{ warning: row?.queued }">{{ row?.queued ?? '—' }}</dd></div>
          <div><dt>最久等待</dt><dd>{{ duration(row?.oldest_wait_ms) }}</dd></div>
          <div><dt>最近等待</dt><dd>{{ duration(row?.last_wait_ms) }}</dd></div>
        </dl>
      </article>
    </div>

    <div class="codex-state" :class="{ warning: reduced || codex?.cooldown_ms }">
      <template v-if="codex">
        <strong>Codex {{ reduced ? '已降档' : '未降档' }}</strong>
        <span>冷却剩余 {{ duration(codex.cooldown_ms) }}</span>
        <span>累计限流 {{ codex.rate_events }} 次</span>
      </template>
      <span v-else>Codex 降档与冷却状态未知</span>
    </div>
  </section>
</template>

<style scoped>
.concurrency {
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
  color: #a4b1c4;
}
.panel-head, .channel-head, .codex-state {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 14px;
}
.panel-head, .channel-head { justify-content: space-between; }
h2, h3 { margin: 0; color: #e7eef8; font-size: 15px; font-weight: 600; }
.channel-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 238px), 1fr));
  gap: 12px;
  margin: 16px 0 12px;
}
article { background: #0d1420; padding: 14px; border-radius: 10px; }
.channel-head strong { margin-left: 4px; font-size: 16px; color: #80adf8; }
dl {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin: 12px 0 0;
  padding-top: 12px;
  border-top: 1px solid #253044;
}
dt { font-size: 12px; }
dd { margin: 3px 0 0; color: #e7eef8; font-size: 15px; }
.live { color: #35d6ac; }
.warning { color: #f6bd60; }
@media (max-width: 480px) {
  .concurrency { padding: 14px; }
  .channel-grid { gap: 8px; }
}
</style>
