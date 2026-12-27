#!/usr/bin/env python3
"""Seed a throw-away data folder for the review page browser check (review_check.js).

    python tests/browser/seed_review.py /tmp/review-data          (from server/, needs Pillow)
    POTHOLEPI_DATA_DIR=/tmp/review-data POTHOLEPI_GEOCODE_ENABLED=0 \
        python -m uvicorn potholepi_server.main:create_app --factory --port 8123
    node tests/browser/review_check.js                             (see the header there)

The folder is wiped first. It holds 7 pending model detections (one with markup in the address, one without
a photo, one whose photo file is missing), a manual report that must never be queued, and one confirmed model
detection (the map popup check rejects it), plus two groups of duplicate reports (ids 10-13).
"""
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PIL import Image, ImageDraw  # noqa: E402

from potholepi_server.config import Settings  # noqa: E402
from potholepi_server.db import Database  # noqa: E402
from potholepi_server.repositories.detections import DetectionRepository  # noqa: E402

data = Path(sys.argv[1]).resolve()
shutil.rmtree(data, ignore_errors=True)
(data / "images").mkdir(parents=True)
for n in (1, 2, 5, 6, 7):
    im = Image.new("RGB", (640, 480), (90, 90, 95))
    d = ImageDraw.Draw(im)
    d.rectangle([100, 200, 300, 320], fill=(30, 30, 30), outline=(250, 250, 0), width=2)   # the "pothole" = bbox
    d.text((20, 20), f"photo {n}", fill=(255, 255, 255))
    im.save(data / "images" / f"{n}.jpg", quality=85)

s = Settings(DATA_DIR=str(data), GEOCODE_ENABLED=False)
db = Database(s.db_path)
db.init()
repo = DetectionRepository(db)
base = dict(source="car_gps", device_id="pothole-car", trigger="model", confidence=0.83,
            bbox=[100, 200, 300, 320], distance_m=0.45)
t0 = time.time() - 1000


def add(i, image, address, **kw):
    n = repo.insert({**base, "lat": 37.27 + i * 1e-4, "lon": 9.87, **kw}, created_at=t0 + i)
    if image:
        repo.set_image(n, image)
    repo.set_address(n, address, address, "Bizerte", "cache")
    return n


add(1, "1.jpg", "Rue de la Paix")
add(2, "2.jpg", '<img src=x onerror="window.__xss=1"><b>bold</b>')
add(3, None, "No photo street")
add(4, "ghost.jpg", "Missing file street")
add(5, "5.jpg", "Avenue 5")
add(6, "6.jpg", "Avenue 6")
add(7, "7.jpg", "Avenue 7")
repo.insert({"lat": 37.3, "lon": 9.8, "source": "phone_gps", "device_id": "phone", "trigger": "manual"}, created_at=t0)
repo.set_status(add(8, None, "Already confirmed"), "confirmed")


def add_confirmed(i, image, address, lat, **kw):
    n = repo.insert({**base, "lat": lat, "lon": 9.87, **kw}, created_at=t0 + i)
    repo.set_image(n, image)
    repo.set_address(n, address, address, "Bizerte", "cache")
    repo.set_status(n, "confirmed")
    return n


# two groups of reports of the same pothole, 2 m apart (ids 10-11 and 12-13): the first is merged, the second dismissed
add_confirmed(10, "5.jpg", '<img src=x onerror="window.__xss2=1">', 37.4000)
add_confirmed(11, "6.jpg", "Rue Pasteur", 37.4000 + 2 / 111195)
add_confirmed(12, "7.jpg", "Avenue Bourguiba", 37.5000)
add_confirmed(13, "1.jpg", "Avenue Bourguiba", 37.5000 + 2 / 111195)
print(f"seeded {data}: {repo.count_pending()} pending")
