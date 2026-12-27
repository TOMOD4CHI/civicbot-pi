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


# ------------------------------------------------------------------ stats
def test_stats_ignore_rejected_rows(repo):
    for i in range(3):
        repo.set_address(repo.insert(model_det(37.0 + i * 1e-5, 9.0)), "1 Rue A", "Rue A", "Bizerte", "cache")
    bad = repo.insert(model_det(37.0, 9.00001))
    repo.set_address(bad, "1 Rue B", "Rue B", "Bizerte", "cache")
    repo.set_status(bad, "rejected")
    rows = repo.list(include_rejected=True)                 # the function must be right even when handed rejected rows
    assert len(rows) == 4
    st = compute_stats(rows, radius_m=15, warning_min=2, critical_min=3)
    assert st["totals"]["total"] == 3 and st["totals"]["today"] == 3 and st["totals"]["open"] == 3
    assert st["by_status"] == {"new": 3}
    assert sum(st["by_hour"]) == 3 and sum(p["count"] for p in st["per_day"]) == 3
    assert [r["road"] for r in st["top_roads"]] == ["Rue A"]


def test_zone_made_only_of_rejected_rows_disappears(repo):
    ids = [repo.insert(model_det(37.0, 9.0 + i * 1e-6)) for i in range(3)]
    rows = lambda: repo.list(include_rejected=True)
    assert compute_stats(rows(), 15, 2, 3)["totals"]["critical_zones"] == 1
    for i in ids:
        repo.set_status(i, "rejected")
    st = compute_stats(rows(), 15, 2, 3)
    assert st["totals"]["critical_zones"] == 0 and st["totals"]["warning_zones"] == 0 and st["totals"]["total"] == 0


# ------------------------------------------------------------------ API
def post(client, body):
    r = client.post("/api/detections", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_patch_rejected_returns_the_row_with_reviewed_at(client):
    i = post(client, model_det())
    r = client.patch(f"/api/detections/{i}", json={"status": "rejected"})
    assert r.status_code == 200 and r.json()["status"] == "rejected" and r.json()["reviewed_at"] is not None
    r = client.patch(f"/api/detections/{i}", json={"status": "new"})
    assert r.json()["status"] == "new" and r.json()["reviewed_at"] is None


def test_patch_errors(client):
    i = post(client, model_det())
    assert client.patch(f"/api/detections/{i}", json={"status": "maybe"}).status_code == 422
    assert client.patch("/api/detections/9999", json={"status": "rejected"}).status_code == 404


def test_rejected_leave_the_list_hotspots_and_stats(client):
    ids = [post(client, model_det(37.0, 9.0)) for _ in range(3)]
    assert len(client.get("/api/hotspots").json()) == 1
    for i in ids:
        client.patch(f"/api/detections/{i}", json={"status": "rejected"})
    assert client.get("/api/detections").json() == []
    assert client.get("/api/hotspots").json() == []
    st = client.get("/api/stats").json()
    assert st["totals"]["total"] == 0 and st["by_status"] == {}
    assert [d["id"] for d in client.get("/api/detections?status=rejected").json()] == ids[::-1]


def test_list_review_pending_filter(client):
    a = post(client, model_det())
    post(client, det(trigger="manual"))
    c = post(client, model_det())
    client.patch(f"/api/detections/{c}", json={"status": "confirmed"})
    assert [d["id"] for d in client.get("/api/detections?review=pending").json()] == [a]
    assert client.get("/api/detections?review=bogus").status_code == 422


def test_queue_endpoint_shape_order_and_total(client):
    first = post(client, model_det())
    post(client, det(trigger="manual"))
    second = post(client, model_det())
    body = client.get("/api/review/queue").json()
    assert body["total"] == 2 and [d["id"] for d in body["items"]] == [first, second]
    assert body["items"][0]["bbox"] == [10, 20, 110, 90] and body["items"][0]["reviewed_at"] is None
    client.patch(f"/api/detections/{first}", json={"status": "rejected"})
    body = client.get("/api/review/queue").json()
    assert body["total"] == 1 and [d["id"] for d in body["items"]] == [second]


def test_queue_empty_and_paging(client):
    assert client.get("/api/review/queue").json() == {"total": 0, "items": []}
    ids = [post(client, model_det()) for _ in range(5)]
    page = client.get("/api/review/queue?limit=2&offset=2").json()
    assert page["total"] == 5 and [d["id"] for d in page["items"]] == ids[2:4]


@pytest.mark.parametrize("q", ["limit=0", "limit=101", "offset=-1", "limit=abc"])
def test_queue_bounds(client, q):
    assert client.get(f"/api/review/queue?{q}").status_code == 422


def test_review_page_and_its_assets_are_served(client):
    page = client.get("/review")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert "/js/review.js" in page.text
    assert client.get("/js/review.js").status_code == 200


def test_rejecting_confirmed_or_fixed_detections_removes_them_everywhere(client):
    """Edge case 8: a wrong pin can be rejected after it was already confirmed or fixed."""
    ids = [post(client, model_det(37.0, 9.0 + i * 1e-6)) for i in range(3)]
    client.patch(f"/api/detections/{ids[0]}", json={"status": "confirmed"})
    client.patch(f"/api/detections/{ids[1]}", json={"status": "confirmed"})
    client.patch(f"/api/detections/{ids[2]}", json={"status": "fixed"})
    assert client.get("/api/stats").json()["totals"]["total"] == 3
    assert len(client.get("/api/hotspots?include_fixed=true").json()) == 1
    for i in ids:
        assert client.patch(f"/api/detections/{i}", json={"status": "rejected"}).json()["status"] == "rejected"
    st = client.get("/api/stats").json()
    assert st["totals"]["total"] == 0 and st["by_status"] == {} and st["totals"]["confirmed"] == 0 and st["totals"]["fixed"] == 0
    assert client.get("/api/hotspots?include_fixed=true").json() == []
    assert client.get("/api/detections").json() == []


# ------------------------------------------------------------------ export (labelled data)
def test_export_has_only_reviewed_model_rows_with_labels(client):
    keep = post(client, {**model_det(), "confidence": 0.9, "bbox": [1, 2, 3, 4]})
    bad = post(client, model_det())
    pending = post(client, model_det())
    fixed = post(client, model_det())
    manual = post(client, det(trigger="manual"))
    client.patch(f"/api/detections/{keep}", json={"status": "confirmed"})
    client.patch(f"/api/detections/{bad}", json={"status": "rejected"})
    client.patch(f"/api/detections/{fixed}", json={"status": "fixed"})
    rows = client.get("/api/review/export").json()
    assert [(r["id"], r["label"]) for r in rows] == [(keep, "pothole"), (bad, "not_pothole")]
    assert rows[0]["bbox"] == [1, 2, 3, 4] and rows[0]["confidence"] == 0.9
    assert {r["id"] for r in rows}.isdisjoint({pending, fixed, manual})
    assert set(rows[0]) == {"id", "label", "bbox", "confidence", "image_url", "reviewed_at"}


def test_export_image_url_and_empty(client):
    assert client.get("/api/review/export").json() == []
    i = post(client, {**model_det(), "image_b64": __import__("base64").b64encode(JPEG).decode()})
    client.patch(f"/api/detections/{i}", json={"status": "rejected"})
    assert client.get("/api/review/export").json()[0]["image_url"] == f"/images/{i}.jpg"


@pytest.mark.parametrize("q", ["limit=0", "limit=50001"])
def test_export_limit_bounds(client, q):
    assert client.get(f"/api/review/export?{q}").status_code == 422
