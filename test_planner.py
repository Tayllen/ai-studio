import json
from pathlib import Path

from core.planner import ProjectPlanner


def main():

    print("=" * 45)
    print("AI Studio V2 - 智能项目规划器")
    print("=" * 45)

    requirement = input("\n请输入开发需求：").strip()

    if not requirement:
        print("需求不能为空")
        return

    planner = ProjectPlanner()

    try:
        plan = planner.analyze(requirement)

        print("\n========== 项目规划 ==========")
        print(json.dumps(
            plan,
            ensure_ascii=False,
            indent=2
        ))

        print("\n========== 开发任务 ==========")

        for target in plan["targets"]:
            framework = plan["frontend"][target]
            print(f"[前端] {target}: {framework}")

        if plan["need_backend"]:
            print(f"[后端] {plan['backend']}")
        else:
            print("[后端] 无需开发")

        if plan["need_database"]:
            print(f"[数据库] {plan['database']}")
        else:
            print("[数据库] 无需创建")

        output = Path("workspace/planner_test")
        output.mkdir(parents=True, exist_ok=True)

        path = output / "project.json"

        path.write_text(
            json.dumps(
                plan,
                ensure_ascii=False,
                indent=2
            ),
            encoding="utf-8"
        )

        print("\n项目配置已保存:", path.resolve())

    except Exception as e:
        print(f"\n规划失败: {type(e).__name__}: {e}")
        raise


if __name__ == "__main__":
    main()
