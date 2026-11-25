"""
Two-tier object confirmation across frames.

  * candidate: any detection >= candidate_conf  -> the robot slows down
  * confirmed: the same object (IoU-matched track) had a detection >= confirm_conf
    in `hits` of the last `window` frames      -> stop + report, once per object
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field


def iou(a, b) -> float:
    ix1, iy1, ix2, iy2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0:
        return 0.0
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


@dataclass
class Track:
    id: int
    box: tuple
    conf: float
    history: deque
    last_seen: int
    confirmed: bool = False
    reported: bool = False


@dataclass
class FrameResult:
    candidates: list = field(default_factory=list)      # tracks seen this frame (any tier)
    newly_confirmed: list = field(default_factory=list)  # tracks confirmed on this frame -> report once
    confirmed_visible: list = field(default_factory=list)

    @property
    def state(self) -> str:
        if self.confirmed_visible:
            return "confirmed"
        return "candidate" if self.candidates else "clear"


class Confirmer:
    def __init__(self, candidate_conf: float, confirm_conf: float, hits: int = 3, window: int = 5,
                 match_iou: float = 0.3, forget_after: int = 15):
        if not 0 < candidate_conf <= confirm_conf <= 1:
            raise ValueError("need 0 < candidate_conf <= confirm_conf <= 1")
        if not 1 <= hits <= window:
            raise ValueError("need 1 <= hits <= window")
        self.cand, self.conf = candidate_conf, confirm_conf
        self.hits, self.window = hits, window
        self.match_iou, self.forget_after = match_iou, forget_after
        self.tracks: list[Track] = []
        self.frame = 0
        self._next_id = 1

    def update(self, detections) -> FrameResult:
        """`detections`: objects with .box (x1,y1,x2,y2) and .conf, for one frame (in order)."""
        self.frame += 1
        dets = sorted((d for d in detections if d.conf >= self.cand), key=lambda d: -d.conf)
        unmatched = list(self.tracks)
        seen: dict[int, object] = {}
        for d in dets:
            best, best_iou = None, self.match_iou
            for t in unmatched:
                v = iou(t.box, d.box)
                if v >= best_iou:
                    best, best_iou = t, v
            if best is None:
                best = Track(self._next_id, tuple(d.box), d.conf, deque(maxlen=self.window), self.frame)
                self._next_id += 1
                self.tracks.append(best)
            else:
                unmatched.remove(best)
            seen[best.id] = d

        res = FrameResult()
        for t in self.tracks:
            d = seen.get(t.id)
            if d is not None:
                t.box, t.conf, t.last_seen = tuple(d.box), d.conf, self.frame
                t.history.append(d.conf >= self.conf)
                res.candidates.append(t)
            else:
                t.history.append(False)
            if not t.confirmed and sum(t.history) >= self.hits:
                t.confirmed = True
            if t.confirmed and not t.reported:
                t.reported = True
                res.newly_confirmed.append(t)
            if t.confirmed and d is not None:
                res.confirmed_visible.append(t)
        self.tracks = [t for t in self.tracks if self.frame - t.last_seen < self.forget_after]
        return res

    def reset(self) -> None:
        self.tracks.clear()
