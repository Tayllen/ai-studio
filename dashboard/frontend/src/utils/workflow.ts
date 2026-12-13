export interface Task {
  id: string
  title: string
  role: string
  status: string
  attempts: number
  dependencies: string[]
  updated_at?: string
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
  pending: '等待执行',
  running: '执行中',
  completed: '已完成',
  failed: '执行失败',
  blocked: '依赖阻塞'
}

export function stateColor(status: string): string {

  const colors: Record<string, string> = {
    pending: '#8190a7',
    running: '#5797ff',
    completed: '#35d6ac',
    failed: '#ff657a',
    blocked: '#f6bd60'
  }

  return colors[status] || '#8190a7'
}

export function layoutTasks(tasks: Task[]) {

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
        x: level * 320,
        y: row * 180
      },
      data: {
        ...task,
        roleName: roleNames[task.role] || task.role
      }
    }
  })

  const ids = new Set(tasks.map(t => t.id))

  const edges = tasks.flatMap(task =>
    (task.dependencies || [])
      .filter(dep => ids.has(dep))
      .map(dep => ({
        id: `${dep}-${task.id}`,
        source: dep,
        target: task.id,
        animated: task.status === 'running',
        type: 'smoothstep',
        style: {
          stroke: stateColor(task.status),
          strokeWidth: 2
        }
      }))
  )

  return { nodes, edges }
}
