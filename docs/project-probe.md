# 项目点击验收器（Chromium / Playwright Core）

这是由**受信父进程**调用的单次验证器。它不打开项目目录、不监听端口、不启动项目后端。项目字节仅交给全新、断网且启用 Chromium 沙箱的浏览器上下文；Node 不导入项目模块。协议不接收宿主路径、浏览器参数、外部地址、脚本步骤、命令或函数。静态录制不算真实服务联调。

## 调用

从仓库根目录执行 `node dashboard/frontend/scripts/project-probe.cjs`。使用受控的 Node、仓库原有 `playwright-core` 和配套本地 Chromium；缺失时失败，不安装、不下载、不加 `--no-sandbox`。父进程提供已核对的运行环境及独立私有 `TMPDIR`，经 stdin 写入**一个** UTF-8 JSON 对象后关闭输入。并发读取 stdout 和可选桥，业务结果只在 stdout 产生一行 JSON；不要以退出码代替 `success` 和证据检查。

下面的合成例子从仓库根目录运行，不启动服务；输出含 PNG，接收方应私下处理，不要写到共享日志。

```sh
node - <<'JS' | node dashboard/frontend/scripts/project-probe.cjs
const html = `<button id="go">检查</button><p id="out">等待</p>
<script>document.querySelector('#go').onclick=async e=>{
  const data=await (await fetch('/api/health')).json();
  if (e.isTrusted && data.ok) document.querySelector('#out').textContent='可用';
}</script>`
process.stdout.write(JSON.stringify({
  files:{'index.html':Buffer.from(html).toString('base64')},
  scenarios:[{id:'AC01',path:'index.html',viewport:{width:390,height:844},steps:[
    {action:'click',selector:'#go'}, {action:'text',selector:'#out',value:'可用'}
  ]}],api:{'GET /api/health':{status:200,body:{ok:true}}}
}))
JS
```

### 输入约束

- 顶层仅 `files`、`scenarios` 和可选 `viewport`、`api`、`live`；对象按固定字段校验，不接受额外控制参数。stdin 最多 24 MiB，6 秒内读完。文件以虚拟相对路径为键、规范标准 base64 为值。1–256 个、单个 ≤4 MiB、总解码 ≤16 MiB。路径 ≤240 字符，段长 1–96，仅 ASCII 字母、数字、`_@-` 和非首位的点；拒绝 `..`、反斜杠、前导 `/`、隐藏段、百分号、查询和 `api/` 保留前缀。父进程仍须在读取前检查真实路径、链接、类型、大小、完整性与敏感文件，不能把项目根目录打包发送。
- 允许 HTML、CSS、JS/MJS、JSON、webmanifest、PNG/JPEG/GIF/WebP/SVG/ICO、WOFF/WOFF2/TTF/OTF；按请求资源类型交付，不把任意文件当成脚本/页面。图片最多 64，单个 ≤2 MiB；常见栅格头宽高 1–4096、合计不超过 33,554,432 像素，ICO 最多 16 项按 256×256 计，SVG 只作图像且 ≤256 KiB。这是入参预筛，不是完整的解码器、矢量复杂度或动画帧预算。禁止 data/blob 资源、内嵌框架、Worker 和动态代码求值；依赖这些能力或 WASM 动态编译的站点不能据此宣称已通过。
- `scenarios` 1–8 个，`id` 唯一，1–64 位、首字符 ASCII 字母数字，其余可含 `_`、`-`，`path` 必须是给定 `.html`。入口不执行 URL 拼接以外的路径解析。顶层 `viewport:{width,height}` 默认 1280×800，可按场景覆盖，整数宽 320–1440、高 240–1080，设备比例 1。不同场景不共享 Cookie、本地存储和页面。
- 每场景 1–16 个步骤。`click` 只含 `action,selector`，`fill` 和 `text` 另需字符串 `value`，最长 512、无控制字符；禁止空白断言。`fill` 只针对普通可见 input/textarea，非文件、密码或隐藏字段。只支持简单 CSS：标签、`.class`、`#id`、`[data-testid="go"]`、`[name=email]`、`[type=submit]` 等组合和空格后代选择器，最长 160、至多 6 段。须唯一匹配；不支持 XPath、伪类、逗号、正则、`>>`、任意 Playwright 选择器引擎。没有等待、执行 JS 或上传动作。
- 每个通过场景至少有一次实际左键点击且**最后一步是 text**。要求原生受信点击落在指定元素的事件路径上；禁用按钮或遮挡不会强制点击。文本断言是可见 `innerText` 合并空白后**精确相等**，并检查视口命中、透明度和可见文本框，最后一步在截图前后复查。动态变化可短暂等待。请把断言放在明确的状态元素上，避免整页、动画或超长滚动块。通过证明给定输入下发生了点击并观察到预期结果，不证明后果由点击唯一引起，也不等于业务全覆盖、人工视觉复核或原生设备测试。

### API 与可选继承桥

`api` 是请求键到 `{status,body}` 的固定脱敏 JSON 响应映射；状态限 2xx、4xx、5xx，204/205 的 body 必须为 null，不接受重定向或自定义响应头。`live` 是独立、无重复且与 `api` 不相交的请求键数组。两者总计 ≤32。只支持同一个虚拟源内 fetch/XHR 的 `GET /api/...`、`POST /api/...` 精确键，无查询、通配符或任意 URL。GET 无请求体；POST 需 `application/json`（可带 UTF-8 charset）、≤32 KiB 的 JSON 对象。收发 JSON body 最多嵌套 12 层，拒绝保留原型键和非有限数值。

`live` 不存在或为空时不使用任何额外 FD。非空时必须同时满足 `STUDIO_LIVE_BRIDGE=1` 和 `STUDIO_BRIDGE_FD` 为 ≥3 的实际十进制继承套接字号。父端可用 `socket.socketpair()`，在 `Popen` 中设置 `pass_fds=(child.fileno(),)` 并将该数字写到子环境，启动后立即关闭父进程持有的 child 副本。不要假设是 3，不要使用 TCP 或文件。独立线程/异步任务处理 socket，避免与 stdin/stdout 互等；同时限制父端缓冲、并发和实际操作超时。

- 一问一答、按请求到达顺序串行，每条 UTF-8 JSON 以 LF 结尾，可分片。仅发 `{"key":"GET /api/health","body":null}` 或 `{"key":"POST /api/submit","body":{"item":23}}`，不透传浏览器的主机、请求头、Cookie 或凭据。请求报文 ≤64 KiB，响应单行 ≤256 KiB，3 秒内仅回 `{"status":200,"body":{"ok":true}}` 这类固定结构的 2xx 应答。不要在协议中夹日志或预送多条应答。
- 父端负责再次按批准的精确键映射至短生命周期隔离服务；不得把 body 当目标地址、命令、路径或认证信息。只允许合成数据，逐端点验证业务参数，限制响应并脱敏，POST 必须限定在可销毁环境，不能路由到生产。页面代码可能在加载或后台主动调用任何被允许的键，不能将 `live_calls` 当作用户授权或点击因果证明。
- 桥无授权、断开、超时、格式不合规、响应过大、错误状态、额外应答或整批声明 live 却没有一次成功往返，均不能通过；不降级到静态响应。允许清单不是覆盖报告：成功往返计数不证明每个键都命中，逐端点要求由父端另记并核验。真实服务本身不由本工具启动或认证。

### 输出和证据

```json
{"success":true,"cases":[{"id":"AC01","status":"passed","clicks":1,"assertions":1,"api_calls":1,"live_calls":0,"viewport":{"width":390,"height":844},"screenshot":"<PNG base64>","sha256":"<PNG 原始字节 SHA-256 小写十六进制>"}]}
```

- `success` 只有全部通过才是 true。失败场景 `status:"failed"`、`screenshot:""`，保留已完成的计数与固定 `error` 码。不回显异常正文、页面日志、URL、选择器、填充值、接口 body 或堆栈。失败码包括 `missing_evidence`、`navigation_failed`、`action_failed`、`assertion_failed`、`page_error`、`policy_blocked`、`evidence_failed`、`bridge_failed`、`browser_failed`、`timeout`。整批失败还可能是 `invalid_input`、`bridge_unavailable` 等，`cases` 可为空。没有 JSON、超时、意外退出或任何字段不符均须失败封闭。
- 截图只取当前视口 PNG，核对签名、IHDR 尺寸和结尾，单图 ≤2 MiB，整批 ≤8 MiB 原始 PNG。父端 stdout 上限建议 12 MiB，重新匹配预期场景顺序、ID、点击/断言数、尺寸、解码和摘要。PNG 会如实显示页面内容；**未经脱敏的业务数据不得入场**。摘要用于核对传输，不是对项目行为的数字签名。截图私有保存，勿将完整 JSON 当日志。

### 隔离与运行边界

- `chromiumSandbox:true`、全新 `offline:true` 上下文、禁服务工作线程/下载/额外权限，不设置 `bypassCSP`。仅 `https://probe.invalid` 虚拟源由内存 `route.fulfill`，其余中止，不存在网络透传。CSP、浏览器限制、事件和 WebSocket 路由共同拦截外联、文件、弹窗、下载、对话框、子框架、WebRTC 等。项目自带脚本和 HTML 内联交互在浏览器执行，CSP 不给 `unsafe-eval`；受信观察器在 Chromium 独立世界运行，结构化传参，项目主世界没有 Node 绑定，不能自行上报通过。
- 每场景 ≤256 请求、≤24 API 调用、≤32 MiB 响应体总量；单场景执行 14 秒，启动 12 秒、导航 4 秒，整个子进程约 60 秒硬截止，建议父端稍长且超时清理整个进程组。不要把浏览器离线模式和浏览器沙箱等同于操作系统级网络边界、CPU/RAM 限制或抗恶意内容证明。仍需父端隔离无密钥环境、受控依赖/路径、进程与磁盘配额、禁止外网和可靠回收。卡死、崩溃、未取得证据或越权尝试不能放行。

### 定向回归

在已配置本地受控运行时的 `dashboard/frontend` 目录执行 `node --test tests/browser/project-probe.test.mjs`。只用合成 HTML/JS/录制响应和继承匿名通道，不启动服务、不访问任何真实业务项目。用例覆盖真实点击、可见文本、截图、上下文隔离、危险请求、数据上限和桥失败封闭。不能替代上层文件挑选、场景授权、真实隔离服务的端到端验收。
