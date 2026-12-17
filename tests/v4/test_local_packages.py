"""Synthetic manifests only; no package tools or network."""
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from core.v4 import local_packages as packages
from core.v4.local_packages import local_packages


class LocalPackagesTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.base / 'project'
        self.app = self.root / 'apps/mobile'

    def put(self, module, data, name='package.json'):
        folder = self.root / module
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        return path

    def node(self, folder, **fields):
        return self.put(folder, json.dumps(fields))

    def pub(self, folder, data):
        return self.put(folder, data, 'pubspec.yaml')

    def reject(self, language='nodejs', module=None):
        with self.assertRaises(ValueError) as caught:
            local_packages(self.root, module or self.app, language)
        self.assertEqual(str(caught.exception), '本地依赖清单或路径无效')

    def test_flutter_transitive_diamond_and_both_overrides(self):
        self.pub(self.app, """
name: demo
dependencies:
  flutter: {sdk: flutter}
  remote: ^1.0.0
  git_dep: {git: {url: 'https://unused.invalid', path: subdir}}
  shared:
    path: ../../libs/shared
dev_dependencies:
  testlib: {path: '../../libs/testlib/'}
dependency_overrides:
  extra: {path: ../../libs/extra}
overrides:
  other: {path: ../../libs/other}
""")
        for folder in ('shared', 'testlib'):
            self.pub('libs/' + folder, 'dependencies: {common: {path: ../common}}')
        for folder in ('common', 'extra', 'other'):
            self.pub('libs/' + folder, 'name: ' + folder)
        expected = [self.root / 'libs' / name for name in ('common', 'extra', 'other', 'shared', 'testlib')]
        self.assertEqual(local_packages(self.root, self.app, 'flutter'), expected)

    def test_node_all_sections_sorted_without_execution(self):
        marker = self.base / 'not-run'
        self.node(self.app, dependencies={'@scope/lib': 'file:../../libs/z', 'remote': '^1.2.3'},
                  scripts={'postinstall': f'touch {marker}'}, devDependencies={'d': 'file:../dev'},
                  optionalDependencies={'a': 'file:../a'}, peerDependencies={'p': 'file:../peer'},
                  overrides={'nested': {'.': 'file:../dev', 'other': 'file:../../libs/b'}})
        self.node('libs/z', dependencies={'c': 'file:../common'})
        for folder in ('apps/a', 'apps/dev', 'apps/peer', 'libs/common', 'libs/b'):
            self.node(folder)
        expected = [self.root / p for p in ('apps/a', 'apps/dev', 'apps/peer', 'libs/b', 'libs/common', 'libs/z')]
        self.assertEqual(local_packages(self.root, Path('apps/mobile'), 'nodejs'), expected)
        self.assertEqual(local_packages(self.root, self.app, 'nodejs'), expected)
        self.assertFalse(marker.exists())

    def test_no_local_dependencies(self):
        self.node(self.app, dependencies={'example': 'https://unused.invalid/a'})
        self.pub(self.app, 'environment: {sdk: ">=3.0.0"}\n')
        for lang in ('nodejs', 'flutter', 'python'):
            self.assertEqual(local_packages(self.root, self.app, lang), [])

    def test_traversal_ambiguous_and_ignored_paths(self):
        self.node(self.base / 'private')
        self.node('libs/ok')
        for folder in ('build', 'NODE_MODULES', 'logs', '.cache', 'CON'):
            self.node('libs/' + folder)
        for ref in ('../../../private', '../../../project/libs/ok', '/absolute', '//server/x',
                    'C:/private', '..\\private', '%2e%2e/private', '../../libs/ok#x', ' ~user', '',
                    '../../libs/build', '../../libs/NODE_MODULES', '../../libs/logs', '../../libs/.cache',
                    '../../libs/CON', '../../libs/ghost/../ok', '../../libs//ok', '../../libs/ok?x'):
            with self.subTest(ref=ref):
                self.node(self.app, dependencies={'p': 'file:' + ref})
                self.reject()
                self.pub(self.app, 'dependencies: {p: {path: ' + json.dumps(ref) + '}}')
                self.reject('flutter')
        self.reject(module=self.base / 'private')

    def test_missing_symlinks_hardlinks_and_special_manifest(self):
        self.node(self.app, dependencies={'p': 'file:../../libs/pkg'})
        self.reject()
        self.node('real/pkg')
        libs = self.root / 'libs'
        libs.symlink_to(self.root / 'real', target_is_directory=True)
        self.reject()
        libs.unlink()
        pkg = libs / 'pkg'
        pkg.mkdir(parents=True)
        self.reject()
        path = pkg / 'package.json'
        real = self.root / 'real/pkg/package.json'
        path.symlink_to(real)
        self.reject()
        path.unlink()
        os.link(real, path)
        self.reject()
        path.unlink()
        os.mkfifo(path)
        self.reject()
        alias = self.root / 'alias'
        alias.symlink_to(self.app, target_is_directory=True)
        self.reject(module=alias)

    def test_cycles_and_overlap(self):
        self.node(self.app, dependencies={'self': 'file:.'})
        self.reject()
        self.node(self.app, dependencies={'p': 'file:../lib'})
        self.node('apps/lib', dependencies={'back': 'file:../mobile'})
        self.reject()
        self.node('apps/lib')
        self.node('apps/lib/nested')
        self.node(self.app, dependencies={'x': 'file:../lib', 'y': 'file:../lib/nested'})
        self.reject()
        self.node('apps/mobile/child')
        self.node(self.app, dependencies={'x': 'file:./child'})
        self.reject()
        self.node('apps')
        self.node(self.app, dependencies={'x': 'file:..'})
        self.reject()

    def test_ambiguous_or_unsafe_yaml(self):
        for doc in ('dependencies: {}\ndependencies: {}', 'dependencies: {p: {path: ../a, path: ../b}}',
                    'dependencies: {p: {path: ../a, git: private}}', 'dependencies: {p: {path: 2}}',
                    'x: &a {path: private}\ndependencies: {p: *a}', 'x: {<<: {foo: bar}}',
                    'x: !!str private', '!!python/object/apply:os.system ["false"]',
                    'name: a\n---\nname: b', 'dependencies: []', '[]', 'x: [' * 100, b'\xff'):
            with self.subTest(doc=doc):
                self.pub(self.app, doc)
                self.reject('flutter')

    def test_ambiguous_json_and_invalid_shapes(self):
        for doc in ('{"dependencies":{},"dependencies":{}}', '{"dependencies":{"p":"1","p":"2"}}',
                    '{"x":NaN}', '{"x":Infinity}', '{"dependencies":[]}', '{"devDependencies":{"p":1}}',
                    '[]', 'null', '{}{}', '{"x":' + '[' * 2000 + '1' + ']' * 2000 + '}', b'\xff'):
            with self.subTest(length=len(doc)):
                self.put(self.app, doc)
                self.reject()

    def test_resource_limits_and_longest_path_through_cache(self):
        self.put(self.app, ' ' * (256 * 1024) + '{}')
        self.reject()
        self.node(self.app, dependencies={'b': 'file:../b', 'a': 'file:../a'})
        self.node('apps/b', dependencies={'c': 'file:../c'})
        self.node('apps/c')
        self.node('apps/a', dependencies={'b': 'file:../b'})
        for key, limit in (('_MAX_DEPTH', 2), ('_MAX_PACKAGES', 2), ('_MAX_EDGES', 3), ('_MAX_TOTAL', 64)):
            with self.subTest(limit=key), patch.object(packages, key, limit):
                self.reject()
