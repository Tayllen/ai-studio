"""Stage one module and its declared local packages, never the whole monorepo by default."""
from pathlib import Path

from core.v4.acceptance import Unavailable
from core.v4.file_policy import safe_source_path
from core.v4.project_detector import test_tree
from core.v4.test_scope import copy_external_tests
from core.v4.workspace_manager import MAX_FILES, MAX_PROJECT_BYTES


def in_module(command, workspace, cwd):
    if cwd == workspace:
        return command
    relative = cwd.relative_to(workspace).as_posix()
    if not safe_source_path(relative + '/source'):
        raise Unavailable('模块工作路径无效')
    # Module names are positional arguments, never shell source.
    return ['sh', '-ec', 'cd "$1"; shift; exec "$@"', 'studio', '/workspace/' + relative, *command]


def stage(manager, module, workspace, *, testing=False, extra=()):
    source = Path(module['path'])
    root = Path(module.get('project_root', source))
    harness = module.get('harness')
    entry = root / harness if harness else source
    for path in (root, source, entry):
        if (not path.is_absolute() or not path.is_relative_to(root) or path.resolve() != path
                or not path.is_dir() or (path != root and not safe_source_path(
                    path.relative_to(root).as_posix() + '/source'))):
            raise Unavailable('模块或测试工程路径不安全')
    language = module['language']
    packages = []
    if language in ('flutter', 'nodejs'):
        from core.v4.local_packages import local_packages
        try:
            packages = local_packages(root, entry, language)
        except (OSError, ValueError) as exc:
            raise Unavailable('无法安全解析本地依赖，请核对包清单和相对路径') from exc
        if harness and language == 'flutter' and source not in packages:
            raise Unavailable('Flutter 测试工程未声明受测模块的本地路径依赖')
    project_suite = module.get('project_suite', False)
    preserve = bool(packages or harness or project_suite)
    origin = root if preserve else source
    cwd = workspace / entry.relative_to(root) if preserve and not project_suite else workspace
    allowed = {entry, source, *packages}
    contract = module.get('contract_root')
    if contract:
        allowed = {root / contract}
        if contract in ('e2e', 'acceptance'):
            allowed = {root}
    selected = set(module.get('assigned_tests', ()))
    all_tests = set(module.get('all_tests', ()))
    helpers = {root / name for name in selected}
    omit = {root / name for name in module.get('nested_modules', ())} - allowed

    def include(relative):
        file = origin / relative
        name = file.relative_to(root).as_posix()
        if testing and name in all_tests:
            if name not in selected:
                return False
            # Mirrored external tests are placed by copy_external_tests below.
            return not (extra and file.is_relative_to(root / 'tests'))
        if any(file.is_relative_to(p) for p in omit):
            return False
        if file.is_relative_to(root / 'tests'):
            if not testing:
                return False
            if project_suite:
                return (name == 'tests/requirements.txt' or any(t.is_relative_to(file.parent) for t in helpers))
            if harness:
                return file.is_relative_to(entry) and (file.parent == entry or
                        any(t.is_relative_to(file.parent) for t in helpers))
            if source != root:
                return False
        if any(file.is_relative_to(package) and test_tree(file.relative_to(package).parent)
               for package in packages):
            return False
        return any(file.is_relative_to(base) for base in allowed)

    if 'project_root' in module:
        copied = manager.copy_project(origin, workspace, include=include)
    else:
        copied = manager.copy_project(origin, workspace)
    if not testing and not copied['files']:
        raise Unavailable('模块工作区没有源文件')
    if extra:
        copy_external_tests(module, extra, cwd)
        if (copied['files'] + len(extra) > MAX_FILES or copied['bytes'] + sum(
                (Path(module['external_tests']) / f).stat().st_size for f in extra) > MAX_PROJECT_BYTES):
            raise Unavailable('模块及外部测试超过工作区限额')
    if testing:
        for name in selected:
            if extra and (root / name).is_relative_to(root / 'tests'):
                continue  # copy_external_tests validates the remapped destination
            path = workspace / (root / name).relative_to(origin)
            if not path.is_file() or path.resolve() != path:
                raise Unavailable('已分配测试文件未进入隔离工作区')
    return copied, cwd
