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

                [ -s "$file" ] || continue
                found=1

                php \
                    -d zend.assertions=1 \
                    -d assert.exception=1 \
                    "$file"
                echo STUDIO_PHP_TEST_PASSED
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
        "enabled": True, "role": "backend", "timeout": 900,
        "framework": "npm test", "command": ["npm", "test"],
    },
    "java_maven": {
        "enabled": True, "role": "java_build", "timeout": 1200,
        "framework": "surefire", "command": ["mvn", "-o", "-B", "-DfailIfNoTests=true", "test"],
    },
    "java_gradle": {
        "enabled": True, "role": "java_build", "timeout": 1200,
        "framework": "gradle test",
        "command": ["gradle", "--offline", "--no-daemon", "--console=plain", "--rerun-tasks", "test"],
    },
    "rust": {
        "enabled": True, "role": "java_build", "timeout": 1200,
        "framework": "cargo test", "command": ["cargo", "test", "--offline", "--locked"],
    },
    "flutter": {
        "enabled": True, "role": "java_build", "timeout": 1200,
        "framework": "flutter test", "command": ["flutter", "test", "--no-pub", "--reporter=expanded"],
    },
    "static_web": {
        "enabled": True, "role": "frontend_web", "timeout": 600,
        "framework": "HTML contract (unittest)", "command": ["python", "-m", "unittest", "discover", "-v"],
    },
}


def get_test_config(language):

    return dict(
        TEST_REGISTRY.get(
            language,
            {"enabled": False},
        )
    )
