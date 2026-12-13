from pathlib import Path


IGNORED_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    "vendor",
    "build",
    "dist",
    "target",
    "logs",
    ".go-cache",
    ".go-mod-cache",
}


class TestDetector:

    def detect(self, project_path, language):

        root = Path(project_path).resolve()

        patterns = {
            "python": [
                "test*.py",
            ],
            "go": [
                "*_test.go",
            ],
            "php": [
                "*_test.php",
                "test_*.php",
            ],
            "static_web": ["test*.py"],
            "rust": ["tests/*.rs", "src/**/*.rs"],
            "nodejs": [
                "*.test.mjs", "*.test.cjs", "*.test.tsx", "*.spec.tsx", "*.test.jsx", "*.spec.jsx",
                "*.test.js",
                "*.test.ts",
                "*.spec.js",
                "*.spec.ts",
            ],
            "java_maven": [
                "*Test.java", "*Tests.java", "*Test.kt", "*Tests.kt",
            ],
            "java_gradle": [
                "*Test.java", "*Tests.java", "*Test.kt", "*Tests.kt",
            ],
            "flutter": [
                "*_test.dart",
            ],
        }

        found = set()

        for pattern in patterns.get(language, []):

            for path in root.rglob(pattern):

                if path.is_symlink():
                    continue

                if not path.is_file():
                    continue

                relative = path.relative_to(root)

                if any(
                    part in IGNORED_DIRS
                    for part in relative.parts
                ):
                    continue

                found.add(relative.as_posix())

        return sorted(found)
