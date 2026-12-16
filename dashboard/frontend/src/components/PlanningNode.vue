<script setup lang="ts">
import { computed } from 'vue'
import { ClipboardList, PenTool } from 'lucide-vue-next'
import { planningFailure, stageName, type MonitorJob } from '../services/monitorProjects'

const props = defineProps<{ job: MonitorJob; role: 'manager' | 'designer' }>()
const roleName = computed(() => props.role === 'manager' ? '项目经理 Agent' : '设计师 Agent')
const call = computed(() => props.job.status === 'planning' ? props.job.planning_call : undefined)
const note = computed(() => {
  switch (props.job.status) {
    case 'queued': return '等待开始规划'
    case 'planning': return '暂无模型调用快照'
    case 'awaiting_approval': return '请在开发任务中审批方案'
    case 'design_queued': return '等待生成原型'
    case 'designing': return '原型设计阶段'
    case 'awaiting_design': return '请在设计中心确认原型'
    case 'failed': return planningFailure(props.job)
    default: return '查看任务阶段详情'
  }
})
</script>

<template>
  <button type="button" class="planning-node" data-testid="planning-node"
    :data-role="role" :data-status="job.status" :data-job-id="job.id"
    :aria-label="`${roleName} · ${stageName(job)} · 查看节点详情`" @keydown.stop>
    <span class="node-head">
      <component :is="role === 'manager' ? ClipboardList : PenTool" :size="18" aria-hidden="true" />
      <strong>{{ roleName }}</strong>
      <span class="node-state" data-testid="planning-status">{{ stageName(job) }}</span>
    </span>
    <span class="node-subject" :title="job.title">{{ job.title }}</span>
    <span v-if="call" class="node-foot" data-testid="planning-call">
      <span :title="call.model">{{ call.model === 'default' ? '默认模型' : call.model }}</span><b>已用 {{ call.elapsed_s }} 秒</b>
    </span>
    <span v-else class="node-foot">{{ note }}</span>
  </button>
</template>

<style scoped>
.planning-node {
  --tone:#efc37b;
  display:flex; flex-direction:column; gap:13px; width:290px; min-height:148px;
  background:#111d2e; color:#e7eef8; border:1px solid var(--tone); border-radius:13px;
  box-shadow:0 10px 26px #0004; padding:16px; font:inherit; cursor:pointer; text-align:left;
}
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
