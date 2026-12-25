"""Check figshare for a new GLOBathy release and rebuild what changed.

One run:

1. Probe the figshare API (``tools/upstream.py``: five small requests) and
   compare each article's version, modification date, licence and file MD5s
   with ``tools/state/upstream.json``, the record this catalog was built from.
2. Nothing changed: print so and stop. Most runs end here.
3. The parameter CSV or the head-area-volume NetCDF changed: download both
   (about 0.6 GB), check their MD5s against figshare, and rebuild the lake
   parameter GeoParquet and its PMTiles. The lake footprints (raster bounds,
   pixel counts, tiles) are read back from the published table, since the
   rasters did not change. The outgoing table is downloaded, checked against
   its recorded sha256, and staged as ``versions/<label>.parquet``: an
   earlier version is never overwritten. Then the state and the STAC are
   regenerated, ready for ``tools/upload_data.py`` and ``tools/publish.py``.
4. Only the scripts article changed: record it and regenerate the STAC.
5. The raster archive changed: 17 GB zipped and 18 GB unzipped do not fit on
   a hosted runner, so the run rebuilds nothing, keeps the old record, and
   reports ``manual=true``; the workflow opens an issue for a rebuild with
   ``tools/build_rasters.py`` on a larger machine (see AGENTS.md).

Results go to ``$GITHUB_OUTPUT`` (``changed``, ``manual``, ``roles``) and to
``work/sync/summary.json``.

    python tools/sync.py              # detect, rebuild what changed
    python tools/sync.py --probe-only # detect only
    python tools/sync.py --force      # rebuild the parameter table anyway
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
import upstream  # noqa: E402
from build_rasters import RES  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "tools" / "state"
WORK = ROOT / "work" / "sync"
PUBLIC = "https://data.source.coop/portolan-mirrors/globathy"
TABLE = "lake-parameters/globathy-lake-parameters.parquet"
CSV_NAME = "GLOBathy_basic_parameters/GLOBathy_basic_parameters(ALL_LAKES).csv"


def stage_dir() -> Path:
    from publish import load_config
    return (ROOT / load_config()["data_dir"]).resolve()


def output(**kv) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    for k, v in kv.items():
        print(f"{k}={v}")
        if path:
            with open(path, "a") as f:
                f.write(f"{k}={v}\n")


def download(url: str, dest: Path, md5: str | None = None) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": upstream.USER_AGENT})
    h = hashlib.md5()
    with urllib.request.urlopen(req, timeout=300) as r, dest.open("wb") as f:
        for chunk in iter(lambda: r.read(1 << 20), b""):
            h.update(chunk)
            f.write(chunk)
    if md5 and h.hexdigest() != md5:
        raise SystemExit(f"{dest.name}: md5 {h.hexdigest()} differs from figshare's {md5}")
    return dest


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def footprints_from_published(dest: Path) -> Path:
    """The per-lake raster footprints, in the scan layout build_parameters
    reads, from the published table."""
    src = download(f"{PUBLIC}/{TABLE}", WORK / "published.parquet")
    t = pq.read_table(src, columns=["Hylak_id", "raster_pixels", "raster_bbox"])
    bb = t.column("raster_bbox").combine_chunks()

    def px(values, origin, sign):
        return pa.array([round(sign * (v - origin) / RES) for v in values.to_pylist()],
                        pa.int64())
    col0 = px(bb.field("xmin"), -180, 1)
    row0 = px(bb.field("ymax"), 90, -1)
    width = pa.array([b - a for a, b in zip(col0.to_pylist(),
                                            px(bb.field("xmax"), -180, 1).to_pylist())])
    height = pa.array([b - a for a, b in zip(row0.to_pylist(),
                                             px(bb.field("ymin"), 90, -1).to_pylist())])
    scan = pa.table({"hylak_id": t.column("Hylak_id"), "col0": col0, "row0": row0,
                     "width": width, "height": height, "n_valid": t.column("raster_pixels")})
    pq.write_table(scan, dest)
    return src


def rebuild_parameters(live: dict, old_state: dict, assets: dict) -> bool:
    """Rebuild the table; False when it came out byte-identical."""
    stage = stage_dir()
    pa_, hav = live["articles"]["parameters"], live["articles"]["hav"]
    zpath = download(pa_["files"][0]["download_url"], WORK / pa_["files"][0]["name"],
                     pa_["files"][0]["md5"])
    nc = download(hav["files"][0]["download_url"], WORK / hav["files"][0]["name"],
                  hav["files"][0]["md5"])
    with zipfile.ZipFile(zpath) as z:
        z.extract(CSV_NAME, WORK)
    published = footprints_from_published(WORK / "scan.parquet")
    # Archive the outgoing table before anything replaces it.
    old = assets["parameters"]
    if sha256(published) != old["sha256"]:
        raise SystemExit("the published table differs from tools/state/assets.json: something "
                         "else wrote to the bucket; find it before syncing")
    o = old_state["articles"]
    label = f"figshare-v{o['parameters']['version']}-v{o['hav']['version']}"
    if any(v["label"] == label for v in assets.get("versions", [])):
        label += "-" + old["sha256"][:8]
    vdir = stage / "lake-parameters" / "versions"
    vdir.mkdir(parents=True, exist_ok=True)
    published.rename(vdir / f"{label}.parquet")
    assets.setdefault("versions", []).append(
        {"label": label, "size": old["size"], "sha256": old["sha256"],
         "rows": old["rows"], "built": assets["built"]})
    (STATE / "assets.json").write_text(json.dumps(assets, indent=1) + "\n")
    out = stage / TABLE
    py = sys.executable
    subprocess.run([py, str(ROOT / "tools" / "build_parameters.py"), "--csv", str(WORK / CSV_NAME),
                    "--nc", str(nc), "--scan", str(WORK / "scan.parquet"), "--out", str(out)],
                   check=True)
    subprocess.run([py, str(ROOT / "tools" / "build_pmtiles.py"), str(out),
                    str(out.with_suffix(".pmtiles"))], check=True)
    if sha256(out) == old["sha256"]:
        # Same rows, same bytes: nothing to version. Undo the archive.
        (vdir / f"{label}.parquet").unlink()
        assets["versions"].pop()
        (STATE / "assets.json").write_text(json.dumps(assets, indent=1) + "\n")
        print("the rebuilt table equals the published one; no new version")
        return False
    subprocess.run([py, str(ROOT / "tools" / "stage_state.py"), "--stage", str(stage),
                    "--only", "parameters"], check=True)
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--probe-only", action="store_true")
    ap.add_argument("--force", action="store_true",
                    help="rebuild the parameter table even if figshare did not change")
    a = ap.parse_args(argv)
    old = json.loads((STATE / "upstream.json").read_text())
    live = upstream.probe()
    roles = upstream.changed_roles(old, live)
    if live["collection"]["version"] != old["collection"]["version"]:
        roles.append("collection")
    WORK.mkdir(parents=True, exist_ok=True)
    summary = {"changed": roles, "rebuilt": [], "manual": []}
    if a.probe_only:
        print(json.dumps(summary))
        return 0
    if "rasters" in roles:
        summary["manual"].append("rasters")
    rebuild = a.force or bool({"parameters", "hav"} & set(roles))
    record = bool({"parameters", "hav", "scripts", "collection"} & set(roles))
    if rebuild:
        assets = json.loads((STATE / "assets.json").read_text())
        if rebuild_parameters(live, old, assets):
            summary["rebuilt"].append("lake-parameters")
    record = record or bool(summary["rebuilt"])
    if record:
        # Keep the old raster record until the rasters are rebuilt by hand,
        # so every run keeps reporting them.
        new = json.loads(json.dumps(live))
        if "rasters" in roles:
            new["articles"]["rasters"] = old["articles"]["rasters"]
        (STATE / "upstream.json").write_text(json.dumps(new, indent=1) + "\n")
        subprocess.run([sys.executable, str(ROOT / "tools" / "build_catalog.py")], check=True)
    (WORK / "summary.json").write_text(json.dumps(summary))
    output(changed=str(record).lower(), manual=str(bool(summary["manual"])).lower(),
           roles=",".join(roles) or "none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
