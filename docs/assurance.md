# 扩展验收：项目联调、终端交接和独立复核

这是隔离候选的操作指南，不是任何项目的验收记录。正常入口仍为已审批的 LangGraph 工作流。Dashboard 的重试不是授权启动；操作员不得重做审批、改任务库、编造签名或代替项目负责人点启动。下列路径和编号都是占位示例。安装 SDK、预览上传、接入设备、签名和发布分别需要明确授权。

## 1. 选择验收范围

- 已批准的 `docs/project_v3.json` 有 `acceptance_plan.cases` / `case_count`、`verification_suite` 或包含原生、微信、设备标记时，使用 `v44e`。实际源码带这些终端标记也启用；审批里有而源码缺失时阻止降级。旧 `v41` / `v44` 不作为扩展版本复用。原有测试数和禁止跳过规则仍独立生效，无法精确计数时不放行。
- 规划里用 `tasks[].requirements` 和 `prd.modules[].requirements` 声明编号。原文的行首编号（如 `R01 `、`REQ01:`、`AC01：`，1–3 个大写字母和两位数字，允许列表前缀）用于反查，正文引用不计。若原文有 AC 编号却没有相应场景、结构化规划少了原文编号、任务或文件归属无效，预检报告 `traceability`。不识别所有自由文本；未编号的需求仍要人工核对。
- `acceptance_plan` 中 1–256 个场景，`case_count` 若有须相等。每个场景有唯一 `id`、需求数组 `requirements`、`development_tasks`、`implementation_files`、`test_tasks`、`test_file`、`expected`。同前缀等宽闭区间可写 `T038-T064`。每个文件只能有一个任务负责；测试文件归 tester。额外实现文件负责人单列。关联不是运行，运行不是业务批准。未关联项会列出，交付前必须逐一解决。
- `docs/requirements.md`、规划、代码、测试和锁文件都参与源码指纹。历史审批不改写。仅对未启用 [source-v1](acceptance-planning.md) 的历史审批，若已触发扩展验收且计划未内嵌 `verification_suite`，操作员可在 `workspace/.assurance/suites/<项目ID>/<规划文件原始字节SHA256>.json` 放入经审核的同结构补充场景。它不能替代原计划或移除既有约束，变更后不能复用旧结果。

## 2. 服务、浏览器和第三方仿真

先按[依赖库存说明](offline-supply.md)准备离线包。以下为 `verification_suite` 值的合成示例，仅适用于实现了相应契约的应用：

```json
{
  "service": {
    "driver": "asgi", "entry": "backend.app.main:app",
    "bootstrap": ["backend.scripts.bootstrap"], "health": "/health",
    "simulate": {"payment": "replay"},
    "checks": [{"key":"GET /api/current", "expected":{"orders":0}}],
    "after_restart": [{"key":"GET /api/current", "expected":{"orders":1}}],
    "tables": {"orders":1}
  },
  "browsers": [{
    "module": "web", "live": ["POST /api/book"],
    "bodies": {"POST /api/book":[{"seat":1}]},
    "scenarios": [{"id":"AC01", "path":"index.html", "steps":[
      {"action":"click", "selector":"#pay"},
      {"action":"text", "selector":"#receipt", "value":"Orders: 1"}
    ]}]
  }]
}
```

- 服务在一次性 Rootless Docker 沙箱运行，禁外网，不发布宿主端口。仅复制 `backend/` 和相关 Python 依赖清单。`asgi` 使用受控离线环境中的 uvicorn，须预置与镜像相符的 wheel；`module` 传 `backend.service` 之类的模块名，服务监听容器内 `127.0.0.1:8000`。不接受宿主命令。`bootstrap` 最多三个初始化模块，在启动前按序执行一次，不随服务重启重跑。健康接口需返回 200 和可解析 JSON 或空响应。
- 仅测试模式 `STUDIO_ENV=test`，使用 `STUDIO_SQLITE` 或 `DATABASE_URL` 指定的新 SQLite，禁止指向任何现有库。`checks`、`after_restart` 各 1–40 项，GET/POST，按 `status`（默认 200）和非空 `expected` 逐字段核对 JSON，可提供 POST `body`。结束时检查 SQLite quick_check、外键一致性和指定的真实表行数；视图不能替代表。这里重启的是临时服务进程，不是 Worker、Docker 或正式服务。
- 只在隔离测试中 POST 到 `STUDIO_SIMULATOR_URL/<通道>`，请求头 `Idempotency-Key` 用 1–64 位字母、数字、下划线或短横线，正文最多 8192 字节。`payment`、`refund`、`sms`、`map`、`wechat`、`message`、`printer`、`medical` 对应支付、退款、短信、地图、微信、消息、打印和医疗接口。`success` 返回 200；`failure` 返回 422；`timeout` 延迟后返回 504；`replay` 返回两份相同事件。相同通道和键重用引用，正文改变返回 409。每个声明通道必须命中；另用接口和数据库断言核对业务影响。仅仿真通用回执，不验证厂商协议、资质、支付清算或商用合规。
- 浏览器要求已有受信 Node、playwright-core、对应 Chromium 和运行库；支持 `AI_STUDIO_NODE`、`AI_STUDIO_BROWSER_LIB`、`PLAYWRIGHT_BROWSERS_PATH`。Linux 必须支持 `/usr/bin/unshare` 用户及网络命名空间和 `/usr/bin/prlimit`。保留 Chromium 沙箱。`module` 精确匹配已构建模块，取静态副本、npm `dist/` 或兼容的 Flutter `build/web/`。有 WASM、Worker、受限 CSP 或超体积资源的站点可能不适用；不能以 HTML 存在或截图替代交互。
- 仅允许[点击验收器](project-probe.md)支持的步骤。每组 `live` 键必须真实命中，只通过继承的匿名套接字和隔离工作区 Unix 套接字到测试服务。GET 无正文；POST 默认只接受 `{}`，其他请求体须逐项写入 `bodies`，不得使用真实密钥或个人资料。组合联调必须有实际请求。点击和断言不能单独证明因果或全业务覆盖。PNG 只保存在私有质量归档，证据记录文件名和 SHA256，不随源码包分发。

## 3. 独立站：预检与项目验收分开

信任目录为 Studio 源码根下 `workspace/.assurance/`，不在业务项目里。由管理员私有维护，建议目录 0700、文件 0600；拒绝链接、非常规文件、组或其他用户可写路径。模型和项目脚本没有登记公钥或签发结果的权限。站点与签署机要分离，私钥永远不进 Worker、工程、编译站、材料包或仓库。

1. 在受控签署机为各角色准备 Ed25519 身份，将**公钥**以 SPKI DER 方式通过受控渠道登记到 `keys/<role>.der`，如 `openssl pkey -in /private/role.pem -pubout -outform DER -out /staging/role.der`。独立审查和业务验收必须使用不同密钥。Worker 用 `/usr/bin/openssl` 验签；工具版本需支持 `pkeyutl -rawin`。签署机只使用经审核的 Studio 工具和只读材料，绝不运行项目。
2. **预检**：每个终端角色单独生成就绪请求，例如在可信仓库根执行 `.venv/bin/python -I -B tools/assurance_station.py readiness android > /staging/check/request.json`。这里仅生成请求，不能证明工具已准备好。独立站实际探测后提供 `probe.log` 和 `facts.json`（`checked: true`、具体 `toolchain`），按下述步骤签署。就绪凭据有效 24 小时，不是项目结果。原生、微信、设备分别在所有相关角色就绪后才解除环境拦截。
3. **项目请求**：对冻结的受控快照执行 `.venv/bin/python -I -B tools/assurance_station.py requests PROJECT_ID /review/source`。输出请求数组，将所需的每一个对象分别保存为 `request.json`。签名绑定项目、整份源码指纹、角色和目标路径。请求清单还提供审查与业务角色；没有业务场景时不要求业务签名。代码变更后重新申请。Worker 不上传代码、扫描真机或远程调用站点。
4. **执行**：只能在另行授权的、无签署私钥、网络受控、资源受限、可销毁的独立站执行。全新 `work`、`out` 和 `source` 不可重叠。下例为模板，按具体角色选参数；不允许在 Worker 上设置站点开关。站点要提供授权工具链、受控 PATH、离线依赖、测试账号和测试设备。`--allow-preview` 仅在明确同意微信预览上传后使用。

```sh
STUDIO_DEDICATED_STATION=1 .venv/bin/python -I -B tools/assurance_station.py run \
  /handoff/request.json /review/source /scratch/work /scratch/out
# Flutter 真机测试另加 --serial DEVICE_ID；微信编译预览另加 --allow-preview
```

5. **检查产物**：`run` 只产生未签材料，含 `request.json`、`facts.json`、`run.log` 等。Android 用 Flutter debug APK 和 apksigner 校验，不是商店发布包；iOS 需要 Mac、Xcode 和合法签名环境，检查签名归档与 IPA 结构，操作员另行核实导出包和安装结果。材料名为 `application.apk` / `application.ipa`。Flutter 真机用 `device_android` / `device_ios`，核对选定的物理设备与平台，拒绝模拟器和零测；集中测试按平台分派复制到对应 App 临时工程，须由该 App 的锁文件支持 `integration_test` 及所用导入。缺依赖或归属不清会失败。记录 `application` 应用根路径及 `screen.png`，每个用例双端均需通过。
6. **微信扫码**：`mini_program` 使用获准的微信开发者工具 `cli preview`，独立核对编译输出和 `preview.png`。顾客、商户分别使用各自二维码。在经授权的 Android 和 iOS 实机微信中分别扫码，核对应用身份、测试账号、目标流程和操作结果；按对应 `wechat_android` / `wechat_ios` 请求人工记录 `run.log`、`screen.png`。`facts.json` 含 `toolchain`、`physical_device: true`、对应 `os`（`android` 或 `ios`）、`passed` 正整数、`failed: 0`、`skipped: 0` 和该应用 `preview.png` 的小写十六进制 SHA256 字段 `preview_sha256`。不同二维码或不同端结果不得互用。预览码、设备号和日志按敏感材料保管，过期后重新生成并复验。
7. **签署**：独立操作员只在实际复核通过后，在隔离签署机执行下例。每份材料对应唯一请求。未通过就不签发，禁止用项目自报结果、临时测试密钥或冒名签署替代真实复核。

```sh
.venv/bin/python -I -B tools/assurance_station.py seal \
  /approved/materials /private/role.pem /staging/receipts --independently-verified
```

8. 将输出的完整目录交给管理员核对，按受控流程登记为 `receipts/<slot>/{receipt.json,receipt.sig,对应材料}`。`slot` 是规范请求 JSON 的 SHA256。规范 JSON 为 UTF-8、键排序、无多余空白、无转义非 ASCII、禁止 NaN、无尾换行。凭据总材料不超过 2 GiB。禁止覆盖既有证据，续期先独立保留历史。项目凭据有效 30 天；过期、文件变动、来源错误或证据不足都不能作为新交付或复用依据。签名证明受信角色作出声明且材料一致，不能代替操作员核实实物、站点及测试真实性。

## 4. 业务与代码审查

- `review/source`：内置只读静态扫描不会调用模型，检查部分动态 SQL、动态执行、明文密钥、跳过测试等风险，不是完整审计。独立复核人另交 `review.md` 和 `facts.json`，其中 `independent` 为 true、`open_findings` 为整数 0，`domains` 逐项包含 `tenant_isolation`、`permissions`、`money`、`idempotency`、`concurrency`、`privacy`，全部为 `passed`。发现问题必须先解决，不能只签字。
- `business/cases`：独立业务验收人逐条核验真实结果。`facts.json` 的 `cases` 按已审批场景 ID 索引，每项写 `method`、`actual`（脱敏、非空）、`status` 和 `expected_sha256`（审批 `expected` 原始 UTF-8 摘要）。`business.json` 必须是整份 facts 的规范 JSON。`coverage` 可经批准将尚未关联的需求号映射到已有场景 ID 数组，不能删除已有覆盖、增造场景或自动通过。不能由平台代替业务方决定补充关系。
- Python 要匹配该文件实际运行的模块、方法和唯一的 verbose unittest 成功记录，兼容用例短说明。文档类人工场景用 `manual:<核验编号>`。设备看双端签署；Go 和 Node 仅严格识别相应 PASS / TAP 记录，其他无法证明的格式不自动放行。单个测试文件存在或总数为绿色都不等于场景通过。
- 在「编译与测试 → 质量验收 → 查看详情」核对阻塞项、场景关系、端别、审查和联调。`environment_unavailable` 先处理环境，`verification_incomplete` 补齐证据，不让生成模型自动修复或代签。新交付及复用重新校验私有质量归档、报告摘要、截图、凭据、目标和源码一致性。Dashboard 读取历史包时只核对历史清单与摘要结构，不重新运行项目或据此声称当前许可仍有效。不要删除归档或用旧备份覆盖新项目。
