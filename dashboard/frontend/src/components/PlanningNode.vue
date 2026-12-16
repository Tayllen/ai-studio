<script setup lang="ts">
import { computed } from 'vue'
import { ClipboardList, PenTool, CircleCheck } from 'lucide-vue-next'
import type { MonitorJob } from '../services/monitorProjects'
import type { PhaseNode } from '../utils/planGraph'

const props = defineProps<{ job: MonitorJob; stage: PhaseNode }>()
const manager = computed(() => props.stage.role === 'manager')
const roleName = computed(() => manager.value ? '项目经理 Agent' : '设计师 Agent')
const call = computed(() => manager.value && props.stage.status === 'planning' ? props.job.planning_call : undefined)
</script>

<template>
  <button type="button" class="planning-node" :data-testid="manager ? 'planning-node' : 'design-stage-node'"
    :data-role="stage.role" :data-status="stage.status" :data-job-id="job.id"
    :aria-label="`${roleName} · ${manager ? '方案规划' : '原型审核'} · ${stage.label} · 查看节点详情`" @keydown.stop>
    <span class="node-head">
      <component :is="stage.status === 'completed' ? CircleCheck : manager ? ClipboardList : PenTool" :size="18" aria-hidden="true" />
      <strong>{{ roleName }}</strong>
      <span class="node-state" :data-testid="manager ? 'planning-status' : 'design-status'">{{ stage.label }}</span>
    </span>
    <span class="node-subject" :title="job.title">{{ manager ? job.title : '原型审核 · ' + job.title }}</span>
    <span v-if="call" class="node-foot" data-testid="planning-call">
      <span :title="call.model">{{ call.model === 'default' ? '默认模型' : call.model }}</span><b>已用 {{ call.elapsed_s }} 秒</b>
    </span>
    <span v-else class="node-foot">{{ stage.note }}</span>
  </button>
</template>

<style scoped>
.planning-node {
  --tone:#efc37b;
  display:flex; flex-direction:column; gap:13px; width:290px; min-height:148px;
  background:#111d2e; color:#e7eef8; border:1px solid var(--tone); border-radius:13px;
  box-shadow:0 10px 26px #0004; padding:16px; font:inherit; cursor:pointer; text-align:left;
}
.planning-node[data-status='completed'] { --tone:#35d6ac; background:#0e2426; }
.planning-node:is([data-status='planning'],[data-status='designing']) { --tone:#86b6ff; }
.planning-node:is([data-status='failed'],[data-status='interrupted']) { --tone:#ff8d9b; }
.planning-node:is([data-status='cancelled'],[data-status='cancel_requested']) { --tone:#a3b4cd; }
.planning-node:focus-visible, .vue-flow__node.selected .planning-node {
  outline:2px solid var(--tone); outline-offset:4px;
}
.node-head,.node-foot { display:flex; align-items:center; gap:8px; line-height:1.4; }
.node-head { color:var(--tone); font-size:14px; }
.node-head strong { flex:1; }
.node-state { font-size:12px; border:1px solid currentColor; border-radius:6px; padding:2px 7px; }
.node-subject { display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; overflow-wrap:anywhere; font-size:15px; line-height:1.45; }
.node-foot { margin-top:auto; border-top:1px solid #2a3b54; padding-top:10px; color:#bacce4; font-size:12px; }
.node-foot span { overflow:hidden; white-space:nowrap; text-overflow:ellipsis; }
.node-foot b { margin-left:auto; white-space:nowrap; color:var(--tone); font-weight:500; }
</style>
