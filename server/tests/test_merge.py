"""Duplicate reports: merged rows are hidden, reports / last_seen_at, merge / unmerge / dismiss, API, stats."""
import sqlite3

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
