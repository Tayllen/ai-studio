from pathlib import Path
from tempfile import TemporaryDirectory

from core.v4.build_engine import BuildEngine
from core.v4.process_lock import execution_lock


with execution_lock():

    engine = BuildEngine()

    with TemporaryDirectory() as temporary:

        root = Path(temporary)

        backend = root / "backend"
        backend.mkdir()

        source = backend / "main.py"

        source.write_text(
            "def add(a, b):\n"
            "    return a + b\n",
            encoding="utf-8",
        )

        frontend = root / "frontend"
        frontend.mkdir()

        (frontend / "index.html").write_text(
            "<html><body>Hello</body></html>",
            encoding="utf-8",
        )

        (backend / ".env").write_text(
            "TEST_SECRET=DO_NOT_COPY",
            encoding="utf-8",
        )

        original = source.read_bytes()

        report = engine.build_project(root)

        assert report["success"]

        assert report["passed"] == 2

        print("[PASS] Python语法编译")
        print("[PASS] 静态网页文件检查")
        print("[PASS] 多语言项目构建")

        assert source.read_bytes() == original

        print("[PASS] 原始项目文件保护")

        for module in report["modules"]:

            workspace = Path(module["workspace"])

            assert not (
                workspace / ".env"
            ).exists()

        print("[PASS] 凭据文件排除")

        source.write_text(
            "def invalid(:\n",
            encoding="utf-8",
        )

        report = engine.build_project(root)

        assert not report["success"]

        assert report["failed"] >= 1

        print("[PASS] 错误代码识别")
        print("[PASS] 真实构建失败状态")

        assert Path(
            report["report_path"]
        ).is_file()

        print("[PASS] E盘构建报告")

print("\nALL BUILD ENGINE TESTS PASSED")
