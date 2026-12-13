from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_skills(role, framework):

    skill_name = framework.lower().replace(" ", "-")

    path = (
        ROOT / "skills" / role
        / skill_name / "SKILL.md"
    ).resolve()

    if not path.is_relative_to(ROOT / "skills"):
        raise ValueError("非法技能路径")

    if not path.is_file():
        return ""

    return path.read_text(encoding="utf-8")
