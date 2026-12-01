"""Launch a restored installation in review mode, or explicitly cut over live."""
import argparse
import os
from pathlib import Path
import sys


def main(argv=None):
    """Default to loopback with background jobs and external sending disabled.

    --enable-live is a deliberate cutover after stopping the old instance and
    reviewing pending messages. It is never added automatically by restore.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9874)
    parser.add_argument("--enable-live", action="store_true")
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    installation = root.parent
    if not (installation / "restore-report.json").is_file():
        parser.error("This launcher is only for a restored installation")
    if not 1 <= args.port <= 65535:
        parser.error("port must be 1..65535")
    # Ignore inherited ROBORT settings: source machine paths or credentials must
    # not override the verified bundle. env_settings loads the restored file.
    for key in list(os.environ):
        if key.startswith("ROBORT_"):
            os.environ.pop(key)
    os.environ["ROBORT_STATE_DIR"] = str(installation / "state")
    os.environ["ROBORT_ENV_FILE"] = str(root / ".env.local")
    os.environ["ROBORT_LIVE_SEND"] = "1" if args.enable_live else "0"
    sys.path.insert(0, str(root))
    import uvicorn
    from app.main import create_app
    application = create_app(start_scheduler=args.enable_live, live=args.enable_live)
    uvicorn.run(application, host=args.host, port=args.port, workers=1)


if __name__ == "__main__":
    main()
