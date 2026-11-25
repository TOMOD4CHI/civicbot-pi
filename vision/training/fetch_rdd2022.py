"""
Fetch only the pothole (D40) images of RDD2022 without downloading the 13 GB zip.

    python -m training.fetch_rdd2022 [--countries Japan India ...] [--workers 16]

The figshare file supports HTTP range requests, so the zip's central directory
is read remotely, then all annotation XMLs (fetched in contiguous spans), then
only the images whose XML contains a D40 object. RDD2022 class codes
(Arya et al. 2022, arXiv:2209.08538): D00 longitudinal crack, D10 transverse
crack, D20 alligator crack, D40 pothole. Licence CC BY 4.0.
Output: RAW/rdd2022/<Country>/{images,xmls}/ + manifest.json
"""
from __future__ import annotations

import argparse
import io
import json
import struct
import time
import zlib
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath

from .paths import RAW

URL = "https://ndownloader.figshare.com/files/38030910"
UA = {"User-Agent": "pothole-dataset-builder/1.0 (research)"}
POTHOLE = "D40"


def http_range(url: str, start: int, end: int, retries: int = 8) -> bytes:
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={**UA, "Range": f"bytes={start}-{end}"})
            with urllib.request.urlopen(req, timeout=120) as r:
                if r.status != 206:
                    raise IOError(f"server ignored the Range header (HTTP {r.status})")
                return r.read()
        except urllib.error.HTTPError as e:
            if attempt == retries - 1:
                raise
            # 429 = rate limited: honour Retry-After, otherwise back off hard
            wait = float(e.headers.get("Retry-After") or 0) if e.code == 429 else 0
            time.sleep(max(wait, min(120, 5 * 2 ** attempt)))
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(min(60, 2 ** attempt))
    raise AssertionError


class RemoteFile(io.RawIOBase):
    """
    Seekable read-only view of bytes [base, base + size) of a remote file, over
    HTTP ranges, with an in-memory span cache. RDD2022 nests one *stored*
    (uncompressed) zip per country, so an inner zip is just a byte range.
    """

    def __init__(self, url: str, base: int = 0, size: int | None = None):
        if size is None:
            req = urllib.request.Request(url, headers={**UA, "Range": "bytes=0-0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                size = int(r.headers["Content-Range"].split("/")[1]) - base
        self.url, self.base, self.size = url, base, size
        self.pos, self.spans = 0, []   # spans: [(start, bytes)] relative to base

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, off, whence=0):
        self.pos = {0: off, 1: self.pos + off, 2: self.size + off}[whence]
        return self.pos

    def prefetch(self, start: int, end: int) -> None:
        self.spans.append((start, http_range(self.url, self.base + start, self.base + end - 1)))

    def readinto(self, b):
        n = min(len(b), self.size - self.pos)
        if n <= 0:
            return 0
        for s, data in self.spans:
            if s <= self.pos and self.pos + n <= s + len(data):
                b[:n] = data[self.pos - s:self.pos - s + n]
                self.pos += n
                return n
        data = http_range(self.url, self.base + self.pos, self.base + self.pos + n - 1)
        b[:len(data)] = data
        self.pos += len(data)
        return len(data)


def spans_for(infos: list[zipfile.ZipInfo], max_gap: int = 4 << 20, max_span: int = 256 << 20):
    """Group entries into contiguous byte spans (local header + data, with slack)."""
    infos = sorted(infos, key=lambda i: i.header_offset)
    spans, cur = [], None
    for i in infos:
        s, e = i.header_offset, i.header_offset + 30 + len(i.filename.encode()) + 1024 + i.compress_size
        if cur and s - cur[1] <= max_gap and e - cur[0] <= max_span:
            cur[1] = max(cur[1], e)
        else:
            if cur:
                spans.append(tuple(cur))
            cur = [s, e]
    if cur:
        spans.append(tuple(cur))
    return spans


def parse_xml(data: bytes) -> list[dict]:
    root = ET.fromstring(data)
    objs = []
    for o in root.iter("object"):
        bb = o.find("bndbox")
        if bb is None:
            continue
        objs.append({"name": (o.findtext("name") or "").strip(),
                     **{k: float(bb.findtext(k)) for k in ("xmin", "ymin", "xmax", "ymax")}})
    size = root.find("size")
    w = int(float(size.findtext("width"))) if size is not None else None
    h = int(float(size.findtext("height"))) if size is not None else None
    return [{"w": w, "h": h, "objects": objs}]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--countries", nargs="*", default=None, help="default: all with train annotations")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-images", type=int, default=0, help="per country, 0 = all")
    args = ap.parse_args()

    out = RAW / "rdd2022"
    out.mkdir(parents=True, exist_ok=True)
    outer_rf = RemoteFile(URL)
    print(f"remote zip: {outer_rf.size / 1e9:.2f} GB")
    outer = zipfile.ZipFile(io.BufferedReader(outer_rf, buffer_size=1 << 20))
    inner = {PurePosixPath(i.filename).stem: i for i in outer.infolist() if i.filename.endswith(".zip")}
    countries = sorted(inner)
    if args.countries:
        countries = [c for c in countries if c in args.countries]
    print("country zips:", {c: f"{inner[c].file_size / 1e9:.2f} GB" for c in countries})

    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else         {"source": URL, "licence": "CC BY 4.0", "countries": {}}
    manifest["fetched"] = time.strftime("%Y-%m-%d")
    for country in countries:
        info = inner[country]
        if info.compress_type != zipfile.ZIP_STORED:
            raise IOError(f"{country}.zip is compressed inside the outer zip; range access impossible")
        rf = RemoteFile(URL, _data_offset(URL, info), info.file_size)
        zf = zipfile.ZipFile(io.BufferedReader(rf, buffer_size=1 << 20))
        names = zf.infolist()
        by_name = {i.filename: i for i in names}
        cx = [i for i in names if i.filename.lower().endswith(".xml") and "/annotations/" in i.filename]
        rf.spans.clear()
        for s, e in spans_for(cx):
            rf.prefetch(s, min(e, rf.size))
        annos = {}
        for i in cx:
            try:
                annos[i.filename] = parse_xml(zf.read(i))[0]
            except ET.ParseError:
                pass
        rf.spans.clear()
        with_pothole = {k: v for k, v in annos.items() if any(o["name"] == POTHOLE for o in v["objects"])}
        names_seen = {}
        for v in annos.values():
            for o in v["objects"]:
                names_seen[o["name"]] = names_seen.get(o["name"], 0) + 1
        picks = sorted(with_pothole)
        if args.max_images:
            picks = picks[:args.max_images]

        (out / country / "images").mkdir(parents=True, exist_ok=True)
        (out / country / "xmls").mkdir(parents=True, exist_ok=True)

        failed = []

        def fetch(xml_name: str) -> str | None:
            try:
                return _fetch(xml_name)
            except Exception as e:   # keep going; failures are listed in the manifest
                failed.append((xml_name, str(e)))
                return None

        def _fetch(xml_name: str) -> str | None:
            stem = PurePosixPath(xml_name).stem
            img_name = xml_name.replace("/annotations/xmls/", "/images/").rsplit(".", 1)[0] + ".jpg"
            member = by_name.get(img_name)
            if member is None:
                return None
            dst = out / country / "images" / f"{stem}.jpg"
            if not dst.exists():
                # each worker does its own two range requests: the shared ZipFile is not thread-safe
                dst.write_bytes(_read_member(rf.url, member, rf.base))
            (out / country / "xmls" / f"{stem}.json").write_text(json.dumps(annos[xml_name]))
            return stem

        with ThreadPoolExecutor(args.workers) as ex:
            got = [s for s in ex.map(fetch, picks) if s]
        manifest["countries"][country] = {"annotated_images": len(annos), "with_D40": len(with_pothole),
                                          "downloaded": len(got), "failed": len(failed),
                                          "class_counts": names_seen}
        print(f"{country}: {len(annos)} annotated, {len(with_pothole)} with D40, downloaded {len(got)}; "
              f"classes {names_seen}", flush=True)
        manifest_path.write_text(json.dumps(manifest, indent=2))


def _data_offset(url: str, info: zipfile.ZipInfo, base: int = 0) -> int:
    """Absolute offset of a member's data (after its local header)."""
    hdr = http_range(url, base + info.header_offset, base + info.header_offset + 29)
    if struct.unpack("<I", hdr[:4])[0] != 0x04034B50:
        raise IOError("bad local header")
    name_len, extra_len = struct.unpack("<HH", hdr[26:30])
    return base + info.header_offset + 30 + name_len + extra_len


def _read_member(url: str, info: zipfile.ZipInfo, base: int = 0) -> bytes:
    """Read one stored/deflated member with two range requests (thread-safe, no shared state)."""
    start = _data_offset(url, info, base)
    raw = http_range(url, start, start + info.compress_size - 1)
    if info.compress_type == zipfile.ZIP_STORED:
        return raw
    if info.compress_type == zipfile.ZIP_DEFLATED:
        return zlib.decompress(raw, -15)
    raise IOError(f"unsupported compression {info.compress_type}")


if __name__ == "__main__":
    main()
