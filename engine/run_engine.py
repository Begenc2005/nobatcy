"""Entry point for the packaged Windows build (PyInstaller)."""
import multiprocessing

from fr_engine.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
