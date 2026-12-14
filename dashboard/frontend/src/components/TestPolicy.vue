<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ policy: unknown }>()
const labels = { passed: '通过', blocked: '已阻断', unverified: '未验证' }
const reasonLabels = new Map([
  ['below_minimum', '有效通过数不足'],
  ['skips_forbidden', '发现跳过的测试'],
  ['evidence_missing', '测试证据不足'],
  ['ambiguous_requirement', '需求需人工澄清']
])

function count(value: unknown) {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 && value <= 1_000_000 ? value : null
}

const view = computed(() => {
  const raw = props.policy
  const data = raw && typeof raw === 'object' ? raw as Record<string, unknown> : null
  let state: keyof typeof labels = 'unverified'
  const unknown = '门槛信息无法识别，请人工核实。'
  if (data?.version !== 1) return { state, metrics: null, reasons: [unknown] }

  const minimum = count(data.min_tests)
  const passed = count(data.passed_tests)
  const skipped = count(data.skipped_tests)
  const forbid = typeof data.forbid_skips === 'boolean' ? data.forbid_skips : null
  const metrics = { minimum, passed, skipped, forbid }
  const reasons = new Set<string>()
  if (Array.isArray(data.reasons)) {
    for (const code of data.reasons) {
      reasons.add(typeof code === 'string' ? reasonLabels.get(code) ?? unknown : unknown)
    }
  } else {
    reasons.add(unknown)
  }

  // Never derive a pass from counts alone or promote a contradictory result.
  if (data.status === 'blocked') {
    state = 'blocked'
  } else if (data.status === 'passed') {
    if (reasons.size === 0 && passed !== null && passed > 0 && skipped !== null && forbid !== null &&
        (minimum !== null ? minimum > 0 && passed >= minimum : data.min_tests === null && forbid) &&
        (!forbid || skipped === 0)) {
      state = 'passed'
    } else if (!reasons.size) {
      reasons.add('测试证据不完整或与门槛不一致，请人工核实。')
    }
  } else if (data.status !== 'unverified') {
    reasons.add(unknown)
  }
  return { state, metrics, reasons: [...reasons] }
})
</script>

<template>
  <section class="test-policy" aria-label="需求测试门槛">
    <header>
      <h4>需求测试门槛</h4>
      <strong :class="view.state">{{ labels[view.state] }}</strong>
    </header>
    <dl v-if="view.metrics">
      <div><dt>最低通过数</dt><dd>{{ view.metrics.minimum ?? '—' }}</dd></div>
      <div><dt>有效通过数</dt><dd>{{ view.metrics.passed ?? '—' }}</dd></div>
      <div><dt>跳过数</dt><dd>{{ view.metrics.skipped ?? '—' }}</dd></div>
      <div><dt>禁止跳过</dt><dd>{{ view.metrics.forbid === null ? '—' : view.metrics.forbid ? '是' : '否' }}</dd></div>
    </dl>
    <ul v-if="view.reasons.length">
      <li v-for="reason in view.reasons" :key="reason">{{ reason }}</li>
    </ul>
  </section>
</template>

<style scoped>
.test-policy {
  margin: 15px 0;
  padding: 16px;
  background: #101925;
  border: 1px solid #253044;
  border-radius: 10px;
  color: #e7eef8;
  font-size: 13px;
  overflow-wrap: anywhere;
}
header { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
h4 { margin: 0; font-size: 15px; }
strong { padding: 3px 9px; border-radius: 5px; font-size: 12px; }
.passed { color: #49dbb6; background: #103832; }
.blocked { color: #ff8c9c; background: #432330; }
.unverified { color: #ffce83; background: #42321b; }
dl {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 105px), 1fr));
  gap: 12px;
  margin: 14px 0 0;
}
dt { color: #a4b1c4; font-size: 12px; }
dd { margin: 4px 0 0; font-size: 17px; font-weight: 600; font-variant-numeric: tabular-nums; }
ul { margin: 12px 0 0; padding: 10px 0 0 18px; border-top: 1px solid #253044; color: #ffce83; line-height: 1.7; }
@media (max-width: 480px) {
  .test-policy { padding: 12px; }
  dl { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
