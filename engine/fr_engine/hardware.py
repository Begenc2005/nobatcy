"""Hardware detection and the model profile that follows from it.

The chain is identical on every machine; only model sizes and the ONNX Runtime
execution provider change.
"""
from __future__ import annotations

import logging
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


def _run(cmd: list[str], timeout: float = 6.0) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except Exception:  # noqa: BLE001 - missing tool or timeout simply means "unknown"
        return ""


def detect() -> Hardware:
    import os

    hw = Hardware(cpu=platform.processor() or platform.machine(), cores=os.cpu_count() or 1)
    try:
        import onnxruntime as ort

        hw.providers = list(ort.get_available_providers())
    except Exception:  # noqa: BLE001
        hw.providers = []

    if shutil.which("nvidia-smi"):
        out = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
        if out:
            name, _, mem = out.splitlines()[0].partition(",")
            hw.gpu_name, hw.gpu_vendor = name.strip(), "nvidia"
            hw.vram_mb = int(mem.strip() or 0) if mem.strip().isdigit() else 0
    if not hw.gpu_name and platform.system() == "Windows":
        out = _run(["powershell", "-NoProfile", "-Command",
                    "(Get-CimInstance Win32_VideoController | Select-Object -First 1 -ExpandProperty Name)"])
        if out:
            hw.gpu_name = out.splitlines()[0].strip()
            low = hw.gpu_name.lower()
            hw.gpu_vendor = ("nvidia" if "nvidia" in low else "amd" if ("amd" in low or "radeon" in low)
                             else "intel" if "intel" in low else "")
    return hw


def auto_profile(hw: Hardware) -> str:
    """Pick the strongest profile the machine can run in real time."""
    has_trt_or_cuda = any(p in hw.providers for p in ("TensorrtExecutionProvider", "CUDAExecutionProvider"))
    has_dml = "DmlExecutionProvider" in hw.providers
    if hw.gpu_vendor == "nvidia" and (has_trt_or_cuda or has_dml):
        series = re.search(r"(\d{4})", hw.gpu_name)
        top = bool(series and series.group(1)[1:] in ("080", "090"))
        if has_trt_or_cuda and (top or hw.vram_mb >= 15000):
            return "ultra"
        return "balanced"
    if has_dml:
        return "light"
    return "cpu"


def provider_chain(hw: Hardware, profile: str, cache_dir: Path) -> list:
    """Execution providers to try, strongest first. CPU is always the last fallback."""
    chain: list = []
    if profile != "cpu":
        if "TensorrtExecutionProvider" in hw.providers:
            chain.append(("TensorrtExecutionProvider", {
                "trt_fp16_enable": True,
                "trt_engine_cache_enable": True,
                "trt_engine_cache_path": str(cache_dir),
                "trt_timing_cache_enable": True,
            }))
        if "CUDAExecutionProvider" in hw.providers:
            chain.append("CUDAExecutionProvider")
        if "DmlExecutionProvider" in hw.providers:
            chain.append("DmlExecutionProvider")
    chain.append("CPUExecutionProvider")
    return chain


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
