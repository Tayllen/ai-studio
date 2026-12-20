// A failed job can contain private diagnostics. Only render bounded identifiers,
// relative filenames and messages from the public vocabulary, never the raw result.
const reasons = new Map([
  ['unsafe_path', '文件路径未通过安全检查，请核对相对路径、链接和受限目录。'],
  ['unsafe_template', '环境变量模板不安全：只允许 KEY= 空值声明，禁止真实值、注释或链接。'],
  ['missing', '交付文件缺失。'],
  ['modified', '文件内容已变更，与记录的校验值不一致。'],
  ['legacy_no_hash', '旧版记录缺少文件校验值，无法核对内容。'],
  ['unowned_file', '文件已存在，但没有已完成任务的归属记录。'],
  ['invalid_result', '任务结果记录无效，无法核对交付清单。'],
  ['oversized', '文件大小超过允许上限。'],
  ['empty', '文件内容为空。'],
  ['unreadable', '无法读取文件，请检查访问权限和文件状态。']
])

export function taskId(value: unknown) {
  return typeof value === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(value) ? value : null
}

function relativeFile(value: unknown) {
  if (typeof value !== 'string' || !value.length || value.length > 300) return null
  // Excludes drive/URI prefixes, UNC, tilde, encoded separators, bidi/control
  // characters and traversal. Keep dotfiles such as backend/.env.example intact.
  const valid = value.split('/').every(part => part.length > 0 && part.length <= 255 &&
    part !== '.' && part !== '..' && part === part.trim() && /^[\p{L}\p{N}._@+()\[\] -]+$/u.test(part))
  return valid ? value : null
}

const displayLimit = 100
const countLimit = 2000
function integrityReport(result: Record<string, unknown>) {
  const issues = Array.isArray(result.issues) ? result.issues : []
  const rows = issues.slice(0, displayLimit).map(issue => ({
    task: taskId(issue?.task) ?? '任务编号不可用',
    file: relativeFile(issue?.file) ?? (issue?.file == null ? '未提供文件路径' : '路径已隐藏'),
    reason: (typeof issue?.reason === 'string' && issue.reason.length <= 40 && reasons.get(issue.reason)) ||
      '未识别的完整性问题，请核对本机检查记录。'
  }))
  const direct = new Set<string>()
  let complete = issues.length > 0 && issues.length <= countLimit
  if (complete) {
    for (const issue of issues) {
      const id = taskId(issue?.task)
      if (!id) complete = false
      else direct.add(id)
    }
  }
  // affected_tasks already includes the direct tasks. Do not add issues to
  // it or invent a downstream count from an incomplete or contradictory list.
  const affected = result.affected_tasks
  let total: number | null = null
  if (Array.isArray(affected) && affected.length && affected.length <= countLimit && affected.every(taskId)) {
    const unique = new Set(affected)
    if ([...direct].every(id => unique.has(id))) total = unique.size
  }
  return { rows, count: issues.length || null, direct: complete ? direct.size : null, total,
    truncated: issues.length > displayLimit }
}

// Match the finite public messages emitted by providers/failures.py. Provider
// names and HTTP numbers are optional; trailing response text is never copied.
const publicMessages = new Set([
  '模型调用未成功，未记录具体原因', '认证失败，请检查登录状态或 API 密钥',
  '访问被拒绝，请检查账户权限或工作区策略', '可用余额或点数不足，请检查计费账户',
  '已达到使用额度上限，请查看配额或重置时间', '请求被限流，请稍后再试',
  '模型请求超时，请检查网络或服务状态', '已达到本地规划时限，未取得完整方案，未自动重试',
  '规划输出超过本地安全上限，未保存不完整方案', '无法连接模型服务，请检查网络、代理或证书',
  '模型服务暂不可用，请稍后再试', '当前入口不支持或找不到该型号，请检查模型目录',
  '模型请求被拒绝，请检查输入长度或参数', '模型未返回有效文本，请检查供应商状态',
  'Codex 客户端不可用，请检查安装路径和执行权限', '模型请求超时', '规划超时',
  '原型格式或安全校验失败，未放行开发。请手动重试设计生成。',
  '原型超出容量限制（存储 80 KiB，另有页面、共享样式和预览上限）。未保存新版本，未放行开发；请先检查稿件大小，避免重复调用。',
  '设计记录与已批准内容不匹配，已阻止开发。', '开发或质量验收未通过',
  '配置模板 .env.example 只允许 KEY= 空值声明，禁止真实值、注释或链接',
  '配置模板 .env.example 必须逐行使用 KEY= 空值声明，不得包含值、注释或重复项',
  '模型返回的 JSON 格式错误', '模型返回的 JSON 含重复字段', '返回格式不符：需要 files 数组及 path、content 字符串',
  '未返回全部已分配文件', '生成了不允许为空的文件', '生成的 Python 代码语法错误',
  'Python 换行或反斜杠转义异常', '生成的 JSON 文件格式错误', '生成内容不是有效的 UTF-8 文本',
  '模型输出超出大小限制', '交付路径或文件归属校验未通过', '目标已存在或发生变更，未覆盖',
  '等待失败的上游任务恢复', '节点执行失败，请查看本机任务日志', '格式错误', '换行异常'
])

export function publicFailure(value: unknown) {
  if (typeof value !== 'string' || value.length > 256) return ''
  const parts = /^(自动修复未完成：)?((?:Codex|OpenRouter) · )?(HTTP [45]\d{2} · )?(.+)$/.exec(value)
  return parts && publicMessages.has(parts[4]!) ? value : ''
}

// Mirrors UnsafeDeliverable's public form. The path is either absent or a
// bounded, scoped POSIX name; do not accept extra prose before or after it.
const pathAdvice = '。请检查目录、保留文件名与敏感配置；配置示例只允许 .env.example 空值模板。'
function planningPath(value: unknown) {
  if (typeof value !== 'string' || value.length > 520 || !value.endsWith(pathAdvice)) return ''
  const match = /^任务 ([A-Za-z0-9_-]{1,128})：(交付路径不允许|交付路径冲突)(?:（([\p{L}\p{N}_./-]{1,160})）)?$/u
    .exec(value.slice(0, -pathAdvice.length))
  if (!match) return ''
  const [, id, reason, file] = match
  if (file && (!/^(?:backend|design|tests|frontend\/(?:app|web|h5|admin))\//.test(file) ||
      file.split('/').includes('..'))) return ''
  return `任务 ${id}：${reason}${file ? `（${file}）` : ''}${pathAdvice}`
}

const stackLabels = new Map([
  ['nodejs', 'Node.js'], ['java_gradle', 'Gradle'], ['flutter', 'Flutter Web'],
  ['java_maven', 'Maven'], ['python', 'Python'], ['go', 'Go'], ['php', 'PHP'], ['rust', 'Rust'],
  ['static_web', '静态网站'], ['native', '原生应用'],
  ['mini_program', '微信小程序'], ['device', 'Flutter 设备集成测试'], ['traceability', '业务验收关联']
])
function environmentFailure(acceptance: unknown) {
  const blockers = acceptance && typeof acceptance === 'object' && !Array.isArray(acceptance) &&
    'blockers' in acceptance ? acceptance.blockers : null
  const stacks: string[] = []
  if (blockers && typeof blockers === 'object' && !Array.isArray(blockers)) {
    // Iterate the fixed vocabulary, never the (possibly huge) map or its values.
    for (const [key, label] of stackLabels) if (Object.hasOwn(blockers, key)) stacks.push(label)
  }
  const needsNative = stacks.some(label => ['原生应用', '微信小程序', 'Flutter 设备集成测试'].includes(label))
  const advice = needsNative ? '需要独立的原生或设备验收，Web 编译不能替代。' : '请核对项目配置和离线依赖。'
  return stacks.length ? `以下验收环境未就绪：${stacks.join('、')}。${advice}`
    : '本地镜像或离线依赖未就绪，请查看验收详情。'
}

const statuses = new Map([
  ['generation_failed', '代码生成失败，尚未进入构建和测试。请查看工作流中的节点错误。'],
  ['quality_failed', '开发或质量验收未通过，请核对验收报告。'],
  ['verification_incomplete', '未获得有效测试证据，禁止交付。']
])
const kinds = new Map([
  ['planning_deadline', '已达到本地规划时限，未取得完整方案，未自动重试。'],
  ['planning_output_limit', '规划输出超过本地安全上限，未保存不完整方案。'],
  ['timeout', '模型请求超时，请检查网络或服务状态。']
])

export function jobFailure(job: Record<string, unknown> | null) {
  if (!job || (job.status !== 'failed' && job.status !== 'interrupted')) return null
  const result = job.result && typeof job.result === 'object' && !Array.isArray(job.result)
    ? job.result as Record<string, unknown> : null
  if (job.status === 'failed' && result?.status === 'integrity_failed') {
    return { title: '交付文件完整性检查失败', integrity: integrityReport(result), message: '' }
  }
  if (job.status === 'failed' && result?.status === 'planning_incomplete') {
    return { title: '验收规划不完整', integrity: null,
      message: '未生成可审批的开发方案。请核对规划问题，需重新规划时可在任务队列手动重试。' }
  }
  if (job.status === 'failed' && result?.status === 'environment_unavailable') {
    return { title: '验收环境未就绪', message: environmentFailure(result.acceptance), integrity: null }
  }
  const pathMessage = planningPath(job.error)
  const planning = !job.project_id && !result && (pathMessage || job.plan === null || job.has_plan === false ||
    job.failure_kind === 'planning_deadline' || job.failure_kind === 'planning_output_limit')
  const title = job.status === 'interrupted' ? '任务已中断' : planning ? '规划失败' : '任务失败'
  const known = pathMessage || publicFailure(job.error)
    || (typeof job.failure_kind === 'string' && kinds.get(job.failure_kind))
    || (typeof result?.status === 'string' && statuses.get(result.status))
  const message = known || (planning && job.error === '执行失败: ValueError，请检查本地运行记录'
    ? '规划未完成（ValueError），请检查本地运行记录。'
    : '没有可安全显示的详细原因，请按任务编号查看本地运行记录。')
  return { title, message, integrity: null }
}
