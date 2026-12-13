import argparse
import json

from main_v3 import (
    new_project,
    resume_project,
)

from agents.manager.planning import ManagerPlanner
from core.v4.acceptance import plan_project

from core.v4.process_lock import execution_lock
from core.v4.run_control import request_cli, snapshot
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

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--resume", metavar="PROJECT", help="恢复已审批项目或已暂停的检查点")
    mode.add_argument("--pause", metavar="PROJECT", help="请求在安全边界暂停当前 CLI 运行")
    mode.add_argument("--cancel", metavar="PROJECT", help="请求取消当前 CLI 运行，保留已有文件")
    mode.add_argument("--status", metavar="PROJECT", help="只读查看节点进度和检查点")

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

    target = args.status or args.pause or args.cancel
    if target:
        if args.retry_failed:
            parser.error("控制命令不能同时重试任务")
        root = resume_project(target)
        if args.status:
            print(json.dumps(snapshot(root), ensure_ascii=False, indent=2))
        else:
            action = "pause" if args.pause else "cancel"
            if not request_cli(root, action):
                parser.error("没有可操作的 CLI 运行、请求已提交或已进入交付提交阶段")
            print("已提交请求，请用 --status 查看最终状态")
        return

    print("=" * 50)
    print("AI Studio V4.2")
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

            options = ["--resume", root.name]
            if args.retry_failed:
                options.append("--retry-failed")
            if args.new_release:
                options.append("--new-release")
            if args.accept_existing:
                options.append("--accept-existing")
            print("恢复命令:", ".venv/bin/python -u main_v4.py", *options)

        if not success:

            raise SystemExit(1)


if __name__ == "__main__":

    main()
