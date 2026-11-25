"""
Pre-label recorded sessions with the current model, for a human to correct.

    python -m training.prelabel --sessions <dir> --param model.ncnn.param --bin model.ncnn.bin \
        --crop Y0 Y1 [--conf 0.25] [--every 1]

For each session folder (training/collect.py layout) writes
    labels_draft/<frame>.txt   YOLO, full 640x480 frame coords (same format evaluate_offline reads)
    prelabel_sheet.jpg         contact sheet of frames with drafts, for a quick look
Empty sessions (meta domain == "empty") get empty label files without running the model:
by protocol they contain no pothole.

Correct the drafts in any YOLO-capable tool (Label Studio: import images + YOLO labels;
CVAT: "YOLO 1.1"), then save them as labels/<frame>.txt. Only labels/ is used by
build_dataset and evaluate_offline, so a draft is never mistaken for ground truth.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from robot.ncnn_detector import NcnnDetector  # noqa: E402
from training import yolo_labels  # noqa: E402


def prelabel_session(sdir: Path, det: NcnnDetector | None, conf: float, every: int = 1) -> dict:
    meta = json.loads((sdir / "meta.json").read_text())
    frames = sorted((sdir / "frames").glob("*.jpg"))[::every]
    out = sdir / "labels_draft"
    out.mkdir(exist_ok=True)
    n_boxes, tiles = 0, []
    for k, p in enumerate(frames):
        boxes = []
        if meta["domain"] != "empty" and det is not None:
            rgb = cv2.cvtColor(cv2.imread(str(p)), cv2.COLOR_BGR2RGB)
            boxes = [d.box for d in det.detect(rgb, conf)]
        yolo_labels.write(out / f"{p.stem}.txt", boxes, 640, 480)
        n_boxes += len(boxes)
        if boxes and len(tiles) < 24 and k % max(1, len(frames) // 24) == 0:
            img = cv2.imread(str(p))
            for b in boxes:
                cv2.rectangle(img, tuple(map(int, b[:2])), tuple(map(int, b[2:])), (0, 0, 255), 2)
            tiles.append(cv2.resize(img, (320, 240)))
    if tiles:
        while len(tiles) % 4:
            tiles.append(np.zeros_like(tiles[0]))
        cv2.imwrite(str(sdir / "prelabel_sheet.jpg"), np.vstack([np.hstack(tiles[i:i + 4]) for i in range(0, len(tiles), 4)]))
    return {"session": sdir.name, "domain": meta["domain"], "frames": len(frames), "draft_boxes": n_boxes}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", required=True)
    ap.add_argument("--param", required=True)
    ap.add_argument("--bin", required=True)
    ap.add_argument("--crop", nargs=2, type=int, required=True)
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--every", type=int, default=1)
    a = ap.parse_args()
    det = NcnnDetector(a.param, a.bin, (224, 480), 1, 4, a.crop[0], a.crop[1])
    det.load()
    for s in sorted(p for p in Path(a.sessions).iterdir() if (p / "meta.json").exists()):
        print(json.dumps(prelabel_session(s, det, a.conf, a.every)), flush=True)


if __name__ == "__main__":
    main()
