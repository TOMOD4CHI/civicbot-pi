"""The robot's camera is mounted upside down: every frame must be rotated 180 degrees
(libcamera Transform hflip+vflip, done in the camera pipeline) so the floor is at the bottom."""
import sys
import types

import pytest

from robot.vision_config import VisionConfig, camera_transform_kwargs


class FakeTransform:
    def __init__(self, hflip=0, vflip=0):
        self.hflip, self.vflip = hflip, vflip


class FakePicamera2:
    last_kwargs: dict | None = None
    sensor_modes = [{"size": (3280, 2464)}]
    camera_properties = {"Model": "imx219"}

    def create_video_configuration(self, **kw):
        FakePicamera2.last_kwargs = kw
        return {}

    def configure(self, cfg):
        pass

    def start(self):
        pass


@pytest.fixture
def fake_libcamera(monkeypatch):
    mod = types.ModuleType("libcamera")
    mod.Transform = FakeTransform
    monkeypatch.setitem(sys.modules, "libcamera", mod)


@pytest.fixture
def fake_picamera2(monkeypatch, fake_libcamera):
    mod = types.ModuleType("picamera2")
    mod.Picamera2 = FakePicamera2
    monkeypatch.setitem(sys.modules, "picamera2", mod)
    FakePicamera2.last_kwargs = None


def test_rotation_is_on_by_default_for_this_robot():
    assert VisionConfig().CAMERA_ROTATE_180 is True


def test_rotation_can_be_switched_with_the_environment():
    assert VisionConfig.from_env({"POTHOLEPI_VISION_CAMERA_ROTATE_180": "0"}).CAMERA_ROTATE_180 is False
    assert VisionConfig.from_env({"POTHOLEPI_VISION_CAMERA_ROTATE_180": "1"}).CAMERA_ROTATE_180 is True


def test_transform_kwargs_rotate_180(fake_libcamera):
    t = camera_transform_kwargs(VisionConfig(CAMERA_ROTATE_180=True))["transform"]
    assert (t.hflip, t.vflip) == (1, 1)


def test_transform_kwargs_empty_when_upright_and_needs_no_libcamera(monkeypatch):
    monkeypatch.setitem(sys.modules, "libcamera", None)      # importing it would fail
    assert camera_transform_kwargs(VisionConfig(CAMERA_ROTATE_180=False)) == {}


def test_open_camera_rotates_the_recording_and_probe_frames(fake_picamera2, monkeypatch):
    from training.collect import open_camera

    monkeypatch.delenv("POTHOLEPI_VISION_CAMERA_ROTATE_180", raising=False)
    open_camera(None)
    t = FakePicamera2.last_kwargs["transform"]
    assert (t.hflip, t.vflip) == (1, 1)


def test_open_camera_stays_upright_when_rotation_is_off(fake_picamera2, monkeypatch):
    from training.collect import open_camera

    monkeypatch.setenv("POTHOLEPI_VISION_CAMERA_ROTATE_180", "0")
    open_camera(None)
    assert "transform" not in FakePicamera2.last_kwargs
