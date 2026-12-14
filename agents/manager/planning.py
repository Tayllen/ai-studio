import json
from pathlib import Path

from core.v4.model_limiter import LimitedModelRouter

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
确保严格符合上述权限。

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
Flutter 提供 pubspec.yaml 和 pubspec.lock，只支持 Web 离线验收，不能声称完成原生打包。
独立静态页面要有读取 HTML 内容并断言的 Python unittest，混合项目放 tests/frontend/web/ 等镜像目录。
多模块测试在 tests/ 下镜像业务目录（例如 tests/frontend/web/、tests/backend/），不得省略构建清单。
"""

        content = self.router.invoke(
            "manager", prompt
        ).strip()

        if content.startswith("```"):
            lines = content.splitlines()

            if lines[-1].strip() == "```":
                content = "\n".join(lines[1:-1])

        plan = json.loads(content)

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

        self.validate(plan)

        return plan

    def validate(self, plan):

        if not isinstance(plan, dict):
            raise ValueError("规划必须是JSON对象")

        tasks = plan["tasks"]

        if not isinstance(tasks, list) or not tasks:
            raise ValueError("没有有效开发任务")

        scopes = {
            "designer": "design/",
            "frontend_app": "frontend/app/",
            "frontend_web": "frontend/web/",
            "frontend_h5": "frontend/h5/",
            "frontend_admin": "frontend/admin/",
            "backend": "backend/",
            "tester": "tests/"
        }

        ids = [task["id"] for task in tasks]

        if len(ids) != len(set(ids)):
            raise ValueError("任务ID重复")

        files = set()

        for task in tasks:

            role = task["role"]

            if role not in scopes:
                raise ValueError("非法任务角色")

            if not task["deliverables"]:
                raise ValueError("任务缺少交付物")

            for filename in task["deliverables"]:

                path = Path(filename)

                if path.is_absolute() or ".." in path.parts:
                    raise ValueError("非法交付路径")

                filename = path.as_posix()

                if not filename.startswith(scopes[role]):
                    raise ValueError(
                        f"任务 {task['id']} 权限冲突: "
                        f"角色={role}, "
                        f"文件={filename}, "
                        f"允许目录={scopes[role]}"
                    )

                if filename in files:
                    raise ValueError("交付文件责任重复")

                files.add(filename)

            if not set(task["dependencies"]) <= set(ids):
                raise ValueError("任务依赖不存在")

        remaining = {
            t["id"]: set(t["dependencies"])
            for t in tasks
        }

        while remaining:

            ready = [
                key for key, deps in remaining.items()
                if not deps
            ]

            if not ready:
                raise ValueError("任务存在循环依赖")

            for key in ready:
                remaining.pop(key)

            for deps in remaining.values():
                deps.difference_update(ready)

        return True
