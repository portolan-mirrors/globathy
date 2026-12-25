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
   regenerated, ready for ``tools/upload_data.py --data-dir work/sync/stage``
   and ``tools/publish.py``.
   A rebuilt table equal to the recorded one stages nothing, unless the
   live PMTiles are out of step (below).
   Every run first compares the publication with the state. A live
   collection newer than the state (a sync whose commit failed) stops the
   run. A live table of another size (a run that uploaded and failed) makes
   the run rebuild, find the recorded table archived in the bucket, and
   resume, figshare change or not. Live PMTiles of another size make it
   restage the table and PMTiles, even when the rebuilt table equals the
   recorded one.
4. Only metadata changed (the scripts article, an article's version or date
   with the same files, the collection): record it, move ``built``, and
   regenerate the STAC. Nothing is downloaded or uploaded but the metadata.
5. The raster archive changed: 17 GB zipped and 18 GB unzipped do not fit on
   a hosted runner, so the run rebuilds nothing, keeps the old record, and
   reports ``manual=true``; the workflow opens an issue for a rebuild with
   ``tools/build_rasters.py`` on a larger machine (see AGENTS.md).
6. An article's licence is no longer CC0: nothing is rebuilt, recorded or
   published; ``manual=true`` and the workflow opens an issue.

``--check-live`` is publish.yml's guard: it fails when the published
collections are newer than this checkout's state.

Results go to ``$GITHUB_OUTPUT`` (``changed``, ``manual``, ``roles``, and
``manual_reasons``: ``rasters`` only when the raster files changed,
``license`` when a licence did) and to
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
import stage_state  # noqa: E402
import upstream  # noqa: E402
from build_rasters import RES  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "tools" / "state"
WORK = ROOT / "work" / "sync"
PUBLIC = "https://data.source.coop/portolan-mirrors/globathy"
TABLE = "lake-parameters/globathy-lake-parameters.parquet"
PMTILES = "lake-parameters/globathy-lake-parameters.pmtiles"
CSV_NAME = "GLOBathy_basic_parameters/GLOBathy_basic_parameters(ALL_LAKES).csv"


def stage_dir() -> Path:
    """Where a sync stages what it rebuilt, in the bucket's layout: a directory
    of its own, never the maintainer's data_dir, so it can be emptied."""
    return WORK / "stage"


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


def fetch_json(url: str) -> dict | None:
    req = urllib.request.Request(url, headers={"User-Agent": upstream.USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def live_state() -> dict | None:
    """The published table's and PMTiles' sizes, the lake-parameters collection's
    ``updated`` and the bathymetry collection's ``globathy:tiles_state``;
    None before the first publication."""
    coll = fetch_json(f"{PUBLIC}/lake-parameters/collection.json")
    if coll is None:
        return None
    bathy = fetch_json(f"{PUBLIC}/bathymetry/collection.json") or {}
    sizes = {}
    for key, path in (("size", TABLE), ("pmtiles_size", PMTILES)):
        head = urllib.request.Request(f"{PUBLIC}/{path}", method="HEAD",
                                      headers={"User-Agent": upstream.USER_AGENT})
        with urllib.request.urlopen(head, timeout=60) as r:
            sizes[key] = int(r.headers["Content-Length"])
    return {"updated": coll.get("updated", ""), **sizes,
            "tiles_state": bathy.get("globathy:tiles_state")}


def rebuild_parameters(live: dict, old_state: dict, assets: dict, restage: bool = False) -> bool:
    """Rebuild the table into the sync's stage; False when nothing is staged.

    The outgoing table must be the one tools/state/assets.json records. One
    exception: a run that uploaded and then failed before its commit leaves
    another table live and the recorded one archived in the bucket under the
    label this run computes too. That archive, checked against the recorded
    sha256, lets the rerun finish: it stages the rebuild even when it equals
    the recorded table, so the bucket goes back in step with the state.
    ``restage`` does the same when only the live PMTiles are out of step."""
    stage = stage_dir()
    if stage.exists():
        shutil.rmtree(stage)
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
    resuming = sha256(published) != old["sha256"]
    if not resuming:
        # Archive the outgoing table before anything replaces it.
        published.rename(vdir / f"{label}.parquet")
    elif exists(archived) and sha256(download(archived, WORK / "archived.parquet")) == old["sha256"]:
        print(f"resuming: the recorded table is already archived as {label}")
    else:
        raise SystemExit("the published table differs from tools/state/assets.json and no "
                         "archive of the recorded one exists: something else wrote to the "
                         "bucket; find it before syncing")
    out = stage / TABLE
    run(str(ROOT / "tools" / "build_parameters.py"), "--csv", str(WORK / CSV_NAME),
        "--nc", str(nc), "--scan", str(WORK / "scan.parquet"), "--out", str(out))
    same = sha256(out) == old["sha256"]
    if same and not resuming:
        # The live table stays: its archive copy must not go up.
        (vdir / f"{label}.parquet").unlink()
    if same and not resuming and not restage:
        # Same bytes as the live, recorded table: nothing to version or upload.
        shutil.rmtree(stage)
        print("the rebuilt table equals the recorded one; nothing staged")
        return False
    run(str(ROOT / "tools" / "build_pmtiles.py"), str(out), str(out.with_suffix(".pmtiles")))
    if not same:
        assets.setdefault("versions", []).append(
            {"label": label, "size": old["size"], "sha256": old["sha256"],
             "rows": old["rows"], "built": old.get("built", assets["built"])})
        (STATE / "assets.json").write_text(json.dumps(assets, indent=1) + "\n")
    run(str(ROOT / "tools" / "stage_state.py"), "--stage", str(stage), "--only", "parameters")
    return True


def decide(old: dict, live: dict, force: bool = False) -> dict:
    """What a run does, from the stored and the live record alone.

    ``store`` is the record to write: the live one, except that while the
    raster files differ the raster article and the collection keep their old
    entries, so every run keeps reporting the pending rebuild and none
    records it. ``record`` is whether ``store`` differs from the old record."""
    roles = upstream.changed_roles(old, live)
    if live["collection"] != old["collection"]:
        roles.append("collection")
    licences = {r: a["license"] for r, a in live["articles"].items() if a["license"] != "CC0"}
    rasters = files_changed(old, live, ("rasters",))
    manual = (["rasters"] if rasters else []) + (["license"] if licences else [])
    if licences:
        # New terms need a person: publish nothing, record nothing.
        return {"changed": roles, "manual": manual, "rebuild": False, "record": False,
                "store": old}
    store = json.loads(json.dumps(live))
    if rasters:
        store["articles"]["rasters"] = old["articles"]["rasters"]
        store["collection"] = old["collection"]
    rebuild = force or files_changed(old, live, ("parameters", "hav"))
    return {"changed": roles, "manual": manual, "rebuild": rebuild,
            "record": store != old, "store": store}


def files_changed(old: dict, live: dict, roles: tuple[str, ...]) -> bool:
    return any(old["articles"][r]["files"] != live["articles"][r]["files"] for r in roles)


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
            print("commit the newer state first: rerun the sync's commit job, or dispatch "
                  "the sync with force")
        return 1 if newer else 0
    old = json.loads((STATE / "upstream.json").read_text())
    assets = json.loads((STATE / "assets.json").read_text())
    live = upstream.probe()
    plan = decide(old, live, a.force)
    WORK.mkdir(parents=True, exist_ok=True)
    summary = {"changed": plan["changed"], "rebuilt": [], "manual": plan["manual"]}
    if "license" in plan["manual"]:
        # Before anything else, force or not: new terms need a person. Report
        # it (the workflow opens an issue from these outputs) and stop clean.
        print("figshare licences are no longer CC0; nothing rebuilt, recorded or published")
        (WORK / "summary.json").write_text(json.dumps(summary))
        if a.probe_only:
            print(json.dumps(summary))
        output(changed="false", manual="true", roles=",".join(plan["changed"] + ["license"]),
               manual_reasons=",".join(plan["manual"]))
        return 0
    # The publication must match the state before anything else happens. A
    # run that uploaded and failed leaves it out of step even when figshare
    # did not change, and must not end as a clean no-change week.
    pub = live_state()
    tiles_digest = sha256(STATE / "tiles.json")
    if pub and pub["tiles_state"] not in (None, tiles_digest):
        # Only a raster rebuild by hand changes the tiles; the sync cannot
        # reproduce it, so it must never publish over it.
        if pub["updated"] > assets["built"]:
            raise SystemExit("the published tile state differs from tools/state/tiles.json "
                             "and is newer: a raster rebuild was published and not "
                             "committed; commit its state")
        raise SystemExit("tools/state/tiles.json is not published yet: rerun publish.yml "
                         "(or tools/publish.py) for the committed raster state")
    resuming = False
    if pub and pub["updated"] > assets["built"]:
        if not a.force:
            raise SystemExit(f"the publication (updated {pub['updated']}) is newer than "
                             f"tools/state (built {assets['built']}): a sync published and "
                             "did not commit; run this workflow with force to resume")
        print("the publication is newer than tools/state: resuming with force")
        plan["rebuild"] = resuming = True
    restage = False
    if pub and pub["size"] != assets["parameters"]["size"] and not plan["rebuild"]:
        print("the live table differs from tools/state: resuming an interrupted sync")
        plan["rebuild"] = True
    if pub and pub.get("pmtiles_size") != assets["pmtiles"]["size"]:
        print("the live PMTiles differ from tools/state: restaging them")
        plan["rebuild"] = restage = True
    if a.probe_only:
        print(json.dumps(summary))
        return 0
    rebuilt = False
    if plan["rebuild"]:
        rebuilt = rebuild_parameters(live, old, assets, restage)
        if rebuilt:
            summary["rebuilt"].append("lake-parameters")
    # A resume always records a new build, so its ``updated`` passes the
    # publication's and the state is committed.
    record = plan["record"] or rebuilt or resuming
    if record:
        (STATE / "upstream.json").write_text(json.dumps(plan["store"], indent=1) + "\n")
        if not rebuilt:
            # A metadata-only change is a new build of the metadata: its
            # ``updated`` moves, so publish.yml's --check-live sees it.
            assets = json.loads((STATE / "assets.json").read_text())
            # Keep the table's own build time before the top-level one moves.
            assets["parameters"].setdefault("built", assets["built"])
            assets["built"] = stage_state.now()
            (STATE / "assets.json").write_text(json.dumps(assets, indent=1) + "\n")
        run(str(ROOT / "tools" / "build_catalog.py"))
    (WORK / "summary.json").write_text(json.dumps(summary))
    output(changed=str(record).lower(), manual=str(bool(summary["manual"])).lower(),
           roles=",".join(plan["changed"]) or "none",
           manual_reasons=",".join(summary["manual"]) or "none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
