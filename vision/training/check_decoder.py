"""
Validate robot/ncnn_detector.decode() against the real NCNN runtime and Ultralytics.

    python -m training.check_decoder [--weights yolo11n.pt] [--image zidane.jpg] [--nc 80]

1. export the model to NCNN FP32 at imgsz [224, 480] (Ultralytics + PNNX)
2. our path: robot.preprocess.prepare -> ncnn.Net("in0" -> "out0") -> decode()
3. reference A: Ultralytics predicting with the *exported NCNN model*
   (same graph, Ultralytics' own letterbox/NMS)  -> should match almost exactly
4. reference B: Ultralytics predicting with the original .pt at the same size
Boxes are matched greedily by IoU; prints max coordinate/conf differences.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from robot.confirmer import iou  # noqa: E402
from robot.ncnn_detector import NcnnDetector, num_anchors  # noqa: E402


def match(a, b, thr=0.5):
    """a, b: lists of (box, conf). Returns pairs and unmatched counts."""
    pairs, used = [], set()
    for ba, ca in a:
        best, bi = thr, None
        for j, (bb, cb) in enumerate(b):
            if j in used:
                continue
            v = iou(ba, bb)
            if v >= best:
                best, bi = v, j
        if bi is not None:
            used.add(bi)
            pairs.append((ba, ca, b[bi][0], b[bi][1], best))
    return pairs, len(a) - len(pairs), len(b) - len(used)


def main() -> None:
    from ultralytics import YOLO
    from ultralytics.utils import ASSETS

    ap = argparse.ArgumentParser()
    ap.add_argument("--weights", default="yolo11n.pt")
    ap.add_argument("--image", default=str(ASSETS / "zidane.jpg"))
    ap.add_argument("--nc", type=int, default=80)
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--imgsz", nargs=2, type=int, default=[224, 480])
    a = ap.parse_args()
    hw = tuple(a.imgsz)

    model = YOLO(a.weights)
    ncnn_dir = Path(model.export(format="ncnn", imgsz=list(hw), quantize=None))
    param, binf = ncnn_dir / "model.ncnn.param", ncnn_dir / "model.ncnn.bin"
    print("exported:", ncnn_dir)

    bgr = cv2.imread(a.image)
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

    det = NcnnDetector(str(param), str(binf), hw, a.nc, threads=4)
    det.load()
    from robot.preprocess import prepare
    img, lb = prepare(rgb, *hw)
    raw = det.infer_raw(img.transpose(2, 0, 1).astype(np.float32) / 255.0)
    print("raw out0 shape:", raw.shape, "expected:", (4 + a.nc, num_anchors(*hw)))
    ours = det.detect(rgb, a.conf)
    ours_l = [(d.box, d.conf) for d in ours]

    ref_ncnn = YOLO(str(ncnn_dir), task="detect").predict(a.image, imgsz=list(hw), conf=a.conf,
                                                         agnostic_nms=True, verbose=False)[0]
    ref_pt = model.predict(a.image, imgsz=list(hw), conf=a.conf, agnostic_nms=True, verbose=False)[0]
    report = {"raw_shape": list(raw.shape), "ours": len(ours_l)}
    for name, r in (("ultralytics_ncnn", ref_ncnn), ("ultralytics_pt", ref_pt)):
        ref = [(tuple(map(float, b)), float(c)) for b, c in zip(r.boxes.xyxy.cpu().numpy(), r.boxes.conf.cpu().numpy())]
        pairs, only_ours, only_ref = match(ours_l, ref)
        dbox = max((max(abs(x - y) for x, y in zip(p[0], p[2])) for p in pairs), default=0.0)
        dconf = max((abs(p[1] - p[3]) for p in pairs), default=0.0)
        report[name] = {"ref_boxes": len(ref), "matched": len(pairs), "only_ours": only_ours, "only_ref": only_ref,
                        "max_box_diff_px": round(dbox, 3), "max_conf_diff": round(dconf, 5),
                        "min_iou": round(min((p[4] for p in pairs), default=1.0), 4)}
    print(json.dumps(report, indent=2))
    vis = bgr.copy()
    for d in ours:
        cv2.rectangle(vis, (int(d.x1), int(d.y1)), (int(d.x2), int(d.y2)), (0, 0, 255), 2)
    for b in ref_ncnn.boxes.xyxy.cpu().numpy():
        cv2.rectangle(vis, (int(b[0]), int(b[1])), (int(b[2]), int(b[3])), (0, 255, 0), 1)
    out = Path(ncnn_dir).parent / "decoder_check.jpg"
    cv2.imwrite(str(out), vis)
    print("overlay (red = ours, green = ultralytics ncnn):", out)


if __name__ == "__main__":
    main()
