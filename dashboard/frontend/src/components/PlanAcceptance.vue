<script setup lang="ts">
import type { PlanAcceptanceView } from '../utils/planAcceptance'

defineProps<{ view: PlanAcceptanceView }>()
</script>

<template>
  <section class="plan-acceptance" data-testid="plan-acceptance" aria-label="规划验收与处理建议">
    <section v-if="view.routing" class="routing" data-testid="failure-routing" aria-label="处理建议">
      <header>
        <h4>处理建议 · {{ view.routing.kind }}</h4>
        <span>{{ view.routing.mode }}</span>
      </header>
      <p><strong>{{ view.routing.role }}</strong> · {{ view.routing.reason }}</p>
      <div v-if="view.routing.task || view.routing.cases" class="links">
        <span v-if="view.routing.task">任务 {{ view.routing.task }}</span>
        <span v-if="view.routing.cases">用例 {{ view.routing.cases }}</span>
      </div>
    </section>
    <section v-if="view.review" :data-state="view.review.state" data-testid="plan-review" aria-label="规划验收">
      <header>
        <h4>规划验收 <small v-if="view.review.attempts">第 {{ view.review.attempts }} 次审查</small></h4>
        <strong class="badge">{{ view.review.state === 'ready' ? '结构可审核' : view.review.state === 'blocked' ? '规划受阻 · 不可审批' : '记录异常 · 暂不可审批' }}</strong>
      </header>
      <p class="note" v-if="view.review.state === 'ready'">规划阶段仅检查结构，未执行验收用例，不代表验收通过。</p>
      <p class="note" v-else-if="view.review.state === 'unknown'">审查信息不完整或版本不兼容，请核对最新方案。</p>
      <dl class="metrics">
        <div><dt>已关联需求 / 总数</dt><dd>{{ view.review.mapped ?? '—' }} / {{ view.review.requirements ?? '—' }}</dd></div>
        <div><dt>验收场景</dt><dd>{{ view.review.cases ?? '—' }}</dd></div>
        <div><dt>服务联调</dt><dd>{{ view.review.service === null ? '—' : view.review.service ? '已规划' : '未规划' }}</dd></div>
        <div><dt>浏览器场景</dt><dd>{{ view.review.browsers ?? '—' }}</dd></div>
      </dl>
      <details v-if="view.review.sources.length" data-testid="source-references">
        <summary>对照需求原文 · 行号与段号</summary>
        <ul class="scroll" tabindex="0"><li v-for="ref in view.review.sources" :key="ref">{{ ref }}</li></ul>
      </details>
      <ol v-if="view.review.issues.length" class="issues scroll" aria-label="规划问题" tabindex="0">
        <li v-for="(issue, i) in view.review.issues" :key="i" data-testid="review-issue">
          {{ issue.message }}
          <div class="links" v-if="issue.requirements || issue.tasks || issue.cases">
            <span v-if="issue.requirements">需求 {{ issue.requirements }}</span>
            <span v-if="issue.tasks">任务 {{ issue.tasks }}</span>
            <span v-if="issue.cases">用例 {{ issue.cases }}</span>
          </div>
        </li>
      </ol>
      <p v-else-if="view.review.state === 'blocked'" class="note">未提供具体问题，请核对规划记录。</p>
      <p v-if="view.review.omitted" class="note">另有 {{ view.review.omitted }} 项问题未展开。</p>
    </section>
    <details v-if="view.cases.length" data-testid="planned-cases">
      <summary>规划用例 · {{ view.cases.length + view.omitted }} 条</summary>
      <div class="scroll" tabindex="0" role="region" aria-label="规划用例明细">
        <article v-for="(item, i) in view.cases" :key="i" data-testid="planned-case">
          <div class="case-title"><code>{{ item.id || '编号未知' }}</code><strong>{{ item.name || '未提供用例名' }}</strong></div>
          <dl class="fields">
            <dt>关联需求</dt><dd>{{ item.requirements || '—' }}</dd>
            <template v-if="item.action"><dt>操作与前提</dt><dd>{{ item.action }}</dd></template>
            <template v-if="item.developers"><dt>开发任务</dt><dd>{{ item.developers }}</dd></template>
            <template v-if="item.testers"><dt>测试任务</dt><dd>{{ item.testers }}</dd></template>
            <dt>测试文件</dt><dd><code>{{ item.file || '—' }}</code></dd>
            <dt>测试方法</dt><dd><code>{{ item.method || '—' }}</code></dd>
            <dt>预期结果</dt><dd>{{ item.expected || '—' }}</dd>
          </dl>
        </article>
        <p v-if="view.omitted" class="note">另有 {{ view.omitted }} 条用例未展开。</p>
      </div>
    </details>
  </section>
</template>

<style scoped>
.plan-acceptance { margin:16px 0; padding:0 16px; border:1px solid #32435b; border-radius:10px;
  background:#101925; color:#dee9f8; font-size:13px; line-height:1.55; overflow-wrap:anywhere; }
.plan-acceptance > section { padding:13px 0; }
.plan-acceptance > * + * { border-top:1px solid #2b394e; }
header, .case-title, .links { display:flex; align-items:baseline; gap:5px 12px; flex-wrap:wrap; }
header { justify-content:space-between; align-items:center; }
h4 { margin:0; font-size:15px; }
small, .note, dt, .routing header span { font-size:12px; font-weight:400; color:#a8bad1; }
small { margin-left:6px; }
.badge { font-size:12px; background:#42242e; color:#ffa9b2; border-radius:5px; padding:3px 9px; }
[data-state='ready'] .badge { color:#95c5ff; background:#1b3351; }
p { margin:5px 0 0; color:#d8e2f0; }
.routing strong { color:#ffd393; }
.links { margin-top:3px; color:#afc6e5; font-size:12px; }
.metrics { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:10px; margin:12px 0 0; }
dd { margin:0; }
.metrics dd { font-variant-numeric:tabular-nums; font-weight:600; margin-top:2px; font-size:15px; }
.scroll { max-height:min(38vh,320px); overflow:auto; scrollbar-color:#4f6485 transparent; }
.scroll:focus-visible, summary:focus-visible { outline:2px solid #8ebcff; outline-offset:-2px; }
.issues { margin:10px 0 0; padding:1px 8px 1px 25px; color:#ffcaac; }
li + li { margin-top:8px; }
summary { cursor:pointer; padding:11px 0; color:#a5caff; font-weight:600; }
article { border-top:1px solid #28374a; padding:10px 8px 10px 0; }
code { color:#b3d5ff; font-size:12px; white-space:normal; }
.fields { display:grid; grid-template-columns:5em minmax(0,1fr); gap:4px 8px; margin:7px 0 0; }
@media (max-width:720px) {
  .plan-acceptance { padding:0 12px; }
  .metrics { grid-template-columns:repeat(2,minmax(0,1fr)); }
}
</style>
