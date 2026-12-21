import asyncio
import json
import re
import sqlite3

from fastapi.responses import StreamingResponse
from core.v4.run_control import snapshot
from dashboard.backend.settings import WORKSPACE_DIR
from dashboard.backend.security import require_control, require_local
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, ConfigDict, Field

from dashboard.backend.services.job_store import JobStore, public_stages
from dashboard.backend.services.plan_summary import read_plan_summary


router = APIRouter(prefix="/api/jobs")

store = JobStore()


class JobRequest(BaseModel):

    title: str = Field(
        min_length=1,
        max_length=120,
    )

    requirement: str = Field(
        min_length=1,
        max_length=30000,
    )


@router.get("")
def list_jobs(monitor: bool = False):

    return {
        "jobs": store.list_for_monitor() if monitor else store.list()
    }


@router.post("", status_code=201, dependencies=[Depends(require_local)])
def create_job(request: JobRequest):

    try:

        return store.submit(
            request.title,
            request.requirement,
        )

    except ValueError:

        raise HTTPException(
            400, "项目参数无效"
        )

    except RuntimeError:

        raise HTTPException(
            409, "项目队列已满"
        )


@router.get("/{job_id}")
def get_job(job_id: str):

    try:
        job = store.get(job_id)
    except (ValueError, RecursionError, OverflowError):
        raise HTTPException(409, "任务记录不一致") from None

    if job is None:

        raise HTTPException(
            404, "项目任务不存在"
        )

    # Derived, not part of the signed plan. Live progress stays in result.stages.
    if isinstance(job.get('plan'), dict):
        try:
            from core.v4.stages import preview
            stages = public_stages(preview(job['plan']))
        except (ImportError, ValueError, TypeError, KeyError, IndexError, AttributeError,
                RecursionError, OverflowError):
            # Legacy plans may not support grouping. Keep their existing detail available.
            stages = None
        if stages is not None:
            job['stage_preview'] = stages
    return job


@router.get("/{job_id}/plan-summary")
def plan_summary(job_id: str):
    try:
        summary = read_plan_summary(store, job_id)
    except (ValueError, RecursionError, OverflowError):
        raise HTTPException(409, "任务方案记录不一致") from None
    except (sqlite3.Error, OSError):
        raise HTTPException(503, "任务方案暂不可用") from None
    if summary is None:
        raise HTTPException(404, "任务方案不存在")
    return summary


@router.post("/{job_id}/approve", dependencies=[Depends(require_local)])
def approve_job(job_id: str):

    if not store.approve(job_id):

        raise HTTPException(
            409, "当前状态不允许审批"
        )

    return store.get(job_id)


class StartRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    updated_at: str = Field(min_length=1, max_length=64)
    auto_resume: bool = False


@router.post("/{job_id}/start", dependencies=[Depends(require_control)])
def start_job(job_id: str, request: StartRequest):
    job = store.start(job_id, request.updated_at, auto_resume=request.auto_resume)
    if not job:
        raise HTTPException(409, "任务状态、方案或已确认设计已变化，请刷新后重试")
    return job


@router.post("/{job_id}/cancel", dependencies=[Depends(require_local)])
def cancel_job(job_id: str):

    if not store.cancel(job_id):

        raise HTTPException(
            409, "当前状态不允许取消"
        )

    return store.get(job_id)


@router.post(
    "/{job_id}/retry",
    dependencies=[Depends(require_local)],
)
def retry_job(job_id: str):

    if not store.retry(job_id):

        raise HTTPException(
            409, "当前状态不允许重试或队列已满"
        )

    return store.get(job_id)


@router.post("/{job_id}/pause", dependencies=[Depends(require_local)])
def pause_job(job_id: str):
    if not store.pause(job_id):
        raise HTTPException(409, "仅已授权启动且尚未提交交付的任务可以暂停")
    return store.get(job_id)


@router.post("/{job_id}/resume", dependencies=[Depends(require_local)])
def resume_job(job_id: str):
    if not store.resume(job_id):
        raise HTTPException(409, "当前状态或方案不允许恢复，或队列已满")
    return store.get(job_id)


def _workflow(job_id):
    if not re.fullmatch(r'job_[0-9a-f]{16}', job_id):
        raise HTTPException(404, "项目任务不存在")
    job = store.get(job_id)
    if not job:
        raise HTTPException(404, "项目任务不存在")
    root = WORKSPACE_DIR / job_id
    if job['project_id'] not in (None, job_id) or root.is_symlink():
        raise HTTPException(409, "项目路径无效")
    try:
        data = snapshot(root) if job['project_id'] else None
    except (sqlite3.Error, OSError):
        raise HTTPException(503, "工作流记录暂不可用")
    return {'status': job['status'], 'workflow': data}


@router.get("/{job_id}/workflow")
def workflow_job(job_id: str):
    return _workflow(job_id)


@router.get("/{job_id}/events")
async def workflow_events(job_id: str):
    first = await asyncio.to_thread(_workflow, job_id)

    async def stream():
        item, previous, idle = first, None, 0
        while True:
            payload = json.dumps(item, ensure_ascii=False, separators=(',', ':'))
            if payload != previous:
                yield 'data: ' + payload + '\n\n'
                previous, idle = payload, 0
            elif idle >= 15:
                yield ': heartbeat\n\n'
                idle = 0
            if item['status'] in ('paused', 'stage_waiting', 'quota_waiting', 'rate_waiting',
                                  'cancelled', 'failed', 'completed', 'interrupted',
                                  'awaiting_approval', 'awaiting_design', 'awaiting_start'):
                return
            await asyncio.sleep(1)
            idle += 1
            try:
                item = await asyncio.to_thread(_workflow, job_id)
            except (HTTPException, sqlite3.Error):
                return  # EventSource reconnects; the read-only snapshot remains available.

    return StreamingResponse(stream(), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})
