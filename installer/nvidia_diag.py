"""Build-time diagnosis for the NVIDIA bundle on a machine without an NVIDIA card.

Loads the bundled libraries, asks the CUDA runtime what it sees, then lets ONNX Runtime try its CUDA
provider while recording every exception raised inside the process, so the real reason for a failed
load is visible (not just Windows' "DLL initialization routine failed").

    python nvidia_diag.py <folder with the NVIDIA DLLs>
"""
import ctypes
import os
import sys
from ctypes import wintypes

nv = sys.argv[1]
os.environ["PATH"] = nv + os.pathsep + os.environ["PATH"]
os.add_dll_directory(nv)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.GetModuleHandleW.restype = wintypes.HMODULE
k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
k32.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]


def version(path: str) -> str:
    v = ctypes.WinDLL("version")
    size = v.GetFileVersionInfoSizeW(path, None)
    if not size:
        return "?"
    buf = ctypes.create_string_buffer(size)
    v.GetFileVersionInfoW(path, 0, size, buf)
    p, n = ctypes.c_void_p(), wintypes.UINT()
    if not v.VerQueryValueW(buf, "\\", ctypes.byref(p), ctypes.byref(n)):
        return "?"
    f = ctypes.cast(p, ctypes.POINTER(ctypes.c_uint32 * 13)).contents
    return f"{f[2] >> 16}.{f[2] & 0xffff}.{f[3] >> 16}.{f[3] & 0xffff}"


def module_path(handle) -> str:
    buf = ctypes.create_unicode_buffer(700)
    k32.GetModuleFileNameW(handle, buf, 700)
    return buf.value


import onnxruntime as ort  # noqa: E402

print("python", sys.version.split()[0], "| onnxruntime", ort.__version__, "|", ort.get_available_providers())
if os.environ.get("DIAG_ORT_PRELOAD") == "1":
    ort.preload_dlls(directory=nv)
    print("called onnxruntime.preload_dlls")
for name in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "vcomp140.dll"):
    h = k32.GetModuleHandleW(name)
    system = os.path.join(os.environ["SystemRoot"], "System32", name)
    print(f"runtime {name}: loaded from {module_path(h) + ' ' + version(module_path(h)) if h else '(not loaded)'}"
          f" | System32 has {version(system) if os.path.exists(system) else 'no copy'}")

for name in ("cudart64_12.dll", "cublasLt64_12.dll", "cublas64_12.dll", "cufft64_11.dll", "cudnn64_9.dll",
             "nvinfer_10.dll", "nvinfer_plugin_10.dll", "nvonnxparser_10.dll"):
    try:
        ctypes.WinDLL(os.path.join(nv, name))
        print("loaded", name, version(os.path.join(nv, name)))
    except OSError as exc:
        print("FAILED", name, exc)

cudart = ctypes.WinDLL(os.path.join(nv, "cudart64_12.dll"))
count = ctypes.c_int(-1)
rc = cudart.cudaGetDeviceCount(ctypes.byref(count))
cudart.cudaGetErrorString.restype = ctypes.c_char_p
print(f"cudaGetDeviceCount -> code {rc} ({cudart.cudaGetErrorString(rc).decode()}), devices {count.value}")
cudnn = ctypes.WinDLL(os.path.join(nv, "cudnn64_9.dll"))
cudnn.cudnnGetVersion.restype = ctypes.c_size_t
print("cudnnGetVersion ->", cudnn.cudnnGetVersion())


class Record(ctypes.Structure):
    _fields_ = [("code", wintypes.DWORD), ("flags", wintypes.DWORD), ("inner", ctypes.c_void_p),
                ("address", ctypes.c_void_p), ("count", wintypes.DWORD), ("info", ctypes.c_void_p * 15)]


class Pointers(ctypes.Structure):
    _fields_ = [("record", ctypes.POINTER(Record)), ("context", ctypes.c_void_p)]


seen: list[dict] = []
k32.GetModuleHandleExW.argtypes = [wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.HMODULE)]


@ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.POINTER(Pointers))
def on_exception(p):
    rec = p.contents.record.contents
    code = rec.code & 0xFFFFFFFF
    if code in (0x406D1388, 0x40010006):  # thread naming, debug output: noise
        return 0
    item = {"code": hex(code)}
    mod = wintypes.HMODULE()
    if k32.GetModuleHandleExW(0x4 | 0x2, rec.address, ctypes.byref(mod)):
        item["raised_in"] = os.path.basename(module_path(mod))
    if code == 0xE06D7363 and rec.count >= 2 and rec.info[1]:
        try:  # a C++ exception: ask it for its message (std::exception::what is the second virtual function)
            obj = rec.info[1]
            vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p)).contents.value
            what = ctypes.cast(vtable + 8, ctypes.POINTER(ctypes.c_void_p)).contents.value
            item["message"] = ctypes.CFUNCTYPE(ctypes.c_char_p, ctypes.c_void_p)(what)(obj).decode(errors="replace")[:700]
        except Exception as exc:  # noqa: BLE001
            item["message_error"] = str(exc)
    seen.append(item)
    return 0  # keep searching: we only watch


k32.AddVectoredExceptionHandler.restype = ctypes.c_void_p
k32.AddVectoredExceptionHandler(1, on_exception)

import numpy as np  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
from fr_engine.probe import TINY_MODEL  # noqa: E402

for provider in ("CUDAExecutionProvider", "TensorrtExecutionProvider"):
    seen.clear()
    try:
        sess = ort.InferenceSession(TINY_MODEL, providers=[provider])
        used = sess.get_providers()
        sess.run(None, {"x": np.ones((1, 3, 16, 16), np.float32)})
        print(f"{provider}: session uses {used}")
    except Exception as exc:  # noqa: BLE001
        print(f"{provider}: raised {str(exc)[:500]}")
    for item in seen[:12]:
        print("   exception inside the process:", item)
print("done")
