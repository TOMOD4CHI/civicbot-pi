"""The app turns the live-stream overlay on and off: GET /api/status shows it, POST /api/vision/overlay changes it."""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from gpiozero import Device
from gpiozero.pins.mock import MockFactory, MockPWMPin

from potholepi_car.config import Settings
from potholepi_car.main import create_app


@pytest.fixture
def client():
    Device.pin_factory = MockFactory(pin_class=MockPWMPin)
    s = Settings(SIMULATE=True, SERVER_URL="http://127.0.0.1:9")
    with TestClient(create_app(s, start_background=False)) as c:
        yield c
    Device.pin_factory.reset()


class FakeStore:
    def fresh(self, now, max_age):
        return []


def make_available(client):
    """The simulation has no real detector, so give it an overlay store the way a configured car has one."""
    rt = client.app.state.rt
    rt.detection.overlay = FakeStore()
    rt.detection.detector = SimpleNamespace(cfg=SimpleNamespace(OVERLAY_MAX_AGE_S=1.0))   # what current_boxes() reads
    rt.camera.overlay_source = rt.detection.current_boxes
    return rt


def test_status_says_the_overlay_is_unavailable_without_a_detector(client):
    assert client.get("/api/status").json()["overlay"] == {"available": False, "enabled": False}


def test_status_shows_an_available_overlay_as_enabled(client):
    make_available(client)
    assert client.get("/api/status").json()["overlay"] == {"available": True, "enabled": True}


def test_switching_off_and_on_changes_the_stream(client):
    rt = make_available(client)
    r = client.post("/api/vision/overlay", json={"enabled": False})
    assert r.status_code == 200 and r.json() == {"available": True, "enabled": False}
    assert rt.camera.overlay_source is None
    assert client.get("/api/status").json()["overlay"]["enabled"] is False
    r = client.post("/api/vision/overlay", json={"enabled": True})
    assert r.json() == {"available": True, "enabled": True}
    assert rt.camera.overlay_source == rt.detection.current_boxes


def test_switching_twice_is_harmless(client):
    make_available(client)
    for _ in range(2):
        assert client.post("/api/vision/overlay", json={"enabled": False}).json()["enabled"] is False


def test_the_overlay_cannot_be_turned_on_when_the_car_has_none(client):
    r = client.post("/api/vision/overlay", json={"enabled": True})
    assert r.status_code == 409
    assert client.app.state.rt.camera.overlay_source is None


@pytest.mark.parametrize("body", [{}, {"enabled": "maybe"}, {"enabled": None}, [], "on"])
def test_a_bad_body_is_rejected(client, body):
    make_available(client)
    assert client.post("/api/vision/overlay", json=body).status_code == 422
    assert client.app.state.rt.camera.overlay_source is not None       # unchanged


def test_the_vision_endpoint_agrees_with_the_switch(client):
    make_available(client)
    client.post("/api/vision/overlay", json={"enabled": False})
    body = client.get("/api/vision").json()
    assert body["overlay"] is True and body["overlay_enabled"] is False        # "has an overlay" is unchanged
