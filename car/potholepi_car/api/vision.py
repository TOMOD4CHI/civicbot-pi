"""
Vision endpoints: detector state, and session recording while driving (source D).

    GET  /api/vision                -> detector state, last decision, FPS, recording state
    POST /api/vision/record         {"domain": "mock|real|empty", "lighting": "...", "floor": "...", "notes": "..."}
    POST /api/vision/record/stop
Recording saves full 640x480 frames at 6 FPS with the same SessionRecorder as
vision/training/collect.py. UNTESTED ON HARDWARE.
"""
from __future__ import annotations

import threading
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..services.detection import _vision_path

router = APIRouter(prefix="/api/vision")
_rec_lock = threading.Lock()


class RecordIn(BaseModel):
    domain: str
    lighting: str = "normal"
    floor: str = "tile"
    notes: str = ""
    fps: float = 6.0


@router.get("")
def vision_status(request: Request):
    rt = request.app.state.rt
    rec = getattr(rt, "recorder", None)
    now = time.monotonic()
    boxes = [{"tier": b.tier, "conf": round(b.conf, 3), "box": [round(v, 1) for v in b.box],
              "distance_cm": None if b.distance_m is None else round(b.distance_m * 100, 1),
              "range": b.range, "age_s": round(now - b.t, 2)} for b in rt.detection.current_boxes(now)]
    return {"active": rt.detection.active, **rt.detection.last, "reports": rt.detection.reports,
            "overlay": rt.detection.overlay is not None, "boxes": boxes,
            "speed_control": rt.settings.VISION_SPEED_CONTROL, "drive_limit": rt.drive.status()["limit"],
            "recording": None if rec is None else {"dir": str(rec["rec"].dir), "frames": rec["rec"].count}}


@router.post("/record")
def record_start(body: RecordIn, request: Request):
    rt = request.app.state.rt
    _vision_path()
    from training.collect import SessionRecorder, make_meta

    with _rec_lock:
        if getattr(rt, "recorder", None) is not None:
            raise HTTPException(409, "already recording")
        try:
            meta = make_meta(body.domain, body.lighting, body.floor, body.notes, {"source": "car service"},
                             {"camera": rt.camera.name})
        except ValueError as e:
            raise HTTPException(422, str(e))
        rec = SessionRecorder(rt.settings.SESSIONS_DIR, meta, body.fps)
        stop = threading.Event()

        def loop():
            while not stop.is_set():
                frame = rt.camera.get_frame()
                if frame is None:
                    stop.wait(0.05)
                    continue
                if not rec.offer(frame):
                    stop.wait(0.01)

        th = threading.Thread(target=loop, name="recorder", daemon=True)
        rt.recorder = {"rec": rec, "stop": stop, "thread": th, "t0": time.monotonic()}
        th.start()
    return {"recording": str(rec.dir)}


@router.post("/record/stop")
def record_stop(request: Request):
    rt = request.app.state.rt
    with _rec_lock:
        r = getattr(rt, "recorder", None)
        if r is None:
            raise HTTPException(409, "not recording")
        r["stop"].set()
        r["thread"].join(timeout=2)
        rt.recorder = None
    return r["rec"].close()
