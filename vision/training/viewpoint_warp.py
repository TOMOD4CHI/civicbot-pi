"""
Source B: re-project public road images to the robot's 10 cm viewpoint.

Potholes lie on the ground plane, so a road image can be re-rendered for a
virtual camera with a ground-plane mapping. Perspective depends only on
ratios: a virtual camera at height 0.10*s looking at road potholes s times
larger than the mock produces the robot's image geometry. Road potholes are
typically 0.3-1 m across vs. the 0.20-0.25 m mock, so s in {2, 3, 4}
(assumption, swept; the box-size check below verifies the result).

    python -m training.viewpoint_warp --per-image 2 [--sources Czech India Japan United_States China_Drone]

For each target pixel: robot camera ray -> robot floor point (X, Y) -> true
ground point (s*X, s*Y) relative to the virtual camera -> source pixel:
  dashcam  row = r_h + f*H/Yg, col = cx + f*Xg/Yg   (camera level, horizon r_h)
  top-down col, row = rotate(Xg, Yg) / gsd
Source camera height H, horizon row r_h, FOV and ground sampling are unknown
for public images: per-dataset priors below (estimated from overlays and the
pothole-box distribution, see DECISIONS.md). A sample is dropped when the warp
is broken: > 3 % of the kept crop maps outside the source / onto the bonnet /
above the horizon, the pothole is upsampled more than 4x, or the projected box
is implausible.
"""
from __future__ import annotations

import argparse
import json
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from . import yolo_labels
from .synth import FRAME_H, FRAME_W, IN_H, IN_W, MIN_PX, camera_effects, floor_maps, row_of_distance, sample_camera

# kind, horizon (fraction of height), lowest usable row (bonnet), horizontal FOV, camera height [m]
PRIORS = {
    "Czech":           {"kind": "dashcam", "horizon": 0.60, "bottom": 0.86, "hfov": 70.0, "height": 1.30},
    "India":           {"kind": "dashcam", "horizon": 0.58, "bottom": 0.82, "hfov": 70.0, "height": 1.30},
    "Japan":           {"kind": "dashcam", "horizon": 0.50, "bottom": 0.98, "hfov": 70.0, "height": 1.30},
    "United_States":   {"kind": "dashcam", "horizon": 0.50, "bottom": 1.00, "hfov": 90.0, "height": 2.50},
    "Norway":          {"kind": "dashcam", "horizon": 0.50, "bottom": 1.00, "hfov": 90.0, "height": 1.60},
    "China_Drone":     {"kind": "topdown", "gsd": 0.03},
}
S_VALUES = (2.0, 3.0, 4.0)
MAX_INVALID = 0.03
MAX_UPSAMPLE = 4.0
MAX_UPSAMPLE_TOPDOWN = 6.0      # drone potholes are large blobs: blur hurts less than for dashcam texture


def edge_points(x1, y1, x2, y2, n=16):
    t = np.linspace(0, 1, n)
    return np.concatenate([np.stack([x1 + (x2 - x1) * t, np.full(n, y1)], 1),
                           np.stack([x1 + (x2 - x1) * t, np.full(n, y2)], 1),
                           np.stack([np.full(n, x1), y1 + (y2 - y1) * t], 1),
                           np.stack([np.full(n, x2), y1 + (y2 - y1) * t], 1)])


class SourceCam:
    """Source image <-> true ground coordinates (Xg lateral, Yg forward) [m]."""

    def __init__(self, prior: dict, w: int, h: int):
        self.p, self.w, self.h = prior, w, h
        if prior["kind"] == "dashcam":
            self.f = (w / 2) / math.tan(math.radians(prior["hfov"]) / 2)
            self.rh = prior["horizon"] * h
            self.bottom = prior["bottom"] * h
            self.H = prior["height"]

    def to_ground(self, pts):
        """source px [N,2] -> ground [N,2]; NaN above the horizon."""
        u, v = pts[:, 0], pts[:, 1]
        if self.p["kind"] == "topdown":
            g = self.p["gsd"]
            return np.stack([u * g, -v * g], 1)            # forward = up in the image
        dv = v - self.rh
        Y = np.where(dv > 0.5, self.f * self.H / np.maximum(dv, 1e-6), np.nan)
        return np.stack([(u - self.w / 2) * Y / self.f, Y], 1)

    def to_source(self, Xg, Yg):
        if self.p["kind"] == "topdown":
            g = self.p["gsd"]
            return Xg / g, -Yg / g
        with np.errstate(divide="ignore", invalid="ignore"):
            row = self.rh + self.f * self.H / Yg
            col = self.w / 2 + self.f * Xg / Yg
        bad = ~(Yg > 0) | (row >= self.bottom) | (row < self.rh + 1)
        row[bad], col[bad] = -1e6, -1e6
        return col, row


def warp_one(img, boxes, prior, s, rng, target_idx):
    """Returns (crop, labels, info) or (None, None, reason)."""
    h, w = img.shape[:2]
    src = SourceCam(prior, w, h)
    cam = sample_camera(rng)
    X, Y, f = floor_maps(cam)
    far = rng.uniform(0.8, 1.2)
    y0 = max(0, math.floor(row_of_distance(cam, f, far)))
    y1 = FRAME_H - int(rng.integers(0, 41))
    s_model = min(IN_W / FRAME_W, IN_H / (y1 - y0))

    # place the virtual camera so the chosen pothole appears at robot distance d_r, lateral offset x_r
    x1, by1, x2, by2 = boxes[target_idx]
    gp = src.to_ground(np.array([[(x1 + x2) / 2, by2]], np.float64))[0]   # bottom-centre on the ground
    if not np.all(np.isfinite(gp)):
        return None, None, "pothole above horizon"
    d_r, x_r = rng.uniform(0.18, 0.7), rng.uniform(-0.12, 0.12)
    heading = rng.uniform(0, 2 * math.pi) if prior["kind"] == "topdown" else rng.uniform(-0.08, 0.08)
    # ground = C + R(heading) . s*(Xr, Yr), with C chosen so the pothole sits at robot (x_r, d_r)
    ch, sh = math.cos(heading), math.sin(heading)
    C = gp - np.array([ch * s * x_r - sh * s * d_r, sh * s * x_r + ch * s * d_r])

    Xg = C[0] + ch * s * X - sh * s * Y
    Yg = C[1] + sh * s * X + ch * s * Y
    mapx, mapy = src.to_source(Xg.astype(np.float64), Yg.astype(np.float64))
    valid = np.isfinite(X) & (mapx >= 0) & (mapx < w - 1) & (mapy >= 0) & (mapy < h - 1)
    crop_valid = valid[y0:y1]
    if 1 - crop_valid.mean() > MAX_INVALID:
        return None, None, "crop outside source"

    # local magnification at the pothole: source px per target px (vertical)
    rr = int(np.clip(row_of_distance(cam, f, max(0.05, d_r)), y0 + 1, y1 - 2))
    col = FRAME_W // 2
    dm = abs(mapy[rr + 1, col] - mapy[rr - 1, col]) / 2
    max_up = MAX_UPSAMPLE_TOPDOWN if prior["kind"] == "topdown" else MAX_UPSAMPLE
    if not np.isfinite(dm) or dm < 1 / max_up:
        return None, None, "pothole too low-res in source"

    frame = cv2.remap(img, mapx.astype(np.float32), mapy.astype(np.float32), cv2.INTER_LINEAR,
                      borderMode=cv2.BORDER_REPLICATE)
    crop = frame[y0:y1]

    # labels: project every pothole box outline source -> ground -> robot image
    # robot image point for ground (gx, gy): invert robot_to_ground, then project with the camera
    labels = []
    for bi, (bx1, bby1, bx2, bby2) in enumerate(boxes):
        pts = edge_points(bx1, bby1, bx2, bby2)
        g = src.to_ground(pts)
        if not np.all(np.isfinite(g)):
            continue
        # ground -> robot floor coords: inverse of ground = C + R . s*(Xr, Yr)
        dx, dy = g[:, 0] - C[0], g[:, 1] - C[1]
        Xr = (ch * dx + sh * dy) / s
        Yr = (-sh * dx + ch * dy) / s
        uv = project_floor(cam, f, Xr, Yr)
        if uv is None:
            continue
        u, v = uv
        u1, u2, v1, v2 = u.min(), u.max(), v.min(), v.max()
        if v2 <= y0 or v1 >= y1 or u2 <= 0 or u1 >= FRAME_W:
            continue                                        # not in view
        if v1 < y0 or u1 < 0 or u2 > FRAME_W:               # cut by the crop: unlabeled-pothole risk
            if (min(u2, FRAME_W) - max(u1, 0)) * s_model >= MIN_PX and (min(v2, y1) - max(v1, y0)) * s_model >= MIN_PX:
                return None, None, "pothole cut by crop edge"
            continue
        v2c = min(v2, y1)
        bw, bh = (u2 - u1) * s_model, (v2c - v1) * s_model
        if min(bw, bh) < MIN_PX:
            continue
        labels.append({"xyxy": [float(u1), float(v1 - y0), float(u2), float(v2c - y0)],
                       "true_size_m": [float((bx2 - bx1)), float(bby2 - bby1)]})
    if not labels:
        return None, None, "no pothole survives"
    for lab in labels:
        x1_, y1_, x2_, y2_ = lab["xyxy"]
        ar = (x2_ - x1_) / max(1e-6, y2_ - y1_)
        if not 0.2 <= ar <= 12:
            return None, None, "implausible box"
    info = {"camera": cam, "crop": [y0, y1], "s": s, "d_r": d_r, "heading": heading}
    return crop, labels, info


def project_floor(cam, f, Xr, Yr):
    """Robot floor point (metres) -> frame pixel (u, v), same model as synth.floor_maps."""
    h = cam["h"]
    pw = np.stack([Xr, np.full_like(Xr, h), Yr], 1)   # world: x right, y down (camera at -h), z forward
    r = math.radians(cam["roll"]); t = math.radians(cam["tilt"]); y = math.radians(cam["yaw"])
    Rr = np.array([[math.cos(r), -math.sin(r), 0], [math.sin(r), math.cos(r), 0], [0, 0, 1]])
    Rt = np.array([[1, 0, 0], [0, math.cos(t), math.sin(t)], [0, -math.sin(t), math.cos(t)]])
    Ry = np.array([[math.cos(y), 0, math.sin(y)], [0, 1, 0], [-math.sin(y), 0, math.cos(y)]])
    M = Ry @ Rt @ Rr                                    # camera -> world (as in floor_maps)
    pc = pw @ M                                           # world -> camera (M orthonormal: inverse = M^T)
    if np.any(pc[:, 2] <= 1e-6):
        return None
    u = FRAME_W / 2 + f * pc[:, 0] / pc[:, 2]
    v = FRAME_H / 2 + f * pc[:, 1] / pc[:, 2]
    return u, v


def process(args):
    path, anno_path, source, per_image, seed, out = args
    rng = np.random.default_rng(seed)
    img = cv2.imread(path)
    if img is None:
        return [], {"unreadable": 1}
    anno = json.loads(Path(anno_path).read_text())
    boxes = [(o["xmin"], o["ymin"], o["xmax"], o["ymax"]) for o in anno["objects"] if o["name"] == "D40"]
    if not boxes:
        return [], {"no_pothole": 1}
    metas, reasons = [], {}
    tries = 0
    while len(metas) < per_image and tries < per_image * 6:
        tries += 1
        s = float(rng.choice(S_VALUES))
        crop, labels, info = warp_one(img, boxes, PRIORS[source], s, rng, int(rng.integers(len(boxes))))
        if crop is None:
            reasons[info] = reasons.get(info, 0) + 1
            continue
        rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB).astype(np.float32) / 255
        # sensor-side effects only (no extra defocus: the warp already blurs the source)
        rgb = np.clip(rgb * rng.uniform(0.8, 1.2) + rng.standard_normal(rgb.shape).astype(np.float32) * 0.01, 0, 1)
        stem = f"warp_{source}_{Path(path).stem}_{len(metas)}"
        cv2.imwrite(str(Path(out) / "images" / f"{stem}.jpg"), cv2.cvtColor((rgb * 255).astype(np.uint8), cv2.COLOR_RGB2BGR),
                    [cv2.IMWRITE_JPEG_QUALITY, 92])
        hh, ww = crop.shape[:2]
        yolo_labels.write(Path(out) / "labels" / f"{stem}.txt", [lab["xyxy"] for lab in labels], ww, hh)
        metas.append({"file": stem, "source": source, "src_image": Path(path).stem, **info,
                      "boxes": [lab["xyxy"] for lab in labels]})
    return metas, reasons


def main() -> None:
    from .paths import INTERIM, RAW

    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", nargs="*", default=list(PRIORS))
    ap.add_argument("--per-image", type=int, default=2)
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--out", default=str(INTERIM / "warp"))
    a = ap.parse_args()
    out = Path(a.out)
    (out / "images").mkdir(parents=True, exist_ok=True)
    (out / "labels").mkdir(parents=True, exist_ok=True)
    jobs = []
    for src in a.sources:
        d = RAW / "rdd2022" / src
        for i, p in enumerate(sorted((d / "images").glob("*.jpg"))):
            jobs.append((str(p), str(d / "xmls" / f"{p.stem}.json"), src, a.per_image, hash((src, i)) % 2**32, str(out)))
    totals, n = {}, 0
    with ProcessPoolExecutor(a.workers) as ex, open(out / "meta.jsonl", "w") as fh:
        for metas, reasons in ex.map(process, jobs, chunksize=8):
            for m in metas:
                fh.write(json.dumps(m) + "\n")
            n += len(metas)
            for k, v in reasons.items():
                totals[k] = totals.get(k, 0) + v
    print(json.dumps({"source_images": len(jobs), "warped_samples": n, "rejected": totals}, indent=2))


if __name__ == "__main__":
    main()
