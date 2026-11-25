"""
Train / fine-tune / export the YOLO11n pothole detector (Ultralytics, AGPL-3.0).

    # stage 1: pre-train on A + B + C
    python -m training.train stage1 --data <DATASET>/dataset.yaml --name s1 [--epochs 120]
    # CLAHE A/B: same run on a CLAHE copy of the dataset (one change only)
    python -m training.train clahe-copy --data <DATASET>/dataset.yaml --out <DATA>/dataset_clahe
    # stage 2: fine-tune on recorded sessions (D) + a small synthetic share
    python -m training.train stage2 --data <DATASET_D>/dataset.yaml --weights <RUNS>/s1/weights/best.pt --name s2
    # export NCNN FP32 [224, 480]
    python -m training.train export --weights <RUNS>/s1/weights/best.pt

Hyper-parameters start from the brief's values; argument names were checked
against ultralytics 8.4.216's default.yaml (FP32 export = quantize=None, the
old half/int8 args no longer exist).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from training.paths import RUNS  # noqa: E402

BASE = dict(imgsz=480, epochs=120, patience=25, batch=32, workers=8, seed=0, deterministic=True,
            single_cls=True, flipud=0.0, fliplr=0.5, degrees=3.0, perspective=0.0005, scale=0.35,
            translate=0.08, hsv_v=0.5, mosaic=1.0, close_mosaic=15, plots=True)


def stage1(a):
    from ultralytics import YOLO

    # COCO-pretrained YOLO11n backbone: far better start than random init for ~15k images
    model = YOLO(a.weights or "yolo11n.pt")
    args = {**BASE, "data": a.data, "project": str(RUNS), "name": a.name, "exist_ok": True,
            "epochs": a.epochs, "patience": a.patience}
    args.update(json.loads(a.override or "{}"))
    model.train(**args)
    return Path(RUNS) / a.name / "weights" / "best.pt"


def stage2(a):
    from ultralytics import YOLO

    model = YOLO(a.weights)
    args = {**BASE, "data": a.data, "project": str(RUNS), "name": a.name, "exist_ok": True,
            "epochs": a.epochs, "patience": a.patience, "lr0": 0.002, "warmup_epochs": 1, "close_mosaic": 5}
    args.update(json.loads(a.override or "{}"))
    model.train(**args)


def clahe_copy(a):
    import cv2

    from robot.preprocess import clahe_luma

    src = Path(a.data).parent
    dst = Path(a.out)
    if dst.exists():
        shutil.rmtree(dst)
    # never copy Ultralytics' *.cache files: they store the ORIGINAL image paths, so the "CLAHE" run
    # would silently train on the non-CLAHE images (this happened once; see DECISIONS D3.2)
    shutil.copytree(src / "labels", dst / "labels", ignore=shutil.ignore_patterns("*.cache"))
    for f in ("manifest.jsonl", "build_log.json", "DATASET_CARD.md"):
        if (src / f).exists():
            shutil.copy2(src / f, dst / f)
    n = 0
    for p in (src / "images").rglob("*.jpg"):
        q = dst / "images" / p.relative_to(src / "images")
        q.parent.mkdir(parents=True, exist_ok=True)
        rgb = cv2.cvtColor(cv2.imread(str(p)), cv2.COLOR_BGR2RGB)
        cv2.imwrite(str(q), cv2.cvtColor(clahe_luma(rgb), cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 95])
        n += 1
    # rewrite the path: line explicitly (a text replace silently fails on a relative path, and the
    # "CLAHE" run then trains on the original images; this happened once, see DECISIONS D3.2)
    lines = [f"path: {dst.resolve().as_posix()}" if l.startswith("path:") else l
             for l in (src / "dataset.yaml").read_text().splitlines()]
    (dst / "dataset.yaml").write_text("\n".join(lines) + "\n")
    print(f"CLAHE copy: {n} images -> {dst}")


def export(a):
    from ultralytics import YOLO

    out = YOLO(a.weights).export(format="ncnn", imgsz=[224, 480], quantize=None)
    print("NCNN FP32 model:", out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["stage1", "stage2", "clahe-copy", "export"])
    ap.add_argument("--data")
    ap.add_argument("--weights", default=None)
    ap.add_argument("--name", default="s1")
    ap.add_argument("--epochs", type=int, default=120)
    ap.add_argument("--patience", type=int, default=25)
    ap.add_argument("--override", default=None, help="JSON dict of extra/overridden train args (one change at a time)")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    {"stage1": stage1, "stage2": stage2, "clahe-copy": clahe_copy, "export": export}[a.cmd](a)


if __name__ == "__main__":
    main()
