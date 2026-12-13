import json
from pathlib import Path
from typing import TypedDict

from langgraph.graph import StateGraph, START, END

from core.skill_loader import load_skills
from core.task_scheduler import create_tasks
from core.tool_engine import run_with_tools
from core.project import save_file, create_logger

from agents.manager import ManagerAgent
from agents.designer import DesignerAgent
from agents.frontend import FrontendAgent
from agents.backend import BackendAgent
from agents.tester import TesterAgent


class DevState(TypedDict):
    project_path: str
    requirement: str
    config: dict
    plan: str
    design: str
    test_report: str


def text_task(agent, task):

    response = agent.model.invoke([
        ("system", agent.prompt),
        ("human", task)
    ])

    if not isinstance(response.content, str):
        raise RuntimeError("模型未返回文本")

    if not response.content.strip():
        raise RuntimeError("模型返回空内容")

    return response.content


def manager_node(state):

    path = state["project_path"]
    logger = create_logger(path)

    logger.info("[项目经理] 开始规划")

    agent = ManagerAgent()

    task = f"""
根据用户需求和已确定的项目配置，
制定完整的多端开发方案。

用户需求：
{state['requirement']}

项目配置：
{json.dumps(state['config'], ensure_ascii=False)}

必须输出：
1. 产品需求文档
2. 各客户端功能划分
3. 统一API接口协议
4. 数据模型与数据库设计
5. 开发任务
6. 验收标准

不得擅自修改已确定的技术栈。
"""

    result = text_task(agent, task)

    save_file(path, "docs/project_plan.md", result)

    logger.info("[项目经理] 开发方案已保存")

    return {"plan": result}


def designer_node(state):

    path = state["project_path"]
    logger = create_logger(path)

    logger.info("[UI/UX设计师] 开始设计")

    agent = DesignerAgent()

    for target in state["config"]["targets"]:

        agent.prompt += "\n" + load_skills(
            "designer", target
        )

    task = f"""
根据以下开发方案完成多端UI/UX设计。

项目配置：
{json.dumps(state['config'], ensure_ascii=False)}

开发方案：
{state['plan']}

要求：
- 统一颜色、字体和组件规范
- 分别设计每个客户端的页面
- 根据设备调整布局及交互
- 保证多端品牌风格一致
- 给出各端UI验收标准

当前输出设计规范，不虚构实际设计稿。
"""

    result = text_task(agent, task)

    save_file(path, "design/ui_design.md", result)

    logger.info("[UI/UX设计师] 设计规范已保存")

    return {"design": result}


def make_developer_node(task_config):

    def developer_node(state):

        path = state["project_path"]
        logger = create_logger(path)

        task_id = task_config["id"]
        framework = task_config["framework"]
        role = task_config["role"]
        directory = task_config["directory"]

        logger.info(
            "[%s] 开始开发，技术栈：%s",
            task_id, framework
        )

        if role == "frontend":
            agent = FrontendAgent()
        else:
            agent = BackendAgent()

        agent.scope = directory

        agent.prompt += "\n" + load_skills(
            role, framework
        )

        design = state.get("design", "")

        task = f"""
你的当前任务：{task_id}
指定技术栈：{framework}
允许写入目录：{directory}/

项目配置：
{json.dumps(state['config'], ensure_ascii=False)}

项目开发方案：
{state['plan']}

UI设计方案：
{design}

工作要求：
1. 只负责当前分配的开发任务。
2. 遵守项目统一API接口协议。
3. 使用文件工具创建真实源代码。
4. 所有写入路径必须以{directory}/开头。
5. 创建项目入口及依赖配置文件。
6. 不允许修改其他客户端代码。
7. 尽量批量调用工具，减少重复读取。
8. 完成后返回简短的交付报告。
9. 禁止虚构测试和编译结果。
10. 指定技术栈优先于角色默认技术栈。
"""

        try:

            result = run_with_tools(
                agent, task, path
            )

            save_file(
                path,
                f"docs/{task_id}_report.md",
                result
            )

            logger.info("[%s] 开发完成", task_id)

        except Exception:

            logger.exception(
                "[%s] 开发失败", task_id
            )

            raise

        return {}

    return developer_node


def tester_node(state):

    path = state["project_path"]
    logger = create_logger(path)

    logger.info("[测试工程师] 开始多端代码审查")

    agent = TesterAgent()

    task = f"""
对以下多端项目进行静态代码审查。

项目配置：
{json.dumps(state['config'], ensure_ascii=False)}

统一开发方案：
{state['plan']}

UI设计方案：
{state.get('design', '')}

要求：
- 使用文件工具检查实际源代码
- 检查各客户端与API协议的一致性
- 检查依赖配置及程序入口
- 检查多端数据一致性
- 创建必要的测试代码
- 按客户端组织测试文件
- 将测试报告保存到tests目录
- 不要重复读取相同文件
- 不得虚构实际测试结果
"""

    result = run_with_tools(agent, task, path)

    save_file(path, "tests/test_report.md", result)

    logger.info("[测试工程师] 审查完成")

    return {"test_report": result}


def create_dev_workflow(plan):

    builder = StateGraph(DevState)

    builder.add_node("manager", manager_node)
    builder.add_node("tester", tester_node)

    builder.add_edge(START, "manager")

    targets = plan["targets"]

    if targets:

        builder.add_node("designer", designer_node)
        builder.add_edge("manager", "designer")

    tasks = create_tasks(plan)

    developer_nodes = []

    for task in tasks:

        node_id = task["id"]

        builder.add_node(
            node_id,
            make_developer_node(task)
        )

        if task["role"] == "frontend":

            builder.add_edge(
                "designer", node_id
            )

        else:

            builder.add_edge(
                "manager", node_id
            )

        developer_nodes.append(node_id)

    builder.add_edge(
        developer_nodes, "tester"
    )

    builder.add_edge("tester", END)

    return builder.compile()
