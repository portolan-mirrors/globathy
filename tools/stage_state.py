"""Record the staged data files in the tracked build state.

Reads the manifests ``tools/build_rasters.py`` left in WORK and the staged
files under STAGE, and writes:

* ``tools/state/tiles.json``: one entry per mosaic tile (counts, depth
  statistics, sizes and sha256 of its two COGs).
* ``tools/state/assets.json``: the parameter table, PMTiles and overview
  (sizes, sha256, row count, extents) and ``built``, the UTC time of this
  build, which becomes ``updated`` in the STAC.

``tools/build_catalog.py`` builds the STAC from these files alone, so CI can
rebuild the catalog without the data.

    python tools/stage_state.py --work WORK --stage STAGE [--only parameters]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_rasters import sha256  # noqa: E402

STATE = Path(__file__).resolve().parent / "state"
TILE_KEYS = ["tile", "group", "tx", "ty", "n_lakes", "n_valid", "depth_min", "depth_max",
             "depth_mean", "conflict_pixels", "files"]


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def file_meta(path: Path) -> dict:
    return {"size": path.stat().st_size, "sha256": sha256(path)}


def tiles_state(work: Path, stage: Path) -> dict:
    meta = json.loads((work / "tiles.json").read_text())
    for t in meta["tiles"]:
        for kind, rec in t["files"].items():
            p = stage / "bathymetry" / t["group"] / t["tile"] / f"{t['tile']}-{kind}.tif"
            if p.stat().st_size != rec["size"]:
                raise SystemExit(f"{p}: size differs from its manifest; rebuild the tile")
    verify = json.loads((work / "verify.json").read_text())
    if verify["bad_lakes"]:
        raise SystemExit("verify.json reports lakes with wrong pixels")
    # verify.json must belong to these tiles, not to an earlier build.
    if verify.get("tiles_json_sha256") != sha256(work / "tiles.json"):
        raise SystemExit("verify.json was written for another tiles.json; rerun verify")
    written = sum(t["n_valid"] for t in meta["tiles"])
    if verify["upstream_valid_pixels"] != written + meta["summary"]["conflict_pixels"]:
        raise SystemExit("verify.json's pixel count does not match the tiles; rerun verify")
    return {"summary": dict(meta["summary"], verified_lake_pixels=verify["upstream_valid_pixels"]),
            "tiles": [{k: t[k] for k in TILE_KEYS} for t in meta["tiles"]]}


def parameters_state(stage: Path) -> dict:
    p = stage / "lake-parameters" / "globathy-lake-parameters.parquet"
    t = pq.read_table(p, columns=["raster_bbox", "bbox"])
    rb = t.column("raster_bbox").combine_chunks()
    pb = t.column("bbox").combine_chunks()

    def ext(arr):
        return [min(arr.field("xmin").to_pylist()), min(arr.field("ymin").to_pylist()),
                max(arr.field("xmax").to_pylist()), max(arr.field("ymax").to_pylist())]
    # ``built`` here is the table's own build time; the top-level ``built``
    # also moves on metadata-only syncs. An archived version's start date
    # is taken from this one.
    return {**file_meta(p), "rows": t.num_rows, "bbox": ext(pb), "raster_extent": ext(rb),
            "built": now()}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--work", type=Path)
    ap.add_argument("--stage", type=Path, required=True)
    ap.add_argument("--only", choices=["parameters"],
                    help="refresh the parameter table and PMTiles only (the sync)")
    a = ap.parse_args(argv)
    old = json.loads((STATE / "assets.json").read_text()) if (STATE / "assets.json").exists() else {}
    if a.only and not old:
        raise SystemExit("--only needs an existing tools/state/assets.json")
    # A full rebuild replaces the files' records but keeps the archived
    # table versions, which only the sync adds.
    assets = old if a.only else {"versions": old.get("versions", [])}
    # Read before it is replaced: with --only, assets is old itself.
    prev = dict(old.get("parameters", {}))
    assets["parameters"] = parameters_state(a.stage)
    if prev.get("sha256") == assets["parameters"]["sha256"]:
        # The same table: it keeps the time it was first built.
        assets["parameters"]["built"] = prev.get("built", old.get("built"))
    assets["pmtiles"] = file_meta(a.stage / "lake-parameters" / "globathy-lake-parameters.pmtiles")
    if not a.only:
        assets["overview"] = dict(json.loads((a.work / "overview.json").read_text()))
        ov = a.stage / "bathymetry" / "overview.tif"
        if file_meta(ov) != {"size": assets["overview"]["size"],
                             "sha256": assets["overview"]["sha256"]}:
            raise SystemExit(f"{ov} differs from overview.json; rerun the overview step")
        ts = tiles_state(a.work, a.stage)
        # One tile per line, so that a rebuild's diff names the tiles it changed.
        (STATE / "tiles.json").write_text(
            '{"summary": ' + json.dumps(ts["summary"]) + ',\n"tiles": [\n'
            + ",\n".join(json.dumps(t, separators=(",", ":")) for t in ts["tiles"]) + "\n]}\n")
    assets["built"] = now()
    assets.setdefault("versions", [])
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "assets.json").write_text(json.dumps(assets, indent=1) + "\n")
    print(f"wrote {STATE / 'assets.json'}" + ("" if a.only else f" and {STATE / 'tiles.json'}"))


if __name__ == "__main__":
    main()
