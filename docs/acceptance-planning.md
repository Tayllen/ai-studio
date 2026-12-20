# 从原文到验收：新 V4 规划及责任回流

## 用户看到什么

「开发任务 → 详情」展示本轮关联数、原文行与段、场景、操作、预期、开发和测试责任、文件与方法、是否计划联调。长字段和诊断只作限长展示。请对照完整需求判断操作与预期是否正确，尤其是含多个业务规则的同一句话。**覆盖计数是结构检查，不是语义证明、代码覆盖率、实际执行结果或业务签字。**

- 新 Dashboard 规划由 Worker 强制要求 `acceptance_policy: source-v1`。项目经理首次输出可解析且任务结构、安全路径合法的规划后，服务端检查缺项。有缺项时把固定说明和相关编号退回同一角色，带原文完整重写一次。两次仍不合格：`failed`、`plan=null`、`result.status=planning_incomplete`，附 `result.review`、`result.routing`。只有人工重试才开始新一轮；重复编号、超容量等原文问题应先修正输入。取消、供应商异常、限流、超时、无效 JSON 和违规交付路径不借补漏重试。
- 保存、审批、设计绑定、授权启动和工作流再次校验。审批事务在作业库增加 `acceptance_pins(job_id, policy, source_sha256)`，绑定原文和方案，不改写已有作业。去掉策略或伪造 `ready` 不能降级。涉及界面时还需独立预览和确认设计。只有「启动开发」授权后才允许领取开发任务；重试开发不替代授权。
- 质量门禁、归档和复用复核来源与计划。新计划不读取晚到的联调补充文件。旧 `v41/v44/v44e` 记录不补写场景、审批或测试成绩。升级前备份作业库、旧程序和配置，Dashboard、Worker、前端须配套；不得用旧库覆盖新作业。V3 兼容入口不启用该规划协议。

## 经理输出和平台检查

平台保留显式行首编号（例如 `R01`、`F02`、`REQ0001`），另列原文指定的 `AC01` 等场景。无编号文字按行和句末标点生成避让原有编号的 `REQnnnn`，只给 AC 时为各项生成对应需求。受限于 512 个来源、256 个场景、100 个任务、规划文件大小。编号不代表语义拆分；大范围条款要另列多个可判断场景。未知编号、漏项、任务归属不明、测试不可发现、无依赖、缺分支或方法复用都不放行。

`acceptance_plan` 包含 `case_count` 和 `cases`，每项例如：

```json
{
  "id":"AC01", "name":"新增一条", "kind":"normal",
  "requirements":["R01"], "action":"在新建页面输入合成名称并提交一次",
  "expected":"列表中出现一条新记录",
  "development_tasks":["T01","T02"],
  "implementation_files":["frontend/web/index.html","backend/service.py"],
  "test_tasks":["T03"], "test_file":"tests/frontend/web/test_entry.py", "test_method":"test_add",
  "browser":{"module":"frontend/web","path":"index.html",
    "steps":[{"action":"fill","selector":"#name","value":"sample"},
             {"action":"click","selector":"#save"},{"action":"text","selector":"#total","value":"1"}],
    "requests":[{"key":"POST /api/items","body":{"name":"sample"}}]},
  "api_checks":[{"key":"GET /api/count","expected":{"count":0}}],
  "after_restart":[{"key":"GET /api/count","expected":{"count":1}}]
}
```

该片段不是完整方案。还需至少一条异常或边界自动化场景，以及每个真实模块的独立测试。各任务必须有标题、说明、合法角色、唯一交付路径和无环依赖。`test_file` 的 tester 必须直接或间接依赖全部被测开发任务，辅助测试任务须是其依赖。模块分配与执行共用同一算法，多模块在 `tests/` 下镜像相对目录；跨端检查可用 `tests/e2e/` 或 `tests/acceptance/` 的 Python 合同测试，不能取代产品本身所需的构建与单元测试。

逐方法证据支持 `unittest -v` 的 `test_*.py`、Go `*_test.go` 的 `TestXxx` 和对应 Node `*.test.*` / `*.spec.*` 的 TAP 名称；非 Python 的名称在执行单元内必须唯一。其他栈需要另外规划可逐条核验的合同测试和相应的原生、设备或人工证据，不能把统计数字当成逐方法结果。`manual` 仅用于必要人工项，使用 `tests/` 内的 `.md` 和 `manual:步骤号`，不能满足自动化分支要求。每条业务签署仍须匹配场景、已规划方法、预期摘要和实际观察；单纯测试通过无法代替独立代码审查、业务签署或终端证据。

## 自动编译与执行

经理不提供 `verification_suite`。平台从场景和顶层 `service_plan` 编译并在复核时逐字节比较规范化内容。上述示例的服务可以是：

```json
{"driver":"module","entry":"backend.service","bootstrap":["backend.bootstrap"],
 "health":"/health","tables":{"items":1},"simulate":{}}
```

- 网页按静态、Node 构建结果或 Flutter Web 选择入口。每个站点至少一组场景，全项目最多 12 组，每组最多 16 步，必须点击并以可见文本断言结束。只允许隔离同源 `/api/` 请求，每组最多 32 次；`requests` 按次数列全，含每次 POST 的合成对象。次数和请求体同时核对。不要使用真实凭据、个人资料、支付或外部地址。输入过滤无法识别所有敏感信息，审批前仍需人工检查。
- Python `module` 或 ASGI 入口必须来自已分配模块。先执行 `api_checks`，再真实操作页面，重启一次性服务后执行 `after_restart`（前后各 1–40 条）。有网页和服务时必须发生实际桥接请求。检查 SQLite 真实表、行数和完整性；明确无存储时必须提供顶层 `database: null` 和服务 `storage: "none"`，不允许表或初始化模块，仍做重启复核。无网页、无服务的 CLI 不创建假站点。当前驱动不能证明其他后端、其他数据库、真实第三方接口或真机已通过。
- 使用同一次质量流程中的测试证据。缺签署、环境或测试方法时禁止交付。明确重试或修复会重新核验；已通过的未变更版本只有在原始证据仍有效时才可复用，不额外跑第二套验收。详见[独立验收与签署](assurance.md)。

## 失败回流

安全摘要 `routing` 含 `kind`、`role`、`task_id`、`case_ids`、`reason`、`automatic`。已规划项目只对精确诊断路径、唯一原开发任务、匹配的场景和允许修复的源码调用原角色。每次只允许定位的文件，原子事务中重新运行完整质量门禁；最多三次，重复修复、越权、暂停、取消或未通过复验不得提交未验证变更。

仅有断言失败或联调失败编号时，交给测试负责人，不能据此改业务代码或放宽测试；映射问题回项目经理，环境缺失交运维，独立证据问题交审核或测试，歧义交人工。历史无规划的独立源码保留其原受限路径，受管理项目不能因丢失规划而回退到该路径。只有通过全部门禁才能交付。
