"""Detection overlay on the car: the worker keeps the latest boxes, the camera draws them on the stream
and snapshots only, and pothole report photos / recorded frames stay clean.
(spec: .planning/specs/detection-overlay.md)"""
import time

import cv2
import numpy as np
import pytest

from potholepi_car.config import Settings
from potholepi_car.hardware.camera import BaseCamera
from potholepi_car.services.detection import DetectionWorker, NullDetector, VisionPipeline, _vision_path

_vision_path()
from robot.ncnn_detector import Detection          # noqa: E402
from robot.overlay import OverlayBox               # noqa: E402
from robot.vision_config import VisionConfig      # noqa: E402

TABLE = [[379, 0.3], [325, 0.4], [293, 0.5], [269, 0.6], [240, 0.8], [222, 1.0]]


def make_cfg(**kw):
    base = dict(CROP_Y0=232, CROP_Y1=480, CANDIDATE_CONF=0.35, CONFIRM_CONF=0.5,
                DISTANCE_CALIBRATION=TABLE, SPEED_AT_FULL_CMD_MPS=0.455)
    base.update(kw)
    return VisionConfig(**base)


class FakeDetector:
    """Always sees one pothole at a fixed place (bottom row 325 = 40 cm)."""

    def __init__(self, conf=0.6):
        self.conf = conf

    def detect(self, frame, conf_thres):
        return [Detection(100, 265, 180, 325, self.conf)]


class FakeReporter:
    def __init__(self):
        self.calls = []

    def report(self, *a, **kw):
        self.calls.append(kw)


def make_worker(cfg=None, conf=0.6):
    pipe = VisionPipeline(Settings(), cfg=cfg or make_cfg(), detector=FakeDetector(conf))
    return DetectionWorker(Settings(), pipe, camera=None, reporter=FakeReporter())


def jpeg_bytes():
    ok, buf = cv2.imencode(".jpg", np.full((480, 640, 3), 128, np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 90])
    assert ok
    return buf.tobytes()


BOX = OverlayBox("confirmed", 0.7, (200, 300, 300, 380), 0.5, "in", 0.0)


class Cam(BaseCamera):
    name = "test"


@pytest.fixture
def cam():
    c = Cam(Settings())
    c.raw = jpeg_bytes()
    c.buffer.write(c.raw)
    return c


# ---- DetectionWorker keeps the latest boxes (task 4) -----------------------------------------------

def test_worker_stores_a_candidate_box_on_the_first_frame():
    w = make_worker()
    w.step(object(), now=1.0)
    (b,) = w.current_boxes(now=1.0)
    assert b.tier == "candidate"
    assert b.box == (100, 265, 180, 325)
    assert b.distance_range == "in" and b.distance_m == pytest.approx(0.4, abs=0.05)


def test_box_becomes_confirmed_after_three_hits():
    w = make_worker()
    for i in range(3):
        w.step(object(), now=1.0 + i * 0.1)
    assert [b.tier for b in w.current_boxes(now=1.2)] == ["confirmed"]


def test_low_confidence_detection_stays_a_candidate():
    w = make_worker(conf=0.4)                       # above 0.35, below the 0.5 confirm threshold
    for i in range(5):
        w.step(object(), now=1.0 + i * 0.1)
    assert [b.tier for b in w.current_boxes(now=1.4)] == ["candidate"]


def test_boxes_go_stale_after_the_max_age():
    w = make_worker()
    w.step(object(), now=100.0)
    assert len(w.current_boxes(now=100.4)) == 1
    assert w.current_boxes(now=100.6) == []                                 # older than 0.5 s


def test_overlay_off_in_config_keeps_no_boxes():
    w = make_worker(cfg=make_cfg(OVERLAY=False))
    w.step(object(), now=1.0)
    assert w.overlay is None
    assert w.current_boxes(now=1.0) == []


def test_null_detector_has_no_overlay():
    w = DetectionWorker(Settings(), NullDetector("off"), camera=None, reporter=FakeReporter())
    assert w.overlay is None
    assert w.current_boxes() == []


def test_worker_still_reports_confirmed_potholes():
    w = make_worker()
    for i in range(3):
        w.step(object(), now=1.0 + i * 0.1)
    assert len(w.reporter.calls) == 1               # the overlay must not change reporting


# ---- camera: overlay only on stream and snapshots (task 5) -----------------------------------------

def test_get_jpeg_default_is_always_clean(cam):
    cam.overlay_source = lambda: [BOX]
    assert cam.get_jpeg() == cam.raw                # this is what Reporter attaches to a report


def test_get_jpeg_with_overlay_draws_the_boxes(cam):
    cam.overlay_source = lambda: [BOX]
    out = cam.get_jpeg(overlay=True)
    assert out != cam.raw
    img = cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_COLOR)
    b, g, r = (int(v) for v in img[340, 200])
    assert r > 200 and b < 80 and g < 80


def test_no_source_or_no_boxes_gives_the_identical_bytes(cam):
    assert cam.get_jpeg(overlay=True) == cam.raw
    cam.overlay_source = lambda: []
    assert cam.get_jpeg(overlay=True) == cam.raw


def test_a_failing_source_never_breaks_the_video(cam):
    def boom():
        raise RuntimeError("detector exploded")

    cam.overlay_source = boom
    assert cam.get_jpeg(overlay=True) == cam.raw


def test_stream_chunks_carry_the_overlay(cam):
    cam.overlay_source = lambda: [BOX]
    chunk = next(cam.stream())
    assert chunk.startswith(b"--frame")
    assert cam.raw not in chunk                     # the plain frame is not what was sent


def test_stream_without_boxes_is_unchanged(cam):
    chunk = next(cam.stream())
    assert cam.raw in chunk


def test_overlay_is_drawn_once_per_frame_for_many_viewers(cam, monkeypatch):
    import robot.overlay as overlay

    calls = []
    real = overlay.apply_to_jpeg
    monkeypatch.setattr(overlay, "apply_to_jpeg", lambda j, b: calls.append(1) or real(j, b))
    cam.overlay_source = lambda: [BOX]
    first = cam.get_jpeg(overlay=True)
    second = cam.get_jpeg(overlay=True)
    assert first == second and len(calls) == 1


def test_a_new_frame_is_drawn_again(cam, monkeypatch):
    import robot.overlay as overlay

    calls = []
    real = overlay.apply_to_jpeg
    monkeypatch.setattr(overlay, "apply_to_jpeg", lambda j, b: calls.append(1) or real(j, b))
    cam.overlay_source = lambda: [BOX]
    cam.get_jpeg(overlay=True)
    cam.buffer.write(jpeg_bytes())
    cam.get_jpeg(overlay=True)
    assert len(calls) == 2


class FrameCam(Cam):
    """Like the real cameras: a raw RGB frame for the detector and the recorder next to the JPEG stream."""

    def __init__(self, settings):
        super().__init__(settings)
        self.frame = np.full((480, 640, 3), 7, np.uint8)

    def get_frame(self):
        return self.frame


def test_recorder_and_detector_frames_are_never_drawn_on():
    c = FrameCam(Settings())
    c.buffer.write(jpeg_bytes())
    c.overlay_source = lambda: [BOX]
    before = c.frame.copy()
    c.get_jpeg(overlay=True)
    next(c.stream())
    assert c.get_frame() is c.frame                 # the very same array, not a copy with boxes
    assert np.array_equal(c.get_frame(), before)


def test_detection_to_stream_end_to_end():
    """Fake detector -> worker -> camera stream: the box lands where the detector saw it."""
    w = make_worker()
    w.step(object(), now=time.monotonic())
    c = Cam(Settings())
    c.buffer.write(jpeg_bytes())
    c.overlay_source = w.current_boxes
    img = cv2.imdecode(np.frombuffer(c.get_jpeg(overlay=True), np.uint8), cv2.IMREAD_COLOR)
    # detection box (100, 265)-(180, 325): amber candidate outline on the left edge, mid-height
    b, g, r = (int(v) for v in img[290:300, 100].mean(axis=0))                  # a small patch, JPEG blurs colours
    assert r > 180 and g > 130 and b < 110
    assert cv2.imdecode(np.frombuffer(c.get_jpeg(), np.uint8), cv2.IMREAD_COLOR)[295, 100].tolist() == [128, 128, 128]


def test_a_source_that_fails_every_frame_logs_once(cam, caplog, monkeypatch):
    import robot.overlay as overlay

    monkeypatch.setattr(overlay, "_last_error_log", float("-inf"))

    def boom():
        raise RuntimeError("detector exploded")

    cam.overlay_source = boom
    with caplog.at_level("ERROR"):
        for _ in range(50):
            assert cam.get_jpeg(overlay=True) == cam.raw
    assert len([r for r in caplog.records if r.levelname == "ERROR"]) == 1


# ---- wiring and API (tasks 6, 7): need fastapi, so they run on the Pi ----------------------------------

@pytest.fixture
def client_factory():
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from potholepi_car.main import create_app

    def make(**env):
        s = Settings(SIMULATE=True, GPS_ENABLED=False, **env)
        return TestClient(create_app(s, start_background=False))
    return make


def test_api_vision_reports_overlay_off_when_detection_is_off(client_factory):
    with client_factory() as c:
        body = c.get("/api/vision").json()
        assert body["overlay"] is False
        assert body["boxes"] == []


def test_snapshot_has_no_overlay_hook_without_detection(client_factory):
    with client_factory() as c:
        cam_ = c.app.state.rt.camera
        deadline = time.monotonic() + 5
        while not cam_.ok and time.monotonic() < deadline:
            time.sleep(0.05)
        assert cam_.ok
        r = c.get("/snapshot.jpg")
        assert r.status_code == 200
        assert r.headers["content-type"] == "image/jpeg"
        assert cam_.overlay_source is None             # nothing is drawn: the plain camera frames are served


def test_api_vision_lists_boxes_with_documented_fields(client_factory):
    with client_factory() as c:
        rt = c.app.state.rt
        rt.detection = make_worker()
        rt.detection.step(object(), now=time.monotonic())
        body = c.get("/api/vision").json()
        assert body["overlay"] is True
        (b,) = body["boxes"]
        assert set(b) == {"tier", "conf", "box", "distance_cm", "range", "age_s"}
        assert b["tier"] == "candidate" and b["range"] == "in"
        assert b["box"] == [100, 265, 180, 325]
        assert b["distance_cm"] == pytest.approx(40, abs=5)


def test_api_vision_distance_is_null_out_of_range(client_factory):
    with client_factory() as c:
        rt = c.app.state.rt
        rt.detection = make_worker()
        rt.detection.overlay.set([OverlayBox("candidate", 0.4, (10, 300, 90, 410), None, "near", time.monotonic())])
        (b,) = c.get("/api/vision").json()["boxes"]
        assert b["range"] == "near" and b["distance_cm"] is None


def test_if_the_overlay_cannot_be_imported_it_switches_off_and_logs_once(cam, caplog, monkeypatch):
    import potholepi_car.services.detection as det

    def no_vision():
        raise ImportError("vision package missing")

    monkeypatch.setattr(det, "_vision_path", no_vision)
    monkeypatch.setattr(cam, "_overlay_mod", None)
    cam.overlay_source = lambda: [BOX]
    with caplog.at_level("ERROR"):
        for _ in range(20):
            assert cam.get_jpeg(overlay=True) == cam.raw
    assert cam.overlay_source is None
    assert len([r for r in caplog.records if r.levelname == "ERROR"]) == 1
