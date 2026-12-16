import { computed, onMounted, onUnmounted, ref, shallowRef } from 'vue'
import { api } from './api'

export interface MonitorJob {
  id: string
  title: string
  status: string
  project_id: string | null
  created_at: string
  updated_at: string
  failure_kind?: string | null
  has_plan?: boolean
  planning_call?: {
    provider: 'codex'
    model: string
    elapsed_s: number
    timeout_s: number
    last_event_age_s: number | null
    phase: 'starting' | 'started' | 'activity' | 'waiting' | 'finishing'
    events: number
  }
}

interface Workspace {
  id: string
  status?: string
  total?: number
  completed?: number
  running?: number
  pending?: number
  blocked?: number
  failed?: number
  progress?: number
  agents: Record<string, unknown>
}

export interface MonitorProject extends Workspace {
  label: string
  ready: boolean
  job?: MonitorJob
}

const stages: Record<string, string> = {
  queued: '排队中', planning: '规划中', awaiting_approval: '待审批',
  design_queued: '设计排队中', designing: '设计中', awaiting_design: '待确认原型',
  approved: '等待开发', developing: '开发中', building: '构建中', testing: '测试中',
  verifying: '验收中', repairing: '修复中', delivering: '交付中', completed: '已完成',
  pause_requested: '正在暂停', paused: '已暂停', cancel_requested: '正在取消',
  cancelled: '已取消', failed: '失败', interrupted: '已中断'
}

export function stageName(job: MonitorJob) {
  if (job.status === 'failed' && job.has_plan === false && !job.project_id) return '规划失败'
  return stages[job.status] || job.status
}

export function planningFailure(job: MonitorJob) {
  if (job.status !== 'failed') return ''
  switch (job.failure_kind) {
    case 'timeout': return '模型请求超时'
    case 'planning_deadline': return '本地规划时限已到'
    case 'planning_output_limit': return '规划输出超过安全上限'
    default: return '请在开发任务中查看失败原因'
  }
}

// Keep only monitor fields, even when the submission response also contains
// the private requirement. A call is a snapshot, not a local running timer.
function summary(job: MonitorJob): MonitorJob {
  const { id, title, status, project_id, created_at, updated_at, failure_kind, has_plan } = job
  if (!id || typeof id !== 'string' || typeof status !== 'string' || typeof title !== 'string') {
    throw new Error('Invalid job summary')
  }
  const row: MonitorJob = { id, title, status, project_id, created_at, updated_at, failure_kind, has_plan }
  const call = job.planning_call
  if (status !== 'planning' || !call) return row
  const { provider, model, elapsed_s, timeout_s, last_event_age_s, phase, events } = call
  if (provider === 'codex' && typeof model === 'string' && model.trim() &&
      Number.isFinite(elapsed_s) && elapsed_s >= 0 && Number.isFinite(timeout_s) && timeout_s > 0 &&
      (last_event_age_s === null || (Number.isFinite(last_event_age_s) && last_event_age_s >= 0)) &&
      ['starting', 'started', 'activity', 'waiting', 'finishing'].includes(phase) &&
      Number.isSafeInteger(events) && events >= 0) {
    row.planning_call = { provider, model, elapsed_s, timeout_s, last_event_age_s, phase, events }
  }
  return row
}

// Dashboard workspaces use their original Job ID. Never infer a binding from
// a title, nor use an unrelated project_id as a directory to fetch.
export function mergeProjects(jobs: MonitorJob[], folders: Workspace[]): MonitorProject[] {
  const byId = new Map(folders.map(row => [row.id, row]))
  const rows = new Map<string, MonitorProject>()
  for (const job of jobs) {
    if (rows.has(job.id)) continue
    const folder = job.project_id === job.id ? byId.get(job.id) : undefined
    rows.set(job.id, {
      ...folder, id: job.id, job, ready: !!folder, agents: folder?.agents ?? {},
      label: `${job.title} · ${stageName(job)} · ${job.id}`
    })
  }
  for (const folder of folders) {
    if (!rows.has(folder.id)) rows.set(folder.id, { ...folder, ready: true, label: folder.id })
  }
  return [...rows.values()]
}

// These views are mounted alternately. Share only monitor summaries and
// the user's selection in this tab, never a requirement, plan or control key.
const selected = ref('')
const jobs = shallowRef<MonitorJob[]>([])
const folders = shallowRef<Workspace[]>([])
const projects = computed(() => mergeProjects(jobs.value, folders.value))
const project = computed(() => projects.value.find(row => row.id === selected.value))
const channelName = 'ai-studio:job-created'
let revision = 0

function listen() {
  try { return new BroadcastChannel(channelName) } catch { return null }
}

export function rememberSubmitted(job: MonitorJob) {
  const row = summary(job)
  revision++
  jobs.value = [row, ...jobs.value.filter(j => j.id !== row.id)]
  if (!selected.value) selected.value = row.id
  // Other tabs re-read their own authenticated origin. No job data is broadcast.
  const channel = listen()
  channel?.postMessage('refresh')
  channel?.close()
}

export function useMonitorProjects() {
  const jobError = ref('')
  const folderError = ref('')
  const monitorError = computed(() => [jobError.value, folderError.value].filter(Boolean).join(' '))
  let stopped = false, pending = false, again = false, jobsChecked = false, foldersChecked = false
  let jobTimer: ReturnType<typeof setTimeout>, folderTimer: ReturnType<typeof setTimeout>
  let channel: BroadcastChannel | null = null

  function reconcile() {
    // A slow or failed source must not switch away from a still-selected row.
    if (!selected.value || (jobsChecked && foldersChecked && !project.value && !monitorError.value)) {
      selected.value = projects.value[0]?.id || ''
    }
  }

  async function refreshJobs() {
    if (stopped) return
    if (pending) { again = true; return }
    pending = true
    clearTimeout(jobTimer)
    const before = revision
    try {
      const data = await api<{ jobs: MonitorJob[] }>('/api/jobs?monitor=true')
      if (stopped || before !== revision) return
      if (!Array.isArray(data.jobs)) throw new Error('jobs')
      jobs.value = data.jobs.map(summary)
      jobError.value = ''
    } catch {
      if (!stopped && before === revision) {
        jobError.value = '任务状态暂时无法更新，保留上次记录。'
        // A retained job summary is not evidence of a still-active model call.
        jobs.value = jobs.value.map(row => {
          if (!row.planning_call) return row
          const retained = { ...row }
          delete retained.planning_call
          return retained
        })
      }
    } finally {
      pending = false
      if (!stopped) {
        jobsChecked = true
        reconcile()
        jobTimer = setTimeout(refreshJobs, again || before !== revision ? 0 : 2000)
        again = false
      }
    }
  }

  // Workspace scans can involve many SQLite files. They must never delay new
  // Job IDs or block status updates while planning/approving a project.
  async function refreshFolders() {
    try {
      const data = await api<{ projects: Workspace[]; unavailable?: string[] }>('/api/projects')
      if (stopped) return
      if (!Array.isArray(data.projects) || data.projects.some(p => !p || typeof p.id !== 'string' || !p.id)) {
        throw new Error('projects')
      }
      folders.value = data.projects
      folderError.value = data.unavailable?.length ? '部分项目的任务图暂时无法读取。' : ''
    } catch {
      if (!stopped) folderError.value = '项目列表暂时无法更新，保留上次记录。'
    } finally {
      if (!stopped) {
        foldersChecked = true
        if (jobsChecked) reconcile()
        folderTimer = setTimeout(refreshFolders, 3000)
      }
    }
  }

  onMounted(() => {
    channel = listen()
    if (channel) channel.onmessage = e => { if (e.data === 'refresh') void refreshJobs() }
    void refreshJobs()
    void refreshFolders()
  })
  onUnmounted(() => {
    stopped = true
    clearTimeout(jobTimer)
    clearTimeout(folderTimer)
    channel?.close()
  })
  return { projects, selected, project, monitorError }
}
