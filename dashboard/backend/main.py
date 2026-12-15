import subprocess

from fastapi import FastAPI

from fastapi.responses import FileResponse
from core.v4.model_metrics import read_metrics

from fastapi.staticfiles import StaticFiles

from dashboard.backend.settings import (
    APP_NAME,
    APP_VERSION,
    FRONTEND_DIST,
)

from dashboard.backend.collectors.system import (
    collect_system,
)

from dashboard.backend.services.projects import (
    list_projects,
)


app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
)


def service_active(name):

    try:

        result = subprocess.run(
            [
                "systemctl",
                "--user",
                "is-active",
                name,
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )

        return result.stdout.strip() == "active"

    except (OSError, subprocess.TimeoutExpired):

        return None


@app.get("/api/health")
def health():

    return {
        "status": "online",
        "name": APP_NAME,
        "version": APP_VERSION,
        "port": 7979,
    }


@app.get("/api/concurrency")
def concurrency():
    return read_metrics()


@app.get("/api/system")
def system():

    return collect_system()


@app.get("/api/projects")
def projects():

    return list_projects()


@app.get("/api/services")
def services():

    return {
        "openclaw": service_active(
            "openclaw-gateway.service"
        ),
        "docker": service_active(
            "docker.service"
        ),
        "health_monitor": service_active(
            "ai-studio-health.timer"
        ),
        "dashboard": service_active(
            "ai-studio-dashboard.service"
        ),
        "worker": service_active(
            "ai-studio-worker.service"
        ),
    }


if (FRONTEND_DIST / "assets").is_dir():

    app.mount(
        "/assets",
        StaticFiles(
            directory=FRONTEND_DIST / "assets"
        ),
        name="assets",
    )


@app.get("/")
def index():

    path = FRONTEND_DIST / "index.html"

    if path.is_file():

        return FileResponse(path)

    return {
        "status": "online",
        "frontend": "not_built",
        "message": "请先构建Vue前端",
    }


from fastapi import HTTPException

from dashboard.backend.collectors.docker import (
    collect_docker,
)

from dashboard.backend.services.agents import (
    agent_catalog,
)

from dashboard.backend.services.projects import (
    project_detail,
)


@app.get("/api/docker")
def docker_resources():

    return collect_docker()


@app.get("/api/agents")
def agents():

    return agent_catalog()


@app.get("/api/projects/{project_id}")
def project_information(project_id: str):

    try:

        return project_detail(project_id)

    except ValueError:

        raise HTTPException(
            status_code=400,
            detail="非法项目编号",
        )

    except FileNotFoundError:

        raise HTTPException(
            status_code=404,
            detail="项目不存在",
        )

    except Exception:

        raise HTTPException(
            status_code=503,
            detail="项目数据暂时无法读取",
        )


from dashboard.backend.services.lifecycle import (
    project_lifecycle,
)


@app.get("/api/projects/{project_id}/lifecycle")
def lifecycle_information(project_id: str):

    try:

        return project_lifecycle(project_id)

    except ValueError:

        raise HTTPException(
            status_code=400,
            detail="非法项目编号",
        )

    except FileNotFoundError:

        raise HTTPException(
            status_code=404,
            detail="项目不存在",
        )

    except Exception:

        raise HTTPException(
            status_code=503,
            detail="生命周期数据暂时无法读取",
        )


from dashboard.backend.api.jobs import router as jobs_router

app.include_router(jobs_router)


from dashboard.backend.api.monitoring import (
    router as monitoring_router,
)

app.include_router(monitoring_router)


from dashboard.backend.api.quality import (
    router as quality_router,
)

app.include_router(quality_router)


from dashboard.backend.api.models import (
    router as models_router,
)

app.include_router(models_router)


from dashboard.backend.api.settings import (
    router as settings_router,
)

app.include_router(settings_router)


from dashboard.backend.api.deliveries import router as deliveries_router

app.include_router(deliveries_router)

from dashboard.backend.api.designs import router as designs_router

app.include_router(designs_router)
