# Pothole vision: audit and handoff report

Audit date: 2026-11-25. Repo commit audited: `93a0101` plus the audit changes in section 8.

Labels used on every claim:
- **RAN HERE**: run on the development PC (Windows, i7-13700H, RTX 4070 laptop GPU) during this audit. The output is quoted.
- **UNTESTED ON HARDWARE**: needs the Pi, the camera or the robot. Never run.
- **PROXY**: measured on synthetic or viewpoint-converted data. It is not the robot's accuracy.
- **ASSUMED**: a datasheet value, a design choice or a statement given to me, not measured.

## 1. Summary

- **Works (RAN HERE):** 41 vision tests, 14 car tests and 14 server tests pass. The NCNN model runs on the PC, and my decoder matches the Ultralytics NCNN output within 0.43 px.
- **Works (PROXY):** on 9 synthetic sessions, the confirmer found 16 of 16 approaches with 0 false confirmations per minute. Real accuracy is **not measured**: there is no real robot footage.
- **Biggest risk:** the camera points straight ahead (0° tilt), but every training and proxy image used a downward tilt of 8–32°. With 0° tilt, half the frame is above the horizon. A 15 cm pothole stays ≥ 12 px in the model only up to 0.63–0.70 m (computed, datasheet FOV).
- **Second risk:** the Pi 4 speed is not measured.
- **Ready for the robot: NOT YET.**
  - The detector refuses to start until the crop rows and thresholds are calibrated (by design).
  - The Pi has never run the model.
  - No real session has been recorded or labelled.

## 2. Built

**Pi runtime (`vision/robot/`):**

| Component | File | Tests | Status |
|---|---|---|---|
| Flat-floor geometry | `robot/geometry.py` | `test_geometry.py` | RAN HERE |
| Config; calibration values are None and fail clearly | `robot/vision_config.py` | `test_runtime.py` | RAN HERE |
| Crop and letterbox | `robot/preprocess.py` | `test_runtime.py` | RAN HERE (PC); UNTESTED ON HARDWARE |
| NCNN detector and `decode()` | `robot/ncnn_detector.py` | `test_runtime.py`, `check_decoder.py` | RAN HERE (PC); UNTESTED ON HARDWARE |
| 3-of-5 confirmer | `robot/confirmer.py` | `test_runtime.py` | RAN HERE |
| Decisions: cruise / slow / stop | `robot/decisions.py` | `test_runtime.py` | RAN HERE |
| Ground distance from the bottom row | `robot/ground_distance.py` | `test_runtime.py` | RAN HERE; table not calibrated |
| Speed benchmark | `robot/bench_ncnn.py` | none | RAN HERE (PC); UNTESTED ON HARDWARE |

**Car service (`car/`):**

| Component | File | Tests | Status |
|---|---|---|---|
| Vision speed limit | `car/potholepi_car/services/drive.py` | `car/tests/test_car.py` | RAN HERE (mock pins); UNTESTED ON HARDWARE |
| Pipeline and worker; reports once per confirmed pothole | `car/potholepi_car/services/detection.py` | `car/tests/test_car.py` | RAN HERE (fake detector); UNTESTED ON HARDWARE |
| `/api/vision` and recording endpoints | `car/potholepi_car/api/vision.py` | none | not run |
| Full-FOV mode with fixed camera controls | `car/potholepi_car/hardware/camera.py` | none | UNTESTED ON HARDWARE |
| Report with `distance_m`, GPS or phone location | `car/.../reporter.py`, `server/...` | car and server tests | RAN HERE |

**Training and evaluation (`vision/training/`):**

| Component | File | Tests | Status |
|---|---|---|---|
| RDD2022 fetcher | `training/fetch_rdd2022.py` | `test_runtime.py` (XML parser) | ran on 2026-11-23; not re-run |
| Viewpoint warp (B) | `training/viewpoint_warp.py` | `test_synth_warp.py` | RAN HERE (tests); data built 2026-11-23 |
| Synthetic renderer (C) | `training/synth.py` | `test_synth_warp.py` | same as above |
| Synthetic sessions | `training/synth_sessions.py` | none | ran 2026-11-23 |
| Dataset build: clean, split, 12 px rule | `training/build_dataset.py` | `test_runtime.py` | ran; output re-checked in this audit |
| Label audit | `training/audit.py` | `test_runtime.py` | ran 2026-11-23 |
| YOLO label I/O | `training/yolo_labels.py` | `test_runtime.py` | RAN HERE |
| Train, export, CLAHE copy | `training/train.py` | none | ran 2026-11-23 (80 epochs) |
| Per-domain evaluation | `training/eval_domains.py` | none | ran 2026-11-23 |
| Offline replay | `training/evaluate_offline.py` | `test_runtime.py` | RAN HERE |
| Decoder check | `training/check_decoder.py` | is itself a check | RAN HERE |
| Session recording | `training/collect.py` | `test_collect_calibrate.py` (metadata only) | UNTESTED ON HARDWARE |
| Calibration from tape marks | `training/calibrate.py` | `test_collect_calibrate.py` | RAN HERE on simulated marks |
| Pre-labelling | `training/prelabel.py` | `test_runtime.py` | RAN HERE (test); PROXY numbers from an earlier run |
| Geometry tables | `training/geometry_table.py` | none | ran; the tables do not include a 0° tilt |
| Colab backup | `training/colab_train.ipynb` | none | NOT RUN |
| Stage 2 fine-tune on real sessions | `training/train.py stage2` | none | NOT BUILT into a run: no real data |

## 3. Data and model

**Sources** (details in `DATA_SOURCES.md`, all retrieved 2026-11-23):

| Source | Licence | Final split counts (train / val / test) | Kind |
|---|---|---|---|
| A1 RDD2022, class D40 only | CC BY 4.0 | 3,440 images in total, counted under `road` | real dashcam, wrong viewpoint (PROXY for the robot) |
| A2 Pothole Detection "Dataset_90" (`keremberke` mirror) | CC BY 4.0 | 88 images in total, counted under `road` | real, wrong viewpoint |
| B: A1 re-projected to a 10 cm camera | derived from A1, CC BY 4.0 | 1,069 / 119 / 119 | converted (PROXY) |
| C: procedural synthetic | own work | 9,552 / 1,226 / 1,212 | synthetic (PROXY) |
| D: robot sessions | own | 0 / 0 / 0 | **not recorded** |

- **`road` domain (A1 + A2):** 2,814 / 348 / 366 images.
- **Totals:** 13,435 / 1,693 / 1,697 images = 16,825. On disk, the image count matches the label-file count in each split (RAN HERE).
- **Size on disk, outside git (RAN HERE, `du -sh`):** `dataset` 1.5 GB, `interim` 1.0 GB, `raw` 594 MB, `runs` 161 MB, all under `robot-car/pothole-data/`.
- **Real robot-viewpoint data: 0 %.**
  - Real road photos from another viewpoint (A): 21 % of train.
  - Converted (B): 8 %.
  - Synthetic (C): 71 %.

**Data checks (RAN HERE on `pothole-data/dataset/manifest.jsonl`):**
- Groups found in more than one split: **0** of 1,396 groups.
- File names or source images in more than one split: **0**.
- Each warped image carries its source RDD group, so it lands in the same split as its source.
- **Test set:** a single result file exists (`reports/s1_test_domains.json`). The CLAHE A/B used a separate dev dataset.
- **12 px rule:** 593 boxes smaller than 12 px in the model input were hidden (painted gray 114), not left unlabelled (`build_log.json`).
- **Removals:** 178 images by the label audit and 31 near-duplicates.

**Model:**
- YOLO11n, single class, COCO-pretrained.
- Training: 80 epochs, `imgsz` 480, batch 32, seed 0, on the PC GPU, 4,663 s.
- Val mAP50: 0.888 best (epoch 59), 0.885 last (`runs/s1/results.csv`, RAN HERE).
- Export: NCNN FP32, input [224, 480] (H × W). `model.ncnn.bin` is 10.4 MB.
- Not in git. The model is at `pothole-data/runs/s1/weights/best_ncnn_model/`.
- CLAHE: off.

**Camera assumptions in the code vs your camera (10 cm, straight ahead):**
- **Pi runtime:** never uses tilt. It uses only `CROP_Y0`/`CROP_Y1`, the distance table and the thresholds. All are `None` until calibrated; startup then fails with `NotCalibratedError`.
- **Height:** `CAMERA_HEIGHT_M = 0.10`.
- **Field of view:** `VFOV_DEG = None`. The tables use datasheet values (ASSUMED): 48.8° for Camera Module 2 and 41° for Camera Module 3.
- **Calibration fit:** `calibrate.py` searches tilts 0–50°. On simulated 0° marks it recovers tilt 0.000° and VFOV within 0.001° (RAN HERE).
- **Still assuming a downward tilt:**
  - `training/synth.py` and `viewpoint_warp.py` sample tilt from **8 to 32°**. No training image has 0° tilt.
  - `training/synth_sessions.py` uses 12–18°. The replay results below were measured on these, with crop rows 140–480.
  - `docs/GEOMETRY_TABLES.md` covers 10–30° only.
  - The test `test_suggest_crop_keeps_detectable_range` uses 15°. That is a valid unit test, not a statement about the robot.
- **What 0° tilt gives** (COMPUTED by `robot/geometry.py`, datasheet VFOV, ASSUMED):

| VFOV | horizon row | nearest floor seen | row at 0.3 / 0.5 / 0.8 m | 15 cm pothole at 0.8 m (frame px) | suggested crop | 15 cm ≥ 12 model px up to |
|---|---|---|---|---|---|---|
| 41° (CM3) | 240 | 0.27 m | 454 / 368 / 320 | 12.7 | rows 315–480 | 0.70 m |
| 48.8° (CM2) | 240 | 0.22 m | 416 / 346 / 306 | 10.4 | rows 307–480 | 0.63 m |

The crop is letterboxed with scale 0.75, because the 640 px width limits it. So 12 model px = 16 frame px.

## 4. Test results

**Tests:**

| Command | Result | Data | Kind |
|---|---|---|---|
| `cd vision && .venv/Scripts/python -m pytest -q` | `41 passed in 15.36s` | unit fixtures | RAN HERE |
| `cd car && python -m pytest -q` | `14 passed in 6.45s` | mock pins, fake detector | RAN HERE |
| `cd server && python -m pytest -q` | `14 passed in 3.52s` | temporary database | RAN HERE |

**Measurements:**

| Command | Result | Data | Kind |
|---|---|---|---|
| `python -m training.evaluate_offline --sessions pothole-data/proxy_sessions --param … --bin … --crop 140 480 --candidate 0.3 --confirm 0.6` | approach recall 16/16, frame recall 0.975, false alarms 0.0/min (mock and empty), median confirmation distance 0.614 m (min 0.439 m) | 9 synthetic sessions, 1,287 frames, tilt 12–18° | RAN HERE, PROXY |
| `python -m training.check_decoder --weights best.pt --image <proxy frame> --nc 1` (on a copy of the model) | raw `out0` shape (5, 2205), as expected; vs Ultralytics NCNN: 1/1 boxes, max 0.434 px, conf difference 0.0, min IoU 0.997 | 1 synthetic frame | RAN HERE |
| `python -m robot.bench_ncnn … --image <frame> --seconds 30 --crop 300 480` | 52.5 FPS end to end; network p50 14.2 ms, p95 35.3 ms; 4 threads | PC CPU, not the Pi | RAN HERE (PC only) |
| `eval_domains` on the test split (used once) | mAP50: road 0.561, warp 0.726, synthetic 0.995 | test split | PROXY, earlier run, not re-run |
| Pi 4 FPS, `vcgencmd get_throttled` | not measured | – | UNTESTED ON HARDWARE |
| Distance error | not measured | – | UNTESTED ON HARDWARE |
| Real recall, real false alarms per minute | not measured | – | UNTESTED ON HARDWARE |

**Failures and skips:**
- No test failed and none was skipped.
- **Environment issue:** the car tests first failed to collect with `ModuleNotFoundError: No module named 'gpiozero'`. I installed `gpiozero` (listed in `car/requirements-dev.txt`) into the PC's Python 3.13, and they passed. No code was changed.
- **PC speed:** this time the PC measured 52.5 FPS. The earlier report said 18.7 FPS, probably because a training run was using the CPU at the time (not verified). Neither number says anything about the Pi.
- **Replay confirmation distances** come from tilted synthetic cameras. With 0° tilt, expect shorter distances.

## 5. Decisions that differ from the brief, and risks

**Decisions that differ from the brief:**
1. **Tilt.** The brief assumed 30°. I recommended about 15°, because 30° cuts the far range; at 30° the brief's 0.8 m reference case falls outside the frame (computed, D1.3). The robot is now straight ahead (0°), which none of the three assumed.
2. **CLAHE dropped.** On the dev dataset, 30 epochs (PROXY): mAP50 0.868 without vs 0.863 with. Empty-floor candidate frames: 5.1/min vs 19.4/min. (D3.3)
3. **Uniform px/° formula kept beside the exact pinhole formula.** The brief's reference table matches the uniform approximation, not the exact one. (D1.1)
4. **FP32 NCNN, no INT8.** Ultralytics 8.4.216 replaced `half`/`int8` with `quantize`. FP32 must be timed on the Pi before trying INT8.
5. **Bird's-eye warp not used for the detector.** A 1° tilt error shears the warp (D1.x).

**Risks, ranked:**
1. **Tilt mismatch and domain gap.** 0° tilt was never in training, and real floors were never seen. Fix: record real sessions, then Stage 2 fine-tuning. If recall is poor, re-render synthetic data at 0° (not done: that would be a new feature).
2. **Short range at 0° tilt:** about 0.63–0.70 m for 15 cm potholes (COMPUTED). Stopping should still fit: at 0.2 m/s and an ASSUMED 6 FPS, 3 frames take 0.5 s = 0.10 m. Not measured.
3. **Pi 4 speed:** not measured.
4. **False alarms on tape, cables and shadows:** only synthetic negatives were used.
5. **Calibration missing:** crop, thresholds, distance table, exposure, speed.
6. **Licence:** Ultralytics is **AGPL-3.0**. The exported weights come from AGPL software, so keep the project open or get an Ultralytics licence before distributing the model. Data is CC BY 4.0 with attribution in `DATA_SOURCES.md`.

**Hard-coded numbers that come from no measurement (ASSUMED):**
- Design choices: `SLOW_FACTOR` 0.5, `STOP_HOLD_S` 2.0, `MATCH_IOU` 0.3, `FORGET_AFTER_FRAMES` 15, `NMS_IOU` 0.5.
- From the brief: `SPEED_CAP_MPS` 0.20, `FRAME_TIMEOUT_S` 1.0, 3-of-5 confirmation.
- Warp priors per country (horizon, HFOV, camera height): estimated by eye from overlays (D2.2).
- `ncnn` is not version-pinned in `requirements-pi.txt`.

**Repo hygiene (RAN HERE):**
- No TODO or FIXME in project code.
- The Pi code imports `cv2` only from apt's `python3-opencv`. No torch, ultralytics or `opencv-python` is installed on the Pi.

## 6. MANUAL CHECKLIST (in priority order)

**a. Camera**
- **Check:**
  - The lens is 10 cm ± 0.5 cm above the floor (ruler), points straight ahead, and the mount does not move when you push it.
  - `rpicam-hello --list-cameras` prints the sensor name.
  - Focus: a printed page at 0.3, 0.5 and 0.8 m is readable in `python -m training.collect --probe-controls`.
  - Exposure: put `EXPOSURE_US` (≤ 5000), `ANALOGUE_GAIN` and `COLOUR_GAINS` in `vision_config.py`.
- **Fail means:**
  - Blurry text at 0.5 m: refocus the lens.
  - Exposure above 5 ms: motion blur.
  - A loose mount makes every calibration value wrong.

**b. Calibration**
- **Check:** tape marks at 0.30, 0.40, 0.50, 0.60, 0.80, 1.00 m, then `python -m training.calibrate marks.json --chassis-row <row>`.
- **Pass:**
  - Fitted tilt is within ±2° of 0.
  - RMS row error ≤ 3 px.
  - The crop rows printed are roughly 300–480.
  - Distance error at 0.5 m ≤ 3 cm (ASSUMED limit; 1 px ≈ 4–5 mm there).
- **Fail means:**
  - A large tilt: the camera is not straight.
  - RMS > 3 px: wrong mark rows, wrong height, or lens distortion.

**c. Pothole size in pixels**
- **Check:** photograph a 15 cm mock at the farthest distance you need (e.g. 0.6 m) and measure its height in the full 640×480 frame.
- **Pass:** ≥ 16 frame px (= 12 model px at scale 0.75).
- **Fail means:** the model cannot see it there. Lower the far distance, use a bigger mock, or raise or tilt the camera.

**d. First real sessions**
- **Check:**
  - 3 empty and 3 mock sessions recorded.
  - `python -m training.prelabel …`, then correct the drafts into `labels/`.
  - Open 20 overlays and compare each box with the pothole by eye.
  - In `pothole-data/dataset/manifest.jsonl`, no session group appears in two splits (rebuild, then re-run the leakage check: 0 groups in more than one split).
- **Pass:** 20/20 boxes correct, 0 groups split, empty sessions present.
- **Fail means:** wrong labels poison Stage 2 and Gate B.

**e. NCNN on the Pi**
- **Check:** copy `best_ncnn_model`, then `robot.bench_ncnn --image <real frame> --crop Y0 Y1`, and save one frame with its boxes drawn.
- **Pass:**
  - `model.ncnn.param` has blobs `in0` and `out0`.
  - The raw output shape is (5, 2205).
  - The box sits on the pothole.
- **Fail means:** a wrong export or a wrong ncnn version. `ModelFormatError` prints a hint.

**f. Speed**
- **Check:**
  - `bench_ncnn --camera --seconds 300 --crop Y0 Y1` with the car service stopped.
  - Then `vcgencmd get_throttled`.
  - Then `df -h /`.
- **Pass:** `fps_end_to_end` ≥ 6 for 5 minutes, `throttled=0x0`, ≥ 2 GB free.
- **Fail means:** a slow Pi (try 3 threads or a smaller crop), or a power or heat problem.

**g. Track test**
- **Check:**
  - Set `POTHOLEPI_DETECTION_ENABLED=1` and `POTHOLEPI_VISION_SPEED_CONTROL=1`.
  - Do 10 approaches to a mock and 5 empty laps, in normal and dim light.
  - Measure where the robot stops.
- **Pass:**
  - 10/10 stops.
  - 0 false stops in 5 laps.
  - Every stop is before the pothole enters the blind zone, i.e. the stop distance from the lens is > 0.24 m.
- **Fail means:** thresholds too high or low (redo the Gate B sweep), or too slow (check f).

**h. Report reaches the server**
- **Check:** after a confirmed stop, the car log shows `pothole confirmed (track …)`, then `GET http://<server>:8000/api/detections`.
- **Pass:** a new entry with `trigger` = `model`, lat/lon not null, and `distance_m` not null. Only confirmed (3-of-5) tracks are reported, so one pothole gives one entry.
- **Fail means:**
  - `distance_m` null: the distance table is missing.
  - No GPS: no fix and no phone fallback.
  - Several entries: a confirmer bug.

**i. Repo**
- **Check:**
  - `git ls-files | grep -iE '\.(pt|pth|bin|param|onnx|jpg|npy|zip)$'` prints nothing (RAN HERE: empty). The only tracked images are 6 app icon PNGs in `mobile/assets/`.
  - `du -sh .git` (1.7 MB at this audit).
  - `DATA_SOURCES.md` has licences; this report mentions AGPL-3.0.
- **Pass:** no data, weights or `.venv` in git.
- **Fail means:** remove the file from git history before sharing.

## 7. What to send back

| What | Command (on the Pi unless noted) |
|---|---|
| Sensor name | `rpicam-hello --list-cameras` |
| Installed versions | `car/.venv/bin/python -c "import ncnn, cv2, numpy; print(ncnn.__version__, cv2.__version__, numpy.__version__)"` |
| Camera controls | `cd ~/civicbot-pi/vision && ../car/.venv/bin/python -m training.collect --probe-controls` (paste the output) |
| Calibration | `marks.json`, frame `000000.jpg` and the output of `python -m training.calibrate marks.json --chassis-row <row>` |
| Pothole pixels | the photo from check c and the measured height in px |
| Speed | the JSON from `python -m robot.bench_ncnn --param … --bin … --camera --seconds 300 --crop <Y0> <Y1>`, plus `vcgencmd get_throttled` and `df -h /` |
| Drive speed | seconds for a 2 m run at full stick |
| Sessions | `scp -r admin@<pi>:~/sessions ./` (run on the PC); first 3 empty and 3 mock |
| Track test | a table of approach number, light, stopped yes/no, stop distance from the lens in m; and the false stops per lap |
| Server check | the JSON of one entry from `GET /api/detections` |

## 8. Changes made during the audit

1. `vision/docs/RECORDING_PROTOCOL.md`:
   - Step 0.2 said to tilt the camera down 15°. It now says straight ahead (0°), as built, and to recalibrate if a tilt is added.
   - Step 1.1 now says the 0.15 m and 0.20 m marks are out of view at 0°.
   - Row 16–18 now uses the robot's tilt.
   - These are documentation mismatches only.
2. `vision/REPORT.md` rewritten in this format.
   - The old report said "vision 40 passed"; the fresh run gives **41**.
   - The old benchmark command used `--crop 140 480`, which assumed a ~15° tilt. It is now `--crop <Y0> <Y1>` from calibration.
3. No code was changed. One dev dependency (`gpiozero`) was installed on the PC to run the car tests.
