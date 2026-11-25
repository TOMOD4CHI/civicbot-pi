"""Synthetic renderer + viewpoint warp: projections agree and labels are exact."""
import math

import numpy as np
import pytest

from robot.geometry import Camera
from training import synth
from training.viewpoint_warp import PRIORS, SourceCam, project_floor, warp_one


def test_floor_maps_match_geometry_module():
    cam = {"h": 0.10, "tilt": 15.0, "vfov": 48.8, "roll": 0.0, "yaw": 0.0}
    X, Y, f = synth.floor_maps(cam)
    ref = Camera(0.10, 15.0, 48.8, 480)
    for d in (0.2, 0.5, 0.9):
        row = ref.row_of_distance(d)
        r = int(row)
        # centre column: pixel centre at r + 0.5 maps to ~d
        assert Y[r, 320] == pytest.approx(ref.distance_of_row(r + 0.5), rel=1e-3)


@pytest.mark.parametrize("cam", [
    {"h": 0.10, "tilt": 15.0, "vfov": 45.0, "roll": 0.0, "yaw": 0.0},
    {"h": 0.105, "tilt": 25.0, "vfov": 48.0, "roll": 1.5, "yaw": -3.0},
])
def test_project_floor_inverts_floor_maps(cam):
    X, Y, f = synth.floor_maps(cam)
    vs, us = np.mgrid[260:470:30, 20:620:60]
    Xr, Yr = X[vs, us].ravel(), Y[vs, us].ravel()
    u, v = project_floor(cam, f, Xr, Yr)
    np.testing.assert_allclose(u, us.ravel() + 0.5, atol=1e-3)
    np.testing.assert_allclose(v, vs.ravel() + 0.5, atol=1e-3)


def test_synth_render_labels_are_sane():
    for seed in range(6):
        crop, labels, meta = synth.render(seed, empty_frac=0.0)
        h, w = crop.shape[:2]
        assert w == 640 and 120 <= h <= 480 and crop.dtype == np.uint8
        s = min(480 / w, 224 / h)
        for b in labels:
            x1, y1, x2, y2 = b["xyxy"]
            assert 0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h
            assert min(x2 - x1, y2 - y1) * s >= synth.MIN_PX - 1e-6
            # the box region is darker than the image on average for mock potholes
            if b["style"] == "mock":
                assert crop[y1:y2, x1:x2].mean() < crop.mean() + 5


def test_dashcam_source_roundtrip():
    src = SourceCam(PRIORS["Czech"], 600, 600)
    pts = np.array([[300.0, 450.0], [100.0, 500.0], [550.0, 380.0]])
    g = src.to_ground(pts)
    col, row = src.to_source(g[:, 0].copy(), g[:, 1].copy())
    np.testing.assert_allclose(np.stack([col, row], 1), pts, atol=1e-6)


def test_topdown_warp_puts_pothole_where_requested():
    # synthetic top-down "drone" image: grey road with one dark square pothole of 0.6 m at gsd 3 cm
    img = np.full((512, 512, 3), 128, np.uint8)
    img[240:260, 240:260] = 20
    rng = np.random.default_rng(3)
    for _ in range(20):
        crop, labels, info = warp_one(img, [(240, 240, 260, 260)], PRIORS["China_Drone"], 3.0, rng, 0)
        if crop is not None:
            break
    assert crop is not None, info
    (lab,) = labels
    x1, y1, x2, y2 = map(int, lab["xyxy"])
    inside = crop[y1:y2, x1:x2].mean()
    assert inside < 100 < crop.mean() + 30        # the labelled box covers the dark square
