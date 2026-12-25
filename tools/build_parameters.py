"""Build the GLOBathy lake parameter table as one GeoParquet file.

Inputs, all from the GLOBathy figshare collection:

* ``GLOBathy_basic_parameters(ALL_LAKES).csv`` (article 13402070): the
  HydroLAKES identity columns and the six maximum-depth estimates.
* ``GLOBathy_hAV_relationships.nc`` (article 13402124): the summary
  attributes (max depth, mean depth, area, volume), the A = a h^b and
  V = a h^b fits, and the 11-level h, A, V tables.
* ``work/scan.parquet`` from ``tools/build_rasters.py scan``: each lake's
  raster footprint, so a reader can find its mosaic tiles.

One row per lake, ordered by ``Hylak_id``. The geometry is the HydroLAKES
pour point (``Pour_long``, ``Pour_lat``), so those two columns are dropped.
Changes from upstream, all documented in the collection README:

* ``Lake_name`` is a single space for unnamed lakes upstream; it is null here.
* ``HYBAS_ID_LVL1..3`` are written as floats with rounding noise upstream
  (``2010000009.9999998``); they are rounded to int64 here.

    python tools/build_parameters.py --csv CSV --nc NC --scan work/scan.parquet \
        --out STAGE/lake-parameters/globathy-lake-parameters.parquet
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import duckdb
import netCDF4
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_rasters import RES, TILE_PX, tile_id  # noqa: E402

N_LAKES = 1427688
ROW_GROUP = 50_000


def tiles_of(col0: int, row0: int, width: int, height: int) -> list[str]:
    tx0, tx1 = col0 // TILE_PX, (col0 + width - 1) // TILE_PX
    ty0, ty1 = row0 // TILE_PX, (row0 + height - 1) // TILE_PX
    return [tile_id(tx, ty) for ty in range(ty0, ty1 + 1) for tx in range(tx0, tx1 + 1)]


def build(csv: Path, nc: Path, scan: Path, out: Path) -> dict:
    con = duckdb.connect()
    t = con.sql(f"""
        SELECT Hylak_id,
               NULLIF(trim(Lake_name), '') AS Lake_name,
               Country, Pour_long, Pour_lat,
               round(HYBAS_ID_LVL1)::BIGINT AS HYBAS_ID_LVL1,
               round(HYBAS_ID_LVL2)::BIGINT AS HYBAS_ID_LVL2,
               round(HYBAS_ID_LVL3)::BIGINT AS HYBAS_ID_LVL3,
               Dmax_box_m, Dmax_cone_m, Dmax_prism_m, Dmax_ellip_m,
               Dmax_est_PA_m, Dmax_est_PAVEW_m, Dmax_use_m
        FROM read_csv('{csv}', header = true)
        ORDER BY Hylak_id
    """).arrow()
    if hasattr(t, "read_all"):
        t = t.read_all()
    n = t.num_rows
    ids = t.column("Hylak_id").to_numpy()
    if n != N_LAKES or not (ids == np.arange(1, n + 1)).all():
        raise SystemExit(f"csv: expected Hylak_id 1..{N_LAKES}, got {n} rows")

    d = netCDF4.Dataset(nc)
    if not (np.asarray(d["lake_id"][:]) == ids).all():
        raise SystemExit("nc: lake_id order differs from the csv")
    la = np.asarray(d["lake_attributes"][:])
    ll = np.asarray(d["lon_lat"][:])
    lon = t.column("Pour_long").to_numpy()
    lat = t.column("Pour_lat").to_numpy()
    if np.abs(ll[:, 0] - lon).max() > 1e-9 or np.abs(ll[:, 1] - lat).max() > 1e-9:
        raise SystemExit("nc: pour points differ from the csv")
    if np.abs(la[:, 0] - t.column("Dmax_use_m").to_numpy()).max() > 1e-3:
        raise SystemExit("nc: max depth differs from Dmax_use_m")
    fa = np.asarray(d["f_hA"][:])
    fv = np.asarray(d["f_hV"][:])

    def lists(name: str) -> pa.Array:
        a = np.asarray(d[name][:], dtype=np.float64)
        return pa.FixedSizeListArray.from_arrays(pa.array(a.ravel()), a.shape[1])

    s = pq.read_table(scan, columns=["hylak_id", "col0", "row0", "width", "height",
                                     "n_valid"]).sort_by("hylak_id")
    if s.num_rows != n or not (s.column("hylak_id").to_numpy() == ids).all():
        raise SystemExit("scan: lake ids differ from the csv")
    col0, row0 = s.column("col0").to_numpy(), s.column("row0").to_numpy()
    w, h = s.column("width").to_numpy(), s.column("height").to_numpy()
    xmin = -180 + col0 * RES
    xmax = -180 + (col0 + w) * RES
    ymax = 90 - row0 * RES
    ymin = 90 - (row0 + h) * RES
    tiles = [tiles_of(int(a), int(b), int(c), int(e)) for a, b, c, e in zip(col0, row0, w, h)]

    # WKB points, little endian.
    wkb = [b"\x01\x01\x00\x00\x00" + np.array([x, y], "<f8").tobytes()
           for x, y in zip(lon, lat)]
    bbox = pa.StructArray.from_arrays(
        [pa.array(lon), pa.array(lat), pa.array(lon), pa.array(lat)],
        names=["xmin", "ymin", "xmax", "ymax"])
    raster_bbox = pa.StructArray.from_arrays(
        [pa.array(xmin), pa.array(ymin), pa.array(xmax), pa.array(ymax)],
        names=["xmin", "ymin", "xmax", "ymax"])

    keep = [c for c in t.column_names if c not in ("Pour_long", "Pour_lat")]
    cols = {c: t.column(c) for c in keep}
    cols.update({
        "Dmean_m": pa.array(la[:, 1]),
        "Area_km2": pa.array(la[:, 2]),
        "Vol_total_km3": pa.array(la[:, 3]),
        "hA_a": pa.array(fa[:, 0]), "hA_b": pa.array(fa[:, 1]), "hA_r2": pa.array(fa[:, 2]),
        "hV_a": pa.array(fv[:, 0]), "hV_b": pa.array(fv[:, 1]), "hV_r2": pa.array(fv[:, 2]),
        "hAV_h_m": lists("h"), "hAV_A_km2": lists("A"), "hAV_V_km3": lists("V"),
        "raster_pixels": s.column("n_valid"),
        "raster_bbox": raster_bbox,
        "tiles": pa.array(tiles, pa.list_(pa.string())),
        "bbox": bbox,
        "geometry": pa.array(wkb, pa.binary()),
    })
    table = pa.table(cols)
    geo = {
        "version": "1.1.0",
        "primary_column": "geometry",
        "columns": {"geometry": {
            "encoding": "WKB", "geometry_types": ["Point"],
            "crs": None,  # OGC:CRS84, the GeoParquet default
            "bbox": [float(lon.min()), float(lat.min()), float(lon.max()), float(lat.max())],
            "covering": {"bbox": {"xmin": ["bbox", "xmin"], "ymin": ["bbox", "ymin"],
                                  "xmax": ["bbox", "xmax"], "ymax": ["bbox", "ymax"]}},
        }},
    }
    del geo["columns"]["geometry"]["crs"]
    table = table.replace_schema_metadata({b"geo": json.dumps(geo).encode()})
    out.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, out, compression="zstd", row_group_size=ROW_GROUP,
                   write_statistics=True)
    sha = hashlib.sha256(out.read_bytes()).hexdigest()
    info = {"rows": n, "size": out.stat().st_size, "sha256": sha,
            "bbox": geo["columns"]["geometry"]["bbox"],
            "named": int(table.column("Lake_name").is_valid().to_numpy(zero_copy_only=False).sum())}
    print(json.dumps(info))
    return info


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--csv", type=Path, required=True)
    ap.add_argument("--nc", type=Path, required=True)
    ap.add_argument("--scan", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    build(a.csv, a.nc, a.scan, a.out)


if __name__ == "__main__":
    main()
