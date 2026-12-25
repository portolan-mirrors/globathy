"""Tile the lake parameter table's pour points into PMTiles for maps.

One point per lake, layer ``lakes``, with the attributes the styles use.
Every point is in zoom 8, the maximum (maps overzoom it). Lower zooms hold
the largest lakes by area: the lake ranked r by ``Area_km2`` gets a
``tippecanoe.minzoom`` so that zoom z holds the top ``Z0_LAKES * 2.5**z``
lakes (zoom 0 the largest 1,000, zoom 7 about 610,000). Rate dropping is
off (``-r1``), so this rank decides alone.

    python tools/build_pmtiles.py STAGE/lake-parameters/globathy-lake-parameters.parquet \
        STAGE/lake-parameters/globathy-lake-parameters.pmtiles
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import duckdb

LAYER = "lakes"
MAXZOOM = 8
Z0_LAKES = 1000
STEP = 2.5


def minzoom(rank: int) -> int:
    """The first zoom that holds the lake of this area rank (0 = largest)."""
    z, n = 0, Z0_LAKES
    while rank >= n and z < MAXZOOM:
        z, n = z + 1, n * STEP
    return z
ATTRS = ["Hylak_id", "Lake_name", "Dmax_use_m", "Dmean_m", "Area_km2"]


def build(parquet: Path, out: Path) -> None:
    con = duckdb.connect()
    rows = con.sql(f"""
        SELECT {', '.join(ATTRS)}, bbox.xmin AS lon, bbox.ymin AS lat
        FROM read_parquet('{parquet}')
        ORDER BY Area_km2 DESC, Hylak_id
    """).fetchall()
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "lakes.geojsonl"
        with src.open("w") as f:
            for rank, r in enumerate(rows):
                props = {k: v for k, v in zip(ATTRS, r[:-2]) if v is not None}
                for k in ("Dmax_use_m", "Dmean_m"):
                    props[k] = round(props[k], 2)
                props["Area_km2"] = float(f"{props['Area_km2']:.4g}")
                f.write(json.dumps({"type": "Feature", "properties": props,
                                    "tippecanoe": {"minzoom": minzoom(rank)}, "geometry": {
                    "type": "Point", "coordinates": [r[-2], r[-1]]}}) + "\n")
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "tippecanoe", "-q", "-f", "-o", str(out), "-l", LAYER,
            "-Z0", f"-z{MAXZOOM}", "-r1", "--preserve-input-order",
            "--no-tile-size-limit", "--attribution",
            "GLOBathy (Khazaei et al. 2022), CC0; lake identities from HydroLAKES",
            "--name", "GLOBathy lake pour points", str(src)], check=True)
    print(f"pmtiles: {out} ({out.stat().st_size} bytes, {len(rows)} points)")


if __name__ == "__main__":
    build(Path(sys.argv[1]), Path(sys.argv[2]))
