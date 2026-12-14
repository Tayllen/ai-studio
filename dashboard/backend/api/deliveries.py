"""No source bytes on public endpoints. A ZIP is complete and verified before its first byte is sent."""
import tempfile
import threading
import zipfile
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from dashboard.backend import settings
from dashboard.backend.security import require_control
from dashboard.backend.services import job_store
from dashboard.backend.services.deliveries import DeliveryCatalog, UnknownRelease
from dashboard.backend.services.release_files import InvalidRelease, UnsupportedPreview

router = APIRouter(prefix='/api/deliveries')
BASE = '/{project_id}/{release_id}'
_READS = threading.BoundedSemaphore(4)
_DOWNLOADS = threading.BoundedSemaphore(2)
_HEADERS = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}


class Preview(BaseModel):
    model_config = ConfigDict(extra='forbid')
    path: str = Field(min_length=1, max_length=1024)


@contextmanager
def _catalog():
    if not _READS.acquire(blocking=False):
        raise HTTPException(429, '交付校验繁忙，请稍后再试')
    try:
        yield DeliveryCatalog(artifacts=settings.ARTIFACT_DIR, logs=settings.DATA_ROOT / 'logs',
                              workspace=settings.WORKSPACE_DIR, jobs=job_store.DB_PATH)
    except UnknownRelease:
        raise HTTPException(404, '交付版本不存在') from None
    except UnsupportedPreview as exc:
        raise HTTPException(400, str(exc)) from None
    except InvalidRelease as exc:
        raise HTTPException(409, str(exc)) from None
    except (OSError, zipfile.BadZipFile):
        raise HTTPException(503, '无法读取或打包交付，请稍后重试') from None
    finally:
        _READS.release()


@router.get('')
def deliveries(response: Response):
    response.headers.update(_HEADERS)
    with _catalog() as catalog:
        return catalog.index()


@router.get(BASE)
def detail(project_id: str, release_id: str, response: Response):
    response.headers.update(_HEADERS)
    with _catalog() as catalog:
        return catalog.detail(project_id, release_id)


@router.post(BASE + '/preview', dependencies=[Depends(require_control)])
def preview(project_id: str, release_id: str, body: Preview, response: Response):
    response.headers.update(_HEADERS)
    with _catalog() as catalog:
        return catalog.export(project_id, release_id, preview=body.path)


class _ZipResponse(StreamingResponse):
    def __init__(self, stream, name):
        self.stream = stream
        size = stream.tell()
        stream.seek(0)
        super().__init__(iter(lambda: stream.read(256 * 1024), b''), media_type='application/zip',
                         headers={**_HEADERS, 'Content-Length': str(size),
                                  'Content-Disposition': f'attachment; filename="{name}.zip"'})

    async def __call__(self, scope, receive, send):
        # Also release the slot on a cancelled or disconnected ASGI request.
        try:
            await super().__call__(scope, receive, send)
        finally:
            _DOWNLOADS.release()
            self.stream.close()


@router.post(BASE + '/download', dependencies=[Depends(require_control)])
def download(project_id: str, release_id: str):
    if not _DOWNLOADS.acquire(blocking=False):
        raise HTTPException(429, '并发下载过多，请稍后重试')
    stream = None
    try:
        with _catalog() as catalog:
            stream = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
            with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
                catalog.export(project_id, release_id, archive=archive)
            return _ZipResponse(stream, f'{project_id}-{release_id}')
    except BaseException:
        _DOWNLOADS.release()
        if stream is not None:
            stream.close()
        raise
