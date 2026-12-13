from pathlib import Path
from tempfile import TemporaryDirectory

from core.v4.package_manager import DependencyManager


manager = DependencyManager()


with TemporaryDirectory() as temporary:

    root = Path(temporary)

    python_dir = root / "python"

    python_dir.mkdir()

    requirements = (
        python_dir / "requirements.txt"
    )

    requirements.write_text(
        "requests==2.32.5\n",
        encoding="utf-8",
    )

    result = manager.inspect(
        python_dir,
        "python",
    )

    assert result["manager"] == "pip"

    assert result[
        "requires_dependency_analysis"
    ]

    assert result["manifests"] == [
        "requirements.txt"
    ]

    print("[PASS] Python依赖识别")

    first = result["fingerprint"]

    second = manager.inspect(
        python_dir,
        "python",
    )["fingerprint"]

    assert first == second

    print("[PASS] 依赖指纹一致性")

    requirements.write_text(
        "requests==2.32.5\nflask==3.1.2\n",
        encoding="utf-8",
    )

    third = manager.inspect(
        python_dir,
        "python",
    )["fingerprint"]

    assert first != third

    print("[PASS] 依赖变更检测")

    node_dir = root / "node"

    node_dir.mkdir()

    (node_dir / "package.json").write_text(
        '{"name":"demo"}',
        encoding="utf-8",
    )

    (node_dir / "package-lock.json").write_text(
        "{}",
        encoding="utf-8",
    )

    result = manager.inspect(
        node_dir,
        "nodejs",
    )

    assert result["manager"] == "npm"

    assert result["lockfiles"] == [
        "package-lock.json"
    ]

    print("[PASS] Node.js锁文件识别")

    go_dir = root / "go"

    go_dir.mkdir()

    (go_dir / "go.mod").write_text(
        "module example",
        encoding="utf-8",
    )

    result = manager.inspect(
        go_dir,
        "go",
    )

    assert result["manager"] == "go"

    print("[PASS] Go Modules识别")

    static_dir = root / "static"

    static_dir.mkdir()

    result = manager.inspect(
        static_dir,
        "static_web",
    )

    assert not result[
        "requires_dependency_analysis"
    ]

    print("[PASS] 无依赖项目识别")


try:

    manager.prepare_workspace("../invalid")

except ValueError:

    print("[PASS] 工作目录越权检查")

else:

    raise AssertionError("非法路径未拦截")


status = manager.cache_status()

assert status["budget_gb"] == 40

print("[PASS] E盘缓存空间检查")

print("\nALL DEPENDENCY MANAGER TESTS PASSED")
