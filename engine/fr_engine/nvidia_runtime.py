"""Windows only: make the bundled CUDA, cuDNN and TensorRT libraries loadable.

The NVIDIA build of the installer puts these DLLs in ``<engine>/nvidia``. They are loaded up front,
in dependency order, so ONNX Runtime's CUDA and TensorRT providers find them whatever DLL search
mode is in effect. The graphics driver itself (nvcuda.dll) still comes from the NVIDIA driver.
"""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

# Dependency order worked out from the import tables of the pinned libraries.
ORDER = ("cudart64_12.dll", "cublasLt64_12.dll", "cublas64_12.dll", "cufft64_11.dll", "cudnn64_9.dll",
         "nvinfer_10.dll", "nvinfer_plugin_10.dll", "nvonnxparser_10.dll")
STATUS: dict = {"dir": "", "loaded": [], "failed": {}}
_done = False


def setup() -> dict:
    global _done
    if _done or os.name != "nt":
        return STATUS
    _done = True
    candidates = [os.environ.get("FR_NVIDIA_DIR"), str(Path(sys.executable).resolve().parent / "nvidia")]
    folder = next((Path(c) for c in candidates if c and Path(c).is_dir()), None)
    if folder is None:
        return STATUS
    STATUS["dir"] = str(folder)
    os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")
    try:
        os.add_dll_directory(str(folder))
    except OSError:
        pass
    for name in ORDER:
        path = folder / name
        if not path.is_file():
            STATUS["failed"][name] = "file missing"
            continue
        try:
            ctypes.WinDLL(str(path))
            STATUS["loaded"].append(name)
        except OSError as exc:
            STATUS["failed"][name] = str(exc)
    return STATUS
