# Recording protocol (robot-eye data, source D)

This is the only data that proves the system works, so record it carefully.
All commands run on the Pi from `~/civicbot-pi/vision`, with the car service
stopped (`sudo systemctl stop potholepi-car`) unless you record while driving.

## 0. Once: camera and mount
1. Run `rpicam-hello --list-cameras` and send me the sensor name (imx219 = Camera Module 2, ov5647 = CM1, imx708 = CM3).
2. Mount the lens **10 cm** above the floor, looking **straight ahead (0° tilt)**. The camera is mounted upside down on this robot, so every frame is rotated 180° in the camera pipeline (`CAMERA_ROTATE_180` in `robot/vision_config.py`, on by default; `POTHOLEPI_VISION_CAMERA_ROTATE_180=0` turns it off). The live stream, snapshots, `training.collect` and `robot.bench_ncnn --camera` all use it, so the floor is at the bottom of every frame. If you change it, redo the calibration. This is how the robot is built. The upper half of the frame is then above the horizon, and the floor nearer than about 0.22–0.27 m is out of view. A downward tilt of about 15° would show more floor (DECISIONS D1.3). If you add a tilt, recalibrate. Don't move the camera after calibration. If you do, redo steps 1–3 below.
3. **Focus:** on Camera Module 1/2, turn the lens (with the small focus tool) until a printed text page at **0.5 m** is sharp. On Camera Module 3, `LENS_POSITION = 2.0` does it.

## 1. Calibration photos (10 min)
1. Put tape marks on the floor, perpendicular to the view, at **0.15, 0.20, 0.30, 0.40, 0.50, 0.60, 0.80 and 1.00 m**, measured from the point straight below the lens. Use thin dark tape, 1 cm wide, and measure to the tape's near edge. With the camera straight ahead, the 0.15 m and 0.20 m marks are below the frame. Leave out any mark that is not visible; at least 4 visible marks are needed.
2. Take one photo with `python -m training.collect --probe-controls` first. This lets auto-exposure settle and prints `EXPOSURE_US`, `ANALOGUE_GAIN` and `COLOUR_GAINS`; put them in `robot/vision_config.py`. Then record a 3 s `empty` session over the marks.
3. Open frame `000000.jpg` in any image viewer that shows pixel coordinates. Write down the row (y) of each mark's near edge, and the first row where the chassis or the robot's shadow appears. Put them in `marks.json`: `{"height_m": 0.10, "marks": [[row, 0.15], [row, 0.20], ...]}`. Then run `python -m training.calibrate marks.json --chassis-row <row>` and send me the output, or just send me the photo.
4. **Focus check:** photograph a printed page at 0.3, 0.5 and 0.8 m. Text should be readable in all three.
5. **Speed:** time a straight 2 m run at full stick → `SPEED_AT_FULL_CMD_MPS = 2 / seconds`.

## 2. Sessions (at least 18, then the first 6 are enough for Gate B)

| # | domain | what | lighting | floor |
|---|---|---|---|---|
| 1–3 | empty | laps of the track, no potholes, with tape, cables and stains around | normal / dim / side | A |
| 4–6 | empty | same, second floor type | normal / dim / side | B |
| 7–12 | mock | 10 approaches each, different mock (15 / 25 / 35 cm) and angle (straight, ±30°) | normal ×2, dim ×2, side ×2 | A ×3, B ×3 |
| 13–15 | mock | two mocks in view, partly out of frame, near tape and dark patches | mixed | A, B, A |
| 16–18 | real | hand-held at 10 cm, same tilt as the robot (straight ahead), slow walk towards road potholes (outdoors, daylight) | bright / normal / dim | concrete, asphalt (`other`) |

Example: `python -m training.collect --domain mock --lighting dim --floor tile --notes "25cm mock, approaches 1-10, from 1.2 m, straight" --seconds 90`

## 3. Rules
- **Don't change the camera settings between sessions.** If you must change them, record new values in the notes.
- Each approach starts **beyond 1 m** and ends with the mock under the bumper. Drive at the demo speed (≤ 0.2 m/s).
- For distance checks (Gate B), put a tape mark next to the mock at a known distance, and say so in the notes.
- **Never crop or edit frames.** Copy the whole session folder back as-is: `scp -r admin@<pi>:~/sessions ./`.
- About a third of all frames should contain no pothole. Empty sessions measure the false alarms.
