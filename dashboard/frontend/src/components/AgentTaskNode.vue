<script setup lang="ts">
import { Handle, Position } from '@vue-flow/core'
import { Bot, CheckCircle2, CircleAlert, Clock } from 'lucide-vue-next'
import { stateColor, stateNames, type Task } from '../utils/workflow'

defineProps<{
  data: Task & { roleName: string }
}>()
</script>

<template>

  <div
    class="task-node" data-testid="task-node" :data-task-id="data.id"
    :data-role="data.role" :data-status="data.status" :data-source="data.source"
    :style="{
      borderColor: stateColor(data.status)
    }"
  >

    <Handle
      type="target"
      :position="Position.Left"
    />

    <div class="node-header">

      <Bot :size="17" />

      <strong>{{ data.roleName }}</strong>

      <CheckCircle2
        v-if="data.status === 'completed'"
        :size="16"
        color="#35d6ac"
      />

      <CircleAlert
        v-else-if="data.status === 'failed'"
        :size="16"
        color="#ff657a"
      />

      <Clock v-else :size="16" />

    </div>

    <button type="button" class="node-title" :title="data.title" :aria-label="`查看任务 ${data.id} · ${data.title}`" @keydown.stop>
      {{ data.title }}
    </button>

    <div class="node-footer">

      <span
        :style="{ color: stateColor(data.status) }"
      >
        ● {{ stateNames[data.status] || data.status }}
      </span>

      <small v-if="data.source === 'plan'">计划任务 · {{ data.id }}</small>
      <small v-else>
        <span v-if="data.elapsed_ms != null">{{ (data.elapsed_ms / 1000).toFixed(1) }} s · </span>
        <span v-if="data.attempts != null">尝试 {{ data.attempts }} 次</span>
        <span v-else>{{ data.id }}</span>
      </small>

    </div>

    <Handle
      type="source"
      :position="Position.Right"
    />

  </div>

</template>

<style scoped>

.task-node {
  width:290px;
  height:148px;
  display:flex;
  flex-direction:column;
  background:#111a27;
  border:1px solid;
  border-radius:12px;
  padding:16px;
  color:#e7eef8;
  box-shadow:0 8px 25px #0003;
}

.node-header {
  display:flex;
  align-items:center;
  gap:8px;
  font-size:12px;
  color:#8cb4ff;
}

.node-header strong {
  flex:1;
  white-space:nowrap;
  overflow:hidden;
  text-overflow:ellipsis;
}

.node-title {
  display:-webkit-box;
  -webkit-box-orient:vertical;
  -webkit-line-clamp:2;
  overflow:hidden;
  text-align:left;
  font:inherit;
  padding:0;
  cursor:pointer;
  border:0;
  background:transparent;
  color:inherit;
  margin:13px 0;
  line-height:1.5;
  font-size:14px;
  overflow-wrap:anywhere;
}

.node-title:focus-visible { outline:2px solid #8cb4ff; }
.node-footer {
  margin-top:auto;
  gap:10px;
  white-space:nowrap;
  display:flex;
  justify-content:space-between;
  align-items:center;
  font-size:11px;
}

.node-footer small {
  color:#a4b6ce;
  overflow:hidden;
  text-overflow:ellipsis;
}

</style>
