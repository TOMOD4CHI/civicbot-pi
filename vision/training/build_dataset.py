"""
Gather every source, clean it, split it by group, write an Ultralytics dataset.

    python -m training.build_dataset [--synth-cap 12000] [--sessions <dir>] [--remove audit_remove.txt]

Steps (each logs before/after counts to <DATASET>/build_log.json):
  1. gather      A: RDD2022 D40 + keremberke (road view), B: viewpoint warps,
                 C: synthetic renders, D: recorded sessions with labels (robot view)
  2. integrity   unreadable / tiny (< 64 px side) images removed
  3. duplicates  exact (md5) and near (pHash Hamming <= 3) removed, first kept
  4. labels      one class; boxes clipped; degenerate removed; boxes whose side
                 is < 12 px in the model input are HIDDEN (painted gray 114) and
                 counted as ignore regions, so they never act as false negatives
  5. split       by group (sequence block / source image / session), stratified by
                 domain, 80/10/10 by images; the test groups are FROZEN on first
                 build (test_groups.json) and reused afterwards
  6. write       images/{train,val,test}, labels/..., dataset.yaml, DATASET_CARD.md
Model-input scale per image: robot view min(480/w, 224/h) (the runtime letterbox);
road view 480/max(w, h) (training letterbox).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import yolo_labels
from .paths import DATASET, INTERIM, RAW, REPORTS

MIN_PX = 12
MIN_SIDE = 64
SPLIT = {"train": 0.8, "val": 0.1, "test": 0.1}


@dataclass
class Rec:
    path: str
    boxes: list                 # [[x1, y1, x2, y2], ...] pixels
    source: str                 # rdd2022/<Country>, keremberke, warp/<Country>, synth, session/<name>
    domain: str                 # road | warp | synth | mock | real | empty
    group: str
    view: str                   # road | robot
    ignore: list = field(default_factory=list)


# ------------------------------------------------------------------ gather
def gather_rdd() -> list[Rec]:
    out = []
    for cdir in sorted((RAW / "rdd2022").glob("*/images")):
        country = cdir.parent.name
        if country == "China_Drone":      # top-down: only used through the warp (B), not as road view
            continue
        for p in sorted(cdir.glob("*.jpg")):
            a = json.loads((cdir.parent / "xmls" / f"{p.stem}.json").read_text())
            boxes = [[o["xmin"], o["ymin"], o["xmax"], o["ymax"]] for o in a["objects"] if o["name"] == "D40"]
            num = int("".join(ch for ch in p.stem.split("_")[-1] if ch.isdigit()) or 0)
            out.append(Rec(str(p), boxes, f"rdd2022/{country}", "road", f"rdd/{country}/{num // 25}", "road"))
    return out


def rdd_group(country: str, stem: str) -> str:
    num = int("".join(ch for ch in stem.split("_")[-1] if ch.isdigit()) or 0)
    return f"rdd/{country}/{num // 25}"


def gather_keremberke() -> list[Rec]:
    out = []
    root = RAW / "keremberke_pothole_seg"
    for split in ("train", "valid", "test"):
        j = root / split / "_annotations.coco.json"
        if not j.exists():
            continue
        coco = json.loads(j.read_text())
        cats = {c["id"]: c["name"] for c in coco["categories"]}
        by_img = defaultdict(list)
        for an in coco["annotations"]:
            if cats.get(an["category_id"], "").lower().startswith("pothole"):
                x, y, w, h = an["bbox"]
                by_img[an["image_id"]].append([x, y, x + w, y + h])
        for im in coco["images"]:
            orig = im["file_name"].split("_jpg.rf.")[0]           # img_0001
            num = int("".join(ch for ch in orig if ch.isdigit()) or 0)
            out.append(Rec(str(root / split / im["file_name"]), by_img.get(im["id"], []), "keremberke",
                           "road", f"kerem/{num // 10}", "road"))
    return out


def gather_yolo_dir(d: Path, source_fn, domain: str, group_fn) -> list[Rec]:
    out = []
    metas = {}
    if (d / "meta.jsonl").exists():
        for line in (d / "meta.jsonl").read_text().splitlines():
            m = json.loads(line)
            metas[m["file"]] = m
    for p in sorted((d / "images").glob("*.jpg")):
        if metas and p.stem not in metas:
            continue            # written by an interrupted run without its metadata: unknown group
        m = metas.get(p.stem, {})
        img_h, img_w = _size(p)
        boxes = [list(b) for b in yolo_labels.read(d / "labels" / f"{p.stem}.txt", img_w, img_h)]
        out.append(Rec(str(p), boxes, source_fn(m, p), domain, group_fn(m, p), "robot"))
    return out


def gather_sessions(root: Path, crop: tuple[int, int] | None) -> list[Rec]:
    """Recorded sessions with labels/<frame>.txt (YOLO, full-frame coords) -> robot-view crops."""
    out = []
    for sdir in sorted(p for p in root.iterdir() if (p / "meta.json").exists()):
        meta = json.loads((sdir / "meta.json").read_text())
        labdir = sdir / "labels"
        if not labdir.exists():
            continue                 # unlabeled sessions are only used by evaluate_offline replays
        for p in sorted((sdir / "frames").glob("*.jpg")):
            lab = labdir / f"{p.stem}.txt"
            if not lab.exists():
                continue
            boxes = [list(b) for b in yolo_labels.read(lab, 640, 480)]
            r = Rec(str(p), boxes, f"session/{sdir.name}", meta["domain"], f"session/{sdir.name}", "robot")
            r.crop = crop
            out.append(r)
    return out


_size_cache: dict = {}


def _size(p) -> tuple[int, int]:
    p = str(p)
    if p not in _size_cache:
        im = cv2.imread(p, cv2.IMREAD_REDUCED_GRAYSCALE_2)
        _size_cache[p] = (im.shape[0] * 2, im.shape[1] * 2) if im is not None else (0, 0)
    return _size_cache[p]


# ------------------------------------------------------------------ cleaning
def phash64(img_gray: np.ndarray) -> int:
    small = cv2.resize(img_gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    d = cv2.dct(small)[:8, :8].flatten()
    med = np.median(d[1:])
    bits = d > med
    return int("".join("1" if b else "0" for b in bits), 2)


def near_duplicates(hashes: list[int], max_dist: int = 3) -> set[int]:
    """Indices to drop (keep the first). Exact for Hamming <= 3 via 4 x 16-bit buckets (pigeonhole)."""
    buckets = [defaultdict(list) for _ in range(4)]
    drop = set()
    for i, h in enumerate(hashes):
        cands = set()
        for k in range(4):
            cands.update(buckets[k][(h >> (16 * k)) & 0xFFFF])
        if any(bin(h ^ hashes[j]).count("1") <= max_dist for j in cands if j not in drop):
            drop.add(i)
            continue
        for k in range(4):
            buckets[k][(h >> (16 * k)) & 0xFFFF].append(i)
    return drop


def model_scale(view: str, w: int, h: int) -> float:
    return min(480 / w, 224 / h) if view == "robot" else 480 / max(w, h)


def clean_boxes(boxes, w, h, scale):
    keep, hide = [], []
    for x1, y1, x2, y2 in boxes:
        x1, x2 = sorted((max(0.0, min(w, x1)), max(0.0, min(w, x2))))
        y1, y2 = sorted((max(0.0, min(h, y1)), max(0.0, min(h, y2))))
        if x2 - x1 < 1 or y2 - y1 < 1:
            continue
        (keep if min(x2 - x1, y2 - y1) * scale >= MIN_PX else hide).append([x1, y1, x2, y2])
    return keep, hide


# ------------------------------------------------------------------ split
def split_groups(recs: list[Rec], frozen_test: set[str], seed: int = 0) -> dict[str, str]:
    """group -> split, stratified by domain, by image counts; frozen test groups stay in test."""
    assign = {}
    by_domain = defaultdict(lambda: defaultdict(int))
    for r in recs:
        by_domain[r.domain][r.group] += 1
    rng = random.Random(seed)
    for domain, groups in sorted(by_domain.items()):
        names = sorted(groups)
        rng.shuffle(names)
        total = sum(groups.values())
        counts = Counter()
        for g in names:
            if g in frozen_test:
                assign[g] = "test"
                counts["test"] += groups[g]
        for g in names:
            if g in assign:
                continue
            # put the group where the split is furthest below its target share
            deficit = {s: SPLIT[s] * total - counts[s] for s in SPLIT}
            if frozen_test:
                deficit["test"] = -1e9           # the test set never grows after freezing
            s = max(deficit, key=deficit.get)
            assign[g] = s
            counts[s] += groups[g]
    return assign


# ------------------------------------------------------------------ main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--synth-cap", type=int, default=12000)
    ap.add_argument("--warp-cap", type=int, default=4000)
    ap.add_argument("--sessions", default=None)
    ap.add_argument("--session-crop", default=None, help="Y0,Y1 rows (from vision_config) for session frames")
    ap.add_argument("--remove", default=None, help="file with image stems to remove (label audit)")
    ap.add_argument("--out", default=str(DATASET))
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    out = Path(a.out).resolve()        # absolute: dataset.yaml must not depend on the cwd
    log = {"steps": []}

    def step(name, before, after, **extra):
        log["steps"].append({"step": name, "before": before, "after": after, **extra})
        print(f"{name:12s} {before:7d} -> {after:7d} {extra if extra else ''}", flush=True)

    rng = random.Random(a.seed)
    recs = gather_rdd() + gather_keremberke()
    warp = gather_yolo_dir(INTERIM / "warp", lambda m, p: f"warp/{m.get('source', '?')}", "warp",
                           lambda m, p: rdd_group(m.get("source", "?"), m.get("src_image", p.stem)))
    synth = gather_yolo_dir(INTERIM / "synth", lambda m, p: "synth", "synth",
                            lambda m, p: f"synth/{int(m.get('seed', 0)) // 200}")
    rng.shuffle(warp)
    rng.shuffle(synth)
    recs += warp[:a.warp_cap] + synth[:a.synth_cap]
    if a.sessions:
        crop = tuple(int(x) for x in a.session_crop.split(",")) if a.session_crop else None
        if crop is None:
            raise SystemExit("--session-crop Y0,Y1 is required with --sessions (same crop as the robot)")
        recs += gather_sessions(Path(a.sessions), crop)
    step("gather", len(recs), len(recs), by_source=dict(Counter(r.source.split("/")[0] for r in recs)))

    removed = set()
    if a.remove and Path(a.remove).exists():
        removed = {l.strip() for l in Path(a.remove).read_text().splitlines() if l.strip() and not l.startswith("#")}
        n0 = len(recs)
        recs = [r for r in recs if Path(r.path).stem not in removed]
        step("audit", n0, len(recs), list=a.remove)

    # integrity + hashes
    good, md5s, phs, imgs_cache = [], [], [], {}
    n0 = len(recs)
    bad = Counter()
    for r in recs:
        raw = Path(r.path).read_bytes()
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            bad["unreadable"] += 1
            continue
        crop = getattr(r, "crop", None)
        if crop:
            img = img[crop[0]:crop[1]]
            r.boxes = [[x1, y1 - crop[0], x2, y2 - crop[0]] for x1, y1, x2, y2 in r.boxes]
        if min(img.shape[:2]) < MIN_SIDE:
            bad["tiny"] += 1
            continue
        good.append(r)
        md5s.append(hashlib.md5(raw).hexdigest())
        phs.append(phash64(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)))
        r.hw = img.shape[:2]
    recs = good
    step("integrity", n0, len(recs), **bad)

    n0 = len(recs)
    seen, keep = set(), []
    for i, h in enumerate(md5s):
        if h not in seen:
            seen.add(h)
            keep.append(i)
    recs, phs = [recs[i] for i in keep], [phs[i] for i in keep]
    step("exact_dup", n0, len(recs))
    n0 = len(recs)
    drop = near_duplicates(phs)
    dropped_sources = Counter(recs[i].source.split("/")[0] for i in drop)
    recs = [r for i, r in enumerate(recs) if i not in drop]
    step("near_dup", n0, len(recs), dropped_by_source=dict(dropped_sources))

    nb0 = sum(len(r.boxes) for r in recs)
    hidden = 0
    for r in recs:
        h, w = r.hw
        r.boxes, r.ignore = clean_boxes(r.boxes, w, h, model_scale(r.view, w, h))
        hidden += len(r.ignore)
    step("labels", nb0, sum(len(r.boxes) for r in recs), hidden_small_boxes=hidden)

    frozen_path = out.parent / f"{out.name}_test_groups.json"   # one frozen test set per dataset name
    frozen = set(json.loads(frozen_path.read_text())) if frozen_path.exists() else set()
    assign = split_groups(recs, frozen, a.seed)
    if not frozen:
        frozen_path.parent.mkdir(parents=True, exist_ok=True)
        frozen_path.write_text(json.dumps(sorted(g for g, s in assign.items() if s == "test"), indent=0))

    # write
    if out.exists():
        shutil.rmtree(out)
    stats = defaultdict(lambda: Counter())
    for s in SPLIT:
        (out / "images" / s).mkdir(parents=True)
        (out / "labels" / s).mkdir(parents=True)
    manifest = []
    for r in recs:
        s = assign[r.group]
        stem = (r.source.replace("/", "_") + "__" + Path(r.path).stem)[:150]
        dst = out / "images" / s / f"{stem}.jpg"
        crop = getattr(r, "crop", None)
        if r.ignore or crop:
            img = cv2.imread(r.path)
            if crop:
                img = img[crop[0]:crop[1]]
            for x1, y1, x2, y2 in r.ignore:
                cv2.rectangle(img, (int(x1), int(y1)), (int(np.ceil(x2)), int(np.ceil(y2))), (114, 114, 114), -1)
            cv2.imwrite(str(dst), img, [cv2.IMWRITE_JPEG_QUALITY, 95])
        else:
            shutil.copyfile(r.path, dst)
        h, w = r.hw
        yolo_labels.write(out / "labels" / s / f"{stem}.txt", r.boxes, w, h)
        st = stats[(s, r.domain)]
        st["images"] += 1
        st["boxes"] += len(r.boxes)
        st["empty"] += int(not r.boxes)
        st["hidden"] += len(r.ignore)
        manifest.append({"file": stem, "split": s, "source": r.source, "domain": r.domain, "group": r.group,
                         "orig": r.path, "boxes": len(r.boxes)})

    (out / "dataset.yaml").write_text(
        f"path: {out.as_posix()}\ntrain: images/train\nval: images/val\ntest: images/test\nnames:\n  0: pothole\n")
    (out / "manifest.jsonl").write_text("\n".join(json.dumps(m) for m in manifest))
    log["stats"] = {f"{s}/{d}": dict(c) for (s, d), c in sorted(stats.items())}
    log["frozen_test_groups"] = len(frozen) or sum(1 for v in assign.values() if v == "test")
    (out / "build_log.json").write_text(json.dumps(log, indent=2))
    write_card(out, log, stats, recs)
    overlays(out, manifest)
    print(json.dumps(log["stats"], indent=1))


def write_card(out: Path, log: dict, stats, recs) -> None:
    train_by_domain = Counter()
    for (s, d), c in stats.items():
        if s == "train":
            train_by_domain[d] += c["images"]
    tot = sum(train_by_domain.values()) or 1
    lines = ["# Pothole dataset card", "",
             "One class: `pothole`. Built by `python -m training.build_dataset` "
             "(sources and licences: vision/DATA_SOURCES.md).", "",
             "## Share of each source in the training split", "",
             "| domain | images | share |", "|---|---|---|"]
    for d, n in train_by_domain.most_common():
        lines.append(f"| {d} | {n} | {100 * n / tot:.1f} % |")
    lines += ["", "## Split statistics", "", "| split/domain | images | boxes | empty images | hidden small boxes |",
              "|---|---|---|---|---|"]
    for (s, d), c in sorted(stats.items()):
        lines.append(f"| {s}/{d} | {c['images']} | {c['boxes']} | {c['empty']} ({100 * c['empty'] / max(1, c['images']):.0f} %) | {c['hidden']} |")
    lines += ["", "## Cleaning log", "", "| step | before | after | notes |", "|---|---|---|---|"]
    for st in log["steps"]:
        notes = {k: v for k, v in st.items() if k not in ("step", "before", "after")}
        lines.append(f"| {st['step']} | {st['before']} | {st['after']} | {json.dumps(notes) if notes else ''} |")
    lines += ["", "## Known biases", "",
              "- Road-view images (RDD2022, keremberke) are dashcam/handheld views from 1-1.5 m: right appearance, wrong "
              "geometry. Warped images (B) fix the geometry approximately; texture and depth cues are not.",
              "- Synthetic images use procedural floors and mock-like dark shapes; real floors, lighting and mock "
              "materials will differ. Only recorded robot sessions (D) measure the real accuracy.",
              "- RDD2022 country mix is unbalanced (India dominates D40).",
              "- Synthetic cameras are sampled (tilt 8-32 deg, VFOV 40-50 deg) because the robot is not calibrated yet.",
              "- The test split is frozen (test_groups.json): never tune on it."]
    (out / "DATASET_CARD.md").write_text("\n".join(lines) + "\n")


def overlays(out: Path, manifest: list, per_source: int = 12, seed: int = 0) -> None:
    """Contact sheets with labels drawn, a random sample per source, for visual checks."""
    rng = random.Random(seed)
    by_src = defaultdict(list)
    for m in manifest:
        by_src[m["source"].split("/")[0] + ("/" + m["source"].split("/")[1] if m["source"].startswith(("warp", "rdd")) else "")].append(m)
    od = REPORTS / "overlays"
    od.mkdir(parents=True, exist_ok=True)
    for src, items in by_src.items():
        pick = rng.sample(items, min(per_source, len(items)))
        tiles = []
        for m in pick:
            img = cv2.imread(str(out / "images" / m["split"] / f"{m['file']}.jpg"))
            h, w = img.shape[:2]
            for x1, y1, x2, y2 in yolo_labels.read(out / "labels" / m["split"] / f"{m['file']}.txt", w, h):
                cv2.rectangle(img, (int(x1), int(y1)), (int(x2), int(y2)), (0, 0, 255), 2)
            s = 320 / w
            tiles.append(cv2.resize(img, (320, max(1, int(h * s)))))
        th = max(t.shape[0] for t in tiles)
        tiles = [cv2.copyMakeBorder(t, 0, th - t.shape[0], 0, 0, cv2.BORDER_CONSTANT, value=(255, 255, 255)) for t in tiles]
        while len(tiles) % 4:
            tiles.append(np.full_like(tiles[0], 255))
        rows = [np.hstack(tiles[i:i + 4]) for i in range(0, len(tiles), 4)]
        cv2.imwrite(str(od / f"{src.replace('/', '_')}.jpg"), np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 85])


if __name__ == "__main__":
    main()
