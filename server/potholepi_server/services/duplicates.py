"""
Suggested duplicate groups: reports that probably describe the same pothole.

Greedy grouping, like the hotspots: reports are taken oldest first, and each joins the nearest group whose
centre is within ``radius_m``; otherwise it starts a new group. On top of that:

  * a group never grows past ``max_group`` reports (a street with a pothole every 6 m must not become one
    30-report suggestion);
  * a report never joins a group that holds a report it was dismissed against ("different potholes");
  * reports whose position is worse than ``max_accuracy_m`` are ignored (matching at 6 m is meaningless for them).

Only groups of two or more are returned. The server never merges on its own: these are suggestions.

``use_grid`` only changes how candidate groups are looked up, never the answer; the tests compare it with a plain
scan. The grid has two dimensions, so a long straight road (every report at nearly the same latitude, or the same
longitude) does not pile into a few cells:

  * latitude bands one radius tall (distance is never less than ``R * |dlat|``, so a report within the radius is at
    most one band away);
  * inside a band, longitude cells. A point at latitude ``phi`` has every other point within angular distance
    ``delta`` inside the longitude range ``asin(sin(delta) / cos(phi))`` (or all longitudes, near a pole), so a
    lookup only visits the few cells that range touches. A band's cells are as wide as that range at the band's
    most poleward latitude, which is the widest any lookup in the band can need.
"""
from __future__ import annotations

import math

from .hotspots import distance_m

_M_PER_DEG_LAT = 111_000.0      # slightly under the real 111,195 m, so a band is slightly taller than the radius
_EARTH_R = 6_371_000.0          # the radius distance_m uses
_MARGIN = 1.02                  # a little slack for floating point


def _lon_span_deg(lat_deg: float, delta: float) -> float:
    """Half-width, in degrees of longitude, of everything within angular distance ``delta`` of a point at ``lat_deg``."""
    c = math.cos(math.radians(min(90.0, abs(lat_deg))))
    s = math.sin(delta)
    if c <= s:                                  # the circle reaches a pole: any longitude is possible
        return 360.0
    return min(360.0, math.degrees(math.asin(s / c)))


def suggest_groups(rows: list[dict], radius_m: float, dismissed: set[tuple[int, int]], max_group: int = 10,
                   max_accuracy_m: float = 15.0, use_grid: bool = True) -> list[list[dict]]:
    if not radius_m > 0:                        # 0, negative or NaN: nothing is "within" it
        return []
    eligible = [r for r in rows if r.get("accuracy_m") is None or r["accuracy_m"] <= max_accuracy_m]
    eligible.sort(key=lambda r: (r["created_at"], r["id"]))
    band_deg = radius_m / _M_PER_DEG_LAT
    delta = min(math.pi / 2, _MARGIN * radius_m / _EARTH_R)

    groups: list[dict] = []                     # {"lat", "lon", "items", "ids", "cell"}
    cells: dict[tuple[int, int], list[int]] = {}          # (latitude band, longitude cell) -> group indexes
    rows_index: dict[int, set[int]] = {}        # latitude band -> its longitude cells that hold something
    widths: dict[int, float] = {}               # latitude band -> longitude cell width, degrees

    def band_of(lat: float) -> int:
        return math.floor(lat / band_deg)

    def width_of(band: int) -> float:
        if band not in widths:
            far = max(abs(band * band_deg), abs((band + 1) * band_deg))
            widths[band] = max(_lon_span_deg(far, delta), 1e-9)
        return widths[band]

    def cell_of(lat: float, lon: float) -> tuple[int, int]:
        b = band_of(lat)
        return b, math.floor(lon / width_of(b))

    def candidates_near(lat: float, lon: float) -> list[int]:
        found: list[int] = []
        span = _lon_span_deg(lat, delta)
        lo, hi = lon - span, lon + span
        ranges = [(lo, hi)]
        if lo < -180.0:
            ranges.append((lo + 360.0, 180.0))
        if hi > 180.0:
            ranges.append((-180.0, hi - 360.0))
        for b in (band_of(lat) - 1, band_of(lat), band_of(lat) + 1):
            occupied = rows_index.get(b)
            if not occupied:
                continue
            w = width_of(b)
            for a, z in ranges:
                c0, c1 = math.floor(a / w), math.floor(z / w)
                if c1 - c0 + 1 >= len(occupied):            # cheaper to look at every occupied cell
                    for c in occupied:
                        found.extend(cells[(b, c)])
                    break
                for c in range(c0, c1 + 1):
                    if c in occupied:
                        found.extend(cells[(b, c)])
        return sorted(set(found))

    def blocked(r: dict, g: dict) -> bool:
        return any((min(r["id"], m), max(r["id"], m)) in dismissed for m in g["ids"])

    def place(i: int) -> None:
        g = groups[i]
        g["cell"] = cell_of(g["lat"], g["lon"])
        cells.setdefault(g["cell"], []).append(i)
        rows_index.setdefault(g["cell"][0], set()).add(g["cell"][1])

    def lift(i: int) -> None:
        g = groups[i]
        cells[g["cell"]].remove(i)
        if not cells[g["cell"]]:
            del cells[g["cell"]]
            rows_index[g["cell"][0]].discard(g["cell"][1])

    for r in eligible:
        candidates = candidates_near(r["lat"], r["lon"]) if use_grid else range(len(groups))
        best, best_dist = None, None
        for i in candidates:
            g = groups[i]
            if len(g["items"]) >= max_group or blocked(r, g):
                continue
            d = distance_m(r["lat"], r["lon"], g["lat"], g["lon"])
            if d <= radius_m and (best is None or d < best_dist):
                best, best_dist = i, d
        if best is None:
            groups.append({"lat": r["lat"], "lon": r["lon"], "items": [r], "ids": {r["id"]}, "cell": None})
            place(len(groups) - 1)
        else:
            g = groups[best]
            g["items"].append(r)
            g["ids"].add(r["id"])
            n = len(g["items"])
            lift(best)
            g["lat"] += (r["lat"] - g["lat"]) / n
            g["lon"] += (r["lon"] - g["lon"]) / n
            place(best)                                              # the centre moved: file it under its new cell
    return [g["items"] for g in groups if len(g["items"]) >= 2]
