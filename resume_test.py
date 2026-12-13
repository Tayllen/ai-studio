from pathlib import Path

from workflows.app_workflow import tester_node

root = Path(__file__).resolve().parent

projects = [
    p for p in (root / "workspace").iterdir()
    if p.is_dir()
    and (p / "docs/requirements.md").is_file()
]

if not projects:
    raise RuntimeError("没有找到历史项目")

project = max(
    projects,
    key=lambda p: p.name
)

print("恢复项目:", project)

files = {
    "requirement": "docs/requirements.md",
    "plan": "docs/project_plan.md",
    "ui_design": "design/ui_design.md",
    "frontend": "frontend/frontend_code.md",
    "backend": "backend/backend_code.md"
}

state = {
    "project_id": project.name,
    "project_path": str(project)
}

for key, filename in files.items():
    path = project / filename

    if not path.is_file():
        raise RuntimeError(f"缺少文件: {filename}")

    state[key] = path.read_text(encoding="utf-8")

print("历史项目资料加载完成")
print("跳过已完成的Agent")
print("重新启动测试工程师")

tester_node(state)

print("测试Agent本轮任务结束")
print("成果目录:", project)
print("注意：当前尚未执行真实编译和测试")
