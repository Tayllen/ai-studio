<script setup lang="ts">
import { duration, type Delivery } from '../utils/deliveries'

defineProps<{ delivery: Delivery }>()
const stages = [['build', '编译'], ['tests', '测试']] as const
const statuses = new Map([
  ['passed', '通过'], ['failed', '未通过'], ['completed', '已完成'], ['pending', '等待执行'],
  ['repaired', '已修复'], ['already_passed', '无需修复'], ['no_tests', '未发现测试'],
  ['unsupported', '暂不支持'], ['quality_failed', '验收失败'], ['skipped', '已跳过']
])
function status(value: string | boolean | null) {
  if (typeof value === 'boolean') return value ? '通过' : '未通过'
  return value ? statuses.get(value) ?? value : '—'
}
</script>

<template>
  <section class="report" aria-label="交付报告">
    <dl class="checks">
      <div><dt>编译</dt><dd :class="{ good: delivery.build_passed, bad: delivery.build_passed === false }">{{ status(delivery.build_passed) }}</dd></div>
      <div><dt>测试</dt><dd :class="{ good: delivery.tests_passed, bad: delivery.tests_passed === false }">{{ status(delivery.tests_passed) }}</dd></div>
      <div><dt>质量验收</dt><dd>{{ status(delivery.quality_status) }}</dd></div>
      <div><dt>测试用例</dt><dd>{{ delivery.test_count ?? '—' }}</dd></div>
      <div><dt>修复次数</dt><dd>{{ delivery.repair_attempts ?? '—' }}</dd></div>
    </dl>

    <dl class="execution">
      <div><dt>工作流耗时</dt><dd>{{ duration(delivery.duration_ms) }}</dd></div>
      <div><dt>流水线耗时</dt><dd>{{ duration(delivery.pipeline_ms) }}</dd></div>
      <div class="models">
        <dt>使用模型</dt>
        <dd v-if="delivery.models.length">
          <code v-for="model in delivery.models" :key="model">{{ model }}</code>
        </dd>
        <dd v-else>—</dd>
      </div>
    </dl>

    <section v-for="[key, label] in stages" :key="key" class="stage">
      <h3>{{ label }}明细</h3>
      <table v-if="delivery[key].length" :aria-label="`${label}明细`">
        <thead><tr><th>语言</th><th>结果</th><th>用例</th><th>耗时</th></tr></thead>
        <tbody>
          <tr v-for="(module, i) in delivery[key]" :key="i">
            <td>{{ module.language }}</td><td>{{ status(module.status) }}</td>
            <td>{{ module.test_count ?? '—' }}</td><td>{{ duration(module.duration_ms) }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else>暂无{{ label }}明细</p>
    </section>

    <section class="stage">
      <h3>修复记录</h3>
      <ol v-if="delivery.repairs.length">
        <li v-for="(repair, i) in delivery.repairs" :key="i">
          第 {{ repair.attempt }} 次 · {{ status(repair.status) }}
        </li>
      </ol>
      <p v-else>暂无修复记录</p>
    </section>

    <details>
      <summary>任务标识与校验值</summary>
      <dl class="ids">
        <div><dt>项目 ID</dt><dd>{{ delivery.project_id }}</dd></div>
        <div><dt>任务 ID</dt><dd>{{ delivery.job_id || '—' }}</dd></div>
        <div><dt>线程 ID</dt><dd>{{ delivery.thread_id || '—' }}</dd></div>
        <div><dt>源码 SHA-256</dt><dd>{{ delivery.source_sha256 || '—' }}</dd></div>
        <div><dt>清单 SHA-256</dt><dd>{{ delivery.manifest_sha256 || '—' }}</dd></div>
      </dl>
    </details>
  </section>
</template>

<style scoped>
.report { font-size: 13px; line-height: 1.55; overflow-wrap: anywhere; }
dl, dd, h3, p, ol { margin: 0; }
dt, th, p { color: var(--muted); font-weight: 400; }
dt { font-size: 12px; margin-bottom: 4px; }
.checks, .execution { display: grid; gap: 14px; }
.checks {
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 80px), 1fr));
  background: var(--inset); border-radius: 10px; padding: 15px;
}
.checks dd { font-size: 16px; font-weight: 600; }
.good { color: var(--green); }
.bad { color: var(--red); }
.execution { grid-template-columns: repeat(2, minmax(0, 1fr)); margin: 18px 0; }
.models { grid-column: 1 / -1; }
.models dd, ol { display: flex; gap: 6px; flex-wrap: wrap; }
code, li { padding: 3px 8px; border-radius: 5px; background: var(--tint); color: var(--blue); }
ol { list-style: none; padding: 0; }
.stage, details { border-top: 1px solid var(--line); padding: 15px 0; }
h3 { font-size: 14px; font-weight: 600; margin-bottom: 9px; }
table { width: 100%; border-collapse: collapse; table-layout: fixed; text-align: left; }
th, td { padding: 5px 5px 5px 0; vertical-align: top; }
th:last-child, td:last-child { width: 30%; text-align: right; padding-right: 0; }
tbody tr + tr { border-top: 1px solid var(--line); }
details { padding-bottom: 0; }
summary { color: var(--blue); cursor: pointer; }
summary:focus-visible { outline: 2px solid var(--blue); outline-offset: 3px; }
.ids { display: grid; gap: 10px; margin-top: 12px; }
code, .ids dd { font: 12px/1.6 var(--mono); }
</style>
