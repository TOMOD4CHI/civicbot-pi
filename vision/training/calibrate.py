"""
Calibration from tape marks: fit tilt + vertical FOV, derive crop rows and the
distance table for vision_config.py.

    python -m training.calibrate marks.json [--chassis-row 452] [--length 0.15]

marks.json: {"height_m": 0.10, "marks": [[row, distance_m], ...]}
  row = full-frame (640x480) image row of the *near edge* of each tape mark,
  distance = measured on the floor from the point straight below the lens.
Prints the fitted camera, the residuals and the values to paste into
vision_config.py (TILT_DEG, VFOV_DEG, CROP_Y0, CROP_Y1, DISTANCE_CALIBRATION).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from robot.geometry import Camera, letterbox_scale  # noqa: E402

MIN_PX = 12


def fit(marks, h: float = 0.10, rows: int = 480):
    """Grid + refine search for (tilt, vfov) minimising row residuals."""
    def err(t, v):
        c = Camera(h, t, v, rows)
        return sum((c.row_of_distance(d) - r) ** 2 for r, d in marks)

    best = min(((err(t, v), t, v) for t in [x * 0.5 for x in range(0, 101)]
                for v in [30 + x * 0.5 for x in range(0, 81)]))
    _, t, v = best
    step = 0.25
    while step > 1e-4:
        cands = [(err(t + dt, v + dv), t + dt, v + dv) for dt in (-step, 0, step) for dv in (-step, 0, step)]
        e, nt, nv = min(cands)
        if (nt, nv) == (t, v):
            step /= 2
        t, v = nt, nv
    c = Camera(h, t, v, rows)
    res = [c.row_of_distance(d) - r for r, d in marks]
    return c, res


def suggest_crop(c: Camera, length: float, chassis_row: int | None, frame_w: int = 640):
    """Far crop row: just above the farthest distance where `length` still passes the 12 px rule."""
    y1 = c.rows if chassis_row is None else int(chassis_row)
    best = None
    for k in range(10, 400):
        dmax = k / 100
        y0 = max(0, math.floor(c.row_of_distance(dmax + length)))
        if y1 - y0 < 16:
            continue
        s = letterbox_scale(frame_w, y1 - y0)
        top, bottom = c.object_rows(dmax, length)
        if top >= y0 and bottom <= y1 and (bottom - top) * s >= MIN_PX:
            best = (y0, dmax)
    if best is None:
        raise ValueError("no crop passes the 12 px rule; check the marks")
    return best[0], y1, best[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("marks")
    ap.add_argument("--chassis-row", type=int, default=None, help="first frame row showing chassis/shadow")
    ap.add_argument("--length", type=float, default=0.15, help="smallest pothole length to detect [m]")
    a = ap.parse_args()
    spec = json.loads(Path(a.marks).read_text())
    marks = [(float(r), float(d)) for r, d in spec["marks"]]
    c, res = fit(marks, spec.get("height_m", 0.10))
    y0, y1, dmax = suggest_crop(c, a.length, a.chassis_row)
    rms = math.sqrt(sum(r * r for r in res) / len(res))
    print(f"fitted tilt = {c.tilt_deg:.2f} deg, VFOV = {c.vfov_deg:.2f} deg, RMS row error = {rms:.2f} px")
    for (r, d), e in zip(marks, res):
        print(f"  mark {d:.2f} m at row {r:.0f}: model row {r + e:.1f} (error {e:+.1f} px)")
    if rms > 3:
        print("WARNING: RMS > 3 px - check mark rows, the camera height, or lens distortion")
    print(f"crop rows {y0}-{y1}: a {a.length*100:.0f} cm pothole is >= {MIN_PX} model px up to {dmax:.2f} m")
    print("\nvision_config.py values:")
    print(json.dumps({"TILT_DEG": round(c.tilt_deg, 2), "VFOV_DEG": round(c.vfov_deg, 2),
                      "CROP_Y0": y0, "CROP_Y1": y1,
                      "DISTANCE_CALIBRATION": [[r, d] for r, d in sorted(marks, reverse=True)]}, indent=2))


if __name__ == "__main__":
    main()
