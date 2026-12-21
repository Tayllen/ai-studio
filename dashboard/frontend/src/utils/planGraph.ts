import { planningFailure, stageName, type MonitorJob } from '../services/monitorProjects'
import type { DesignStage, PlanSummary } from '../services/planSummary'
import type { Task } from './workflow'
import { isIdleWait } from './modelWait'

export interface PhaseNode {
  id: string
  role: 'manager' | 'designer'
  status: string
  label: string
  note: string
}

const design: Record<DesignStage, [string, string]> = {
  pending: ['待审批', '方案审批通过后生成原型'],
  design_queued: ['设计排队中', '等待生成或修改原型'],
  designing: ['设计中', '正在生成或修改原型'],
  awaiting_design: ['待确认原型', '请在设计中心确认或提出修改意见'],
  completed: ['已完成', '原型已确认'],
  failed: ['设计失败', '请在开发任务中查看失败原因'],
  cancelled: ['已取消', '原型审核已取消'],
  interrupted: ['已中断', '原型审核已中断'],
  cancel_requested: ['正在取消', '等待当前设计操作结束']
}

// Stage cards are annotations, not executable tasks: never include them in
// dependency edges, task counts, attempt totals or LangGraph progress.
export function phaseNodes(job: MonitorJob | undefined, summary: PlanSummary | null): PhaseNode[] {
  if (!job) return []
  const saved = job.has_plan === true
  const early = ['queued', 'planning'].includes(job.status) || (!job.project_id &&
    ['failed', 'interrupted', 'cancelled', 'cancel_requested'].includes(job.status))
  if (!saved && !early) return []
  const nodes: PhaseNode[] = [{
    id: `stage:manager:${job.id}`, role: 'manager',
    status: saved ? 'completed' : job.status,
    label: saved ? '已完成' : stageName(job),
    note: saved ? '开发计划已保存' : job.status === 'queued' ? '等待开始规划'
      : job.status === 'planning' ? '暂无调用数据' : planningFailure(job) || '查看任务阶段详情'
  }]
  if (summary?.design_stage) {
    const status = summary.design_stage
    const [label, note] = design[status]
    nodes.push({ id: `stage:designer:${job.id}`, role: 'designer', status, label, note })
  }
  return nodes
}

export function workspaceTasks(tasks: Task[], samples: Task[]): Task[] {
  const timings = new Map(samples.map(sample => [sample.id, sample]))
  const ids = new Set<string>()
  return tasks.map(task => {
    if (typeof task?.id !== 'string' || !task.id || ids.has(task.id) || typeof task.role !== 'string' ||
        typeof task.title !== 'string' || typeof task.status !== 'string' ||
        !Array.isArray(task.dependencies) || !task.dependencies.every(dep => typeof dep === 'string')) {
      throw new Error('Invalid task snapshot')
    }
    ids.add(task.id)
    const sample = timings.get(task.id)
    // The lifecycle endpoint can lag a retry. It supplies timings and issues,
    // never structural task data, dependencies or execution state.
    const same = sample && sample.status === task.status && sample.attempts === task.attempts
    return { ...task, source: 'workspace', elapsed_ms: same ? sample.elapsed_ms : undefined,
      wait_ms: same ? sample.wait_ms : undefined, issue: same ? sample.issue : undefined }
  })
}

export function mergedTasks(status: string | undefined, summary: PlanSummary | null, live: Task[] | null, attached: boolean): Task[] {
  const beforeDevelopment = status === 'awaiting_approval' || (['awaiting_start', 'approved'].includes(status ?? '') && !attached) ||
    (summary?.design_stage != null && summary.design_stage !== 'completed')
  const remaining = new Map((live || []).map(task => [task.id, task]))
  const result: Task[] = []
  for (const task of summary?.tasks || []) {
    const recorded = remaining.get(task.id)
    remaining.delete(task.id)
    if (recorded) {
      result.push({ ...recorded, deliverables: task.deliverables })
    } else {
      // A missing workspace record during development is not proof of zero work.
      result.push({ ...task, source: 'plan', status: beforeDevelopment ? 'planned' : 'unknown' })
    }
  }
  result.push(...remaining.values())
  if (!status) return result
  const inactive = ['failed', 'interrupted', 'cancelled', 'completed'].includes(status)
  if (!inactive && !isIdleWait(status) && !['awaiting_start', 'approved', 'paused', 'pause_requested', 'cancel_requested'].includes(status)) return result
  return result.map(task => task.status === 'running'
    ? { ...task, status: inactive ? 'stopped' : status, elapsed_ms: undefined, wait_ms: undefined }
    : task)
}
