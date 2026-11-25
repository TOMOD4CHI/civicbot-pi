"""
Synthetic robot-eye images (source C): procedural floors + mock potholes +
hard negatives, rendered through the 10 cm pinhole camera.

    python -m training.synth --n 20000 --out <DATA>/interim/synth [--workers 12] [--seed 0]

Floors are generated procedurally (no external textures, no licence issue):
tile, concrete, wood, carpet, vinyl. Each image samples a camera (height
0.10 m +- 5 mm, tilt 8-32 deg, VFOV 40-50 deg, roll +-2 deg) because the real
calibration is not known yet; the crop keeps rows from the far limit
(0.8-1.2 m) down to a random chassis cut-off, like the runtime crop.
Labels come from projecting each pothole's mask with the same camera, so they
are exact; potholes smaller than MIN_PX in the model input are not drawn at
all (so no unlabeled tiny pothole ends up as a "negative").

Output per image: images/<id>.jpg, labels/<id>.txt (YOLO), and meta.jsonl
with camera, crop, floor type, distractors and per-box distances.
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

FRAME_W, FRAME_H = 640, 480
IN_W, IN_H = 480, 224
MIN_PX = 12
TEX_RES = 0.002                   # m per texture pixel (2 mm)
FLOOR_X = (-1.2, 1.2)             # lateral extent [m]
FLOOR_Y = (0.0, 2.6)              # forward extent [m] (beyond: fades into the far floor colour)
FLOORS = ("tile", "concrete", "wood", "carpet", "vinyl")


# ------------------------------------------------------------------ noise helpers
def fractal(rng, h, w, octaves=5, base=4, persistence=0.55):
    out = np.zeros((h, w), np.float32)
    amp, total = 1.0, 0.0
    for o in range(octaves):
        gh, gw = max(2, h // (base * 2 ** (octaves - o - 1))), max(2, w // (base * 2 ** (octaves - o - 1)))
        g = rng.standard_normal((gh, gw)).astype(np.float32)
        out += amp * cv2.resize(g, (w, h), interpolation=cv2.INTER_CUBIC)
        total += amp
        amp *= persistence
    out /= total
    return (out - out.mean()) / (out.std() + 1e-6)


def rand_color(rng, lo, hi, sat=0.12):
    """Mostly neutral colour: a grey level in [lo, hi] with a mild per-channel tint."""
    g = rng.uniform(lo, hi)
    return np.clip(g * (1 + rng.uniform(-sat, sat, 3)), 0, 1).astype(np.float32)


def tint(rng, base, jitter=0.08):
    return np.clip(base * (1 + rng.uniform(-jitter, jitter, 3)), 0, 1)


# ------------------------------------------------------------------ floors (top-down, RGB float 0..1)
def floor_texture(rng, kind, h, w):
    if kind == "tile":
        size = rng.uniform(0.2, 0.6) / TEX_RES
        grout = max(1, int(rng.uniform(0.002, 0.008) / TEX_RES))
        base = rand_color(rng, 0.35, 0.95)
        img = np.ones((h, w, 3), np.float32) * base
        ys, xs = np.mgrid[0:h, 0:w]
        ox, oy = rng.uniform(0, size, 2)
        ti, tj = ((ys + oy) // size).astype(int), ((xs + ox) // size).astype(int)
        var = rng.uniform(0.0, 0.08)
        tile_shift = np.sin(ti * 12.9898 + tj * 78.233) * 43758.5453 % 1
        img *= (1 + var * (tile_shift - 0.5))[..., None]
        img *= (1 + 0.05 * fractal(rng, h, w, 4, 8))[..., None]
        g = (((ys + oy) % size) < grout) | (((xs + ox) % size) < grout)
        img[g] = tint(rng, base * rng.uniform(0.5, 0.9))
        return img
    if kind == "concrete":
        base = rand_color(rng, 0.4, 0.75)
        base = base.mean() * np.ones(3) * (1 + rng.uniform(-0.05, 0.05, 3))
        n = 0.10 * fractal(rng, h, w, 6, 4) + 0.04 * rng.standard_normal((h, w)).astype(np.float32)
        img = np.ones((h, w, 3), np.float32) * base * (1 + n)[..., None]
        speck = rng.random((h, w)) < 0.004
        img[speck] *= rng.uniform(0.6, 1.3)
        return img
    if kind == "wood":
        plank = rng.uniform(0.08, 0.22) / TEX_RES
        base = rand_color(rng, 0.25, 0.7) * np.array([1.0, 0.75, 0.5], np.float32)
        ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
        angle = rng.choice([0, math.pi / 2]) + rng.uniform(-0.05, 0.05)
        u = xs * math.cos(angle) + ys * math.sin(angle)
        v = -xs * math.sin(angle) + ys * math.cos(angle)
        pid = (u // plank).astype(int)
        grain = np.sin((v / rng.uniform(8, 25)) + 3 * fractal(rng, h, w, 4, 8)) * 0.06
        pshade = (np.sin(pid * 91.7) * 43758.5 % 1 - 0.5) * 0.25
        img = np.ones((h, w, 3), np.float32) * base * (1 + grain + pshade)[..., None]
        seam = (u % plank) < max(1, int(0.002 / TEX_RES))
        img[seam] *= 0.55
        return img
    if kind == "carpet":
        base = rand_color(rng, 0.15, 0.7)
        n = 0.08 * rng.standard_normal((h, w)).astype(np.float32) + 0.06 * fractal(rng, h, w, 3, 16)
        img = np.ones((h, w, 3), np.float32) * base * (1 + n)[..., None]
        if rng.random() < 0.4:   # simple woven / printed pattern
            ys, xs = np.mgrid[0:h, 0:w]
            p = rng.uniform(0.03, 0.15) / TEX_RES
            pat = ((ys // p + xs // p) % 2).astype(np.float32)
            img *= (1 - rng.uniform(0.05, 0.25) * pat)[..., None]
        return img
    # vinyl / linoleum: smooth, low-contrast mottling, sometimes a printed tile pattern
    base = rand_color(rng, 0.45, 0.95)
    img = np.ones((h, w, 3), np.float32) * base * (1 + 0.04 * fractal(rng, h, w, 5, 4))[..., None]
    if rng.random() < 0.5:
        return floor_texture(rng, "tile", h, w) * 0.3 + img * 0.7
    return img


# ------------------------------------------------------------------ shapes on the floor
def blob_polygon(rng, cx, cy, length, width, angle, irregularity=0.25, n=64):
    """Smooth irregular blob: an ellipse with low harmonics (k = 2..5) on the radius."""
    t = np.linspace(0, 2 * math.pi, n, endpoint=False)
    r = np.ones(n)
    for k in range(2, 6):
        r += irregularity / k * rng.uniform(0.3, 1.0) * np.cos(k * t + rng.uniform(0, 2 * math.pi))
    r = np.clip(r, 0.55, 1.45)
    x = 0.5 * width * r * np.cos(t)
    y = 0.5 * length * r * np.sin(t)
    ca, sa = math.cos(angle), math.sin(angle)
    return np.stack([cx + x * ca - y * sa, cy + x * sa + y * ca], 1)


def to_tex(pts_m):
    """floor metres -> texture pixel coords."""
    return np.stack([(pts_m[:, 0] - FLOOR_X[0]) / TEX_RES, (pts_m[:, 1] - FLOOR_Y[0]) / TEX_RES], 1)


def draw_pothole(rng, tex, mask, poly_px, pid, style):
    h, w = mask.shape
    m = np.zeros((h, w), np.uint8)
    cv2.fillPoly(m, [poly_px.astype(np.int32)], 255)
    soft = cv2.GaussianBlur(m.astype(np.float32) / 255, (0, 0), rng.uniform(1.0, 3.0))
    if style == "mock":   # matte dark card/paint/foam: flat, slight texture
        col = rand_color(rng, 0.03, 0.22) * np.array([1, rng.uniform(0.9, 1.05), rng.uniform(0.85, 1.05)])
        fill = np.ones_like(tex) * col * (1 + 0.06 * fractal(rng, h, w, 3, 8))[..., None]
    else:                 # real-like: darker centre, rough texture, lighter worn rim
        col = rand_color(rng, 0.08, 0.3) * np.array([1, 0.95, 0.85])
        dist = cv2.distanceTransform(m, cv2.DIST_L2, 5)
        depth = np.clip(dist / (dist.max() + 1e-6), 0, 1)
        fill = np.ones_like(tex) * col * (1 - 0.5 * depth + 0.15 * fractal(rng, h, w, 5, 4))[..., None]
        rim = cv2.dilate(m, np.ones((9, 9), np.uint8)) - m
        rim_soft = cv2.GaussianBlur(rim.astype(np.float32) / 255, (0, 0), 2.0)[..., None]
        tex[:] = tex * (1 + 0.25 * rim_soft)
    a = soft[..., None]
    tex[:] = tex * (1 - a) + fill * a
    mask[m > 0] = pid


def draw_distractor(rng, tex, kind, region):
    h, w = tex.shape[:2]
    (x0, x1), (y0, y1) = region
    cx, cy = rng.uniform(x0, x1), rng.uniform(y0, y1)
    if kind == "stain":         # low-contrast, translucent, darker or lighter
        poly = to_tex(blob_polygon(rng, cx, cy, rng.uniform(0.05, 0.4), rng.uniform(0.05, 0.4),
                                   rng.uniform(0, math.pi), 0.5))
        m = np.zeros((h, w), np.float32)
        cv2.fillPoly(m, [poly.astype(np.int32)], 1.0)
        m = cv2.GaussianBlur(m, (0, 0), rng.uniform(3, 12))[..., None]
        tex[:] = tex * (1 - m * rng.uniform(-0.25, 0.35))
    elif kind == "tape":        # dark or coloured tape strips (the demo track is taped!)
        L, W = rng.uniform(0.3, 2.0), rng.choice([0.019, 0.025, 0.048, 0.05])
        ang = rng.uniform(0, math.pi)
        p = np.array([[-W / 2, -L / 2], [W / 2, -L / 2], [W / 2, L / 2], [-W / 2, L / 2]])
        ca, sa = math.cos(ang), math.sin(ang)
        p = np.stack([cx + p[:, 0] * ca - p[:, 1] * sa, cy + p[:, 0] * sa + p[:, 1] * ca], 1)
        col = rand_color(rng, 0.02, 0.25) if rng.random() < 0.6 else rand_color(rng, 0.2, 1.0)
        cv2.fillPoly(tex, [to_tex(p).astype(np.int32)], tuple(float(c) for c in col))
    elif kind == "cable":
        n = 6
        pts = np.cumsum(rng.uniform(-0.25, 0.25, (n, 2)), 0) + [cx, cy]
        t = np.linspace(0, 1, 60)
        curve = np.stack([np.interp(t, np.linspace(0, 1, n), pts[:, i]) for i in (0, 1)], 1)
        cv2.polylines(tex, [to_tex(curve).astype(np.int32)], False,
                      tuple(float(c) for c in rand_color(rng, 0.02, 0.3)),
                      thickness=max(1, int(rng.uniform(0.004, 0.012) / TEX_RES)), lineType=cv2.LINE_AA)
    elif kind == "dark_patch":  # rug, mat, drain cover, dark tile: dark but regular/large
        L, W = rng.uniform(0.15, 0.8), rng.uniform(0.15, 0.8)
        p = np.array([[-W / 2, -L / 2], [W / 2, -L / 2], [W / 2, L / 2], [-W / 2, L / 2]])
        ang = rng.uniform(0, math.pi)
        ca, sa = math.cos(ang), math.sin(ang)
        p = np.stack([cx + p[:, 0] * ca - p[:, 1] * sa, cy + p[:, 0] * sa + p[:, 1] * ca], 1)
        col = rand_color(rng, 0.05, 0.35)
        cv2.fillPoly(tex, [to_tex(p).astype(np.int32)], tuple(float(c) for c in col))
        if rng.random() < 0.5:
            tex[:] = tex  # flat
    elif kind == "seam":
        ang = rng.uniform(0, math.pi)
        L = 3.0
        p0 = (cx - L * math.cos(ang), cy - L * math.sin(ang))
        p1 = (cx + L * math.cos(ang), cy + L * math.sin(ang))
        a, b = to_tex(np.array([p0, p1]))
        cv2.line(tex, tuple(a.astype(int)), tuple(b.astype(int)),
                 tuple(float(c) for c in rand_color(rng, 0.1, 0.5)), max(1, int(0.003 / TEX_RES)))


# ------------------------------------------------------------------ camera
def sample_camera(rng):
    vfov = rng.uniform(40, 50)
    return {"h": 0.10 + rng.uniform(-0.005, 0.005), "tilt": rng.uniform(8, 32), "vfov": vfov,
            "roll": rng.uniform(-2, 2), "yaw": rng.uniform(-4, 4)}


def floor_maps(cam):
    """For each frame pixel: floor (X, Y) in metres, or NaN above the horizon."""
    f = (FRAME_H / 2) / math.tan(math.radians(cam["vfov"]) / 2)
    cx, cy = FRAME_W / 2, FRAME_H / 2
    u, v = np.meshgrid(np.arange(FRAME_W) + 0.5, np.arange(FRAME_H) + 0.5)
    # camera rays (x right, y down, z forward)
    d = np.stack([(u - cx) / f, (v - cy) / f, np.ones_like(u)], -1)
    r = math.radians(cam["roll"])
    Rr = np.array([[math.cos(r), -math.sin(r), 0], [math.sin(r), math.cos(r), 0], [0, 0, 1]])
    t = math.radians(cam["tilt"])
    # camera->world pitch: the optical axis (0,0,1) maps to (0, sin t, cos t), i.e. t below the horizon
    Rt = np.array([[1, 0, 0], [0, math.cos(t), math.sin(t)], [0, -math.sin(t), math.cos(t)]])
    y = math.radians(cam["yaw"])
    Ry = np.array([[math.cos(y), 0, math.sin(y)], [0, 1, 0], [-math.sin(y), 0, math.cos(y)]])
    dw = d @ (Ry @ Rt @ Rr).T     # world: x right, y down, z forward; camera at (0, -h, 0)
    down = dw[..., 1]
    s = np.where(down > 1e-6, cam["h"] / np.maximum(down, 1e-6), np.nan)
    X, Y = dw[..., 0] * s, dw[..., 2] * s
    return X.astype(np.float32), Y.astype(np.float32), f


def row_of_distance(cam, f, d):
    alpha = math.atan(cam["h"] / d)
    return FRAME_H / 2 + f * math.tan(alpha - math.radians(cam["tilt"]))


# ------------------------------------------------------------------ image effects
def camera_effects(rng, img, Y, focus_m):
    # depth-dependent defocus around the focus distance + a global blur
    depth = np.nan_to_num(Y, nan=5.0)
    dio = np.abs(1 / np.clip(depth, 0.05, 50) - 1 / focus_m)        # dioptre error
    k = rng.uniform(0.3, 1.2)
    sig_map = np.clip(k * dio, 0, 4)
    out = img.copy()
    for s_lo, s_hi in ((0.5, 1.5), (1.5, 2.5), (2.5, 4.1)):
        sel = (sig_map >= s_lo) & (sig_map < s_hi)
        if sel.any():
            out[sel] = cv2.GaussianBlur(img, (0, 0), (s_lo + s_hi) / 2)[sel]
    img = out
    if rng.random() < 0.3:   # vertical motion blur (robot moving / vibration)
        n = int(rng.integers(3, 7))
        ker = np.zeros((n, n), np.float32)
        ker[:, n // 2] = 1 / n
        img = cv2.filter2D(img, -1, ker)
    # exposure, gamma, white balance, vignetting
    img = img * rng.uniform(0.55, 1.35)
    img = img * rand_color(rng, 0.9, 1.1)
    yy, xx = np.mgrid[0:FRAME_H, 0:FRAME_W].astype(np.float32)
    rr = ((xx - FRAME_W / 2) ** 2 + (yy - FRAME_H / 2) ** 2) / (FRAME_W / 2) ** 2
    img = img * (1 - rng.uniform(0, 0.35) * rr)[..., None]
    img = np.clip(img, 0, 1) ** rng.uniform(0.8, 1.25)
    # sensor noise (shot + read), more in dark images
    gain = rng.uniform(0.001, 0.015)
    img = img + rng.standard_normal(img.shape).astype(np.float32) * np.sqrt(gain * img + gain ** 2)
    return np.clip(img, 0, 1)


def lighting(rng, tex):
    h, w = tex.shape[:2]
    gx, gy = rng.uniform(-0.3, 0.3, 2)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    shade = 1 + gx * (xx / w - 0.5) + gy * (yy / h - 0.5)
    tex *= shade[..., None]
    for _ in range(int(rng.integers(0, 3))):     # soft cast shadows (furniture, people, robot)
        poly = to_tex(blob_polygon(rng, rng.uniform(-0.8, 0.8), rng.uniform(0.1, 1.5),
                                   rng.uniform(0.3, 1.2), rng.uniform(0.3, 1.2), rng.uniform(0, 3), 0.4))
        m = np.zeros((h, w), np.float32)
        cv2.fillPoly(m, [poly.astype(np.int32)], 1.0)
        m = cv2.GaussianBlur(m, (0, 0), rng.uniform(5, 30))[..., None]
        tex *= 1 - m * rng.uniform(0.15, 0.5)
    for _ in range(int(rng.integers(0, 2))):     # glare from ceiling lights (view-independent approx.)
        cx, cy = rng.uniform(0, w), rng.uniform(0, h * 0.7)
        rad = rng.uniform(40, 200)
        g = np.exp(-(((xx - cx) ** 2) / (2 * rad ** 2) + ((yy - cy) ** 2) / (2 * (rad * 2.5) ** 2)))
        tex += (g * rng.uniform(0.2, 0.8))[..., None]
    return tex


# ------------------------------------------------------------------ one sample
def render(seed: int, empty_frac=0.3):
    rng = np.random.default_rng(seed)
    cam = sample_camera(rng)
    X, Y, f = floor_maps(cam)
    far = rng.uniform(0.8, 1.2)
    y0 = int(max(0, math.floor(row_of_distance(cam, f, far)))) if math.radians(cam["tilt"]) > 0 else 0
    y1 = FRAME_H - int(rng.integers(0, 41))
    if y1 - y0 < 120:
        y0 = max(0, y1 - 120)

    th, tw = int((FLOOR_Y[1] - FLOOR_Y[0]) / TEX_RES), int((FLOOR_X[1] - FLOOR_X[0]) / TEX_RES)
    kind = str(rng.choice(FLOORS, p=[0.3, 0.2, 0.2, 0.15, 0.15]))
    tex = floor_texture(rng, kind, th, tw).astype(np.float32)
    ids = np.zeros((th, tw), np.uint8)

    distractors = []
    for _ in range(int(rng.integers(0, 5))):
        dk = str(rng.choice(["stain", "tape", "cable", "dark_patch", "seam"], p=[0.3, 0.3, 0.15, 0.1, 0.15]))
        draw_distractor(rng, tex, dk, ((-0.6, 0.6), (0.1, far + 0.3)))
        distractors.append(dk)

    potholes = []
    if rng.random() >= empty_frac:
        for _ in range(int(rng.choice([1, 1, 1, 2, 2, 3]))):
            style = "mock" if rng.random() < 0.75 else "real"
            if style == "mock":   # ~25 x 20 cm mock, +-20 %
                L, W = rng.normal(0.25, 0.04), rng.normal(0.20, 0.035)
            else:
                L, W = rng.uniform(0.12, 0.5), rng.uniform(0.1, 0.45)
            L, W = float(np.clip(L, 0.12, 0.5)), float(np.clip(W, 0.10, 0.45))
            for _try in range(10):     # keep potholes apart: overlapping blobs make ambiguous boxes
                cy_ = rng.uniform(0.12, far)
                half_w = cy_ * math.tan(math.radians(cam["vfov"] * 4 / 3) / 2)
                cx_ = rng.uniform(-half_w, half_w)
                if all(math.hypot(cx_ - q["cx"], cy_ - q["cy"]) > (max(L, W) + max(q["L"], q["W"])) * 0.75
                       for q in potholes):
                    break
            else:
                continue
            potholes.append({"style": style, "L": L, "W": W, "cx": float(cx_), "cy": float(cy_),
                             "angle": float(rng.uniform(0, math.pi)),
                             "irr": float(rng.uniform(0.1, 0.45))})

    tex = lighting(rng, tex)
    # project each pothole's mask first, keep only those >= MIN_PX in the model input
    crop_h = y1 - y0
    s_model = min(IN_W / FRAME_W, IN_H / crop_h)
    mapx = ((X - FLOOR_X[0]) / TEX_RES).astype(np.float32)
    mapy = ((Y - FLOOR_Y[0]) / TEX_RES).astype(np.float32)
    valid = np.isfinite(mapx) & np.isfinite(mapy)
    mapx[~valid], mapy[~valid] = -1, -1
    kept, boxes = [], []
    for i, p in enumerate(potholes, start=1):
        poly = to_tex(blob_polygon(rng, p["cx"], p["cy"], p["L"], p["W"], p["angle"], p["irr"]))
        m = np.zeros((th, tw), np.uint8)
        cv2.fillPoly(m, [poly.astype(np.int32)], 255)
        pm = cv2.remap(m, mapx, mapy, cv2.INTER_NEAREST, borderValue=0)[y0:y1]
        ys, xs = np.nonzero(pm)
        if len(xs) == 0:
            continue
        bw, bh = (xs.max() - xs.min() + 1) * s_model, (ys.max() - ys.min() + 1) * s_model
        touches_top = ys.min() == 0
        if min(bw, bh) < MIN_PX or touches_top:   # too small, or cut by the far crop line: do not draw
            continue
        draw_pothole(rng, tex, ids, poly, i, p["style"])
        kept.append(p)
        boxes.append((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1, p))

    # background above the horizon / beyond the floor patch: wall-ish colour
    far_col = tex[-50:].reshape(-1, 3).mean(0)
    frame = cv2.remap(tex, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT,
                      borderValue=tuple(float(c) for c in far_col))
    wall = (~valid)
    if wall.any():
        wc = rand_color(rng, 0.2, 0.9)
        frame[wall] = wc * (1 + 0.05 * fractal(rng, FRAME_H, FRAME_W, 3, 8))[wall][..., None]
    frame = camera_effects(rng, frame, Y, focus_m=rng.uniform(0.3, 0.8))
    # robot chassis / own shadow at the bottom sometimes
    if rng.random() < 0.3:
        hh = int(rng.integers(5, 40))
        frame[FRAME_H - hh:] *= rng.uniform(0.3, 0.7)
    crop = (frame[y0:y1] * 255).astype(np.uint8)

    labels = []
    for (x1, yy1, x2, yy2, p) in boxes:
        labels.append({"xyxy": [int(x1), int(yy1), int(x2), int(yy2)], "dist": p["cy"] - p["L"] / 2,
                       "style": p["style"], "L": p["L"], "W": p["W"]})
    meta = {"seed": seed, "camera": cam, "crop": [y0, y1], "floor": kind, "distractors": distractors,
            "n_potholes": len(labels), "boxes": labels}
    return crop, labels, meta


def _init_worker():
    # one OpenCV thread per process: 12 processes x N OpenCV threads oversubscribe the CPU ~5x
    cv2.setNumThreads(1)


def write_sample(args):
    seed, out = args
    crop, labels, meta = render(seed)
    out = Path(out)
    stem = f"synth_{seed:07d}"
    cv2.imwrite(str(out / "images" / f"{stem}.jpg"), cv2.cvtColor(crop, cv2.COLOR_RGB2BGR),
                [cv2.IMWRITE_JPEG_QUALITY, int(np.random.default_rng(seed + 1).integers(70, 96))])
    h, w = crop.shape[:2]
    yolo_labels.write(out / "labels" / f"{stem}.txt", [b["xyxy"] for b in labels], w, h)
    meta["file"] = stem
    return meta


def main() -> None:
    from .paths import INTERIM

    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default=str(INTERIM / "synth"))
    ap.add_argument("--workers", type=int, default=12)
    a = ap.parse_args()
    out = Path(a.out)
    (out / "images").mkdir(parents=True, exist_ok=True)
    (out / "labels").mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(a.workers, initializer=_init_worker) as ex, open(out / "meta.jsonl", "a") as fh:
        for i, meta in enumerate(ex.map(write_sample, [(a.seed + i, str(out)) for i in range(a.n)], chunksize=16)):
            fh.write(json.dumps(meta) + "\n")
            if (i + 1) % 1000 == 0:
                print(f"{i + 1}/{a.n}", flush=True)


if __name__ == "__main__":
    main()
