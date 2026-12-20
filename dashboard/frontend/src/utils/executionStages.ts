import { taskId } from './jobFailure'

const groupNames = new Map([
  ['base', '基础开发'], ['mini_program', '小程序'], ['app', 'App 应用'], ['integration', '集成联调']
])
const environments = new Map([
  ['native', '原生应用'], ['device', '设备集成测试'], ['mini_program', '微信小程序']
])
const checks = new Map([
  ['passed', '通过'], ['failed', '未通过'], ['environment_unavailable', '环境未就绪'],
  ['verification_incomplete', '验证证据不足'], ['not_run', '未执行']
])
const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const count = (v: unknown) => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0 && v <= 1_000_000 ? v : null

// Plans have at most 100 tasks. Never infer completion from list lengths,
// duplicate IDs or statuses belonging to another group.
function ids(value: unknown, members?: Set<string>) {
  if (!Array.isArray(value) || value.length > 100) return null
  const result = new Set<string>()
  for (const item of value) {
    const id = taskId(item)
    if (!id || result.has(id) || (members && !members.has(id))) return null
    result.add(id)
  }
  return result
}

function group(value: unknown, actual: boolean) {
  if (!record(value) || typeof value.id !== 'string') return null
  const name = groupNames.get(value.id)
  const tasks = ids(value.tasks)
  if (!name || !tasks?.size) return null
  const done = actual ? ids(value.done, tasks) : null
  const waiting = ids(value.waiting, tasks)
  const conflict = done && waiting && [...done].some(id => waiting.has(id))
  return {
    id: value.id, name,
    done: conflict ? null : done?.size ?? null,
    waiting: conflict ? null : waiting?.size ?? null,
    tasks: [...tasks].map(id => ({ id, done: !conflict && done?.has(id), waiting: !conflict && waiting?.has(id) }))
  }
}

function stageCheck(value: unknown, incomplete: boolean) {
  if (value == null) return null
  const data = record(value) ? value : {}
  const builds = count(data.builds), tests = count(data.tests)
  const label = typeof data.status === 'string' && checks.get(data.status)
  const valid = label && builds !== null && tests !== null
    && (data.status !== 'passed' || (!incomplete && builds > 0 && tests > 0))
  return { label: valid ? label : '记录待核对', builds, tests }
}

export function executionStages(job: unknown) {
  if (!record(job)) return null
  const waiting = job.status === 'stage_waiting'
  const result = record(job.result) ? job.result.stages : null
  // A preview is a projection, not a fallback for missing values in a run.
  const actual = result != null
  const raw = actual ? result : job.stage_preview
  if (raw == null && !waiting) return null
  const data = record(raw) ? raw : {}
  const rows = Array.isArray(data.groups) ? data.groups : []
  const groups: NonNullable<ReturnType<typeof group>>[] = []
  const seen = new Set<string>()
  let incomplete = !rows.length || rows.length > groupNames.size
  for (const item of rows.slice(0, groupNames.size)) {
    const row = group(item, actual)
    if (!row || groups.some(g => g.id === row.id) || seen.size + row.tasks.length > 100 ||
        row.tasks.some(task => seen.has(task.id))) {
      incomplete = true
      continue
    }
    for (const task of row.tasks) seen.add(task.id)
    if (row.waiting === null || (actual && row.done === null)) incomplete = true
    groups.push(row)
  }
  if (!groups.length && !waiting) return null
  const blockers = new Set<string>()
  if (!Array.isArray(data.blockers) || data.blockers.length > 16) incomplete = true
  if (Array.isArray(data.blockers)) {
    for (const key of data.blockers.slice(0, 16)) {
      const label = typeof key === 'string' && environments.get(key)
      if (label) blockers.add(label)
      else incomplete = true
    }
  }
  const check = actual && groups.length ? stageCheck(data.check, incomplete) : null
  return { actual: actual && groups.length > 0, waiting, preview: !actual && groups.length > 0,
    groups, blockers: [...blockers], check, incomplete }
}

export type ExecutionStagesView = NonNullable<ReturnType<typeof executionStages>>
