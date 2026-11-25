"""Pure-Python runtime pieces: preprocess, decode, confirmer, distance, decisions, config."""
import numpy as np
import pytest

from robot.confirmer import Confirmer, iou
from robot.decisions import CRUISE, SLOW, STOP, DecisionPolicy
from robot.ground_distance import GroundDistance
from robot.ncnn_detector import Detection, ModelFormatError, decode, num_anchors
from robot.preprocess import letterbox, letterbox_params, prepare
from robot.vision_config import NotCalibratedError, VisionConfig


# ---------------------------------------------------------------- preprocess
def test_letterbox_matches_ultralytics_arithmetic():
    r, nw, nh, top, bottom, left, right = letterbox_params(480, 640, 224, 480)
    assert (round(r, 4), nw, nh) == (0.4667, 299, 224)
    assert top == bottom == 0 and left + right + nw == 480
    img, lb = letterbox(np.zeros((200, 640, 3), np.uint8), 224, 480)
    assert img.shape == (224, 480, 3) and lb.scale == pytest.approx(0.75)
    assert img[0, 0, 0] == 114 and img[112, 240, 0] == 0          # pad gray, content kept


def test_prepare_crop_roundtrip():
    frame = np.zeros((480, 640, 3), np.uint8)
    img, lb = prepare(frame, 224, 480, crop_y0=180, crop_y1=460)
    box = np.array([[100, 300, 220, 400]], np.float32)            # full-frame px
    back = lb.to_frame(lb.to_input(box))
    np.testing.assert_allclose(back, box, atol=1e-3)
    assert lb.crop_y0 == 180


# ---------------------------------------------------------------- decode
def make_out(boxes_scores, hw=(224, 480), nc=1):
    n = num_anchors(*hw)
    out = np.zeros((4 + nc, n), np.float32)
    for i, (cx, cy, w, h, s) in enumerate(boxes_scores):
        out[:, i * 7] = [cx, cy, w, h, s]
    return out


def test_num_anchors():
    assert num_anchors(192, 416) == 1638
    assert num_anchors(224, 480) == 2205


def test_decode_threshold_nms_and_clip():
    out = make_out([(100, 50, 40, 20, 0.9), (102, 51, 40, 20, 0.8),   # duplicate -> NMS
                    (300, 100, 60, 30, 0.6), (400, 200, 50, 50, 0.2),  # below threshold
                    (470, 10, 40, 40, 0.7)])                            # clipped at the border
    dets = decode(out, 0.5, 0.5, (224, 480))
    assert [round(d.conf, 2) for d in dets] == [0.9, 0.7, 0.6]
    assert dets[0].box == pytest.approx((80, 40, 120, 60))
    assert dets[1].x2 == 480 and dets[1].y1 == 0


def test_decode_maps_to_frame_and_accepts_batch_dim():
    frame = np.zeros((480, 640, 3), np.uint8)
    _, lb = prepare(frame, 224, 480, crop_y0=200, crop_y1=480)
    out = make_out([(240, 112, 48, 24, 0.95)])[None]
    (d,) = decode(out, 0.5, 0.5, (224, 480), letterbox=lb)
    assert d.x1 == pytest.approx((216 - lb.pad_left) / lb.scale, abs=1e-3)
    assert d.y2 == pytest.approx((124 - lb.pad_top) / lb.scale + 200, abs=1e-3)


def test_decode_rejects_wrong_layout_with_hint():
    out = make_out([(1, 1, 1, 1, 1)])
    with pytest.raises(ModelFormatError, match="transposed"):
        decode(out.T, 0.5, 0.5, (224, 480))
    with pytest.raises(ModelFormatError, match="model.ncnn.param"):
        decode(out, 0.5, 0.5, (192, 416))


# ---------------------------------------------------------------- confirmer
def det(x, y, conf, s=40):
    return Detection(x, y, x + s, y + s, conf)


def test_iou():
    assert iou((0, 0, 10, 10), (0, 0, 10, 10)) == 1
    assert iou((0, 0, 10, 10), (20, 20, 30, 30)) == 0
    assert iou((0, 0, 10, 10), (5, 0, 15, 10)) == pytest.approx(1 / 3)


def test_confirm_3_of_5_reports_once_and_follows_motion():
    c = Confirmer(0.3, 0.6)
    seq = [0.7, 0.4, 0.7, None, 0.8, 0.9, 0.9]       # strong, weak, strong, missed, strong -> confirmed
    reports, states = 0, []
    for i, s in enumerate(seq):
        r = c.update([] if s is None else [det(100, 100 + 4 * i, s)])   # box drifts down
        reports += len(r.newly_confirmed)
        states.append(r.state)
    assert states[:4] == ["candidate", "candidate", "candidate", "clear"]
    assert states[4] == "confirmed" and reports == 1
    assert len(c.tracks) == 1


def test_isolated_false_positives_never_confirm():
    c = Confirmer(0.3, 0.6)
    for i in range(30):
        r = c.update([det(50 + 37 * (i % 7) * 3, 60, 0.9)] if i % 3 == 0 else [])
        assert not r.newly_confirmed


def test_two_objects_tracked_separately():
    c = Confirmer(0.3, 0.6)
    for _ in range(3):
        r = c.update([det(10, 10, 0.9), det(300, 10, 0.9)])
    assert len(r.newly_confirmed) == 2


# ---------------------------------------------------------------- distance
def test_ground_distance_interpolates_inverse_and_never_extrapolates():
    g = GroundDistance([[470, 0.15], [380, 0.30], [300, 0.60]])
    assert g(470) == pytest.approx(0.15) and g(300) == pytest.approx(0.60)
    # midway in row between 0.30 and 0.60 -> 1/d midway: 1/((1/0.3+1/0.6)/2) = 0.4
    assert g(340) == pytest.approx(0.4)
    assert g(299) is None and g(471) is None
    with pytest.raises(ValueError):
        GroundDistance([[300, 0.15], [470, 0.6]])        # inverted table


# ---------------------------------------------------------------- decisions
class R:
    def __init__(self, state="clear", new=()):
        self.state, self.newly_confirmed = state, list(new)


def test_decision_rules():
    p = DecisionPolicy(slow_factor=0.5, frame_timeout_s=1.0, stop_hold_s=2.0,
                       speed_cap_mps=0.2, speed_at_full_cmd_mps=0.8)
    assert p.tick(0).action == STOP                               # no frame yet
    d = p.on_frame(R(), 0.0)
    assert (d.action, d.limit) == (CRUISE, 0.25)                  # 0.2 / 0.8 cap
    assert p.on_frame(R("candidate"), 0.1).action == SLOW
    assert p.on_frame(R("candidate"), 0.1).limit == pytest.approx(0.125)
    d = p.on_frame(R("confirmed", ["t1"]), 0.2)
    assert d.action == STOP and d.report == ["t1"]
    assert p.on_frame(R("confirmed"), 1.0).action == STOP        # holding
    assert p.on_frame(R("confirmed"), 2.3).action == SLOW        # hold over, still visible
    assert p.on_frame(R(), 2.5).action == CRUISE
    assert p.tick(3.6).action == STOP                             # frames stopped for > 1 s


# ---------------------------------------------------------------- config
def test_config_requires_calibration():
    cfg = VisionConfig()
    with pytest.raises(NotCalibratedError, match="CROP_Y0, CROP_Y1"):
        cfg.require("CROP_Y0", "CROP_Y1")
    cfg = VisionConfig.from_env({"POTHOLEPI_VISION_CROP_Y0": "120", "POTHOLEPI_VISION_TILT_DEG": "15",
                                 "POTHOLEPI_VISION_DISTANCE_CALIBRATION": "[[470,0.15],[300,0.6]]",
                                 "POTHOLEPI_VISION_CLAHE": "1"})
    assert cfg.CROP_Y0 == 120 and cfg.TILT_DEG == 15.0 and cfg.CLAHE is True
    assert cfg.require("DISTANCE_CALIBRATION") == [[470, 0.15], [300, 0.6]]


# ---------------------------------------------------------------- dataset tools
def test_near_duplicate_detection_and_group_split():
    from training.build_dataset import Rec, clean_boxes, model_scale, near_duplicates, phash64, split_groups

    rng = np.random.default_rng(0)
    a = (rng.random((120, 160)) * 255).astype(np.uint8)
    b = np.clip(a.astype(int) + 3, 0, 255).astype(np.uint8)          # near-identical
    c = (rng.random((120, 160)) * 255).astype(np.uint8)              # different
    drop = near_duplicates([phash64(a), phash64(b), phash64(c)])
    assert drop == {1}

    keep, hide = clean_boxes([[-5, 10, 50, 60], [10, 10, 14, 30], [5, 5, 5, 9]], 100, 80, 1.0)
    assert keep == [[0.0, 10, 50, 60]] and len(hide) == 1             # clipped, small hidden, degenerate dropped
    assert model_scale("robot", 640, 260) == pytest.approx(0.75)          # width-limited
    assert model_scale("robot", 640, 400) == pytest.approx(224 / 400)     # height-limited
    assert model_scale("road", 600, 600) == pytest.approx(0.8)

    recs = [Rec(f"{d}{g}_{i}.jpg", [], "s", d, f"{d}/{g}", "robot") for d in ("synth", "road")
            for g in range(20) for i in range(5)]
    assign = split_groups(recs, set())
    for d in ("synth", "road"):
        counts = {s: sum(1 for g, v in assign.items() if g.startswith(d) and v == s) for s in ("train", "val", "test")}
        assert counts == {"train": 16, "val": 2, "test": 2}
    # a group never spans two splits, and frozen test groups stay in test
    frozen = {g for g, s in assign.items() if s == "test"}
    assign2 = split_groups(recs + [Rec("new.jpg", [], "s", "synth", "synth/new", "robot")], frozen)
    assert {g for g, s in assign2.items() if s == "test"} == frozen


def test_audit_score():
    from training.audit import score

    gt = [(0, 0, 10, 10)]
    assert score(gt, [((0, 0, 10, 10), 0.9)])[0] == pytest.approx(0.0)
    s, miss, fp = score(gt, [((50, 50, 60, 60), 0.9)])
    assert (miss, fp) == (1, 1) and s == pytest.approx(2.0)


def test_label_converters_round_trip(tmp_path):
    import xml.etree.ElementTree as ET  # noqa: F401

    from training import yolo_labels
    from training.fetch_rdd2022 import parse_xml

    xml = (b"<annotation><size><width>600</width><height>600</height></size>"
           b"<object><name>D40</name><bndbox><xmin>100</xmin><ymin>350</ymin><xmax>180</xmax><ymax>400</ymax></bndbox></object>"
           b"<object><name>D00</name><bndbox><xmin>10</xmin><ymin>20</ymin><xmax>30</xmax><ymax>40</ymax></bndbox></object>"
           b"</annotation>")
    a = parse_xml(xml)[0]
    assert (a["w"], a["h"]) == (600, 600)
    pothole = [(o["xmin"], o["ymin"], o["xmax"], o["ymax"]) for o in a["objects"] if o["name"] == "D40"]
    assert pothole == [(100, 350, 180, 400)]
    p = tmp_path / "l.txt"
    yolo_labels.write(p, pothole, 600, 600)
    back = yolo_labels.read(p, 600, 600)
    np.testing.assert_allclose(back, pothole, atol=1e-3)
    assert p.read_text().startswith("0 0.233333 0.625000 0.133333 0.083333")


def test_decode_clips_to_image_not_padding():
    frame = np.zeros((480, 640, 3), np.uint8)
    _, lb = prepare(frame, 224, 480, crop_y0=100, crop_y1=434)       # 334-row crop -> side padding
    assert lb.pad_left > 0 and (lb.src_w, lb.src_h) == (640, 334)
    out = make_out([(10, 112, 60, 60, 0.9), (240, 220, 60, 40, 0.8)])  # left box spills into the pad
    dets = decode(out, 0.5, 0.5, (224, 480), letterbox=lb)
    for d in dets:
        assert 0 <= d.x1 < d.x2 <= 640 and 100 <= d.y1 < d.y2 <= 434
    assert min(d.x1 for d in dets) == 0


def test_offline_scoring_counts_hits_and_false_confirmations():
    from pathlib import Path

    from robot.ncnn_detector import Detection as D
    from training.evaluate_offline import score_session

    frames = [Path(f"{i:06d}.jpg") for i in range(30)]
    labels, dets, dists = {}, [], {}
    for i, p in enumerate(frames):
        if 5 <= i < 20:                                   # one pothole sliding down the image
            y = 150 + 15 * (i - 5)
            labels[p.stem] = [(200, y, 320, y + 40)]
            dists[p.stem] = {"1": round(1.0 - 0.03 * (i - 5), 3)}
            dets.append([D(200, y, 320, y + 40, 0.9)])
        elif 22 <= i < 26:                                # a stain confirmed where nothing is labelled
            labels[p.stem] = []
            dets.append([D(400, 300, 480, 340, 0.8)])
        else:
            labels[p.stem] = []
            dets.append([])
    r = score_session({"domain": "mock"}, frames, {}, labels, dists, dets, 0.3, 0.5, (140, 480))
    assert (r["approaches"], r["approach_hits"]) == (1, 1)
    assert (r["true_confirm"], r["false_confirm"]) == (1, 1)
    assert r["confirm_dist_m"] == [pytest.approx(0.94)]      # confirmed on the 3rd frame (i = 7)
    assert r["gt_matched"] == r["gt_boxes"] > 0


def test_prelabel_writes_drafts_not_labels(tmp_path):
    import json

    import cv2

    from robot.ncnn_detector import Detection as D
    from training.prelabel import prelabel_session

    class Fake:
        def detect(self, rgb, conf):
            return [D(100, 300, 200, 360, 0.9)]

    for domain in ("mock", "empty"):
        s = tmp_path / domain
        (s / "frames").mkdir(parents=True)
        (s / "meta.json").write_text(json.dumps({"domain": domain}))
        for i in range(3):
            cv2.imwrite(str(s / "frames" / f"{i:06d}.jpg"), np.zeros((480, 640, 3), np.uint8))
        r = prelabel_session(s, Fake(), 0.25)
        assert not (s / "labels").exists()                      # drafts never become ground truth
        assert r["draft_boxes"] == (3 if domain == "mock" else 0)
        assert len(list((s / "labels_draft").glob("*.txt"))) == 3
