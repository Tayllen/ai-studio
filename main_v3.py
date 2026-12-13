import json
import argparse
import fcntl
from pathlib import Path

from agents.manager.planning import ManagerPlanner

from core.project import create_project

from core.v3.task_store import TaskStore

from workflows.dev_workflow_v3 import run_workflow


ROOT = Path(__file__).resolve().parent

WORKSPACE = ROOT / "workspace"


def save_json(path, data):

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    path.write_text(
        json.dumps(
            data,
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )


def new_project(*, create_plan=None):

    requirement = input(
        "\n请输入软件开发需求："
    ).strip()

    if not requirement:
        return None

    print("\n[项目经理] 开始统一规划")

    plan = (create_plan or ManagerPlanner().plan)(requirement)

    print(
        json.dumps(
            plan,
            ensure_ascii=False,
            indent=2
        )
    )

    confirm = input(
        "\n确认开发方案？[y/N]: "
    ).strip().lower()

    if confirm != "y":
        return None

    project_id, project_path = create_project()

    root = Path(project_path)

    save_json(
        root / "docs/project_v3.json",
        plan
    )

    (root / "docs/requirements.md").write_text(
        requirement,
        encoding="utf-8"
    )

    store = TaskStore(root)

    for task in plan["tasks"]:
        store.add_task(task)

    print("\n项目编号:", project_id)
    print("项目目录:", root)

    return root


def resume_project(project_id):

    root = (
        WORKSPACE / project_id
    ).resolve()

    if root.parent != WORKSPACE.resolve():
        raise ValueError("非法项目编号")

    if not (
        root / "docs/project_v3.json"
    ).is_file():

        raise RuntimeError(
            "找不到V3项目配置"
        )

    return root


def execute_project(
    root,
    retry_failed=False
):

    lock_path = root / ".v3.lock"

    with lock_path.open("a") as lock:

        try:

            fcntl.flock(
                lock.fileno(),
                fcntl.LOCK_EX | fcntl.LOCK_NB
            )

        except BlockingIOError:

            raise RuntimeError(
                "该项目已有执行进程"
            )

        store = TaskStore(root)

        store.recover_interrupted()

        if retry_failed:

            for task in store.get_tasks():

                if task["status"] == "failed":

                    store.set_status(
                        task["id"],
                        "pending"
                    )

        plan = json.loads(
            (root / "docs/project_v3.json")
            .read_text(encoding="utf-8")
        )

        ManagerPlanner().validate(plan)

        requirement = (
            root / "docs/requirements.md"
        ).read_text(encoding="utf-8")

        print("当前项目:", root)

        return run_workflow(
            str(root),
            store,
            plan,
            requirement
        )


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--resume",
        help="恢复指定V3项目"
    )

    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="重新执行失败任务"
    )

    args = parser.parse_args()

    print("=" * 50)
    print("AI Studio V3")
    print("App / Web / H5 / Admin")
    print("GPT Business + OpenRouter")
    print("=" * 50)

    if args.resume:

        root = resume_project(
            args.resume
        )

    else:

        root = new_project()

    if root is None:
        print("已取消")
        return

    try:

        success = execute_project(
            root,
            retry_failed=args.retry_failed
        )

    except KeyboardInterrupt:

        print("\n执行中断")
        print("已有任务状态已保留")

        success = False

    finally:

        print("项目目录:", root)

        print(
            "恢复命令:",
            f"uv run python -u main_v3.py "
            f"--resume {root.name} --retry-failed"
        )

    if not success:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
