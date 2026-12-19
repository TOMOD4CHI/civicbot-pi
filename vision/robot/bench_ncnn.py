"""
Time the detector on the Pi: crop + letterbox (pre), ncnn net, decode (post).

    python -m robot.bench_ncnn --param models/pothole_ncnn_model/model.ncnn.param \
        --bin models/pothole_ncnn_model/model.ncnn.bin [--camera] [--image frame.jpg] \
        [--seconds 300] [--threads 4] [--crop 120 460]

--camera uses Picamera2 (car service stopped); otherwise a test image or a
synthetic frame is used. Run it for 5 minutes with the car service's GPS and
motors active elsewhere if possible, then check throttling:

    vcgencmd get_throttled      # must print throttled=0x0
"""
from __future__ import annotations

import argparse
import json
import platform
import time

import numpy as np

from .ncnn_detector import NcnnDetector


def percentile(xs, q):
    return float(np.percentile(np.asarray(xs) * 1000, q)) if xs else float("nan")


def summarize(timings: list[dict], wall: float, frames: int) -> dict:
    out = {"frames": frames, "wall_s": round(wall, 1), "fps_end_to_end": round(frames / wall, 2) if wall else 0}
    for k in ("pre", "net", "post", "total"):
        xs = [t[k] for t in timings]
        out[f"{k}_ms_p50"] = round(percentile(xs, 50), 2)
        out[f"{k}_ms_p95"] = round(percentile(xs, 95), 2)
    out["fps_detector_p50"] = round(1000 / out["total_ms_p50"], 2) if out["total_ms_p50"] else 0
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--param", required=True)
    ap.add_argument("--bin", required=True)
    ap.add_argument("--image", default=None)
    ap.add_argument("--camera", action="store_true")
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--nc", type=int, default=1)
    ap.add_argument("--crop", nargs=2, type=int, default=None, metavar=("Y0", "Y1"))
    ap.add_argument("--conf", type=float, default=0.25)
    a = ap.parse_args()

    y0, y1 = a.crop if a.crop else (None, None)
    det = NcnnDetector(a.param, a.bin, (224, 480), a.nc, a.threads, y0, y1)
    det.load()

    cam = None
    if a.camera:
        from picamera2 import Picamera2

        from robot.vision_config import VisionConfig, camera_transform_kwargs
        cam = Picamera2()
        cam.configure(cam.create_video_configuration(main={"size": (640, 480), "format": "RGB888"},
                                                     **camera_transform_kwargs(VisionConfig.from_env())))
        cam.start()
        get = lambda: cam.capture_array("main")[:, :, ::-1]   # BGR in memory -> RGB
    elif a.image:
        import cv2
        frame = cv2.cvtColor(cv2.imread(a.image), cv2.COLOR_BGR2RGB)
        if frame.shape[:2] != (480, 640):
            frame = cv2.resize(frame, (640, 480))
        get = lambda: frame
    else:
        rng = np.random.default_rng(0)
        frame = (rng.random((480, 640, 3)) * 255).astype(np.uint8)
        get = lambda: frame

    for _ in range(5):          # warm-up
        det.detect(get(), a.conf)
    timings, n = [], 0
    t0 = time.perf_counter()
    next_print = t0 + 10
    try:
        while time.perf_counter() - t0 < a.seconds:
            det.detect(get(), a.conf)
            timings.append(det.timings)
            n += 1
            if time.perf_counter() > next_print:
                s = summarize(timings[-100:], 1, 1)
                print(f"{time.perf_counter() - t0:5.0f}s  total p50 {s['total_ms_p50']:.1f} ms  "
                      f"p95 {s['total_ms_p95']:.1f} ms  (~{s['fps_detector_p50']:.1f} FPS)", flush=True)
                next_print += 10
    except KeyboardInterrupt:
        pass
    finally:
        if cam:
            cam.stop()
    res = summarize(timings, time.perf_counter() - t0, n)
    res.update({"threads": a.threads, "machine": platform.machine(), "node": platform.node(),
                "source": "camera" if a.camera else (a.image or "random")})
    print(json.dumps(res, indent=2))
    if res["fps_end_to_end"] < 6:
        print("BELOW TARGET: < 6 FPS end to end.")
    print("Now run:  vcgencmd get_throttled   (expected: throttled=0x0; anything else = under-voltage "
          "or thermal throttling, fix power/cooling before trusting these numbers)")


if __name__ == "__main__":
    main()
