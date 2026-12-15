"""Metadata is public to the local dashboard. Every content read/export/action requires control."""
import sqlite3
from contextlib import contextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import BaseModel, ConfigDict, Field

from dashboard.backend.api import jobs
from dashboard.backend.security import require_control
from dashboard.backend.services import designs
from dashboard.backend.services.design_snapshot import capture, BrowserBusy, BrowserUnavailable

router = APIRouter(prefix='/api/designs')
_PROTECTED = [Depends(require_control)]
_HEADERS = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}
JobID = Annotated[str, Path(pattern=r'^job_[0-9a-f]{16}$')]


class Version(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    version: int = Field(ge=1, le=2_147_483_647)


class Preview(Version):
    page: str | None = Field(default=None, min_length=1, max_length=100)


class Action(Version):
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


class Revise(Action):
    feedback: str = Field(min_length=1, max_length=2000)


class Snapshot(Action):
    page: str = Field(min_length=1, max_length=100)
    width: Literal[390, 768, 1280]


@contextmanager
def checked():
    try:
        yield
    except designs.ReviewConflict:
        raise HTTPException(409, '设计已变化或尚未预览当前版本，请刷新后重试') from None
    except (ValueError, TypeError, KeyError, RecursionError):
        raise HTTPException(400, '原型、页面或修改意见无效') from None
    except (OSError, sqlite3.Error, BrowserUnavailable):
        raise HTTPException(503, '设计资源或截图浏览器暂不可用，请检查本地运行环境') from None
    except BrowserBusy:
        raise HTTPException(429, '正在导出其他效果图，请稍后重试') from None


@router.get('')
def list_designs(response: Response):
    response.headers.update(_HEADERS)
    with checked():
        return {'jobs': designs.index(jobs.store)}


@router.post('/{job_id}/preview', dependencies=_PROTECTED)
def preview(job_id: JobID, body: Preview, response: Response):
    response.headers.update(_HEADERS)
    with checked():
        return designs.preview(jobs.store, job_id, body.version, body.page)


@router.post('/{job_id}/approve', dependencies=_PROTECTED)
def approve(job_id: JobID, body: Action):
    with checked():
        return designs.decide(jobs.store, job_id, body.version, body.sha256)


@router.post('/{job_id}/revise', dependencies=_PROTECTED)
def revise(job_id: JobID, body: Revise):
    with checked():
        return designs.decide(jobs.store, job_id, body.version, body.sha256, feedback=body.feedback)


@router.post('/{job_id}/snapshot', dependencies=_PROTECTED)
def snapshot(job_id: JobID, body: Snapshot):
    with checked():
        view = designs.preview(jobs.store, job_id, body.version, body.page, sha256=body.sha256, mark_seen=False)
        png = capture(view['html'], body.width)
    name = f'{job_id}-v{body.version}-{body.width}.png'
    return Response(png, media_type='image/png', headers={**_HEADERS,
                    'Content-Disposition': f'attachment; filename="{name}"'})
