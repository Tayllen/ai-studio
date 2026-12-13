IMAGE_REGISTRY = {
    "alpine": {
        "image": "alpine:latest",
        "role": "designer",
        "timeout": 120,
    },
    "static_web": {
        "image": "alpine:latest",
        "role": "designer",
        "timeout": 120,
    },
    "python": {
        "image": "python:3.13-slim",
        "role": "frontend_web",
        "timeout": 600,
    },
    "go": {
        "image": "golang:1.25-bookworm",
        "role": "backend",
        "timeout": 900,
    },
    "nodejs": {
        "image": "node:24-bookworm-slim",
        "role": "backend",
        "timeout": 900,
    },
    "java_maven": {
        "image": "maven:3.9-eclipse-temurin-21",
        "role": "java_build",
        "timeout": 1200,
    },
    "java_gradle": {
        "image": "gradle:8-jdk21",
        "role": "java_build",
        "timeout": 1200,
    },
    "php": {
        "image": "php:8.4-cli",
        "role": "frontend_web",
        "timeout": 600,
    },
    "flutter": {
        "image": "localhost/ai-studio/flutter-web:offline",
        "local_only": True,
        "role": "java_build",
        "timeout": 1200,
    },
    "rust": {
        "image": "rust:1.90-bookworm",
        "role": "java_build",
        "timeout": 1200,
    },
}

ALLOWED_IMAGES = frozenset(
    item["image"]
    for item in IMAGE_REGISTRY.values()
)


def get_image_config(language):

    if language not in IMAGE_REGISTRY:

        raise ValueError(
            f"尚未配置开发环境: {language}"
        )

    return dict(IMAGE_REGISTRY[language])
