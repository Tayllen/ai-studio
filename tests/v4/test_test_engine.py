from pathlib import Path
from tempfile import TemporaryDirectory

from core.v4.test_engine import TestEngine
from core.v4.process_lock import execution_lock


with execution_lock():

    engine = TestEngine()

    with TemporaryDirectory() as temporary:

        root = Path(temporary)

        (root / "main.py").write_text(
            "def add(a, b):\n"
            "    return a + b\n",
            encoding="utf-8",
        )

        test_file = root / "test_main.py"

        test_file.write_text(
            """
import unittest

from main import add


class AddTest(unittest.TestCase):

    def test_add(self):

        self.assertEqual(
            add(2, 3),
            5,
        )
""",
            encoding="utf-8",
        )

        module = {
            "language": "python",
            "path": str(root),
            "relative_path": ".",
        }

        report = engine.test_module(module)

        assert report["success"], report

        assert report["status"] == "passed"

        assert report["test_count"] == 1

        print("[PASS] Python真实单元测试")

        test_file.write_text(
            """
import unittest

from main import add


class AddTest(unittest.TestCase):

    def test_add(self):

        self.assertEqual(
            add(2, 3),
            100,
        )
""",
            encoding="utf-8",
        )

        report = engine.test_module(module)

        assert not report["success"]

        assert report["status"] == "failed"

        assert report["diagnosis"][
            "error_type"
        ] == "test_failure"

        print("[PASS] 业务逻辑测试失败识别")

        print("[PASS] 测试错误自动诊断")

        test_file.write_text(
            "# No actual tests\n",
            encoding="utf-8",
        )

        report = engine.test_module(module)

        assert not report["success"]

        assert report["status"] == "no_tests"

        print("[PASS] 零测试防止虚假通过")

        test_file.unlink()

        report = engine.test_module(module)

        assert report["status"] == "no_tests"

        assert not report["success"]

        print("[PASS] 无测试文件识别")


print("\nALL TEST ENGINE CHECKS PASSED")
