"""
Pothole detection on the car: YOLO11n (NCNN) + two-tier confirmation + speed rules.

    camera.get_frame() -> NcnnDetector (crop, letterbox, net, decode)
        -> Confirmer (candidate / 3-of-5 confirmed) -> DecisionPolicy (cruise / slow / stop)
        -> DriveService.set_limit()  (only if VISION_SPEED_CONTROL=1)
        -> Reporter.report(trigger="model", distance_m=...)  once per confirmed object

The vision code lives in <repo>/vision/robot (pure Python + ncnn + apt OpenCV).
Calibration values (crop, thresholds, distance table) come from
vision/robot/vision_config.py or POTHOLEPI_VISION_* env vars; while they are
missing the detector stays off and /api/status says why.
"""
from __future__ import annotations

import logging
import sys
import threading
import time
from pathlib import Path

from ..config import Settings

log = logging.getLogger(__name__)
VISION_DIR = Path(__file__).resolve().parents[3] / "vision"


def _vision_path() -> None:
    if str(VISION_DIR) not in sys.path:
        sys.path.insert(0, str(VISION_DIR))


class NullDetector:
    """Detects nothing. Used while the model or its calibration is missing."""

    name = "none"

    def __init__(self, reason: str = "detection disabled"):
        self.reason = reason


class VisionPipeline:
    """Everything between a frame and a decision; one instance per car service."""

    name = "yolo11n-ncnn"

    def __init__(self, settings: Settings, cfg=None, detector=None):
        _vision_path()
        from robot.confirmer import Confirmer
        from robot.decisions import DecisionPolicy
        from robot.ground_distance import GroundDistance
        from robot.ncnn_detector import NcnnDetector
        from robot.vision_config import NotCalibratedError, VisionConfig

        cfg = cfg or VisionConfig.from_env()
        y0, y1 = cfg.require("CROP_Y0", "CROP_Y1")
        cand, conf = cfg.require("CANDIDATE_CONF", "CONFIRM_CONF")
        self.cfg = cfg
        if detector is None:
            model_dir = Path(settings.DETECTION_MODEL_PATH)
            detector = NcnnDetector(str(model_dir / "model.ncnn.param"), str(model_dir / "model.ncnn.bin"),
                                    (cfg.INPUT_H, cfg.INPUT_W), cfg.NUM_CLASSES, cfg.NUM_THREADS,
                                    y0, y1, cfg.CLAHE, cfg.NMS_IOU)
            detector.load()
        self.detector = detector
        self.candidate_conf = cand
        self.confirmer = Confirmer(cand, conf, cfg.CONFIRM_HITS, cfg.CONFIRM_WINDOW, cfg.MATCH_IOU,
                                   cfg.FORGET_AFTER_FRAMES)
        speed_full = cfg.SPEED_AT_FULL_CMD_MPS
        self.policy = DecisionPolicy(cfg.SLOW_FACTOR, cfg.FRAME_TIMEOUT_S, cfg.STOP_HOLD_S,
                                     cfg.SPEED_CAP_MPS, speed_full)
        if speed_full is None:
            log.warning("vision: SPEED_AT_FULL_CMD_MPS not calibrated -> the 0.2 m/s cap is NOT applied")
        try:
            self.distance = GroundDistance.from_config(cfg)
        except NotCalibratedError:
            self.distance = None
            log.warning("vision: DISTANCE_CALIBRATION missing -> reports carry no distance")


def create_detector(settings: Settings):
    if not settings.DETECTION_ENABLED:
        return NullDetector("POTHOLEPI_DETECTION_ENABLED is off")
    try:
        return VisionPipeline(settings)
    except Exception as e:      # missing model, ncnn, calibration... never crash the car service
        log.warning("detector disabled: %s", e)
        return NullDetector(str(e))


class DetectionWorker:
    """Runs the pipeline on camera frames, applies the speed rules, reports confirmed potholes."""

    def __init__(self, settings: Settings, detector, camera, reporter, drive=None):
        self.s = settings
        self.detector = detector
        self.camera = camera
        self.reporter = reporter
        self.drive = drive
        self.reports = 0
        # latest boxes for the live-stream overlay (None when the overlay is off or nothing detects)
        self.overlay = None
        if isinstance(detector, VisionPipeline) and detector.cfg.OVERLAY:
            from robot.overlay import OverlayStore, make_boxes
            self.overlay = OverlayStore()
            self._make_boxes = make_boxes
        self.last = {"state": "off", "action": None, "reason": getattr(detector, "reason", ""), "fps": 0.0}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="detector", daemon=True)
        # fail-safe: the detector loop stamps this every iteration; the supervisor holds the car stopped
        # when the stamp goes stale (the model call or the camera hung) so the car never drives blind
        self._heartbeat = time.monotonic()
        self._supervisor = threading.Thread(target=self._supervise, name="vision-supervisor", daemon=True)
        self._last_error_log = float("-inf")

    @property
    def active(self) -> bool:
        return isinstance(self.detector, VisionPipeline)

    def start(self) -> None:
        if self.active:
            self._heartbeat = time.monotonic()
            self._thread.start()
            self._supervisor.start()

    def stop(self) -> None:
        self._stop.set()
        if self.drive is not None and self.s.VISION_SPEED_CONTROL:
            self.drive.set_limit(1.0, "vision stopped")

    def current_boxes(self, now: float | None = None) -> list:
        """Boxes still fresh enough to draw (empty when the overlay is off or the detector went quiet)."""
        if self.overlay is None:
            return []
        now = time.monotonic() if now is None else now
        return self.overlay.fresh(now, self.detector.cfg.OVERLAY_MAX_AGE_S)

    def step(self, frame, now: float):
        """One frame through the pipeline (frame may be None). Returns the Decision."""
        p = self.detector
        if frame is None:
            dec = p.policy.tick(now)
        else:
            dets = p.detector.detect(frame, p.candidate_conf)
            fr = p.confirmer.update(dets)
            dec = p.policy.on_frame(fr, now)
            self.last["state"] = fr.state
            if self.overlay is not None:
                self.overlay.set(self._make_boxes(fr, p.distance, now, p.cfg.OVERLAY_MAX_BOXES))
        if self.drive is not None and self.s.VISION_SPEED_CONTROL:
            self.drive.set_limit(dec.limit, dec.reason)
        self.last.update(action=dec.action, reason=dec.reason)
        for t in dec.report:
            dist = p.distance(t.box[3]) if p.distance else None
            try:
                self.reporter.report(None, trigger="model", confidence=round(t.conf, 3),
                                     bbox=[round(v, 1) for v in t.box], distance_m=dist)
                self.reports += 1
                log.info("pothole confirmed (track %d, conf %.2f, distance %s)", t.id, t.conf,
                         f"{dist:.2f} m" if dist else "n/a")
            except Exception as e:
                log.warning("automatic report failed: %s", e)
        return dec

    def _fail_safe(self, reason: str) -> None:
        """Vision cannot be trusted right now: say so, and (only with speed control on) hold the car stopped."""
        self.last.update(state="error", action="stop", reason=reason)
        if self.drive is not None and self.s.VISION_SPEED_CONTROL:
            self.drive.set_limit(0.0, reason)

    def _supervise(self) -> None:
        timeout = self.detector.policy.frame_timeout_s
        while not self._stop.wait(0.1):
            if time.monotonic() - self._heartbeat > timeout:
                self._fail_safe(f"vision stalled: detector not responding for {timeout:.1f} s")

    def _run(self) -> None:
        n, t_fps = 0, time.monotonic()
        while not self._stop.is_set():
            self._heartbeat = time.monotonic()
            try:
                frame = self.camera.get_frame()
            except Exception:
                frame = None
            try:
                self.step(frame, time.monotonic())
            except Exception as e:      # a model or pipeline error must not end the loop with the car cruising blind
                now = time.monotonic()
                if now - self._last_error_log >= 10.0:
                    self._last_error_log = now
                    log.exception("detector error; holding the car stopped until vision works again")
                self._fail_safe(f"vision error: {type(e).__name__}: {e}")
                self._stop.wait(0.1)
                continue
            self._heartbeat = time.monotonic()
            n += 1
            if frame is None:
                self._stop.wait(0.1)
            if time.monotonic() - t_fps >= 5:
                self.last["fps"] = round(n / (time.monotonic() - t_fps), 1)
                n, t_fps = 0, time.monotonic()
