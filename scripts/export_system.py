"""Export all clubs, private configuration and runtime source while stopped."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.portability import BundleError, export_bundle


def main(argv=None):
    """Parse deployment paths; print only artifact identity and aggregate counts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, help="Top-level state directory containing all clubs")
    parser.add_argument("--output", required=True, help="New private ZIP path outside state")
    parser.add_argument("--env-file", help="Actual private .env used by the service, if any")
    parser.add_argument("--service-stopped", action="store_true", help="Confirm every writer has stopped")
    parser.add_argument("--service-name", help="Additionally verify this systemd unit is inactive")
    parser.add_argument("--max-gib", type=int, default=100, help="Archive data limit; default 100 GiB")
    args = parser.parse_args(argv)
    if not 1 <= args.max_gib <= 1_048_576:
        parser.error("--max-gib must be 1..1048576")
    try:
        result = export_bundle(ROOT, args.state, args.output, env_file=args.env_file,
                               service_stopped=args.service_stopped, service_name=args.service_name,
                               max_bytes=args.max_gib * 1024 ** 3)
    except (BundleError, OSError) as error:
        parser.exit(1, "Export failed: " + str(error) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
