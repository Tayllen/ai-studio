DEPENDENCY_REGISTRY = {
    "python": {
        "manager": "pip",
        "manifest": ["requirements.txt", "pyproject.toml"],
        "lockfiles": [
            "requirements.lock",
            "uv.lock",
            "poetry.lock",
        ],
        "cache": "python",
        "timeout": 600,
    },

    "nodejs": {
        "manager": "npm",
        "manifest": ["package.json"],
        "lockfiles": [
            "package-lock.json",
            "npm-shrinkwrap.json",
        ],
        "cache": "nodejs",
        "timeout": 900,
    },

    "go": {
        "manager": "go",
        "manifest": ["go.mod"],
        "lockfiles": ["go.sum"],
        "cache": "go",
        "timeout": 900,
    },

    "java_maven": {
        "manager": "maven",
        "manifest": ["pom.xml"],
        "lockfiles": [],
        "cache": "maven",
        "timeout": 1200,
    },

    "java_gradle": {
        "manager": "gradle",
        "manifest": [
            "build.gradle",
            "build.gradle.kts",
        ],
        "lockfiles": [
            "gradle.lockfile",
        ],
        "cache": "gradle",
        "timeout": 1200,
    },

    "php": {
        "manager": "composer",
        "manifest": ["composer.json"],
        "lockfiles": ["composer.lock"],
        "cache": "php",
        "timeout": 900,
    },

    "rust": {
        "manager": "cargo",
        "manifest": ["Cargo.toml"],
        "lockfiles": ["Cargo.lock"],
        "cache": "rust",
        "timeout": 1200,
    },

    "flutter": {
        "manager": "pub",
        "manifest": ["pubspec.yaml"],
        "lockfiles": ["pubspec.lock"],
        "cache": "flutter",
        "timeout": 1200,
    },

    "static_web": {
        "manager": None,
        "manifest": [],
        "lockfiles": [],
        "cache": None,
        "timeout": 120,
    },
}


def get_dependency_config(language):

    if language not in DEPENDENCY_REGISTRY:

        raise ValueError(
            f"不支持的依赖类型: {language}"
        )

    return dict(
        DEPENDENCY_REGISTRY[language]
    )
