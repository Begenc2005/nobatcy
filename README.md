# Face Recognition

Person detection and face recognition for hotels and markets.

- **Hotel mode** finds people in places they are not allowed to be: restricted zones, expired stays, unknown people in staff areas.
- **Market mode** warns when a watch-listed person enters, when someone enters a staff-only zone, and when someone waits too long in a zone.

It does not judge behaviour such as concealing a product; alerts come from who a person is and where they are.

## Parts

| Folder | What it is |
|---|---|
| `engine/` | Python engine: cameras, the AI chain, database, accounts, HTTP/WebSocket API |
| `console/` | The interface (React), packaged as a desktop app with Tauri. The engine also serves it in a browser |
| `installer/` | Windows setup (Inno Setup): Single PC, Server or Station |
| `deploy/` | Docker files for a Linux server |

## The chain

1. **RF-DETR** finds every person in the frame (whole body, so people facing away are still counted).
2. **ByteTrack** gives each person a number that follows them between frames, through short occlusions.
3. **SCRFD-10G** finds the face and five landmarks inside the head region of each person box.
4. **Alignment + quality gate** warps the face to a standard 112×112 crop and drops small, blurry or turned faces.
5. **LVFace ⊕ AdaFace** turn the crop into two 512-number vectors; their similarities are fused 55 % / 45 %.
6. **Gallery + multi-frame voting** compares against every enrolled person (mean of the two best samples) and decides only after several good frames:
   - *Recognized*: at least 3 good frames, mean similarity ≥ 42 %, and at least 6 points ahead of the runner-up
   - *Unknown*: at least 6 good frames and the best similarity still under 28 %
   - *Analyzing*: otherwise; the system waits rather than guesses

All thresholds are in Settings → Recognition.

### Profiles

| Profile | Hardware | Person detection | Face recognition |
|---|---|---|---|
| CPU | no graphics card | RF-DETR-N (INT8) | LVFace-S (INT8) |
| Light | AMD / Intel (DirectML) | RF-DETR-S | LVFace-B |
| Balanced | RTX 3060–4070 | RF-DETR-M | LVFace-B ⊕ AdaFace IR-101 |
| Ultra | RTX 4080+ | RF-DETR-L | LVFace-L ⊕ AdaFace + mirrored second pass |

The engine detects the hardware and picks a profile; Settings → Engine changes it with one click. On a profile change
every enrolled face is recalculated from its stored lossless (PNG) aligned image, so nobody has to be enrolled again.
Vectors are tagged with the exact model file that produced them and are never compared across models.

## Accounts

| Rank | Can do |
|---|---|
| Super Admin | Everything, and is the only rank that sees the Accounts page and creates accounts |
| Admin | Enrolls and deletes people, manages cameras, zones and settings. No Accounts page |
| Viewer | Watches every page except Accounts. Cannot change anything |

The engine enforces these on every request; hiding a button in the console is not what protects them.

## Install on Windows

There are two setups. Both offer **Single PC**, **Server** and **Station**.

| Setup | For | Hardware path |
|---|---|---|
| `FaceRecognition-Setup-x.y.z.exe` | any PC | DirectML on AMD, Intel and NVIDIA cards; otherwise the CPU |
| `FaceRecognition-Setup-NVIDIA-x.y.z.exe` + its `.bin` parts | PCs with an NVIDIA card | TensorRT FP16, CUDA as fallback |

1. Download the setup into one folder. For the NVIDIA setup download the `.exe` **and every `.bin` part**.
2. Download `fr-models.zip` from the [**AI models** release](https://github.com/Bega2005/face_recognition/releases/tag/models-v1) into the **same folder** (and `fr-models-ultra.zip` for
   the Ultra profile). Each archive holds `person/`, `face/`, `rec/`, `spoof/`.
3. Run the setup and choose the install type.
4. Open *Face Recognition*. On first start, create the main admin account. On a station, enter the server address
   (for example `http://192.168.1.10:8750`).

With the NVIDIA setup the first start optimises every model for the installed card (TensorRT engine build). This takes
10 to 30 minutes, happens once, and the console shows a notice meanwhile. Settings → Engine shows which hardware path
each model runs on and, if a path was not used, the reason.

Every GPU result is compared with the CPU result of the same model when it is loaded. A build that disagrees
(for example half-precision overflow) is rejected and the next path is used, so a faulty GPU path cannot silently
change who is recognised.

### Checking an installation

```
"C:\Program Files\Face Recognition\engine\fr-engine-cli.exe" selftest
```

prints the detected hardware, the profile, and for each model the hardware path, load time, time per run and the
result of the CPU comparison. Other commands: `hardware`, `import-models <zip>`, `reset-password <user>`.

## Install on a Linux server

```bash
mkdir -p deploy/models && unzip fr-models.zip -d deploy/models   # from the "AI models" release
docker compose -f deploy/docker-compose.yml up -d --build
```

Use `deploy/Dockerfile.nvidia` for CUDA + TensorRT. Stations then connect to `http://<server>:8750`.

## What the build checks

Every release build runs, on GitHub's machines:

- the logic and API tests, and the real recognition chain with the CPU-profile models (branch `ci-models`);
- the packaged Windows engine with real models on the CPU and through DirectML;
- the installer in Single PC and Server mode, including the desktop window signing in to the installed engine;
- the NVIDIA setup: that every CUDA, cuDNN and TensorRT library the GPU providers need is in the bundle and loads;
- both Docker images, including the real chain inside the CPU image.

GitHub's machines have no graphics card, so inference on a physical GPU is not part of the build. Run `selftest` on
the target PC to confirm it.

## Deferred features

See [docs/ROADMAP.md](docs/ROADMAP.md).

## Development

```bash
pip install -e "engine[cpu,dev]" && pytest engine
FR_MODELS_DIR=/path/to/models python -m fr_engine serve --ui console/dist
cd console && npm install && npm run dev
```

## Data protection

Face images, event snapshots and face vectors are encrypted at rest (AES-256-GCM; the key is wrapped with Windows DPAPI).
Camera addresses are hidden from Viewers. Faces are biometric data: check the consent and notice rules that apply where
the system is installed.

## Model files

The model weights are not part of this repository; they are distributed as separate archives.
