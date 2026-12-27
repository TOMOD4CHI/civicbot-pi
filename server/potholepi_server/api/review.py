"""Review queue: model detections an admin has not looked at yet."""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from ..schemas import LabelledDetection, ReviewQueue

router = APIRouter(prefix="/api/review", tags=["review"])


@router.get("/queue", response_model=ReviewQueue)
def queue(request: Request, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    """Pending model detections, oldest first. `total` counts all of them, whatever the page."""
    repo = request.app.state.ctx.repo
    return {"total": repo.count_pending(), "items": repo.pending_queue(limit, offset)}


@router.get("/export", response_model=list[LabelledDetection])
def export(request: Request, limit: int = Query(5000, ge=1, le=50000)):
    """Reviewed model detections as labelled examples: confirmed -> "pothole", rejected -> "not_pothole".
    `bbox` is in full-frame pixels of the photo at `image_url`; rows without a photo or box are still listed."""
    rows = request.app.state.ctx.repo.reviewed_model_rows(limit)
    return [{"id": r["id"], "label": "pothole" if r["status"] == "confirmed" else "not_pothole", "bbox": r["bbox"],
             "confidence": r["confidence"], "image_url": r["image_url"], "reviewed_at": r["reviewed_at"]} for r in rows]
