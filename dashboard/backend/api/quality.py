from fastapi import (
    APIRouter,
    HTTPException,
    Query,
)

from dashboard.backend.services.quality_reports import (
    list_reports,
    get_report,
)


router = APIRouter(
    prefix="/api/quality"
)


@router.get("/{project_id}")
def quality_overview(project_id: str):

    try:

        return list_reports(project_id)

    except ValueError:

        raise HTTPException(
            400, "非法项目参数"
        )

    except FileNotFoundError:

        raise HTTPException(
            404, "项目不存在"
        )

    except Exception:

        raise HTTPException(
            503, "质量报告暂时无法读取"
        )


@router.get("/{project_id}/report/{kind}")
def quality_report(
    project_id: str,
    kind: str,
    report_id: str = Query(...),
):

    try:

        return get_report(
            project_id,
            kind,
            report_id,
        )

    except ValueError:

        raise HTTPException(
            400, "非法报告参数"
        )

    except PermissionError:

        raise HTTPException(
            403, "禁止访问该报告"
        )

    except FileNotFoundError:

        raise HTTPException(
            404, "报告不存在"
        )

    except Exception:

        raise HTTPException(
            503, "报告暂时无法读取"
        )
