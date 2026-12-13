from dashboard.backend.security import require_control
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field

from dashboard.backend.services.job_store import JobStore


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
def list_jobs():

    return {
        "jobs": store.list()
    }


@router.post("", status_code=201, dependencies=[Depends(require_control)])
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

    job = store.get(job_id)

    if job is None:

        raise HTTPException(
            404, "项目任务不存在"
        )

    return job


@router.post("/{job_id}/approve", dependencies=[Depends(require_control)])
def approve_job(job_id: str):

    if not store.approve(job_id):

        raise HTTPException(
            409, "当前状态不允许审批"
        )

    return store.get(job_id)


@router.post("/{job_id}/cancel", dependencies=[Depends(require_control)])
def cancel_job(job_id: str):

    if not store.cancel(job_id):

        raise HTTPException(
            409, "当前状态不允许取消"
        )

    return store.get(job_id)


@router.post(
    "/{job_id}/retry",
    dependencies=[Depends(require_control)],
)
def retry_job(job_id: str):

    if not store.retry(job_id):

        raise HTTPException(
            409, "当前状态不允许重试或队列已满"
        )

    return store.get(job_id)
