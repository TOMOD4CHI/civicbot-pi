"""API data models."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

Source = Literal["car_gps", "phone_gps"]
Trigger = Literal["manual", "model"]
Status = Literal["new", "confirmed", "fixed", "rejected"]


class DetectionIn(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    source: Source
    device_id: str | None = None
    captured_at: str | None = None
    accuracy_m: float | None = None
    hdop: float | None = None
    sats: int | None = None
    speed_kmh: float | None = None
    trigger: Trigger = "manual"
    confidence: float | None = Field(None, ge=0, le=1)
    bbox: list[float] | None = None
    severity: str | None = None
    distance_m: float | None = Field(None, ge=0, le=20)
    image_b64: str | None = None


class DetectionOut(BaseModel):
    id: int
    created_at: float
    captured_at: str | None
    device_id: str | None
    lat: float
    lon: float
    source: str
    accuracy_m: float | None
    hdop: float | None
    sats: int | None
    speed_kmh: float | None
    trigger: str
    confidence: float | None
    bbox: list[float] | None
    severity: str | None
    distance_m: float | None = None
    image_url: str | None
    address: str | None
    road: str | None
    city: str | None
    address_source: str | None
    status: str
    reviewed_at: float | None = None
    duplicate_of: int | None = None      # set on a report merged into another (its primary)
    reports: int = 1                     # size of the group this detection is the primary of (1 = alone)
    last_seen_at: float | None = None    # latest report in the group


class LabelledDetection(BaseModel):
    """One reviewed model detection, ready to use as a labelled training example."""
    id: int
    label: Literal["pothole", "not_pothole"]
    bbox: list[float] | None
    confidence: float | None
    image_url: str | None
    reviewed_at: float | None


_Id = Annotated[int, Field(ge=1, le=2 ** 63 - 1)]       # a SQLite rowid


class MergeIn(BaseModel):
    ids: list[_Id] = Field(max_length=50)                # suggestions hold at most 10; 50 is generous, and dismissals grow as n^2


class DuplicateGroup(BaseModel):
    ids: list[int]                       # oldest first; the oldest becomes the primary if merged
    lat: float                           # centre of the group
    lon: float
    spread_m: float                      # farthest report from the centre
    items: list[DetectionOut]


class DuplicateList(BaseModel):
    total: int
    groups: list[DuplicateGroup]


class ReviewQueue(BaseModel):
    total: int                     # all pending, not just this page
    items: list[DetectionOut]


class StatusUpdate(BaseModel):
    status: Status


class Hotspot(BaseModel):
    lat: float
    lon: float
    count: int
    level: Literal["warning", "critical"]
    radius_m: float
    first_at: float
    last_at: float
    road: str | None
    address: str | None
    detection_ids: list[int]


class TelemetryIn(BaseModel):
    """Live position only (kept in memory, never saved as a detection)."""
    device_id: str | None = None
    fix: bool = False                      # car GPS fix
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)
    source: Source | None = None           # where lat/lon come from
    accuracy_m: float | None = None
    alt: float | None = None
    speed_kmh: float | None = None
    course: float | None = None
    sats: int | None = None
    hdop: float | None = None
    utc: str | None = None
    moving: bool | None = None
