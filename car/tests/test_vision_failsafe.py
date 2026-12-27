"""Vision fail-safe: when vision speed control is on and the detector errors or stalls, the car must be held
stopped (limit 0) instead of carrying on blind, and must resume by itself once vision works again."""
import threading
import time

import numpy as np
import pytest

from potholepi_car.config import Settings
from potholepi_car.services.detection import DetectionWorker, VisionPipeline, _vision_path

_vision_path()
from robot.ncnn_detector import Detection          # noqa: E402
from robot.vision_config import VisionConfig      # noqa: E402

TABLE = [[379, 0.3], [325, 0.4], [293, 0.5], [269, 0.6], [240, 0.8], [222, 1.0]]
FRAME = np.zeros((480, 640, 3), np.uint8)


def make_cfg(**kw):
    base = dict(CROP_Y0=232, CROP_Y1=480, CANDIDATE_CONF=0.35, CONFIRM_CONF=0.5, DISTANCE_CALIBRATION=TABLE,
                SPEED_AT_FULL_CMD_MPS=0.455, FRAME_TIMEOUT_S=0.3)
    base.update(kw)
    return VisionConfig(**base)


class ScriptedDetector:
    """Sees nothing, but can be told to raise or to hang."""

    def __init__(self):
        self.mode = "ok"
        self.release = threading.Event()
        self.calls = 0

    def detect(self, frame, conf_thres):
        self.calls += 1
        if self.mode == "raise":
            raise RuntimeError("ncnn exploded")
        if self.mode == "hang":
            self.release.wait(10)
        return []


class FakeDrive:
    def __init__(self):
        self.calls = []
        self.limit = 1.0

    def set_limit(self, factor, reason=""):
        self.calls.append((factor, reason))
        self.limit = factor


class FakeCamera:
    def get_frame(self):
        time.sleep(0.02)
        return FRAME


class FakeReporter:
    def report(self, *a, **kw):
        pass


@pytest.fixture
def rig():
    det = ScriptedDetector()
    drive = FakeDrive()
    made = []

    def build(speed_control=True, **cfg_kw):
        pipe = VisionPipeline(Settings(), cfg=make_cfg(**cfg_kw), detector=det)
        w = DetectionWorker(Settings(VISION_SPEED_CONTROL=speed_control), pipe, FakeCamera(), FakeReporter(), drive)
        made.append(w)
        return w

    yield det, drive, build
    for w in made:
        w._stop.set()
    det.release.set()


def wait_for(cond, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.02)
    return False


# ---- a detector error must not leave the car running blind ---------------------------------------------------

def test_detector_error_holds_the_car_stopped_and_keeps_the_loop_alive(rig):
    det, drive, build = rig
    w = build()
    w.start()
    assert wait_for(lambda: drive.limit > 0 and any(f > 0 for f, _ in drive.calls))      # cruising normally
    det.mode = "raise"
    assert wait_for(lambda: drive.limit == 0.0)
    assert "vision error" in drive.calls[-1][1]
    assert w._thread.is_alive()                                                          # the loop did not die
    assert w.last["state"] == "error" and w.last["action"] == "stop"


def test_the_car_resumes_by_itself_when_the_detector_recovers(rig):
    det, drive, build = rig
    w = build()
    w.start()
    det.mode = "raise"
    assert wait_for(lambda: drive.limit == 0.0)
    det.mode = "ok"
    assert wait_for(lambda: drive.limit > 0.0)
    assert w.last["state"] != "error"


# ---- a hung detector must be noticed ---------------------------------------------------------------------------

def test_a_hung_detector_stops_the_car_after_the_frame_timeout(rig):
    det, drive, build = rig
    w = build()
    w.start()
    assert wait_for(lambda: det.calls > 3)
    det.mode = "hang"
    assert wait_for(lambda: drive.limit == 0.0, seconds=3.0)
    assert "stalled" in drive.calls[-1][1]
    assert w.last["state"] == "error" and "stalled" in w.last["reason"]


def test_a_stalled_detector_that_wakes_up_lets_the_car_go_again(rig):
    det, drive, build = rig
    w = build()
    w.start()
    assert wait_for(lambda: det.calls > 3)
    det.mode = "hang"
    assert wait_for(lambda: drive.limit == 0.0)
    det.mode = "ok"
    det.release.set()
    assert wait_for(lambda: drive.limit > 0.0)


# ---- vision must never touch the motors when speed control is off -----------------------------------------------

def test_nothing_touches_the_drive_when_speed_control_is_off(rig):
    det, drive, build = rig
    w = build(speed_control=False)
    w.start()
    assert wait_for(lambda: det.calls > 3)
    det.mode = "raise"
    time.sleep(0.8)
    det.mode = "hang"
    time.sleep(0.8)
    assert drive.calls == []                                                             # no set_limit at all
    assert w.last["state"] == "error"                                                    # but the state is still reported


def test_stopping_the_worker_releases_the_limit_and_ends_both_threads(rig):
    det, drive, build = rig
    w = build()
    w.start()
    assert wait_for(lambda: det.calls > 3)
    w.stop()
    assert drive.calls[-1] == (1.0, "vision stopped")
    assert wait_for(lambda: not w._thread.is_alive() and not w._supervisor.is_alive())


def test_an_error_is_logged_once_in_a_while_not_every_loop(rig, caplog):
    det, drive, build = rig
    det.mode = "raise"
    w = build()
    with caplog.at_level("ERROR"):
        w.start()
        time.sleep(1.0)                                                                  # ~10+ failing loops
    assert len([r for r in caplog.records if r.levelname == "ERROR"]) == 1
