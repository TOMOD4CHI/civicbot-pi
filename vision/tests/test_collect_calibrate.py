import json

import pytest

from robot.geometry import Camera
from training.calibrate import fit, suggest_crop
from training.collect import make_meta, session_name


def test_calibration_recovers_tilt_and_fov():
    true = Camera(0.10, 14.0, 47.0, 480)
    marks = [(true.row_of_distance(d), d) for d in (0.15, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0)]
    c, res = fit(marks)
    assert c.tilt_deg == pytest.approx(14.0, abs=0.05)
    assert c.vfov_deg == pytest.approx(47.0, abs=0.1)
    assert max(abs(r) for r in res) < 0.1


def test_suggest_crop_keeps_detectable_range():
    c = Camera(0.10, 15, 48.8, 480)
    y0, y1, dmax = suggest_crop(c, 0.15, chassis_row=460)
    assert 0 <= y0 < y1 == 460
    assert 0.5 < dmax < 0.8          # geometry table: ~0.61 m for CM2 at 15 deg


def test_session_meta_validation(tmp_path):
    m = make_meta("empty", "dim", "wood", "lap 1", {"ExposureTime": 4000})
    assert m["cropped"] is False and m["domain"] == "empty"
    json.dumps(m)
    with pytest.raises(ValueError):
        make_meta("pothole", "dim", "wood", "", {})
    assert session_name("mock", "tile", "side").count("_") == 3
