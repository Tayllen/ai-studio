import os
import time
import signal
import fcntl

from pathlib import Path

from dashboard.backend.services.job_store import JobStore
from dashboard.backend.worker.development import DevelopmentAdapter
from dashboard.backend.services import auto_resume, designs
from dashboard.backend.worker import design

from core.v4.process_lock import execution_lock, GLOBAL_LOCK
from core.v4.dependency_manager import UnsafeDeliverable
from core.v4.file_policy import UnsafeTemplate
from core.v4.acceptance_planning import PlanningIncomplete
from providers.failures import ProviderFailure
from providers.model_router import manager_planning
from providers.planning_process import PlanningCancelled
from dashboard.backend.services.planning_activity import PlanningActivity
from core.v4.model_limiter import POOL
from core.v4.model_metrics import report_metrics
from core.v4.system_config import load_config


ROOT = Path(__file__).resolve().parents[3]

WORKER_LOCK = ROOT / "dashboard/runtime/worker.lock"

STOP_REQUESTED = False


def request_stop(signum, frame):

    global STOP_REQUESTED

    STOP_REQUESTED = True

    print(
        "[Worker] 收到停止请求",
        flush=True,
    )


signal.signal(signal.SIGTERM, request_stop)
signal.signal(signal.SIGINT, request_stop)


class Worker:

    def __init__(self):

        self.store = JobStore()

        self.adapter = DevelopmentAdapter()

    def process_job(self, job):

        job_id = job["id"]

        print(
            "[Worker] 开始执行:",
            job_id,
            job["status"],
            flush=True,
        )

        try:

            if job["status"] == "planning":

                if self.store.get(job_id)["status"] == "cancel_requested":
                    self.store.finish(job_id, success=False)
                    return
                activity = PlanningActivity(self.store.db_path, job,
                                            load_config()['CODEX_PLANNING_TIMEOUT'])
                with manager_planning(activity):
                    plan = self.adapter.plan(job["requirement"])

                self.store.save_plan(
                    job_id,
                    plan,
                    project_id=job["project_id"], require_review=True,
                )

                print(
                    "[Worker] 规划结束:", self.store.get(job_id)["status"],
                    job_id,
                    flush=True,
                )

            elif job["status"] == "designing":
                design.generate(self.store, job)

            elif job["status"] == "developing":

                if self.store.set_stage(job_id):
                    self.store.finish(job_id, success=False)
                    return
                job = designs.approved_job(self.store, job)

                root = self.adapter.initialize_project(
                    job
                )

                self.store.attach_project(
                    job_id,
                    root.name,
                )

                if self.store.set_stage(job_id):
                    self.store.finish(job_id, success=False)
                    return
                result = self.adapter.execute(
                    job,
                    root,
                    control=lambda stage: self.store.set_stage(
                        job_id, stage
                    ),
                )

                self.store.finish(
                    job_id,
                    success=bool(result["success"]),
                    result=result,
                    error=None if result["success"] or result["status"] in auto_resume.WAITING
                    else {
                        "stage_waiting": None,
                        "generation_failed": "代码生成失败，尚未进入构建和测试。请查看工作流中的节点错误。",
                        "quality_failed": ("自动修复未完成：" + result["provider_issue"]["message"]
                                           if result.get("provider_issue") else "开发或质量验收未通过"),
                        "integrity_failed": "交付文件安全或完整性检查未通过，请查看任务详情。未自动覆盖文件。",
                        "environment_unavailable": "本地镜像或离线依赖未就绪，请查看验收详情",
                        "verification_incomplete": "未获得有效测试证据，禁止交付",
                    }.get(result["status"], "开发或质量验收未通过"),
                )

                print(
                    "[Worker] 项目执行结束:",
                    job_id,
                    result["status"],
                    flush=True,
                )

        except PlanningIncomplete as error:
            self.store.finish(job_id, success=False, result=error.result(), error=str(error))

        except PlanningCancelled:
            # finish resolves the existing cancel_requested state, never a retry.
            self.store.finish(job_id, success=False)

        except Exception as error:

            # 不把完整模型响应、认证信息或
            # 潜在敏感异常内容写入网页任务数据库。
            print(
                "[Worker] 执行失败:",
                job_id,
                type(error).__name__,
                flush=True,
            )

            self.store.finish(
                job_id,
                success=False,
                error=(str(error) if isinstance(error, (UnsafeDeliverable, UnsafeTemplate)) else
                       "原型超出容量限制（存储 80 KiB，另有页面、共享样式和预览上限）。未保存新版本，未放行开发；请先检查稿件大小，避免重复调用。"
                       if isinstance(error, design.PrototypeTooLarge) else
                       "原型格式或安全校验失败，未放行开发。请手动重试设计生成。"
                       if isinstance(error, design.InvalidPrototype) else
                       "设计记录与已批准内容不匹配，已阻止开发。" if isinstance(error, designs.ReviewConflict) else
                       str(error) if isinstance(error, ProviderFailure) else
                       "执行失败: " + type(error).__name__ + "，请检查本地运行记录"),
            )

    def run(self):

        print(
            "[Worker] 服务已启动",
            flush=True,
        )

        recovered = self.store.recover_interrupted()

        print(
            "[Worker] 已识别中断任务:",
            recovered,
            flush=True,
        )

        while not STOP_REQUESTED:

            # 先确认全局锁可用，再领取数据库任务。
            # 避免手动CLI正在运行时错误领取任务。
            try:

                with execution_lock(GLOBAL_LOCK):

                    if STOP_REQUESTED:
                        break

                    # Same lock as settings saves; no limit changes mid-job.
                    POOL.configure(load_config())
                    job = self.store.claim_next()

                    if job is not None:

                        self.process_job(job)

            except RuntimeError as error:

                print(
                    "[Worker] 暂时无法执行:",
                    type(error).__name__,
                    flush=True,
                )

            except Exception as error:

                print(
                    "[Worker] 队列异常:",
                    type(error).__name__,
                    flush=True,
                )

            if not STOP_REQUESTED:

                time.sleep(2)

        print(
            "[Worker] 服务已停止",
            flush=True,
        )


def main():

    os.umask(0o077)

    WORKER_LOCK.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    # 防止多个Worker进程同时执行
    with WORKER_LOCK.open("a+") as lock:

        try:

            fcntl.flock(
                lock.fileno(),
                fcntl.LOCK_EX | fcntl.LOCK_NB,
            )

        except BlockingIOError:

            raise SystemExit(
                "已有AI Studio Worker正在运行"
            )

        with report_metrics(POOL):
            Worker().run()


if __name__ == "__main__":

    main()
