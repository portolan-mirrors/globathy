# Maintainer guide: GLOBathy mirror

Read this before you change anything here. The published guides for readers
are `catalog/AGENTS.md` and the collection guides; this file is about the
repository.

## What is where

- `catalog/` is the published tree and nothing outside it is published by
  `tools/publish.py`. The six README and AGENTS.md files at the root and
  collection level are written by hand. Every other file under `catalog/` is
  written by `tools/build_catalog.py` or `tools/make_visuals.py`; edit those
  tools, not their output.
- The data (tiles, overview, GeoParquet, PMTiles) never enters git. It is
  staged in `data_dir` (`../globathy-work/stage`, in the bucket's layout) and
  uploaded by `tools/upload_data.py`.
- `tools/state/` is the build state: `upstream.json` (the figshare record),
  `tiles.json` (one line per tile: counts, depth statistics, sizes, sha256)
  and `assets.json` (tables, PMTiles, overview, archived versions, and
  `built`, which becomes `updated`). CI builds the STAC from it alone and
  fails when the result differs from the tracked files.
- Every claim in a `catalog/**/README.md` or `AGENTS.md` is quoted from the
  publisher (figshare records, the README in the parameters zip, the NetCDF
  attributes, the Scientific Data paper) or measured from the data with a
  query next to it. Do not add a number without its source.

## Rebuild the rasters

Needs about 40 GB of disk for the zip and its contents, 25 GB for the tiles,
and a machine with 6 or more cores. On a 64-core VM the tiles take about two
hours.

Save the live figshare record first and build from the files it names; the
same saved record becomes the state at the end. For a new release, use a
fresh WORK (or pass `--force` to `scan` and `tiles`): finished tiles are
otherwise reused.

```bash
W=../globathy-work
python tools/upstream.py > $W/live.json
read -r URL MD5 < <(python tools/upstream.py --from $W/live.json --file rasters)
curl -sSL -o $W/src/Bathymetry_Rasters.zip "$URL"
echo "$MD5  $W/src/Bathymetry_Rasters.zip" | md5sum -c -     # stop if this fails
unzip -q $W/src/Bathymetry_Rasters.zip -d /scratch/globathy/extract
python tools/build_rasters.py scan --src /scratch/globathy/extract/Bathymetry_Rasters --work $W/work
systemd-run --user --scope -p MemoryMax=40G \
  python tools/build_rasters.py tiles --work $W/work --out $W/stage --workers 6
systemd-run --user --scope -p MemoryMax=40G \
  python tools/build_rasters.py verify --work $W/work --out $W/stage --workers 6
python tools/build_rasters.py overview --work $W/work --out $W/stage
```

`tiles` keeps per-tile manifests in `work/tiles/` and skips finished tiles,
so it resumes after a stop. A worker holds two 18,000 x 18,000 arrays (about
2.6 GB) plus reads; more than 6 workers under a 40 GB cap thrashed the
memory cgroup in the first build, and `verify` with 12 workers was killed
by the OOM killer. `verify` re-reads every lake from the
written tiles and stops unless every pixel equals upstream; `stage_state.py`
refuses a `verify.json` written for other tiles.

Then the parameter table, visuals, state and STAC. Take the parameter zip and
the NetCDF from the same saved record (`--file parameters`, `--file hav`):

```bash
python tools/build_parameters.py \
  --csv "$W/params/GLOBathy_basic_parameters/GLOBathy_basic_parameters(ALL_LAKES).csv" \
  --nc $W/src/GLOBathy_hAV_relationships.nc --scan $W/work/scan.parquet \
  --out $W/stage/lake-parameters/globathy-lake-parameters.parquet
python tools/build_pmtiles.py $W/stage/lake-parameters/globathy-lake-parameters.parquet \
  $W/stage/lake-parameters/globathy-lake-parameters.pmtiles
python tools/make_visuals.py --stage $W/stage
python tools/stage_state.py --work $W/work --stage $W/stage
python tools/upstream.py --write --from $W/live.json
python tools/build_catalog.py
python tests/run_all.py
```

## Publish

From this VM, with the source-coop CLI login, through the `source-coop-proxy`
AWS profile, whose `credential_process` is
`source-coop creds`, so a long upload refreshes its credentials. Do not export
the credentials into the shell (unset any that are): exported
`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` take precedence over
`AWS_PROFILE` and are never refreshed, so a long upload fails once they
expire.

```bash
AWS_PROFILE=source-coop-proxy python tools/upload_data.py --via-proxy --confirm   # data first
AWS_PROFILE=source-coop-proxy python tools/publish.py --via-proxy --confirm       # then metadata
python tests/test_doc_queries.py
```

From CI, `publish.yml` publishes the metadata on every push to `main`
through the org's OIDC role (`source-coop-portolan-mirrors`). Both scripts
compare against the bucket listing and upload only what changed; they never
delete. Data files are uploaded by the sync or by hand, never by
`publish.yml`.

## Sync

`sync.yml` runs `tools/sync.py` weekly; its docstring describes each case.
A failed run opens "Scheduled sync failed". A new raster release opens "New
GLOBathy raster release needs a rebuild": follow "Rebuild the rasters" above
and commit `tools/state/`. A licence change opens "GLOBathy licence changed
on figshare" and publishes nothing; `tools/build_catalog.py` refuses to
build over a non-CC0 record.

Every sync run first compares the publication with the state:

- A live table of another size (an upload that stopped part way; the data
  upload sends archives, then tables, then the rest, each pass only after
  the one before succeeded) makes the run rebuild and resume, figshare
  change or not. Live PMTiles of another size make it restage the table and
  PMTiles, even when the rebuilt table equals the recorded one.
- A live collection newer than the state (a sync that published and did not
  commit) stops a plain run, and `publish.yml` refuses to publish
  (`tools/sync.py --check-live`). Rerun the commit job from the run page, or
  dispatch the sync with `force`, which rebuilds from main and resumes from
  the archive the earlier run uploaded.
- A published `globathy:tiles_state` that differs from this checkout's
  `tools/state/tiles.json` stops every run, force or not. If the
  publication is newer, a raster rebuild was published by hand and its state
  not committed: commit it. If it is older, the committed raster state was
  not published: rerun `publish.yml`.
- A licence that is no longer CC0 stops every run before anything else.

GitHub disables a scheduled workflow after 60 days without repository
activity, and this sync commits only when figshare changes. Re-enable it from
the Actions tab if it lapses.

## Gates

`python3 tests/run_all.py` runs the link check (data hrefs are looked up in
`data_dir` when they are not in the tree; `CI_LIGHT=1` skips them), the
publish and upload tests, `test_items_parquet.py` (every collection with
items has its stac-geoparquet mirror; single-file collections are exempt),
stac-node-validator and rashid. `tests/test_doc_queries.py` runs every SQL
and Python fence of the published docs against the publication.
`docs/conformance.md` lists accepted rashid findings; it is empty.

Use conventional commits. Every commit is reviewed with roborev.
