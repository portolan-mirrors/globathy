# GLOBathy: Global Lakes Bathymetry Dataset

[Open in data browser](https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/globathy/catalog.json) · [Source repository](https://github.com/portolan-mirrors/globathy) · [Report a problem](https://github.com/portolan-mirrors/globathy/issues) · [Hosting repository](https://source.coop/portolan-mirrors/globathy)

How deep is a lake, and how much water does it hold at a given level? Field surveys answer that for comparatively few lakes: the GLOBathy authors could compile observed maximum depths for 1,503. [GLOBathy](https://doi.org/10.1038/s41597-022-01132-9) answers it, with a model, for every lake and reservoir in [HydroLAKES](https://www.hydrosheds.org/products/hydrolakes): "more than 1.4 million waterbodies globally, including small lakes that are often neglected in bathymetry datasets" (Khazaei et al. 2022, Usage Notes). The authors, at the Research Applications Laboratory of the US National Center for Atmospheric Research (NCAR), published it on [figshare](https://doi.org/10.6084/m9.figshare.c.5243309.v1) in January 2022.

This catalog is a cloud-native mirror of that figshare collection. Read the [agent guide](AGENTS.md) before you query.

## Collections

| Collection | What it holds | Format |
|---|---|---|
| [GLOBathy lake depth rasters](bathymetry/README.md) | Depth in metres of every lake pixel at 1 arc-second, plus the `Hylak_id` of each pixel's lake, in 5 x 5 degree tiles | Cloud-optimized GeoTIFF, one item per tile, stac-geoparquet index, 30 arc-second overview |
| [GLOBathy lake parameters](lake-parameters/README.md) | One row per lake: six maximum-depth estimates and the suggested one, mean depth, area, volume, stage-area and stage-volume fits | GeoParquet (pour points), PMTiles |

Both collections key every lake by the HydroLAKES `Hylak_id`, so they join to each other and to [HydroLAKES v1.0](https://nthh.github.io/data-publications/hydrolakes/collection.json), which the [nthh data publications](https://nthh.github.io/data-publications/catalog.json) Portolan catalog holds.

## How GLOBathy was made

The data descriptor ([Khazaei et al. 2022](https://doi.org/10.1038/s41597-022-01132-9)) describes three steps:

1. **Maximum depth.** The authors compiled observed maximum depth for 1,503 waterbodies (Bathybase, the Texas Water Development Board, G-REALM and online reservoir databases) and tested four geometric shapes and two empirical models against them. A random forest on shoreline length, area, volume, elevation and watershed area, all from HydroLAKES, scored best (NSE 0.97, PBIAS −1.08%, against the observations; NSE 0.86 on held-out test sets in 100 random splits).
2. **Bathymetry.** Each HydroLAKES polygon was rasterized at 1 arc-second and every cell was given a depth proportional to its distance from the shore: D = l × Dmax / L, where l is the cell's distance to the shoreline and L the largest such distance in the lake (the distance method of Hollister and Milstead, 2010).
3. **Head-area-volume.** From each raster the authors computed area and volume at ten levels and fitted A = a·h^b and V = a·h^b.

So the rasters are a model, not a survey: every lake is a smooth bowl, deepest at the point farthest from its shore, scaled to its estimated maximum depth.

## License and citation

The authors released every file under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) (the figshare record of each article). No attribution is required. Cite the data descriptor when you use the data:

> Khazaei, B., Read, L. K., Casali, M., Sampson, K. M. & Yates, D. N. GLOBathy, the global lakes bathymetry dataset. *Scientific Data* 9, 36 (2022). <https://doi.org/10.1038/s41597-022-01132-9>

The lake outlines, names, countries and pour points come from HydroLAKES (Messager et al. 2016, [CC BY 4.0](https://www.hydrosheds.org/products/hydrolakes)), which GLOBathy reuses.

## What this mirror changes

- The per-lake GeoTIFFs of `Bathymetry_Rasters.zip` (one per lake, so as many as the lake parameters table has rows) are mosaicked into tiles without resampling. The build re-reads every lake from the tiles and fails unless each pixel equals the upstream file. See the [bathymetry README](bathymetry/README.md).
- The parameter CSV and the head-area-volume NetCDF are joined into one GeoParquet table. Two cosmetic repairs are listed in the [lake parameters README](lake-parameters/README.md).
- Nothing else. Depth values, maximum depths and fits are the publisher's.

## How this mirror stays current

GLOBathy is a finished dataset: the figshare version and modification date each collection was built from are its `globathy:figshare_version` and `globathy:source_updated`. A weekly GitHub Actions job ([sync.yml](https://github.com/portolan-mirrors/globathy/blob/main/.github/workflows/sync.yml)) reads the figshare API (five small requests) and compares each article's version, modification date and file MD5s with the record this catalog was built from. When nothing changed, it does nothing. A change to the parameter or head-area-volume files is rebuilt and published by the job, and the outgoing table is kept as an archived version. A change to the raster archive (the bathymetry collection's `source` asset; unzipped it outgrows a hosted runner's disk) opens an issue for a rebuild on a larger machine with `tools/build_rasters.py`. The [repository README](https://github.com/portolan-mirrors/globathy#readme) has the details.

## Known limitations

- The depths are modelled. The paper validates maximum depth against 1,503 observed lakes and shows the depth maps against a few surveyed lakes (its Supplementary Figure S1); there is no per-pixel accuracy figure.
- Every lake is HydroLAKES' outline, at HydroLAKES' level, with no seasonal change.
- Volumes from the rasters can differ a lot from HydroLAKES' own volumes; the [lake parameters agent guide](lake-parameters/AGENTS.md) has a query that compares them.
