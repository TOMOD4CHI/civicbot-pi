"""The car's live stream, snapshots and detector frames must be upright: the camera is
mounted upside down, so PiCamera asks Picamera2 for a 180 degree transform."""
import sys
import types

import pytest

from potholepi_car.config import Settings
from potholepi_car.hardware.camera import PiCamera


class FakeTransform:
    def __init__(self, hflip=0, vflip=0):
        self.hflip, self.vflip = hflip, vflip


class FakePicamera2:
    last_kwargs: dict | None = None
    sensor_modes = [{"size": (3280, 2464)}]

    def create_video_configuration(self, **kw):
        FakePicamera2.last_kwargs = kw
        return {}

    def configure(self, cfg):
        pass

    def start_recording(self, *a, **kw):
        pass


@pytest.fixture
def fake_pi_stack(monkeypatch):
    def module(name, **attrs):
        m = types.ModuleType(name)
        m.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, m)

    module("libcamera", Transform=FakeTransform)
    module("picamera2", Picamera2=FakePicamera2)
    module("picamera2.encoders", MJPEGEncoder=object, Quality=types.SimpleNamespace(HIGH=1))
    module("picamera2.outputs", FileOutput=lambda buf: buf)
    FakePicamera2.last_kwargs = None


def test_pi_camera_streams_rotated_180(fake_pi_stack, monkeypatch):
    monkeypatch.delenv("POTHOLEPI_VISION_CAMERA_ROTATE_180", raising=False)
    PiCamera(Settings()).start()
    t = FakePicamera2.last_kwargs["transform"]
    assert (t.hflip, t.vflip) == (1, 1)


def test_pi_camera_stays_upright_when_rotation_is_off(fake_pi_stack, monkeypatch):
    monkeypatch.setenv("POTHOLEPI_VISION_CAMERA_ROTATE_180", "0")
    PiCamera(Settings()).start()
    assert "transform" not in FakePicamera2.last_kwargs
