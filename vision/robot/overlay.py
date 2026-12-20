"""
Detection overlay: boxes drawn on the car's live stream and snapshots.

    Confirmer result  --make_boxes-->  [OverlayBox]  --OverlayStore-->  stream thread
    JPEG bytes + [OverlayBox]  --apply_to_jpeg-->  JPEG bytes with the boxes drawn

Pure OpenCV / numpy, no car imports, so it is tested on any PC. Drawing never breaks the video: with no
boxes the original bytes come back untouched, and any error returns the original bytes too.
Box coordinates are full-frame pixels (the detector already maps them back from the crop and letterbox).
"""
from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass
from enum import StrEnum

import cv2
import numpy as np

log = logging.getLogger(__name__)

CANDIDATE_BGR = (0, 215, 255)     # amber: seen, not confirmed yet
CONFIRMED_BGR = (0, 0, 255)       # red: confirmed by the 3-of-5 rule
CANDIDATE_THICKNESS = 2
CONFIRMED_THICKNESS = 4
LABEL_FONT = cv2.FONT_HERSHEY_SIMPLEX
LABEL_SCALE = 0.5
JPEG_QUALITY = 85
LOG_EVERY_S = 10.0                # a failure that repeats every frame is logged at most this often
_last_error_log = -math.inf     # time.monotonic() counts from boot, so "never logged" must be -inf, not 0
_log_lock = threading.Lock()


class Tier(StrEnum):
    CANDIDATE = "candidate"          # seen, not confirmed yet
    CONFIRMED = "confirmed"          # confirmed by the 3-of-5 rule


class DistanceRange(StrEnum):
    IN = "in"                        # inside the calibrated rows (0.3 - 1.0 m): a number is shown
    NEAR = "near"                    # closer than the nearest calibrated row
    FAR = "far"                      # beyond the farthest calibrated row
    UNKNOWN = "unknown"              # no distance calibration at all


def log_failure(message: str) -> None:
    """Log an overlay failure with its traceback, but only every LOG_EVERY_S seconds (it can repeat per frame)."""
    global _last_error_log
    now = time.monotonic()
    with _log_lock:
        if now - _last_error_log < LOG_EVERY_S:
            return
        _last_error_log = now
    log.exception(message)


@dataclass(frozen=True)
class OverlayBox:
    tier: Tier
    conf: float
    box: tuple                      # x1, y1, x2, y2 in full-frame pixels
    distance_m: float | None        # None outside the calibrated rows (or without calibration)
    distance_range: DistanceRange
    t: float                        # time.monotonic() of the frame the detector saw (not of publishing)

    def to_dict(self, now: float) -> dict:
        """The JSON shape served by GET /api/vision."""
        return {"tier": str(self.tier), "conf": round(self.conf, 3), "box": [round(v, 1) for v in self.box],
                "distance_cm": None if self.distance_m is None else round(self.distance_m * 100, 1),
                "range": str(self.distance_range), "age_s": round(now - self.t, 2)}


def make_boxes(res, distance, now: float, max_boxes: int = 3) -> list[OverlayBox]:
    """Boxes for the tracks seen in this frame, nearest first, at most `max_boxes`.

    `res` is a Confirmer FrameResult (its `candidates` hold every track seen this frame, with
    `.box`, `.conf`, `.confirmed`). `distance` is a GroundDistance or None.
    """
    usable = [t for t in res.candidates if all(math.isfinite(v) for v in (*t.box, t.conf))]
    out = []
    for t in sorted(usable, key=lambda t: -t.box[3])[:max(0, int(max_boxes))]:
        bottom = t.box[3]
        if distance is None:
            d, rng = None, DistanceRange.UNKNOWN
        else:
            d = distance(bottom)
            if d is not None:
                rng = DistanceRange.IN
            else:
                rng = DistanceRange.NEAR if bottom > distance.row_range[1] else DistanceRange.FAR
        out.append(OverlayBox(Tier.CONFIRMED if t.confirmed else Tier.CANDIDATE, float(t.conf),
                              tuple(float(v) for v in t.box), d, rng, now))
    return out


class OverlayStore:
    """The detector thread writes the latest boxes; stream and API threads read the fresh ones."""

    def __init__(self):
        self._lock = threading.Lock()
        self._boxes: list[OverlayBox] = []

    def set(self, boxes: list[OverlayBox]) -> None:
        with self._lock:
            self._boxes = list(boxes)

    def fresh(self, now: float, max_age: float) -> list[OverlayBox]:
        with self._lock:
            return [b for b in self._boxes if now - b.t <= max_age]


def label_for(b: OverlayBox) -> str:
    text = f"pothole {round(b.conf * 100)}%"
    if b.distance_range == DistanceRange.IN and b.distance_m is not None:
        return f"{text}  {round(b.distance_m * 100)} cm"
    # The 30 cm and 1 m below are the nearest and farthest tape marks of the distance table (spec: 0.3-1.0 m);
    # make_boxes decides near/far from that table's rows, so change both together.
    if b.distance_range == DistanceRange.NEAR:
        return f"{text}  <30 cm"
    if b.distance_range == DistanceRange.FAR:
        return f"{text}  >1 m"
    return text


def label_chip_rect(text: str, x1: int, y1: int, w: int, h: int) -> tuple[int, int, int, int]:
    """(x, y, width, height) of the label's background chip: above the box, or just inside it when the box
    touches the top of the frame; always whole inside the frame (the last clamp covers boxes outside it)."""
    (tw, th), base = cv2.getTextSize(text, LABEL_FONT, LABEL_SCALE, 1)
    cw, ch = tw + 6, th + base + 6
    cx = max(0, min(x1, w - cw))
    cy = y1 - ch if y1 - ch >= 0 else y1 + 1
    return cx, max(0, min(cy, h - ch)), cw, ch


def draw_boxes(img_bgr: np.ndarray, boxes: list[OverlayBox]) -> np.ndarray:
    """Return a copy of the BGR image with the boxes and labels drawn (the input is not modified)."""
    out = img_bgr.copy()
    h, w = out.shape[:2]
    for b in boxes:
        confirmed = b.tier == Tier.CONFIRMED
        colour = CONFIRMED_BGR if confirmed else CANDIDATE_BGR
        x1, y1, x2, y2 = (int(round(v)) for v in b.box)
        cv2.rectangle(out, (x1, y1), (x2, y2), colour, CONFIRMED_THICKNESS if confirmed else CANDIDATE_THICKNESS)

        text = label_for(b)
        cx, cy, cw, ch = label_chip_rect(text, x1, y1, w, h)
        cv2.rectangle(out, (cx, cy), (cx + cw - 1, cy + ch - 1), (0, 0, 0), -1)
        (_, th), _ = cv2.getTextSize(text, LABEL_FONT, LABEL_SCALE, 1)
        cv2.putText(out, text, (cx + 3, cy + th + 2), LABEL_FONT, LABEL_SCALE, colour, 1, cv2.LINE_AA)
    return out


def apply_to_jpeg(jpg: bytes, boxes: list[OverlayBox]) -> bytes:
    """Decode, draw, re-encode. With no boxes (or on any error) the original bytes are returned."""
    if not boxes:
        return jpg
    try:
        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return jpg
        ok, buf = cv2.imencode(".jpg", draw_boxes(img, boxes), [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        return buf.tobytes() if ok else jpg
    except Exception:
        log_failure("overlay failed; sending the frame without boxes")
        return jpg
