# YOLO pothole detector: evidence on real photographs

This folder shows the pothole detector that runs on the car finding real potholes in real photographs. Every image
in it was produced by the car's own code (detector and overlay), run on the Raspberry Pi. It is the material for
the YOLO part of the final report.

## 1. What was tested

| Item | Value |
|---|---|
| Model | YOLO11n, one class (`pothole`), exported to NCNN (FP32), see [MODEL_CARD.md](MODEL_CARD.md) |
| Where it ran | the Raspberry Pi 4 of the car, CPU only, same code as in the car service (`vision/robot/ncnn_detector.py`) |
| Drawing | the car's live-stream overlay (`vision/robot/overlay.py`, `draw_boxes`): a coloured box and the label `pothole NN%` |
| Candidate threshold | 0.35: below it nothing is drawn |
| Confirm threshold | 0.45: a box with a score at or above it is drawn red, a box between 0.35 and 0.45 amber. In the car, red also requires the 3-of-5 rule (see section 4), which cannot be applied to a single photo; here red only means "score of 0.45 or more" |
| Input | each photo fitted into a 640 x 480 frame (aspect ratio kept, grey bars), like a camera frame |
| Region | the whole frame |

## 2. The photographs

- Source: the public category "Potholes" of Wikimedia Commons (free licences, each credited below).
- Selection: from the 36 photos of that category that could be downloaded, ten were chosen by looking at them,
  **before the model was run**. Rule: one pothole in plain view, taken straight on, on bare asphalt, with no
  vehicles, people, buildings, kerbs or litter around it. The model's output played no part in the choice.
- All ten chosen photos are reported below, including the ones where the model did not detect anything.

## 3. Results

**The detector found the pothole in 7 of the 10 photographs**, each time with exactly one box on the pothole and no
other box in the picture. The scores of the 7 detections range from 0.65 to 0.83.

| Image | Detected | Best score | Boxes drawn | Source (Wikimedia Commons) | Author | Licence |
|---|---|---|---|---|---|---|
| p00 | no | 0.23 | 0 | [Aicp - 1.jpg](https://commons.wikimedia.org/wiki/File%3AAicp_-_1.jpg) | Flp cp | CC BY-SA 4.0 |
| p07 | **yes** | 0.65 | 1 | [Bache destruido.jpg](https://commons.wikimedia.org/wiki/File%3ABache_destruido.jpg) | El bananin alocado | CC BY-SA 4.0 |
| p10 | **yes** | 0.82 | 1 | [Bache en la escuela.jpg](https://commons.wikimedia.org/wiki/File%3ABache_en_la_escuela.jpg) | Nuggyland | CC BY 4.0 |
| p15 | **yes** | 0.80 | 1 | [Bache ENP 1.jpg](https://commons.wikimedia.org/wiki/File%3ABache_ENP_1.jpg) | Señor Cobaya | CC BY 4.0 |
| p18 | **yes** | 0.76 | 1 | [Bache mediano.jpg](https://commons.wikimedia.org/wiki/File%3ABache_mediano.jpg) | Dan crxs | CC BY 4.0 |
| p19 | **yes** | 0.80 | 1 | [Bache Noviembre.jpg](https://commons.wikimedia.org/wiki/File%3ABache_Noviembre.jpg) | Msofiaa | CC BY 4.0 |
| p20 | **yes** | 0.83 | 1 | [Bache pequeño 1.jpg](https://commons.wikimedia.org/wiki/File%3ABache_peque%C3%B1o_1.jpg) | Nalilanii | CC BY 4.0 |
| p21 | **yes** | 0.69 | 1 | [Bache pequeño CDMX.jpg](https://commons.wikimedia.org/wiki/File%3ABache_peque%C3%B1o_CDMX.jpg) | PilinsaurioRex | CC0 |
| p28 | no | 0.19 | 0 | [Brv-2.jpg](https://commons.wikimedia.org/wiki/File%3ABrv-2.jpg) | Venus van | CC BY-SA 4.0 |
| p36 | no | 0.34 | 0 | [Otro bache.jpg](https://commons.wikimedia.org/wiki/File%3AOtro_bache.jpg) | AnonymousUnknown author | CC0 |

Reading the table: "Detected" means a box was drawn (best score at or above the 0.35 candidate threshold). All seven
detections are at or above 0.45 (drawn red); none is in the amber band.

The three photographs without a detection:

- **p36** scored 0.34, just below the 0.35 threshold: a pothole with deep cracks and loose material, shot very close.
  A threshold of 0.30 would have drawn it.
- **p00** scored 0.23: a small, light patch filled with rubble, seen at a grazing angle under tree shadows.
- **p28** scored 0.19: a night photograph, dark and low contrast.

### Figures (photo on the left, detector and overlay on the right)

### p10
![p10](side-by-side/p10.jpg)

### p15
![p15](side-by-side/p15.jpg)

### p19
![p19](side-by-side/p19.jpg)

### p20
![p20](side-by-side/p20.jpg)

### p18
![p18](side-by-side/p18.jpg)

### p21
![p21](side-by-side/p21.jpg)

### p07
![p07](side-by-side/p07.jpg)

### p36
![p36](side-by-side/p36.jpg)

### p00
![p00](side-by-side/p00.jpg)

### p28
![p28](side-by-side/p28.jpg)

## 4. What this shows, and what it does not

- It shows that the deployed model, running on the Pi with the car's own code, localises potholes on real
  photographs, with the box on the pothole and a confidence between 65 % and 83 %.
- It is a small, visual demonstration: **ten photographs are not an accuracy measurement**, and 7 of 10 must not be
  quoted as a recall figure.
- The photos were taken by people holding a camera about a metre above the road. The car's camera sits 10 cm above
  the floor, so the viewpoint differs. In the car, the detector also looks only at a band of the frame (the floor
  region) and a pothole must be seen in 3 of 5 consecutive frames before it is confirmed; neither applies to a
  single still photograph.
- The one held-out measurement on real road photographs that exists in the project is the model's mAP50 of 0.561
  on the real-photo test split (RDD2022 dashcam images, a different viewpoint again). It comes from the training
  run of 2026-11-23 (`vision/REPORT.md`, section 4) and was not re-run for this folder.
- No false-alarm measurement on potholeless road is part of this folder.

## 5. Reproduce

1. `python scripts/fetch_photos.py "Category:Potholes" p pos "Panorama|Bourke|Mont[oó]n de piedras|Indlela" 80`
   downloads the category with author and licence (Wikimedia limits the request rate; some files may need a retry).
2. Copy the ten chosen files (`p00 p07 p10 p15 p18 p19 p20 p21 p28 p36`) to the Pi and run
   `python scripts/run_on_pi.py <input_dir> <output_dir>` with the car's virtual environment. It writes `raw/`,
   `annotated/` and `results.json`.
3. `python scripts/make_figures.py` rebuilds `side-by-side/` and `results_table.md`.

Files: `raw/` (photos as the model saw them), `annotated/` (with the overlay), `side-by-side/` (figures for the report),
`results.json` (every detection with its box), `attribution.json` (sources, authors and licences).

## 6. Image credits

The photographs come from Wikimedia Commons and are used under the licences in the table of section 3 (CC BY 4.0,
CC BY-SA 4.0 or CC0). They were rescaled and framed to 640 x 480; the annotated copies carry the detector's box.
Share-alike photographs (CC BY-SA) keep that licence when reused. Authors and links are listed in the table and in
`attribution.json`.
