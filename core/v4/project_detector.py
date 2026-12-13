from pathlib import Path


IGNORED_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    "build",
    "dist",
    "target",
    ".gradle",
    ".dart_tool",
    "vendor",
    "logs",
}


PROJECT_MARKERS = {
    "python": (
        "pyproject.toml",
        "requirements.txt",
        "setup.py",
    ),
    "go": (
        "go.mod",
    ),
    "java_maven": (
        "pom.xml",
    ),
    "java_gradle": (
        "build.gradle",
        "build.gradle.kts",
    ),
    "nodejs": (
        "package.json",
    ),
    "php": (
        "composer.json",
    ),
    "flutter": (
        "pubspec.yaml",
    ),
    "rust": (
        "Cargo.toml",
    ),
}


class ProjectDetector:

    def __init__(self, project_path):

        self.root = Path(project_path).resolve()

        if not self.root.is_dir():

            raise ValueError(
                f"项目目录不存在: {self.root}"
            )

    def walk(self):

        import os

        for current, dirs, files in os.walk(
            self.root,
            followlinks=False,
        ):

            path = Path(current)

            dirs[:] = [
                name
                for name in dirs
                if name not in IGNORED_DIRS
                and not name.startswith(".")
                and not (path / name).is_symlink()
            ]

            yield path, set(files)

    def detect(self):

        projects = []
        owners = {}

        for path, files in self.walk():

            detected = False

            for language, markers in PROJECT_MARKERS.items():

                matched = [
                    name
                    for name in markers
                    if name in files
                    and not (path / name).is_symlink()
                ]

                if not matched:

                    continue

                projects.append({
                    "language": language,
                    "path": str(path),
                    "relative_path": str(
                        path.relative_to(self.root)
                    ),
                    "markers": matched,
                })

                detected = True
                owners.setdefault(path, set()).add(language)

            if detected or path.is_relative_to(self.root / "tests"):
                continue

            extensions = {
                Path(name).suffix.lower()
                for name in files
                if not (path / name).is_symlink()
            }

            fallback = {
                ".py": "python",
                ".php": "php",
                ".html": "static_web",
            }

            for extension, language in fallback.items():

                if extension in extensions:
                    parents = {key for parent in path.parents for key in owners.get(parent, ())}
                    if language in parents:
                        continue
                    if language == "static_web":
                        # A Vue public/index.html or server template is not a standalone site.
                        if parents.intersection({"nodejs", "flutter"}):
                            continue
                        parts = path.relative_to(self.root).parts
                        if parents and not set(parts).intersection({"frontend", "web", "h5", "admin"}):
                            continue
                    owners.setdefault(path, set()).add(language)

                    projects.append({
                        "language": language,
                        "path": str(path),
                        "relative_path": str(
                            path.relative_to(self.root)
                        ),
                        "markers": [extension],
                    })

        return projects

    def summary(self):

        projects = self.detect()

        return {
            "root": str(self.root),
            "total": len(projects),
            "languages": sorted({
                item["language"]
                for item in projects
            }),
            "projects": projects,
        }
