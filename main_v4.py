import argparse
import json

from main_v3 import (
    new_project,
    resume_project,
)

from agents.manager.planning import ManagerPlanner
from core.v4.acceptance import plan_project

from core.v4.process_lock import execution_lock
from core.v4.dependency_manager import validate_tasks
from core.v4.storage_manager import StorageManager

from workflows.dev_workflow_v4 import run_project


def execute_project(root, retry_failed=False, *, accept_existing=False, new_release=False):

    with execution_lock(root / ".v3.lock"):

        StorageManager().check_ready()

        plan = json.loads(
            (
                root / "docs/project_v3.json"
            ).read_text(
                encoding="utf-8"
            )
        )

        ManagerPlanner().validate(plan)

        validate_tasks(plan["tasks"])

        requirement = (
            root / "docs/requirements.md"
        ).read_text(
            encoding="utf-8"
        )

        report = run_project(
            root,
            plan,
            requirement,
            retry_failed=retry_failed,
            accept_existing=accept_existing,
            new_release=new_release,
        )

        print(json.dumps(
            report,
            ensure_ascii=False,
            indent=2,
        ))

        return report["success"]


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--resume")

    parser.add_argument(
        "--retry-failed",
        action="store_true",
    )

    parser.add_argument("--accept-existing", action="store_true",
                        help="人工确认已完成文件，重新验收通过后更新旧哈希")
    parser.add_argument("--new-release", action="store_true",
                        help="即使已有同内容交付也重新验收并主动发布一个新版本")
    args = parser.parse_args()
    if (args.accept_existing or args.new_release) and not args.resume:
        parser.error("仅恢复已有项目时可以确认文件或主动重新发布")

    print("=" * 50)
    print("AI Studio V4.1")
    print("LangGraph Multi-Agent Development")
    print("GPT Business / OpenRouter")
    print("=" * 50)

    with execution_lock():

        if args.resume:

            root = resume_project(args.resume)

        else:

            root = new_project(create_plan=plan_project)

        if root is None:

            print("已取消")

            return

        try:

            success = execute_project(
                root,
                retry_failed=args.retry_failed,
                accept_existing=args.accept_existing,
                new_release=args.new_release,
            )

        except KeyboardInterrupt:

            print("任务执行中断")

            success = False

        finally:

            print("项目目录:", root)

            print(
                "恢复命令:",
                f".venv/bin/python -u main_v4.py "
                f"--resume {root.name} "
                "--retry-failed"
            )

        if not success:

            raise SystemExit(1)


if __name__ == "__main__":

    main()
