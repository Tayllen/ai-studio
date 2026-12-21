import { computed, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue'
import { api } from './api'
import { isIdleWait, isModelWait, modelWaitNames, unixSecond } from '../utils/modelWait'

export interface MonitorJob {
  id: string
  title: string
  status: string
  project_id: string | null
  created_at: string
  updated_at: string
  failure_kind?: string | null
  has_plan?: boolean
  auto_resume?: boolean
  resume_at?: number | null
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
  agents: Record<string, { progress?: number; completed?: number; total?: number; current_tasks?: string[] }>
}

export interface MonitorProject extends Workspace {
  label: string
  ready: boolean
  job?: MonitorJob
}

const stages: Record<string, string> = {
  ...modelWaitNames,
  queued: '排队中', planning: '规划中', awaiting_approval: '待审批',
  design_queued: '设计排队中', designing: '设计中', awaiting_design: '待确认原型',
  awaiting_start: '待启动开发', approved: '等待开发', developing: '开发中', building: '构建中', testing: '测试中',
  verifying: '验收中', repairing: '修复中', delivering: '交付中', completed: '已完成',
  pause_requested: '正在暂停', paused: '已暂停', stage_waiting: '等待阶段环境', cancel_requested: '正在取消',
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
  if (isModelWait(status) && typeof job.auto_resume === 'boolean') {
    row.auto_resume = job.auto_resume
    row.resume_at = job.auto_resume ? unixSecond(job.resume_at) : null
  }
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
      // The last workspace scan may still have running rows at a stage boundary.
      ...(folder && isIdleWait(job.status) ? {
        running: 0, status: folder.status === 'running' ? job.status : folder.status
      } : {}),
      label: `${job.title} · ${stageName(job)} · ${job.id}`
    })
  }
  for (const folder of folders) {
    if (!rows.has(folder.id)) rows.set(folder.id, { ...folder, ready: true, label: folder.id })
  }
  return [...rows.values()]
}

// One monitor owned by App. Share only sanitized summaries. A selection can
// predate its workspace, report or release; never look up a project by title.
const storageKey = 'ai-studio:current-project'
const jobError = ref('')
const folderError = ref('')
const monitorError = computed(() => [jobError.value, folderError.value].filter(Boolean).join(' '))
const ready = ref(false)
const selected = ref('')
const jobs = shallowRef<MonitorJob[]>([])
const folders = shallowRef<Workspace[]>([])
const projects = computed(() => mergeProjects(jobs.value, folders.value))
const project = computed(() => projects.value.find(row => row.id === selected.value))
const channelName = 'ai-studio:job-created'
let revision = 0
let submitted = ''

function restored() {
  try { return sessionStorage.getItem(storageKey) ?? '' } catch { return '' }
}

export function useMonitorProjects() {
  return { projects, selected, project, monitorError, ready }
}

function listen() {
  try { return new BroadcastChannel(channelName) } catch { return null }
}

export function rememberSubmitted(job: MonitorJob) {
  const row = summary(job)
  revision++
  jobs.value = [row, ...jobs.value.filter(j => j.id !== row.id)]
  submitted = row.id
  selected.value = row.id
  // Other tabs re-read their own authenticated origin. No job data is broadcast.
  const channel = listen()
  channel?.postMessage('refresh')
  channel?.close()
}

export function startProjectMonitor() {
  const restoreId = restored()
  watch(selected, id => {
    try {
      if (id) sessionStorage.setItem(storageKey, id)
      else sessionStorage.removeItem(storageKey)
    } catch { /* Storage disabled: in-memory selection still works. */ }
  }, { flush: 'sync' })
  let stopped = false, pending = false, again = false, jobsChecked = false, foldersChecked = false
  let initialNotice = false
  let jobTimer: ReturnType<typeof setTimeout>, folderTimer: ReturnType<typeof setTimeout>
  let channel: BroadcastChannel | null = null

  function reconcile() {
    // A slow or failed source must not switch away from a still-selected row.
    if (!jobsChecked) return
    if (foldersChecked) ready.value = true
    if (selected.value && (project.value || monitorError.value || !ready.value)) return
    if (!selected.value && restoreId && projects.value.some(row => row.id === restoreId)) {
      selected.value = restoreId
    } else if (!selected.value && restoreId && monitorError.value) {
      return // A missing source is not evidence that the saved project disappeared.
    } else if (ready.value || (!restoreId && jobs.value.length)) {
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
      const rows = data.jobs.map(summary)
      // Server orders by creation, not activity. Switching is edge-triggered:
      // do not undo a manual selection on the next poll or notification.
      const head = rows[0]
      const previous = jobs.value[0]
      // A failed/discarded first read is not an empty baseline. A genuine
      // creation notice arriving during that read must still win over restore.
      const created = head && !jobs.value.some(j => j.id === head.id) &&
        (jobsChecked ? !previous || head.created_at >= previous.created_at : initialNotice)
      jobsChecked = true
      initialNotice = false
      if (submitted && rows.some(j => j.id === submitted)) submitted = ''
      const pendingRow = submitted && jobs.value.find(j => j.id === submitted)
      jobs.value = pendingRow ? [pendingRow, ...rows] : rows
      if (created && !pendingRow) selected.value = head.id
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
    if (channel) channel.onmessage = e => {
      if (e.data !== 'refresh') return
      if (!jobsChecked) initialNotice = true
      revision++ // discard any response begun before submission
      void refreshJobs()
    }
    void refreshJobs()
    void refreshFolders()
  })
  onUnmounted(() => {
    stopped = true
    clearTimeout(jobTimer)
    clearTimeout(folderTimer)
    channel?.close()
  })
  return useMonitorProjects()
}
