# Agent guide: GLOBathy lake depth rasters

The tiles were built by this mirror from the publisher's per-lake GeoTIFFs; the [README](README.md) says how, and how the build checks that no pixel changed.

## Find tiles

Query `items.parquet` (stac-geoparquet, one row per item, absolute hrefs) rather than crawling the macrotile and block subcatalogs. The tiles covering a bounding box, here the Finnish Lakeland:

```sql
SELECT id, "globathy:lake_count" AS lakes, assets.depth.href AS depth
FROM read_parquet('https://data.source.coop/portolan-mirrors/globathy/bathymetry/items.parquet')
WHERE bbox.xmax > 25 AND bbox.xmin < 30 AND bbox.ymax > 61 AND bbox.ymin < 64
ORDER BY id;
```

The tiles of one lake are in the `tiles` column of the [lake parameters](../lake-parameters/AGENTS.md) table. The [catalog agent guide](../AGENTS.md#get-the-maximum-depth-and-the-depth-raster-of-a-named-lake) has the full recipe for one named lake.

## Read a window

Read only the window you need; a tile is 18,000 x 18,000 pixels. Every lake pixel of Lake Geneva (`Hylak_id` 1261), its mean depth in metres and its pixel count:

```python
import numpy as np
import rasterio
from rasterio.windows import from_bounds

tile = "https://data.source.coop/portolan-mirrors/globathy/bathymetry/n30e000/n45e000/n45e005/n45e005"
bounds = (6.14, 46.20, 6.93, 46.54)
with rasterio.Env(aws_unsigned=True), rasterio.open(tile + "-depth.tif") as d, \
        rasterio.open(tile + "-lake-id.tif") as i:
    win = from_bounds(*bounds, transform=d.transform)
    depth, ids = d.read(1, window=win), i.read(1, window=win)
geneva = depth[ids == 1261]
print(round(float(geneva.mean()), 1), geneva.size)
```

It prints `112.3 869136`.

The mean printed this way weights every pixel the same, which is close enough within one lake; across latitudes weight each row by cos(latitude).

## Overviews

Each COG has internal overviews (2x to 64x, down to 281 x 281 pixels). A decimated read, such as `out_shape=(1125, 1125)` for a whole tile, is served from them. `depth` overviews average the depths of lake pixels, so a coarse read blurs shores and drops small lakes; `lake_id` overviews take the nearest pixel. For maps of large areas use the collection's `overview.tif` (RGBA colours, 30 arc-seconds), not the data.

## Quirks

- `depth` is positive down from the lake surface. 0 does not occur: the shallowest pixels are a fraction of a metre.
- Read `lake_id` with `depth`. Two neighbouring lakes can share a window; only `lake_id` separates them.
- The asset statistics in each item (`minimum`, `maximum`, `mean`, `valid_percent`) were computed over lake pixels at build time.
- Item `bbox` is the tile's full 5 x 5 degrees, not the extent of its lakes.
