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
import threading
from dataclasses import dataclass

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


@dataclass(frozen=True)
class OverlayBox:
    tier: str                       # "candidate" | "confirmed"
    conf: float
    box: tuple                      # x1, y1, x2, y2 in full-frame pixels
    distance_m: float | None        # None outside the calibrated rows (or without calibration)
    range: str                      # "in" | "near" (< 0.3 m) | "far" (> 1 m) | "unknown" (no calibration)
    t: float                        # time.monotonic() when the detector produced it


def make_boxes(res, distance, now: float, max_boxes: int = 3) -> list[OverlayBox]:
    """Boxes for the tracks seen in this frame, nearest first, at most `max_boxes`.

    `res` is a Confirmer FrameResult (its `candidates` hold every track seen this frame, with
    `.box`, `.conf`, `.confirmed`). `distance` is a GroundDistance or None.
    """
    out = []
    for t in sorted(res.candidates, key=lambda t: -t.box[3])[:max_boxes]:
        bottom = t.box[3]
        if distance is None:
            d, rng = None, "unknown"
        else:
            d = distance(bottom)
            if d is not None:
                rng = "in"
            else:
                rng = "near" if bottom > distance.row_range[1] else "far"
        out.append(OverlayBox("confirmed" if t.confirmed else "candidate", float(t.conf),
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
    if b.range == "in" and b.distance_m is not None:
        return f"{text}  {round(b.distance_m * 100)} cm"
    if b.range == "near":
        return f"{text}  <30 cm"
    if b.range == "far":
        return f"{text}  >1 m"
    return text


def draw_boxes(img_bgr: np.ndarray, boxes: list[OverlayBox]) -> np.ndarray:
    """Return a copy of the BGR image with the boxes and labels drawn (the input is not modified)."""
    out = img_bgr.copy()
    h, w = out.shape[:2]
    for b in boxes:
        confirmed = b.tier == "confirmed"
        colour = CONFIRMED_BGR if confirmed else CANDIDATE_BGR
        x1, y1, x2, y2 = (int(round(v)) for v in b.box)
        cv2.rectangle(out, (x1, y1), (x2, y2), colour, CONFIRMED_THICKNESS if confirmed else CANDIDATE_THICKNESS)

        text = label_for(b)
        (tw, th), base = cv2.getTextSize(text, LABEL_FONT, LABEL_SCALE, 1)
        chip_h = th + base + 6
        cx = max(0, min(x1, w - tw - 6))
        cy = y1 - chip_h if y1 - chip_h >= 0 else min(y1 + 1, h - chip_h)       # above the box, else inside it
        cv2.rectangle(out, (cx, cy), (cx + tw + 6, cy + chip_h), (0, 0, 0), -1)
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
        log.exception("overlay failed; sending the frame without boxes")
        return jpg
