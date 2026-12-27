"""Review queue: model detections an admin has not looked at yet."""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from ..schemas import ReviewQueue

router = APIRouter(prefix="/api/review", tags=["review"])


@router.get("/queue", response_model=ReviewQueue)
def queue(request: Request, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    """Pending model detections, oldest first. `total` counts all of them, whatever the page."""
    repo = request.app.state.ctx.repo
    return {"total": repo.count_pending(), "items": repo.pending_queue(limit, offset)}
