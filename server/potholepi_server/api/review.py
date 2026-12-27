"""Review queue: model detections an admin has not looked at yet."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, Response

from ..repositories.detections import UnknownDetection
from ..schemas import DuplicateList, LabelledDetection, MergeIn, ReviewQueue
from ..services.duplicates import suggest_groups
from ..services.hotspots import distance_m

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


@router.get("/duplicates", response_model=DuplicateList)
def duplicates(request: Request, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    """Probable duplicates, as groups to merge or dismiss. Oldest group first; `total` counts all groups."""
    ctx = request.app.state.ctx
    found = suggest_groups(ctx.repo.suggestion_candidates(), ctx.settings.DUPLICATE_RADIUS_M, ctx.repo.dismissed_pairs())
    out = []
    for items in found[offset:offset + limit]:
        lat = sum(i["lat"] for i in items) / len(items)
        lon = sum(i["lon"] for i in items) / len(items)
        out.append({"ids": [i["id"] for i in items], "lat": lat, "lon": lon, "items": items,
                    "spread_m": round(max(distance_m(lat, lon, i["lat"], i["lon"]) for i in items), 1)})
    return {"total": len(found), "groups": out}


@router.post("/duplicates/dismiss", status_code=204)
def dismiss(body: MergeIn, request: Request):
    """"Different potholes": remember every pair so this suggestion does not come back."""
    try:
        request.app.state.ctx.repo.dismiss(body.ids)
    except UnknownDetection as e:
        raise HTTPException(404, str(e))
    return Response(status_code=204)
