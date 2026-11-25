# Pothole vision: report

Status on 2026-11-25. Every number says where it comes from:
- **MEASURED (PC):** run here, with the output reproduced below.
- **PROXY:** synthetic or converted data. **Never** a measure of real accuracy.
- **COMPUTED:** geometry or arithmetic from datasheet values.
- **UNTESTED ON HARDWARE:** needs the Pi, camera or robot. Exact commands are in section 8.

**No real robot footage exists yet, so no real accuracy number exists yet.** Gates B and C are open.

Ultralytics (training, export) is **AGPL-3.0**. The exported NCNN weights are produced by AGPL software, so keep the project open-source (or get an Ultralytics licence) if the model is distributed.

## 1. What was built

| Part | Files | State |
|---|---|---|
| 10 cm geometry and go/no-go tables | `robot/geometry.py`, `training/geometry_table.py`, `docs/GEOMETRY_TABLES.md` | tested against the brief's reference values |
| Calibration from tape marks | `training/calibrate.py` | tested on simulated marks (recovers tilt ±0.05°, VFOV ±0.1°) |
| Pi runtime: preprocess, NCNN detector + `decode()`, confirmer, decisions, ground distance, benchmark | `robot/*.py` | tested on the PC; decoder checked against real NCNN output; **UNTESTED ON HARDWARE** |
| Car integration: vision speed limit in `DriveService`, `VisionPipeline`/`DetectionWorker`, reports with `distance_m`, `/api/vision` + recording endpoints, full-FOV camera mode with fixed controls | `car/potholepi_car/…`, `server/…` | tested in simulation; **UNTESTED ON HARDWARE** |
| Data: RDD2022 range fetcher, keremberke, viewpoint warp, synthetic renderer, synthetic sessions | `training/fetch_rdd2022.py`, `viewpoint_warp.py`, `synth.py`, `synth_sessions.py` | ran |
| Cleaning, group split, card, overlays, label audit | `training/build_dataset.py`, `audit.py`, `yolo_labels.py` | ran |
| Training, export, per-domain eval, offline replay, decoder check, Colab backup | `training/train.py`, `eval_domains.py`, `evaluate_offline.py`, `check_decoder.py`, `colab_train.ipynb` | ran (the notebook itself was not executed) |
| Session recording + protocol | `training/collect.py`, `docs/RECORDING_PROTOCOL.md` | **UNTESTED ON HARDWARE** |

## 2. The 10 cm problem: answers (COMPUTED, datasheet FOVs; see DECISIONS D1.x)

- **Range at 10 cm** (12 px rule in the 224×480 input, best crop):
  - 15 cm potholes: about **0.55–0.69 m** (Camera Module 2: 0.61 m).
  - 25 cm potholes: about **0.75–0.87 m** (CM2: 0.77 m).
- **At 20 cm height:** 0.91 m and 1.15 m respectively (CM2), about +50 % range, and the distance error per pixel halves (0.47 → 0.24 cm at 0.5 m).
- **Tilt:** ~15° rather than 30°. At 30° the top of the frame cuts the range (the brief's own 0.8 m reference case is outside the frame at 30°).
- **Focus (likely cause of the "blurry" images):** fixed-focus Pi modules are only sharp beyond ~0.8 m at 640×480. Refocus to 0.5 m and you're sharp from 0.31 to 1.32 m.
- **Kept:** crop (+0.10–0.20 m range); fixed exposure ≤ 5 ms with gain and white balance locked; 3-of-5 confirmation; 0.2 m/s speed cap; stop after 1 s without frames.
- **Dropped:** bird's-eye warp for the detector; CLAHE (D3.3, to re-test on real dim sessions).
- **Suggestions (h), in order:** refocus the lens (free); raise the camera to 15–20 cm; add a USB LED bar for light; optionally keep only the centre 480 columns (+16 % range, −25 % width); Camera Module 3 if the lens can't be refocused; ToF sensor for real potholes only.

## 3. Data (details: `docs/DATASET_CARD.md`, DATA_SOURCES.md)

| Source | Images in the final training split | Share |
|---|---|---|
| C synthetic (procedural, 10 cm camera) | 9,552 | 71.1 % |
| A road (RDD2022 D40, keremberke) | 2,814 | 20.9 % |
| B viewpoint-warped road | 1,069 | 8.0 % |
| D robot sessions | 0 | 0 %: **not recorded yet** |

**Cleaning:**
- 17,034 gathered.
- −178 removed by the label audit (dense, ambiguous India scenes; broken Norway warps).
- −31 near-duplicates.
- 593 boxes too small for the 12 px rule were hidden (painted grey), not left unlabelled.

**Split:** by group (drive blocks, source image, seed block, session), stratified by domain, with the test split frozen. Overlay sheets of every source were inspected (`pothole-data/reports/overlays/`).

## 4. Training (MEASURED on the PC, RTX 4070)

**CLAHE A/B** (development dataset, 30 epochs, one change only, PROXY):

| | baseline | CLAHE |
|---|---|---|
| mAP50, val | **0.868** | 0.863 |
| road / warp / synth mAP50 | **0.504 / 0.701** / 0.995 | 0.492 / 0.680 / 0.995 |
| empty-floor candidate frames/min (replay) | **5.1** | 19.4 |

→ CLAHE dropped. Two silent bugs made the first CLAHE run invalid; they were caught by identical per-epoch metrics and fixed before any decision (DECISIONS D3.2).

**Final Stage 1** (`runs/s1`, 80 epochs, COCO-pretrained YOLO11n, imgsz 480):
- Best val mAP50 0.888 (epoch 59), last 0.885.

| split (PROXY / converted) | road mAP50 | warp mAP50 | synth mAP50 |
|---|---|---|---|
| val | 0.568 | 0.745 | 0.995 |
| **test (frozen, used once)** | **0.561** | **0.726** | **0.995** |

How to read these numbers:
- **Synthetic is saturated (0.995).** The renders are easier than reality, so that number says nothing about a real floor.
- **Road (0.56)** is dashcam imagery from the wrong viewpoint, with ambiguous labels.
- **None of these is the robot's accuracy.**

Stage 2 (fine-tuning on D) is implemented (`train.py stage2`) but cannot run until labelled sessions exist.

**Export:** NCNN FP32 at [224, 480] (`quantize=None`; PNNX reports `fp16 = 0`), 10.0 MB. It isn't quantised; FP32 must be timed on the Pi first.

## 5. Gate A (proxy): PASSED, with evidence

| Check | Result |
|---|---|
| Unit tests | **vision 40 passed, car 14 passed, server 14 passed** |
| Decoder vs real NCNN runtime | NCNN raw output = PyTorch raw output on identical input (max 0.0007 px / 1.4e-6). `decode()` vs Ultralytics' NCNN predictor: **COCO model 3/3 boxes, conf diff 0.0, ≤ 0.64 px; pothole model 1/1, conf diff 0.0, 0.09 px.** The .pt predictor differs only because it pads to a multiple of 32 instead of the fixed 224×480. |
| Converters round-trip | VOC-XML → YOLO → px, letterbox ↔ frame, source image ↔ ground, robot floor ↔ image (tests) |
| Overlays | inspected for every source; bugs found this way: camera pitch sign, spiky shapes, saturated colours, broken warps |
| Offline replay end to end | 9 synthetic sessions (6 mock, 3 empty, 1,287 frames) through crop → NCNN → decode → confirmer |

Replay sweep of the final model (PROXY, crop rows 140–480):

| candidate / confirm | approach recall | frame recall | false confirmations/min (mock / empty) | confirm distance median (min) |
|---|---|---|---|---|
| 0.3 / 0.5 | 16/16 | 0.975 | 0.42 / 0.85 | 0.63 m (0.44) |
| **0.3 / 0.6** | **16/16** | **0.975** | **0 / 0** | **0.61 m (0.44)** |
| 0.3 / 0.7 | 16/16 | 0.969 | 0 / 0 | 0.59 m (0.41) |

The empty proxy sessions total only ~1.2 minutes (one event = 0.85/min), so **0.3 / 0.6 is a starting point, not a calibration.** The real thresholds come from your empty sessions (section 8, step 5).

**PC benchmark (not the Pi):** 18.7 FPS end to end, net p50 52 ms. **The Pi 4 FPS is unknown.**

## 6. Bugs found and fixed along the way
- **`ncnn.Mat(numpy)` doesn't copy:** the temporary array was freed before `extract()`, causing an access-violation crash.
- **Decoded boxes were clipped to the letterbox padding, not the image:** boxes could extend outside the frame, which skews the bottom edge used for distance.
- **Synthetic camera pitch sign:** the camera looked up. Caught by a test before any data was generated.
- **CLAHE A/B data leak:** stale label caches and a relative dataset path (see section 4).
- **Replay scoring:** early confirmations (of potholes still small or cut by the crop) were counted as misses, and false confirmations could count as hits. Fixed and covered by a test.

## 7. Open risks
1. **Domain gap.** There is no real robot data. Real floors, lighting, mock materials and motion blur may differ a lot from the synthetic renders. The synthetic mAP of 0.995 shows the renders are too easy.
2. **Pi 4 speed.** At 1.74 GFLOPs FP32, 6 FPS with video, GPS and motors running is plausible but unmeasured. If it falls short: 3 threads instead of 4, a smaller crop, or INT8 (only after timing FP32).
3. **False alarms on the track itself:** black tape, cables, dark mats and shadows. Hard negatives are synthetic only; the empty sessions will tell.
4. **Calibration is still None:** crop, tilt, VFOV, distance table, camera controls and speed. The detector stays off until they're set, by design.
5. **Speed cap:** the robot has no speed sensor, so the 0.2 m/s cap needs `SPEED_AT_FULL_CMD_MPS` (a 2 m timing run).
6. **Labels for D.** Sessions need box labels before Stage 2 and Gate B.
   - `training/prelabel.py` writes model drafts to `labels_draft/` (empty sessions get empty files automatically). A human corrects them in Label Studio or CVAT (YOLO format) and saves them to `labels/`. Only `labels/` is ever used as ground truth.
   - On proxy sessions the drafts reached recall 0.955 and precision 0.742 (379 correct, 132 extra, 18 missing; PROXY). Expect more correcting on real footage.
7. **Licensing.** AGPL (Ultralytics). Data is CC BY 4.0 (attribution in DATA_SOURCES.md).

## 8. What I need from you (once, in this order)

1. **Camera model:** run `rpicam-hello --list-cameras` on the Pi and send me the output.
2. **Mount and focus:** 10 cm high (consider 15–20 cm, see section 2), tilt ~15°, and focus the lens at 0.5 m. Steps 0–1 of `docs/RECORDING_PROTOCOL.md`.
3. **Install on the Pi**, then send me the last ~10 lines:
   ```
   cd ~/civicbot-pi && git pull && bash car/scripts/setup_pi.sh <PC_IP>
   car/.venv/bin/python -c "import ncnn, cv2, numpy; print(ncnn.__version__, cv2.__version__, numpy.__version__)"
   ```
   **Expected:** three version numbers. **No** torch, ultralytics or opencv-python was installed.
4. **Copy the model and time it.** On this PC the model is at `pothole-data/runs/s1/weights/best_ncnn_model/`:
   ```
   scp -r best_ncnn_model admin@<pi>:~/civicbot-pi/car/models/pothole_ncnn_model
   sudo systemctl stop potholepi-car
   cd ~/civicbot-pi/vision && ../car/.venv/bin/python -m robot.bench_ncnn \
     --param ../car/models/pothole_ncnn_model/model.ncnn.param --bin ../car/models/pothole_ncnn_model/model.ncnn.bin \
     --camera --seconds 300 --crop 140 480
   vcgencmd get_throttled
   ```
   Send me the JSON block and the `throttled=` line. **Expected:** `fps_end_to_end` ≥ 6 and `throttled=0x0`.
5. **Calibrate and record:**
   - `python -m training.collect --probe-controls`, then put the suggested values in `vision_config.py`.
   - Tape marks → `python -m training.calibrate marks.json --chassis-row <row>`.
   - Time a 2 m run at full stick (→ `SPEED_AT_FULL_CMD_MPS`).
   - Then record **the first 6 sessions** (3 empty, 3 mock) of the protocol and copy the `sessions/` folder to this PC.

   I then label them and run Gate B: `evaluate_offline --sweep` on the real sessions, which sets CANDIDATE_CONF / CONFIRM_CONF from false alarms per minute, then Stage 2, then the remaining 12 sessions.
6. **Gate C** (after Gate B passes): set `POTHOLEPI_DETECTION_ENABLED=1` and `POTHOLEPI_VISION_SPEED_CONTROL=1` in `car/.env`, then do 10 approaches to a mock (different angles) and 5 empty laps, in normal and in dim/side light. Count the stops, misses and false stops. `GET http://<pi>:8080/api/vision` shows the live state.
