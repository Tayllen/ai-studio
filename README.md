# AI Studio · V4.4 开发中（V4.3 基线）

本地 WSL 单用户环境。`main_v4.py` 和 Dashboard Worker 使用同一条 LangGraph 主图：已审批计划 → SQLite 任务领取和依赖执行 → 文件复核 → 离线构建与测试 → 有限修复 → 交付。`main_v3.py` 是兼容入口，不提供 V4.1–V4.3 的全部保护。安装依赖以 `pyproject.toml` / `uv.lock` 和 Dashboard 自己的依赖文件为准；当前要求 Python ≥ 3.13、项目 `.venv`、已配置的模型路由、Rootless Docker、D/E 挂载及磁盘余量。配置和限额见 `core/v4/config.py`。

## 额度不足时从断点继续

- [手动与自动恢复](docs/quota-resume.md)：已批准的开发和修复遇到额度不足、余额不足或临时限流时暂停；已完成任务不重做。默认手动，可在授权启动时勾选本次自动继续（最多 3 次自动领取）。暂停或取消可撤销，缺终端仍需另行授权。

## 多端分阶段开发（隔离候选）

- [一次规划、按环境分阶段执行](docs/staged-execution.md)：基础任务先做，小程序和 App 按各自就绪条件放行，跨端联验最后执行。缺终端环境时保留已有进度，不自动重试；「继续」后仍须单独授权启动。
- 阶段预估不是执行结果；基础阶段验证不能替代完整验收或交付。业务、真机及独立审查的证据要求不变。

## 通用验收规划（隔离候选）

- [新规划校验和失败回流](docs/acceptance-planning.md)：从用户原文建立编号，要求项目经理输出逐项操作、预期、开发任务及独立测试方法。首次结构缺项最多补一次；仍不完整则不生成可审批方案。审批与授权启动继续分离。
- 测试与验收共用一条 LangGraph 流程和执行证据。页面的「结构可审核」**不代表测试通过或业务验收通过**。联调由场景生成，不接受模型指定任意命令；只在诊断能唯一定位源码责任时尝试受限修复，再做全部复验。
- 旧的已批准方案不自动改写；原型审批、历史结果、离线依赖和独立签署仍按原规则核验。新旧 Dashboard、Worker 与前端须配套部署，本节不表示已上线。

## 三阶段扩展验收（隔离候选）

- [离线依赖库存](docs/offline-supply.md)：按锁文件、固定版本及镜像 ID 自动导入已批准库存，缺失或不匹配就停止，不自行联网下载。
- [项目浏览器](docs/project-probe.md)和[服务联调](docs/assurance.md)：真实 Chromium 点击、受限接口桥、一次性 Python 服务与 SQLite、重启复查和八类仿真通道。Dashboard 自身的 UI 回归不替代项目验收。
- [终端和业务验收](docs/assurance.md)：按应用和系统分派至独立站，检查带签名的原生、微信、设备、代码审查与业务证据。识别任务或通过预检不表示跑过真机、完成业务验收或可以上线。

## V4.4 · 项目级测试门槛

- 在原始需求中明确写出项目级约束，例如「编写至少 20 个有效测试用例。禁止跳过测试。」。规划阶段把识别到的结果放在 `acceptance.test_policy`，审批前请核对。未命中此有限语法不代表已理解其他描述；复杂、分模块或多个不同下限等已识别的歧义情况不自动判为通过。该门槛仅核对测试计数，不是通用自然语言验收器；结构化业务场景另行核验，也不自动证明代码覆盖率或断言充分性。
- 使用审批输入及本次 `docs/requirements.md`，不以生成模型给出的统计为准。当前严格证据支持 Python 与静态网页合同的 Python 3.13 `unittest -v`，以成功退出、逐条 `ok`/`skipped` 和结尾汇总交叉核对；仅计入实际通过数。无跳过禁令时跳过的用例不计入最低通过数。禁止跳过时即使通过数达标，额外跳过一条也会阻断。非标准输出、复杂子测试、expected failures、超长或被截断的结果及暂不支持的技术栈，在需要严格证据时不能代为推断。文本核对不能证明一份完整伪造的测试输出是真实的。
- 构建、测试原有失败分类不变。测试进程成功但门槛未通过或证据不足时为 `verification_incomplete`，不进入模型修复，不允许交付。Dashboard「编译与测试 → 质量验收 → 查看详情」展示该次报告的门槛与原因，旧记录不补造。门槛与结果写入对应验收报告；交付摘要只保存结构化数值和判断，不附测试正文。
- 有明确门槛的项目需要 `release_v44_<源码指纹>` 证据，不能用历史 `v41` 包替代。新验收、复用与导出均检查门槛。原有历史包保留且只读展示，不能据此推断已通过新门槛。扩展验收使用更严格的 `v44e`，也须满足已有计数约束；两者都不适用时沿用 `v41`。
- Dashboard 的 Playwright 入口及 Linux 运行库说明见 [前端测试说明](dashboard/frontend/README.md)。`pnpm run test:browser:check` 不启动浏览器，`pnpm run test:browser` 才进行真实 Chromium 点击；两者均不请求生产后台。前端模拟响应不替代后端测试，亦不用于运行未受信任的生成项目。

## Dashboard · 确认与启动分开

项目操作中，**只有「开发任务 → 启动开发」需要操作密钥**。确认规划和确认设计都不会自动开工。

- 有界面：提交需求 → 生成规划 → 确认规划 → 生成原型 → 预览并确认设计 → **待启动开发** → 授权启动。
- 无设计审核：提交需求 → 生成规划 → 确认规划 → **待启动开发** → 授权启动。命令行入口的人工审批规则不变。
- `awaiting_start` 不是 Worker 可领取状态。授权框显示项目名和任务编号；仅 `POST /api/jobs/{job_id}/start` 携带本次输入的 `X-AI-Studio-Key` 和 JSON `{"updated_at":"当前任务的完整更新时间"}`。不保存密钥。服务端在同一事务内校验状态、更新时间、输入和适用的设计记录，再进入等待执行队列（`approved`）。密钥无效、任务已变化或重复提交不会再次入队；网络中断时先刷新查看实际状态。
- 暂停、继续、取消和重试不需要密钥。继续已暂停的开发、重试已失败或中断的开发只回到「待启动开发」，再次授权启动后再沿用检查点和已验证文件。规划或设计阶段重试回到相应阶段，不跳过人工确认。
- **限可信本机单用户使用。** 访问本机控制台即可提交需求、生成或修改原型、确认、暂停、取消、预览和下载交付物；规划、设计及改稿等即使不输密钥也可能产生模型费用。保留 Host/Origin 防护，不能将它当作多用户身份验证。保持回环地址监听，不向局域网或公网开放，不共享给不受信任的本地用户或程序。系统设置和模型管理的既有授权要求不变。

## V4.4 · 设计中心（Dashboard）

1. 在「开发任务」核对方案。新保存的方案若包含界面目标、前端技术、设计/前端任务或相关产物，确认规划后先由设计师生成原型，**不会直接开始开发**。既有方案不补打设计标记；无需设计审核的 Dashboard 项目直接进入「待启动开发」。
2. 打开「设计中心」，选择任务和版本，点击「预览原型」，无需操作密钥。可切换手机 390、平板 768、桌面 1280 三档宽度，按原尺寸或适应宽度浏览。每版限 1–16 屏，**入库文档上限 80 KiB**。预览时显示屏数、存储大小和大稿展开大小。这是无脚本、无外链、可切页的静态原型，不会执行实际业务或支付。
3. 对最新待确认稿输入 1–2000 字修改意见并提交，例如「保留布局，首页改用松绿色和杏色，加强荐读按钮」。每次改稿会重新调用设计师，旧稿保留，可并排对比。生成失败请从「开发任务」手动重试；等待确认时 Worker 可处理其他任务。
4. 预览最新稿后点击「确认设计」，进入「待启动开发」。如需开工请回到「开发任务」点击「启动开发」。服务端检查版本、摘要、需求、方案与预览记录。已确认或历史稿只读。开发时 `docs/approved_design.json` 作为设计、前端与测试任务的共同依据，交付核对文件摘要；这不等于验证最终画面一致。
5. 可下载离线 HTML；导出 PNG 只截取主版本选定首屏和设备视口，不是长图。确认后可选择本机 PNG 与批准稿手动对照，截图不上传、不持久保存，不做自动相似度评分。预览、改稿、确认设计及导出均不发送密钥。改稿与确认设计保留普通确认对话框。

**多屏设计的容量与兼容机制：**

- 模型仍只输出 `summary / css / screens` 明文，建议紧凑 JSON 目标 ≤64 KiB。小稿保留原格式。新稿只针对单个 `.class::before` 或 `.class::after` 装饰规则移除孤立的 `pointer-events:none` 声明，随后完整校验。其他选择器、内联样式和禁止内容不因此获准。
- 先沿用原有 80 KiB 校验和 ≤96 KiB 的有界类名缩短。仅体积问题允许进入下一步：2–16 屏的多屏稿可单列共享 CSS（≤48 KiB），其余部分含屏幕、标题、摘要、JSON 结构及空 CSS 字段仍须 ≤80 KiB。紧凑 UTF-8 总量在规范化前后均 ≤128 KiB；逐屏 HTML、安全白名单、标签数、深度、链接检查不放宽。
- 大稿由服务端将已校验的规范化 JSON 无损压缩为 `zlib-json-v1`，连同 Base64 和外层字段仍须 ≤80 KiB。模型不能提交压缩格式。读取限制输出长度，拒绝截断、尾随数据、嵌套封装及非规范内容，重新校验；压缩稿渲染 HTML 限 256 KiB。不会删屏、截断文字或自动再次调用模型。失败不发新版本，不代替人工确认。
- 已有版本不改写。新版摘要同时绑定存储内容与渲染 HTML；改稿和开发读取已验证的明文，不把压缩串发给模型。`docs/approved_design.json` 仍有 100 KiB 文件上限，须先校验文件指纹与审批信息。上线后如已产生压缩版本，旧版不能直接读取，回退前须保留新版读取能力并核对增量；不能用旧库覆盖新版本。

**运行与升级：** 版本、反馈和确认记录保存在作业库新增的 `design_reviews`、`design_versions` 表。升级前检查空闲和执行锁，备份作业库、配置、旧前端及对应代码；配套发布 Dashboard、Worker 和前端，不混用新旧服务。若已有新状态或审批记录，先停止领取并核对增量数据再回退，勿直接用旧库覆盖新作业。PNG 依赖 Dashboard 可执行的 Node、前端 `playwright-core`、匹配的 Chromium 和系统库，仅复制 dist 不够；缺少浏览器时 PNG 返回 503，HTML 预览与审批仍可用。详见 [前端联测与截图环境](dashboard/frontend/README.md)。

## V4.4 · Dashboard 项目规划与监控

- 「开发任务」创建成功取得 Job ID 后，总览、项目管理、开发任务、设计中心、Agent 中心、工作流、编译与测试、交付中心共用当前项目。不必等待工作区生成。没有本项目报告或交付时显示空状态，不沿用上一个项目的内容；原记录不会删除，可手动选回旧项目，或在交付中心选择「全部历史交付」。同源其他标签页在收到新建通知或轮询发现新编号后跟进；手动切换项目仅影响当前标签页。
- 工作流从项目经理开始。方案保存后，经理节点保留并显示绿色「已完成」，方案待审批、原型审核是独立状态，不等于批准开发。已分配的开发任务按计划中的编号、角色和依赖显示；点击节点或打开清单可查看依赖和计划文件。进入开发后，同一编号的工作区记录接替计划状态，不重复计数。阶段节点不参与执行、依赖和进度统计。
- Agent 中心保留全部角色，分别呈现阶段状态和开发分工。计划未生成或摘要不可用时不假定角色未分配；分工已知且没有开发任务时显示「未分配」。原型审核失败不会把已完成的规划或未启动的开发任务标成失败。旧项目无原型审核记录时不补造该阶段。
- 全部 8 个 Agent 的模型调用超时默认 **30 分钟（1800 秒）**。Codex 使用单次本地进程时限（包括原型设计、开发、测试代码生成、修复和命令行调用），OpenRouter 使用 SDK 请求超时。此设置不改变项目总耗时、排队、构建或测试容器的时限，也不保证服务端一定会在时限内返回。
- 仅 Dashboard 项目经理的 Codex 规划时限可通过「系统设置」单独调整（`CODEX_PLANNING_TIMEOUT`，默认 1800 秒，可设 60–3600 秒）。旧配置及完整旧备份读取时在内存补默认值，不因读取改写文件。空闲时保存后，新时限从下一次规划调用生效。
- 项目经理通过 Codex 规划时显示模型、耗时、上限和最近的客户端事件。90 秒没有新事件时提示等待，不表示断线、没有计费或模型已停止。可在「开发任务」请求取消；Worker 检测到取消后终止本次本地规划进程组。达到本地时限、输出超过安全上限（标准输出和错误输出合计 8 MiB）、模型请求超时分别提示。不会因此自动重新提交，不把不完整的方案交给审批。通过校验的方案仍需人工审批，涉及界面时还要确认设计。
- [离线监控验收](dashboard/frontend/README.md)使用虚构任务、模拟事件和真实 Chromium；进程测试和模拟时钟不代表真实服务端按时返回。首次启用此改动须另行批准，在空闲时配套更新前端、Dashboard 和 Worker。发布不应自动重试历史失败任务。

## V4.3 模型并发

- 默认上限：LangGraph 同时派发 6 个任务，模型调用全局 3 个，其中 Codex 2 个、OpenRouter 2 个。不是 6 个模型同时运行，也不允许同时占用 2+2 个请求。V4 的规划、开发和修复共享同一进程内的配额池；Worker 与 CLI 仍由执行锁互斥。可执行请求按入队顺序同时取得全局与供应商名额，一个渠道满载不会占住其他渠道的名额。
- Codex 发生明确的临时限流时降为 1，冷却期内暂停新的 Codex 请求，保留已经在途的请求。默认冷却 60 秒；若错误里有更长的有效整数 `retry_after`（最多 31 天），取较长值。冷却后由正常请求探测，成功后逐档恢复，旧的在途成功不能解除新的限流。并发池不自行额外探测或重发；余额、额度、权限错误不触发并发降档。已批准开发的等待与恢复策略独立于进程内并发池。限流状态与计数仅在当前进程内保留，真实可用并发取决于账号与服务端。
- 「系统设置」可调整三项模型上限，沿用操作密钥、版本校验、备份、执行锁和活动任务检查；单渠道不得超过全局。仅调整这三项或上述 Codex 规划时限时无需重启：Worker 在空闲轮询、领取下个任务前重读并发上限，开始规划时读取时限；其他启动配置仍需经批准重启相关服务。切勿改写进行中任务的配置。
- 「模型管理」和「系统设置」的实时面板读取 `GET /api/concurrency`。Worker 原子写入 `dashboard/runtime/model-concurrency.json`，约每秒检查变化、每 4 秒心跳，页面约每 2 秒刷新。超过 8 秒、样本损坏或没有 Worker 时显示不可用，不将失联视作空闲。面板只统计该 Worker，显示生效/配置上限、正在调用数、排队数、当前最久与上次获准时的等待、Codex 冷却与限流次数。不是全账号计量，不包含单独启动的 CLI。

## V4.3 交付中心

- 列表 `GET /api/deliveries` 只读扫描已发布目录和归档报告，不重新运行项目。支持项目搜索、同项目历史版本、复制路径、文件树、构建/测试/修复、实际路由记录及耗时。工作流时长是原线程起止时间差（可能含暂停）；流水线时长是验收至交付的记录。按项目、发布 ID、归档路径及对应版本指纹匹配，缺失值为 `—`，不会借用另一版本的数据。早期工作区外的 CLI 项目仅匹配归档里的原始路径字符串，不打开该路径。
- **成功率 = 已成功的非复用流水线 / 有效的非复用归档流水线尝试**，含失败，不按项目去重，不含生成阶段尚未进入验收的失败；无样本不显示百分比。历史示例和 CLI 交付也在归档范围内。文件数为清单条目数，不含 `manifest.json` 本身。列表最多处理 512 个版本、8192 个目录条目，归档索引和作业扫描各最多 4096 条；截断或遇到异常报告时提示统计可能不完整。列表仅查元数据，每次最多额外检查 4096 个包内目录项的文件类型、名称与大小；没有发现异常也只标待校验，历史成功率也不代表当前包仍有效。
- `GET /api/deliveries/{project_id}/{release_id}` 校验文件集合、字节数和 SHA256、验收摘要、适用的源码指纹与独立清单摘要。新交付把清单 SHA256 写到发布记录中。无独立摘要的历史包只证明内部一致性；更早的随机版本没有源码指纹。仅兼容早期清单里精确匹配空摘要的零字节 `source/.v3.lock`。缺包、文件变更、多出缓存文件、危险路径、链接或特殊文件等均会拦截导出。不会改写、清理或补齐原包。
- 上述版本路径追加 `POST /preview`（JSON `{"path":"source/…"}`）或 `POST /download`（无请求体）。两者无需密钥，仍执行本地 Host/Origin 和完整性检查。仅允许清单内 UTF-8 文本预览（≤256 KiB）。完整 ZIP 包含清单及其全部文件，校验与打包使用同一次读取，校验成功才发送；单进程最多 4 项同时读取、2 个并发下载，超过 8 MiB 的压缩包会使用临时文件。不要把密钥写进源码；路径过滤不等同于内容脱敏。SHA256 不是签名，无法防止有权限同时改写产物与全部证据的人。

## V4.2 工作流与控制

- 原入口负责规划和人工审批，Dashboard 还须单独授权启动。进入开发后 `StateGraph` 负责派发、汇总、验收、暂停和终止；生成任务是 LangGraph `@task`，不是独立线程池。按任务逐个完成并释放依赖，不用等同一层所有分支。就绪任务数量受原有 `MAX_WORKERS` 限制，编排节点另占一个执行位；实际调用再受上述模型限额约束。
- 每个完整运行使用独立 `thread_id`。`ProjectSaver` 实现同步 `BaseCheckpointSaver`，`durability=sync`；图快照与 pending writes 分别写入现有项目 `tasks.db` 中的 `lg_checkpoints`、`lg_writes`。`workflow_runs` 和 `workflow_events` 保存关联、阶段与节点时间。首次执行自动建表，不用手工迁移。任务表才是业务副作用的依据，检查点不持有需求正文、源码、完整结果或提示词。旧版无记录项目仍可读取。
- 暂停在独立的 `interrupt()` 节点落盘，继续使用 `Command(resume=...)`，不跳过审批或 V4.1 文件核验。恢复绑定执行入口、方案、需求、复核哈希与发布参数。若进程异常退出，已完成副作用以校验后的任务行为准；并行派发中断时从同一线程重建就绪集合，不按并发完成顺序重放旧结果。验收中暂停会回滚未提交修复，继续时重做验收。控制台的异常中断仍须人工重试；不要直接改数据库。
- **协作式控制，不是强杀。** 暂停/取消后停止派发，排队等待模型配额的调用会定期检查控制状态，在获配额后再次检查；已发出的模型请求或在跑的容器允许安全结束。耗时取决于当前调用。取消保留文件并结束本次运行。已进入 `delivering` 的最终提交不可暂停或取消。规划阶段可以取消，暂停仅适用于已审批项目。

控制台「开发任务 → 详情」通过服务器事件流展示最新进度、节点耗时、就绪等待、配置的路由模型名和限流排队、修复阶段及检查点。服务端每秒检查并推送变更，最近 60 条事件和 20 个检查点；不是逐 Token 推流。项目控制中的密码提示仅用于启动开发。`pause_requested` / `cancel_requested` 仅表示请求已受理，等到 `paused` / `cancelled` 才表示已停。暂停后点击继续会回到「待启动开发」，记录不清空。原「工作流」画布按既有刷新周期展示项目（含 CLI）的阶段和节点计时。无供应商用量证据时不推算 Token。

```sh
# 另开终端控制 CLI 发起的运行；控制命令不会等待执行锁
.venv/bin/python main_v4.py --status PROJECT_ID
.venv/bin/python main_v4.py --pause PROJECT_ID
.venv/bin/python main_v4.py --resume PROJECT_ID
.venv/bin/python main_v4.py --cancel PROJECT_ID
```

若原运行带 `--accept-existing` 或 `--new-release`，恢复时须保持相同参数。`--status` 可读运行摘要，`--pause` / `--cancel` 不能代替控制台管理 Worker 项目。只有成功交付返回 CLI 成功状态，暂停不是交付完成。API：`GET /api/jobs/{id}/workflow`、`GET /api/jobs/{id}/events`（SSE），`POST /api/jobs/{id}/pause`、`/resume`、`/cancel`。线上启用需要单独批准：队列空闲时构建正式 Vue 静态资源，并让 Dashboard 与 Worker 一同加载对应版本，避免新接口与旧 Worker 混用。不要重启 Docker 或 OpenClaw。

## 生成失败处理与模型目录

- 每次任务领取先严格解析 JSON；只在解析器精确定位时去掉尾逗号或无键值的空白残片，最多四处。重复键、拼接响应及无法唯一判定的结构不作猜测。先正常编译 Python，只有单行转义错误、至少两个换行、可无损往返且再编译成功时才还原一层 JSON 字符串。不会全局替换合法源码中的反斜杠。只有声明的 `__init__.py` 可以为零字节；普通空文件、纯空白、缺失、越权、已存在的未归属文件仍会拦截。所有文件校验通过后才开始写入。
- **每次领取至多一次额外模型纠正**。只有结构、缺文件、文本编码、语法等可纠正的生成问题才触发，可能产生用量。重试用同一角色和已审批上下文，附加白名单错误和行列，不附上一次原始回复。两次尝试分开计数和记日志。供应商调用异常、路径或归属违规、文件冲突不由这一层自动重试；暂停和取消信号优先。模型原始回复只存于项目的本地 `logs/tasks/`，不经过节点错误接口返回。
- `generation_failed` 表示生成阶段失败，不是测试执行失败。「开发任务 → 详情」和「工作流 → 任务详情」可看脱敏错误，旧错误也按已知格式映射。人工重试先校验已完成文件 SHA256，重新调度失败和受阻节点，依赖仍必须满足。失败后人工重试是新线程，暂停后继续沿用旧线程。正式重试会重新请求模型，不从未绑定哈希的历史日志自动写入源码。修复输出格式不代表测试断言正确；必须继续通过构建、有效测试、质量与交付核验，不自动修改测试预期。
- 「模型管理」列出独立 Codex Business 本地目录中可见的型号。`codex/default` 表示 CLI 自己选择默认模型，不代表已获得实际推理型号；OpenRouter 默认路由显示为 `openrouter/free`。配置指定 6.3 时必须命中 Business 目录中的完整标识，不能使用另一个聊天环境的授权或模型名代替。目录中没有可用型号时保持原配置，目录内容本身也不等价于成功调用。选择供应商及保存仍须操作授权、空闲队列和原有配置备份机制。没有自动调高限流。
- 本次 `config/models_v3.json` 的 8 个角色（含 `tester`）明确指定 `codex` / `gpt-6.3-astra`。每次新调用读取配置，不复用 OpenClaw 凭据，不自动回退到免费路由。其他机器请先用对应 Business 登录分别核实 CLI 版本、`codex debug models --bundled`、`codex debug models` 和 `GET /api/models`。内置目录不代表账号实际可用；真实验证可能消耗使用额度。网页刷新只读本地 Codex 缓存。
- 「模型管理 → Agent 模型分配」按供应商展示可搜索下拉菜单。Codex 可以选择 `default` 或本地可见型号；OpenRouter 保留自动路由及免费型号，在线列表异常不阻塞 Codex。历史配置中未列出的型号保留为不可新选的当前值。批量设置只填表，不会自动保存；确认后仅提交有变化的角色。保存和历史恢复均走原有的操作授权、任务状态检查和备份机制。
- 新的供应商失败只传递白名单类别、供应商及可确认的 HTTP 状态码。区分认证、权限、余额或额度、限流、超时、网络、服务、模型、请求和空响应等原因；429 本身不表示余额耗尽。供应商错误不会触发输出格式纠正。旧 `gen:provider:0:0` 无具体证据，保留通用说明，不追溯猜测；不把供应商异常正文、请求头或 stderr 回传到页面。

## 运行与恢复

```sh
.venv/bin/python main_v4.py --help
.venv/bin/python main_v4.py                       # 新需求：会调用规划模型；人工审批后才开发
.venv/bin/python main_v4.py --resume PROJECT_ID
.venv/bin/python main_v4.py --resume PROJECT_ID --retry-failed
.venv/bin/python main_v4.py --resume PROJECT_ID --accept-existing
.venv/bin/python main_v4.py --resume PROJECT_ID --new-release
```

`PROJECT_ID` 为 `workspace/` 下的项目目录名。CLI 只在指定 `--retry-failed` 时重试失败/阻塞任务，Worker 仍沿用已审批队列的重试规则。正常开发、重试及可修复的代码失败可能调用模型。离线指构建/测试容器禁网，不是说规划与开发不使用模型。

- `integrity_failed`：在「开发任务 → 详情」按任务、文件和原因核查 `issues`。`affected_tasks` 已含传递下游，不代表这些任务的文件都坏了。`unsafe_path` 表示路径未通过安全检查，即使首次开发、文件尚未生成也可能出现；`unsafe_template` 表示模板不符合空值规则。`missing` / `modified` 才表示文件缺失或与原始字节 SHA256 不符。优先从可信备份恢复，不要删除任务库来绕过检查。
- 规划保存前检查全部交付路径、任务目录及文件名冲突。生成、工作区复制、归档及下载使用同一文件策略。配置示例仅允许名为 `.env.example` 的普通文件（不能是目录或链接），上限 16 KiB，ASCII、LF 或 CRLF，至少一行 `KEY=`，可有空行。变量名须匹配 `[A-Za-z_][A-Za-z0-9_]{0,63}` 且不重复；不要填写值、注释或插值。真实 `.env`、`.env.local`、`.env.production` 等仍禁止交付。
- 若旧版仅因合法 `.env.example` 路径被拦，修复生效后无需改名、重做规划或重签设计。先核对验收环境；Dashboard 的开发重试只回到「待启动开发」，仍需本人再次授权启动。通过路径检查不代表独立的镜像、依赖和测试检查也会通过。
- `--accept-existing` 仅用于逐一审核过的**已完成**文件，包括旧项目无哈希记录。只接受本次检查到的精确内容，强制重验，通过后才更新基线；不会强制重复发布。缺失、非法空文件、链接、损坏的记录不能直接确认。未完成任务如有残留文件，先手工备份并移出目标路径再恢复。
- `environment_unavailable`：检查 `acceptance.blockers`、构建/测试报告中的镜像、依赖清单及本地缓存。`verification_incomplete`：补充可执行测试或可解析的测试结果。两者都不应靠 AI 改业务代码解决。普通代码失败可进入修复，改后再次构建、测试；回滚发现外部变更会保留现场。断电时不保证跨文件和 SQLite 的原子事务，恢复检查会拦住不一致的内容。
- 默认依据项目 ID、验收策略命名空间（`v41`、显式门槛 `v44` 或扩展验收 `v44e`）、可交付相对路径及文件 SHA256 的稳定指纹识别同一版本。包括 `docs/`、源码、依赖清单及测试；忽略任务库、运行锁、日志、常见凭据、依赖及构建缓存和链接，过滤规则见 `core/v4/file_policy.py` 和 `WorkspaceManager`。不要把密钥写入源码或需求文档。
- 普通恢复先验证任务文件，再校验已交付清单、源文件指纹与验收摘要；扩展版本还重新核对独立凭据、私有质量归档和截图；验证成功可在缺少镜像时复用，不再构建、修复或另建版本。损坏的同指纹版本会阻断，先保留现场并手工检查；不要覆盖历史产物。旧 V4 随机版本保留，不当作可复用证据。首次通过后建立 `release_<策略>_<指纹>`；`--new-release` 强制重验，同指纹已存在时另建带随机后缀的版本，普通恢复仍指向标准版本。更换工具链后若要重新验收，请显式重发。
- 产物位于 `/mnt/e/AI-Agent/artifacts/<项目>/release_*/`，含 `source/`、`reports/repair_report.json`、`manifest.json` 及 `DELIVERY.md`。这是**源代码交付**，不是生产部署或原生安装包。SHA256 用于检测不一致，不是对抗可重写全部文件者的数字签名。常驻 Worker 需另行获准并在空闲时重启才能加载新代码。

## 多模块验收边界

- 规划预检和源码扫描共用相对路径识别。`tests/` 中的依赖清单属于测试工程，不是独立应用；Flutter 的 `android/` 与其 `app/` 是原生子工程，不重复作为 Java 服务。独立 Gradle 工程和工具链预检仍保留。Flutter Web 需要 Web 入口；共享包检查 `lib` 下的 Dart 源码并执行 `flutter analyze --no-pub lib`，仍要求实际测试，不能计作 Web 制品。
- Flutter `path:` 与 npm `file:` 支持项目内独立目录的有界传递依赖。拒绝越界、别名、重叠根、循环、缺失清单和不安全链接；未实现通配工作区或任意包管理器。构建与测试在独立副本保留目录关系，以固定命令和分离的路径参数切换工作目录，不在宿主执行项目脚本。带本地包时，维护者用 `DependencyManager().inspect(module, language, project_root=root)` 覆盖关联包清单与锁文件；镜像 ID 和逐文件摘要检查不变。
- 官方 Gradle 镜像声明的 `/home/gradle/.gradle` 卷由只读空挂载覆盖，避免 `--read-only` 下额外创建可写匿名卷；Gradle 用户缓存仍在隔离的 `/workspace/.studio-deps`。
- 测试按最近的匹配模块独占分配，`tests/<模块相对路径>/` 可提供外部用例。集中 npm / Flutter 测试工程用自己的清单、锁和离线缓存，按被测模块分区；Flutter 可用 `test/<模块>/...` 或不歧义的 `test/<模块>_…_test.dart`，须声明对应本地包。独立 Python 文件合同不替代前端框架测试。无归属、零用例和无执行证据均不放行；设备 `integration_test` 不混作单元测试。文件归属只是分派，不等于真实执行或业务覆盖。
- 识别到原生安装包工程、微信小程序、Flutter 设备集成测试等需要独立验收站的目标，预检单独列出；直接运行质量门禁也不能仅凭 Web 或普通 Gradle 结果交付。安装 Web 镜像不会解除原生、设备或项目依赖缺口。未对旧任务、已审批文档或历史交付包进行迁移。

## 验收环境

```sh
.venv/bin/python -B -c 'from core.v4.acceptance import inventory; print(inventory())'
```

规划时提供本机镜像信息，审批后重新检查。`installed` 只表示本地镜像和规则可用，不证明项目依赖或测试可通过。主流程不自动下载镜像和包，不放开容器网络。没有可执行测试、全跳过或无法识别测试证据不能交付。

- Python：`compileall` 语法检查 + `unittest`。支持 `backend/requirements.txt` 配合 `tests/test_*.py` 从项目根导入 `backend`。依赖用 `name==version`；合并根目录、`backend/`、`tests/` 的直接固定依赖，匹配 Python 镜像 ID 和现有 wheel 清单，校验 SHA256 后在一次性虚拟环境 `pip --no-index` 安装、`pip check`。不自动支持动态依赖或仅提供 Poetry/uv 锁文件的环境。
- 静态网页：HTML 存在性检查 + 独立的 Python unittest 文件合同，不代表浏览器渲染或交互验收。混合项目用 `tests/frontend/web/test_page.py` 测 `frontend/web/`，不能借用后端测试。
- Go：`go build`、`go test -count=1 -v`，禁用在线模块与工具链下载。PHP：`php -l` 和实际运行 `tests/test_*.php` / `tests/*_test.php` 脚本，开启断言；脚本失败须以非零退出。两者当前按无需外网、无需额外下载的项目验收。
- 已接入但需要另备工具链与依赖：Node.js/npm（build、test，TAP/Jest/Vitest 统计）、Maven（package、Surefire）、Gradle（assemble、test）、Rust（Cargo.lock、离线 build/test）、Flutter Web（预热本地镜像 `localhost/ai-studio/flutter-web:offline`、`pubspec.lock`、Web build/test）。Flutter 原生 Android 和 iOS 仅走独立站，不由 Web 镜像验收；不支持 React Native 原生验收。不可仅凭规则已开启就宣称这些栈已实测通过。
- 测试工程师在 `tests/<模块相对路径>/` 交付测试，例如 `tests/frontend/web/app.test.js`、`tests/backend/org/demo/AppTest.java`。单一匹配模块也支持平铺的 `tests/` 测试文件。只在沙箱副本中映射位置，不修改业务源码。测试框架需按对应目录发现这些文件。

**离线包约定**：只使用可信维护者预置的缓存。Python 使用 `PythonPackageDownloader` 既有 `/mnt/e/AI-Agent/cache/python/<fingerprint>/manifest.json` 和 wheel 文件。其他支持的包由 `DependencyManager().inspect(module, language)` 给出 `cache_path` 和 `fingerprint`；在该目录提供 `manifest.json`（`fingerprint`、`image_id` 和 `files`，其中 `files` 为相对路径到 SHA256 的映射），数据放 `bundle/<相对路径>`。npm 用 `_cacache/`，Gradle 用 `caches/`，Maven 用本地仓库布局，Cargo 用 `registry/`、`git/`，Pub 用 `hosted/`、`hosted-hashes/` 或 `git/`。不允许越界路径、链接或不匹配的文件摘要。校验只证明内容与清单一致，不证明第三方依赖本身可信。Python、npm、Flutter、Gradle 可用离线库存工具封装、核对和按需导入；Maven、Cargo 仍需手工准备。

## 有边界的回归

不要盲目收集整个历史测试目录，部分旧脚本会在导入时启动真实服务调用或写正式目录。以下命令使用临时项目，模型响应固定，不调用真实付费模型：

```sh
export LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
PYTHONPATH=tests/v4:. .venv/bin/python -B -m unittest -bv test_parallel_workflow test_project_graph test_reliability test_v42 test_generation test_provider_failures test_model_concurrency test_unittest_evidence test_requirement_gate test_manager_planning test_planning_process test_design_document test_design_storage test_design_workflow test_env_templates test_local_packages test_module_acceptance test_offline_supply test_assurance test_journey
.venv/bin/python -B -m dashboard.backend.tests.test_job_store
.venv/bin/python -B -m tests.v4.test_project_detector
# Dashboard 的 FastAPI 和 Worker 的 LangGraph 分属不同虚拟环境
dashboard/.venv/bin/python -B -m unittest -bv dashboard.backend.tests.test_workflow_controls dashboard.backend.tests.test_concurrency_settings dashboard.backend.tests.test_delivery_evidence dashboard.backend.tests.test_deliveries
(cd dashboard/frontend && node tests/workflow-controls.cjs && node tests/model-picker.cjs && node tests/model-concurrency.cjs && node tests/deliveries.cjs && node tests/test-policy.cjs && node node_modules/vue-tsc/bin/vue-tsc.js -b --force)
# 如需验证打包而不改正式 dist，显式传入独立临时输出目录
(cd dashboard/frontend && node node_modules/vite/bin/vite.js build --outDir "$(mktemp -d)/dist")
# 仅在队列空闲且本机已有 Python、Alpine、Go、PHP 镜像和 requests==2.32.5 wheel 缓存时运行：
AI_STUDIO_LOCAL_DOCKER=1 .venv/bin/python -B -m unittest -bv tests.v4.test_delivery_pipeline
```

Docker 集成用例默认跳过，显式启用后持执行锁，真实校验资源限制、构建、测试和临时交付，检查容器清理。测试只读取已安装镜像和缓存，不重启常驻服务。
