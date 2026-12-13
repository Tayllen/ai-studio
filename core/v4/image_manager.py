import json
import fcntl
import time
import os
import tempfile

from pathlib import Path

from core.v4.config import BASE_DIR
from core.v4.sandbox import DockerSandbox
from core.v4.storage_manager import StorageManager

from core.v4.image_registry import (
    IMAGE_REGISTRY,
    ALLOWED_IMAGES,
    get_image_config,
)


class ImageManager:

    def __init__(self):

        self.sandbox = DockerSandbox()
        self.storage = StorageManager()

        self.state_dir = (
            BASE_DIR / "workspace" / "image_state"
        )

        self.state_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        self.lock_path = (
            self.state_dir / "images.lock"
        )

    def inspect(self, image):

        if image not in ALLOWED_IMAGES:

            raise PermissionError(
                f"镜像不在白名单: {image}"
            )

        result = self.sandbox.docker([
            "image",
            "inspect",
            image,
        ])

        if result.returncode != 0:

            if (
                "No such image" in result.stderr
                or "No such object" in result.stderr
            ):
                return None

            raise RuntimeError(result.stderr)

        data = json.loads(result.stdout)[0]

        return {
            "image": image,
            "id": data.get("Id"),
            "size_bytes": data.get("Size", 0),
            "repo_digests": data.get(
                "RepoDigests", []
            ),
            "architecture": data.get(
                "Architecture"
            ),
            "os": data.get("Os"),
        }

    def save_record(self, language, info):

        target = (
            self.state_dir / f"{language}.json"
        )

        record = {
            "language": language,
            "timestamp": time.time(),
            **info,
        }

        fd, temporary = tempfile.mkstemp(
            dir=self.state_dir,
            suffix=".tmp",
        )

        try:

            with os.fdopen(
                fd,
                "w",
                encoding="utf-8",
            ) as f:

                json.dump(
                    record,
                    f,
                    ensure_ascii=False,
                    indent=2,
                )

            os.replace(temporary, target)

        finally:

            Path(temporary).unlink(
                missing_ok=True
            )

        return record

    def ensure(self, language):

        config = get_image_config(language)

        image = config["image"]

        self.sandbox.check_environment()

        with self.lock_path.open("a+") as lock:

            fcntl.flock(
                lock.fileno(),
                fcntl.LOCK_EX,
            )

            try:

                self.storage.check_ready()

                info = self.inspect(image)

                if info is None:

                    if config.get("local_only"):
                        raise RuntimeError(f"仅允许本地预置镜像: {image}")

                    disks = self.storage.disk_status()

                    if disks["D"]["free_gb"] < 40:

                        raise RuntimeError(
                            "D盘空间不足40GB，"
                            "暂停下载新镜像"
                        )

                    print(
                        f"[镜像下载] {image}",
                        flush=True,
                    )

                    result = self.sandbox.docker(
                        ["pull", image],
                        timeout=1800,
                    )

                    if result.returncode != 0:

                        raise RuntimeError(
                            "镜像下载失败: "
                            + result.stderr
                        )

                    self.storage.check_ready()

                    info = self.inspect(image)

                    if info is None:

                        raise RuntimeError(
                            "下载完成但镜像不存在"
                        )

                else:

                    print(
                        f"[镜像复用] {image}",
                        flush=True,
                    )

                return self.save_record(
                    language,
                    info,
                )

            finally:

                fcntl.flock(
                    lock.fileno(),
                    fcntl.LOCK_UN,
                )

    def status(self):

        result = {}

        for language, config in (
            IMAGE_REGISTRY.items()
        ):

            info = self.inspect(config["image"])

            result[language] = {
                "image": config["image"],
                "installed": info is not None,
                "size_mb": (
                    round(
                        info["size_bytes"]
                        / 1024**2,
                        2,
                    )
                    if info else 0
                ),
                "id": (
                    info["id"]
                    if info else None
                ),
            }

        return result


if __name__ == "__main__":

    import argparse

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--ensure",
        choices=sorted(IMAGE_REGISTRY),
    )

    args = parser.parse_args()

    manager = ImageManager()

    if args.ensure:

        result = manager.ensure(
            args.ensure
        )

    else:

        result = manager.status()

    print(json.dumps(
        result,
        ensure_ascii=False,
        indent=2,
    ))
