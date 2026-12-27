"""All SQL for the detections table lives here."""
from __future__ import annotations

import json
import time

from ..db import Database

COLUMNS = ("captured_at", "device_id", "lat", "lon", "source", "accuracy_m", "hdop",
           "sats", "speed_kmh", "trigger", "confidence", "bbox", "severity", "distance_m")


class UnknownDetection(Exception):
    def __init__(self, ids):
        super().__init__(f"unknown detection id(s): {ids}")
        self.ids = list(ids)


class MergeConflict(Exception):
    """A rejected or fixed detection cannot be merged (a new report near a fixed pothole is a failed repair)."""


class TooFewIds(Exception):
    """Merging needs at least two distinct detections."""


def row_to_dict(row) -> dict:
    d = dict(row)
    d["bbox"] = json.loads(d["bbox"]) if d.get("bbox") else None
    d["image_url"] = f"/images/{d['image_path']}" if d.get("image_path") else None
    d.pop("image_path", None)
    d.pop("geocode_tries", None)
    return d


class DetectionRepository:
    # every read goes through this SELECT so `reports` and `last_seen_at` are always computed, never stored
    SELECT = ("SELECT d.*, "
              "1 + (SELECT COUNT(*) FROM detections m WHERE m.duplicate_of = d.id) AS reports, "
              "MAX(d.created_at, COALESCE((SELECT MAX(m.created_at) FROM detections m WHERE m.duplicate_of = d.id), "
              "d.created_at)) AS last_seen_at FROM detections d")

    def __init__(self, db: Database):
        self.db = db

    def insert(self, data: dict, created_at: float | None = None) -> int:
        values = {k: data.get(k) for k in COLUMNS}
        if values["bbox"] is not None:
            values["bbox"] = json.dumps(values["bbox"])
        cols = ", ".join(("created_at",) + COLUMNS)
        marks = ", ".join("?" * (len(COLUMNS) + 1))
        with self.db.connect() as c:
            cur = c.execute(f"INSERT INTO detections ({cols}) VALUES ({marks})",
                            (created_at or time.time(), *values.values()))
            return cur.lastrowid

    def set_image(self, det_id: int, image_path: str) -> None:
        with self.db.connect() as c:
            c.execute("UPDATE detections SET image_path=? WHERE id=?", (image_path, det_id))

    def get(self, det_id: int) -> dict | None:
        with self.db.connect() as c:
            row = c.execute(self.SELECT + " WHERE d.id=?", (det_id,)).fetchone()
        return row_to_dict(row) if row else None

    def list(self, since: float | None = None, until: float | None = None,
             source: str | None = None, status: str | None = None,
             limit: int = 5000, include_rejected: bool = False, pending: bool = False,
             include_merged: bool = False) -> list[dict]:
        """Newest first. Rejected ("not a pothole") rows are hidden unless asked for, so the map, the
        statistics and the hotspots stay clean without each of them having to filter.
        Reports merged into another detection are hidden the same way (a merged group is one pothole)."""
        where, args = [], []
        if not include_merged:
            where.append("duplicate_of IS NULL")
        if not include_rejected and status != "rejected":
            where.append("status != 'rejected'")
        if pending:
            where.append(self.PENDING)
        if since is not None:
            where.append("created_at >= ?"); args.append(since)
        if until is not None:
            where.append("created_at <= ?"); args.append(until)
        if source:
            where.append("source = ?"); args.append(source)
        if status:
            where.append("status = ?"); args.append(status)
        sql = self.SELECT
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at DESC LIMIT ?"
        with self.db.connect() as c:
            rows = c.execute(sql, (*args, limit)).fetchall()
        return [row_to_dict(r) for r in rows]

    def set_status(self, det_id: int, status: str) -> bool:
        """reviewed_at is stamped by a decision (confirmed / rejected), cleared by going back to new,
        and left alone by fixed (a repair is not a review)."""
        with self.db.connect() as c:
            if status in ("confirmed", "rejected"):
                cur = c.execute("UPDATE detections SET status=?, reviewed_at=? WHERE id=?",
                                (status, time.time(), det_id))
            elif status == "new":
                cur = c.execute("UPDATE detections SET status=?, reviewed_at=NULL WHERE id=?", (status, det_id))
            else:
                cur = c.execute("UPDATE detections SET status=? WHERE id=?", (status, det_id))
            return cur.rowcount > 0

    # ------------------------------------------------------------ review queue
    PENDING = "trigger = 'model' AND status = 'new' AND duplicate_of IS NULL"   # manual / phone reports are already a human's call

    def pending_queue(self, limit: int = 20, offset: int = 0) -> list[dict]:
        with self.db.connect() as c:
            rows = c.execute(f"{self.SELECT} WHERE {self.PENDING} "
                             "ORDER BY created_at ASC, id ASC LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        return [row_to_dict(r) for r in rows]

    def reviewed_model_rows(self, limit: int = 5000) -> list[dict]:
        """Model detections an admin decided on (confirmed or rejected), oldest decision first."""
        with self.db.connect() as c:
            rows = c.execute(f"{self.SELECT} WHERE trigger = 'model' AND status IN ('confirmed', 'rejected') "
                             "AND duplicate_of IS NULL ORDER BY reviewed_at ASC, id ASC LIMIT ?", (limit,)).fetchall()
        return [row_to_dict(r) for r in rows]

    def count_pending(self) -> int:
        with self.db.connect() as c:
            return c.execute(f"SELECT COUNT(*) FROM detections WHERE {self.PENDING}").fetchone()[0]

    def delete(self, det_id: int) -> dict | None:
        det = self.get(det_id)
        if det:
            with self.db.connect() as c:
                c.execute("BEGIN IMMEDIATE")
                c.execute("UPDATE detections SET duplicate_of=NULL WHERE duplicate_of=?", (det_id,))   # free its reports
                c.execute("DELETE FROM merge_dismissed WHERE a=? OR b=?", (det_id, det_id))
                c.execute("DELETE FROM detections WHERE id=?", (det_id,))
        return det

    # ------------------------------------------------------------ duplicates: merge / unmerge / dismiss
    # Every method takes the write lock FIRST (BEGIN IMMEDIATE), then validates, then writes, inside one connection
    # (= one transaction): a failed validation changes nothing, and a second request (another browser tab) cannot
    # change the rows between our checks and our writes. It simply waits its turn.
    @staticmethod
    def _marks(n: int) -> str:
        return ", ".join("?" * n)

    def merge(self, ids) -> int:
        """Merge detections into one group and return the primary's id (the oldest report).
        Ids of already merged reports resolve to their primary; merging two groups unites them (no chains)."""
        wanted = list(dict.fromkeys(int(i) for i in ids))
        if len(wanted) < 2:
            raise TooFewIds("merging needs at least two distinct detections")
        with self.db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            found = {r["id"]: r["duplicate_of"] for r in
                     c.execute(f"SELECT id, duplicate_of FROM detections WHERE id IN ({self._marks(len(wanted))})", wanted)}
            missing = [i for i in wanted if i not in found]
            if missing:
                raise UnknownDetection(missing)
            roots = sorted({found[i] if found[i] is not None else i for i in wanted})
            info = {r["id"]: r for r in c.execute(
                f"SELECT id, created_at, status FROM detections WHERE id IN ({self._marks(len(roots))})", roots)}
            if any(info[r]["status"] in ("rejected", "fixed") for r in roots):
                raise MergeConflict("rejected or fixed detections cannot be merged")
            winner = min(roots, key=lambda r: (info[r]["created_at"], r))
            losers = [r for r in roots if r != winner]
            if losers:
                m = self._marks(len(losers))
                c.execute(f"UPDATE detections SET duplicate_of=? WHERE id IN ({m}) OR duplicate_of IN ({m})",
                          (winner, *losers, *losers))
                confirmed = [r["reviewed_at"] for r in c.execute(
                    "SELECT reviewed_at FROM detections WHERE (id=? OR duplicate_of=?) AND status='confirmed'",
                    (winner, winner))]
                if confirmed and info[winner]["status"] == "new":
                    stamps = [t for t in confirmed if t is not None]
                    c.execute("UPDATE detections SET status='confirmed', reviewed_at=? WHERE id=?",
                              (min(stamps) if stamps else time.time(), winner))
            return winner

    def unmerge(self, det_id: int) -> None:
        """A merged report leaves its group; a primary dissolves its group; a standalone report is left alone.
        Detached reports are dismissed against the others, so the same suggestion does not return at once."""
        with self.db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT id, duplicate_of FROM detections WHERE id=?", (det_id,)).fetchone()
            if row is None:
                raise UnknownDetection([det_id])
            if row["duplicate_of"] is not None:
                primary = row["duplicate_of"]
                others = [primary] + [r["id"] for r in c.execute(
                    "SELECT id FROM detections WHERE duplicate_of=? AND id != ?", (primary, det_id))]
                c.execute("UPDATE detections SET duplicate_of=NULL WHERE id=?", (det_id,))
                pairs = [(det_id, o) for o in others]
            else:
                members = [det_id] + [r["id"] for r in c.execute(
                    "SELECT id FROM detections WHERE duplicate_of=?", (det_id,))]
                if len(members) == 1:
                    return
                c.execute("UPDATE detections SET duplicate_of=NULL WHERE duplicate_of=?", (det_id,))
                pairs = [(a, b) for i, a in enumerate(members) for b in members[i + 1:]]
            self._insert_pairs(c, pairs)

    def dismiss(self, ids) -> None:
        """The admin says these are different potholes: remember every pair."""
        wanted = list(dict.fromkeys(int(i) for i in ids))
        with self.db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            have = {r["id"] for r in c.execute(
                f"SELECT id FROM detections WHERE id IN ({self._marks(len(wanted))})", wanted)} if wanted else set()
            missing = [i for i in wanted if i not in have]
            if missing:
                raise UnknownDetection(missing)
            self._insert_pairs(c, [(a, b) for i, a in enumerate(wanted) for b in wanted[i + 1:]])

    @staticmethod
    def _insert_pairs(c, pairs) -> None:
        now = time.time()
        c.executemany("INSERT OR IGNORE INTO merge_dismissed (a, b, created_at) VALUES (?, ?, ?)",
                      [(min(a, b), max(a, b), now) for a, b in pairs])

    def suggestion_candidates(self, limit: int = 5000) -> list[dict]:
        """Reports that may be suggested as duplicates: not merged, not rejected, not fixed (a new report near a
        fixed pothole is more likely a failed repair). Newest first, like the list endpoint."""
        with self.db.connect() as c:
            rows = c.execute(f"{self.SELECT} WHERE duplicate_of IS NULL AND status IN ('new', 'confirmed') "
                             "ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [row_to_dict(r) for r in rows]

    def dismissed_pairs(self) -> set[tuple[int, int]]:
        with self.db.connect() as c:
            return {(r["a"], r["b"]) for r in c.execute("SELECT a, b FROM merge_dismissed")}

    # ------------------------------------------------------------ geocoding
    def needing_address(self, max_tries: int = 3) -> list[tuple[int, float, float]]:
        with self.db.connect() as c:
            rows = c.execute("SELECT id, lat, lon FROM detections WHERE address IS NULL "
                             "AND geocode_tries < ? ORDER BY id", (max_tries,)).fetchall()
        return [(r["id"], r["lat"], r["lon"]) for r in rows]

    def set_address(self, det_id: int, address: str | None, road: str | None,
                    city: str | None, source: str | None) -> None:
        with self.db.connect() as c:
            c.execute("UPDATE detections SET address=?, road=?, city=?, address_source=?, "
                      "geocode_tries = geocode_tries + 1 WHERE id=?",
                      (address, road, city, source, det_id))
