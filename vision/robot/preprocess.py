"""
Frame -> model input, shared by training and the Pi so both see identical pixels.

    crop rows [CROP_Y0, CROP_Y1), full width  ->  optional CLAHE on luminance
    ->  Ultralytics-style letterbox to (INPUT_H, INPUT_W), gray 114 padding

Frames are RGB uint8 (the car's camera.get_frame() already returns RGB).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

try:
    import cv2
except ImportError:  # pragma: no cover - cv2 comes from apt on the Pi
    cv2 = None

PAD_VALUE = 114


@dataclass(frozen=True)
class Letterbox:
    """How a crop was mapped into the model input (to map boxes back)."""
    scale: float
    pad_left: int
    pad_top: int
    crop_y0: int = 0
    src_w: int | None = None     # size of the (cropped) image that was letterboxed
    src_h: int | None = None

    def clip_frame(self, boxes: np.ndarray) -> np.ndarray:
        """Clip full-frame boxes to the real image area that was fed to the model (not the padding)."""
        b = np.asarray(boxes, dtype=np.float32).copy()
        if self.src_w is not None:
            b[:, [0, 2]] = b[:, [0, 2]].clip(0, self.src_w)
        if self.src_h is not None:
            b[:, [1, 3]] = b[:, [1, 3]].clip(self.crop_y0, self.crop_y0 + self.src_h)
        return b

    def to_frame(self, boxes: np.ndarray) -> np.ndarray:
        """[N,4] x1,y1,x2,y2 in model-input px -> full-frame px."""
        b = np.asarray(boxes, dtype=np.float32).copy()
        b[:, [0, 2]] = (b[:, [0, 2]] - self.pad_left) / self.scale
        b[:, [1, 3]] = (b[:, [1, 3]] - self.pad_top) / self.scale + self.crop_y0
        return b

    def to_input(self, boxes: np.ndarray) -> np.ndarray:
        """Inverse of to_frame (full-frame px -> model-input px)."""
        b = np.asarray(boxes, dtype=np.float32).copy()
        b[:, [0, 2]] = b[:, [0, 2]] * self.scale + self.pad_left
        b[:, [1, 3]] = (b[:, [1, 3]] - self.crop_y0) * self.scale + self.pad_top
        return b


def letterbox_params(src_h: int, src_w: int, dst_h: int, dst_w: int) -> tuple[float, int, int, int, int, int, int]:
    """Same arithmetic as ultralytics.data.augment.LetterBox(auto=False, center=True)."""
    r = min(dst_h / src_h, dst_w / src_w)
    new_w, new_h = int(round(src_w * r)), int(round(src_h * r))
    dw, dh = (dst_w - new_w) / 2, (dst_h - new_h) / 2
    top, bottom = int(round(dh - 0.1)), int(round(dh + 0.1))
    left, right = int(round(dw - 0.1)), int(round(dw + 0.1))
    return r, new_w, new_h, top, bottom, left, right


def letterbox(img: np.ndarray, dst_h: int, dst_w: int) -> tuple[np.ndarray, Letterbox]:
    h, w = img.shape[:2]
    r, new_w, new_h, top, bottom, left, right = letterbox_params(h, w, dst_h, dst_w)
    if (new_w, new_h) != (w, h):
        img = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    img = cv2.copyMakeBorder(img, top, bottom, left, right, cv2.BORDER_CONSTANT,
                             value=(PAD_VALUE, PAD_VALUE, PAD_VALUE))
    return img, Letterbox(r, left, top, 0, w, h)


_clahe = None


def clahe_luma(rgb: np.ndarray, clip: float = 2.0, tiles: int = 8) -> np.ndarray:
    """CLAHE on the L channel of Lab; colours otherwise untouched."""
    global _clahe
    if _clahe is None:
        _clahe = cv2.createCLAHE(clipLimit=clip, tileGridSize=(tiles, tiles))
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    lab[:, :, 0] = _clahe.apply(lab[:, :, 0])
    return cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)


def crop_rows(frame: np.ndarray, y0: int | None, y1: int | None) -> tuple[np.ndarray, int]:
    h = frame.shape[0]
    y0 = 0 if y0 is None else max(0, int(y0))
    y1 = h if y1 is None else min(h, int(y1))
    if y1 - y0 < 8:
        raise ValueError(f"crop rows [{y0}, {y1}) leave no image")
    return frame[y0:y1], y0


def prepare(frame_rgb: np.ndarray, input_h: int, input_w: int, crop_y0: int | None = None,
            crop_y1: int | None = None, use_clahe: bool = False) -> tuple[np.ndarray, Letterbox]:
    """Full pipeline; returns the HxWx3 uint8 RGB model input and its mapping."""
    img, y0 = crop_rows(frame_rgb, crop_y0, crop_y1)
    if use_clahe:
        img = clahe_luma(np.ascontiguousarray(img))
    img, lb = letterbox(img, input_h, input_w)
    return img, Letterbox(lb.scale, lb.pad_left, lb.pad_top, y0, lb.src_w, lb.src_h)
