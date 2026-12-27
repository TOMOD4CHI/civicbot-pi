"""Download CC-licensed photos from Wikimedia Commons categories, keeping author + licence + page URL for each."""
import json, re, sys, time, urllib.parse, urllib.request

UA = {"User-Agent": "pothole-model-check/1.0 (research use)"}
API = "https://commons.wikimedia.org/w/api.php"


def members(category):
    out, cont = [], {}
    while True:
        q = {"action": "query", "format": "json", "generator": "categorymembers", "gcmtitle": category, "gcmtype": "file",
             "gcmlimit": "50", "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": "1024",
             "iiextmetadatafilter": "LicenseShortName|Artist", **cont}
        req = urllib.request.Request(API + "?" + urllib.parse.urlencode(q), headers=UA)
        d = json.load(urllib.request.urlopen(req, timeout=60))
        out += list((d.get("query", {}).get("pages", {})).values())
        if "continue" not in d:
            return out
        cont = d["continue"]
        time.sleep(0.5)


def run(category, prefix, outdir, skip_re, limit):
    import os
    os.makedirs(outdir, exist_ok=True)
    rows = []
    for p in members(category):
        ii = (p.get("imageinfo") or [None])[0]
        if not ii or ii["mime"] != "image/jpeg" or re.search(skip_re, p["title"], re.I):
            continue
        md = ii["extmetadata"]
        lic = md.get("LicenseShortName", {}).get("value", "?")
        if not lic.startswith(("CC", "Public")):
            continue
        rows.append({"title": p["title"], "url": ii.get("thumburl") or ii["url"], "page": ii["descriptionurl"] if "descriptionurl" in ii else "",
                     "license": lic, "artist": re.sub(r"<[^>]+>", "", md.get("Artist", {}).get("value", "?")).strip()[:80]})
    rows = rows[:limit]
    ok = []
    for i, r in enumerate(rows):
        fn = f"{outdir}/{prefix}{i:02d}.jpg"
        try:
            data = urllib.request.urlopen(urllib.request.Request(r["url"], headers=UA), timeout=60).read()
            open(fn, "wb").write(data)
            r["file"] = f"{prefix}{i:02d}.jpg"
            r["page"] = "https://commons.wikimedia.org/wiki/" + urllib.parse.quote(r["title"].replace(" ", "_"))
            ok.append(r)
        except Exception as e:
            print("skip", r["title"], e)
        time.sleep(2.5)
    json.dump(ok, open(f"{outdir}/attribution.json", "w"), indent=1, ensure_ascii=False)
    print(category, len(ok), "downloaded")


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]))
