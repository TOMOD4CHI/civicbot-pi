"""Detection overlay: boxes drawn on the car's stream frames (spec: .planning/specs/detection-overlay.md)."""
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from robot.ground_distance import GroundDistance
from robot.overlay import (CANDIDATE_BGR, CONFIRMED_BGR, OverlayBox, OverlayStore, apply_to_jpeg,
                           draw_boxes, label_chip_rect, label_for, make_boxes)
from robot.vision_config import VisionConfig

# the table measured on the car (tape marks 30, 40, 50, 60, 80, 100 cm)
TABLE = [[379, 0.3], [325, 0.4], [293, 0.5], [269, 0.6], [240, 0.8], [222, 1.0]]


@pytest.fixture
def dist():
    return GroundDistance(TABLE)


def track(box, conf=0.6, confirmed=False):
    return SimpleNamespace(box=box, conf=conf, confirmed=confirmed)


def result(*tracks):
    return SimpleNamespace(candidates=list(tracks))


def jpeg(img, quality=95):
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    assert ok
    return buf.tobytes()


def gray_frame():
    return np.full((480, 640, 3), 128, np.uint8)


# ---- config (task 1) ---------------------------------------------------------------------------

def test_config_defaults():
    cfg = VisionConfig()
    assert cfg.OVERLAY is True
    assert cfg.OVERLAY_MAX_AGE_S == 0.5
    assert cfg.OVERLAY_MAX_BOXES == 3


def test_config_overlay_off_from_env():
    assert VisionConfig.from_env({"POTHOLEPI_VISION_OVERLAY": "0"}).OVERLAY is False
    assert VisionConfig.from_env({"POTHOLEPI_VISION_OVERLAY": "1"}).OVERLAY is True


# ---- make_boxes: tier, distance, range, cap (task 2) --------------------------------------------

def test_tier_comes_from_the_track(dist):
    boxes = make_boxes(result(track((100, 200, 160, 300), confirmed=True),
                              track((300, 200, 360, 280), confirmed=False)), dist, now=5.0)
    tiers = {b.box: b.tier for b in boxes}
    assert tiers[(100, 200, 160, 300)] == "confirmed"
    assert tiers[(300, 200, 360, 280)] == "candidate"


@pytest.mark.parametrize("row,metres", [(379, 0.3), (325, 0.4), (293, 0.5), (269, 0.6), (240, 0.8), (222, 1.0)])
def test_distance_within_5cm_at_every_calibrated_row(dist, row, metres):
    (b,) = make_boxes(result(track((100, row - 60, 180, row))), dist, now=1.0)
    assert b.distance_range == "in"
    assert abs(b.distance_m - metres) <= 0.05


def test_closer_than_calibrated_range_is_near_with_no_number(dist):
    (b,) = make_boxes(result(track((100, 300, 180, 400))), dist, now=1.0)     # bottom row 400 > 379
    assert (b.distance_range, b.distance_m) == ("near", None)


def test_beyond_calibrated_range_is_far_with_no_number(dist):
    (b,) = make_boxes(result(track((100, 150, 160, 200))), dist, now=1.0)     # bottom row 200 < 222
    assert (b.distance_range, b.distance_m) == ("far", None)


def test_without_distance_calibration_range_is_unknown():
    (b,) = make_boxes(result(track((100, 150, 160, 250))), None, now=1.0)
    assert (b.distance_range, b.distance_m) == ("unknown", None)


def test_only_the_three_nearest_are_kept(dist):
    tracks = [track((10 * i, 100, 10 * i + 40, bottom)) for i, bottom in enumerate([230, 260, 300, 340, 250])]
    boxes = make_boxes(result(*tracks), dist, now=1.0)
    assert [b.box[3] for b in boxes] == [340, 300, 260]                        # nearest first


def test_max_boxes_is_configurable(dist):
    tracks = [track((10 * i, 100, 10 * i + 40, 230 + 10 * i)) for i in range(5)]
    assert len(make_boxes(result(*tracks), dist, now=1.0, max_boxes=2)) == 2


def test_no_tracks_gives_no_boxes(dist):
    assert make_boxes(result(), dist, now=1.0) == []


# ---- OverlayStore: stale boxes are dropped (task 2) ---------------------------------------------

def test_store_returns_fresh_boxes_only(dist):
    store = OverlayStore()
    store.set(make_boxes(result(track((100, 200, 160, 300))), dist, now=10.0))
    assert len(store.fresh(now=10.4, max_age=0.5)) == 1
    assert store.fresh(now=10.6, max_age=0.5) == []


def test_store_is_empty_at_start():
    assert OverlayStore().fresh(now=1.0, max_age=0.5) == []


def test_store_set_replaces_previous_boxes(dist):
    store = OverlayStore()
    store.set(make_boxes(result(track((100, 200, 160, 300))), dist, now=1.0))
    store.set([])
    assert store.fresh(now=1.0, max_age=0.5) == []


# ---- labels (task 2) -----------------------------------------------------------------------------

def test_label_with_distance():
    b = OverlayBox("confirmed", 0.62, (0, 0, 10, 10), 0.47, "in", 0.0)
    assert label_for(b) == "pothole 62%  47 cm"


def test_label_near_and_far_have_no_number():
    near = OverlayBox("candidate", 0.4, (0, 0, 10, 10), None, "near", 0.0)
    far = OverlayBox("candidate", 0.4, (0, 0, 10, 10), None, "far", 0.0)
    assert label_for(near) == "pothole 40%  <30 cm"
    assert label_for(far) == "pothole 40%  >1 m"


def test_label_unknown_range_is_just_class_and_confidence():
    b = OverlayBox("candidate", 0.4, (0, 0, 10, 10), None, "unknown", 0.0)
    assert label_for(b) == "pothole 40%"


# ---- drawing (task 3) ----------------------------------------------------------------------------

def test_confirmed_box_is_drawn_in_the_confirmed_colour():
    img = gray_frame()
    out = draw_boxes(img, [OverlayBox("confirmed", 0.7, (200, 300, 300, 380), 0.5, "in", 0.0)])
    assert tuple(out[340, 200]) == CONFIRMED_BGR                               # left edge, mid-height
    assert tuple(out[340, 250]) == (128, 128, 128)                             # inside stays untouched
    assert tuple(img[340, 200]) == (128, 128, 128)                             # the input is not modified


def test_candidate_box_is_drawn_in_the_candidate_colour():
    out = draw_boxes(gray_frame(), [OverlayBox("candidate", 0.4, (200, 300, 300, 380), 0.5, "in", 0.0)])
    assert tuple(out[340, 200]) == CANDIDATE_BGR
    assert CANDIDATE_BGR != CONFIRMED_BGR


def test_confirmed_outline_is_thicker_than_candidate():
    def edge_width(tier):
        out = draw_boxes(gray_frame(), [OverlayBox(tier, 0.7, (200, 300, 300, 380), 0.5, "in", 0.0)])
        return int(np.sum(np.any(out[340, 190:215] != 128, axis=1)))
    assert edge_width("confirmed") > edge_width("candidate")


def black_bbox(out):
    """(x0, y0, x1, y1) of the pure-black pixels (the label chip) on the gray test frame, inclusive."""
    ys, xs = np.nonzero(np.all(out == 0, axis=2))
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def box_with(x1, y1, x2, y2):
    return OverlayBox("confirmed", 0.7, (x1, y1, x2, y2), 0.5, "in", 0.0)


@pytest.mark.parametrize("x1,y1", [(0, 0), (2, 2), (200, 300), (620, 300), (639, 479), (630, 5), (10, 470), (-40, -40),
                                   (100, 481), (100, 700)])
def test_chip_rect_always_stays_inside_the_frame(x1, y1):
    cx, cy, cw, ch = label_chip_rect(label_for(box_with(x1, y1, x1 + 50, y1 + 50)), x1, y1, 640, 480)
    assert 0 <= cx and cx + cw <= 640
    assert 0 <= cy and cy + ch <= 480


def test_chip_rect_fits_a_very_short_frame():
    cx, cy, cw, ch = label_chip_rect("pothole 70%  50 cm", 10, 5, 640, 24)
    assert 0 <= cy and cy + ch <= 24


def test_chip_rect_sits_above_the_box_when_there_is_room():
    cx, cy, cw, ch = label_chip_rect("pothole 70%  50 cm", 200, 300, 640, 480)
    assert cy + ch == 300 and cx == 200


def test_chip_rect_moves_inside_the_box_when_there_is_no_room_above():
    cx, cy, cw, ch = label_chip_rect("pothole 70%  50 cm", 100, 2, 640, 480)
    assert cy == 3                                                              # one pixel below the top edge of the box


def test_chip_rect_is_pushed_left_at_the_right_edge():
    cx, cy, cw, ch = label_chip_rect("pothole 70%  50 cm", 620, 300, 640, 480)
    assert cx + cw == 640 and cx < 620


def test_rendered_chip_is_above_the_box():
    b = box_with(200, 300, 300, 380)
    out = draw_boxes(gray_frame(), [b])
    cx, cy, cw, ch = label_chip_rect(label_for(b), 200, 300, 640, 480)
    assert black_bbox(out) == (cx, cy, cx + cw - 1, cy + ch - 1)
    assert cy + ch <= 300
    chip = out[cy:cy + ch, cx:cx + cw].astype(int)
    assert np.any((chip[:, :, 2] > 100) & (chip[:, :, 0] < 60))                # anti-aliased text in the tier colour


def test_rendered_chip_moves_inside_the_box_at_the_top_edge():
    out = draw_boxes(gray_frame(), [box_with(100, 2, 200, 80)])
    x0, y0, x1, y1 = black_bbox(out)
    assert y0 == 3                                                              # inside the box, not cut off at row 0


def test_rendered_chip_is_clamped_whole_at_the_right_edge():
    b = box_with(620, 300, 639, 380)
    out = draw_boxes(gray_frame(), [b])
    cx, cy, cw, ch = label_chip_rect(label_for(b), 620, 300, 640, 480)
    x0, y0, x1, y1 = black_bbox(out)
    assert x1 == 639 and x1 - x0 + 1 == cw                                      # full chip width, not clipped by the frame


def test_removing_the_label_would_be_noticed():
    b = OverlayBox("confirmed", 0.7, (200, 300, 300, 380), 0.5, "in", 0.0)
    out = draw_boxes(gray_frame(), [b])
    cx, cy, cw, ch = label_chip_rect(label_for(b), 200, 300, 640, 480)
    assert not np.array_equal(out[cy:cy + ch, cx:cx + cw], gray_frame()[cy:cy + ch, cx:cx + cw])


@pytest.mark.parametrize("box", [(-30, -30, 50, 50), (600, 440, 700, 520), (-100, -100, 800, 600), (50, 50, 50, 50)])
def test_boxes_partly_or_fully_outside_the_frame_do_not_raise(box):
    out = draw_boxes(gray_frame(), [OverlayBox("confirmed", 0.7, box, 0.5, "in", 0.0)])
    assert out.shape == (480, 640, 3)


def test_apply_with_no_boxes_returns_the_identical_bytes():
    raw = jpeg(gray_frame())
    assert apply_to_jpeg(raw, []) is raw


def test_apply_draws_the_box_in_the_decoded_jpeg():
    raw = jpeg(gray_frame())
    out = apply_to_jpeg(raw, [OverlayBox("confirmed", 0.7, (200, 300, 300, 380), 0.5, "in", 0.0)])
    assert out != raw
    img = cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_COLOR)
    b, g, r = (int(v) for v in img[340, 200])
    assert r > 200 and b < 80 and g < 80                                       # red edge, JPEG tolerance


def test_drawn_box_sits_where_the_detection_says():
    raw = jpeg(gray_frame(), quality=100)
    box = (200, 300, 300, 380)
    out = apply_to_jpeg(raw, [OverlayBox("confirmed", 0.7, box, 0.5, "in", 0.0)])
    img = cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_COLOR).astype(int)
    red = (img[:, :, 2] > 200) & (img[:, :, 0] < 80) & (img[:, :, 1] < 80)
    ys, xs = np.nonzero(red)
    assert abs(xs.min() - box[0]) <= 3 and abs(xs.max() - box[2]) <= 3
    assert abs(ys.max() - box[3]) <= 3


def test_apply_returns_the_original_bytes_when_the_jpeg_is_broken():
    junk = b"not a jpeg"
    box = OverlayBox("confirmed", 0.7, (200, 300, 300, 380), 0.5, "in", 0.0)
    assert apply_to_jpeg(junk, [box]) == junk
    assert apply_to_jpeg(b"", [box]) == b""


def test_apply_returns_the_original_bytes_if_drawing_fails(monkeypatch):
    import robot.overlay as overlay

    def boom(*a, **k):
        raise RuntimeError("draw failed")

    monkeypatch.setattr(overlay, "draw_boxes", boom)
    raw = jpeg(gray_frame())
    box = OverlayBox("confirmed", 0.7, (200, 300, 300, 380), 0.5, "in", 0.0)
    assert overlay.apply_to_jpeg(raw, [box]) == raw


# ---- review fixes ---------------------------------------------------------------------------------

def test_boxes_with_non_finite_coordinates_are_dropped(dist):
    bad = [track((float("nan"), 200, 160, 300)), track((100, 200, float("inf"), 300)),
           track((100, 200, 160, 300), conf=float("nan"))]
    good = track((300, 200, 360, 300))
    boxes = make_boxes(result(*bad, good), dist, now=1.0)
    assert [b.box for b in boxes] == [(300.0, 200.0, 360.0, 300.0)]


@pytest.mark.parametrize("cap", [0, -1, -5])
def test_a_zero_or_negative_cap_draws_nothing(dist, cap):
    two = result(track((100, 200, 160, 300)), track((300, 200, 360, 280)))
    assert make_boxes(two, dist, now=1.0, max_boxes=cap) == []


def test_to_dict_has_the_documented_fields():
    b = OverlayBox("confirmed", 0.6234, (100.04, 265.0, 180.0, 325.0), 0.4012, "in", 10.0)
    assert b.to_dict(now=10.08) == {"tier": "confirmed", "conf": 0.623, "box": [100.0, 265.0, 180.0, 325.0],
                                    "distance_cm": 40.1, "range": "in", "age_s": 0.08}
    near = OverlayBox("candidate", 0.4, (1, 2, 3, 4), None, "near", 10.0).to_dict(now=10.0)
    assert near["distance_cm"] is None and near["range"] == "near"


def test_a_failure_every_frame_is_logged_only_once_in_a_while(monkeypatch, caplog):
    import robot.overlay as overlay

    monkeypatch.setattr(overlay, "draw_boxes", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    raw = jpeg(gray_frame())
    box = OverlayBox("confirmed", 0.7, (200, 300, 300, 380), 0.5, "in", 0.0)
    monkeypatch.setattr(overlay, "_last_error_log", float("-inf"))
    with caplog.at_level("ERROR"):
        for _ in range(50):
            assert overlay.apply_to_jpeg(raw, [box]) == raw
    assert len([r for r in caplog.records if r.levelname == "ERROR"]) == 1
