"""Check figshare for a new GLOBathy release and rebuild what changed.

One run:

1. Probe the figshare API (``tools/upstream.py``: five small requests) and
   compare each article's version, modification date, licence and file MD5s
   with ``tools/state/upstream.json``, the record this catalog was built from.
2. Nothing changed: print so and stop. Most runs end here.
3. The parameter CSV or the head-area-volume NetCDF files changed: download both
   (about 0.6 GB), check their MD5s against figshare, and rebuild the lake
   parameter GeoParquet and its PMTiles. The lake footprints (raster bounds,
   pixel counts, tiles) are read back from the published table, since the
   rasters did not change. The outgoing table is downloaded, checked against
   its recorded sha256, and staged as ``versions/<label>.parquet``: an
   earlier version is never overwritten. Then the state and the STAC are
   regenerated, ready for ``tools/upload_data.py`` and ``tools/publish.py``.
   If a previous run uploaded and then failed before its commit, the live
   table is newer than the record; the run then finds the recorded table
   archived in the bucket and resumes. A rebuilt table equal to the recorded
   one stages nothing.
4. Only metadata changed (the scripts article, an article's version or date
   with the same files, the collection): record it and regenerate the STAC.
   Nothing is downloaded or uploaded but the metadata.
5. The raster archive changed: 17 GB zipped and 18 GB unzipped do not fit on
   a hosted runner, so the run rebuilds nothing, keeps the old record, and
   reports ``manual=true``; the workflow opens an issue for a rebuild with
   ``tools/build_rasters.py`` on a larger machine (see AGENTS.md).
6. An article's licence is no longer CC0: nothing is rebuilt, recorded or
   published; ``manual=true`` and the workflow opens an issue.

``--check-live`` is publish.yml's guard: it fails when the published
collections are newer than this checkout's state.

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
import shutil
import subprocess
import sys
import urllib.error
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


def exists(url: str) -> bool:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": upstream.USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60):
            return True
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        raise


def version_label(old_state: dict, assets: dict) -> str:
    o = old_state["articles"]
    label = f"figshare-v{o['parameters']['version']}-v{o['hav']['version']}"
    if any(v["label"] == label for v in assets.get("versions", [])):
        label += "-" + assets["parameters"]["sha256"][:8]
    return label


def run(*args: str) -> None:
    subprocess.run([sys.executable, *args], check=True)


def rebuild_parameters(live: dict, old_state: dict, assets: dict) -> bool:
    """Rebuild the table; False when it came out byte-identical.

    The outgoing table must be the one tools/state/assets.json records. One
    exception: a run that uploaded and then failed before its commit leaves
    a newer table live and the outgoing one archived in the bucket under the
    label this run computes too. That archive, checked against the recorded
    sha256, lets the rerun finish instead of stopping for good."""
    stage = stage_dir()
    pa_, hav = live["articles"]["parameters"], live["articles"]["hav"]
    zpath = download(pa_["files"][0]["download_url"], WORK / pa_["files"][0]["name"],
                     pa_["files"][0]["md5"])
    nc = download(hav["files"][0]["download_url"], WORK / hav["files"][0]["name"],
                  hav["files"][0]["md5"])
    with zipfile.ZipFile(zpath) as z:
        z.extract(CSV_NAME, WORK)
    published = footprints_from_published(WORK / "scan.parquet")
    old = assets["parameters"]
    label = version_label(old_state, assets)
    vdir = stage / "lake-parameters" / "versions"
    vdir.mkdir(parents=True, exist_ok=True)
    archived = f"{PUBLIC}/lake-parameters/versions/{label}.parquet"
    if sha256(published) == old["sha256"]:
        # Archive the outgoing table before anything replaces it.
        published.rename(vdir / f"{label}.parquet")
    elif exists(archived) and sha256(download(archived, WORK / "archived.parquet")) == old["sha256"]:
        print(f"resuming: the outgoing table is already archived as {label}")
    else:
        raise SystemExit("the published table differs from tools/state/assets.json and no "
                         "archive of the recorded one exists: something else wrote to the "
                         "bucket; find it before syncing")
    entry = {"label": label, "size": old["size"], "sha256": old["sha256"],
             "rows": old["rows"], "built": assets["built"]}
    out = stage / TABLE
    run(str(ROOT / "tools" / "build_parameters.py"), "--csv", str(WORK / CSV_NAME),
        "--nc", str(nc), "--scan", str(WORK / "scan.parquet"), "--out", str(out))
    if sha256(out) == old["sha256"]:
        # Same bytes as the recorded table: nothing to version or upload.
        shutil.rmtree(stage / "lake-parameters")
        print("the rebuilt table equals the recorded one; nothing staged")
        return False
    run(str(ROOT / "tools" / "build_pmtiles.py"), str(out), str(out.with_suffix(".pmtiles")))
    assets.setdefault("versions", []).append(entry)
    (STATE / "assets.json").write_text(json.dumps(assets, indent=1) + "\n")
    run(str(ROOT / "tools" / "stage_state.py"), "--stage", str(stage), "--only", "parameters")
    return True


def files_changed(old: dict, live: dict, roles: tuple[str, ...]) -> bool:
    return any(old["articles"][r]["files"] != live["articles"][r]["files"] for r in roles)


def decide(old: dict, live: dict, force: bool = False) -> dict:
    """What a run does, from the stored and the live record alone."""
    roles = upstream.changed_roles(old, live)
    if live["collection"]["version"] != old["collection"]["version"]:
        roles.append("collection")
    manual = []
    if "rasters" in roles:
        manual.append("rasters")
    licences = {r: a["license"] for r, a in live["articles"].items() if a["license"] != "CC0"}
    if licences:
        # New terms need a person: publish nothing, record nothing.
        return {"changed": roles, "manual": manual + ["license"], "rebuild": False,
                "record": False, "licences": licences}
    rebuild = force or files_changed(old, live, ("parameters", "hav"))
    record = bool({"parameters", "hav", "scripts", "collection"} & set(roles))
    return {"changed": roles, "manual": manual, "rebuild": rebuild, "record": record}


def check_live(built: str) -> list[str]:
    """Collections whose live ``updated`` is later than this checkout's build:
    the bucket holds a build this checkout does not know, such as a sync whose
    commit failed. Publishing this checkout would put older metadata over it."""
    newer = []
    for coll in ("bathymetry", "lake-parameters"):
        url = f"{PUBLIC}/{coll}/collection.json"
        req = urllib.request.Request(url, headers={"User-Agent": upstream.USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                live = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue
            raise
        if live.get("updated", "") > built:
            newer.append(f"{coll}: live updated {live['updated']} is after this build, {built}")
    return newer


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--probe-only", action="store_true")
    ap.add_argument("--check-live", action="store_true",
                    help="exit 1 if the publication is newer than tools/state (for publish.yml)")
    ap.add_argument("--force", action="store_true",
                    help="rebuild the parameter table even if figshare did not change")
    a = ap.parse_args(argv)
    if a.check_live:
        newer = check_live(json.loads((STATE / "assets.json").read_text())["built"])
        for line in newer:
            print(line)
        if newer:
            print("commit the newer state first: rerun the sync's commit job, or the sync")
        return 1 if newer else 0
    old = json.loads((STATE / "upstream.json").read_text())
    live = upstream.probe()
    plan = decide(old, live, a.force)
    WORK.mkdir(parents=True, exist_ok=True)
    summary = {"changed": plan["changed"], "rebuilt": [], "manual": plan["manual"]}
    if a.probe_only:
        print(json.dumps(summary))
        return 0
    if plan["rebuild"]:
        assets = json.loads((STATE / "assets.json").read_text())
        if rebuild_parameters(live, old, assets):
            summary["rebuilt"].append("lake-parameters")
    record = plan["record"] or bool(summary["rebuilt"])
    if record:
        # Keep the old raster record until the rasters are rebuilt by hand,
        # so every run keeps reporting them.
        new = json.loads(json.dumps(live))
        if "rasters" in plan["changed"]:
            new["articles"]["rasters"] = old["articles"]["rasters"]
            if new["collection"] != old["collection"]:
                new["collection"] = old["collection"]
        (STATE / "upstream.json").write_text(json.dumps(new, indent=1) + "\n")
        run(str(ROOT / "tools" / "build_catalog.py"))
    (WORK / "summary.json").write_text(json.dumps(summary))
    output(changed=str(record).lower(), manual=str(bool(summary["manual"])).lower(),
           roles=",".join(plan["changed"] + (["license"] if "licences" in plan else []))
           or "none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
