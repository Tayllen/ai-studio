import { taskId } from './jobFailure'

export const modelWaitNames = { quota_waiting: '等待额度重置', rate_waiting: '等待限流解除' }
export const modelWaitStates = Object.keys(modelWaitNames)
export function isModelWait(status: unknown): status is keyof typeof modelWaitNames {
  return status === 'quota_waiting' || status === 'rate_waiting'
}
export function isIdleWait(status: unknown) {
  return status === 'stage_waiting' || isModelWait(status)
}

// UTC seconds only, through 9999-12-31T23:59:59Z. Never coerce strings,
// fractions, booleans or millisecond timestamps into scheduled attempts.
export function unixSecond(value: unknown) {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 && value <= 253402300799 ? value : null
}

const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
export function modelWait(job: unknown) {
  if (!record(job) || !isModelWait(job.status)) return null
  const reason = job.status === 'quota_waiting' ? 'quota' : 'rate'
  const result = record(job.result) ? job.result : null
  const raw = result && (result.status == null || result.status === job.status) ? result.wait : null
  const wait = record(raw) && raw.reason === reason ? raw : null
  const provider = wait?.provider === 'codex' ? 'Codex' : wait?.provider === 'openrouter' ? 'OpenRouter' : '未知'
  const auto = job.auto_resume === true ? true : job.auto_resume === false || job.auto_resume === undefined ? false : null
  return {
    label: modelWaitNames[job.status], provider, task: taskId(wait?.task_id),
    reference: reason === 'quota' ? '预计额度重置' : '建议重试时间', retryAt: unixSecond(wait?.retry_at),
    // A provider's estimate is never an authorization or a scheduled attempt.
    auto, resumeAt: auto === true ? unixSecond(job.resume_at) : null
  }
}

export function countdown(seconds: number) {
  const days = Math.floor(seconds / 86400)
  const parts = [Math.floor(seconds / 3600) % 24, Math.floor(seconds / 60) % 60, seconds % 60]
  return (days ? `${days} 天 ` : '') + parts.map(part => String(part).padStart(2, '0')).join(':')
}
