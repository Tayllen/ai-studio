TEST_REGISTRY = {
    "python": {
        "command": [
            "python",
            "-m",
            "unittest",
            "discover",
            "-v",
        ],
        "role": "frontend_web",
        "timeout": 600,
        "enabled": True,
        "framework": "unittest",
    },

    "go": {
        "command": [
            "env",
            "GOTOOLCHAIN=local",
            "GOTMPDIR=/workspace",
            "GOPROXY=off",
            "GOSUMDB=off",
            "GOCACHE=/workspace/.go-cache",
            "GOMODCACHE=/workspace/.go-mod-cache",
            "go",
            "test",
            "-mod=readonly",
            "-count=1",
            "-v",
            "./...",
        ],
        "role": "backend",
        "timeout": 900,
        "enabled": True,
        "framework": "go test",
    },

    "php": {
        "command": [
            "sh",
            "-c",
            """
            set -eu

            found=0

            for file in tests/*_test.php tests/test_*.php
            do
                [ -f "$file" ] || continue

                found=1

                php \
                    -d zend.assertions=1 \
                    -d assert.exception=1 \
                    "$file"
            done

            test "$found" = 1
            """,
        ],
        "role": "frontend_web",
        "timeout": 600,
        "enabled": True,
        "framework": "php-cli",
    },

    "nodejs": {
        "enabled": False,
    },

    "java_maven": {
        "enabled": False,
    },

    "java_gradle": {
        "enabled": False,
    },

    "rust": {
        "enabled": False,
    },

    "flutter": {
        "enabled": False,
    },

    "static_web": {
        "enabled": False,
    },
}


def get_test_config(language):

    return dict(
        TEST_REGISTRY.get(
            language,
            {"enabled": False},
        )
    )
