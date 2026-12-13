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
            "nodejs": [
                "*.test.js",
                "*.test.ts",
                "*.spec.js",
                "*.spec.ts",
            ],
            "java_maven": [
                "*Test.java",
            ],
            "java_gradle": [
                "*Test.java",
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
