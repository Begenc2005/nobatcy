"""Check a GPU provider in a separate process before the engine uses it.

Graphics driver stacks can crash the whole process when something is wrong (no card, a broken driver, a
missing runtime). The engine therefore tries each GPU provider once on a tiny model in a child process;
a provider that fails or crashes there is left out, with the reason kept for Settings -> Engine.
"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

# A two-layer network (Conv + Relu, 1x3x16x16): enough to make a provider initialise and run.
TINY_MODEL = base64.b64decode(
    "CAg63gIKIgoBeAoBdxIBYyIEQ29udioRCgRwYWRzQAFAAUABQAGgAQcKDAoBYxIBeSIEUmVsdRIFcHJvYmUq6AEIAggDCAMIAxAB"
    "ItgBFP/NPMxw2LyXKAM+TN6rPAFp2739G5Q9lIeFPlL2QT7+HxC+RJSBvhBL/72+agc8SRXuvvA7M72eKX++5vcVvrHt3r16joG9"
    "l5qoPbqBVT5Yl9K8Be2LPlw7CL6B+o893Ac5Pp4HmjzGRBi+9cQ8vgh8u71EYjQ9EsVOvkxbK73obwK9xYfdPUjZLz2Ij5E9c+cF"
    "vuZb1LzljiA+Z+2YPqbtgL6aBps+UdGJPjgDID5epFg9MZWAvSNNlT7/usg+x3y4Pqiqhj4NYpI9snZ3vl2GaboxcgY+QgF3WhsK"
    "AXgSFgoUCAESEAoCCAEKAggDCgIIEAoCCBBiGwoBeRIWChQIARIQCgIIAQoCCAIKAggQCgIIEEIECgAQDQ=="
)
RESULTS: dict[str, dict] = {}  # provider key -> {"provider", "ok", "detail"}


def _key(name: str, options: dict) -> str:
    return name + json.dumps(options, sort_keys=True)


def run_child(name: str, options: dict, out_file: str) -> int:
    """Runs inside the child process. Writes the verdict to ``out_file``."""
    import numpy as np

    from . import nvidia_runtime
    from .models import native_stderr

    verdict = {"ok": False, "detail": ""}
    try:
        nvidia_runtime.setup()
        import onnxruntime as ort

        so = ort.SessionOptions()
        so.log_severity_level = 3
        if name == "DmlExecutionProvider":
            so.enable_mem_pattern = False
            so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        said = io.StringIO()
        with native_stderr() as err, contextlib.redirect_stdout(said):
            sess = ort.InferenceSession(TINY_MODEL, so, providers=[(name, options)])
            actual = sess.get_providers()[0]
            if actual == name:
                sess.run(None, {"x": np.ones((1, 3, 16, 16), np.float32)})
        text = (said.getvalue().strip() + " " + err["text"]).strip()
        verdict = {"ok": actual == name, "detail": "" if actual == name else (text[-500:] or "provider could not be created")}
    except Exception as exc:  # noqa: BLE001
        verdict = {"ok": False, "detail": str(exc).strip()[-500:]}
    Path(out_file).write_text(json.dumps(verdict), encoding="utf-8")
    return 0 if verdict["ok"] else 3


def check(name: str, options: dict | None = None, timeout: float = 300.0) -> dict:
    """Verdict for one provider, from a child process. Cached for the life of the engine."""
    options = dict(options or {})
    # The cache settings point at real folders; the probe must not fill them.
    probe_options = {k: v for k, v in options.items() if "cache" not in k and "profile" not in k}
    key = _key(name, probe_options)
    if key in RESULTS:
        return RESULTS[key]
    fd, out_file = tempfile.mkstemp(suffix=".json", prefix="fr-probe-")
    os.close(fd)
    os.unlink(out_file)
    args = ["probe", name, json.dumps(probe_options), out_file]
    cmd = [sys.executable, *args] if getattr(sys, "frozen", False) else [sys.executable, "-m", "fr_engine", *args]
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    result = {"provider": name, "ok": False, "detail": ""}
    try:
        proc = subprocess.run(cmd, timeout=timeout, creationflags=flags, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            verdict = json.loads(Path(out_file).read_text(encoding="utf-8"))
            result.update(ok=bool(verdict.get("ok")), detail=str(verdict.get("detail", "")))
        except Exception:  # noqa: BLE001 - no verdict file: the child died before it could write one
            result["detail"] = f"the test process stopped unexpectedly (exit code {proc.returncode})"
    except subprocess.TimeoutExpired:
        result["detail"] = "the test process did not finish in time"
    except Exception as exc:  # noqa: BLE001
        result["detail"] = f"the test process could not be started: {exc}"
    finally:
        with contextlib.suppress(OSError):
            os.unlink(out_file)
    RESULTS[key] = result
    return result
