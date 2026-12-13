BUILD_REGISTRY = {

    "python": {
        "command": [
            "python",
            "-m",
            "compileall",
            "-q",
            ".",
        ],
        "role": "frontend_web",
        "timeout": 600,
        "enabled": True,
        "verification": "syntax",
    },

    "go": {
        "command": [
            "go",
            "build",
            "-mod=readonly",
            "./...",
        ],
        "role": "backend",
        "timeout": 900,
        "enabled": True,
        "verification": "build",
    },

    "php": {
        "command": [
            "sh",
            "-c",
            "find . -type f -name '*.php' -exec php -l {} \\;",
        ],
        "role": "frontend_web",
        "timeout": 600,
        "enabled": True,
        "verification": "syntax",
    },

    "static_web": {
        "command": [
            "sh",
            "-c",
            "find . -type f -name '*.html' | grep -q .",
        ],
        "role": "designer",
        "timeout": 120,
        "enabled": True,
        "verification": "file_presence",
    },

    "nodejs": {
        "command": ["npm", "run", "build"],
        "role": "backend",
        "timeout": 900,
        "enabled": True,
        "verification": "build",
    },

    "java_maven": {
        "command": [
            "mvn",
            "-o",
            "-B",
            "-DskipTests",
            "package",
        ],
        "role": "java_build",
        "timeout": 1200,
        "enabled": True,
        "verification": "build",
    },

    "java_gradle": {
        "command": [
            "gradle",
            "--offline",
            "--no-daemon",
            "assemble",
        ],
        "role": "java_build",
        "timeout": 1200,
        "enabled": True,
        "verification": "build",
    },

    "rust": {
        "command": [
            "cargo",
            "build",
            "--offline",
            "--locked",
        ],
        "role": "java_build",
        "timeout": 1200,
        "enabled": True,
        "verification": "build",
    },

    "flutter": {
        "command": [
            "flutter",
            "build",
            "web",
            "--no-pub",
        ],
        "role": "java_build",
        "timeout": 1200,
        "enabled": True,
        "verification": "build",
    },
}


def get_build_config(language):

    if language not in BUILD_REGISTRY:

        raise ValueError(
            f"未知构建语言: {language}"
        )

    config = dict(
        BUILD_REGISTRY[language]
    )

    config["command"] = list(
        config["command"]
    )

    return config
