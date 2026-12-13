from pathlib import Path


def resolve_test_modules(project_path, modules):

    root = Path(project_path).resolve()

    modules = list(modules)

    backend = root / "backend"
    tests = root / "tests"

    # AI Studio 生成的标准项目结构：
    # backend/ 存放业务代码
    # tests/ 存放独立测试代码

    if not (
        backend.is_dir()
        and tests.is_dir()
        and not backend.is_symlink()
        and not tests.is_symlink()
    ):
        return modules

    python_modules = [
        module for module in modules
        if module["language"] == "python"
    ]

    if not python_modules:
        return modules

    allowed_paths = {
        root,
        backend,
        tests,
    }

    detected_paths = {
        Path(module["path"]).resolve()
        for module in python_modules
    }

    # 只合并明确属于标准目录结构的Python模块。
    # 不合并其他独立Python子项目。

    if not detected_paths <= allowed_paths:
        return modules

    if backend not in detected_paths:
        return modules

    # 第一版仅处理标准库Python项目。
    # 带独立依赖清单的复杂项目暂时保留原有策略。

    for directory in (root, backend, tests):

        for filename in (
            "requirements.txt",
            "pyproject.toml",
            "Pipfile",
            "setup.py",
        ):

            if (directory / filename).exists():
                return modules

    result = [
        module for module in modules
        if module["language"] != "python"
    ]

    result.append({
        "language": "python",
        "path": str(root),
        "relative_path": ".",
    })

    print(
        "[测试范围] Python业务代码与测试代码联合验收",
        flush=True,
    )

    return result
