"""Verify that the NVIDIA build is complete before it is shipped.

Walks the import tables of ONNX Runtime's CUDA and TensorRT providers and of every NVIDIA library they
pull in, and fails if any non-system DLL is missing from the bundle. The graphics driver's own DLLs
(nvcuda.dll and friends) are loaded at run time from the driver and are not part of the bundle.

    python check_nvidia_bundle.py <folder with NVIDIA DLLs> <folder with onnxruntime_providers_*.dll>
"""
import os
import re
import sys

import pefile

SYSTEM = re.compile(
    r"^(api-ms-|ext-ms-|kernel32|kernelbase|advapi32|user32|shlwapi|ole32|oleaut32|dbghelp|msvcp|vcruntime|vcomp|"
    r"concrt|shell32|ws2_32|bcrypt|crypt32|ucrtbase|ntdll|gdi32|setupapi|cfgmgr32|version|psapi|rpcrt4|winmm|"
    r"iphlpapi|wintrust|dxgi|d3d|powrprof|secur32|userenv|netapi32|wldap32|normaliz|imagehlp|msvcrt|comctl32|"
    r"comdlg32|dwmapi|uxtheme|wtsapi32|mpr|pdh)", re.I)
ROOTS = ("onnxruntime_providers_tensorrt.dll", "onnxruntime_providers_cuda.dll")
# Loaded by name at run time, so they never show up in an import table.
RUNTIME_LOADED = ("nvinfer_builder_resource_10.dll", "cudnn_ops64_9.dll", "cudnn_cnn64_9.dll", "cudnn_adv64_9.dll",
                  "cudnn_graph64_9.dll", "cudnn_heuristic64_9.dll", "cudnn_engines_precompiled64_9.dll",
                  "cudnn_engines_runtime_compiled64_9.dll")


def imports(path: str) -> list[str]:
    pe = pefile.PE(path, fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
    names = [e.dll.decode() for e in getattr(pe, "DIRECTORY_ENTRY_IMPORT", [])]
    pe.close()
    return names


def main() -> int:
    nv, ort = sys.argv[1], sys.argv[2]
    have = {f.lower(): os.path.join(nv, f) for f in os.listdir(nv) if f.lower().endswith(".dll")}
    have.update({f.lower(): os.path.join(ort, f) for f in os.listdir(ort) if f.lower().endswith(".dll")})
    seen: set[str] = set()
    order: list[str] = []
    missing: dict[str, list[str]] = {}

    def walk(name: str) -> None:
        key = name.lower()
        if key in seen:
            return
        seen.add(key)
        for dep in imports(have[key]):
            if SYSTEM.match(dep):
                continue
            if dep.lower() in have:
                walk(dep)
            else:
                missing.setdefault(dep, []).append(name)
        order.append(name)

    problems = []
    for root in ROOTS:
        if root.lower() not in have:
            problems.append(f"{root} is not in the ONNX Runtime folder")
        else:
            walk(root)
    for name in RUNTIME_LOADED:
        if name.lower() not in have:
            problems.append(f"{name} (loaded at run time) is missing")
    for dep, users in missing.items():
        problems.append(f"{dep} is needed by {', '.join(users)} but is not in the bundle")
    print("load order:", ", ".join(o for o in order if not o.lower().startswith("onnxruntime")))
    size = sum(os.path.getsize(os.path.join(nv, f)) for f in os.listdir(nv))
    print(f"bundle: {len(os.listdir(nv))} files, {size / 2**30:.2f} GiB")
    for p in problems:
        print("PROBLEM:", p)
    print("complete" if not problems else "INCOMPLETE")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
