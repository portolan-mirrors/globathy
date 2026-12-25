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

check("no change: nothing to do",
      sync.decide(old, copy.deepcopy(old)) == {"changed": [], "manual": [], "rebuild": False,
                                               "record": False})

# main(): rasters and scripts change; the raster record must stay the old one.
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    state, work = td / "state", td / "work"
    state.mkdir()
    (state / "upstream.json").write_text(json.dumps(old))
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
    stage_state.parameters_state = lambda stage: {"size": 2, "sha256": "p"}
    stage_state.file_meta = lambda path: {"size": 1, "sha256": "o"}
    stage_state.tiles_state = lambda work, stage: {"summary": {}, "tiles": []}
    stage_state.main(["--work", str(td / "work"), "--stage", str(td)])
    got = json.loads((td / "assets.json").read_text())
    check("a full rebuild keeps the archived versions", got["versions"] == [version])
    check("a full rebuild replaces the table record", got["parameters"]["sha256"] == "p")

# upload_data: archives first; a failed archive stops the live uploads.
U = upload_data.Upload
staged = [U(Path("a"), "p/lake-parameters/globathy-lake-parameters.parquet", "x"),
          U(Path("b"), "p/lake-parameters/versions/figshare-v1-v1.parquet", "x")]
for fail, want in ((set(), [[staged[1].key], [staged[0].key]]),
                   ({staged[1].key}, [[staged[1].key]])):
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
