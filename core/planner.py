import json
from pathlib import Path

from core.llm import get_model


ROOT = Path(__file__).resolve().parent.parent


class ProjectPlanner:

    def __init__(self):
        self.stacks = json.loads(
            (ROOT / "config/tech_stacks.json")
            .read_text(encoding="utf-8")
        )

        self.model = get_model(temperature=0.1)

    def analyze(self, requirement):

        if not requirement.strip():
            raise ValueError("项目需求不能为空")

        system_prompt = """
你是AI Studio的首席软件架构师。

负责分析用户需求，识别开发目标，
并选择合理的技术架构。

支持的客户端类型：
app、web、h5、admin。

用户可以同时要求多个客户端。

规则：
1. 识别所有明确要求的开发目标。
2. 不擅自增加用户未要求的客户端。
3. 多个客户端默认共享后端和数据库。
4. 静态网页不强制使用后端。
5. 优先选择简单、稳定的技术栈。
6. 用户明确指定技术栈时优先遵守。
7. 只能选择配置中心支持的技术栈。
8. 不需要后端时backend设置为null。
9. 不需要数据库时database设置为null。
10. 只返回合法JSON，不输出解释文字。

JSON格式：

{
  "project_name": "项目名称",
  "description": "项目描述",
  "targets": ["app", "web"],
  "frontend": {
    "app": "Flutter",
    "web": "Vue"
  },
  "need_backend": true,
  "backend": "FastAPI",
  "need_database": true,
  "database": "SQLite",
  "shared_backend": true,
  "features": ["功能1", "功能2"],
  "design_style": "设计风格"
}
"""

        task = (
            "用户需求：\n"
            + requirement
            + "\n\n可用技术栈：\n"
            + json.dumps(
                self.stacks,
                ensure_ascii=False
            )
        )

        print(
            "[项目规划器] 正在分析需求...",
            flush=True
        )

        response = self.model.invoke([
            ("system", system_prompt),
            ("human", task)
        ])

        content = response.content

        if not isinstance(content, str):
            raise ValueError("模型返回了非文本内容")

        debug_path = ROOT / "logs"
        debug_path.mkdir(exist_ok=True)

        (debug_path / "planner_response.txt").write_text(
            content,
            encoding="utf-8"
        )

        plan = self.parse_json(content)
        self.validate(plan)

        print(
            "[项目规划器] 需求分析完成",
            flush=True
        )

        return plan

    def parse_json(self, text):

        text = text.strip()

        if text.startswith("```"):
            lines = text.splitlines()
            if lines[-1].strip() == "```":
                text = "\n".join(lines[1:-1])

        try:
            result = json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(
                "模型返回的JSON格式不正确，"
                "请查看logs/planner_response.txt"
            ) from e

        if not isinstance(result, dict):
            raise ValueError("项目配置必须是JSON对象")

        return result

    def validate(self, plan):

        required = [
            "project_name",
            "description",
            "targets",
            "frontend",
            "need_backend",
            "backend",
            "need_database",
            "database",
            "shared_backend",
            "features",
            "design_style"
        ]

        for key in required:
            if key not in plan:
                raise ValueError(f"缺少配置字段: {key}")

        targets = plan["targets"]

        if not isinstance(targets, list):
            raise ValueError("targets必须是数组")

        if any(not isinstance(t, str) for t in targets):
            raise ValueError("客户端类型必须是字符串")

        if len(targets) != len(set(targets)):
            raise ValueError("客户端类型重复")

        for key in [
            "need_backend",
            "need_database",
            "shared_backend"
        ]:
            if type(plan[key]) is not bool:
                raise ValueError(f"{key}必须是布尔值")

        if not isinstance(plan["frontend"], dict):
            raise ValueError("frontend必须是对象")

        if set(plan["frontend"]) != set(targets):
            raise ValueError("前端配置与开发目标不一致")

        if not targets and not plan["need_backend"]:
            raise ValueError("没有有效开发目标")

        for target in targets:

            if target not in ["app", "web", "h5", "admin"]:
                raise ValueError(
                    f"不支持的客户端类型: {target}"
                )

            framework = plan["frontend"].get(target)

            allowed = self.stacks[target]["frameworks"]

            if framework not in allowed:
                raise ValueError(
                    f"{target}不支持技术栈: {framework}"
                )

        if plan["need_backend"]:
            allowed = self.stacks["backend"]["frameworks"]
            if plan["backend"] not in allowed:
                raise ValueError("不支持的后端框架")
        elif plan["backend"] is not None:
            raise ValueError("后端配置存在冲突")

        if plan["need_database"]:
            allowed = self.stacks["database"]["engines"]
            if plan["database"] not in allowed:
                raise ValueError("不支持的数据库")
            if not plan["need_backend"]:
                raise ValueError("当前版本数据库需要后端服务")
        elif plan["database"] is not None:
            raise ValueError("数据库配置存在冲突")

        if plan["need_backend"] and len(targets) > 1:
            if not plan["shared_backend"]:
                raise ValueError("当前版本多端必须共享后端")

        if not isinstance(plan["features"], list):
            raise ValueError("features必须是数组")

        return True
