"""Generate the STAC JSON of the GLOBathy catalog from the build state.

Inputs (all tracked in git):

* ``tools/state/tiles.json``: one entry per mosaic tile, written by
  ``tools/build_rasters.py`` (counts, depth range, file sizes, sha256).
* ``tools/state/assets.json``: the parameter table, PMTiles and overview
  (sizes, sha256, row counts, extents), written by ``tools/stage_state.py``.
* ``tools/state/upstream.json``: the figshare record the build came from,
  written by ``tools/upstream.py``.

Outputs under ``catalog/``:

* tracked: ``catalog.json``, both ``collection.json`` files and the styles.
  The README and AGENTS.md files at those three levels are written by hand.
* generated and git-ignored: the macrotile and block subcatalogs of
  ``bathymetry/`` with their README and AGENTS.md, one item JSON per tile,
  and ``bathymetry/items.parquet``.

    python tools/build_catalog.py
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import palette  # noqa: E402
from build_rasters import BLOCK_DEG, MACRO_DEG, NODATA, RES, TILE_DEG, TILE_PX  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "catalog"
STATE = ROOT / "tools" / "state"

PUBLIC = "https://data.source.coop/portolan-mirrors/globathy"
REPO = "https://github.com/portolan-mirrors/globathy"
HOSTING = "https://source.coop/portolan-mirrors/globathy"
BROWSER = "https://browser.portolan-sdi.org/#/external/"
CONTACT = "nissim@radiant.earth"
PORTOLAN_SCHEMA = "https://schemas.portolan-sdi.org/portolan/v0.3.0/schema.json"
EXT = {
    "item_assets": "https://stac-extensions.github.io/item-assets/v1.0.0/schema.json",
    "file": "https://stac-extensions.github.io/file/v2.1.0/schema.json",
    "proj": "https://stac-extensions.github.io/projection/v2.0.0/schema.json",
    "raster": "https://stac-extensions.github.io/raster/v2.0.0/schema.json",
    "sci": "https://stac-extensions.github.io/scientific/v1.0.0/schema.json",
    "contacts": "https://stac-extensions.github.io/contacts/v1.0.0/schema.json",
    "table": "https://stac-extensions.github.io/table/v1.2.0/schema.json",
    "web_map_links": "https://stac-extensions.github.io/web-map-links/v1.3.0/schema.json",
    "render": "https://stac-extensions.github.io/render/v2.0.0/schema.json",
}
# How a raster client (portolan-browser, titiler) colours a tile's depth
# COG. Depths are heavy-tailed (median about 11 m, Baikal 1,642 m), so the
# ramp stops at 30 m and deeper water shares its top colour; most lakes then
# vary. The low end sits a quarter of the ramp below 0 m (lo = -hi / 3), so
# the shallowest pixels are blue rather than viridis's near-black purple.
DEPTH_RENDER_MAX = 30
COG = "image/tiff; application=geotiff; profile=cloud-optimized"
PARQUET = "application/vnd.apache.parquet"
LICENSE = "CC0-1.0"
LICENSE_LINK = {"rel": "license", "href": "https://creativecommons.org/publicdomain/zero/1.0/",
                "type": "text/html", "title": "CC0 1.0 Universal (public domain dedication)"}
PAPER_DOI = "10.1038/s41597-022-01132-9"
PAPER_CITATION = ("Khazaei, B., Read, L. K., Casali, M., Sampson, K. M. & Yates, D. N. "
                  "GLOBathy, the global lakes bathymetry dataset. Sci Data 9, 36 (2022).")
FIGSHARE_COLLECTION = "https://doi.org/10.6084/m9.figshare.c.5243309.v1"
FIGSHARE_PAGE = "https://springernature.figshare.com/articles/dataset/{slug}/{id}"
HYDROLAKES_CATALOG = "https://nthh.github.io/data-publications/catalog.json"
HYDROLAKES_COLLECTION = "https://nthh.github.io/data-publications/hydrolakes/collection.json"
HYDROLAKES_PAGE = "https://www.hydrosheds.org/products/hydrolakes"
ROOT_TITLE = "GLOBathy: Global Lakes Bathymetry Dataset"

PROVIDERS = [
    {"name": "Research Applications Laboratory, National Center for Atmospheric Research (NCAR)",
     "roles": ["producer", "licensor"], "url": "https://ral.ucar.edu",
     "description": ("Affiliation of the GLOBathy authors (Khazaei, Read, Casali, Sampson "
                     "and Yates), who produced the dataset and published it on figshare under "
                     "CC0 1.0.")},
    {"name": "Portolan Mirrors", "roles": ["host", "processor"], "url": HOSTING,
     "email": CONTACT,
     "description": ("Mosaics the per-lake rasters into tiles, converts the tables to "
                     "GeoParquet, and maintains this catalog.")},
]
CONTACTS = [{"name": "Portolan Mirrors", "organization": "Portolan Mirrors",
             "roles": ["maintainer"], "emails": [{"value": CONTACT}]}]


# ---------------------------------------------------------------- helpers

def multihash(sha256_hex: str) -> str:
    return "1220" + sha256_hex


def md5_multihash(md5_hex: str) -> str:
    """md5 is multihash code 0xd5, a two-byte varint (d5 01), length 16 (10)."""
    return "d50110" + md5_hex


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load(name: str) -> dict:
    return json.loads((STATE / name).read_text())


def dump(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.rstrip("\n") + "\n")


def browser(rel_json: str) -> str:
    return BROWSER + f"{PUBLIC}/{rel_json}".removeprefix("https://")


def nav_links(rel_json: str) -> list[dict]:
    return [
        {"rel": "alternate", "href": browser(rel_json), "type": "text/html",
         "title": "Open in the data browser"},
        {"rel": "vcs", "href": REPO, "type": "text/html", "title": "Source repository"},
        {"rel": "issues", "href": f"{REPO}/issues", "type": "text/html",
         "title": "Report a problem"},
        {"rel": "about", "href": HOSTING, "type": "text/html",
         "title": "Hosting repository on Source Cooperative"},
    ]


def nav_line(rel_json: str) -> str:
    return (f"[Open in data browser]({browser(rel_json)}) · [Source repository]({REPO}) · "
            f"[Report a problem]({REPO}/issues) · [Hosting repository]({HOSTING})")


def doc_links(readme: str, agents: str) -> list[dict]:
    return [
        {"rel": "describedby", "href": "./README.md", "type": "text/markdown", "title": readme},
        {"rel": "agents", "href": "./AGENTS.md", "type": "text/markdown", "title": agents},
    ]


def file_fields(meta: dict) -> dict:
    return {"file:size": meta["size"], "file:checksum": multihash(meta["sha256"])}


def local_file_fields(path: Path) -> dict:
    return {"file:size": path.stat().st_size, "file:checksum": multihash(sha256_file(path))}


def article(up: dict, role: str) -> dict:
    return up["articles"][role]


def article_page(a: dict) -> str:
    return FIGSHARE_PAGE.format(slug=a["title"].replace(" ", "_").replace("-", "_"),
                                id=a["id"])


def source_asset(a: dict, f: dict, title: str, description: str, mime: str) -> dict:
    return {"href": f["download_url"], "type": mime, "roles": ["source"],
            "title": title, "description": description,
            "file:size": f["size"], "file:checksum": md5_multihash(f["md5"])}


def span(name: str, size: int) -> str:
    lat = int(name[1:3]) * (1 if name[0] == "n" else -1)
    lon = int(name[4:7]) * (1 if name[3] == "e" else -1)

    def ns(v):
        return f"{abs(v)}°{'N' if v >= 0 else 'S'}" if v else "0°"

    def ew(v):
        return f"{abs(v)}°{'E' if v >= 0 else 'W'}" if v else "0°"
    return f"{ns(lat)} to {ns(lat + size)}, {ew(lon)} to {ew(lon + size)}"


# ---------------------------------------------------------------- tiles

class Tile:
    def __init__(self, rec: dict):
        self.__dict__.update(rec)
        self.id = rec["tile"]
        self.macro, self.block = rec["group"].split("/")
        west = -180 + rec["tx"] * TILE_DEG
        north = 90 - rec["ty"] * TILE_DEG
        self.bbox = [west, north - TILE_DEG, west + TILE_DEG, north]

    @property
    def path(self) -> str:
        return f"bathymetry/{self.macro}/{self.block}/{self.id}"


def item_for(t: Tile, updated: str, datetime: str) -> dict:
    west, south, east, north = t.bbox
    common = {
        "type": COG,
        "roles": ["data"],
        "proj:code": "EPSG:4326",
        "proj:shape": [TILE_PX, TILE_PX],
        "proj:transform": [RES, 0, west, 0, -RES, north],
        "raster:sampling": "area",
    }
    depth = dict(common, **{
        "href": f"./{t.id}-depth.tif",
        "title": f"Lake depth, tile {t.id}",
        "description": ("Modelled depth below the lake surface, in metres, of every lake "
                        "pixel in this 5 x 5 degree tile at 1 arc-second, copied pixel for "
                        "pixel from GLOBathy's per-lake rasters. -9999 outside lakes."),
        "data_type": "float32", "nodata": NODATA, "unit": "m",
        "statistics": {"minimum": t.depth_min, "maximum": t.depth_max,
                       "mean": round(t.depth_mean, 4),
                       "valid_percent": round(100 * t.n_valid / TILE_PX ** 2, 4)},
        **file_fields(t.files["depth"]),
    })
    lake = dict(common, **{
        "href": f"./{t.id}-lake-id.tif",
        "title": f"Lake ID, tile {t.id}",
        "description": ("The HydroLAKES Hylak_id of the lake each depth pixel belongs to "
                        "(the upstream file it was copied from). 0 outside lakes. Mask the "
                        "depth tile with lake_id == Hylak_id to get one lake."),
        "data_type": "uint32", "nodata": 0,
        **file_fields(t.files["lake-id"]),
    })
    up = "../../../"
    return {
        "type": "Feature",
        "stac_version": "1.1.0",
        "stac_extensions": [PORTOLAN_SCHEMA, EXT["proj"], EXT["file"], EXT["raster"],
                            EXT["render"]],
        "id": t.id,
        "collection": "bathymetry",
        "bbox": t.bbox,
        "geometry": {"type": "Polygon", "coordinates": [[
            [west, south], [east, south], [east, north], [west, north], [west, south]]]},
        "properties": {
            "title": f"GLOBathy depth, tile {t.id} ({span(t.id, TILE_DEG)})",
            "datetime": datetime,
            "updated": updated,
            "proj:code": "EPSG:4326",
            "globathy:lake_count": t.n_lakes,
            "globathy:lake_pixels": t.n_valid,
            "globathy:conflict_pixels": t.conflict_pixels,
            "renders": {"depth": {
                "title": f"Lake depth, viridis, 0 to {DEPTH_RENDER_MAX} m (deeper shares the top colour)",
                "assets": ["depth"],
                "rescale": [[-DEPTH_RENDER_MAX / 3, DEPTH_RENDER_MAX]],
                "colormap_name": "viridis",
                "nodata": NODATA,
            }},
        },
        "links": [
            {"rel": "root", "href": up + "../catalog.json", "type": "application/json",
             "title": ROOT_TITLE},
            {"rel": "parent", "href": "../catalog.json", "type": "application/json",
             "title": f"Block {t.block}"},
            {"rel": "collection", "href": up + "collection.json", "type": "application/json",
             "title": "GLOBathy lake depth rasters"},
            LICENSE_LINK,
        ],
        "assets": {"depth": depth, "lake_id": lake},
    }


def absolute_links(item: dict, rel_path: str) -> dict:
    """A copy of the item for items.parquet, with every link and href absolute."""
    base = f"{PUBLIC}/{rel_path}"
    row = json.loads(json.dumps(item))
    row["links"] = [{"rel": "self", "href": base, "type": "application/geo+json"}] + [
        dict(link, href=urllib.parse.urljoin(base, link["href"])) for link in item["links"]]
    for a in row["assets"].values():
        a["href"] = urllib.parse.urljoin(base, a["href"])
    return row


def tiles_n(n: int) -> str:
    return f"{n} tile" if n == 1 else f"{n} tiles"


def group_docs(path: list[str], n_tiles: int, items_url: str) -> tuple[str, str]:
    rel_json = "/".join(["bathymetry", *path, "catalog.json"])
    up = "../" * len(path)
    name = path[-1]
    size = MACRO_DEG if len(path) == 1 else BLOCK_DEG
    kind = "macrotile" if len(path) == 1 else "block"
    lat = int(name[1:3]) * (1 if name[0] == "n" else -1)
    lon = int(name[4:7]) * (1 if name[3] == "e" else -1)
    title = f"GLOBathy lake depth, {kind} {name}"
    readme = "\n".join([
        f"# {title}",
        "",
        nav_line(rel_json),
        "",
        ("The one GLOBathy depth tile (5 x 5 degrees)" if n_tiles == 1
         else f"The {n_tiles} GLOBathy depth tiles (5 x 5 degrees each)")
        + f" in the {size} x {size} "
        f"degree {kind} {name} ({span(name, size)}). This subcatalog only groups items. See "
        f"the [collection README]({up}README.md) for the data, the method and the license, "
        "and this folder's [agent guide](AGENTS.md) before you query.",
    ])
    agents = "\n".join([
        f"# Agent guide: {title}",
        "",
        "Do not crawl this folder to find tiles. Read the collection's "
        f"[agent guide]({up}AGENTS.md), and filter the item index instead:",
        "",
        "```sql",
        "SELECT id, assets.depth.href AS depth, assets.lake_id.href AS lake_id",
        f"FROM read_parquet('{items_url}')",
        f"WHERE bbox.xmin >= {lon} AND bbox.xmax <= {lon + size}",
        f"  AND bbox.ymin >= {lat} AND bbox.ymax <= {lat + size}",
        "ORDER BY id;",
        "```",
    ])
    return readme, agents


def group_catalog(path: list[str], n_tiles: int, members: list[dict], updated: str) -> dict:
    up = "../" * len(path)
    name = path[-1]
    size = MACRO_DEG if len(path) == 1 else BLOCK_DEG
    kind = "macrotile" if len(path) == 1 else "block"
    parent = ("../collection.json", "GLOBathy lake depth rasters") if len(path) == 1 else \
        ("../catalog.json", f"Macrotile {path[0]}")
    return {
        "type": "Catalog",
        "stac_version": "1.1.0",
        "stac_extensions": [PORTOLAN_SCHEMA],
        "id": "-".join(["bathymetry", *path]),
        "title": f"GLOBathy lake depth, {kind} {name}",
        "description": (("The one GLOBathy depth tile" if n_tiles == 1
                         else f"The {n_tiles} GLOBathy depth tiles")
                        + f" in the {size} x {size} degree "
                        f"{kind} {name} ({span(name, size)}). Read the "
                        "[agent guide](AGENTS.md) before you query."),
        "updated": updated,
        "links": [
            {"rel": "root", "href": up + "../catalog.json", "type": "application/json",
             "title": ROOT_TITLE},
            {"rel": "parent", "href": parent[0], "type": "application/json",
             "title": parent[1]},
            *doc_links("README", "Agent guide"),
            *members,
            *nav_links("/".join(["bathymetry", *path, "catalog.json"])),
        ],
    }


# ---------------------------------------------------------------- collections

def described(text: str) -> dict:
    """Style metadata: the description under both keys readers look for."""
    return {"description": text, "portolan:description": text}


BASEMAP = {"type": "raster", "tileSize": 256,
           "attribution": "Esri, HERE, Garmin, (c) OpenStreetMap contributors",
           "tiles": ["https://services.arcgisonline.com/ArcGIS/rest/services/"
                     "Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}"]}
GLYPHS = "https://protomaps.github.io/basemaps-assets/fonts/{fontstack}/{range}.pbf"


def named_lakes_style() -> dict:
    """The overview, with each named lake's pour point labelled with its name and
    the publisher's suggested maximum depth, sized and coloured by that depth."""
    dmax = ["get", "Dmax_use_m"]
    return {
        "version": 8,
        "name": "GLOBathy: named lakes and their maximum depth",
        "metadata": described(
            "The 30 arc-second overview in light blues, with every named lake's pour point "
            "(from the lake parameters PMTiles) coloured by its suggested maximum depth "
            "(Dmax_use_m) in the eight depth classes and labelled with its name and "
            "maximum depth in metres. Unnamed lakes are not drawn. Needs "
            "maplibre-cog-protocol for cog:// sources."),
        "glyphs": GLYPHS,
        "sources": {
            "basemap": BASEMAP,
            "globathy": {"type": "raster", "tileSize": 256,
                         "url": f"cog://{PUBLIC}/bathymetry/overview.tif",
                         "attribution": "GLOBathy (Khazaei et al. 2022), CC0 1.0"},
            "lakes": {"type": "vector",
                      "url": f"pmtiles://{PUBLIC}/lake-parameters/globathy-lake-parameters.pmtiles",
                      "attribution": "GLOBathy (Khazaei et al. 2022), CC0 1.0; HydroLAKES"},
        },
        "layers": [
            {"id": "basemap", "type": "raster", "source": "basemap"},
            {"id": "globathy", "type": "raster", "source": "globathy",
             "paint": {"raster-resampling": "nearest", "raster-opacity": 0.5}},
            {"id": "named-lakes", "type": "circle", "source": "lakes", "source-layer": "lakes",
             "filter": ["has", "Lake_name"],
             "paint": {"circle-color": palette.step_expression("Dmax_use_m", palette.BLUES),
                       "circle-radius": ["interpolate", ["linear"], dmax, 0, 2, 100, 4, 500, 7],
                       "circle-stroke-color": "#253494", "circle-stroke-width": 0.5}},
            {"id": "named-lake-labels", "type": "symbol", "source": "lakes",
             "source-layer": "lakes", "filter": ["has", "Lake_name"],
             "layout": {"text-field": ["concat", ["get", "Lake_name"], "\n",
                                       ["to-string", ["round", dmax]], " m"],
                        "text-font": ["Noto Sans Regular"], "text-size": 11,
                        "text-offset": [0, 0.9], "text-anchor": "top"},
             "paint": {"text-color": "#08306b", "text-halo-color": "#ffffff",
                       "text-halo-width": 1.2}},
        ],
    }


def raster_style() -> dict:
    return {
        "version": 8,
        "name": "GLOBathy: maximum lake depth (30 arc-second overview)",
        "metadata": described(
            "The deepest GLOBathy pixel in each 30 arc-second cell, in eight depth classes "
            "(" + ", ".join(palette.LABELS) + "), light to dark blue, from the overview COG's "
            "RGBA pixels. Cells with no lake are transparent. Needs maplibre-cog-protocol "
            "for cog:// sources."),
        "sources": {
            "basemap": BASEMAP,
            "globathy": {"type": "raster", "tileSize": 256,
                         "url": f"cog://{PUBLIC}/bathymetry/overview.tif",
                         "attribution": "GLOBathy (Khazaei et al. 2022), CC0 1.0"},
        },
        "layers": [
            {"id": "basemap", "type": "raster", "source": "basemap"},
            {"id": "globathy", "type": "raster", "source": "globathy",
             "paint": {"raster-resampling": "nearest"}},
        ],
    }


def overview_asset(ov: dict, datetime: str) -> dict:
    w, s, e, n = ov["bbox"]
    h, wd = ov["shape"]
    return {
        "href": "./overview.tif",
        "type": COG,
        "roles": ["overview", "visual"],
        "title": "Maximum depth overview, 30 arc-seconds, built by this mirror",
        "description": (
            "The deepest GLOBathy pixel in each 30 x 30 arc-second cell (about 0.9 km at the "
            "equator), coloured in eight depth classes (" + ", ".join(palette.LABELS) + ") "
            "as 8-bit RGBA, alpha 0 where the cell holds no lake. A picture for maps of large "
            "areas: its pixels are colours, not depths. Use the tiles for analysis. Built by "
            "`tools/build_rasters.py overview`."),
        "datetime": datetime,
        "proj:code": "EPSG:4326",
        "proj:shape": [h, wd],
        "proj:transform": [(e - w) / wd, 0, w, 0, -(n - s) / h, n],
        "data_type": "uint8",
        "raster:sampling": "area",
        "bands": [{"name": c, "description": d} for c, d in (
            ("red", "Red of the depth class colour"), ("green", "Green of the depth class colour"),
            ("blue", "Blue of the depth class colour"),
            ("alpha", "255 where the cell holds lake pixels, 0 elsewhere"))],
        **file_fields(ov),
    }


def bathymetry_collection(tiles: list[Tile], st: dict, up: dict, macros: list[str]) -> dict:
    a = article(up, "rasters")
    f = a["files"][0]
    cdir = CATALOG / "bathymetry"
    ext = st["parameters"]["raster_extent"]
    datetime = a["published_date"]
    assets = {
        "items": {"href": "./items.parquet", "type": PARQUET, "roles": ["collection-mirror"],
                  "title": "Item index (stac-geoparquet)",
                  "description": "Every item of this collection, one row per tile, with "
                                 "absolute hrefs. Query it rather than crawling the item JSON."},
        "overview": overview_asset(st["overview"], datetime),
        "style": {"href": "./styles/default.json", "type": "application/vnd.mapbox.style+json",
                  "roles": ["style", "default"], "title": "Maximum lake depth",
                  "description": "MapLibre style over the overview COG (cog:// protocol): eight "
                                 "depth classes in blues; cells with no lake are transparent.",
                  **local_file_fields(cdir / "styles" / "default.json")},
        "style-named-lakes": {
            "href": "./styles/named-lakes.json", "type": "application/vnd.mapbox.style+json",
            "roles": ["style"], "title": "Named lakes and their maximum depth",
            "description": "MapLibre style: the overview faded, with every named lake's pour "
                           "point coloured by Dmax_use_m and labelled with its name and "
                           "maximum depth (cog:// and pmtiles:// protocols).",
            **local_file_fields(cdir / "styles" / "named-lakes.json")},
        "thumbnail": {"href": "./thumbnail.png", "type": "image/png", "roles": ["thumbnail"],
                      "title": "Thumbnail: lake depth in central Finland",
                      "description": "Full-resolution depth tiles over Esri World Light Gray, "
                                     "rendered by tools/make_visuals.py.",
                      **local_file_fields(cdir / "thumbnail.png")},
        "source": source_asset(
            a, f, "Bathymetry_Rasters.zip on figshare (upstream source)",
            "The publisher's archive: one LZW GeoTIFF per lake, named "
            "<Hylak_id>_bathymetry.tif, in folders of 1,000 ids. The tiles of this collection "
            "are built from it by tools/build_rasters.py.", "application/zip"),
    }
    links = [
        {"rel": "root", "href": "../catalog.json", "type": "application/json", "title": ROOT_TITLE},
        {"rel": "parent", "href": "../catalog.json", "type": "application/json",
         "title": ROOT_TITLE},
        *doc_links("Collection README", "Collection agent guide"),
        LICENSE_LINK,
        {"rel": "via", "href": article_page(a), "type": "text/html",
         "title": "GLOBathy Bathymetry Rasters on figshare"},
        {"rel": "cite-as", "href": f"https://doi.org/{a['doi']}", "type": "text/html",
         "title": f"Dataset DOI {a['doi']}"},
        {"rel": "describedby", "href": f"https://doi.org/{PAPER_DOI}", "type": "text/html",
         "title": "Data descriptor: Khazaei et al. (2022), Scientific Data"},
        {"rel": "related", "href": "../lake-parameters/collection.json",
         "type": "application/json", "title": "GLOBathy lake parameters (same Hylak_id)"},
        {"rel": "related", "href": HYDROLAKES_COLLECTION, "type": "application/json",
         "title": "HydroLAKES v1.0 polygons (nthh-data-publications), joined by Hylak_id"},
    ]
    for m in macros:
        n = sum(1 for t in tiles if t.macro == m)
        links.append({"rel": "child", "href": f"./{m}/catalog.json", "type": "application/json",
                      "title": f"Macrotile {m} ({tiles_n(n)})"})
    links += nav_links("bathymetry/collection.json")
    return {
        "type": "Collection",
        "stac_version": "1.1.0",
        "stac_extensions": [PORTOLAN_SCHEMA, EXT["item_assets"], EXT["file"], EXT["proj"],
                            EXT["raster"], EXT["sci"], EXT["contacts"]],
        "id": "bathymetry",
        "title": "GLOBathy lake depth rasters",
        "description": (
            "Modelled depth of each of the HydroLAKES lakes and reservoirs at 1 arc-second, "
            "from [GLOBathy](https://doi.org/" + PAPER_DOI + ") (Khazaei et al. 2022). The "
            "publisher ships one small GeoTIFF per lake; this collection mosaics them, pixel "
            "for pixel, into one item per 5 x 5 degree tile with two cloud-optimized GeoTIFFs: "
            "depth in metres, and the `Hylak_id` of the lake each pixel belongs to. Tiles are "
            "grouped in 60 degree macrotiles and 15 degree blocks. `items.parquet` indexes "
            "every tile, and `overview.tif` is a 30 arc-second picture for maps. Read the "
            "[agent guide](AGENTS.md) before you query; it shows how to cut out one lake."),
        "keywords": ["bathymetry", "lake depth", "lakes", "reservoirs", "HydroLAKES",
                     "GLOBathy", "limnology", "hydrology", "global", "1 arc-second"],
        "license": LICENSE,
        "providers": PROVIDERS,
        "contacts": CONTACTS,
        "extent": {"spatial": {"bbox": [ext]},
                   "temporal": {"interval": [[datetime, datetime]]}},
        "updated": st["built"],
        "globathy:source_updated": a["modified_date"],
        "globathy:figshare_version": a["version"],
        # The sync compares this with its checkout's tiles.json: a raster
        # rebuild published but not committed must never be overwritten.
        "globathy:tiles_state": st["tiles_digest"],
        "sci:doi": PAPER_DOI,
        "sci:citation": PAPER_CITATION,
        "summaries": {"proj:code": ["EPSG:4326"], "gsd": [30.9]},
        "item_assets": {
            "depth": {"type": COG, "roles": ["data"], "title": "Lake depth (m)",
                      "data_type": "float32", "nodata": NODATA, "unit": "m"},
            "lake_id": {"type": COG, "roles": ["data"], "title": "Lake ID (Hylak_id)",
                        "data_type": "uint32", "nodata": 0},
        },
        "links": links,
        "assets": assets,
    }


COLUMNS = [
    ("Hylak_id", "int64", "HydroLAKES lake identifier, 1 to 1,427,688. Join key to HydroLAKES "
     "(`Hylak_id`) and to the `lake_id` rasters of the bathymetry collection."),
    ("Lake_name", "string", "Lake name from HydroLAKES. Null for unnamed lakes (a single space "
     "in the upstream CSV)."),
    ("Country", "string", "Country the lake lies in, from HydroLAKES."),
    ("HYBAS_ID_LVL1", "int64", "HydroBASINS level 1 basin of the lake's watershed (rounded from "
     "the CSV's float). 0 for a few lakes; the publisher does not explain 0."),
    ("HYBAS_ID_LVL2", "int64", "HydroBASINS level 2 basin of the lake's watershed."),
    ("HYBAS_ID_LVL3", "int64", "HydroBASINS level 3 basin of the lake's watershed."),
    ("Dmax_box_m", "double", "Maximum depth (m) assuming a box shape (vertical walls), from "
     "HydroLAKES area and volume."),
    ("Dmax_cone_m", "double", "Maximum depth (m) assuming a cone shape."),
    ("Dmax_prism_m", "double", "Maximum depth (m) assuming a triangular prism shape."),
    ("Dmax_ellip_m", "double", "Maximum depth (m) assuming an ellipsoid shape."),
    ("Dmax_est_PA_m", "double", "Maximum depth (m) from shoreline length and surface area "
     "(empirical model Dmax = f(P, A))."),
    ("Dmax_est_PAVEW_m", "double", "Maximum depth (m) from shoreline length, surface area, "
     "volume, elevation and watershed area (random forest, Dmax = f(P, A, V, Elev, WA))."),
    ("Dmax_use_m", "double", "The publisher's suggested best maximum depth (m). The bathymetry "
     "rasters are scaled to it."),
    ("Dmean_m", "double", "Mean depth (m) of the lake's raster, from the h-A-V NetCDF "
     "(`lake_attributes`)."),
    ("Area_km2", "double", "Surface area (km²) of the lake's raster, from the h-A-V NetCDF."),
    ("Vol_total_km3", "double", "Volume (km³) of the lake's raster, from the h-A-V NetCDF."),
    ("hA_a", "double", "Coefficient a of the stage-area fit A = a h^b (h in m above the lake "
     "bottom, A in km²)."),
    ("hA_b", "double", "Exponent b of the stage-area fit A = a h^b."),
    ("hA_r2", "double", "R² of the stage-area fit."),
    ("hV_a", "double", "Coefficient a of the stage-volume fit V = a h^b (V in km³)."),
    ("hV_b", "double", "Exponent b of the stage-volume fit V = a h^b."),
    ("hV_r2", "double", "R² of the stage-volume fit."),
    ("hAV_h_m", "fixed_size_list<double>[11]", "Stage h (m above the lake bottom) at the 11 "
     "levels the fits were made from, bottom (0) to surface (Dmax_use_m)."),
    ("hAV_A_km2", "fixed_size_list<double>[11]", "Lake area (km²) at each of the 11 levels."),
    ("hAV_V_km3", "fixed_size_list<double>[11]", "Lake volume (km³) below each of the 11 levels."),
    ("raster_pixels", "int64", "Number of depth pixels in the lake's upstream raster."),
    ("raster_bbox", "struct<xmin, ymin, xmax, ymax: double>", "Bounds (degrees) of the lake's "
     "upstream raster; read this window from the bathymetry tiles."),
    ("tiles", "list<string>", "Ids of the bathymetry items (5 x 5 degree tiles) the lake's "
     "raster touches; most lakes touch one."),
    ("bbox", "struct<xmin, ymin, xmax, ymax: double>", "GeoParquet 1.1 covering column of the "
     "pour point."),
    ("geometry", "binary (WKB Point)", "The lake's pour point (HydroLAKES `Pour_long`, "
     "`Pour_lat`), in OGC:CRS84."),
]


def point_style(name: str, field: str, colours: list[str], description: str) -> dict:
    return {
        "version": 8,
        "name": name,
        "metadata": described(description),
        "sources": {
            "basemap": BASEMAP,
            "lakes": {"type": "vector",
                      "url": f"pmtiles://{PUBLIC}/lake-parameters/globathy-lake-parameters.pmtiles",
                      "attribution": "GLOBathy (Khazaei et al. 2022), CC0 1.0; HydroLAKES"},
        },
        "layers": [
            {"id": "basemap", "type": "raster", "source": "basemap"},
            {"id": "lakes", "type": "circle", "source": "lakes", "source-layer": "lakes",
             "paint": {
                 "circle-color": palette.step_expression(field, colours),
                 "circle-radius": ["interpolate", ["linear"], ["zoom"], 0, 1.5, 6, 2.5, 10, 5],
                 "circle-stroke-color": "#4d4d4d",
                 "circle-stroke-width": ["interpolate", ["linear"], ["zoom"], 0, 0, 6, 0.3],
             }},
        ],
    }


STYLES = {
    "default": ("Maximum depth (Dmax_use_m)", "Dmax_use_m", palette.YLGNBU,
                "Each lake's pour point coloured by the publisher's suggested maximum depth "
                "(Dmax_use_m) in eight classes, yellow (shallow) to dark blue (deep)."),
    "mean-depth": ("Mean depth (Dmean_m)", "Dmean_m", palette.PURPLES,
                   "Each lake's pour point coloured by the mean depth of its raster (Dmean_m) "
                   "in the same eight classes, light to dark purple."),
}


def parameters_collection(st: dict, up: dict) -> dict:
    p, pm = st["parameters"], st["pmtiles"]
    pa_, hav = article(up, "parameters"), article(up, "hav")
    cdir = CATALOG / "lake-parameters"
    datetime = pa_["published_date"]
    assets = {
        "data": {"href": "./globathy-lake-parameters.parquet", "type": PARQUET,
                 "roles": ["data"], "title": "GLOBathy lake parameters (GeoParquet)",
                 "description": ("One row per lake: the maximum-depth estimates of "
                                 "GLOBathy_basic_parameters(ALL_LAKES).csv joined, by Hylak_id, "
                                 "to the summary attributes and h-A-V fits of "
                                 "GLOBathy_hAV_relationships.nc, with each lake's raster "
                                 "bounds and tiles. Point geometry at the pour point. Sorted "
                                 "by Hylak_id. Built by tools/build_parameters.py."),
                 "table:row_count": p["rows"], **file_fields(p)},
        "tiles": {"href": "./globathy-lake-parameters.pmtiles", "type": "application/vnd.pmtiles",
                  "roles": ["visual"], "title": "Lake pour points (PMTiles)",
                  "description": ("Vector tiles of the pour points, layer `lakes`, zooms 0 to "
                                  "8, with Hylak_id, Lake_name, Dmax_use_m, Dmean_m and "
                                  "Area_km2. Zoom 0 holds the 1,000 largest lakes by area "
                                  "and each zoom 2.5 times more. Built by "
                                  "tools/build_pmtiles.py."), **file_fields(pm)},
    }
    for key, (title, _, _, desc) in STYLES.items():
        roles = ["style", "default"] if key == "default" else ["style"]
        assets[f"style-{key}" if key != "default" else "style"] = {
            "href": f"./styles/{key}.json", "type": "application/vnd.mapbox.style+json",
            "roles": roles, "title": title, "description": desc,
            **local_file_fields(cdir / "styles" / f"{key}.json")}
    assets["thumbnail"] = {"href": "./thumbnail.png", "type": "image/png", "roles": ["thumbnail"],
                           "title": "Thumbnail: maximum depth of the lakes of North America",
                           "description": "Pour points coloured by Dmax_use_m over Esri World "
                                          "Light Gray, rendered by tools/make_visuals.py.",
                           **local_file_fields(cdir / "thumbnail.png")}
    for v in st.get("versions", []):
        assets[f"version-{v['label']}"] = {
            "href": f"./versions/{v['label']}.parquet", "type": PARQUET, "roles": ["archive"],
            "title": f"Earlier version {v['label']} of the table",
            "description": (f"The table as published from {v['built']} until the next "
                            f"figshare release replaced it; {v['rows']} rows."),
            **file_fields(v)}
    assets["source-parameters"] = source_asset(
        pa_, pa_["files"][0], "GLOBathy_basic_parameters.zip on figshare (upstream source)",
        "The publisher's CSVs: GLOBathy_basic_parameters(ALL_LAKES).csv, the same rows split "
        "in 100,000-lake files, and a README of the columns.", "application/zip")
    assets["source-hav"] = source_asset(
        hav, hav["files"][0], "GLOBathy_hAV_relationships.nc on figshare (upstream source)",
        "The publisher's NetCDF of summary attributes and head-area-volume relationships, one "
        "entry per lake.", "application/x-netcdf")
    links = [
        {"rel": "root", "href": "../catalog.json", "type": "application/json", "title": ROOT_TITLE},
        {"rel": "parent", "href": "../catalog.json", "type": "application/json",
         "title": ROOT_TITLE},
        *doc_links("Collection README", "Collection agent guide"),
        LICENSE_LINK,
        {"rel": "via", "href": article_page(pa_), "type": "text/html",
         "title": "GLOBathy Waterbodies Maximum Depth and Geophysical Parameters on figshare"},
        {"rel": "via", "href": article_page(hav), "type": "text/html",
         "title": "GLOBathy Waterbodies head-Area-Volume Relationships on figshare"},
        {"rel": "cite-as", "href": f"https://doi.org/{pa_['doi']}", "type": "text/html",
         "title": f"Dataset DOI {pa_['doi']}"},
        {"rel": "describedby", "href": f"https://doi.org/{PAPER_DOI}", "type": "text/html",
         "title": "Data descriptor: Khazaei et al. (2022), Scientific Data"},
        {"rel": "pmtiles", "href": "./globathy-lake-parameters.pmtiles",
         "type": "application/vnd.pmtiles", "title": "Lake pour points (PMTiles)",
         "pmtiles:layers": ["lakes"]},
        {"rel": "related", "href": "../bathymetry/collection.json", "type": "application/json",
         "title": "GLOBathy lake depth rasters (same Hylak_id)"},
        {"rel": "related", "href": HYDROLAKES_COLLECTION, "type": "application/json",
         "title": "HydroLAKES v1.0 polygons (nthh-data-publications), joined by Hylak_id"},
        *nav_links("lake-parameters/collection.json"),
    ]
    return {
        "type": "Collection",
        "stac_version": "1.1.0",
        "stac_extensions": [PORTOLAN_SCHEMA, EXT["file"], EXT["table"], EXT["sci"],
                            EXT["contacts"], EXT["web_map_links"]],
        "id": "lake-parameters",
        "title": "GLOBathy lake parameters: maximum depth and head-area-volume",
        "description": (
            "One row per HydroLAKES lake or reservoir with [GLOBathy](https://doi.org/"
            + PAPER_DOI + ")'s six maximum-depth estimates and the suggested value, the mean "
            "depth, area and volume of its bathymetry raster, and its stage-area and "
            "stage-volume fits, as GeoParquet keyed by `Hylak_id`. Join it to HydroLAKES "
            "polygons or to the bathymetry rasters by that id; the "
            "[agent guide](AGENTS.md) has the queries."),
        "keywords": ["lake depth", "maximum depth", "lake volume", "hypsometry",
                     "head-area-volume", "HydroLAKES", "GLOBathy", "limnology", "global"],
        "license": LICENSE,
        "providers": PROVIDERS,
        "contacts": CONTACTS,
        "extent": {"spatial": {"bbox": [p["bbox"]]},
                   "temporal": {"interval": [[datetime, datetime]]}},
        "updated": st["built"],
        "globathy:source_updated": max(pa_["modified_date"], hav["modified_date"]),
        "globathy:figshare_version": {"parameters": pa_["version"], "hav": hav["version"]},
        "sci:doi": PAPER_DOI,
        "sci:citation": PAPER_CITATION,
        "table:columns": [{"name": n, "type": t, "description": d} for n, t, d in COLUMNS],
        "table:primary_geometry": "geometry",
        "table:row_count": p["rows"],
        "links": links,
        "assets": assets,
    }


def root_catalog(st: dict) -> dict:
    return {
        "type": "Catalog",
        "stac_version": "1.1.0",
        "stac_extensions": [PORTOLAN_SCHEMA],
        "id": "globathy",
        "title": ROOT_TITLE,
        "description": (
            "Cloud-native mirror of [GLOBathy](https://doi.org/" + PAPER_DOI + "), the modelled "
            "bathymetry of the 1.4 million HydroLAKES lakes and reservoirs by Khazaei et al. "
            "(2022, NCAR): 1 arc-second depth rasters mosaicked into cloud-optimized GeoTIFF "
            "tiles, and a GeoParquet table of maximum depth and head-area-volume relationships. "
            "Every lake keys to HydroLAKES by `Hylak_id`. Released by the authors under CC0 "
            "1.0. Read the [agent guide](AGENTS.md) before you query."),
        "updated": st["built"],
        "links": [
            {"rel": "root", "href": "./catalog.json", "type": "application/json",
             "title": ROOT_TITLE},
            {"rel": "self", "href": f"{PUBLIC}/catalog.json", "type": "application/json"},
            *doc_links("Catalog README", "Catalog agent guide"),
            {"rel": "child", "href": "./bathymetry/collection.json", "type": "application/json",
             "title": "GLOBathy lake depth rasters"},
            {"rel": "child", "href": "./lake-parameters/collection.json",
             "type": "application/json",
             "title": "GLOBathy lake parameters: maximum depth and head-area-volume"},
            {"rel": "icon", "href": "./_assets/icon.png", "type": "image/png",
             "title": "Catalog icon: GLOBathy depth of Crater Lake, Oregon "
                      "(tools/make_visuals.py)"},
            {"rel": "via", "href": FIGSHARE_COLLECTION, "type": "text/html",
             "title": "GLOBathy collection on figshare"},
            {"rel": "cite-as", "href": f"https://doi.org/{PAPER_DOI}", "type": "text/html",
             "title": "Khazaei et al. (2022), Scientific Data"},
            {"rel": "related", "href": HYDROLAKES_CATALOG, "type": "application/json",
             "title": "nthh data publications (Portolan catalog holding HydroLAKES v1.0)"},
            {"rel": "related", "href": HYDROLAKES_PAGE, "type": "text/html",
             "title": "HydroLAKES on HydroSHEDS"},
            *nav_links("catalog.json"),
        ],
    }


# ---------------------------------------------------------------- build

def build() -> None:
    import rustac

    ts, st, up = load("tiles.json"), load("assets.json"), load("upstream.json")
    # The STAC says CC0 1.0; refuse to say it over a record that says otherwise.
    other = {r: x["license"] for r, x in up["articles"].items() if x["license"] != "CC0"}
    if other:
        raise SystemExit(f"figshare licences are no longer CC0: {other}; review the terms "
                         "and LICENSE in tools/build_catalog.py before building")
    tiles = [Tile(r) for r in ts["tiles"]]
    if len(tiles) != ts["summary"]["tiles"]:
        raise SystemExit("tiles.json: tile count differs from its summary")
    # A partial or unverified tile state must not become a catalog.
    written = sum(t["n_valid"] for t in ts["tiles"])
    if ts["summary"].get("verified_lake_pixels") != written + ts["summary"]["conflict_pixels"]:
        raise SystemExit("tiles.json: the verified pixel count does not match the tiles; "
                         "rerun build_rasters.py verify and stage_state.py")
    st = dict(st, tiles_digest=sha256_file(STATE / "tiles.json"))
    built = st["built"]
    datetime = article(up, "rasters")["published_date"]
    cdir = CATALOG / "bathymetry"
    for sub in cdir.glob("[ns][0-9][0-9][ew][0-9][0-9][0-9]"):
        shutil.rmtree(sub)
    items_url = f"{PUBLIC}/bathymetry/items.parquet"
    macros = sorted({t.macro for t in tiles})
    rows = []
    for m in macros:
        mt = [t for t in tiles if t.macro == m]
        blocks = sorted({t.block for t in mt})
        members = [{"rel": "child", "href": f"./{b}/catalog.json", "type": "application/json",
                    "title": f"Block {b} ({tiles_n(sum(1 for t in mt if t.block == b))})"}
                   for b in blocks]
        dump(cdir / m / "catalog.json", group_catalog([m], len(mt), members, built))
        for name, text in zip(("README.md", "AGENTS.md"), group_docs([m], len(mt), items_url)):
            write_text(cdir / m / name, text)
        for b in blocks:
            bt = sorted((t for t in mt if t.block == b), key=lambda t: t.id)
            members = [{"rel": "item", "href": f"./{t.id}/{t.id}.json",
                        "type": "application/geo+json", "title": t.id} for t in bt]
            dump(cdir / m / b / "catalog.json", group_catalog([m, b], len(bt), members, built))
            for name, text in zip(("README.md", "AGENTS.md"),
                                  group_docs([m, b], len(bt), items_url)):
                write_text(cdir / m / b / name, text)
            for t in bt:
                item = item_for(t, built, datetime)
                dump(CATALOG / t.path / f"{t.id}.json", item)
                rows.append(absolute_links(item, f"{t.path}/{t.id}.json"))
    if len(rows) != len(tiles):
        raise SystemExit(f"{len(rows)} items for {len(tiles)} tiles")
    rustac.write_sync(str(cdir / "items.parquet"), rows)
    dump(cdir / "styles" / "default.json", raster_style())
    dump(cdir / "styles" / "named-lakes.json", named_lakes_style())
    coll = bathymetry_collection(tiles, st, up, macros)
    coll["assets"]["items"].update(local_file_fields(cdir / "items.parquet"))
    dump(cdir / "collection.json", coll)

    pdir = CATALOG / "lake-parameters"
    for key, (title, field, colours, desc) in STYLES.items():
        dump(pdir / "styles" / f"{key}.json",
             point_style(f"GLOBathy lake parameters: {title}", field, colours, desc))
    dump(pdir / "collection.json", parameters_collection(st, up))
    dump(CATALOG / "catalog.json", root_catalog(st))
    print(f"bathymetry: {len(rows)} items in {len(macros)} macrotiles; lake-parameters: "
          f"{st['parameters']['rows']} rows")


if __name__ == "__main__":
    build()
