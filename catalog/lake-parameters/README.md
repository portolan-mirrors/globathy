# GLOBathy lake parameters: maximum depth and head-area-volume

[Open in data browser](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/globathy/lake-parameters/collection.json) · [Source repository](https://github.com/portolan-mirrors/globathy) · [Report a problem](https://github.com/portolan-mirrors/globathy/issues) · [Hosting repository](https://source.coop/portolan-mirrors/globathy)

One row for each HydroLAKES lake and reservoir with the depth and storage numbers of [GLOBathy](https://doi.org/10.1038/s41597-022-01132-9) (Khazaei et al. 2022, NCAR): six estimates of maximum depth and the publisher's suggested one, the mean depth, area and volume of the lake's bathymetry raster, and the fitted stage-area and stage-volume curves that turn a water level into a flooded area and a stored volume. In the authors' words, "the h-A-V relationships provide essential information for water balance and hydrological studies of global waterbody systems" (Khazaei et al. 2022). Read the [agent guide](AGENTS.md) before you query.

License: [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/), from the authors; no attribution is required, but cite [the data descriptor](../README.md#license-and-citation).

## Sources

The table joins two figshare articles of the publisher, row for row on `Hylak_id`:

- [GLOBathy Waterbodies Maximum Depth and Geophysical Parameters](https://springernature.figshare.com/articles/dataset/GLOBathy_Waterbodies_Maximum_Depth_and_Geophysical_Parameters/13402070): `GLOBathy_basic_parameters(ALL_LAKES).csv`. The identity columns (`Hylak_id`, `Lake_name`, `Country`, the pour point) are HydroLAKES attributes, per the publisher's README; the `HYBAS_ID_LVL*` columns are HydroBASINS watersheds; the seven `Dmax_*` columns are GLOBathy's.
- [GLOBathy Waterbodies head-Area-Volume Relationships](https://springernature.figshare.com/articles/dataset/GLOBathy_Waterbodies_head-Area-Volume_Relationships/13402124): `GLOBathy_hAV_relationships.nc`. Its `lake_attributes` (max depth, mean depth, area, volume) "are driven from GLOBathy dataset", and `f_hA` and `f_hV` hold the fits A = a·h^b and V = a·h^b with their R², h in metres above the lake bottom, A in km² and V in km³ (the NetCDF's own attributes).

The build (`tools/build_parameters.py`) checks that both files list the same lakes in the same order with the same pour points and maximum depths, and it adds each lake's raster bounds and tiles, from the bathymetry rasters, so a reader can cut the lake out of the [bathymetry collection](../bathymetry/README.md).

## Columns

`table:columns` in the collection JSON describes every column. In short:

| Columns | Meaning |
|---|---|
| `Hylak_id`, `Lake_name`, `Country` | HydroLAKES identity. `Hylak_id` is unique and joins to HydroLAKES |
| `HYBAS_ID_LVL1` to `_LVL3` | HydroBASINS watershed ids, levels 1 to 3 |
| `Dmax_box_m`, `Dmax_cone_m`, `Dmax_prism_m`, `Dmax_ellip_m` | Maximum depth (m) if the lake were a box, cone, triangular prism or ellipsoid of its HydroLAKES area and volume |
| `Dmax_est_PA_m`, `Dmax_est_PAVEW_m` | Maximum depth (m) from the two empirical models: shoreline length and area, or the random forest on shoreline, area, volume, elevation and watershed area |
| `Dmax_use_m` | The publisher's "Suggested/Best estimation of maximum depth"; the rasters are scaled to it |
| `Dmean_m`, `Area_km2`, `Vol_total_km3` | Mean depth, area and volume of the lake's raster |
| `hA_a`, `hA_b`, `hA_r2`, `hV_a`, `hV_b`, `hV_r2` | The stage-area and stage-volume fits and their R² |
| `hAV_h_m`, `hAV_A_km2`, `hAV_V_km3` | The 11 levels (bottom to surface) the fits were made from |
| `raster_pixels`, `raster_bbox`, `tiles` | The lake's raster: pixel count, bounds, and the bathymetry items it touches |
| `geometry`, `bbox` | The HydroLAKES pour point, and its GeoParquet covering column |

The paper's validation against 1,503 observed lakes: the random forest (`Dmax_est_PAVEW_m`) scored NSE 0.97 and PBIAS −1.08%, the triangular prism NSE 0.76 and the cone NSE 0.75; the shoreline-and-area model scored NSE 0.54 and "P and A alone [...] are not reliable to be used for Dmax estimation in global scales" (Technical Validation).

## Quickstart

The parameters of Lake Geneva joined to its HydroLAKES record, with DuckDB:

```sql
SELECT g.Hylak_id, g.Lake_name, g.Dmax_use_m, g.Dmean_m, h.Depth_avg AS hydrolakes_depth_avg,
       g.Vol_total_km3, h.Vol_total / 1000 AS hydrolakes_vol_km3
FROM read_parquet('https://data.source.coop/portolan-mirrors/globathy/lake-parameters/globathy-lake-parameters.parquet') g
JOIN read_parquet('https://data.source.coop/nthh/hydrolakes/hydrolakes-polygons-v1.0.parquet') h
  USING (Hylak_id)
WHERE g.Hylak_id = 1261;
```

## Map

The PMTiles hold one point per lake, at its pour point. The default style colours them by `Dmax_use_m` in eight classes (yellow to dark blue); the second style colours them by `Dmean_m` (purples). Zoom 0 holds the 1,000 largest lakes by area and each zoom 2.5 times more; every lake is in the tiles at zoom 8.

## Changes from the upstream files

- `Lake_name` is a single space for unnamed lakes in the CSV; it is null here.
- `HYBAS_ID_LVL1` to `_LVL3` are floats with rounding noise in the CSV (`2010000009.9999998`); they are rounded to int64 here.
- `Pour_long` and `Pour_lat` became the point geometry.

## Known limitations

- The publisher does not say how `Dmax_use_m` was chosen. It equals `Dmax_est_PAVEW_m` for all but a small set of lakes, which this query lists: the largest lakes, and many small ones whose values are whole feet (4.572 m is 15 ft). They may be the observed depths of the paper's 1,503 validation lakes, but the publisher does not say so:

  ```sql
  SELECT Hylak_id, Lake_name, Dmax_use_m, Dmax_est_PAVEW_m
  FROM read_parquet('https://data.source.coop/portolan-mirrors/globathy/lake-parameters/globathy-lake-parameters.parquet')
  WHERE Dmax_use_m <> Dmax_est_PAVEW_m
  ORDER BY Hylak_id;
  ```

- `HYBAS_ID_LVL1` is 0 for some lakes; the publisher does not explain 0.
- The area, volume and mean depth are those of the modelled raster. They can differ by tens of percent from HydroLAKES' own `Vol_total` and `Depth_avg`; the [agent guide](AGENTS.md) compares them.
- A few fits are poor: the smallest R² is below 0.1. Check `hA_r2` and `hV_r2` before you use a curve.
