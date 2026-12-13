"""按已审批的 V4 计划构建项目 DAG；SQLite 是跨进程恢复的唯一任务状态源。"""

from functools import partial
from operator import add
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

from core.v3.task_executor import TaskExecutor
from core.v4.config import MAX_WORKERS
from core.v4.acceptance import preflight
from core.v4.integrity import check_outputs
from core.v4.delivery_pipeline import DeliveryPipeline
from core.v4.dependency_manager import validate_tasks
from core.v4.model_limiter import LimitedModelRouter
from core.v4.storage_manager import StorageManager
from core.v4.task_store import TaskStore


class ProjectState(TypedDict, total=False):
    # 并发节点只合并本轮成功的任务 ID，不在图中保存模型响应、连接或凭据。
    completed: Annotated[list[str], add]
    report: dict


def _checked_tasks(store, plan):
    tasks = store.get_tasks()
    validate_tasks(tasks)
    validate_tasks(plan["tasks"])
    approved = {task["id"]: task for task in plan["tasks"]}
    fields = ("role", "title", "description", "dependencies", "deliverables")
    if len(tasks) != len(approved) or any(
        task["id"] not in approved
        or any(task[key] != approved[task["id"]][key] for key in fields)
        for task in tasks
    ):
        raise ValueError("任务数据库与已审批方案不一致")
    return tasks


def _run_graph(
    project_path, store, plan, requirement, *, deliver,
    router=None, max_workers=MAX_WORKERS, stage_callback=None, retry_failed=False,
    accept_existing=False, new_release=False,
):
    if type(max_workers) is not int or not 1 <= max_workers <= MAX_WORKERS:
        raise ValueError("非法并发数量")

    tasks = _checked_tasks(store, plan)
    reviewed, verified = {}, {}
    conflict = check_outputs(store, tasks, review=reviewed if accept_existing else None)
    if conflict:
        print("文件完整性检查未通过，受影响任务:", conflict["affected_tasks"], flush=True)
        return conflict
    if deliver:
        readiness = preflight(plan)
        can_reuse = not (new_release or accept_existing) and all(t["status"] == "completed" for t in tasks)
        if readiness["blockers"] and not can_reuse:
            return {"success": False, "status": "environment_unavailable", "acceptance": readiness}

        # 只有已校验且持有项目锁的完整运行才能恢复状态。仅生成源码时沿用调用方状态。
        store.recover_interrupted()
        if retry_failed:
            print("恢复失败任务数量:", store.retry_failed_tasks(), flush=True)
        print("数据库状态:", store.database_status(), flush=True)
        tasks = store.get_tasks()

    names = {task["id"]: f"task_{task['id']}" for task in tasks}
    if router is None:
        router = LimitedModelRouter()

    def execute(state: ProjectState, *, task):
        task_id = task["id"]
        # 图的汇合边只保证前置节点已结束，不代表它们全部成功。
        if not set(task["dependencies"]).issubset(state["completed"]):
            return {}
        if task["status"] == "completed":
            return {"completed": [task_id]}
        if task["status"] != "pending":
            return {}

        StorageManager().check_ready()
        print(f"[LangGraph] {task_id} {task['role']}", flush=True)
        try:
            # TaskExecutor 内部负责原子领取及写回，不能在图中再领取一次。
            executor = TaskExecutor(project_path, store, router=router, create_only=True)
            success = executor.execute(task, plan, requirement)
        except Exception as error:
            store.set_status(task_id, "failed", error=str(error))
            success = False

        print(f"[任务结束] {task_id} success={success}", flush=True)
        return {"completed": [task_id] if success else []}

    def summarize(state: ProjectState):
        store.mark_blocked_tasks()
        complete = [t for t in store.get_tasks() if t["status"] == "completed"]
        conflict = check_outputs(store, complete, approved=reviewed, verified=verified)
        if conflict:
            return {"report": conflict}
        summary = store.summary()
        print("最终任务状态:", summary, flush=True)
        generated = (
            set(state["completed"]) == names.keys()
            and summary == {"completed": len(tasks)}
        )
        return {
            "report": {
                "success": generated,
                "status": "generated" if generated else "generation_failed",
            }
        }

    def after_generation(state: ProjectState):
        if deliver and state["report"]["success"]:
            return "verify_and_deliver"
        return END

    def verify_and_deliver(state: ProjectState):
        if stage_callback is not None:
            stage_callback("verifying")
        print("[LangGraph] 进入质量验收与自动交付", flush=True)
        pipeline = DeliveryPipeline(expected_outputs=verified)
        options = {}
        if new_release:
            options["new_release"] = True
        if accept_existing:
            options["revalidate"] = True
        if readiness["blockers"]:
            options["blockers"] = readiness
        report = pipeline.run(Path(project_path), **options)
        if report["success"]:
            approved = {**reviewed, **report.pop("repair_hashes", {})}
            conflict = check_outputs(store, store.get_tasks(), approved=approved, save=True)
            if conflict:
                return {"report": conflict}
        return {"report": report}

    graph = StateGraph(ProjectState)
    for task in tasks:
        graph.add_node(names[task["id"]], partial(execute, task=task))
    for task in tasks:
        parents = [names[dep] for dep in task["dependencies"]]
        # 一个多源边表示等待所有依赖，不能拆成多个独立触发的边。
        graph.add_edge(parents or START, names[task["id"]])

    graph.add_node("summarize", summarize)
    graph.add_edge(list(names.values()), "summarize")
    graph.add_node("verify_and_deliver", verify_and_deliver)
    graph.add_conditional_edges(
        "summarize", after_generation, ["verify_and_deliver", END],
    )
    graph.add_edge("verify_and_deliver", END)

    app = graph.compile()
    if stage_callback is not None:
        stage_callback("developing")
    result = app.invoke(
        {"completed": []},
        config={
            "max_concurrency": max_workers,
            # 最长依赖链可能覆盖全部任务，另留汇总和验收步骤。
            "recursion_limit": len(tasks) + 5,
        },
    )
    return result["report"]


def run_workflow(
    project_path,
    store,
    plan,
    requirement,
    router=None,
    *,
    max_workers=MAX_WORKERS,
):
    """兼容仅生成源码的调用方：仍返回 bool，不触发交付。"""
    return _run_graph(
        project_path, store, plan, requirement, deliver=False,
        router=router, max_workers=max_workers,
    )["success"]


def run_project(root, plan, requirement, *, retry_failed=False, stage_callback=None,
                accept_existing=False, new_release=False):
    """CLI 与 Worker 在持有项目执行锁、校验方案后调用。"""
    return _run_graph(
        root, TaskStore(root), plan, requirement, deliver=True,
        retry_failed=retry_failed, stage_callback=stage_callback,
        accept_existing=accept_existing, new_release=new_release,
    )
