import json
from pathlib import Path

from core.planner import ProjectPlanner
from core.project import (
    create_project,
    save_file,
    create_logger
)
from core.task_scheduler import create_tasks
from workflows.dev_workflow import create_dev_workflow


def main():

    print("=" * 50)
    print("AI Studio V2 - 多端软件研发平台")
    print("支持 App / Web / H5 / Admin")
    print("=" * 50)

    requirement = input(
        "\n请输入开发需求："
    ).strip()

    if not requirement:
        return

    plan = ProjectPlanner().analyze(requirement)

    print("\n========== 项目配置 ==========")

    print(json.dumps(
        plan,
        ensure_ascii=False,
        indent=2
    ))

    tasks = create_tasks(plan)

    print("\n========== 开发任务 ==========")

    for task in tasks:

        print(
            task["id"],
            task["framework"],
            task["directory"]
        )

    confirm = input(
        "\n是否开始开发？[y/N]: "
    ).strip().lower()

    if confirm != "y":
        print("已取消")
        return

    project_id, project_path = create_project()

    root = Path(project_path)

    for task in tasks:

        (root / task["directory"]).mkdir(
            parents=True,
            exist_ok=True
        )

    save_file(
        project_path,
        "docs/requirements.md",
        requirement
    )

    save_file(
        project_path,
        "docs/project.json",
        json.dumps(
            plan,
            ensure_ascii=False,
            indent=2
        )
    )

    save_file(
        project_path,
        "docs/tasks.json",
        json.dumps(
            tasks,
            ensure_ascii=False,
            indent=2
        )
    )

    logger = create_logger(project_path)

    logger.info("项目编号：%s", project_id)
    logger.info("项目目录：%s", project_path)

    graph = create_dev_workflow(plan)

    try:

        graph.invoke(
            {
                "project_path": project_path,
                "requirement": requirement,
                "config": plan
            },
            config={
                "max_concurrency": 2,
                "recursion_limit": 100
            }
        )

        logger.info("多端代码生成及审查完成")
        logger.info("成果目录：%s", project_path)
        logger.info("尚未执行真实编译和测试")

    except KeyboardInterrupt:

        logger.warning("任务被用户中断")

    except Exception:

        logger.exception("项目执行失败")

        raise

    finally:

        print("\n项目文件位于:", project_path)


if __name__ == "__main__":
    main()
