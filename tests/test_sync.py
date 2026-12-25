#!/usr/bin/env python3
"""Offline checks of the sync's decisions and state handling.

No network: the figshare probe, the downloads and the subprocesses are
stubbed, and the state lives in a temporary directory. Covers:

* ``sync.decide`` for a raster-only, a parameter-file, a metadata-only and a
  licence change;
* ``sync.main`` keeping the old raster record while it records the rest;
* the footprint round trip from the published ``raster_bbox`` back to pixel
  offsets;
* ``stage_state.py`` keeping the archived versions in a full rebuild;
* ``upload_data.py`` uploading archived versions first, and nothing else
  when one of them fails.

Run: python3 tests/test_sync.py
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import stage_state  # noqa: E402
import sync  # noqa: E402
import upload_data  # noqa: E402

RES = sync.RES
REAL = {n: getattr(sync, n) for n in ("download", "footprints_from_published", "exists", "run",
                                      "live_state", "rebuild_parameters")}
errors: list[str] = []


def check(name: str, cond: bool) -> None:
    print(("ok     " if cond else "FAIL   ") + name)
    if not cond:
        errors.append(name)


def record() -> dict:
    art = lambda i, md5: {  # noqa: E731
        "id": i, "title": "t", "doi": "d", "version": 1, "license": "CC0",
        "published_date": "2022-01-26T00:00:00Z", "modified_date": "2022-01-26T00:00:00Z",
        "files": [{"id": i, "name": f"f{i}", "size": 1, "md5": md5, "download_url": "u"}]}
    return {"collection": {"id": 1, "doi": "c", "version": 1, "modified_date": "x"},
            "articles": {"rasters": art(1, "a"), "parameters": art(2, "b"),
                         "hav": art(3, "c"), "scripts": art(4, "d")}}


old = record()

new = copy.deepcopy(old)
new["articles"]["rasters"]["files"][0]["md5"] = "z"
new["articles"]["rasters"]["version"] = 2
p = sync.decide(old, new)
check("raster-only: manual, no rebuild, nothing recorded",
      p["manual"] == ["rasters"] and not p["rebuild"] and not p["record"])

new = copy.deepcopy(old)
new["articles"]["hav"]["files"][0]["md5"] = "z"
p = sync.decide(old, new)
check("parameter file change: rebuild and record",
      p["rebuild"] and p["record"] and not p["manual"])

new = copy.deepcopy(old)
new["articles"]["parameters"]["modified_date"] = "2023-01-01T00:00:00Z"
p = sync.decide(old, new)
check("metadata-only change: record, no rebuild", p["record"] and not p["rebuild"])

new = copy.deepcopy(old)
new["articles"]["parameters"]["license"] = "CC BY 4.0"
new["articles"]["parameters"]["files"][0]["md5"] = "z"
p = sync.decide(old, new)
check("licence change: manual, nothing rebuilt or recorded",
      "license" in p["manual"] and not p["rebuild"] and not p["record"])

p = sync.decide(old, copy.deepcopy(old))
check("no change: nothing to do",
      not p["changed"] and not p["manual"] and not p["rebuild"] and not p["record"])

new = copy.deepcopy(old)
new["articles"]["rasters"]["modified_date"] = "2023-01-01T00:00:00Z"
p = sync.decide(old, new)
check("raster metadata only: recorded, not manual",
      p["manual"] == [] and not p["rebuild"] and p["record"]
      and p["store"]["articles"]["rasters"]["modified_date"] == "2023-01-01T00:00:00Z")

new = copy.deepcopy(old)
new["articles"]["rasters"]["files"][0]["md5"] = "z"
new["collection"]["version"] = 2
p = sync.decide(old, new)
check("raster files and collection version: manual, nothing recorded",
      p["manual"] == ["rasters"] and not p["record"])

# main(): rasters and scripts change; the raster record must stay the old one.
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    state, work = td / "state", td / "work"
    state.mkdir()
    (state / "upstream.json").write_text(json.dumps(old))
    (state / "assets.json").write_text(json.dumps(
        {"built": "2026-01-01T00:00:00Z", "parameters": {"size": 5, "sha256": "s"}, "pmtiles": {"size": 7}}))
    (state / "tiles.json").write_text("{}")
    DIGEST = sync.sha256(state / "tiles.json")
    sync.live_state = lambda: {"updated": "2026-01-01T00:00:00Z", "size": 5, "pmtiles_size": 7, "tiles_state": DIGEST}
    new = copy.deepcopy(old)
    new["articles"]["rasters"]["files"][0]["md5"] = "z"
    new["articles"]["scripts"]["modified_date"] = "2023-01-01T00:00:00Z"
    calls = []
    sync.STATE, sync.WORK = state, work
    sync.upstream.probe = lambda: copy.deepcopy(new)
    sync.run = lambda *a: calls.append(a)
    os.environ.pop("GITHUB_OUTPUT", None)
    sync.main([])
    stored = json.loads((state / "upstream.json").read_text())
    check("main keeps the old raster record",
          stored["articles"]["rasters"] == old["articles"]["rasters"])
    check("main records the scripts change",
          stored["articles"]["scripts"]["modified_date"] == "2023-01-01T00:00:00Z")
    check("main regenerates the STAC", any("build_catalog.py" in c[0] for c in calls))
    summary = json.loads((work / "summary.json").read_text())
    check("main reports the rasters as manual", summary["manual"] == ["rasters"])
    moved = json.loads((state / "assets.json").read_text())
    check("a metadata-only record moves built and keeps the table's build time",
          moved["built"] > "2026-01-01T00:00:00Z"
          and moved["parameters"]["built"] == "2026-01-01T00:00:00Z")

    # The publication is ahead of the state: stop.
    (state / "upstream.json").write_text(json.dumps(old))
    sync.upstream.probe = lambda: copy.deepcopy(old)
    sync.live_state = lambda: {"updated": "2999-01-01T00:00:00Z", "size": 5, "pmtiles_size": 7, "tiles_state": DIGEST}
    real_rebuild = sync.rebuild_parameters

    def outcome(args):
        seen = []
        sync.rebuild_parameters = lambda live, o, assets, *r: seen.append(True) or True
        try:
            sync.main(args)
            return "rebuilt" if seen else "clean"
        except SystemExit:
            return "stopped"
        finally:
            sync.rebuild_parameters = real_rebuild
    check("a publication newer than the state stops a plain run", outcome([]) == "stopped")
    check("with force, it resumes", outcome(["--force"]) == "rebuilt")
    # A forced resume whose rebuild stages nothing still records a build.
    sync.live_state = lambda: {"updated": "2026-06-01T00:00:00Z", "size": 5, "pmtiles_size": 7, "tiles_state": DIGEST}
    sync.rebuild_parameters = lambda live, o, assets, *r: False
    sync.main(["--force"])
    sync.rebuild_parameters = real_rebuild
    after = json.loads((state / "assets.json").read_text())["built"]
    check("a forced resume with nothing staged moves built past the publication",
          after > "2026-06-01T00:00:00Z")
    (state / "assets.json").write_text(json.dumps(
        {"built": "2026-01-01T00:00:00Z", "parameters": {"size": 5, "sha256": "s"}, "pmtiles": {"size": 7}}))
    sync.live_state = lambda: {"updated": "2999-01-01T00:00:00Z", "size": 5, "pmtiles_size": 7, "tiles_state": DIGEST}
    lic = copy.deepcopy(old)
    lic["articles"]["parameters"]["license"] = "CC BY 4.0"
    sync.upstream.probe = lambda: copy.deepcopy(lic)
    for args in ([], ["--force"]):
        out_file = td / "gh_output"
        out_file.write_text("")
        os.environ["GITHUB_OUTPUT"] = str(out_file)
        res = outcome(args)
        os.environ.pop("GITHUB_OUTPUT")
        got = dict(line.split("=", 1) for line in out_file.read_text().splitlines())
        check(f"a licence change {args}: reported, nothing rebuilt",
              res == "clean" and got.get("manual") == "true" and got.get("changed") == "false"
              and "license" in got.get("roles", "").split(",")
              and got.get("manual_reasons") == "license")
    # A licence change on the raster article alone is no raster release.
    lic = copy.deepcopy(old)
    lic["articles"]["rasters"]["license"] = "CC BY 4.0"
    sync.upstream.probe = lambda: copy.deepcopy(lic)
    out_file.write_text("")
    os.environ["GITHUB_OUTPUT"] = str(out_file)
    outcome([])
    os.environ.pop("GITHUB_OUTPUT")
    got = dict(line.split("=", 1) for line in out_file.read_text().splitlines())
    check("a raster licence change names only the licence as manual",
          got.get("manual_reasons") == "license" and "rasters" in got.get("roles", ""))
    sync.upstream.probe = lambda: copy.deepcopy(old)
    for upd, msg in (("2999-01-01T00:00:00Z", "commit its state"),
                     ("2026-01-01T00:00:00Z", "rerun publish.yml")):
        sync.live_state = lambda u=upd: {"updated": u, "size": 5, "pmtiles_size": 7, "tiles_state": "other"}
        try:
            sync.main(["--force"])
            said = ""
        except SystemExit as e:
            said = str(e)
        check(f"a differing tile state, live updated {upd[:4]}: '{msg}'", msg in said)

    # The live table differs, figshare does not: resume, not a clean week.
    sync.live_state = lambda: {"updated": "2026-01-01T00:00:00Z", "size": 6, "pmtiles_size": 7, "tiles_state": DIGEST}
    check("a live table of another size makes the run rebuild", outcome([]) == "rebuilt")
    sync.live_state = lambda: {"updated": "2026-01-01T00:00:00Z", "size": 5, "pmtiles_size": 8,
                               "tiles_state": DIGEST}
    check("live PMTiles of another size make the run rebuild", outcome([]) == "rebuilt")

# rebuild_parameters: archive, identical, resume, and the hard stop.
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    sync.WORK, sync.STATE = td / "work", td / "state"
    sync.WORK.mkdir()
    sync.STATE.mkdir()
    import zipfile
    zp = td / "params.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr(sync.CSV_NAME, "x")
    files = {"recorded": td / "recorded.parquet", "other": td / "other.parquet"}
    files["recorded"].write_bytes(b"recorded")
    files["other"].write_bytes(b"other")
    rec_sha = sync.sha256(files["recorded"])

    def scenario(live_file, archive, rebuilt, restage=False):
        """live_file: what the bucket's table holds; archive: whether the
        recorded table is archived in the bucket; rebuilt: what the build makes."""
        def fake_download(url, dest, md5=None):
            dest.parent.mkdir(parents=True, exist_ok=True)
            src = zp if url == "u" else (files["recorded"] if "versions" in url else files[live_file])
            dest.write_bytes(src.read_bytes())
            return dest
        sync.download = fake_download
        sync.footprints_from_published = lambda dest: fake_download("live", sync.WORK / "published.parquet")
        sync.exists = lambda url: archive
        steps = []

        def fake_run(*args):
            steps.append(Path(args[0]).name)
            if args[0].endswith("build_parameters.py"):
                out = Path(args[args.index("--out") + 1])
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(files[rebuilt].read_bytes())
            if args[0].endswith("build_pmtiles.py"):
                Path(args[2]).write_bytes(b"pm")
        sync.run = fake_run
        assets = {"built": "b", "parameters": {"size": 8, "sha256": rec_sha, "rows": 1,
                                               "built": "t"},
                  "versions": []}
        (sync.STATE / "assets.json").write_text(json.dumps(assets))
        live = copy.deepcopy(old)
        live["articles"]["parameters"]["files"][0]["download_url"] = "u"
        live["articles"]["hav"]["files"][0]["download_url"] = "u"
        try:
            ok = sync.rebuild_parameters(live, old, assets, restage)
        except SystemExit:
            ok = "stopped"
        stage = sync.stage_dir()
        staged = sorted(str(p.relative_to(stage)) for p in stage.rglob("*") if p.is_file()) \
            if stage.exists() else []
        return ok, staged, steps, assets["versions"]

    ok, staged, steps, versions = scenario("recorded", False, "other")
    check("new table: archive and table staged, version dated by the table's build",
          ok is True and len(versions) == 1 and versions[0]["built"] == "t" and staged == [
              "lake-parameters/globathy-lake-parameters.parquet",
              "lake-parameters/globathy-lake-parameters.pmtiles",
              "lake-parameters/versions/figshare-v1-v1.parquet"])
    ok, staged, steps, versions = scenario("recorded", False, "recorded")
    check("identical table: nothing staged, no version",
          ok is False and staged == [] and versions == [] and "build_pmtiles.py" not in steps)
    ok, staged, steps, versions = scenario("other", True, "recorded")
    check("resume to the recorded table: table restaged, no version",
          ok is True and versions == [] and "lake-parameters/globathy-lake-parameters.parquet" in staged)
    ok, staged, steps, versions = scenario("recorded", False, "recorded", restage=True)
    check("restage: an identical table is staged with new PMTiles, no version",
          ok is True and versions == [] and "build_pmtiles.py" in steps
          and staged == ["lake-parameters/globathy-lake-parameters.parquet",
                         "lake-parameters/globathy-lake-parameters.pmtiles"])
    ok, staged, steps, versions = scenario("other", False, "other")
    check("unknown live table and no archive: stop", ok == "stopped")
for n, f in REAL.items():
    setattr(sync, n, f)

# check_live: a live collection newer than the build fails; equal passes.
import io  # noqa: E402
import urllib.error  # noqa: E402
real_urlopen = sync.urllib.request.urlopen
for live_updated, built, want in (("2026-02-01T00:00:00Z", "2026-01-01T00:00:00Z", 2),
                                  ("2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z", 0),
                                  (None, "2026-01-01T00:00:00Z", 0)):
    def fake_urlopen(req, timeout=None, u=live_updated):
        if u is None:
            raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
        body = io.BytesIO(json.dumps({"updated": u}).encode())
        body.__enter__ = lambda: body
        return body
    sync.urllib.request.urlopen = fake_urlopen
    check(f"check_live live={live_updated} built={built}", len(sync.check_live(built)) == want)
sync.urllib.request.urlopen = real_urlopen

# Footprints: raster_bbox -> col0, row0, width, height.
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    sync.WORK = td
    cases = [(1, 648000 - 3600, 324000 - 1800, 5, 7, 20),   # just west and north of 0,0
             (2, 1295990, 0, 10, 3, 9),                      # the north-east corner
             (3, 0, 647990, 1, 10, 1)]                       # the south-west corner
    bbox = pa.array([{"xmin": -180 + c0 * RES, "ymin": 90 - (r0 + h) * RES,
                      "xmax": -180 + (c0 + w) * RES, "ymax": 90 - r0 * RES}
                     for _, c0, r0, w, h, _ in cases])
    pub = td / "pub.parquet"
    pq.write_table(pa.table({"Hylak_id": [c[0] for c in cases],
                             "raster_pixels": [c[5] for c in cases], "raster_bbox": bbox}), pub)
    sync.download = lambda url, dest, md5=None: pub
    sync.footprints_from_published(td / "scan.parquet")
    got = pq.read_table(td / "scan.parquet").to_pylist()
    want = [{"hylak_id": i, "col0": c0, "row0": r0, "width": w, "height": h, "n_valid": n}
            for i, c0, r0, w, h, n in cases]
    check("footprints survive the round trip", got == want)

# stage_state full mode keeps the archived versions.
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    stage_state.STATE = td
    version = {"label": "figshare-v1-v1", "size": 1, "sha256": "x", "rows": 1, "built": "b"}
    (td / "assets.json").write_text(json.dumps({"versions": [version], "parameters": {}}))
    (td / "work").mkdir()
    (td / "work" / "overview.json").write_text(json.dumps({"size": 1, "sha256": "o"}))
    stage_state.parameters_state = lambda stage: {"size": 2, "sha256": "p",
                                                  "built": stage_state.now()}
    stage_state.file_meta = lambda path: {"size": 1, "sha256": "o"}
    stage_state.tiles_state = lambda work, stage: {"summary": {}, "tiles": []}
    stage_state.main(["--work", str(td / "work"), "--stage", str(td)])
    got = json.loads((td / "assets.json").read_text())
    check("a full rebuild keeps the archived versions", got["versions"] == [version])
    check("a full rebuild replaces the table record", got["parameters"]["sha256"] == "p")
    first = got["parameters"]["built"]
    import time
    time.sleep(1.1)
    stage_state.main(["--work", str(td / "work"), "--stage", str(td)])
    again = json.loads((td / "assets.json").read_text())
    check("the same table keeps its build time while built moves",
          again["parameters"]["built"] == first and again["built"] > got["built"])
    time.sleep(1.1)
    stage_state.main(["--stage", str(td), "--only", "parameters"])
    only = json.loads((td / "assets.json").read_text())
    check("--only parameters keeps the same table's build time",
          only["parameters"]["built"] == first and only["built"] > again["built"])

# upload_data: archives first; a failed archive stops the live uploads.
U = upload_data.Upload
staged = [U(Path("a"), "p/lake-parameters/globathy-lake-parameters.parquet", "x"),
          U(Path("b"), "p/lake-parameters/versions/figshare-v1-v1.parquet", "x")]
staged.append(U(Path("c"), "p/lake-parameters/globathy-lake-parameters.pmtiles", "x"))
for fail, want in ((set(), [[staged[1].key], [staged[0].key], [staged[2].key]]),
                   ({staged[1].key}, [[staged[1].key]]),
                   ({staged[0].key}, [[staged[1].key], [staged[0].key]])):
    batches = []

    def fake_upload_all(session, bucket, ups, config, fail=fail):
        batches.append([u.key for u in ups])
        return [u.key for u in ups if u.key in fail]
    upload_data.upload_all = fake_upload_all
    upload_data.load_config = lambda: {"write_prefix": "s3://b/p", "data_dir": "."}
    upload_data.unedited_sentinels = lambda config: []
    upload_data.collect_data_uploads = lambda config: list(staged)
    upload_data.remote_index = lambda bucket, prefix, config: {}
    upload_data.aws_session = lambda config: None
    sys.argv = ["upload_data.py", "--confirm"]
    rc = upload_data.main()
    check(f"upload order with failures {sorted(fail)}", batches == want and rc == (1 if fail else 0))

if errors:
    print(f"{len(errors)} check(s) failed")
    sys.exit(1)
print("sync decisions and state handling hold")
