import hashlib
import json
import shutil
import time
import uuid
import re

from pathlib import Path

from core.v4.config import ARTIFACT_DIR
from core.v4.workspace_manager import WorkspaceManager
from core.v4 import assurance
from core.v4.requirement_gate import approved_rules, evaluate, valid_proof
from core.v4.storage_manager import StorageManager


# Old releases remain intact. A project with explicit evidence requirements
# must never reuse an otherwise identical previous-policy artifact.
POLICY = "v41"
STRICT_POLICY = "v44"


def policy_for(rules):
    return STRICT_POLICY if rules is not None else POLICY


class ArtifactManager:

    def __init__(self):

        self.root = ARTIFACT_DIR.resolve()

        self.workspace = WorkspaceManager()

        self.storage = StorageManager()

    def sha256(self, path):

        digest = hashlib.sha256()

        with path.open("rb") as file:

            for block in iter(
                lambda: file.read(1024 * 1024),
                b"",
            ):

                digest.update(block)

        return digest.hexdigest()

    def create_manifest(self, root):

        files = []

        for path in sorted(root.rglob("*")):

            if path.is_symlink():

                raise PermissionError(
                    "交付目录禁止符号链接"
                )

            if not path.is_file():

                continue

            files.append({
                "path": path.relative_to(root).as_posix(),
                "bytes": path.stat().st_size,
                "sha256": self.sha256(path),
            })

        return {
            "created_at": time.strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "total_files": len(files),
            "total_bytes": sum(
                item["bytes"] for item in files
            ),
            "files": files,
        }

    def verify(self, directory):
        root = Path(directory).absolute()
        if root.resolve() != root or not root.is_relative_to(self.root) or root == self.root:
            raise PermissionError("交付目录越权或为链接")
        path = root / "manifest.json"
        if path.is_symlink() or not path.is_file():
            raise RuntimeError("交付清单缺失或为链接")
        manifest = json.loads(path.read_text(encoding="utf-8"))
        actual = self.create_manifest(root)
        files = [f for f in actual["files"] if f["path"] != "manifest.json"]
        if (manifest.get("files") != files or manifest.get("total_files") != len(files)
                or manifest.get("total_bytes") != sum(f["bytes"] for f in files)):
            raise RuntimeError("交付物完整性校验失败")
        return True

    def project_dir(self, source):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", source.name):
            raise ValueError("非法项目编号")
        directory = self.root / source.name
        if directory.is_symlink():
            raise PermissionError("非法交付目录")
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def _validate_release(self, target, source, hashes, *, reused):
        self.verify(target)
        manifest_bytes = (target / "manifest.json").read_bytes()
        manifest = json.loads(manifest_bytes)
        summary = json.loads((target / "reports/repair_report.json").read_text(encoding="utf-8"))
        fingerprint = self.workspace.fingerprint(hashes)
        expected = {"source/" + name: digest for name, digest in hashes.items()}
        actual = {item["path"]: item["sha256"] for item in manifest["files"]}
        rules = approved_rules(source, hashes)
        if (rules and not valid_proof(summary.get("test_policy"), rules)) or (
                not rules and "test_policy" in summary):
            raise RuntimeError("交付包缺少匹配的需求测试门槛证据")
        extended = assurance.policy(source, hashes)
        if extended:
            if not assurance.check_current(source, hashes, summary.get('assurance_proof')):
                raise RuntimeError('扩展验收凭据已变更、过期或不完整，请复验')
        elif 'assurance_proof' in summary:
            raise RuntimeError('项目与扩展验收凭据不匹配')
        if (manifest.get("policy") != (assurance.POLICY if extended else policy_for(rules)) or manifest.get("project_id") != source.name
                or manifest.get("release_id") != target.name
                or manifest.get("source_sha256") != fingerprint or not hashes
                or set(actual) != set(expected) | {"reports/repair_report.json", "DELIVERY.md"}
                or any(actual.get(k) != v for k, v in expected.items())
                or summary.get("source_sha256") != fingerprint
                or summary.get("quality_status") != "passed"
                or summary.get("build_passed") is not True or summary.get("tests_passed") is not True
                or summary.get("build_modules", 0) < 1 or summary.get("test_modules", 0) < 1):
            raise RuntimeError("已有交付与源码或验收证据不符，请人工检查")
        if self.workspace.hashes(source) != hashes:
            raise RuntimeError("交付期间源文件发生变化")
        return {"success": True, "status": "delivered", "project_id": source.name,
                "release_id": target.name, "delivery_path": str(target), "reused": reused,
                "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                "source_sha256": fingerprint, "files": manifest["total_files"],
                "bytes": manifest["total_bytes"]}

    def canonical(self, source, hashes):
        policy = policy_for(approved_rules(source, hashes))
        if assurance.policy(source, hashes):
            policy = assurance.POLICY
        return self.project_dir(source) / f"release_{policy}_{self.workspace.fingerprint(hashes)}"

    def lookup(self, source, hashes):
        target = self.canonical(source, hashes)
        if not target.exists() and not target.is_symlink():
            return None
        return self._validate_release(target, source, hashes, reused=True)

    def deliver(self, project_path, repair_report, *, hashes=None, new_release=False):
        self.storage.check_ready()
        quality = repair_report.get("quality") or {}
        if (not repair_report.get("success") or not quality.get("success")
                or quality.get("status") != "passed"
                or not all((quality.get(key) or {}).get("success") and quality[key].get("passed", 0) > 0
                           for key in ("build", "tests"))):
            raise RuntimeError("缺少通过的真实构建或测试报告")
        source = Path(project_path).resolve()
        if hashes is None:
            hashes = self.workspace.hashes(source)
        if not hashes or self.workspace.hashes(source) != hashes:
            raise RuntimeError("项目为空或验收后源文件发生变化")
        target = self.canonical(source, hashes)
        rules = approved_rules(source, hashes)
        proof = quality.get("test_policy")
        if rules and (not valid_proof(proof, rules) or proof != evaluate(rules, quality["tests"])):
            raise RuntimeError("需求测试门槛未通过或证据与测试报告不一致")
        if rules is None and proof is not None:
            raise RuntimeError("验收门槛与项目需求不一致")
        extended = assurance.policy(source, hashes)
        record = quality.get('assurance_proof')
        if extended:
            details = quality.get('assurance') or {}
            if (not assurance.check_current(source, hashes, record, quality) or details.get('status') != 'passed'
                    or details.get('blockers') != [] or details.get('source_sha256') != record['source_sha256']
                    or not assurance.match_details(record, details)):
                raise RuntimeError('无有效独立审查和业务验收证据，不得交付')
        elif record is not None:
            raise RuntimeError('意外的扩展验收凭据')
        if target.exists() or target.is_symlink():
            if not new_release:
                return self.lookup(source, hashes)
            target = target.with_name(target.name + "_" + uuid.uuid4().hex[:12])
        staging = target.parent / (".staging_" + uuid.uuid4().hex)
        staging.mkdir(exist_ok=False)
        try:
            self.workspace.copy_project(source, staging / "source")
            if self.workspace.hashes(staging / "source") != hashes:
                raise RuntimeError("暂存区与验收源码不符")
            fingerprint = self.workspace.fingerprint(hashes)
            reports = staging / "reports"
            reports.mkdir()
            # Only archive the verdict, never raw diagnostics or model data.
            summary = {"repair_status": repair_report["status"],
                       "repair_attempts": repair_report.get("attempts", 0),
                       "source_sha256": fingerprint, "quality_status": quality["status"],
                       "build_passed": True, "tests_passed": True,
                       "build_modules": quality["build"]["passed"], "test_modules": quality["tests"]["passed"]}
            if rules:
                summary["test_policy"] = proof
            if extended:
                summary['assurance_proof'] = record
            (reports / "repair_report.json").write_text(
                json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            (staging / "DELIVERY.md").write_text(
                f"# AI Studio {'V4.4' if rules or extended else 'V4.1'} Delivery\n\n项目编号：{source.name}\n\n交付版本：{target.name}\n\n"
                f"构建状态：通过\n\n测试状态：通过\n\n源码 SHA256：{fingerprint}\n", encoding="utf-8")
            manifest = self.create_manifest(staging)
            manifest.update(policy=assurance.POLICY if extended else policy_for(rules), project_id=source.name, release_id=target.name,
                            source_sha256=fingerprint)
            (staging / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            self.verify(staging)
            self.storage.check_ready()
            if self.workspace.hashes(source) != hashes:
                raise RuntimeError("交付期间源文件发生变化")
            if target.exists() or target.is_symlink():
                raise RuntimeError("交付目录已存在，禁止覆盖")
            staging.rename(target)
            return self._validate_release(target, source, hashes, reused=False)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
