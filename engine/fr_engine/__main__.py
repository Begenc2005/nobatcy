"""Command line entry point: ``fr-engine serve`` and maintenance commands."""
from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
import sys
import zipfile
from pathlib import Path

from .config import Paths


def import_models(zip_path: Path, models_dir: Path) -> int:
    """Unpack a models archive (person/, face/, rec/, spoof/) into the models directory."""
    n = 0
    root = models_dir.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            if info.is_dir() or not info.filename.lower().endswith(".onnx"):
                continue
            target = (models_dir / info.filename).resolve()
            if root not in target.parents:  # refuse paths that escape the models directory
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(target, "wb") as dst:
                while chunk := src.read(1 << 22):
                    dst.write(chunk)
            n += 1
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fr-engine")
    ap.add_argument("--data", help="data directory (database, keys, caches)")
    ap.add_argument("--models", help="models directory")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the engine")
    s.add_argument("--host", default=os.environ.get("FR_HOST", "127.0.0.1"))
    s.add_argument("--port", type=int, default=int(os.environ.get("FR_PORT", "8750")))
    s.add_argument("--ui", help="folder with the built console to serve at /")
    sub.add_parser("hardware", help="print detected hardware and the automatic profile")
    m = sub.add_parser("import-models", help="unpack a models .zip")
    m.add_argument("zip")
    r = sub.add_parser("reset-password", help="set a new password for an account")
    r.add_argument("username")
    args = ap.parse_args(argv)

    if args.data:
        os.environ["FR_DATA_DIR"] = args.data
    if args.models:
        os.environ["FR_MODELS_DIR"] = args.models
    paths = Paths.from_env()
    paths.ensure()
    if sys.stdout is None or sys.stderr is None:  # windowed build on Windows: keep a log file instead
        log = open(paths.data_dir / "engine.log", "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stderr = log
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.cmd == "hardware":
        from . import hardware

        hw = hardware.detect()
        print(json.dumps({"hardware": hw.to_dict(), "auto_profile": hardware.auto_profile(hw),
                          "models_dir": str(paths.models_dir)}, indent=2))
        return 0
    if args.cmd == "import-models":
        print(f"{import_models(Path(args.zip), paths.models_dir)} model files copied to {paths.models_dir}")
        return 0
    if args.cmd == "reset-password":
        from sqlalchemy import delete, select

        from .store import Session, User, hash_password, open_db

        pw = getpass.getpass("New password: ")
        if len(pw) < 8:
            print("Password must be at least 8 characters.", file=sys.stderr)
            return 1
        with open_db(paths.db_url)() as db:
            u = db.scalar(select(User).where(User.username == args.username.lower()))
            if u is None:
                print("No such account.", file=sys.stderr)
                return 1
            u.pw_hash, u.active = hash_password(pw), True
            db.execute(delete(Session).where(Session.user_id == u.id))
            db.commit()
        print("Password updated.")
        return 0

    import uvicorn

    from .api import create_app
    from .core import Core

    core = Core(paths)
    ui = Path(args.ui) if args.ui else None
    if ui is None:
        bundled = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "ui"
        ui = bundled if bundled.is_dir() else None
    try:
        uvicorn.run(create_app(core, ui), host=args.host, port=args.port, log_level="info", use_colors=False)
    finally:
        core.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
