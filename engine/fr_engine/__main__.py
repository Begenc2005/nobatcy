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


def selftest(paths: Paths, profile: str = "auto", runs: int = 5) -> dict:
    """Load every model of a profile on the strongest available hardware path and time it."""
    import time

    import numpy as np

    from . import hardware, models, nvidia_runtime

    hw = hardware.detect()
    active = hardware.auto_profile(hw) if profile == "auto" else profile
    files = hardware.resolve(active, paths.models_dir)
    chain = hardware.provider_chain(hw, active, paths.data_dir / "trt_cache")
    from . import probe

    out: dict = {"ok": False, "hardware": hw.to_dict(), "nvidia_runtime": nvidia_runtime.STATUS, "profile": active,
                 "provider_chain": [c if isinstance(c, str) else c[0] for c in chain],
                 "provider_tests": list(probe.RESULTS.values()), "files": files, "models": {}}
    complete = bool(files["person"] and files["face"] and files["recognizers"])
    if not complete:
        out["error"] = f"some models of this profile are missing in {paths.models_dir}"
    rng = np.random.default_rng(1)
    frame = rng.integers(0, 255, (720, 1280, 3), dtype=np.uint8)
    crop = rng.integers(0, 255, (112, 112, 3), dtype=np.uint8)

    def timed(name: str, build, call) -> None:
        entry: dict = {}
        out["models"][name] = entry
        try:
            t0 = time.time()
            obj = build()
            entry["load_seconds"] = round(time.time() - t0, 1)
            entry["provider"] = obj.sess.get_providers()[0]
            call(obj)  # warm-up
            t0 = time.time()
            for _ in range(max(1, runs)):
                call(obj)
            entry["ms"] = round(1000 * (time.time() - t0) / max(1, runs), 1)
        except Exception as exc:  # noqa: BLE001 - report it, keep testing the rest
            entry["error"] = str(exc)[-400:]
        entry["attempts"] = models.REPORT.get(name, [])

    md = paths.models_dir
    if files["person"]:
        timed(Path(files["person"]).name, lambda: models.PersonDetector(md / files["person"], chain), lambda m: m(frame))
    if files["face"]:
        timed(Path(files["face"]).name, lambda: models.FaceDetector(md / files["face"], chain),
              lambda m: m(frame[:640, :640], 0.5, 640))
    for r in files["recognizers"]:
        timed(Path(r).name, lambda r=r: models.Embedder(md / r, chain), lambda m: m.embed([crop]))
    # The models that ship inside the engine: the passport picture reader and the body pose model.
    out["builtin"] = {}
    try:
        from .ocr import MrzReader

        t0 = time.time()
        MrzReader(md).read(frame)
        out["builtin"]["passport_reader"] = {"ok": True, "ms": round(1000 * (time.time() - t0))}
    except Exception as exc:  # noqa: BLE001
        out["builtin"]["passport_reader"] = {"ok": False, "error": str(exc)[-300:]}
    try:
        from .pose import PoseEstimator, find_model

        pose = PoseEstimator(find_model(md))
        t0 = time.time()
        pose(frame, (400, 100, 700, 700))
        out["builtin"]["pose"] = {"ok": True, "ms": round(1000 * (time.time() - t0))}
    except Exception as exc:  # noqa: BLE001
        out["builtin"]["pose"] = {"ok": False, "error": str(exc)[-300:]}
    out["complete"] = complete
    out["ok"] = (bool(out["models"]) and all("error" not in e for e in out["models"].values())
                 and all(b["ok"] for b in out["builtin"].values()))
    return out


AUTOSTART_OFF = "autostart-off"  # in the data folder: Windows must not start the engine


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fr-engine")
    ap.add_argument("--data", help="data directory (database, keys, caches)")
    ap.add_argument("--models", help="models directory")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the engine")
    s.add_argument("--host", default=os.environ.get("FR_HOST", "127.0.0.1"))
    s.add_argument("--port", type=int, default=int(os.environ.get("FR_PORT", "8750")))
    s.add_argument("--ui", help="folder with the built console to serve at /")
    s.add_argument("--no-tls", action="store_true", help="plain HTTP (only behind a proxy that adds HTTPS itself)")
    s.add_argument("--autostart", action="store_true",
                   help="started by Windows at sign-in or boot: does nothing when starting with Windows is turned off")
    lc = sub.add_parser("license", help="show this computer's machine code and the licence state")
    lc.add_argument("--install", metavar="FILE_OR_TEXT", help="install a licence file or licence text")
    ti = sub.add_parser("tls-init", help="make the HTTPS certificate if there is none yet")
    ti.add_argument("--trust", action="store_true", help="also add it to this computer's trusted roots (administrator)")
    sub.add_parser("tls-untrust", help="remove the engine's certificate from this computer's trusted roots")
    sub.add_parser("hardware", help="print detected hardware and the automatic profile")
    m = sub.add_parser("import-models", help="unpack a models .zip")
    m.add_argument("zip")
    r = sub.add_parser("reset-password", help="set a new password for an account")
    r.add_argument("username")
    em = sub.add_parser("encrypt-models", help=argparse.SUPPRESS)  # build checks: encrypt test models with a given key
    em.add_argument("src")
    em.add_argument("dst")
    em.add_argument("--model-key", required=True)
    rp = sub.add_parser("read-passport", help="read the MRZ from a picture of a passport or ID card and print the fields")
    rp.add_argument("image")
    pr = sub.add_parser("probe", help=argparse.SUPPRESS)  # internal: one provider, in a process of its own
    pr.add_argument("name")
    pr.add_argument("options")
    pr.add_argument("out")
    t = sub.add_parser("selftest", help="load the models, time them and report which hardware path each one uses")
    t.add_argument("--profile", default="auto", choices=["auto", "cpu", "light", "balanced", "ultra"])
    t.add_argument("--runs", type=int, default=5)
    t.add_argument("--out", help="also write the report to this file")
    t.add_argument("--model-key", help=argparse.SUPPRESS)  # diagnostics with model files encrypted for a given key
    args = ap.parse_args(argv)

    if args.cmd == "probe":
        from . import probe

        return probe.run_child(args.name, json.loads(args.options), args.out)
    if args.data:
        os.environ["FR_DATA_DIR"] = args.data
    if args.models:
        os.environ["FR_MODELS_DIR"] = args.models
    paths = Paths.from_env()
    paths.ensure()
    if sys.stdout is None or sys.stderr is None:  # windowed build on Windows: keep a log file instead
        path = paths.data_dir / "engine.log"
        try:  # one old log is kept; the log never grows beyond about 20 MB in all
            if path.exists() and path.stat().st_size > 10 * 1024 * 1024:
                path.replace(paths.data_dir / "engine.old.log")
        except OSError:
            pass
        log = open(path, "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stderr = log
        import faulthandler  # a crash inside native code (a GPU driver, ONNX Runtime) still leaves its trace here
        faulthandler.enable(log)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.cmd == "hardware":
        from . import hardware

        hw = hardware.detect()
        print(json.dumps({"hardware": hw.to_dict(), "auto_profile": hardware.auto_profile(hw),
                          "models_dir": str(paths.models_dir)}, indent=2))
        return 0
    if args.cmd == "license":
        from .license import LicenseError, LicenseManager
        from .store import Vault, open_db

        paths.ensure()
        open_db(paths.db_url)
        lic = LicenseManager(paths.data_dir, Vault(paths.data_dir))
        if args.install:
            text = Path(args.install).read_text() if os.path.exists(args.install) else args.install
            try:
                lic.install(text)
            except LicenseError as exc:
                print(json.dumps({"ok": False, "error": exc.code, "machine_code": lic.code}, indent=2))
                return 1
        print(json.dumps(lic.status(), indent=2))
        return 0 if lic.valid else 1
    if args.cmd in ("tls-init", "tls-untrust"):
        from .store import Vault
        from .tls import Tls

        paths.ensure()
        tls = Tls(paths.data_dir, Vault(paths.data_dir))
        if args.cmd == "tls-untrust":
            print(json.dumps({"removed": tls.ca_cert.exists() and tls.untrust()}))
            return 0
        tls.ensure()
        out = {"certificate": str(tls.ca_cert), "fingerprint": tls.fingerprint(), "thumbprint": tls.thumbprint()}
        if args.trust:
            out["trusted"] = tls.trust()
        print(json.dumps(out, indent=2))
        return 0
    if args.cmd == "encrypt-models":
        from . import modelcrypt

        n = 0
        for f in sorted(Path(args.src).rglob("*.onnx")):
            modelcrypt.encrypt_file(f, Path(args.dst) / f.relative_to(args.src), bytes.fromhex(args.model_key))
            n += 1
        print(f"encrypted {n} model files")
        return 0
    if args.cmd == "read-passport":
        import cv2
        import numpy as np

        from .ocr import MrzReader

        img = cv2.imdecode(np.fromfile(args.image, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            print(json.dumps({"ok": False, "error": "bad_image"}))
            return 1
        res = MrzReader(paths.models_dir).read(img)
        print(json.dumps(res, indent=2))
        return 0 if res.get("valid") else 1
    if args.cmd == "selftest":
        from . import models as _models

        if args.model_key:
            _models.set_key(bytes.fromhex(args.model_key))
        else:  # the key of the installed licence
            from .license import LicenseManager
            from .store import Vault

            paths.ensure()
            _models.set_key(LicenseManager(paths.data_dir, Vault(paths.data_dir)).model_key())
        report = selftest(paths, args.profile, args.runs)
        text = json.dumps(report, indent=2)
        print(text)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
        return 0 if report["ok"] else 1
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

    if args.autostart and (paths.data_dir / AUTOSTART_OFF).exists():
        # Turned off in Settings: Windows still starts us, we leave at once. The console starts us when opened.
        logging.getLogger("fr").info("starting with Windows is turned off; exiting")
        return 0

    import threading

    import uvicorn

    from .api import create_app
    from .core import Core
    from .tls import Tls

    core = Core(paths)
    ui = Path(args.ui) if args.ui else None
    if ui is None:
        bundled = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "ui"
        ui = bundled if bundled.is_dir() else None
    secure = {}
    if not args.no_tls and os.environ.get("FR_TLS", "1") != "0":
        core.tls = Tls(paths.data_dir, core.vault)
        core.tls.ensure()
        secure = {"ssl_certfile": str(core.tls.cert), "ssl_keyfile": str(core.tls.key),
                  "ssl_keyfile_password": core.tls.password()}
    config = uvicorn.Config(create_app(core, ui), host=args.host, port=args.port, log_level="info", use_colors=False,
                            timeout_graceful_shutdown=5, **secure)
    config.load()

    def keep_certificate_current() -> None:
        """A new address or an ageing certificate: make a new one and serve it, without a restart."""
        while not core._stop.wait(1800.0):
            try:
                if core.tls.ensure():
                    config.ssl.load_cert_chain(str(core.tls.cert), str(core.tls.key), core.tls.password())
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).exception("certificate renewal failed")

    if core.tls is not None:
        threading.Thread(target=keep_certificate_current, daemon=True, name="tls").start()
    server = uvicorn.Server(config)

    def request_exit() -> None:
        """The stop button of the console: a clean stop, and a hard one if something hangs."""
        server.should_exit = True
        killer = threading.Timer(20.0, lambda: os._exit(0))
        killer.daemon = True
        killer.start()

    core.request_exit = request_exit
    try:
        server.run()
    finally:
        core.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
