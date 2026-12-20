<script setup lang="ts">
import type { ExecutionStagesView } from '../utils/executionStages'

defineProps<{ view: ExecutionStagesView }>()
</script>

<template>
  <section class="execution-stages" aria-label="分阶段执行" data-testid="execution-stages"
    :data-source="view.actual ? 'actual' : view.preview ? 'preview' : 'missing'">
    <header>
      <h4>分阶段执行</h4>
      <span>{{ view.actual ? '实际执行记录' : view.preview ? '阶段预估' : '等待阶段记录' }}</span>
    </header>
    <p v-if="view.waiting" class="notice" data-testid="stage-waiting">
      已完成的任务已保留，当前尚未交付，不会自动重试。环境就绪后，在队列点击「继续」返回「待启动开发」，再单独授权启动。
    </p>
    <p v-if="view.preview">仅按规划路径和终端环境就绪情况推算，不是执行结果，也不保证其他条件已满足。</p>
    <p v-if="view.blockers.length" class="notice" data-testid="stage-blockers">
      {{ view.preview ? '预计缺少环境' : '未就绪环境' }}：{{ view.blockers.join('、') }}
    </p>
    <div v-if="view.groups.length" class="groups">
      <section v-for="group in view.groups" :key="group.id" data-testid="stage-group" :data-group="group.id">
        <div class="heading">
          <strong>{{ group.name }}</strong>
          <span>任务 {{ group.tasks.length }}</span>
          <span v-if="view.actual">已完成 {{ group.done ?? '—' }}</span>
          <span>{{ view.preview ? '预计待环境' : '待环境' }} {{ group.waiting ?? '—' }}</span>
        </div>
        <ul v-if="group.tasks.length" :aria-label="group.name + '任务'" tabindex="0">
          <li v-for="task in group.tasks" :key="task.id" :class="{ done:task.done, waiting:task.waiting }">
            <code>{{ task.id }}</code><span v-if="task.done">已完成</span>
            <span v-else-if="task.waiting">{{ view.preview ? '预计待环境' : '待环境' }}</span>
          </li>
        </ul>
      </section>
    </div>
    <div v-if="view.check" class="check" data-testid="stage-check">
      <strong>基础阶段验证：{{ view.check.label }}</strong>
      <span>构建 {{ view.check.builds ?? '—' }}</span><span>测试 {{ view.check.tests ?? '—' }}</span>
    </div>
    <p v-if="view.incomplete" class="notice">阶段信息不完整，请核对最新记录。</p>
    <p>阶段验证不能替代全部验收，也不代表项目已交付。</p>
  </section>
</template>

<style scoped>
.execution-stages { margin:16px 0; padding:14px 16px; border-radius:10px; border:1px solid #32435b;
  background:#101925; color:#e1eafa; font-size:13px; line-height:1.6; overflow-wrap:anywhere; }
header, .heading, .check { display:flex; align-items:center; flex-wrap:wrap; gap:4px 14px; }
header { justify-content:space-between; }
h4 { margin:0; font-size:15px; }
header span { font-size:12px; border-radius:5px; padding:2px 8px; color:#a4ceff; background:#1b3351; }
p { margin:6px 0 0; color:#afc1d9; font-size:13px; }
.notice, li.waiting { color:#ffd393; }
.groups { margin:10px 0; display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,310px),1fr)); gap:10px; }
.groups section { min-width:0; border:1px solid #293b52; border-radius:8px; padding:10px 12px; background:#0c1420; }
.heading, .check { color:#aebfd5; font-size:12px; font-variant-numeric:tabular-nums; }
strong { color:#e1eafa; font-size:13px; }
ul { display:flex; gap:5px; flex-wrap:wrap; list-style:none; margin:7px 0 0; padding:0; max-height:148px; overflow:auto; }
ul:focus-visible { outline:2px solid #8ebcff; outline-offset:2px; }
li { max-width:100%; min-width:0; padding:2px 7px; background:#1a293d; border-radius:4px; color:#bad5f6; font-size:12px; }
li span { margin-left:6px; }
li.done { color:#7fe1c3; }
@media (max-width:600px) { .execution-stages { padding:12px; } .heading { gap:3px 10px; } .heading strong { width:100%; } }
</style>
