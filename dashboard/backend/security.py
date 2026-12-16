import os
import secrets
import hmac

from pathlib import Path

from fastapi import Request, HTTPException

from dashboard.backend.settings import DASHBOARD_ROOT


KEY_PATH = DASHBOARD_ROOT / "runtime/control.key"

ALLOWED_HOSTS = {
    "localhost:7979",
    "127.0.0.1:7979",
}

ALLOWED_ORIGINS = {
    "http://localhost:7979",
    "http://127.0.0.1:7979",
}


def load_control_key():

    KEY_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    if KEY_PATH.is_symlink():
        raise RuntimeError("禁止使用链接密钥文件")

    try:

        fd = os.open(
            KEY_PATH,
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL,
            0o600,
        )

    except FileExistsError:

        key = KEY_PATH.read_text(
            encoding="utf-8"
        ).strip()

        if len(key) < 32:
            raise RuntimeError("操作密钥无效")

        os.chmod(KEY_PATH, 0o600)

        return key

    key = secrets.token_urlsafe(48)

    with os.fdopen(fd, "w") as file:

        file.write(key + "\n")

    return key


CONTROL_KEY = load_control_key()


def require_local(request: Request):

    host = request.headers.get("host", "")

    if len(request.headers.getlist("host")) != 1 or host not in ALLOWED_HOSTS:

        raise HTTPException(
            403, "非法访问地址"
        )

    origin = request.headers.get("origin")

    if (len(request.headers.getlist("origin")) > 1
            or (origin is not None and (origin not in ALLOWED_ORIGINS or origin != "http://" + host))
            or len(request.headers.getlist("sec-fetch-site")) > 1
            or request.headers.get("sec-fetch-site", "").lower() == "cross-site"):

        raise HTTPException(
            403, "禁止跨站操作"
        )


def require_control(request: Request):
    require_local(request)
    supplied = request.headers.get(
        "X-AI-Studio-Key", ""
    )

    if (len(request.headers.getlist("X-AI-Studio-Key")) != 1
            or not supplied.isascii() or not hmac.compare_digest(supplied, CONTROL_KEY)):

        raise HTTPException(
            401, "需要有效的操作密钥"
        )
