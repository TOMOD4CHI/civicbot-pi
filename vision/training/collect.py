"""
Record robot-eye sessions on the Pi (source D). UNTESTED ON HARDWARE.

    # 1. find fixed camera controls once (auto-exposure, then print the locked values)
    python -m training.collect --probe-controls

    # 2. record a session (car service stopped: the camera is exclusive)
    python -m training.collect --domain mock --lighting bright --floor tile --notes "approach A, 25cm mock" --seconds 60

Sessions land in <out>/<YYYYmmdd-HHMMSS>_<domain>_<floor>_<lighting>/ with
    frames/000000.jpg ...   full 640x480 frames, never cropped
    frames.csv              index, monotonic time, sensor timestamp, exposure, gain
    meta.json               {domain, lighting, floor, notes, controls, camera, ...}
The same SessionRecorder is used by the car service (/api/vision/record) so you
can record while driving with the app.
Runs with apt's python3-picamera2 / python3-opencv (venv with --system-site-packages).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import socket
import threading
import time
from datetime import datetime
from pathlib import Path

DOMAINS = ("mock", "real", "empty")
LIGHTING = ("bright", "normal", "dim", "side", "mixed")
FLOORS = ("tile", "concrete", "wood", "carpet", "vinyl", "other")


def session_name(domain: str, floor: str, lighting: str, now: datetime | None = None) -> str:
    now = now or datetime.now()
    return f"{now:%Y%m%d-%H%M%S}_{domain}_{floor}_{lighting}"


def make_meta(domain: str, lighting: str, floor: str, notes: str, controls: dict, extra: dict | None = None) -> dict:
    if domain not in DOMAINS:
        raise ValueError(f"domain must be one of {DOMAINS}")
    if lighting not in LIGHTING:
        raise ValueError(f"lighting must be one of {LIGHTING}")
    if floor not in FLOORS:
        raise ValueError(f"floor must be one of {FLOORS}")
    return {"domain": domain, "lighting": lighting, "floor": floor, "notes": notes,
            "controls": controls, "frame_size": [640, 480], "cropped": False,
            "host": socket.gethostname(), "started": datetime.now().isoformat(timespec="seconds"),
            **(extra or {})}


class SessionRecorder:
    """Writes RGB frames to a session folder at up to `fps` frames per second."""

    def __init__(self, root: str | Path, meta: dict, fps: float = 6.0, quality: int = 95):
        import cv2  # apt python3-opencv on the Pi

        self.cv2 = cv2
        self.dir = Path(root) / session_name(meta["domain"], meta["floor"], meta["lighting"])
        (self.dir / "frames").mkdir(parents=True, exist_ok=False)
        self.meta = meta
        self.period = 1.0 / fps
        self.quality = quality
        self.count = 0
        self._last = 0.0
        self._csv = open(self.dir / "frames.csv", "w", newline="")
        self._w = csv.writer(self._csv)
        self._w.writerow(["index", "t_monotonic", "sensor_ts_ns", "exposure_us", "analogue_gain"])
        (self.dir / "meta.json").write_text(json.dumps(meta, indent=2))
        self._lock = threading.Lock()

    def offer(self, frame_rgb, md: dict | None = None) -> bool:
        """Save the frame if the recording period has elapsed. Returns True if saved."""
        now = time.monotonic()
        if now - self._last < self.period:
            return False
        with self._lock:
            self._last = now
            name = self.dir / "frames" / f"{self.count:06d}.jpg"
            bgr = self.cv2.cvtColor(frame_rgb, self.cv2.COLOR_RGB2BGR)
            self.cv2.imwrite(str(name), bgr, [self.cv2.IMWRITE_JPEG_QUALITY, self.quality])
            md = md or {}
            self._w.writerow([self.count, f"{now:.4f}", md.get("SensorTimestamp", ""),
                              md.get("ExposureTime", ""), md.get("AnalogueGain", "")])
            self.count += 1
        return True

    def close(self) -> dict:
        with self._lock:
            self._csv.close()
            self.meta["frames"] = self.count
            self.meta["stopped"] = datetime.now().isoformat(timespec="seconds")
            (self.dir / "meta.json").write_text(json.dumps(self.meta, indent=2))
        return {"dir": str(self.dir), "frames": self.count}


def fixed_controls(cfg) -> dict:
    """Picamera2 controls from vision_config; refuses to run with nothing fixed."""
    c = {"AeEnable": False, "AwbEnable": False}
    exp, gain, cg = cfg.require("EXPOSURE_US", "ANALOGUE_GAIN", "COLOUR_GAINS")
    c.update({"ExposureTime": int(exp), "AnalogueGain": float(gain), "ColourGains": tuple(cg)})
    if cfg.LENS_POSITION is not None:
        c.update({"AfMode": 0, "LensPosition": float(cfg.LENS_POSITION)})   # 0 = manual
    return c


def open_camera(controls: dict | None, fps: int = 15):
    from picamera2 import Picamera2

    cam = Picamera2()
    # full-FOV sensor mode scaled to 640x480 (avoid a cropped mode: it would change the FOV)
    modes = sorted(cam.sensor_modes, key=lambda m: -m["size"][0] * m["size"][1])
    full = next((m for m in modes if abs(m["size"][0] / m["size"][1] - 4 / 3) < 0.02), modes[0])
    from robot.vision_config import VisionConfig, camera_transform_kwargs
    cfg = cam.create_video_configuration(main={"size": (640, 480), "format": "RGB888"},
                                         raw={"size": full["size"]},
                                         controls={"FrameRate": fps, **(controls or {})},
                                         **camera_transform_kwargs(VisionConfig.from_env()))
    cam.configure(cfg)
    cam.start()
    return cam, {"sensor_mode": full["size"], "model": cam.camera_properties.get("Model")}


def probe_controls(seconds: float = 3.0) -> dict:
    """Let AE/AWB settle on the track, then print values to put in vision_config."""
    cam, info = open_camera({"AeEnable": True, "AwbEnable": True})
    time.sleep(seconds)
    md = cam.capture_metadata()
    cam.stop()
    out = {"camera": info, "auto_exposure_us": md.get("ExposureTime"), "auto_gain": md.get("AnalogueGain"),
           "colour_gains": md.get("ColourGains"), "lens_position": md.get("LensPosition")}
    exp = md.get("ExposureTime") or 20000
    gain = md.get("AnalogueGain") or 1.0
    # keep the same brightness with a short exposure: exposure x gain constant, exposure <= 5 ms
    target = min(exp, 5000)
    out["suggested"] = {"EXPOSURE_US": int(target), "ANALOGUE_GAIN": round(min(16.0, gain * exp / target), 2),
                        "COLOUR_GAINS": [round(g, 3) for g in (md.get("ColourGains") or (1.0, 1.0))]}
    return out


def main() -> None:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from robot.vision_config import VisionConfig

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--probe-controls", action="store_true")
    ap.add_argument("--domain", choices=DOMAINS)
    ap.add_argument("--lighting", choices=LIGHTING, default="normal")
    ap.add_argument("--floor", choices=FLOORS, default="tile")
    ap.add_argument("--notes", default="")
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--fps", type=float, default=6)
    ap.add_argument("--out", default=os.environ.get("POTHOLEPI_SESSIONS", str(Path.home() / "sessions")))
    a = ap.parse_args()

    if a.probe_controls:
        print(json.dumps(probe_controls(), indent=2))
        print("Put the 'suggested' values in vision/robot/vision_config.py (or POTHOLEPI_VISION_* env vars).")
        return
    if not a.domain:
        ap.error("--domain is required (mock, real or empty)")
    cfg = VisionConfig.from_env()
    controls = fixed_controls(cfg)
    cam, info = open_camera(controls)
    rec = SessionRecorder(a.out, make_meta(a.domain, a.lighting, a.floor, a.notes, controls,
                                           {"camera": info, "calibration": {
                                               "tilt_deg": cfg.TILT_DEG, "vfov_deg": cfg.VFOV_DEG}}), a.fps)
    print(f"recording to {rec.dir} for {a.seconds:.0f} s at {a.fps} FPS... Ctrl+C to stop early")
    t_end = time.monotonic() + a.seconds
    try:
        while time.monotonic() < t_end:
            req = cam.capture_request()
            try:
                frame = req.make_array("main")[:, :, ::-1]   # "RGB888" is BGR in memory -> RGB
                rec.offer(frame, req.get_metadata())
            finally:
                req.release()
    except KeyboardInterrupt:
        pass
    finally:
        cam.stop()
        print(json.dumps(rec.close()))


if __name__ == "__main__":
    main()
