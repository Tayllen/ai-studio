from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
)

from pydantic import BaseModel, Field

from dashboard.backend.security import (
    require_control,
)

from dashboard.backend.services.model_manager import (
    public_config,
    business_catalog,
    provider_status,
    update_models,
    list_backups,
    restore_backup,
)

from dashboard.backend.services.model_catalog import (
    free_models,
)


router = APIRouter(
    prefix="/api/models"
)


class ModelUpdate(BaseModel):

    role: str

    provider: str

    model: str = Field(
        min_length=1,
        max_length=200,
    )


class ModelUpdates(BaseModel):

    agents: list[ModelUpdate] = Field(
        min_length=1,
        max_length=20,
    )


@router.get("")
def models():

    return {
        "agents": public_config(),
        "codex_models": business_catalog(),
        "providers": provider_status(),
    }


@router.get("/catalog")
def catalog():

    return free_models()


@router.get("/backups")
def backups():

    return {
        "backups": list_backups()
    }


@router.post(
    "/update",
    dependencies=[Depends(require_control)],
)
def update(request: ModelUpdates):

    try:

        return update_models([
            item.model_dump()
            for item in request.agents
        ])

    except ValueError as error:

        raise HTTPException(
            400, str(error)
        )

    except RuntimeError as error:

        raise HTTPException(
            409, str(error)
        )

    except Exception:

        raise HTTPException(
            503, "模型配置保存失败"
        )


@router.post(
    "/restore/{backup_id}",
    dependencies=[Depends(require_control)],
)
def restore(backup_id: str):

    try:

        return restore_backup(
            backup_id
        )

    except ValueError as error:

        raise HTTPException(
            400, str(error)
        )

    except FileNotFoundError:

        raise HTTPException(
            404, "备份不存在"
        )

    except RuntimeError as error:

        raise HTTPException(
            409, str(error)
        )

    except Exception:

        raise HTTPException(
            503, "模型配置恢复失败"
        )
