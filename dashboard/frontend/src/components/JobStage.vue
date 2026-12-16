<script setup lang="ts">
import { computed } from 'vue'
import { Activity, CircleAlert, CircleCheck, Clock3 } from 'lucide-vue-next'
import { stageName, type MonitorJob } from '../services/monitorProjects'

const props = defineProps<{ job: MonitorJob; ready: boolean; showSteps?: boolean }>()

const notes: Record<string, string> = {
  queued: '任务已登记，等待项目经理开始规划。',
  planning: '项目经理正在分析需求并拆分任务，方案生成后进入人工审批。',
  awaiting_approval: '方案已生成，请在「开发任务」中审核。',
  design_queued: '方案已通过，等待设计师生成原型。',
  designing: '设计师正在生成原型，完成后可在「设计中心」预览。',
  awaiting_design: '请在「设计中心」预览原型，确认或提出修改意见。',
  approved: '审批已通过，等待开始开发。',
  cancel_requested: '已收到取消请求，等待当前操作安全结束。',
  pause_requested: '已收到暂停请求，等待当前操作安全结束。',
  paused: '任务已暂停，可在「开发任务」中继续。',
  cancelled: '任务已取消。',
  interrupted: '任务已中断，请在「开发任务」中查看详情。',
  failed: '请在「开发任务」中查看失败原因。',
  completed: '本次任务已完成。'
}
const label = computed(() => stageName(props.job))
const note = computed(() => {
  if (props.job.status === 'failed' && props.job.failure_kind === 'timeout') {
    return '模型请求超时。请在「开发任务」中查看详情，确认后再手动重试。'
  }
  return notes[props.job.status] || (!props.ready ? '等待任务图就绪，系统将自动更新。' : '')
})
const tone = computed(() => {
  const state = props.job.status
  if (['failed', 'interrupted'].includes(state)) return 'failure'
  if (state === 'completed') return 'success'
  if (['planning', 'designing', 'developing', 'building', 'testing', 'repairing', 'verifying', 'delivering'].includes(state)) return 'active'
  return 'waiting'
})
const updated = computed(() => {
  const date = new Date(props.job.updated_at)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('zh-CN', { hour12: false })
})
// This is a stage guide, not a fabricated DAG or a predicted percentage.
const steps = computed(() => {
  const state = props.job.status
  const design = ['design_queued', 'designing', 'awaiting_design'].includes(state)
  const items = [
    { name: '排队', current: state === 'queued' },
    { name: '项目规划', current: state === 'planning' || (state === 'failed' && props.job.has_plan === false && !props.job.project_id) },
    { name: '方案审批', current: state === 'awaiting_approval' },
    ...(design ? [{ name: '原型设计', current: state !== 'awaiting_design' },
      { name: '原型确认', current: state === 'awaiting_design' }] : []),
    { name: '开发', current: ['approved', 'developing'].includes(state) }
  ]
  return items.some(item => item.current) ? items : []
})
</script>

<template>
  <section class="job-stage" :class="tone" aria-label="任务阶段">
    <div class="summary" role="status">
      <component :is="tone === 'failure' ? CircleAlert : tone === 'success' ? CircleCheck : tone === 'active' ? Activity : Clock3" :size="19" aria-hidden="true" />
      <strong>{{ label }}</strong>
      <span>{{ job.title }}</span>
      <time v-if="updated" :datetime="job.updated_at">更新于 {{ updated }}</time>
    </div>
    <div class="info"><code>{{ job.id }}</code><span v-if="note">{{ note }}</span></div>
    <ol v-if="showSteps && !ready && steps.length" aria-label="阶段指引">
      <li v-for="step in steps" :key="step.name" :aria-current="step.current ? 'step' : undefined">{{ step.name }}</li>
    </ol>
  </section>
</template>

<style scoped>
.job-stage { --tone:#f4c16e; margin-top:16px; padding:14px 16px; border-radius:9px; border:1px solid #243449; background:#0b1422; overflow-wrap:anywhere; }
.active { --tone:#84b7ff; }
.success { --tone:#35d6ac; }
.failure { --tone:#ff8794; }
.summary,.info,ol { display:flex; flex-wrap:wrap; align-items:center; gap:8px 12px; }
.summary { color:var(--tone); font-size:15px; }
.summary span { color:#e0eaff; font-weight:600; min-width:0; }
time { margin-left:auto; color:#93a6bd; font-size:12px; }
.info { color:#b8c8df; margin-top:9px; font-size:13px; line-height:1.6; }
code { color:#a4b7d0; user-select:all; }
ol { padding:13px 0 0; list-style:none; margin:13px 0 0; border-top:1px solid #243449; color:#98adc7; font-size:13px; }
li[aria-current] { color:var(--tone); font-weight:bold; text-decoration:underline; text-underline-offset:4px; }
li:not(:last-child)::after { content:'›'; margin-left:12px; color:#68809e; }
@media(max-width:600px) { time { width:100%; margin-left:0; } .info { display:grid; } }
</style>
