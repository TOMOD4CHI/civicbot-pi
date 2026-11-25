"""
Posts the live car position/status to the server (live car marker on the map).
This is in-memory telemetry only: it never creates a pothole detection.
"""
from __future__ import annotations

import logging
import threading

import httpx

from ..config import Settings
from .reporter import NoLocationError, choose_location

log = logging.getLogger(__name__)


class TelemetryService:
    def __init__(self, settings: Settings, gps, drive, phone):
        self.s = settings
        self.gps = gps
        self.drive = drive
        self.phone = phone
        self.server_ok: bool | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="telemetry", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def build(self) -> dict:
        """Car GPS when it has a fresh fix, otherwise the phone's last position."""
        car = self.gps.latest()
        data = car.to_dict()
        try:
            loc = choose_location(car, self.phone.latest(self.s.PHONE_MAX_AGE_S), self.s.GPS_MAX_AGE_S)
            data.update(lat=loc["lat"], lon=loc["lon"], source=loc["source"], accuracy_m=loc["accuracy_m"])
        except NoLocationError:
            data.update(lat=None, lon=None, source=None, accuracy_m=None)
        data["device_id"] = self.s.DEVICE_ID
        data["moving"] = self.drive.status()["moving"]
        return data

    def _run(self) -> None:
        url = f"{self.s.SERVER_URL}/api/telemetry"
        with httpx.Client(timeout=self.s.HTTP_TIMEOUT_S) as client:
            while not self._stop.wait(self.s.TELEMETRY_INTERVAL_S):
                data = self.build()
                try:
                    client.post(url, json=data).raise_for_status()
                    if self.server_ok is not True:
                        log.info("server reachable: %s", self.s.SERVER_URL)
                    self.server_ok = True
                except Exception as e:
                    if self.server_ok is not False:
                        log.warning("server unreachable (%s), will keep retrying", e)
                    self.server_ok = False
