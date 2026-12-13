from fastapi import APIRouter, HTTPException, Query

from dashboard.backend.services.runtime_logs import (
    read_logs,
)

from dashboard.backend.services.token_usage import (
    collect_token_usage,
)


router = APIRouter(
    prefix="/api/monitoring"
)


@router.get("/logs")
def logs(
    service: str = "worker",
    limit: int = Query(300, ge=1, le=2000),
):

    try:

        return {
            "service": service,
            "logs": read_logs(service, limit),
        }

    except ValueError:

        raise HTTPException(
            400, "非法日志服务"
        )

    except Exception:

        raise HTTPException(
            503, "日志暂时无法读取"
        )


@router.get("/tokens")
def tokens(
    hours: int = Query(24, ge=1, le=168),
):

    try:

        return collect_token_usage(hours)

    except Exception:

        raise HTTPException(
            503, "Token统计暂时不可用"
        )
