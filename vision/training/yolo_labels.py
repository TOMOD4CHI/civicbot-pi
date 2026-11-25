"""YOLO label lines <-> pixel boxes (one class). Single source of truth for every converter."""
from __future__ import annotations

from pathlib import Path


def to_line(box, w: float, h: float, cls: int = 0) -> str:
    x1, y1, x2, y2 = box
    return f"{cls} {(x1 + x2) / 2 / w:.6f} {(y1 + y2) / 2 / h:.6f} {(x2 - x1) / w:.6f} {(y2 - y1) / h:.6f}"


def from_line(line: str, w: float, h: float) -> tuple[float, float, float, float]:
    _, cx, cy, bw, bh = map(float, line.split())
    return ((cx - bw / 2) * w, (cy - bh / 2) * h, (cx + bw / 2) * w, (cy + bh / 2) * h)


def read(path: Path, w: float, h: float) -> list[tuple[float, float, float, float]]:
    path = Path(path)
    if not path.exists():
        return []
    return [from_line(l, w, h) for l in path.read_text().split("\n") if l.strip()]


def write(path: Path, boxes, w: float, h: float) -> None:
    Path(path).write_text("".join(to_line(b, w, h) + "\n" for b in boxes))
