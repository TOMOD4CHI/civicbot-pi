"""Where data lives: outside the git repo (override with POTHOLE_DATA)."""
from __future__ import annotations

import os
from pathlib import Path

VISION_DIR = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("POTHOLE_DATA", VISION_DIR.parent.parent / "pothole-data")).resolve()
RAW = DATA / "raw"            # downloaded sources, untouched
INTERIM = DATA / "interim"    # converted to YOLO, per source
DATASET = DATA / "dataset"    # final cleaned + split Ultralytics dataset
RUNS = DATA / "runs"          # training runs, weights, exports
REPORTS = DATA / "reports"    # overlays, audits, logs
