"""Detections: create (from the car), list/filter, details, status, delete."""
from __future__ import annotations

import base64
import binascii

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request

from ..repositories.detections import MergeConflict, TooFewIds, UnknownDetection
from ..schemas import DetectionIn, DetectionOut, MergeIn, StatusUpdate

router = APIRouter(prefix="/api/detections", tags=["detections"])


@router.post("", status_code=201)
def create(body: DetectionIn, request: Request):
    ctx = request.app.state.ctx
    image = None
    if body.image_b64:
        try:
            image = base64.b64decode(body.image_b64, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(400, "image_b64 is not valid base64")
        if len(image) > ctx.settings.MAX_IMAGE_BYTES:
            raise HTTPException(413, "image too large")
        if not image.startswith(b"\xff\xd8"):
            raise HTTPException(400, "image must be a JPEG")

    det_id = ctx.repo.insert(body.model_dump(exclude={"image_b64"}))
    if image:
        name = f"{det_id}.jpg"
        (ctx.settings.images_dir / name).write_bytes(image)
        ctx.repo.set_image(det_id, name)
    ctx.geocoder.enqueue(det_id)
    return {"id": det_id}


@router.get("", response_model=list[DetectionOut])
def list_detections(request: Request,
                    since: float | None = Query(None, description="unix seconds"),
                    until: float | None = Query(None, description="unix seconds"),
                    source: str | None = None, status: str | None = None,
                    review: Literal["pending"] | None = Query(None, description="pending = model detections not yet reviewed"),
                    limit: int = Query(5000, ge=1, le=50000)):
    """Rejected ("not a pothole") detections are left out unless `status=rejected` is asked for."""
    return request.app.state.ctx.repo.list(since, until, source, status, limit, pending=review == "pending")


@router.get("/{det_id}", response_model=DetectionOut)
def get_detection(det_id: int, request: Request):
    det = request.app.state.ctx.repo.get(det_id)
    if not det:
        raise HTTPException(404, "detection not found")
    return det


@router.patch("/{det_id}", response_model=DetectionOut)
def update_status(det_id: int, body: StatusUpdate, request: Request):
    repo = request.app.state.ctx.repo
    if not repo.set_status(det_id, body.status):
        raise HTTPException(404, "detection not found")
    return repo.get(det_id)


@router.delete("/{det_id}", status_code=204)
def delete_detection(det_id: int, request: Request):
    ctx = request.app.state.ctx
    det = ctx.repo.delete(det_id)
    if not det:
        raise HTTPException(404, "detection not found")
    if det["image_url"]:
        (ctx.settings.images_dir / det["image_url"].rsplit("/", 1)[-1]).unlink(missing_ok=True)


@router.post("/merge", response_model=DetectionOut)
def merge(body: MergeIn, request: Request):
    """Merge reports of the same pothole. The oldest becomes the primary; the others are hidden behind it."""
    repo = request.app.state.ctx.repo
    try:
        primary = repo.merge(body.ids)
    except TooFewIds as e:
        raise HTTPException(422, str(e))
    except UnknownDetection as e:
        raise HTTPException(404, str(e))
    except MergeConflict as e:
        raise HTTPException(409, str(e))
    return repo.get(primary)


@router.post("/{det_id}/unmerge", response_model=DetectionOut)
def unmerge(det_id: int, request: Request):
    """Split a wrong merge: a merged report leaves its group; a primary dissolves it. No-op on a standalone report."""
    repo = request.app.state.ctx.repo
    try:
        repo.unmerge(det_id)
    except UnknownDetection:
        raise HTTPException(404, "detection not found")
    return repo.get(det_id)
