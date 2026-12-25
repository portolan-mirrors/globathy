# Agent guide: GLOBathy

Statements from the publisher are quoted or cited with their source. The rest describes the files as this mirror built and read them.
The root is <https://data.source.coop/portolan-mirrors/globathy/catalog.json>.

## What this catalog holds

- [`bathymetry`](bathymetry/AGENTS.md): one item per 5 x 5 degree tile with two COGs, `depth` (float32 metres, nodata -9999) and `lake_id` (uint32 `Hylak_id`, nodata 0), plus `items.parquet` and a 30 arc-second `overview.tif` for maps.
- [`lake-parameters`](lake-parameters/AGENTS.md): `globathy-lake-parameters.parquet`, one row per lake with the maximum-depth estimates, the summary attributes and the head-area-volume fits, and a PMTiles of the pour points.

## Get the maximum depth and the depth raster of a named lake

Look the lake up in the parameter table, then read the window `raster_bbox` from the tiles listed in `tiles`, and keep the pixels whose `lake_id` is the lake's `Hylak_id`. Lake Tahoe straddles 120°W, so it spans two tiles; `rasterio.merge` reads only the window from each:

```python
import duckdb
import numpy as np
import rasterio
from rasterio.merge import merge

BASE = "https://data.source.coop/portolan-mirrors/globathy"
con = duckdb.connect()
hylak, name, dmax, bb, tiles = con.sql(f"""
    SELECT Hylak_id, Lake_name, Dmax_use_m, raster_bbox, tiles
    FROM read_parquet('{BASE}/lake-parameters/globathy-lake-parameters.parquet')
    WHERE Lake_name = 'Tahoe' AND Country = 'United States of America'
""").fetchall()[0]
hrefs = con.sql(f"""
    SELECT assets.depth.href, assets.lake_id.href
    FROM read_parquet('{BASE}/bathymetry/items.parquet')
    WHERE list_contains($tiles, id)
""", params={"tiles": tiles}).fetchall()
bounds = (bb["xmin"], bb["ymin"], bb["xmax"], bb["ymax"])
with rasterio.Env(aws_unsigned=True, GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
    depth, transform = merge(["/vsicurl/" + d for d, _ in hrefs], bounds=bounds, nodata=-9999)
    ids, _ = merge(["/vsicurl/" + i for _, i in hrefs], bounds=bounds, nodata=0)
lake = np.where(ids[0] == hylak, depth[0], np.nan)
print(hylak, name, dmax, float(np.nanmax(lake)), lake.shape)
```

It prints `792 Tahoe 501.0 501.0 (1125, 855)`: the table's maximum depth equals the deepest pixel of the merged window.

Lake names are not unique (several lakes are called "Long Lake"), so filter on `Country` too, or use `Hylak_id`. `Lake_name` is null for unnamed lakes. To save the raster, write `lake` with `transform` and `crs="EPSG:4326"`.

## Join keys

`Hylak_id` everywhere: the parameter table's `Hylak_id` (int64, unique, the same set as HydroLAKES), the bathymetry `lake_id` pixel values (uint32), and HydroLAKES' `Hylak_id` (int32 in the [nthh copy](https://nthh.github.io/data-publications/hydrolakes/collection.json)). The parameter table's `tiles` list holds bathymetry item ids. The [lake parameters agent guide](lake-parameters/AGENTS.md) has the DuckDB join to HydroLAKES polygons.

## CRS and what it costs you

Everything is EPSG:4326 (OGC:CRS84 for the GeoParquet). A raster pixel is 1 arc-second: about 30.9 m north to south everywhere, and 30.9 m × cos(latitude) east to west. A pixel count is not an area; the publisher's `WGS_84_cell_dimesion_calculator.py` in the [GLOBathy Python scripts](https://doi.org/10.6084/m9.figshare.13402064.v1) computes the cell size at a latitude, or reproject to an equal-area CRS.

## Quirks that produce silently wrong answers

- Depth is metres below the lake surface (positive down), not an elevation. The surface elevation is HydroLAKES' `Elevation`.
- `Dmax_use_m` is the publisher's "Suggested/Best estimation of maximum depth"; it equals `Dmax_est_PAVEW_m` for most lakes but not all, and the publisher does not say why (see the lake parameters README). Every raster's deepest pixel equals its lake's `Dmax_use_m`.
- `Area_km2`, `Vol_total_km3` and `Dmean_m` come from GLOBathy's rasters, not from HydroLAKES, and the volumes can differ by tens of percent.
- The overview's pixels are colours, not depths.

## Structure

Structural links are relative; the root carries an absolute `self` link. The bathymetry items sit in 60 degree macrotiles and 15 degree blocks, which only group them: query `bathymetry/items.parquet` rather than crawling. Rows of `items.parquet` carry absolute hrefs.
