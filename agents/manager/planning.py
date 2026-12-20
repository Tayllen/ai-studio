import json
from pathlib import Path

from core.v4.model_limiter import LimitedModelRouter
from core.v4.dependency_manager import validate_tasks

ROOT = Path(__file__).resolve().parents[2]


class ManagerPlanner:

    def __init__(self):
        self.router = LimitedModelRouter()

    def plan(self, requirement, *, acceptance=None):

        stacks = (
            ROOT / "config/tech_stacks.json"
        ).read_text(encoding="utf-8")

        role_prompt = (
            ROOT / "prompts/manager.md"
        ).read_text(encoding="utf-8")

        schema = {
            "project_name": "项目名称",
            "targets": ["app", "web"],
            "frontend": {
                "app": "Flutter",
                "web": "Vue"
            },
            "backend": "FastAPI",
            "database": "SQLite",
            "api_contract": [],
            "tasks": [
                {
                    "id": "T001",
                    "role": "designer",
                    "title": "设计规范",
                    "description": "完成多端UI设计",
                    "dependencies": [],
                    "deliverables": [
                        "design/ui_design.md"
                    ]
                }
            ]
        }

        prompt = f"""
{role_prompt}

你是AI Studio V3的项目经理。

你负责统一需求分析、技术选型、
系统架构、API协议和开发任务拆分。

用户需求：
{requirement}

可用技术栈：
{stacks}

规则：
1. 识别用户明确要求的所有客户端。
2. 多端默认共享同一套后端。
3. 静态页面可以不需要后端。
4. 每个任务必须有明确的交付文件。
5. 不允许一个任务承担整个复杂项目。
6. 任务依赖不能出现循环。
7. 不同任务不得重复负责同一个文件。
8. 开发和测试必须是独立任务。
9. 开发阶段不进行无限自我修复。
10. 只输出合法JSON。


严格的文件交付目录权限：

designer       -> design/
frontend_app   -> frontend/app/
frontend_web   -> frontend/web/
frontend_h5    -> frontend/h5/
frontend_admin -> frontend/admin/
backend        -> backend/
tester         -> tests/

以上是程序强制执行的目录权限。

每个任务的所有deliverables都必须
以对应角色允许的目录开头。

例如：
Web前端的package.json必须位于
frontend/web/package.json。

H5的index.html必须位于
frontend/h5/index.html。

测试工程师的Python测试文件必须位于
tests/test_api.py，而不是backend/tests/。

项目经理负责统一API协议和项目规划，
这些内容直接放在规划JSON中，
不要分配给无权限的Agent写入docs目录。

输出前检查所有任务的角色和交付路径，
确保严格符合上述权限。交付路径必须是规范相对路径，不得有大小写或目录冲突。
禁止交付密钥、运行数据库、缓存、构建输出或依赖目录。
.env 和 .env.* 均禁止交付，唯一例外是 .env.example 空值模板，逐行 KEY=，不写值或注释。

允许的任务角色：
designer, frontend_app, frontend_web,
frontend_h5, frontend_admin, backend, tester

JSON结构示例：
{json.dumps(schema, ensure_ascii=False, indent=2)}
"""

        if acceptance is not None:
            prompt += "\n本机验收镜像（installed 仅代表镜像就绪）：" + json.dumps(acceptance, ensure_ascii=False)
            prompt += """
尊重用户指定的技术栈，不得把未就绪的镜像或依赖描述成已验证。
优先使用可验收的栈，每个模块都要有实际测试。Python 使用 unittest，
依赖在 requirements.txt 逐项固定 name==version，测试可位于 tests/test_*.py。
Node 使用 npm、package-lock.json、build/test 脚本，测试输出 TAP、Jest 或 Vitest 统计。
Java 选择 Maven 或 Gradle，Go 使用 go.mod，Rust 使用 Cargo.lock。
Flutter 每个应用、共享包和独立测试工程均提供 pubspec.yaml 和 pubspec.lock。Web 结果不替代独立原生、微信编译和设备验收。
多端项目一次规划全部目标，按真实依赖拆分：基础服务、Web/H5/管理端及其独立测试，微信小程序及测试，App及设备测试，最后跨端联验。
将小程序项目放在独立目录，保留 app.json、project.config.json；App 保留原生工程标记。不要把基础交付物和未就绪终端混进同一任务。
各端复用公共协议，跨端验收必须依赖相应端的开发和测试任务。不得伪造就绪状态、删掉终端或用 Web 测试代替真机。
用户提供编号验收场景时，在方案中输出 acceptance_plan.case_count 和 cases，逐一保留所有场景。
每项必须有 id、requirements（需求编号数组）、development_tasks、implementation_files、test_tasks、test_file、expected。
落实到实际任务、唯一文件归属和独立 tester，不能把跳过、计划或预计结果计为通过；禁止代替独立审查和业务验收签署。
前后端联调采用独立测试 SQLite（STUDIO_SQLITE 或 DATABASE_URL），仿真仅用测试模式下的 STUDIO_SIMULATOR_URL。
若需验证浏览器，规划具体可点击的隔离场景；禁止将宿主命令、真实用户数据、外部凭据写入方案。
独立静态页面要有读取 HTML 内容并断言的 Python unittest，混合项目放 tests/frontend/web/ 等镜像目录。
多模块测试在 tests/ 下镜像业务目录（例如 tests/frontend/web/、tests/backend/），不得省略构建清单。
"""

            from core.v4.acceptance_planning import POLICY, PlanningIncomplete, assess, instructions
            from providers.model_router import check_planning_cancelled
            prompt += instructions(requirement)

        for attempt in (1, 2):
            # Provider, cancellation, malformed JSON and unsafe deliverables are not coverage gaps.
            if acceptance is not None:
                check_planning_cancelled()
            content = self.router.invoke('manager', prompt).strip()
            if content.startswith('```'):
                lines = content.splitlines()
                if lines[-1].strip() == '```':
                    content = '\n'.join(lines[1:-1])
            plan = json.loads(content)
            self.validate(plan)
            if acceptance is None:
                break
            check_planning_cancelled()
            for key in ('acceptance', 'design_review', '_dashboard_start_sha256', 'assurance_proof',
                        'approved', 'approval', 'status', 'result', 'routing'):
                plan.pop(key, None)
            plan['acceptance_policy'] = POLICY
            review = assess(plan, requirement, attempt, generating=True)
            if review['status'] == 'ready':
                plan['acceptance'] = {'review': review}
                break
            if attempt == 2:
                raise PlanningIncomplete(review)
            # Supply only bounded server-generated diagnostics. Never re-inject a raw model reply.
            prompt += ('\n验收规划未通过，唯一一次补漏。请按原文重新输出完整方案 JSON，'
                       '修正以下所有问题，不能忽略或缩减原需求：\n'
                       + json.dumps(review['issues'], ensure_ascii=False))

        log_dir = ROOT / "logs"
        log_dir.mkdir(exist_ok=True)

        (log_dir / "manager_v3_plan.json").write_text(
            json.dumps(
                plan,
                ensure_ascii=False,
                indent=2
            ),
            encoding="utf-8"
        )

        return plan

    def validate(self, plan):

        if not isinstance(plan, dict):
            raise ValueError("规划必须是JSON对象")

        tasks = plan["tasks"]

        if not isinstance(tasks, list) or not tasks:
            raise ValueError("没有有效开发任务")

        # Planning and execution must accept exactly the same deliverables.
        return validate_tasks(tasks)
