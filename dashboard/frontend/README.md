# Vue 3 + TypeScript + Vite

This template should help get you started developing with Vue 3 and TypeScript in Vite. The template uses Vue 3 `<script setup>` SFCs, check out the [script setup docs](https://v3.vuejs.org/api/sfc-script-setup.html#sfc-script-setup) to learn more.

Learn more about the recommended Project Setup and IDE Support in the [Vue Docs TypeScript Guide](https://vuejs.org/guide/typescript/overview.html#project-setup).

## Playwright 浏览器验收（Dashboard）

`playwright-core` 固定为 1.63.0，配合 Node 原生测试运行器使用。使用本项目的 pnpm 锁文件安装开发依赖；浏览器独立预置。若本机尚无对应版本且已批准下载，可在此目录用 `pnpm exec playwright-core install chromium` 获取匹配版本。不要将浏览器二进制、操作密钥或报告提交到 Git。

- `pnpm run test:browser:check`：仅验证临时内存构建、资源和接口替身、禁回源规则，不启动浏览器，不能当成 E2E 通过。
- `pnpm run test:browser`：启动真实 Chromium（启用浏览器沙箱），加载新构建的 Dashboard。检查模型选择草稿、并发、质量报告跳过阻断、交付检索、免密文本预览与 ZIP 下载、异常版本阻断。页面异常、意外请求、控制台错误、缺浏览器或缺运行库均使测试失败。截图只写入未跟踪的 `test-results/dashboard-*/`。

不开放端口，固定使用 `https://studio.invalid`，浏览器请求全部由 Playwright 本地应答或拒绝；不读取真实后端、正式交付、模型或密钥。桌面场景切到窄屏检查状态，不代表所有移动端路径已验收。本套测试不执行用户生成的站点或项目脚本，不取代交付沙箱或真实后端验收。

WSL/Linux 启动失败时，先对本地缓存内对应的 `chrome-headless-shell` 执行 `ldd`。Ubuntu 22.04 的 `libnspr4.so`、`libnss3.so`、`libnssutil3.so`、`libsmime3.so` 由 `libnspr4`、`libnss3` 提供。仅对测试命令设置已获准解压的独立运行库路径；不要关闭浏览器沙箱或修改全局系统环境。

- `node tests/workflow-controls.cjs`：编译并验证开发任务组件。项目创建与控制不发送密钥；启动弹框只针对选定任务及其当前更新时间。覆盖取消、错误密钥、切换项目、过期状态和重复点击。

## 规划期任务监控

- `pnpm run test:monitor`：在真实沙箱 Chromium 中用虚构任务验证排队、规划、超时、方案审批、原型阶段、角色分配、真实依赖、计划和执行记录交接、过期响应、历史项目及手机布局。截图位于 `test-results/monitor-*/`。
- `pnpm run test:project-sync`：离线多标签页验证创建成功与取消、八个页面的选中项、新建与手动切换、历史交付入口、旧报告和延迟交付详情清空、刷新恢复、首次读取异常与跨标签通知竞态。两套场景均不使用正式任务和密钥。
- App 统一轮询 `GET /api/jobs?monitor=true`（最近 200 条及未结束作业）及 `/api/projects`（含历史目录），按编号合并。任务成功提交后立即选中，当前标签页的 sessionStorage 仅为此功能保存选中编号；同源 BroadcastChannel 只发刷新通知，由其他标签页重新读取列表。普通状态更新不覆盖手动选择。无同编号绑定工作区时不请求工作区详情或编译报告，不借用其他项目的交付；「全部历史交付」可单独查看归档与汇总。
- 仅工作流和 Agent 中心按当前作业版本读取 `GET /api/jobs/{id}/plan-summary`。只返回编号、状态、更新时间、原型阶段和任务的编号、角色、标题、依赖与计划文件。与列表版本不一致或读取失败时提示并重读，不能据此显示零分配。接口不返回完整方案、原始需求、设计稿、反馈或执行结果。
- 经理完成代表规划已保存，不代表方案或原型已获批准。工作流保留经理和有依据的原型阶段，不将其计入任务或添加推测连线；未分配开发角色不画任务节点。工作区按任务编号接替计划，执行状态未知时不假造完成率。Agent 中心保留全部角色，将设计审核与设计师名下的开发任务分开统计。更新前端、Dashboard 与 Worker 需另行批准，既有失败记录不会自动重试。
- 仅在 Dashboard 项目经理通过 Codex 规划且本次调用的快照有效时返回 `planning_call`：受限模型名、阶段、已用秒数、上限、事件数及距上次事件秒数。Worker 通常每 2 秒更新本地快照，按 Job ID 和领取时间匹配；满 8 秒未更新即失效。监控请求失败时保留项目摘要、移除旧调用数据。连续 90 秒无新事件只提示等待，不代表断线、Token 数、额度或账单。
- `failure_kind` 区分 `planning_deadline`（本地时限）、`planning_output_limit`（本地输出上限）和 `timeout`（包括旧版通用超时）；其他失败可在「开发任务」查看。监控接口不返回原始异常、事件正文或提示词。默认时限 1800 秒，仅在已授权且空闲时通过「系统设置」调整（60–3600 秒），不自动重试，不跳过审批。浏览器场景不发起真实推理或正式任务操作。

## 设计中心联测与截图环境

- `pnpm run test:design` 依次执行设计状态、模拟接口浏览器交互、Vue → FastAPI → SQLite 联测。联测确认设计时无需密钥，确认后先停在「待启动开发」，验证取消授权、无密钥和错误密钥均不放行，只有显式授权才能领取开发任务。通过私有管道调用 ASGI，使用临时库、一次性测试密钥和虚构书店数据；不绑定端口、不读取正式作业或调用真实模型。默认使用 `dashboard/.venv/bin/python`，可用 `DASHBOARD_PYTHON` 指向已安装 Dashboard 依赖的解释器绝对路径。
- 联测在 `test-results/design-integration-*/` 下保存对比图、三档 PNG、离线 HTML 等证据。`DESIGN_SCREENSHOTS=1` 额外保存模拟接口用例截图。联测的「成品」由同一示例 PNG 代入，只验证本机对照交互，不代表真实成品验收。
- 被测原型始终是 `sandbox=""` 的无脚本 `srcdoc`。测试页通过 CSP 禁止 Worker，使用离线浏览器、拦截请求并监控意外 Service Worker；不向不透明来源的 iframe 注入 Service Worker 访问脚本，也不忽略页面异常。
- 生产 PNG 由 `scripts/render-design.mjs` 离线生成。Dashboard 运行账号须能找到 Node（或 `AI_STUDIO_NODE` 绝对路径）、该脚本可解析的锁定版 `playwright-core`（当前在 devDependencies）、匹配的浏览器缓存（可指定 `PLAYWRIGHT_BROWSERS_PATH`）。如使用私有运行库，`AI_STUDIO_BROWSER_LIB` 仅传给截图子进程。联测主进程也要能解析共享库。禁止关闭 Chromium 沙箱。服务每进程只允许一个截图请求，繁忙返回 429，浏览器不可用返回 503。
