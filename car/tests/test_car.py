import time

import pytest
from fastapi.testclient import TestClient
from gpiozero import Device
from gpiozero.pins.mock import MockFactory, MockPWMPin

from potholepi_car.config import Settings
from potholepi_car.hardware.gps import GpsFix, NmeaParser, checksum_ok, to_decimal
from potholepi_car.hardware.motors import Car, arcade_mix, to_duty
from potholepi_car.services.drive import DriveService
from potholepi_car.services.reporter import NoLocationError, PhoneLocation, PhoneLocationStore, choose_location
from potholepi_car.services.telemetry import TelemetryService

RMC = "$GPRMC,123519,A,3716.464,N,00952.434,E,022.4,084.4,201126,003.1,W*{cs}"
GGA = "$GPGGA,123519,3716.464,N,00952.434,E,1,08,0.9,545.4,M,46.9,M,,*{cs}"


def with_cs(s: str) -> str:
    body = s[1:s.index("*")]
    cs = 0
    for ch in body:
        cs ^= ord(ch)
    return s.format(cs=f"{cs:02X}")


@pytest.fixture
def mock_pins():
    Device.pin_factory = MockFactory(pin_class=MockPWMPin)
    yield
    Device.pin_factory.reset()


# ---------------------------------------------------------------- GPS
def test_checksum():
    assert checksum_ok(with_cs(RMC))
    assert not checksum_ok(with_cs(RMC).replace("A,37", "V,37"))
    assert not checksum_ok("garbage")


def test_to_decimal():
    assert to_decimal("3716.464", "N") == pytest.approx(37.27440)
    assert to_decimal("00952.434", "W") == pytest.approx(-9.87390)
    assert to_decimal("", "N") is None


def test_parser_rmc_gga():
    p = NmeaParser()
    p.feed(with_cs(RMC))
    p.feed(with_cs(GGA))
    st = p.state
    assert st.fix and st.lat == pytest.approx(37.2744) and st.lon == pytest.approx(9.8739)
    assert st.speed_kmh == pytest.approx(41.5, abs=0.1)
    assert st.sats == 8 and st.hdop == 0.9 and st.alt == 545.4
    assert st.utc.startswith("2026-11-20T12:35:19")
    assert st.age_s() is not None


# ---------------------------------------------------------------- motors
def test_to_duty_range():
    assert to_duty(0, 0.25, 0.6) == 0
    assert to_duty(0.005, 0.25, 0.6) == 0
    assert to_duty(1, 0.25, 0.6) == pytest.approx(0.6)
    assert to_duty(-1, 0.25, 0.6) == pytest.approx(0.6)
    assert to_duty(0.5, 0.25, 0.6) == pytest.approx(0.425)
    assert to_duty(5, 0.25, 0.6) == pytest.approx(0.6)


def test_arcade_mix_normalised():
    assert arcade_mix(1, 0) == (1, 1)
    assert arcade_mix(0, 1) == (1, -1)
    left, right = arcade_mix(1, 1)
    assert (left, right) == (1, 0)


def test_car_applies_cap_and_inversion(mock_pins):
    s = Settings(RIGHT_INVERTED=True)
    car = Car(s)
    car.drive(1, 1)
    assert car.left.value == pytest.approx(0.6)
    assert car.right.value == pytest.approx(-0.6)      # inverted wiring
    car.stop()
    assert car.left.value == 0 and not car.moving
    car.close()


def test_watchdog_stops_car(mock_pins):
    car = Car(Settings())
    drive = DriveService(car, watchdog_timeout=0.2)
    drive.start()
    drive.drive(0.5, 0.5)
    assert car.moving
    time.sleep(0.5)
    assert not car.moving
    drive.close()


# ---------------------------------------------------------------- reporter
def test_choose_location_prefers_fresh_car_fix():
    fix = GpsFix(fix=True, lat=1.0, lon=2.0, hdop=1.2, sats=7, updated=time.monotonic())
    loc = choose_location(fix, PhoneLocation(9, 9, 5), max_age_s=5)
    assert loc["source"] == "car_gps" and loc["lat"] == 1.0 and loc["accuracy_m"] == 3.0


def test_choose_location_falls_back_to_phone():
    stale = GpsFix(fix=True, lat=1.0, lon=2.0, updated=time.monotonic() - 60)
    loc = choose_location(stale, PhoneLocation(9, 8, 5), max_age_s=5)
    assert loc["source"] == "phone_gps" and loc["lat"] == 9 and loc["accuracy_m"] == 5
    with pytest.raises(NoLocationError):
        choose_location(GpsFix(), None, max_age_s=5)


# ---------------------------------------------------------------- telemetry
class _Gps:
    def __init__(self, fix):
        self.fix = fix

    def latest(self):
        return self.fix


class _Drive:
    def status(self):
        return {"moving": False}


def test_telemetry_falls_back_to_phone_position():
    s = Settings(GPS_MAX_AGE_S=5, PHONE_MAX_AGE_S=10)
    phone = PhoneLocationStore()
    svc = TelemetryService(s, _Gps(GpsFix()), _Drive(), phone)
    d = svc.build()
    assert d["lat"] is None and d["source"] is None          # nothing known yet

    phone.update(PhoneLocation(37.1, 9.8, 6.0))
    d = svc.build()
    assert (d["lat"], d["lon"], d["source"], d["accuracy_m"]) == (37.1, 9.8, "phone_gps", 6.0)
    assert d["fix"] is False                                   # car GPS state still reported

    svc.gps = _Gps(GpsFix(fix=True, lat=1.0, lon=2.0, hdop=1.0, updated=time.monotonic()))
    assert svc.build()["source"] == "car_gps"                  # car GPS wins when fresh


def test_phone_location_expires():
    store = PhoneLocationStore()
    store.update(PhoneLocation(1, 2))
    assert store.latest(max_age_s=10) is not None
    store._at -= 11
    assert store.latest(max_age_s=10) is None


# ---------------------------------------------------------------- API
def test_api_in_simulation():
    from potholepi_car.main import create_app

    s = Settings(SIMULATE=True, SERVER_URL="http://127.0.0.1:9")   # nothing listens there
    with TestClient(create_app(s, start_background=False)) as client:
        st = client.get("/api/status").json()
        assert st["simulate"] and st["gps"]["fix"]

        with client.websocket_connect("/ws/control") as ws:
            ws.send_json({"type": "drive", "left": 0.5, "right": -0.5})
            assert ws.receive_json() == {"type": "ack"}
            assert client.get("/api/status").json()["drive"]["moving"]
            ws.send_json({"type": "nope"})
            assert ws.receive_json()["type"] == "error"
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}
            ws.send_json({"type": "phone_location", "lat": 37.2, "lon": 9.8, "accuracy": 5})
            assert ws.receive_json() == {"type": "ack"}
            ws.send_json({"type": "phone_location", "lat": 137.2, "lon": 9.8})
            assert ws.receive_json()["type"] == "error"
        assert not client.get("/api/status").json()["drive"]["moving"]   # stop on disconnect

        time.sleep(0.3)
        assert client.get("/snapshot.jpg").headers["content-type"] == "image/jpeg"

        r = client.post("/api/report", json={"phone_lat": 37.0, "phone_lon": 9.0})
        assert r.status_code == 502            # server unreachable, reported cleanly


# ---------------------------------------------------------------- vision integration
def test_drive_limit_scales_and_stops(mock_pins):
    s = Settings()
    d = DriveService(Car(s), 0.5)
    d.drive(1.0, 1.0)
    full = d.car.speed_l
    d.set_limit(0.5, "candidate")
    assert 0 < d.car.speed_l < full                      # applied to the running command at once
    d.set_limit(0.0, "confirmed")
    assert not d.car.moving
    d.drive(1.0, 1.0)
    assert not d.car.moving                              # driver cannot override a vision stop
    d.set_limit(1.0, "clear")
    assert not d.car.moving                              # lifting the limit never restarts the car by itself
    d.drive(1.0, 1.0)                                    # the next stick command (10 Hz) does
    assert d.car.moving and d.car.speed_l == full
    d.close()


def test_detection_worker_confirms_stops_and_reports_once(mock_pins):
    import numpy as np

    from potholepi_car.services.detection import DetectionWorker, VisionPipeline, _vision_path

    _vision_path()
    from robot.ncnn_detector import Detection as VDet
    from robot.vision_config import VisionConfig

    class FakeDetector:
        def detect(self, frame, conf):
            return [VDet(100, 300, 220, 380, 0.9)]

    class FakeReporter:
        def __init__(self):
            self.calls = []

        def report(self, phone, **kw):
            self.calls.append(kw)

    cfg = VisionConfig(CROP_Y0=120, CROP_Y1=460, CANDIDATE_CONF=0.3, CONFIRM_CONF=0.6,
                       DISTANCE_CALIBRATION=[[460, 0.15], [380, 0.30], [300, 0.60]])
    s = Settings(VISION_SPEED_CONTROL=True)
    drive = DriveService(Car(s), 5.0)
    rep = FakeReporter()
    w = DetectionWorker(s, VisionPipeline(s, cfg, FakeDetector()), None, rep, drive)
    frame = np.zeros((480, 640, 3), np.uint8)
    actions = [w.step(frame, t * 0.16).action for t in range(4)]
    assert actions[:2] == ["slow", "slow"] and actions[2] == "stop"     # 3rd strong frame confirms
    assert drive.limit == 0.0
    assert len(rep.calls) == 1 and rep.calls[0]["trigger"] == "model"
    assert rep.calls[0]["distance_m"] == pytest.approx(0.30)          # box bottom row 380 = 0.30 m mark
    assert w.step(None, 5.0).action == "stop"                          # no frames for > 1 s
    drive.close()
