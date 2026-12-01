"""Verify or restore a complete bundle; no application dependencies required."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.portability import BundleError, restore_bundle, verify_bundle, MAX_BYTES


def main(argv=None):
    """Restore into a new directory, or verify an archive without extracting it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle")
    parser.add_argument("destination", nargs="?")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--max-gib", type=int, default=MAX_BYTES // 1024 ** 3,
                        help="Hard extraction limit; default 100 GiB")
    args = parser.parse_args(argv)
    if not 1 <= args.max_gib <= 1_048_576:
        parser.error("--max-gib must be 1..1048576")
    if not args.verify_only and not args.destination:
        parser.error("destination is required unless --verify-only is used")
    try:
        if args.verify_only:
            data = verify_bundle(args.bundle, max_bytes=args.max_gib * 1024 ** 3)
            result = {"valid": True, "files": len(data["files"]), "database_count": data["database_count"],
                      "total_bytes": data["total_bytes"], "contains_credentials": True}
        else:
            result = restore_bundle(args.bundle, args.destination, max_bytes=args.max_gib * 1024 ** 3)
    except (BundleError, OSError) as error:
        parser.exit(1, "Restore failed: " + str(error) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
