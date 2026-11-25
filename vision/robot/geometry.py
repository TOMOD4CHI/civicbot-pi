"""
Pinhole / flat-floor geometry for a low camera (pure Python, runs on the Pi).

Conventions
    h      camera height above the floor [m]
    t      downward tilt of the optical axis [rad or deg as named]
    V      vertical field of view of the *full frame* [deg]
    rows   frame height [px]; cy = rows / 2 (principal point assumed centred
           until calibration says otherwise); f = (rows / 2) / tan(V / 2)
    d      ground distance from the point below the lens to a floor point [m]

A floor point at distance d is seen at depression angle alpha = atan(h / d);
its image row (0 = top) is row = cy + f * tan(alpha - t).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

INF = float("inf")


def focal_px(fov_deg: float, size_px: float) -> float:
    """Focal length in pixels from a field of view across `size_px` pixels."""
    return (size_px / 2.0) / math.tan(math.radians(fov_deg) / 2.0)


@dataclass(frozen=True)
class Camera:
    h: float                 # height [m]
    tilt_deg: float          # downward tilt [deg]
    vfov_deg: float          # vertical FOV of the full frame [deg]
    rows: int = 480
    cols: int = 640
    hfov_deg: float | None = None
    cy: float | None = None  # principal point row (default: rows / 2)

    @property
    def t(self) -> float:
        return math.radians(self.tilt_deg)

    @property
    def f(self) -> float:
        return focal_px(self.vfov_deg, self.rows)

    @property
    def fx(self) -> float:
        return focal_px(self.hfov_deg, self.cols) if self.hfov_deg else self.f

    @property
    def c(self) -> float:
        return self.rows / 2.0 if self.cy is None else self.cy

    # ------------------------------------------------------------- floor
    def floor_window(self) -> tuple[float, float]:
        """(near, far) visible floor distances; far is inf if the horizon is in view."""
        v2 = math.radians(self.vfov_deg) / 2.0
        near = self.h / math.tan(self.t + v2) if self.t + v2 < math.pi / 2 else 0.0
        far = INF if self.t <= v2 else self.h / math.tan(self.t - v2)
        return near, far

    def horizon_row(self) -> float:
        """Image row of the horizon (alpha = 0); may lie outside the frame."""
        return self.c - self.f * math.tan(self.t)

    def row_of_distance(self, d: float) -> float:
        if d <= 0:
            raise ValueError("distance must be > 0")
        return self.c + self.f * math.tan(math.atan(self.h / d) - self.t)

    def distance_of_row(self, row: float) -> float | None:
        """Ground distance of a floor point imaged at `row`; None at/above the horizon."""
        alpha = self.t + math.atan((row - self.c) / self.f)
        if alpha <= 0:
            return None
        return self.h / math.tan(alpha)

    def distance_per_row(self, d: float) -> float:
        """|dd/drow| [m/px] at distance d (bottom-edge row error -> distance error)."""
        r = self.row_of_distance(d)
        a, b = self.distance_of_row(r - 0.5), self.distance_of_row(r + 0.5)
        return abs(a - b)

    # ------------------------------------------------------------- objects
    def object_rows(self, d: float, length: float) -> tuple[float, float]:
        """(top_row, bottom_row) of a flat object from d to d + length."""
        return self.row_of_distance(d + length), self.row_of_distance(d)

    def object_height_px(self, d: float, length: float) -> float:
        top, bottom = self.object_rows(d, length)
        return bottom - top

    def object_height_px_uniform(self, d: float, length: float) -> float:
        """
        Small-angle approximation used by the brief's reference table:
        angular size x (rows / V) px per degree, independent of tilt and of
        where the object falls in the frame. Exact pinhole rows
        (`object_height_px`) are up to ~1/cos^2(off-axis angle) larger.
        """
        return math.degrees(angular_size(d, length, self.h)) * self.rows / self.vfov_deg

    def object_width_px(self, d: float, width: float) -> float:
        """Horizontal size of a flat object of `width` [m] centred at distance d."""
        slant = math.hypot(d, self.h)
        z = slant * math.cos(math.atan(self.h / d) - self.t)   # depth along optical axis
        return self.fx * width / z

    def object_fully_visible(self, d: float, length: float) -> bool:
        top, bottom = self.object_rows(d, length)
        return top >= 0 and bottom <= self.rows


def angular_size(d: float, length: float, h: float) -> float:
    """Vertical angular size [rad] of a flat object from d to d + length."""
    return math.atan(h / d) - math.atan(h / (d + length))


def letterbox_scale(src_w: int, src_h: int, dst_w: int = 480, dst_h: int = 224) -> float:
    """Scale applied by an Ultralytics-style letterbox (keep ratio, pad)."""
    return min(dst_w / src_w, dst_h / src_h)
