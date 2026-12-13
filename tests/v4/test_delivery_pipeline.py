from pathlib import Path
from tempfile import TemporaryDirectory

from core.v4.delivery_pipeline import DeliveryPipeline
from core.v4.artifact_manager import ArtifactManager
from core.v4.process_lock import execution_lock


with execution_lock():

    with TemporaryDirectory(
        prefix="delivery-test-"
    ) as directory:

        root = Path(directory)

        source = root / "calculator.py"

        source.write_text(
            "def add(a, b):\n"
            "    return a + b\n",
            encoding="utf-8",
        )

        (root / "test_calculator.py").write_text(
            """
import unittest
from calculator import add

class CalculatorTest(unittest.TestCase):

    def test_add(self):
        self.assertEqual(add(10, 20), 30)
""",
            encoding="utf-8",
        )

        (root / ".env").write_text(
            "TEST_SECRET=DO_NOT_COPY",
            encoding="utf-8",
        )

        pipeline = DeliveryPipeline()

        report = pipeline.run(root)

        assert report["success"], report

        assert report["status"] == "delivered"

        print("[PASS] 真实质量验收")
        print("[PASS] 自动交付")

        target = Path(
            report["delivery"]["delivery_path"]
        )

        assert target.is_dir()

        assert (
            target / "source/calculator.py"
        ).is_file()

        assert not (
            target / "source/.env"
        ).exists()

        print("[PASS] 凭据文件排除")

        manager = ArtifactManager()

        assert manager.verify(target)

        print("[PASS] SHA256完整性校验")

        try:

            manager.deliver(
                root,
                {"success": False},
            )

        except RuntimeError:

            print("[PASS] 拒绝未通过验收的项目")

        else:

            raise AssertionError(
                "错误项目被允许交付"
            )

        delivered_source = (
            target / "source/calculator.py"
        )

        original = delivered_source.read_bytes()

        try:

            delivered_source.write_text(
                "modified",
                encoding="utf-8",
            )

            try:

                manager.verify(target)

            except RuntimeError:

                print("[PASS] 交付文件篡改检测")

            else:

                raise AssertionError(
                    "未检测到文件修改"
                )

        finally:

            delivered_source.write_bytes(original)

        assert manager.verify(target)

        print("交付目录:", target)

print("\nALL DELIVERY PIPELINE TESTS PASSED")
