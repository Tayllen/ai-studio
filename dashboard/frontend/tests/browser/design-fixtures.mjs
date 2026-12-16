import { createHash } from 'node:crypto'
import { origin, reply as dashboardReply } from './fixtures.mjs'

function documentFor(version, page) {
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>拾光书店 v${version}</title><style>
body{margin:0;padding:8%;background:#faf6eb;color:#243d33;font:18px/1.6 serif}
main{display:none}#show-home:checked ~ #home,#show-detail:checked ~ #detail{display:block}
label{cursor:pointer;color:#925223;text-decoration:underline}h1{font-size:2em}
</style></head><body>
<input hidden type="radio" name="screen" id="show-home"${page === 'home' ? ' checked' : ''}>
<input hidden type="radio" name="screen" id="show-detail"${page === 'detail' ? ' checked' : ''}>
<main id="home"><h1>拾光书店 v${version}</h1><p>首页 · 本周荐书</p><label for="show-detail">查看详情</label></main>
<main id="detail"><h1>书籍详情 v${version}</h1><p>拾光书店 · 山间来信</p><label for="show-home">返回首页</label></main>
</body></html>`
}

export function createDesignFixture(files, key) {
  const versions = [2, 1].map(version => ({ version,
    sha256: createHash('sha256').update(`review-v${version}`).digest('hex'),
    created_at: `2026-01-0${version}T10:00:00Z` }))
  const jobs = [
    ['review', '拾光书店', 'awaiting_design'], ['queued', '山野花房', 'design_queued'],
    ['working', '晴日咖啡', 'designing'], ['failed', '海风旅舍', 'failed']
  ].map(([id, title, status]) => ({ id, title, status, approved_version: null,
    updated_at: versions[0].created_at, versions: id === 'review' ? versions : [] }))
  const posts = []
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64')

  function reply(req) {
    const { url, method, headers = {}, body: raw } = req
    if (url === origin + '/api/jobs?monitor=true' && method === 'GET' && !Object.keys(headers).some(k => /^(x-ai-studio-key|authorization|cookie)$/i.test(k))) {
      return { json: { jobs: jobs.map(({id,title,updated_at,status}) => ({id,title,updated_at,status,created_at:updated_at,project_id:null,has_plan:true})) } }
    }
    if (typeof url !== 'string' || !(url === origin || url.startsWith(origin + '/')) ||
        /[?#]/.test(url) || url.includes(key) || (raw != null && (typeof raw !== 'string' || raw.includes(key)))) return null
    const path = url.slice(origin.length)
    const credentials = Object.keys(headers).filter(name => /^(x-ai-studio-key|authorization|cookie)$/i.test(name))
    if (method === 'GET') {
      if (credentials.length) return null
      if (path === '/api/designs') return { json: { jobs: structuredClone(jobs) } }
      if (path.startsWith('/api/designs/')) return null
      return dashboardReply(files, key, req)
    }
    const match = /^\/api\/designs\/([^/]+)\/(preview|snapshot|approve|revise)$/.exec(path)
    if (method !== 'POST' || !match || credentials.length !== 1 ||
        credentials[0].toLowerCase() !== 'x-ai-studio-key' || headers[credentials[0]] !== key) return null
    const [, id, action] = match
    let body
    try { body = JSON.parse(raw) } catch { return null }
    if (!body || typeof body !== 'object' || Array.isArray(body) || JSON.stringify(body).includes(key)) return null
    const exact = (...fields) => Object.keys(body).length === fields.length && fields.every(f => Object.hasOwn(body, f))
    const job = jobs.find(item => item.id === id)
    const current = job?.versions.find(item => item.version === body.version)
    if (!current || (action !== 'preview' && body.sha256 !== current.sha256)) return null
    const { version, sha256 } = current
    const { page = 'home', width, feedback } = body
    if (page !== 'home' && page !== 'detail') return null
    let response
    if (action === 'preview') {
      if (!exact('version') && !exact('version', 'page')) return null
      response = { json: { version, sha256, summary: `拾光书店设计 v${version}`, feedback: version === 2 ? '突出本周荐书' : '',
        html: documentFor(version, page), screens: [{ id: 'home', title: '首页' }, { id: 'detail', title: '详情' }], page } }
    } else if (action === 'snapshot') {
      if (!exact('version', 'sha256', 'page', 'width') || ![390, 768, 1280].includes(width)) return null
      response = { contentType: 'image/png', body: png }
    } else {
      if (job.status !== 'awaiting_design' || current !== job.versions[0]) return null
      if (action === 'approve') {
        if (!exact('version', 'sha256')) return null
        job.status = 'approved'
        job.approved_version = version
      } else {
        if (!exact('version', 'sha256', 'feedback') || typeof feedback !== 'string' || !feedback.trim() || feedback.length > 2000) return null
        job.status = 'design_queued'
      }
      response = { json: job }
    }
    posts.push({ id, action, body })
    return response
  }

  return { reply, jobs, posts, png }
}
