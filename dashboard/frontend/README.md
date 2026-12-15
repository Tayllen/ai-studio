# Vue 3 + TypeScript + Vite

This template should help get you started developing with Vue 3 and TypeScript in Vite. The template uses Vue 3 `<script setup>` SFCs, check out the [script setup docs](https://v3.vuejs.org/api/sfc-script-setup.html#sfc-script-setup) to learn more.

Learn more about the recommended Project Setup and IDE Support in the [Vue Docs TypeScript Guide](https://vuejs.org/guide/typescript/overview.html#project-setup).

## Playwright 浏览器验收（Dashboard）

`playwright-core` 固定为 1.63.0，配合 Node 原生测试运行器使用。使用本项目的 pnpm 锁文件安装开发依赖；浏览器独立预置。若本机尚无对应版本且已批准下载，可在此目录用 `pnpm exec playwright-core install chromium` 获取匹配版本。不要将浏览器二进制、操作密钥或报告提交到 Git。

- `pnpm run test:browser:check`：仅验证临时内存构建、资源和接口替身、禁回源规则，不启动浏览器，不能当成 E2E 通过。
- `pnpm run test:browser`：启动真实 Chromium（启用浏览器沙箱），加载新构建的 Dashboard。检查模型选择草稿、并发、质量报告跳过阻断、交付检索、取消授权、文本预览、ZIP 下载和异常版本阻断。页面异常、意外请求、控制台错误、缺浏览器或缺运行库均使测试失败。截图只写入未跟踪的 `test-results/dashboard-*/`。

不开放端口，固定使用 `https://studio.invalid`，浏览器请求全部由 Playwright 本地应答或拒绝；不读取真实后端、正式交付、模型或密钥。桌面场景切到窄屏检查状态，不代表所有移动端路径已验收。本套测试不执行用户生成的站点或项目脚本，不取代交付沙箱或真实后端验收。

WSL/Linux 启动失败时，先对本地缓存内对应的 `chrome-headless-shell` 执行 `ldd`。Ubuntu 22.04 的 `libnspr4.so`、`libnss3.so`、`libnssutil3.so`、`libsmime3.so` 由 `libnspr4`、`libnss3` 提供。仅对测试命令设置已获准解压的独立运行库路径；不要关闭浏览器沙箱或修改全局系统环境。

## 设计中心联测与截图环境

- `pnpm run test:design` 依次执行设计状态、模拟接口浏览器交互、Vue → FastAPI → SQLite 联测。联测通过私有管道调用 ASGI，使用临时库、一次性测试密钥和虚构书店数据；不绑定端口、不读取正式作业或调用真实模型。默认使用 `dashboard/.venv/bin/python`，可用 `DASHBOARD_PYTHON` 指向已安装 Dashboard 依赖的解释器绝对路径。
- 联测在 `test-results/design-integration-*/` 下保存对比图、三档 PNG、离线 HTML 等证据。`DESIGN_SCREENSHOTS=1` 额外保存模拟接口用例截图。联测的「成品」由同一示例 PNG 代入，只验证本机对照交互，不代表真实成品验收。
- 被测原型始终是 `sandbox=""` 的无脚本 `srcdoc`。测试页通过 CSP 禁止 Worker，使用离线浏览器、拦截请求并监控意外 Service Worker；不向不透明来源的 iframe 注入 Service Worker 访问脚本，也不忽略页面异常。
- 生产 PNG 由 `scripts/render-design.mjs` 离线生成。Dashboard 运行账号须能找到 Node（或 `AI_STUDIO_NODE` 绝对路径）、该脚本可解析的锁定版 `playwright-core`（当前在 devDependencies）、匹配的浏览器缓存（可指定 `PLAYWRIGHT_BROWSERS_PATH`）。如使用私有运行库，`AI_STUDIO_BROWSER_LIB` 仅传给截图子进程。联测主进程也要能解析共享库。禁止关闭 Chromium 沙箱。服务每进程只允许一个截图请求，繁忙返回 429，浏览器不可用返回 503。
