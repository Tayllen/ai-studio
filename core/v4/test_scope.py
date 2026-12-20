"""Assign each test to ONE execution unit; never share counts between applications."""
from collections import defaultdict
from pathlib import Path
import shutil

from core.v4.file_policy import safe_source_path
from core.v4.project_detector import ProjectDetector
from core.v4.test_detector import TestDetector, runner_for, test_language
from core.v4.workspace_manager import MAX_FILES, MAX_FILE_BYTES, MAX_PROJECT_BYTES


def _closest(path, choices):
    matches = [p for p in choices if path.is_relative_to(p)]
    return max(matches, key=lambda p: len(p.parts), default=None)


def _named_target(file, harness, choices):
    """Dart suites may use test/<module>/... or test/<module>_..._test.dart.
    Never assign on a loose substring, a global fallback, or ambiguous prefixes.
    """
    rel = file.relative_to(harness)
    if not rel.parts or rel.parts[0] not in ('test', 'integration_test'):
        return None
    base = Path(*harness.parts[1:])
    candidates = [p for p in choices if p.is_relative_to(base)]
    match = _closest(base.joinpath(*rel.parts[1:]), candidates)
    if match is not None:
        return match
    matches = [p for p in candidates if p.name and file.stem.startswith(p.name + '_')]
    return matches[0] if len(matches) == 1 else None


def resolve_test_modules(project_path, modules):
    root = Path(project_path).resolve()
    return assign_test_modules(root, ProjectDetector(root).paths(), modules)


def assign_test_modules(root, paths, modules):
    """Planning and execution must resolve the same exact test path to one product."""
    tests = Path('tests')
    products = { (m['language'], Path(m['relative_path'])): m for m in modules
                 if not Path(m['relative_path']).is_relative_to(tests) }
    harnesses = {lang: {p.parent for p in paths if p.name == marker and p.is_relative_to(tests)}
                 for lang, marker in [('nodejs','package.json'), ('flutter','pubspec.yaml')]}
    families = defaultdict(dict)
    for key in products:
        lang, base = key
        families[runner_for(lang)].setdefault(base, []).append(key)
    grouped = defaultdict(list)
    contracts, unresolved = defaultdict(list), defaultdict(list)
    inventory = {p: test_language(p) for p in paths}
    candidates = tuple(sorted(p.as_posix() for p, lang in inventory.items() if lang))
    for file, family in sorted(inventory.items()):
        if not family:
            continue
        external = file.is_relative_to(tests)
        mirror = file.relative_to(tests) if external else file
        harness = _closest(file, harnesses.get(family, ())) if external else None
        choices = families[family]
        base = _closest(mirror, choices)
        if family == 'flutter' and harness is not None and (base is None or base == Path('.')):
            base = _named_target(file, harness, choices)
        if family == 'python' and external:
            # Contract tests (including Flutter/Node contracts) use Python, not npm or Pub.
            owner = _closest(mirror, [p for _, p in products if p != Path('.')])
            if owner is not None and owner not in choices:
                contracts[owner].append(file)
                continue
            if owner is None and len(mirror.parts) > 1 and (mirror.parent in {Path('e2e'), Path('acceptance')}
                    or any(p.is_relative_to(mirror.parent) for _, p in products)):
                contracts[mirror.parent].append(file)
                continue
        if base is None and external and len(mirror.parts) == 1 and len(choices) == 1:
            base = next(iter(choices))
        if base is None and family == 'python' and external and len(mirror.parts) == 1:
            py = [p for p, entries in choices.items() if ('python', p) in entries]
            if len(py) == 1:
                base = py[0]
        if base is None or len(choices[base]) != 1:
            unresolved[family].append(file)
            continue
        key = choices[base][0]
        suite = 'unit'
        if family == 'flutter':
            if 'integration_test' in file.parts:
                suite = 'device'
            elif harness is not None and file.relative_to(harness).parts[0] != 'test':
                unresolved[family].append(file)
                continue
            elif not external and file.relative_to(base).parts[0] != 'test':
                unresolved[family].append(file)
                continue
        grouped[key, harness, suite].append(file)

    result = []
    def add(module, files, *, suite='unit', harness=None):
        language = module['language']
        base = Path(module['relative_path'])
        row = dict(module, project_root=str(root), suite=suite, all_tests=candidates,
                   assigned_tests=[p.as_posix() for p in files])
        if harness is not None:
            row['harness'] = harness.as_posix()
        elif language == 'python':
            # Preserve project-relative paths and backend imports for Python contracts.
            if any(p.is_relative_to(tests) for p in files):
                row['project_suite'] = True
        elif base != Path('.'):
            mirrored = tests / base
            external = [p for p in files if p.is_relative_to(tests)]
            if external:
                scope = mirrored if all(p.is_relative_to(mirrored) for p in external) else tests
                row.update(external_tests=str(root / scope),
                           external_files=[p.relative_to(scope).as_posix() for p in external])
        if suite == 'device':
            row['unavailable'] = 'Flutter 集成测试需要设备运行环境，不能计入单元测试'
        if suite == 'unassigned':
            row['unavailable'] = '测试归属不明确，未将其计入任何应用'
        result.append(row)

    for key, product in products.items():
        suites = [(harness, suite, files) for (owner, harness, suite), files in grouped.items() if owner == key]
        if not any(suite == 'unit' for _, suite, _ in suites):
            add(product, [])  # zero tests never pass, even if a different product is covered
        for harness, suite, files in suites:
            add(product, files, suite=suite, harness=harness)
    for base, files in sorted(contracts.items()):
        add(dict(language='python', relative_path=(tests/base).as_posix(), path=str(root),
                 contract_root=base.as_posix()), files, suite='contract')
    for family, files in sorted(unresolved.items()):
        add(dict(language=family, relative_path='tests', path=str(root)), files, suite='unassigned')
    return result


def external_tests(module):
    if 'external_files' in module:
        return module['external_files']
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
        relative = Path(name)
        if (relative.is_absolute() or '..' in relative.parts or not safe_source_path(name)
                or not source.is_file() or source.stat().st_nlink != 1):
            raise ValueError('外部测试文件无效')
        if folder == 'test' and relative.parts[0] == 'test':
            relative = relative.relative_to('test')
        dest = workspace / folder / relative
        if (source.resolve() != source or not source.is_relative_to(base) or dest.exists()
                or dest.is_symlink() or not dest.resolve().is_relative_to(workspace)):
            raise ValueError('外部测试文件冲突或路径无效')
        size = source.stat().st_size
        total += size
        if len(files) > MAX_FILES or size > MAX_FILE_BYTES or total > MAX_PROJECT_BYTES:
            raise ValueError('外部测试文件超限')
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
