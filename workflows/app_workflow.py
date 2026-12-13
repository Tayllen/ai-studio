from core.tool_engine import run_with_tools
import time
import threading

from langgraph.graph import StateGraph, START, END

from core.state import ProjectState
from core.project import save_file, create_logger

from agents.manager import ManagerAgent
from agents.designer import DesignerAgent
from agents.frontend import FrontendAgent
from agents.backend import BackendAgent
from agents.tester import TesterAgent


# ==================================
# 统一任务执行、状态监控与成果保存
# ==================================

def execute(agent, state, task, filename):

    logger = create_logger(state["project_path"])
    started = time.monotonic()
    stopped = threading.Event()

    logger.info("[%s] 开始执行", agent.name)

    def heartbeat():
        while not stopped.wait(10):
            elapsed = time.monotonic() - started
            logger.info(
                "[%s] 执行中，已耗时 %.0f 秒",
                agent.name,
                elapsed
            )

    monitor = threading.Thread(
        target=heartbeat,
        daemon=True
    )
    monitor.start()

    try:
        result = run_with_tools(agent, task, state["project_path"])

        if not result:
            raise RuntimeError("模型返回内容为空")

        if not isinstance(result, str):
            result = str(result)

        path = save_file(
            state["project_path"],
            filename,
            result
        )

        logger.info(
            "[%s] 执行完成，耗时 %.1f 秒",
            agent.name,
            time.monotonic() - started
        )

        logger.info(
            "[%s] 成果已保存：%s",
            agent.name,
            path
        )

        return result

    except Exception:
        logger.exception(
            "[%s] 执行失败",
            agent.name
        )
        raise

    finally:
        stopped.set()
        monitor.join(timeout=1)


# ==================================
# 项目经理
# ==================================

def manager_node(state: ProjectState):

    task = f"""
    请根据用户需求制定完整的App开发方案。

    用户需求：
    {state['requirement']}

    默认技术栈：
    前端 Flutter
    后端 FastAPI
    数据库 SQLite

    如果用户指定技术栈，以用户要求为准。

    请输出：
    1. 产品需求文档
    2. 功能模块
    3. 页面清单
    4. 技术架构
    5. 数据库结构
    6. 统一API接口协议
    7. 各Agent的开发任务
    8. 项目验收标准
    """

    result = execute(
        ManagerAgent(),
        state,
        task,
        "docs/project_plan.md"
    )

    return {"plan": result}


# ==================================
# UI/UX设计师
# ==================================

def designer_node(state: ProjectState):

    task = f"""
    根据以下需求和开发方案完成UI/UX设计。

    用户需求：
    {state['requirement']}

    项目方案：
    {state['plan']}

    请输出：
    1. 页面布局
    2. 用户操作流程
    3. 视觉风格
    4. 配色与字体
    5. Design Tokens
    6. 组件规范
    7. 动画与交互
    8. 异常状态设计
    9. UI验收标准

    默认采用简约高级的苹果风格。
    用户指定风格时，以用户要求为准。
    """

    result = execute(
        DesignerAgent(),
        state,
        task,
        "design/ui_design.md"
    )

    return {"ui_design": result}


# ==================================
# 后端工程师
# ==================================

def backend_node(state: ProjectState):

    task = f"""
    根据项目经理的开发方案完成后端开发。

    用户需求：
    {state['requirement']}

    项目方案：
    {state['plan']}

    要求：
    1. 遵守统一API接口协议
    2. 实现数据库和业务逻辑
    3. 参数校验与异常处理
    4. 权限与安全控制
    5. 输出文件路径及完整代码
    6. 提供依赖及启动说明

    必须使用文件工具创建实际源代码文件。
    不得虚构实际运行结果。
    """

    result = execute(
        BackendAgent(),
        state,
        task,
        "backend/backend_code.md"
    )

    return {"backend": result}


# ==================================
# 前端工程师
# ==================================

def frontend_node(state: ProjectState):

    task = f"""
    根据项目方案和UI设计规范完成前端开发。

    用户需求：
    {state['requirement']}

    项目方案：
    {state['plan']}

    UI/UX设计方案：
    {state['ui_design']}

    要求：
    1. 严格遵守UI设计规范
    2. 遵守统一API接口协议
    3. 封装通用UI组件
    4. 实现页面及交互逻辑
    5. 处理网络请求和异常
    6. 输出文件路径及完整代码
    7. 提供依赖及运行说明

    必须使用文件工具创建实际源代码文件。
    不得虚构编译结果。
    """

    result = execute(
        FrontendAgent(),
        state,
        task,
        "frontend/frontend_code.md"
    )

    return {"frontend": result}


# ==================================
# 测试工程师
# ==================================

def tester_node(state: ProjectState):

    task = f"""
    请读取项目中的实际代码进行静态审查，并将测试用例保存到tests目录。

    用户需求：
    {state['requirement']}

    项目方案：
    {state['plan']}

    UI设计规范：
    {state['ui_design']}

    前端代码：
    {state['frontend']}

    后端代码：
    {state['backend']}

    请输出：
    1. 功能完整性检查
    2. 前后端API一致性检查
    3. UI实现检查
    4. 代码质量检查
    5. 安全问题
    6. Bug清单
    7. 修复建议
    8. 自动化测试用例

    读取真实源代码，创建自动化测试文件。当前尚未开放测试执行工具。
    所有未运行的测试标记为未执行。
    禁止虚构测试通过。
    """

    result = execute(
        TesterAgent(),
        state,
        task,
        "tests/test_report.md"
    )

    return {"test_report": result}


# ==================================
# LangGraph 工作流编排
# ==================================

def create_workflow():

    builder = StateGraph(ProjectState)

    builder.add_node("manager", manager_node)
    builder.add_node("designer", designer_node)
    builder.add_node("backend", backend_node)
    builder.add_node("frontend", frontend_node)
    builder.add_node("tester", tester_node)

    builder.add_edge(START, "manager")

    # UI设计和后端开发并行
    builder.add_edge("manager", "designer")
    builder.add_edge("manager", "backend")

    # UI设计完成后开发前端
    builder.add_edge("designer", "frontend")

    # 前后端全部完成后开始测试审查
    builder.add_edge(
        ["frontend", "backend"],
        "tester"
    )

    builder.add_edge("tester", END)

    return builder.compile()
