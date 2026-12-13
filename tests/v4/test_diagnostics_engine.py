from core.v4.diagnostics_engine import DiagnosticsEngine


engine = DiagnosticsEngine()


cases = [
    (
        "SyntaxError: invalid syntax",
        "syntax_error",
    ),
    (
        "IndentationError: unexpected indent",
        "syntax_error",
    ),
    (
        "main.go:12:5: undefined: user",
        "undefined_symbol",
    ),
    (
        "cannot find symbol",
        "undefined_symbol",
    ),
    (
        "ModuleNotFoundError: No module named requests",
        "dependency_error",
    ),
    (
        "module lookup disabled by GOPROXY=off",
        "dependency_error",
    ),
    (
        "No space left on device",
        "disk_error",
    ),
    (
        "out of memory",
        "memory_error",
    ),
    (
        "TLS handshake timeout",
        "network_error",
    ),
    (
        "HTTP 429 Too Many Requests",
        "rate_limit",
    ),
    (
        "authentication failed",
        "authentication_error",
    ),
    (
        "Cannot connect to the Docker daemon",
        "docker_error",
    ),
    (
        "Permission denied",
        "permission_error",
    ),
    (
        "AssertionError: expected 5, got 4",
        "test_failure",
    ),
    (
        "unsupported class file major version",
        "version_error",
    ),
    (
        "unexpected internal condition",
        "unknown",
    ),
]


for message, expected in cases:

    result = engine.classify(message)

    assert result == expected, (
        f"{message}: {result} != {expected}"
    )

    print("[PASS]", expected)


assert engine.classify(
    "",
    {
        "result": {
            "timed_out": True,
        }
    }
) == "timeout"

print("[PASS] timeout")


assert engine.classify(
    "",
    {
        "status": "unsupported",
    }
) == "unsupported"

print("[PASS] unsupported")


locations = engine.extract_locations(
    'File "/workspace/main.py", line 12\n'
    'backend/main.go:20:5: undefined: user\n'
)

assert len(locations) == 2

assert locations[0]["line"] == 12

assert locations[1]["line"] == 20

assert locations[1]["column"] == 5

print("[PASS] 文件与行号定位")


report = engine.analyze_build({
    "project": "/tmp/test",
    "success": False,
    "modules": [
        {
            "language": "python",
            "status": "failed",
            "success": False,
            "result": {
                "stderr": "SyntaxError: invalid syntax",
            },
        },
        {
            "language": "go",
            "status": "failed",
            "success": False,
            "result": {
                "stderr": "No space left on device",
            },
        },
    ],
})

assert report["failed_modules"] == 2

assert report["repairable_modules"] == 1

assert report["manual_or_system_modules"] == 1

print("[PASS] 自动修复任务筛选")


path = engine.save(report)

assert path.is_file()

print("[PASS] E盘诊断报告")

print("\nALL DIAGNOSTICS ENGINE TESTS PASSED")
