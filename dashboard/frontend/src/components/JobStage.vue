<script setup lang="ts">
import { computed } from 'vue'
import { Activity, CircleAlert, CircleCheck, Clock3 } from 'lucide-vue-next'
import { stageName, type MonitorJob } from '../services/monitorProjects'
import type { DesignStage } from '../services/planSummary'
import { isModelWait } from '../utils/modelWait'
import WaitTime from './WaitTime.vue'

const props = defineProps<{ job: MonitorJob; ready: boolean; showSteps?: boolean; designStage?: DesignStage | null }>()

const notes: Record<string, string> = {
  queued: '任务已登记，等待项目经理开始规划。',
  planning: '项目经理正在分析需求并拆分任务，方案生成后进入人工审批。',
  awaiting_approval: '项目经理已完成规划。请在「开发任务」中审批方案，开发任务尚未开始。',
  design_queued: '方案已通过，等待设计师生成原型。',
  designing: '设计师正在生成原型，完成后可在「设计中心」预览。',
  awaiting_design: '请在「设计中心」预览原型，确认或提出修改意见。',
  awaiting_start: '请在「开发任务」点击「启动开发」并输入操作密钥。未授权前不会执行开发任务。',
  approved: '已授权启动，正在等待 Worker 领取任务。',
  cancel_requested: '已收到取消请求，等待当前操作安全结束。',
  pause_requested: '已收到暂停请求，等待当前操作安全结束。',
  paused: '任务已暂停，可在「开发任务」中继续。',
  stage_waiting: '已保留完成的任务，项目尚未交付。环境就绪后，请在「开发任务」中点击「继续」，再单独授权启动。',
  cancelled: '任务已取消。',
  interrupted: '任务已中断，请在「开发任务」中查看详情。',
  failed: '请在「开发任务」中查看失败原因。',
  completed: '本次任务已完成。'
}
// A heartbeat tracks the local invocation, not generated tokens or percent done.
const call = computed(() => props.job.status === 'planning' ? props.job.planning_call : undefined)
const activityLabels = {
  starting: '正在启动客户端', started: '已启动，等待模型事件', activity: '已收到响应事件',
  waiting: '长时间没有新事件', finishing: '收到完成事件，正在校验结果'
}
function clock(seconds: number) {
  const mm = Math.floor(seconds / 60).toString().padStart(2, '0')
  return `${mm}:${String(seconds % 60).padStart(2, '0')}`
}
const label = computed(() => stageName(props.job))
const note = computed(() => {
  if (isModelWait(props.job.status)) return '开发暂时停止，项目尚未交付。请在「开发任务」查看等待详情、暂停或手动继续。'
  if (props.designStage === 'failed') return '原型设计失败，开发计划已保存。请在「开发任务」中查看原因并重试。'
  if (props.job.status === 'failed' && props.job.failure_kind === 'planning_deadline') {
    return '本地规划时限已到，未取得完整方案。可在「系统设置」检查规划时限，未自动重试。'
  }
  if (props.job.status === 'failed' && props.job.failure_kind === 'planning_output_limit') {
    return '规划输出超过安全上限，未保存不完整方案。请在「开发任务」查看详情。'
  }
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
  const design = !!props.designStage || ['design_queued', 'designing', 'awaiting_design'].includes(state)
  const items = [
    { name: '排队', current: state === 'queued' },
    { name: '项目规划', current: state === 'planning' || (state === 'failed' && props.job.has_plan === false && !props.job.project_id) },
    { name: '方案审批', current: state === 'awaiting_approval' },
    ...(design ? [{ name: '原型设计', current: ['design_queued', 'designing'].includes(state) || props.designStage === 'failed' },
      { name: '原型确认', current: state === 'awaiting_design' }] : []),
    { name: '授权启动', current: state === 'awaiting_start' },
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
    <WaitTime v-if="isModelWait(job.status) && job.auto_resume === true" :at="job.resume_at ?? null"
      label="已授权自动尝试" attempt />
    <div v-if="call" class="call" :class="{ quiet: call.phase === 'waiting' }" aria-label="项目经理模型调用">
      <strong>{{ activityLabels[call.phase] }}</strong>
      <span>Codex · {{ call.model === 'default' ? '默认模型' : call.model }}</span>
      <span>已用 {{ clock(call.elapsed_s) }} / 上限 {{ clock(call.timeout_s) }}</span>
      <span>{{ call.last_event_age_s === null ? '尚无客户端事件' : `最近事件 ${call.last_event_age_s} 秒前 · 共 ${call.events} 次` }}</span>
      <small v-if="call.phase === 'waiting'">客户端仍在等待结果。事件间隔不代表断线，不会自动重复提交。</small>
    </div>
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
.call { display:flex; flex-wrap:wrap; align-items:baseline; gap:6px 16px; margin-top:12px; padding:12px; background:#111e32; border-radius:8px; color:#b8c8df; font-size:13px; font-variant-numeric:tabular-nums; }
.call strong { color:#84b7ff; }
.call.quiet strong { color:#f4c16e; }
.call small { flex-basis:100%; font-size:12px; line-height:1.6; }
code { color:#a4b7d0; user-select:all; }
ol { padding:13px 0 0; list-style:none; margin:13px 0 0; border-top:1px solid #243449; color:#98adc7; font-size:13px; }
li[aria-current] { color:var(--tone); font-weight:bold; text-decoration:underline; text-underline-offset:4px; }
li:not(:last-child)::after { content:'›'; margin-left:12px; color:#68809e; }
@media(max-width:600px) { time { width:100%; margin-left:0; } .info { display:grid; } }
</style>
