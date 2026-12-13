import json

from pathlib import Path
from tempfile import TemporaryDirectory

from core.v4.repair_engine import RepairEngine

from core.v4.process_lock import execution_lock

from core.v4.repair_transaction import RepairTransaction

from core.v4.repair_policy import validate_repair_path


class MockRouter:

    def __init__(self):

        self.calls = 0

    def invoke(self, role, prompt):

        self.calls += 1

        return json.dumps({
            "summary": "修复加法计算错误",
            "files": [
                {
                    "path": "main.py",
                    "content": (
                        "def add(a, b):\n"
                        "    return a + b\n"
                    ),
                }
            ],
        })


with execution_lock():

    with TemporaryDirectory() as temporary:

        root = Path(temporary)

        source = root / "main.py"

        source.write_text(
            "def add(a, b):\n"
            "    return a - b\n",
            encoding="utf-8",
        )

        test = root / "test_main.py"

        test.write_text(
            """
import unittest

from main import add


class AddTest(unittest.TestCase):

    def test_add(self):
        self.assertEqual(add(2, 3), 5)
""",
            encoding="utf-8",
        )

        original_test = test.read_bytes()

        router = MockRouter()

        engine = RepairEngine(
            router=router
        )

        result = engine.run(root)

        assert result["success"], result

        assert result["status"] == "repaired"

        assert router.calls == 1

        assert "return a + b" in source.read_text()

        assert test.read_bytes() == original_test

        print("[PASS] AI自动修复流程")

        print("[PASS] 真实重新编译")

        print("[PASS] 真实重新测试")

        print("[PASS] 测试文件未被修改")

        original = source.read_bytes()

        with RepairTransaction(root) as transaction:

            transaction.apply({
                "main.py": "print('temporary')\n",
            })

        assert source.read_bytes() == original

        print("[PASS] 未提交修复自动回滚")

        try:

            validate_repair_path(
                root,
                "../outside.py",
            )

        except PermissionError:

            print("[PASS] 修复路径越权拦截")

        else:

            raise AssertionError("越权拦截失败")

        try:

            validate_repair_path(
                root,
                "test_main.py",
            )

        except PermissionError:

            print("[PASS] 测试文件修改拦截")

        else:

            raise AssertionError("测试保护失败")


print("\nALL AI REPAIR ENGINE TESTS PASSED")
