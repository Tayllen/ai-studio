import json

from dataclasses import asdict

from core.v4.sandbox import DockerSandbox


sandbox = DockerSandbox()


def run_test(
    name,
    command,
    expected_exit=0,
    timeout=60,
    expected_timeout=False,
):

    print(
        f"\n===== {name} =====",
        flush=True
    )

    result = sandbox.run(
        task_id=name,
        image="alpine:latest",
        command=command,
        role="backend",
        timeout=timeout,
    )

    print(json.dumps(
        asdict(result),
        ensure_ascii=False,
        indent=2
    ))

    assert (
        result.exit_code == expected_exit
    ), "退出码不符合预期"

    assert (
        result.timed_out == expected_timeout
    ), "超时状态不符合预期"

    assert result.success == (
        expected_exit == 0
        and not expected_timeout
    )

    print(f"[PASS] {name}")


print("===== 检查运行环境 =====")

sandbox.check_environment()
sandbox.check_disk()

print("[PASS] Docker 及磁盘环境")


# 1. 基础执行

run_test(
    "basic_execution",
    ["sh", "-c", "echo SANDBOX_OK"],
)


# 2. 资源限制

run_test(
    "resource_limits",
    [
        "sh",
        "-c",
        """
        set -e
        cat /sys/fs/cgroup/cpu.max
        cat /sys/fs/cgroup/memory.max
        cat /sys/fs/cgroup/memory.swap.max
        cat /sys/fs/cgroup/pids.max

        test "$(cat /sys/fs/cgroup/cpu.max)" \
            = "600000 100000"

        test "$(cat /sys/fs/cgroup/memory.max)" \
            = "6442450944"

        test "$(cat /sys/fs/cgroup/memory.swap.max)" \
            = "0"

        test "$(cat /sys/fs/cgroup/pids.max)" \
            = "512"
        """
    ],
)


# 3. 工作区写入

run_test(
    "workspace_write",
    [
        "sh",
        "-c",
        """
        set -e
        echo TEST > /workspace/result.txt
        test "$(cat /workspace/result.txt)" = TEST
        """
    ],
)


# 4. 根文件系统只读

run_test(
    "readonly_root",
    [
        "sh",
        "-c",
        """
        if touch /forbidden.txt 2>/dev/null; then
            exit 1
        fi
        echo READONLY_OK
        """
    ],
)


# 5. 网络隔离

run_test(
    "network_isolation",
    [
        "sh",
        "-c",
        """
        set -e
        ip link
        test -z "$(ip route show default)"
        echo NETWORK_ISOLATED
        """
    ],
)


# 6. 权限限制

run_test(
    "privilege_check",
    [
        "sh",
        "-c",
        """
        set -e
        grep '^CapEff:' /proc/self/status
        grep '^NoNewPrivs:' /proc/self/status

        grep -Eq '^CapEff:[[:space:]]+0+$' \
            /proc/self/status

        grep -Eq '^NoNewPrivs:[[:space:]]+1$' \
            /proc/self/status
        """
    ],
)


# 7. 真实错误退出码

run_test(
    "exit_code",
    ["sh", "-c", "exit 7"],
    expected_exit=7,
)


# 8. 超时及自动清理

run_test(
    "timeout_cleanup",
    ["sh", "-c", "sleep 30"],
    expected_exit=124,
    timeout=3,
    expected_timeout=True,
)


# 9. 镜像白名单

try:

    sandbox.check_image("unknown:test")

except PermissionError:

    print("[PASS] 镜像白名单")

else:

    raise AssertionError(
        "镜像白名单未生效"
    )


# 10. 检查容器残留

remaining = sandbox.docker([
    "ps",
    "-aq",
    "--filter",
    "label=ai-studio.sandbox=v4",
])

assert remaining.returncode == 0
assert not remaining.stdout.strip(), (
    "存在未清理的沙箱容器"
)

print("[PASS] 容器自动清理")

print("\n==============================")
print("ALL SANDBOX TESTS PASSED")
print("==============================")
