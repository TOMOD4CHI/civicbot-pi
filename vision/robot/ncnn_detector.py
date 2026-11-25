"""
YOLO11n pothole detector running on the Pi with the `ncnn` Python package.

Exported with Ultralytics: model.export(format="ncnn", imgsz=[224, 480]) (FP32).
The exported graph already decodes the DFL head, so blob "out0" is
    (4 + num_classes) x N        rows: cx, cy, w, h (input px), class scores (sigmoid)
    N = sum over strides 8/16/32 of (H/s) * (W/s)      ([224,480] -> 2205, [192,416] -> 1638)
Input blob "in0": RGB, CHW float32 scaled by 1/255, letterboxed with gray 114.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .preprocess import Letterbox, prepare

try:
    import cv2
except ImportError:  # pragma: no cover
    cv2 = None

STRIDES = (8, 16, 32)


class ModelFormatError(RuntimeError):
    pass


@dataclass
class Detection:
    x1: float
    y1: float
    x2: float
    y2: float
    conf: float
    cls: int = 0

    @property
    def box(self) -> tuple[float, float, float, float]:
        return (self.x1, self.y1, self.x2, self.y2)

    @property
    def bottom(self) -> float:
        return self.y2


def num_anchors(input_h: int, input_w: int, strides=STRIDES) -> int:
    return sum((input_h // s) * (input_w // s) for s in strides)


def decode(out: np.ndarray, conf_thres: float, iou_thres: float, input_hw: tuple[int, int],
           num_classes: int = 1, letterbox: Letterbox | None = None, max_det: int = 50) -> list[Detection]:
    """
    Raw "out0" -> detections (NMS applied). Boxes are in model-input px, or in
    full-frame px when `letterbox` is given.
    """
    a = np.asarray(out, dtype=np.float32)
    if a.ndim == 3 and a.shape[0] == 1:
        a = a[0]
    rows = 4 + num_classes
    n = num_anchors(*input_hw)
    if a.ndim != 2 or a.shape != (rows, n):
        hint = ""
        if a.ndim == 2 and a.shape == (n, rows):
            hint = " It looks transposed (anchors x channels)."
        raise ModelFormatError(
            f"unexpected output shape {tuple(np.asarray(out).shape)}; expected ({rows}, {n}) for a "
            f"{num_classes}-class YOLO11 at input {input_hw[0]}x{input_hw[1]}.{hint} Open model.ncnn.param: "
            "the last layer's output blob must be 'out0', and the 'Input' layer's 0= / 1= values give the "
            "input size it was exported with (re-export with imgsz=[224, 480] if they differ). Send me the "
            "first 3 lines and the last 3 lines of model.ncnn.param.")
    scores_all = a[4:]
    cls = scores_all.argmax(axis=0)
    conf = scores_all[cls, np.arange(n)]
    keep = conf >= conf_thres
    if not keep.any():
        return []
    cx, cy, w, h = a[0, keep], a[1, keep], a[2, keep], a[3, keep]
    conf, cls = conf[keep], cls[keep]
    xyxy = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], axis=1)
    idx = _nms(xyxy, conf, conf_thres, iou_thres)[:max_det]
    xyxy, conf, cls = xyxy[idx], conf[idx], cls[idx]
    if letterbox is not None:
        # clip to the real image/crop, not to the letterbox padding (matters for the bottom edge = distance)
        xyxy = letterbox.clip_frame(letterbox.to_frame(xyxy))
    else:
        ih, iw = input_hw
        xyxy[:, [0, 2]] = xyxy[:, [0, 2]].clip(0, iw)
        xyxy[:, [1, 3]] = xyxy[:, [1, 3]].clip(0, ih)
    return [Detection(*map(float, b), float(c), int(k)) for b, c, k in zip(xyxy, conf, cls)]


def _nms(xyxy: np.ndarray, conf: np.ndarray, conf_thres: float, iou_thres: float) -> np.ndarray:
    xywh = np.column_stack([xyxy[:, 0], xyxy[:, 1], xyxy[:, 2] - xyxy[:, 0], xyxy[:, 3] - xyxy[:, 1]])
    idx = cv2.dnn.NMSBoxes(xywh.tolist(), conf.tolist(), conf_thres, iou_thres)
    idx = np.array(idx).reshape(-1).astype(int)
    return idx[np.argsort(-conf[idx])] if idx.size else idx


class NcnnDetector:
    """Loads model.ncnn.param/.bin and runs crop -> letterbox -> net -> decode."""

    name = "yolo11n-ncnn"

    def __init__(self, param: str, bin_: str, input_hw=(224, 480), num_classes: int = 1, threads: int = 4,
                 crop_y0: int | None = None, crop_y1: int | None = None, use_clahe: bool = False,
                 iou: float = 0.5):
        self.param, self.bin = param, bin_
        self.input_hw = tuple(input_hw)
        self.num_classes = num_classes
        self.threads = threads
        self.crop = (crop_y0, crop_y1)
        self.use_clahe = use_clahe
        self.iou = iou
        self.net = None
        self.timings: dict[str, float] = {}

    def load(self) -> None:
        import ncnn

        for p in (self.param, self.bin):
            if not Path(p).is_file():
                raise FileNotFoundError(f"model file missing: {p}")
        net = ncnn.Net()
        net.opt.use_vulkan_compute = False
        net.opt.num_threads = self.threads
        if net.load_param(self.param) != 0 or net.load_model(self.bin) != 0:
            raise ModelFormatError(f"ncnn could not load {self.param} / {self.bin}")
        names_in, names_out = list(net.input_names()), list(net.output_names())
        if "in0" not in names_in or "out0" not in names_out:
            raise ModelFormatError(
                f"blob names are inputs={names_in} outputs={names_out}, expected 'in0' / 'out0'. "
                "Open model.ncnn.param and send me the 'Input' line and the last line.")
        self.net = net

    def infer_raw(self, chw: np.ndarray) -> np.ndarray:
        import ncnn

        # ncnn.Mat(numpy) wraps the array's memory WITHOUT copying: keep both alive until
        # extract() has run, or ncnn reads freed memory (access violation).
        arr = np.ascontiguousarray(chw, dtype=np.float32)
        mat_in = ncnn.Mat(arr)
        with self.net.create_extractor() as ex:
            if ex.input("in0", mat_in) != 0:
                raise ModelFormatError("ncnn rejected input blob 'in0'")
            ret, out = ex.extract("out0")
            if ret != 0:
                raise ModelFormatError(f"ncnn extract('out0') failed with code {ret}")
            result = np.array(out, copy=True)
        del mat_in, arr
        return result

    def detect(self, frame_rgb: np.ndarray, conf_thres: float) -> list[Detection]:
        t0 = time.perf_counter()
        img, lb = prepare(frame_rgb, *self.input_hw, *self.crop, use_clahe=self.use_clahe)
        chw = (img.transpose(2, 0, 1).astype(np.float32) / 255.0)
        t1 = time.perf_counter()
        out = self.infer_raw(chw)
        t2 = time.perf_counter()
        dets = decode(out, conf_thres, self.iou, self.input_hw, self.num_classes, lb)
        t3 = time.perf_counter()
        self.timings = {"pre": t1 - t0, "net": t2 - t1, "post": t3 - t2, "total": t3 - t0}
        return dets


def from_config(cfg) -> NcnnDetector:
    y0, y1 = cfg.require("CROP_Y0", "CROP_Y1")
    return NcnnDetector(cfg.MODEL_PARAM, cfg.MODEL_BIN, (cfg.INPUT_H, cfg.INPUT_W), cfg.NUM_CLASSES,
                        cfg.NUM_THREADS, y0, y1, cfg.CLAHE, cfg.NMS_IOU)
