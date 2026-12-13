from core.project import (
    create_project,
    save_file,
    create_logger
)

from workflows.app_workflow import create_workflow


def main():

    print("=" * 48)
    print("AI Studio - AI软件研发平台")
    print("=" * 48)

    print("项目经理      READY")
    print("UI/UX设计师   READY")
    print("前端工程师    READY")
    print("后端工程师    READY")
    print("测试工程师    READY")

    print("=" * 48)

    requirement = input(
        "\n请输入App开发需求："
    ).strip()

    if not requirement:
        print("开发需求不能为空")
        return

    project_id, project_path = create_project()

    logger = create_logger(project_path)

    save_file(
        project_path,
        "docs/requirements.md",
        requirement
    )

    logger.info("项目编号：%s", project_id)
    logger.info("项目目录：%s", project_path)
    logger.info("开始自动协作工作流")

    graph = create_workflow()

    try:
        graph.invoke({
            "project_id": project_id,
            "project_path": project_path,
            "requirement": requirement
        })

        logger.info("五个Agent本轮工作全部完成")
        logger.info("成果目录：%s", project_path)
        logger.info("当前成果为设计与代码草稿")

    except KeyboardInterrupt:
        logger.warning("用户中断任务")
        logger.info("已保存的成果位于：%s", project_path)

    except Exception:
        logger.exception("项目执行失败")
        logger.info("已保存的成果位于：%s", project_path)


if __name__ == "__main__":
    main()
