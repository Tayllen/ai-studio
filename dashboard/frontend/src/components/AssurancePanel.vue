<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ report: any }>()
const rows = computed<any[]>(() => Array.isArray(props.report?.trace?.cases) ? props.report.trace.cases.slice(0, 256) : [])
const targets = computed<any[]>(() => Array.isArray(props.report?.targets) ? props.report.targets.slice(0, 256) : [])
const journey = computed(() => props.report?.journey)
const ids = (items: any) => Array.isArray(items) ? items.filter((x: unknown) => typeof x === 'string' && /^[a-zA-Z0-9_-]{1,128}$/.test(x)).slice(0, 128).join('、') : ''
const labels = new Map([
  ['passed','通过'], ['blocked','未通过'], ['failed','失败'], ['pending','待验收'], ['not_run','未运行'],
  ['unverified','未核验'], ['insufficient_evidence','证据不足'], ['missing_files','缺少文件'],
  ['awaiting_independent_result','待独立验收'], ['independent_review','缺少独立代码审查'],
  ['review_findings','有未解决的审查问题'], ['unmapped_requirements','需求未完全关联'],
  ['business_evidence','业务验收证据不足'], ['target_evidence','终端证据不足'],
  ['journey_specification','缺少联调场景'], ['journey_execution','联调未通过'],
  ['environment_unavailable','环境未就绪'], ['source_changed','源码已变化'], ['invalid_mapping','验收映射无效'],
  ['invalid_evidence','凭据无效'], ['android','Android 安装包'], ['ios','iOS 安装包'],
  ['device_android','Android 集成测试'], ['device_ios','iOS 集成测试'], ['mini_program','微信编译预览'],
  ['wechat_android','微信 Android 真机'], ['wechat_ios','微信 iOS 真机']
])
const label = (key: unknown) => typeof key === 'string' && labels.has(key) ? labels.get(key) : '未核验'
const blockers = computed(() => Array.isArray(props.report?.blockers) ? props.report.blockers.slice(0, 20).map(label).join(' · ') : '')
const passed = computed(() => rows.value.filter(r => r?.status === 'passed').length)
</script>
<template>
  <section class="assurance-panel" aria-label="独立验收">
    <h3>独立验收 · {{ label(report?.status) }}</h3>
    <p v-if="blockers">{{ blockers }}</p>
    <p v-if="report?.review">静态审查：{{ label(report.review.status) }} · 独立复核：{{ report.review.independent === true ? '已验证签署' : '待核验' }}</p>
    <p v-if="journey">服务与浏览器：{{ label(journey.status) }} · 接口断言 {{ journey.api_checks ?? '—' }} · 实时请求 {{ journey.live_requests ?? '—' }} · 截图 {{ journey.browser?.length ?? 0 }} · 重启恢复 {{ journey.restarted === true && journey.status === 'passed' ? '已验证' : '未验证' }}</p>
    <p v-if="ids(report?.trace?.unmapped)">缺少场景关联：{{ ids(report.trace.unmapped) }}</p>
    <details v-if="targets.length"><summary>终端验收 · {{ targets.length }} 项</summary>
      <p v-for="(target, i) in targets" :key="i">{{ label(target?.role) }} · {{ target?.target }} · {{ label(target?.status) }}</p>
    </details>
    <details v-if="rows.length"><summary>业务验收 · {{ passed }}/{{ rows.length }} 通过</summary>
      <article v-for="(row, i) in rows" :key="i">
        <strong>{{ ids([row?.id]) }} · {{ label(row?.status) }}</strong>
        <p>需求 {{ ids(row?.requirements) }} · 开发 {{ ids(row?.development_tasks) }} · 测试 {{ ids(row?.test_tasks) }}</p>
        <p v-if="ids(row?.extra_owners)">其他实现文件负责人：{{ ids(row.extra_owners) }}</p>
        <code>{{ row?.test_file }}</code>
      </article>
    </details>
  </section>
</template>
<style scoped>
.assurance-panel { padding: 16px; border: 1px solid var(--el-border-color); border-radius: 10px; margin: 16px 0; overflow-wrap:anywhere; }
h3 { margin:0 0 12px; } summary { cursor:pointer; font-weight:600; padding:8px 0; }
article { padding: 12px 0; border-top:1px solid var(--el-border-color-lighter); } p { margin:6px 0; line-height:1.5; }
</style>
