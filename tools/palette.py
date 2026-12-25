"""Depth classes and colours shared by the overview, the styles and the thumbnails.

The class breaks follow the spread of ``Dmax_use_m`` (median about 11 m,
maximum 1,642 m in Lake Baikal), so that each class holds lakes in most
regions. Each palette runs light (shallow) to dark (deep).
"""
from __future__ import annotations

# Upper bounds of the depth classes, in metres; the last class is open.
BREAKS = [2, 5, 10, 20, 50, 100, 250]

LABELS = ["under 2 m", "2-5 m", "5-10 m", "10-20 m", "20-50 m", "50-100 m",
          "100-250 m", "250 m and deeper"]

# The bathymetry overview and its style: blues.
BLUES = ["#deebf7", "#c6dbef", "#9ecae1", "#6baed6", "#4292c6", "#2171b5",
         "#08519c", "#08306b"]

# The lake points' default style, maximum depth: yellow-green-blue.
YLGNBU = ["#ffffd9", "#edf8b1", "#c7e9b4", "#7fcdbb", "#41b6c4", "#1d91c0",
          "#225ea8", "#0c2c84"]

# The lake points' mean depth style: purples.
PURPLES = ["#fcfbfd", "#efedf5", "#dadaeb", "#bcbddc", "#9e9ac8", "#807dba",
           "#6a51a3", "#4a1486"]


def rgb(hex_colour: str) -> tuple[int, int, int]:
    h = hex_colour.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def step_expression(field: str, colours: list[str]) -> list:
    """A MapLibre ``step`` expression over the depth classes."""
    expr: list = ["step", ["get", field], colours[0]]
    for brk, colour in zip(BREAKS, colours[1:]):
        expr += [brk, colour]
    return expr


def class_index(depth):
    """The class number (0..7) of each depth, for numpy arrays."""
    import numpy as np
    return np.searchsorted(np.asarray(BREAKS, dtype="float64"), depth, side="right")
