from typing import TypedDict


class ProjectState(TypedDict, total=False):
    project_id: str
    project_path: str

    requirement: str
    plan: str
    ui_design: str
    frontend: str
    backend: str
    test_report: str
