<script setup lang="ts">
import { Handle, Position } from '@vue-flow/core'
import { Bot, CheckCircle2, CircleAlert, Clock } from 'lucide-vue-next'
import { stateColor, stateNames } from '../utils/workflow'

defineProps<{
  data: any
}>()
</script>

<template>

  <div
    class="task-node"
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

    <div class="node-title">
      {{ data.title }}
    </div>

    <div class="node-footer">

      <span
        :style="{ color: stateColor(data.status) }"
      >
        ● {{ stateNames[data.status] || data.status }}
      </span>

      <small>
        <span v-if="data.elapsed_ms != null">{{ (data.elapsed_ms / 1000).toFixed(1) }} s · </span>
        尝试 {{ data.attempts }} 次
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
  width:260px;
  min-height:130px;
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
}

.node-title {
  margin:15px 0;
  line-height:1.5;
  font-size:14px;
  overflow-wrap:anywhere;
}

.node-footer {
  display:flex;
  justify-content:space-between;
  align-items:center;
  font-size:11px;
}

.node-footer small {
  color:#8090a7;
}

</style>
