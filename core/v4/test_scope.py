"""Resolve module boundaries and tester-owned files without touching project sources."""
from pathlib import Path
import shutil

from core.v4.test_detector import TestDetector
from core.v4.workspace_manager import MAX_FILES, MAX_FILE_BYTES, MAX_PROJECT_BYTES


def resolve_test_modules(project_path, modules):
    root = Path(project_path).resolve()
    backend, tests = root / 'backend', root / 'tests'
    modules = list(modules)
    if not tests.is_dir() or tests.is_symlink():
        return modules
    # A shared tests/requirements.txt supplies dependencies; it is not another app.
    modules = [m for m in modules if not Path(m['path']).is_relative_to(tests)]
    python = [m for m in modules if m['language'] == 'python']
    paths = {Path(m['path']) for m in python}
    if backend in paths and paths <= {root, backend} and not backend.is_symlink():
        # Use the root for both imports and discovery. Dependencies are resolved separately.
        modules = [m for m in modules if m['language'] != 'python']
        modules.append({'language': 'python', 'path': str(root), 'relative_path': '.'})
    result = []
    for module in modules:
        language = module['language']
        if module['relative_path'] == '.':
            if language == 'python' and any(m['language'] == 'static_web' for m in modules):
                module = {**module, 'separate_web_tests': True}
            result.append(module)
            continue
        scope = tests / module['relative_path']
        same_runner = {'static_web', 'python'} if language in {'static_web', 'python'} else {language}
        if language.startswith('java_'):
            same_runner = {'java_maven', 'java_gradle'}
        if not scope.is_dir() and sum(m['language'] in same_runner for m in modules) == 1:
            scope = tests
        if scope.is_dir() and scope.resolve() == scope and scope.is_relative_to(tests):
            module = {**module, 'external_tests': str(scope)}
        result.append(module)
    return result


def external_tests(module):
    scope = module.get('external_tests')
    if not scope:
        return []
    language = module['language']
    matches = TestDetector().detect(scope, language)
    if language == 'rust':
        matches = [p.relative_to(scope).as_posix() for p in Path(scope).glob('*.rs') if p.is_file() and not p.is_symlink()]
    if Path(scope).name == 'tests':
        # A flat test belongs to the single matching module, never borrow another scope.
        matches = [name for name in matches if '/' not in name]
    return matches


def copy_external_tests(module, files, workspace):
    if not files:
        return
    base = Path(module['external_tests'])
    target = {'java_maven': 'src/test/java', 'java_gradle': 'src/test/java',
              'go': '.', 'flutter': 'test'}.get(module['language'], 'tests')
    total = 0
    for name in files:
        source = base / name
        folder = 'src/test/kotlin' if target == 'src/test/java' and name.endswith('.kt') else target
        dest = workspace / folder / name
        if (source.resolve() != source or not source.is_relative_to(base) or dest.exists()
                or dest.is_symlink() or not dest.resolve().is_relative_to(workspace)):
            raise ValueError('外部测试文件冲突或路径无效')
        size = source.stat().st_size
        total += size
        if len(files) > MAX_FILES or size > MAX_FILE_BYTES or total > MAX_PROJECT_BYTES:
            raise ValueError('外部测试文件超限')
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
