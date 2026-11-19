"""Hardware detection and the model profile that follows from it.

The chain is identical on every machine; only model sizes and the ONNX Runtime
execution provider change.
"""
from __future__ import annotations

import logging
import os
import platform
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass
class Hardware:
    cpu: str = ""
    cores: int = 1
    gpu_name: str = ""
    gpu_vendor: str = ""  # nvidia | amd | intel | ""
    vram_mb: int = 0
    providers: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ProfileSpec:
    name: str
    person: tuple[str, ...]  # candidate files, first existing wins
    recognizers: tuple[tuple[str, ...], ...]  # one candidate tuple per recognizer slot
    flip_tta: bool = False


# Paths are relative to the models directory.
PROFILES: dict[str, ProfileSpec] = {
    "cpu": ProfileSpec("cpu", ("person/rfdetr_n_int8.onnx", "person/rfdetr_n.onnx"),
                       (("rec/lvface_s_int8.onnx", "rec/lvface_s.onnx"),)),
    "light": ProfileSpec("light", ("person/rfdetr_s.onnx", "person/rfdetr_n.onnx"),
                         (("rec/lvface_b.onnx", "rec/lvface_s.onnx"),)),
    "balanced": ProfileSpec("balanced", ("person/rfdetr_m.onnx", "person/rfdetr_s.onnx"),
                            (("rec/lvface_b.onnx",), ("rec/adaface_ir101.onnx",))),
    "ultra": ProfileSpec("ultra", ("person/rfdetr_l.onnx", "person/rfdetr_m.onnx"),
                         (("rec/lvface_l.onnx", "rec/lvface_b.onnx"), ("rec/adaface_ir101.onnx",)),
                         flip_tta=True),
}
FACE_MODEL = "face/scrfd_10g.onnx"
SPOOF_MODEL = "spoof/minifasnet_v2.onnx"


NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW: no console window flashes up on Windows


def _run(cmd: list[str], timeout: float = 6.0) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                              creationflags=NO_WINDOW).stdout.strip()
    except Exception:  # noqa: BLE001 - missing tool or timeout simply means "unknown"
        return ""


_VENDOR_RANK = {"nvidia": 3, "amd": 2, "intel": 1, "": 0}


def _vendor(name: str) -> str:
    low = name.lower()
    if "nvidia" in low or "geforce" in low or "quadro" in low:
        return "nvidia"
    if "amd" in low or "radeon" in low:
        return "amd"
    if "intel" in low:
        return "intel"
    return ""  # e.g. "Microsoft Basic Display Adapter": no real graphics card


def detect() -> Hardware:
    import os

    from . import nvidia_runtime

    nvidia_runtime.setup()  # must run before ONNX Runtime looks for its GPU libraries
    hw = Hardware(cpu=platform.processor() or platform.machine(), cores=os.cpu_count() or 1)
    try:
        import onnxruntime as ort

        hw.providers = list(ort.get_available_providers())
    except Exception:  # noqa: BLE001
        hw.providers = []

    if shutil.which("nvidia-smi"):
        out = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
        best = (0, "")
        for line in out.splitlines():
            name, _, mem = line.partition(",")
            mb = int(mem.strip()) if mem.strip().isdigit() else 0
            if name.strip() and mb >= best[0]:
                best = (mb, name.strip())
        if best[1]:
            hw.gpu_name, hw.gpu_vendor, hw.vram_mb = best[1], "nvidia", best[0]
    if not hw.gpu_name and platform.system() == "Windows":
        out = _run(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command",
                    "Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }"], timeout=15)
        names = [n.strip() for n in out.splitlines() if n.strip()]
        if names:
            # A laptop lists the integrated and the discrete card; report the stronger one.
            hw.gpu_name = max(names, key=lambda n: _VENDOR_RANK[_vendor(n)])
            hw.gpu_vendor = _vendor(hw.gpu_name)
    forced = os.environ.get("FR_ASSUME_GPU", "")  # build tests only: exercise a GPU path on a machine without one
    if forced in _VENDOR_RANK and forced and not hw.gpu_vendor:
        hw.gpu_vendor, hw.gpu_name = forced, f"(assumed {forced})"
    return hw


def auto_profile(hw: Hardware) -> str:
    """Pick the strongest profile the machine can run in real time."""
    has_trt_or_cuda = any(p in hw.providers for p in ("TensorrtExecutionProvider", "CUDAExecutionProvider"))
    has_dml = "DmlExecutionProvider" in hw.providers
    if hw.gpu_vendor == "nvidia" and (has_trt_or_cuda or has_dml):
        series = re.search(r"\b(\d)0([89])0\b", hw.gpu_name)  # x080 / x090 cards
        big = hw.vram_mb >= 15000 or bool(series and int(series.group(1)) >= 4)
        return "ultra" if (has_trt_or_cuda and big) else "balanced"
    if has_dml and hw.gpu_vendor in ("amd", "intel"):
        return "light"
    # No real graphics card: DirectML would only reach the software renderer, which is slower than the CPU path.
    return "cpu"


def provider_chain(hw: Hardware, profile: str, cache_dir: Path) -> list:
    """Execution providers to try, strongest first. CPU is always the last fallback."""
    import os

    chain: list = []
    if profile != "cpu":
        nvidia = hw.gpu_vendor == "nvidia"
        if nvidia and "TensorrtExecutionProvider" in hw.providers:
            chain.append(("TensorrtExecutionProvider", {
                "device_id": 0,
                "trt_fp16_enable": True,
                # Layer normalisation overflows in half precision on vision transformers; keep it in FP32.
                "trt_layer_norm_fp32_fallback": True,
                "trt_max_workspace_size": 2 * 1024 ** 3,
                "trt_engine_cache_enable": True,
                "trt_engine_cache_path": str(cache_dir),
                "trt_timing_cache_enable": True,
                "trt_timing_cache_path": str(cache_dir),
            }))
        if nvidia and "CUDAExecutionProvider" in hw.providers:
            chain.append(("CUDAExecutionProvider", {"device_id": 0}))
        if "DmlExecutionProvider" in hw.providers:
            if hw.gpu_vendor:
                # On a laptop this picks the discrete card instead of the integrated one.
                chain.append(("DmlExecutionProvider", {"performance_preference": "high_performance", "device_filter": "gpu"}))
                chain.append(("DmlExecutionProvider", {"device_id": 0}))
            elif os.environ.get("FR_ALLOW_SOFTWARE_GPU") == "1":
                chain.append(("DmlExecutionProvider", {"device_id": 0}))  # software renderer, for tests only
    # Leave out any GPU provider that fails (or crashes) on a tiny model in a separate process.
    from . import probe

    usable = [entry for entry in chain if probe.check(entry[0], entry[1])["ok"]]
    usable.append("CPUExecutionProvider")
    return usable


def resolve(profile: str, models_dir: Path) -> dict:
    """Map a profile to the model files that actually exist on disk."""
    spec = PROFILES[profile]

    def first(cands: tuple[str, ...]) -> str | None:
        return next((c for c in cands if (models_dir / c).is_file()), None)

    recs = [r for r in (first(c) for c in spec.recognizers) if r]
    return {
        "profile": profile,
        "person": first(spec.person),
        "face": FACE_MODEL if (models_dir / FACE_MODEL).is_file() else None,
        "spoof": SPOOF_MODEL if (models_dir / SPOOF_MODEL).is_file() else None,
        "recognizers": recs,
        "flip_tta": spec.flip_tta,
    }
