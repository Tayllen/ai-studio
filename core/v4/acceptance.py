"""V4.1: inspect local toolchains only. Planning never pulls an image."""
from pathlib import PurePosixPath
from subprocess import TimeoutExpired

from core.v4.build_registry import BUILD_REGISTRY
from core.v4.image_manager import ImageManager
from core.v4.requirement_gate import rules_for
from core.v4.image_registry import IMAGE_REGISTRY
from core.v4.project_detector import PROJECT_MARKERS, capability_gaps, layout, test_tree
from core.v4.test_registry import TEST_REGISTRY
from core.v4.target_matrix import preflight_targets
from core.v4.traceability import matrix


class Unavailable(RuntimeError):
    """Missing local prerequisites are not source defects for AI repair."""


def local_image(manager, language):
    config = IMAGE_REGISTRY.get(language)
    if not config:
        raise Unavailable(f"未配置镜像: {language}")
    try:
        info = manager.inspect(config["image"])
    except (OSError, RuntimeError, TimeoutExpired) as exc:
        raise Unavailable("无法获取本地 Rootless Docker 镜像状态") from exc
    if not info or not info.get("id"):
        raise Unavailable("本地缺少验收镜像: " + config["image"])
    return info


def inventory(languages=None):
    wanted = sorted(BUILD_REGISTRY if languages is None else languages)
    if not wanted:
        return {}
    try:
        manager = ImageManager()
        manager.sandbox.check_environment()
    except (RuntimeError, OSError, TimeoutExpired):
        return {key: "Rootless Docker 未就绪" for key in wanted}
    result = {}
    for key in wanted:
        if not all(reg.get(key, {}).get("enabled") for reg in (BUILD_REGISTRY, TEST_REGISTRY)):
            result[key] = "构建或测试未启用"
            continue
        try:
            local_image(manager, key)
            if key == "static_web":
                local_image(manager, "python")
        except Unavailable as exc:
            result[key] = str(exc)
        else:
            result[key] = "installed"
    return result


def required_stacks(plan):
    paths = {PurePosixPath(p) for t in plan["tasks"] for p in t["deliverables"]}
    filenames = {p.name for p in paths}
    stacks = {key for key, markers in PROJECT_MARKERS.items() if filenames.intersection(markers)}
    extensions = {PurePosixPath(name).suffix.lower() for name in filenames}
    for suffix, key in {".py": "python", ".php": "php", ".go": "go", ".rs": "rust",
                        ".dart": "flutter", ".vue": "nodejs", ".tsx": "nodejs",
                        ".jsx": "nodejs", ".ts": "nodejs"}.items():
        if suffix in extensions:
            stacks.add(key)
    tool_roots = {p.parent for p in paths if p.name in {"package.json", "pubspec.yaml"}}
    if any(p.suffix.lower() == ".html" and not tool_roots.intersection(p.parents) for p in paths):
        stacks.add("static_web")
    if any(p.parts[0] == "backend" and p.suffix in (".js", ".mjs", ".cjs") for p in paths):
        stacks.add("nodejs")
    front = plan.get("frontend") or {}
    labels = list(front.values()) if isinstance(front, dict) else [front]
    labels.append(plan.get("backend") or "")
    for label in labels:
        text = str(label).lower()
        for token, key in (("vue", "nodejs"), ("react", "nodejs"), ("next.js", "nodejs"),
                           ("node", "nodejs"), ("flutter", "flutter"), ("fastapi", "python"),
                           ("php", "php"), ("golang", "go"), ("gradle", "java_gradle")):
            if token in text:
                stacks.add(key)
    if (".java" in extensions or "spring" in str(plan.get("backend")).lower()) and "java_gradle" not in stacks:
        stacks.add("java_maven")
    return stacks


def native_plan_gap(plan, needed, modules, stations):
    """Permanent plan defects must not be masked by another offline native station."""
    if any('react native' in str(v).lower() for v in [plan.get('frontend'), plan.get('targets')]):
        return '不支持 React Native 原生验收'
    names = str([plan.get(k) for k in ('platforms', 'targets', 'frontend')]).lower()
    for role in ('android', 'ios'):
        if 'flutter' in needed and role in names and not any(s['role'] == role for s in stations):
            return '缺少对应原生工程或独立验收环境'
    for module in modules:
        if module['kind'] == 'flutter_native' and not any(
                s['role'] in ('android', 'ios') and s['target'] == module['relative_path'] for s in stations):
            return '缺少对应原生工程，不能只验证 Dart 源码'
    return None


def preflight(plan, available=None, *, requirement=None):
    needed = required_stacks(plan)
    available = inventory(needed) if available is None else available
    blockers = {key: available.get(key, "未配置") for key in sorted(needed)
                if available.get(key) != "installed"}
    paths = {PurePosixPath(f) for t in plan["tasks"] for f in t["deliverables"]}
    names = {p.name for p in paths if not test_tree(p.parent)}
    modules = layout(paths)
    blockers.update(capability_gaps(paths))
    for module in modules:
        if module['kind'] == 'flutter_native':
            blockers.setdefault('native', 'Flutter 应用缺少 Web 入口；此环境不支持原生构建')
    for path in sorted(paths):
        if path.name == 'pubspec.yaml' and path.with_name('pubspec.lock') not in paths:
            blockers.setdefault('flutter', 'Flutter 应用、共享包及测试工程需分别提供 pubspec.lock')
    targets = str(plan.get('targets') or '').lower()
    if any(k in targets for k in ('wechat_mini', 'miniprogram', 'mini_program', 'miniapp', '小程序')):
        blockers.setdefault('mini_program', '缺少微信小程序专用验收环境')
    if "nodejs" in needed and "package.json" not in names:
        blockers.setdefault("nodejs", "计划缺少 package.json")
    if "flutter" in needed and "pubspec.yaml" not in names:
        blockers.setdefault("flutter", "计划缺少 pubspec.yaml")
    for key, marker in (("java_gradle", "build.gradle"), ("java_maven", "pom.xml"),
                        ("go", "go.mod"), ("rust", "Cargo.toml")):
        if key in needed and not names.intersection(PROJECT_MARKERS[key]):
            blockers.setdefault(key, "计划缺少 " + marker)
    for key, lock in (("rust", "Cargo.lock"), ("flutter", "pubspec.lock")):
        if key in needed and lock not in names:
            blockers.setdefault(key, "计划缺少 " + lock)
    if "flutter" in needed and any(s in str([plan.get(k) for k in ("platforms", "targets", "frontend")]).lower()
                                   for s in ("android", "ios")):
        blockers["native"] = "当前 Flutter 仅可验收 Web，不等同于原生安装包"
    stations = preflight_targets(paths, blockers)
    problem = native_plan_gap(plan, needed, modules, stations)
    if problem:
        blockers['native'] = problem
    try:
        from core.v4.acceptance_planning import validate_review
        validate_review(plan, requirement)
        trace = matrix(plan, requirement)
        summary = dict(cases=len(trace['cases']), requirements=len(trace['requirements']),
                       unmapped=trace['unmapped'], status='not_run')
    except (ValueError, TypeError, AttributeError, KeyError):
        blockers['traceability'] = '验收用例数量、任务归属或文件关联无效'
        summary = {'status':'invalid'}
    return {"traceability": summary, "stacks": sorted(needed), "blockers": blockers, "modules": modules, "stations": stations,
            "dependencies": "生成后按锁文件和本地离线缓存校验，未验证前不保证可交付"}


def plan_project(requirement):
    from agents.manager.planning import ManagerPlanner
    available = inventory()
    plan = ManagerPlanner().plan(requirement, acceptance=available)
    from core.v4.acceptance_planning import validate_review
    validate_review(plan, requirement)
    readiness = preflight(plan, available, requirement=requirement)
    if 'acceptance_policy' in plan:
        readiness['review'] = plan['acceptance']['review']
    plan['acceptance'] = readiness
    rules = rules_for(requirement)
    if rules:
        plan["acceptance"]["test_policy"] = rules
    validate_review(plan, requirement)
    return plan
