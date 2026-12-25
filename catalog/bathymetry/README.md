# GLOBathy lake depth rasters

[Open in data browser](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/globathy/bathymetry/collection.json) · [Source repository](https://github.com/portolan-mirrors/globathy) · [Report a problem](https://github.com/portolan-mirrors/globathy/issues) · [Hosting repository](https://source.coop/portolan-mirrors/globathy)

Modelled bathymetry of every HydroLAKES lake and reservoir, at 1 arc-second (about 31 m), from [GLOBathy](https://doi.org/10.1038/s41597-022-01132-9) (Khazaei et al. 2022, NCAR). Each pixel holds the estimated depth below the lake surface, in metres. The publisher made these maps by the distance method: within each lake, depth grows in proportion to the distance from the shore, up to the lake's estimated maximum depth at the point farthest from any shore ([how GLOBathy was made](../README.md#how-globathy-was-made)). The authors made them because the global lake datasets before them "lack the bathymetric information needed to accurately and/or realistically depict geophysical conditions in the global inland waterbody systems and support long-term modeling of physical and biogeochemical processes and water balance simulations" (Khazaei et al. 2022). Read the [agent guide](AGENTS.md) before you query.

License: [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/), from the authors; no attribution is required, but cite [the data descriptor](../README.md#license-and-citation).

## What is in each item

The publisher ships one small GeoTIFF per lake (`Bathymetry_Rasters.zip`, [figshare article 13404635](https://springernature.figshare.com/articles/dataset/GLOBathy_Bathymetry_Rasters/13404635)). Thousands of tiny files are slow to open from a browser or a cloud script, and they cannot be viewed as a map. This collection mosaics them into one item per 5 x 5 degree tile, named by its south-west corner (`n35w125` covers 35-40°N, 125-120°W). Each item has two cloud-optimized GeoTIFFs of 18,000 x 18,000 pixels, DEFLATE-compressed, 512 px blocks, with internal overviews, and with empty blocks left out:

| Asset | Type | Nodata | Meaning |
|---|---|---|---|
| `depth` | float32 | -9999 | Depth below the lake surface (m), the publisher's values copied pixel for pixel. Overviews average the depths. |
| `lake_id` | uint32 | 0 | The HydroLAKES `Hylak_id` of the lake the pixel belongs to: the upstream file it came from. Overviews take the nearest pixel. |

Only tiles that hold at least one lake pixel exist. The items sit in 60 degree macrotiles and 15 degree blocks; `items.parquet` lists them all, with each tile's lake count (`globathy:lake_count`), lake pixel count and depth statistics.

## How the mosaic was checked

Every upstream file is float32, LZW, EPSG:4326 at exactly 1/3600 degree, nodata -9999, and its origin falls on the global 1 arc-second grid, so no pixel was resampled. `tools/build_rasters.py` checks all of that for each file, writes the tiles, then re-reads every lake from the written tiles and stops unless each of its pixels equals the upstream value. Where two upstream files both have a depth at one location, the lower `Hylak_id` is kept (HydroLAKES numbers lakes by decreasing area) and the pixel is counted in the item's `globathy:conflict_pixels`. In this build no two lakes overlap, so this query returns no rows:

<!-- no-rows -->
```sql
SELECT id, "globathy:conflict_pixels"
FROM read_parquet('https://data.source.coop/portolan-mirrors/globathy/bathymetry/items.parquet')
WHERE "globathy:conflict_pixels" > 0;
```

The upstream archive, its MD5 as published by figshare, is the `source` asset of the collection.

## Quickstart

The depth at a point, with rasterio (Lake Geneva, south of Lausanne):

```python
import rasterio
url = "https://data.source.coop/portolan-mirrors/globathy/bathymetry/n30e000/n45e000/n45e005/n45e005-depth.tif"
with rasterio.Env(aws_unsigned=True), rasterio.open(url) as src:
    print(next(src.sample([(6.6, 46.45)]))[0])
```

It prints `262.06454`, the modelled depth in metres at that point.

To cut out one whole lake by name, see the [catalog agent guide](../AGENTS.md#get-the-maximum-depth-and-the-depth-raster-of-a-named-lake).

## Map

`overview.tif` holds the deepest pixel of each 30 arc-second cell, coloured in eight depth classes (under 2 m to 250 m and deeper, light to dark blue), as RGBA. The default style shows it over a grey basemap. The second style, `named-lakes`, fades the overview and marks named lakes at their pour points, coloured in the same eight classes and labelled with name and suggested maximum depth where there is room. The points come from the [lake parameters](../lake-parameters/README.md#map) PMTiles: the largest lakes at low zooms, every named lake from zoom 8. At 30 arc-seconds most small lakes still show as one cell; zoom into the tiles for their shape.

## Known limitations

- Modelled, not measured: every lake is a smooth bowl around its point farthest from shore. Sills, multiple basins and steep shores are not represented. The paper validates maximum depth against 1,503 observed lakes, and shows the depth maps against a few surveyed lakes in its Supplementary Figure S1; there is no per-pixel accuracy figure.
- The outlines are HydroLAKES polygons rasterized at 1 arc-second. A lake narrower than a pixel or two has few pixels.
- Pixel areas shrink with latitude; see the [agent guide](AGENTS.md) before you sum pixels into areas or volumes.
- The publisher's metadata names no date for the depth maps beyond the publication on 2022-01-26, which is the items' `datetime`.
