"""
Per-domain validation metrics (road / warp / synth / sessions) for one weights file.

    python -m training.eval_domains --weights best.pt --data <DATASET>/dataset.yaml [--split val]

Writes temporary image lists per domain (from manifest.jsonl) and runs
Ultralytics val on each, so A/B decisions are not dominated by one domain.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def domain_lists(root: Path, split: str, tmp: Path) -> dict[str, Path]:
    by = defaultdict(list)
    for line in (root / "manifest.jsonl").read_text().splitlines():
        m = json.loads(line)
        if m["split"] == split:
            by[m["domain"]].append((root / "images" / split / f"{m['file']}.jpg").as_posix())
    out = {}
    for d, files in by.items():
        lst = tmp / f"{split}_{d}.txt"
        lst.write_text("\n".join(files) + "\n")
        y = tmp / f"{split}_{d}.yaml"
        y.write_text(f"path: {root.as_posix()}\ntrain: {lst.as_posix()}\nval: {lst.as_posix()}\nnames:\n  0: pothole\n")
        out[d] = y
    return out


def main() -> None:
    from ultralytics import YOLO

    ap = argparse.ArgumentParser()
    ap.add_argument("--weights", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--split", default="val")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    root = Path(a.data).parent
    model = YOLO(a.weights)
    res = {}
    with tempfile.TemporaryDirectory() as td:
        for d, y in sorted(domain_lists(root, a.split, Path(td)).items()):
            m = model.val(data=str(y), split="val", imgsz=480, batch=32, verbose=False, plots=False,
                          project=td, name=d, workers=2)
            res[d] = {"P": round(float(m.box.mp), 4), "R": round(float(m.box.mr), 4),
                      "mAP50": round(float(m.box.map50), 4), "mAP50-95": round(float(m.box.map), 4)}
            print(d, res[d], flush=True)
    print(json.dumps(res))
    if a.out:
        Path(a.out).write_text(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
