"""
Vision endpoints: detector state, and session recording while driving (source D).

    GET  /api/vision                -> detector state, last decision, FPS, recording state, overlay (the car has one)
                                       and overlay_enabled (it is drawn now),
                                       overlay on/off and the boxes currently drawn on the stream
    POST /api/vision/overlay        {"enabled": true|false}   draw (or stop drawing) the boxes on the live stream;
                                       409 when the car has no overlay (no detector, or OVERLAY off in its config)
    POST /api/vision/record         {"domain": "mock|real|empty", "lighting": "...", "floor": "...", "notes": "..."}
    POST /api/vision/record/stop
Recording saves full 640x480 frames at 6 FPS with the same SessionRecorder as
vision/training/collect.py. UNTESTED ON HARDWARE.
"""
from __future__ import annotations

import threading
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, StrictBool

from ..services.detection import _vision_path

router = APIRouter(prefix="/api/vision")
_rec_lock = threading.Lock()


class RecordIn(BaseModel):
    domain: str
    lighting: str = "normal"
    floor: str = "tile"
    notes: str = ""
    fps: float = 6.0


def overlay_state(rt) -> dict:
    """available: the car has an overlay at all; enabled: the live stream is drawing it right now."""
    return {"available": rt.detection.overlay is not None, "enabled": rt.camera.overlay_source is not None}


class OverlayIn(BaseModel):
    enabled: StrictBool


@router.post("/overlay")
def set_overlay(body: OverlayIn, request: Request):
    rt = request.app.state.rt
    if rt.detection.overlay is None:
        raise HTTPException(409, "this car has no detection overlay (no detector, or OVERLAY is off in its config)")
    rt.camera.overlay_source = rt.detection.current_boxes if body.enabled else None
    return overlay_state(rt)


@router.get("")
def vision_status(request: Request):
    rt = request.app.state.rt
    rec = getattr(rt, "recorder", None)
    now = time.monotonic()
    boxes = [b.to_dict(now) for b in rt.detection.current_boxes(now)]
    return {"active": rt.detection.active, **rt.detection.last, "reports": rt.detection.reports,
            "overlay": rt.detection.overlay is not None, "overlay_enabled": overlay_state(rt)["enabled"],
            "boxes": boxes,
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
