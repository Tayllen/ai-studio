import json
import re
import uuid
import time

from core.v4.config import ARCHIVE_LOG_DIR
from core.v4.diagnostic_registry import (
    get_error_policy,
)


MAX_LOG_CHARS = 30000
MAX_LOCATIONS = 30


class DiagnosticsEngine:

    def __init__(self):

        self.log_root = (
            ARCHIVE_LOG_DIR / "diagnostics"
        )

    def collect_text(self, module):

        result = module.get("result") or {}

        parts = [
            str(module.get("error") or ""),
            str(result.get("stderr") or ""),
            str(result.get("stdout") or ""),
        ]

        text = "\n".join(parts)

        if len(text) > MAX_LOG_CHARS:

            half = MAX_LOG_CHARS // 2

            text = (
                text[:half]
                + "\n[中间日志已截断]\n"
                + text[-half:]
            )

        return text

    def classify(self, text, module=None):

        module = module or {}

        result = module.get("result") or {}

        lower = text.lower()

        exit_code = result.get("exit_code")

        if module.get("status") == "unsupported":
            return "unsupported"

        if result.get("timed_out"):
            return "timeout"

        if any(item in lower for item in (
            "no space left on device",
            "disk quota exceeded",
            "磁盘空间不足",
            "盘空间不足",
        )):
            return "disk_error"

        if any(item in lower for item in (
            "out of memory",
            "cannot allocate memory",
            "oomkilled",
            "memoryerror",
        )):
            return "memory_error"

        if any(item in lower for item in (
            "cannot connect to the docker daemon",
            "docker 服务不可用",
            "docker环境异常",
            "docker 缺少资源限制能力",
            "error response from daemon",
        )):
            return "docker_error"

        if any(item in lower for item in (
            "connection refused",
            "connection reset",
            "connection timed out",
            "temporary failure in name resolution",
            "network is unreachable",
            "tls handshake timeout",
            "could not resolve host",
        )):
            return "network_error"

        if any(item in lower for item in (
            "too many requests",
            "rate limit exceeded",
            "http 429",
            "status code 429",
        )):
            return "rate_limit"

        if any(item in lower for item in (
            "invalid api key",
            "authentication failed",
            "unauthorized",
            "http 401",
            "status code 401",
        )):
            return "authentication_error"

        if any(item in lower for item in (
            "permission denied",
            "operation not permitted",
            "read-only file system",
            "目录越权",
            "禁止链接",
            "非法文件路径",
        )):
            return "permission_error"

        if any(item in lower for item in (
            "requires a newer version",
            "unsupported class file major version",
            "requires python",
            "requires go >=",
            "unsupported engine",
        )):
            return "version_error"

        if any(item in lower for item in (
            "enotcached",
            "no cached version",
            "cannot access central",
            "has not been downloaded from it before",
            "no matching package named",
            "could not find package",
            "no matching distribution found",
            "could not find a version",
            "modulenotfounderror",
            "no required module provides package",
            "module lookup disabled by goproxy",
            "cannot find module",
            "could not resolve dependencies",
            "missing go.sum entry",
        )):
            return "dependency_error"

        if any(item in lower for item in (
            "syntaxerror",
            "indentationerror",
            "taberror",
            "parse error",
            "syntax error",
            "unexpected token",
            "unexpected eof",
        )):
            return "syntax_error"

        if any(item in lower for item in (
            "nameerror",
            "undefined:",
            "undefined reference",
            "cannot find symbol",
            "undefined variable",
            "undefined function",
        )):
            return "undefined_symbol"

        if any(item in lower for item in (
            "assertionerror",
            "tests failed",
            "test failed",
            "--- fail:",
            "failures:",
        )):
            return "test_failure"

        if any(item in lower for item in (
            "compilation failure",
            "compilation error",
            "compile error",
            "cannot use",
            "incompatible types",
            "type mismatch",
        )):
            return "compile_error"

        # 137 也可能由人工终止或其他 SIGKILL 导致，
        # 不能仅凭退出码断定为内存不足。
        if exit_code == 137:
            return "unknown"

        if exit_code == 124:
            return "timeout"

        return "unknown"

    def extract_locations(self, text):

        locations = []
        seen = set()

        patterns = [
            re.compile(
                r'File "([^"]+)", line (\d+)'
            ),

            re.compile(
                r'([\w./-]+\.(?:'
                r'py|go|php|java|js|ts|tsx|jsx|rs|dart'
                r')):(\d+)(?::(\d+))?'
            ),

            re.compile(
                r'in (/[^\n]+?\.php) on line (\d+)'
            ),
        ]

        for pattern in patterns:

            for match in pattern.finditer(text):

                groups = match.groups()

                filename = groups[0]

                line = int(groups[1])

                column = (
                    int(groups[2])
                    if len(groups) > 2 and groups[2]
                    else None
                )

                key = (filename, line, column)

                if key in seen:
                    continue

                seen.add(key)

                locations.append({
                    "file": filename,
                    "line": line,
                    "column": column,
                })

                if len(locations) >= MAX_LOCATIONS:
                    return locations

        return locations

    def analyze_module(self, module):

        if (
            module.get("success")
            and module.get("status") == "passed"
        ):

            return {
                "language": module.get("language"),
                "relative_path": module.get("relative_path"),
                "status": "passed",
                "repairable": False,
            }

        text = self.collect_text(module)

        error_type = self.classify(
            text,
            module,
        )

        policy = get_error_policy(
            error_type
        )

        return {
            "language": module.get("language"),
            "relative_path": module.get("relative_path"),
            "source": module.get("source"),
            "status": "failed",
            "error_type": error_type,
            "locations": self.extract_locations(text),
            "diagnostic_text": text,
            "classification_method": "local_rules",
            **policy,
        }

    def analyze_build(self, report):

        modules = [
            self.analyze_module(module)
            for module in report.get("modules", [])
        ]

        failures = [
            item
            for item in modules
            if item["status"] == "failed"
        ]

        repairable = [
            item
            for item in failures
            if item["repairable"]
        ]

        counts = {}

        for item in failures:

            error_type = item["error_type"]

            counts[error_type] = (
                counts.get(error_type, 0) + 1
            )

        return {
            "timestamp": time.strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "project": report.get("project"),
            "build_report": report.get("report_path"),
            "build_success": report.get("success", False),
            "total_modules": len(modules),
            "failed_modules": len(failures),
            "repairable_modules": len(repairable),
            "manual_or_system_modules": (
                len(failures) - len(repairable)
            ),
            "error_counts": counts,
            "modules": modules,
        }

    def save(self, report):

        self.log_root.mkdir(
            parents=True,
            exist_ok=True,
        )

        path = self.log_root / (
            "diagnostics-"
            + uuid.uuid4().hex[:12]
            + ".json"
        )

        report["report_path"] = str(path)

        path.write_text(
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        return path


if __name__ == "__main__":

    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser()

    parser.add_argument("build_report")

    args = parser.parse_args()

    source = json.loads(
        Path(args.build_report).read_text(
            encoding="utf-8"
        )
    )

    engine = DiagnosticsEngine()

    report = engine.analyze_build(source)

    engine.save(report)

    print(json.dumps(
        report,
        ensure_ascii=False,
        indent=2,
    ))
