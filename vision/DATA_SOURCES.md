# Data sources

Every image used for training or evaluation, with its licence. No search-engine
scraping, and nothing of unclear licence. Data stays outside git, under
`robot-car/pothole-data/` (see `training/paths.py`).

| # | Source | What we use | Licence | URL | Retrieved | How |
|---|---|---|---|---|---|---|
| A1 | **RDD2022**: multi-national Road Damage Dataset (Arya et al., CRDDC'2022), figshare DOI 10.6084/m9.figshare.21431547.v1 | Only images whose annotation contains class **D40 = pothole**. Class codes per the dataset paper (arXiv:2209.08538): D00 longitudinal crack, D10 transverse crack, D20 alligator crack, D40 pothole. The figshare `label_map.pbtxt` lists D00/D10/D20/D40. Other classes in the XMLs (`Repair`, `Block crack`) are not used as labels. | CC BY 4.0 | https://figshare.com/articles/dataset/RDD2022_-_The_multi-national_Road_Damage_Dataset_released_through_CRDDC_2022/21431547 | 2026-11-23 | `training/fetch_rdd2022.py` (HTTP range reads; per-country counts in `raw/rdd2022/manifest.json`) |
| A2 | **Pothole Detection v4 "Dataset_90"** by "IMACS Pothole Detection" (Roboflow Universe), mirrored as `keremberke/pothole-segmentation` on Hugging Face | 90 images, polygon masks of class `pothole`, converted to boxes | CC BY 4.0 (stated in the export's README.dataset.txt) | https://universe.roboflow.com/imacs-pothole-detection-wo8mu/pothole-detection-irkz9 · https://huggingface.co/datasets/keremberke/pothole-segmentation | 2026-11-23 | direct download of `data/{train,valid,test}.zip` |
| B | **Viewpoint-converted A1** (Czech, India, Japan, United_States, Norway dashcam; China_Drone top-down) | Ground-plane re-projection to the 10 cm camera, scale factor s ∈ {2, 3, 4} | derived from A1 (CC BY 4.0, attribution kept) | n/a | 2026-11-23 | `training/viewpoint_warp.py` |
| C | **Synthetic renders**: procedural floors, mock potholes, distractors | Fully generated: no external textures | own work | n/a | 2026-11-23 | `training/synth.py` |
| D | **Robot sessions** recorded with `training/collect.py` | Robot-eye frames of the mock track and of real potholes (hand-held at 10 cm) | own data | n/a | pending | `docs/RECORDING_PROTOCOL.md` |

## Considered and not used
- **Kaggle pothole datasets.** Downloading needs an account and an API token, and several are re-uploads whose original licence is unclear.
- **Roboflow Universe direct downloads.** The site blocks scripted access (HTTP 403), and the API needs a key. A2 is used through its CC BY 4.0 mirror instead.
- **Other Hugging Face pothole uploads** (e.g. `Ryukijano/Pothole-detection-Yolov8` "openrail", `rupesh002/*` "MIT"). These are re-uploads of third-party data whose stated licence may not match the original, so they are excluded under the "no unclear licence" rule.
- **External floor textures** (ambientCG / Poly Haven, CC0). They're reachable, but procedural floors avoid any dependency and let every parameter be randomised. Possible future addition.

## Attribution
RDD2022: D. Arya, H. Maeda, S. K. Ghosh, D. Toshniwal, Y. Sekimoto, "RDD2022: A multi-national image dataset for automatic road damage detection", 2022, CC BY 4.0.
Pothole Detection Dataset: IMACS Pothole Detection, Roboflow Universe, CC BY 4.0.
