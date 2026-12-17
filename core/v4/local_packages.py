"""Bounded discovery only. Never run a package manager or execute manifest data."""
import json
import math
import os
import stat
import unicodedata
from contextlib import ExitStack
from pathlib import Path

from core.v4.file_policy import safe_source_path


_MAX_FILE = 256 * 1024
_MAX_TOTAL = 2 * 1024 * 1024
_MAX_PACKAGES = 64
_MAX_EDGES = 256
_MAX_DEPTH = 16
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _require(ok):
    if not ok:
        raise ValueError('本地依赖无效')


def _unique(pairs):
    result = {}
    for key, value in pairs:
        _require(isinstance(key, str) and key not in result and key != '<<')
        result[key] = value
    return result


def _pubspec(text):
    import yaml

    class Loader(yaml.SafeLoader):
        depth = nodes = 0

        def compose_node(self, parent, index):
            event = self.peek_event()
            self.nodes += 1
            self.depth += 1
            _require(self.depth <= 32 and self.nodes <= 16384
                     and event.anchor is None and event.tag is None)
            node = super().compose_node(parent, index)
            self.depth -= 1
            return node

        def construct_mapping(self, node, deep=False):
            return _unique((self.construct_object(k, deep=deep), self.construct_object(v, deep=deep))
                           for k, v in node.value)

    try:
        return yaml.load(text, Loader=Loader)
    except yaml.YAMLError:
        raise ValueError('无效的依赖清单') from None


def _flutter_refs(doc):
    for group in ('dependencies', 'dev_dependencies', 'dependency_overrides', 'overrides'):
        deps = doc.get(group, {})
        _require(isinstance(deps, dict))
        for spec in deps.values():
            if isinstance(spec, dict) and 'path' in spec:
                _require(spec.keys() <= {'path', 'version'})
                yield spec['path']
            else:
                _require(spec is None or isinstance(spec, (str, dict)))


def _node_refs(doc):
    def refs(deps, nested=False, depth=0):
        _require(isinstance(deps, dict) and depth < 16)
        for spec in deps.values():
            if nested and isinstance(spec, dict):
                yield from refs(spec, True, depth + 1)
                continue
            _require(isinstance(spec, str))
            if spec.strip().lower().startswith('file:'):
                _require(spec.startswith('file:'))
                yield spec[5:]

    for group in ('dependencies', 'devDependencies', 'optionalDependencies', 'peerDependencies', 'overrides'):
        yield from refs(doc.get(group, {}), group == 'overrides')


def _read(base, rel, manifest, maximum):
    # Walk pinned descriptors. No link traversal or checks against a different open.
    _require(safe_source_path((rel / manifest).as_posix()))
    _require(not any(p.startswith('.') for p in rel.parts))
    with ExitStack() as stack:
        fd = base
        for part in rel.parts:
            fd = os.open(part, _DIRECTORY, dir_fd=fd)
            stack.callback(os.close, fd)
        fd = os.open(manifest, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(fd, 'rb') as stream:
            before = os.fstat(fd)
            _require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and before.st_size <= maximum)
            raw = stream.read(maximum + 1)
            after = os.fstat(fd)
            _require(len(raw) == before.st_size == after.st_size and before.st_ctime_ns == after.st_ctime_ns)
            return raw


def _target(parent, ref):
    # Only a leading sequence of parent steps may ascend. Never normalize a
    # symlink, ignored directory, or excursion outside root away with "..".
    _require(isinstance(ref, str) and 0 < len(ref) <= 1024 and ref.strip() == ref
             and not ref.startswith(('/', '~')) and not any(c in ref for c in '%?#\\:$'))
    parts = list(parent.parts)
    descending = False
    for part in ref.removesuffix('/').split('/'):
        if part == '.' and not descending:
            continue
        if part == '..':
            _require(not descending and parts)
            parts.pop()
        else:
            _require(part and not part.startswith('.'))
            parts.append(part)
            descending = True
    return Path(*parts)


def _invalid_constant(_):
    raise ValueError('无效的依赖清单')


def _package_json(text):
    doc = json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid_constant)
    nodes = 0

    def check(value, depth):
        nonlocal nodes
        nodes += 1
        _require(depth <= 32 and nodes <= 16384)
        if isinstance(value, dict):
            for k, v in value.items():
                check(k, depth + 1)
                check(v, depth + 1)
        elif isinstance(value, list):
            for child in value:
                check(child, depth + 1)
        elif isinstance(value, float):
            _require(math.isfinite(value))
        elif isinstance(value, str):
            value.encode('utf-8')  # reject unpaired Unicode surrogates

    check(doc, 1)
    return doc


def _closure(base, first, flutter):
    manifest = 'pubspec.yaml' if flutter else 'package.json'
    heights, names = {}, set()
    total = edges = 0

    def visit(rel, depth):
        nonlocal total, edges
        _require(depth <= _MAX_DEPTH)
        if rel in heights:
            height = heights[rel]
            _require(height is not None and depth + height <= _MAX_DEPTH)
            return height
        _require(len(heights) <= _MAX_PACKAGES)  # plus the starting module
        alias = Path(*(unicodedata.normalize('NFC', p.casefold()) for p in rel.parts))
        _require(not any(alias.is_relative_to(p) or p.is_relative_to(alias) for p in names))
        names.add(alias)
        heights[rel] = None  # visiting: a back edge is a cycle
        raw = _read(base, rel, manifest, min(_MAX_FILE, _MAX_TOTAL - total))
        total += len(raw)
        text = raw.decode('utf-8-sig')
        doc = _pubspec(text) if flutter else _package_json(text)
        _require(isinstance(doc, dict))
        height = 0
        for ref in (_flutter_refs(doc) if flutter else _node_refs(doc)):
            edges += 1
            _require(edges <= _MAX_EDGES)
            height = max(height, 1 + visit(_target(rel, ref), depth + 1))
        heights[rel] = height
        return height

    visit(first, 0)
    return sorted(set(heights) - {first}, key=Path.as_posix)


def local_packages(root: Path, module: Path, language: str) -> list[Path]:
    """Absolute sibling package roots, unique and sorted by project-relative path."""
    if language not in ('flutter', 'nodejs', 'node'):
        return []
    try:
        root = root.absolute()
        first = module.relative_to(root) if module.is_absolute() else module
        _require('..' not in root.parts and root.resolve(strict=True) == root)
        fd = os.open(root, _DIRECTORY)
        try:
            return [root / rel for rel in _closure(fd, first, language == 'flutter')]
        finally:
            os.close(fd)
    except (OSError, ValueError, TypeError, OverflowError, RecursionError, RuntimeError):
        raise ValueError('本地依赖清单或路径无效') from None
