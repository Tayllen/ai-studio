import { taskId } from './jobFailure'
import { roleNames } from './workflow'

type Row = Record<string, unknown>
const object = (value: unknown): value is Row => !!value && typeof value === 'object' && !Array.isArray(value)
const count = (v: unknown) => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0 && v <= 1_000_000 ? v : null
const issueLimit = 24
const caseLimit = 256
const idLimit = 24

// Only the documented public fields belong in the panel. Do not stringify
// arbitrary diagnostics, internal paths or instructions embedded in an issue.
const sensitive = /(?:\b(?:bearer\s+|sk-[\w-]{8}|gh[pousr]_\w+|eyJ[\w-]+\.|javascript:|file:)|-----BEGIN |(?:authorization|cookie|password|passwd|api[ _-]?key|secret|token|密钥|密码)\s*[:：=])/i
function text(value: unknown, limit: number, diagnostic = false) {
  if (typeof value !== 'string' || value.length > 8192) return ''
  const s = value.replace(/[\r\n\t ]+/g, ' ').trim()
  if (!s || /[\p{Cc}\p{Cf}\\]|<\s*[!/\p{L}]|:\/\/|\.\.\/|(?:^|[^\w-])\/(?!api\/)(?=\S)/u.test(s.replace(/(?<=\p{Script=Han})\/(?=\p{Script=Han})/gu, '、')) || sensitive.test(s)) return ''
  if (diagnostic && !/\p{Script=Han}/u.test(s)) return ''
  return s.length <= limit ? s : Array.from(s).slice(0, limit).join('') + '…'
}
function identifier(v: unknown) {
  const id = taskId(v)
  return id && !sensitive.test(id) ? id : ''
}
function identifiers(values: unknown) {
  if (!Array.isArray(values)) return ''
  const ids = values.slice(0, idLimit).map(identifier).filter(Boolean)
  return ids.length ? ids.join('、') + (values.length > idLimit ? '…' : '') : ''
}
function testFile(v: unknown) {
  if (typeof v !== 'string' || !v || v.length > 300 || sensitive.test(v)) return ''
  return v.split('/').every(p => /^[\p{L}\p{N}_@+-][\p{L}\p{N}._@+()\[\] -]{0,254}$/u.test(p) && p === p.trim()) ? v : ''
}
function testMethod(v: unknown) {
  return typeof v === 'string' && /^[\p{L}\p{N}_:. -]{1,128}$/u.test(v) && !sensitive.test(v) ? v.trim() : ''
}

function reviewOf(job: unknown) {
  if (!object(job)) return null
  const acceptance = object(job.plan) && object(job.plan.acceptance) ? job.plan.acceptance : null
  // Two unsuccessful planning attempts leave no plan. Prefer the plan's
  // snapshot whenever present; never merge counters from different reviews.
  const strict = object(job.plan) && Object.hasOwn(job.plan, 'acceptance_policy')
  const raw = acceptance?.review ?? (!strict && object(job.result) ? job.result.review : null)
  if (raw == null && !strict) return null // legacy job
  const r = object(raw) && raw.version === 1 ? raw : null
  const requirements = count(r?.requirements), mapped = count(r?.mapped)
  const cases = count(r?.cases), browsers = count(r?.browsers)
  const service = typeof r?.service === 'boolean' ? r.service : null
  const attempts = r?.attempts === 1 || r?.attempts === 2 ? r.attempts : null
  const issues = Array.isArray(r?.issues) ? r.issues : null
  const draft = object(job.plan) && object(job.plan.acceptance_plan) ? job.plan.acceptance_plan : null
  const validSnapshot = !strict || (object(job.plan) && job.plan.acceptance_policy === 'source-v1' &&
    draft?.case_count === cases && Array.isArray(draft?.cases) && draft.cases.length === cases)
  const complete = validSnapshot && attempts !== null && requirements !== null && requirements > 0 &&
    mapped === requirements && cases !== null && cases >= 2 && cases <= caseLimit &&
    browsers !== null && browsers <= cases && service !== null && issues?.length === 0
  const state = r?.status === 'blocked' ? 'blocked' : r?.status === 'ready' && complete ? 'ready' : 'unknown'
  const sources = (Array.isArray(r?.sources) ? r.sources.slice(0, 512) : []).flatMap((item: unknown) => {
    if (!object(item)) return []
    const id = identifier(item.id), line = count(item.line), part = count(item.part)
    return id && line && part ? [`${id} · 第 ${line} 行第 ${part} 段`] : []
  })
  return { state, attempts, requirements, mapped, cases, service, browsers, issues, sources }
}

export function blocksApproval(job: unknown) {
  const review = reviewOf(job)
  return review !== null && review.state !== 'ready'
}

const kinds = new Map([
  ['source', '实现代码'], ['test', '测试用例'], ['planning', '规划方案'],
  ['environment', '验收环境'], ['evidence', '验收证据'], ['manual', '人工核对']
])
const roles = new Map(Object.entries({ ...roleNames, reviewer: '审查员', operator: '运维人员', manual: '人工处理' }))
function routingOf(value: unknown) {
  if (!object(value)) return null
  // The delivery pipeline also emits a no-op marker on successful reuse.
  if (value.kind === 'manual' && value.role === 'manual' && value.reason === '验收已通过，无需修复。') return null
  const kind = typeof value.kind === 'string' && kinds.get(value.kind)
  const role = typeof value.role === 'string' && roles.get(value.role)
  if (!kind || !role) return { kind: '待核对', role: '处理人待确认', mode: '方式待确认', reason: '请核对处理建议。', task: '', cases: '' }
  return { kind, role, task: identifier(value.task_id), cases: identifiers(value.case_ids),
    reason: text(value.reason, 240, true) || '未提供可安全显示的原因，请核对验收记录。',
    mode: value.automatic === true ? '可自动处理' : value.automatic === false ? '需人工介入' : '方式待确认' }
}

export function planAcceptance(job: unknown) {
  if (!object(job)) return null
  const review = reviewOf(job)
  const plan = object(job.plan) && object(job.plan.acceptance_plan) ? job.plan.acceptance_plan : null
  const cases = Array.isArray(plan?.cases) ? plan.cases : []
  const routing = routingOf(object(job.result) ? job.result.routing : null)
  if (!review && !routing && !cases.length) return null
  const issues = review?.issues ?? []
  return {
    review: review && { ...review, issues: issues.slice(0, issueLimit).map((item: unknown) => {
      const issue = object(item) ? item : {}
      return { message: text(issue.message, 240, true) || '问题说明不可用，请核对规划记录。',
        requirements: identifiers(issue.requirements), tasks: identifiers(issue.tasks), cases: identifiers(issue.cases) }
    }), omitted: Math.max(0, issues.length - issueLimit) },
    routing,
    cases: cases.slice(0, caseLimit).map((item: unknown) => {
      const row = object(item) ? item : {}
      return { id: identifier(row.id), name: text(row.name, 100), requirements: identifiers(row.requirements),
        action: text(row.action, 480), developers: identifiers(row.development_tasks), testers: identifiers(row.test_tasks),
        file: testFile(row.test_file), method: testMethod(row.test_method), expected: text(row.expected, 320) }
    }),
    omitted: Math.max(0, cases.length - caseLimit)
  }
}
export type PlanAcceptanceView = NonNullable<ReturnType<typeof planAcceptance>>

// These fields already have a bounded presentation. Do not leak their raw
// versions a second time in the legacy plan/result <pre>, or mutate the job.
export function detailJson(value: unknown, kind: 'plan' | 'result') {
  if (!object(value)) return JSON.stringify(value, null, 2)
  const copy = { ...value }
  if (kind === 'result') {
    delete copy.review
    delete copy.routing
    delete copy.stages
    delete copy.wait
  } else {
    for (const [key, field] of [['acceptance', 'review'], ['acceptance_plan', 'cases']] as const) {
      const data = copy[key]
      if (!object(data) || !Object.hasOwn(data, field)) continue
      const rest = { ...data }
      delete rest[field]
      if (Object.keys(rest).length) copy[key] = rest
      else delete copy[key]
    }
  }
  return JSON.stringify(copy, null, 2)
}
