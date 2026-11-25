# Pothole dataset card

One class: `pothole`. Built by `python -m training.build_dataset` (sources and licences: vision/DATA_SOURCES.md).

## Share of each source in the training split

| domain | images | share |
|---|---|---|
| synth | 9552 | 71.1 % |
| road | 2814 | 20.9 % |
| warp | 1069 | 8.0 % |

## Split statistics

| split/domain | images | boxes | empty images | hidden small boxes |
|---|---|---|---|---|
| test/road | 366 | 566 | 21 (6 %) | 47 |
| test/synth | 1212 | 947 | 471 (39 %) | 0 |
| test/warp | 119 | 129 | 0 (0 %) | 0 |
| train/road | 2814 | 4091 | 221 (8 %) | 486 |
| train/synth | 9552 | 7336 | 3852 (40 %) | 7 |
| train/warp | 1069 | 1157 | 0 (0 %) | 0 |
| val/road | 348 | 538 | 21 (6 %) | 52 |
| val/synth | 1226 | 923 | 522 (43 %) | 1 |
| val/warp | 119 | 132 | 0 (0 %) | 0 |

## Cleaning log

| step | before | after | notes |
|---|---|---|---|
| gather | 17034 | 17034 | {"by_source": {"rdd2022": 3610, "keremberke": 90, "warp": 1334, "synth": 12000}} |
| audit | 17034 | 16856 | {"list": "C:/Users/ouart/Downloads/robot-car/pothole-data/audit_remove.txt"} |
| integrity | 16856 | 16856 |  |
| exact_dup | 16856 | 16856 |  |
| near_dup | 16856 | 16825 | {"dropped_by_source": {"rdd2022": 21, "synth": 10}} |
| labels | 16412 | 15819 | {"hidden_small_boxes": 593} |

## Known biases

- Road-view images (RDD2022, keremberke) are dashcam/handheld views from 1-1.5 m: right appearance, wrong geometry. Warped images (B) fix the geometry approximately; texture and depth cues are not.
- Synthetic images use procedural floors and mock-like dark shapes; real floors, lighting and mock materials will differ. Only recorded robot sessions (D) measure the real accuracy.
- RDD2022 country mix is unbalanced (India dominates D40).
- Synthetic cameras are sampled (tilt 8-32 deg, VFOV 40-50 deg) because the robot is not calibrated yet.
- The test split is frozen (test_groups.json): never tune on it.
