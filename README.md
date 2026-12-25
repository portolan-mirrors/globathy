# GLOBathy (Portolan mirror)

A git-backed [Portolan](https://www.portolan-sdi.org/) catalog of
[GLOBathy](https://doi.org/10.1038/s41597-022-01132-9), the Global Lakes
Bathymetry Dataset of Khazaei, Read, Casali, Sampson and Yates (NCAR, 2022):
modelled 1 arc-second depth rasters, maximum depth estimates and
head-area-volume relationships for the 1.4 million HydroLAKES lakes and
reservoirs. The data are CC0 1.0.

- Catalog: <https://data.source.coop/portolan-mirrors/globathy/catalog.json>
- Data browser: <https://browser.portolan-sdi.org/#/external/data.source.coop/portolan-mirrors/globathy/catalog.json>
- Source Cooperative: <https://source.coop/portolan-mirrors/globathy>
- Upstream: figshare collection [10.6084/m9.figshare.c.5243309](https://doi.org/10.6084/m9.figshare.c.5243309.v1)
- Request: [portolan-sdi/portolan-data#132](https://github.com/portolan-sdi/portolan-data/issues/132)

The published README and agent guide are [catalog/README.md](catalog/README.md)
and [catalog/AGENTS.md](catalog/AGENTS.md). [AGENTS.md](AGENTS.md) is the
maintainer's guide: layout, rebuild, publish and sync.

## Layout

| Path | What it is |
|---|---|
| `catalog/` | The published tree. Tracked: the root and collection JSON, styles, thumbnails, icon, and the six hand-written README and AGENTS.md files. Generated (git-ignored): the macrotile and block subcatalogs, one item JSON per tile, and `bathymetry/items.parquet` |
| `tools/state/` | The build state the STAC is generated from: the figshare record, every tile's counts and checksums, the tables' checksums |
| `tools/build_rasters.py` | Per-lake GeoTIFFs to 5 x 5 degree COG tiles, the lossless check, the overview |
| `tools/build_parameters.py`, `tools/build_pmtiles.py` | CSV + NetCDF to GeoParquet, and its PMTiles |
| `tools/make_visuals.py` | Thumbnails and the icon |
| `tools/stage_state.py`, `tools/build_catalog.py` | State from the staged files; STAC from the state |
| `tools/upstream.py`, `tools/sync.py` | The figshare probe and the scheduled sync |
| `tools/publish.py`, `tools/upload_data.py` | Metadata and data uploads (dry run by default) |
| `tests/` | The gates CI runs (`python3 tests/run_all.py`) and the documented-query check |

## How this mirror stays current

`.github/workflows/sync.yml` runs every Tuesday. It reads the figshare API
(one request for the collection and one per article) and compares each
article's version, modification date, licence and file MD5s with
`tools/state/upstream.json`. When nothing changed it stops there; GLOBathy
has not changed since its publication on 2022-01-26. When the parameter CSV or
the head-area-volume NetCDF changed, it downloads them, checks their MD5s,
archives the outgoing table under `lake-parameters/versions/`, rebuilds the
GeoParquet and PMTiles, uploads them and the metadata through the
`source-coop-portolan-mirrors` OIDC role, and commits the new state. A change
to the raster archive opens an issue, because 18 GB of unzipped rasters do not
fit on a hosted runner; [AGENTS.md](AGENTS.md#rebuild-the-rasters) has the
rebuild. Every run also runs the documented queries against the publication
and keeps one issue open while anything fails. No repository secret is
needed.

`.github/workflows/publish.yml` publishes the metadata on every push to `main`.
`.github/workflows/ci.yml` rebuilds the tree from the state on every pull
request, fails on drift, and runs the gates, rashid included.

## License

The code in this repository is under the [Apache License 2.0](LICENSE). The
GLOBathy data are CC0 1.0, from their authors; see the
[catalog README](catalog/README.md#license-and-citation).
