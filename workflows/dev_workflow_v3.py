from typing import TypedDict

from langgraph.graph import (
    StateGraph,
    START,
    END
)

from core.v3.task_executor import TaskExecutor


class TaskState(TypedDict, total=False):

    task: dict
    success: bool


def create_task_graph(
    executor,
    plan,
    requirement
):

    def execute_node(state):

        success = executor.execute(
            state["task"],
            plan,
            requirement
        )

        return {"success": success}

    builder = StateGraph(TaskState)

    builder.add_node(
        "execute",
        execute_node
    )

    builder.add_edge(
        START, "execute"
    )

    builder.add_edge(
        "execute", END
    )

    return builder.compile()


def run_workflow(
    project_path,
    store,
    plan,
    requirement,
    router=None
):

    executor = TaskExecutor(
        project_path,
        store,
        router=router
    )

    graph = create_task_graph(
        executor,
        plan,
        requirement
    )

    while True:

        ready = store.get_ready_tasks()

        if not ready:
            break

        for task in ready:

            print(
                "\n==========================",
                flush=True
            )

            print(
                f"{task['id']} - {task['title']}",
                flush=True
            )

            graph.invoke({
                "task": task
            })

            print(
                "项目进度:",
                store.summary(),
                flush=True
            )

    print("\n===== 本轮任务状态 =====")

    for task in store.get_tasks():

        print(
            task["id"],
            task["role"],
            task["status"],
            task["title"]
        )

        if task["error"]:
            print("  错误:", task["error"])

    summary = store.summary()

    print("\n汇总:", summary)

    if all(
        task["status"] == "completed"
        for task in store.get_tasks()
    ):

        print("所有源代码交付任务完成")
        print("尚未执行真实编译与测试")

        return True

    print("存在失败或等待依赖的任务")
    print("已完成的任务将被保留")

    return False
