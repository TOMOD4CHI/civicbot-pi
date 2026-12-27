"""Run the deployed pothole detector on still photos and draw the result with the car's own overlay code.
Photos are fitted into 640x480 (aspect kept, gray padding), like a camera frame. Usage: run_on_pi.py <in_dir> <out_dir>"""
import glob, json, os, sys
from pathlib import Path

import cv2
import numpy as np

repo = Path.home() / "civicbot-pi"
sys.path.insert(0, str(repo / "vision"))
for line in (repo / "car" / ".env").read_text().splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())
from robot.ncnn_detector import NcnnDetector
from robot.overlay import OverlayBox, draw_boxes
from robot.vision_config import VisionConfig

cfg = VisionConfig.from_env()
model = repo / "car" / "models" / "pothole_ncnn_model"
cand, conf = cfg.require("CANDIDATE_CONF", "CONFIRM_CONF")
det = NcnnDetector(str(model / "model.ncnn.param"), str(model / "model.ncnn.bin"), (cfg.INPUT_H, cfg.INPUT_W),
                   cfg.NUM_CLASSES, cfg.NUM_THREADS, 0, 480, cfg.CLAHE, cfg.NMS_IOU)
det.load()


def fit(bgr):
    h, w = bgr.shape[:2]
    s = min(640 / w, 480 / h)
    img = cv2.resize(bgr, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    out = np.full((480, 640, 3), 114, np.uint8)
    oy, ox = (480 - img.shape[0]) // 2, (640 - img.shape[1]) // 2
    out[oy:oy + img.shape[0], ox:ox + img.shape[1]] = img
    return out


src, dst = Path(sys.argv[1]), Path(sys.argv[2])
(dst / "raw").mkdir(parents=True, exist_ok=True)
(dst / "annotated").mkdir(exist_ok=True)
rows = []
for f in sorted(glob.glob(str(src / "*.jpg"))):
    bgr = cv2.imread(f)
    frame = fit(bgr)
    dets = det.detect(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), 0.05)
    shown = [d for d in dets if d.conf >= cand]
    boxes = [OverlayBox("confirmed" if d.conf >= conf else "candidate", d.conf, d.box, None, "unknown", 0.0) for d in shown]
    name = Path(f).name
    cv2.imwrite(str(dst / "raw" / name), frame, [cv2.IMWRITE_JPEG_QUALITY, 88])
    cv2.imwrite(str(dst / "annotated" / name), draw_boxes(frame, boxes), [cv2.IMWRITE_JPEG_QUALITY, 88])
    rows.append({"file": name, "max_conf": round(max((d.conf for d in dets), default=0.0), 3),
                 "detections": [{"conf": round(d.conf, 3), "box": [round(float(x)) for x in d.box],
                                 "tier": "confirmed" if d.conf >= conf else "candidate"} for d in shown]})
json.dump({"candidate_conf": cand, "confirm_conf": conf, "input": [cfg.INPUT_H, cfg.INPUT_W], "nms_iou": cfg.NMS_IOU,
           "images": rows}, open(dst / "results.json", "w"), indent=1)
print(len(rows), "images")
