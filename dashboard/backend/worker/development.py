import json
import os
import re
import uuid

from pathlib import Path

from agents.manager.planning import ManagerPlanner
from core.v4.acceptance import plan_project
from core.v4.design_review import APPROVED_FILE, digest, load_approved

from core.v4.task_store import TaskStore
from core.v4.storage_manager import StorageManager
from core.v4.process_lock import execution_lock

from workflows.dev_workflow_v4 import run_project


ROOT = Path(__file__).resolve().parents[3]

WORKSPACE = ROOT / "workspace"

MAX_PLAN_TASKS = 100


class DevelopmentAdapter:

    def validate_plan(self, plan):

        ManagerPlanner().validate(plan)

        if len(plan["tasks"]) > MAX_PLAN_TASKS:

            raise ValueError(
                "开发方案任务数量超过100个"
            )

        return plan

    def plan(self, requirement):

        StorageManager().check_ready()

        print(
            "[Manager] 开始分析需求",
            flush=True,
        )

        plan = plan_project(requirement)

        self.validate_plan(plan)

        print(
            "[Manager] 开发方案生成完成",
            flush=True,
        )

        return plan

    def write_json(self, path, data):

        temporary = path.with_name(
            path.name + "." + uuid.uuid4().hex + ".tmp"
        )

        try:

            temporary.write_text(
                json.dumps(
                    data,
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            os.replace(temporary, path)

        finally:

            temporary.unlink(missing_ok=True)

    def initialize_project(self, job):

        plan = self.validate_plan(job["plan"])

        review = plan.get('design_review')
        if review and (not job.get('approved_design') or digest(job['approved_design']) != review.get('file_sha256')):
            raise ValueError('缺少已确认的设计版本')

        job_id = job["id"]

        if not re.fullmatch(
            r"job_[a-f0-9]{16}",
            job_id,
        ):

            raise ValueError("非法开发任务编号")

        # 每个网页任务固定对应一个项目目录，
        # 防止恢复任务时重复创建项目。
        project_id = job["project_id"] or job_id

        if project_id != job_id:

            raise ValueError("项目与任务编号不一致")

        root = WORKSPACE / project_id

        if root.is_symlink():

            raise PermissionError("非法项目目录")

        if root.resolve().parent != WORKSPACE.resolve():

            raise PermissionError("项目目录越权")

        # attach_project runs only after successful initialization. Never treat a
        # missing attached workspace as a fresh job, even after manual resume.
        attached = job['project_id'] is not None or job.get('auto_thread') is not None
        if attached and (job['project_id'] != job_id or not root.is_dir()):
            raise RuntimeError("继续开发缺少原项目目录")

        if not attached and not root.exists():

            root.mkdir(mode=0o700)

        for folder in (
            "docs",
            "design",
            "frontend",
            "backend",
            "tests",
            "logs",
        ):

            path = root / folder

            if path.is_symlink():
                raise PermissionError("非法项目子目录")

            if not attached:
                path.mkdir(exist_ok=True)

        plan_path = root / "docs/project_v3.json"

        requirement_path = root / "docs/requirements.md"

        if plan_path.is_symlink() or requirement_path.is_symlink():

            raise PermissionError("非法项目配置文件")

        if attached and not all(p.is_file() for p in (plan_path, requirement_path, root / 'tasks.db')):
            raise RuntimeError("继续开发缺少原项目记录")

        if attached or plan_path.exists():

            existing = json.loads(
                plan_path.read_text(encoding="utf-8")
            )

            if existing != plan:

                raise RuntimeError(
                    "项目方案与已审批方案不一致"
                )

        else:

            self.write_json(plan_path, plan)

        if attached or requirement_path.exists():

            if requirement_path.read_text(
                encoding="utf-8"
            ) != job["requirement"]:

                raise RuntimeError(
                    "项目需求与已审批需求不一致"
                )

        else:

            requirement_path.write_text(
                job["requirement"],
                encoding="utf-8",
            )

        if review:
            reference = root / APPROVED_FILE
            if not reference.exists() and not reference.is_symlink():
                if attached or (root / 'tasks.db').exists():
                    raise ValueError('工作区内已批准设计文件缺失，禁止恢复')
                with reference.open('x', encoding='utf-8') as stream:
                    stream.write(job['approved_design'])
            load_approved(root, plan)

        if (root / "tasks.db").is_symlink():

            raise PermissionError("非法任务数据库")

        store = TaskStore(root)

        existing_ids = {
            task["id"]
            for task in store.get_tasks()
        }

        expected_ids = {
            task["id"]
            for task in plan["tasks"]
        }

        if attached and existing_ids != expected_ids:
            raise RuntimeError("继续开发的任务集合已改变")

        if not existing_ids <= expected_ids:

            raise RuntimeError(
                "任务数据库包含未审批任务"
            )

        for task in plan["tasks"]:

            if task["id"] not in existing_ids:

                store.add_task(task)

        print(
            "[Project] 工作区:",
            root,
            flush=True,
        )

        return root

    def execute(self, job, root, stage_callback=None, *, control=None):

        with execution_lock(root / ".v3.lock"):

            StorageManager().check_ready()

            plan = self.validate_plan(job["plan"])

            result = run_project(
                root,
                plan,
                job["requirement"],
                retry_failed=job.get('auto_thread') is None,
                auto_thread=job.get('auto_thread'),
                stage_callback=stage_callback,
                control=control,
            )

            return {
                **result,
                "project_id": root.name,
            }
