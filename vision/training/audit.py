"""
Label audit: find images where a quickly trained model strongly disagrees with the labels.

    python -m training.audit --weights <RUNS>/quick/weights/best.pt --data <DATASET>/dataset.yaml [--top 120]

Per image (train + val): a per-image "loss" proxy
    disagreement = (#labels the model misses at conf >= 0.10, IoU 0.5)
                 + (#confident predictions >= 0.6 with no label, IoU 0.3)
                 + (1 - mean best IoU of matched labels)
Ultralytics does not expose per-image training loss, so this disagreement score
is used instead (it flags the same failures: missing, wrong or loose boxes).
Writes <REPORTS>/audit/audit.csv (sorted) and contact sheets of the top images
(green = label, red = prediction) for a human/visual decision. Images judged
mislabelled go into audit_remove.txt (one stem per line) and are dropped by the
next build_dataset --remove audit_remove.txt.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from robot.confirmer import iou  # noqa: E402
from training import yolo_labels  # noqa: E402
from training.paths import REPORTS  # noqa: E402


def read_labels(p: Path, w: int, h: int):
    return yolo_labels.read(p, w, h)


def score(gt, preds):
    miss, ious = 0, []
    for g in gt:
        best = max((iou(g, p[0]) for p in preds if p[1] >= 0.10), default=0.0)
        if best < 0.5:
            miss += 1
        else:
            ious.append(best)
    fp = sum(1 for b, c in preds if c >= 0.6 and max((iou(b, g) for g in gt), default=0.0) < 0.3)
    loose = (1 - float(np.mean(ious))) if ious else 0.0
    return miss + fp + loose, miss, fp


def main() -> None:
    from ultralytics import YOLO

    ap = argparse.ArgumentParser()
    ap.add_argument("--weights", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--top", type=int, default=120)
    ap.add_argument("--splits", nargs="*", default=["train", "val"])
    a = ap.parse_args()
    root = Path(a.data).parent
    model = YOLO(a.weights)
    rows = []
    for split in a.splits:
        imgs = sorted((root / "images" / split).glob("*.jpg"))
        for i in range(0, len(imgs), 64):
            batch = imgs[i:i + 64]
            for p, r in zip(batch, model.predict([str(x) for x in batch], imgsz=480, conf=0.10, verbose=False)):
                h, w = r.orig_shape
                gt = read_labels(root / "labels" / split / f"{p.stem}.txt", w, h)
                preds = [(tuple(map(float, b)), float(c)) for b, c in
                         zip(r.boxes.xyxy.cpu().numpy(), r.boxes.conf.cpu().numpy())]
                s, miss, fp = score(gt, preds)
                rows.append({"split": split, "file": p.stem, "score": round(s, 3), "missed": miss, "unlabelled_conf": fp,
                             "labels": len(gt), "source": p.stem.split("__")[0]})
    rows.sort(key=lambda r: -r["score"])
    out = REPORTS / "audit"
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "audit.csv", "w", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)
    flagged = [r for r in rows if r["score"] >= 1.0]
    by_src = {}
    for r in flagged:
        by_src[r["source"]] = by_src.get(r["source"], 0) + 1
    print(f"{len(rows)} images audited, {len(flagged)} with score >= 1 (by source: {by_src})")
    # contact sheets of the top images
    top = rows[:a.top]
    for k in range(0, len(top), 24):
        tiles = []
        for r in top[k:k + 24]:
            img = cv2.imread(str(root / "images" / r["split"] / f"{r['file']}.jpg"))
            h, w = img.shape[:2]
            for g in read_labels(root / "labels" / r["split"] / f"{r['file']}.txt", w, h):
                cv2.rectangle(img, tuple(map(int, g[:2])), tuple(map(int, g[2:])), (0, 255, 0), 2)
            res = model.predict(img, imgsz=480, conf=0.25, verbose=False)[0]
            for b, c in zip(res.boxes.xyxy.cpu().numpy(), res.boxes.conf.cpu().numpy()):
                cv2.rectangle(img, (int(b[0]), int(b[1])), (int(b[2]), int(b[3])), (0, 0, 255), 2)
                cv2.putText(img, f"{c:.2f}", (int(b[0]), int(b[1]) + 14), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 1)
            t = cv2.resize(img, (240, int(240 * h / w)))
            cv2.putText(t, f"{r['file'][:34]}", (2, 11), cv2.FONT_HERSHEY_SIMPLEX, 0.32, (255, 255, 0), 1)
            tiles.append(t)
        th = max(t.shape[0] for t in tiles)
        tiles = [cv2.copyMakeBorder(t, 0, th - t.shape[0], 0, 0, cv2.BORDER_CONSTANT, value=(40, 40, 40)) for t in tiles]
        while len(tiles) % 6:
            tiles.append(np.zeros_like(tiles[0]))
        sheet = np.vstack([np.hstack(tiles[i:i + 6]) for i in range(0, len(tiles), 6)])
        cv2.imwrite(str(out / f"top_{k // 24:02d}.jpg"), sheet, [cv2.IMWRITE_JPEG_QUALITY, 85])
    print("sheets:", out)


if __name__ == "__main__":
    main()
