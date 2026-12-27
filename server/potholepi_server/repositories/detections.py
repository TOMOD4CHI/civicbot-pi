"""All SQL for the detections table lives here."""
from __future__ import annotations

import json
import time

from ..db import Database

COLUMNS = ("captured_at", "device_id", "lat", "lon", "source", "accuracy_m", "hdop",
           "sats", "speed_kmh", "trigger", "confidence", "bbox", "severity", "distance_m")


def row_to_dict(row) -> dict:
    d = dict(row)
    d["bbox"] = json.loads(d["bbox"]) if d.get("bbox") else None
    d["image_url"] = f"/images/{d['image_path']}" if d.get("image_path") else None
    d.pop("image_path", None)
    d.pop("geocode_tries", None)
    return d


class DetectionRepository:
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
            row = c.execute("SELECT * FROM detections WHERE id=?", (det_id,)).fetchone()
        return row_to_dict(row) if row else None

    def list(self, since: float | None = None, until: float | None = None,
             source: str | None = None, status: str | None = None,
             limit: int = 5000, include_rejected: bool = False, pending: bool = False) -> list[dict]:
        """Newest first. Rejected ("not a pothole") rows are hidden unless asked for, so the map, the
        statistics and the hotspots stay clean without each of them having to filter."""
        where, args = [], []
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
        sql = "SELECT * FROM detections"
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
    PENDING = "trigger = 'model' AND status = 'new'"     # manual / phone reports are already a human's call

    def pending_queue(self, limit: int = 20, offset: int = 0) -> list[dict]:
        with self.db.connect() as c:
            rows = c.execute(f"SELECT * FROM detections WHERE {self.PENDING} "
                             "ORDER BY created_at ASC, id ASC LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        return [row_to_dict(r) for r in rows]

    def reviewed_model_rows(self, limit: int = 5000) -> list[dict]:
        """Model detections an admin decided on (confirmed or rejected), oldest decision first."""
        with self.db.connect() as c:
            rows = c.execute("SELECT * FROM detections WHERE trigger = 'model' AND status IN ('confirmed', 'rejected') "
                             "ORDER BY reviewed_at ASC, id ASC LIMIT ?", (limit,)).fetchall()
        return [row_to_dict(r) for r in rows]

    def count_pending(self) -> int:
        with self.db.connect() as c:
            return c.execute(f"SELECT COUNT(*) FROM detections WHERE {self.PENDING}").fetchone()[0]

    def delete(self, det_id: int) -> dict | None:
        det = self.get(det_id)
        if det:
            with self.db.connect() as c:
                c.execute("DELETE FROM detections WHERE id=?", (det_id,))
        return det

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
