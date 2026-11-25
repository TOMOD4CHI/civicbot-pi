"""
Replay recorded sessions through the robot pipeline, in order, and score them.

    python -m training.evaluate_offline --sessions <dir> --param model.ncnn.param --bin model.ncnn.bin \
        --crop Y0 Y1 --candidate 0.3 --confirm 0.5 [--calib marks.json] [--sweep]

Pipeline per frame (identical to the robot): crop rows -> letterbox -> NCNN ->
decode -> Confirmer(3 of 5) -> decisions. Sessions are the folders written by
training/collect.py (frames/, frames.csv, meta.json); labels/ (full-frame
YOLO) and distances.json are optional.

Metrics (Gate B):
  * frame recall per domain: labelled boxes (>= 12 px in the model input) matched (IoU >= 0.3)
    by a detection >= confirm threshold
  * event recall: an "approach" is a run of labelled frames (gaps <= 5 frames); it is a hit if
    the confirmer fired during it; reports the true distance at confirmation (distances.json)
  * false alarms per minute on empty sessions: confirmed events / minutes; also candidate frames/min
  * distance error: ground_distance(bottom row) vs distances.json (needs --calib)
--sweep evaluates a grid of (candidate, confirm) thresholds on the same detector outputs.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from robot.confirmer import Confirmer, iou  # noqa: E402
from robot.ncnn_detector import NcnnDetector  # noqa: E402
from training import yolo_labels  # noqa: E402

MIN_PX = 12
MATCH_IOU = 0.3


def load_session(sdir: Path):
    meta = json.loads((sdir / "meta.json").read_text())
    frames = sorted((sdir / "frames").glob("*.jpg"))
    times = {}
    if (sdir / "frames.csv").exists():
        with open(sdir / "frames.csv") as fh:
            for row in csv.DictReader(fh):
                times[f"{int(row['index']):06d}"] = float(row["t_monotonic"])
    labels = {}
    if (sdir / "labels").exists():
        for p in frames:
            lp = sdir / "labels" / f"{p.stem}.txt"
            if lp.exists():
                labels[p.stem] = yolo_labels.read(lp, 640, 480)
    dists = json.loads((sdir / "distances.json").read_text()) if (sdir / "distances.json").exists() else {}
    return meta, frames, times, labels, dists


def run_detector(det: NcnnDetector, frames, floor_conf: float):
    """Raw detections per frame at a low floor threshold (thresholds applied later, so sweeps are cheap)."""
    out = []
    for p in frames:
        rgb = cv2.cvtColor(cv2.imread(str(p)), cv2.COLOR_BGR2RGB)
        out.append(det.detect(rgb, floor_conf))
    return out


def score_session(meta, frames, times, labels, dists, dets_per_frame, cand, conf, crop, gd=None):
    y0, y1 = crop
    scale = min(480 / 640, 224 / (y1 - y0))
    conf_obj = Confirmer(cand, conf)
    res = {"domain": meta["domain"], "frames": len(frames), "gt_boxes": 0, "gt_matched": 0,
           "confirm_events": 0, "candidate_frames": 0, "events": [], "dist_err": []}
    labelled_frames = []
    res["true_confirm"], res["false_confirm"] = 0, 0
    true_event_frames, event_dist = [], {}
    for i, (p, dets) in enumerate(zip(frames, dets_per_frame)):
        dets = [d for d in dets if d.conf >= cand]
        fr = conf_obj.update(dets)
        res["candidate_frames"] += int(bool(fr.candidates))
        gt_all = labels.get(p.stem) or []
        # visible part of each labelled pothole inside the kept rows, nearest (lowest) first
        visible = sorted(((b[0], max(b[1], y0), b[2], min(b[3], y1)) for b in gt_all if min(b[3], y1) > max(b[1], y0)),
                         key=lambda b: -b[3])
        for t in fr.newly_confirmed:
            res["confirm_events"] += 1
            k = next((j for j, vb in enumerate(visible) if iou(t.box, vb) >= 0.2), None)
            if k is None:
                res["false_confirm"] += 1          # confirmed something that is not a labelled pothole
                continue
            res["true_confirm"] += 1
            true_event_frames.append(i)
            if p.stem in dists:                   # nearest visible pothole <-> smallest true distance
                ds = sorted(v for v in dists[p.stem].values() if v > 0)
                if k < len(ds):
                    event_dist[i] = ds[k]
        if not gt_all:
            continue
        # an approach lasts while any part of a pothole is inside the kept rows: the robot may
        # legitimately confirm a pothole that is still small or cut by the far crop line
        if visible:
            labelled_frames.append(i)
        # frame recall: ground truth fully inside the crop and big enough for the 12 px rule
        gt = [b for b in gt_all if b[1] >= y0 and b[3] <= y1 and min(b[2] - b[0], b[3] - b[1]) * scale >= MIN_PX]
        strong = [d for d in dets if d.conf >= conf]
        for b in gt:
            res["gt_boxes"] += 1
            if any(iou(b, d.box) >= MATCH_IOU for d in strong):
                res["gt_matched"] += 1
        if gd is not None and p.stem in dists:
            for d in strong:
                est = gd(d.bottom)
                if est is None:
                    continue
                truth = min(dists[p.stem].values(), key=lambda v: abs(v - est))
                res["dist_err"].append(est - truth)
    # approaches: runs of labelled frames with gaps <= 5
    runs, cur = [], []
    for i in labelled_frames:
        if cur and i - cur[-1] > 5:
            runs.append(cur)
            cur = []
        cur.append(i)
    if cur:
        runs.append(cur)
    hits, hit_dist = 0, []
    for r in runs:
        fired = [e for e in true_event_frames if r[0] <= e <= r[-1]]
        if fired:
            hits += 1
            if fired[0] in event_dist:
                hit_dist.append(event_dist[fired[0]])
    res["approaches"], res["approach_hits"], res["confirm_dist_m"] = len(runs), hits, hit_dist
    t = [times.get(p.stem) for p in frames]
    if all(v is not None for v in t) and len(t) > 1:
        res["minutes"] = (t[-1] - t[0]) / 60
    else:
        res["minutes"] = len(frames) / 6 / 60
    del res["events"]
    return res


def aggregate(per_session: list[dict]) -> dict:
    by = defaultdict(lambda: defaultdict(float))
    dist_err, confirm_d = [], []
    for r in per_session:
        a = by[r["domain"]]
        for k in ("frames", "gt_boxes", "gt_matched", "confirm_events", "candidate_frames", "approaches",
                  "approach_hits", "minutes", "false_confirm"):
            a[k] += r[k]
        dist_err += r["dist_err"]
        confirm_d += r["confirm_dist_m"]
    out = {}
    for d, a in by.items():
        o = {"sessions": sum(1 for r in per_session if r["domain"] == d), "frames": int(a["frames"])}
        if a["gt_boxes"]:
            o["frame_recall"] = round(a["gt_matched"] / a["gt_boxes"], 3)
        if a["approaches"]:
            o["approach_recall"] = round(a["approach_hits"] / a["approaches"], 3)
            o["approaches"] = int(a["approaches"])
        # false confirmations (a confirmed object that is not a labelled pothole); on empty sessions
        # every confirmation is false
        o["false_alarms_per_min"] = round(a["false_confirm"] / max(a["minutes"], 1e-9), 3)
        if d == "empty":
            o["candidate_frames_per_min"] = round(a["candidate_frames"] / max(a["minutes"], 1e-9), 2)
        out[d] = o
    if dist_err:
        e = np.abs(dist_err)
        out["distance_error_m"] = {"n": len(e), "median_abs": round(float(np.median(e)), 4),
                                   "p90_abs": round(float(np.percentile(e, 90)), 4)}
    if confirm_d:
        out["confirm_distance_m"] = {"median": round(float(np.median(confirm_d)), 3),
                                     "min": round(float(np.min(confirm_d)), 3)}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", required=True)
    ap.add_argument("--param", required=True)
    ap.add_argument("--bin", required=True)
    ap.add_argument("--crop", nargs=2, type=int, required=True)
    ap.add_argument("--candidate", type=float, default=0.3)
    ap.add_argument("--confirm", type=float, default=0.5)
    ap.add_argument("--clahe", action="store_true")
    ap.add_argument("--calib", default=None, help="marks.json for ground distance")
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    det = NcnnDetector(a.param, a.bin, (224, 480), 1, 4, a.crop[0], a.crop[1], a.clahe)
    det.load()
    gd = None
    if a.calib:
        from robot.ground_distance import GroundDistance
        gd = GroundDistance(json.loads(Path(a.calib).read_text())["marks"])
    sessions = sorted(p for p in Path(a.sessions).iterdir() if (p / "meta.json").exists())
    cache = []
    for s in sessions:
        meta, frames, times, labels, dists = load_session(s)
        dets = run_detector(det, frames, 0.05)
        cache.append((s.name, meta, frames, times, labels, dists, dets))
        print(f"{s.name}: {len(frames)} frames", flush=True)

    grid = [(a.candidate, a.confirm)]
    if a.sweep:
        grid = [(c, k) for c in (0.15, 0.2, 0.25, 0.3, 0.4) for k in (0.3, 0.4, 0.5, 0.6, 0.7) if c <= k]
    results = []
    for cand, conf in grid:
        per = [dict(name=n, **score_session(m, f, t, l, d, dt, cand, conf, a.crop, gd))
               for n, m, f, t, l, d, dt in cache]
        agg = aggregate(per)
        results.append({"candidate": cand, "confirm": conf, "summary": agg,
                        "sessions": per if not a.sweep else None})
        print(json.dumps({"candidate": cand, "confirm": conf, **agg}), flush=True)
    if a.out:
        Path(a.out).write_text(json.dumps(results, indent=2, default=float))


if __name__ == "__main__":
    main()
