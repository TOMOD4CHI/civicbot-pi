"""Geometry checked against the reference values given in the mission brief."""
import math

import pytest

from robot.geometry import Camera, angular_size, focal_px, letterbox_scale

REF = Camera(h=0.10, tilt_deg=30, vfov_deg=45, rows=480)


def test_floor_window_reference():
    near, far = REF.floor_window()
    assert near == pytest.approx(0.077, abs=0.001)
    assert far == pytest.approx(0.760, abs=0.001)


def test_far_is_infinite_when_horizon_visible():
    assert Camera(0.1, 20, 45).floor_window()[1] == math.inf


@pytest.mark.parametrize("length,d,px", [
    (0.15, 0.3, 63), (0.15, 0.5, 27), (0.15, 0.8, 12),
    (0.25, 0.3, 87), (0.25, 0.5, 40), (0.25, 0.8, 18),
])
def test_pothole_pixel_height_reference(length, d, px):
    # the brief's table is the uniform px-per-degree approximation
    assert REF.object_height_px_uniform(d, length) == pytest.approx(px, abs=1.0)
    # exact pinhole rows are never smaller and at most ~15 % larger here
    exact = REF.object_height_px(d, length)
    assert px - 1 <= exact <= px * 1.15 + 1


def test_reference_far_case_is_outside_the_frame():
    # far limit is 0.760 m at t=30 deg: a pothole starting at 0.8 m is not in view
    assert not REF.object_fully_visible(0.8, 0.15)
    assert REF.object_fully_visible(0.5, 0.15)


def test_one_pixel_error_at_half_metre():
    assert REF.distance_per_row(0.5) == pytest.approx(0.004, abs=0.0006)


def test_row_distance_roundtrip():
    for d in (0.08, 0.2, 0.5, 0.75, 3.0):
        assert REF.distance_of_row(REF.row_of_distance(d)) == pytest.approx(d, rel=1e-9)
    assert REF.distance_of_row(REF.horizon_row() - 1) is None


def test_angular_size_matches_rows_for_small_objects():
    # small object: rows = f * angular size / cos^2(off-axis angle)
    a = angular_size(0.5, 0.01, 0.10)
    off = math.atan(0.10 / 0.505) - REF.t
    assert REF.object_height_px(0.5, 0.01) == pytest.approx(REF.f * a / math.cos(off) ** 2, rel=0.01)


def test_focal_and_letterbox():
    assert focal_px(90, 480) == pytest.approx(240)
    assert letterbox_scale(640, 480) == pytest.approx(224 / 480)
    assert letterbox_scale(640, 200) == pytest.approx(0.75)
