"""Only temporary files. No package manager, network, service, image or real cache."""
import base64
import hashlib
import io
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from core.v4 import offline_env, offline_supply as supply, package_manager
from core.v4.acceptance import Unavailable
from core.v4.offline_env import prepare_command, supply_request
from tools.offline_supply import main


IMAGE = "sha256:" + "a" * 64
WHEEL = "my_pkg-1.2-py3-none-any.whl"
NODE = "_cacache/content-v2/sha512/aa/bb/test"
PUB = "hosted/pub.dev/example-1.0.0/lib/a.dart"
GRADLE = "caches/modules-2/files-2.1/a/b/1.0/test.jar"


def put(path, data=b"payload"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    return path


class OfflineSupplyTest(unittest.TestCase):
    def setUp(self):
        base = self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project = base / "project"
        self.raw = base / "approved"
        self.project.mkdir()
        self.raw.mkdir()
        for mod, key, value in (
            (supply, "SUPPLY_ROOT", base / "supply"),
            (package_manager, "CACHE_DIR", base / "cache"),
            (package_manager, "DEPENDENCY_WORK_DIR", base / "work"),
            (offline_env, "CACHE_ROOT", base / "cache/python"),
        ):
            self.enterContext(patch.object(mod, key, value))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("no subprocess")))
        self.enterContext(patch("socket.socket", side_effect=AssertionError("no network")))

    def fixture(self, language="nodejs"):
        files, artifact = {
            "nodejs": ({"package.json": '{"dependencies":{"demo":"1"},"scripts":{"test":"never"}}',
                        "package-lock.json": '{"lockfileVersion":3}'}, NODE),
            "flutter": ({"pubspec.yaml": "name: demo\n", "pubspec.lock": "packages: {}\n"}, PUB),
            "python": ({"backend/requirements.txt": "# demo\nMy-pkg==1.2\n"}, WHEEL),
            "java_gradle": ({"build.gradle.kts": "never()", "gradle.lockfile": "demo:1"}, GRADLE),
        }[language]
        for name, text in files.items():
            put(self.project / name, text)
        put(self.raw / artifact)
        return supply_request(language, self.project, IMAGE)

    def prepare(self, language="nodejs"):
        return " ".join(prepare_command(language, self.project, IMAGE, ["test"], testing=True))

    def test_commands_use_only_verified_files(self):
        for lang, rel, expected in (("nodejs", NODE, "npm ci --offline --ignore-scripts"),
                                    ("flutter", PUB, "flutter pub get --offline --enforce-lockfile"),
                                    ("java_gradle", GRADLE, "--init-script"),
                                    ("python", WHEEL, "--no-index")):
            with self.subTest(lang=lang):
                self.project = self.base / ("project-" + lang)
                self.raw = self.base / ("approved-" + lang)
                req = self.fixture(lang)
                self.assertEqual(supply.pack(req, self.raw), "packed")
                self.assertFalse(req.cache.exists())
                self.assertIn(expected, self.prepare(lang))
                self.assertEqual((self.project / ".studio-deps" / rel).read_bytes(), b"payload")
                self.assertEqual(supply.prepare(req), "existing")
                if req.wheel:
                    self.assertTrue(offline_env.Wheels.validate_cache(req.cache))
                    self.assertEqual((self.project / ".studio-deps/pinned.txt").read_text(), "My-pkg==1.2\n")
                with self.assertRaises(Unavailable):
                    self.prepare(lang)

    def test_cli_identify_pack_import_repeated_and_conflict(self):
        req = self.fixture()
        args = ["--module", str(self.project), "--language", "nodejs", "--image-id", IMAGE]
        for action, expected in (("identify", "identified"), ("pack", "packed"), ("pack", "existing"),
                                 ("import", "imported"), ("import", "existing")):
            with redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(main([action, *args] + (["--source", str(self.raw)] if action == "pack" else [])), 0)
                result = json.loads(stdout.getvalue())
            self.assertEqual(result["status"], expected)
            self.assertEqual(result["fingerprint"], req.fingerprint)
        put(self.raw / NODE, "other")
        with redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(main(["pack", *args, "--source", str(self.raw)]), 2)
            self.assertIn("冲突", stderr.getvalue())
        self.assertEqual((req.supply / "bundle" / NODE).read_bytes(), b"payload")
        self.assertEqual((req.cache / "bundle" / NODE).read_bytes(), b"payload")

    def test_pin_selection_and_missing_wheels(self):
        req = self.fixture("python")
        put(self.raw / "extra-1-py3-none-any.whl")
        put(self.project / "pyproject.toml", '[project]\ndependencies=["other==2"]\n')
        req = supply_request("python", self.project, IMAGE)
        with self.assertRaisesRegex(Unavailable, "缺少"):
            supply.pack(req, self.raw, pins_only=True)
        self.assertFalse(req.supply.exists())
        put(self.raw / "other-2-py3-none-any.whl")
        supply.pack(req, self.raw, pins_only=True)
        self.assertEqual({p.name for p in req.supply.glob("*.whl")}, {WHEEL, "other-2-py3-none-any.whl"})
        self.assertIn("--no-index", self.prepare("static_web"))

    def test_lock_or_image_miss_does_not_import(self):
        req = self.fixture()
        supply.pack(req, self.raw)
        with self.assertRaisesRegex(Unavailable, "缺少"):
            prepare_command("nodejs", self.project, "image-b", ["test"], testing=True)
        put(self.project / "package-lock.json", "{}")
        with self.assertRaisesRegex(Unavailable, "缺少"):
            self.prepare()
        (self.project / "package-lock.json").unlink()
        with self.assertRaisesRegex(Unavailable, "锁文件"):
            self.prepare()
        self.assertFalse(req.cache.exists())
        self.assertFalse((self.project / ".studio-deps").exists())

    def test_invalid_supply_never_leaves_partial_cache(self):
        req = self.fixture()
        supply.pack(req, self.raw)
        payload = req.supply / "bundle" / NODE
        manifest = req.supply / "manifest.json"
        original = json.loads(manifest.read_text())
        for key, value in (("image_id", "image-b"), ("fingerprint", "0" * 64),
                           ("files", {"../escape": "0" * 64}), ("total_bytes", 13)):
            put(manifest, json.dumps({**original, key: value}))
            with self.assertRaises(Unavailable):
                self.prepare()
        put(manifest, json.dumps(original))
        put(payload, "corrupt")
        with self.assertRaisesRegex(Unavailable, "SHA256"):
            self.prepare()
        payload.unlink()
        with self.assertRaises(Unavailable):
            self.prepare()
        self.assertFalse(req.cache.exists())
        self.assertFalse((self.project / ".studio-deps").exists())
        self.assertEqual(list(req.cache.parent.iterdir()), [])
        self.assertFalse(list(self.project.glob(".deps-*")))

    def test_pollution_is_never_repaired_or_overwritten(self):
        req = self.fixture("flutter")
        supply.pack(req, self.raw)
        req.cache.mkdir(parents=True)
        with self.assertRaises(Unavailable):
            supply.prepare(req)
        self.assertEqual(list(req.cache.iterdir()), [])
        req.cache.rmdir()
        supply.prepare(req)
        extra = put(req.cache / "bundle/hosted/extra")
        with self.assertRaisesRegex(Unavailable, "污染"):
            self.prepare("flutter")
        extra.unlink()
        bad = put(req.cache / "bundle" / PUB, "altered")
        with self.assertRaisesRegex(Unavailable, "SHA256"):
            self.prepare("flutter")
        self.assertEqual(bad.read_text(), "altered")

    def test_no_project_supply_or_links(self):
        req = self.fixture()
        put(self.project / "stock" / NODE)
        for path in (self.project / "stock", self.base):
            with self.assertRaises(Unavailable):
                supply.pack(req, path)
        link = self.base / "link"
        link.symlink_to(self.raw, target_is_directory=True)
        with self.assertRaises(Unavailable):
            supply.pack(req, link)
        payload = self.raw / NODE
        payload.unlink()
        outside = put(self.base / "outside")
        for create in (lambda: payload.symlink_to(outside), lambda: os.link(outside, payload),
                       lambda: os.mkfifo(payload)):
            create()
            with self.assertRaises(Unavailable):
                supply.pack(req, self.raw)
            payload.unlink()
        put(payload)
        supply.pack(req, self.raw)
        req.cache.parent.mkdir(parents=True)
        req.cache.symlink_to(req.supply, target_is_directory=True)
        with self.assertRaises(Unavailable):
            self.prepare()
        req.cache.unlink()
        manifest = req.supply / "manifest.json"
        manifest.rename(self.base / "manifest")
        manifest.symlink_to(self.base / "manifest")
        with self.assertRaises(Unavailable):
            self.prepare()

    def test_gradle_config_and_limits(self):
        req = self.fixture("java_gradle")
        injected = put(self.raw / "init.d/evil.gradle")
        with self.assertRaises(Unavailable):
            supply.pack(req, self.raw)
        injected.unlink()
        injected.parent.rmdir()
        for key in ("MAX_PROJECT_BYTES", "MAX_FILES", "_MAX_MANIFEST"):
            with patch.object(supply, key, 1 if key != "MAX_FILES" else 0):
                with self.assertRaisesRegex(Unavailable, "超限"):
                    supply.pack(req, self.raw)
                self.assertFalse(req.supply.exists())
        supply.pack(req, self.raw)
        with patch.object(supply, "MAX_PROJECT_BYTES", 1):
            with self.assertRaisesRegex(Unavailable, "超限"):
                self.prepare("java_gradle")
        self.assertFalse(req.cache.exists())

    def test_concurrent_import_does_not_replace(self):
        req = self.fixture()
        supply.pack(req, self.raw)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: supply.prepare(req), range(6)))
        self.assertEqual(results.count("imported"), 1)
        self.assertEqual(results.count("existing"), 5)
        self.assertEqual(list(req.cache.parent.iterdir()), [req.cache])

    def test_no_deps_and_unpinned(self):
        self.assertEqual(prepare_command("python", self.project, IMAGE, ["a"], testing=False), ["a"])
        put(self.project / "requirements.txt", "unsafe>=2")
        with self.assertRaisesRegex(Unavailable, "固定"):
            self.prepare("python")
        put(self.project / "requirements.txt", "")
        self.assertEqual(self.prepare("python"), "test")
        self.assertFalse(supply.SUPPLY_ROOT.exists())

    def test_npm_selection_reads_only_approved_content_and_rechecks_integrity(self):
        self.fixture()
        blob = b"temporary approved tarball fixture"
        digest = hashlib.sha512(blob)
        sri = "sha512-" + base64.b64encode(digest.digest()).decode()
        lock = {"lockfileVersion": 3, "packages": {"": {}, "node_modules/x": {"integrity": sri}}}
        put(self.project / "package-lock.json", json.dumps(lock))
        req = supply_request("nodejs", self.project, IMAGE)
        key = digest.hexdigest()
        path = f"_cacache/content-v2/sha512/{key[:2]}/{key[2:4]}/{key[4:]}"
        with self.assertRaisesRegex(Unavailable, "缺少"):
            supply.pack(req, self.raw, npm_module=self.project)
        put(self.raw / path, b"corrupt")
        with self.assertRaisesRegex(Unavailable, "integrity"):
            supply.pack(req, self.raw, npm_module=self.project)
        self.assertFalse(req.supply.exists())
        put(self.raw / path, blob)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["pack", "--module", str(self.project), "--language", "nodejs",
                                   "--image-id", IMAGE, "--source", str(self.raw), "--npm-lock-only"]), 0)
        self.assertIn("npm ci --offline", self.prepare())
        self.assertEqual((self.project / ".studio-deps" / path).read_bytes(), blob)
        self.assertFalse((self.project / ".studio-deps" / NODE).exists())

    def test_legacy_cache_without_extra_fields(self):
        for lang, rel in (("python", WHEEL), ("nodejs", NODE)):
            self.project = self.base / ("old-project-" + lang)
            self.raw = self.base / ("old-stock-" + lang)
            req = self.fixture(lang)
            hashes = {rel: hashlib.sha256(b"payload").hexdigest()}
            data = {"image_id": IMAGE}
            if req.wheel:
                put(req.cache / rel)
                data.update(wheels=hashes, packages=list(req.packages))
            else:
                put(req.cache / "bundle" / rel)
                data.update(files=hashes, fingerprint=req.fingerprint)
            put(req.cache / "manifest.json", json.dumps(data))
            self.prepare(lang)
            self.assertFalse(supply.SUPPLY_ROOT.exists())
            self.assertEqual((self.project / ".studio-deps" / rel).read_bytes(), b"payload")

    def test_module_fingerprint_includes_local_packages(self):
        module = self.project / "app"
        put(module / "package.json", '{"dependencies":{"lib":"file:../lib"},"scripts":{"test":"never"}}')
        put(module / "package-lock.json", "{}")
        lib = put(self.project / "lib/package.json", '{"name":"lib","version":"1.0.0"}')
        put(self.raw / NODE)
        req = supply_request("nodejs", module, IMAGE, project_root=self.project)
        supply.pack(req, self.raw)
        put(lib, '{"name":"lib","version":"2.0.0"}')
        with self.assertRaisesRegex(Unavailable, "缺少"):
            prepare_command("nodejs", module, IMAGE, ["test"], testing=True, sandbox_root=self.project)
        put(lib, '{"name":"lib","version":"1.0.0"}')
        prepare_command("nodejs", module, IMAGE, ["test"], testing=True, sandbox_root=self.project)
        self.assertTrue((self.project / ".studio-deps" / NODE).is_file())
        self.assertFalse((module / ".studio-deps").exists())

    def test_project_cannot_supply_or_redirect_trust_root(self):
        req = self.fixture()
        forged = self.project / "offline-supply"
        with patch.object(supply, "SUPPLY_ROOT", forged):
            with self.assertRaises(Unavailable):
                self.prepare()
        forged.mkdir()
        supply.SUPPLY_ROOT.symlink_to(forged, target_is_directory=True)
        with self.assertRaises(Unavailable):
            self.prepare()
        supply.SUPPLY_ROOT.unlink()
        supply.pack(req, self.raw)
        target = req.supply / "bundle"
        target.rename(self.base / "outside")
        target.symlink_to(self.base / "outside", target_is_directory=True)
        with self.assertRaises(Unavailable):
            self.prepare()
        self.assertFalse(req.cache.exists())

    def test_storage_budget_checked_before_publish(self):
        req = self.fixture()
        supply.pack(req, self.raw)
        req.cache.parent.mkdir(parents=True)
        with patch.object(supply, "DATA_DIR", self.base), \
             patch("core.v4.storage_manager.StorageManager.check_ready", return_value=True), \
             patch.object(package_manager.DependencyManager, "cache_status",
                          return_value={"total_gb": 0.999999999, "budget_gb": 1}):
            with self.assertRaisesRegex(Unavailable, "预算"):
                self.prepare()
        self.assertFalse(req.cache.exists())
        self.assertFalse((self.project / ".studio-deps").exists())

    def test_manifest_rejects_duplicate_keys_and_untrusted_file_names(self):
        req = self.fixture()
        supply.pack(req, self.raw)
        manifest = req.supply / "manifest.json"
        original = manifest.read_text()
        put(manifest, '{"image_id":"forged",' + original[1:])
        with self.assertRaisesRegex(Unavailable, "重复"):
            self.prepare()
        put(manifest, original)
        put(req.supply / "bundle/_cacache/unsafe\\file")
        with self.assertRaisesRegex(Unavailable, "路径"):
            self.prepare()
        self.assertFalse(req.cache.exists())

    def test_legacy_rust_no_external_deps_and_node_no_lock(self):
        put(self.project / "Cargo.toml", "[package]")
        put(self.project / "Cargo.lock", '[[package]]\nname="demo"\n')
        self.assertIn("CARGO_NET_OFFLINE=true", self.prepare("rust"))
        self.project = self.base / "node"
        put(self.project / "package.json", '{"scripts":{"test":"never"}}')
        self.assertNotIn("npm ci", self.prepare())
        self.assertFalse(supply.SUPPLY_ROOT.exists())
