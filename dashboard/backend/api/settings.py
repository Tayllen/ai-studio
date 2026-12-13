from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
)

from pydantic import BaseModel

from dashboard.backend.security import (
    require_control,
)

from dashboard.backend.services.settings_manager import (
    overview,
    update_settings,
    restore_settings,
)


router = APIRouter(
    prefix="/api/settings",
    dependencies=[Depends(require_control)],
)


class SettingsUpdate(BaseModel):

    config: dict

    revision: str


class RestoreRequest(BaseModel):

    revision: str


@router.get("")
def settings():

    return overview()


@router.post("/save")
def save(request: SettingsUpdate):

    try:

        return update_settings(
            request.config,
            request.revision,
        )

    except ValueError as error:

        raise HTTPException(400, str(error))

    except RuntimeError as error:

        raise HTTPException(409, str(error))


@router.post("/restore/{backup_id}")
def restore(backup_id: str, request: RestoreRequest):

    try:

        return restore_settings(
            backup_id,
            request.revision,
        )

    except FileNotFoundError:

        raise HTTPException(404, "备份不存在")

    except ValueError as error:

        raise HTTPException(400, str(error))

    except RuntimeError as error:

        raise HTTPException(409, str(error))
