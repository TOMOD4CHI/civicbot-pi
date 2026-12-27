# Model card: pothole detector

| | |
|---|---|
| Architecture | YOLO11n (Ultralytics), single class `pothole` |
| Initial weights | COCO-pretrained |
| Training | 80 epochs, image size 480, batch 32, seed 0, one RTX 4070 laptop GPU (about 78 minutes) |
| Export | NCNN, FP32, input 224 x 480 (height x width), about 10.4 MB, `car/models/pothole_ncnn_model/` |
| Runtime | NCNN on the Raspberry Pi 4 (CPU), `vision/robot/ncnn_detector.py` |
| Speed on the car | about 7.9 frames per second, read from the car's `/api/status` while the service was running |
| Thresholds | candidate 0.35, confirm 0.45 per frame; the car confirms a pothole after 3 hits in 5 frames |
| Output | boxes with a confidence; the car turns them into the overlay, a speed limit and a pothole report |

Training data and how it was split and audited: `vision/DATA_SOURCES.md`, `vision/docs/DATASET_CARD.md` and
`vision/DECISIONS.md`.

Measured quality (what exists): mAP50 0.561 on the held-out test split of real road photographs (RDD2022, dashcam
viewpoint), training run of 2026-11-23. Evidence on photographs, ten examples: [README.md](README.md).
