import { ref, shallowRef, watch, type Ref } from 'vue'
import { api } from './api'
import type { MonitorJob, MonitorProject } from './monitorProjects'

const designStates = ['pending', 'design_queued', 'designing', 'awaiting_design', 'completed',
  'failed', 'cancelled', 'interrupted', 'cancel_requested'] as const
export type DesignStage = typeof designStates[number]
export interface PlanTask {
  id: string
  role: string
  title: string
  dependencies: string[]
  deliverables: string[]
}
export interface PlanSummary {
  id: string
  status: string
  updated_at: string
  design_stage: DesignStage | null
  tasks: PlanTask[]
}

function text(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0
}
function strings(value: unknown): value is string[] {
  return Array.isArray(value) && value.every(text)
}

// The jobs feed and plan view are separate reads. Never combine two revisions,
// even for the same job. A partial plan isn't evidence of unassigned roles.
export function checkedPlan(data: PlanSummary, job: MonitorJob): PlanSummary {
  if (job.has_plan !== true || data?.id !== job.id || data.status !== job.status ||
      !text(data.updated_at) || data.updated_at !== job.updated_at || !Array.isArray(data.tasks) || !data.tasks.length || data.tasks.length > 100 ||
      (data.design_stage !== null && !designStates.includes(data.design_stage))) throw new Error('Invalid plan revision')
  const { id, status, updated_at, design_stage } = data
  if ((['design_queued', 'designing', 'awaiting_design'].includes(status) && design_stage !== status) ||
      (status === 'awaiting_approval' && design_stage !== null && design_stage !== 'pending') ||
      (design_stage && design_stage !== 'completed' && (design_stage === 'pending' ? 'awaiting_approval' : design_stage) !== status)) {
    throw new Error('Inconsistent design stage')
  }
  const ids = new Set<string>()
  const tasks = data.tasks.map(({ id, role, title, dependencies, deliverables }) => {
    if (!text(id) || !/^[A-Za-z0-9_-]{1,128}$/.test(id) || ids.has(id) || !text(role) || !text(title) || !strings(dependencies) ||
        new Set(dependencies).size !== dependencies.length || !strings(deliverables) || !deliverables.length) throw new Error('Invalid task')
    ids.add(id)
    return { id, role, title, dependencies, deliverables }
  })
  const remaining = new Set(ids)
  while (remaining.size) {
    const before = remaining.size
    for (const task of tasks) {
      if (task.dependencies.every(dep => ids.has(dep) && !remaining.has(dep))) remaining.delete(task.id)
    }
    if (remaining.size === before) throw new Error('Invalid dependency graph')
  }
  return { id, status, updated_at, design_stage, tasks }
}

// View-local state only. Neither a switch to a legacy folder nor A → B → A
// can expose task titles, file names or a late error from the previous request.
export function usePlanSummary(project: Readonly<Ref<MonitorProject | undefined>>) {
  const summary = shallowRef<PlanSummary | null>(null)
  const planError = ref('')
  const planLoading = ref(false)
  const revision = () => {
    const row = project.value, job = row?.job
    return job?.has_plan === true && row?.id === job.id ? JSON.stringify([job.id, job.status, job.updated_at]) : ''
  }
  watch(revision, (key, _, onCleanup) => {
    summary.value = null
    planError.value = ''
    planLoading.value = false
    const job = project.value?.job
    if (!key || job?.has_plan !== true) return
    let disposed = false
    let retry: ReturnType<typeof setTimeout>
    const current = () => !disposed && revision() === key
    onCleanup(() => { disposed = true; clearTimeout(retry) })
    const load = async () => {
      if (!current()) return
      planLoading.value = true
      try {
        const result = await api<PlanSummary>(`/api/jobs/${encodeURIComponent(job.id)}/plan-summary`)
        if (!current()) return
        summary.value = checkedPlan(result, job)
        planError.value = ''
      } catch {
        if (!current()) return
        summary.value = null
        planError.value = '计划摘要暂时无法读取或已更新，正在重试。'
        retry = setTimeout(load, 2500)
      } finally {
        if (current()) planLoading.value = false
      }
    }
    void load()
  }, { immediate: true, flush: 'sync' })
  return { summary, planError, planLoading }
}
