"""
Vision settings for the Pi runtime.

Values marked CALIBRATION come from measurements on the real robot (see
docs/RECORDING_PROTOCOL.md, section "Calibration"). They are None until
measured, and every consumer calls `require(...)`, which fails with a clear
message instead of silently using an invented number.

Override any field from the environment with ``POTHOLEPI_VISION_<NAME>``
(e.g. ``POTHOLEPI_VISION_CROP_Y0=96``); lists use JSON
(``POTHOLEPI_VISION_DISTANCE_CALIBRATION='[[470,0.15],[300,0.5]]'``).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, fields


class NotCalibratedError(RuntimeError):
    pass


def camera_transform_kwargs(cfg: "VisionConfig") -> dict:
    """Keyword arguments for Picamera2 ``create_video_configuration`` that undo the camera mounting.

    ``{}`` when the camera is upright. ``libcamera`` only exists on the Pi, so it is imported
    only when a rotation is really needed.
    """
    if not cfg.CAMERA_ROTATE_180:
        return {}
    from libcamera import Transform
    return {"transform": Transform(hflip=1, vflip=1)}      # hflip + vflip == rotate 180 degrees


@dataclass
class VisionConfig:
    # ---- fixed facts ---------------------------------------------------------
    CAMERA_HEIGHT_M: float = 0.10
    FRAME_W: int = 640                    # capture size used by the car service
    FRAME_H: int = 480
    # The camera is mounted upside down on this robot: rotate every frame 180 degrees in the
    # camera pipeline (stream, snapshots, detector, recorded sessions, benchmark), so the floor is
    # at the bottom. Set POTHOLEPI_VISION_CAMERA_ROTATE_180=0 if the camera is ever mounted upright.
    # Changing it invalidates every calibration value below.
    CAMERA_ROTATE_180: bool = True

    # ---- CALIBRATION (None until measured on the robot) ---------------------------
    CAMERA_MODEL: str | None = None       # e.g. "imx219" (Camera Module 2)
    TILT_DEG: float | None = None         # downward tilt of the optical axis
    VFOV_DEG: float | None = None         # vertical FOV of the 640x480 frame as captured
    HFOV_DEG: float | None = None
    CROP_Y0: int | None = None            # first frame row kept (above it: beyond the useful range)
    CROP_Y1: int | None = None            # first row dropped (below it: chassis / shadow)
    # [[frame_row_of_bottom_edge, ground_distance_m], ...] from tape marks
    DISTANCE_CALIBRATION: list | None = None
    # fixed camera controls, read back from Picamera2 after a good auto exposure
    EXPOSURE_US: int | None = None
    ANALOGUE_GAIN: float | None = None
    COLOUR_GAINS: list | None = None      # [red, blue]
    LENS_POSITION: float | None = None    # dioptres (1 / m), only for autofocus modules (Camera Module 3)

    # ---- model -------------------------------------------------------------------
    MODEL_PARAM: str = "models/pothole_ncnn_model/model.ncnn.param"
    MODEL_BIN: str = "models/pothole_ncnn_model/model.ncnn.bin"
    INPUT_H: int = 224
    INPUT_W: int = 480
    NUM_CLASSES: int = 1
    NUM_THREADS: int = 4
    NMS_IOU: float = 0.5
    CLAHE: bool = False                   # must match training (dataset card records it)

    # ---- decisions (thresholds chosen from false alarms/min on empty sessions) -----
    CANDIDATE_CONF: float | None = None   # CALIBRATION: low tier -> slow down
    CONFIRM_CONF: float | None = None     # CALIBRATION: high tier, counted by the confirmer
    CONFIRM_HITS: int = 3                 # confirmed when seen in 3 ...
    CONFIRM_WINDOW: int = 5               # ... of the last 5 frames
    MATCH_IOU: float = 0.3                # same object across frames
    FORGET_AFTER_FRAMES: int = 15         # drop a track not seen for this many frames
    SPEED_CAP_MPS: float = 0.20
    SPEED_AT_FULL_CMD_MPS: float | None = None   # CALIBRATION: measured speed at full stick (2 m run)
    SLOW_FACTOR: float = 0.5              # speed multiplier while a candidate is visible
    FRAME_TIMEOUT_S: float = 1.0          # stop when frames stop arriving
    STOP_HOLD_S: float = 2.0              # how long a confirmed pothole holds the stop

    # ---- live stream overlay (boxes drawn on the car's MJPEG stream and snapshots) -------------
    OVERLAY: bool = True                  # POTHOLEPI_VISION_OVERLAY=0 turns it off
    OVERLAY_MAX_AGE_S: float = 0.5        # boxes older than this are not drawn. They are timed from the frame the
                                          # detector saw, so a pass slower than this (< 2 FPS) never shows boxes
    OVERLAY_MAX_BOXES: int = 3            # the nearest N boxes

    extra: dict = field(default_factory=dict, repr=False)

    def require(self, *names: str) -> tuple:
        """Return the values, or raise if any calibration value is still None."""
        missing = [n for n in names if getattr(self, n) is None]
        if missing:
            raise NotCalibratedError(
                f"vision_config: {', '.join(missing)} not calibrated yet. Measure them as described in "
                "vision/docs/RECORDING_PROTOCOL.md and set them in vision_config.py or as "
                f"POTHOLEPI_VISION_<NAME> environment variables (e.g. POTHOLEPI_VISION_{missing[0]}=...).")
        vals = tuple(getattr(self, n) for n in names)
        return vals[0] if len(vals) == 1 else vals

    @classmethod
    def from_env(cls, environ=None) -> "VisionConfig":
        env = os.environ if environ is None else environ
        cfg = cls()
        for f in fields(cls):
            raw = env.get(f"POTHOLEPI_VISION_{f.name}")
            if raw is None or f.name == "extra":
                continue
            cur = getattr(cfg, f.name)
            if raw.strip().lower() in ("none", "null", ""):
                val = None
            elif isinstance(cur, bool):
                val = raw.strip().lower() in ("1", "true", "yes", "on")
            elif isinstance(cur, int) and not isinstance(cur, bool):
                val = int(raw)
            elif isinstance(cur, float):
                val = float(raw)
            elif f.name in ("DISTANCE_CALIBRATION", "COLOUR_GAINS"):
                val = json.loads(raw)
            elif f.name in ("TILT_DEG", "VFOV_DEG", "HFOV_DEG", "ANALOGUE_GAIN", "LENS_POSITION",
                            "CANDIDATE_CONF", "CONFIRM_CONF", "SPEED_AT_FULL_CMD_MPS"):
                val = float(raw)
            elif f.name in ("CROP_Y0", "CROP_Y1", "EXPOSURE_US"):
                val = int(raw)
            else:
                val = raw
            setattr(cfg, f.name, val)
        return cfg
