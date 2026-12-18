import json
import os
import shutil
import subprocess
import time
import uuid

from dataclasses import dataclass, asdict
from pathlib import Path

from core.v4.config import (
    SANDBOX_DIR,
    ARCHIVE_LOG_DIR,
    D_DRIVE,
    E_DRIVE,
    MIN_D_FREE_GB,
    MIN_E_FREE_GB,
    MAX_TASK_CPU,
    MAX_TASK_MEMORY_MB,
    HEAVY_TASK_TIMEOUT,
    get_role_resources,
)


# 仅允许经过管理员确认的镜像。
# 后续根据实际开发语言扩展。
from core.v4.image_registry import ALLOWED_IMAGES, IMAGE_REGISTRY


@dataclass
class SandboxResult:
    task_id: str
    container: str
    image: str
    exit_code: int
    success: bool
    timed_out: bool
    duration: float
    stdout: str
    stderr: str
    log_path: str


class DockerSandbox:

    def __init__(self):
        self.root = SANDBOX_DIR.resolve()
        self.log_root = (
            ARCHIVE_LOG_DIR / "sandbox"
        ).resolve()

        self.root.mkdir(
            parents=True,
            exist_ok=True
        )

        self.log_root.mkdir(
            parents=True,
            exist_ok=True
        )

        self.docker_env = os.environ.copy()
        self.docker_env.pop(
            "DOCKER_CONTEXT",
            None
        )

        self.docker_env["DOCKER_HOST"] = (
            f"unix:///run/user/{os.getuid()}/docker.sock"
        )

    def docker(self, args, timeout=30):

        return subprocess.run(
            ["docker", *args],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=self.docker_env,
        )

    def check_environment(self):

        result = self.docker([
            "info",
            "--format",
            "{{json .}}"
        ])

        if result.returncode != 0:
            raise RuntimeError(
                "Docker 服务不可用: "
                + result.stderr
            )

        info = json.loads(result.stdout)

        security = info.get(
            "SecurityOptions", []
        )

        if not any(
            "name=rootless" in x
            for x in security
        ):
            raise RuntimeError(
                "拒绝执行：必须使用 Rootless Docker"
            )

        if str(info.get(
            "CgroupVersion"
        )) != "2":
            raise RuntimeError(
                "必须使用 Cgroup v2"
            )

        if info.get(
            "CgroupDriver"
        ) != "systemd":
            raise RuntimeError(
                "必须使用 systemd Cgroup 驱动"
            )

        required = [
            "MemoryLimit",
            "SwapLimit",
            "CpuCfsQuota",
            "CpuCfsPeriod",
            "PidsLimit",
        ]

        for key in required:
            if not info.get(key):
                raise RuntimeError(
                    f"Docker 缺少资源限制能力: {key}"
                )

        return info

    def check_disk(self):

        for path, minimum in (
            (D_DRIVE, MIN_D_FREE_GB),
            (E_DRIVE, MIN_E_FREE_GB),
        ):

            if not path.is_mount():
                raise RuntimeError(
                    f"磁盘未挂载: {path}"
                )

            free = (
                shutil.disk_usage(path).free
                / 1024 ** 3
            )

            if free < minimum:
                raise RuntimeError(
                    f"磁盘空间不足: {path}, "
                    f"剩余 {free:.2f} GiB"
                )

    def prepare_workspace(self, task_id):

        if not task_id or not all(
            c.isascii() and (
                c.isalnum() or c in "-_"
            )
            for c in task_id
        ):
            raise ValueError("非法任务编号")

        path = (
            self.root / task_id
        ).resolve()

        if not path.is_relative_to(
            self.root
        ):
            raise PermissionError(
                "工作目录越权"
            )

        path.mkdir(
            parents=True,
            exist_ok=True
        )

        return path

    def check_image(self, image):

        if image not in ALLOWED_IMAGES:
            raise PermissionError(
                f"镜像不在白名单中: {image}"
            )

        result = self.docker([
            "image",
            "inspect",
            image
        ])

        if result.returncode != 0:
            raise RuntimeError(
                f"镜像尚未安装: {image}"
            )

    def cleanup(self, name):

        result = self.docker([
            "rm",
            "-f",
            name
        ])

        if (
            result.returncode != 0
            and "No such container"
            not in result.stderr
        ):
            raise RuntimeError(
                "容器清理失败: "
                + result.stderr
            )

    def run(
        self,
        task_id,
        image,
        command,
        role="backend",
        timeout=None,
    ):

        self.check_environment()
        self.check_disk()
        self.check_image(image)

        if not isinstance(command, list):
            raise TypeError(
                "command 必须是参数列表"
            )

        if not command or not all(
            isinstance(x, str)
            for x in command
        ):
            raise ValueError("执行命令无效")

        workdir = self.prepare_workspace(
            task_id
        )

        resources = get_role_resources(role)

        cpu = resources["cpu"]
        memory = resources["memory_mb"]
        pids = resources["pids"]

        if timeout is None:
            timeout = resources["timeout"]

        if not 0 < cpu <= MAX_TASK_CPU:
            raise ValueError("CPU 配额无效")

        if not 0 < memory <= MAX_TASK_MEMORY_MB:
            raise ValueError("内存配额无效")

        if not 0 < timeout <= HEAVY_TASK_TIMEOUT:
            raise ValueError("超时配置无效")

        if not 0 < pids <= 1024:
            raise ValueError("PID 配额无效")

        run_id = uuid.uuid4().hex[:12]
        name = f"agent-v4-{run_id}"

        log_file = (
            self.log_root
            / f"{task_id}_{run_id}.json"
        )

        # The official Gradle image declares a VOLUME. --read-only alone still
        # gives it a writable anonymous Docker volume. Keep all caches in the
        # disposable /workspace and mask only that predeclared mount.
        masks = []
        if image == IMAGE_REGISTRY['java_gradle']['image']:
            masks = ['--tmpfs', '/home/gradle/.gradle:ro,nosuid,nodev,noexec,size=64k']

        args = [
            "run",
            "--rm",
            "--name", name,
            "--label", "ai-studio.sandbox=v4",
            "--pull=never",

            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",

            "--cpus", str(cpu),
            "--memory", f"{memory}m",
            "--memory-swap", f"{memory}m",
            "--pids-limit", str(pids),

            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=256m",
            *masks,

            "--mount",
            (
                f"type=bind,"
                f"source={workdir},"
                f"target=/workspace"
            ),

            "--workdir", "/workspace",

            "--env", "HOME=/tmp",

            image,
            *command,
        ]

        started = time.monotonic()
        timed_out = False
        stdout = ""
        stderr = ""
        exit_code = -1
        cleanup_error = ""

        try:

            process = self.docker(
                args,
                timeout=timeout
            )

            stdout = process.stdout
            stderr = process.stderr
            exit_code = process.returncode

        except subprocess.TimeoutExpired as e:

            timed_out = True
            exit_code = 124

            def normalize(value):
                if isinstance(value, bytes):
                    return value.decode(
                        "utf-8",
                        errors="replace"
                    )
                return value or ""

            stdout = normalize(e.stdout)
            stderr = normalize(e.stderr)
            stderr += "\n任务执行超时"

        finally:

            try:
                self.cleanup(name)

            except Exception as e:
                cleanup_error = str(e)
                stderr += (
                    "\n清理异常: "
                    + cleanup_error
                )

        result = SandboxResult(
            task_id=task_id,
            container=name,
            image=image,
            exit_code=exit_code,
            success=(
                exit_code == 0
                and not timed_out
                and not cleanup_error
            ),
            timed_out=timed_out,
            duration=round(
                time.monotonic() - started,
                3
            ),
            stdout=stdout,
            stderr=stderr,
            log_path=str(log_file),
        )

        log_file.write_text(
            json.dumps(
                asdict(result),
                ensure_ascii=False,
                indent=2
            ),
            encoding="utf-8"
        )

        return result
