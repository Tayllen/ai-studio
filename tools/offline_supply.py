"""Operator CLI. Run with Python -I -B from a trusted studio checkout."""
import argparse
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.v4 import offline_supply as supply
from core.v4.acceptance import Unavailable
from core.v4.offline_env import supply_request


def main(argv=None):
    parser = argparse.ArgumentParser(description="按模块指纹和镜像 ID 管理已批准的离线依赖")
    parser.add_argument("action", choices=("identify", "pack", "import"))
    parser.add_argument("--language", required=True, choices=supply.SUPPORTED)
    parser.add_argument("--module", type=Path, required=True)
    parser.add_argument("--project-root", type=Path, help="多模块项目根目录，用于本地路径依赖指纹")
    parser.add_argument("--image-id", required=True, help="验收使用的真实镜像 ID，不能用 tag 代替")
    parser.add_argument("--source", type=Path, help="仅 pack：已审批的独立原始库存目录")
    parser.add_argument("--pins-only", action="store_true", help="Python：仅选固定版本（需列出全部间接依赖）")
    parser.add_argument("--npm-lock-only", action="store_true", help="npm：按 v2/v3 锁的 integrity 筛选内容")
    args = parser.parse_args(argv)
    if args.npm_lock_only and (args.action != "pack" or args.language != "nodejs"):
        parser.error("--npm-lock-only 仅用于 nodejs pack")
    if (args.action == "pack") != bool(args.source):
        parser.error("仅 pack 需要且必须提供 --source")
    if args.pins_only and (args.action != "pack" or args.language != "python"):
        parser.error("--pins-only 仅用于 Python pack")
    try:
        request = supply_request(args.language, args.module, args.image_id, project_root=args.project_root)
        result = "identified"
        if args.action == "pack":
            result = supply.pack(request, args.source, pins_only=args.pins_only,
                                 npm_module=args.module if args.npm_lock_only else None)
        elif args.action == "import":
            result = supply.import_cache(request)
        print(json.dumps({"status": result, "language": request.language,
                          "fingerprint": request.fingerprint, "image_id": request.image_id,
                          "supply": str(request.supply), "cache": str(request.cache)}, sort_keys=True))
        return 0
    except Unavailable as error:
        print(f"离线依赖不可用：{error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
