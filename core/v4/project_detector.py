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


def test_tree(path):
    return any(part in {'tests', 'test', 'integration_test', '__tests__'} for part in path.parts)


def capability_gaps(files):
    """Capabilities are not inferred from similar toolchains (e.g. Gradle != Android)."""
    paths = set(files)
    gaps = {}
    for path in sorted(paths):
        if test_tree(path.parent):
            if 'integration_test' in path.parts and path.name.endswith('_test.dart'):
                gaps['device'] = 'Flutter 设备集成测试需要单独的设备运行环境'
            continue
        if (path.name == 'AndroidManifest.xml' or
                path.name == 'project.pbxproj' and 'ios' in path.parts):
            gaps['native'] = '缺少原生构建验收；Web 构建或普通 Gradle 不能替代 Android / iOS 安装包'
        if path.name == 'project.config.json' and (path.parent / 'app.json') in paths:
            gaps['mini_program'] = '微信小程序需要独立的编译和终端验收，不能用 HTML 检查代替'
    return gaps


def layout(files):
    """The same relative POSIX paths drive plan inspection and generated-source discovery."""
    from collections import defaultdict
    names = defaultdict(set)
    for file in files:
        if not test_tree(file.parent):
            names[file.parent].add(file.name)
    owners = defaultdict(set)
    modules = []
    for path in sorted(names, key=lambda p: (len(p.parts), p.as_posix())):
        current = names[path]
        parents = {lang for parent in path.parents for lang in owners.get(parent, ())}
        detected = False
        for language, markers in PROJECT_MARKERS.items():
            matched = [m for m in markers if m in current]
            if not matched:
                continue
            detected = True
            kind = 'application'
            if language == 'java_gradle':
                # Android wrapper and its :app belong to a Flutter app. Other builds,
                # including a nested project with its own settings, stay independent.
                wrapper = path.parent if path.name == 'app' else path
                child = wrapper != path
                if (wrapper.name == 'android' and 'flutter' in owners.get(wrapper.parent, ())
                        and (not child or not current.intersection({'settings.gradle','settings.gradle.kts'}))):
                    continue
            if language == 'flutter':
                if 'main.dart' in names.get(path / 'lib', set()):
                    kind = 'flutter_web' if 'index.html' in names.get(path / 'web', set()) else 'flutter_native'
                elif 'index.html' in names.get(path / 'web', set()):
                    kind = 'flutter_web'  # a missing main.dart must still fail its build
                else:
                    kind = 'package'
            owners[path].add(language)
            modules.append(dict(language=language, relative_path=path.as_posix(), markers=matched, kind=kind))
        if detected:
            continue
        extensions = {Path(name).suffix.lower() for name in current}
        for extension, language in {'.py':'python', '.php':'php', '.html':'static_web'}.items():
            if extension not in extensions or language in parents:
                continue
            if language == 'static_web':
                if parents.intersection({'nodejs', 'flutter'}):
                    continue
                if parents and not set(path.parts).intersection({'frontend', 'web', 'h5', 'admin'}):
                    continue
            owners[path].add(language)
            modules.append(dict(language=language, relative_path=path.as_posix(), markers=[extension],
                                kind='static' if language == 'static_web' else 'application'))
    return modules


class ProjectDetector:
    def __init__(self, project_path):
        self.root = Path(project_path).resolve()
        if not self.root.is_dir():
            raise ValueError(f'项目目录不存在: {self.root}')

    def walk(self):
        import os
        from core.v4.file_policy import safe_component
        def fail(error):
            raise error
        for current, dirs, files in os.walk(self.root, followlinks=False, onerror=fail):
            path = Path(current)
            dirs[:] = sorted(name for name in dirs if not name.startswith('.')
                             and safe_component(name, leaf=False) and not (path / name).is_symlink())
            yield path, {name for name in files if safe_component(name, leaf=True)
                         and not (path / name).is_symlink() and (path / name).is_file()}

    def paths(self):
        return {path.relative_to(self.root) / name for path, files in self.walk() for name in files}

    def detect(self):
        projects = layout(self.paths())
        for item in projects:
            path = self.root / item['relative_path']
            nested = [m['relative_path'] for m in projects if m['relative_path'] != item['relative_path']
                      and (self.root / m['relative_path']).is_relative_to(path)]
            item.update(path=str(path), project_root=str(self.root), nested_modules=nested)
        return projects

    def summary(self):
        projects = self.detect()
        return {'root': str(self.root), 'total': len(projects),
                'languages': sorted({item['language'] for item in projects}), 'projects': projects}
