"""Prepare a disposable, networkless workspace. No package code runs on the host."""
import json
import re
import shutil
import tomllib
from pathlib import Path

from core.v4.acceptance import Unavailable
from core.v4.package_downloader import CACHE_ROOT, PythonPackageDownloader as Wheels
from core.v4.package_manager import DependencyManager
from core.v4.workspace_manager import MAX_FILES, MAX_PROJECT_BYTES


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


def _read_bundle(source, image_id, fingerprint, target, language):
    manifest = source / "manifest.json"
    data_root = source / "bundle"
    if source.resolve() != source or manifest.is_symlink() or data_root.is_symlink():
        raise Unavailable("禁止使用链接依赖缓存")
    if not manifest.is_file() or manifest.stat().st_size > 5 * 1024**2:
        raise Unavailable("缺少离线缓存清单")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    files = data.get("files")
    if (data.get("fingerprint") != fingerprint or data.get("image_id") != image_id
            or not isinstance(files, dict) or not files or len(files) > MAX_FILES):
        raise Unavailable("离线缓存与镜像或项目清单不匹配")
    total = 0
    for name, digest in files.items():
        rel = Path(name)
        if not rel.parts or rel.is_absolute() or ".." in rel.parts or rel.as_posix() != name:
            raise Unavailable("缓存文件路径无效")
        allowed = {"nodejs": {"_cacache"}, "java_gradle": {"caches"},
                   "rust": {"registry", "git"}, "flutter": {"hosted", "hosted-hashes", "git"}}
        if language in allowed and rel.parts[0] not in allowed[language]:
            raise Unavailable("依赖包不得包含用户配置或初始化脚本")
        file = data_root / rel
        if file.resolve() != file or not file.is_file():
            raise Unavailable("缓存文件缺失或为链接")
        total += file.stat().st_size
        if total > MAX_PROJECT_BYTES:
            raise Unavailable("依赖缓存超出上限")
        out = target / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, out)
        if Wheels.sha256(out) != digest:
            raise Unavailable("离线依赖 SHA256 不匹配")


def _python_wheels(workspace, image_id, target):
    packages = set()
    for folder in (workspace, workspace / "backend", workspace / "tests"):
        req = folder / "requirements.txt"
        if req.is_file():
            packages.update(Wheels.read_requirements(req))
        project = folder / "pyproject.toml"
        if project.is_file():
            meta = tomllib.loads(project.read_text(encoding="utf-8"))
            spec = meta.get("project", {})
            if "dependencies" in spec.get("dynamic", []) or "poetry" in meta.get("tool", {}):
                raise Unavailable("请将动态依赖导出为固定版本的 requirements.txt")
            dependencies = spec.get("dependencies", [])
            if not isinstance(dependencies, list) or not all(isinstance(d, str) and '\n' not in d for d in dependencies):
                raise Unavailable("pyproject 依赖格式无效")
            packages.update(dependencies)
    if not packages:
        return False
    req = target / "pinned.txt"
    req.write_text("\n".join(sorted(packages)) + "\n", encoding="utf-8")
    packages = Wheels.read_requirements(req)
    source = CACHE_ROOT / Wheels.fingerprint(packages, image_id)
    if source.resolve() != source or not Wheels.validate_cache(source):
        raise Unavailable("未找到与依赖及镜像匹配的完整离线 wheel 缓存")
    data = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    if data.get("image_id") != image_id or data.get("packages") != packages:
        raise Unavailable("wheel 清单与当前环境不符")
    if (len(data["wheels"]) > MAX_FILES or
            sum((source / name).stat().st_size for name in data["wheels"]) > MAX_PROJECT_BYTES):
        raise Unavailable("wheel 缓存超出上限")
    for name, digest in data["wheels"].items():
        shutil.copyfile(source / name, target / name)
        if Wheels.sha256(target / name) != digest:
            raise Unavailable("wheel 复制校验失败")
    return True


def prepare_command(language, workspace, image_id, command, *, testing=False, sandbox_root=None):
    if language not in ENV and not (testing and language in ("python", "static_web")):
        return command
    target = (sandbox_root or workspace) / ".studio-deps"
    if target.exists() or target.is_symlink():
        raise Unavailable("项目占用离线缓存保留目录")
    target.mkdir()
    setup = ""
    command = list(command)
    try:
        if language in ("python", "static_web"):
            if not _python_wheels(workspace, image_id, target):
                return command
            setup = '''python -I -m venv /tmp/verify-env
export PATH=/tmp/verify-env/bin:$PATH
python -I -m pip --isolated --disable-pip-version-check install --no-cache-dir --no-index --only-binary=:all: --find-links=/workspace/.studio-deps -r /workspace/.studio-deps/pinned.txt
python -I -m pip check'''
        else:
            info = DependencyManager().inspect(workspace, language, project_root=sandbox_root)
            cache = Path(info["cache_path"])
            cached = cache.exists() or cache.is_symlink()
            if cached:
                _read_bundle(cache, image_id, info["fingerprint"], target, language)
            elif language in {"java_maven", "java_gradle", "flutter"}:
                raise Unavailable("缺少与项目匹配的离线构建和测试依赖包")
            if language == "nodejs":
                package = json.loads((workspace / "package.json").read_text(encoding="utf-8"))
                if not package.get("scripts", {}).get("test" if testing else "build"):
                    raise Unavailable("缺少 npm build/test 脚本")
                dependencies = any(package.get(key) for key in (
                    "dependencies", "devDependencies", "optionalDependencies", "peerDependencies", "workspaces"))
                if dependencies and (not info["lockfiles"] or not cached):
                    raise Unavailable("npm 项目有依赖但缺少锁文件或完整离线缓存")
                if info["lockfiles"]:
                    setup = "npm ci --offline --ignore-scripts --no-fund --no-audit"
            elif language == "java_maven":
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
            elif language == "flutter":
                if not info["lockfiles"]:
                    raise Unavailable("缺少 pubspec.lock")
                setup = "flutter pub get --offline --enforce-lockfile"
            elif language == "rust":
                if not info["lockfiles"]:
                    raise Unavailable("缺少 Cargo.lock")
                lock = tomllib.loads((workspace / "Cargo.lock").read_text(encoding="utf-8"))
                if not cached and any(pkg.get("source") for pkg in lock.get("package", [])):
                    raise Unavailable("缺少 Cargo 离线依赖缓存")
    except (OSError, TypeError, ValueError, AttributeError) as exc:
        raise Unavailable("离线依赖清单无效；请使用固定版本并检查缓存") from exc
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
