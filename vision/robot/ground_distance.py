"""
Ground distance of a detected pothole from the bottom edge of its box.

Calibrated from tape marks on the floor: pairs (full-frame row of the mark,
measured distance in m). 1/d is close to linear in the image row for a low
camera, so we interpolate 1/d against the row. Outside the calibrated rows we
return None: never extrapolate.
"""
from __future__ import annotations

import numpy as np


class GroundDistance:
    def __init__(self, points):
        pts = sorted((float(r), float(d)) for r, d in points)
        if len(pts) < 2:
            raise ValueError("need at least 2 calibration points (row, distance_m)")
        rows = np.array([p[0] for p in pts])
        dist = np.array([p[1] for p in pts])
        if np.any(dist <= 0):
            raise ValueError("distances must be > 0")
        if np.any(np.diff(rows) <= 0):
            raise ValueError("calibration rows must be distinct")
        if np.any(np.diff(dist) >= 0):
            raise ValueError("distance must decrease as the row goes down the image; check the tape-mark table")
        self.rows, self.inv = rows, 1.0 / dist

    @property
    def row_range(self) -> tuple[float, float]:
        return float(self.rows[0]), float(self.rows[-1])

    def __call__(self, bottom_row: float) -> float | None:
        r = float(bottom_row)
        if r < self.rows[0] or r > self.rows[-1]:
            return None
        return float(1.0 / np.interp(r, self.rows, self.inv))

    @classmethod
    def from_config(cls, cfg) -> "GroundDistance":
        return cls(cfg.require("DISTANCE_CALIBRATION"))
