import { isIdleWait, modelWaitNames } from './modelWait'

export interface Task {
  id: string
  title: string
  role: string
  status: string
  attempts?: number
  dependencies: string[]
  updated_at?: string
  source?: 'plan' | 'workspace'
  deliverables?: string[]
  elapsed_ms?: number | null
  wait_ms?: number | null
  issue?: { message: string; line?: number; column?: number }
}

export const roleNames: Record<string, string> = {
  manager: '项目经理',
  designer: 'UI/UX设计',
  backend: '后端开发',
  frontend_web: 'Web前端',
  frontend_app: 'App开发',
  frontend_h5: 'H5开发',
  frontend_admin: '管理后台',
  tester: '测试工程师'
}

export const stateNames: Record<string, string> = {
  ...modelWaitNames,
  planned: '待执行', awaiting_start: '待启动开发', approved: '等待开发', unknown: '执行状态未知', paused: '已暂停', stopped: '已停止',
  pause_requested: '正在暂停', cancel_requested: '正在取消', stage_waiting: '等待阶段环境',
  pending: '等待执行',
  running: '执行中',
  completed: '已完成',
  failed: '执行失败',
  blocked: '依赖阻塞'
}

export function stateColor(status: string): string {

  const colors: Record<string, string> = {
    planned: '#97aac5', unknown: '#91a2ba', paused: '#f6bd60', stopped: '#aab7c6',
    pending: '#8190a7',
    running: '#5797ff',
    completed: '#35d6ac',
    failed: '#ff657a',
    blocked: '#f6bd60'
  }

  return isIdleWait(status) ? '#f6bd60' : colors[status] || '#8190a7'
}

// For an edge spanning multiple columns, use the 36px gutter between
// 148px task rows instead of drawing a line behind an unrelated card.
export function dependencyPath(p: { sourceX: number; sourceY: number; targetX: number; targetY: number }) {
  const { sourceX: x, sourceY: y, targetX: end, targetY: bottom } = p
  const lane = Math.min(y, bottom) - 92
  return `M${x},${y} H${x + 14} V${lane} H${end - 14} V${bottom} H${end}`
}

export function layoutTasks(tasks: Task[], offsetY = 0) {

  const levels = new Map<string, number>()

  const remaining = new Map(
    tasks.map(t => [t.id, t])
  )

  while (remaining.size) {

    let changed = false

    for (const [id, task] of remaining) {

      const dependencies = task.dependencies || []

      if (
        dependencies.every(
          d => levels.has(d)
        )
      ) {

        const level = dependencies.length
          ? Math.max(
              ...dependencies.map(
                d => levels.get(d) || 0
              )
            ) + 1
          : 0

        levels.set(id, level)

        remaining.delete(id)

        changed = true
      }
    }

    if (!changed) {

      const fallback = Math.max(
        0,
        ...levels.values()
      ) + 1

      for (const id of remaining.keys()) {
        levels.set(id, fallback)
      }

      break
    }
  }

  const rows = new Map<number, number>()

  const nodes = tasks.map(task => {

    const level = levels.get(task.id) || 0

    const row = rows.get(level) || 0

    rows.set(level, row + 1)

    return {
      id: task.id,
      type: 'agentTask',
      position: {
        x: level * 334,
        y: row * 184 + offsetY
      },
      data: {
        ...task,
        roleName: Object.hasOwn(roleNames, task.role) ? roleNames[task.role] : task.role
      }
    }
  })

  const ids = new Set(tasks.map(t => t.id))

  const edges = tasks.flatMap(task =>
    (task.dependencies || [])
      .filter(dep => ids.has(dep))
      .map(dep => ({
        id: `${dep.length}:${dep}:${task.id}`,
        source: dep,
        target: task.id,
        animated: task.status === 'running',
        type: (levels.get(task.id) ?? 0) - (levels.get(dep) ?? 0) > 1 ? 'detour' : 'smoothstep',
        style: {
          stroke: stateColor(task.status),
          strokeWidth: 2
        }
      }))
  )

  return { nodes, edges }
}
