"""Prepare a disposable, networkless workspace. No package code runs on the host."""
import json
import os
import re
import tomllib
from pathlib import Path

from core.v4 import offline_supply as supply, package_manager
from core.v4.acceptance import Unavailable
from core.v4.dependency_registry import get_dependency_config
from core.v4.package_downloader import (
    CACHE_ROOT, MAX_PACKAGES, PACKAGE_PATTERN, PythonPackageDownloader as Wheels,
)
from core.v4.package_manager import DependencyManager


# Fixed container paths; no user-controlled input is interpolated into shell commands.
CACHE = "/workspace/.studio-deps"
ENV = {
    "nodejs": ["CI=true", "npm_config_offline=true", "npm_config_audit=false",
               "npm_config_fund=false", f"npm_config_cache={CACHE}"],
    "java_maven": ["MAVEN_CONFIG=/tmp/m2", "MAVEN_OPTS=-Duser.home=/tmp"],
    "java_gradle": [f"GRADLE_USER_HOME={CACHE}"],
    "rust": [f"CARGO_HOME={CACHE}", "CARGO_NET_OFFLINE=true"],
    "flutter": [f"PUB_CACHE={CACHE}", "FLUTTER_SUPPRESS_ANALYTICS=true", "CI=true"],
}


def _pins(workspace):
    packages = set()
    for folder in (workspace, workspace / "backend", workspace / "tests"):
        supply.require(not folder.is_symlink(), "依赖目录禁止链接")
        for name in ("requirements.txt", "pyproject.toml"):
            path = folder / name
            if not os.path.lexists(path):
                continue
            with supply._directory(folder) as fd, supply._file(fd, name, 65536) as (stream, size):
                text = stream.read(size + 1).decode("utf-8")
            if name == "requirements.txt":
                packages.update(line.strip() for line in text.splitlines()
                                if line.strip() and not line.lstrip().startswith("#"))
                continue
            meta = tomllib.loads(text)
            spec = meta.get("project", {})
            if "dependencies" in spec.get("dynamic", []) or "poetry" in meta.get("tool", {}):
                raise Unavailable("请将动态依赖导出为固定版本的 requirements.txt")
            dependencies = spec.get("dependencies", [])
            supply.require(isinstance(dependencies, list) and all(isinstance(d, str) for d in dependencies),
                           "pyproject 依赖格式无效")
            packages.update(d.strip() for d in dependencies)
    supply.require(len(packages) <= MAX_PACKAGES and sum(len(p) + 1 for p in packages) <= 65536,
                   "Python 依赖数量或大小超限")
    supply.require(all(PACKAGE_PATTERN.fullmatch(p) for p in packages), "Python 依赖必须固定为名称==版本")
    return tuple(sorted(packages))


def _inspect(language, workspace, image_id, project_root):
    workspace = Path(workspace).absolute()
    root = Path(project_root).absolute() if project_root is not None else workspace
    supply.require(workspace.is_relative_to(root) and workspace.resolve() == workspace
                   and root.resolve() == root and workspace.is_dir(), "项目目录无效或存在链接")
    if language in ("python", "static_web"):
        packages = _pins(workspace)
        if not packages:
            return None, []
        fingerprint = Wheels.fingerprint(packages, image_id)
        return supply.Request("python", image_id, fingerprint, CACHE_ROOT / fingerprint, root, packages), []
    config = get_dependency_config(language)
    for name in config["manifest"] + config["lockfiles"]:
        path = workspace / name
        if os.path.lexists(path):
            supply.require(not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1,
                           "项目清单或锁文件必须为普通文件且不能为链接")
    for folder in (package_manager.CACHE_DIR, package_manager.DEPENDENCY_WORK_DIR):
        supply.require(folder.resolve() == folder, "离线依赖目录禁止链接")
        supply._separate(root, folder)
    info = DependencyManager().inspect(workspace, language, project_root=project_root)
    supply.require(info["manifests"], "项目缺少依赖清单")
    req = supply.Request(language, image_id, info["fingerprint"], Path(info["cache_path"]), root)
    return req, info["lockfiles"]


def supply_request(language, workspace, image_id, *, project_root=None):
    """Identify the approved supply key with the same algorithm used in the sandbox."""
    with supply._errors():
        supply.require(language in supply.SUPPORTED, "不支持该离线依赖类型")
        request, locks = _inspect(language, workspace, image_id, project_root)
        supply.require(request, "未发现需要准备的固定版本依赖")
        if language in ("nodejs", "flutter"):
            supply.require(locks, "缺少 npm 或 pub 锁文件，无法为该项目准备离线包")
        return request


def prepare_command(language, workspace, image_id, command, *, testing=False, sandbox_root=None):
    if language not in ENV and not (testing and language in ("python", "static_web")):
        return command
    workspace = Path(workspace).absolute()
    with supply._errors(), supply.sandbox_target(Path(sandbox_root or workspace).absolute()) as target:
        request, locks = _inspect(language, workspace, image_id, sandbox_root)
        setup = ""
        command = list(command)
        if language in ("python", "static_web"):
            if not request:
                return command
            supply.prepare(request, target)
            (target / "pinned.txt").write_text("\n".join(request.packages) + "\n", encoding="utf-8")
            setup = '''python -I -m venv /tmp/verify-env
export PATH=/tmp/verify-env/bin:$PATH
python -I -m pip --isolated --disable-pip-version-check install --no-cache-dir --no-index --only-binary=:all: --find-links=/workspace/.studio-deps -r /workspace/.studio-deps/pinned.txt
python -I -m pip check'''
        else:
            if language == "nodejs":
                package = json.loads((workspace / "package.json").read_text(encoding="utf-8"),
                                     object_pairs_hook=supply._unique)
                if not package.get("scripts", {}).get("test" if testing else "build"):
                    raise Unavailable("缺少 npm build/test 脚本")
                dependencies = any(package.get(key) for key in (
                    "dependencies", "devDependencies", "optionalDependencies", "peerDependencies", "workspaces"))
                if dependencies and not locks:
                    raise Unavailable("npm 项目有依赖但缺少锁文件")
                if locks:
                    setup = "npm ci --offline --ignore-scripts --no-fund --no-audit"
                supply.prepare(request, target, required=dependencies)
            elif language == "flutter":
                if not locks:
                    raise Unavailable("缺少 pubspec.lock")
                supply.prepare(request, target)
                setup = "flutter pub get --offline --enforce-lockfile"
            elif language == "rust":
                if not locks:
                    raise Unavailable("缺少 Cargo.lock")
                lock = tomllib.loads((workspace / "Cargo.lock").read_text(encoding="utf-8"))
                supply.prepare(request, target, required=any(pkg.get("source") for pkg in lock.get("package", [])))
            else:
                supply.prepare(request, target)
            if language == "java_maven":
                command.insert(1, f"-Dmaven.repo.local={CACHE}")
            elif language == "java_gradle" and testing:
                init = target / "studio.init.gradle"
                init.write_text('''allprojects {
  tasks.withType(org.gradle.api.tasks.testing.Test).configureEach {
    afterSuite { suite, result ->
      if (!suite.parent) println("STUDIO_PASSED=" + result.successfulTestCount)
    }
  }
}
''', encoding="utf-8")
                command[1:1] = ["--init-script", f"{CACHE}/studio.init.gradle"]
    if setup:
        command = ["sh", "-ec", setup + '\nexec "$@"', "studio", *command]
    return ["env", *ENV.get(language, []), *command]


def executed_tests(language, output):
    """Return None when the runner provides no recognizable execution evidence."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", output)
    if language == "java_maven":
        runs = re.findall(r"Tests run:\s*(\d+),\s*Failures: \d+,\s*Errors: \d+,\s*Skipped:\s*(\d+)", text)
        return max((int(n) - int(s) for n, s in runs), default=None)
    patterns = {
        "nodejs": r"(?:# pass[ \t]+|^[ \t]*Tests:?[ \t]+[^\n]*?\b)(\d+)[ \t]*(?:passed\b|$)",
        "java_gradle": r"STUDIO_PASSED=(\d+)",
        "rust": r"test result: ok\. (\d+) passed",
        "flutter": r"\+(\d+)(?:\s+~\d+)?: All tests passed!",
    }
    matches = re.findall(patterns[language], text, re.MULTILINE)
    return sum(map(int, matches)) if matches else None
