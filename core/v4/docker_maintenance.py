import json

from core.v4.sandbox import DockerSandbox


CACHE_WARNING_GB = 20
CACHE_KEEP_GB = 10


class DockerMaintenance:

    def __init__(self):

        self.sandbox = DockerSandbox()

    def disk_usage(self):

        result = self.sandbox.docker([
            "system",
            "df",
        ])

        if result.returncode != 0:

            raise RuntimeError(
                result.stderr
            )

        return result.stdout

    def sandbox_containers(self):

        result = self.sandbox.docker([
            "ps",
            "-a",
            "--filter",
            "label=ai-studio.sandbox=v4",
            "--format",
            "{{json .}}",
        ])

        if result.returncode != 0:

            raise RuntimeError(
                result.stderr
            )

        containers = []

        for line in result.stdout.splitlines():

            if line.strip():

                containers.append(
                    json.loads(line)
                )

        return containers

    def stopped_sandboxes(self):

        result = []

        for item in self.sandbox_containers():

            if item.get("State") in (
                "exited",
                "dead",
                "created",
            ):

                result.append(item)

        return result

    def cache_cleanup_preview(self):

        return {
            "mode": "preview",
            "cache_warning_gb": CACHE_WARNING_GB,
            "cache_keep_gb": CACHE_KEEP_GB,
            "automatic_volume_removal": False,
            "automatic_image_removal": False,
            "automatic_container_removal": False,
            "stopped_sandboxes": (
                self.stopped_sandboxes()
            ),
            "docker_disk_usage": (
                self.disk_usage()
            ),
        }


if __name__ == "__main__":

    maintenance = DockerMaintenance()

    print(json.dumps(
        maintenance.cache_cleanup_preview(),
        ensure_ascii=False,
        indent=2,
    ))
