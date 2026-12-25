#!/usr/bin/env python3
"""Every collection with items has a stac-geoparquet items.parquet mirror.

A collection with items (reached through its child subcatalogs or directly)
must carry an ``items`` asset with role ``collection-mirror``, pointing at an
``items.parquet`` that holds ``stac_version``, ``assets``, ``bbox`` and
``geometry`` and one row per item JSON under the collection (PORTO-FMT-040 to
042). A single-file collection carries its data as a collection-level asset
and has no items (PORTO-CORE-017, rashid PTL-COL-001), so it is exempt, and
this test fails if such a collection has item JSON after all.

The generated tree must exist: run tools/build_catalog.py first.

Run: python3 tests/test_items_parquet.py
"""
import json
import sys
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "catalog"
REQUIRED = {"stac_version", "assets", "bbox", "geometry", "id", "collection"}

errors = []
checked = 0
for coll_path in sorted(CATALOG.glob("*/collection.json")):
    coll = json.loads(coll_path.read_text())
    cdir = coll_path.parent
    items = [p for p in cdir.rglob("*.json")
             if "styles" not in p.parts and json.loads(p.read_text()).get("type") == "Feature"]
    mirror = {k: a for k, a in coll.get("assets", {}).items()
              if "collection-mirror" in a.get("roles", [])}
    if not items:
        if mirror:
            errors.append(f"{coll['id']}: an items mirror but no item JSON")
        data = [a for a in coll.get("assets", {}).values() if "data" in a.get("roles", [])]
        if not data:
            errors.append(f"{coll['id']}: no items and no collection-level data asset")
        print(f"exempt {coll['id']}: single-file collection ({len(data)} data asset)")
        continue
    if len(mirror) != 1:
        errors.append(f"{coll['id']}: {len(items)} items but {len(mirror)} collection-mirror assets")
        continue
    href = next(iter(mirror.values()))["href"]
    path = (cdir / href).resolve()
    if not path.exists():
        errors.append(f"{coll['id']}: {href} does not exist; run tools/build_catalog.py")
        continue
    table = pq.read_table(path)
    missing = REQUIRED - set(table.column_names)
    if missing:
        errors.append(f"{coll['id']}: items.parquet lacks {sorted(missing)}")
    ids = set(table.column("id").to_pylist())
    if ids != {p.stem for p in items}:
        errors.append(f"{coll['id']}: items.parquet has {len(ids)} ids for {len(items)} item JSON")
    checked += 1
    print(f"ok     {coll['id']}: {table.num_rows} rows for {len(items)} items")

if errors:
    print("\n".join(f"error  {e}" for e in errors))
    sys.exit(1)
if not checked:
    print("error  no collection with items was checked")
    sys.exit(1)
print("every collection with items has its items.parquet")
