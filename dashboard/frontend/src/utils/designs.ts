import { ElMessageBox } from 'element-plus'

export interface Revision { version: number; sha256: string; created_at: string }
export interface DesignJob {
  id: string
  title: string
  status: string
  updated_at: string
  approved_version: number | null
  versions: Revision[]
}
export interface Preview {
  version: number
  sha256: string
  storage?: { compressed: boolean; stored_bytes: number; expanded_bytes: number }
  html: string
  summary: string
  feedback: string
  page: string
  screens: { id: string; title: string }[]
}
export type Action = 'preview' | 'approve' | 'revise' | 'snapshot'

export const startHint = '请到「开发任务」点击「启动开发」。'
const confirmations = {
  approve: `确认后设计将只读，未提交的改稿意见不会应用。确认设计不会自动开始开发。${startHint}`,
  revise: '提交改稿会再次调用模型生成新版本。新版本需要重新预览和确认。'
}

export class DesignError extends Error {
  status: number
  constructor(message: string, status = 0) {
    super(message)
    this.status = status
  }
}

export async function listDesigns(signal: AbortSignal): Promise<DesignJob[]> {
  const response = await fetch('/api/designs', {
    method: 'GET', cache: 'no-store', credentials: 'omit', redirect: 'error',
    signal: AbortSignal.any([signal, AbortSignal.timeout(15000)])
  })
  if (!response.ok) throw new DesignError('无法读取设计任务。', response.status)
  const data = await response.json()
  const jobs: DesignJob[] = data?.jobs
  if (!Array.isArray(jobs) || new Set(jobs.map(job => job.id)).size !== jobs.length ||
    jobs.some(job => typeof job?.id !== 'string' || !job.id || !Array.isArray(job.versions) ||
      job.versions.some((v, i) => !Number.isSafeInteger(v?.version) || v.version < 0 ||
        typeof v.sha256 !== 'string' || !v.sha256 || (i > 0 && job.versions[i - 1]!.version <= v.version)))) {
    throw new DesignError('无法确认设计版本顺序。')
  }
  return jobs
}

// Only state changes require confirmation. Never attach credentials to design requests.
export async function designPost(job: DesignJob, revision: Revision, action: Action,
  body: Record<string, string | number>, signal: AbortSignal) {
  if (signal.aborted) return null
  if (action === 'approve' || action === 'revise') {
    try {
      await ElMessageBox.confirm(`${job.title} · V${revision.version}。${confirmations[action]}`,
        action === 'approve' ? '确认设计' : '确认提交改稿', {
          type: 'warning', confirmButtonText: '确认', cancelButtonText: '取消'
        })
    } catch {
      return null
    }
    // Selection or version may have changed while the dialog was open.
    if (signal.aborted) return null
  }
  const response = await fetch(`/api/designs/${encodeURIComponent(job.id)}/${action}`, {
    method: 'POST', credentials: 'omit', cache: 'no-store', redirect: 'error',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body), signal: AbortSignal.any([signal, AbortSignal.timeout(60000)])
  })
  if (!response.ok) {
    const status = response.status
    if (status === 503 && action === 'snapshot') throw new DesignError('服务器暂无可用浏览器，无法导出 PNG。可先下载 HTML 原型。', status)
    if (status === 401 || status === 403) throw new DesignError('当前请求被拒绝，请刷新任务状态后重试。', status)
    if ([404, 409, 410, 412].includes(status)) throw new DesignError('设计版本或任务状态已改变，请刷新后重新预览。', status)
    throw new DesignError(`操作未完成（HTTP ${status}），请核对内容后重试。`, status)
  }
  return response
}

export function matches(preview: Preview | null, revision: Revision | undefined) {
  return !!preview && !!revision && preview.version === revision.version && preview.sha256 === revision.sha256
}

export function checkPreview(data: Preview, revision: Revision, page?: string) {
  const size = data?.storage
  if (size !== undefined && (!size || typeof size.compressed !== 'boolean' ||
      !Number.isSafeInteger(size.stored_bytes) || size.stored_bytes < 1 || size.stored_bytes > 80 * 1024 ||
      !Number.isSafeInteger(size.expanded_bytes) || size.expanded_bytes < 1 || size.expanded_bytes > 128 * 1024 ||
      (size.compressed ? size.expanded_bytes <= 80 * 1024 : size.expanded_bytes !== size.stored_bytes))) {
    throw new DesignError('无法核对原型容量，请刷新后重新预览。', 409)
  }
  if (!matches(data, revision) || !data.html || typeof data.html !== 'string' ||
      !Array.isArray(data.screens) || !data.screens.length ||
      data.screens.some(s => typeof s?.id !== 'string' || !s.id || typeof s.title !== 'string') ||
      new Set(data.screens.map(s => s.id)).size !== data.screens.length ||
      !data.screens.some(s => s.id === data.page) || (page !== undefined && data.page !== page)) {
    throw new DesignError('预览与所选版本或页面不匹配，请刷新后重试。', 409)
  }
  return data
}

export function savePrototype(blob: Blob, jobId: string, preview: Preview, width?: number) {
  const png = width !== undefined
  if (png && (!blob.size || blob.type.split(';')[0] !== 'image/png')) throw new DesignError('未收到有效的 PNG 图片。')
  const safe = (s: string) => s.replace(/[^a-zA-Z0-9_-]/g, '_').slice(0, 72)
  const filename = `design-${safe(jobId)}-v${preview.version}-${safe(preview.page)}`
  const link = document.createElement('a')
  const url = URL.createObjectURL(blob)
  try {
    link.href = url
    link.download = filename + (png ? `-${width}.png` : '.html')
    document.body.appendChild(link)
    link.click()
  } finally {
    link.remove()
    setTimeout(() => URL.revokeObjectURL(url), 0)
  }
}
