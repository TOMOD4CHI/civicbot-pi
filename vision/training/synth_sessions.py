"""
Synthetic *sessions* (proxy for Gate A): the camera drives forward over a
synthetic floor, frames are saved exactly like training/collect.py does
(full 640x480 frames, frames.csv, meta.json) plus full-frame YOLO labels and
the true distance of each pothole's near edge (distances.json).

    python -m training.synth_sessions --out <DATA>/proxy_sessions --mock 6 --empty 3 [--seed 900000]

These are PROXY data: they test the replay pipeline end to end, they do not
measure the real accuracy.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import cv2
import numpy as np

from . import synth
from .synth import FLOOR_X, FRAME_H, FRAME_W, TEX_RES, blob_polygon, camera_effects, draw_distractor, \
    draw_pothole, floor_maps, floor_texture, lighting, to_tex

TRACK_LEN = 6.0      # metres of floor generated along the drive


def render_session(seed: int, domain: str, out: Path, fps: float = 6.0, speed: float = 0.2):
    rng = np.random.default_rng(seed)
    cam = synth.sample_camera(rng)
    cam.update(roll=0.0, yaw=0.0, tilt=float(rng.uniform(12, 18)))      # fixed mount, like the robot
    X, Y, f = floor_maps(cam)
    th, tw = int(TRACK_LEN / TEX_RES), int((FLOOR_X[1] - FLOOR_X[0]) / TEX_RES)
    kind = str(rng.choice(synth.FLOORS))
    tex = floor_texture(rng, kind, th, tw).astype(np.float32)
    for _ in range(int(rng.integers(4, 10))):
        draw_distractor(rng, tex, str(rng.choice(["stain", "tape", "cable", "dark_patch", "seam"])),
                        ((-0.5, 0.5), (0.3, TRACK_LEN - 0.5)))
    ids = np.zeros((th, tw), np.uint8)
    potholes = []
    if domain == "mock":
        for i, y in enumerate(np.arange(1.6, TRACK_LEN - 0.6, rng.uniform(1.4, 2.0)), start=1):
            L, W = float(np.clip(rng.normal(0.25, 0.04), 0.15, 0.35)), float(np.clip(rng.normal(0.2, 0.03), 0.12, 0.3))
            p = {"id": i, "cx": float(rng.uniform(-0.15, 0.15)), "cy": float(y), "L": L, "W": W}
            poly = to_tex(blob_polygon(rng, p["cx"], p["cy"], L, W, float(rng.uniform(0, math.pi)), 0.3))
            draw_pothole(rng, tex, ids, poly, i, "mock")
            potholes.append(p)
    tex = lighting(rng, tex)
    focus = float(rng.uniform(0.4, 0.6))

    name = f"proxy_{seed}_{domain}_{kind}_normal"
    sdir = out / name
    (sdir / "frames").mkdir(parents=True, exist_ok=True)
    (sdir / "labels").mkdir(exist_ok=True)
    n_frames = int((TRACK_LEN - 1.2) / speed * fps)
    rows, distances = [], {}
    eff_rng = np.random.default_rng(seed + 7)
    for k in range(n_frames):
        y_cam = k * speed / fps                          # camera position along the track
        mapx = ((X - FLOOR_X[0]) / TEX_RES).astype(np.float32)
        mapy = ((Y + y_cam) / TEX_RES).astype(np.float32)
        valid = np.isfinite(mapx)
        mapx[~valid], mapy[~valid] = -1, -1
        frame = cv2.remap(tex, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        frame[~valid] = 0.6
        # per-frame effects with a session-constant look (fixed exposure / white balance)
        frame = camera_effects(np.random.default_rng(seed), frame, Y, focus)
        frame = np.clip(frame + eff_rng.standard_normal(frame.shape).astype(np.float32) * 0.01, 0, 1)
        idm = cv2.remap(ids, mapx, mapy, cv2.INTER_NEAREST, borderValue=0)
        labels, dist = [], {}
        for p in potholes:
            ys, xs = np.nonzero(idm == p["id"])
            if len(xs) < 20:
                continue
            x1, y1, x2, y2 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
            labels.append(f"0 {(x1 + x2) / 2 / FRAME_W:.6f} {(y1 + y2) / 2 / FRAME_H:.6f} "
                          f"{(x2 - x1) / FRAME_W:.6f} {(y2 - y1) / FRAME_H:.6f}")
            dist[str(p["id"])] = round(p["cy"] - p["L"] / 2 - y_cam, 4)
        cv2.imwrite(str(sdir / "frames" / f"{k:06d}.jpg"),
                    cv2.cvtColor((frame * 255).astype(np.uint8), cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 92])
        (sdir / "labels" / f"{k:06d}.txt").write_text("\n".join(labels))
        if dist:
            distances[f"{k:06d}"] = dist
        rows.append(f"{k},{k / fps:.4f},,,")
    (sdir / "frames.csv").write_text("index,t_monotonic,sensor_ts_ns,exposure_us,analogue_gain\n" + "\n".join(rows))
    (sdir / "distances.json").write_text(json.dumps(distances))
    meta = {"domain": domain, "lighting": "normal", "floor": kind if kind in ("tile", "concrete", "wood", "carpet", "vinyl") else "other",
            "notes": "SYNTHETIC proxy session", "proxy": True, "frames": n_frames, "frame_size": [640, 480],
            "cropped": False, "camera": cam, "speed_mps": speed, "fps": fps, "n_potholes": len(potholes)}
    (sdir / "meta.json").write_text(json.dumps(meta, indent=2))
    return name, cam


def main() -> None:
    from .paths import DATA

    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(DATA / "proxy_sessions"))
    ap.add_argument("--mock", type=int, default=6)
    ap.add_argument("--empty", type=int, default=3)
    ap.add_argument("--seed", type=int, default=900000)   # far from the training seeds (0..19999)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    k = a.seed
    for domain, n in (("mock", a.mock), ("empty", a.empty)):
        for _ in range(n):
            name, cam = render_session(k, domain, out)
            print(name, {kk: round(v, 2) for kk, v in cam.items()}, flush=True)
            k += 1


if __name__ == "__main__":
    main()
