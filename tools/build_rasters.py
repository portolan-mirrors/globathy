"""Build the GLOBathy bathymetry mosaic: 5 x 5 degree COG tiles and an overview.

Upstream ships one small GeoTIFF per lake (1,427,688 files in
Bathymetry_Rasters.zip). Every file is float32, LZW, EPSG:4326, 1 arc-second,
nodata -9999, and its origin falls on the global 1 arc-second grid, so the
files can be placed into a mosaic without resampling. Each 5 x 5 degree tile
(18,000 x 18,000 px) gets two COGs:

* ``depth.tif``: the upstream depth values (m below the lake surface), copied
  pixel for pixel, float32, nodata -9999, DEFLATE with the floating-point
  predictor, average-resampled internal overviews, sparse (empty blocks are
  not written).
* ``lake_id.tif``: the HydroLAKES ``Hylak_id`` of the upstream file each
  depth pixel came from, uint32, nodata 0, nearest-resampled overviews. With
  it, one lake's raster is the mosaic window masked to ``lake_id == id``.

Where two upstream files both hold a valid pixel at one location, the file
with the lower ``Hylak_id`` (HydroLAKES numbers lakes by descending area) is
kept, and the conflict is counted. The build then re-reads every lake from
the written tiles and fails if any pixel that was not a counted conflict
differs from upstream.

Steps (``scan`` and ``tiles`` skip work already done, unless ``--force``;
rebuild a new upstream release with ``--force`` or in a fresh WORK):

    python tools/build_rasters.py scan    --src DIR --work WORK
    python tools/build_rasters.py tiles   --src DIR --work WORK --out STAGE
    python tools/build_rasters.py verify  --src DIR --work WORK --out STAGE
    python tools/build_rasters.py overview --work WORK --out STAGE

``DIR`` is the unzipped ``Bathymetry_Rasters`` folder; ``WORK`` holds the
scan and per-tile manifests; ``STAGE`` mirrors the bucket layout
(``bathymetry/<macrotile>/<block>/<tile>/<tile>-depth.tif``, next to the
item JSON that ``tools/build_catalog.py`` writes).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import rasterio
from rasterio.transform import from_origin
from rasterio.windows import Window

sys.path.insert(0, str(Path(__file__).resolve().parent))

RES = 1 / 3600                 # 1 arc-second
TILE_DEG = 5
TILE_PX = TILE_DEG * 3600      # 18,000
BLOCK_DEG = 15
MACRO_DEG = 60
NODATA = -9999.0
OVR_FACTOR = 30                # overview cell: 30 arc-seconds
FILE_RE = re.compile(r"^(\d+)_bathymetry\.tif$")


def tile_id(tx: int, ty: int) -> str:
    """Name of the tile at column tx (from 180W) and row ty (from 90N), by its
    south-west corner: n50w100 covers 50-55N, 100-95W."""
    return corner(-180 + tx * TILE_DEG, 90 - (ty + 1) * TILE_DEG)


def corner(lon: int, lat: int) -> str:
    return f"{'n' if lat >= 0 else 's'}{abs(lat):02d}{'e' if lon >= 0 else 'w'}{abs(lon):03d}"


def group_path(tx: int, ty: int) -> str:
    """The tile's folder under bathymetry/: its 60 x 60 degree macrotile and
    15 x 15 degree block, each named by its south-west corner
    (``n30w120/n45w090``). Neither level holds more than 16 children."""
    parts = []
    for deg in (MACRO_DEG, BLOCK_DEG):
        k = deg // TILE_DEG
        parts.append(corner(-180 + (tx // k) * deg, 90 - (ty // k + 1) * deg))
    return "/".join(parts)


def tile_bounds(tx: int, ty: int) -> tuple[float, float, float, float]:
    west = -180 + tx * TILE_DEG
    north = 90 - ty * TILE_DEG
    return west, north - TILE_DEG, west + TILE_DEG, north


# --------------------------------------------------------------------------
# scan


def _scan_one(path: str) -> dict:
    name = os.path.basename(path)
    m = FILE_RE.match(name)
    if not m:
        raise ValueError(f"unexpected file name {path}")
    with rasterio.open(path) as r:
        t = r.transform
        if r.dtypes[0] != "float32" or r.nodata != NODATA or r.crs.to_epsg() != 4326:
            raise ValueError(f"{path}: {r.dtypes[0]} nodata={r.nodata} crs={r.crs}")
        if abs(t.a - RES) > 1e-12 or abs(t.e + RES) > 1e-12 or t.b or t.d:
            raise ValueError(f"{path}: pixel size {t.a}, {t.e}")
        col0 = (t.c + 180) / RES
        row0 = (90 - t.f) / RES
        if abs(col0 - round(col0)) > 1e-6 or abs(row0 - round(row0)) > 1e-6:
            raise ValueError(f"{path}: origin off the 1 arc-second grid")
        a = r.read(1)
        valid = a != NODATA
        v = a[valid]
        return {
            "hylak_id": int(m.group(1)),
            "path": path,
            "col0": int(round(col0)),
            "row0": int(round(row0)),
            "width": r.width,
            "height": r.height,
            "n_valid": int(v.size),
            "depth_min": float(v.min()) if v.size else None,
            "depth_max": float(v.max()) if v.size else None,
            "depth_mean": float(v.mean()) if v.size else None,
            "bytes": os.path.getsize(path),
        }


def scan(src: Path, work: Path, force: bool) -> None:
    out = work / "scan.parquet"
    if out.exists() and not force:
        print(f"scan: {out} exists")
        return
    paths = sorted(str(p) for p in src.rglob("*_bathymetry.tif"))
    print(f"scan: {len(paths)} files", flush=True)
    with Pool(48) as pool:
        rows = pool.map(_scan_one, paths, chunksize=500)
    work.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows), out)
    ids = [r["hylak_id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise SystemExit("scan: duplicate Hylak_id file names")
    print(f"scan: wrote {out}")


def load_scan(work: Path) -> list[dict]:
    return pq.read_table(work / "scan.parquet").to_pylist()


def lake_tiles(lake: dict) -> list[tuple[int, int]]:
    """Every tile the lake's raster footprint touches."""
    tx0 = lake["col0"] // TILE_PX
    tx1 = (lake["col0"] + lake["width"] - 1) // TILE_PX
    ty0 = lake["row0"] // TILE_PX
    ty1 = (lake["row0"] + lake["height"] - 1) // TILE_PX
    return [(tx, ty) for ty in range(ty0, ty1 + 1) for tx in range(tx0, tx1 + 1)]


def tile_plan(lakes: list[dict]) -> dict[tuple[int, int], list[dict]]:
    plan: dict[tuple[int, int], list[dict]] = {}
    for lake in lakes:
        for t in lake_tiles(lake):
            plan.setdefault(t, []).append(lake)
    return plan


# --------------------------------------------------------------------------
# tiles


def _overlap(lake: dict, tx: int, ty: int):
    """(src window, dst row/col slices) of the lake inside tile (tx, ty)."""
    c0 = max(lake["col0"], tx * TILE_PX)
    c1 = min(lake["col0"] + lake["width"], (tx + 1) * TILE_PX)
    r0 = max(lake["row0"], ty * TILE_PX)
    r1 = min(lake["row0"] + lake["height"], (ty + 1) * TILE_PX)
    win = Window(c0 - lake["col0"], r0 - lake["row0"], c1 - c0, r1 - r0)
    dst = (slice(r0 - ty * TILE_PX, r1 - ty * TILE_PX),
           slice(c0 - tx * TILE_PX, c1 - tx * TILE_PX))
    return win, dst


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_tmp(arr: np.ndarray, nodata, west: float, north: float, tmp: Path) -> None:
    """Write ``arr`` as a sparse tiled GeoTIFF (empty blocks are not written)."""
    profile = {
        "driver": "GTiff", "width": arr.shape[1], "height": arr.shape[0], "count": 1,
        "dtype": arr.dtype.name, "crs": "EPSG:4326", "nodata": nodata,
        "transform": from_origin(west, north, RES, RES),
        "tiled": True, "blockxsize": 512, "blockysize": 512, "sparse_ok": True,
        "compress": "DEFLATE", "predictor": 3 if arr.dtype.kind == "f" else 2,
        "bigtiff": "IF_SAFER",
    }
    with rasterio.open(tmp, "w", **profile) as dst:
        dst.write(arr, 1)


def _translate_cog(tmp: Path, out: Path, resampling: str) -> None:
    """Translate a temporary GeoTIFF to a sparse COG with internal overviews."""
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_suffix(".part.tif")
    subprocess.run([
        "gdal_translate", "-q", "-of", "COG",
        "-co", "COMPRESS=DEFLATE", "-co", "PREDICTOR=YES", "-co", "LEVEL=6",
        "-co", "BLOCKSIZE=512", "-co", "SPARSE_OK=TRUE", "-co", "BIGTIFF=IF_SAFER",
        "-co", f"RESAMPLING={resampling}", "-co", "OVERVIEWS=IGNORE_EXISTING",
        "-co", "STATISTICS=NO", "-co", "NUM_THREADS=2",
        str(tmp), str(part)], check=True)
    tmp.unlink()
    part.rename(out)


def _build_tile(args) -> dict:
    (tx, ty), lakes, out_root, work, force = args
    tid, gid = tile_id(tx, ty), group_path(tx, ty)
    manifest = work / "tiles" / f"{tid}.json"
    if manifest.exists() and not force:
        return json.loads(manifest.read_text())
    west, south, east, north = tile_bounds(tx, ty)
    depth = np.full((TILE_PX, TILE_PX), NODATA, np.float32)
    lid = np.zeros((TILE_PX, TILE_PX), np.uint32)
    conflicts = 0
    conflict_lakes: set[int] = set()
    # Descending id, so the lower id is written last and wins a conflict.
    for lake in sorted(lakes, key=lambda x: -x["hylak_id"]):
        win, (rs, cs) = _overlap(lake, tx, ty)
        with rasterio.open(lake["path"]) as r:
            a = r.read(1, window=win)
        valid = a != NODATA
        if not valid.any():
            continue
        clash = valid & (lid[rs, cs] != 0)
        if clash.any():
            conflicts += int(clash.sum())
            conflict_lakes.add(lake["hylak_id"])
            conflict_lakes.update(int(x) for x in np.unique(lid[rs, cs][clash]))
        depth[rs, cs][valid] = a[valid]
        lid[rs, cs][valid] = lake["hylak_id"]
    present = lid != 0
    n_valid = int(present.sum())
    if not n_valid:
        manifest.parent.mkdir(parents=True, exist_ok=True)
        rec = {"tile": tid, "empty": True}
        manifest.write_text(json.dumps(rec))
        return rec
    dvals = depth[present]
    dstats = {"depth_min": float(dvals.min()), "depth_max": float(dvals.max()),
              "depth_mean": float(dvals.mean(dtype=np.float64))}
    n_ids = int(np.unique(lid[present]).size)
    del dvals
    # 30 arc-second maximum depth for the collection overview.
    k = OVR_FACTOR
    blk = np.where(present, depth, -np.inf).reshape(TILE_PX // k, k, TILE_PX // k, k)
    ovr = blk.max(axis=(1, 3)).astype(np.float32)
    ovr[~np.isfinite(ovr)] = NODATA
    (work / "ovr").mkdir(parents=True, exist_ok=True)
    np.save(work / "ovr" / f"{tid}.npy", ovr)
    del blk
    tdir = out_root / "bathymetry" / gid / tid
    with tempfile.TemporaryDirectory(dir=work) as td:
        # Both arrays are written and freed before the translations, which
        # keep a worker's peak memory to the two arrays (about 2.6 GB).
        tmp_d, tmp_l = Path(td) / "depth.tif", Path(td) / "lake-id.tif"
        _write_tmp(depth, NODATA, west, north, tmp_d)
        _write_tmp(lid, 0, west, north, tmp_l)
        del depth, lid, present
        _translate_cog(tmp_d, tdir / f"{tid}-depth.tif", "AVERAGE")
        _translate_cog(tmp_l, tdir / f"{tid}-lake-id.tif", "NEAREST")
    rec = {
        "tile": tid, "group": gid, "tx": tx, "ty": ty, "empty": False,
        "bbox": [west, south, east, north],
        "n_lakes": n_ids,
        "n_valid": n_valid,
        **dstats,
        "conflict_pixels": conflicts,
        "conflict_lakes": sorted(conflict_lakes),
        "files": {},
    }
    for kind in ("depth", "lake-id"):
        p = tdir / f"{tid}-{kind}.tif"
        rec["files"][kind] = {"size": p.stat().st_size, "sha256": sha256(p)}
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(rec))
    print(f"tile {tid}: {rec['n_lakes']} lakes, {conflicts} conflict px", flush=True)
    return rec


def tiles(work: Path, out: Path, workers: int, force: bool = False) -> None:
    lakes = load_scan(work)
    plan = tile_plan(lakes)
    print(f"tiles: {len(plan)} tiles touched by {len(lakes)} lakes", flush=True)
    # Biggest tiles first, so the long ones do not start last.
    jobs = sorted(plan.items(), key=lambda kv: -sum(l["n_valid"] for l in kv[1]))
    with Pool(workers, maxtasksperchild=4) as pool:
        recs = pool.map(_build_tile, [(t, ls, out, work, force) for t, ls in jobs], chunksize=1)
    full = [r for r in recs if not r["empty"]]
    summary = {
        "tiles": len(full),
        "empty_tiles": len(recs) - len(full),
        "lakes": len(lakes),
        "conflict_pixels": sum(r["conflict_pixels"] for r in full),
        "conflict_lakes": len({i for r in full for i in r["conflict_lakes"]}),
    }
    (work / "tiles.json").write_text(json.dumps(
        {"summary": summary, "tiles": sorted(full, key=lambda r: r["tile"])}, indent=1))
    print(f"tiles: {json.dumps(summary)}")


# --------------------------------------------------------------------------
# verify


def _verify_tile(args) -> dict:
    rec, lakes, out_root = args
    tdir = out_root / "bathymetry" / rec["group"] / rec["tile"]
    with rasterio.open(tdir / f"{rec['tile']}-depth.tif") as d, \
            rasterio.open(tdir / f"{rec['tile']}-lake-id.tif") as i:
        depth = d.read(1)
        lid = i.read(1)
    bad = 0
    lost = 0
    for lake in lakes:
        win, (rs, cs) = _overlap(lake, rec["tx"], rec["ty"])
        with rasterio.open(lake["path"]) as r:
            a = r.read(1, window=win)
        valid = a != NODATA
        mine = lid[rs, cs] == lake["hylak_id"]
        # Every pixel tagged with this lake holds its upstream value ...
        if (mine & ~valid).any() or (depth[rs, cs][mine] != a[mine]).any():
            bad += 1
        # ... and a valid upstream pixel is missing only where another lake won.
        lost += int((valid & ~mine).sum())
    return {"tile": rec["tile"], "bad_lakes": bad, "lost_pixels": lost}


def verify(work: Path, out: Path, workers: int) -> None:
    lakes = load_scan(work)
    plan = tile_plan(lakes)
    meta = json.loads((work / "tiles.json").read_text())
    jobs = [(r, plan[(r["tx"], r["ty"])], out) for r in meta["tiles"]]
    with Pool(workers, maxtasksperchild=4) as pool:
        res = pool.map(_verify_tile, jobs, chunksize=1)
    bad = sum(r["bad_lakes"] for r in res)
    lost = sum(r["lost_pixels"] for r in res)
    expected = meta["summary"]["conflict_pixels"]
    print(f"verify: {bad} lakes with wrong pixels; {lost} pixels lost to conflicts "
          f"(build counted {expected})")
    if bad or lost != expected:
        raise SystemExit("verify: the mosaic does not reproduce upstream")
    covered = sum(l["n_valid"] for l in lakes)
    written = sum(r["n_valid"] for r in meta["tiles"])
    if covered != written + lost:
        raise SystemExit(f"verify: {covered} upstream pixels, {written} written + {lost} lost")
    # Tied to the tiles.json it checked, so stage_state.py can refuse a stale one.
    (work / "verify.json").write_text(json.dumps(
        {"bad_lakes": bad, "lost_pixels": lost, "upstream_valid_pixels": covered,
         "written_pixels": written, "tiles_json_sha256": sha256(work / "tiles.json"),
         "scan_sha256": sha256(work / "scan.parquet")}))


# --------------------------------------------------------------------------
# overview


def overview(work: Path, out: Path) -> None:
    """The overview COG: the per-tile 30 arc-second maxima saved by ``tiles``,
    coloured in the depth classes of ``tools/palette.py`` as 8-bit RGBA (alpha
    0 where a cell holds no lake), with nearest-resampled internal overviews
    so that no class colour is mixed. Its pixels are colours, for maps."""
    import palette
    from rasterio.enums import ColorInterp

    meta = json.loads((work / "tiles.json").read_text())
    n = TILE_PX // OVR_FACTOR
    rows = [r["ty"] for r in meta["tiles"]]
    ty0, ty1 = min(rows), max(rows)
    grid = np.full(((ty1 - ty0 + 1) * n, 360 // TILE_DEG * n), NODATA, np.float32)
    for r in meta["tiles"]:
        a = np.load(work / "ovr" / f"{r['tile']}.npy")
        grid[(r["ty"] - ty0) * n:(r["ty"] - ty0 + 1) * n, r["tx"] * n:(r["tx"] + 1) * n] = a
    north = 90 - ty0 * TILE_DEG
    valid = grid != NODATA
    lut = np.array([(*palette.rgb(c), 255) for c in palette.BLUES], np.uint8)
    rgba = np.zeros((4, *grid.shape), np.uint8)
    idx = palette.class_index(grid[valid])
    for band in range(4):
        rgba[band][valid] = lut[idx, band]
    counts = np.bincount(idx, minlength=len(palette.BLUES))
    dst = out / "bathymetry" / "overview.tif"
    profile = {
        "driver": "COG", "width": grid.shape[1], "height": grid.shape[0], "count": 4,
        "dtype": "uint8", "crs": "EPSG:4326",
        "transform": from_origin(-180, north, RES * OVR_FACTOR, RES * OVR_FACTOR),
        "compress": "DEFLATE", "level": 9, "blocksize": 512, "photometric": "RGB",
        "overview_resampling": "nearest", "bigtiff": "NO",
    }
    dst.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(dst, "w", **profile) as f:
        f.colorinterp = [ColorInterp.red, ColorInterp.green, ColorInterp.blue,
                         ColorInterp.alpha]
        f.write(rgba)
        f.update_tags(classes=json.dumps(dict(zip(palette.LABELS, palette.BLUES))))
    rows_v = np.where(valid.any(axis=1))[0]
    cols_v = np.where(valid.any(axis=0))[0]
    cell = RES * OVR_FACTOR
    stats = {"size": dst.stat().st_size, "sha256": sha256(dst),
             "shape": list(grid.shape),
             "bbox": [-180, north - grid.shape[0] * cell, 180, north],
             "data_bbox": [-180 + cols_v[0] * cell, north - (rows_v[-1] + 1) * cell,
                           -180 + (cols_v[-1] + 1) * cell, north - rows_v[0] * cell],
             "cells": int(valid.sum()),
             "class_cells": dict(zip(palette.LABELS, map(int, counts)))}
    (work / "overview.json").write_text(json.dumps(stats))
    print(f"overview: {dst} {json.dumps(stats)}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("step", choices=["scan", "tiles", "verify", "overview"])
    ap.add_argument("--src", type=Path, help="the unzipped Bathymetry_Rasters folder")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    if a.step == "scan":
        scan(a.src, a.work, a.force)
    elif a.step == "tiles":
        tiles(a.work, a.out, a.workers, a.force)
    elif a.step == "verify":
        verify(a.work, a.out, a.workers)
    else:
        overview(a.work, a.out)


if __name__ == "__main__":
    sys.exit(main())
