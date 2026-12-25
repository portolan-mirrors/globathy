"""Read the GLOBathy record on figshare: the change signal of this mirror.

GLOBathy is figshare collection 5243309 with four articles. Each article has a
version number, a ``modified_date`` and per-file MD5s in the public API, so
one request per article (five in all) tells whether anything changed. The
record this catalog was built from is ``tools/state/upstream.json``.

    python tools/upstream.py            # print the live record
    python tools/upstream.py --write    # store it as the build's record
    python tools/upstream.py --diff     # exit 3 if the live record differs
    python tools/upstream.py > live.json                         # save the record
    python tools/upstream.py --from live.json --file rasters     # url and md5
    python tools/upstream.py --write --from live.json            # store it

A rebuild saves the live record first, downloads the files it names, and
stores that same saved record at the end, so the state never names files
that were not built.

figshare refuses some browser-like User-Agents; the API answers this
script's plain one.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

API = "https://api.figshare.com/v2"
COLLECTION = 5243309
ARTICLES = {
    "rasters": 13404635,     # Bathymetry_Rasters.zip
    "parameters": 13402070,  # GLOBathy_basic_parameters.zip
    "hav": 13402124,         # GLOBathy_hAV_relationships.nc
    "scripts": 13402064,     # GLOBathy_python_scripts.zip
}
STATE = Path(__file__).resolve().parent / "state" / "upstream.json"
USER_AGENT = "portolan-mirrors-globathy/1 (+https://github.com/portolan-mirrors/globathy)"


def get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/json"})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except Exception:  # noqa: BLE001 - retried, then raised
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)
    raise AssertionError("unreachable")


def probe() -> dict:
    c = get(f"{API}/collections/{COLLECTION}")
    out = {"collection": {"id": c["id"], "doi": c["doi"], "version": c["version"],
                          "modified_date": c["modified_date"]},
           "articles": {}}
    for role, aid in ARTICLES.items():
        a = get(f"{API}/articles/{aid}")
        out["articles"][role] = {
            "id": a["id"], "title": a["title"], "doi": a["doi"], "version": a["version"],
            "license": a["license"]["name"],
            "published_date": a["published_date"], "modified_date": a["modified_date"],
            "files": [{"id": f["id"], "name": f["name"], "size": f["size"],
                       "md5": f.get("supplied_md5") or f.get("computed_md5"),
                       "download_url": f["download_url"]} for f in a["files"]],
        }
    return out


def changed_roles(old: dict, new: dict) -> list[str]:
    """The articles whose version, modification date or files differ."""
    roles = []
    for role in ARTICLES:
        a, b = old["articles"].get(role), new["articles"].get(role)
        if a is None or b is None:
            roles.append(role)
            continue
        keys = ("version", "modified_date", "license", "files")
        if any(a[k] != b[k] for k in keys):
            roles.append(role)
    return roles


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--write", action="store_true")
    g.add_argument("--diff", action="store_true")
    g.add_argument("--file", choices=list(ARTICLES),
                   help="print the download URL and MD5 of this article's file")
    ap.add_argument("--from", dest="src", type=Path,
                    help="use this saved record (the output of a plain run) instead of probing")
    a = ap.parse_args(argv)
    live = json.loads(a.src.read_text()) if a.src else probe()
    if a.file:
        f = live["articles"][a.file]["files"][0]
        print(f["download_url"], f["md5"])
        return 0
    if a.write:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(live, indent=1) + "\n")
        print(f"wrote {STATE}")
        return 0
    if a.diff:
        roles = changed_roles(json.loads(STATE.read_text()), live)
        print(json.dumps({"changed": roles}))
        return 3 if roles else 0
    print(json.dumps(live, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
