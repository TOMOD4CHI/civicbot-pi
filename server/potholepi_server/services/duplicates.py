"""
Suggested duplicate groups: reports that probably describe the same pothole.

Greedy grouping, like the hotspots: reports are taken oldest first, and each joins the nearest group whose
centre is within ``radius_m``; otherwise it starts a new group. On top of that:

  * a group never grows past ``max_group`` reports (a street with a pothole every 6 m must not become one
    30-report suggestion);
  * a report never joins a group that holds a report it was dismissed against ("different potholes");
  * reports whose position is worse than ``max_accuracy_m`` are ignored (matching at 6 m is meaningless for them).

Only groups of two or more are returned. The server never merges on its own: these are suggestions.

``use_grid`` only changes how candidate groups are looked up (latitude bands one radius high: a report within
the radius is at most one band away), never the answer; the tests compare it with a plain scan.
"""
from __future__ import annotations

import math

from .hotspots import distance_m

_M_PER_DEG_LAT = 111_000.0      # slightly under the real 111,195 m, so a band is slightly taller than the radius


def suggest_groups(rows: list[dict], radius_m: float, dismissed: set[tuple[int, int]], max_group: int = 10,
                   max_accuracy_m: float = 15.0, use_grid: bool = True) -> list[list[dict]]:
    eligible = [r for r in rows if r.get("accuracy_m") is None or r["accuracy_m"] <= max_accuracy_m]
    eligible.sort(key=lambda r: (r["created_at"], r["id"]))
    band_deg = radius_m / _M_PER_DEG_LAT

    groups: list[dict] = []                       # {"lat", "lon", "items", "ids", "band"}
    bands: dict[int, list[int]] = {}              # latitude band -> indexes of groups centred in it

    def band_of(lat: float) -> int:
        return math.floor(lat / band_deg)

    def blocked(r: dict, g: dict) -> bool:
        return any((min(r["id"], m), max(r["id"], m)) in dismissed for m in g["ids"])

    for r in eligible:
        if use_grid:
            b = band_of(r["lat"])
            candidates = sorted(i for k in (b - 1, b, b + 1) for i in bands.get(k, ()))
        else:
            candidates = range(len(groups))
        best, best_dist = None, None
        for i in candidates:
            g = groups[i]
            if len(g["items"]) >= max_group or blocked(r, g):
                continue
            d = distance_m(r["lat"], r["lon"], g["lat"], g["lon"])
            if d <= radius_m and (best is None or d < best_dist):
                best, best_dist = i, d
        if best is None:
            groups.append({"lat": r["lat"], "lon": r["lon"], "items": [r], "ids": {r["id"]}, "band": band_of(r["lat"])})
            bands.setdefault(groups[-1]["band"], []).append(len(groups) - 1)
        else:
            g = groups[best]
            g["items"].append(r)
            g["ids"].add(r["id"])
            n = len(g["items"])
            g["lat"] += (r["lat"] - g["lat"]) / n
            g["lon"] += (r["lon"] - g["lon"]) / n
            new_band = band_of(g["lat"])
            if new_band != g["band"]:                                   # the centre moved into another band
                bands[g["band"]].remove(best)
                bands.setdefault(new_band, []).append(best)
                g["band"] = new_band
    return [g["items"] for g in groups if len(g["items"]) >= 2]
