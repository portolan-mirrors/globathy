"""Render the thumbnails and the catalog icon from the staged data.

* ``catalog/bathymetry/thumbnail.png``: the full-resolution depth tiles over
  the Finnish Lakeland (centre 27.5E 62.3N, 2.4 degrees wide), in the
  overview's depth class colours, over Esri World Light Gray.
* ``catalog/lake-parameters/thumbnail.png``: every pour point of North
  America coloured by ``Dmax_use_m`` (the default style's classes and
  colours), over the same basemap.
* ``catalog/_assets/icon.png``: the depth raster of Crater Lake, Oregon
  (Hylak_id 9092), cut from the tiles with its lake_id mask.

Each frame is 1024 x 683 px (3:2) in Web Mercator. A render fails when less
than MIN_COVER of the frame shows data, and the previous image is kept.

    python tools/make_visuals.py --stage ../globathy-work/stage
"""
from __future__ import annotations

import argparse
import math
import subprocess
import sys
import tempfile
from pathlib import Path

import duckdb
import numpy as np
import rasterio
from PIL import Image, ImageDraw
from rasterio.windows import from_bounds

sys.path.insert(0, str(Path(__file__).resolve().parent))
import palette  # noqa: E402
from build_rasters import NODATA, RES  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "catalog"
W, H = 1024, 683
R = 6378137.0
MIN_COVER = 0.02
BASEMAP = """<GDAL_WMS><Service name="TMS"><ServerUrl>https://services.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/${z}/${y}/${x}</ServerUrl></Service>
<DataWindow><UpperLeftX>-20037508.34</UpperLeftX><UpperLeftY>20037508.34</UpperLeftY><LowerRightX>20037508.34</LowerRightX><LowerRightY>-20037508.34</LowerRightY><TileLevel>15</TileLevel><TileCountX>1</TileCountX><TileCountY>1</TileCountY><YOrigin>top</YOrigin></DataWindow>
<Projection>EPSG:3857</Projection><BlockSizeX>256</BlockSizeX><BlockSizeY>256</BlockSizeY><BandsCount>3</BandsCount><Cache/></GDAL_WMS>"""
ICON_LAKE = 9092


def merc(lon: float, lat: float) -> tuple[float, float]:
    return R * math.radians(lon), R * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


def frame(lon: float, lat: float, width_deg: float) -> list[float]:
    cx, cy = merc(lon, lat)
    hw = R * math.radians(width_deg) / 2
    return [cx - hw, cy - hw * H / W, cx + hw, cy + hw * H / W]


def warp(src: str, b: list[float], alg: str, tmp: Path, nodata: str | None = None) -> np.ndarray:
    out = tmp / "frame.tif"
    cmd = ["gdalwarp", "-q", "-overwrite", "-t_srs", "EPSG:3857", "-te", *map(str, b),
           "-ts", str(W), str(H), "-r", alg]
    if nodata is not None:
        cmd += ["-dstnodata", nodata]
    subprocess.run(cmd + [src, str(out)], check=True, cwd=tmp)
    with rasterio.open(out) as ds:
        return ds.read()


def basemap(b: list[float], tmp: Path) -> np.ndarray:
    wms = tmp / "basemap.xml"
    wms.write_text(BASEMAP)
    return warp(str(wms), b, "bilinear", tmp).transpose(1, 2, 0).astype(np.float32)


def colour(depth: np.ndarray, valid: np.ndarray, colours: list[str]) -> np.ndarray:
    lut = np.array([palette.rgb(c) for c in colours], np.float32)
    out = np.zeros((*depth.shape, 3), np.float32)
    out[valid] = lut[palette.class_index(depth[valid])]
    return out


def save(img: np.ndarray, cover: float, path: Path, what: str) -> None:
    if cover < MIN_COVER:
        raise SystemExit(f"{what}: only {cover:.1%} of the frame shows data; keeping "
                         "the previous image")
    Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)).save(path, optimize=True)
    print(f"{what}: {path.relative_to(ROOT)}, {cover:.1%} of the frame")


def tiles_vrt(stage: Path, tmp: Path, kind: str) -> str:
    files = sorted(str(p) for p in (stage / "bathymetry").rglob(f"*-{kind}.tif"))
    vrt = tmp / f"{kind}.vrt"
    subprocess.run(["gdalbuildvrt", "-q", str(vrt), *files], check=True)
    return str(vrt)


def bathymetry_thumbnail(stage: Path, tmp: Path) -> None:
    b = frame(27.5, 62.3, 2.4)
    base = basemap(b, tmp)
    depth = warp(tiles_vrt(stage, tmp, "depth"), b, "near", tmp, str(NODATA))[0]
    valid = depth != NODATA
    img = np.where(valid[..., None], colour(depth, valid, palette.BLUES), base)
    save(img, float(valid.mean()), CATALOG / "bathymetry" / "thumbnail.png",
         "bathymetry thumbnail")


def parameters_thumbnail(stage: Path, tmp: Path) -> None:
    lon0, lat0, wdeg = -97.0, 52.0, 75.0
    b = frame(lon0, lat0, wdeg)
    base = basemap(b, tmp)
    pts = duckdb.sql(f"""
        SELECT bbox.xmin, bbox.ymin, Dmax_use_m
        FROM read_parquet('{stage / 'lake-parameters' / 'globathy-lake-parameters.parquet'}')
        ORDER BY Dmax_use_m
    """).fetchnumpy()
    x = R * np.radians(pts["xmin"])
    y = R * np.log(np.tan(np.pi / 4 + np.radians(pts["ymin"]) / 2))
    px = ((x - b[0]) / (b[2] - b[0]) * W).astype(int)
    py = ((b[3] - y) / (b[3] - b[1]) * H).astype(int)
    keep = (px >= 0) & (px < W) & (py >= 0) & (py < H)
    img = Image.fromarray(base.astype(np.uint8))
    draw = ImageDraw.Draw(img)
    lut = [palette.rgb(c) for c in palette.YLGNBU]
    cls = palette.class_index(pts["Dmax_use_m"])
    covered = np.zeros((H, W), bool)
    for i in np.where(keep)[0]:   # shallow first, so deep lakes draw on top
        draw.point((int(px[i]), int(py[i])), fill=lut[cls[i]])
        covered[py[i], px[i]] = True
    save(np.asarray(img, np.float32), float(covered.mean()),
         CATALOG / "lake-parameters" / "thumbnail.png", "lake-parameters thumbnail")


def icon(stage: Path, tmp: Path) -> None:
    row = duckdb.sql(f"""
        SELECT raster_bbox.xmin, raster_bbox.ymin, raster_bbox.xmax, raster_bbox.ymax
        FROM read_parquet('{stage / 'lake-parameters' / 'globathy-lake-parameters.parquet'}')
        WHERE Hylak_id = {ICON_LAKE}
    """).fetchall()[0]
    xmin, ymin, xmax, ymax = row
    pad = 0.15 * max(xmax - xmin, ymax - ymin)
    bounds = (xmin - pad, ymin - pad, xmax + pad, ymax + pad)
    with rasterio.open(tiles_vrt(stage, tmp, "depth")) as d, \
            rasterio.open(tiles_vrt(stage, tmp, "lake-id")) as i:
        win = from_bounds(*bounds, transform=d.transform).round_offsets().round_lengths()
        depth = d.read(1, window=win, boundless=True, fill_value=NODATA)
        mine = i.read(1, window=win, boundless=True, fill_value=0) == ICON_LAKE
    # Continuous blue ramp over the lake's own depth range, transparent outside.
    t = np.zeros(depth.shape, np.float32)
    t[mine] = depth[mine] / depth[mine].max()
    lo, hi = np.array(palette.rgb(palette.BLUES[1]), np.float32), \
        np.array(palette.rgb(palette.BLUES[-1]), np.float32)
    rgba = np.zeros((*depth.shape, 4), np.uint8)
    rgba[..., :3] = (lo + (hi - lo) * t[..., None]).astype(np.uint8)
    rgba[..., 3] = np.where(mine, 255, 0)
    img = Image.fromarray(rgba, "RGBA")
    side = max(img.size)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(img, ((side - img.size[0]) // 2, (side - img.size[1]) // 2))
    out = CATALOG / "_assets" / "icon.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.resize((256, 256), Image.LANCZOS).save(out, optimize=True)
    print(f"icon: {out.relative_to(ROOT)} from Hylak_id {ICON_LAKE}, {int(mine.sum())} px, "
          f"{RES * 3600:g} arc-second")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--stage", type=Path, required=True)
    ap.add_argument("--only", choices=["bathymetry", "parameters", "icon"])
    a = ap.parse_args(argv)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        if a.only in (None, "parameters"):
            parameters_thumbnail(a.stage, tmp)
        if a.only in (None, "bathymetry"):
            bathymetry_thumbnail(a.stage, tmp)
        if a.only in (None, "icon"):
            icon(a.stage, tmp)


if __name__ == "__main__":
    main()
