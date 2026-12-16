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

const confirmations = {
  preview: '加载此版本的交互原型。',
  approve: '确认后将开始开发。请核对版本和页面，未提交的改稿意见不会应用。',
  revise: '提交改稿会再次调用模型。新版本须重新确认后才会开始开发。',
  snapshot: '按所选首屏和设备宽度生成 PNG 效果图。'
}
const titles = { preview: '授权预览', approve: '确认设计并开始开发', revise: '确认提交改稿', snapshot: '导出效果图 PNG' }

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

// A prompt authorizes one POST only. Neither navigation nor polling can supply a key.
export async function designPost(job: DesignJob, revision: Revision, action: Action,
  body: Record<string, string | number>, signal: AbortSignal) {
  let key: string
  try {
    const input = await ElMessageBox.prompt(
      `${job.title} · V${revision.version}。${confirmations[action]}请输入 AI Studio 操作密钥。`,
      titles[action], {
        inputType: 'password', inputValue: '', confirmButtonText: '确认', cancelButtonText: '取消',
        inputValidator: (v: string) => !!v?.trim() || '请输入操作密钥'
      })
    key = input.value.trim()
  } catch {
    return null
  }
  if (!key || signal.aborted) return null
  const response = await fetch(`/api/designs/${encodeURIComponent(job.id)}/${action}`, {
    method: 'POST', credentials: 'omit', cache: 'no-store', redirect: 'error',
    headers: { 'Content-Type': 'application/json', 'X-AI-Studio-Key': key },
    body: JSON.stringify(body), signal: AbortSignal.any([signal, AbortSignal.timeout(60000)])
  })
  if (!response.ok) {
    const status = response.status
    if (status === 503 && action === 'snapshot') throw new DesignError('服务器暂无可用浏览器，无法导出 PNG。可先下载 HTML 原型。', status)
    if (status === 401 || status === 403) throw new DesignError('操作密钥无效或无权执行此操作。', status)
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
