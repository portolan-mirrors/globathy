# Agent guide: GLOBathy lake parameters

One GeoParquet file, `https://data.source.coop/portolan-mirrors/globathy/lake-parameters/globathy-lake-parameters.parquet`, one row per lake, sorted by `Hylak_id`. Column meanings are in `table:columns` of the collection JSON and in the [README](README.md).

## Join to HydroLAKES

`Hylak_id` joins one to one to HydroLAKES v1.0. The [nthh copy](https://nthh.github.io/data-publications/hydrolakes/collection.json) has the polygons as `wkb_geometry`. GLOBathy's raster volume against HydroLAKES' own volume, for the ten largest lakes:

```sql
SELECT g.Hylak_id, g.Lake_name, round(g.Vol_total_km3) AS globathy_km3,
       round(h.Vol_total / 1000) AS hydrolakes_km3,
       round(100 * (g.Vol_total_km3 / (h.Vol_total / 1000) - 1)) AS pct_difference
FROM read_parquet('https://data.source.coop/portolan-mirrors/globathy/lake-parameters/globathy-lake-parameters.parquet') g
JOIN read_parquet('https://data.source.coop/nthh/hydrolakes/hydrolakes-polygons-v1.0.parquet') h
  USING (Hylak_id)
WHERE g.Hylak_id <= 10
ORDER BY g.Hylak_id;
```

HydroLAKES `Vol_total` is in million cubic metres, so divide by 1,000 for km³.

## Recipes

Lakes by maximum depth class in one country:

```sql
SELECT CASE WHEN Dmax_use_m < 5 THEN 'under 5 m' WHEN Dmax_use_m < 20 THEN '5-20 m'
            WHEN Dmax_use_m < 100 THEN '20-100 m' ELSE '100 m and deeper' END AS depth_class,
       count(*) AS lakes, round(sum(Vol_total_km3), 1) AS volume_km3
FROM read_parquet('https://data.source.coop/portolan-mirrors/globathy/lake-parameters/globathy-lake-parameters.parquet')
WHERE Country = 'Finland'
GROUP BY 1 ORDER BY min(Dmax_use_m);
```

The area flooded and volume stored at a given stage, from the fitted curves (Lake Geneva, 100 m above its modelled bottom):

```sql
SELECT Lake_name, hA_a * pow(100, hA_b) AS area_km2, hV_a * pow(100, hV_b) AS volume_km3,
       hA_r2, hV_r2
FROM read_parquet('https://data.source.coop/portolan-mirrors/globathy/lake-parameters/globathy-lake-parameters.parquet')
WHERE Hylak_id = 1261;
```

The fits are valid from 0 to `Dmax_use_m`; `hAV_h_m`, `hAV_A_km2` and `hAV_V_km3` hold the 11 points they were fitted to.

Lakes near a point (Lake Tahoe), filtered first on the `bbox` covering column so DuckDB skips most row groups, then sorted by great-circle distance in km:

```sql
SELECT Hylak_id, Lake_name, Dmax_use_m,
       round(2 * 6371 * asin(sqrt(
           pow(sin(radians(bbox.ymin - 39.09) / 2), 2) +
           cos(radians(39.09)) * cos(radians(bbox.ymin)) *
           pow(sin(radians(bbox.xmin + 120.04) / 2), 2))), 1) AS km
FROM read_parquet('https://data.source.coop/portolan-mirrors/globathy/lake-parameters/globathy-lake-parameters.parquet')
WHERE bbox.xmin BETWEEN -120.5 AND -119.5 AND bbox.ymin BETWEEN 38.6 AND 39.6
ORDER BY km LIMIT 5;
```

## Quirks

- The geometry is the pour point (the outlet), not the lake centre or outline. Join HydroLAKES for outlines.
- `Lake_name` is null for unnamed lakes and is not unique: filter on `Country` too.
- `HYBAS_ID_LVL1` is 0 for some lakes, unexplained by the publisher.
- `Area_km2`, `Vol_total_km3` and `Dmean_m` describe GLOBathy's raster; HydroLAKES' `Lake_area`, `Vol_total` and `Depth_avg` are a different estimate.
- The file is about 0.6 GB, mostly the 11-level lists. Select the columns you need; DuckDB then reads only those.
- `tiles` holds bathymetry item ids; the [catalog agent guide](../AGENTS.md#get-the-maximum-depth-and-the-depth-raster-of-a-named-lake) turns them into a raster.
