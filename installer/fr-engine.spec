# PyInstaller recipe for the engine. One folder, two programs that share everything:
#   fr-engine.exe      no console window; this is what runs in the background
#   fr-engine-cli.exe  the same program with a console, for commands such as selftest or reset-password
import os

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

root = os.path.abspath(os.path.join(SPECPATH, ".."))
datas, binaries, hidden = collect_all("onnxruntime")
hidden += collect_submodules("uvicorn") + collect_submodules("websockets") + collect_submodules("fr_engine")
hidden += collect_submodules("serial")  # passport readers on a COM port
hidden += collect_submodules("openpyxl")  # the staff attendance report as an Excel file
# The models that ship inside the engine: passport picture reader and body pose.
datas += collect_data_files("fr_engine", includes=["builtin/*.onnx"])
datas += [(os.path.join(root, "console", "dist"), "ui")]
icon = os.path.join(root, "console", "src-tauri", "icons", "icon.ico")

a = Analysis(
    [os.path.join(root, "engine", "run_engine.py")],
    pathex=[os.path.join(root, "engine")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    # The NVIDIA libraries are shipped next to the engine by the installer, not inside this folder.
    excludes=["tkinter", "matplotlib", "torch", "tensorrt", "tensorrt_libs", "nvidia", "pytest"],
)
pyz = PYZ(a.pure)
service = EXE(pyz, a.scripts, [], exclude_binaries=True, name="fr-engine", console=False, icon=icon)
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="fr-engine-cli", console=True, icon=icon)
COLLECT(service, cli, a.binaries, a.datas, name="fr-engine")
