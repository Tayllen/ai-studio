import json

from pathlib import Path
from tempfile import TemporaryDirectory

from core.v4.project_detector import ProjectDetector


with TemporaryDirectory() as temporary:

    root = Path(temporary)

    files = {
        "backend/go.mod": "module example",
        "frontend/web/package.json": "{}",
        "frontend/h5/index.html": "<html></html>",
        "frontend/app/pubspec.yaml": "name: demo",
        "services/java/pom.xml": "<project/>",
        "services/php/composer.json": "{}",
        "scripts/main.py": "print('hello')",
        "services/rust/Cargo.toml": "[package]",
        "node_modules/demo/package.json": "{}",
    }

    for filename, content in files.items():

        path = root / filename

        path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        path.write_text(
            content,
            encoding="utf-8",
        )

    detector = ProjectDetector(root)

    result = detector.summary()

    print(json.dumps(
        result,
        ensure_ascii=False,
        indent=2,
    ))

    expected = {
        "go",
        "nodejs",
        "static_web",
        "flutter",
        "java_maven",
        "php",
        "python",
        "rust",
    }

    assert set(result["languages"]) == expected

    assert result["total"] == 8

    assert not any(
        "node_modules" in item["relative_path"]
        for item in result["projects"]
    )

    print("[PASS] 多语言项目识别")
    print("[PASS] 多端项目识别")
    print("[PASS] 自动忽略依赖目录")
    print("[PASS] 编译模块目录识别")

print("\nALL PROJECT DETECTOR TESTS PASSED")
