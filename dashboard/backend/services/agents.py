import json

from dashboard.backend.settings import MODEL_CONFIG


ROLES = {
    "manager": "项目经理",
    "designer": "UI/UX设计师",
    "backend": "后端工程师",
    "frontend_web": "Web前端工程师",
    "frontend_app": "App开发工程师",
    "frontend_h5": "H5开发工程师",
    "frontend_admin": "后台管理工程师",
    "tester": "测试工程师",
}


def read_model_config():

    try:

        data = json.loads(
            MODEL_CONFIG.read_text(
                encoding="utf-8"
            )
        )

        if not isinstance(data, dict):

            return {}

        return {
            role: {
                "provider": config.get("provider"),
                "model": config.get("model"),
            }
            for role, config in data.items()
            if isinstance(config, dict)
            and role in ROLES
        }

    except (OSError, ValueError, TypeError):

        return {}


def agent_catalog():

    models = read_model_config()

    return [
        {
            "role": role,
            "name": name,
            "provider": models.get(
                role, {}
            ).get("provider"),
            "model": models.get(
                role, {}
            ).get("model"),
        }
        for role, name in ROLES.items()
    ]
