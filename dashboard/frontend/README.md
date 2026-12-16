# Vue 3 + TypeScript + Vite

This template should help get you started developing with Vue 3 and TypeScript in Vite. The template uses Vue 3 `<script setup>` SFCs, check out the [script setup docs](https://v3.vuejs.org/api/sfc-script-setup.html#sfc-script-setup) to learn more.

Learn more about the recommended Project Setup and IDE Support in the [Vue Docs TypeScript Guide](https://vuejs.org/guide/typescript/overview.html#project-setup).

## Playwright 浏览器验收（Dashboard）

`playwright-core` 固定为 1.63.0，配合 Node 原生测试运行器使用。使用本项目的 pnpm 锁文件安装开发依赖；浏览器独立预置。若本机尚无对应版本且已批准下载，可在此目录用 `pnpm exec playwright-core install chromium` 获取匹配版本。不要将浏览器二进制、操作密钥或报告提交到 Git。

- `pnpm run test:browser:check`：仅验证临时内存构建、资源和接口替身、禁回源规则，不启动浏览器，不能当成 E2E 通过。
- `pnpm run test:browser`：启动真实 Chromium（启用浏览器沙箱），加载新构建的 Dashboard。检查模型选择草稿、并发、质量报告跳过阻断、交付检索、取消授权、文本预览、ZIP 下载和异常版本阻断。页面异常、意外请求、控制台错误、缺浏览器或缺运行库均使测试失败。截图只写入未跟踪的 `test-results/dashboard-*/`。

不开放端口，固定使用 `https://studio.invalid`，浏览器请求全部由 Playwright 本地应答或拒绝；不读取真实后端、正式交付、模型或密钥。桌面场景切到窄屏检查状态，不代表所有移动端路径已验收。本套测试不执行用户生成的站点或项目脚本，不取代交付沙箱或真实后端验收。

WSL/Linux 启动失败时，先对本地缓存内对应的 `chrome-headless-shell` 执行 `ldd`。Ubuntu 22.04 的 `libnspr4.so`、`libnss3.so`、`libnssutil3.so`、`libsmime3.so` 由 `libnspr4`、`libnss3` 提供。仅对测试命令设置已获准解压的独立运行库路径；不要关闭浏览器沙箱或修改全局系统环境。

## 规划期任务监控

- `pnpm run test:monitor`：使用两个浏览器标签页及虚构数据，验证新建项目后立即可选、跨页同步、保留选项、规划和超时、设计审批、任务图衔接、切换隔离、历史项目、列表异常恢复与手机布局。依赖和沙箱要求同上；截图位于 `test-results/monitor-*/`。
- 「项目管理」「Agent 中心」「工作流」将 `GET /api/jobs?monitor=true` 的摘要与 `/api/projects` 按编号合并，共用当前标签页的选中项。提交成功取得 Job ID 即写入内存摘要；其他同源标签只收到刷新通知，不传需求或密钥。不支持通知时由轮询补齐。作业和工作区分开刷新，默认作业列表、全局总览和交付统计不变。
- 监控摘要包含最近 200 条及未结束的作业，保留已有的历史工作区。未绑定同一编号的工作区时不请求项目详情，未知统计与进度显示 `—`。工作流画布提供可点击的项目经理阶段节点（排队、规划、待审批或规划失败等），设计阶段显示设计师。节点不计入开发任务，不伪造依赖；工作区就绪后切换到真实任务图。
- 仅在 Dashboard 项目经理通过 Codex 规划且本次调用的快照有效时返回 `planning_call`：受限模型名、阶段、已用秒数、上限、事件数及距上次事件秒数。Worker 通常每 2 秒更新本地快照，按 Job ID 和领取时间匹配；满 8 秒未更新即失效。监控请求失败时保留项目摘要、移除旧调用数据。连续 90 秒无新事件只提示等待，不代表断线、Token 数、额度或账单。
- `failure_kind` 区分 `planning_deadline`（本地时限）、`planning_output_limit`（本地输出上限）和 `timeout`（包括旧版通用超时）；其他失败可在「开发任务」查看。监控接口不返回原始异常、事件正文或提示词。默认时限 1800 秒，仅在已授权且空闲时通过「系统设置」调整（60–3600 秒），不自动重试，不跳过审批。浏览器场景不发起真实推理或正式任务操作。

## 设计中心联测与截图环境

- `pnpm run test:design` 依次执行设计状态、模拟接口浏览器交互、Vue → FastAPI → SQLite 联测。联测通过私有管道调用 ASGI，使用临时库、一次性测试密钥和虚构书店数据；不绑定端口、不读取正式作业或调用真实模型。默认使用 `dashboard/.venv/bin/python`，可用 `DASHBOARD_PYTHON` 指向已安装 Dashboard 依赖的解释器绝对路径。
- 联测在 `test-results/design-integration-*/` 下保存对比图、三档 PNG、离线 HTML 等证据。`DESIGN_SCREENSHOTS=1` 额外保存模拟接口用例截图。联测的「成品」由同一示例 PNG 代入，只验证本机对照交互，不代表真实成品验收。
- 被测原型始终是 `sandbox=""` 的无脚本 `srcdoc`。测试页通过 CSP 禁止 Worker，使用离线浏览器、拦截请求并监控意外 Service Worker；不向不透明来源的 iframe 注入 Service Worker 访问脚本，也不忽略页面异常。
- 生产 PNG 由 `scripts/render-design.mjs` 离线生成。Dashboard 运行账号须能找到 Node（或 `AI_STUDIO_NODE` 绝对路径）、该脚本可解析的锁定版 `playwright-core`（当前在 devDependencies）、匹配的浏览器缓存（可指定 `PLAYWRIGHT_BROWSERS_PATH`）。如使用私有运行库，`AI_STUDIO_BROWSER_LIB` 仅传给截图子进程。联测主进程也要能解析共享库。禁止关闭 Chromium 沙箱。服务每进程只允许一个截图请求，繁忙返回 429，浏览器不可用返回 503。
