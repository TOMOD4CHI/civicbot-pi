# vision: pothole detection for the Pothole Pi car

YOLO11n (one class, `pothole`) trained off the Pi and run on the Pi with `ncnn`, FP32, input 224×480.

```
robot/      runs on the Pi (pure Python + numpy + apt OpenCV + ncnn)
  geometry.py         pinhole / flat-floor geometry of the 10 cm camera
  vision_config.py    calibration values (None until measured) + model/decision settings
  preprocess.py       crop -> optional CLAHE -> Ultralytics letterbox (shared with training)
  ncnn_detector.py    NCNN runtime + decode() for the YOLO11 output layout
  confirmer.py        two-tier confirmation (candidate / 3-of-5 confirmed, IoU tracks)
  decisions.py        speed rules: cruise / slow / stop, frame timeout, speed cap
  ground_distance.py  bottom-edge row -> distance (1/d interpolation, never extrapolates)
  bench_ncnn.py       p50 / p95 / FPS on the Pi
training/   runs on the PC (vision/.venv: torch, ultralytics, opencv-python)
  fetch_rdd2022.py    RDD2022 pothole images via HTTP range reads
  synth.py            synthetic 10 cm renders (procedural floors, mock potholes, hard negatives)
  viewpoint_warp.py   re-project road images to the 10 cm viewpoint (source B)
  build_dataset.py    gather, clean, group split, YOLO dataset + card + overlays
  audit.py            model-vs-label disagreement audit
  train.py            stage 1 / stage 2 / CLAHE copy / NCNN export
  check_decoder.py    decode() vs real NCNN vs Ultralytics
  synth_sessions.py   synthetic drive-by sessions (proxy replay data)
  evaluate_offline.py replay sessions through the robot pipeline (Gate A/B metrics)
  collect.py          record robot sessions on the Pi (also POST /api/vision/record)
  calibrate.py        tilt / FOV / crop / distance table from tape marks
  geometry_table.py   go/no-go tables (docs/GEOMETRY_TABLES.md)
  colab_train.ipynb   backup training notebook
tests/      pytest, all pure-Python parts
```

Docs: `DECISIONS.md` (every decision with its reason), `DATA_SOURCES.md` (licences),
`REPORT.md` (what was tested, proxy vs real, open risks, what is needed from you),
`docs/RECORDING_PROTOCOL.md`, `docs/GEOMETRY_TABLES.md`, `docs/DATASET_CARD.md`.

## PC (training)
```
py -3.13 -m venv vision/.venv
vision/.venv/Scripts/pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
vision/.venv/Scripts/pip install ultralytics ncnn opencv-python imagehash pytest
cd vision && .venv/Scripts/python -m pytest -q
```
Data lives outside git, in `../pothole-data` (override with `POTHOLE_DATA`).

## Pi (inference)
`car/scripts/setup_pi.sh` installs `python3-opencv`/`numpy`/`picamera2` from apt and `ncnn` with
`--no-deps`. Copy the exported `best_ncnn_model/` folder to `car/models/pothole_ncnn_model/`, set the
calibration values (see REPORT.md), then set `POTHOLEPI_DETECTION_ENABLED=1` in `car/.env`. Set
`POTHOLEPI_VISION_SPEED_CONTROL=1` only after Gate B passes.

Ultralytics (training and export) is AGPL-3.0. The Pi runs only the exported NCNN weights, which
are produced by AGPL software. Keep the repo open-source (or get an Ultralytics licence) if the
model is distributed.
