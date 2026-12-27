# API reference

Interactive docs: `http://<pi>:8080/docs` (car) and `http://<pc>:8000/docs` (server).

## Car (Raspberry Pi, port 8080)

### `WS /ws/control`
Client → car, one JSON message at a time. The app sends 10 per second while the stick is held.

| Message | Effect |
|---------|--------|
| `{"type":"drive","left":0.5,"right":0.5}` | Wheel speeds in −1..1 |
| `{"type":"arcade","throttle":1,"steering":-0.3}` | Throttle/steering, mixed on the car |
| `{"type":"stop"}` | Stop now |
| `{"type":"ping"}` | Keeps the watchdog fed; the car answers `{"type":"pong"}` |
| `{"type":"phone_location","lat":37.27,"lon":9.87,"accuracy":8}` | Phone position (sent every 2 s). Used for the live map marker only when the car GPS has no fix; expires after 10 s. Does **not** feed the watchdog and is never saved as a pothole |

Replies: `{"type":"ack"}`, or `{"type":"error","message":...}` for a bad message. The car stops after 0.5 s without a message, and when the socket closes.

### `POST /api/report`
```json
{ "phone_lat": 37.27, "phone_lon": 9.87, "phone_accuracy": 8, "include_image": true }
```
All fields are optional. The car's GPS is used if it has a fix less than 5 s old; otherwise the phone's position is used.

| Result | Response |
|--------|----------|
| Success | `200 {"id": 81, "source": "car_gps", "lat": ..., "lon": ..., "has_image": true}` |
| No position from either GPS | `422` |
| Server unreachable | `502` |

### Other endpoints
- `GET /api/status`: drive state (including the vision speed `limit` and its `limit_reason`), GPS fix, camera, server reachability, detector (`state`, `action`, `fps`, `reports`) and `overlay` (`{available, enabled}`).
- `POST /api/vision/overlay`, body `{"enabled": true|false}`: draw the detector's boxes on the live stream and snapshots, or stop drawing them. Answers with the new `overlay` state. `409` when the car has no overlay (no detector, or `OVERLAY` off in its config), `422` for a bad body. The car does not remember the choice: the app sends it again after a car restart.
- `GET /stream.mjpg`: MJPEG stream.
- `GET /snapshot.jpg`: the latest frame.
- `GET /viewer`: a full-screen stream page, used by the app's WebView.
- `GET /health`

## Server (Linux PC, port 8000)

### `POST /api/detections` (sent by the car)
```json
{
  "lat": 37.2744, "lon": 9.8739, "source": "car_gps",
  "device_id": "pothole-pi", "captured_at": "2026-11-20T16:40:09+00:00",
  "accuracy_m": 2.5, "hdop": 1.0, "sats": 8, "speed_kmh": 4.0,
  "trigger": "manual", "confidence": null, "bbox": null,
  "image_b64": "<JPEG base64>"
}
```
- Returns `201 {"id": 81}`.
- The address is filled in asynchronously by the geocoding worker.

### Detections
- `GET /api/detections`: list detections, newest first. Optional filters: `since`, `until` (unix seconds), `source`, `status`, `limit`.
- `GET /api/detections/{id}`: one detection.
- `PATCH /api/detections/{id}`: change the status. Body: `{"status": "new" | "confirmed" | "fixed"}`.
- `DELETE /api/detections/{id}`: delete a detection. Reports merged into it become separate again.

A detection has these review and duplicate fields: `reviewed_at` (when an admin decided; null while undecided), `duplicate_of` (the id of the report it was merged into, else null), `reports` (size of the group it is the primary of; 1 = alone) and `last_seen_at` (newest report in its group). Status `rejected` means "not a pothole". Rejected and merged reports are left out of every default list, count, zone and total; pass `status=rejected` to list rejected ones.

### Review queue
- `GET /api/review/queue?limit=&offset=`: model detections nobody has decided on yet (`{total, items}`), oldest first. Confirm or reject one with `PATCH /api/detections/{id}`.
- `GET /api/review/export`: reviewed model detections as labelled examples (`label` is `pothole` or `not_pothole`, plus `bbox`, `confidence`, `image_url`), for fine-tuning the model.

### Duplicate reports
Several reports of the same pothole (cars drive past it more than once) are suggested as groups and merged by an admin. Merging never deletes anything: the oldest report becomes the primary and the others point at it with `duplicate_of`.
- `GET /api/review/duplicates?limit=20&offset=0`: suggested groups, oldest first: `{total, groups: [{ids, lat, lon, spread_m, items}]}`. Reports within `POTHOLEPI_DUPLICATE_RADIUS_M` (default 6 m) of a group's centre are grouped; at most 10 per group; reports with a position accuracy worse than 15 m, and rejected, fixed or already merged reports, are never suggested.
- `POST /api/detections/merge`, body `{"ids": [..]}` (2 to 50 ids): merge into one pothole; answers with the primary. `422` fewer than two distinct ids or an invalid id, `404` unknown id, `409` a rejected or fixed report is involved.
- `POST /api/detections/{id}/unmerge`: a merged report leaves its group; a primary dissolves its whole group. The split reports are not suggested to each other again. `404` unknown id.
- `POST /api/review/duplicates/dismiss`, body `{"ids": [..]}`: "these are different potholes"; the group is not suggested again. `204`.

### Zones, statistics and live position
- `GET /api/hotspots?since=&until=&source=&include_fixed=false`: ranked zones. Each has:
  - `level` (`warning` / `critical`)
  - `count`, center, `radius_m`
  - `first_at`, `last_at`
  - main `road`
  - `detection_ids`
- `GET /api/stats`: data for the dashboard:
  - KPIs
  - per day, per hour and per weekday counts
  - top roads and cities
  - source, trigger and status splits
  - top zones, and the 20 most recent detections
- `POST /api/telemetry`, `GET /api/telemetry/latest`: the car's live position, kept in memory only (never a detection). `source` is `car_gps`, `phone_gps` (fallback, with `accuracy_m`) or `null` when no position is known.

### Images and pages
- `GET /images/{id}.jpg`: photo of the detection.
- `GET /`: map page. `GET /dashboard`: dashboard page.
