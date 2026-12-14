export const integrityLabels = {
  unchecked: '待校验', invalid: '清单无效', missing: '交付缺失',
  verified: '校验通过', modified: '内容已变更'
} as const

export interface Release {
  project_id: string
  project_name: string
  job_id: string | null
  release_id: string
  created_at: string | null
  total_files: number | null
  total_bytes: number | null
  integrity: keyof typeof integrityLabels
  legacy: boolean
  build_passed: boolean | null
  tests_passed: boolean | null
  quality_status: string | null
  test_count: number | null
  repair_attempts: number | null
}

export interface Catalog {
  summary: {
    projects: number
    releases: number
    files: number
    attempts: number
    succeeded: number
    success_rate: number | null
    unavailable: number
    truncated: boolean
  }
  releases: Release[]
}

interface ReportModule {
  language: string
  status: string
  duration_ms: number | null
  test_count: number | null
}

export interface Delivery extends Release {
  delivery_path: string
  source_sha256: string | null
  manifest_sha256: string | null
  models: string[]
  thread_id: string | null
  duration_ms: number | null
  pipeline_ms: number | null
  build: ReportModule[]
  tests: ReportModule[]
  repairs: { attempt: number; status: string }[]
  files: { path: string; bytes: number; sha256: string }[]
  issues: string[]
}

export function releaseURL(row: Release) {
  return `/api/deliveries/${encodeURIComponent(row.project_id)}/${encodeURIComponent(row.release_id)}`
}

export function sameRelease(a: Release, b: Release | null) {
  return b !== null && a.project_id === b.project_id && a.release_id === b.release_id
}

export class DeliveryError extends Error {
  status: number
  constructor(message: string, status = 0) {
    super(message)
    this.status = status
  }
}

// Only a single, explicitly authorized POST receives a key. Never follow a
// redirect carrying the custom header, and never display an echoed credential.
export async function request(url: string, signal: AbortSignal, auth?: { key: string; path: string | undefined }) {
  const init: RequestInit = {
    method: 'GET', credentials: 'omit', redirect: 'error', cache: 'no-store',
    signal: AbortSignal.any([signal, AbortSignal.timeout(60000)])
  }
  if (auth) {
    init.method = 'POST'
    const headers: Record<string, string> = { 'X-AI-Studio-Key': auth.key }
    if (auth.path !== undefined) {
      headers['Content-Type'] = 'application/json'
      init.body = JSON.stringify({ path: auth.path })
    }
    init.headers = headers
  }
  const response = await fetch(url, init)
  if (!response.ok) {
    const data = await response.json().catch(() => null)
    const reason = typeof data?.detail === 'string' ? data.detail.trim() : ''
    throw new DeliveryError(reason && !(auth && reason.includes(auth.key))
      ? reason : `请求失败（HTTP ${response.status}）`, response.status)
  }
  return response
}

export function downloadZip(blob: Blob, release: Release) {
  if (!blob.size || blob.type.split(';')[0] !== 'application/zip') {
    throw new DeliveryError('未收到有效的 ZIP 文件。')
  }
  const name = `${release.project_id}-${release.release_id}`.replace(/[^a-zA-Z0-9._-]/g, '_').slice(0, 190)
  const link = document.createElement('a')
  const url = URL.createObjectURL(blob)
  try {
    link.href = url
    link.download = `delivery-${name}.zip`
    document.body.appendChild(link)
    link.click()
  } finally {
    link.remove()
    setTimeout(() => URL.revokeObjectURL(url), 0)
  }
}

export function size(bytes: number | null) {
  if (bytes == null || !Number.isFinite(bytes) || bytes < 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  const index = Math.min(4, Math.floor(Math.log2(bytes) / 10))
  return `${+(bytes / 1024 ** index).toFixed(2)} ${['B', 'KiB', 'MiB', 'GiB', 'TiB'][index]}`
}

export function duration(ms: number | null) {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return '—'
  if (ms < 1000) return `${ms} ms`
  if (ms < 60000) return `${+(ms / 1000).toFixed(2)} 秒`
  const seconds = Math.floor(ms / 1000)
  const hours = Math.floor(seconds / 3600)
  return `${hours ? hours + ' 时 ' : ''}${Math.floor(seconds / 60) % 60} 分 ${seconds % 60} 秒`
}

const dateFormat = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false
})
export function created(value: string | null) {
  const stamp = value ? Date.parse(value.replace(/^(\d{4}-\d{2}-\d{2}) /, '$1T')) : NaN
  return Number.isFinite(stamp) ? dateFormat.format(stamp) : '—'
}
