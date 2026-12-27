"""Duplicate reports: merged rows are hidden, reports / last_seen_at, merge / unmerge / dismiss, API, stats."""
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from potholepi_server.config import Settings
from potholepi_server.db import Database
from potholepi_server.main import create_app
from potholepi_server.repositories.detections import DetectionRepository
from potholepi_server.services.stats import compute_stats


def det(lat=37.0, lon=9.0, **kw):
    d = {"lat": lat, "lon": lon, "source": "car_gps", "device_id": "test", "trigger": "model",
         "confidence": 0.8, "bbox": [10, 20, 110, 90], "distance_m": 0.5}
    d.update(kw)
    return d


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


def link(db, child, primary):
    """Merge by hand (the merge() method is tested separately)."""
    with db.connect() as c:
        c.execute("UPDATE detections SET duplicate_of=? WHERE id=?", (primary, child))


def tables(path):
    with sqlite3.connect(path) as c:
        return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def columns(path):
    with sqlite3.connect(path) as c:
        return {r[1] for r in c.execute("PRAGMA table_info(detections)")}


# ------------------------------------------------------------------ migration
def test_fresh_database_has_the_merge_schema(tmp_path):
    Database(tmp_path / "fresh.db").init()
    assert "duplicate_of" in columns(tmp_path / "fresh.db") and "merge_dismissed" in tables(tmp_path / "fresh.db")


OLD_TABLE = ("CREATE TABLE detections (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, "
             "captured_at TEXT, device_id TEXT, lat REAL NOT NULL, lon REAL NOT NULL, source TEXT NOT NULL, "
             "accuracy_m REAL, hdop REAL, sats INTEGER, speed_kmh REAL, trigger TEXT NOT NULL DEFAULT 'manual', "
             "confidence REAL, bbox TEXT, severity TEXT, image_path TEXT, address TEXT, road TEXT, city TEXT, "
             "address_source TEXT, geocode_tries INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'new')")


def test_old_database_is_migrated_twice_without_losing_rows(tmp_path):
    old = tmp_path / "old.db"
    with sqlite3.connect(old) as c:
        c.execute(OLD_TABLE)
        c.execute("INSERT INTO detections (created_at, lat, lon, source, status) VALUES (1.0, 37, 9, 'car_gps', 'confirmed')")
    Database(old).init()
    Database(old).init()
    assert {"duplicate_of", "reviewed_at", "distance_m"} <= columns(old) and "merge_dismissed" in tables(old)
    got = DetectionRepository(Database(old)).get(1)
    assert got["status"] == "confirmed" and got["duplicate_of"] is None and got["reports"] == 1


# ------------------------------------------------------------------ merged rows are hidden
def test_merged_rows_leave_list_queue_count_and_export(db, repo):
    primary = repo.insert(det(), created_at=10.0)
    child = repo.insert(det(), created_at=20.0)
    other = repo.insert(det(37.5), created_at=30.0)
    link(db, child, primary)
    assert {d["id"] for d in repo.list()} == {primary, other}
    assert [d["id"] for d in repo.pending_queue()] == [primary, other]
    assert repo.count_pending() == 2
    for i in (primary, child):
        repo.set_status(i, "confirmed")
    assert [d["id"] for d in repo.reviewed_model_rows()] == [primary]


def test_a_merged_row_can_still_be_read_by_id_and_knows_its_primary(db, repo):
    primary = repo.insert(det())
    child = repo.insert(det())
    link(db, child, primary)
    got = repo.get(child)
    assert got["duplicate_of"] == primary and got["reports"] == 1


# ------------------------------------------------------------------ reports / last_seen_at
def test_reports_and_last_seen_at(db, repo):
    a = repo.insert(det(), created_at=100.0)
    b = repo.insert(det(), created_at=300.0)
    c = repo.insert(det(), created_at=200.0)
    lone = repo.insert(det(38.0), created_at=50.0)
    link(db, b, a)
    link(db, c, a)
    got = repo.get(a)
    assert got["reports"] == 3 and got["last_seen_at"] == 300.0 and got["duplicate_of"] is None
    assert repo.get(lone)["reports"] == 1 and repo.get(lone)["last_seen_at"] == 50.0
    listed = {d["id"]: d for d in repo.list()}
    assert listed[a]["reports"] == 3 and listed[a]["last_seen_at"] == 300.0


# ------------------------------------------------------------------ merge
from potholepi_server.repositories.detections import MergeConflict, TooFewIds, UnknownDetection  # noqa: E402


def snapshot(db):
    with db.connect() as c:
        return [tuple(r) for r in c.execute("SELECT id, status, duplicate_of, reviewed_at FROM detections ORDER BY id")]


def test_merge_makes_the_oldest_the_primary(repo):
    young = repo.insert(det(), created_at=300.0)
    old = repo.insert(det(), created_at=100.0)
    mid = repo.insert(det(), created_at=200.0)
    assert repo.merge([young, old, mid]) == old
    assert repo.get(old)["reports"] == 3 and repo.get(old)["last_seen_at"] == 300.0
    assert repo.get(young)["duplicate_of"] == old and repo.get(mid)["duplicate_of"] == old
    assert [d["id"] for d in repo.list()] == [old]


def test_merge_ties_on_created_at_are_decided_by_id(repo):
    a = repo.insert(det(), created_at=100.0)
    b = repo.insert(det(), created_at=100.0)
    assert repo.merge([b, a]) == a


def test_group_is_confirmed_when_any_member_is(repo):
    a = repo.insert(det(), created_at=1.0)
    b = repo.insert(det(), created_at=2.0)
    repo.set_status(b, "confirmed")
    stamp = repo.get(b)["reviewed_at"]
    repo.merge([a, b])
    got = repo.get(a)
    assert got["status"] == "confirmed" and got["reviewed_at"] == stamp


def test_group_stays_new_when_nobody_is_confirmed(repo):
    a = repo.insert(det(), created_at=1.0)
    b = repo.insert(det(), created_at=2.0)
    repo.merge([a, b])
    assert repo.get(a)["status"] == "new" and repo.get(a)["reviewed_at"] is None


def test_merge_takes_a_pending_report_out_of_the_queue(repo):
    a = repo.insert(det(), created_at=1.0)
    b = repo.insert(det(), created_at=2.0)
    assert repo.count_pending() == 2
    repo.merge([a, b])
    assert repo.count_pending() == 1 and [d["id"] for d in repo.pending_queue()] == [a]


@pytest.mark.parametrize("ids", [[], [1], [1, 1], [2, 2, 2]])
def test_merge_needs_two_distinct_ids(db, repo, ids):
    repo.insert(det())
    before = snapshot(db)
    with pytest.raises(TooFewIds):
        repo.merge(ids)
    assert snapshot(db) == before


def test_unknown_id_merges_nothing(db, repo):
    a = repo.insert(det())
    b = repo.insert(det())
    before = snapshot(db)
    with pytest.raises(UnknownDetection) as e:
        repo.merge([a, b, 999])
    assert e.value.ids == [999] and snapshot(db) == before


@pytest.mark.parametrize("bad", ["rejected", "fixed"])
def test_rejected_or_fixed_blocks_the_merge(db, repo, bad):
    a = repo.insert(det())
    b = repo.insert(det())
    repo.set_status(b, bad)
    before = snapshot(db)
    with pytest.raises(MergeConflict):
        repo.merge([a, b])
    assert snapshot(db) == before


def test_a_merged_ids_resolves_to_its_primary_and_all_in_one_group_is_a_no_op(db, repo):
    a = repo.insert(det(), created_at=1.0)
    b = repo.insert(det(), created_at=2.0)
    c = repo.insert(det(), created_at=3.0)
    repo.merge([a, b])
    before = snapshot(db)
    assert repo.merge([a, b]) == a and snapshot(db) == before                # both already together
    assert repo.merge([b, c]) == a                                           # b resolves to its primary a
    assert repo.get(c)["duplicate_of"] == a and repo.get(a)["reports"] == 3


def test_merging_two_groups_repoints_everything_to_one_primary_without_chains(db, repo):
    a, b, c, d = (repo.insert(det(), created_at=float(i)) for i in (1, 2, 3, 4))
    repo.merge([a, b])
    repo.merge([c, d])
    assert repo.merge([b, d]) == a                                           # resolves to primaries a and c; a is older
    rows = {r[0]: r[2] for r in snapshot(db)}
    assert rows == {a: None, b: a, c: a, d: a}
    assert repo.get(a)["reports"] == 4


def test_a_confirmed_group_member_confirms_the_merged_group(repo):
    a = repo.insert(det(), created_at=1.0)
    b = repo.insert(det(), created_at=2.0)
    c = repo.insert(det(), created_at=3.0)
    repo.set_status(c, "confirmed")
    repo.merge([b, c])                                                       # group {b, c}: b becomes confirmed
    repo.merge([a, b])                                                       # a (new) joins a confirmed group
    assert repo.get(a)["status"] == "confirmed"


# ------------------------------------------------------------------ dismiss
def test_dismiss_records_every_pair_once_and_is_idempotent(repo):
    a, b, c = (repo.insert(det()) for _ in range(3))
    repo.dismiss([c, a, b])
    repo.dismiss([a, b])
    assert repo.dismissed_pairs() == {(a, b), (a, c), (b, c)}


def test_dismiss_unknown_id(repo):
    a = repo.insert(det())
    with pytest.raises(UnknownDetection):
        repo.dismiss([a, 999])
    assert repo.dismissed_pairs() == set()


# ------------------------------------------------------------------ unmerge
def test_unmerge_a_merged_report_detaches_only_that_one(repo):
    a, b, c = (repo.insert(det(), created_at=float(i)) for i in (1, 2, 3))
    repo.merge([a, b, c])
    repo.unmerge(c)
    assert repo.get(c)["duplicate_of"] is None and repo.get(b)["duplicate_of"] == a
    assert repo.get(a)["reports"] == 2
    assert repo.dismissed_pairs() == {(a, c), (b, c)}                        # not suggested again at once


def test_unmerge_a_primary_dissolves_the_group_and_pending_reports_return_to_the_queue(repo):
    a, b, c = (repo.insert(det(), created_at=float(i)) for i in (1, 2, 3))
    repo.merge([a, b, c])
    assert repo.count_pending() == 1
    repo.unmerge(a)
    assert all(repo.get(i)["duplicate_of"] is None for i in (a, b, c))
    assert repo.count_pending() == 3
    assert repo.dismissed_pairs() == {(a, b), (a, c), (b, c)}


def test_unmerge_keeps_each_reports_own_status(repo):
    a, b = repo.insert(det(), created_at=1.0), repo.insert(det(), created_at=2.0)
    repo.set_status(b, "confirmed")
    repo.merge([a, b])                                                       # a becomes confirmed too
    repo.unmerge(b)
    assert repo.get(b)["status"] == "confirmed" and repo.get(a)["status"] == "confirmed"


def test_unmerge_a_standalone_report_changes_nothing(db, repo):
    a = repo.insert(det())
    before = snapshot(db)
    repo.unmerge(a)
    assert snapshot(db) == before and repo.dismissed_pairs() == set()


def test_unmerge_unknown_id(repo):
    with pytest.raises(UnknownDetection):
        repo.unmerge(999)


# ------------------------------------------------------------------ delete
def test_deleting_a_primary_frees_its_reports(repo):
    a, b, c = (repo.insert(det(), created_at=float(i)) for i in (1, 2, 3))
    repo.merge([a, b, c])
    repo.dismiss([b, c])
    repo.delete(a)
    assert repo.get(b)["duplicate_of"] is None and repo.get(c)["duplicate_of"] is None
    assert {d["id"] for d in repo.list()} == {b, c}


def test_deleting_a_merged_report_leaves_the_group(repo):
    a, b, c = (repo.insert(det(), created_at=float(i)) for i in (1, 2, 3))
    repo.merge([a, b, c])
    repo.delete(c)
    assert repo.get(a)["reports"] == 2


# ------------------------------------------------------------------ stats
def test_stats_count_a_merged_group_once(repo):
    for i in range(3):
        repo.insert(det(37.0 + i * 1e-6, 9.0), created_at=time.time() - 10 + i)
    rows = repo.list(include_merged=True)
    assert compute_stats(rows, 15, 3, 5)["totals"]["warning_zones"] == 1
    repo.merge([r["id"] for r in rows])
    st = compute_stats(repo.list(include_merged=True), 15, 3, 5)        # even when handed the merged rows too
    assert st["totals"]["total"] == 1 and st["totals"]["warning_zones"] == 0 and st["by_status"] == {"new": 1}
    assert sum(st["by_hour"]) == 1 and sum(p["count"] for p in st["per_day"]) == 1


# ------------------------------------------------------------------ API helpers
M_PER_DEG = 111_194.9


def post(client, **kw):
    north = kw.pop("north_m", 0.0)
    r = client.post("/api/detections", json=det(37.0 + north / M_PER_DEG, 9.0, **kw))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def merge(client, ids):
    return client.post("/api/detections/merge", json={"ids": ids})


# ------------------------------------------------------------------ API: merge
def test_merge_returns_the_primary_with_its_group(client):
    a, b, c = post(client), post(client, north_m=2), post(client, north_m=4)
    r = merge(client, [c, a, b])
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == a and body["reports"] == 3 and body["duplicate_of"] is None and body["last_seen_at"] >= body["created_at"]
    assert client.get(f"/api/detections/{b}").json()["duplicate_of"] == a
    assert [d["id"] for d in client.get("/api/detections").json()] == [a]


@pytest.mark.parametrize("ids", [[], [1], [1, 1]])
def test_merge_needs_two_distinct_ids_422(client, ids):
    post(client)
    assert merge(client, ids).status_code == 422


def test_merge_bad_body_422(client):
    assert client.post("/api/detections/merge", json={"ids": "1,2"}).status_code == 422
    assert client.post("/api/detections/merge", json={}).status_code == 422


def test_merge_unknown_id_404_and_nothing_changes(client):
    a, b = post(client), post(client)
    assert merge(client, [a, b, 999]).status_code == 404
    assert client.get(f"/api/detections/{b}").json()["duplicate_of"] is None


@pytest.mark.parametrize("status", ["rejected", "fixed"])
def test_merge_with_a_rejected_or_fixed_report_409(client, status):
    a, b = post(client), post(client)
    client.patch(f"/api/detections/{b}", json={"status": status})
    assert merge(client, [a, b]).status_code == 409
    assert client.get(f"/api/detections/{a}").json()["reports"] == 1


def test_merge_is_idempotent(client):
    a, b = post(client), post(client, north_m=2)
    assert merge(client, [a, b]).status_code == 200
    again = merge(client, [b, a])
    assert again.status_code == 200 and again.json()["id"] == a and again.json()["reports"] == 2


# ------------------------------------------------------------------ API: unmerge
def test_unmerge_a_report_and_a_primary(client):
    a, b, c = post(client), post(client, north_m=2), post(client, north_m=4)
    merge(client, [a, b, c])
    r = client.post(f"/api/detections/{c}/unmerge")
    assert r.status_code == 200 and r.json()["duplicate_of"] is None and r.json()["id"] == c
    assert client.get(f"/api/detections/{a}").json()["reports"] == 2
    r = client.post(f"/api/detections/{a}/unmerge")
    assert r.status_code == 200 and r.json()["reports"] == 1
    assert client.get(f"/api/detections/{b}").json()["duplicate_of"] is None


def test_unmerge_standalone_200_and_unknown_404(client):
    a = post(client)
    assert client.post(f"/api/detections/{a}/unmerge").status_code == 200
    assert client.post("/api/detections/999/unmerge").status_code == 404


# ------------------------------------------------------------------ API: merged groups in lists, zones, stats
def test_three_reports_of_one_pothole_are_one_pothole_everywhere(client):
    ids = [post(client, north_m=i) for i in range(3)]
    assert len(client.get("/api/hotspots").json()) == 1                      # three reports = a warning zone
    merge(client, ids)
    assert client.get("/api/hotspots").json() == []
    st = client.get("/api/stats").json()
    assert st["totals"]["total"] == 1 and st["by_status"] == {"new": 1}
    assert client.get("/api/review/queue").json()["total"] == 1
    client.post(f"/api/detections/{ids[0]}/unmerge")
    assert len(client.get("/api/hotspots").json()) == 1 and client.get("/api/stats").json()["totals"]["total"] == 3


def test_rejecting_the_primary_hides_the_group_and_undo_brings_it_back(client):
    a, b = post(client), post(client, north_m=2)
    merge(client, [a, b])
    client.patch(f"/api/detections/{a}", json={"status": "rejected"})
    assert client.get("/api/detections").json() == [] and client.get("/api/stats").json()["totals"]["total"] == 0
    client.patch(f"/api/detections/{a}", json={"status": "new"})
    assert [d["id"] for d in client.get("/api/detections").json()] == [a]
    assert client.get("/api/stats").json()["totals"]["total"] == 1


def test_deleting_a_primary_through_the_api_frees_its_reports(client):
    a, b = post(client), post(client, north_m=2)
    merge(client, [a, b])
    assert client.delete(f"/api/detections/{a}").status_code == 204
    assert [d["id"] for d in client.get("/api/detections").json()] == [b]


# ------------------------------------------------------------------ API: suggestions
def groups(client, q=""):
    r = client.get(f"/api/review/duplicates{q}")
    assert r.status_code == 200, r.text
    return r.json()


def test_no_suggestions(client):
    assert groups(client) == {"total": 0, "groups": []}
    post(client)
    assert groups(client)["total"] == 0


def test_close_reports_are_suggested_far_ones_are_not(client):
    a, b = post(client), post(client, north_m=3)
    post(client, north_m=60)
    body = groups(client)
    assert body["total"] == 1
    g = body["groups"][0]
    assert g["ids"] == [a, b] and [i["id"] for i in g["items"]] == [a, b]
    assert 36.99 < g["lat"] < 37.01 and 0 < g["spread_m"] < 3 and g["items"][0]["bbox"] == [10, 20, 110, 90]


def test_rejected_and_fixed_reports_are_left_out_of_suggestions(client):
    a, b, c, d = post(client), post(client, north_m=1), post(client, north_m=2), post(client, north_m=3)
    client.patch(f"/api/detections/{b}", json={"status": "rejected"})
    client.patch(f"/api/detections/{c}", json={"status": "fixed"})
    body = groups(client)
    assert body["total"] == 1 and body["groups"][0]["ids"] == [a, d]


def test_manual_reports_with_a_good_position_are_suggested_but_poor_accuracy_is_not(client):
    car = post(client)
    good = post(client, north_m=2, trigger="manual", source="phone_gps", accuracy_m=5)
    post(client, north_m=1, trigger="manual", source="phone_gps", accuracy_m=40)
    assert groups(client)["groups"][0]["ids"] == [car, good]


def test_a_merged_group_is_not_suggested_again(client):
    a, b = post(client), post(client, north_m=2)
    assert groups(client)["total"] == 1
    merge(client, [a, b])
    assert groups(client)["total"] == 0


def test_a_new_report_near_a_merged_group_is_suggested_for_it(client):
    a, b = post(client), post(client, north_m=2)
    merge(client, [a, b])
    c = post(client, north_m=1)
    g = groups(client)["groups"][0]
    assert g["ids"] == [a, c] and g["items"][0]["reports"] == 2


def test_dismiss_hides_the_suggestion_and_a_new_report_can_start_another(client):
    a, b = post(client), post(client, north_m=2)
    assert client.post("/api/review/duplicates/dismiss", json={"ids": [a, b]}).status_code == 204
    assert client.post("/api/review/duplicates/dismiss", json={"ids": [a, b]}).status_code == 204      # idempotent
    assert groups(client)["total"] == 0
    c = post(client, north_m=1)
    g = groups(client)["groups"]
    assert len(g) == 1 and c in g[0]["ids"] and not {a, b} <= set(g[0]["ids"])


def test_dismiss_unknown_id_404_and_bad_body_422(client):
    a = post(client)
    assert client.post("/api/review/duplicates/dismiss", json={"ids": [a, 999]}).status_code == 404
    assert client.post("/api/review/duplicates/dismiss", json={"ids": "x"}).status_code == 422


def test_split_does_not_bring_the_same_suggestion_back(client):
    a, b = post(client), post(client, north_m=2)
    merge(client, [a, b])
    client.post(f"/api/detections/{b}/unmerge")
    assert groups(client)["total"] == 0


def test_suggestions_paging_and_bounds(client):
    for k in range(3):                                                       # three pairs, far from each other
        post(client, north_m=100 * k)
        post(client, north_m=100 * k + 2)
    assert groups(client)["total"] == 3
    page = groups(client, "?limit=1&offset=1")
    assert page["total"] == 3 and len(page["groups"]) == 1
    for q in ("limit=0", "limit=101", "offset=-1"):
        assert client.get(f"/api/review/duplicates?{q}").status_code == 422


def test_the_radius_is_a_setting(tmp_path):
    s = Settings(DATA_DIR=str(tmp_path), GEOCODE_ENABLED=False, DUPLICATE_RADIUS_M=1.0)
    with TestClient(create_app(s)) as c:
        post(c)
        post(c, north_m=3)
        assert groups(c)["total"] == 0


# ------------------------------------------------------------------ concurrency: validate under the write lock
def test_merge_waits_for_a_concurrent_writer_and_then_sees_its_changes(tmp_path):
    """Another request rejects #b while merge() is starting. merge() must not validate on the old data."""
    import threading

    db = Database(tmp_path / "c.db")
    db.init()
    repo = DetectionRepository(db)
    a, b = repo.insert(det(), created_at=1.0), repo.insert(det(), created_at=2.0)

    other = sqlite3.connect(db.path, timeout=10, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")                                     # the "other tab" holds the write lock
    other.execute("UPDATE detections SET status='rejected' WHERE id=?", (b,))
    result = {}

    def run():
        try:
            result["primary"] = repo.merge([a, b])
        except Exception as e:                                           # noqa: BLE001
            result["error"] = e

    t = threading.Thread(target=run)
    t.start()
    t.join(0.4)
    assert t.is_alive(), "merge() should be waiting for the write lock"
    other.execute("COMMIT")
    t.join(5)
    other.close()
    assert isinstance(result.get("error"), MergeConflict), result       # it saw the committed rejection
    assert repo.get(b)["duplicate_of"] is None


# ------------------------------------------------------------------ request validation and settings
def test_merge_and_dismiss_reject_bad_id_lists(client):
    a = client.post("/api/detections", json=det()).json()["id"]
    for path in ("/api/detections/merge", "/api/review/duplicates/dismiss"):
        for ids in ([a, 10 ** 30], [0, a], [-1, a], list(range(1, 52)), "x", [a, 1.5]):
            r = client.post(path, json={"ids": ids})
            assert r.status_code == 422, (path, ids, r.status_code)


def test_a_nonsense_radius_setting_does_not_break_the_suggestions(tmp_path):
    from fastapi.testclient import TestClient
    from potholepi_server.config import Settings
    from potholepi_server.main import create_app
    for radius in (0.0, -3.0):
        s = Settings(DATA_DIR=str(tmp_path / str(radius)), GEOCODE_ENABLED=False, DUPLICATE_RADIUS_M=radius)
        with TestClient(create_app(s)) as c:
            c.post("/api/detections", json=det())
            r = c.get("/api/review/duplicates")
            assert r.status_code == 200 and r.json() == {"total": 0, "groups": []}


def test_a_fixed_primary_blocks_merging_more_reports_into_its_group(db, repo):
    a, b, c = (repo.insert(det(), created_at=float(i)) for i in (1, 2, 3))
    repo.merge([a, b])
    repo.set_status(a, "fixed")
    before = snapshot(db)
    with pytest.raises(MergeConflict):
        repo.merge([b, c])                                  # b resolves to its fixed primary a
    assert snapshot(db) == before
