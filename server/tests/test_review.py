"""Review queue: reviewed_at + rejected status (data layer), queue, stats and API behaviour."""
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from potholepi_server.config import Settings
from potholepi_server.db import Database
from potholepi_server.main import create_app
from potholepi_server.repositories.detections import DetectionRepository
from potholepi_server.services.stats import compute_stats

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100 + b"\xff\xd9"


def det(lat=37.0, lon=9.0, **kw):
    d = {"lat": lat, "lon": lon, "source": "car_gps", "device_id": "test"}
    d.update(kw)
    return d


def model_det(lat=37.0, lon=9.0, **kw):
    return det(lat, lon, trigger="model", confidence=0.8, bbox=[10, 20, 110, 90], distance_m=0.5, **kw)


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    d.init()
    return d


@pytest.fixture
def repo(db):
    return DetectionRepository(db)


@pytest.fixture
def settings(tmp_path):
    return Settings(DATA_DIR=str(tmp_path), GEOCODE_ENABLED=False)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c


def columns(path):
    with sqlite3.connect(path) as c:
        return {r[1] for r in c.execute("PRAGMA table_info(detections)")}


# ------------------------------------------------------------------ migration
def test_fresh_database_has_reviewed_at(tmp_path):
    Database(tmp_path / "fresh.db").init()
    assert "reviewed_at" in columns(tmp_path / "fresh.db")


OLD_TABLE = ("CREATE TABLE detections (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, "
             "captured_at TEXT, device_id TEXT, lat REAL NOT NULL, lon REAL NOT NULL, source TEXT NOT NULL, "
             "accuracy_m REAL, hdop REAL, sats INTEGER, speed_kmh REAL, trigger TEXT NOT NULL DEFAULT 'manual', "
             "confidence REAL, bbox TEXT, severity TEXT, image_path TEXT, address TEXT, road TEXT, city TEXT, "
             "address_source TEXT, geocode_tries INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'new')")


def test_old_database_is_migrated_without_losing_rows_and_twice_is_safe(tmp_path):
    old = tmp_path / "old.db"
    with sqlite3.connect(old) as c:
        c.execute(OLD_TABLE)
        c.execute("INSERT INTO detections (created_at, lat, lon, source, status) VALUES (1.0, 37, 9, 'car_gps', 'confirmed')")
    Database(old).init()
    Database(old).init()                                    # second start must not fail
    assert {"reviewed_at", "distance_m"} <= columns(old)
    got = DetectionRepository(Database(old)).get(1)
    assert got["status"] == "confirmed" and got["reviewed_at"] is None


# ------------------------------------------------------------------ reviewed_at
def test_rejecting_sets_reviewed_at(repo):
    i = repo.insert(model_det())
    before = time.time()
    assert repo.set_status(i, "rejected") is True
    got = repo.get(i)
    assert got["status"] == "rejected" and before <= got["reviewed_at"] <= time.time()


def test_confirming_sets_reviewed_at(repo):
    i = repo.insert(model_det())
    repo.set_status(i, "confirmed")
    assert repo.get(i)["reviewed_at"] is not None


def test_back_to_new_clears_reviewed_at(repo):
    i = repo.insert(model_det())
    repo.set_status(i, "rejected")
    repo.set_status(i, "new")
    got = repo.get(i)
    assert got["status"] == "new" and got["reviewed_at"] is None


def test_fixed_leaves_reviewed_at_alone(repo):
    i = repo.insert(model_det())
    repo.set_status(i, "confirmed")
    stamp = repo.get(i)["reviewed_at"]
    repo.set_status(i, "fixed")
    assert repo.get(i)["reviewed_at"] == stamp
    j = repo.insert(model_det())                            # fixed without a review stays unreviewed
    repo.set_status(j, "fixed")
    assert repo.get(j)["reviewed_at"] is None


def test_set_status_unknown_id_is_false(repo):
    assert repo.set_status(999, "rejected") is False


# ------------------------------------------------------------------ list
def test_list_hides_rejected_by_default(repo):
    keep = repo.insert(model_det())
    gone = repo.insert(model_det())
    repo.set_status(gone, "rejected")
    assert [d["id"] for d in repo.list()] == [keep]


def test_list_can_ask_for_rejected(repo):
    keep = repo.insert(model_det())
    gone = repo.insert(model_det())
    repo.set_status(gone, "rejected")
    assert [d["id"] for d in repo.list(status="rejected")] == [gone]
    assert {d["id"] for d in repo.list(include_rejected=True)} == {keep, gone}


# ------------------------------------------------------------------ queue
def test_queue_is_model_and_new_only_oldest_first(repo):
    a = repo.insert(model_det(), created_at=100.0)
    b = repo.insert(model_det(), created_at=50.0)
    repo.insert(det(trigger="manual"), created_at=10.0)                      # manual report: never queued
    c = repo.insert(model_det(), created_at=200.0)
    repo.set_status(c, "confirmed")                                         # already reviewed
    d = repo.insert(model_det(), created_at=300.0)
    repo.set_status(d, "rejected")
    assert [x["id"] for x in repo.pending_queue()] == [b, a]
    assert repo.count_pending() == 2


def test_queue_paging_and_total_ignore_the_page(repo):
    ids = [repo.insert(model_det(), created_at=float(i)) for i in range(1, 8)]
    assert [x["id"] for x in repo.pending_queue(limit=3)] == ids[:3]
    assert [x["id"] for x in repo.pending_queue(limit=3, offset=3)] == ids[3:6]
    assert [x["id"] for x in repo.pending_queue(limit=3, offset=6)] == ids[6:]
    assert repo.pending_queue(limit=3, offset=50) == []
    assert repo.count_pending() == 7


def test_empty_queue(repo):
    assert repo.pending_queue() == [] and repo.count_pending() == 0
