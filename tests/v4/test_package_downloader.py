import json

from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import asdict

from core.v4.package_downloader import (
    PythonPackageDownloader,
)

from core.v4.offline_installer import (
    PythonOfflineInstaller,
)


downloader = PythonPackageDownloader()

with TemporaryDirectory() as directory:

    requirements = (
        Path(directory) / "requirements.txt"
    )

    requirements.write_text(
        "requests==2.32.5\n",
        encoding="utf-8",
    )

    print("\n===== 首次依赖下载 =====")

    first = downloader.ensure(requirements)

    print(json.dumps(
        first,
        ensure_ascii=False,
        indent=2,
    ))

    assert first["status"] in (
        "downloaded",
        "cache_hit",
    )

    print("[PASS] 真实依赖下载")

    print("\n===== 缓存复用 =====")

    second = downloader.ensure(requirements)

    assert second["status"] == "cache_hit"

    assert (
        first["cache_path"]
        == second["cache_path"]
    )

    print("[PASS] E盘依赖缓存复用")

    print("\n===== 离线安装与执行 =====")

    installer = PythonOfflineInstaller()

    result = installer.install_and_run(
        requirements,
        """
import requests

print("REQUESTS_VERSION:", requests.__version__)

assert requests.__version__ == "2.32.5"

print("OFFLINE_INSTALL_OK")
""",
    )

    print(json.dumps(
        asdict(result),
        ensure_ascii=False,
        indent=2,
    ))

    assert result.success

    assert (
        "OFFLINE_INSTALL_OK"
        in result.stdout
    )

    print("[PASS] 离线依赖安装")
    print("[PASS] 第三方库真实运行")

    requirements.write_text(
        "--extra-index-url https://example.com\n",
        encoding="utf-8",
    )

    try:

        downloader.read_requirements(
            requirements
        )

    except ValueError:

        print("[PASS] 非法依赖参数拦截")

    else:

        raise AssertionError(
            "非法依赖参数未拦截"
        )


print("\nALL PACKAGE DOWNLOAD TESTS PASSED")
